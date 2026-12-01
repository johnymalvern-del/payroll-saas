"""M6: biometric clocking refuses anything that is not a genuine 1:1 match.

Every test asserts two things: the refusal code, and that no punch row exists.
The second is the security property -- an exception is useless if a punch was
written first.

Employee A / employee B is the case the specification names explicitly: B enters
A's employee number and presents B's face. The comparison is 1:1 against A's
enrolment, so it must fail, and it must report a mismatch rather than naming B.
There is no 1:N identification and these tests pin that.
"""
from __future__ import annotations

import base64
import secrets
import uuid
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.v1.biometric_consent import KEY_VERSION
from app.api.v1.device_auth import hash_device_key
from app.core.security import hash_password
from app.core.tenant_routing import load_tenant_context
from app.core.template_crypto import TemplateCrypto
from app.db.tenant.models.attendance import CountryCalendar, Punch
from app.db.tenant.models.devices import Device
from app.db.tenant.models.organisation import Branch, Site
from app.db.tenant.models.people import (
    BiometricConsent,
    BiometricEnrolment,
    BiometricVerification,
    Employee,
)
from app.db.tenant.session import get_tenant_engine
from app.services.biometric_provider import FakeProvider, reset_provider, set_provider

FACE_A = bytes(range(256)) + b"employee-A-face"
FACE_B = bytes(range(1, 256)) + b"employee-B-face"


@dataclass
class _Tenant:
    slug: str
    tenant_db_name: str
    subscriber_id: uuid.UUID


@pytest.fixture()
def tenant() -> Iterator[_Tenant]:
    from app.db.control.models import Subscriber
    from app.db.control.session import control_session
    from app.services.provisioning import (
        _drop_tenant_database,
        _tenant_db_name,
        provision_tenant,
    )

    slug = f"m6-{uuid.uuid4().hex[:10]}"
    result = provision_tenant(
        slug=slug,
        name="M6 Test Co",
        admin_username="admin",
        admin_password_hash=hash_password("TestPassword123!"),
    )
    db_name = _tenant_db_name(slug)
    try:
        yield _Tenant(slug=result.slug, tenant_db_name=result.tenant_db_name,
                      subscriber_id=result.subscriber_id)
    finally:
        try:
            _drop_tenant_database(db_name)
        except Exception:
            pass
        with control_session() as session:
            row = session.query(Subscriber).filter(Subscriber.slug == slug).one_or_none()
            if row is not None:
                session.delete(row)


@pytest.fixture()
def db(tenant):
    s = Session(get_tenant_engine(tenant.tenant_db_name))
    try:
        yield s
    finally:
        s.close()


@pytest.fixture()
def crypto(tenant):
    return load_tenant_context(tenant.slug).crypto


@pytest.fixture(autouse=True)
def _reset():
    yield
    reset_provider()


@pytest.fixture()
def env(api_client, db, tenant):
    year = datetime.now(timezone.utc).year
    for y in (year, year - 1):
        db.add(CountryCalendar(country_code="ZA", holiday_date=date(y, 1, 1),
                               name="New Year", source_ref="test"))
    db.commit()

    branch = Branch(name=f"B-{uuid.uuid4().hex[:6]}", code=f"B-{uuid.uuid4().hex[:6]}",
                    is_active=True, row_version=1)
    db.add(branch)
    db.commit()
    site = Site(branch_id=branch.id, name="S", code=f"S-{uuid.uuid4().hex[:6]}",
                site_type="site", timezone="Africa/Johannesburg", is_active=True,
                row_version=1)
    db.add(site)
    db.commit()

    raw = secrets.token_hex(32)
    dev = Device(site_id=site.id, name=f"D-{uuid.uuid4().hex[:6]}",
                 device_type="usb_fingerprint", api_key_hash=hash_device_key(raw),
                 status="active", allows_code_only=False, require_photo_for_code=False,
                 pending_punch_count=0, row_version=1)
    db.add(dev)
    db.commit()

    def mkemp(code: str) -> Employee:
        e = Employee(employee_code=code, first_name=code, last_name="T",
                     hire_date=date(2024, 1, 1), status="active", site_id=site.id,
                     employee_type="hourly", pay_basis="hourly",
                     pay_frequency="monthly", row_version=1)
        db.add(e)
        db.commit()
        return e

    a = mkemp(f"A-{uuid.uuid4().hex[:5]}")
    b = mkemp(f"B-{uuid.uuid4().hex[:5]}")

    con = BiometricConsent(employee_id=a.id, consent_text_version="v1", method="digital")
    db.add(con)
    db.commit()

    return api_client, tenant, raw, a, b, con


def _enrol(db, crypto, employee, consent, template=FACE_A):
    db.add(BiometricEnrolment(
        employee_id=employee.id, method="face",
        template_encrypted=TemplateCrypto(crypto, key_version=KEY_VERSION)
        .encrypt_template(template),
        vendor="fake", template_version="fake-v1", consent_id=consent.id,
    ))
    db.commit()


def _body(employee_id, probe: bytes | None, **over):
    now = datetime.now(timezone.utc)
    b = {
        "client_punch_id": str(uuid.uuid4()),
        "employee_id": str(employee_id),
        "device_time": (now - timedelta(minutes=5)).isoformat(),
        "device_now_at_send": now.isoformat(),
        "method": "face",
        "raw_payload": {},
    }
    if probe is not None:
        b["probe_template_base64"] = base64.b64encode(probe).decode()
    b.update(over)
    return b


def _post(client, slug, key, body):
    return client.post("/api/v1/punches",
                       headers={"X-Tenant-Slug": slug, "X-Device-Key": key},
                       json=body)


def _no_punch(db, employee_id) -> bool:
    return db.scalar(select(Punch).where(Punch.employee_id == employee_id)) is None


def test_matching_face_creates_a_punch(env, db, crypto):
    """Control case: the gate must not block a genuine match."""
    client, tenant, key, a, _b, con = env
    set_provider(FakeProvider())
    _enrol(db, crypto, a, con)

    r = _post(client, tenant.slug, key, _body(a.id, FACE_A))

    assert r.status_code == 201, r.text
    assert r.json()["status"] == "accepted"


def test_other_employees_face_is_refused(env, db, crypto):
    """B presents B's face against A's employee number.

    The comparison is 1:1 against A's enrolment, so it must fail. The response
    must not name B -- there is no 1:N identification.
    """
    client, tenant, key, a, b, con = env
    set_provider(FakeProvider())
    _enrol(db, crypto, a, con)

    r = _post(client, tenant.slug, key, _body(a.id, FACE_B))

    assert r.status_code == 403, r.text
    err = r.json()["error"]
    assert err["code"] == "biometric_no_match"
    assert b.employee_code not in r.text
    assert _no_punch(db, a.id)


def test_no_enrolment_is_refused(env, db):
    client, tenant, key, a, _b, _con = env
    set_provider(FakeProvider())

    r = _post(client, tenant.slug, key, _body(a.id, FACE_A))

    assert r.status_code == 403
    assert r.json()["error"]["code"] == "biometric_not_enrolled"
    assert _no_punch(db, a.id)


def test_revoked_enrolment_is_refused(env, db, crypto):
    client, tenant, key, a, _b, con = env
    set_provider(FakeProvider())
    _enrol(db, crypto, a, con)
    row = db.scalar(select(BiometricEnrolment))
    row.revoked_at = datetime.now(timezone.utc)
    db.commit()

    r = _post(client, tenant.slug, key, _body(a.id, FACE_A))

    assert r.status_code == 403
    assert r.json()["error"]["code"] == "biometric_not_enrolled"
    assert _no_punch(db, a.id)


def test_withdrawn_consent_is_refused(env, db, crypto):
    client, tenant, key, a, _b, con = env
    set_provider(FakeProvider())
    _enrol(db, crypto, a, con)
    con.withdrawn_at = datetime.now(timezone.utc)
    db.commit()

    r = _post(client, tenant.slug, key, _body(a.id, FACE_A))

    assert r.status_code == 403
    assert r.json()["error"]["code"] == "biometric_consent_missing"
    assert _no_punch(db, a.id)


def test_absent_probe_is_refused(env, db, crypto):
    """Omitting the probe must not skip verification."""
    client, tenant, key, a, _b, con = env
    set_provider(FakeProvider())
    _enrol(db, crypto, a, con)

    r = _post(client, tenant.slug, key, _body(a.id, None))

    assert r.status_code == 403
    assert r.json()["error"]["code"] == "biometric_unavailable"
    assert _no_punch(db, a.id)


def test_forged_liveness_is_ignored(env, db, crypto):
    """A client claiming liveness must not pass a mismatched face."""
    client, tenant, key, a, _b, con = env
    set_provider(FakeProvider())
    _enrol(db, crypto, a, con)

    r = _post(client, tenant.slug, key,
              _body(a.id, FACE_B, liveness_passed=True, match_score="99"))

    assert r.status_code == 403
    assert r.json()["error"]["code"] == "biometric_no_match"
    assert _no_punch(db, a.id)


def test_refusal_records_a_verification_row(env, db, crypto):
    """Evidence survives the unwound punch transaction."""
    client, tenant, key, a, _b, con = env
    set_provider(FakeProvider())
    _enrol(db, crypto, a, con)

    _post(client, tenant.slug, key, _body(a.id, FACE_B))

    db.expire_all()
    rows = list(db.scalars(select(BiometricVerification)).all())
    assert len(rows) == 1
    assert rows[0].verdict == "below_threshold"
    assert rows[0].failure_category
    assert rows[0].method == "face"


def test_verification_row_holds_no_template(env, db, crypto):
    client, tenant, key, a, _b, con = env
    set_provider(FakeProvider())
    _enrol(db, crypto, a, con)

    _post(client, tenant.slug, key, _body(a.id, FACE_A))

    db.expire_all()
    row = db.scalar(select(BiometricVerification))
    blob = " ".join(str(v) for v in vars(row).values() if isinstance(v, str))
    assert base64.b64encode(FACE_A).decode() not in blob


def test_clock_out_also_requires_verification(env, db, crypto):
    """The second punch of a day is not authorised by the first."""
    client, tenant, key, a, _b, con = env
    set_provider(FakeProvider())
    _enrol(db, crypto, a, con)

    first = _post(client, tenant.slug, key, _body(a.id, FACE_A))
    assert first.status_code == 201, first.text

    second = _post(client, tenant.slug, key, _body(a.id, FACE_B))

    assert second.status_code == 403
    assert second.json()["error"]["code"] == "biometric_no_match"
    count = len(list(db.scalars(select(Punch).where(Punch.employee_id == a.id)).all()))
    assert count == 1, "only the verified punch exists"


def test_pin_still_works_after_a_refusal(env, db, crypto):
    """The fallback must remain open -- that is what stops this being unpaid."""
    from app.core.security import hash_password as hp

    client, tenant, key, a, _b, con = env
    set_provider(FakeProvider())
    _enrol(db, crypto, a, con)

    failed = _post(client, tenant.slug, key, _body(a.id, FACE_B))
    assert failed.status_code == 403

    a.pin_hash = hp("123456")
    db.commit()

    ok = _post(client, tenant.slug, key,
               {"client_punch_id": str(uuid.uuid4()), "employee_id": str(a.id),
                "device_time": datetime.now(timezone.utc).isoformat(),
                "device_now_at_send": datetime.now(timezone.utc).isoformat(),
                "method": "pin", "pin": "123456", "raw_payload": {}})

    assert ok.status_code == 201, ok.text
    assert ok.json()["flags"] != ["biometric_no_match"]