"""Tests for pure GNSS state derivation from NMEA sentences."""

from __future__ import annotations

from flightdeck_pi.nmea_model import GnssState, apply_sentence
from flightdeck_pi.parser import ParsedSentence


def _sentence(talker: str, sentence: str, *fields: str) -> ParsedSentence:
    return ParsedSentence(talker=talker, sentence=sentence, fields=fields, raw="")


def test_gga_sets_fix_position_sats_and_elevation() -> None:
    """A GGA fix updates quality, position, satellites in use, and altitude."""
    gga = _sentence(
        "GP", "GGA", "123519", "4807.038", "N", "01131.000", "E", "1", "08", "0.9", "545.4"
    )
    state = apply_sentence(GnssState(), gga)
    assert state.has_fix is True
    assert state.fix_quality == 1
    assert state.sats_in_use == 8
    assert state.elevation_m == 545.4
    assert state.time_utc == "12:35:19"
    # 48 deg 07.038 min N -> 48.1173 deg; 11 deg 31.000 min E -> 11.5167 deg.
    assert state.latitude is not None
    assert abs(state.latitude - 48.1173) < 1e-3
    assert state.longitude is not None
    assert abs(state.longitude - 11.5167) < 1e-3


def test_quality_zero_means_no_fix() -> None:
    """GGA quality 0 reports no fix."""
    gga = _sentence("GP", "GGA", "123519", "4807.0", "N", "01131.0", "E", "0", "00")
    state = apply_sentence(GnssState(), gga)
    assert state.has_fix is False
    assert state.fix_quality == 0


def test_zero_coordinate_is_not_discarded() -> None:
    """A valid 0.0 coordinate (equator/prime meridian) must be kept, not dropped."""
    gga = _sentence("GP", "GGA", "000000", "0000.000", "N", "00000.000", "E", "1", "05")
    state = apply_sentence(GnssState(), gga)
    assert state.latitude == 0.0
    assert state.longitude == 0.0


def test_southern_and_western_hemispheres_are_negative() -> None:
    """S latitude and W longitude produce negative decimal degrees."""
    gga = _sentence("GP", "GGA", "000000", "3350.000", "S", "15112.000", "W", "1", "05")
    state = apply_sentence(GnssState(), gga)
    assert state.latitude is not None and state.latitude < 0
    assert state.longitude is not None and state.longitude < 0


def test_gsa_sets_pdop() -> None:
    """PDOP comes from GSA field 14."""
    # 12 satellite slots (indices 2..13) then PDOP at index 14, HDOP 15, VDOP 16.
    gsa = _sentence(
        "GP",
        "GSA",
        "A",
        "3",
        "04",
        "05",
        "",
        "09",
        "12",
        "",
        "",
        "24",
        "",
        "",
        "",
        "",
        "2.5",
        "1.3",
        "2.1",
    )
    state = apply_sentence(GnssState(), gsa)
    assert state.pdop == 2.5


def test_gsv_tracks_satellites_per_talker() -> None:
    """Each constellation's in-view count is summed into sats_tracked."""
    state = GnssState()
    state = apply_sentence(state, _sentence("GP", "GSV", "2", "1", "08"))
    state = apply_sentence(state, _sentence("GL", "GSV", "1", "1", "06"))
    assert state.sats_in_view == {"GP": 8, "GL": 6}
    assert state.sats_tracked == 14


def test_rmc_status_active_sets_fix() -> None:
    """An RMC 'A' (active) status marks a valid fix."""
    rmc = _sentence("GP", "RMC", "123519", "A", "4807.038", "N", "01131.000", "E")
    state = apply_sentence(GnssState(), rmc)
    assert state.has_fix is True
    assert state.time_utc == "12:35:19"


def test_rmc_sets_ground_speed_and_course() -> None:
    """RMC fields 6/7 are speed over ground (knots) and course over ground (deg)."""
    rmc = _sentence(
        "GP", "RMC", "123519", "A", "4807.038", "N", "01131.000", "E", "22.4", "84.4", "230394"
    )
    state = apply_sentence(GnssState(), rmc)
    assert state.ground_speed_kn == 22.4
    assert state.course_deg == 84.4


def test_vtg_sets_ground_speed_and_course() -> None:
    """VTG field 0 is course (deg true) and field 4 is speed (knots)."""
    vtg = _sentence("GP", "VTG", "54.7", "T", "34.4", "M", "5.5", "N", "10.2", "K")
    state = apply_sentence(GnssState(), vtg)
    assert state.course_deg == 54.7
    assert state.ground_speed_kn == 5.5


def test_blank_speed_course_keeps_prior_value() -> None:
    """A blank/garbage speed or course field keeps the last good value."""
    state = GnssState(ground_speed_kn=12.0, course_deg=90.0)
    # RMC with empty SOG/COG (e.g. stationary or void) must not wipe the values.
    rmc = _sentence("GP", "RMC", "123519", "V", "", "", "", "", "", "")
    result = apply_sentence(state, rmc)
    assert result.ground_speed_kn == 12.0
    assert result.course_deg == 90.0


def test_unknown_sentence_leaves_state_unchanged() -> None:
    """A sentence type we do not model returns the state untouched."""
    state = GnssState(pdop=1.1)
    assert apply_sentence(state, _sentence("GP", "ZDA", "123519.00", "08", "11", "2025")) == state


def test_malformed_fields_are_ignored() -> None:
    """Garbage in a numeric field keeps the prior value rather than raising."""
    state = GnssState(elevation_m=10.0)
    gga = _sentence("GP", "GGA", "bad", "xx", "N", "yy", "E", "1", "zz", "0.9", "junk")
    result = apply_sentence(state, gga)
    assert result.elevation_m == 10.0  # unchanged; no exception
