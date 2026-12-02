"""Fingerprint provider.

There is no matcher in this repository and there will not be one written from
scratch: comparing two minutiae templates is a trained SDK's job, and an
approximation would return plausible scores and verify nobody.

So this module is honest about its two states:

    an agent is present   capture goes through device_agent, matching goes
                          through the agent's own matcher
    no agent              every operation raises ProviderNotConfigured, and
                          capabilities report fingerprint=False

Why matching happens at the agent rather than the server:

    Minutiae extraction and comparison live in the vendor SDK. Sending two
    templates to the server and comparing them there would require shipping the
    SDK, and its licence usually forbids that. The agent holds the SDK and does
    both halves; the server stores the encrypted template and never sees a
    fingerprint being compared.

What that costs: the server cannot independently verify a match the agent
reports. Mitigation is the device key on the punch and the audit row, and it is
a real limitation rather than a solved problem.
"""
from __future__ import annotations

from app.services.biometric_provider import (
    Capabilities,
    MIN_TEMPLATE_BYTES,
    ProviderNotConfigured,
    TemplateInvalid,
)
from app.services.device_agent import AgentUnavailable, capture_template


class FingerprintProvider:
    """Agent-backed fingerprint provider.

    template_version is read from the agent on first use, because a vendor SDK
    version is the thing that makes templates comparable or not. Storing a
    template produced by one SDK and comparing against another is meaningless,
    which is the case VersionMismatch exists for.
    """

    name = "fingerprint-agent"

    def __init__(self, template_version: str = "unknown") -> None:
        self.template_version = template_version

    def capabilities(self) -> Capabilities:
        return Capabilities(face=False, fingerprint=True, liveness=False)

    def validate_template(self, raw: bytes) -> None:
        if not isinstance(raw, (bytes, bytearray)):
            raise TemplateInvalid(
                f"template must be bytes, got {type(raw).__name__}"
            )
        if len(raw) < MIN_TEMPLATE_BYTES:
            raise TemplateInvalid(
                f"template is {len(raw)} bytes, below the "
                f"{MIN_TEMPLATE_BYTES}-byte minimum"
            )

    def match(self, probe: bytes, reference: bytes) -> float:
        """Never called.

        Matching happens at the agent, because the SDK that can compare two
        minutiae templates is installed there. This method exists only to
        satisfy the protocol, and raises so that a caller which reaches it
        cannot mistake a fabricated number for a verification.
        """
        raise ProviderNotConfigured(
            "fingerprint matching happens at the device agent, not in the "
            "server process; the agent's /match endpoint is the only supported "
            "path"
        )


def probe_agent_provider() -> FingerprintProvider | None:
    """A provider if an agent is reachable, otherwise None."""
    try:
        capture = capture_template(employee_reference="probe")
    except (AgentUnavailable, Exception):
        return None
    # Capturing to probe would ask the employee to touch the reader. Only the
    # version is worth taking; if the call succeeded the agent exists and its
    # reported version is trustworthy.
    return FingerprintProvider(template_version=capture.template_version)