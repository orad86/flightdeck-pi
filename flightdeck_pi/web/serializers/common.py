"""Small helpers shared by every serialiser: units, freshness, position, finiteness.

Threading role: none; pure functions.
"""

from __future__ import annotations

import math
from typing import Any

from flightdeck_pi.nmea_model import GnssState

FEET_PER_METRE = 3.28084


def present_position(gnss: GnssState) -> tuple[float, float, float | None] | None:
    """Present position as ``(lat, lon, alt_ft)`` for a Direct-To anchor, or None with no fix.

    Shared by the activation paths (``navigation.activate_route``) so a freshly activated
    route flies Direct-To its first waypoint from where the aircraft actually is.
    """
    if gnss.latitude is None or gnss.longitude is None:
        return None
    alt_ft = gnss.elevation_m * FEET_PER_METRE if gnss.elevation_m is not None else None
    return (gnss.latitude, gnss.longitude, alt_ft)


def fresh(last_rx: float | None, now: float, window_s: float) -> bool:
    """True if data arrived within ``window_s`` of ``now`` (monotonic clocks)."""
    return last_rx is not None and (now - last_rx) <= window_s


def finite_or_none(value: Any) -> Any:
    """Return ``value`` with every non-finite float (NaN, ±Infinity) replaced by None.

    Walks dicts, lists and tuples. Why: ``NaN`` is not valid JSON. The browser's
    ``JSON.parse`` rejects the whole frame, so one bad number would freeze every
    instrument while the page still looks live. The parsers already reject
    non-finite input; this is the last line of defence for values computed later
    (a divide-by-zero in the nav or FD maths). Cheap: the payload is ~1 KB.
    """
    if isinstance(value, float):
        return value if math.isfinite(value) else None
    if isinstance(value, dict):
        return {key: finite_or_none(item) for key, item in value.items()}
    if isinstance(value, list | tuple):
        return [finite_or_none(item) for item in value]
    return value
