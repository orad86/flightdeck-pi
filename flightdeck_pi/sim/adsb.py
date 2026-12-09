"""Synthetic ADS-B traffic for Simulator mode (ADR-0014/0015).

Threading role: none — a pure function. Places a small, fixed set of mock
aircraft at constant bearings/distances from ownship so the TCAS-style map layer
and the ADS-B status tile have something to render with no SDR. Display-only,
exactly like real ADS-B (ADR-0007); the simulator engine hands the result to
``state.sensors.update_adsb``.
"""

from __future__ import annotations

from dataclasses import dataclass

from flightdeck_pi.adsb_model import Aircraft
from flightdeck_pi.navigation import project
from flightdeck_pi.sim.kinematics import SimState


@dataclass(frozen=True)
class _Target:
    """A mock aircraft defined relative to ownship (so it's always in view)."""

    hex: str
    flight: str
    bearing_deg: float  # bearing from ownship to the target
    distance_nm: float
    alt_ft: float
    gs_kn: float
    track_deg: float
    vert_rate_fpm: float


# A fixed handful of targets around ownship — enough to exercise the traffic
# display and TCAS colours without pretending to be a real, evolving picture.
_TARGETS: tuple[_Target, ...] = (
    _Target("a1b2c3", "SIM001", 30.0, 3.0, 3500.0, 140.0, 210.0, 0.0),
    _Target("d4e5f6", "SIM002", 200.0, 5.0, 2000.0, 90.0, 45.0, -500.0),
    _Target("0a0b0c", "SIM003", 300.0, 2.0, 1200.0, 110.0, 270.0, 600.0),
)


def synthetic_traffic(ownship: SimState) -> tuple[Aircraft, ...]:
    """Return the mock traffic set positioned relative to the ownship state."""
    out: list[Aircraft] = []
    for t in _TARGETS:
        lat, lon = project(ownship.lat, ownship.lon, t.bearing_deg, t.distance_nm)
        out.append(
            Aircraft(
                hex=t.hex,
                flight=t.flight,
                lat=lat,
                lon=lon,
                alt_ft=t.alt_ft,
                gs_kn=t.gs_kn,
                track_deg=t.track_deg,
                vert_rate_fpm=t.vert_rate_fpm,
                squawk="1200",
                seen_s=0.0,
            )
        )
    return tuple(out)
