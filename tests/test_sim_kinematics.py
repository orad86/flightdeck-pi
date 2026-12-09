"""The simulator kinematics are deterministic and physically sensible."""

from __future__ import annotations

from flightdeck_pi.navigation import distance_nm, project
from flightdeck_pi.sim.kinematics import SimControls, SimState, step


def test_step_is_deterministic() -> None:
    """Same inputs → identical output every time (no clock, no randomness)."""
    sim = SimState(lat=10.0, lon=20.0, alt_ft=1000.0, heading_deg=0.0, ground_speed_kn=100.0)
    controls = SimControls(turn_rate_dps=3.0, airspeed_kn=100.0)
    assert step(sim, controls, 1.0) == step(sim, controls, 1.0)


def test_heading_integrates_the_turn_rate() -> None:
    """Ten seconds at 3°/s adds 30° of heading."""
    sim = SimState(heading_deg=0.0, ground_speed_kn=120.0)
    controls = SimControls(turn_rate_dps=3.0, airspeed_kn=120.0)
    for _ in range(10):
        sim = step(sim, controls, 1.0)
    assert abs(sim.heading_deg - 30.0) < 1e-6


def test_position_advances_along_track_via_project() -> None:
    """With no wind the aircraft tracks its heading; the step equals project()."""
    sim = SimState(lat=32.0, lon=34.0, heading_deg=90.0, ground_speed_kn=120.0, track_deg=90.0)
    controls = SimControls(turn_rate_dps=0.0, airspeed_kn=120.0)  # calm air
    nxt = step(sim, controls, 60.0)  # 120 kn for 60 s = 2 nm
    expected = project(32.0, 34.0, 90.0, 120.0 * 60.0 / 3600.0)
    assert abs(nxt.lat - expected[0]) < 1e-9
    assert abs(nxt.lon - expected[1]) < 1e-9
    assert abs(distance_nm(32.0, 34.0, nxt.lat, nxt.lon) - 2.0) < 1e-3


def test_climb_raises_altitude_and_pitches_up() -> None:
    """A commanded climb integrates altitude and yields a nose-up pitch."""
    sim = SimState(alt_ft=1000.0, heading_deg=0.0, ground_speed_kn=120.0)
    controls = SimControls(airspeed_kn=120.0, vertical_speed_fpm=600.0)
    nxt = step(sim, controls, 60.0)
    assert abs(nxt.alt_ft - 1600.0) < 1e-6  # +600 fpm over one minute
    assert nxt.pitch_deg > 0.0


def test_wind_separates_track_from_heading() -> None:
    """A crosswind makes ground track differ from the nose (GPS course ≠ IMU heading)."""
    sim = SimState(heading_deg=0.0, ground_speed_kn=100.0)  # nose north
    controls = SimControls(
        airspeed_kn=100.0, wind_dir_deg=90.0, wind_speed_kn=20.0
    )  # from the east
    nxt = step(sim, controls, 1.0)
    assert nxt.heading_deg == 0.0  # nose unchanged
    assert 340.0 < nxt.track_deg < 360.0  # pushed west of north
    assert nxt.ground_speed_kn > 100.0  # quartering tailwind component


def test_zero_dt_folds_controls_without_moving() -> None:
    """The first tick (dt=0) updates attitude/track but holds position."""
    sim = SimState(lat=5.0, lon=6.0, heading_deg=45.0, ground_speed_kn=100.0)
    controls = SimControls(turn_rate_dps=3.0, airspeed_kn=100.0)
    nxt = step(sim, controls, 0.0)
    assert nxt.lat == 5.0 and nxt.lon == 6.0
    assert nxt.bank_deg > 0.0  # a right turn banks right even at dt=0
