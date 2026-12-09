"""The simulator's NMEA/$PCHRA encoders round-trip through the real parsers."""

from __future__ import annotations

from datetime import UTC, datetime

from flightdeck_pi.imu_model import ImuState, apply_pchra
from flightdeck_pi.nmea_model import GnssState, apply_sentence
from flightdeck_pi.parser import validate
from flightdeck_pi.sim.kinematics import SimState
from flightdeck_pi.sim.nmea_encode import encode_pchra, gnss_sentences

_UTC = datetime(2026, 7, 1, 12, 34, 56, tzinfo=UTC)
_M_PER_FT = 0.3048


def _fold(sentences: list[bytes]) -> GnssState:
    state = GnssState()
    for line in sentences:
        parsed = validate(line)
        assert parsed is not None, f"encoder produced an invalid sentence: {line!r}"
        state = apply_sentence(state, parsed)
    return state


def test_gnss_bundle_round_trips_into_state() -> None:
    """Encode a SimState → parse the bundle back → the GnssState matches it."""
    sim = SimState(
        lat=32.12345,
        lon=34.98765,
        alt_ft=2500.0,
        heading_deg=270.0,
        ground_speed_kn=135.0,
        track_deg=268.0,
    )
    gnss = _fold(gnss_sentences(sim, utc=_UTC))
    assert gnss.latitude is not None and abs(gnss.latitude - 32.12345) < 1e-4
    assert gnss.longitude is not None and abs(gnss.longitude - 34.98765) < 1e-4
    assert gnss.elevation_m is not None and abs(gnss.elevation_m - 2500.0 * _M_PER_FT) < 0.2
    assert gnss.ground_speed_kn == 135.0
    assert gnss.course_deg == 268.0
    assert gnss.fix_quality == 8 and gnss.has_fix is True  # 8 = "Simulated"
    assert gnss.sats_in_use == 12 and gnss.sats_tracked == 12
    assert gnss.pdop is not None and abs(gnss.pdop - 1.2) < 1e-6
    assert gnss.time_utc == "12:34:56"


def test_southern_and_western_hemispheres_sign_correctly() -> None:
    """Negative lat/lon encode S/W and parse back negative."""
    sim = SimState(
        lat=-33.9, lon=-70.6, alt_ft=1000.0, heading_deg=90.0, ground_speed_kn=100.0, track_deg=90.0
    )
    gnss = _fold(gnss_sentences(sim, utc=_UTC))
    assert gnss.latitude is not None and abs(gnss.latitude - (-33.9)) < 1e-4
    assert gnss.longitude is not None and abs(gnss.longitude - (-70.6)) < 1e-4


def test_pchra_round_trips_roll_pitch_heading() -> None:
    """$PCHRA carries bank as roll, plus pitch and heading."""
    sim = SimState(heading_deg=123.0, bank_deg=-12.5, pitch_deg=4.2)
    imu = apply_pchra(ImuState(), encode_pchra(sim, time_s=9.9).decode("ascii"))
    assert imu.roll_deg == -12.5
    assert imu.pitch_deg == 4.2
    assert imu.heading_deg == 123.0
