"""Detect which biometric hardware is actually present on this machine.

The specification asks the system to find the hardware rather than wait for it:
"let the system detect the hardware; if the hardware is connected then the
system must read it and move forward."

What this can and cannot determine, stated plainly because the difference is
the whole point:

  CAN detect
      whether a biometric SDK is importable in this Python environment
      whether a local device agent is listening on its loopback port
      whether a reader is enumerated by the operating system (Windows only)
      what the configured provider claims to support

  CANNOT detect
      whether a finger placed on a reader matches a stored template. That is
      the SDK's matcher and it does not exist here.

So a fingerprint reader can report "connected" while verification still
reports "not_configured". Those are two different facts and collapsing them
would tell an operator their hardware is broken when the missing piece is
software -- or the reverse.

Why probing is done per request rather than once at startup:

    A reader is plugged in during a shift. Caching "not connected" at boot
    would require a restart to notice, which is exactly the wait-the-hardware
    behaviour the specification rules out. The probe is cheap: an import check,
    a socket connect to loopback with a timeout, and a device enumeration that
    is only attempted on Windows.

Timeouts are deliberately short. A missing local agent must not make a
clock-in request hang -- one second is longer than a loopback connect ever
needs and short enough that a dead port is not felt by the user.
"""
from __future__ import annotations

import importlib.util
import socket
import sys
from dataclasses import dataclass
from enum import Enum, unique

# Loopback ports commonly used by fingerprint reader agents. Checked in order.
# These are defaults shipped by vendor tools, not something this system
# configures -- the point is to detect an agent that is already running.
_AGENT_PORTS = (1111, 8080, 9000, 2404)

# Python packages that indicate a reader SDK is installed. Import checks only:
# importing a vendor SDK can have side effects, and this runs on every request.
_SDK_MODULES = (
    "digitalpersona",
    "dpfj",
    "suprema",
    "biomini",
    "mfs100",
    "zkfp",
)

_PROBE_TIMEOUT_S = 1.0


@unique
class HardwareState(str, Enum):
    CONNECTED = "connected"
    NOT_CONNECTED = "not_connected"
    SDK_MISSING = "sdk_missing"
    UNSUPPORTED_PLATFORM = "unsupported_platform"


@dataclass(frozen=True)
class HardwareReport:
    """What was found, and what that implies.

    `usable` is the only field a caller should branch on: it means a reader is
    present AND an SDK is installed, which is the precondition for capturing a
    fingerprint at all. The other fields explain why when it is False.
    """

    state: HardwareState
    usable: bool
    detail: str
    agent_port: int | None = None
    sdk_module: str | None = None

    def as_dict(self) -> dict[str, object]:
        return {
            "state": self.state.value,
            "usable": self.usable,
            "detail": self.detail,
            "agent_port": self.agent_port,
            "sdk_module": self.sdk_module,
        }


def _installed_sdk() -> str | None:
    """Name of the first importable reader SDK, or None."""
    for name in _SDK_MODULES:
        try:
            if importlib.util.find_spec(name) is not None:
                return name
        except (ImportError, ValueError):
            # A module whose parent is missing raises rather than returning
            # None. Treated as not installed.
            continue
    return None


def _listening_port() -> int | None:
    """First loopback port with an accepting socket, or None."""
    for port in _AGENT_PORTS:
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=_PROBE_TIMEOUT_S):
                return port
        except OSError:
            continue
    return None


def _windows_reader_present() -> bool:
    """Whether Windows enumerates a biometric reader.

    Uses PowerShell rather than a compiled dependency: this must not add a
    package to the environment for a probe. Any failure reads as "not present",
    because a probe that cannot answer must not claim hardware exists.

    Only attempted on Windows. On other platforms the answer is False and the
    caller reports unsupported_platform rather than sdk_missing, so the message
    does not blame missing software for missing hardware support.
    """
    if sys.platform != "win32":
        return False
    try:
        import subprocess

        result = subprocess.run(
            [
                "powershell",
                "-NoProfile",
                "-NonInteractive",
                "-Command",
                "Get-PnpDevice -Class Biometric -Status OK -ErrorAction SilentlyContinue "
                "| Measure-Object | Select-Object -ExpandProperty Count",
            ],
            capture_output=True,
            text=True,
            timeout=5,
        )
        return result.returncode == 0 and (result.stdout or "").strip() not in ("", "0")
    except Exception:
        return False


def detect_fingerprint_reader() -> HardwareReport:
    """Probe for a fingerprint reader and the SDK needed to use it."""
    sdk = _installed_sdk()
    port = _listening_port()

    if sys.platform != "win32" and sdk is None:
        return HardwareReport(
            state=HardwareState.UNSUPPORTED_PLATFORM,
            usable=False,
            detail=(
                "This server is not Windows and no reader SDK is installed. "
                "Fingerprint capture requires a local device agent."
            ),
        )

    if sdk is None:
        return HardwareReport(
            state=HardwareState.SDK_MISSING,
            usable=False,
            detail=(
                "No fingerprint reader SDK is installed. A reader may be "
                "plugged in, but nothing here can read a template from it."
            ),
            agent_port=port,
        )

    if port is not None:
        return HardwareReport(
            state=HardwareState.CONNECTED,
            usable=True,
            detail=f"Reader agent responding on 127.0.0.1:{port}.",
            agent_port=port,
            sdk_module=sdk,
        )

    if _windows_reader_present():
        return HardwareReport(
            state=HardwareState.CONNECTED,
            usable=True,
            detail=(
                "A biometric device is enumerated by Windows, but no local "
                "agent is listening. Capture will need the agent started."
            ),
            sdk_module=sdk,
        )

    return HardwareReport(
        state=HardwareState.NOT_CONNECTED,
        usable=False,
        detail=(
            f"The {sdk} SDK is installed but no reader was detected. "
            "Plug the reader in; this is checked on every request."
        ),
        sdk_module=sdk,
    )


def detect_camera_available() -> bool:
    """Whether this deployment has any camera-capable capture path.

    Always True: face capture happens in the browser on the employee's device,
    not on the server. Reported so the UI can distinguish "the server cannot do
    fingerprint" from "this phone has no camera", which are different problems.
    """
    return True