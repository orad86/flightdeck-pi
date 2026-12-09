#!/usr/bin/env python3
"""Build the AI-friendly aviation database from the raw KML in ``temp/``.

Purpose: convert the supplied Google-Earth KML files (airports, navaids,
VFR/IFR waypoints) into clean, documented, deduplicated JSON that both the web
UI and the backend ``navdb`` index consume. This is a **build-time** tool, run
by a maintainer when the source data changes; the generated JSON is committed so
the field device needs no build step.

Threading role: none — a standalone script, not imported by the package.
Dependencies: standard library only (``xml.etree.ElementTree``), per the
"keep dependencies lean" rule — no new runtime dependency is introduced.

Input  : ``temp/{airport,navaids,vfr_waypoints,ifr_waypoints}.kml``
Output : ``flightdeck_pi/web/static/navdata/{airports,navaids,waypoints}.json``
         plus a ``README.md`` documenting provenance and schema.

Record schema (every file, missing fields are ``null`` so the shape is stable):
    { "ident", "lat", "lon", "elevFt", "type", "freqMhz", "country", "kind" }

The basic KMLs carry only ``<name>`` + ``<coordinates>``; the IFR file adds
type/frequency/country in ``<ExtendedData>``. The IFR file repeats a navaid once
per radio frequency, and KML emits a normal/highlight style pair, so the same
ident appears many times — we **dedup by ident**, preferring a VOR/DME entry and
its MHz frequency over an NDB kHz entry.
"""

from __future__ import annotations

import json
import sys
import xml.etree.ElementTree as ET
from collections.abc import Callable
from dataclasses import asdict, dataclass
from pathlib import Path

# KML uses a default namespace; ElementTree needs it spelled out in every tag.
_KML_NS = "{http://www.opengis.net/kml/2.2}"

_ROOT = Path(__file__).resolve().parent.parent
_TEMP = _ROOT / "temp"
_OUT = _ROOT / "flightdeck_pi" / "web" / "static" / "navdata"


@dataclass
class Record:
    """One navigation database entry, in the stable output schema."""

    ident: str
    lat: float
    lon: float
    elevFt: float | None = None  # camelCase to match the JSON the UI reads
    type: str | None = None  # VOR / VOR/DME / NDB / null
    freqMhz: float | None = None
    country: str | None = None
    kind: str = "waypoint"  # airport | navaid | vfr | ifr


def _placemarks(kml_path: Path) -> list[ET.Element]:
    """Return every ``<Placemark>`` element in a KML file (any folder depth)."""
    tree = ET.parse(kml_path)
    return list(tree.getroot().iter(f"{_KML_NS}Placemark"))


def _coords(placemark: ET.Element) -> tuple[float, float] | None:
    """Parse ``<coordinates>lon,lat,alt</coordinates>`` → ``(lat, lon)``."""
    node = placemark.find(f".//{_KML_NS}coordinates")
    if node is None or not node.text:
        return None
    parts = node.text.strip().split(",")
    if len(parts) < 2:
        return None
    try:
        lon, lat = float(parts[0]), float(parts[1])
    except ValueError:
        return None
    return lat, lon


def _name(placemark: ET.Element) -> str | None:
    node = placemark.find(f"{_KML_NS}name")
    return node.text.strip() if node is not None and node.text else None


def _extended(placemark: ET.Element) -> dict[str, str]:
    """Collect ``<SimpleData name=…>value</SimpleData>`` pairs (IFR file only)."""
    out: dict[str, str] = {}
    for sd in placemark.iter(f"{_KML_NS}SimpleData"):
        key = sd.get("name")
        if key and sd.text:
            out[key] = sd.text.strip()
    return out


def _basic_records(kml_path: Path, kind: str) -> list[Record]:
    """Records from a name-and-coordinates-only KML (airports/navaids/VFR)."""
    records: list[Record] = []
    seen: set[str] = set()
    for pm in _placemarks(kml_path):
        ident = _name(pm)
        coord = _coords(pm)
        if not ident or coord is None or ident in seen:
            continue
        seen.add(ident)
        records.append(Record(ident=ident, lat=coord[0], lon=coord[1], kind=kind))
    return records


def _freq_mhz(ext: dict[str, str]) -> float | None:
    """Best-effort frequency in MHz from the IFR ExtendedData.

    VOR/DME/ILS frequencies are already MHz (e.g. 115.20); NDB frequencies are
    kHz (e.g. 397) — we only surface the MHz nav frequencies and leave NDB
    ``null`` so the UI never shows a misleading 0.397 MHz.
    """
    raw = ext.get("navaid_frequencies", "")
    type_ = ext.get("type", "")
    # The frequency is embedded as freq="115.20" inside a CDATA XML fragment.
    marker = 'frequency="'
    start = raw.find(marker)
    if start == -1:
        return None
    start += len(marker)
    end = raw.find('"', start)
    if end == -1:
        return None  # malformed: opening quote with no close — don't mis-slice
    try:
        value = float(raw[start:end])
    except ValueError:
        return None
    # NDBs report kHz; only VOR/DME/ILS-style nav freqs are MHz.
    return value if "NDB" not in type_ and value >= 100 else None


def _ifr_records(kml_path: Path) -> list[Record]:
    """Navaid records from the rich IFR KML, deduped by ident.

    Prefer a VOR/DME entry (with its MHz frequency) over a co-located NDB so the
    single kept record carries the most useful tuning data.
    """
    by_ident: dict[str, Record] = {}
    for pm in _placemarks(kml_path):
        ident = _name(pm)
        coord = _coords(pm)
        if not ident or coord is None:
            continue
        ext = _extended(pm)
        rec = Record(
            ident=ident,
            lat=coord[0],
            lon=coord[1],
            type=ext.get("type") or None,
            freqMhz=_freq_mhz(ext),
            country=ext.get("navaid_country") or None,
            kind="ifr",
        )
        prior = by_ident.get(ident)
        # Keep the first, but upgrade to the one that actually has a MHz freq
        # (the VOR/DME row) over an NDB-only row.
        if prior is None or (prior.freqMhz is None and rec.freqMhz is not None):
            by_ident[ident] = rec
    return list(by_ident.values())


def _write_json(path: Path, records: list[Record]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = [asdict(r) for r in sorted(records, key=lambda r: r.ident)]
    path.write_text(json.dumps(payload, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")


_README = """\
# Aviation navigation database (`navdata/`)

Generated by `scripts/build-navdata.py` from the raw KML in `temp/`. **Do not
edit by hand** — re-run the builder instead.

## Provenance
- Source: Google-Earth KML exports under `temp/` (airports, navaids, VFR & IFR
  waypoints), Israel / Eastern-Mediterranean region.
- The IFR-waypoint source carries navaid type / frequency / country; the basic
  airport, navaid, and VFR files carry only an identifier and a position.
- IFR navaids appear once per radio frequency in the source; the builder
  **deduplicates by identifier**, preferring the VOR/DME (MHz) entry.

## Files & schema
Each file is a JSON array of records with this stable shape (absent fields are
`null`, so consumers can rely on every key existing):

| field     | meaning                                            |
|-----------|----------------------------------------------------|
| `ident`   | identifier (ICAO code / navaid id / waypoint name) |
| `lat`     | latitude, decimal degrees WGS84                    |
| `lon`     | longitude, decimal degrees WGS84                   |
| `elevFt`  | elevation, feet (`null` — not in source)           |
| `type`    | navaid type: `VOR`, `VOR/DME`, `NDB`, … (`null`)   |
| `freqMhz` | nav frequency, MHz (`null`; NDB kHz omitted)       |
| `country` | country name (`null` for basic files)              |
| `kind`    | `airport` \\| `navaid` \\| `vfr` \\| `ifr`             |

- `airports.json`  — airports (`kind: airport`)
- `navaids.json`   — basic navaids (`kind: navaid`)
- `waypoints.json` — VFR (`kind: vfr`) + IFR navaid (`kind: ifr`) waypoints,
  merged and deduped by `ident`.

## For AI agents
The same records back the `GET /api/navdb?q=<ident>` search endpoint and the
`PUT /api/flightplan` ident resolver, so a route can be built from identifiers
alone (see `docs/40-flight-plan.md`).
"""


def _load(label: str, loader: Callable[[], list[Record]], failures: list[str]) -> list[Record]:
    """Run one source loader, warning-and-skipping (not aborting) on a bad file.

    A missing or malformed KML is recorded in ``failures`` so ``main`` can exit
    non-zero, but the rest of the database still builds — one corrupt source
    shouldn't take down the whole build.
    """
    try:
        return loader()
    except (OSError, ET.ParseError) as exc:
        print(f"warning: skipping {label}: {exc}", file=sys.stderr)
        failures.append(label)
        return []


def main() -> int:
    """Build the navdata JSON. Returns a non-zero exit code if any source failed."""
    failures: list[str] = []
    airports = _load("airports", lambda: _basic_records(_TEMP / "airport.kml", "airport"), failures)
    navaids = _load("navaids", lambda: _basic_records(_TEMP / "navaids.kml", "navaid"), failures)
    vfr = _load("vfr", lambda: _basic_records(_TEMP / "vfr_waypoints.kml", "vfr"), failures)
    ifr = _load("ifr", lambda: _ifr_records(_TEMP / "ifr_waypoints.kml"), failures)

    # VFR + IFR waypoints share one file; if an ident exists in both, keep VFR.
    waypoints: dict[str, Record] = {r.ident: r for r in ifr}
    for r in vfr:
        waypoints[r.ident] = r

    _write_json(_OUT / "airports.json", airports)
    _write_json(_OUT / "navaids.json", navaids)
    _write_json(_OUT / "waypoints.json", list(waypoints.values()))
    (_OUT / "README.md").write_text(_README, encoding="utf-8")

    print(
        f"navdata built → {_OUT}\n"
        f"  airports : {len(airports)}\n"
        f"  navaids  : {len(navaids)}\n"
        f"  waypoints: {len(waypoints)} (vfr {len(vfr)} + ifr {len(ifr)}, deduped)"
    )
    if failures:
        print(f"build incomplete — skipped sources: {', '.join(failures)}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
