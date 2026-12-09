"""The PlaybackEngine thread: replay a recorded log in real-time pace (ADR-0016).

Threading role: one thread, off the recording data path. Each tick it advances the
transport clock and emits every line now due straight into ``AppState`` (via
:mod:`flightdeck_pi.ingest` — no re-logging, no broadcast), classifying GNSS vs
IMU so each lands on the right ingest path. It holds no logger queue and no
broadcaster, so it *structurally* cannot record or broadcast.

State ownership: owns the loaded :class:`PlaybackIndex` and the immutable
:class:`Transport`, guarded by one lock so the web command path (play/pause/stop/
seek/load) and the tick loop don't race. The engine starts paused; the
ModeController resumes it on entering Playback mode.

Failure mode: never raises out of ``run`` — a tick only reads the index and calls
the thread-safe ``AppState`` ingest helpers. ``_tick`` is callable on its own (no
thread) so tests replay a fixed log deterministically on a fake clock.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable, Iterable
from dataclasses import replace

from flightdeck_pi.app_state import AppState, TransportStatus
from flightdeck_pi.config import PlaybackConfig
from flightdeck_pi.ingest import ingest_gnss_line, ingest_imu_line
from flightdeck_pi.playback import transport as tr
from flightdeck_pi.playback.index import IndexedLine, PlaybackIndex, build_index
from flightdeck_pi.playback.synth_imu import SyntheticImu
from flightdeck_pi.playback.transport import Transport
from flightdeck_pi.threads import StoppableThread

# How often the engine wakes to advance the clock and emit due lines.
_PLAYBACK_RATE_HZ = 20.0
_FEET_PER_METRE = 3.28084  # GPS elevation (m MSL) → feet, matching the serializer


class PlaybackEngine(StoppableThread):
    """Replays a loaded log into ``AppState``, paced by its embedded UTC."""

    def __init__(
        self,
        state: AppState,
        config: PlaybackConfig,
        *,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        super().__init__(name="playback-engine")
        self._state = state
        self._config = config
        self._clock = clock
        self._tick_interval_s = 1.0 / _PLAYBACK_RATE_HZ
        self._lock = threading.Lock()
        self._index = PlaybackIndex.empty()
        self._file_name: str | None = None
        self._transport = Transport(speed=config.default_speed)
        self._last_tick: float | None = None
        # Synthesize attitude from GPS only when replaying a GPS-only recording and the
        # feature is enabled; None otherwise (a recording with real IMU replays as-is).
        self._synth: SyntheticImu | None = None
        self.request_pause()  # inactive until the ModeController resumes it

    def run(self) -> None:
        """Tick at the playback rate while active; park while paused."""
        while not self.stopping:
            if self.paused:
                self._last_tick = None  # don't advance across the paused gap
                self._wait_while_paused()
                continue
            self._tick(self._clock())
            if self._sleep_or_stop(self._tick_interval_s):
                break

    # ----------------------------------------------------------- web commands
    def load(
        self,
        lines: Iterable[bytes],
        *,
        file_name: str,
        imu_lines: Iterable[bytes] = (),
        imu_start_s: float = 0.0,
    ) -> None:
        """Index a recorded log (plus any ``.pchr`` twin) and arm it at the start,
        stopped (parse off the loop)."""
        index = build_index(
            lines,
            max_gap_s=self._config.max_gap_s,
            imu_lines=imu_lines,
            imu_start_s=imu_start_s,
        )
        with self._lock:
            self._index = index
            self._file_name = file_name
            self._transport = Transport(speed=self._config.default_speed)
            self._synth = SyntheticImu() if self._config.synth_imu and not index.has_imu else None
            # Reset the tick clock: a load on an already-running engine must not let
            # the next tick see a large dt (now - the pre-load _last_tick) and emit a
            # burst of lines at once. The first post-load tick then starts fresh.
            self._last_tick = None
            transport = self._status_locked()
        self._state.modes.set_transport(transport)

    def play(self) -> None:
        with self._lock:
            self._transport = tr.play(self._transport, total_s=self._index.total_s)
            transport = self._status_locked()
        self._state.modes.set_transport(transport)

    def pause(self) -> None:
        with self._lock:
            self._transport = tr.pause(self._transport)
            transport = self._status_locked()
        self._state.modes.set_transport(transport)

    def stop(self) -> None:
        with self._lock:
            self._transport = tr.stop(self._transport)
            transport = self._status_locked()
        self._state.modes.set_transport(transport)

    def set_speed(self, speed: float) -> None:
        with self._lock:
            self._transport = tr.set_speed(self._transport, speed=speed)
            transport = self._status_locked()
        self._state.modes.set_transport(transport)

    def republish(self) -> None:
        """Re-publish the current transport — e.g. just after switching into Playback.

        ``state.modes.set_transport`` only takes effect in playback mode, so a file
        loaded *before* the mode switch (the web does this so a bad file 404s
        without changing mode) must be surfaced once the switch completes.
        """
        with self._lock:
            transport = self._status_locked()
        self._state.modes.set_transport(transport)

    def seek(self, elapsed_s: float) -> None:
        """Jump to ``elapsed_s`` (clamped); the cursor is recomputed from the index."""
        with self._lock:
            clamped = max(0.0, min(elapsed_s, self._index.total_s))
            cursor = self._index.cursor_for(clamped)
            self._transport = tr.seek(self._transport, elapsed_s=clamped, cursor=cursor)
            if self._synth is not None:
                self._synth.reset()  # a jump is a discontinuity, not aircraft motion
            transport = self._status_locked()
        self._state.modes.set_transport(transport)

    # ------------------------------------------------------------------ step
    def _tick(self, now: float) -> None:
        """Advance the clock once and emit the lines now due (callable thread-free)."""
        with self._lock:
            dt = 0.0 if self._last_tick is None else now - self._last_tick
            self._last_tick = now
            due: tuple[IndexedLine, ...] = ()
            if self._transport.state == "playing":
                self._transport = tr.advance(self._transport, dt_s=dt, total_s=self._index.total_s)
                cursor, due = self._index.due_from(
                    self._transport.cursor, self._transport.elapsed_s
                )
                self._transport = replace(self._transport, cursor=cursor)
            synth = self._synth  # only reassigned under the lock (load/seek)
            transport = self._status_locked()
        # Ingest outside the lock — the AppState mutators take their own lock.
        last_gnss_offset: float | None = None
        for record in due:
            if record.kind == "imu":
                ingest_imu_line(self._state, record.line, ts=now)
            else:
                ingest_gnss_line(self._state, record.line, ts=now)
                last_gnss_offset = record.offset_s
        # For a GPS-only recording, derive a display-only attitude from the fix we just
        # applied (paced by the recording's own clock, ~1 Hz), tagged synthetic so the
        # PFD labels it. Fed once per tick that advanced a GPS fix, after all due lines
        # are applied so position/course/altitude are mutually consistent (ADR-0031).
        if synth is not None and last_gnss_offset is not None:
            gnss = self._state.snapshot().gnss
            alt_ft = gnss.elevation_m * _FEET_PER_METRE if gnss.elevation_m is not None else None
            attitude = synth.update(
                t_s=last_gnss_offset,
                course_deg=gnss.course_deg,
                ground_speed_kn=gnss.ground_speed_kn or 0.0,
                alt_ft=alt_ft,
            )
            if attitude is not None:
                self._state.sensors.apply_synthetic_attitude(
                    heading_deg=attitude.heading_deg,
                    roll_deg=attitude.roll_deg,
                    pitch_deg=attitude.pitch_deg,
                    ts_monotonic=now,
                )
        self._state.modes.set_transport(transport)

    # --------------------------------------------------------------- helpers
    def _status_locked(self) -> TransportStatus:
        """Build the snapshot-facing transport status (call while holding the lock)."""
        t = self._transport
        return TransportStatus(
            state=t.state,
            elapsed_s=t.elapsed_s,
            total_s=self._index.total_s,
            file_name=self._file_name,
            speed=t.speed,
        )
