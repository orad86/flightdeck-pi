"""Tests for gps_kinematics — pure GPS → NED velocity/acceleration, no I/O.

These pin the maths the AHRS fuser relies on: converting course + ground speed
into a north/east velocity vector, differentiating successive fixes into
horizontal acceleration, and deriving an advisory vertical speed from altitude.
"""

from __future__ import annotations

import math

import pytest

from flightdeck_pi.gps_kinematics import (
    KNOTS_TO_MPS,
    KinematicsState,
    update_kinematics,
    velocity_ned,
)
from flightdeck_pi.nmea_model import GnssState


def _fix(course: float, speed_kn: float, elevation: float | None = None) -> GnssState:
    """A GnssState with a valid fix and the given course/speed/altitude."""
    return GnssState(
        has_fix=True, course_deg=course, ground_speed_kn=speed_kn, elevation_m=elevation
    )


# --------------------------------------------------------------------------- #
# velocity_ned
# --------------------------------------------------------------------------- #


def test_velocity_ned_due_north() -> None:
    """Course 0° puts all speed on the north axis, none on east."""
    vn, ve = velocity_ned(_fix(0.0, 10.0))  # type: ignore[misc]
    assert vn == pytest.approx(10.0 * KNOTS_TO_MPS)
    assert ve == pytest.approx(0.0, abs=1e-9)


def test_velocity_ned_due_east() -> None:
    """Course 90° puts all speed on the east axis, none on north."""
    vn, ve = velocity_ned(_fix(90.0, 10.0))  # type: ignore[misc]
    assert vn == pytest.approx(0.0, abs=1e-9)
    assert ve == pytest.approx(10.0 * KNOTS_TO_MPS)


def test_velocity_ned_none_without_fix_or_fields() -> None:
    """No fix, or missing course/speed, yields no velocity."""
    assert velocity_ned(GnssState(has_fix=False)) is None
    assert velocity_ned(GnssState(has_fix=True, course_deg=10.0)) is None


# --------------------------------------------------------------------------- #
# update_kinematics — differentiation
# --------------------------------------------------------------------------- #


def test_first_fix_seeds_without_acceleration() -> None:
    """The first fix of a run has no prior to differentiate, so accel is None."""
    state = update_kinematics(
        KinematicsState(),
        _fix(0.0, 10.0),
        0.0,
        accel_tau_s=0.0,
        vspeed_tau_s=0.0,
        vaccel_tau_s=0.0,
        dt_max_s=3.0,
    )
    assert state.kinematics.has_fix is True
    assert state.kinematics.accel_north_mps2 is None


def test_longitudinal_acceleration_is_differentiated() -> None:
    """Speeding up 10→20 kn due north over 1 s yields the matching north accel."""
    kw = dict(accel_tau_s=0.0, vspeed_tau_s=0.0, vaccel_tau_s=0.0, dt_max_s=3.0)
    state = update_kinematics(KinematicsState(), _fix(0.0, 10.0), 0.0, **kw)
    state = update_kinematics(state, _fix(0.0, 20.0), 1.0, **kw)
    assert state.kinematics.accel_north_mps2 == pytest.approx(10.0 * KNOTS_TO_MPS)
    assert state.kinematics.accel_east_mps2 == pytest.approx(0.0, abs=1e-9)


def test_repeated_identical_fix_carries_acceleration_forward() -> None:
    """A repeated fix (reader polls faster than the receiver) is a no-op.

    Differentiating a zero delta would wrongly decay a real, sustained
    acceleration toward zero between fixes, so the state is returned unchanged.
    """
    kw = dict(accel_tau_s=0.0, vspeed_tau_s=0.0, vaccel_tau_s=0.0, dt_max_s=3.0)
    state = update_kinematics(KinematicsState(), _fix(0.0, 10.0), 0.0, **kw)
    state = update_kinematics(state, _fix(0.0, 20.0), 1.0, **kw)
    repeated = update_kinematics(state, _fix(0.0, 20.0), 1.2, **kw)
    assert repeated is state  # unchanged identity, acceleration preserved


def test_vertical_speed_from_altitude_delta() -> None:
    """Climbing 100→110 m over 1 s gives +10 m/s advisory vertical speed."""
    kw = dict(accel_tau_s=0.0, vspeed_tau_s=0.0, vaccel_tau_s=0.0, dt_max_s=3.0)
    state = update_kinematics(KinematicsState(), _fix(0.0, 10.0, 100.0), 0.0, **kw)
    state = update_kinematics(state, _fix(0.0, 10.0, 110.0), 1.0, **kw)
    assert state.kinematics.vertical_speed_mps == pytest.approx(10.0)


def test_vertical_acceleration_from_changing_climb_rate() -> None:
    """A rising climb rate (0→10→30 m/s) yields a positive vertical acceleration."""
    kw = dict(accel_tau_s=0.0, vspeed_tau_s=0.0, vaccel_tau_s=0.0, dt_max_s=3.0)
    state = update_kinematics(KinematicsState(), _fix(0.0, 50.0, 100.0), 0.0, **kw)
    state = update_kinematics(state, _fix(0.0, 50.0, 110.0), 1.0, **kw)  # vspeed 10 m/s
    state = update_kinematics(state, _fix(0.0, 50.0, 140.0), 2.0, **kw)  # vspeed 30 m/s
    # vertical speed went 10→30 over 1 s ⇒ +20 m/s^2 vertical accel.
    assert state.kinematics.vertical_accel_mps2 == pytest.approx(20.0)


def test_loss_of_fix_clears_acceleration_and_reseeds() -> None:
    """Losing the fix drops the acceleration estimate and re-seeds differentiation."""
    kw = dict(accel_tau_s=0.0, vspeed_tau_s=0.0, vaccel_tau_s=0.0, dt_max_s=3.0)
    state = update_kinematics(KinematicsState(), _fix(0.0, 10.0), 0.0, **kw)
    state = update_kinematics(state, _fix(0.0, 20.0), 1.0, **kw)
    dropped = update_kinematics(state, GnssState(has_fix=False), 2.0, **kw)
    assert dropped.kinematics.has_fix is False
    assert dropped.kinematics.accel_north_mps2 is None
    assert dropped.prev is None  # re-seeded


def test_stale_fix_gap_reseeds_instead_of_differentiating() -> None:
    """A gap longer than dt_max re-seeds (no spurious acceleration spike)."""
    kw = dict(accel_tau_s=0.0, vspeed_tau_s=0.0, vaccel_tau_s=0.0, dt_max_s=3.0)
    state = update_kinematics(KinematicsState(), _fix(0.0, 10.0), 0.0, **kw)
    state = update_kinematics(state, _fix(0.0, 50.0), 100.0, **kw)  # 100 s gap
    assert state.kinematics.accel_north_mps2 is None


def test_turn_changes_velocity_direction_into_acceleration() -> None:
    """A heading change at constant speed produces lateral (east) acceleration."""
    kw = dict(accel_tau_s=0.0, vspeed_tau_s=0.0, vaccel_tau_s=0.0, dt_max_s=3.0)
    state = update_kinematics(KinematicsState(), _fix(0.0, 20.0), 0.0, **kw)  # due north
    state = update_kinematics(state, _fix(90.0, 20.0), 1.0, **kw)  # now due east
    # North velocity fell from 20kn→0, east rose 0→20kn over 1 s.
    speed = 20.0 * KNOTS_TO_MPS
    accel_north = state.kinematics.accel_north_mps2
    accel_east = state.kinematics.accel_east_mps2
    assert accel_north is not None and accel_east is not None
    assert accel_north == pytest.approx(-speed)
    assert accel_east == pytest.approx(speed)
    assert math.hypot(accel_north, accel_east) == pytest.approx(speed * math.sqrt(2))


def test_repeated_fix_detected_by_time_utc() -> None:
    """A fix sharing the previous one's UTC time is 'repeated' even if recomputed
    velocity differs — robust to floating-point rounding (returns the same state)."""
    params = {"accel_tau_s": 0.5, "vspeed_tau_s": 1.0, "vaccel_tau_s": 1.5, "dt_max_s": 3.0}
    first = GnssState(has_fix=True, course_deg=0.0, ground_speed_kn=100.0, time_utc="12:00:00")
    s0 = update_kinematics(KinematicsState(), first, 0.0, **params)
    # Same fix time, different recomputed course → still the same fix, carry state forward.
    same = GnssState(has_fix=True, course_deg=90.0, ground_speed_kn=100.0, time_utc="12:00:00")
    assert update_kinematics(s0, same, 1.0, **params) is s0
    # A new fix time differentiates into a new state.
    nxt = GnssState(has_fix=True, course_deg=0.0, ground_speed_kn=100.0, time_utc="12:00:01")
    assert update_kinematics(s0, nxt, 1.0, **params) is not s0
