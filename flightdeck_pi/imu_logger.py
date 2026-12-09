"""The ImuLogger thread: route raw IMU sentences to the active recording.

Threading role: one thread, the IMU recording sink, created whenever the IMU is
enabled. Each line goes where ``LoggingStatus.imu_log_mode`` says, read live so
the operator can switch modes from the UI mid-session:

  - ``unified``: the line is handed to the GNSS logger's queue and lands in the
    session's ``.nmea`` file, interleaved with the GPS sentences.
  - ``separate``: the line is written to a ``.pchr`` file named after the
    session's ``.nmea`` (same stem), so the pair always matches. Until the GNSS
    logger has named this session's file, lines wait in a small buffer; with no
    GNSS file after ``_NAME_WAIT_S`` (no GPS attached) the ``.pchr`` takes its own
    timestamp name instead.

It derives session and device from the *same* LoggingStatus as the GNSS logger,
so Start/Stop and a device change control both files in lockstep. It does not
update the byte counters (the GNSS logger owns that readout).

Failure mode: never raises out of ``run``; write, fsync and close errors are
emitted as EVT_LOG_WRITE_ERROR (rate-limited) and the file is reopened on the next
line. Unlike the GNSS logger it keeps no retry buffer: IMU lines are secondary,
display-oriented data (ADR-0007), so a failed IMU line is dropped. It follows the
GNSS logger's device, including an automatic fallback to internal (ADR-0039).
"""

from __future__ import annotations

import os
import time
from collections import deque
from collections.abc import Callable
from contextlib import suppress
from datetime import UTC, datetime
from pathlib import Path
from queue import Empty, Queue
from typing import BinaryIO

from flightdeck_pi._util import RateLimiter
from flightdeck_pi.app_state import AppState, LoggingStatus
from flightdeck_pi.config import LoggingConfig
from flightdeck_pi.events import EventCode, emit_event
from flightdeck_pi.storage import external_present
from flightdeck_pi.threads import StoppableThread

_POLL_TIMEOUT_S = 0.5
# Separate mode: how long IMU lines wait for the GNSS logger to name the session's
# .nmea file before the .pchr takes a name of its own (GPS absent or silent).
_NAME_WAIT_S = 3.0
# Cap on lines waiting for that name (~30 s of UM7 output); the oldest drop first.
_MAX_WAITING_LINES = 2000


class ImuLogger(StoppableThread):
    def __init__(
        self,
        config: LoggingConfig,
        state: AppState,
        imu_raw_queue: Queue[bytes],
        gnss_raw_queue: Queue[bytes],
        *,
        now: Callable[[], datetime] = lambda: datetime.now(UTC),
        monotonic: Callable[[], float] = time.monotonic,
    ) -> None:
        super().__init__(name="imu-logger")
        self._config = config
        self._state = state
        self._queue = imu_raw_queue
        self._gnss_queue = gnss_raw_queue
        self._now = now
        self._monotonic = monotonic

        self._file: BinaryIO | None = None
        self._file_dir: str | None = None
        self._file_session: int | None = None
        # The .pchr basename, fixed once per session (see _pchr_name).
        self._name_session: int | None = None
        self._file_name: str | None = None
        # Separate mode: lines waiting for the session's .nmea name.
        self._waiting: deque[bytes] = deque(maxlen=_MAX_WAITING_LINES)
        self._waiting_since: float | None = None
        self._waiting_wall: datetime | None = None
        self._last_fsync = monotonic()
        self._write_error_limiter = RateLimiter(5.0, clock=monotonic)

    def run(self) -> None:
        """Drain and route until stopped, then drain whatever remains and close."""
        try:
            while not self.stopping:
                if not self._drain_one(block=True):
                    self._route_waiting()  # the name may have arrived, or timed out
                self._maybe_fsync()
            # Shutdown: flush anything still queued so no recorded data is lost.
            while self._drain_one(block=False):
                pass
            self._route_waiting(force=True)
        finally:
            self._close_file()

    def _drain_one(self, *, block: bool) -> bool:
        """Handle a single queued line. Returns False when the queue is empty."""
        try:
            line = self._queue.get(timeout=_POLL_TIMEOUT_S) if block else self._queue.get_nowait()
        except Empty:
            return False
        self._write(line)
        return True

    def _write(self, line: bytes) -> None:
        """Route one sentence per the current recording state and IMU log mode."""
        snapshot = self._state.snapshot().logging
        if not snapshot.enabled:
            self._close_file()
            self._clear_waiting()
            return
        if snapshot.imu_log_mode == "unified":
            self._close_file()
            self._forward_waiting()
            self._gnss_queue.put(line)
            return
        if self._waiting_since is None:
            self._waiting_since = self._monotonic()
            self._waiting_wall = self._now()
        self._waiting.append(line)
        self._route_waiting(snapshot)

    def _route_waiting(self, snapshot: LoggingStatus | None = None, *, force: bool = False) -> None:
        """Write the waiting lines to the .pchr file once its name is known."""
        if not self._waiting:
            return
        snapshot = snapshot or self._state.snapshot().logging
        if not snapshot.enabled:
            self._clear_waiting()
            return
        if snapshot.imu_log_mode == "unified":
            self._forward_waiting()
            return
        name = self._pchr_name(snapshot, force=force)
        if name is None:
            return
        lines = list(self._waiting)
        self._clear_waiting()
        try:
            file = self._ensure_file(snapshot.device, snapshot.session, name)
            for waiting_line in lines:
                file.write(waiting_line + b"\r\n")
        except OSError as exc:
            self._report_failure(snapshot.device, exc)

    def _pchr_name(self, snapshot: LoggingStatus, *, force: bool) -> str | None:
        """The session's .pchr basename, or None while it should wait for the .nmea.

        Fixed once per session: the .nmea stem when the GNSS logger has opened its
        file, otherwise (after ``_NAME_WAIT_S``, or at shutdown) a timestamp name.
        """
        if self._name_session == snapshot.session and self._file_name is not None:
            return self._file_name
        name: str | None = None
        if snapshot.file_name and snapshot.file_name.endswith(".nmea"):
            name = snapshot.file_name[: -len(".nmea")] + ".pchr"
        elif force or (
            self._waiting_since is not None
            and self._monotonic() - self._waiting_since >= _NAME_WAIT_S
        ):
            started = self._waiting_wall or self._now()
            name = started.strftime("%Y-%m-%dT%H-%M-%SZ") + ".pchr"
        if name is not None:
            self._name_session = snapshot.session
            self._file_name = name
        return name

    def _forward_waiting(self) -> None:
        """Unified mode: hand any lines still waiting to the GNSS logger, in order."""
        for waiting_line in self._waiting:
            self._gnss_queue.put(waiting_line)
        self._clear_waiting()

    def _clear_waiting(self) -> None:
        self._waiting.clear()
        self._waiting_since = None
        self._waiting_wall = None

    def _report_failure(self, device: str, exc: OSError) -> None:
        """Close the file (reopened on the next line) and emit a rate-limited event."""
        self._close_file()
        if self._write_error_limiter.allow():
            emit_event(EventCode.LOG_WRITE_ERROR, device=device, error=str(exc), source="imu")

    def _ensure_file(self, device: str, session: int, name: str) -> BinaryIO:
        """Return the open file for this session + device, reopening as needed."""
        directory = self._directory_for(device)
        if self._file is None or directory != self._file_dir or session != self._file_session:
            self._close_file()
            if device == "external" and not external_present(
                directory, require_mount=self._config.external_require_mount
            ):
                # Never mkdir an empty mount point (logs would land on the SD root).
                raise OSError(f"nothing mounted at {directory}")
            Path(directory).mkdir(parents=True, exist_ok=True)
            self._file = Path(directory, name).open("ab")  # noqa: SIM115
            self._file_dir = directory
            self._file_session = session
        return self._file

    def _maybe_fsync(self) -> None:
        if self._file is None:
            return
        now = self._monotonic()
        if now - self._last_fsync >= self._config.fsync_interval_s:
            self._last_fsync = now
            # A failing disk must not kill the thread (ADR-0039).
            try:
                self._file.flush()
                os.fsync(self._file.fileno())
            except OSError as exc:
                self._report_failure(self._state.snapshot().logging.device, exc)

    def _close_file(self) -> None:
        if self._file is None:
            return
        try:
            self._file.flush()
            os.fsync(self._file.fileno())
        except OSError:
            pass  # closing anyway
        finally:
            with suppress(OSError):  # close() flushes again; can fail on a dead device
                self._file.close()
            self._file = None

    def _directory_for(self, device: str) -> str:
        if device == "external":
            return self._config.external_mount
        return self._config.internal_dir
