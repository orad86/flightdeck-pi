"""Pure GPS-aided AHRS complementary filter for the RSX-UM7 (ADR-0008).

Threading role: none — pure functions, no I/O, no globals. ``step`` folds one
synchronized IMU sample plus the latest GPS kinematics into an immutable
``AhrsState``, exactly like ``imu_model.apply_pchra`` folds a sentence.

Why this exists: the UM7 is an *unaided* MEMS AHRS — it references gravity from
the accelerometer, so under sustained acceleration its roll/pitch are wrong
(coordinated turns under-read bank; takeoff acceleration reads false nose-up).
We cancel that by trusting integrated gyro rates *through* a maneuver and only
correcting toward the UM7's accel-referenced attitude when GPS says the platform
is **not** accelerating. GPS course-over-ground supplies a drift-free true
heading. This is a situational-awareness aid, NOT a certified instrument.

Honesty is a first-class output: ``AhrsState.mode`` is FUSED (GPS-aided this
step), DEGRADED (running but GPS/maneuver outside the modeled envelope — leaning
on gyro/UM7 alone), or UNAIDED (no gyro rates available — raw UM7 pass-through).
On any failure ``step`` falls back to the raw UM7 attitude rather than guessing.

The maths is plain ``math`` only — no numpy, no new dependency (ADR-0008).
"""

from __future__ import annotations

import enum
import math
from dataclasses import dataclass

from flightdeck_pi.gps_kinematics import GnssKinematics

# Below this pitch magnitude the Euler-rate transform is well-conditioned; above
# it tan/sec blow up near the gimbal-lock singularity, so we clamp.
_MAX_PITCH_DEG = 89.0

# Flight-path angle = atan2(vertical, ground) is meaningless near zero ground
# speed (it swings toward ±90° on altitude noise alone), so we suppress it below
# this floor — confirmed needed by replaying a real capture that ends stationary.
_MIN_FPA_GROUND_SPEED_MPS = 2.0

# Standard gravity, for the accelerometer (which reports specific force in g).
_G = 9.80665

# Below this fraction of g in the body y-z plane, recovered roll (atan2(gy, gz))
# is ill-conditioned (gravity nearly along body-x) — reject rather than emit noise.
_MIN_ROLL_GRAVITY_FRACTION = 0.05


class FusionMode(str, enum.Enum):
    """How much to trust the displayed attitude this instant.

    str-valued so it serialises straight into the JSON telemetry payload.
    """

    FUSED = "FUSED"  # GPS-aided this step: maneuver errors actively corrected
    DEGRADED = "DEGRADED"  # running, but GPS/maneuver outside the modeled envelope
    UNAIDED = "UNAIDED"  # no gyro rates — raw UM7 pass-through (today's behaviour)


@dataclass(frozen=True)
class ImuSample:
    """One synchronized UM7 reading the filter folds in.

    Gyro rates and accelerometer are ``None`` when the UM7 is not emitting them.
    The filter degrades gracefully: no rates ⇒ UNAIDED pass-through; the
    accelerometer is used only by the opt-in gravity-recovery mode (Strategy A).
    """

    roll_deg: float  # UM7 onboard attitude (accel/mag-referenced)
    pitch_deg: float
    mag_heading_deg: float
    p_dps: float | None = None  # body roll rate  (gyro x), deg/s
    q_dps: float | None = None  # body pitch rate (gyro y), deg/s
    r_dps: float | None = None  # body yaw rate   (gyro z), deg/s
    ax_mps2: float | None = None  # specific force, body x-fwd (m/s^2)
    ay_mps2: float | None = None  # specific force, body y-right
    az_mps2: float | None = None  # specific force, body z-down (~ -g at rest)
    t_monotonic: float = 0.0


@dataclass(frozen=True)
class FusionParams:
    """Filter tuning. Built from ``config.imu_fusion``; see config.example.yaml."""

    attitude_tau_s: float = 1.0  # complementary time constant pulling gyro→UM7
    heading_tau_s: float = 2.0  # complementary time constant pulling gyro→GPS track
    heading_min_speed_mps: float = 5.0  # below this, GPS course is meaningless
    maneuver_accel_threshold_mps2: float = 0.5  # full UM7 trust below this accel
    maneuver_accel_max_envelope_mps2: float = 4.0  # above this, trust gyro only
    max_dt_s: float = 0.5  # larger gap ⇒ re-seed instead of integrating
    gravity_recovery_enabled: bool = False  # Strategy A: GPS-corrected accel attitude
    gravity_recovery_max_g_dev: float = 0.35  # reject recovery if |g| strays this far from 1g


@dataclass(frozen=True)
class AhrsState:
    """Published attitude/heading the UI renders, plus the filter's integrator state.

    ``heading_deg`` is the authoritative heading: GPS-track **true** when FUSED
    and moving, otherwise UM7 **magnetic** (``heading_is_true`` says which).
    ``gps_track_deg`` / ``mag_heading_deg`` are surfaced raw so the UI can show
    both. ``vertical_speed_mps`` / ``flight_path_deg`` are GPS advisories — never
    fed back into pitch (ADR-0008 v1 scope cut).
    """

    roll_deg: float = 0.0
    pitch_deg: float = 0.0
    heading_deg: float = 0.0
    heading_is_true: bool = False
    gps_track_deg: float | None = None
    mag_heading_deg: float | None = None
    vertical_speed_mps: float | None = None
    flight_path_deg: float | None = None
    declination_deg: float = 0.0  # auto-learned mag→true; 0 in v1 (Phase C)
    mode: FusionMode = FusionMode.UNAIDED
    last_t: float | None = None
    initialized: bool = False


def step(
    ahrs: AhrsState,
    sample: ImuSample,
    kin: GnssKinematics,
    params: FusionParams,
) -> AhrsState:
    """Fold one IMU sample + GPS kinematics into a new ``AhrsState``.

    ``dt`` is derived from ``sample.t_monotonic - ahrs.last_t`` and clamped to
    ``params.max_dt_s``; outside a sane window we re-seed from the UM7 rather than
    integrate a huge or negative step. Returns a fresh frozen state every call.
    """
    advisory = _advisories(kin)

    have_rates = sample.p_dps is not None and sample.q_dps is not None and sample.r_dps is not None
    dt = None if ahrs.last_t is None else sample.t_monotonic - ahrs.last_t
    must_seed = not ahrs.initialized or dt is None or dt <= 0.0 or dt > params.max_dt_s

    if must_seed:
        return _seed(sample, kin, params, advisory, have_rates)

    assert dt is not None  # narrowed by must_seed above; for mypy

    # --- Attitude: gyro prediction corrected toward a reference attitude ---
    recovered = False
    if have_rates:
        pred_roll, pred_pitch, pred_head = _integrate_euler(
            ahrs.roll_deg, ahrs.pitch_deg, ahrs.heading_deg, sample, dt
        )
        ref: tuple[float, float] | None = None
        if params.gravity_recovery_enabled:
            # Strategy A: GPS-corrected accel attitude, valid even mid-maneuver.
            ref = recover_attitude(
                sample, kin, ahrs.roll_deg, ahrs.pitch_deg, ahrs.heading_deg, params
            )
        if ref is not None:
            ref_roll, ref_pitch = ref
            trust = 1.0  # kinematic-compensated reference — no need to ride the gyro
            recovered = True
        else:
            # Strategy B: correct toward the raw UM7 attitude, but only when GPS
            # says we're not accelerating (low trust mid-maneuver ⇒ ride the gyro).
            ref_roll, ref_pitch = sample.roll_deg, sample.pitch_deg
            trust = _maneuver_trust(kin, params)
        k_att = _alpha(dt, params.attitude_tau_s) * trust
        roll = pred_roll + k_att * _short_diff(ref_roll, pred_roll)
        pitch = pred_pitch + k_att * _short_diff(ref_pitch, pred_pitch)
    else:
        # No gyro: nothing to ride through a maneuver — show the UM7 as-is.
        pred_head = ahrs.heading_deg
        roll, pitch = sample.roll_deg, sample.pitch_deg

    pitch = _clamp(pitch, -_MAX_PITCH_DEG, _MAX_PITCH_DEG)

    # --- Heading: GPS-track true when moving with a fix, else UM7 magnetic ---
    heading, heading_is_true = _fuse_heading(
        pred_head, sample, kin, params, ahrs.declination_deg, dt
    )

    mode = _mode(have_rates, kin, params, recovered=recovered)

    return AhrsState(
        roll_deg=roll,
        pitch_deg=pitch,
        heading_deg=heading,
        heading_is_true=heading_is_true,
        gps_track_deg=kin.course_deg if kin.has_fix else None,
        mag_heading_deg=sample.mag_heading_deg,
        vertical_speed_mps=advisory[0],
        flight_path_deg=advisory[1],
        declination_deg=ahrs.declination_deg,
        mode=mode,
        last_t=sample.t_monotonic,
        initialized=True,
    )


def _seed(
    sample: ImuSample,
    kin: GnssKinematics,
    params: FusionParams,
    advisory: tuple[float | None, float | None],
    have_rates: bool,
) -> AhrsState:
    """Initialise (or re-seed after a gap) from the raw UM7 sample — no integration."""
    moving_fix = (
        kin.has_fix
        and kin.ground_speed_mps is not None
        and (kin.ground_speed_mps >= params.heading_min_speed_mps)
    )
    if moving_fix and kin.course_deg is not None:
        heading, heading_is_true = _wrap(kin.course_deg), True
    else:
        heading, heading_is_true = _wrap(sample.mag_heading_deg), False
    # We have no fusion history yet: warn (DEGRADED) if we *could* fuse, else UNAIDED.
    mode = FusionMode.DEGRADED if have_rates else FusionMode.UNAIDED
    return AhrsState(
        roll_deg=sample.roll_deg,
        pitch_deg=_clamp(sample.pitch_deg, -_MAX_PITCH_DEG, _MAX_PITCH_DEG),
        heading_deg=heading,
        heading_is_true=heading_is_true,
        gps_track_deg=kin.course_deg if kin.has_fix else None,
        mag_heading_deg=sample.mag_heading_deg,
        vertical_speed_mps=advisory[0],
        flight_path_deg=advisory[1],
        declination_deg=0.0,
        mode=mode,
        last_t=sample.t_monotonic,
        initialized=True,
    )


def _integrate_euler(
    roll: float, pitch: float, heading: float, sample: ImuSample, dt: float
) -> tuple[float, float, float]:
    """Propagate Euler angles over ``dt`` from body rates (standard 3-2-1 transform).

    Inputs in degrees; rates in deg/s. ``cos(pitch)`` is clamped away from zero
    so the heading/roll rates stay finite near the ±90° gimbal-lock singularity.
    """
    p = sample.p_dps or 0.0
    q = sample.q_dps or 0.0
    r = sample.r_dps or 0.0
    phi = math.radians(roll)
    theta = math.radians(_clamp(pitch, -_MAX_PITCH_DEG, _MAX_PITCH_DEG))
    sin_phi, cos_phi = math.sin(phi), math.cos(phi)
    tan_theta = math.tan(theta)
    cos_theta = math.cos(theta)

    roll_rate = p + (sin_phi * tan_theta) * q + (cos_phi * tan_theta) * r
    pitch_rate = cos_phi * q - sin_phi * r
    head_rate = (sin_phi / cos_theta) * q + (cos_phi / cos_theta) * r

    return (
        roll + roll_rate * dt,
        pitch + pitch_rate * dt,
        _wrap(heading + head_rate * dt),
    )


def _fuse_heading(
    pred_head: float,
    sample: ImuSample,
    kin: GnssKinematics,
    params: FusionParams,
    declination_deg: float,
    dt: float,
) -> tuple[float, bool]:
    """Return ``(heading_deg, heading_is_true)``.

    Moving with a fix ⇒ complementary-blend the gyro-propagated heading toward
    GPS course (true, drift-free). Otherwise fall back to UM7 magnetic heading
    (plus any declination), since GPS course is meaningless at low speed.
    """
    moving = (
        kin.has_fix
        and kin.course_deg is not None
        and kin.ground_speed_mps is not None
        and kin.ground_speed_mps >= params.heading_min_speed_mps
    )
    if moving:
        assert kin.course_deg is not None
        k = _alpha(dt, params.heading_tau_s)
        blended = pred_head + k * _short_diff(kin.course_deg, pred_head)
        return _wrap(blended), True
    return _wrap(sample.mag_heading_deg + declination_deg), False


def recover_attitude(
    sample: ImuSample,
    kin: GnssKinematics,
    est_roll: float,
    est_pitch: float,
    est_yaw: float,
    params: FusionParams,
) -> tuple[float, float] | None:
    """GPS-corrected gravity recovery → ``(roll_deg, pitch_deg)`` or None (Strategy A).

    The accelerometer measures specific force ``f = a - g`` in the body frame. The
    UM7's onboard attitude assumes ``a = 0``, so it is wrong while accelerating
    (lateral accel reads as false bank, longitudinal as false pitch). Here we
    subtract the GPS-derived kinematic acceleration — rotated into the body frame
    using the current attitude estimate — to recover the true gravity direction,
    then read roll/pitch from it. Unlike Strategy B (ride the gyro and hold), this
    re-references attitude *through* the maneuver, so it does not accrue gyro drift.

    Returns None when the accelerometer or GPS acceleration is unavailable, or when
    the recovered ``|g|`` strays too far from 1 g (high jerk / bad time-sync) — the
    caller then falls back to the gyro + UM7 path.
    """
    if sample.ax_mps2 is None or sample.ay_mps2 is None or sample.az_mps2 is None:
        return None
    if kin.accel_north_mps2 is None or kin.accel_east_mps2 is None:
        return None
    a_down = -(kin.vertical_accel_mps2 or 0.0)  # NED down is +; climbing accel is up
    ax_b, ay_b, az_b = _ned_to_body(
        kin.accel_north_mps2, kin.accel_east_mps2, a_down, est_roll, est_pitch, est_yaw
    )
    # gravity (body) = kinematic acceleration (body) - measured specific force (body)
    gx = ax_b - sample.ax_mps2
    gy = ay_b - sample.ay_mps2
    gz = az_b - sample.az_mps2
    mag = math.sqrt(gx * gx + gy * gy + gz * gz)
    dev = params.gravity_recovery_max_g_dev
    if not (_G * (1.0 - dev) <= mag <= _G * (1.0 + dev)):
        return None
    # Roll is ill-conditioned when gravity lies nearly along the body x-axis
    # (gy ≈ gz ≈ 0): a vector of valid magnitude can still point sideways and make
    # atan2(gy, gz) pure noise. Reject it and let the caller fall back to the gyro.
    if math.hypot(gy, gz) < _G * _MIN_ROLL_GRAVITY_FRACTION:
        return None
    roll = math.degrees(math.atan2(gy, gz))
    pitch = math.degrees(math.atan2(-gx, math.hypot(gy, gz)))
    return (roll, pitch)


def _ned_to_body(
    a_north: float, a_east: float, a_down: float, roll_deg: float, pitch_deg: float, yaw_deg: float
) -> tuple[float, float, float]:
    """Rotate an NED vector into the body frame via the 3-2-1 (yaw-pitch-roll) DCM."""
    phi = math.radians(roll_deg)
    theta = math.radians(pitch_deg)
    psi = math.radians(yaw_deg)
    sphi, cphi = math.sin(phi), math.cos(phi)
    sth, cth = math.sin(theta), math.cos(theta)
    spsi, cpsi = math.sin(psi), math.cos(psi)
    bx = cth * cpsi * a_north + cth * spsi * a_east - sth * a_down
    by = (
        (sphi * sth * cpsi - cphi * spsi) * a_north
        + (sphi * sth * spsi + cphi * cpsi) * a_east
        + sphi * cth * a_down
    )
    bz = (
        (cphi * sth * cpsi + sphi * spsi) * a_north
        + (cphi * sth * spsi - sphi * cpsi) * a_east
        + cphi * cth * a_down
    )
    return (bx, by, bz)


def _total_accel(kin: GnssKinematics) -> float | None:
    """Magnitude of the GPS-derived kinematic acceleration, or None if unknown.

    Includes the **vertical** component (load factor) when available: a pull-up or
    push-over leaves horizontal acceleration near zero yet still makes the
    measured specific force deviate from gravity, so the UM7's accel-referenced
    attitude is unreliable. A pure vertical acceleration does not *tilt* apparent
    gravity, so it cannot inform attitude direction — hence it feeds this trust
    magnitude (whether to ride the gyro), not a roll/pitch correction (ADR-0008).
    """
    if kin.accel_north_mps2 is None or kin.accel_east_mps2 is None:
        return None
    if kin.vertical_accel_mps2 is None:
        return math.hypot(kin.accel_north_mps2, kin.accel_east_mps2)
    return math.sqrt(kin.accel_north_mps2**2 + kin.accel_east_mps2**2 + kin.vertical_accel_mps2**2)


def _maneuver_trust(kin: GnssKinematics, params: FusionParams) -> float:
    """How much to trust the UM7 accel reference now, in [0, 1].

    1.0 when GPS shows little kinematic acceleration (UM7 attitude is honest),
    ramping to 0.0 past the maneuver envelope (ride the gyro instead). When GPS
    acceleration is unknown we return 1.0 (nothing better to lean on) — the mode
    flag, not the gain, is what tells the operator the aid is absent.
    """
    accel = _total_accel(kin)
    if accel is None:
        return 1.0
    lo = params.maneuver_accel_threshold_mps2
    hi = params.maneuver_accel_max_envelope_mps2
    if accel <= lo:
        return 1.0
    if accel >= hi or hi <= lo:
        return 0.0
    return 1.0 - (accel - lo) / (hi - lo)


def _mode(
    have_rates: bool, kin: GnssKinematics, params: FusionParams, *, recovered: bool = False
) -> FusionMode:
    """Classify this step for the honesty pill (see FusionMode)."""
    if not have_rates:
        return FusionMode.UNAIDED
    if recovered:
        # Strategy A actively re-referenced attitude with GPS — aided through the
        # maneuver, so FUSED even when total acceleration is high.
        return FusionMode.FUSED
    accel = _total_accel(kin)
    aided = (
        kin.has_fix
        and accel is not None
        and kin.ground_speed_mps is not None
        and kin.ground_speed_mps >= params.heading_min_speed_mps
        and accel <= params.maneuver_accel_max_envelope_mps2
    )
    return FusionMode.FUSED if aided else FusionMode.DEGRADED


def _advisories(kin: GnssKinematics) -> tuple[float | None, float | None]:
    """GPS advisory readouts: ``(vertical_speed_mps, flight_path_angle_deg)``."""
    vspeed = kin.vertical_speed_mps
    if (
        vspeed is None
        or kin.ground_speed_mps is None
        or kin.ground_speed_mps < _MIN_FPA_GROUND_SPEED_MPS
    ):
        return (vspeed, None)
    return (vspeed, math.degrees(math.atan2(vspeed, kin.ground_speed_mps)))


def _alpha(dt: float, tau_s: float) -> float:
    """Frame-rate-independent complementary blend weight in [0, 1]."""
    if tau_s <= 0.0:
        return 1.0
    return dt / (tau_s + dt)


def _short_diff(target: float, current: float) -> float:
    """Signed shortest angular difference ``target - current`` in (-180, 180]."""
    return ((target - current + 180.0) % 360.0) - 180.0


def _wrap(deg: float) -> float:
    """Normalise an angle to [0, 360)."""
    return deg % 360.0


def _clamp(value: float, low: float, high: float) -> float:
    return max(low, min(high, value))
