"""Stage C/D/E coverage.

The scenarios from the specification that are not already covered by
test_biometric_enrolment.py, test_biometric_gate.py, test_biometric_verify.py
and test_punches.py.

What is NOT here, and why:

    Fingerprint enrolment and verification (#2, #6, #7, #8 in section 6)
    cannot be tested because there is no reader and no SDK. A test would have
    to fake a template through FakeProvider, which proves the plumbing but
    would appear in a results list as "fingerprint verification: passing" --
    a claim the system cannot support. Fingerprint reports not_configured and
    that state is asserted instead.

    Liveness (#10) is not implemented. A test asserting rejection cannot exist
    without inventing the thing under test.
"""
from __future__ import annotations

import base64
import secrets
import struct
import uuid
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.v1.biometric_consent import (
    KEY_VERSION,
    enrolment_enabled,
    revoke_modality,
)
from app.api.v1.biometric_status_schemas import RevokeModalityIn
from app.core.security import hash_password
from app.core.tenant_routing import load_tenant_context
from app.core.template_crypto import TemplateCrypto
from app.db.tenant.models.people import (
    BiometricConsent,
    BiometricEnrolment,
    Employee,
    User,
)
from app.db.tenant.session import get_tenant_engine
from app.services.biometric_provider import (
    FakeProvider,
    build_provider,
    reset_provider,
    set_provider,
)
from app.services.biometric_status import build_status

REFERENCE = bytes(range(256)) + b"enrolled-face"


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

    slug = f"stage-{uuid.uuid4().hex[:10]}"
    result = provision_tenant(
        slug=slug,
        name="Stage Test Co",
        admin_username="admin",
        admin_password_hash=hash_password("TestPassword123!"),
    )
    db_name = _tenant_db_name(slug)
    try:
        yield _Tenant(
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
            row = session.query(Subscriber).filter(Subscriber.slug == slug).one_or_none()
            if row is not None:
                session.delete(row)


@pytest.fixture()
def db(tenant):
    engine = get_tenant_engine(tenant.tenant_db_name)
    s = Session(engine)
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
def employee(db):
    e = Employee(
        employee_code=f"E-{uuid.uuid4().hex[:6]}",
        first_name="A",
        last_name="L",
        hire_date=date(2024, 1, 1),
        status="active",
        employee_type="hourly",
        pay_basis="hourly",
        pay_frequency="monthly",
        row_version=1,
    )
    db.add(e)
    db.commit()
    return e


@pytest.fixture()
def user(db):
    u = User(
        username=f"hr-{uuid.uuid4().hex[:8]}",
        password_hash="x",
        role="hr",
        is_active=True,
        must_change_password=False,
    )
    db.add(u)
    db.commit()
    return u


@pytest.fixture()
def consent(db, employee):
    c = BiometricConsent(
        employee_id=employee.id,
        consent_text_version="v1",
        method="digital",
    )
    db.add(c)
    db.commit()
    return c


def _enrol(db, crypto, employee, consent, modality, template=REFERENCE):
    stored = TemplateCrypto(crypto, key_version=KEY_VERSION).encrypt_template(template)
    row = BiometricEnrolment(
        employee_id=employee.id,
        method=modality,
        template_encrypted=stored,
        vendor="fake",
        template_version="fake-v1",
        consent_id=consent.id,
    )
    db.add(row)
    db.commit()
    return row


# ---------------------------------------------------------------------------
# Stage A: capabilities
# ---------------------------------------------------------------------------


def test_null_provider_reports_nothing_available():
    caps = build_provider(None).capabilities()
    assert caps.face is False
    assert caps.fingerprint is False
    assert caps.liveness is False


def test_face_provider_reports_face_only():
    caps = build_provider("face").capabilities()
    assert caps.face is True
    assert caps.fingerprint is False
    # No anti-spoofing exists: a photograph produces a valid embedding and
    # will match.
    assert caps.liveness is False


def test_fake_provider_capabilities_are_configurable():
    assert FakeProvider(fingerprint=True).capabilities().fingerprint is True


# ---------------------------------------------------------------------------
# Stage A: status reports both modalities independently
# ---------------------------------------------------------------------------


def test_status_reports_face_and_fingerprint_separately(
    db, crypto, employee, consent, tenant
):
    set_provider(FakeProvider(face=True, fingerprint=True))
    _enrol(db, crypto, employee, consent, "face", REFERENCE)
    _enrol(db, crypto, employee, consent, "fingerprint", REFERENCE + b"fp")

    st = build_status(db, employee, tenant.subscriber_id)

    assert st["face"] is not None
    assert st["fingerprint"] is not None
    assert st["has_consent"] is True


def test_status_reports_history_including_revoked(db, crypto, employee, consent, tenant):
    set_provider(FakeProvider())
    row = _enrol(db, crypto, employee, consent, "face")
    row.revoked_at = datetime.now(timezone.utc)
    db.commit()

    st = build_status(db, employee, tenant.subscriber_id)

    assert st["face"] is None, "a revoked row is not a live enrolment"
    assert len(st["history"]) == 1
    assert st["history"][0]["revoked_at"] is not None


def test_status_has_no_enrolment_when_none_exists(db, employee, consent, tenant):
    set_provider(FakeProvider())
    st = build_status(db, employee, tenant.subscriber_id)
    assert st["face"] is None
    assert st["fingerprint"] is None
    assert st["unavailable_reason"] == "no_enrolment"


def test_status_reports_no_consent_first(db, employee, tenant):
    set_provider(FakeProvider())
    st = build_status(db, employee, tenant.subscriber_id)
    assert st["has_consent"] is False
    assert st["unavailable_reason"] == "no_consent"


# ---------------------------------------------------------------------------
# Stage A: per-modality revoke
# ---------------------------------------------------------------------------


def test_revoking_face_leaves_fingerprint_usable(
    db, crypto, employee, consent, user
):
    set_provider(FakeProvider(face=True, fingerprint=True))
    _enrol(db, crypto, employee, consent, "face", REFERENCE)
    _enrol(db, crypto, employee, consent, "fingerprint", REFERENCE + b"fp")

    revoke_modality(
        employee_id=employee.id,
        payload=RevokeModalityIn(biometric_type="face"),
        db=db,
        user=user,
    )

    db.expire_all()
    live = list(
        db.scalars(
            select(BiometricEnrolment).where(
                BiometricEnrolment.employee_id == employee.id,
                BiometricEnrolment.revoked_at.is_(None),
            )
        ).all()
    )
    assert [r.method for r in live] == ["fingerprint"]


def test_revoking_a_modality_keeps_consent(db, crypto, employee, consent, user):
    """Distinct from withdrawal: consent stays, so re-enrolment needs no new consent."""
    from app.api.v1.biometric_consent import _active_consent

    set_provider(FakeProvider())
    _enrol(db, crypto, employee, consent, "face")

    revoke_modality(
        employee_id=employee.id,
        payload=RevokeModalityIn(biometric_type="face"),
        db=db,
        user=user,
    )

    db.expire_all()
    assert _active_consent(db, employee.id) is not None


def test_revoking_a_modality_that_is_not_enrolled_is_404(
    db, employee, consent, user
):
    from app.core.errors import AppError

    set_provider(FakeProvider())
    with pytest.raises(AppError) as exc:
        revoke_modality(
            employee_id=employee.id,
            payload=RevokeModalityIn(biometric_type="face"),
            db=db,
            user=user,
        )
    assert exc.value.code == "biometric_modality_not_enrolled"


def test_revoking_an_unknown_modality_is_400(db, employee, consent, user):
    from app.core.errors import AppError

    set_provider(FakeProvider())
    with pytest.raises(AppError) as exc:
        revoke_modality(
            employee_id=employee.id,
            payload=RevokeModalityIn(biometric_type="retina"),
            db=db,
            user=user,
        )
    assert exc.value.code == "biometric_type_invalid"


# ---------------------------------------------------------------------------
# Stage C: enrolment replace is per modality
# ---------------------------------------------------------------------------


def test_enrolling_a_second_modality_does_not_replace_the_first(
    db, crypto, employee, consent
):
    """An employee with a face who enrols a fingerprint must keep the face.

    The earlier implementation matched on employee alone and would have
    destroyed the face enrolment silently.
    """
    from app.api.v1.biometric_consent import _live_for

    set_provider(FakeProvider(face=True, fingerprint=True))
    _enrol(db, crypto, employee, consent, "face", REFERENCE)
    _enrol(db, crypto, employee, consent, "fingerprint", REFERENCE + b"fp")

    assert _live_for(db, employee.id, "face") is not None
    assert _live_for(db, employee.id, "fingerprint") is not None


# ---------------------------------------------------------------------------
# Stage D: last_verified_at
# ---------------------------------------------------------------------------


def test_last_verified_at_is_null_until_used(db, crypto, employee, consent):
    set_provider(FakeProvider())
    row = _enrol(db, crypto, employee, consent, "face")
    assert row.last_verified_at is None


def test_verification_carries_the_enrolment_id(db, crypto, employee, consent):
    from app.services.biometric_verify import BiometricVerdict, verify_biometric_punch

    set_provider(FakeProvider())
    row = _enrol(db, crypto, employee, consent, "face")

    result = verify_biometric_punch(
        db,
        employee_id=employee.id,
        biometric_type="face",
        probe_raw=REFERENCE,
        crypto=crypto,
    )

    assert result.verdict is BiometricVerdict.MATCHED
    assert result.enrolment_id == row.id


def test_failed_match_carries_no_enrolment_id(db, crypto, employee, consent):
    """A below-threshold attempt must not be recorded as a verification."""
    from app.services.biometric_verify import verify_biometric_punch

    set_provider(FakeProvider())
    _enrol(db, crypto, employee, consent, "face")

    result = verify_biometric_punch(
        db,
        employee_id=employee.id,
        biometric_type="face",
        probe_raw=REFERENCE + b"different",
        crypto=crypto,
    )

    assert result.enrolment_id is None


# ---------------------------------------------------------------------------
# Stage A/E: enrolment switch defaults closed
# ---------------------------------------------------------------------------


def test_switch_defaults_closed(monkeypatch):
    monkeypatch.delenv("BIOMETRIC_ENROLMENT_ENABLED", raising=False)
    assert enrolment_enabled() is False


@pytest.mark.parametrize("v", ["0", "false", "no", "off", "", "maybe"])
def test_switch_rejects_everything_but_explicit_truth(monkeypatch, v):
    monkeypatch.setenv("BIOMETRIC_ENROLMENT_ENABLED", v)
    assert enrolment_enabled() is False


@pytest.mark.parametrize("v", ["1", "true", "YES", "on"])
def test_switch_accepts_explicit_truth(monkeypatch, v):
    monkeypatch.setenv("BIOMETRIC_ENROLMENT_ENABLED", v)
    assert enrolment_enabled() is True


# ---------------------------------------------------------------------------
# Fingerprint is honestly unavailable, not silently broken
# ---------------------------------------------------------------------------


def test_fingerprint_capability_is_false_on_this_deployment():
    """No reader SDK exists. The UI must not offer fingerprint.

    A test that faked a fingerprint template would report fingerprint
    verification as passing, which is a claim this system cannot support.
    """
    assert build_provider("face").capabilities().fingerprint is False


def test_liveness_is_false_and_documented():
    """Asserted explicitly so nobody assumes a match proves presence."""
    assert build_provider("face").capabilities().liveness is False