"""Synthetic attitude from GPS fixes (ADR-0031): the pure coordinated-turn estimator.

Hardware-free and deterministic — it only folds numbers, reusing the simulator's
coordinated-turn model in reverse. The engine-level wiring is pinned in
test_playback_engine.py.
"""

from __future__ import annotations

from flightdeck_pi.playback.synth_imu import SyntheticAttitude, SyntheticImu


def _settle(
    imu: SyntheticImu, *, course_step: float, alt_step: float, gs: float, n: int
) -> SyntheticAttitude:
    """Feed n one-second fixes turning `course_step`/s and climbing `alt_step` ft/s."""
    course = 90.0
    alt = 1500.0
    out = None
    for i in range(n):
        out = imu.update(t_s=float(i), course_deg=course % 360.0, ground_speed_kn=gs, alt_ft=alt)
        course += course_step
        alt += alt_step
    assert out is not None
    return out


def test_first_fix_has_no_attitude() -> None:
    """One fix gives no delta, so nothing can be derived yet."""
    imu = SyntheticImu()
    assert imu.update(t_s=0.0, course_deg=90.0, ground_speed_kn=120.0, alt_ft=1500.0) is None


def test_right_turn_banks_right() -> None:
    """A steady right turn yields a positive (right-wing-down) bank in a sane band."""
    att = _settle(SyntheticImu(), course_step=3.0, alt_step=0.0, gs=120.0, n=8)
    assert att is not None
    assert att.roll_deg > 5.0  # banking into the turn
    assert att.roll_deg < 45.0  # a 3°/s turn at 120 kn is ~18°, never extreme
    assert abs(att.pitch_deg) < 1.0  # level


def test_left_turn_banks_left() -> None:
    """A steady left turn yields a negative (left-wing-down) bank."""
    att = _settle(SyntheticImu(), course_step=-3.0, alt_step=0.0, gs=120.0, n=8)
    assert att is not None and att.roll_deg < -5.0


def test_climb_pitches_up() -> None:
    """A steady climb yields nose-up pitch; heading tracks the GPS course."""
    att = _settle(SyntheticImu(), course_step=0.0, alt_step=16.67, gs=120.0, n=8)  # ~1000 fpm
    assert att is not None
    assert att.pitch_deg > 1.0
    assert abs(att.roll_deg) < 1.0  # wings level in a straight climb
    assert abs(att.heading_deg - 90.0) < 1e-6


def test_low_speed_stays_wings_level() -> None:
    """Below taxi speed the GPS course is noise, so no bank is fabricated."""
    att = _settle(SyntheticImu(), course_step=40.0, alt_step=0.0, gs=2.0, n=8)
    assert att is not None and abs(att.roll_deg) < 1.0


def test_reset_forgets_history() -> None:
    """After reset the next fix is treated as the first (a seek discontinuity)."""
    imu = SyntheticImu()
    _settle(imu, course_step=3.0, alt_step=0.0, gs=120.0, n=4)
    imu.reset()
    assert imu.update(t_s=100.0, course_deg=200.0, ground_speed_kn=120.0, alt_ft=1500.0) is None
