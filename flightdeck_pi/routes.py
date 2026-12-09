"""Route documents — the maintainable JSON route/approach database (ADR-0013).

State ownership: none. This module parses/validates the one general **route
document** format used everywhere (the bundled ``routes/`` database, the user
saved-plan library, and file import/export) and indexes the bundled files.

A route document is::

    { "schemaVersion": 1, "name": "...", "type": "route" | "approach",
      "airport"?: "LLBG", "runway"?: "08",
      "points": [ { "ident", "lat"?, "lon"?, "altFt"?, "altType"? }, ... ] }

``type: "approach"`` loads in approach mode (ILS localizer + glideslope);
``type: "route"`` is a normal RNAV route. A point may give full ``lat``/``lon``
(a custom waypoint) or just ``ident`` — then the coordinates are resolved from
the navigation database, so user routes can be authored from known identifiers.

Threading role: none — pure parsing + a read-only file index (mirrors
``navdb``). Off the recording data path (ADR-0001/0004); used only by the web
layer's route/library command path.
"""

from __future__ import annotations

import json
import math
from dataclasses import dataclass
from pathlib import Path
from typing import Any, TypeGuard

from flightdeck_pi.navdb import NavDb
from flightdeck_pi.navigation import AltType, RoutePoint

_DEFAULT_DIR = Path(__file__).resolve().parent / "web" / "static" / "routes"

_SCHEMA_VERSION = 1
_VALID_TYPES = ("route", "approach")
_VALID_ALT_TYPES = ("at", "above", "below")
# A real route is a few dozen legs; bound it so a bad/oversized document can't be
# re-resolved and re-serialised without limit (the web layer is off the data path
# but should never wedge itself). Matches the web layer's route-point cap.
_MAX_POINTS = 1000


class RouteError(ValueError):
    """A route document failed validation; the message is operator-facing."""


@dataclass(frozen=True)
class ParsedRoute:
    """A validated route document with its points resolved to coordinates."""

    name: str
    type: str  # "route" | "approach"
    airport: str | None
    runway: str | None
    points: tuple[RoutePoint, ...]

    @property
    def is_approach(self) -> bool:
        return self.type == "approach"


@dataclass(frozen=True)
class RouteSummary:
    """One line in the bundled-route picker (``GET /api/routes``)."""

    id: str
    name: str
    type: str
    airport: str | None
    runway: str | None
    count: int

    def as_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "type": self.type,
            "airport": self.airport,
            "runway": self.runway,
            "count": self.count,
        }


def _is_real_number(value: Any) -> TypeGuard[float]:
    """True for a finite int/float — excludes bool (an int subclass) and NaN/inf."""
    return isinstance(value, int | float) and not isinstance(value, bool) and math.isfinite(value)


def _parse_point(raw: Any, navdb: NavDb | None) -> RoutePoint:
    """Validate one point and resolve its coordinates (via navdb if absent)."""
    if not isinstance(raw, dict):
        raise RouteError("each point must be an object")
    ident = raw.get("ident")
    if not isinstance(ident, str) or not ident.strip():
        raise RouteError("each point needs a non-empty 'ident'")
    ident = ident.strip().upper()

    alt_type_raw = raw.get("altType", "at")
    if alt_type_raw not in _VALID_ALT_TYPES:
        raise RouteError(f"altType must be one of {_VALID_ALT_TYPES} (got {alt_type_raw!r})")
    alt_type: AltType = alt_type_raw

    lat, lon = raw.get("lat"), raw.get("lon")
    if _is_real_number(lat) and _is_real_number(lon):
        if not -90.0 <= lat <= 90.0 or not -180.0 <= lon <= 180.0:
            raise RouteError(f"{ident}: lat/lon out of range")
        flat, flon = float(lat), float(lon)
    else:
        found = navdb.resolve(ident) if navdb is not None else None
        if found is None:
            raise RouteError(f"unknown waypoint ident: {ident!r}")
        flat, flon = found.lat, found.lon

    alt = raw.get("altFt")
    return RoutePoint(
        ident=ident,
        lat=flat,
        lon=flon,
        target_alt_ft=float(alt) if _is_real_number(alt) else None,
        alt_type=alt_type,
        kind=raw.get("kind") if isinstance(raw.get("kind"), str) else None,
    )


def parse_route_document(data: Any, navdb: NavDb | None = None) -> ParsedRoute:
    """Validate a route document and resolve its points, or raise ``RouteError``.

    Accepts a missing ``schemaVersion`` (treated as the current one) and a missing
    ``type`` (treated as ``"route"``), so hand-authored files stay terse.
    """
    if not isinstance(data, dict):
        raise RouteError("route document must be a JSON object")
    version = data.get("schemaVersion", _SCHEMA_VERSION)
    if version != _SCHEMA_VERSION:
        raise RouteError(f"unsupported schemaVersion {version!r} (expected {_SCHEMA_VERSION})")
    rtype = data.get("type", "route")
    if rtype not in _VALID_TYPES:
        raise RouteError(f"type must be one of {_VALID_TYPES} (got {rtype!r})")
    raw_points = data.get("points")
    if not isinstance(raw_points, list) or len(raw_points) < 2:
        raise RouteError("a route needs at least two points")
    if len(raw_points) > _MAX_POINTS:
        raise RouteError(f"too many points (max {_MAX_POINTS})")
    points = tuple(_parse_point(p, navdb) for p in raw_points)

    name = data.get("name")
    return ParsedRoute(
        name=name if isinstance(name, str) and name.strip() else "Route",
        type=rtype,
        airport=data.get("airport") if isinstance(data.get("airport"), str) else None,
        runway=data.get("runway") if isinstance(data.get("runway"), str) else None,
        points=points,
    )


def point_to_document(point: RoutePoint) -> dict[str, Any]:
    """Serialise a RoutePoint into the route-document point shape (for export)."""
    rec: dict[str, Any] = {"ident": point.ident, "lat": point.lat, "lon": point.lon}
    if point.target_alt_ft is not None:
        rec["altFt"] = point.target_alt_ft
    if point.alt_type != "at":
        rec["altType"] = point.alt_type
    return rec


def build_document(
    name: str,
    points: tuple[RoutePoint, ...],
    *,
    route_type: str = "route",
    airport: str | None = None,
    runway: str | None = None,
) -> dict[str, Any]:
    """Build a route document (the canonical export/save shape)."""
    doc: dict[str, Any] = {
        "schemaVersion": _SCHEMA_VERSION,
        "name": name,
        "type": route_type if route_type in _VALID_TYPES else "route",
        "points": [point_to_document(p) for p in points],
    }
    if airport:
        doc["airport"] = airport
    if runway:
        doc["runway"] = runway
    return doc


class RouteDb:
    """An immutable index over the bundled ``routes/*.json`` database.

    Mirrors :class:`flightdeck_pi.navdb.NavDb`: load once at startup; an
    unreadable/missing directory yields an empty db, never an error.
    """

    def __init__(self, docs: dict[str, dict[str, Any]]) -> None:
        self._docs = docs

    @classmethod
    def load(cls, directory: Path | None = None) -> RouteDb:
        base = directory if directory is not None else _DEFAULT_DIR
        docs: dict[str, dict[str, Any]] = {}
        if base.is_dir():
            for path in sorted(base.glob("*.json")):
                try:
                    data = json.loads(path.read_text(encoding="utf-8"))
                except (OSError, ValueError):
                    continue
                if isinstance(data, dict) and isinstance(data.get("points"), list):
                    docs[path.stem] = data
        return cls(docs)

    def get(self, route_id: str) -> dict[str, Any] | None:
        """Return the raw route document for an id (the filename stem), or None."""
        return self._docs.get(route_id)

    def list(self) -> list[RouteSummary]:
        """Summaries for the picker, sorted by airport then id."""
        out: list[RouteSummary] = []
        for route_id, doc in self._docs.items():
            points = doc.get("points")
            out.append(
                RouteSummary(
                    id=route_id,
                    name=str(doc.get("name", route_id)),
                    type=doc.get("type", "route") if doc.get("type") in _VALID_TYPES else "route",
                    airport=doc.get("airport") if isinstance(doc.get("airport"), str) else None,
                    runway=doc.get("runway") if isinstance(doc.get("runway"), str) else None,
                    count=len(points) if isinstance(points, list) else 0,
                )
            )
        out.sort(key=lambda s: (s.airport or "~", s.id))
        return out
