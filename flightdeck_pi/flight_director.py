"""Pure flight-director command law (advisory single-cue guidance).

Threading role: none — a pure function, no I/O and no globals (hard rule #4).
State ownership: none; every input is passed in and an immutable ``FdCommand``
is returned. The web layer calls :func:`compute_fd` from the telemetry
serializer.

The flight director is **display/advisory only** — it produces a commanded bank
and pitch attitude that the PFD draws as a single-cue V-bar for the pilot to
hand-fly. It never controls the aircraft (consistent with the whole nav/PFD
subsystem being off the recording path; ADR-0010, ADR-0028).

Conventions (standard glass-cockpit behaviour):
  * Lateral modes — ``hdg`` (steer to the heading bug), ``nav``/``fms`` (intercept
    and track the active course), or ``None`` ⇒ wings level.
  * Vertical modes — ``alt`` (altitude hold: hold the captured ``alt_hold_ft``, the
    altitude present when ALT engaged), ``vs`` (hold the selected vertical speed while
    ``alt`` is *armed* — smoothly level off and capture the preselect ``selected_alt_ft``),
    ``vnav`` (fly the VNAV path to null vertical deviation). VS always arms ALT; the
    VS→ALT transition itself is a stateful capture applied by ``AppState`` (the pitch law
    here only produces the smooth level-off).

Inputs are primitives (not a ``NavGuidance``) so the serializer can feed the
already-computed nav block and the tests can exercise each law in isolation.
Gains and limits are approximate advisory values (documented inline); the bars
guide, they do not autoland.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Literal

LateralMode = Literal["hdg", "nav", "fms"]
VerticalMode = Literal["alt", "vs", "vnav"]

# --- limits (aviation conventions) -----------------------------------------
BANK_LIMIT_DEG = 25.0  # standard FD/AP bank limit for enroute manoeuvring
MAX_INTERCEPT_DEG = 45.0  # largest intercept angle the FD will command onto a course
PITCH_UP_LIMIT_DEG = 15.0  # command-bar clamp so a big error can't peg the bar
PITCH_DOWN_LIMIT_DEG = -10.0  # descents are gentler than climbs (energy/comfort)

# --- gains (approximate; advisory only) ------------------------------------
K_HDG = 1.0  # bank deg per deg of heading error → full bank at ~25° off
K_TRK = 1.0  # bank deg per deg of track error onto the commanded intercept
K_XTK_DEG_PER_NM = 30.0  # intercept angle per nm of cross-track (capped at 45°)
K_ALT_VS_PER_FT = 10.0  # target climb/descent fpm per ft of altitude error
ALT_CAPTURE_VS_FPM = 1000.0  # cap the altitude-hold vertical speed
ALT_CAPTURE_BAND_FT = 200.0  # start blending VS → level-off within this of the preselect
ALT_CAPTURE_FLIP_FT = 50.0  # AppState flips VS → ALT (hold) within this of the preselect
K_VNAV_VS_PER_FT = 5.0  # target fpm per ft of VNAV vertical deviation
VNAV_VS_FPM = 1500.0  # cap the VNAV path-correction vertical speed

KN_TO_FPM = 101.26859  # 1 knot = 101.27 ft/min (for VS→flight-path-angle)


@dataclass(frozen=True)
class FdCommand:
    """The flight-director command bars + the modes that produced them.

    ``valid`` is True only when the FD is on *and* live attitude is available;
    when False the command angles are 0 and the PFD hides the V-bar. ``lateral``
    and ``vertical`` are echoed even when invalid so the FMA can annunciate the
    armed modes.
    """

    on: bool
    lateral: LateralMode | None
    vertical: VerticalMode | None
    vertical_armed: VerticalMode | None  # armed sub-mode (e.g. ALT armed under VS)
    roll_cmd_deg: float
    pitch_cmd_deg: float
    valid: bool


def _wrap180(deg: float) -> float:
    """Wrap an angle difference into (-180, 180]."""
    return (deg + 180.0) % 360.0 - 180.0


def _clamp(value: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, value))


def _roll_command(
    lateral: LateralMode | None,
    selected_hdg_deg: float | None,
    desired_track_deg: float | None,
    cross_track_nm: float | None,
    heading_deg: float | None,
    track_deg: float | None,
) -> float:
    """Commanded bank angle (deg, +right). 0 ⇒ wings level."""
    if lateral == "hdg":
        if selected_hdg_deg is None or heading_deg is None:
            return 0.0
        err = _wrap180(selected_hdg_deg - heading_deg)
        return _clamp(K_HDG * err, -BANK_LIMIT_DEG, BANK_LIMIT_DEG)
    if lateral in ("nav", "fms"):
        # Intercept the active course: offset the desired track toward the course
        # by an angle proportional to cross-track, then bank to fly that track.
        # cross_track_nm is +right of course, so a positive error commands a LEFT
        # intercept (desired_track minus intercept) to regain the centreline.
        if desired_track_deg is None or cross_track_nm is None:
            return 0.0
        current = track_deg if track_deg is not None else heading_deg
        if current is None:
            return 0.0
        intercept = _clamp(K_XTK_DEG_PER_NM * cross_track_nm, -MAX_INTERCEPT_DEG, MAX_INTERCEPT_DEG)
        cmd_track = desired_track_deg - intercept
        trk_err = _wrap180(cmd_track - current)
        return _clamp(K_TRK * trk_err, -BANK_LIMIT_DEG, BANK_LIMIT_DEG)
    return 0.0


def _vs_to_pitch(target_vs_fpm: float, ground_speed_kn: float | None) -> float:
    """Convert a target vertical speed to a commanded pitch (≈ flight-path angle).

    Advisory only: aerodynamic AoA is ignored, so commanded pitch is taken equal
    to the geometric flight-path angle. Clamped to the command-bar pitch limits.
    """
    gs_fpm = (ground_speed_kn or 0.0) * KN_TO_FPM
    if gs_fpm <= 1.0:
        # Below taxi speed the angle is undefined; command a gentle pitch in the
        # right direction so the bar still points the correct way.
        fpa = math.copysign(PITCH_UP_LIMIT_DEG, target_vs_fpm) if target_vs_fpm else 0.0
    else:
        fpa = math.degrees(math.atan2(target_vs_fpm, gs_fpm))
    return _clamp(fpa, PITCH_DOWN_LIMIT_DEG, PITCH_UP_LIMIT_DEG)


def _pitch_command(
    vertical: VerticalMode | None,
    selected_alt_ft: float | None,
    selected_vs_fpm: float | None,
    alt_hold_ft: float | None,
    vnav_active: bool,
    vertical_deviation_ft: float | None,
    altitude_ft: float | None,
    ground_speed_kn: float | None,
) -> float:
    """Commanded pitch attitude (deg, +up). 0 ⇒ pitch neutral."""
    if vertical == "alt":
        # Altitude hold: hold the captured altitude (the altitude present when ALT
        # engaged) — the preselect is NOT a target here (it only guards VS).
        if alt_hold_ft is None or altitude_ft is None:
            return 0.0
        alt_err = alt_hold_ft - altitude_ft
        target_vs = _clamp(K_ALT_VS_PER_FT * alt_err, -ALT_CAPTURE_VS_FPM, ALT_CAPTURE_VS_FPM)
        return _vs_to_pitch(target_vs, ground_speed_kn)
    if vertical == "vs":
        if selected_vs_fpm is None:
            return 0.0
        target_vs = selected_vs_fpm
        # ALT is armed under VS: the preselect is a GUARD — as we close on it (and are
        # moving toward it) blend the VS smoothly to zero so the level-off is gentle.
        # AppState then flips VS → ALT at the flip band (holding that altitude).
        if selected_alt_ft is not None and altitude_ft is not None:
            err = selected_alt_ft - altitude_ft  # + ⇒ preselect above us
            closing = (err >= 0.0) == (selected_vs_fpm > 0.0)
            if closing and abs(err) < ALT_CAPTURE_BAND_FT:
                capture_vs = K_ALT_VS_PER_FT * err  # → 0 at the preselect
                if abs(capture_vs) < abs(selected_vs_fpm):
                    target_vs = capture_vs  # only ever slow down, never speed up
        return _vs_to_pitch(target_vs, ground_speed_kn)
    if vertical == "vnav":
        if not vnav_active or vertical_deviation_ft is None:
            return 0.0
        # Above the path (positive deviation) ⇒ command a descent to rejoin it.
        target_vs = _clamp(-K_VNAV_VS_PER_FT * vertical_deviation_ft, -VNAV_VS_FPM, VNAV_VS_FPM)
        return _vs_to_pitch(target_vs, ground_speed_kn)
    return 0.0


def compute_fd(
    *,
    on: bool,
    lateral: LateralMode | None,
    vertical: VerticalMode | None,
    selected_hdg_deg: float | None,
    selected_alt_ft: float | None,
    selected_vs_fpm: float | None,
    alt_hold_ft: float | None,
    desired_track_deg: float | None,
    cross_track_nm: float | None,
    vnav_active: bool,
    vertical_deviation_ft: float | None,
    roll_deg: float | None,
    pitch_deg: float | None,
    heading_deg: float | None,
    gps_track_deg: float | None,
    altitude_ft: float | None,
    ground_speed_kn: float | None,
) -> FdCommand:
    """Compute the advisory flight-director command bars for the current state.

    Returns an ``FdCommand`` with ``valid=False`` (and zero command angles) when
    the FD is off or live attitude is unavailable — the PFD then hides the V-bar
    but still annunciates the armed ``lateral``/``vertical`` modes. The nav inputs
    (``desired_track_deg``/``cross_track_nm``/``vnav_active``/``vertical_deviation_ft``)
    come straight from the active nav guidance and are None/False when no route is
    active, in which case ``nav``/``fms``/``vnav`` fall back to wings-level / neutral.
    ``vertical_armed`` is ``"alt"`` whenever VS is engaged (VS always arms ALT).
    """
    # VS always arms ALT (the preselect is its stop guard).
    vertical_armed: VerticalMode | None = "alt" if vertical == "vs" else None
    attitude_ok = roll_deg is not None and pitch_deg is not None
    if not on or not attitude_ok:
        return FdCommand(
            on=on,
            lateral=lateral,
            vertical=vertical,
            vertical_armed=vertical_armed,
            roll_cmd_deg=0.0,
            pitch_cmd_deg=0.0,
            valid=False,
        )
    roll_cmd = _roll_command(
        lateral, selected_hdg_deg, desired_track_deg, cross_track_nm, heading_deg, gps_track_deg
    )
    pitch_cmd = _pitch_command(
        vertical,
        selected_alt_ft,
        selected_vs_fpm,
        alt_hold_ft,
        vnav_active,
        vertical_deviation_ft,
        altitude_ft,
        ground_speed_kn,
    )
    return FdCommand(
        on=True,
        lateral=lateral,
        vertical=vertical,
        vertical_armed=vertical_armed,
        roll_cmd_deg=roll_cmd,
        pitch_cmd_deg=pitch_cmd,
        valid=True,
    )
