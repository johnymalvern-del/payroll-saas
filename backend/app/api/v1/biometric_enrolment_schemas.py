"""Schemas for biometric enrolment (privacy policy section 8).

The request carries a template; the response never does. There is no endpoint
anywhere that returns a template, encrypted or otherwise -- an enrolment is
verified by the provider at capture time, and after that the template exists
only to be compared against.

That is why the response reports vendor, method and timestamps but no payload:
an HR user needs to know an enrolment exists and when it was made, and needs
nothing else.
"""
from __future__ import annotations

import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field, field_validator


class EnrolmentCreateIn(BaseModel):
    """A template captured by a reader.

    template_base64 is the vendor's template bytes, base64 encoded for JSON
    transport. It is NOT an image. A fingerprint reader returns minutiae data
    (ISO/IEC 19794-2 or the vendor's own format); sending an image here would
    be refused by the provider's validate_template.
    """

    biometric_type: Literal["fingerprint", "face"]
    template_base64: str = Field(..., min_length=24)
    vendor: str = Field(..., min_length=1, max_length=60)
    template_version: str = Field(..., min_length=1, max_length=40)

    @field_validator("template_base64")
    @classmethod
    def _v_b64(cls, v: str) -> str:
        import base64
        import binascii

        stripped = "".join(v.split())
        try:
            decoded = base64.b64decode(stripped, validate=True)
        except (binascii.Error, ValueError) as exc:
            raise ValueError("template_base64 is not valid base64") from exc
        if len(decoded) < 16:
            raise ValueError(
                "template decodes to fewer than 16 bytes; a reader that "
                "returned nothing cannot produce a usable enrolment"
            )
        return stripped


class EnrolmentCreatedOut(BaseModel):
    """What the caller learns after a successful enrolment. No template."""

    id: uuid.UUID
    employee_id: uuid.UUID
    biometric_type: str
    method: str
    vendor: str
    template_version: str
    enrolled_at: datetime
    consent_id: uuid.UUID
    replaced_existing: bool = False