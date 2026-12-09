"""Shared approach-selection logic (ADR-0013), used by BOTH the REST router and the
other API clients — one command path, never two (ADR-0011).

Selecting an approach means: take a chosen bundled approach document (its fixes run from
the initial approach fix down to the runway threshold), and splice it onto the active
route in place of the destination airport, activating the whole thing in approach mode
(ILS localizer + glideslope scaling). The human UI did this client-side (`applyApproach`
in `flightplan-tab.js`), which lost the stash on reload; doing it server-side makes it
durable and lets any API client select an approach through the identical path.

Pure/near-pure: `find_approach_doc` reads the in-memory `RouteDb`; `build_approach_plan`
is pure geometry over dataclasses. Off the recording path (ADR-0004).
"""

from __future__ import annotations

from dataclasses import replace
from typing import Any

from flightdeck_pi.navdb import NavDb
from flightdeck_pi.navigation import FlightPlan, RoutePoint
from flightdeck_pi.routes import ParsedRoute, RouteDb, RouteError, parse_route_document


def find_approach_doc(
    routedb: RouteDb, *, airport: str, route_id: str | None = None, runway: str | None = None
) -> dict[str, Any] | None:
    """Locate a bundled *approach* document by id, or by airport (+ optional runway).

    Returns the raw document, or None if there is no matching approach. A non-approach
    id is rejected (returns None) so this can never activate a plain route in approach mode.
    """
    if route_id:
        doc = routedb.get(route_id)
        return doc if doc is not None and doc.get("type") == "approach" else None
    ap = airport.strip().upper()
    want_rwy = runway.strip().upper() if runway else None
    for summary in routedb.list():
        if summary.type != "approach" or (summary.airport or "").upper() != ap:
            continue
        if want_rwy is not None and (summary.runway or "").upper() != want_rwy:
            continue
        return routedb.get(summary.id)
    return None


def parse_approach(doc: dict[str, Any], navdb: NavDb) -> ParsedRoute:
    """Validate + resolve an approach document's fixes, or raise ``RouteError``."""
    return parse_route_document(doc, navdb)


def build_approach_plan(
    current: FlightPlan, approach_points: tuple[RoutePoint, ...], *, airport: str
) -> FlightPlan:
    """Splice an approach onto the active route in place of the destination airport.

    The approach fixes are tagged ``kind="approach"`` (so the UI/PFD colour them and the
    plan activates in approach mode). If the active route ends at ``airport``, that point
    (and anything after it) is dropped and the approach appended; otherwise the approach
    fixes become the whole plan. The active leg is preserved where possible so selecting
    an approach mid-route does not rewind guidance to the first waypoint.
    """
    tagged = tuple(replace(p, kind="approach") for p in approach_points)
    ap = airport.strip().upper()
    enroute: tuple[RoutePoint, ...] = ()
    if current.active and current.points:
        pts = list(current.points)
        idx: int | None = None
        for i, p in enumerate(pts):
            if p.ident.strip().upper() == ap:
                idx = i  # last match wins — the destination, not a same-named departure
        enroute = tuple(pts[:idx]) if idx is not None else tuple(pts)
    combined = enroute + tagged
    # Preserve the current leg, clamped into the new route; default to the first approach
    # leg when there was no active route to continue.
    if current.active and combined:
        active_leg = max(1, min(current.active_leg, len(combined) - 1))
    else:
        active_leg = 1
    return FlightPlan(
        points=combined, active_leg=active_leg, direct_to=False, active=True, mode="approach"
    )


__all__ = ["RouteError", "build_approach_plan", "find_approach_doc", "parse_approach"]
