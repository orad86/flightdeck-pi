"""Pure ADS-B model: aircraft records and dump1090 ``aircraft.json`` parsing.

Threading role: none — pure functions and frozen data, no I/O, no globals.
Called by AdsbReader to turn a polled ``aircraft.json`` payload into immutable
:class:`Aircraft` records folded into :class:`AdsbState`.

dump1090 publishes a JSON snapshot of currently-tracked aircraft. Two field
dialects exist in the wild and we tolerate both:
  * dump1090-fa / readsb: ``alt_baro``, ``gs``, ``track``, ``baro_rate``
  * dump1090-mutability:  ``altitude``, ``speed``, ``track``, ``vert_rate``

Entries without a decoded lat/lon are dropped (nothing to plot). The parser
never raises: a malformed payload yields an empty tuple. ADS-B is display-only
and off the recording data path, so a bad poll must never break the loop or the
web layer.
"""

from __future__ import annotations

import json
import math
from dataclasses import dataclass
from typing import Any

# Fallback cap when no ``max_aircraft`` is supplied — bounds the list that gets
# serialised into every WebSocket payload even if a caller passes None.
_DEFAULT_MAX_AIRCRAFT = 500


@dataclass(frozen=True)
class Aircraft:
    """One tracked aircraft from a dump1090 snapshot (display-only).

    Every field except ``hex`` may be None when dump1090 hasn't decoded it yet.
    ``alt_ft`` is barometric altitude in feet ("ground" maps to 0.0).
    """

    hex: str  # ICAO 24-bit address, lowercased
    flight: str | None = None  # callsign, trimmed (may be absent)
    lat: float | None = None
    lon: float | None = None
    alt_ft: float | None = None  # barometric altitude, feet ("ground" -> 0)
    gs_kn: float | None = None  # ground speed, knots
    track_deg: float | None = None  # true track over ground, degrees
    vert_rate_fpm: float | None = None  # vertical rate, feet/min (+ = climb)
    squawk: str | None = None
    seen_s: float | None = None  # seconds since the last message for this aircraft


@dataclass(frozen=True)
class AdsbState:
    """The latest set of tracked aircraft from the most recent dump1090 poll."""

    aircraft: tuple[Aircraft, ...] = ()


def parse_aircraft_json(
    payload: bytes | str, *, max_aircraft: int | None = None
) -> tuple[Aircraft, ...]:
    """Parse a dump1090 ``aircraft.json`` payload into :class:`Aircraft` records.

    Tolerant by design: unknown/missing fields become None, entries without a
    lat/lon are dropped, and any structural problem yields an empty tuple rather
    than raising. Results are ordered most-recently-seen first and capped at
    ``max_aircraft`` (falling back to a sane default when ``None``, so a
    misconfiguration can't push an unbounded list into every WebSocket payload).
    """
    cap = max_aircraft if max_aircraft is not None else _DEFAULT_MAX_AIRCRAFT
    try:
        doc = json.loads(payload)
    except (ValueError, TypeError):
        return ()
    if not isinstance(doc, dict):
        return ()
    raw_list = doc.get("aircraft")
    if not isinstance(raw_list, list):
        return ()

    out: list[Aircraft] = []
    for item in raw_list:
        aircraft = _parse_one(item)
        if aircraft is not None:
            out.append(aircraft)
    # Freshest first (smallest "seen"); unknown "seen" sinks to the bottom.
    out.sort(key=lambda a: a.seen_s if a.seen_s is not None else float("inf"))
    if len(out) > cap:
        out = out[:cap]
    return tuple(out)


def _parse_one(item: Any) -> Aircraft | None:
    """Turn one aircraft dict into an :class:`Aircraft`, or None to skip it."""
    if not isinstance(item, dict):
        return None
    hex_id = item.get("hex")
    if not isinstance(hex_id, str) or not hex_id.strip():
        return None
    lat = _num(item.get("lat"))
    lon = _num(item.get("lon"))
    if lat is None or lon is None:
        return None  # no position — nothing to plot
    return Aircraft(
        hex=hex_id.strip().lower(),
        flight=_text(item.get("flight")),
        lat=lat,
        lon=lon,
        alt_ft=_altitude(item),
        gs_kn=_num(_first(item, "gs", "speed")),
        track_deg=_num(item.get("track")),
        vert_rate_fpm=_num(_first(item, "baro_rate", "geom_rate", "vert_rate")),
        squawk=_text(item.get("squawk")),
        seen_s=_num(item.get("seen")),
    )


def _altitude(item: dict[str, Any]) -> float | None:
    """Barometric altitude in feet; dump1090 emits the string "ground" on deck."""
    raw = _first(item, "alt_baro", "altitude", "alt_geom")
    if isinstance(raw, str) and raw.strip().lower() == "ground":
        return 0.0
    return _num(raw)


def _first(item: dict[str, Any], *keys: str) -> Any:
    """Return the first present, non-null value among ``keys`` (dialect fallback)."""
    for key in keys:
        value = item.get(key)
        if value is not None:
            return value
    return None


def _num(value: Any) -> float | None:
    """Coerce a JSON number to finite float; reject bools, non-numbers and
    NaN/Infinity (Python's json accepts those literals from a bad feed)."""
    if isinstance(value, bool):
        return None
    if isinstance(value, int | float) and math.isfinite(value):
        return float(value)
    return None


def _text(value: Any) -> str | None:
    """Trim a string field to a non-empty value, else None."""
    if isinstance(value, str):
        trimmed = value.strip()
        return trimmed or None
    return None
