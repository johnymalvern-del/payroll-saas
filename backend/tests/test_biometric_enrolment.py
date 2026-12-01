"""Biometric enrolment endpoint tests (privacy policy section 8).

These tests exist to prove two things that are easy to claim and hard to verify:

  1. Every refusal leaves no enrolment behind. The endpoint raising is not
     enough -- a future caller that catches the error and continues must fail
     this suite, which is why each refusal test asserts the table is empty.

  2. A stored template is encrypted, and the plaintext is not present in the
     column. test_stored_template_is_not_plaintext reads the raw column value
     rather than trusting that the code path looks right.

The three locks are tested independently so that each one is shown to be
sufficient by itself:

  BIOMETRIC_ENROLMENT_ENABLED   deployment switch, defaults to off
  approval record + document    evidence, in the control database
  installed provider            hardware/SDK

Any one of them closed must block a write. That matters because they fail for
different reasons and are fixed by different people.

Callers are invoked directly rather than over HTTP: the behaviour under test is
the sequence of checks and the row that results, not routing. The route listing
is verified separately.
"""
from __future__ import annotations

import base64
import uuid
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path

import pytest
from cryptography.fernet import Fernet
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.v1.biometric_consent import (
    KEY_VERSION,
    create_enrolment,
    enrolment_enabled,
    grant_consent,
)
from app.api.v1.biometric_consent_schemas import ConsentGrantIn
from app.api.v1.biometric_enrolment_schemas import EnrolmentCreateIn
from app.core.crypto import TenantCrypto
from app.core.errors import AppError
from app.core.security import hash_password
from app.core.template_crypto import TemplateCrypto
from app.db.control.models import BiometricApproval
from app.db.control.session import control_session
from app.db.tenant.models.people import BiometricConsent, BiometricEnrolment, Employee, User
from app.db.tenant.session import get_tenant_engine
from app.services import biometric_gate
from app.services.biometric_gate import sha256_file
from app.services.biometric_provider import FakeProvider, reset_provider, set_provider

DOC_BYTES = b"# Biometric approval\n\nstatus: approved\nsigned: counsel\n"
RAW_TEMPLATE = bytes(range(256)) + b"minutiae-payload"


@dataclass
class _Tenant:
    slug: str
    tenant_db_name: str
    subscriber_id: uuid.UUID
    crypto: TenantCrypto


@pytest.fixture()
def tenant() -> Iterator[_Tenant]:
    from app.db.control.models import Subscriber
    from app.services.provisioning import (
        _drop_tenant_database,
        _tenant_db_name,
        provision_tenant,
    )

    slug = f"enrol-{uuid.uuid4().hex[:10]}"
    result = provision_tenant(
        slug=slug,
        name="Enrol Test Co",
        admin_username="admin",
        admin_password_hash=hash_password("TestPassword123!"),
    )
    db_name = _tenant_db_name(slug)
    key = Fernet.generate_key()
    try:
        yield _Tenant(
            slug=result.slug,
            tenant_db_name=result.tenant_db_name,
            subscriber_id=result.subscriber_id,
            crypto=TenantCrypto(key),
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
def user(db):
    """A real User row: scope checks read the row, not a stub."""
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
def consent(db, employee, user):
    return grant_consent(
        employee_id=employee.id,
        payload=ConsentGrantIn(consent_text_version="v1", method="digital"),
        db=db,
        user=user,
    )


@pytest.fixture()
def signed_doc(tmp_path) -> Path:
    p = tmp_path / "approval.md"
    p.write_bytes(DOC_BYTES)
    return p


@pytest.fixture()
def approved(tenant, signed_doc, monkeypatch):
    """An approval row, the matching document, and the deployment switched on."""
    monkeypatch.setenv("BIOMETRIC_APPROVAL_DOCUMENT", str(signed_doc))
    with control_session() as session:
        session.query(BiometricApproval).filter(
            BiometricApproval.subscriber_id == tenant.subscriber_id
        ).delete()
        session.add(
            BiometricApproval(
                id=uuid.uuid4(),
                subscriber_id=tenant.subscriber_id,
                status="approved",
                biometric_type="fingerprint",
                approved_by_company="Company Signatory",
                approved_by_counsel="Counsel Signatory",
                signed_at=None,
                effective_from=date.today() - timedelta(days=1),
                effective_to=None,
                record_sha256=sha256_file(signed_doc),
                scope_employee_ids=None,
                scope_site_ids=None,
                retention_days=30,
                row_version=1,
            )
        )
        session.commit()
    monkeypatch.setenv("BIOMETRIC_ENROLMENT_ENABLED", "1")
    return tenant


def _payload(**overrides) -> EnrolmentCreateIn:
    body = {
        "biometric_type": "fingerprint",
        "template_base64": base64.b64encode(RAW_TEMPLATE).decode("ascii"),
        "vendor": "fake",
        "template_version": "fake-v1",
    }
    body.update(overrides)
    return EnrolmentCreateIn(**body)


def _enrol(db, tenant, employee, payload=None):
    return create_enrolment(
        employee_id=employee.id,
        payload=payload or _payload(),
        db=db,
        tenant=tenant,
        user=_user_holder["user"],
    )


_user_holder: dict = {}


@pytest.fixture(autouse=True)
def _bind_user(user):
    _user_holder["user"] = user
    yield
    _user_holder.pop("user", None)
    reset_provider()


def _enrolments(db) -> list[BiometricEnrolment]:
    return list(db.scalars(select(BiometricEnrolment)).all())


# ---------------------------------------------------------------------------
# The kill switch
# ---------------------------------------------------------------------------


def test_kill_switch_defaults_to_closed(monkeypatch):
    monkeypatch.delenv("BIOMETRIC_ENROLMENT_ENABLED", raising=False)
    assert enrolment_enabled() is False


@pytest.mark.parametrize("value", ["1", "true", "TRUE", "yes", "on", " true "])
def test_kill_switch_accepts_explicit_truthy_values(monkeypatch, value):
    monkeypatch.setenv("BIOMETRIC_ENROLMENT_ENABLED", value)
    assert enrolment_enabled() is True


@pytest.mark.parametrize("value", ["0", "false", "no", "off", "", "maybe"])
def test_kill_switch_reads_everything_else_as_closed(monkeypatch, value):
    monkeypatch.setenv("BIOMETRIC_ENROLMENT_ENABLED", value)
    assert enrolment_enabled() is False


def test_disabled_deployment_refuses_and_stores_nothing(
    db, tenant, employee, consent, approved, monkeypatch
):
    monkeypatch.setenv("BIOMETRIC_ENROLMENT_ENABLED", "0")
    set_provider(FakeProvider())

    with pytest.raises(AppError) as exc:
        _enrol(db, tenant, employee)

    assert exc.value.code == "biometric_enrolment_disabled"
    assert exc.value.status_code == 503
    assert _enrolments(db) == []


# ---------------------------------------------------------------------------
# The approval gate
# ---------------------------------------------------------------------------


def test_no_approval_refuses_even_when_switched_on(
    db, tenant, employee, consent, signed_doc, monkeypatch
):
    monkeypatch.setenv("BIOMETRIC_APPROVAL_DOCUMENT", str(signed_doc))
    monkeypatch.setenv("BIOMETRIC_ENROLMENT_ENABLED", "1")
    set_provider(FakeProvider())

    with pytest.raises(AppError) as exc:
        _enrol(db, tenant, employee)

    assert exc.value.code == "biometric_not_approved"
    assert _enrolments(db) == []


def test_changed_document_refuses(
    db, tenant, employee, consent, approved, signed_doc
):
    set_provider(FakeProvider())
    signed_doc.write_bytes(DOC_BYTES + b"\nAMENDED\n")

    with pytest.raises(AppError) as exc:
        _enrol(db, tenant, employee)

    assert exc.value.code == "biometric_approval_tampered"
    assert _enrolments(db) == []


def test_expired_approval_refuses(db, tenant, employee, consent, approved):
    set_provider(FakeProvider())
    with control_session() as session:
        row = session.query(BiometricApproval).filter(
            BiometricApproval.subscriber_id == tenant.subscriber_id
        ).one()
        row.effective_to = date.today() - timedelta(days=1)
        session.commit()

    with pytest.raises(AppError) as exc:
        _enrol(db, tenant, employee)

    assert exc.value.code == "biometric_approval_expired"
    assert _enrolments(db) == []


def test_out_of_scope_employee_refuses(db, tenant, employee, consent, approved):
    set_provider(FakeProvider())
    with control_session() as session:
        row = session.query(BiometricApproval).filter(
            BiometricApproval.subscriber_id == tenant.subscriber_id
        ).one()
        row.scope_employee_ids = [str(uuid.uuid4())]
        session.commit()

    with pytest.raises(AppError) as exc:
        _enrol(db, tenant, employee)

    assert exc.value.code == "biometric_approval_scope"
    assert _enrolments(db) == []


# ---------------------------------------------------------------------------
# Consent and provider
# ---------------------------------------------------------------------------


def test_missing_consent_refuses(db, tenant, employee, approved):
    set_provider(FakeProvider())

    with pytest.raises(AppError) as exc:
        _enrol(db, tenant, employee)

    assert exc.value.code == "biometric_consent_missing"
    assert _enrolments(db) == []


def test_withdrawn_consent_refuses(db, tenant, employee, consent, approved, user):
    from app.api.v1.biometric_consent import withdraw_consent
    from app.api.v1.biometric_consent_schemas import WithdrawIn

    withdraw_consent(
        employee_id=employee.id,
        payload=WithdrawIn(reason="changed mind"),
        db=db,
        user=user,
    )
    set_provider(FakeProvider())

    with pytest.raises(AppError) as exc:
        _enrol(db, tenant, employee)

    assert exc.value.code == "biometric_consent_missing"
    assert _enrolments(db) == []


def test_no_provider_refuses(db, tenant, employee, consent, approved):
    reset_provider()

    with pytest.raises(AppError) as exc:
        _enrol(db, tenant, employee)

    assert exc.value.code == "biometric_not_configured"
    assert exc.value.status_code == 503
    assert _enrolments(db) == []


# ---------------------------------------------------------------------------
# Template validation
# ---------------------------------------------------------------------------


def test_vendor_mismatch_refuses(db, tenant, employee, consent, approved):
    set_provider(FakeProvider())

    with pytest.raises(AppError) as exc:
        _enrol(db, tenant, employee, _payload(vendor="suprema"))

    assert exc.value.code == "biometric_vendor_mismatch"
    assert _enrolments(db) == []


def test_template_version_mismatch_refuses(db, tenant, employee, consent, approved):
    set_provider(FakeProvider())

    with pytest.raises(AppError) as exc:
        _enrol(db, tenant, employee, _payload(template_version="fake-v9"))

    assert exc.value.code == "biometric_template_version_mismatch"
    assert _enrolments(db) == []


def test_short_template_is_refused_by_schema():
    """A reader that returned a few stray bytes cannot produce an enrolment.

    Rejected at the schema boundary, before the endpoint runs at all.
    """
    with pytest.raises(Exception):
        _payload(template_base64=base64.b64encode(b"\x00\x01\x02").decode("ascii"))


def test_non_base64_template_is_refused_by_schema():
    with pytest.raises(Exception):
        _payload(template_base64="not base64 at all!!")


# ---------------------------------------------------------------------------
# Success
# ---------------------------------------------------------------------------


def test_successful_enrolment_stores_a_row(db, tenant, employee, consent, approved):
    set_provider(FakeProvider())

    out = _enrol(db, tenant, employee)

    assert out.employee_id == employee.id
    assert out.vendor == "fake"
    assert out.consent_id == consent.id
    assert out.replaced_existing is False

    rows = _enrolments(db)
    assert len(rows) == 1
    assert rows[0].consent_id == consent.id
    assert rows[0].template_version == "fake-v1"
    assert rows[0].revoked_at is None


def test_stored_template_is_not_plaintext(db, tenant, employee, consent, approved):
    """The column holds ciphertext, and the plaintext is not recoverable by eye.

    Read the raw stored value rather than trusting the call path. A test that
    only asserts "a row exists" would pass against an implementation that
    stored the template in the clear.
    """
    set_provider(FakeProvider())
    _enrol(db, tenant, employee)

    db.expire_all()
    rows = _enrolments(db)
    stored = rows[0].template_encrypted

    assert stored.startswith(f"{KEY_VERSION}:")
    assert base64.b64encode(RAW_TEMPLATE).decode("ascii") not in stored
    assert "minutiae" not in stored
    # And it decrypts back to exactly the template.
    assert (
        TemplateCrypto(tenant.crypto, key_version=KEY_VERSION).decrypt_template(stored)
        == RAW_TEMPLATE
    )


def test_the_same_template_stores_differently_on_re_enrolment(
    db, tenant, employee, consent, approved
):
    """Fernet uses a random IV, so ciphertext differs even for identical input.

    Two employees with the same finger, or one employee re-enrolling, must not
    be linkable by comparing columns.
    """
    set_provider(FakeProvider())
    _enrol(db, tenant, employee)
    db.expire_all()
    first = _enrolments(db)[0].template_encrypted

    _enrol(db, tenant, employee)
    db.expire_all()
    second = _enrolments(db)[0].template_encrypted

    assert first != second


def test_re_enrolment_replaces_rather_than_accumulates(
    db, tenant, employee, consent, approved
):
    set_provider(FakeProvider())
    _enrol(db, tenant, employee)
    out = _enrol(db, tenant, employee)

    assert out.replaced_existing is True
    assert len(_enrolments(db)) == 1


def test_audit_row_does_not_contain_the_template(
    db, tenant, employee, consent, approved
):
    from app.db.tenant.models.platform import AuditLog

    set_provider(FakeProvider())
    out = _enrol(db, tenant, employee)

    logs = list(
        db.scalars(
            select(AuditLog).where(AuditLog.entity_id == str(out.id))
        ).all()
    )
    assert len(logs) == 1
    blob = str(logs[0].new_value)
    assert base64.b64encode(RAW_TEMPLATE).decode("ascii") not in blob
    assert "minutiae" not in blob
    # What an auditor does need is present.
    assert "fake" in blob
    assert KEY_VERSION in blob


def test_enrolment_without_a_tenant_key_refuses(db, tenant, employee, consent, approved):
    """A tenant with no encryption key must refuse, not store plaintext."""
    set_provider(FakeProvider())
    keyless = _Tenant(
        slug=tenant.slug,
        tenant_db_name=tenant.tenant_db_name,
        subscriber_id=tenant.subscriber_id,
        crypto=TenantCrypto(None),
    )

    with pytest.raises(AppError) as exc:
        _enrol(db, keyless, employee)

    assert exc.value.code == "biometric_encryption_failed"
    assert _enrolments(db) == []