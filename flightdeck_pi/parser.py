"""Pure NMEA 0183 sentence validation and filtering.

Threading role: NONE — every function here is pure (no I/O, no globals, no
shared state). That is deliberate: a parser bug can never deadlock a queue or
starve a thread, and the functions are safe to call from any thread.

A valid NMEA sentence looks like::

    $GNGGA,123519.00,4807.038,N,01131.000,E,1,08,0.9,545.4,M,...*47\\r\\n
    ^ start                                                      ^^ checksum

We validate the framing and the XOR checksum, then split the comma-separated
fields. Anything malformed returns ``None`` rather than raising — callers treat
``None`` as "not a usable sentence" and move on.

Failure modes: returns ``None`` (never raises) for any malformed input.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass

# NMEA sentences are ASCII and short. We bound the length to reject runaway
# input (e.g. a binary stream that happens to contain a '$').
_MAX_SENTENCE_LEN = 256


@dataclass(frozen=True)
class ParsedSentence:
    """One validated NMEA sentence, split into its parts.

    Attributes:
        talker: The 2-character talker ID, e.g. "GN", "GP" (upper-cased).
        sentence: The 3-character sentence type, e.g. "GGA", "RMC".
        fields: The comma-separated data fields *after* the address field.
        raw: The original sentence text without the trailing CR/LF.
    """

    talker: str
    sentence: str
    fields: tuple[str, ...]
    raw: str


def validate(line: bytes | str) -> ParsedSentence | None:
    """Validate framing + checksum and split an NMEA sentence.

    Why bytes *or* str: the serial reader works in bytes, but tests and other
    callers find str convenient. We normalise to str here.

    Returns the parsed sentence, or ``None`` if anything is wrong (bad framing,
    bad checksum, non-ASCII, wrong length, or a malformed address field).
    """
    text = _to_ascii(line)
    if text is None:
        return None

    # Strip a single trailing CR/LF pair if present; reject internal junk later.
    text = text.rstrip("\r\n")
    if not 1 <= len(text) <= _MAX_SENTENCE_LEN:
        return None

    # Framing: must start with '$' and contain a '*' before the checksum.
    if not text.startswith("$") or "*" not in text:
        return None

    body, _, checksum_hex = text[1:].partition("*")
    if not _checksum_ok(body, checksum_hex):
        return None

    # The address field is the first comma-separated token, e.g. "GNGGA".
    address, _, remainder = body.partition(",")
    if len(address) != 5:
        # Standard addresses are talker(2) + type(3). We do not handle
        # proprietary "$P..." sentences; they are simply not usable here.
        return None

    fields = tuple(remainder.split(",")) if remainder else ()
    return ParsedSentence(
        talker=address[:2].upper(),
        sentence=address[2:].upper(),
        fields=fields,
        raw=text,
    )


def passes_filter(
    parsed: ParsedSentence,
    *,
    allow_talkers: Iterable[str],
    allow_sentences: Iterable[str],
) -> bool:
    """Return True if this sentence should be rebroadcast.

    An empty allow-list means "allow any" for that dimension. Both the talker
    and the sentence type must be allowed when their lists are non-empty.
    """
    talkers = {t.upper() for t in allow_talkers}
    sentences = {s.upper() for s in allow_sentences}
    if talkers and parsed.talker not in talkers:
        return False
    return not (sentences and parsed.sentence not in sentences)


def _to_ascii(line: bytes | str) -> str | None:
    """Decode to ASCII, or return None if the input is not valid ASCII.

    NMEA is ASCII by spec; rejecting non-ASCII avoids silently mangling a
    binary frame that happened to contain a '$'.
    """
    if isinstance(line, bytes):
        try:
            return line.decode("ascii")
        except UnicodeDecodeError:
            return None
    # A str may still contain non-ASCII characters; reject those too.
    return line if line.isascii() else None


def _checksum_ok(body: str, checksum_hex: str) -> bool:
    """Verify the NMEA checksum: XOR of every char in ``body`` == ``checksum_hex``.

    ``checksum_hex`` is the two hex digits that followed the '*'.
    """
    if len(checksum_hex) != 2:
        return False
    try:
        expected = int(checksum_hex, 16)
    except ValueError:
        return False

    actual = 0
    for char in body:
        actual ^= ord(char)
    return actual == expected
