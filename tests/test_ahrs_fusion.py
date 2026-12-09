"""Tests for ahrs_fusion.step — the pure GPS-aided complementary filter.

Each test pins one behaviour of the situational-awareness fusion (ADR-0008):
riding the gyro through a maneuver instead of the lying accelerometer, honest
DEGRADED/UNAIDED fallback, GPS-true vs magnetic heading, and re-seed safety.
The filter takes a ready-made ``GnssKinematics``, so these build it directly.
"""

from __future__ import annotations

import math
from dataclasses import replace

import pytest

from flightdeck_pi.ahrs_fusion import (
    AhrsState,
    FusionMode,
    FusionParams,
    ImuSample,
    recover_attitude,
    step,
)
from flightdeck_pi.gps_kinematics import GnssKinematics

_G = 9.80665  # to build accelerometer specific-force values in m/s²

_P = FusionParams(
    attitude_tau_s=1.0,
    heading_tau_s=2.0,
    heading_min_speed_mps=5.0,
    maneuver_accel_threshold_mps2=0.5,
    maneuver_accel_max_envelope_mps2=4.0,
    max_dt_s=0.5,
)


def _maneuver_kin(t: float, accel: float = 8.0) -> GnssKinematics:
    """A fast fix with horizontal acceleration above the maneuver envelope."""
    return GnssKinematics(
        has_fix=True,
        ground_speed_mps=60.0,
        course_deg=0.0,
        accel_north_mps2=accel,
        accel_east_mps2=0.0,
        t_monotonic=t,
    )


def _calm_kin(t: float) -> GnssKinematics:
    """A fast fix with negligible acceleration — the UM7 attitude is honest here."""
    return GnssKinematics(
        has_fix=True,
        ground_speed_mps=60.0,
        course_deg=90.0,
        accel_north_mps2=0.0,
        accel_east_mps2=0.0,
        t_monotonic=t,
    )


def test_rolls_in_on_the_gyro_not_the_lying_accelerometer() -> None:
    """Through a turn (high GPS accel) the bank tracks the gyro, not the UM7.

    An unaided filter would pull roll toward the accelerometer's under-read bank;
    GPS-detected acceleration suppresses that pull so we integrate the true
    roll-in rate instead.
    """
    # Seed level and calm so the integrator starts at 0.
    state = step(
        AhrsState(), ImuSample(0.0, 0.0, 0.0, p_dps=0.0, q_dps=0.0, r_dps=0.0), _calm_kin(0.0), _P
    )
    # Roll in at 30°/s for 1 s while the UM7 under-reads (stuck at 20°) mid-turn.
    t = 0.0
    for _ in range(10):
        t += 0.1
        state = step(
            state,
            ImuSample(20.0, 0.0, 0.0, p_dps=30.0, q_dps=0.0, r_dps=0.0, t_monotonic=t),
            _maneuver_kin(t),
            _P,
        )
    assert state.roll_deg == pytest.approx(30.0, abs=2.0)  # gyro-integrated true bank
    assert state.roll_deg > 25.0  # decisively not collapsed to the UM7's 20°
    assert state.mode is FusionMode.DEGRADED  # riding the gyro, GPS not aiding attitude


def test_pull_up_degrades_on_vertical_load_factor_alone() -> None:
    """A pull-up (big vertical accel, ~zero horizontal) still flags DEGRADED.

    Horizontal-only detection would miss it and wrongly stay FUSED; the vertical
    load-factor term makes the filter distrust the accelerometer and ride the gyro.
    """
    pullup = GnssKinematics(
        has_fix=True,
        ground_speed_mps=60.0,
        course_deg=0.0,
        accel_north_mps2=0.0,
        accel_east_mps2=0.0,
        vertical_accel_mps2=6.0,  # ~0.6 g of pull-up, no horizontal accel
        t_monotonic=0.1,
    )
    state = AhrsState(last_t=0.0, initialized=True)
    state = step(
        state,
        ImuSample(0.0, 0.0, 0.0, p_dps=0.0, q_dps=0.0, r_dps=0.0, t_monotonic=0.1),
        pullup,
        _P,
    )
    assert state.mode is FusionMode.DEGRADED


def test_suppresses_takeoff_false_pitch_up() -> None:
    """Longitudinal acceleration makes the UM7 read false nose-up; fusion holds level."""
    state = step(
        AhrsState(), ImuSample(0.0, 0.0, 0.0, p_dps=0.0, q_dps=0.0, r_dps=0.0), _calm_kin(0.0), _P
    )
    t = 0.0
    for _ in range(10):
        t += 0.1
        # UM7 falsely reports +8° pitch, but there is no real pitch rate (q=0).
        state = step(
            state,
            ImuSample(0.0, 8.0, 0.0, p_dps=0.0, q_dps=0.0, r_dps=0.0, t_monotonic=t),
            _maneuver_kin(t),
            _P,
        )
    assert state.pitch_deg == pytest.approx(0.0, abs=1.0)  # stays level, not 8°


def test_calm_cruise_is_fused_and_tracks_um7() -> None:
    """With little acceleration the UM7 attitude is trusted and the mode is FUSED."""
    state = step(
        AhrsState(), ImuSample(0.0, 0.0, 90.0, p_dps=0.0, q_dps=0.0, r_dps=0.0), _calm_kin(0.0), _P
    )
    t = 0.0
    for _ in range(20):
        t += 0.1
        state = step(
            state,
            ImuSample(3.0, 1.0, 90.0, p_dps=0.0, q_dps=0.0, r_dps=0.0, t_monotonic=t),
            _calm_kin(t),
            _P,
        )
    assert state.mode is FusionMode.FUSED
    assert state.roll_deg == pytest.approx(3.0, abs=0.5)
    assert state.pitch_deg == pytest.approx(1.0, abs=0.5)


def test_gps_dropout_degrades_and_falls_back_to_um7() -> None:
    """Losing the fix flags DEGRADED and lets attitude revert to the raw UM7."""
    state = step(
        AhrsState(), ImuSample(0.0, 0.0, 0.0, p_dps=0.0, q_dps=0.0, r_dps=0.0), _calm_kin(0.0), _P
    )
    no_fix = GnssKinematics(has_fix=False)
    t = 0.0
    for _ in range(30):
        t += 0.1
        state = step(
            state,
            ImuSample(12.0, -4.0, 0.0, p_dps=0.0, q_dps=0.0, r_dps=0.0, t_monotonic=t),
            no_fix,
            _P,
        )
    assert state.mode is FusionMode.DEGRADED
    assert state.roll_deg == pytest.approx(12.0, abs=1.0)  # converged to the UM7
    assert state.pitch_deg == pytest.approx(-4.0, abs=1.0)


def test_no_gyro_rates_is_unaided_passthrough() -> None:
    """Without gyro rates the filter cannot aid — it passes the raw UM7 through."""
    state = step(AhrsState(), ImuSample(0.0, 0.0, 0.0), _calm_kin(0.0), _P)
    state = step(state, ImuSample(15.0, -6.0, 0.0, t_monotonic=0.1), _calm_kin(0.1), _P)
    assert state.mode is FusionMode.UNAIDED
    assert state.roll_deg == pytest.approx(15.0)
    assert state.pitch_deg == pytest.approx(-6.0)


def test_heading_is_gps_true_when_moving() -> None:
    """Moving with a fix, heading converges to GPS course and is flagged true."""
    state = AhrsState(heading_deg=90.0, last_t=0.0, initialized=True)
    t = 0.0
    for _ in range(40):
        t += 0.1
        state = step(
            state,
            ImuSample(0.0, 0.0, 270.0, p_dps=0.0, q_dps=0.0, r_dps=0.0, t_monotonic=t),
            _calm_kin(t),  # course 90°
            _P,
        )
    assert state.heading_is_true is True
    assert state.heading_deg == pytest.approx(90.0, abs=2.0)  # GPS track, not the 270° magnetic


def test_heading_falls_back_to_magnetic_at_low_speed() -> None:
    """Below the speed threshold GPS course is ignored — heading is UM7 magnetic."""
    slow = GnssKinematics(has_fix=True, ground_speed_mps=1.0, course_deg=90.0, t_monotonic=0.1)
    state = AhrsState(heading_deg=270.0, last_t=0.0, initialized=True)
    state = step(
        state,
        ImuSample(0.0, 0.0, 270.0, p_dps=0.0, q_dps=0.0, r_dps=0.0, t_monotonic=0.1),
        slow,
        _P,
    )
    assert state.heading_is_true is False
    assert state.heading_deg == pytest.approx(270.0)  # magnetic, not GPS course 90°


def test_heading_blend_takes_the_short_arc_across_north() -> None:
    """Blending 359° toward 2° crosses 0/360, never swinging the long way round."""
    state = AhrsState(heading_deg=359.0, last_t=0.0, initialized=True)
    kin = GnssKinematics(has_fix=True, ground_speed_mps=60.0, course_deg=2.0, t_monotonic=0.1)
    # No gyro rates → prediction holds 359°, then blends toward 2° the short way.
    result = step(state, ImuSample(0.0, 0.0, 0.0, t_monotonic=0.1), kin, _P)
    short_dist = min(result.heading_deg, 360.0 - result.heading_deg)
    assert short_dist < 4.0  # near north, not ~180°


def test_large_dt_gap_reseeds_without_exploding() -> None:
    """A long sample gap re-seeds from the UM7 rather than integrating a huge step."""
    state = AhrsState(roll_deg=10.0, last_t=0.0, initialized=True)
    # 100 s gap with a big roll rate would integrate to thousands of degrees.
    result = step(
        state,
        ImuSample(5.0, 2.0, 0.0, p_dps=90.0, q_dps=0.0, r_dps=0.0, t_monotonic=100.0),
        _calm_kin(100.0),
        _P,
    )
    assert result.roll_deg == pytest.approx(5.0)  # re-seeded to the UM7 sample
    assert result.pitch_deg == pytest.approx(2.0)


def test_step_is_pure() -> None:
    """Same inputs produce an identical AhrsState — no hidden state, fully testable."""
    s = AhrsState(roll_deg=1.0, pitch_deg=2.0, heading_deg=3.0, last_t=0.0, initialized=True)
    sample = ImuSample(4.0, 5.0, 6.0, p_dps=1.0, q_dps=2.0, r_dps=3.0, t_monotonic=0.1)
    kin = _calm_kin(0.1)
    assert step(s, sample, kin, _P) == step(s, sample, kin, _P)


def test_flight_path_angle_advisory_from_vertical_speed() -> None:
    """Flight-path angle is derived from advisory vertical speed and ground speed."""
    kin = GnssKinematics(
        has_fix=True,
        ground_speed_mps=100.0,
        course_deg=0.0,
        vertical_speed_mps=10.0,
        t_monotonic=0.1,
    )
    state = step(AhrsState(), ImuSample(0.0, 0.0, 0.0, t_monotonic=0.1), kin, _P)
    # atan2(10, 100) ≈ 5.71°
    assert state.flight_path_deg == pytest.approx(5.71, abs=0.1)
    assert state.vertical_speed_mps == pytest.approx(10.0)


def test_flight_path_angle_suppressed_when_nearly_stationary() -> None:
    """Near zero ground speed the flight-path angle is dropped (it would blow up).

    A real capture that ends stationary produced an 86° spurious angle from
    altitude noise alone; V/S is still reported, the angle is not.
    """
    kin = GnssKinematics(
        has_fix=True, ground_speed_mps=0.1, course_deg=0.0, vertical_speed_mps=0.08, t_monotonic=0.1
    )
    state = step(AhrsState(), ImuSample(0.0, 0.0, 0.0, t_monotonic=0.1), kin, _P)
    assert state.flight_path_deg is None
    assert state.vertical_speed_mps == pytest.approx(0.08)


# --------------------------------------------------------------------------- #
# Strategy A — GPS-corrected gravity recovery
# --------------------------------------------------------------------------- #

_PA = replace(_P, gravity_recovery_enabled=True)


def test_recover_attitude_at_rest_matches_level() -> None:
    """At rest (no kinematic accel) gravity recovery reads the accelerometer as level."""
    rest = ImuSample(0.0, 0.0, 0.0, ax_mps2=0.0, ay_mps2=0.0, az_mps2=-_G, t_monotonic=0.1)
    kin = GnssKinematics(
        has_fix=True,
        ground_speed_mps=10.0,
        course_deg=0.0,
        accel_north_mps2=0.0,
        accel_east_mps2=0.0,
        vertical_accel_mps2=0.0,
        t_monotonic=0.1,
    )
    result = recover_attitude(rest, kin, 0.0, 0.0, 0.0, _PA)
    assert result is not None
    roll, pitch = result
    assert roll == pytest.approx(0.0, abs=1e-6)
    assert pitch == pytest.approx(0.0, abs=1e-6)


def test_recover_attitude_removes_lateral_accel_false_bank() -> None:
    """A level vehicle cornering reads false bank on accel alone; recovery cancels it.

    Heading north (yaw 0 ⇒ body y = east), accelerating right at 5 m/s². A
    bare accelerometer would infer ~27° of bank; subtracting the GPS lateral
    acceleration recovers ~level.
    """
    a_lat = 5.0
    # What a level accelerometer measures: f = a - g = (0, a_lat, -G).
    sample = ImuSample(0.0, 0.0, 0.0, ax_mps2=0.0, ay_mps2=a_lat, az_mps2=-_G, t_monotonic=0.1)
    kin = GnssKinematics(
        has_fix=True,
        ground_speed_mps=30.0,
        course_deg=0.0,
        accel_north_mps2=0.0,
        accel_east_mps2=a_lat,
        vertical_accel_mps2=0.0,
        t_monotonic=0.1,
    )
    result = recover_attitude(sample, kin, 0.0, 0.0, 0.0, _PA)
    assert result is not None
    roll, _ = result
    assert roll == pytest.approx(0.0, abs=0.5)  # recovered level
    # The bare-accelerometer inference would have been ~27°, far from level.
    assert abs(math.degrees(math.atan2(-a_lat, _G))) > 25.0


def test_recover_attitude_rejects_implausible_gravity() -> None:
    """If the recovered |g| is far from 1 g (bad sync / high jerk), recovery bails."""
    # Accelerometer near 1 g but GPS claims a huge acceleration ⇒ |recovered g| wild.
    sample = ImuSample(0.0, 0.0, 0.0, ax_mps2=0.0, ay_mps2=0.0, az_mps2=-_G, t_monotonic=0.1)
    kin = GnssKinematics(
        has_fix=True,
        ground_speed_mps=30.0,
        course_deg=0.0,
        accel_north_mps2=40.0,  # implausibly large
        accel_east_mps2=0.0,
        vertical_accel_mps2=0.0,
        t_monotonic=0.1,
    )
    assert recover_attitude(sample, kin, 0.0, 0.0, 0.0, _PA) is None


def test_recover_attitude_none_without_accel_or_gps() -> None:
    """No accelerometer, or no GPS acceleration, means no recovery (caller falls back)."""
    kin = GnssKinematics(
        has_fix=True,
        ground_speed_mps=30.0,
        course_deg=0.0,
        accel_north_mps2=0.0,
        accel_east_mps2=0.0,
        t_monotonic=0.1,
    )
    no_accel = ImuSample(0.0, 0.0, 0.0, t_monotonic=0.1)
    assert recover_attitude(no_accel, kin, 0.0, 0.0, 0.0, _PA) is None
    accel = ImuSample(0.0, 0.0, 0.0, ax_mps2=0.0, ay_mps2=0.0, az_mps2=-_G, t_monotonic=0.1)
    no_gps = GnssKinematics(has_fix=False)
    assert recover_attitude(accel, no_gps, 0.0, 0.0, 0.0, _PA) is None


def test_strategy_a_holds_attitude_when_gps_accel_matches_the_lateral_force() -> None:
    """When GPS acceleration matches the accelerometer's lateral force, recovery wins.

    Pure math check (well-aligned inputs, as in flight with tight time-sync): a
    sustained lateral specific force would fool the bare accelerometer into a
    false bank, but subtracting the matching GPS acceleration recovers the true
    attitude every step — even though the UM7 reports a false -27° and the gyro
    carries a +1°/s bias. Strategy A reports FUSED through it; the horizontal-only
    Strategy B would flag DEGRADED. (Real-world benefit needs GPS and IMU to agree
    in time — see ADR-0008; it is for flight, not ground vehicles.)
    """
    a_lat = 5.0
    fbody = dict(ax_mps2=0.0, ay_mps2=a_lat, az_mps2=-_G)

    def kin(t: float) -> GnssKinematics:
        return GnssKinematics(
            has_fix=True,
            ground_speed_mps=30.0,
            course_deg=0.0,
            accel_north_mps2=0.0,
            accel_east_mps2=a_lat,
            vertical_accel_mps2=0.0,
            t_monotonic=t,
        )

    seed = ImuSample(0.0, 0.0, 0.0, p_dps=0.0, q_dps=0.0, r_dps=0.0, t_monotonic=0.0, **fbody)
    state = step(AhrsState(), seed, kin(0.0), _PA)
    state_b = step(AhrsState(), seed, kin(0.0), _P)  # Strategy B baseline
    t = 0.0
    for _ in range(20):
        t += 0.1
        # UM7 says -27° (false), gyro carries a +1°/s bias.
        sample = ImuSample(-27.0, 0.0, 0.0, p_dps=1.0, q_dps=0.0, r_dps=0.0, t_monotonic=t, **fbody)
        state = step(state, sample, kin(t), _PA)
        state_b = step(state_b, sample, kin(t), _P)

    assert abs(state.roll_deg) < 1.5  # recovered true attitude despite UM7 and gyro bias
    assert state.mode is FusionMode.FUSED  # aided through the maneuver
    assert state_b.mode is FusionMode.DEGRADED  # Strategy B only knows it's maneuvering
