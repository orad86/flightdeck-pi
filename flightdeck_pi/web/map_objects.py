"""Shared read/write for persisted map objects (waypoints + GPX routes/tracks).

One store, one file (`objects.json`), used by BOTH the `/api/objects` router and the
REST API — so the human UI and any API client drive user waypoints through
the identical path (ADR-0011), never two divergent ones. The whole set is one JSON list
so each object (including every waypoint exploded from an imported GPX) stays individually
editable and survives restarts.

Threading role: none — pure file helpers plus small list transforms. Off the recording
path (ADR-0004): map objects are a display/planning aid and never touch logging/broadcast.
The records are opaque to the backend; the frontend (`layers.js`) owns their full schema
and we store/return them verbatim. The waypoint helpers here match `layers.js.createWaypoint`.
"""

from __future__ import annotations

import json
import uuid
from typing import Any

from flightdeck_pi.config import AppConfig
from flightdeck_pi.web.paths import atomic_write_text, objects_file

# Default waypoint symbol/colour, matching layers.js (the signal-orange accent).
_DEFAULT_SYMBOL = "●"
_DEFAULT_COLOR = "#ff5a1f"


def read_objects(config: AppConfig) -> list[dict[str, Any]]:
    """Return the persisted map objects, or [] if the file is missing/corrupt."""
    path = objects_file(config)
    if not path.is_file():
        return []
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    return data if isinstance(data, list) else []


def write_objects(config: AppConfig, objects: list[dict[str, Any]]) -> None:
    """Persist the full map-object set atomically (the whole list is one document)."""
    atomic_write_text(objects_file(config), json.dumps(objects))


def user_waypoints(objects: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The ad-hoc user waypoints among the objects (kind == 'waypoint')."""
    return [o for o in objects if o.get("kind") == "waypoint"]


def make_waypoint(
    name: str, lat: float, lon: float, *, symbol: str | None = None, color: str | None = None
) -> dict[str, Any]:
    """Build one user-waypoint record in the frontend's schema (layers.js.createWaypoint)."""
    return {
        "id": f"wp-{uuid.uuid4().hex[:8]}",
        "kind": "waypoint",
        "name": name,
        "symbol": symbol or _DEFAULT_SYMBOL,
        "color": color or _DEFAULT_COLOR,
        "lat": lat,
        "lon": lon,
        "visible": True,
    }


def find_waypoint(objects: list[dict[str, Any]], name: str) -> dict[str, Any] | None:
    """First user waypoint matching ``name`` (case-insensitive), or None."""
    target = name.strip().casefold()
    for wp in user_waypoints(objects):
        if str(wp.get("name", "")).strip().casefold() == target:
            return wp
    return None
