"""Pure, deterministic aircraft kinematics for Simulator mode (ADR-0015).

Threading role: none — :func:`step` is a pure function of (state, controls, dt),
with no clock and no randomness, so a test can fly a fixed scenario and get the
same numbers every run. Ported from the predecessor FMS ``aircraft_sim``: heading
integrates a commanded turn rate, a **wind triangle** separates track-over-ground
from heading-through-the-air (so GPS course can differ from IMU heading), and the
aircraft advances along its track with the shared great-circle
:func:`~flightdeck_pi.navigation.project`.

State ownership: none — :class:`SimState` is immutable; :func:`step` returns the
next one. The stateful holder is :class:`~flightdeck_pi.sim.engine.SimEngine`.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

from flightdeck_pi.navigation import project

# Unit conversions.
_KN_TO_MPS = 1852.0 / 3600.0  # knots → metres/second
_FPM_TO_MPS = 0.3048 / 60.0  # feet/minute → metres/second
_G_MPS2 = 9.80665  # standard gravity, for the coordinated-turn bank angle
_MAX_BANK_DEG = 60.0  # clamp so an absurd turn rate can't invert the attitude


@dataclass(frozen=True)
class SimState:
    """The simulated aircraft's instantaneous state (all angles degrees true).

    ``heading_deg`` is where the nose points (the IMU/PFD heading); ``track_deg``
    is the path over the ground (the GPS course). They are equal in calm air and
    diverge with wind. ``ground_speed_kn`` is the resulting speed over ground.
    """

    lat: float = 0.0
    lon: float = 0.0
    alt_ft: float = 0.0
    heading_deg: float = 0.0
    ground_speed_kn: float = 0.0
    vertical_speed_fpm: float = 0.0
    bank_deg: float = 0.0
    pitch_deg: float = 0.0
    track_deg: float = 0.0


@dataclass(frozen=True)
class SimControls:
    """The pilot's commanded inputs (manual control; ADR-0015).

    ``turn_rate_dps`` integrates the heading (>0 turns right). ``airspeed_kn`` and
    ``vertical_speed_fpm`` are applied directly (the pilot commands them). Wind is
    optional: ``wind_dir_deg`` is the direction it blows *from*; 0 speed is calm.
    """

    turn_rate_dps: float = 0.0
    airspeed_kn: float = 0.0
    vertical_speed_fpm: float = 0.0
    wind_dir_deg: float = 0.0
    wind_speed_kn: float = 0.0


def step(state: SimState, controls: SimControls, dt_s: float) -> SimState:
    """Advance the aircraft by ``dt_s`` seconds and return the next state.

    Pure and deterministic. ``dt_s`` may be 0 (the first tick), which still folds
    the controls into the attitude/track without moving the aircraft.
    """
    dt = max(0.0, dt_s)
    heading = (state.heading_deg + controls.turn_rate_dps * dt) % 360.0

    track_deg, ground_speed_kn = _wind_triangle(heading, controls)
    dist_nm = ground_speed_kn * (dt / 3600.0)
    lat, lon = project(state.lat, state.lon, track_deg, dist_nm)

    alt_ft = state.alt_ft + controls.vertical_speed_fpm * (dt / 60.0)

    return SimState(
        lat=lat,
        lon=lon,
        alt_ft=alt_ft,
        heading_deg=heading,
        ground_speed_kn=ground_speed_kn,
        vertical_speed_fpm=controls.vertical_speed_fpm,
        bank_deg=bank_for_turn(controls.turn_rate_dps, controls.airspeed_kn),
        pitch_deg=pitch_for_climb(controls.vertical_speed_fpm, controls.airspeed_kn),
        track_deg=track_deg,
    )


def _wind_triangle(heading_deg: float, controls: SimControls) -> tuple[float, float]:
    """Return (track_deg, ground_speed_kn) from heading + airspeed + wind.

    Ground vector = air vector + wind vector. Wind blows *from* ``wind_dir_deg``,
    so its vector points the opposite way (subtracted here). North is x, east is y,
    so ``atan2(east, north)`` is a true bearing. Matches the old FMS formula.
    """
    h = math.radians(heading_deg)
    wd = math.radians(controls.wind_dir_deg)
    tas = controls.airspeed_kn
    gnd_n = tas * math.cos(h) - controls.wind_speed_kn * math.cos(wd)
    gnd_e = tas * math.sin(h) - controls.wind_speed_kn * math.sin(wd)
    ground_speed = math.hypot(gnd_n, gnd_e)
    if ground_speed < 1e-6:
        # Hover / wind exactly cancels airspeed: track is undefined, so keep the
        # nose direction rather than snapping to an arbitrary atan2(0, 0) = 0.
        return heading_deg % 360.0, 0.0
    track = math.degrees(math.atan2(gnd_e, gnd_n)) % 360.0
    return track, ground_speed


def bank_for_turn(turn_rate_dps: float, airspeed_kn: float) -> float:
    """Coordinated-turn bank angle: tan(bank) = omega * V / g (clamped)."""
    omega = math.radians(turn_rate_dps)  # rad/s
    v_mps = airspeed_kn * _KN_TO_MPS
    bank = math.degrees(math.atan(omega * v_mps / _G_MPS2))
    return max(-_MAX_BANK_DEG, min(_MAX_BANK_DEG, bank))


def pitch_for_climb(vertical_speed_fpm: float, airspeed_kn: float) -> float:
    """Pitch ≈ flight-path angle: asin(vertical speed / true airspeed)."""
    tas_mps = airspeed_kn * _KN_TO_MPS
    if tas_mps < 0.1:
        return 0.0
    ratio = (vertical_speed_fpm * _FPM_TO_MPS) / tas_mps
    return math.degrees(math.asin(max(-1.0, min(1.0, ratio))))
