"""Payroll schedule tests (Bundle E).

Covers the structural change ten_0038_payroll_schedule makes: pay_period is
unique on (schedule_id, period_key) rather than period_key alone, and
schedule_id is NOT NULL with a server default pointing at the seeded MONTHLY
row.

The second test is the reason the bundle exists. Before ten_0038 the insert it
performs raised UniqueViolation, so weekly and monthly cadences could never
both hold a period for the same calendar month.

Fixtures are declared here rather than inherited: tests/tenancy/conftest.py is
a sibling directory and pytest only injects fixtures from ancestors.
"""
from __future__ import annotations

import uuid
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import date, datetime, timezone

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.security import hash_password
from app.db.tenant.models.pay import PayPeriod, PayrollSchedule
from app.db.tenant.session import get_tenant_engine

# Mirrors DEFAULT_SCHEDULE_ID in ten_0038_payroll_schedule.
DEFAULT_SCHEDULE_ID = uuid.UUID("00000000-0000-4000-8000-00000000e001")


@dataclass
class _DisposableTenant:
    slug: str
    tenant_db_name: str
    subscriber_id: uuid.UUID


@pytest.fixture()
def disposable_tenant() -> Iterator[_DisposableTenant]:
    from app.db.control.models import Subscriber
    from app.db.control.session import control_session
    from app.services.provisioning import (
        _drop_tenant_database,
        _tenant_db_name,
        provision_tenant,
    )

    slug = f"schdl-{uuid.uuid4().hex[:10]}"
    result = provision_tenant(
        slug=slug,
        name="Schedule Test Co",
        admin_username="admin",
        admin_password_hash=hash_password("TestPassword123!"),
    )
    db_name = _tenant_db_name(slug)
    try:
        yield _DisposableTenant(
            slug=result.slug,
            tenant_db_name=result.tenant_db_name,
            subscriber_id=result.subscriber_id,
        )
    finally:
        try:
            _drop_tenant_database(db_name)
        except Exception:
            pass
        with control_session() as session:
            row = (
                session.query(Subscriber)
                .filter(Subscriber.slug == slug)
                .one_or_none()
            )
            if row is not None:
                session.delete(row)


@pytest.fixture()
def db(disposable_tenant: _DisposableTenant) -> Iterator[Session]:
    engine = get_tenant_engine(disposable_tenant.tenant_db_name)
    s = Session(engine)
    try:
        yield s
    finally:
        s.close()


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _period(key: str, schedule_id: uuid.UUID | None = None) -> PayPeriod:
    kwargs = dict(
        period_key=key,
        start_date=date(2026, 11, 1),
        end_date=date(2026, 11, 30),
        pay_date=date(2026, 11, 25),
        cutoff_at=datetime(2026, 11, 20, tzinfo=timezone.utc),
    )
    if schedule_id is not None:
        kwargs["schedule_id"] = schedule_id
    return PayPeriod(**kwargs)


def _mk_schedule(session: Session, *, code: str, frequency: str) -> PayrollSchedule:
    s = PayrollSchedule(
        code=code, name=code.title(), frequency=frequency, is_active=True
    )
    session.add(s)
    session.commit()
    return s


# ---------------------------------------------------------------------------
# Seeded schedule
# ---------------------------------------------------------------------------


def test_seeded_monthly_schedule_exists(db):
    """The migration seeds exactly one row, and pay_period's default refers to
    its id. If this row were missing, every insert omitting schedule_id would
    fail with a foreign key violation."""
    row = db.get(PayrollSchedule, DEFAULT_SCHEDULE_ID)
    assert row is not None, "seeded MONTHLY schedule missing"
    assert row.code == "MONTHLY"
    assert row.frequency == "monthly"
    assert row.is_active is True


def test_schedule_code_is_unique(db):
    _mk_schedule(db, code="WEEKLY", frequency="weekly")
    with pytest.raises(IntegrityError):
        _mk_schedule(db, code="WEEKLY", frequency="weekly")
    db.rollback()


# ---------------------------------------------------------------------------
# The point of the bundle
# ---------------------------------------------------------------------------


def test_two_schedules_may_share_a_period_key(db):
    """Was a UniqueViolation before ten_0038.

    A weekly and a monthly cadence can both hold a period keyed 2026_11,
    because a period key is only meaningful within its schedule.
    """
    weekly = _mk_schedule(db, code="WEEKLY", frequency="weekly")

    db.add(_period("2026_11"))
    db.flush()
    db.add(_period("2026_11", schedule_id=weekly.id))
    db.commit()

    keys = db.execute(
        text(
            "select period_key, schedule_id from pay_period "
            "where period_key = '2026_11' order by schedule_id"
        )
    ).all()
    assert len(keys) == 2, keys
    assert {r[1] for r in keys} == {DEFAULT_SCHEDULE_ID, weekly.id}


def test_same_schedule_same_period_key_rejected(db):
    """The guard still works within a schedule -- this is what stops a tenant
    opening November twice on the same cadence."""
    schedule_id = _mk_schedule(db, code="WEEKLY", frequency="weekly").id

    db.add(_period("2026_11", schedule_id=schedule_id))
    db.commit()

    db.add(_period("2026_11", schedule_id=schedule_id))
    with pytest.raises(IntegrityError):
        db.commit()
    db.rollback()


# ---------------------------------------------------------------------------
# Server default
# ---------------------------------------------------------------------------


def test_period_without_schedule_lands_on_monthly(db):
    """The many call sites that build PayPeriod without naming a schedule keep
    their previous meaning rather than failing."""
    p = _period("2026_12")
    db.add(p)
    db.commit()
    db.refresh(p)
    assert p.schedule_id == DEFAULT_SCHEDULE_ID


def test_schedule_id_is_not_nullable(db):
    """A nullable column would void the uniqueness guard: Postgres treats every
    NULL as distinct inside a unique constraint."""
    nullable = db.execute(
        text(
            "select is_nullable from information_schema.columns "
            "where table_name = 'pay_period' and column_name = 'schedule_id'"
        )
    ).scalar()
    assert nullable == "NO"


# ---------------------------------------------------------------------------
# Referential integrity
# ---------------------------------------------------------------------------


def test_deleting_schedule_with_periods_refused(db):
    """ON DELETE RESTRICT, matching pay_period's own FKs. A schedule that owns
    payroll periods must not vanish."""
    weekly = _mk_schedule(db, code="WEEKLY", frequency="weekly")
    db.add(_period("2026_11", schedule_id=weekly.id))
    db.commit()

    with pytest.raises(IntegrityError):
        db.execute(
            text("delete from payroll_schedule where id = :i"), {"i": weekly.id}
        )
    db.rollback()

    assert db.get(PayrollSchedule, weekly.id) is not None