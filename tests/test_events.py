"""Tests for event codes, severity mapping, and emission."""

from __future__ import annotations

import json

from flightdeck_pi.events import (
    SEVERITY,
    EventCode,
    Severity,
    build_event,
    emit_event,
)


def test_every_code_has_a_severity() -> None:
    """No EventCode may exist without a severity (and a docs row)."""
    for code in EventCode:
        assert code in SEVERITY


def test_known_severities() -> None:
    """A couple of anchor codes have the expected severity."""
    assert SEVERITY[EventCode.DISK_CRIT] is Severity.CRIT
    assert SEVERITY[EventCode.STARTUP] is Severity.INFO
    assert SEVERITY[EventCode.BROADCAST_DROP] is Severity.WARN


def test_build_event_shape() -> None:
    """A built event carries ts/code/severity plus any context fields, and is JSON-able."""
    record = build_event(EventCode.DISK_LOW, ts="2026-06-07T00:00:00Z", free_pct=7)
    assert record["ts"] == "2026-06-07T00:00:00Z"
    assert record["code"] == "EVT_DISK_LOW"
    assert record["severity"] == "warn"
    assert record["free_pct"] == 7
    json.dumps(record)  # must be serialisable


def test_emit_event_does_not_raise() -> None:
    """Emitting an event must never raise, even with odd context fields."""
    emit_event(EventCode.STARTUP, version="0.1.3")
