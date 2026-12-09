"""End-to-end: the SimEngine drives the whole display/nav state with no hardware.

This is the headline test of Simulator mode — synth → encode → ingest → AppState,
exactly the path the real readers feed, but with zero serial ports.
"""

from __future__ import annotations

from datetime import UTC, datetime

from flightdeck_pi.app_state import AppState
from flightdeck_pi.config import SimDefaultsConfig
from flightdeck_pi.sim.engine import SimEngine
from flightdeck_pi.sim.kinematics import SimControls
from tests._helpers import wait_until

_UTC = datetime(2026, 7, 1, 12, 0, 0, tzinfo=UTC)


def _engine(state: AppState, **overrides: float) -> tuple[SimEngine, list[float]]:
    """A SimEngine on a fake clock (a 1-element list so ticks can advance it)."""
    clock = [1000.0]
    config = SimDefaultsConfig(
        start_lat=32.0,
        start_lon=34.0,
        start_alt_ft=1000.0,
        start_heading_deg=90.0,
        start_speed_kn=120.0,
        **overrides,
    )
    engine = SimEngine(state, config, clock=lambda: clock[0], now_utc=lambda: _UTC)
    return engine, clock


def _fly(engine: SimEngine, clock: list[float], controls: SimControls, seconds: int) -> None:
    """Tick the engine once per simulated second (first tick establishes dt=0)."""
    engine.set_controls(controls)
    for _ in range(seconds + 1):
        engine._tick(clock[0])
        clock[0] += 1.0


def test_engine_tick_drives_full_state_with_no_hardware() -> None:
    """Flying east populates GPS fix, IMU heading, traffic, and the sim readout."""
    state = AppState()
    state.modes.set_mode("simulator")  # so the sim readout is published
    engine, clock = _engine(state)
    _fly(engine, clock, SimControls(turn_rate_dps=0.0, airspeed_kn=120.0), seconds=60)

    snap = state.snapshot()
    assert snap.gnss.has_fix is True
    assert snap.gnss.fix_quality == 8  # "Simulated"
    assert snap.serial.connected is True
    assert snap.serial.last_rx_monotonic is not None  # GPS reads live
    assert snap.gnss.longitude is not None and snap.gnss.longitude > 34.0  # moved east
    assert snap.gnss.latitude is not None and abs(snap.gnss.latitude - 32.0) < 0.05
    assert snap.gnss.ground_speed_kn is not None and abs(snap.gnss.ground_speed_kn - 120.0) < 1.0
    assert snap.imu.heading_deg is not None and abs(snap.imu.heading_deg - 90.0) < 1.0
    assert snap.mode.mode == "simulator"
    assert snap.mode.sim is not None and snap.mode.sim.ground_speed_kn > 0.0
    assert len(snap.adsb.aircraft) == 3  # synthetic traffic


def test_commanded_turn_changes_heading_over_ticks() -> None:
    """A standard-rate turn rotates the heading ~30° over ten seconds."""
    state = AppState()
    state.modes.set_mode("simulator")
    engine, clock = _engine(state)
    _fly(engine, clock, SimControls(turn_rate_dps=3.0, airspeed_kn=120.0), seconds=10)
    heading = state.snapshot().imu.heading_deg
    assert heading is not None and 115.0 < heading < 125.0  # 90 + ~30


def test_reset_returns_aircraft_to_start() -> None:
    """reset() re-seeds the aircraft to the configured start position."""
    state = AppState()
    state.modes.set_mode("simulator")
    engine, clock = _engine(state)
    _fly(engine, clock, SimControls(turn_rate_dps=0.0, airspeed_kn=200.0), seconds=120)
    assert state.snapshot().gnss.longitude is not None
    moved_lon = state.snapshot().gnss.longitude

    engine.reset()
    engine._tick(clock[0])
    back = state.snapshot().gnss.longitude
    assert moved_lon is not None and back is not None
    assert abs(moved_lon - 34.0) > 0.05  # it had flown well east of the start
    assert abs(back - 34.0) < 1e-4  # reset put it back on the start meridian


def test_engine_thread_parks_until_resumed() -> None:
    """The engine starts paused (parked) and only flies once resumed."""
    state = AppState()
    state.modes.set_mode("simulator")
    engine = SimEngine(state, SimDefaultsConfig(rate_hz=50.0, start_speed_kn=120.0))
    engine.start()
    try:
        # Parked: nothing reaches the state while paused.
        assert not wait_until(lambda: state.snapshot().gnss.has_fix, timeout=0.2)
        engine.resume()
        assert wait_until(lambda: state.snapshot().gnss.has_fix)  # now flying
    finally:
        engine.request_stop()
        engine.join(timeout=2)
