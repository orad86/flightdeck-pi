"""The active flight plan: the single command path for humans AND AI agents.

Every mutation goes through ``AppState`` (off the recording path, ADR-0004) and
is persisted so the active route survives a reboot. Covers the route itself
(PUT/DELETE), Direct-To, VOR-style OBS + resume, loading a bundled route, and the
VNAV standards the vertical path is built from (ADR-0017). Idents resolve via the
navdb; guidance math is pure (``navigation``).
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException

from flightdeck_pi.navigation import FlightPlan, VProfile, activate_route
from flightdeck_pi.routes import RouteError, parse_route_document
from flightdeck_pi.web.approach import build_approach_plan, find_approach_doc
from flightdeck_pi.web.context import AppContext
from flightdeck_pi.web.flightplan_store import resolve_point, resolve_points, write_flightplan
from flightdeck_pi.web.models import (
    ApproachIn,
    CourseBugIn,
    DirectToIn,
    FdIn,
    FlightPlanIn,
    HeadingBugIn,
    LateralModeIn,
    LoadRouteIn,
    ObsIn,
    RoutePointIn,
    SelectedAltIn,
    SelectedVsIn,
    VerticalModeIn,
    VnavIn,
    VProfileIn,
)
from flightdeck_pi.web.paths import flightplan_file
from flightdeck_pi.web.serializers import (
    FEET_PER_METRE,
    flightplan_to_dict,
    present_position,
    vprofile_to_dict,
)


def build_flightplan_router(ctx: AppContext) -> APIRouter:
    router = APIRouter()
    config, state, navdb = ctx.config, ctx.state, ctx.navdb
    plan_file = flightplan_file(config)

    @router.get("/api/flightplan")
    def get_flightplan() -> dict[str, Any]:
        return flightplan_to_dict(state.snapshot().flight_plan)

    @router.put("/api/flightplan")
    def put_flightplan(doc: FlightPlanIn) -> dict[str, Any]:
        """Replace the active route (idents resolved via navdb) and activate it."""
        if doc.approach and not config.nav.approach_enabled:
            raise HTTPException(status_code=403, detail="approach mode disabled in config")
        points = resolve_points(navdb, doc.points)
        max_leg = max(1, len(points) - 1)
        if not 1 <= doc.activeLeg <= max_leg:
            raise HTTPException(
                status_code=422,
                detail=f"activeLeg {doc.activeLeg} out of range 1..{max_leg}",
            )
        plan = FlightPlan(
            points=points,
            active_leg=doc.activeLeg,
            direct_to=False,
            active=doc.active,
            mode="approach" if doc.approach else "normal",
        )
        state.nav.set_flight_plan(plan)
        write_flightplan(plan_file, plan)
        return flightplan_to_dict(plan)

    @router.post("/api/flightplan/direct-to")
    def post_direct_to(doc: DirectToIn) -> dict[str, Any]:
        """Engage Direct-To a waypoint from the present GPS position."""
        target = resolve_point(
            navdb,
            RoutePointIn(ident=doc.ident, lat=doc.lat, lon=doc.lon, targetAltFt=doc.targetAltFt),
        )
        gnss = state.snapshot().gnss
        if gnss.latitude is None or gnss.longitude is None:
            raise HTTPException(status_code=409, detail="no GPS fix; cannot fly Direct-To")
        alt_ft = gnss.elevation_m * FEET_PER_METRE if gnss.elevation_m is not None else None
        state.nav.direct_to(target, lat=gnss.latitude, lon=gnss.longitude, alt_ft=alt_ft)
        plan = state.snapshot().flight_plan
        write_flightplan(plan_file, plan)
        return flightplan_to_dict(plan)

    @router.post("/api/flightplan/obs")
    def post_obs(doc: ObsIn) -> dict[str, Any]:
        """Engage (or re-dial) VOR-style OBS guidance to a station on a radial.

        With ``ident`` (or lat/lon) the station is (re)selected; without it, the
        current OBS station is kept and only ``course`` changes — the path the
        EHSI course-bug steppers take. Returns 409 if no station can be resolved.
        """
        if not config.nav.obs_enabled:
            raise HTTPException(status_code=403, detail="OBS mode disabled in config")
        if doc.ident is not None or (doc.lat is not None and doc.lon is not None):
            station = resolve_point(
                navdb, RoutePointIn(ident=doc.ident or "OBS", lat=doc.lat, lon=doc.lon)
            )
        else:
            # No station given: re-dial the current OBS station, or — the PFD NAV
            # toggle path — engage OBS to the active "TO" waypoint of the flown route.
            current = state.snapshot().flight_plan
            if current.mode == "obs" and current.points:
                station = current.points[0]
            elif current.active and current.active_leg < len(current.points):
                station = current.points[current.active_leg]
            else:
                raise HTTPException(
                    status_code=409, detail="no OBS station to re-dial; provide an ident"
                )
        state.nav.set_obs(station, doc.course)
        plan = state.snapshot().flight_plan
        write_flightplan(plan_file, plan)
        return flightplan_to_dict(plan)

    @router.post("/api/flightplan/resume")
    def post_resume() -> dict[str, Any]:
        """Leave OBS (NAV) and resume the route (FMS) it was engaged from.

        The mirror of :func:`post_obs` for the PFD's NAV→FMS toggle. Returns 409
        when there is no stashed route to resume (OBS was engaged without one).
        """
        plan = state.nav.resume_route()
        if plan is None:
            raise HTTPException(status_code=409, detail="no route to resume")
        write_flightplan(plan_file, plan)
        return flightplan_to_dict(plan)

    @router.delete("/api/flightplan")
    def delete_flightplan() -> dict[str, Any]:
        """Clear all navigation (also reverts mode to normal)."""
        state.nav.clear_flight_plan()
        write_flightplan(plan_file, None)
        return {"cleared": True}

    @router.post("/api/flightplan/load-route")
    def load_route(doc: LoadRouteIn) -> dict[str, Any]:
        """Load a bundled route by id and activate it (approach → ILS, route → normal)."""
        raw = ctx.routedb.get(doc.id)
        if raw is None:
            raise HTTPException(status_code=404, detail=f"route not found: {doc.id!r}")
        if raw.get("type") == "approach" and not config.nav.approach_enabled:
            raise HTTPException(status_code=403, detail="approach mode disabled in config")
        try:
            parsed = parse_route_document(raw, navdb)
        except RouteError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        # Activate flying Direct-To the first waypoint from the present position (ADR-0010).
        here = present_position(state.snapshot().gnss)
        plan = activate_route(parsed.points, approach=parsed.is_approach, here=here)
        state.nav.set_flight_plan(plan)
        write_flightplan(plan_file, plan)
        return flightplan_to_dict(plan)

    @router.post("/api/flightplan/approach")
    def select_approach(doc: ApproachIn) -> dict[str, Any]:
        """Splice a bundled approach onto the active route in place of the destination.

        Shared by the human UI and any API client. The approach is
        chosen by id, or by airport (+ optional runway); its fixes replace the destination
        airport and the whole plan activates in approach mode (glideslope on the finals).
        """
        if not config.nav.approach_enabled:
            raise HTTPException(status_code=403, detail="approach mode disabled in config")
        raw = find_approach_doc(
            ctx.routedb, airport=doc.airport, route_id=doc.id, runway=doc.runway
        )
        if raw is None:
            where = doc.id or f"{doc.airport}{'/' + doc.runway if doc.runway else ''}"
            raise HTTPException(status_code=404, detail=f"no approach found for {where!r}")
        try:
            parsed = parse_route_document(raw, navdb)
        except RouteError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        plan = build_approach_plan(state.snapshot().flight_plan, parsed.points, airport=doc.airport)
        state.nav.set_flight_plan(plan)
        write_flightplan(plan_file, plan)
        return flightplan_to_dict(plan)

    @router.get("/api/nav/vprofile")
    def get_vprofile() -> dict[str, Any]:
        """The current standard descent angle + climb rate (ADR-0017)."""
        return vprofile_to_dict(state.snapshot().vprofile)

    @router.post("/api/nav/vprofile")
    def post_vprofile(doc: VProfileIn) -> dict[str, Any]:
        """Set the standard descent angle (2.5-4 deg) + climb rate (200-3000 fpm)."""
        state.nav.set_vprofile(
            VProfile(descent_angle_deg=doc.descentAngleDeg, climb_rate_fpm=doc.climbRateFpm)
        )
        return vprofile_to_dict(state.snapshot().vprofile)

    def _selects() -> dict[str, Any]:
        snap = state.snapshot()
        return {
            "altFt": snap.selected_alt_ft,
            "hdgDeg": snap.selected_hdg_deg,
            "crsDeg": snap.selected_crs_deg,
            "vnavOn": snap.vnav_enabled,
            "fdOn": snap.fd_on,
            "lateralMode": snap.fd_lateral,
            "verticalMode": snap.fd_vertical,
            "vsFpm": snap.selected_vs_fpm,
        }

    @router.get("/api/nav/selects")
    def get_selects() -> dict[str, Any]:
        """The mode-control selects (ALT SEL / heading / course bugs), server-authoritative."""
        return _selects()

    @router.get("/api/nav/selected-altitude")
    def get_selected_altitude() -> dict[str, Any]:
        """The pilot's altitude preselect (ALT SEL) the UI alerts against."""
        return {"altFt": state.snapshot().selected_alt_ft}

    @router.post("/api/nav/selected-altitude")
    def post_selected_altitude(doc: SelectedAltIn) -> dict[str, Any]:
        """Set the altitude preselect (ALT SEL); null clears it. Display/advisory only."""
        state.nav.set_selected_altitude(doc.altFt)
        return _selects()

    @router.post("/api/nav/heading-bug")
    def post_heading_bug(doc: HeadingBugIn) -> dict[str, Any]:
        """Set the heading bug (0-360); null clears it. Display/advisory only."""
        state.nav.set_selected_heading(doc.hdgDeg)
        return _selects()

    @router.post("/api/nav/course-bug")
    def post_course_bug(doc: CourseBugIn) -> dict[str, Any]:
        """Set the course bug (0-360); null clears it. Display/advisory only."""
        state.nav.set_selected_course(doc.crsDeg)
        return _selects()

    @router.post("/api/nav/vnav")
    def post_vnav(doc: VnavIn) -> dict[str, Any]:
        """Arm/disarm VNAV (the glideslope/VNAV mode). Display + alerting gate only."""
        state.nav.set_vnav_enabled(doc.enabled)
        return _selects()

    @router.post("/api/nav/fd")
    def post_fd(doc: FdIn) -> dict[str, Any]:
        """Arm/disarm the flight-director master (ADR-0028). Display/advisory only."""
        state.nav.set_fd_on(doc.on)
        return _selects()

    @router.post("/api/nav/lateral-mode")
    def post_lateral_mode(doc: LateralModeIn) -> dict[str, Any]:
        """Set the FD lateral mode (hdg/nav/fms); null ⇒ wings level. Advisory only.

        The needle *source* (OBS vs plan) is switched separately via
        ``/api/flightplan/obs`` and ``/api/flightplan/resume`` — the caller (PFD or
        API client) posts those alongside this so NAV/FMS engage the matching guidance.
        """
        state.nav.set_fd_lateral(doc.mode)
        return _selects()

    @router.post("/api/nav/vertical-mode")
    def post_vertical_mode(doc: VerticalModeIn) -> dict[str, Any]:
        """Set the FD vertical mode (alt/vs/vnav). VNAV also arms VNAV guidance/alerting."""
        state.nav.set_fd_vertical(doc.mode)
        return _selects()

    @router.post("/api/nav/selected-vs")
    def post_selected_vs(doc: SelectedVsIn) -> dict[str, Any]:
        """Set the selected vertical speed (the VS knob), the FD's VS-mode reference."""
        state.nav.set_selected_vs(doc.vsFpm)
        return _selects()

    return router
