"""The Logger thread: drain raw NMEA to per-session files. Never blocks/drops.

Threading role: one thread, the *sink* for recording. It owns the open log
file. It drains the **unbounded** raw-log queue and appends each sentence to the
current recording session's file on the active device, with periodic ``fsync``.

Recording sessions (ADR-0005): the appliance auto-records on boot (one file per
session, named by its UTC start time). A **Start** bumps ``LoggingStatus.session``
so this thread closes the current file and opens a fresh one — which also
recovers an orphaned file after a UI crash. **Stop** closes the file. There is
no midnight rollover; a session is one file from Start to Stop.

Why unbounded + last-to-stop: recording integrity is the top priority. A slow
disk grows the queue (surfaced elsewhere as a backlog/disk event) rather than
dropping data, and on shutdown this thread drains whatever remains before the
process exits.

Operator controls (recording on/off, device, session) are read live from
AppState: while stopped we still drain the queue (so the reader never blocks)
but discard instead of writing. Switching device reopens the file under the new
directory, keeping the same session filename.

Failure mode (ADR-0039): a write/open/fsync error never kills the thread. The
line stays in a bounded in-memory retry buffer and the file is reopened about
once a second (EVT_LOG_WRITE_ERROR, rate-limited). If the *external* device keeps
failing for ``_FALLBACK_AFTER_S``, recording moves to the internal SD
(EVT_LOG_DEVICE_FALLBACK) and the held lines go there. Lines that overflow the
buffer are counted (``lines_lost``, EVT_LOG_LINES_LOST), never dropped silently.
"""

from __future__ import annotations

import os
import shutil
import time
from collections import deque
from collections.abc import Callable
from contextlib import suppress
from datetime import UTC, datetime
from pathlib import Path
from queue import Empty, Queue
from typing import BinaryIO, Protocol

from flightdeck_pi._util import RateLimiter
from flightdeck_pi.app_state import AppState
from flightdeck_pi.config import LoggingConfig
from flightdeck_pi.events import EventCode, emit_event
from flightdeck_pi.storage import external_present, write_logging_state
from flightdeck_pi.threads import StoppableThread

# How long a queue read blocks before we loop to check fsync timing and stop.
_POLL_TIMEOUT_S = 0.5
# How often to run the disk/backlog health check (separate from the per-line
# loop so we don't stat the filesystem on every sentence).
_HEALTH_CHECK_INTERVAL_S = 5.0
# Don't re-emit the same health warning more often than this.
_HEALTH_EVENT_INTERVAL_S = 60.0
# While the disk refuses writes, try to reopen the file at most this often. Each
# attempt is a cheap open(); retrying on every sentence would only spam syscalls.
_RETRY_INTERVAL_S = 1.0
# How long the external device may keep failing before recording moves to the
# internal SD. Long enough to ride out a brief USB hiccup, short enough that the
# retry buffer holds only a few seconds of data when we switch (ADR-0039).
_FALLBACK_AFTER_S = 5.0
# Rate limit for the lines-lost event (the counter itself is exact).
_LINES_LOST_EVENT_INTERVAL_S = 10.0


class _ExternalNotMountedError(OSError):
    """The external device was selected but nothing is mounted at its path."""


class _DiskUsage(Protocol):
    """The slice of ``shutil.disk_usage``'s result we use (total/free bytes)."""

    @property
    def total(self) -> int: ...
    @property
    def free(self) -> int: ...


# Injectable so the health check is unit-testable without a real filesystem.
DiskUsageFn = Callable[[str], _DiskUsage]


def _default_disk_usage(path: str) -> _DiskUsage:
    """Adapter so ``shutil.disk_usage``'s wider signature fits :data:`DiskUsageFn`."""
    return shutil.disk_usage(path)


class Logger(StoppableThread):
    def __init__(
        self,
        config: LoggingConfig,
        state: AppState,
        raw_log_queue: Queue[bytes],
        *,
        now: Callable[[], datetime] = lambda: datetime.now(UTC),
        monotonic: Callable[[], float] = time.monotonic,
        disk_usage: DiskUsageFn = _default_disk_usage,
    ) -> None:
        super().__init__(name="logger", monotonic=monotonic)
        self._config = config
        self._state = state
        self._queue = raw_log_queue
        self._now = now
        self._monotonic = monotonic
        self._disk_usage = disk_usage

        self._file: BinaryIO | None = None
        self._file_dir: str | None = None  # directory of the open file
        self._file_session: int | None = None  # session the open file belongs to
        self._file_name: str | None = None  # basename, fixed at session start
        self._last_fsync = monotonic()
        self._write_error_limiter = RateLimiter(5.0, clock=monotonic)

        # Failure recovery (ADR-0039). Every line goes through ``_pending`` and
        # leaves it only once written, so a failed write never loses the line.
        # Bounded by ``retry_buffer_lines``; overflow is counted, never silent.
        self._pending: deque[bytes] = deque()
        self._failing_since: float | None = None  # monotonic time the failure began
        self._next_retry_at = 0.0
        self._lines_lost_limiter = RateLimiter(_LINES_LOST_EVENT_INTERVAL_S, clock=monotonic)

        # Health monitoring (disk space + queue backlog). Each warning has its
        # own rate limiter so a low-disk warning doesn't mute a backlog warning.
        self._last_health_check = monotonic()
        self._disk_warn_limiter = RateLimiter(_HEALTH_EVENT_INTERVAL_S, clock=monotonic)
        self._disk_crit_limiter = RateLimiter(_HEALTH_EVENT_INTERVAL_S, clock=monotonic)
        self._backlog_limiter = RateLimiter(_HEALTH_EVENT_INTERVAL_S, clock=monotonic)

    def run(self) -> None:
        """Drain and write until stopped, then drain whatever remains and close."""
        try:
            while not self.stopping:
                self._drain_one(block=True)
                self._flush_pending()  # retries held lines even when no new line arrives
                self._maybe_fsync()
                self._maybe_check_health()
                # Beat after a full loop: if a write/fsync hangs (e.g. a yanked
                # USB drive), we stop beating and the watchdog raises the alarm.
                self.heartbeat()
            # Shutdown: flush anything still queued so no recorded data is lost.
            while self._drain_one(block=False):
                pass
            self._flush_pending(force=True)
            self._count_lost(len(self._pending))  # the disk never came back
            self._pending.clear()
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
        """Append one sentence to the active session file (if recording is on)."""
        snapshot = self._state.snapshot().logging
        if not snapshot.enabled:
            # Stop (or boot-idle): drain + discard new lines. Lines still held from
            # before the Stop get one last write attempt; if the disk is still
            # failing they are counted as lost, never silently dropped.
            if self._pending:
                self._flush_pending(force=True)
                self._count_lost(len(self._pending))
                self._pending.clear()
            self._close_file()
            return
        self._hold(line)
        self._flush_pending()

    def _hold(self, line: bytes) -> None:
        """Queue a line for writing; count it as lost if the retry buffer is full.

        When full we keep the *older* lines: the file then stays continuous up
        to the failure, with one gap, rather than many scattered holes.
        """
        if len(self._pending) >= self._config.retry_buffer_lines:
            self._count_lost(1)
            return
        self._pending.append(line)

    def _flush_pending(self, *, force: bool = False) -> None:
        """Write every held line, oldest first. On failure keep them for a retry.

        While a failure is ongoing, retries are spaced ``_RETRY_INTERVAL_S`` apart
        unless ``force`` (shutdown / Stop) asks for an immediate final attempt.
        """
        if not self._pending:
            return
        if not force and self._monotonic() < self._next_retry_at:
            return
        snapshot = self._state.snapshot().logging
        try:
            file = self._ensure_file(snapshot.device, snapshot.session)
            while self._pending:
                written = file.write(self._pending[0] + b"\r\n")  # restore the terminator
                self._pending.popleft()  # only after the write succeeded
                self._state.recording.record_logged_bytes(written, ts=self._iso_now())
        except OSError as exc:
            self._on_write_failure(snapshot.device, exc)
            return
        if self._failing_since is not None:
            self._failing_since = None
            self._state.recording.record_write_failing(False)

    def _on_write_failure(self, device: str, exc: OSError) -> None:
        """Close the file, schedule a retry, and fall back to internal if needed."""
        self._close_file()
        now = self._monotonic()
        if self._failing_since is None:
            self._failing_since = now
            self._state.recording.record_write_failing(True)
        self._next_retry_at = now + _RETRY_INTERVAL_S
        if self._write_error_limiter.allow():
            emit_event(
                EventCode.LOG_WRITE_ERROR,
                device=device,
                error=str(exc),
                held_lines=len(self._pending),
            )
        if device == "external" and now - self._failing_since >= _FALLBACK_AFTER_S:
            self._fall_back_to_internal(exc)

    def _fall_back_to_internal(self, exc: OSError) -> None:
        """Move recording off a failed external device onto the internal SD.

        Goes through AppState like an operator device change, so the UI, the IMU
        logger and the web layer all follow. Persisted so a reboot doesn't return
        to the dead drive. The next flush (immediately) writes the held lines to
        the same session filename under the internal directory.
        """
        self._state.recording.fall_back_to_internal()
        emit_event(
            EventCode.LOG_DEVICE_FALLBACK,
            from_device="external",
            to_device="internal",
            error=str(exc),
            held_lines=len(self._pending),
        )
        snapshot = self._state.snapshot().logging
        # Recording matters more than remembering the choice: if the internal
        # disk can't store the state file either, keep logging anyway.
        with suppress(OSError):
            write_logging_state(
                self._config.state_file,
                device="internal",
                enabled=snapshot.enabled,
                imu_log_mode=snapshot.imu_log_mode,
            )
        self._failing_since = None  # a fresh failure clock for the new device
        self._next_retry_at = 0.0

    def _count_lost(self, count: int) -> None:
        """Record ``count`` lines that could not be kept (exact counter + event)."""
        if count <= 0:
            return
        self._state.recording.record_lines_lost(count)
        if self._lines_lost_limiter.allow():
            emit_event(
                EventCode.LOG_LINES_LOST,
                lines_lost=self._state.snapshot().logging.lines_lost,
                retry_buffer_lines=self._config.retry_buffer_lines,
            )

    def _ensure_file(self, device: str, session: int) -> BinaryIO:
        """Return the open file for this session + device, reopening as needed.

        A new ``session`` (a Start) always opens a brand-new file, named by its
        UTC start time. A device change within a session reopens the *same*
        filename under the new directory.
        """
        directory = self._directory_for(device)
        if session != self._file_session:
            self._file_name = self._session_filename()  # fix the name at session start
        if self._file is None or directory != self._file_dir or session != self._file_session:
            self._close_file()
            if device == "external" and not external_present(
                directory, require_mount=self._config.external_require_mount
            ):
                # Never mkdir an empty mount point: the logs would land on the SD
                # root filesystem. Treat it as a write failure so the retry and
                # fallback logic takes over (ADR-0039).
                raise _ExternalNotMountedError(f"nothing mounted at {directory}")
            Path(directory).mkdir(parents=True, exist_ok=True)
            assert self._file_name is not None
            # Intentionally long-lived: the file stays open across writes and is
            # closed on Start/Stop/shutdown (_close_file), so a context manager
            # does not fit here.
            self._file = Path(directory, self._file_name).open("ab")  # noqa: SIM115
            self._file_dir = directory
            self._file_session = session
            self._state.recording.record_log_file(self._file_name)
        return self._file

    def _maybe_fsync(self) -> None:
        """fsync at most once per ``fsync_interval_s`` so a power loss costs little.

        An fsync error (yanked USB drive, failing SD card) must not kill the
        thread (ADR-0039): it is handled like a write error, so the file is
        reopened on the next write. Lines already handed to the OS before the
        failed fsync may not be on disk; that is reported, not hidden.
        """
        if self._file is None:
            return
        now = self._monotonic()
        if now - self._last_fsync >= self._config.fsync_interval_s:
            self._last_fsync = now
            try:
                self._file.flush()
                os.fsync(self._file.fileno())
            except OSError as exc:
                self._on_write_failure(self._state.snapshot().logging.device, exc)

    def _maybe_check_health(self) -> None:
        """Periodically check disk space + queue backlog and emit warnings.

        Throttled to ``_HEALTH_CHECK_INTERVAL_S`` so we don't stat the
        filesystem on every sentence. These are the early-warning signals for
        an unattended multi-day run: a filling/stalled disk, and a backlog that
        means the disk can't keep up (the unbounded queue would otherwise grow
        until it exhausts memory).
        """
        now = self._monotonic()
        if now - self._last_health_check < _HEALTH_CHECK_INTERVAL_S:
            return
        self._last_health_check = now
        self._check_backlog()
        self._check_disk()

    def _check_backlog(self) -> None:
        """Warn (rate-limited) when the raw-log queue is backing up.

        ``Queue.qsize()`` is documented as approximate (it can race with a
        concurrent put/get), which is fine here: this is a best-effort early-warning
        signal sampled every few seconds, not a control decision. An off-by-a-few
        depth never changes whether the disk is keeping up.
        """
        depth = self._queue.qsize()
        if depth >= self._config.backlog_warn and self._backlog_limiter.allow():
            emit_event(EventCode.LOGGER_BACKLOG, depth=depth, threshold=self._config.backlog_warn)

    def _check_disk(self) -> None:
        """Warn / alarm (rate-limited) when free space on the active device is low."""
        device = self._state.snapshot().logging.device
        directory = self._directory_for(device)
        try:
            usage = self._disk_usage(directory)
        except OSError:
            return  # directory not mounted yet / removed — nothing to report here
        if usage.total <= 0:
            return
        free_pct = 100.0 * usage.free / usage.total
        # Publish the value we just computed so the web layer (status
        # senses + disk-low monitor) can read it from the snapshot — advisory only,
        # off the write-critical path. Never gates recording.
        self._state.recording.record_disk_free_pct(free_pct)
        if free_pct <= self._config.disk.crit_pct:
            if self._disk_crit_limiter.allow():
                emit_event(
                    EventCode.DISK_CRIT,
                    device=device,
                    free_pct=round(free_pct, 2),
                    free_bytes=usage.free,
                )
        elif free_pct <= self._config.disk.warn_pct and self._disk_warn_limiter.allow():
            emit_event(
                EventCode.DISK_LOW,
                device=device,
                free_pct=round(free_pct, 2),
                free_bytes=usage.free,
            )

    def _close_file(self) -> None:
        """Flush, fsync, and close the current file (best effort)."""
        if self._file is None:
            return
        try:
            self._file.flush()
            os.fsync(self._file.fileno())
        except OSError:
            pass  # we're closing anyway; nothing more we can do
        finally:
            with suppress(OSError):  # close() flushes again; can fail on a dead device
                self._file.close()
            self._file = None
            # Keep _file_session / _file_name / _file_dir: a transient reopen
            # (same session) appends to the same file; only a new session or a
            # device change opens a different file.

    def _directory_for(self, device: str) -> str:
        """Map the selected device to its log directory."""
        if device == "external":
            return self._config.external_mount
        return self._config.internal_dir

    def _session_filename(self) -> str:
        """A unique per-session filename from the UTC start time, e.g.
        ``2026-06-08T12-34-56Z.nmea`` (filename-safe: ':' -> '-')."""
        return self._now().strftime("%Y-%m-%dT%H-%M-%SZ") + ".nmea"

    def _iso_now(self) -> str:
        return self._now().strftime("%Y-%m-%dT%H:%M:%SZ")
