"""Tests for adsb_model.parse_aircraft_json — pure parser, no I/O.

These pin the dump1090 dialect tolerance (fa vs mutability), the drop-without-
position rule, the freshest-first ordering, and the never-raise contract.
"""

from __future__ import annotations

import json

from flightdeck_pi.adsb_model import parse_aircraft_json

# A dump1090-fa style snapshot: alt_baro / gs / track / baro_rate.
_FA = json.dumps(
    {
        "now": 1700000000.0,
        "aircraft": [
            {
                "hex": "A1B2C3",
                "flight": "UAL123  ",
                "lat": 37.1,
                "lon": -122.0,
                "alt_baro": 35000,
                "gs": 450,
                "track": 270,
                "baro_rate": -640,
                "squawk": "1200",
                "seen": 0.4,
            },
            {"hex": "DEADBE", "seen": 0.1},  # no position — dropped
        ],
    }
)


def test_parses_fa_dialect_and_lowercases_hex() -> None:
    """A dump1090-fa entry maps onto the Aircraft fields; hex is lowercased."""
    aircraft = parse_aircraft_json(_FA)
    assert len(aircraft) == 1  # the position-less entry is dropped
    a = aircraft[0]
    assert a.hex == "a1b2c3"
    assert a.flight == "UAL123"  # trailing pad stripped
    assert a.lat == 37.1
    assert a.lon == -122.0
    assert a.alt_ft == 35000.0
    assert a.gs_kn == 450.0
    assert a.track_deg == 270.0
    assert a.vert_rate_fpm == -640.0
    assert a.squawk == "1200"


def test_parses_mutability_dialect() -> None:
    """The older altitude / speed / vert_rate field names are also accepted."""
    payload = json.dumps(
        {
            "aircraft": [
                {
                    "hex": "abc123",
                    "lat": 1.0,
                    "lon": 2.0,
                    "altitude": 12000,
                    "speed": 300,
                    "vert_rate": 500,
                }
            ]
        }
    )
    (a,) = parse_aircraft_json(payload)
    assert a.alt_ft == 12000.0
    assert a.gs_kn == 300.0
    assert a.vert_rate_fpm == 500.0


def test_altitude_ground_string_maps_to_zero() -> None:
    """dump1090 emits the string "ground" on the deck; we read it as 0 ft."""
    payload = json.dumps(
        {"aircraft": [{"hex": "abc123", "lat": 1.0, "lon": 2.0, "alt_baro": "ground"}]}
    )
    (a,) = parse_aircraft_json(payload)
    assert a.alt_ft == 0.0


def test_results_are_freshest_first_and_capped() -> None:
    """Aircraft are ordered by ascending 'seen' and limited to max_aircraft."""
    payload = json.dumps(
        {
            "aircraft": [
                {"hex": "old", "lat": 1, "lon": 1, "seen": 9.0},
                {"hex": "new", "lat": 2, "lon": 2, "seen": 0.2},
                {"hex": "mid", "lat": 3, "lon": 3, "seen": 3.0},
            ]
        }
    )
    aircraft = parse_aircraft_json(payload, max_aircraft=2)
    assert [a.hex for a in aircraft] == ["new", "mid"]


def test_malformed_payload_yields_empty_tuple() -> None:
    """Any structural problem returns () rather than raising (display-only)."""
    assert parse_aircraft_json("{ not json") == ()
    assert parse_aircraft_json("[]") == ()  # not a dict
    assert parse_aircraft_json(json.dumps({"aircraft": "nope"})) == ()
    assert parse_aircraft_json(json.dumps({})) == ()
    assert parse_aircraft_json(b'{"aircraft": [{"hex": "x", "lat": 1, "lon": 2}]}')[0].hex == "x"


def test_defaults_to_a_cap_when_max_aircraft_is_none() -> None:
    """With no explicit cap the list is still bounded (a None must not be unbounded)."""
    entries = [{"hex": f"{i:06x}", "lat": 1.0, "lon": 2.0, "seen": i} for i in range(600)]
    out = parse_aircraft_json(json.dumps({"aircraft": entries}), max_aircraft=None)
    assert len(out) == 500  # _DEFAULT_MAX_AIRCRAFT
