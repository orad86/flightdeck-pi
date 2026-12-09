"""Recording store: the recording session the logger follows (ADR-0005, ADR-0039).

Operator commands (Start/Stop, device) come from the web layer; the logger
thread reports what it opened, wrote and any storage failure. The logger reads
the session through ``AppState.snapshot().logging``.
"""

from __future__ import annotations

import threading
from dataclasses import dataclass, replace


@dataclass(frozen=True)
class LoggingStatus:
    """The current recording session as the UI shows it.

    ``session`` increments on every Start so the logger opens a NEW file each
    time (and a Start while already recording closes the old file and opens a
    fresh one). ``file_name`` is the basename the logger reports once it opens.
    ``imu_log_mode`` says where IMU sentences go: ``unified`` into the ``.nmea``
    file, ``separate`` into a ``.pchr`` file named after it.
    """

    device: str = "internal"
    enabled: bool = False
    bytes_logged: int = 0
    last_write_utc: str | None = None
    session: int = 0
    file_name: str | None = None
    # Free space on the active logging device, percent (0 to 100), or None until the
    # logger's health check has run. Advisory only: it never gates recording.
    disk_free_pct: float | None = None
    # Failure recovery (ADR-0039), all written by the logger thread:
    # ``write_failing`` is True while the disk refuses writes and lines wait in the
    # logger's memory buffer (the UI shows NOT RECORDING). ``fell_back_to_internal``
    # is True after the logger moved recording off a failed external device; it
    # stays set until the operator picks a device again. ``lines_lost`` counts
    # lines that overflowed the buffer since boot. It never resets, so a loss can
    # never be hidden.
    write_failing: bool = False
    fell_back_to_internal: bool = False
    lines_lost: int = 0
    imu_log_mode: str = "unified"


class RecordingStore:
    """The recording session: operator commands plus what the logger reports."""

    def __init__(
        self,
        lock: threading.Lock,
        *,
        device: str,
        enabled: bool,
        imu_log_mode: str = "unified",
    ) -> None:
        self._lock = lock
        # session starts at 1 when we boot recording, so the logger opens a file.
        self.status = LoggingStatus(
            device=device,
            enabled=enabled,
            session=1 if enabled else 0,
            imu_log_mode=imu_log_mode,
        )

    # ------------------------------------------------------ operator commands
    def start(self) -> None:
        """Begin a new recording session: bump ``session`` so the logger opens a
        fresh file (closing any file still open — also the crash-recovery path),
        and reset the per-session byte count."""
        with self._lock:
            self.status = replace(
                self.status,
                enabled=True,
                bytes_logged=0,
                last_write_utc=None,
                session=self.status.session + 1,
                file_name=None,
            )

    def stop(self) -> None:
        """Stop recording: the logger closes the current file; the session stays."""
        with self._lock:
            self.status = replace(self.status, enabled=False)

    def set_device(self, *, device: str) -> None:
        """Change the log target device (the logger reopens under the new dir).

        An operator choice also clears the "fell back to internal" notice.
        """
        with self._lock:
            self.status = replace(self.status, device=device, fell_back_to_internal=False)

    def set_imu_log_mode(self, mode: str) -> None:
        """Choose where IMU sentences are recorded: ``unified`` or ``separate``.

        Takes effect on the next IMU line, in the same session.
        """
        with self._lock:
            self.status = replace(self.status, imu_log_mode=mode)

    # ------------------------------------------------- reported by the logger
    def fall_back_to_internal(self) -> None:
        """The logger gave up on a failed external device and moved to internal."""
        with self._lock:
            self.status = replace(self.status, device="internal", fell_back_to_internal=True)

    def record_write_failing(self, failing: bool) -> None:
        """The logger reports whether the disk is currently refusing writes."""
        with self._lock:
            if self.status.write_failing != failing:
                self.status = replace(self.status, write_failing=failing)

    def record_lines_lost(self, count: int = 1) -> None:
        """Count lines that overflowed the logger's retry buffer (never silent)."""
        with self._lock:
            self.status = replace(self.status, lines_lost=self.status.lines_lost + count)

    def record_log_file(self, name: str) -> None:
        """The logger reports the basename it just opened for this session."""
        with self._lock:
            self.status = replace(self.status, file_name=name)

    def record_logged_bytes(self, count: int, *, ts: str) -> None:
        """Record that ``count`` bytes were written to disk at time ``ts``."""
        with self._lock:
            self.status = replace(
                self.status, bytes_logged=self.status.bytes_logged + count, last_write_utc=ts
            )

    def record_disk_free_pct(self, free_pct: float) -> None:
        """Publish the logger's latest free-space percent (advisory only; the
        DISK_LOW/DISK_CRIT events come from the same check)."""
        with self._lock:
            self.status = replace(self.status, disk_free_pct=free_pct)
