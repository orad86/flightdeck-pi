"""Flight-plan, guidance, VNAV and flight-director blocks of the telemetry.

Threading role: none; pure functions over frozen ``state.nav`` values.
"""

from __future__ import annotations

from typing import Any

from flightdeck_pi.app_state import (
    StateSnapshot,
)
from flightdeck_pi.flight_director import compute_fd
from flightdeck_pi.navigation import (
    CdiTuning,
    FlightPlan,
    NavGuidance,
    RouteLeg,
    RoutePoint,
    VnavMarker,
    VProfile,
    compute_nav,
    route_legs,
    vnav_markers,
)
from flightdeck_pi.web.serializers.common import FEET_PER_METRE

# Default angular CDI tuning for callers/tests that don't pass one (the real app
# builds it from config.nav). A module-level singleton keeps it out of arg defaults.
DEFAULT_CDI_TUNING = CdiTuning()


def leg_to_dict(leg: RouteLeg) -> dict[str, Any]:
    return {
        "ident": leg.ident,
        "lat": leg.lat,
        "lon": leg.lon,
        "altFt": leg.alt_ft,
        "altType": leg.alt_type,
        "kind": leg.kind,
        "dtkDeg": leg.dtk_deg,
        "disNm": leg.dis_nm,
        "vnavRate": leg.vnav_rate,
    }


def routepoint_to_dict(point: RoutePoint) -> dict[str, Any]:
    return {
        "ident": point.ident,
        "lat": point.lat,
        "lon": point.lon,
        "targetAltFt": point.target_alt_ft,
        "altType": point.alt_type,
        "kind": point.kind,
        "vnavRate": point.vnav_rate,
    }


def flightplan_to_dict(plan: FlightPlan) -> dict[str, Any]:
    return {
        "active": plan.active,
        "directTo": plan.direct_to,
        "activeLeg": plan.active_leg,
        "mode": plan.mode,
        "obsCourseDeg": plan.obs_course_deg,
        "points": [routepoint_to_dict(p) for p in plan.points],
    }


def vprofile_to_dict(vp: VProfile) -> dict[str, Any]:
    return {"descentAngleDeg": vp.descent_angle_deg, "climbRateFpm": vp.climb_rate_fpm}


def guidance_to_dict(nav: NavGuidance) -> dict[str, Any]:
    """The live-guidance subset of the nav block (present only with a fix)."""
    return {
        "activeLeg": nav.active_leg,
        "mode": nav.mode,
        "toWaypoint": nav.to_waypoint,
        "desiredTrackDeg": nav.desired_track_deg,
        "bearingDeg": nav.bearing_deg,
        "distanceNm": nav.distance_nm,
        "crossTrackNm": nav.cross_track_nm,
        "cdiScaleNm": nav.cdi_scale_nm,
        "phase": nav.phase,
        "toFrom": nav.to_from,
        "vnavTargetFt": nav.vnav_target_ft,
        "verticalDeviationFt": nav.vertical_deviation_ft,
        "vnavActive": nav.vnav_active,
        "vnavScaleFt": nav.vnav_scale_ft,
        "eteSec": nav.ete_s,
        "route": [leg_to_dict(leg) for leg in nav.route],
    }


def vnav_marker_to_dict(marker: VnavMarker) -> dict[str, Any]:
    """Serialize a display-only TOC/TOD marker for the LEGS page (table-only)."""
    return {
        "kind": marker.kind,
        "legIndex": marker.leg_index,
        "disFromPrevNm": marker.dis_from_prev_nm,
        "altFt": marker.alt_ft,
    }


def nav_payload(
    snapshot: StateSnapshot, cdi_tuning: CdiTuning = DEFAULT_CDI_TUNING
) -> dict[str, Any] | None:
    """Build the active-flight-plan guidance block, or None when no route is active.

    When the plan is active but there is no fix yet, the route is still returned
    (so the map can draw it) with the guidance fields null — never synthetic. An
    OBS plan is a single station point, so it is allowed through with len 1.
    """
    plan = snapshot.flight_plan
    is_obs = plan.mode == "obs"
    if not plan.active or (not is_obs and len(plan.points) < 2) or (is_obs and not plan.points):
        return None
    gnss = snapshot.gnss
    alt_ft = gnss.elevation_m * FEET_PER_METRE if gnss.elevation_m is not None else None
    block: dict[str, Any] = {
        "active": True,
        "directTo": plan.direct_to,
        "activeLeg": plan.active_leg,
        "mode": plan.mode,
        "obsCourseDeg": plan.obs_course_deg,
        "toWaypoint": None,
        "desiredTrackDeg": None,
        "bearingDeg": None,
        "distanceNm": None,
        "crossTrackNm": None,
        "cdiScaleNm": None,
        "phase": None,
        "toFrom": None,
        "vnavTargetFt": None,
        "verticalDeviationFt": None,
        "vnavActive": False,
        "vnavScaleFt": None,
        "eteSec": None,
        "route": [leg_to_dict(leg) for leg in route_legs(plan.points)],
        # Display-only TOC/TOD markers surfaced from the per-leg VNAV glidepath
        # (table-only; never affects guidance). TOD needs no fix; TOC needs a
        # ground speed to pace the climb, so it appears once one is available.
        "vnavMarkers": [
            vnav_marker_to_dict(m)
            for m in vnav_markers(
                plan.points, gs_kn=gnss.ground_speed_kn, profile=snapshot.vprofile
            )
        ],
    }
    nav = compute_nav(
        plan,
        gnss.latitude,
        gnss.longitude,
        alt_ft,
        gnss.ground_speed_kn,
        tuning=cdi_tuning,
        vprofile=snapshot.vprofile,
    )
    if nav is not None:
        block.update(guidance_to_dict(nav))
    return block


def fd_payload(
    snapshot: StateSnapshot,
    imu_block: dict[str, Any] | None,
    nav_block: dict[str, Any] | None,
) -> dict[str, Any]:
    """Build the flight-director command-bar block from the imu + nav blocks (ADR-0028).

    Reuses the already-serialised imu (fused attitude) and nav (guidance) blocks so
    there is no second compute_nav pass. ``valid`` is false whenever the FD is off or
    attitude is unavailable; the PFD then hides the V-bar but still annunciates the
    armed modes. Display/advisory only — never controls the aircraft.
    """
    gnss = snapshot.gnss
    alt_ft = gnss.elevation_m * FEET_PER_METRE if gnss.elevation_m is not None else None
    nav_active = nav_block if nav_block and nav_block.get("active") else None
    cmd = compute_fd(
        on=snapshot.fd_on,
        lateral=snapshot.fd_lateral,
        vertical=snapshot.fd_vertical,
        selected_hdg_deg=snapshot.selected_hdg_deg,
        selected_alt_ft=snapshot.selected_alt_ft,
        selected_vs_fpm=snapshot.selected_vs_fpm,
        alt_hold_ft=snapshot.alt_hold_ft,
        desired_track_deg=nav_active.get("desiredTrackDeg") if nav_active else None,
        cross_track_nm=nav_active.get("crossTrackNm") if nav_active else None,
        vnav_active=bool(nav_active and nav_active.get("vnavActive")),
        vertical_deviation_ft=nav_active.get("verticalDeviationFt") if nav_active else None,
        roll_deg=imu_block.get("rollDeg") if imu_block else None,
        pitch_deg=imu_block.get("pitchDeg") if imu_block else None,
        heading_deg=imu_block.get("headingDeg") if imu_block else None,
        gps_track_deg=imu_block.get("gpsTrackDeg") if imu_block else None,
        altitude_ft=alt_ft,
        ground_speed_kn=gnss.ground_speed_kn,
    )
    return {
        "on": cmd.on,
        "lateral": cmd.lateral,
        "vertical": cmd.vertical,
        "verticalArmed": cmd.vertical_armed,
        "rollCmdDeg": cmd.roll_cmd_deg,
        "pitchCmdDeg": cmd.pitch_cmd_deg,
        "valid": cmd.valid,
    }
