"""Synthetic ADS-B traffic sits near ownship and carries plottable fields."""

from __future__ import annotations

from flightdeck_pi.navigation import distance_nm
from flightdeck_pi.sim.adsb import synthetic_traffic
from flightdeck_pi.sim.kinematics import SimState


def test_traffic_is_near_ownship_and_plottable() -> None:
    """Every mock target has a position within a few nm of ownship and an id."""
    ownship = SimState(lat=32.0, lon=34.9, alt_ft=1000.0)
    traffic = synthetic_traffic(ownship)
    assert len(traffic) == 3
    for aircraft in traffic:
        assert aircraft.hex  # has an ICAO id
        assert aircraft.lat is not None and aircraft.lon is not None
        assert aircraft.alt_ft is not None
        nm = distance_nm(32.0, 34.9, aircraft.lat, aircraft.lon)
        assert 1.0 <= nm <= 6.0  # within the configured target ranges


def test_traffic_follows_ownship() -> None:
    """Targets are placed relative to ownship, so they move with it."""
    near = synthetic_traffic(SimState(lat=32.0, lon=34.9))
    far = synthetic_traffic(SimState(lat=10.0, lon=20.0))
    assert near[0].lat != far[0].lat
