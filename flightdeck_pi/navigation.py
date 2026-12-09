"""Pure flight-plan navigation math (great-circle, CDI, VNAV, sequencing).

Threading role: none — every function here is **pure** (no I/O, no globals, no
clocks), so it is trivially safe to call from the web layer on each ``/ws`` tick
and just as easy to unit-test on any platform without hardware.

State ownership: none. The active :class:`FlightPlan` lives in ``AppState``; this
module only computes new immutable values from inputs handed to it.

Where things live:
  * the immutable route model (:class:`RoutePoint`, :class:`FlightPlan`, …) is in
    :mod:`flightdeck_pi.nav_model`;
  * the great-circle helpers (bearing, distance, cross-/along-track) are in
    :mod:`flightdeck_pi.geodesy`.
  Both are re-exported here, so ``from flightdeck_pi.navigation import
  FlightPlan`` keeps working.

What this module provides:
  * :func:`compute_nav` — the full FMS-style guidance bundle the PFD needles and
    the LEGS page render from (desired track, cross-track, CDI scale, VNAV
    deviation, TO/FROM, ETE, per-leg DTK/DIS). Supports a ``"normal"`` multi-leg
    plan, a VOR-style ``"obs"`` radial (:func:`make_obs`), and an ``"approach"``
    procedure (:func:`make_route`, ILS localizer + glideslope); ``CdiTuning`` adds
    the old-FMS **angular** CDI/glideslope scaling (needle tightens with range).
  * :func:`sequence` — auto-advance the active leg when a waypoint is passed.

Honesty rule (ADR-0009 → ADR-0010): guidance is returned only when there is a
real plan and a real fix; missing data yields ``None`` fields, never synthetic
deviation.
"""

from __future__ import annotations

import math
from dataclasses import replace

from flightdeck_pi.geodesy import along_track_nm as along_track_nm
from flightdeck_pi.geodesy import cross_track_nm as cross_track_nm
from flightdeck_pi.geodesy import distance_nm as distance_nm
from flightdeck_pi.geodesy import initial_bearing as initial_bearing
from flightdeck_pi.geodesy import project as project
from flightdeck_pi.nav_model import AltType as AltType
from flightdeck_pi.nav_model import CdiTuning as CdiTuning
from flightdeck_pi.nav_model import FlightPlan as FlightPlan
from flightdeck_pi.nav_model import NavGuidance as NavGuidance
from flightdeck_pi.nav_model import NavMode as NavMode
from flightdeck_pi.nav_model import Phase as Phase
from flightdeck_pi.nav_model import RouteLeg as RouteLeg
from flightdeck_pi.nav_model import RoutePoint as RoutePoint
from flightdeck_pi.nav_model import ToFrom as ToFrom
from flightdeck_pi.nav_model import VnavMarker as VnavMarker
from flightdeck_pi.nav_model import VnavMarkerKind as VnavMarkerKind
from flightdeck_pi.nav_model import VProfile as VProfile

# CDI full-scale deflection by flight phase (FAA AIP ENR 1.17 / RNP):
#   enroute ±2.0 nm → terminal ±1.0 nm (within 30 nm of destination) →
#   approach ±0.3 nm (within 2 nm of the destination/final leg).
_CDI_ENROUTE_NM = 2.0
_CDI_TERMINAL_NM = 1.0
_CDI_APPROACH_NM = 0.3
_TERMINAL_RANGE_NM = 30.0
_APPROACH_RANGE_NM = 2.0

# One nautical mile in feet — converts an angular deflection at a range into a
# linear full-scale value (the glideslope vertical scale; approach mode).
_FEET_PER_NM = 6076.12

# Floor on the angular glideslope full-scale so the needle does not collapse to
# zero right at the threshold (where range → 0), keeping it readable on short final.
_GS_MIN_SCALE_FT = 50.0


# A shared immutable default so the pure path and tests need not build one.
_DEFAULT_CDI_TUNING = CdiTuning()


_DEFAULT_VPROFILE = VProfile()


def angular_scale_nm(dist_nm: float, fullscale_deg: float, tuning: CdiTuning) -> float:
    """Linear CDI full-scale (nm) for an angular deflection at ``dist_nm`` range.

    ``dist_nm * tan(fullscale_deg)`` clamped to ``[tuning.min_nm, tuning.max_nm]``
    — so the needle stays usable directly over the station and bounded far away.
    """
    raw = max(0.0, dist_nm) * math.tan(math.radians(fullscale_deg))
    return max(tuning.min_nm, min(tuning.max_nm, raw))


# --------------------------------------------------------------------------- #
# Great-circle primitives (true degrees, nautical miles).                     #
# --------------------------------------------------------------------------- #


# --------------------------------------------------------------------------- #
# VNAV + CDI scaling.                                                          #
# --------------------------------------------------------------------------- #


def vnav_target_alt_ft(
    frm: RoutePoint,
    to: RoutePoint,
    along_nm: float,
    leg_nm: float,
    *,
    gs_kn: float | None = None,
    profile: VProfile = _DEFAULT_VPROFILE,
) -> float | None:
    """Target altitude at the present along-track position on the VNAV path.

    Returns ``None`` when either endpoint lacks a constraint — VNAV then blanks
    rather than inventing a path. Otherwise the path follows the operator's
    standards (``profile``), or ``to.vnav_rate`` when that leg carries a per-leg
    override (angle for a descent, fpm for a climb):

    * **Descent** (``to`` lower than ``frm``): a geometric ``descent_angle_deg``
      glidepath anchored at the constraint — level at ``frm`` until the computed
      top-of-descent, then down at the angle to meet ``to`` exactly.
    * **Climb** (``to`` higher): a constant ``climb_rate_fpm``, converted to an
      along-track gradient via ``gs_kn`` (falls back to a straight line when the
      ground speed is unknown, so the needle is never synthetic-but-wrong).
    * **Level / unknown**: a straight line between the two constraints.
    """
    if frm.target_alt_ft is None or to.target_alt_ft is None or leg_nm <= 0:
        return None
    a0, a1 = frm.target_alt_ft, to.target_alt_ft
    along = max(0.0, min(leg_nm, along_nm))
    if a1 < a0:  # descent — geometric path back from the constraint
        # A per-leg override (to.vnav_rate as an angle) wins over the global standard.
        angle = to.vnav_rate if to.vnav_rate is not None else profile.descent_angle_deg
        to_go_nm = leg_nm - along
        climbed = a1 + to_go_nm * _FEET_PER_NM * math.tan(math.radians(angle))
        return min(a0, climbed)  # level until top-of-descent, then descend
    if a1 > a0 and gs_kn and gs_kn > 0:  # climb — constant vertical rate
        # A per-leg override (to.vnav_rate as fpm) wins over the global standard.
        rate = to.vnav_rate if to.vnav_rate is not None else profile.climb_rate_fpm
        minutes = (along / gs_kn) * 60.0
        return min(a1, a0 + minutes * rate)
    # Level, or a climb with no ground speed to pace it — straight interpolation.
    return a0 + (a1 - a0) * (along / leg_nm)


def vnav_markers(
    points: tuple[RoutePoint, ...],
    *,
    gs_kn: float | None = None,
    profile: VProfile = _DEFAULT_VPROFILE,
) -> tuple[VnavMarker, ...]:
    """Top-of-climb / top-of-descent markers implied by the per-leg VNAV path.

    For each leg whose endpoints both carry a constraint we locate the profile's
    transition point using the *identical* geometry as :func:`vnav_target_alt_ft`,
    so the marker matches the flown glidepath exactly (it never alters guidance):

    * **Descent** (``to`` lower): the top-of-descent is where the level segment at
      ``a0`` meets the ``descent_angle_deg`` glidepath — ``(a0 - a1) / (ft_per_nm *
      tan(angle))`` before the constraint, i.e. ``leg_nm`` minus that. The aircraft
      is still at ``a0`` there, so the marker altitude is ``a0``.
    * **Climb** (``to`` higher): the top-of-climb is where a constant
      ``climb_rate_fpm`` reaches ``a1`` — ``((a1 - a0) / climb_rate_fpm) * (gs / 60)``
      nm from the leg start. Needs a ground speed to pace the climb; skipped without
      one (never invents a marker). The aircraft levels at ``a1`` there.

    Only transitions that fall *strictly inside* a leg are emitted — a descent whose
    top-of-descent lies before the leg (the whole leg descends) or a climb that has
    not levelled by the leg end yields no distinct marker on that leg. Level and
    unconstrained legs yield nothing.
    """
    out: list[VnavMarker] = []
    for i in range(1, len(points)):
        frm, to = points[i - 1], points[i]
        if frm.target_alt_ft is None or to.target_alt_ft is None:
            continue
        a0, a1 = frm.target_alt_ft, to.target_alt_ft
        leg_nm = distance_nm(frm.lat, frm.lon, to.lat, to.lon)
        if leg_nm <= 0:
            continue
        if a1 < a0:  # descent — top-of-descent where the level segment meets the path
            angle = to.vnav_rate if to.vnav_rate is not None else profile.descent_angle_deg
            to_go_nm = (a0 - a1) / (_FEET_PER_NM * math.tan(math.radians(angle)))
            along = leg_nm - to_go_nm
            if 0.0 < along < leg_nm:
                out.append(VnavMarker(kind="tod", leg_index=i, dis_from_prev_nm=along, alt_ft=a0))
        elif a1 > a0 and gs_kn and gs_kn > 0:  # climb — top-of-climb where it levels off
            rate = to.vnav_rate if to.vnav_rate is not None else profile.climb_rate_fpm
            along = ((a1 - a0) / rate) * (gs_kn / 60.0)
            if 0.0 < along < leg_nm:
                out.append(VnavMarker(kind="toc", leg_index=i, dis_from_prev_nm=along, alt_ft=a1))
    return tuple(out)


def _vertical_deviation_ft(
    alt_ft: float | None, target_ft: float | None, alt_type: AltType
) -> float | None:
    """Vertical deviation from the VNAV path, honouring the constraint qualifier.

    For an ``at`` constraint the deviation is simply ``alt - target``. An
    ``above`` constraint is a floor (at-or-above is acceptable), so a positive
    deviation reads zero and only being *below* the path is flagged; a ``below``
    constraint is the mirror (a ceiling). Returns ``None`` when there is no path
    or no altitude — never a synthetic value.
    """
    if target_ft is None or alt_ft is None:
        return None
    raw = alt_ft - target_ft
    if alt_type == "above":
        return min(0.0, raw)  # above the floor is fine → needle centred
    if alt_type == "below":
        return max(0.0, raw)  # below the ceiling is fine → needle centred
    return raw


def cdi_scale_for_distance(dist_to_dest_nm: float) -> tuple[float, Phase]:
    """Phase-based CDI full-scale + label from distance to the destination."""
    if dist_to_dest_nm <= _APPROACH_RANGE_NM:
        return _CDI_APPROACH_NM, "APPR"
    if dist_to_dest_nm <= _TERMINAL_RANGE_NM:
        return _CDI_TERMINAL_NM, "TERM"
    return _CDI_ENROUTE_NM, "ENR"


# --------------------------------------------------------------------------- #
# Guidance + sequencing.                                                       #
# --------------------------------------------------------------------------- #


def route_legs(points: tuple[RoutePoint, ...]) -> tuple[RouteLeg, ...]:
    """Build the per-leg DTK/DIS table the LEGS page and map render from.

    Public so the web layer can hand the route to the UI even with no fix yet
    (the plan is drawn on the map the moment it is activated, before guidance).
    """
    legs: list[RouteLeg] = []
    for i, p in enumerate(points):
        if i == 0:
            dtk: float | None = None
            dis: float | None = None
        else:
            prev = points[i - 1]
            dtk = initial_bearing(prev.lat, prev.lon, p.lat, p.lon)
            dis = distance_nm(prev.lat, prev.lon, p.lat, p.lon)
        legs.append(
            RouteLeg(
                ident=p.ident,
                lat=p.lat,
                lon=p.lon,
                alt_ft=p.target_alt_ft,
                alt_type=p.alt_type,
                kind=p.kind,
                dtk_deg=dtk,
                dis_nm=dis,
                vnav_rate=p.vnav_rate,
            )
        )
    return tuple(legs)


def _ete_s(dist_nm: float, ground_speed_kn: float | None) -> float | None:
    """Estimated time enroute (s) for a distance at the current ground speed.

    ``None`` below ~1 kn, where time-to-go is meaningless (and would blow up).
    """
    if ground_speed_kn is not None and ground_speed_kn > 1.0:
        return dist_nm / ground_speed_kn * 3600.0
    return None


def compute_nav(
    plan: FlightPlan,
    lat: float | None,
    lon: float | None,
    alt_ft: float | None,
    ground_speed_kn: float | None,
    *,
    tuning: CdiTuning = _DEFAULT_CDI_TUNING,
    vprofile: VProfile = _DEFAULT_VPROFILE,
) -> NavGuidance | None:
    """Full FMS guidance for the active leg, or ``None`` when nothing to show.

    Returns ``None`` if the plan is inactive or there is no position fix. A normal
    or approach plan also needs at least two points and an in-range active leg; an
    OBS plan needs only its single station point. All distances are nautical
    miles, bearings true degrees, altitudes feet. ``tuning`` carries the angular
    CDI full-scale model (OBS uses the VOR scale).
    """
    if not plan.active or lat is None or lon is None:
        return None
    if plan.mode == "obs":
        return _compute_obs(plan, lat, lon, ground_speed_kn, tuning)
    if len(plan.points) < 2:
        return None
    if not 1 <= plan.active_leg <= len(plan.points) - 1:
        return None

    frm = plan.points[plan.active_leg - 1]
    to = plan.points[plan.active_leg]

    leg_nm = distance_nm(frm.lat, frm.lon, to.lat, to.lon)
    dtk = initial_bearing(frm.lat, frm.lon, to.lat, to.lon)
    brg_to = initial_bearing(lat, lon, to.lat, to.lon)
    dist_to = distance_nm(lat, lon, to.lat, to.lon)
    xtk = cross_track_nm(frm.lat, frm.lon, to.lat, to.lon, lat, lon)
    along = along_track_nm(frm.lat, frm.lon, to.lat, to.lon, lat, lon)
    to_from: ToFrom = "TO" if along <= leg_nm else "FROM"

    # Distance to the final waypoint drives both the normal phase auto-scaling and
    # the approach localizer/glideslope angular scaling.
    dest = plan.points[-1]
    dist_to_dest = distance_nm(lat, lon, dest.lat, dest.lon)

    target = vnav_target_alt_ft(frm, to, along, leg_nm, gs_kn=ground_speed_kn, profile=vprofile)
    vdev = _vertical_deviation_ft(alt_ft, target, to.alt_type)

    if plan.mode == "approach":
        # ILS feel: angular localizer CDI + an angular glideslope vertical scale,
        # both referenced to the runway threshold (the final point), so the needles
        # tighten on final. Phase is forced APPR.
        cdi_scale = angular_scale_nm(dist_to_dest, tuning.ils_loc_deg, tuning)
        phase: Phase = "APPR"
        gs_full = dist_to_dest * _FEET_PER_NM * math.tan(math.radians(tuning.ils_gs_deg))
        vnav_scale_ft: float | None = max(_GS_MIN_SCALE_FT, gs_full)
    else:
        cdi_scale, phase = cdi_scale_for_distance(dist_to_dest)
        vnav_scale_ft = None

    return NavGuidance(
        to_waypoint=to.ident,
        desired_track_deg=dtk,
        bearing_deg=brg_to,
        distance_nm=dist_to,
        cross_track_nm=xtk,
        cdi_scale_nm=cdi_scale,
        phase=phase,
        to_from=to_from,
        vnav_target_ft=target,
        vertical_deviation_ft=vdev,
        vnav_active=target is not None,
        ete_s=_ete_s(dist_to, ground_speed_kn),
        active_leg=plan.active_leg,
        route=route_legs(plan.points),
        mode=plan.mode,
        vnav_scale_ft=vnav_scale_ft,
    )


def _compute_obs(
    plan: FlightPlan,
    lat: float,
    lon: float,
    ground_speed_kn: float | None,
    tuning: CdiTuning,
) -> NavGuidance | None:
    """VOR-style OBS guidance: deviation from the selected radial through a station.

    The course line passes through the single station point on ``obs_course_deg``.
    Cross-track is the perpendicular distance to that line; TO/FROM follows the
    standard VOR rule (the station is "ahead" when the bearing to it is within 90°
    of the dialed course). CDI uses the angular VOR scale, so the needle tightens
    as the station nears. No VNAV, no leg sequencing.
    """
    if not plan.points or plan.obs_course_deg is None:
        return None
    station = plan.points[0]
    course = plan.obs_course_deg % 360.0
    # A point one degree of arc (~60 nm) ahead of the station along the course
    # defines the great circle of the radial; cross-track measures off that line.
    ahead = project(station.lat, station.lon, course, 60.0)
    xtk = cross_track_nm(station.lat, station.lon, ahead[0], ahead[1], lat, lon)
    brg_to = initial_bearing(lat, lon, station.lat, station.lon)
    dist_to = distance_nm(lat, lon, station.lat, station.lon)
    # TO when the station lies ahead in the dialed-course sense (within ±90°).
    delta = abs((brg_to - course + 180.0) % 360.0 - 180.0)
    to_from: ToFrom = "TO" if delta <= 90.0 else "FROM"
    return NavGuidance(
        to_waypoint=station.ident,
        desired_track_deg=course,
        bearing_deg=brg_to,
        distance_nm=dist_to,
        cross_track_nm=xtk,
        cdi_scale_nm=angular_scale_nm(dist_to, tuning.vor_deg, tuning),
        phase="OBS",
        to_from=to_from,
        vnav_target_ft=None,
        vertical_deviation_ft=None,
        vnav_active=False,
        ete_s=_ete_s(dist_to, ground_speed_kn),
        active_leg=1,
        route=route_legs((station,)),
        mode="obs",
        vnav_scale_ft=None,
    )


def sequence(plan: FlightPlan, lat: float | None, lon: float | None) -> FlightPlan:
    """Advance the active leg by one when the active waypoint has been passed.

    Returns the **same object** when nothing changes (identity signals "no
    advance", mirroring ``imu_model.apply_pchra``) so the caller can skip a lock
    write. Passage test: along-track distance reaches the leg length and there is
    a further leg to fly.
    """
    if not plan.active or len(plan.points) < 2 or lat is None or lon is None:
        return plan
    if plan.active_leg >= len(plan.points) - 1:
        return plan  # already on the final leg; nothing to sequence to
    frm = plan.points[plan.active_leg - 1]
    to = plan.points[plan.active_leg]
    leg_nm = distance_nm(frm.lat, frm.lon, to.lat, to.lon)
    along = along_track_nm(frm.lat, frm.lon, to.lat, to.lon, lat, lon)
    if along >= leg_nm:
        return replace(plan, active_leg=plan.active_leg + 1)
    return plan


def make_direct_to(target: RoutePoint, lat: float, lon: float, alt_ft: float | None) -> FlightPlan:
    """Build a single-leg Direct-To plan anchored at the present position.

    The present position is captured **once** here (not re-derived each tick), so
    cross-track is measured from a fixed course line rather than collapsing to
    zero as the aircraft moves.
    """
    here = RoutePoint(ident="PPOS", lat=lat, lon=lon, target_alt_ft=alt_ft)
    return FlightPlan(points=(here, target), active_leg=1, direct_to=True, active=True)


def find_route_point(plan: FlightPlan, ident: str) -> RoutePoint | None:
    """Find a point in the active plan by ident (case-insensitive), or None.

    Lets a Direct-To target a fix that already exists in the plan — an approach/procedure
    fix (``FAF``, ``IAF``, ``RW28``, …) whose synthetic ident is not in the static navdb
    but which carries real coordinates here. First match wins.
    """
    key = ident.strip().upper()
    return next((p for p in plan.points if p.ident.strip().upper() == key), None)


def make_route(points: tuple[RoutePoint, ...], *, approach: bool) -> FlightPlan:
    """Build an active multi-leg plan from a route document's points.

    ``approach=True`` selects approach mode (ILS localizer + glideslope scaling,
    phase forced APPR); otherwise a normal RNAV route. Used by the route-file
    loader and the saved-plan library activate path (ADR-0013).
    """
    return FlightPlan(
        points=tuple(points),
        active_leg=1,
        direct_to=False,
        active=True,
        mode="approach" if approach else "normal",
    )


def activate_route(
    points: tuple[RoutePoint, ...],
    *,
    approach: bool,
    here: tuple[float, float, float | None] | None,
) -> FlightPlan:
    """Activate a route flying Direct-To its first waypoint from the present position.

    A freshly activated route should guide the aircraft *to* its first waypoint, not
    assume it is already on the leg between the first two. We prepend a present-position
    ``PPOS`` anchor (the same convention as :func:`make_direct_to`) so the active leg runs
    PPOS → the first waypoint, then sequences down the route normally. ``here`` is the
    present ``(lat, lon, alt_ft)``, or ``None`` when there is no fix yet — then it falls
    back to a plain :func:`make_route` (no anchor, first leg between waypoints 1 and 2).
    """
    if here is None:
        return make_route(points, approach=approach)
    lat, lon, alt_ft = here
    anchor = RoutePoint(ident="PPOS", lat=lat, lon=lon, target_alt_ft=alt_ft)
    return FlightPlan(
        points=(anchor, *points),
        active_leg=1,
        direct_to=True,
        active=True,
        mode="approach" if approach else "normal",
    )


def make_obs(station: RoutePoint, course_deg: float) -> FlightPlan:
    """Build a VOR-style OBS plan: fly ``course_deg`` to/from a single station.

    Unlike Direct-To, the present position is *not* captured — the course line is
    the dialed radial through the station, so re-dialing the course (the EHSI
    course bug) just rebuilds the plan with a new ``obs_course_deg``.
    """
    return FlightPlan(
        points=(station,),
        active_leg=1,
        direct_to=False,
        active=True,
        mode="obs",
        obs_course_deg=course_deg % 360.0,
    )
