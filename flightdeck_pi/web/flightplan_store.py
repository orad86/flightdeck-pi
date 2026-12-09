"""Flight-plan persistence + route-document parsing (off the data path).

Threading role: none — plain helpers called from the flight-plan / plan-library
routers. They turn posted points into ``RoutePoint``s (resolving bare idents via
the navdb), persist the active plan + the saved-plan library as JSON route
documents, and read them back defensively (any malformed/missing file → a safe
default, never an exception). Writes go through :func:`~.paths.atomic_write_text`
so a field power-loss can never leave a torn plan file. This is web/nav-owned
state and never touches logging or broadcast (ADR-0004).
"""

from __future__ import annotations

import json
import math
import time
from pathlib import Path
from typing import Any, TypeGuard, cast

from fastapi import HTTPException

from flightdeck_pi.navdb import NavDb
from flightdeck_pi.navigation import AltType, FlightPlan, NavMode, RoutePoint, route_legs
from flightdeck_pi.web.models import RoutePointIn
from flightdeck_pi.web.paths import atomic_write_text, safe_name
from flightdeck_pi.web.serializers import flightplan_to_dict, routepoint_to_dict

_VALID_ALT_TYPES = ("at", "above", "below")
_VALID_ROUTE_TYPES = ("route", "approach")


def is_real_number(value: Any) -> TypeGuard[float]:
    """True for a finite int/float — excludes bool (an int subclass) and NaN/inf.

    A ``TypeGuard`` so a passing check narrows the value to ``float`` for mypy
    (the callers then index/compare it without a redundant cast).
    """
    return isinstance(value, int | float) and not isinstance(value, bool) and math.isfinite(value)


def resolve_point(navdb: NavDb, point: RoutePointIn) -> RoutePoint:
    """Turn a posted point into a RoutePoint, resolving the ident when needed.

    Raises HTTP 422 (naming the offending value) on an unknown ident with no
    coordinates, or an invalid altitude qualifier — so an AI agent gets a precise,
    actionable error instead of a silent bad route.
    """
    if point.altType not in _VALID_ALT_TYPES:
        raise HTTPException(
            status_code=422,
            detail=f"altType must be one of {_VALID_ALT_TYPES} (got {point.altType!r})",
        )
    alt_type = cast(AltType, point.altType)
    lat, lon, kind = point.lat, point.lon, point.kind
    if lat is None or lon is None:
        found = navdb.resolve(point.ident)
        if found is None:
            raise HTTPException(status_code=422, detail=f"unknown waypoint ident: {point.ident!r}")
        lat, lon, kind = found.lat, found.lon, kind or found.kind
    return RoutePoint(
        ident=point.ident.strip().upper(),
        lat=lat,
        lon=lon,
        target_alt_ft=point.targetAltFt,
        alt_type=alt_type,
        kind=kind,
        vnav_rate=point.vnavRate,
    )


def resolve_points(navdb: NavDb, points: list[RoutePointIn]) -> tuple[RoutePoint, ...]:
    return tuple(resolve_point(navdb, p) for p in points)


def points_from_doc(data: dict[str, Any]) -> tuple[RoutePoint, ...]:
    """Rebuild RoutePoints from a stored document (coordinates are present)."""
    out: list[RoutePoint] = []
    for raw in data.get("points", []):
        if not isinstance(raw, dict):
            continue
        ident, lat, lon = raw.get("ident"), raw.get("lat"), raw.get("lon")
        # bool is a subclass of int/float — reject it so {"lat": true} isn't read
        # as 1.0. Also drop non-finite or out-of-range coordinates defensively.
        if not isinstance(ident, str):
            continue
        if not is_real_number(lat) or not is_real_number(lon):
            continue
        if not -90.0 <= lat <= 90.0 or not -180.0 <= lon <= 180.0:
            continue
        alt = raw.get("targetAltFt")
        at = raw.get("altType")
        rate = raw.get("vnavRate")
        out.append(
            RoutePoint(
                ident=ident,
                lat=float(lat),
                lon=float(lon),
                target_alt_ft=float(alt) if is_real_number(alt) else None,
                alt_type=cast(AltType, at) if at in _VALID_ALT_TYPES else "at",
                kind=raw.get("kind") if isinstance(raw.get("kind"), str) else None,
                vnav_rate=float(rate) if is_real_number(rate) else None,
            )
        )
    return tuple(out)


def read_flightplan(path: Path) -> FlightPlan | None:
    """Load the persisted active plan; any error → None (start with no nav)."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict):
        return None
    points = points_from_doc(data)
    # OBS is a single station + a dialed course; restore it specially so a field
    # reboot keeps the VOR-style needle alive.
    if data.get("mode") == "obs":
        course = data.get("obsCourseDeg")
        if not points or not is_real_number(course):
            return None
        return FlightPlan(
            points=points[:1],
            active_leg=1,
            direct_to=False,
            active=bool(data.get("active", False)),
            mode="obs",
            obs_course_deg=float(course) % 360.0,
        )
    if len(points) < 2:
        return None
    leg = data.get("activeLeg", 1)
    if not isinstance(leg, int) or not 1 <= leg <= len(points) - 1:
        leg = 1
    # Preserve approach mode across a reboot so the ILS localizer + glideslope
    # scaling survives; any other value falls back to a normal multi-leg plan.
    mode: NavMode = "approach" if data.get("mode") == "approach" else "normal"
    return FlightPlan(
        points=points,
        active_leg=leg,
        direct_to=bool(data.get("directTo", False)),
        active=bool(data.get("active", False)),
        mode=mode,
    )


def write_flightplan(path: Path, plan: FlightPlan | None) -> None:
    """Persist (or, for None, remove) the active plan. Best-effort, never raises."""
    try:
        if plan is None:
            path.unlink(missing_ok=True)
            return
        atomic_write_text(path, json.dumps(flightplan_to_dict(plan)))
    except OSError:
        pass


def plan_distance_nm(points: tuple[RoutePoint, ...]) -> float:
    """Total great-circle length of a route, nautical miles."""
    return sum(leg.dis_nm or 0.0 for leg in route_legs(points))


def read_saved_plan(directory: Path, name: str) -> dict[str, Any] | None:
    path = directory / f"{safe_name(name)}.json"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def write_saved_plan(
    directory: Path,
    name: str,
    points: tuple[RoutePoint, ...],
    *,
    route_type: str = "route",
    airport: str | None = None,
    runway: str | None = None,
) -> dict[str, Any]:
    """Write a named plan to the library in the route-document schema (ADR-0013).

    The library, the bundled ``routes/`` DB, and import/export all share this one
    shape, so a saved plan is a route document too. ``route_type`` carries
    ``route``/``approach`` so a saved approach re-activates with ILS guidance.
    """
    directory.mkdir(parents=True, exist_ok=True)
    now = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    existing = read_saved_plan(directory, name)
    created = existing.get("createdUtc", now) if existing else now
    doc: dict[str, Any] = {
        "schemaVersion": 1,
        "name": name,
        "type": route_type if route_type in _VALID_ROUTE_TYPES else "route",
        "points": [routepoint_to_dict(p) for p in points],
        "createdUtc": created,
        "updatedUtc": now,
    }
    if airport:
        doc["airport"] = airport
    if runway:
        doc["runway"] = runway
    atomic_write_text(directory / f"{safe_name(name)}.json", json.dumps(doc))
    return doc


def iter_saved_plans(directory: Path) -> list[dict[str, Any]]:
    """List saved plans with a light summary (name, leg count, total distance)."""
    if not directory.is_dir():
        return []
    plans: list[dict[str, Any]] = []
    for path in sorted(directory.glob("*.json")):
        data = read_saved_plan(directory, path.stem)
        if data is None:
            continue
        points = points_from_doc(data)
        rtype = data.get("type", "route")
        plans.append(
            {
                "name": data.get("name", path.stem),
                "type": rtype if rtype in _VALID_ROUTE_TYPES else "route",
                "legs": max(0, len(points) - 1),
                "distanceNm": round(plan_distance_nm(points), 1),
                "updatedUtc": data.get("updatedUtc"),
            }
        )
    return plans
