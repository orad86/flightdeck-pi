"""Great-circle primitives on a spherical Earth: bearings, distances, track errors.

Threading role: none; every function is pure (no I/O, no state), in **true
degrees** and **nautical miles**, so the numbers match the frontend's
``map-tab.js`` helpers exactly. Used by :mod:`flightdeck_pi.navigation`.
"""

from __future__ import annotations

import math

# Earth radius in nautical miles (mean), matching the value used for the
# frontend trend-vector math so backend and browser agree to the metre.
_R_NM = 3440.065


# Below this angular separation (radians; ~6 mm on Earth) two points are treated
# as coincident. Guards the cross/along-track formulas at a leg endpoint, where
# the bearing between (nearly) identical points is meaningless (atan2(0, 0) → 0).
_COINCIDENT_RAD = 1e-9


def initial_bearing(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Initial great-circle bearing from point 1 to point 2, degrees true 0-360."""
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dlon = math.radians(lon2 - lon1)
    y = math.sin(dlon) * math.cos(p2)
    x = math.cos(p1) * math.sin(p2) - math.sin(p1) * math.cos(p2) * math.cos(dlon)
    return math.degrees(math.atan2(y, x)) % 360.0


def distance_nm(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Great-circle distance between two points, nautical miles (haversine)."""
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dlat = math.radians(lat2 - lat1)
    dlon = math.radians(lon2 - lon1)
    a = math.sin(dlat / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dlon / 2) ** 2
    return 2 * _R_NM * math.asin(min(1.0, math.sqrt(a)))


def _angular_dist_rad(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Angular distance (radians) between two points — the haversine central angle."""
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dlat = math.radians(lat2 - lat1)
    dlon = math.radians(lon2 - lon1)
    a = math.sin(dlat / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dlon / 2) ** 2
    return 2 * math.asin(min(1.0, math.sqrt(a)))


def cross_track_nm(
    lat1: float, lon1: float, lat2: float, lon2: float, lat3: float, lon3: float
) -> float:
    """Signed cross-track distance of point 3 from the 1→2 great circle, nm.

    Sign convention: **positive = right of the desired track** (so a positive
    value means the aircraft is right of course and should steer left). Uses the
    standard formula ``xt = asin(sin(d13) * sin(brg13 - brg12))``.
    """
    d13 = _angular_dist_rad(lat1, lon1, lat3, lon3)
    if d13 < _COINCIDENT_RAD:
        return 0.0  # point 3 is the leg start: zero cross-track, no meaningful bearing
    brg13 = math.radians(initial_bearing(lat1, lon1, lat3, lon3))
    brg12 = math.radians(initial_bearing(lat1, lon1, lat2, lon2))
    xt = math.asin(max(-1.0, min(1.0, math.sin(d13) * math.sin(brg13 - brg12))))
    return xt * _R_NM


def along_track_nm(
    lat1: float, lon1: float, lat2: float, lon2: float, lat3: float, lon3: float
) -> float:
    """Distance from point 1 to point 3's abeam point along the 1→2 leg, nm.

    Negative before the start; grows past the leg length once the aircraft has
    flown beyond point 2 (used for waypoint-passage sequencing).
    """
    d13 = _angular_dist_rad(lat1, lon1, lat3, lon3)
    if d13 < _COINCIDENT_RAD:
        return 0.0  # point 3 is the leg start: along-track is exactly zero
    xt_rad = cross_track_nm(lat1, lon1, lat2, lon2, lat3, lon3) / _R_NM
    cos_xt = math.cos(xt_rad)
    # cos_xt approaches 0 only when the cross-track arc nears 90° (~5400 nm off the
    # course line) — impossible for an aircraft actually on a leg, but guard the
    # division so a degenerate input returns 0 instead of raising ZeroDivisionError
    # or producing a NaN, which would then break waypoint sequencing (it compares
    # along-track against the leg length).
    if abs(cos_xt) < 1e-12:
        return 0.0
    # Spherical right-triangle identity: the along-track angle from point 1 to
    # point 3's abeam point is acos(cos(d13) / cos(xt)), where d13 is the 1→3 arc
    # and xt the cross-track arc. Clamp the ratio into acos's domain for safety.
    at = math.acos(max(-1.0, min(1.0, math.cos(d13) / cos_xt)))
    # Sign: if point 3 is "behind" the start relative to the leg direction, the
    # abeam point is negative. Normalise the bearing difference to [-180, 180];
    # |diff| <= 90 means point 3 is ahead along the leg (positive), > 90 behind.
    brg13 = initial_bearing(lat1, lon1, lat3, lon3)
    brg12 = initial_bearing(lat1, lon1, lat2, lon2)
    diff = abs((brg13 - brg12 + 180) % 360 - 180)
    return (at * _R_NM) if diff <= 90 else -(at * _R_NM)


def project(lat: float, lon: float, bearing_deg: float, dist_nm: float) -> tuple[float, float]:
    """Great-circle destination point ``dist_nm`` from a point on ``bearing_deg``.

    Public great-circle primitive: OBS guidance projects the station radial, and
    the simulator (ADR-0015) steps the aircraft along its track each tick.
    """
    ang = dist_nm / _R_NM  # angular distance, radians
    brg = math.radians(bearing_deg)
    p1 = math.radians(lat)
    l1 = math.radians(lon)
    p2 = math.asin(math.sin(p1) * math.cos(ang) + math.cos(p1) * math.sin(ang) * math.cos(brg))
    l2 = l1 + math.atan2(
        math.sin(brg) * math.sin(ang) * math.cos(p1),
        math.cos(ang) - math.sin(p1) * math.sin(p2),
    )
    return math.degrees(p2), (math.degrees(l2) + 540.0) % 360.0 - 180.0
