"""Aviation-database search + the saved / bundled route library.

The read-only navdb identifier search (shared by humans and AI agents), the
bundled route/approach database (ADR-0013), and the named saved-plan library
(one JSON per plan, in the route-document schema — so save / bundled DB /
import / export all share one shape). Activating a saved/bundled plan writes the
active flight plan through ``AppState`` (off the recording path, ADR-0004).
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException

from flightdeck_pi.navigation import activate_route
from flightdeck_pi.routes import RouteError, build_document, parse_route_document
from flightdeck_pi.web.context import AppContext
from flightdeck_pi.web.flightplan_store import (
    iter_saved_plans,
    points_from_doc,
    read_saved_plan,
    resolve_points,
    write_flightplan,
    write_saved_plan,
)
from flightdeck_pi.web.models import RoutePointIn, SavedPlanIn
from flightdeck_pi.web.paths import flightplan_file, flightplans_dir, require_safe_name
from flightdeck_pi.web.serializers import flightplan_to_dict, present_position


def build_plan_library_router(ctx: AppContext) -> APIRouter:
    router = APIRouter()
    config, state, navdb, routedb = ctx.config, ctx.state, ctx.navdb, ctx.routedb
    plans_dir = flightplans_dir(config)
    plan_file = flightplan_file(config)

    # ---- Aviation database search (humans + AI agents). ----
    @router.get("/api/navdb")
    def search_navdb(q: str, kind: str | None = None, limit: int = 20) -> dict[str, Any]:
        """Identifier search over airports/navaids/waypoints for route building."""
        if len(q) > 100:  # bound the free-text query (cheap DoS guard over an open AP)
            raise HTTPException(status_code=422, detail="query too long")
        results = navdb.search(q, kind=kind, limit=max(1, min(limit, 100)))
        return {"results": [p.as_dict() for p in results]}

    # ---- Bundled route/approach database (read-only; ADR-0013). ----
    @router.get("/api/routes")
    def list_routes() -> dict[str, Any]:
        """List the bundled routes/approaches for the LOAD / APPROACH pickers."""
        return {"routes": [s.as_dict() for s in routedb.list()]}

    @router.get("/api/routes/{route_id}")
    def get_route(route_id: str) -> dict[str, Any]:
        doc = routedb.get(route_id)
        if doc is None:
            raise HTTPException(status_code=404, detail="route not found")
        return doc

    # ---- Saved flight-plan library (named, server-side; route-document schema). ----
    @router.get("/api/flightplans")
    def list_flightplans() -> dict[str, Any]:
        return {"plans": iter_saved_plans(plans_dir)}

    @router.get("/api/flightplans/{name}")
    def get_saved_plan(name: str) -> dict[str, Any]:
        doc = read_saved_plan(plans_dir, require_safe_name(name))
        if doc is None:
            raise HTTPException(status_code=404, detail="flight plan not found")
        return doc

    @router.put("/api/flightplans/{name}")
    def put_saved_plan(name: str, doc: SavedPlanIn) -> dict[str, Any]:
        """Save (or overwrite) a named plan; idents are resolved before storing."""
        require_safe_name(name)
        points = resolve_points(navdb, doc.points)
        return write_saved_plan(plans_dir, name, points)

    @router.delete("/api/flightplans/{name}")
    def delete_saved_plan(name: str) -> dict[str, Any]:
        path = plans_dir / f"{require_safe_name(name)}.json"
        if not path.is_file():
            raise HTTPException(status_code=404, detail="flight plan not found")
        path.unlink()
        return {"deleted": name}

    @router.post("/api/flightplans/{name}/activate")
    def activate_saved_plan(name: str) -> dict[str, Any]:
        """Load a saved plan into the active flight plan and activate it (load + EXEC).

        Honours the stored ``type``: an ``approach`` plan activates in approach mode
        (ILS localizer + glideslope); anything else is a normal route.
        """
        doc = read_saved_plan(plans_dir, require_safe_name(name))
        if doc is None:
            raise HTTPException(status_code=404, detail="flight plan not found")
        is_approach = doc.get("type") == "approach"
        if is_approach and not config.nav.approach_enabled:
            raise HTTPException(status_code=403, detail="approach mode disabled in config")
        points = resolve_points(navdb, [RoutePointIn(**p) for p in doc["points"]])
        # Activate flying Direct-To the first waypoint from the present position (ADR-0010).
        here = present_position(state.snapshot().gnss)
        plan = activate_route(points, approach=is_approach, here=here)
        state.nav.set_flight_plan(plan)
        write_flightplan(plan_file, plan)
        return flightplan_to_dict(plan)

    @router.post("/api/flightplans/{name}/import")
    def import_saved_plan(name: str, doc: dict[str, Any]) -> dict[str, Any]:
        """Import a route document (a user's .json file) into the saved-plan library.

        The same general route format the bundled DB and export use; bare idents are
        resolved via navdb (unknown → 422). After import it appears in the LOAD /
        APPROACH pickers exactly like any saved plan.
        """
        require_safe_name(name)
        try:
            parsed = parse_route_document(doc, navdb)
        except RouteError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        return write_saved_plan(
            plans_dir,
            name,
            parsed.points,
            route_type=parsed.type,
            airport=parsed.airport,
            runway=parsed.runway,
        )

    @router.get("/api/flightplans/{name}/export")
    def export_saved_plan(name: str) -> dict[str, Any]:
        """Return a saved plan as a downloadable route document (one canonical format)."""
        doc = read_saved_plan(plans_dir, require_safe_name(name))
        if doc is None:
            raise HTTPException(status_code=404, detail="flight plan not found")
        points = points_from_doc(doc)
        return build_document(
            str(doc.get("name", name)),
            points,
            route_type=doc.get("type", "route"),
            airport=doc.get("airport") if isinstance(doc.get("airport"), str) else None,
            runway=doc.get("runway") if isinstance(doc.get("runway"), str) else None,
        )

    return router
