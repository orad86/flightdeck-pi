"""Logger failure recovery (ADR-0039): disk errors never kill recording or lose lines silently.

These drive the logger's write path directly with a fake clock, so retry spacing
and the 5 s external-fallback window are deterministic. Disk failures are
simulated without hardware: a log "directory" that is really a file (mkdir fails),
an external mount point with nothing mounted, or an ``os.fsync`` that raises.
"""

from __future__ import annotations

import contextlib
import json
from datetime import UTC, datetime
from pathlib import Path
from queue import Queue

import pytest

from flightdeck_pi.app_state import AppState
from flightdeck_pi.config import LoggingConfig
from flightdeck_pi.logger import Logger
from tests._helpers import wait_until

_NOW = datetime(2026, 1, 1, 10, 0, 0, tzinfo=UTC)
_FILE = "2026-01-01T10-00-00Z.nmea"


class _Clock:
    """A settable monotonic clock."""

    def __init__(self) -> None:
        self.t = 1000.0

    def __call__(self) -> float:
        return self.t


def _config(tmp_path: Path, **overrides: object) -> LoggingConfig:
    return LoggingConfig(
        internal_dir=str(tmp_path / "internal"),
        external_mount=str(tmp_path / "usb"),
        state_file=str(tmp_path / "state.json"),
        fsync_interval_s=0.0,
        **overrides,  # type: ignore[arg-type]
    )


def _logger(config: LoggingConfig, state: AppState, clock: _Clock) -> Logger:
    return Logger(config, state, Queue(), now=lambda: _NOW, monotonic=clock)


def _event_codes(caplog: pytest.LogCaptureFixture) -> list[str]:
    codes = []
    for record in caplog.records:
        with contextlib.suppress(ValueError, KeyError):
            codes.append(json.loads(record.getMessage())["code"])
    return codes


def _break_dir(path: Path) -> None:
    """Make ``path`` unusable as a log directory: a plain file sits there."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("not a directory")


def test_fsync_error_does_not_kill_logger_and_recovers(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """An fsync OSError is reported and the file reopened; later lines still land on disk."""
    state, clock = AppState(enabled=True), _Clock()
    log = _logger(_config(tmp_path), state, clock)
    log._write(b"$A")

    def failing_fsync(fd: int) -> None:
        raise OSError("I/O error")

    monkeypatch.setattr("os.fsync", failing_fsync)
    log._maybe_fsync()  # must not raise
    assert "EVT_LOG_WRITE_ERROR" in _event_codes(caplog)
    assert state.snapshot().logging.write_failing

    monkeypatch.undo()
    clock.t += 1.5  # past the retry interval
    log._write(b"$B")
    log._close_file()
    assert (tmp_path / "internal" / _FILE).read_bytes() == b"$A\r\n$B\r\n"
    assert not state.snapshot().logging.write_failing


def test_failed_lines_are_held_and_written_in_order_when_disk_returns(tmp_path: Path) -> None:
    """While the disk refuses writes no line is lost; they are flushed in order on recovery."""
    state, clock = AppState(enabled=True), _Clock()
    internal = tmp_path / "internal"
    _break_dir(internal)
    log = _logger(_config(tmp_path), state, clock)
    for line in (b"$1", b"$2", b"$3"):
        log._write(line)
        clock.t += 0.4
    assert state.snapshot().logging.write_failing

    internal.unlink()  # the disk "comes back"
    clock.t += 1.5
    log._flush_pending()
    log._close_file()
    assert (internal / _FILE).read_bytes() == b"$1\r\n$2\r\n$3\r\n"
    assert state.snapshot().logging.lines_lost == 0
    assert not state.snapshot().logging.write_failing


def test_external_failure_falls_back_to_internal(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """A failing external device moves recording to internal after 5 s, keeping every line."""
    state, clock = AppState(device="external", enabled=True), _Clock()
    # require_mount=True and nothing is mounted at tmp_path/usb: every open fails.
    log = _logger(_config(tmp_path), state, clock)
    log._write(b"$1")
    clock.t += 2.0
    log._write(b"$2")
    assert state.snapshot().logging.device == "external"  # still riding out the failure

    clock.t += 3.5  # 5.5 s since the first failure
    log._write(b"$3")
    snap = state.snapshot().logging
    assert snap.device == "internal"
    assert snap.fell_back_to_internal
    assert "EVT_LOG_DEVICE_FALLBACK" in _event_codes(caplog)

    log._write(b"$4")  # the retry right after a fallback is immediate
    log._close_file()
    assert (tmp_path / "internal" / _FILE).read_bytes() == b"$1\r\n$2\r\n$3\r\n$4\r\n"
    assert json.loads((tmp_path / "state.json").read_text())["device"] == "internal"
    assert not (tmp_path / "usb").exists()  # never mkdir'd an empty mount point


def test_buffer_overflow_counts_lost_lines(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """Lines past ``retry_buffer_lines`` are counted as lost, and the buffer stays bounded."""
    state, clock = AppState(enabled=True), _Clock()
    _break_dir(tmp_path / "internal")
    log = _logger(_config(tmp_path, retry_buffer_lines=3), state, clock)
    for i in range(5):
        log._write(f"${i}".encode())
    assert len(log._pending) == 3
    assert state.snapshot().logging.lines_lost == 2
    assert "EVT_LOG_LINES_LOST" in _event_codes(caplog)


def test_stop_with_unwritable_lines_counts_them_lost(tmp_path: Path) -> None:
    """Stopping while held lines still can't be written counts them, never drops silently."""
    state, clock = AppState(enabled=True), _Clock()
    _break_dir(tmp_path / "internal")
    log = _logger(_config(tmp_path), state, clock)
    log._write(b"$1")
    log._write(b"$2")
    state.recording.stop()
    log._write(b"$3")  # arrives after Stop: discarded as always
    assert state.snapshot().logging.lines_lost == 2
    assert not log._pending


def test_operator_device_choice_clears_fallback_notice() -> None:
    """Picking a device again clears the "fell back to internal" notice."""
    state = AppState(device="external", enabled=True)
    state.recording.fall_back_to_internal()
    assert state.snapshot().logging.fell_back_to_internal
    state.recording.set_device(device="external")
    assert not state.snapshot().logging.fell_back_to_internal


def test_logger_thread_survives_persistent_fsync_errors(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The real thread keeps running (and heartbeating) while every fsync fails."""

    def failing_fsync(fd: int) -> None:
        raise OSError("I/O error")

    monkeypatch.setattr("os.fsync", failing_fsync)
    state = AppState(enabled=True)
    queue: Queue[bytes] = Queue()
    log = Logger(_config(tmp_path), state, queue, now=lambda: _NOW)
    log.start()
    try:
        for i in range(20):
            queue.put(f"${i}".encode())
        assert wait_until(queue.empty)
        assert wait_until(lambda: state.snapshot().logging.write_failing)
        assert log.is_alive()
    finally:
        log.request_stop()
        log.join(timeout=3)
