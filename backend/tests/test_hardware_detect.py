"""Hardware detection tests.

No hardware needed: the probes are monkeypatched, so these pin the decision
logic rather than the machine. What matters is that a missing SDK and a missing
reader produce DIFFERENT reports -- an operator chasing the wrong one wastes a
day.

test_sdk_missing_is_not_reported_as_reader_missing is the important one: a
reader can be plugged in and still be unusable, and telling somebody their
hardware is broken when the problem is software sends them to the wrong fix.
"""
from __future__ import annotations

import pytest

from app.services import hardware_detect
from app.services.hardware_detect import (
    HardwareReport,
    HardwareState,
    detect_fingerprint_reader,
)


@pytest.fixture(autouse=True)
def _clear(monkeypatch):
    monkeypatch.setattr(hardware_detect, "_installed_sdk", lambda: None)
    monkeypatch.setattr(hardware_detect, "_listening_port", lambda: None)
    monkeypatch.setattr(hardware_detect, "_windows_reader_present", lambda: False)
    yield


def test_no_sdk_no_reader_reports_sdk_missing(monkeypatch):
    report = detect_fingerprint_reader()
    assert report.state is HardwareState.SDK_MISSING
    assert report.usable is False


def test_sdk_missing_is_not_reported_as_reader_missing():
    """A plugged-in reader with no SDK is not a hardware fault."""
    report = detect_fingerprint_reader()
    assert report.state is not HardwareState.NOT_CONNECTED
    assert "SDK" in report.detail


def test_sdk_and_agent_means_connected(monkeypatch):
    monkeypatch.setattr(hardware_detect, "_installed_sdk", lambda: "digitalpersona")
    monkeypatch.setattr(hardware_detect, "_listening_port", lambda: 1111)

    report = detect_fingerprint_reader()

    assert report.state is HardwareState.CONNECTED
    assert report.usable is True
    assert report.agent_port == 1111
    assert report.sdk_module == "digitalpersona"


def test_sdk_but_no_reader_reports_not_connected(monkeypatch):
    monkeypatch.setattr(hardware_detect, "_installed_sdk", lambda: "digitalpersona")

    report = detect_fingerprint_reader()

    assert report.state is HardwareState.NOT_CONNECTED
    assert report.usable is False


def test_sdk_and_enumerated_device_but_no_agent_is_connected(monkeypatch):
    """Windows sees the reader but nothing is listening yet."""
    monkeypatch.setattr(hardware_detect, "_installed_sdk", lambda: "digitalpersona")
    monkeypatch.setattr(hardware_detect, "_windows_reader_present", lambda: True)

    report = detect_fingerprint_reader()

    assert report.state is HardwareState.CONNECTED
    assert report.usable is True
    assert "agent" in report.detail.lower()


def test_report_is_json_safe():
    report = detect_fingerprint_reader()
    d = report.as_dict()
    assert set(d) == {"state", "usable", "detail", "agent_port", "sdk_module"}
    assert isinstance(d["state"], str)


def test_unsupported_platform_is_distinct_from_missing_sdk(monkeypatch):
    monkeypatch.setattr(hardware_detect.sys, "platform", "linux")
    report = detect_fingerprint_reader()
    assert report.state is HardwareState.UNSUPPORTED_PLATFORM


def test_camera_is_always_available_server_side():
    """Face capture runs in the browser, so the server never lacks a camera."""
    assert hardware_detect.detect_camera_available() is True