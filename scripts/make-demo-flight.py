#!/usr/bin/env python3
"""Generate samples/demo-flight.nmea: a synthetic flight for Playback demos.

A short VFR hop from Herzliya (LLHZ) to Haifa (LLHA): taxi, take-off on runway 34,
climb to 3,500 ft, cruise up the coast, join the LLHA ILS final from the south, fly a
3° glide path, land and taxi clear. A small deterministic autopilot drives the same
kinematics and NMEA encoders as the built-in simulator, so the file is exactly what
the simulator would record: GNSS at 1 Hz (GGA quality 8, "simulated") with the IMU's
$PCHRA attitude interleaved at 10 Hz, one unified recording.

Everything is synthetic and the date is fixed at 2026-01-01. Re-running reproduces the
file (seeded noise, no wall clock):

    python scripts/make-demo-flight.py [OUTPUT]   # default samples/demo-flight.nmea
"""

from __future__ import annotations

import random
import sys
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from flightdeck_pi.geodesy import (  # noqa: E402
    cross_track_nm,
    distance_nm,
    initial_bearing,
    project,
)
from flightdeck_pi.sim.kinematics import SimControls, SimState, step  # noqa: E402
from flightdeck_pi.sim.nmea_encode import encode_pchra, gnss_sentences  # noqa: E402

DEFAULT_OUTPUT = ROOT / "samples" / "demo-flight.nmea"

START_UTC = datetime(2026, 1, 1, 8, 30, 0, tzinfo=UTC)
IMU_CLOCK_START_S = 1203.0  # the IMU's own clock (seconds since power-up)
DT_S = 0.1  # simulation and IMU step; GNSS is written every tenth step (1 Hz)
SEED = 2026

# Wind aloft: from 290° at 12 kt, blended in from the ground up to 1,000 ft AGL.
WIND_FROM_DEG = 290.0
WIND_KN = 12.0

# Herzliya (LLHZ): runway 34, field elevation about 40 ft.
LLHZ = (32.180426, 34.832741)
LLHZ_ELEV_FT = 40.0
RWY34_HZ_COURSE = 340.0
RWY34_HZ_THRESHOLD = project(*LLHZ, (RWY34_HZ_COURSE + 180.0) % 360.0, 0.25)
HOLD_SHORT = project(*RWY34_HZ_THRESHOLD, (RWY34_HZ_COURSE + 90.0) % 360.0, 0.05)

# Haifa (LLHA): the ILS final in flightdeck_pi/web/static/routes/LLHA_ILS.json.
AF1 = (32.7685707, 35.0618398)  # on final, 1,078 ft
LLHA_THRESHOLD = (32.8077999, 35.0447869)  # threshold, 16 ft
LLHA_ELEV_FT = 16.0
FINAL_COURSE = initial_bearing(*AF1, *LLHA_THRESHOLD)
GLIDE_FT_PER_NM = 318.0  # 3°
FINAL_FIX = project(*LLHA_THRESHOLD, (FINAL_COURSE + 180.0) % 360.0, 7.0)  # join point
COAST_FIX = (32.50, 34.90)  # off the coast near Hadera

CRUISE_FT = 3500.0
MAX_TURN_DPS = 3.0  # standard rate
TAXI_KN, ROTATE_KN, CLIMB_KN, CRUISE_KN, APPROACH_KN, TOUCHDOWN_KN = 10, 60, 85, 110, 80, 62


@dataclass
class Pilot:
    """The autopilot's memory between steps: phase, commanded speed, attitude offsets."""

    phase: str = "taxi-out"
    airspeed_kn: float = 0.0
    elapsed_s: float = 0.0
    phase_s: float = 0.0
    rotate_pitch_deg: float = 0.0
    passed_coast_fix: bool = False


def _angle_diff(target: float, current: float) -> float:
    """Signed smallest difference target - current, in degrees (-180, 180]."""
    return (target - current + 180.0) % 360.0 - 180.0


def _turn_towards(track: float, desired: float, gain: float = 0.6) -> float:
    return max(-MAX_TURN_DPS, min(MAX_TURN_DPS, gain * _angle_diff(desired, track)))


def _approach(speed: float, target: float, rate_kn_s: float) -> float:
    delta = max(-rate_kn_s * DT_S, min(rate_kn_s * DT_S, target - speed))
    return speed + delta


def _wind_at(agl_ft: float) -> float:
    return WIND_KN * max(0.0, min(1.0, agl_ft / 1000.0))


def _course_on_line(
    here: tuple[float, float], start: tuple[float, float], end: tuple[float, float]
) -> float:
    """Track that converges on the start→end line (intercept up to 30°)."""
    course = initial_bearing(*start, *end)
    xtk = cross_track_nm(*start, *end, *here)  # + right of course
    return course - max(-30.0, min(30.0, xtk * 60.0))


def _controls(state: SimState, pilot: Pilot) -> tuple[SimControls, str]:
    """One step of the autopilot: the controls to fly, and the phase after this step."""
    here = (state.lat, state.lon)
    phase = pilot.phase
    agl = state.alt_ft - (
        LLHA_ELEV_FT if phase in ("final", "flare", "rollout", "taxi-in") else LLHZ_ELEV_FT
    )
    turn = 0.0
    vs = 0.0

    if phase == "taxi-out":
        # Roll from the hold-short point onto the runway and line up.
        pilot.airspeed_kn = _approach(pilot.airspeed_kn, TAXI_KN, 2.0)
        desired = _course_on_line(here, RWY34_HZ_THRESHOLD, LLHZ)
        if distance_nm(*here, *RWY34_HZ_THRESHOLD) > 0.02 and pilot.phase_s < 25:
            desired = initial_bearing(*here, *RWY34_HZ_THRESHOLD)
        turn = _turn_towards(state.track_deg, desired, gain=0.8)
        if pilot.phase_s > 40 and abs(_angle_diff(RWY34_HZ_COURSE, state.track_deg)) < 3:
            phase = "lineup"
    elif phase == "lineup":
        pilot.airspeed_kn = _approach(pilot.airspeed_kn, 0.0, 4.0)
        turn = _turn_towards(state.track_deg, RWY34_HZ_COURSE)
        if pilot.phase_s > 20:
            phase = "takeoff"
    elif phase == "takeoff":
        pilot.airspeed_kn = _approach(pilot.airspeed_kn, CLIMB_KN, 4.5)
        turn = _turn_towards(state.track_deg, _course_on_line(here, RWY34_HZ_THRESHOLD, LLHZ))
        if pilot.airspeed_kn >= ROTATE_KN:
            pilot.rotate_pitch_deg = min(7.0, pilot.rotate_pitch_deg + 3.0 * DT_S)
            vs = min(700.0, (pilot.airspeed_kn - ROTATE_KN) * 120.0)
        if agl > 400:
            phase = "climb"
    elif phase == "climb":
        pilot.rotate_pitch_deg = max(0.0, pilot.rotate_pitch_deg - 1.0 * DT_S)
        pilot.airspeed_kn = _approach(pilot.airspeed_kn, CLIMB_KN, 1.0)
        target = COAST_FIX if agl > 1200 else project(*here, RWY34_HZ_COURSE, 1.0)
        turn = _turn_towards(state.track_deg, initial_bearing(*here, *target))
        vs = 700.0
        if state.alt_ft >= CRUISE_FT - 50:
            phase = "cruise"
    elif phase in ("cruise", "descent"):
        pilot.airspeed_kn = _approach(
            pilot.airspeed_kn, CRUISE_KN if phase == "cruise" else 100.0, 1.0
        )
        if distance_nm(*here, *COAST_FIX) < 1.0:
            pilot.passed_coast_fix = True
        target = FINAL_FIX if pilot.passed_coast_fix else COAST_FIX
        turn = _turn_towards(state.track_deg, initial_bearing(*here, *target))
        to_join = distance_nm(*here, *FINAL_FIX)
        if phase == "cruise":
            vs = max(-300.0, min(300.0, (CRUISE_FT - state.alt_ft) * 3.0))
            if target == FINAL_FIX and to_join < 9.0:
                phase = "descent"
        else:
            vs = max(-600.0, min(0.0, (2200.0 - state.alt_ft) * 3.0))
            if to_join < 1.0:
                phase = "final"
    elif phase == "final":
        pilot.airspeed_kn = _approach(pilot.airspeed_kn, APPROACH_KN, 0.8)
        turn = _turn_towards(state.track_deg, _course_on_line(here, AF1, LLHA_THRESHOLD), gain=0.8)
        to_go = distance_nm(*here, *LLHA_THRESHOLD)
        along_sign = (
            1.0
            if abs(_angle_diff(initial_bearing(*here, *LLHA_THRESHOLD), FINAL_COURSE)) < 90
            else -1.0
        )
        glide_alt = LLHA_ELEV_FT + 50.0 + along_sign * to_go * GLIDE_FT_PER_NM
        nominal_vs = -state.ground_speed_kn * GLIDE_FT_PER_NM / 60.0
        vs = max(-900.0, min(0.0, nominal_vs + (glide_alt - state.alt_ft) * 4.0))
        if agl < 30:
            phase = "flare"
    elif phase == "flare":
        pilot.airspeed_kn = _approach(pilot.airspeed_kn, TOUCHDOWN_KN, 1.5)
        pilot.rotate_pitch_deg = min(4.0, pilot.rotate_pitch_deg + 2.0 * DT_S)
        turn = _turn_towards(state.track_deg, _course_on_line(here, AF1, LLHA_THRESHOLD), gain=0.8)
        vs = -max(80.0, agl * 8.0)
        if agl <= 0.5:
            phase = "rollout"
    elif phase == "rollout":
        pilot.rotate_pitch_deg = max(0.0, pilot.rotate_pitch_deg - 2.0 * DT_S)
        pilot.airspeed_kn = _approach(pilot.airspeed_kn, TAXI_KN, 4.0)
        turn = _turn_towards(state.track_deg, FINAL_COURSE)
        if pilot.airspeed_kn <= TAXI_KN + 0.1:
            phase = "taxi-in"
    elif phase == "taxi-in":
        pilot.airspeed_kn = _approach(
            pilot.airspeed_kn, TAXI_KN if pilot.phase_s < 45 else 0.0, 2.0
        )
        turn = 9.0 if 5 < pilot.phase_s < 15 else 0.0  # vacate to the right
        if pilot.phase_s > 60 and pilot.airspeed_kn < 0.1:
            phase = "done"

    on_ground = phase in ("taxi-out", "lineup", "rollout", "taxi-in") or (
        phase == "takeoff" and vs == 0.0
    )
    wind = 0.0 if on_ground else _wind_at(max(0.0, agl))
    max_turn = 25.0 if phase in ("taxi-out", "taxi-in") else MAX_TURN_DPS
    controls = SimControls(
        turn_rate_dps=max(-max_turn, min(max_turn, turn)),
        airspeed_kn=pilot.airspeed_kn,
        vertical_speed_fpm=vs,
        wind_dir_deg=WIND_FROM_DEG,
        wind_speed_kn=wind,
    )
    return controls, phase


def _attitude(state: SimState, pilot: Pilot, rng: random.Random) -> SimState:
    """What the IMU would report: level on the ground, rotation and flare pitch, light turbulence."""
    on_ground = pilot.phase in ("taxi-out", "lineup", "rollout", "taxi-in", "done") or (
        pilot.phase == "takeoff" and state.vertical_speed_fpm == 0.0
    )
    if on_ground:
        bank, pitch = 0.0, pilot.rotate_pitch_deg
    else:
        bank = state.bank_deg + rng.gauss(0.0, 0.6)
        pitch = state.pitch_deg + pilot.rotate_pitch_deg + 2.0 + rng.gauss(0.0, 0.3)
    return replace(state, bank_deg=bank, pitch_deg=pitch)


def generate() -> list[bytes]:
    """The whole recording as raw lines (no line endings)."""
    rng = random.Random(SEED)
    heading = initial_bearing(*HOLD_SHORT, *RWY34_HZ_THRESHOLD)
    state = SimState(
        lat=HOLD_SHORT[0],
        lon=HOLD_SHORT[1],
        alt_ft=LLHZ_ELEV_FT,
        heading_deg=heading,
        track_deg=heading,
    )
    pilot = Pilot()
    lines: list[bytes] = []
    tick = 0
    while pilot.phase != "done" and pilot.elapsed_s < 3600:
        controls, next_phase = _controls(state, pilot)
        state = step(state, controls, DT_S)
        ground = (
            LLHA_ELEV_FT
            if pilot.phase in ("final", "flare", "rollout", "taxi-in")
            else LLHZ_ELEV_FT
        )
        if state.alt_ft < ground:
            state = replace(state, alt_ft=ground, vertical_speed_fpm=0.0)
        reported = _attitude(state, pilot, rng)
        if tick % 10 == 0:
            utc = START_UTC + timedelta(seconds=tick // 10)
            lines.extend(gnss_sentences(reported, utc=utc))
        lines.append(encode_pchra(reported, time_s=IMU_CLOCK_START_S + tick * DT_S))
        tick += 1
        pilot.elapsed_s += DT_S
        pilot.phase_s = 0.0 if next_phase != pilot.phase else pilot.phase_s + DT_S
        pilot.phase = next_phase
    if pilot.phase != "done":
        raise SystemExit(f"the flight did not finish (stuck in {pilot.phase!r})")
    return lines


def main() -> int:
    output = Path(sys.argv[1]) if len(sys.argv) > 1 else DEFAULT_OUTPUT
    lines = generate()
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_bytes(b"\r\n".join(lines) + b"\r\n")
    gga = sum(1 for line in lines if line[3:6] == b"GGA")
    print(f"wrote {output} ({len(lines)} lines, {gga // 60} min {gga % 60} s)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
