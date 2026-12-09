"""Pure GPS kinematics: turn GNSS fixes into the motion the AHRS fuser needs.

Threading role: none — pure functions, no I/O, no globals. Called by
ImuSerialReader to derive the kinematic acceleration that cancels the
accelerometer's gravity-reference error in flight (see ``ahrs_fusion`` and
ADR-0008). The fuser never sees ``GnssState`` directly; it only sees the small
``GnssKinematics`` this module produces.

What we compute from a GNSS fix:
  * horizontal velocity in NED metres/second, from course-over-ground +
    ground speed (both already parsed from RMC/VTG into ``GnssState``);
  * horizontal acceleration, by differentiating velocity between two *distinct*
    fixes and low-passing the result (GPS ground-velocity is far cleaner than
    position-differenced, but still benefits from light smoothing);
  * a vertical speed from differentiated GGA altitude (an advisory readout), and
    its derivative, **vertical acceleration** — used as a load-factor cue in the
    fuser's maneuver-trust gate (a pull-up/push-over means the accelerometer is a
    poor gravity reference even with no horizontal acceleration). See ADR-0008.

Why "distinct fixes": the IMU reader refreshes its cached ``GnssState`` faster
than the receiver emits new fixes, so the same fix is seen many times. We detect
a repeat (velocity and altitude unchanged) and carry the previous acceleration
forward rather than differentiating a zero delta, which would wrongly decay a
genuine, sustained acceleration toward zero between fixes.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field, replace

from flightdeck_pi.nmea_model import GnssState

# 1 knot = 1 nautical mile/hour = 1852 m / 3600 s.
KNOTS_TO_MPS = 1852.0 / 3600.0


@dataclass(frozen=True)
class GnssKinematics:
    """Read-only GPS-derived motion the AHRS corrector consumes.

    ``accel_*`` are ``None`` until two distinct fixes have been seen (or after a
    fix gap too large to differentiate). ``vertical_speed_mps`` is advisory only.
    """

    has_fix: bool = False
    ground_speed_mps: float | None = None
    course_deg: float | None = None  # true course over ground
    accel_north_mps2: float | None = None
    accel_east_mps2: float | None = None
    vertical_speed_mps: float | None = None  # advisory (GGA-diff); + = climbing
    vertical_accel_mps2: float | None = None  # d(vertical_speed)/dt; + = pulling up
    t_monotonic: float | None = None


@dataclass(frozen=True)
class _VelSample:
    """The previous velocity fix, kept so the next one can be differentiated."""

    v_north: float
    v_east: float
    elevation_m: float | None
    t: float
    time_utc: str | None = None  # source fix time, for robust repeated-fix detection


def _is_repeated_fix(
    gnss: GnssState, v_north: float, v_east: float, elevation: float | None, prev: _VelSample
) -> bool:
    """True when this fix is the same one as ``prev`` (the reader out-polls the receiver).

    Prefer the source fix's UTC timestamp — a new fix carries a new time, so this
    is robust to the derived velocity differing by floating-point rounding. Fall
    back to identical derived velocity/elevation only when no fix time is present.
    """
    if gnss.time_utc is not None and prev.time_utc is not None:
        return gnss.time_utc == prev.time_utc
    return v_north == prev.v_north and v_east == prev.v_east and elevation == prev.elevation_m


@dataclass(frozen=True)
class KinematicsState:
    """Folded kinematics: the latest ``GnssKinematics`` plus differentiation state.

    Immutable like every model in this package. ``update`` returns a new state;
    the reader keeps the latest and reads ``.kinematics`` for the fuser.
    """

    kinematics: GnssKinematics = field(default_factory=GnssKinematics)
    prev: _VelSample | None = None


def velocity_ned(gnss: GnssState) -> tuple[float, float] | None:
    """Return ``(v_north, v_east)`` in m/s from course + ground speed, or None.

    None when the receiver has no fix or has not reported both course and
    ground speed yet. Course is degrees true, measured clockwise from north, so
    north = v·cos(course) and east = v·sin(course).
    """
    if not gnss.has_fix or gnss.course_deg is None or gnss.ground_speed_kn is None:
        return None
    speed = gnss.ground_speed_kn * KNOTS_TO_MPS
    rad = math.radians(gnss.course_deg)
    return (speed * math.cos(rad), speed * math.sin(rad))


def update_kinematics(
    state: KinematicsState,
    gnss: GnssState,
    t_monotonic: float,
    *,
    accel_tau_s: float,
    vspeed_tau_s: float,
    vaccel_tau_s: float,
    dt_max_s: float,
) -> KinematicsState:
    """Fold a GNSS fix into the kinematics state and return the new state.

    ``accel_tau_s`` / ``vspeed_tau_s`` / ``vaccel_tau_s`` are first-order low-pass
    time constants (larger = smoother, more lag). Vertical acceleration is a
    second derivative of GGA altitude, so it gets the most smoothing.
    ``dt_max_s`` caps the differentiation interval: a longer gap (a dropout)
    re-seeds instead of differentiating a stale delta. On loss of fix the
    acceleration estimate is cleared and differentiation re-seeds, so a reconnect
    never emits a spurious spike.
    """
    vel = velocity_ned(gnss)
    if vel is None:
        # No usable velocity: report the fix flag, drop acceleration, and re-seed
        # so the next valid fix doesn't differentiate across the gap.
        return KinematicsState(
            kinematics=GnssKinematics(
                has_fix=gnss.has_fix,
                ground_speed_mps=None,
                course_deg=gnss.course_deg,
                vertical_speed_mps=None,
                t_monotonic=t_monotonic,
            ),
            prev=None,
        )

    v_north, v_east = vel
    elevation = gnss.elevation_m
    prev = state.prev

    # Repeated fix (reader polls faster than the receiver updates): carry the
    # previous acceleration forward rather than differentiating a zero delta.
    if prev is not None and _is_repeated_fix(gnss, v_north, v_east, elevation, prev):
        return state

    sample = _VelSample(
        v_north=v_north,
        v_east=v_east,
        elevation_m=elevation,
        t=t_monotonic,
        time_utc=gnss.time_utc,
    )

    if prev is None:
        # First fix of a run: no acceleration yet, just seed the differentiator.
        return KinematicsState(
            kinematics=GnssKinematics(
                has_fix=True,
                ground_speed_mps=math.hypot(v_north, v_east),
                course_deg=gnss.course_deg,
                accel_north_mps2=None,
                accel_east_mps2=None,
                vertical_speed_mps=None,
                t_monotonic=t_monotonic,
            ),
            prev=sample,
        )

    dt = t_monotonic - prev.t
    if dt <= 0.0 or dt > dt_max_s:
        # Bad/stale interval: re-seed without emitting acceleration.
        return KinematicsState(
            kinematics=replace(
                state.kinematics,
                has_fix=True,
                ground_speed_mps=math.hypot(v_north, v_east),
                course_deg=gnss.course_deg,
                accel_north_mps2=None,
                accel_east_mps2=None,
                vertical_speed_mps=None,
                vertical_accel_mps2=None,
                t_monotonic=t_monotonic,
            ),
            prev=sample,
        )

    accel_north = _low_pass(
        state.kinematics.accel_north_mps2, (v_north - prev.v_north) / dt, dt, accel_tau_s
    )
    accel_east = _low_pass(
        state.kinematics.accel_east_mps2, (v_east - prev.v_east) / dt, dt, accel_tau_s
    )
    prev_vspeed = state.kinematics.vertical_speed_mps
    vspeed = _vertical_speed(prev_vspeed, prev.elevation_m, elevation, dt, vspeed_tau_s)
    # Vertical acceleration (load factor) = d(vertical speed)/dt. Only defined once
    # two consecutive fixes both yielded a vertical speed.
    if prev_vspeed is None or vspeed is None:
        vaccel = None
    else:
        vaccel = _low_pass(
            state.kinematics.vertical_accel_mps2, (vspeed - prev_vspeed) / dt, dt, vaccel_tau_s
        )

    return KinematicsState(
        kinematics=GnssKinematics(
            has_fix=True,
            ground_speed_mps=math.hypot(v_north, v_east),
            course_deg=gnss.course_deg,
            accel_north_mps2=accel_north,
            accel_east_mps2=accel_east,
            vertical_speed_mps=vspeed,
            vertical_accel_mps2=vaccel,
            t_monotonic=t_monotonic,
        ),
        prev=sample,
    )


def _low_pass(prev: float | None, raw: float, dt: float, tau_s: float) -> float:
    """First-order low-pass: blend the new raw value toward the running estimate.

    ``alpha = dt / (tau + dt)`` makes the smoothing frame-rate independent. A
    ``tau`` of 0 (or no prior estimate) passes the raw value straight through.
    """
    if prev is None or tau_s <= 0.0:
        return raw
    alpha = dt / (tau_s + dt)
    return prev + alpha * (raw - prev)


def _vertical_speed(
    prev_vspeed: float | None,
    prev_elev: float | None,
    elev: float | None,
    dt: float,
    tau_s: float,
) -> float | None:
    """Advisory vertical speed (m/s, + = climbing) from differentiated altitude.

    Returns None until two fixes both carry an altitude. Low-passed because GGA
    altitude is metre-quantised and noisy — this is a readout only, never a
    filter input.
    """
    if prev_elev is None or elev is None:
        return None
    return _low_pass(prev_vspeed, (elev - prev_elev) / dt, dt, tau_s)
