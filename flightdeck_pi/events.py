"""Structured operational events.

Threading role: emission is thread-safe (it goes through stdlib ``logging``),
so any thread may call :func:`emit_event`. State ownership: none.

Every notable thing the app does — startup, a reconnect, a dropped sentence, low
disk — is emitted as a stable ``EVT_*`` code with a severity and context fields,
serialised as one JSON object per line. Operators (and tests) get a machine- and
human-readable trail.

Each code here MUST have a matching row in ``docs/10-event-codes.md`` (a test
checks every code has a severity). Emission never raises: a logging failure must
never crash the data path.
"""

from __future__ import annotations

import json
import logging
from datetime import UTC, datetime
from enum import StrEnum
from typing import Any

_logger = logging.getLogger("flightdeck_pi.events")


class Severity(StrEnum):
    """How much an event should worry the operator."""

    INFO = "info"  # normal operation, no action needed
    WARN = "warn"  # degraded; keep an eye on it
    CRIT = "crit"  # recording integrity at risk; act now


class EventCode(StrEnum):
    """Stable event identifiers. Values are written verbatim to the event log.

    Keep this list in sync with ``docs/10-event-codes.md``.
    """

    STARTUP = "EVT_STARTUP"
    SHUTDOWN = "EVT_SHUTDOWN"
    CONFIG_LOADED = "EVT_CONFIG_LOADED"

    PORT_AUTODETECT = "EVT_PORT_AUTODETECT"
    PORT_OPEN = "EVT_PORT_OPEN"
    PORT_CLOSED = "EVT_PORT_CLOSED"
    PORT_RECONNECT = "EVT_PORT_RECONNECT"
    STALE_STREAM = "EVT_STALE_STREAM"

    LOGGER_BACKLOG = "EVT_LOGGER_BACKLOG"
    LOG_WRITE_ERROR = "EVT_LOG_WRITE_ERROR"
    LOG_DEVICE_FALLBACK = "EVT_LOG_DEVICE_FALLBACK"
    LOG_LINES_LOST = "EVT_LOG_LINES_LOST"
    DISK_LOW = "EVT_DISK_LOW"
    DISK_CRIT = "EVT_DISK_CRIT"

    PARSER_MALFORMED = "EVT_PARSER_MALFORMED"

    BROADCAST_CLIENT_CONNECT = "EVT_BROADCAST_CLIENT_CONNECT"
    BROADCAST_CLIENT_DISCONNECT = "EVT_BROADCAST_CLIENT_DISCONNECT"
    BROADCAST_DROP = "EVT_BROADCAST_DROP"

    WORKER_STALL = "EVT_WORKER_STALL"
    WORKER_DIED = "EVT_WORKER_DIED"


# The single source of truth for severity. Every EventCode must appear here.
SEVERITY: dict[EventCode, Severity] = {
    EventCode.STARTUP: Severity.INFO,
    EventCode.SHUTDOWN: Severity.INFO,
    EventCode.CONFIG_LOADED: Severity.INFO,
    EventCode.PORT_AUTODETECT: Severity.INFO,
    EventCode.PORT_OPEN: Severity.INFO,
    EventCode.PORT_CLOSED: Severity.WARN,
    EventCode.PORT_RECONNECT: Severity.WARN,
    EventCode.STALE_STREAM: Severity.WARN,
    EventCode.LOGGER_BACKLOG: Severity.WARN,
    EventCode.LOG_WRITE_ERROR: Severity.CRIT,
    EventCode.LOG_DEVICE_FALLBACK: Severity.CRIT,
    EventCode.LOG_LINES_LOST: Severity.CRIT,
    EventCode.DISK_LOW: Severity.WARN,
    EventCode.DISK_CRIT: Severity.CRIT,
    EventCode.PARSER_MALFORMED: Severity.INFO,
    EventCode.BROADCAST_CLIENT_CONNECT: Severity.INFO,
    EventCode.BROADCAST_CLIENT_DISCONNECT: Severity.INFO,
    EventCode.BROADCAST_DROP: Severity.WARN,
    EventCode.WORKER_STALL: Severity.CRIT,
    EventCode.WORKER_DIED: Severity.CRIT,
}

# Maps our severity to a stdlib logging level for the underlying handler.
_LOG_LEVEL: dict[Severity, int] = {
    Severity.INFO: logging.INFO,
    Severity.WARN: logging.WARNING,
    Severity.CRIT: logging.CRITICAL,
}


def build_event(code: EventCode, *, ts: str, **fields: Any) -> dict[str, Any]:
    """Build the event record dict. Pure (time is passed in), so it is testable.

    Reserved keys ``ts``/``code``/``severity`` always come first; caller
    ``fields`` add context (and must be JSON-serialisable).
    """
    record: dict[str, Any] = {
        "ts": ts,
        "code": str(code),
        "severity": str(SEVERITY[code]),
    }
    record.update(fields)
    return record


def emit_event(code: EventCode, **fields: Any) -> None:
    """Emit one event as a JSON line. Never raises.

    Call this from anywhere; it stamps the current UTC time, serialises the
    record, and logs it at the level matching the code's severity.
    """
    try:
        record = build_event(code, ts=_now_iso(), **fields)
        _logger.log(_LOG_LEVEL[SEVERITY[code]], json.dumps(record))
    except Exception:
        # Emitting an event must never crash a worker — swallow and log locally.
        _logger.exception("failed to emit event %s", code)


def _now_iso() -> str:
    """Current UTC time as an ISO-8601 string, e.g. "2026-06-07T12:34:56Z"."""
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
