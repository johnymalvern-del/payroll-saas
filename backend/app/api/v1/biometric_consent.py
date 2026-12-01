"""Biometric consent, status, enrolment and revocation endpoints.

Five endpoints:

  GET   .../biometric-status            both modalities, history, capabilities
  GET   .../biometric-consent           legacy single-consent read
  POST  .../biometric-consent           record consent
  POST  .../biometric-consent/withdraw  withdraw consent, revoking every enrolment
  POST  .../biometric-enrolment         enrol one modality
  POST  .../biometric-enrolment/revoke  revoke one modality, keeping consent

The distinction that matters between the last two revocation paths:

    withdraw consent   the data subject's right. Ends consent AND every
                       enrolment. Must never be blocked by a payroll lock.

    revoke a modality  an administrative act. One template stops being usable;
                       consent stays on record, so the employee can be
                       re-enrolled later without re-consenting. An employee who
                       moves from face to fingerprint wants this, not the
                       other.

Collapsing them would mean either forcing a fresh consent for a technical
change, or leaving consent withdrawn while a template still works.

Enrolment refusals, in the order they are checked:

    biometric_enrolment_disabled   the deployment has not been switched on
    biometric_not_approved         no signed approval record
    biometric_approval_tampered    the signed document no longer matches
    biometric_approval_expired     outside the effective dates
    biometric_approval_scope       employee, site or modality excluded
    biometric_consent_missing      no active consent
    biometric_not_configured       no provider SDK, or no encryption key

Consent rows are never deleted: withdrawal sets withdrawn_at, because policy
section 2 requires revocation to be auditable and a deleted row cannot record
that consent was ever given.

Withdrawal is never blocked by a payroll lock. Locking a period preserves the
pay figures; it does not suspend a data subject's rights.
"""
from __future__ import annotations

import base64
import os
import uuid
from datetime import datetime, timezone
from typing import Annotated, Any

from fastapi import APIRouter, Depends, status
from sqlalchemy import select

from app.api.deps import TenantDbDep, TenantDep
from app.api.v1.biometric_consent_schemas import (
    ConsentGrantIn,
    ConsentRecordOut,
    ConsentStatusOut,
    EnrolmentOut,
    WithdrawIn,
)
from app.api.v1.biometric_enrolment_schemas import (
    EnrolmentCreateIn,
    EnrolmentCreatedOut,
)
from app.api.v1.biometric_status_schemas import (
    BiometricStatusOut,
    RevokeModalityIn,
)
from app.core.errors import AppError
from app.core.permissions import Permission, require_permission
from app.core.scope import ScopeViolation, assert_in_scope
from app.core.template_crypto import TemplateCrypto, TemplateCryptoError
from app.db.tenant.models.people import BiometricConsent, BiometricEnrolment, Employee
from app.db.tenant.models.platform import AuditLog
from app.services.biometric_gate import assert_enrolment_permitted
from app.services.biometric_provider import TemplateInvalid
from app.services.biometric_status import build_status

router = APIRouter(prefix="/employees", tags=["biometric-consent"])

_ENABLED_ENV = "BIOMETRIC_ENROLMENT_ENABLED"

# The key generation written into every stored template. Rotating a tenant key
# means bumping this and re-encrypting every row whose prefix differs -- see
# template_crypto.needs_rekey.
KEY_VERSION = "v1"

VALID_MODALITIES = ("face", "fingerprint")


def enrolment_enabled() -> bool:
    """Whether this deployment permits biometric enrolment at all.

    Defaults to closed. An absent variable, an empty string, "0", "false" and
    "no" all read as disabled -- the safe direction for a switch whose only job
    is to prevent collection.
    """
    raw = os.environ.get(_ENABLED_ENV)
    if raw is None:
        return False
    return raw.strip().lower() in ("1", "true", "yes", "on")


def _get_employee(db: Any, employee_id: uuid.UUID, user: Any) -> Employee:
    """Fetch an employee, honouring the caller's scope.

    A scoped-out employee returns 404 rather than 403: telling a branch manager
    that an employee exists elsewhere in the tenant leaks the org chart.
    """
    employee = db.get(Employee, employee_id)
    if employee is None:
        raise AppError("record_not_found", "Employee not found", 404)
    try:
        assert_in_scope(user, employee.id, db)
    except ScopeViolation:
        raise AppError("record_not_found", "Employee not found", 404) from None
    return employee


def _active_consent(db: Any, employee_id: uuid.UUID) -> BiometricConsent | None:
    return db.scalar(
        select(BiometricConsent)
        .where(
            BiometricConsent.employee_id == employee_id,
            BiometricConsent.withdrawn_at.is_(None),
        )
        .order_by(BiometricConsent.accepted_at.desc())
        .limit(1)
    )


def _live_enrolment(db: Any, employee_id: uuid.UUID) -> BiometricEnrolment | None:
    return db.scalar(
        select(BiometricEnrolment)
        .where(
            BiometricEnrolment.employee_id == employee_id,
            BiometricEnrolment.revoked_at.is_(None),
        )
        .order_by(BiometricEnrolment.enrolled_at.desc())
        .limit(1)
    )


def _live_for(
    db: Any, employee_id: uuid.UUID, modality: str
) -> BiometricEnrolment | None:
    return db.scalar(
        select(BiometricEnrolment)
        .where(
            BiometricEnrolment.employee_id == employee_id,
            BiometricEnrolment.method == modality,
            BiometricEnrolment.revoked_at.is_(None),
        )
        .order_by(BiometricEnrolment.enrolled_at.desc())
        .limit(1)
    )


def _audit(
    db: Any,
    *,
    action: str,
    employee_id: uuid.UUID,
    entity_id: str,
    new_value: dict,
    entity_type: str = "biometric_consent",
) -> None:
    db.add(
        AuditLog(
            id=uuid.uuid4(),
            actor_user_id=None,
            actor_role=None,
            entity_type=entity_type,
            entity_id=entity_id,
            action=action,
            old_value=None,
            new_value={"employee_id": str(employee_id), **new_value},
            request_id=None,
        )
    )


@router.get("/{employee_id}/biometric-status", response_model=BiometricStatusOut)
def get_biometric_status(
    employee_id: uuid.UUID,
    db: TenantDbDep,
    tenant: TenantDep,
    user: Annotated[Any, Depends(require_permission(Permission.BIOMETRIC_ENROL))],
) -> BiometricStatusOut:
    """Everything the HR biometrics panel needs, in one call.

    Both modalities are reported separately because an employee may have
    fingerprint only, face only, or both, and the panel has to show each.
    """
    employee = _get_employee(db, employee_id, user)
    return BiometricStatusOut(**build_status(db, employee, tenant.subscriber_id))


@router.get("/{employee_id}/biometric-consent", response_model=ConsentStatusOut)
def get_consent_status(
    employee_id: uuid.UUID,
    db: TenantDbDep,
    user: Annotated[Any, Depends(require_permission(Permission.BIOMETRIC_ENROL))],
) -> ConsentStatusOut:
    """Legacy single-consent view. Reads never require anything beyond scope."""
    _get_employee(db, employee_id, user)

    consent = _active_consent(db, employee_id)
    enrolment = _live_enrolment(db, employee_id)

    if consent is None:
        reason = "no_consent"
    elif enrolment is None:
        reason = "no_enrolment"
    elif enrolment.consent_id != consent.id:
        # An enrolment tied to an older consent is not covered by the current
        # one. Withdrawal revokes the enrolment, so this should be unreachable
        # -- reported rather than pretended fine.
        reason = "enrolment_not_covered_by_current_consent"
    else:
        reason = None

    return ConsentStatusOut(
        employee_id=employee_id,
        has_consent=consent is not None,
        consent=ConsentRecordOut.model_validate(consent) if consent else None,
        enrolment=EnrolmentOut.model_validate(enrolment) if enrolment else None,
        biometric_active=(
            consent is not None and enrolment is not None and reason is None
        ),
        unavailable_reason=reason,
    )


@router.post(
    "/{employee_id}/biometric-consent",
    response_model=ConsentRecordOut,
    status_code=status.HTTP_201_CREATED,
)
def grant_consent(
    employee_id: uuid.UUID,
    payload: ConsentGrantIn,
    db: TenantDbDep,
    user: Annotated[Any, Depends(require_permission(Permission.BIOMETRIC_ENROL))],
) -> ConsentRecordOut:
    """Record that an employee has consented.

    Records consent; does not enrol anyone. No biometric data is captured here,
    which is why this endpoint works while enrolment is closed.
    """
    _get_employee(db, employee_id, user)

    if _active_consent(db, employee_id) is not None:
        raise AppError(
            "consent_already_active",
            "This employee already has an active biometric consent. "
            "Withdraw it before recording a new one.",
            409,
        )

    consent = BiometricConsent(
        employee_id=employee_id,
        consent_text_version=payload.consent_text_version,
        captured_by=getattr(user, "id", None),
        method=payload.method,
    )
    db.add(consent)
    db.flush()

    _audit(
        db,
        action="biometric_consent.granted",
        employee_id=employee_id,
        entity_id=str(consent.id),
        new_value={
            "consent_text_version": payload.consent_text_version,
            "method": payload.method,
        },
    )
    db.commit()
    db.refresh(consent)
    return ConsentRecordOut.model_validate(consent)


@router.post(
    "/{employee_id}/biometric-consent/withdraw",
    response_model=ConsentRecordOut,
)
def withdraw_consent(
    employee_id: uuid.UUID,
    payload: WithdrawIn,
    db: TenantDbDep,
    user: Annotated[Any, Depends(require_permission(Permission.BIOMETRIC_ENROL))],
) -> ConsentRecordOut:
    """Withdraw consent and revoke every enrolment that depended on it.

    Never blocked by a payroll lock or an open period: withdrawal is a data
    subject right and suppressing it to protect a pay run would be indefensible.

    Revokes ALL live enrolments, not just the newest. An employee with face and
    fingerprint must have both stopped, or a withdrawn consent would leave one
    of them usable.
    """
    _get_employee(db, employee_id, user)

    consent = _active_consent(db, employee_id)
    if consent is None:
        raise AppError(
            "no_active_consent",
            "This employee has no active biometric consent to withdraw.",
            409,
        )

    now = datetime.now(timezone.utc)
    consent.withdrawn_at = now
    consent.withdrawn_by = getattr(user, "id", None)

    live_rows = list(
        db.scalars(
            select(BiometricEnrolment).where(
                BiometricEnrolment.employee_id == employee_id,
                BiometricEnrolment.revoked_at.is_(None),
            )
        ).all()
    )
    for row in live_rows:
        row.revoked_at = now

    _audit(
        db,
        action="biometric_consent.withdrawn",
        employee_id=employee_id,
        entity_id=str(consent.id),
        new_value={
            "reason": payload.reason,
            "enrolments_revoked": len(live_rows),
            "enrolment_ids": [str(r.id) for r in live_rows],
        },
    )
    db.commit()
    db.refresh(consent)
    return ConsentRecordOut.model_validate(consent)


@router.post(
    "/{employee_id}/biometric-enrolment/revoke",
    status_code=status.HTTP_200_OK,
)
def revoke_modality(
    employee_id: uuid.UUID,
    payload: RevokeModalityIn,
    db: TenantDbDep,
    user: Annotated[Any, Depends(require_permission(Permission.BIOMETRIC_ENROL))],
) -> dict[str, Any]:
    """Revoke one modality's enrolment, keeping consent on record.

    Distinct from withdrawing consent: an employee who moves from face to
    fingerprint, or whose enrolment is being replaced for a technical reason,
    should not have to give consent again.
    """
    _get_employee(db, employee_id, user)

    modality = (payload.biometric_type or "").strip().lower()
    if modality not in VALID_MODALITIES:
        raise AppError(
            "biometric_type_invalid",
            f"biometric_type must be one of {list(VALID_MODALITIES)}",
            400,
        )

    row = _live_for(db, employee_id, modality)
    if row is None:
        raise AppError(
            "biometric_modality_not_enrolled",
            f"There is no live {modality} enrolment for this employee.",
            404,
        )

    now = datetime.now(timezone.utc)
    row.revoked_at = now

    _audit(
        db,
        action="biometric_enrolment.revoked",
        employee_id=employee_id,
        entity_id=str(row.id),
        entity_type="biometric_enrolment",
        new_value={
            "biometric_type": modality,
            "vendor": row.vendor,
            "template_version": row.template_version,
            "consent_unchanged": True,
        },
    )
    db.commit()

    return {"revoked": True, "id": str(row.id), "biometric_type": modality}


@router.post(
    "/{employee_id}/biometric-enrolment",
    response_model=EnrolmentCreatedOut,
    status_code=status.HTTP_201_CREATED,
)
def create_enrolment(
    employee_id: uuid.UUID,
    payload: EnrolmentCreateIn,
    db: TenantDbDep,
    tenant: TenantDep,
    user: Annotated[Any, Depends(require_permission(Permission.BIOMETRIC_ENROL))],
) -> EnrolmentCreatedOut:
    """Enrol a biometric template for one employee.

    Every refusal happens before a byte is encrypted or written. The template is
    encrypted with the tenant key before it touches a column, is never returned
    by any endpoint, and is never written to a log.
    """
    employee = _get_employee(db, employee_id, user)

    if not enrolment_enabled():
        raise AppError(
            "biometric_enrolment_disabled",
            "Biometric enrolment is switched off for this deployment. Section 8 "
            "of the biometric privacy policy requires an approved record and an "
            "operator decision before collection begins. Employees can use the "
            "PIN alternative.",
            503,
        )

    provider = assert_enrolment_permitted(
        db,
        subscriber_id=tenant.subscriber_id,
        employee_id=employee_id,
        site_id=employee.site_id,
        biometric_type=payload.biometric_type,
    )

    if payload.vendor != getattr(provider, "name", None):
        raise AppError(
            "biometric_vendor_mismatch",
            f"The installed provider is '{getattr(provider, 'name', None)}', "
            f"but the template claims vendor '{payload.vendor}'. Templates from "
            f"different extractors are not comparable.",
            400,
        )
    if payload.template_version != provider.template_version:
        raise AppError(
            "biometric_template_version_mismatch",
            f"The installed provider produces templates at version "
            f"'{provider.template_version}', but the request says "
            f"'{payload.template_version}'.",
            400,
        )

    raw = base64.b64decode(payload.template_base64, validate=True)

    try:
        provider.validate_template(raw)
    except TemplateInvalid as exc:
        raise AppError("biometric_template_invalid", str(exc), 400) from None

    crypto = TemplateCrypto(tenant.crypto, key_version=KEY_VERSION)
    try:
        encrypted = crypto.encrypt_template(raw)
    except TemplateCryptoError as exc:
        raise AppError(
            "biometric_encryption_failed",
            f"The template could not be encrypted and was not stored: {exc}",
            503,
        ) from None
    except Exception as exc:
        # CryptoKeyMissing lands here: a tenant with no key cannot store a
        # template, and silently storing plaintext is not an option.
        raise AppError(
            "biometric_encryption_failed",
            "This tenant has no encryption key configured; the template was "
            "not stored.",
            503,
        ) from exc

    consent = _active_consent(db, employee_id)
    if consent is None:
        raise AppError(
            "biometric_consent_missing",
            "This employee has no active biometric consent.",
            403,
        )

    now = datetime.now(timezone.utc)

    # Replace only the live row for THIS modality. An employee with a face
    # enrolment who enrols a fingerprint must keep the face; matching on
    # employee alone would silently destroy it.
    existing = _live_for(db, employee_id, payload.biometric_type)
    replaced = existing is not None

    if existing is not None:
        existing.template_encrypted = encrypted
        existing.vendor = payload.vendor
        existing.template_version = payload.template_version
        existing.consent_id = consent.id
        existing.enrolled_at = now
        existing.last_verified_at = None
        enrolment = existing
    else:
        enrolment = BiometricEnrolment(
            employee_id=employee_id,
            method=payload.biometric_type,
            template_encrypted=encrypted,
            vendor=payload.vendor,
            template_version=payload.template_version,
            consent_id=consent.id,
            enrolled_at=now,
        )
        db.add(enrolment)

    db.flush()

    # Audited without the template, without the ciphertext, and without any
    # length that would narrow down the format.
    _audit(
        db,
        action="biometric_enrolment.created",
        employee_id=employee_id,
        entity_id=str(enrolment.id),
        entity_type="biometric_enrolment",
        new_value={
            "biometric_type": payload.biometric_type,
            "vendor": payload.vendor,
            "template_version": payload.template_version,
            "consent_id": str(consent.id),
            "key_version": KEY_VERSION,
            "replaced_existing": replaced,
        },
    )
    db.commit()
    db.refresh(enrolment)

    return EnrolmentCreatedOut(
        id=enrolment.id,
        employee_id=enrolment.employee_id,
        biometric_type=enrolment.method,
        method=enrolment.method,
        vendor=enrolment.vendor,
        template_version=enrolment.template_version,
        enrolled_at=enrolment.enrolled_at,
        consent_id=enrolment.consent_id,
        replaced_existing=replaced,
    )

# END OF FILE