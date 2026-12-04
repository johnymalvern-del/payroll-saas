"""PayPeriod status constraint tests (Bundle G).

Before ten_0039_period_status, pay_period.status was String(20) NOT NULL with no
allowed-value constraint. A typo -- 'lockd' for 'locked' -- was accepted by the
database, and then:

  * payroll_period_guard:88 (`if period.status != "locked"`) refused every
    adjustment on that period forever, and
  * payroll_runner:1642 (`if pay_period.status == "locked"`) did NOT refuse
    finalise,

so the period was permanently unadjustable and still finalisable. A double pay
run reachable from one typo. These tests pin the constraint that closes it.

Fixtures are declared here rather than inherited: tests/tenancy/conftest.py is a
sibling directory and pytest only injects fixtures from ancestors.
"""
from __future__ import annotations

import uuid
from collections.abc import Iterator
from dataclasses import dataclass

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.security import hash_password
from app.db.tenant.models.pay import PayPeriod
from app.db.tenant.session import get_tenant_engine

ALLOWED = ("open", "locked", "closed")
CONSTRAINT_NAME = "ck_pay_period_status"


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

    slug = f"pstat-{uuid.uuid4().hex[:10]}"
    result = provision_tenant(
        slug=slug,
        name="Period Status Test Co",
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


def _mk_period(db: Session, *, key: str, status: str) -> PayPeriod:
    p = PayPeriod(
        id=uuid.uuid4(),
        period_key=key,
        start_date=__import__("datetime").date(2027, 1, 1),
        end_date=__import__("datetime").date(2027, 1, 31),
        pay_date=__import__("datetime").date(2027, 2, 5),
        status=status,
        cutoff_at=__import__("datetime").datetime(
            2027, 1, 31, 23, 59, tzinfo=__import__("datetime").timezone.utc
        ),
    )
    db.add(p)
    db.commit()
    return p


# ---------------------------------------------------------------------------
# Schema agreement between model and database
# ---------------------------------------------------------------------------


def test_model_declares_the_check_constraint():
    """If the model omitted it, autogenerate would propose dropping it and a
    fresh provision would create a table without the guard."""
    names = {getattr(c, "name", None) for c in PayPeriod.__table_args__}
    assert CONSTRAINT_NAME in names, names


def test_database_has_the_check_constraint(db):
    defn = db.execute(
        text(
            "select pg_get_constraintdef(oid) from pg_constraint "
            "where conname = :n and conrelid = 'pay_period'::regclass"
        ),
        {"n": CONSTRAINT_NAME},
    ).scalar()
    assert defn is not None, "ck_pay_period_status missing from the database"
    for value in ALLOWED:
        assert value in defn, (value, defn)


# ---------------------------------------------------------------------------
# The guard itself
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("status", ALLOWED)
def test_each_allowed_status_is_accepted(db, status):
    p = _mk_period(db, key=f"S-{status}", status=status)
    assert p.status == status


@pytest.mark.parametrize("bad", ["lockd", "Open", "OPEN", "finalised", "", "open "])
def test_invalid_status_rejected_on_insert(db, bad):
    """These are the strings a typo or a case mismatch produces. Each must fail
    at the database, not silently become an unadjustable period."""
    with pytest.raises(IntegrityError):
        _mk_period(db, key="BAD", status=bad)
    db.rollback()
    assert db.execute(text("select count(*) from pay_period")).scalar() == 0


def test_invalid_status_rejected_on_update(db):
    """The constraint is not just an insert guard -- flipping a good period to a
    bad value must also fail."""
    p = _mk_period(db, key="UPD", status="open")
    with pytest.raises(IntegrityError):
        db.execute(
            text("update pay_period set status = 'lockd' where id = :i"),
            {"i": str(p.id)},
        )
    db.rollback()

    still = db.execute(
        text("select status from pay_period where id = :i"), {"i": str(p.id)}
    ).scalar()
    assert still == "open", still


def test_typod_status_cannot_masquerade_as_locked(db):
    """The specific failure this bundle exists to prevent: a period written with
    a near-miss status must not exist at all, so no later code can read it as
    "not locked" and finalise the period twice."""
    with pytest.raises(IntegrityError):
        _mk_period(db, key="TYPO", status="lokced")
    db.rollback()

    rows = db.execute(
        text("select period_key, status from pay_period")
    ).all()
    assert rows == [], rows


def test_null_status_rejected(db):
    """NOT NULL is a column rule, not a CHECK rule.

    The ORM omits attributes set to None from an INSERT so column defaults can
    apply, so PayPeriod(status=None) becomes 'open' rather than NULL. That is
    correct ORM behaviour and exactly why this has to use raw SQL to test the
    column rule itself."""
    sql = (
        "insert into pay_period (id, period_key, schedule_id, start_date, "
        "end_date, pay_date, status, cutoff_at) values "
        "(:i, 'NULLS', "
        "(select id from payroll_schedule where code = 'MONTHLY'), "
        "'2027-01-01', '2027-01-31', '2027-02-05', null, "
        "'2027-01-31T23:59:00+00:00')"
    )
    with pytest.raises(IntegrityError):
        db.execute(text(sql), {"i": str(uuid.uuid4())})
    db.rollback()

