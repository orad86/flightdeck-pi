"""Tests for the route-document module (flightdeck_pi.routes, ADR-0013).

These pin the one general route format used by the bundled database, the saved
library, and import/export: validation, navdb ident resolution, the bundled
index, and the export round-trip. Also asserts every committed ``routes/*.json``
parses, so the maintainable database can never ship a broken file.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from flightdeck_pi.navdb import NavDb, NavPoint
from flightdeck_pi.routes import (
    RouteDb,
    RouteError,
    build_document,
    parse_route_document,
)

_BUNDLED = Path(__file__).resolve().parent.parent / "flightdeck_pi" / "web" / "static" / "routes"


def test_parse_minimal_route_with_explicit_coords() -> None:
    """A terse document (no schemaVersion/type) parses as a normal route."""
    pr = parse_route_document(
        {
            "name": "R",
            "points": [
                {"ident": "A", "lat": 0.0, "lon": 0.0},
                {"ident": "B", "lat": 0.0, "lon": 1.0},
            ],
        }
    )
    assert pr.type == "route" and not pr.is_approach
    assert [p.ident for p in pr.points] == ["A", "B"]


def test_parse_approach_keeps_altitudes_and_type() -> None:
    """An approach document keeps per-point altitudes and reports approach type."""
    pr = parse_route_document(
        {
            "type": "approach",
            "airport": "LLBG",
            "runway": "08",
            "points": [
                {"ident": "AF1", "lat": 31.99, "lon": 34.73, "altFt": 2400},
                {"ident": "RW08", "lat": 32.01, "lon": 34.86, "altFt": 97},
            ],
        }
    )
    assert pr.is_approach and pr.airport == "LLBG" and pr.runway == "08"
    assert pr.points[0].target_alt_ft == 2400.0 and pr.points[1].target_alt_ft == 97.0


def test_parse_resolves_bare_idents_via_navdb() -> None:
    """A point with only an ident is resolved from the navigation database."""
    navdb = NavDb({"ROP": NavPoint(ident="ROP", lat=32.97, lon=35.57, kind="navaid")})
    pr = parse_route_document(
        {"points": [{"ident": "ROP"}, {"ident": "X", "lat": 0.0, "lon": 0.0}]}, navdb
    )
    assert abs(pr.points[0].lat - 32.97) < 1e-9 and abs(pr.points[0].lon - 35.57) < 1e-9


def test_parse_unknown_ident_raises() -> None:
    """A bare ident the navdb can't resolve is a RouteError (→ HTTP 422)."""
    with pytest.raises(RouteError, match="ZZNOPE"):
        parse_route_document({"points": [{"ident": "ZZNOPE"}, {"ident": "ZZALSO"}]}, NavDb({}))


def test_parse_rejects_too_few_points_and_bad_type() -> None:
    with pytest.raises(RouteError):
        parse_route_document({"points": [{"ident": "A", "lat": 0.0, "lon": 0.0}]})
    with pytest.raises(RouteError, match="type"):
        parse_route_document(
            {
                "type": "ils",
                "points": [{"ident": "A", "lat": 0, "lon": 0}, {"ident": "B", "lat": 0, "lon": 1}],
            }
        )


def test_build_document_round_trips() -> None:
    """build_document → parse_route_document preserves idents, alts, and type."""
    pr = parse_route_document(
        {
            "type": "approach",
            "points": [
                {"ident": "AF1", "lat": 0.0, "lon": 0.0, "altFt": 2000},
                {"ident": "RW", "lat": 0.0, "lon": 0.1, "altFt": 50},
            ],
        }
    )
    doc = build_document("appr", pr.points, route_type="approach", airport="LLXX", runway="09")
    again = parse_route_document(doc)
    assert again.is_approach and again.airport == "LLXX" and again.runway == "09"
    assert [(p.ident, p.target_alt_ft) for p in again.points] == [("AF1", 2000.0), ("RW", 50.0)]


def test_routedb_lists_and_gets_bundled(tmp_path: Path) -> None:
    """RouteDb indexes a directory of route docs by filename stem."""
    (tmp_path / "X_09.json").write_text(
        json.dumps(
            {
                "name": "X 09",
                "type": "approach",
                "airport": "X",
                "runway": "09",
                "points": [
                    {"ident": "A", "lat": 0, "lon": 0},
                    {"ident": "RW09", "lat": 0, "lon": 1},
                ],
            }
        )
    )
    db = RouteDb.load(tmp_path)
    assert [s.id for s in db.list()] == ["X_09"]
    summary = db.list()[0]
    assert summary.type == "approach" and summary.runway == "09" and summary.count == 2
    assert db.get("X_09") is not None and db.get("nope") is None


def test_routedb_missing_dir_is_empty(tmp_path: Path) -> None:
    assert RouteDb.load(tmp_path / "nope").list() == []


def test_every_bundled_route_file_is_valid() -> None:
    """Every committed routes/*.json parses — the database can't ship broken."""
    files = sorted(_BUNDLED.glob("*.json"))
    assert files, "expected bundled route documents to exist"
    for path in files:
        data = json.loads(path.read_text())
        parsed = parse_route_document(data)  # coords are present → no navdb needed
        assert len(parsed.points) >= 2, path.name
