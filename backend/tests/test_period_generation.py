"""Period generation tests (Bundle F).

Two halves. The first exercises the pure date arithmetic directly, because that
is where a silent error would do the most damage: a wrong pay_date or cutoff is
written into payroll history and never surfaces as a failure. The second goes
through the API to prove the route wires it up and that generation is
idempotent.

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
from sqlalchemy.orm import Session

from app.core.security import hash_password
from app.db.tenant.models.pay import PayrollSchedule
from app.db.tenant.session import get_tenant_engine
from app.services.payroll_schedule_service import (
    CUTOFF_HOUR,
    CUTOFF_MINUTE,
    PAY_DATE_OFFSET_DAYS,
    cutoff_for,
    iter_months,
    month_bounds,
    pay_date_for,
    period_key_for,
)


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

    slug = f"genpr-{uuid.uuid4().hex[:10]}"
    result = provision_tenant(
        slug=slug,
        name="Generation Test Co",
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
def api(api_client: TestClient, disposable_tenant: _DisposableTenant):
    return api_client, disposable_tenant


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


def _login(client: TestClient, slug: str, username: str, password: str) -> str:
    r = client.post(
        "/api/v1/auth/login",
        headers={"X-Tenant-Slug": slug},
        json={"identifier": username, "password": password},
    )
    assert r.status_code == 200, r.text
    token = r.json().get("access_token")
    assert token, r.text
    return token


def _auth(token: str, slug: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}", "X-Tenant-Slug": slug}


def _admin_token(client: TestClient, slug: str) -> str:
    token = _login(client, slug, "admin", "TestPassword123!")
    r = client.post(
        "/api/v1/auth/change-password",
        headers={**_auth(token, slug), "Content-Type": "application/json"},
        json={
            "current_password": "TestPassword123!",
            "new_password": "PostChange123!",
        },
    )
    assert r.status_code in (200, 204), r.text
    return _login(client, slug, "admin", "PostChange123!")


def _mk_user(db: Session, *, username: str, role: str, password: str) -> None:
    from app.db.tenant.models.people import User

    db.add(
        User(
            username=username,
            password_hash=hash_password(password),
            role=role,
            is_active=True,
            must_change_password=False,
            employee_id=None,
        )
    )
    db.commit()


def _monthly_id(db: Session) -> uuid.UUID:
    return db.scalar(
        text("select id from payroll_schedule where code = 'MONTHLY'")
    )


def _mk_schedule(db: Session, *, code: str, frequency: str) -> uuid.UUID:
    sid = uuid.uuid4()
    db.add(
        PayrollSchedule(
            id=sid, code=code, name=code.title(), frequency=frequency,
            is_active=True, row_version=1,
        )
    )
    db.commit()
    return sid


# ---------------------------------------------------------------------------
# Pure arithmetic
# ---------------------------------------------------------------------------


def test_month_bounds_mid_month():
    assert month_bounds(date(2026, 11, 15)) == (date(2026, 11, 1), date(2026, 11, 30))


def test_month_bounds_february_non_leap():
    assert month_bounds(date(2027, 2, 3)) == (date(2027, 2, 1), date(2027, 2, 28))


def test_month_bounds_february_leap():
    assert month_bounds(date(2028, 2, 3)) == (date(2028, 2, 1), date(2028, 2, 29))


def test_month_bounds_december_does_not_overflow_year():
    assert month_bounds(date(2026, 12, 20)) == (
        date(2026, 12, 1),
        date(2026, 12, 31),
    )


def test_iter_months_crosses_year_boundary():
    months = list(iter_months(date(2026, 11, 15), date(2027, 2, 2)))
    assert len(months) == 4, months
    assert months[0][0] == date(2026, 11, 1)
    assert months[-1][1] == date(2027, 2, 28)


def test_iter_months_whole_month_is_one_period():
    """A range that starts and ends inside the same month yields one period,
    not zero and not two."""
    assert len(list(iter_months(date(2026, 11, 3), date(2026, 11, 9)))) == 1


def test_period_key_format_matches_existing_rows():
    """Live tenant data keys periods with an underscore ('2026_11'). If this
    changed to a hyphen the generator would create a second November alongside
    the existing one rather than recognising it."""
    assert period_key_for(date(2026, 11, 1)) == "2026_11"
    assert period_key_for(date(2027, 1, 1)) == "2027_01"


def test_cutoff_is_2359_utc_on_end_date():
    got = cutoff_for(date(2026, 11, 30))
    assert got == datetime(
        2026, 11, 30, CUTOFF_HOUR, CUTOFF_MINUTE, tzinfo=timezone.utc
    )
    assert got.tzinfo is not None
    assert got.utcoffset().total_seconds() == 0


def test_pay_date_is_end_plus_offset():
    assert pay_date_for(date(2026, 11, 30)) == date(2026, 12, 5)
    assert PAY_DATE_OFFSET_DAYS == 5


# ---------------------------------------------------------------------------
# Through the API
# ---------------------------------------------------------------------------


def test_generate_requires_auth(api):
    client, tenant = api
    r = client.post(
        "/api/v1/payroll/pay-periods/generate",
        headers={"X-Tenant-Slug": tenant.slug},
        json={
            "schedule_id": str(uuid.uuid4()),
            "start_date": "2027-01-01",
            "end_date": "2027-03-31",
        },
    )
    assert r.status_code == 401, r.text


def test_generate_forbidden_for_auditor(api, db):
    client, tenant = api
    _mk_user(db, username="aud1", role="auditor", password="Auditor123!")
    token = _login(client, tenant.slug, "aud1", "Auditor123!")
    r = client.post(
        "/api/v1/payroll/pay-periods/generate",
        headers=_auth(token, tenant.slug),
        json={
            "schedule_id": str(_monthly_id(db)),
            "start_date": "2027-01-01",
            "end_date": "2027-01-31",
        },
    )
    assert r.status_code == 403, r.text


def test_generate_creates_one_period_per_month(api, db):
    client, tenant = api
    token = _admin_token(client, tenant.slug)
    sid = _monthly_id(db)

    r = client.post(
        "/api/v1/payroll/pay-periods/generate",
        headers=_auth(token, tenant.slug),
        json={
            "schedule_id": str(sid),
            "start_date": "2027-01-01",
            "end_date": "2027-03-31",
        },
    )
    assert r.status_code == 201, r.text
    body = r.json()
    created = body["created"]
    assert len(created) == 3, body
    assert body["skipped_period_keys"] == []

    keys = [p["period_key"] for p in created]
    assert keys == ["2027_01", "2027_02", "2027_03"], keys

    jan = next(p for p in created if p["period_key"] == "2027_01")
    assert jan["start_date"] == "2027-01-01"
    assert jan["end_date"] == "2027-01-31"
    assert jan["pay_date"] == "2027-02-05"
    assert jan["status"] == "open"
    assert jan["schedule_id"] == str(sid)
    assert jan["cutoff_at"].startswith("2027-01-31T23:59:00")

    feb = next(p for p in created if p["period_key"] == "2027_02")
    assert feb["end_date"] == "2027-02-28"


def test_generate_is_idempotent(api, db):
    client, tenant = api
    token = _admin_token(client, tenant.slug)
    payload = {
        "schedule_id": str(_monthly_id(db)),
        "start_date": "2027-01-01",
        "end_date": "2027-02-28",
    }

    first = client.post(
        "/api/v1/payroll/pay-periods/generate",
        headers=_auth(token, tenant.slug),
        json=payload,
    )
    assert first.status_code == 201, first.text
    assert len(first.json()["created"]) == 2

    second = client.post(
        "/api/v1/payroll/pay-periods/generate",
        headers=_auth(token, tenant.slug),
        json=payload,
    )
    assert second.status_code == 201, second.text
    body = second.json()
    assert body["created"] == []
    assert body["skipped_period_keys"] == ["2027_01", "2027_02"]

    total = db.scalar(text("select count(*) from pay_period"))
    assert total == 2, total


def test_generate_partial_overlap_creates_only_missing(api, db):
    """The batch must not roll back because some periods already exist."""
    client, tenant = api
    token = _admin_token(client, tenant.slug)
    sid = _monthly_id(db)

    client.post(
        "/api/v1/payroll/pay-periods/generate",
        headers=_auth(token, tenant.slug),
        json={
            "schedule_id": str(sid),
            "start_date": "2027-01-01",
            "end_date": "2027-02-28",
        },
    )
    r = client.post(
        "/api/v1/payroll/pay-periods/generate",
        headers=_auth(token, tenant.slug),
        json={
            "schedule_id": str(sid),
            "start_date": "2027-02-01",
            "end_date": "2027-04-30",
        },
    )
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["skipped_period_keys"] == ["2027_02"]
    assert [p["period_key"] for p in body["created"]] == ["2027_03", "2027_04"]


def test_generate_same_months_on_second_schedule(api, db):
    """The point of ten_0038: two cadences may both hold 2027_01."""
    client, tenant = api
    token = _admin_token(client, tenant.slug)
    monthly = _monthly_id(db)
    weekly = _mk_schedule(db, code="WEEKLY", frequency="weekly")
    # Generation only supports monthly, so seed the weekly row directly to prove
    # the constraint permits it. The API path for weekly lands in a later bundle.
    db.execute(
        text(
            "insert into pay_period (id, period_key, schedule_id, start_date, "
            "end_date, pay_date, cutoff_at) values "
            "(:i, '2027_01', :s, '2027-01-01', '2027-01-31', '2027-02-05', "
            "'2027-01-31T23:59:00+00:00')"
        ),
        {"i": str(uuid.uuid4()), "s": str(weekly)},
    )
    db.commit()

    r = client.post(
        "/api/v1/payroll/pay-periods/generate",
        headers=_auth(token, tenant.slug),
        json={
            "schedule_id": str(monthly),
            "start_date": "2027-01-01",
            "end_date": "2027-01-31",
        },
    )
    assert r.status_code == 201, r.text
    assert [p["period_key"] for p in r.json()["created"]] == ["2027_01"]

    rows = db.execute(
        text("select schedule_id from pay_period where period_key = '2027_01'")
    ).all()
    assert len(rows) == 2, rows


def test_generate_rejects_inverted_range(api, db):
    client, tenant = api
    token = _admin_token(client, tenant.slug)
    r = client.post(
        "/api/v1/payroll/pay-periods/generate",
        headers=_auth(token, tenant.slug),
        json={
            "schedule_id": str(_monthly_id(db)),
            "start_date": "2027-03-01",
            "end_date": "2027-01-31",
        },
    )
    assert r.status_code == 422, r.text
    assert r.json()["error"]["code"] == "invalid_range"


def test_generate_rejects_unknown_schedule(api):
    client, tenant = api
    token = _admin_token(client, tenant.slug)
    r = client.post(
        "/api/v1/payroll/pay-periods/generate",
        headers=_auth(token, tenant.slug),
        json={
            "schedule_id": str(uuid.uuid4()),
            "start_date": "2027-01-01",
            "end_date": "2027-01-31",
        },
    )
    assert r.status_code == 404, r.text
    assert r.json()["error"]["code"] == "schedule_not_found"


def test_generate_rejects_weekly_until_supported(api, db):
    """Refuses loudly rather than generating monthly periods on a weekly
    schedule, which would silently produce the wrong pay calendar."""
    client, tenant = api
    token = _admin_token(client, tenant.slug)
    weekly = _mk_schedule(db, code="WEEKLY", frequency="weekly")
    r = client.post(
        "/api/v1/payroll/pay-periods/generate",
        headers=_auth(token, tenant.slug),
        json={
            "schedule_id": str(weekly),
            "start_date": "2027-01-01",
            "end_date": "2027-01-31",
        },
    )
    assert r.status_code == 422, r.text
    assert r.json()["error"]["code"] == "unsupported_frequency"


def test_generate_rejects_inactive_schedule(api, db):
    client, tenant = api
    token = _admin_token(client, tenant.slug)
    sid = _mk_schedule(db, code="OLD", frequency="monthly")
    db.execute(
        text("update payroll_schedule set is_active = false where id = :i"),
        {"i": str(sid)},
    )
    db.commit()
    r = client.post(
        "/api/v1/payroll/pay-periods/generate",
        headers=_auth(token, tenant.slug),
        json={
            "schedule_id": str(sid),
            "start_date": "2027-01-01",
            "end_date": "2027-01-31",
        },
    )
    assert r.status_code == 409, r.text
    assert r.json()["error"]["code"] == "schedule_inactive"


# ---------------------------------------------------------------------------
# The create route, now scoped per schedule
# ---------------------------------------------------------------------------


def test_create_route_duplicate_check_is_per_schedule(api, db):
    """Before F this rejected a weekly period whose key already existed on the
    monthly schedule, even though the constraint permits it."""
    client, tenant = api
    token = _admin_token(client, tenant.slug)
    monthly = _monthly_id(db)
    weekly = _mk_schedule(db, code="WEEKLY", frequency="weekly")

    body = {
        "period_key": "2027_01",
        "start_date": "2027-01-01",
        "end_date": "2027-01-31",
        "pay_date": "2027-02-05",
        "cutoff_at": "2027-01-31T23:59:00+00:00",
    }
    first = client.post(
        "/api/v1/payroll/pay-periods",
        headers=_auth(token, tenant.slug),
        json={**body, "schedule_id": str(monthly)},
    )
    assert first.status_code == 201, first.text
    assert first.json()["schedule_id"] == str(monthly)

    second = client.post(
        "/api/v1/payroll/pay-periods",
        headers=_auth(token, tenant.slug),
        json={**body, "schedule_id": str(weekly)},
    )
    assert second.status_code == 201, second.text

    dup = client.post(
        "/api/v1/payroll/pay-periods",
        headers=_auth(token, tenant.slug),
        json={**body, "schedule_id": str(monthly)},
    )
    assert dup.status_code == 409, dup.text
    assert dup.json()["error"]["code"] == "period_key_taken"


def test_create_route_omitting_schedule_defaults_to_monthly(api, db):
    client, tenant = api
    token = _admin_token(client, tenant.slug)
    r = client.post(
        "/api/v1/payroll/pay-periods",
        headers=_auth(token, tenant.slug),
        json={
            "period_key": "2027_05",
            "start_date": "2027-05-01",
            "end_date": "2027-05-31",
            "pay_date": "2027-06-05",
            "cutoff_at": "2027-05-31T23:59:00+00:00",
        },
    )
    assert r.status_code == 201, r.text
    assert r.json()["schedule_id"] == str(_monthly_id(db))