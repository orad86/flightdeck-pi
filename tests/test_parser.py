"""Tests for the pure NMEA parser: framing, checksum, and filtering."""

from __future__ import annotations

from flightdeck_pi.parser import ParsedSentence, passes_filter, validate

# A canonical, externally-known-good sentence (its checksum is 0x47). Using a
# fixed example pins our checksum algorithm against a value we did not compute.
CANONICAL_GGA = "$GPGGA,123519,4807.038,N,01131.000,E,1,08,0.9,545.4,M,46.9,M,,*47"


def _with_checksum(body: str) -> str:
    """Build a valid sentence from a body (no $ or *) by appending its checksum."""
    checksum = 0
    for char in body:
        checksum ^= ord(char)
    return f"${body}*{checksum:02X}"


def test_validate_accepts_canonical_sentence() -> None:
    """A known-good GGA parses into its talker, type, and fields."""
    parsed = validate(CANONICAL_GGA)
    assert parsed is not None
    assert parsed.talker == "GP"
    assert parsed.sentence == "GGA"
    assert parsed.fields[0] == "123519"
    assert parsed.raw == CANONICAL_GGA


def test_validate_accepts_bytes_and_strips_crlf() -> None:
    """The reader works in bytes; a trailing CR/LF must be tolerated."""
    parsed = validate((CANONICAL_GGA + "\r\n").encode("ascii"))
    assert parsed is not None
    assert parsed.sentence == "GGA"
    assert parsed.raw == CANONICAL_GGA  # CR/LF stripped from raw


def test_validate_rejects_bad_checksum() -> None:
    """A sentence whose checksum does not match is rejected."""
    assert validate("$GPGGA,123519,4807.038,N*00") is None


def test_validate_rejects_missing_framing() -> None:
    """No leading '$' or no '*' means it is not a usable sentence."""
    assert validate("GPGGA,123519*47") is None
    assert validate("$GPGGA,123519") is None


def test_validate_rejects_non_ascii() -> None:
    """NMEA is ASCII-only; non-ASCII bytes are rejected, not mangled."""
    assert validate(b"$GPGGA,\xff\xfe*47") is None


def test_validate_rejects_overlong_input() -> None:
    """Runaway input (e.g. a binary frame) is bounded and rejected."""
    assert validate("$" + "A" * 300 + "*00") is None


def test_with_checksum_roundtrips() -> None:
    """Our helper produces sentences the validator accepts."""
    parsed = validate(_with_checksum("GNRMC,084,A"))
    assert parsed is not None
    assert parsed.talker == "GN"
    assert parsed.sentence == "RMC"


def _parsed(talker: str, sentence: str) -> ParsedSentence:
    return ParsedSentence(talker=talker, sentence=sentence, fields=(), raw="")


def test_filter_allows_listed_talker_and_sentence() -> None:
    """A sentence on both allow-lists passes."""
    assert passes_filter(
        _parsed("GN", "GGA"), allow_talkers=["GN", "GP"], allow_sentences=["GGA", "RMC"]
    )


def test_filter_rejects_unlisted() -> None:
    """A talker or sentence not on a non-empty allow-list is rejected."""
    assert not passes_filter(_parsed("GL", "GGA"), allow_talkers=["GN"], allow_sentences=[])
    assert not passes_filter(_parsed("GN", "VTG"), allow_talkers=[], allow_sentences=["GGA"])


def test_filter_empty_lists_allow_anything() -> None:
    """Empty allow-lists mean 'allow all' for that dimension."""
    assert passes_filter(_parsed("XX", "ZZZ"), allow_talkers=[], allow_sentences=[])
