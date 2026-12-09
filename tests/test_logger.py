"""Integration tests for the Logger thread (per-session files, Start/Stop)."""

from __future__ import annotations

import contextlib
import json
import logging
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from queue import Queue

import pytest

from flightdeck_pi.app_state import AppState
from flightdeck_pi.config import DiskThresholds, LoggingConfig
from flightdeck_pi.logger import Logger
from tests._helpers import wait_until


def _config(tmp_path: Path, **overrides: object) -> LoggingConfig:
    """A LoggingConfig pointed at a temp directory (never pollutes the repo)."""
    return LoggingConfig(
        internal_dir=str(tmp_path / "internal"),
        external_mount=str(tmp_path / "external"),
        fsync_interval_s=0.05,
        **overrides,  # type: ignore[arg-type]
    )


@dataclass
class _Usage:
    """A stand-in for ``shutil.disk_usage``'s result (total/free bytes)."""

    total: int
    free: int


def _event_codes(caplog: pytest.LogCaptureFixture) -> list[str]:
    codes = []
    for record in caplog.records:
        with contextlib.suppress(ValueError, KeyError):
            codes.append(json.loads(record.getMessage())["code"])
    return codes


def test_writes_session_file_with_crlf(tmp_path: Path) -> None:
    """Recording on boot writes to a session file named by its UTC start time."""
    state = AppState(enabled=True)  # autostart -> session 1
    queue: Queue[bytes] = Queue()
    queue.put(b"$GPGGA,123519,4807.038,N*42")
    logger = Logger(
        _config(tmp_path), state, queue, now=lambda: datetime(2026, 6, 8, 12, 30, 0, tzinfo=UTC)
    )
    logger.start()
    try:
        path = tmp_path / "internal" / "2026-06-08T12-30-00Z.nmea"
        assert wait_until(path.exists)
        assert wait_until(lambda: path.read_bytes() == b"$GPGGA,123519,4807.038,N*42\r\n")
        assert wait_until(lambda: state.snapshot().logging.bytes_logged > 0)
        # The logger reports the opened filename back to the UI.
        assert wait_until(lambda: state.snapshot().logging.file_name == "2026-06-08T12-30-00Z.nmea")
    finally:
        logger.request_stop()
        logger.join(timeout=2)


def test_idle_writes_nothing(tmp_path: Path) -> None:
    """Booted idle (not recording), the queue is drained but nothing is written."""
    state = AppState(enabled=False)  # session 0, no file
    queue: Queue[bytes] = Queue()
    queue.put(b"$GPGGA,1*00")
    logger = Logger(_config(tmp_path), state, queue, now=lambda: datetime(2026, 6, 8, tzinfo=UTC))
    logger.start()
    try:
        assert wait_until(queue.empty)  # drained...
        assert not (tmp_path / "internal").exists()  # ...but no file created
    finally:
        logger.request_stop()
        logger.join(timeout=2)


def test_start_opens_a_new_session_file(tmp_path: Path) -> None:
    """A Start (session bump) closes the current file and opens a fresh one."""
    state = AppState(enabled=True)  # session 1
    queue: Queue[bytes] = Queue()
    clock = {"now": datetime(2026, 6, 8, 10, 0, 0, tzinfo=UTC)}
    logger = Logger(_config(tmp_path), state, queue, now=lambda: clock["now"])
    logger.start()
    try:
        queue.put(b"$GPGGA,one*00")
        first = tmp_path / "internal" / "2026-06-08T10-00-00Z.nmea"
        assert wait_until(lambda: first.exists() and b"one" in first.read_bytes())

        clock["now"] = datetime(2026, 6, 8, 10, 5, 0, tzinfo=UTC)
        state.recording.start()  # Start -> new session -> new file
        queue.put(b"$GPGGA,two*00")
        second = tmp_path / "internal" / "2026-06-08T10-05-00Z.nmea"
        assert wait_until(lambda: second.exists() and b"two" in second.read_bytes())
        assert b"two" not in first.read_bytes()  # the new session wrote to the new file
    finally:
        logger.request_stop()
        logger.join(timeout=2)


def test_stop_stops_writing(tmp_path: Path) -> None:
    """After Stop the queue still drains but nothing more reaches disk."""
    state = AppState(enabled=True)
    queue: Queue[bytes] = Queue()
    logger = Logger(_config(tmp_path), state, queue, now=lambda: datetime(2026, 6, 8, tzinfo=UTC))
    logger.start()
    try:
        path = tmp_path / "internal" / "2026-06-08T00-00-00Z.nmea"
        queue.put(b"$GPGGA,live*00")
        assert wait_until(lambda: path.exists() and b"live" in path.read_bytes())

        state.recording.stop()
        queue.put(b"$GPGGA,after*00")
        assert wait_until(queue.empty)  # drained
        assert b"after" not in path.read_bytes()  # but discarded while stopped
    finally:
        logger.request_stop()
        logger.join(timeout=2)


def test_drains_remaining_queue_on_stop(tmp_path: Path) -> None:
    """On shutdown the logger flushes whatever is still queued (never drops)."""
    state = AppState(enabled=True)
    queue: Queue[bytes] = Queue()
    for i in range(20):
        queue.put(f"$GPGGA,{i}*00".encode())
    logger = Logger(_config(tmp_path), state, queue, now=lambda: datetime(2026, 6, 8, tzinfo=UTC))
    logger.start()
    logger.request_stop()
    logger.join(timeout=2)

    path = tmp_path / "internal" / "2026-06-08T00-00-00Z.nmea"
    assert path.exists()
    assert path.read_bytes().count(b"\r\n") == 20


def test_low_disk_emits_warning(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    """5% free (below warn 10%, above crit 2%) surfaces EVT_DISK_LOW."""
    state = AppState(enabled=True)
    config = _config(tmp_path, disk=DiskThresholds(warn_pct=10.0, crit_pct=2.0))
    logger = Logger(
        config,
        state,
        Queue(),
        now=lambda: datetime(2026, 6, 8, tzinfo=UTC),
        disk_usage=lambda _: _Usage(total=1000, free=50),
    )
    with caplog.at_level(logging.INFO, logger="flightdeck_pi.events"):
        logger._check_disk()
    codes = _event_codes(caplog)
    assert "EVT_DISK_LOW" in codes
    assert "EVT_DISK_CRIT" not in codes


def test_critical_disk_emits_crit(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    """1% free (below crit 2%) surfaces EVT_DISK_CRIT, not the milder warning."""
    state = AppState(enabled=True)
    config = _config(tmp_path, disk=DiskThresholds(warn_pct=10.0, crit_pct=2.0))
    logger = Logger(
        config,
        state,
        Queue(),
        now=lambda: datetime(2026, 6, 8, tzinfo=UTC),
        disk_usage=lambda _: _Usage(total=1000, free=10),
    )
    with caplog.at_level(logging.INFO, logger="flightdeck_pi.events"):
        logger._check_disk()
    codes = _event_codes(caplog)
    assert "EVT_DISK_CRIT" in codes
    assert "EVT_DISK_LOW" not in codes


def test_healthy_disk_is_quiet(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    """Plenty of free space emits nothing."""
    state = AppState(enabled=True)
    logger = Logger(
        _config(tmp_path),
        state,
        Queue(),
        now=lambda: datetime(2026, 6, 8, tzinfo=UTC),
        disk_usage=lambda _: _Usage(total=1000, free=900),
    )
    with caplog.at_level(logging.INFO, logger="flightdeck_pi.events"):
        logger._check_disk()
    assert _event_codes(caplog) == []


def test_unmounted_device_does_not_crash(tmp_path: Path) -> None:
    """A disk_usage that raises OSError (device gone) is swallowed, not fatal."""
    state = AppState(enabled=True)

    def boom(_: str) -> _Usage:
        raise OSError("not mounted")

    logger = Logger(
        _config(tmp_path),
        state,
        Queue(),
        now=lambda: datetime(2026, 6, 8, tzinfo=UTC),
        disk_usage=boom,
    )
    logger._check_disk()  # must not raise


def test_queue_backlog_emits_event(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    """A queue past backlog_warn surfaces EVT_LOGGER_BACKLOG."""
    state = AppState(enabled=True)
    queue: Queue[bytes] = Queue()
    for i in range(5):
        queue.put(f"$GPGGA,{i}*00".encode())
    logger = Logger(
        _config(tmp_path, backlog_warn=3),
        state,
        queue,
        now=lambda: datetime(2026, 6, 8, tzinfo=UTC),
    )
    with caplog.at_level(logging.INFO, logger="flightdeck_pi.events"):
        logger._check_backlog()
    assert "EVT_LOGGER_BACKLOG" in _event_codes(caplog)
