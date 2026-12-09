"""Tests for the in-memory navigation database (flightdeck_pi.navdb).

Covers identifier resolution (case-insensitive), substring search ranking,
duplicate-ident merging (richer record wins), and the empty-on-missing-data
failure mode that keeps the flight-plan feature from ever raising.
"""

from __future__ import annotations

import json
from pathlib import Path

from flightdeck_pi.navdb import NavDb


def _write(directory: Path, name: str, records: list[dict[str, object]]) -> None:
    directory.mkdir(parents=True, exist_ok=True)
    (directory / name).write_text(json.dumps(records), encoding="utf-8")


def test_resolve_is_case_insensitive(tmp_path: Path) -> None:
    """An ident resolves regardless of the case it is queried with."""
    _write(
        tmp_path, "airports.json", [{"ident": "LLBG", "lat": 32.0, "lon": 34.9, "kind": "airport"}]
    )
    db = NavDb.load(tmp_path)
    assert db.resolve("llbg") is not None
    assert db.resolve("LLBG") is not None
    assert db.resolve("nope") is None


def test_search_ranks_exact_then_prefix_then_substring(tmp_path: Path) -> None:
    """Typing an ident surfaces the exact match first, then prefixes."""
    _write(
        tmp_path,
        "waypoints.json",
        [
            {"ident": "BG", "lat": 0, "lon": 0, "kind": "vfr"},
            {"ident": "BGN", "lat": 0, "lon": 0, "kind": "navaid"},
            {"ident": "ABG", "lat": 0, "lon": 0, "kind": "vfr"},
        ],
    )
    idents = [p.ident for p in NavDb.load(tmp_path).search("BG")]
    assert idents[0] == "BG"  # exact first
    assert idents.index("BGN") < idents.index("ABG")  # prefix before substring


def test_duplicate_ident_keeps_richer_record(tmp_path: Path) -> None:
    """When an ident appears twice, the entry carrying more detail wins."""
    _write(tmp_path, "navaids.json", [{"ident": "BGN", "lat": 32.0, "lon": 34.9, "kind": "navaid"}])
    _write(
        tmp_path,
        "waypoints.json",
        [
            {
                "ident": "BGN",
                "lat": 32.0,
                "lon": 34.9,
                "type": "VOR/DME",
                "freqMhz": 113.5,
                "country": "ISRAEL",
                "kind": "ifr",
            }
        ],
    )
    point = NavDb.load(tmp_path).resolve("BGN")
    assert point is not None
    assert point.type == "VOR/DME" and point.freq_mhz == 113.5


def test_missing_directory_is_empty_not_an_error(tmp_path: Path) -> None:
    """A missing navdata dir yields an empty db rather than raising."""
    db = NavDb.load(tmp_path / "does-not-exist")
    assert len(db) == 0
    assert db.resolve("LLBG") is None
    assert db.search("LL") == []


def test_search_can_filter_by_kind(tmp_path: Path) -> None:
    """The kind filter narrows results to one category."""
    _write(
        tmp_path,
        "waypoints.json",
        [
            {"ident": "AAA", "lat": 0, "lon": 0, "kind": "vfr"},
            {"ident": "AAB", "lat": 0, "lon": 0, "kind": "navaid"},
        ],
    )
    hits = NavDb.load(tmp_path).search("AA", kind="vfr")
    assert [p.ident for p in hits] == ["AAA"]
