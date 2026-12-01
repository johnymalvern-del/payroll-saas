"""Assemble the biometric status for one employee.

Kept out of the endpoint so it is testable without HTTP, and so the same
assembly can later be reused by the employee detail page without duplicating
the queries.

Why history is bounded and ordered:

    The panel shows enrolment and revocation history (spec section 2). Newest
    first, because the most recent replace or revoke is what a user is usually
    checking. The bound exists so an employee who re-enrols often cannot make
    the panel load slowly.

Why development_approval is read from the approval row rather than an
environment flag:

    The flag would be wrong. What matters is whether the row that currently
    permits enrolment is a seeded one, and the seed writes a marker into notes.
    A deployment could be switched on legitimately and still have a dev row in
    the control database; showing the banner then is correct.
"""
from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import select

from app.db.tenant.models.people import BiometricConsent, BiometricEnrolment, Employee
from app.services.biometric_provider import current_capabilities

DEV_APPROVAL_MARKER = "DEVELOPMENT SEED"

_HISTORY_LIMIT = 20


def _modality_out(row: BiometricEnrolment) -> dict[str, Any]:
    return {
        "id": row.id,
        "employee_id": row.employee_id,
        "method": row.method,
        "vendor": row.vendor,
        "template_version": row.template_version,
        "enrolled_at": row.enrolled_at,
        "revoked_at": row.revoked_at,
        "last_verified_at": getattr(row, "last_verified_at", None),
    }


def _live_for(db: Any, employee_id: uuid.UUID, modality: str) -> BiometricEnrolment | None:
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


def _is_development_approval(subscriber_id: uuid.UUID) -> bool:
    """True when the approval currently permitting enrolment is a seeded row."""
    try:
        from app.db.control.models import BiometricApproval
        from app.db.control.session import control_session

        with control_session() as session:
            rows = (
                session.query(BiometricApproval)
                .filter(
                    BiometricApproval.subscriber_id == subscriber_id,
                    BiometricApproval.status == "approved",
                )
                .all()
            )
            return any(
                (r.notes or "").startswith(DEV_APPROVAL_MARKER) for r in rows
            )
    except Exception:
        # A control-database problem must not stop the employee's status being
        # shown; it only means the banner cannot be asserted either way.
        return False


def build_status(db: Any, employee: Employee, subscriber_id: uuid.UUID) -> dict[str, Any]:
    consent = _active_consent(db, employee.id)
    face = _live_for(db, employee.id, "face")
    fingerprint = _live_for(db, employee.id, "fingerprint")

    history_rows = list(
        db.scalars(
            select(BiometricEnrolment)
            .where(BiometricEnrolment.employee_id == employee.id)
            .order_by(BiometricEnrolment.enrolled_at.desc())
            .limit(_HISTORY_LIMIT)
        ).all()
    )

    caps = current_capabilities()

    reason: str | None = None
    if consent is None:
        reason = "no_consent"
    elif face is None and fingerprint is None:
        reason = "no_enrolment"

    return {
        "employee_id": employee.id,
        "employee_code": employee.employee_code,
        "employee_name": f"{employee.first_name} {employee.last_name}".strip(),
        "has_consent": consent is not None,
        "consent_id": consent.id if consent else None,
        "consent_text_version": consent.consent_text_version if consent else None,
        "consent_accepted_at": consent.accepted_at if consent else None,
        "consent_withdrawn_at": consent.withdrawn_at if consent else None,
        "face": _modality_out(face) if face else None,
        "fingerprint": _modality_out(fingerprint) if fingerprint else None,
        "history": [_modality_out(r) for r in history_rows],
        "capabilities": caps.as_dict(),
        "development_approval": _is_development_approval(subscriber_id),
        "unavailable_reason": reason,
    }