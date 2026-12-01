"""Schemas for the biometric status endpoint.

Separate module rather than additions to biometric_consent_schemas:
biometric_consent.py already imports that module, and appending to a file that
has only ever been read by grep risks losing lines the console dropped. A new
module is a whole file I can write correctly.

The response carries BOTH modalities independently, because spec section 2
requires fingerprint and face status shown separately and an employee may have
either, both, or neither. The earlier single `enrolment` field could only ever
describe one of them.
"""
from __future__ import annotations

import uuid
from datetime import datetime

from pydantic import BaseModel


class ModalityOut(BaseModel):
    """One enrolment row for one modality."""

    id: uuid.UUID
    employee_id: uuid.UUID
    method: str
    vendor: str
    template_version: str
    enrolled_at: datetime
    revoked_at: datetime | None = None
    last_verified_at: datetime | None = None


class CapabilitiesOut(BaseModel):
    face: bool = False
    fingerprint: bool = False
    liveness: bool = False


class BiometricStatusOut(BaseModel):
    """Everything the HR biometrics panel needs, in one response.

    development_approval is derived from the approval row's notes. It is
    surfaced so the UI can display "Development approval — not a signed record"
    permanently whenever a seeded row is what opened the gate. A client that has
    to infer that from anything else would get it wrong.
    """

    employee_id: uuid.UUID
    employee_code: str | None = None
    employee_name: str | None = None

    has_consent: bool
    consent_id: uuid.UUID | None = None
    consent_text_version: str | None = None
    consent_accepted_at: datetime | None = None
    consent_withdrawn_at: datetime | None = None

    face: ModalityOut | None = None
    fingerprint: ModalityOut | None = None
    # Every row for this employee, live and revoked, newest first. Bounded by
    # the panel's need to show enrolment/revocation history.
    history: list[ModalityOut] = []

    capabilities: CapabilitiesOut = CapabilitiesOut()
    development_approval: bool = False
    unavailable_reason: str | None = None


class RevokeModalityIn(BaseModel):
    biometric_type: str