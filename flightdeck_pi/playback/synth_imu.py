"""Derive a display-only attitude from successive GPS fixes (ADR-0031).

Threading role: none — a small stateful estimator with one pure ``update`` method,
driven by the :class:`~flightdeck_pi.playback.engine.PlaybackEngine` when it replays
a GPS-only recording (no ``$PCHRA``). It reuses the simulator's coordinated-turn model
(:mod:`flightdeck_pi.sim.kinematics`) *in reverse*: a real aircraft in a coordinated
turn banks by ``tan(bank) = ω·V/g``, so from the observed heading-change rate ω and
ground speed V we recover the bank that produced it; pitch comes from the flight-path
angle ``asin(VS/GS)``; heading is approximated by the GPS ground track.

This is an ESTIMATE, not a measurement — no wind data, ground track ≠ true heading in a
crosswind, and it is blind to slips/skids and any motion between fixes. It exists so a
GPS-only replay animates the horizon instead of showing "NO IMU"; the attitude is tagged
``source="synthetic"`` end-to-end and the PFD labels it. It can never touch logging or
broadcast — playback is structurally off the recording path (ADR-0016, ADR-0004).
"""

from __future__ import annotations

from dataclasses import dataclass

from flightdeck_pi.sim.kinematics import bank_for_turn, pitch_for_climb

# A GPS track jumps around at low speed (course is meaningless when nearly stationary),
# which would fabricate wild turn rates → bank angles. Below this ground speed we hold
# the attitude level rather than derive nonsense from a noisy course.
_MIN_SPEED_KN = 8.0
# Ignore an implausibly small time step between fixes (would blow up ω = Δcourse/dt).
_MIN_DT_S = 0.05
# First-order smoothing on the derived turn rate and vertical speed so a single noisy
# fix does not snap the horizon; larger = smoother but laggier (seconds).
_SMOOTH_TAU_S = 1.5


def _wrap180(deg: float) -> float:
    """Normalise an angle difference to (-180, 180] degrees."""
    return (deg + 180.0) % 360.0 - 180.0


@dataclass(frozen=True)
class SyntheticAttitude:
    """One derived attitude sample (degrees), all in the UM7's sign conventions."""

    heading_deg: float  # ≈ GPS ground track (magnetic heading is unknown from GPS)
    roll_deg: float  # + = right wing down (coordinated-turn bank)
    pitch_deg: float  # + = nose up (flight-path angle)


class SyntheticImu:
    """Estimate attitude from consecutive GPS fixes; ``update`` returns None until paced.

    Stateful (holds the previous fix + smoothed rates). Construct one per replay and
    :meth:`reset` on a seek — a jump in position/time is a discontinuity, not motion.
    """

    def __init__(self) -> None:
        self._prev_t: float | None = None
        self._prev_course: float | None = None
        self._prev_alt_ft: float | None = None
        self._turn_rate_dps = 0.0  # smoothed heading-change rate
        self._vs_fpm = 0.0  # smoothed vertical speed

    def reset(self) -> None:
        """Forget history — the next fix starts a fresh estimate (call on seek/load)."""
        self._prev_t = None
        self._prev_course = None
        self._prev_alt_ft = None
        self._turn_rate_dps = 0.0
        self._vs_fpm = 0.0

    def update(
        self,
        *,
        t_s: float,
        course_deg: float | None,
        ground_speed_kn: float,
        alt_ft: float | None,
    ) -> SyntheticAttitude | None:
        """Fold one GPS fix in; return the derived attitude, or None if not yet pace-able.

        ``t_s`` is the fix's playback time (monotonic within a replay). Returns None on
        the first fix (no delta yet) or when the fix is not usably spaced in time.
        """
        if course_deg is None:
            return None
        prev_t, prev_course, prev_alt = self._prev_t, self._prev_course, self._prev_alt_ft
        self._prev_t = t_s
        self._prev_course = course_deg
        self._prev_alt_ft = alt_ft
        if prev_t is None or prev_course is None:
            return None
        dt = t_s - prev_t
        if dt < _MIN_DT_S:
            return None

        # Below taxi speed the GPS course is unreliable → hold wings level and don't let
        # a spurious course swing drive a bank. Otherwise blend the instantaneous rate.
        if ground_speed_kn >= _MIN_SPEED_KN:
            inst_turn = _wrap180(course_deg - prev_course) / dt
        else:
            inst_turn = 0.0
        inst_vs = (
            ((alt_ft - prev_alt) / dt * 60.0)
            if alt_ft is not None and prev_alt is not None
            else 0.0
        )

        # First-order low-pass (exponential): alpha = dt / (tau + dt).
        alpha = dt / (_SMOOTH_TAU_S + dt)
        self._turn_rate_dps += alpha * (inst_turn - self._turn_rate_dps)
        self._vs_fpm += alpha * (inst_vs - self._vs_fpm)

        speed = max(ground_speed_kn, _MIN_SPEED_KN)
        roll = bank_for_turn(self._turn_rate_dps, speed)
        pitch = pitch_for_climb(self._vs_fpm, speed)
        return SyntheticAttitude(heading_deg=course_deg % 360.0, roll_deg=roll, pitch_deg=pitch)
