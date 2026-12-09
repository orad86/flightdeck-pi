"""The ImuLogger thread: .pchr session files, and disk errors that never kill it (ADR-0039)."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from queue import Queue

import pytest

from flightdeck_pi.app_state import AppState
from flightdeck_pi.config import LoggingConfig
from flightdeck_pi.imu_logger import ImuLogger
from tests._helpers import wait_until

_NOW = datetime(2026, 1, 1, 10, 0, 0, tzinfo=UTC)


def _config(tmp_path: Path) -> LoggingConfig:
    return LoggingConfig(
        internal_dir=str(tmp_path / "internal"),
        external_mount=str(tmp_path / "usb"),
        fsync_interval_s=0.0,
    )


def _separate_state(device: str = "internal") -> AppState:
    return AppState(device=device, enabled=True, imu_log_mode="separate")


def test_separate_mode_names_pchr_after_the_session_nmea(tmp_path: Path) -> None:
    """The .pchr twin takes the .nmea's stem, so the pair always matches."""
    state = _separate_state()
    state.recording.record_log_file("2026-01-01T09-59-59Z.nmea")
    queue: Queue[bytes] = Queue()
    queue.put(b"$PCHRA,1")
    log = ImuLogger(_config(tmp_path), state, queue, Queue(), now=lambda: _NOW)
    log.start()
    try:
        path = tmp_path / "internal" / "2026-01-01T09-59-59Z.pchr"
        assert wait_until(lambda: path.exists() and path.read_bytes() == b"$PCHRA,1\r\n")
    finally:
        log.request_stop()
        log.join(timeout=2)


def test_separate_mode_waits_for_the_nmea_name(tmp_path: Path) -> None:
    """IMU lines that arrive before the GNSS file opens wait, then land in its twin."""
    clock = [0.0]
    state = _separate_state()
    log = ImuLogger(
        _config(tmp_path), state, Queue(), Queue(), now=lambda: _NOW, monotonic=lambda: clock[0]
    )
    log._write(b"$PCHRA,1")
    log._write(b"$PCHRA,2")
    assert not (tmp_path / "internal").exists()  # nothing written yet
    state.recording.record_log_file("2026-01-01T10-00-01Z.nmea")
    log._write(b"$PCHRA,3")
    log._close_file()
    twin = tmp_path / "internal" / "2026-01-01T10-00-01Z.pchr"
    assert twin.read_bytes() == b"$PCHRA,1\r\n$PCHRA,2\r\n$PCHRA,3\r\n"


def test_separate_mode_names_itself_without_gps(tmp_path: Path) -> None:
    """With no GNSS file after the wait, the .pchr takes its own timestamp name."""
    clock = [0.0]
    state = _separate_state()
    log = ImuLogger(
        _config(tmp_path), state, Queue(), Queue(), now=lambda: _NOW, monotonic=lambda: clock[0]
    )
    log._write(b"$PCHRA,1")
    clock[0] = 3.5
    log._route_waiting()
    log._close_file()
    assert (tmp_path / "internal" / "2026-01-01T10-00-00Z.pchr").read_bytes() == b"$PCHRA,1\r\n"


def test_unified_mode_forwards_to_the_gnss_logger(tmp_path: Path) -> None:
    """Unified mode writes no .pchr: each line goes to the GNSS logger's queue."""
    state = AppState(enabled=True, imu_log_mode="unified")
    gnss_queue: Queue[bytes] = Queue()
    log = ImuLogger(_config(tmp_path), state, Queue(), gnss_queue, now=lambda: _NOW)
    log._write(b"$PCHRA,1")
    log._write(b"$PCHRA,2")
    assert [gnss_queue.get_nowait(), gnss_queue.get_nowait()] == [b"$PCHRA,1", b"$PCHRA,2"]
    assert not (tmp_path / "internal").exists()


def test_mode_switch_mid_session(tmp_path: Path) -> None:
    """Switching from separate to unified hands waiting lines on, in order."""
    state = _separate_state()
    gnss_queue: Queue[bytes] = Queue()
    log = ImuLogger(_config(tmp_path), state, Queue(), gnss_queue, now=lambda: _NOW)
    log._write(b"$PCHRA,1")  # waiting: no .nmea name yet
    state.recording.set_imu_log_mode("unified")
    log._write(b"$PCHRA,2")
    assert [gnss_queue.get_nowait(), gnss_queue.get_nowait()] == [b"$PCHRA,1", b"$PCHRA,2"]


def test_stopped_recording_drops_imu_lines(tmp_path: Path) -> None:
    """With recording off nothing is written or forwarded."""
    state = AppState(enabled=False, imu_log_mode="unified")
    gnss_queue: Queue[bytes] = Queue()
    log = ImuLogger(_config(tmp_path), state, Queue(), gnss_queue, now=lambda: _NOW)
    log._write(b"$PCHRA,1")
    assert gnss_queue.empty()


def test_fsync_errors_do_not_kill_the_thread(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A failing fsync is reported, and the thread keeps draining the queue."""

    def failing_fsync(fd: int) -> None:
        raise OSError("I/O error")

    monkeypatch.setattr("os.fsync", failing_fsync)
    state = _separate_state()
    queue: Queue[bytes] = Queue()
    log = ImuLogger(_config(tmp_path), state, queue, Queue(), now=lambda: _NOW)
    log.start()
    try:
        for i in range(10):
            queue.put(f"$PCHRA,{i}".encode())
        assert wait_until(queue.empty)
        assert log.is_alive()
    finally:
        log.request_stop()
        log.join(timeout=2)


def test_unmounted_external_is_never_created(tmp_path: Path) -> None:
    """With nothing mounted at the external path, the logger never mkdirs it."""
    state = _separate_state(device="external")
    state.recording.record_log_file("2026-01-01T10-00-00Z.nmea")
    log = ImuLogger(_config(tmp_path), state, Queue(), Queue(), now=lambda: _NOW)
    log._write(b"$PCHRA,1")  # must not raise
    log._close_file()
    assert not (tmp_path / "usb").exists()
