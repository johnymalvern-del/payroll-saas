"""Client for a local biometric device agent.

A fingerprint reader is a USB device. A browser cannot reach it, and neither can
a server process on another machine. The working architecture is a small agent
running on the same host as the reader, holding the vendor SDK, exposing a
loopback HTTP interface:

    browser  ->  backend  ->  127.0.0.1:<port> agent (vendor SDK) -> reader

This module talks to that agent. It does not implement capture or matching --
both are the SDK's job.

Timeouts are deliberately short. An agent that is not running must produce an
immediate "not configured", not a clock-in that hangs for thirty seconds.
"""
from __future__ import annotations

import json
import urllib.error
import urllib.request
from dataclasses import dataclass

from app.services.hardware_detect import detect_fingerprint_reader

_CAPTURE_TIMEOUT_S = 15.0


class AgentUnavailable(RuntimeError):
    """No agent is listening, or it returned an error."""


@dataclass(frozen=True)
class AgentCapture:
    """A template as the agent produced it, and the SDK that produced it."""

    template: bytes
    vendor: str
    template_version: str
    quality: float | None = None


def agent_base_url() -> str | None:
    """Base URL of a listening agent, or None when the probe finds nothing."""
    report = detect_fingerprint_reader()
    if not report.usable or report.agent_port is None:
        return None
    return f"http://127.0.0.1:{report.agent_port}"


def capture_template(*, employee_reference: str) -> AgentCapture:
    """Ask the agent to capture one fingerprint and return its template.

    employee_reference is passed through so a multi-reader agent can attribute
    the capture; it is not a credential and the agent must not use it to decide
    who is present.

    Raises AgentUnavailable rather than returning an empty template: an
    enrolment or verification with no template is not a weaker result, it is no
    result, and silently continuing would produce a row that verifies nobody.
    """
    base = agent_base_url()
    if base is None:
        raise AgentUnavailable(
            "no fingerprint device agent is configured; see hardware_detect "
            "for which precondition is missing"
        )

    payload = json.dumps({"employee_reference": employee_reference}).encode()
    req = urllib.request.Request(f"{base}/capture", data=payload, method="POST")
    req.add_header("Content-Type", "application/json")

    try:
        with urllib.request.urlopen(req, timeout=_CAPTURE_TIMEOUT_S) as r:
            body = json.loads(r.read())
    except urllib.error.HTTPError as exc:
        raise AgentUnavailable(f"device agent returned {exc.code}") from exc
    except OSError as exc:
        raise AgentUnavailable(f"device agent unreachable: {exc}") from exc

    encoded = body.get("template_base64")
    if not encoded:
        raise AgentUnavailable("device agent returned no template")

    import base64

    return AgentCapture(
        template=base64.b64decode(encoded),
        vendor=str(body.get("vendor") or "unknown"),
        template_version=str(body.get("template_version") or "unknown"),
        quality=body.get("quality"),
    )