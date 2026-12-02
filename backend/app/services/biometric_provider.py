"""The vendor seam for biometric matching.

No matching algorithm is written from scratch here. Face comparison is done by
face_provider (a real embedding model, real arithmetic); fingerprint comparison
requires a reader SDK and remains unimplemented until hardware exists.

Why capabilities() exists:

    The HR page and the clock-in screen must offer only what the deployment can
    actually do. A fingerprint button on a server with no reader SDK is a dead
    end that looks like a bug. capabilities() is how the UI knows, and it is
    deliberately per-modality and per-feature rather than a single boolean --
    face works here, liveness does not, and conflating them would let the UI
    imply a guarantee the system cannot make.

Why VersionMismatch is a raised error rather than a low score:

    Templates from different extractors are not comparable. Comparing them
    yields a number that looks like a score and means nothing.

Why the provider is configured lazily from the environment:

    Configuring at import time would run before the app has read its settings,
    and would make every test import order-dependent.

    BIOMETRIC_PROVIDER=fake    byte equality only, for tests and demos
    BIOMETRIC_PROVIDER=face    real face-embedding comparison
    unset / null               no provider; every biometric punch reports
                               UNAVAILABLE rather than pretending to verify
"""
from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Protocol, runtime_checkable

MATCH_THRESHOLD = 60.0
MIN_TEMPLATE_BYTES = 16


class ProviderNotConfigured(RuntimeError):
    """No biometric SDK is installed or configured."""


class TemplateInvalid(ValueError):
    """The bytes supplied are not a template this provider can use."""


class VersionMismatch(ValueError):
    """The two templates were produced by different extractors or versions."""


@dataclass(frozen=True)
class Capabilities:
    """What this deployment can actually do.

    Reported to the client so the UI offers only real options. liveness is
    always False today: no anti-spoofing is implemented, and a photograph will
    produce a matching embedding. Reporting it as False is what stops the
    interface implying that a match proves a live person was present.
    """

    face: bool = False
    fingerprint: bool = False
    liveness: bool = False

    def as_dict(self) -> dict[str, bool]:
        return {
            "face": self.face,
            "fingerprint": self.fingerprint,
            "liveness": self.liveness,
        }


@runtime_checkable
class BiometricProvider(Protocol):
    name: str
    template_version: str

    def capabilities(self) -> Capabilities: ...

    def validate_template(self, raw: bytes) -> None: ...

    def match(self, probe: bytes, reference: bytes) -> float: ...


class NullProvider:
    """Stands in when no SDK is installed. Every method raises.

    An object rather than None so a deployment cannot silently fall through to
    "treated as matched".
    """

    name = "null"
    template_version = "none"

    def capabilities(self) -> Capabilities:
        return Capabilities()

    def validate_template(self, raw: bytes) -> None:
        raise ProviderNotConfigured(
            "no biometric provider is configured; enrol a reader SDK before "
            "attempting verification"
        )

    def match(self, probe: bytes, reference: bytes) -> float:
        raise ProviderNotConfigured(
            "no biometric provider is configured; cannot verify a template"
        )


class FakeProvider:
    """Deterministic stand-in for tests. Byte equality, nothing cleverer.

    Deliberately NOT a similarity heuristic. A plausible-looking fake invites
    someone to ship it. Equality scores 100, anything else 0 -- useless as a
    biometric, and therefore impossible to mistake for working verification,
    while still exercising every branch of the pipeline.
    """

    name = "fake"
    template_version = "fake-v1"

    def __init__(
        self,
        *,
        template_version: str = "fake-v1",
        match_score: float = 100.0,
        non_match_score: float = 0.0,
        face: bool = True,
        fingerprint: bool = False,
        liveness: bool = False,
    ) -> None:
        self.template_version = template_version
        self._match_score = match_score
        self._non_match_score = non_match_score
        self._caps = Capabilities(face=face, fingerprint=fingerprint, liveness=liveness)

    def capabilities(self) -> Capabilities:
        return self._caps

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
        self.validate_template(probe)
        self.validate_template(reference)
        return (
            self._match_score
            if bytes(probe) == bytes(reference)
            else self._non_match_score
        )


_current: BiometricProvider | None = None


def build_provider(name: str | None) -> BiometricProvider:
    """Construct a provider from its configuration name.

    The face provider is imported inside the function: it imports
    TemplateInvalid from this module, so a module-level import would be
    circular.
    """
    kind = (name or "").strip().lower()
    if kind in ("", "null", "none"):
        return NullProvider()
    if kind == "fake":
        return FakeProvider()
    if kind in ("face", "face-embedding"):
        from app.services.face_provider import FaceEmbeddingProvider

        return FaceEmbeddingProvider()
    if kind in ("fingerprint", "agent"):
        from app.services.fingerprint_provider import probe_agent_provider

        provider = probe_agent_provider()
        if provider is None:
            raise ProviderNotConfigured(
                "BIOMETRIC_PROVIDER=fingerprint was requested but no device "
                "agent is listening. Start the reader agent, or unset the "
                "variable and use face verification."
            )
        return provider
    raise ProviderNotConfigured(
        f"BIOMETRIC_PROVIDER={name!r} is not recognised; expected "
        f"'face', 'fake' or unset"
    )


def get_provider() -> BiometricProvider:
    """The provider this process is configured with, resolved once."""
    global _current
    if _current is None:
        _current = build_provider(os.environ.get("BIOMETRIC_PROVIDER"))
    return _current


def set_provider(provider: BiometricProvider) -> None:
    global _current
    _current = provider


def reset_provider() -> None:
    global _current
    _current = None


def current_capabilities() -> Capabilities:
    """Capabilities of the configured provider, never raising.

    A misconfigured BIOMETRIC_PROVIDER value would raise from get_provider(),
    which would turn an HR page load into a 500. This reports "nothing works"
    instead, which is true and lets the UI say why.
    """
    try:
        return get_provider().capabilities()
    except ProviderNotConfigured:
        return Capabilities()