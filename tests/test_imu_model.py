"""Tests for imu_model.apply_pchra — pure parser, no I/O.

$PCHRA format (confirmed from RSX-UM7 hardware):
    $PCHRA,<time_s>,<roll_deg>,<pitch_deg>,<mag_heading_deg>,*<XOR_checksum>
The trailing comma before '*' IS included in the XOR body.
"""

from __future__ import annotations

import pytest

from flightdeck_pi.imu_model import ImuRates, ImuState, apply_pchra, parse_pchrr, parse_pchrs

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _checksum(body: str) -> str:
    """Compute the XOR NMEA checksum for *body* (everything between $ and *)."""
    cs = 0
    for ch in body:
        cs ^= ord(ch)
    return f"{cs:02X}"


def _sentence(time_s: float, roll: float, pitch: float, mag_hdg: float) -> str:
    """Build a well-formed $PCHRA sentence with a correct checksum."""
    body = f"PCHRA,{time_s},{roll},{pitch},{mag_hdg},"
    return f"${body}*{_checksum(body)}"


_BLANK = ImuState()


# ---------------------------------------------------------------------------
# Happy-path tests
# ---------------------------------------------------------------------------


def test_apply_pchra_updates_all_fields() -> None:
    """A well-formed $PCHRA sentence updates every ImuState field."""
    line = _sentence(100.0, -5.0, 3.0, 210.5)
    result = apply_pchra(_BLANK, line)
    assert result.heading_deg == pytest.approx(210.5)
    assert result.roll_deg == pytest.approx(-5.0)
    assert result.pitch_deg == pytest.approx(3.0)


def test_apply_pchra_handles_negative_roll_and_pitch() -> None:
    """Negative roll and pitch values (banked / nose-down) parse correctly."""
    line = _sentence(0.0, -25.0, -10.0, 0.0)
    result = apply_pchra(_BLANK, line)
    assert result.roll_deg == pytest.approx(-25.0)
    assert result.pitch_deg == pytest.approx(-10.0)


def test_apply_pchra_returns_frozen_dataclass() -> None:
    """ImuState is a frozen dataclass — mutation raises AttributeError."""
    result = apply_pchra(_BLANK, _sentence(1.0, 2.0, 3.0, 4.0))
    # Frozen-dataclass assignment raises FrozenInstanceError (an AttributeError).
    with pytest.raises(AttributeError):
        result.roll_deg = 0.0  # type: ignore[misc]


def test_apply_pchra_preserves_previous_state_on_non_pchra() -> None:
    """A non-$PCHRA line leaves state unchanged."""
    prior = apply_pchra(_BLANK, _sentence(10.0, 5.0, 2.0, 11.0))
    result = apply_pchra(prior, "$GPGGA,123456,,,,,0,,,,M,,M,,*66")
    assert result is prior


def test_apply_pchra_preserves_state_on_bad_checksum() -> None:
    """A sentence with a wrong checksum is silently ignored."""
    line = "$PCHRA,100.0,0.0,0.0,180.0,*FF"  # FF is not the real checksum
    assert apply_pchra(_BLANK, line) is _BLANK


def test_apply_pchra_preserves_state_on_missing_checksum() -> None:
    """A sentence with no '*' checksum delimiter is silently ignored."""
    assert apply_pchra(_BLANK, "$PCHRA,100.0,0.0,0.0,180.0,") is _BLANK


def test_apply_pchra_preserves_state_on_too_few_fields() -> None:
    """A truncated sentence (fewer than 5 comma-separated fields) is ignored."""
    body = "PCHRA,1.0,2.0,"
    line = f"${body}*{_checksum(body)}"
    assert apply_pchra(_BLANK, line) is _BLANK


def test_apply_pchra_preserves_state_on_non_numeric_field() -> None:
    """If a parsed field (roll, pitch, or heading) can't be cast to float, state is unchanged."""
    # field 2 (roll) is non-numeric — float() raises ValueError, state unchanged
    body = "PCHRA,100.0,bad,0.0,180.0,"
    line = f"${body}*{_checksum(body)}"
    assert apply_pchra(_BLANK, line) is _BLANK


def test_apply_pchra_real_sentence_from_device() -> None:
    """Parse a real sentence captured from the RSX-UM7 hardware.

    Format: $PCHRA,<time_s>,<roll>,<pitch>,<mag_heading>,*CS
    Checksum covers the body including the trailing comma.
    """
    line = "$PCHRA,10233.195,0.08,0.60,142.94,*5E"
    result = apply_pchra(_BLANK, line)
    assert result.roll_deg == pytest.approx(0.08)
    assert result.pitch_deg == pytest.approx(0.60)
    assert result.heading_deg == pytest.approx(142.94)


def test_parse_pchrr_uses_raw_gyro_triple_from_real_capture() -> None:
    """$PCHRR's live gyro is the second (raw) triple; the first is always zero.

    Line captured verbatim from an RSX-UM7:
        $PCHRR,<time>,<proc x,y,z = 0>,<raw gyro x,y,z>,*CS
    """
    rates = parse_pchrr("$PCHRR,242.023,0.00,0.00,0.00,-0.25,0.03,-0.01,*75")
    assert rates == ImuRates(p_dps=-0.25, q_dps=0.03, r_dps=-0.01)


def test_parse_pchrr_reads_in_motion_rates() -> None:
    """A row taken during motion yields the matching body rates (deg/s)."""
    rates = parse_pchrr("$PCHRR,643.726,0.00,0.00,0.00,-1.85,1.09,1.55,*5F")
    assert rates is not None
    assert rates.p_dps == pytest.approx(-1.85)
    assert rates.r_dps == pytest.approx(1.55)


def test_parse_pchrr_rejects_non_pchrr_and_truncated() -> None:
    """Wrong sentence id or too few fields returns None (never raises)."""
    assert parse_pchrr("$PCHRA,242.023,0.40,2.97,2.58,*56") is None
    body = "PCHRR,242.023,0.00,0.00,0.00,"  # only the processed triple present
    assert parse_pchrr(f"${body}*{_checksum(body)}") is None


def test_parse_pchrr_rejects_bad_checksum() -> None:
    """A corrupt checksum is rejected."""
    assert parse_pchrr("$PCHRR,242.023,0.00,0.00,0.00,-0.25,0.03,-0.01,*FF") is None


def test_parse_pchrs_returns_index_and_triple() -> None:
    """$PCHRS,<idx>,<time>,x,y,z — index 1 is the accelerometer (g), from real data."""
    accel = parse_pchrs("$PCHRS,1,242.023,0.0529,-0.0067,-1.0219,*5A")
    assert accel is not None
    index, x, y, z = accel
    assert index == 1
    assert x == pytest.approx(0.0529)
    assert z == pytest.approx(-1.0219)  # ~ -1 g on the down axis at rest


def test_parse_pchrs_gyro_index_zero() -> None:
    """Index 0 is the gyro triple; the parser is sensor-agnostic."""
    gyro = parse_pchrs("$PCHRS,0,242.023,-0.25,0.03,-0.01,*5A")
    assert gyro is not None
    assert gyro[0] == 0


def test_parse_pchrs_rejects_bad_input() -> None:
    """Non-$PCHRS, truncated, or bad-checksum lines return None."""
    assert parse_pchrs("$PCHRA,242.023,0.40,2.97,2.58,*56") is None
    assert parse_pchrs("$PCHRS,1,242.023,0.05,*7F") is None  # too few fields
    assert parse_pchrs("$PCHRS,1,242.023,0.0529,-0.0067,-1.0219,*00") is None  # bad cs


def test_initial_imu_state_all_none() -> None:
    """A fresh ImuState has all None fields — nothing has been received yet."""
    state = ImuState()
    assert state.heading_deg is None
    assert state.roll_deg is None
    assert state.pitch_deg is None
