#!/usr/bin/env python3
"""Convert the raw approach KML in ``temp/`` into JSON route documents.

Purpose: the old field FMS shipped airport approaches as Google-Earth KML
(``temp/LLBG_ILS_08.kml`` …). This **build-time** tool converts each into one
clean, hand-maintainable JSON *route document* — the same general format used
for standard routes and for user import/export (ADR-0013). The generated files
are committed so the field device needs no build step; thereafter they are the
maintainable database (edit the JSON, not the KML).

Threading role: none — a standalone script, not imported by the package.
Dependencies: standard library only (``xml.etree.ElementTree``), per the
"keep dependencies lean" rule.

Input  : ``temp/*.kml`` whose placemarks carry ``<LineString>`` geometry
         (point-placemark KMLs — the navdb sources — are skipped automatically).
Output : ``flightdeck_pi/web/static/routes/<stem>.json``

Route-document schema (ADR-0013), missing optional fields omitted:
    { "schemaVersion": 1, "id", "name", "type": "approach",
      "airport"?, "runway"?,
      "points": [ { "ident", "lat", "lon", "altFt"? }, ... ] }

Each ``<Placemark>`` is one segment (``lon,lat,altFt`` triplets); placemarks are
concatenated in ``<name>`` order, consecutive duplicate points are dropped, and
the lowest/last point (the threshold) is named ``RW<runway>`` when the filename
encodes a runway, else the airport ICAO. Approaches descend to the threshold, so
the per-point ``altFt`` drives the VNAV/glideslope needle once loaded.
"""

from __future__ import annotations

import json
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

_KML_NS = "{http://www.opengis.net/kml/2.2}"

_ROOT = Path(__file__).resolve().parent.parent
_TEMP = _ROOT / "temp"
_OUT = _ROOT / "flightdeck_pi" / "web" / "static" / "routes"

# Two points within this many degrees are treated as the same fix (≈1 m), so the
# shared endpoint between adjacent segments is not emitted twice.
_DUP_EPS = 1e-5


def _placemark_sort_key(pm: ET.Element) -> tuple[int, str]:
    """Order placemarks by their ``<name>`` (numeric when possible)."""
    node = pm.find(f"{_KML_NS}name")
    text = (node.text or "").strip() if node is not None else ""
    try:
        return (0, f"{int(text):09d}")
    except ValueError:
        return (1, text)


def _segment_points(pm: ET.Element) -> list[tuple[float, float, float | None]]:
    """Parse one placemark's ``<LineString>`` into ``(lat, lon, altFt|None)``."""
    node = pm.find(f".//{_KML_NS}coordinates")
    if node is None or not node.text:
        return []
    out: list[tuple[float, float, float | None]] = []
    for token in node.text.split():
        parts = token.split(",")
        if len(parts) < 2:
            continue
        try:
            lon, lat = float(parts[0]), float(parts[1])
            alt = float(parts[2]) if len(parts) >= 3 else None
        except ValueError:
            continue
        out.append((lat, lon, alt))
    return out


def _is_approach_kml(tree: ET.ElementTree) -> bool:
    """True when any placemark carries LineString geometry (an approach path)."""
    return tree.getroot().find(f".//{_KML_NS}LineString") is not None


def _airport_and_runway(stem: str) -> tuple[str, str | None]:
    """Derive the airport ICAO and runway (if any) from the filename stem.

    ``LLBG_ILS_08`` → ("LLBG", "08"); ``LLHA_ILS`` → ("LLHA", None);
    ``LLMG_09`` → ("LLMG", "09").
    """
    tokens = stem.split("_")
    airport = tokens[0].upper()
    last = tokens[-1].upper()
    runway = last if last[:2].isdigit() else None
    return airport, runway


def _dedup(
    points: list[tuple[float, float, float | None]],
) -> list[tuple[float, float, float | None]]:
    """Drop consecutive points that share a position (the segment seam)."""
    out: list[tuple[float, float, float | None]] = []
    for p in points:
        if out and abs(out[-1][0] - p[0]) < _DUP_EPS and abs(out[-1][1] - p[1]) < _DUP_EPS:
            continue
        out.append(p)
    return out


def _convert(path: Path) -> dict[str, object] | None:
    """Convert one approach KML file into a route-document dict, or None to skip."""
    tree = ET.parse(path)
    if not _is_approach_kml(tree):
        return None
    placemarks = sorted(tree.getroot().iter(f"{_KML_NS}Placemark"), key=_placemark_sort_key)
    raw: list[tuple[float, float, float | None]] = []
    for pm in placemarks:
        raw.extend(_segment_points(pm))
    points = _dedup(raw)
    if len(points) < 2:
        return None

    stem = path.stem
    airport, runway = _airport_and_runway(stem)
    threshold_ident = f"RW{runway}" if runway else airport
    out_points: list[dict[str, object]] = []
    for i, (lat, lon, alt) in enumerate(points):
        ident = threshold_ident if i == len(points) - 1 else f"AF{i + 1}"
        rec: dict[str, object] = {"ident": ident, "lat": round(lat, 7), "lon": round(lon, 7)}
        if alt is not None:
            rec["altFt"] = round(alt)
        out_points.append(rec)

    doc: dict[str, object] = {
        "schemaVersion": 1,
        "id": stem,
        "name": stem.replace("_", " "),
        "type": "approach",
        "airport": airport,
        "points": out_points,
    }
    if runway:
        doc["runway"] = runway
    return doc


def main() -> int:
    if not _TEMP.is_dir():
        print(f"no temp/ directory at {_TEMP}", file=sys.stderr)
        return 1
    _OUT.mkdir(parents=True, exist_ok=True)
    written = 0
    for path in sorted(_TEMP.glob("*.kml")):
        doc = _convert(path)
        if doc is None:
            continue
        out_path = _OUT / f"{path.stem}.json"
        out_path.write_text(json.dumps(doc, indent=2) + "\n", encoding="utf-8")
        print(f"{path.name} → {out_path.relative_to(_ROOT)} ({len(doc['points'])} pts)")  # type: ignore[arg-type]
        written += 1
    print(f"wrote {written} route document(s) to {_OUT.relative_to(_ROOT)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
