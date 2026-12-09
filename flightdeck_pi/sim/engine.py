"""The SimEngine thread: fly the synthetic aircraft and drive the UI (ADR-0015).

Threading role: one thread, off the recording data path. Each tick it folds the
commanded controls into the kinematics (:func:`sim.kinematics.step`), encodes the
resulting state to NMEA + $PCHRA, and ingests them straight into ``AppState`` (via
:mod:`flightdeck_pi.ingest` — no logging, no broadcast), plus synthetic ADS-B
traffic and a live ``SimReadout``. It holds no logger queue and no broadcaster, so
it *structurally* cannot record or broadcast.

The controls come from the pilot (the manual sliders/keyboard); the sim is hand-flown.

State ownership: owns the live ``SimState`` and the commanded ``SimControls`` (guarded
by a small lock so the web command path can update the controls mid-flight). The engine starts paused; the ModeController resumes it on
entering Simulator mode.

Failure mode: never raises out of ``run`` — a tick only touches pure math and the
thread-safe ``AppState`` mutators. ``_tick`` is also callable on its own (no
thread) so tests can fly a fixed scenario on a fake clock, fully deterministic.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable
from datetime import UTC, datetime

from flightdeck_pi.app_state import AppState, SimReadout
from flightdeck_pi.config import SimDefaultsConfig
from flightdeck_pi.ingest import ingest_gnss_line, ingest_imu_line
from flightdeck_pi.sim.adsb import synthetic_traffic
from flightdeck_pi.sim.kinematics import SimControls, SimState, step
from flightdeck_pi.sim.nmea_encode import encode_pchra, gnss_sentences
from flightdeck_pi.threads import StoppableThread

# Clamp a single integration step. If the loop stalls (or a fake-clock test jumps),
# this stops the aircraft teleporting; the pause path also re-seeds the clock.
_MAX_DT_S = 1.0


def _utc_now() -> datetime:
    """Wall-clock UTC for the NMEA timestamps (injectable for deterministic tests)."""
    return datetime.now(UTC)


class SimEngine(StoppableThread):
    """Steps a synthetic aircraft and writes GPS/IMU/traffic into ``AppState``."""

    def __init__(
        self,
        state: AppState,
        config: SimDefaultsConfig,
        *,
        clock: Callable[[], float] = time.monotonic,
        now_utc: Callable[[], datetime] = _utc_now,
    ) -> None:
        super().__init__(name="sim-engine")
        self._state = state
        self._config = config
        self._clock = clock
        self._now_utc = now_utc
        self._tick_interval_s = 1.0 / config.rate_hz
        self._start_monotonic = clock()
        self._last_tick: float | None = None
        self._cmd_lock = threading.Lock()
        self._sim = _seed_state(config)
        self._controls = _seed_controls(config)
        self._reset_requested = False
        self.request_pause()  # inactive until the ModeController resumes it

    def run(self) -> None:
        """Tick at ``rate_hz`` while active; park (no ticks) while paused."""
        while not self.stopping:
            if self.paused:
                self._last_tick = None  # don't integrate the paused gap on resume
                self._wait_while_paused()
                continue
            self._tick(self._clock())
            if self._sleep_or_stop(self._tick_interval_s):
                break

    # --------------------------------------------------------------- command
    def set_controls(self, controls: SimControls) -> None:
        """Replace the commanded controls (thread-safe; called from the web layer)."""
        with self._cmd_lock:
            self._controls = controls

    def current_controls(self) -> SimControls:
        """The controls currently being flown (thread-safe read)."""
        with self._cmd_lock:
            return self._controls

    def reset(self) -> None:
        """Re-seed the aircraft to the configured start state on the next tick."""
        with self._cmd_lock:
            self._reset_requested = True

    # ------------------------------------------------------------------ step
    def _tick(self, now: float) -> None:
        """Advance the aircraft once and publish it to ``AppState``.

        Callable directly (no thread) for deterministic tests: drive ``now`` from a
        fake clock and assert on ``state.snapshot()``.
        """
        with self._cmd_lock:
            controls = self._controls
            reset = self._reset_requested
            self._reset_requested = False
        if reset:
            self._sim = _seed_state(self._config)
            self._last_tick = None  # don't integrate across the reset

        dt = 0.0 if self._last_tick is None else min(now - self._last_tick, _MAX_DT_S)
        self._last_tick = now

        self._sim = step(self._sim, controls, dt)

        utc = self._now_utc()
        for line in gnss_sentences(self._sim, utc=utc):
            ingest_gnss_line(self._state, line, ts=now)
        ingest_imu_line(
            self._state, encode_pchra(self._sim, time_s=now - self._start_monotonic), ts=now
        )
        self._state.sensors.update_adsb(synthetic_traffic(self._sim), ts_monotonic=now)
        self._state.modes.set_sim_readout(self._readout())

    def _readout(self) -> SimReadout:
        s = self._sim
        return SimReadout(
            lat=s.lat,
            lon=s.lon,
            alt_ft=s.alt_ft,
            heading_deg=s.heading_deg,
            ground_speed_kn=s.ground_speed_kn,
            vertical_speed_fpm=s.vertical_speed_fpm,
            bank_deg=s.bank_deg,
            pitch_deg=s.pitch_deg,
        )


def _seed_state(config: SimDefaultsConfig) -> SimState:
    """The aircraft's initial state from config (straight-and-level on the start heading)."""
    return SimState(
        lat=config.start_lat,
        lon=config.start_lon,
        alt_ft=config.start_alt_ft,
        heading_deg=config.start_heading_deg,
        ground_speed_kn=config.start_speed_kn,
        track_deg=config.start_heading_deg,
    )


def _seed_controls(config: SimDefaultsConfig) -> SimControls:
    """Initial controls: hold the start speed, wings level, no climb, configured wind."""
    return SimControls(
        turn_rate_dps=0.0,
        airspeed_kn=config.start_speed_kn,
        vertical_speed_fpm=0.0,
        wind_dir_deg=config.wind_dir_deg,
        wind_speed_kn=config.wind_speed_kn,
    )
