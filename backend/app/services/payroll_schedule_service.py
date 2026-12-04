"""Payroll schedule arithmetic and period generation (Bundle F).

Lives in a service rather than the route so the date maths is testable without
an HTTP client, and so a CLI or seed can generate periods without importing
FastAPI. The route is a thin wrapper over `generate_periods`.

Conventions come from demo_seed._seed_pay_periods, which is the only written
statement of intent in the codebase:

    cutoff_at  = 23:59 on the period's end date
    pay_date   = end_date + 5 days
    period_key = one key per month

Two deliberate departures from that function, both noted at the constant they
affect: the key format uses an underscore, and cutoff is fixed to UTC.
"""
from __future__ import annotations

import uuid
from collections.abc import Iterator
from datetime import date, datetime, time, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.errors import AppError
from app.db.tenant.models.pay import PayPeriod, PayrollSchedule

# Existing tenant data keys periods as '2026_11', and demo_seed.py writes
# '2026-11'. Only one can be canonical. Underscore is chosen because it matches
# the rows already in production tenant databases: a generator using the seed's
# hyphen would silently create a second November rather than recognising the
# first, because the unique constraint compares strings. demo_seed should be
# aligned to this constant separately.
PERIOD_KEY_FORMAT = "%Y_%m"

# demo_seed interprets 23:59 in local time and converts. That makes the cutoff
# shift if the server moves timezone, which a payroll cutoff must not do, so
# this is fixed to UTC. On a UTC+2 host the two differ by two hours.
CUTOFF_HOUR = 23
CUTOFF_MINUTE = 59

PAY_DATE_OFFSET_DAYS = 5

SUPPORTED_FREQUENCIES = ("monthly",)


def month_bounds(day: date) -> tuple[date, date]:
    """First and last day of the month containing `day`."""
    first = day.replace(day=1)
    if first.month == 12:
        following = first.replace(year=first.year + 1, month=1)
    else:
        following = first.replace(month=first.month + 1)
    return first, following - timedelta(days=1)


def iter_months(start: date, end: date) -> Iterator[tuple[date, date]]:
    """Yield (first, last) for every month the inclusive range touches."""
    cursor = start.replace(day=1)
    while cursor <= end:
        first, last = month_bounds(cursor)
        yield first, last
        cursor = last + timedelta(days=1)


def period_key_for(first_of_month: date) -> str:
    return first_of_month.strftime(PERIOD_KEY_FORMAT)


def cutoff_for(end_of_period: date) -> datetime:
    return datetime.combine(
        end_of_period,
        time(CUTOFF_HOUR, CUTOFF_MINUTE),
        tzinfo=timezone.utc,
    )


def pay_date_for(end_of_period: date) -> date:
    return end_of_period + timedelta(days=PAY_DATE_OFFSET_DAYS)


def resolve_schedule(db: Session, schedule_id: uuid.UUID | None) -> PayrollSchedule:
    """None means the MONTHLY schedule, which is also pay_period's server default.

    Resolving rather than deferring to the default matters: the uniqueness check
    below has to name a concrete schedule, and a NULL would match nothing.
    """
    q = select(PayrollSchedule)
    if schedule_id is None:
        q = q.where(PayrollSchedule.code == "MONTHLY")
    else:
        q = q.where(PayrollSchedule.id == schedule_id)
    row = db.scalar(q)
    if row is None:
        raise AppError(
            "schedule_not_found",
            "Payroll schedule not found" if schedule_id else "No MONTHLY schedule exists",
            404,
        )
    return row


def generate_periods(
    db: Session,
    schedule: PayrollSchedule,
    start: date,
    end: date,
) -> tuple[list[PayPeriod], list[str]]:
    """Create the periods for every month in [start, end]. Idempotent.

    Returns (created, skipped_keys). Re-running with the same range is a no-op
    rather than an error, because period generation is something an
    administrator will do before each pay run and "already there" is success.

    Rows are inserted inside a per-row SAVEPOINT. A concurrent generator
    hitting the same (schedule_id, period_key) surfaces as IntegrityError on
    that one row and is recorded as skipped; the rest of the batch still
    commits. Without the savepoint a single collision would abort every insert
    in the transaction and the caller would see nothing created.
    """
    if end < start:
        raise AppError("invalid_range", "end_date must be on or after start_date", 422)

    if not schedule.is_active:
        raise AppError(
            "schedule_inactive",
            f"Payroll schedule {schedule.code!r} is inactive",
            409,
        )

    if schedule.frequency not in SUPPORTED_FREQUENCIES:
        raise AppError(
            "unsupported_frequency",
            f"Period generation does not yet support {schedule.frequency!r} "
            f"cadences (supported: {', '.join(SUPPORTED_FREQUENCIES)})",
            422,
        )

    already = set(
        db.scalars(
            select(PayPeriod.period_key).where(
                PayPeriod.schedule_id == schedule.id,
                PayPeriod.period_key.in_(
                    [period_key_for(f) for f, _ in iter_months(start, end)]
                ),
            )
        ).all()
    )

    created: list[PayPeriod] = []
    skipped: list[str] = []

    for first, last in iter_months(start, end):
        key = period_key_for(first)
        if key in already:
            skipped.append(key)
            continue

        period = PayPeriod(
            id=uuid.uuid4(),
            period_key=key,
            schedule_id=schedule.id,
            start_date=first,
            end_date=last,
            pay_date=pay_date_for(last),
            status="open",
            cutoff_at=cutoff_for(last),
        )
        try:
            with db.begin_nested():
                db.add(period)
                db.flush()
        except IntegrityError:
            # Discard explicitly: begin_nested() restores the session snapshot,
            # but a flushed-then-failed instance can remain queued and be
            # re-flushed by the next iteration.
            db.expunge(period)
            skipped.append(key)
            continue
        created.append(period)
        already.add(key)

    return created, skipped