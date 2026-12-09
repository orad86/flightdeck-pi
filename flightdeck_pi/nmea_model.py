"""Pure GNSS state derivation from parsed NMEA sentences.

Threading role: NONE — pure functions and an immutable state object. Given the
current :class:`GnssState` and a :class:`~flightdeck_pi.parser.ParsedSentence`,
:func:`apply_sentence` returns the *next* state. No I/O, no globals.

This module knows how to read the handful of sentence types the UI cares about:

    GGA  fix quality, position, altitude, satellites in use, UTC time
    GSA  PDOP (and fix type)
    GSV  satellites in view (per constellation/talker)
    RMC  UTC time, position, valid/void status, ground speed, course
    VTG  ground speed (knots) and course over ground (degrees true)

Keeping derivation pure means the whole "what does the receiver currently say?"
question is unit-testable without threads or hardware. The stateful, locked
holder is :class:`~flightdeck_pi.app_state.AppState`, which wraps a GnssState.

Failure mode: malformed or missing fields are ignored (the prior value is kept);
nothing here raises on bad data.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field, replace
from typing import TypeVar

from flightdeck_pi.parser import ParsedSentence

_T = TypeVar("_T")


@dataclass(frozen=True)
class GnssState:
    """An immutable snapshot of what the receiver currently reports.

    Field names mirror the values shown in the UI. ``None`` means "unknown yet".
    ``sats_in_view`` is keyed by talker (e.g. "GP", "GL") because each
    constellation reports its in-view count separately; ``sats_tracked`` sums
    them.
    """

    time_utc: str | None = None  # "HH:MM:SS"
    has_fix: bool = False
    fix_quality: int = 0  # GGA quality indicator, 0 = no fix
    latitude: float | None = None  # decimal degrees, +N / -S
    longitude: float | None = None  # decimal degrees, +E / -W
    elevation_m: float | None = None  # metres above mean sea level
    ground_speed_kn: float | None = None  # speed over ground, knots (RMC/VTG)
    course_deg: float | None = None  # course over ground, degrees true (RMC/VTG)
    pdop: float | None = None
    sats_in_use: int = 0
    sats_in_view: dict[str, int] = field(default_factory=dict)

    @property
    def sats_tracked(self) -> int:
        """Total satellites in view across all constellations."""
        return sum(self.sats_in_view.values())


def apply_sentence(state: GnssState, parsed: ParsedSentence) -> GnssState:
    """Return the next GnssState after folding in one parsed sentence.

    Unrecognised sentence types return ``state`` unchanged, so callers can pass
    every sentence without filtering first.
    """
    if parsed.sentence == "GGA":
        return _apply_gga(state, parsed.fields)
    if parsed.sentence == "GSA":
        return _apply_gsa(state, parsed.fields)
    if parsed.sentence == "GSV":
        return _apply_gsv(state, parsed.talker, parsed.fields)
    if parsed.sentence == "RMC":
        return _apply_rmc(state, parsed.fields)
    if parsed.sentence == "VTG":
        return _apply_vtg(state, parsed.fields)
    return state


def _apply_gga(state: GnssState, fields: tuple[str, ...]) -> GnssState:
    """GGA: fix quality, position, satellites in use, altitude, UTC time."""
    quality = _parse_int(_get(fields, 5)) or 0
    return replace(
        state,
        time_utc=_coalesce(_parse_utc_time(_get(fields, 0)), state.time_utc),
        fix_quality=quality,
        has_fix=quality > 0,
        latitude=_coalesce(_parse_lat(_get(fields, 1), _get(fields, 2)), state.latitude),
        longitude=_coalesce(_parse_lon(_get(fields, 3), _get(fields, 4)), state.longitude),
        sats_in_use=_parse_int(_get(fields, 6)) or 0,
        elevation_m=_coalesce(_parse_float(_get(fields, 8)), state.elevation_m),
    )


def _apply_gsa(state: GnssState, fields: tuple[str, ...]) -> GnssState:
    """GSA: PDOP lives in field 14 (HDOP 15, VDOP 16)."""
    return replace(state, pdop=_coalesce(_parse_float(_get(fields, 14)), state.pdop))


def _apply_gsv(state: GnssState, talker: str, fields: tuple[str, ...]) -> GnssState:
    """GSV: total-in-view for this talker is field 2.

    Each talker (GP, GL, GA, …) reports independently, so we store the count
    per talker and let ``sats_tracked`` sum them.
    """
    in_view = _parse_int(_get(fields, 2))
    if in_view is None:
        return state
    updated = dict(state.sats_in_view)  # copy — never mutate the old state
    updated[talker] = in_view
    return replace(state, sats_in_view=updated)


def _apply_rmc(state: GnssState, fields: tuple[str, ...]) -> GnssState:
    """RMC: UTC time, position, A(ctive)/V(oid) flag, ground speed, course.

    Field 6 is speed over ground (knots), field 7 is course over ground
    (degrees true). Both are GNSS-derived (not pitot airspeed / magnetic
    heading); ``_coalesce`` keeps the last good value when a field is blank.
    """
    status = _get(fields, 1).upper()
    return replace(
        state,
        time_utc=_coalesce(_parse_utc_time(_get(fields, 0)), state.time_utc),
        has_fix=state.has_fix or status == "A",
        latitude=_coalesce(_parse_lat(_get(fields, 2), _get(fields, 3)), state.latitude),
        longitude=_coalesce(_parse_lon(_get(fields, 4), _get(fields, 5)), state.longitude),
        ground_speed_kn=_coalesce(_parse_float(_get(fields, 6)), state.ground_speed_kn),
        course_deg=_coalesce(_parse_float(_get(fields, 7)), state.course_deg),
    )


def _apply_vtg(state: GnssState, fields: tuple[str, ...]) -> GnssState:
    """VTG: the dedicated track/speed sentence.

    Field 0 is course over ground (degrees true), field 4 is speed over ground
    (knots). VTG is emitted by the ZED-F9P alongside RMC; either may update
    these values.
    """
    return replace(
        state,
        course_deg=_coalesce(_parse_float(_get(fields, 0)), state.course_deg),
        ground_speed_kn=_coalesce(_parse_float(_get(fields, 4)), state.ground_speed_kn),
    )


# --------------------------------------------------------------------------- #
# Small field parsers. Each returns None on missing/garbage input.            #
# --------------------------------------------------------------------------- #


def _get(fields: tuple[str, ...], index: int) -> str:
    """Return ``fields[index]`` or "" if the sentence was shorter than expected."""
    return fields[index] if index < len(fields) else ""


def _coalesce(new: _T | None, old: _T) -> _T:
    """Return ``new`` when it parsed to a value, otherwise keep ``old``.

    Using an explicit None check (not ``new or old``) matters: a valid 0.0
    coordinate or elevation is falsy but must not be discarded.
    """
    return new if new is not None else old


def _parse_int(value: str) -> int | None:
    try:
        return int(value)
    except ValueError:
        return None


def _parse_float(value: str) -> float | None:
    """A finite float, or None. ``float()`` accepts "nan" and "inf", which a damaged
    or spoofed sentence can carry; they must never reach the UI (a NaN breaks the
    browser's JSON parse) or the navigation maths."""
    try:
        number = float(value)
    except ValueError:
        return None
    return number if math.isfinite(number) else None


def _parse_utc_time(value: str) -> str | None:
    """ "123519.00" -> "12:35:19" (UTC). Returns None if not parseable."""
    if len(value) < 6 or not value[:6].isdigit():
        return None
    return f"{value[0:2]}:{value[2:4]}:{value[4:6]}"


def _parse_lat(value: str, hemisphere: str) -> float | None:
    """Latitude "ddmm.mmmm" + N/S -> signed decimal degrees."""
    return _parse_coordinate(value, hemisphere, degree_digits=2, negative="S")


def _parse_lon(value: str, hemisphere: str) -> float | None:
    """Longitude "dddmm.mmmm" + E/W -> signed decimal degrees."""
    return _parse_coordinate(value, hemisphere, degree_digits=3, negative="W")


def _parse_coordinate(
    value: str,
    hemisphere: str,
    *,
    degree_digits: int,
    negative: str,
) -> float | None:
    """Convert an NMEA "degrees + decimal minutes" coordinate to decimal degrees.

    NMEA packs the value as DDMM.mmmm (lat) or DDDMM.mmmm (lon): the leading
    ``degree_digits`` are whole degrees, the rest are decimal minutes. So
    decimal degrees = degrees + minutes / 60, negated for the S/W hemisphere.
    """
    ddmm = _parse_float(value)  # the whole packed number, e.g. 4807.038
    if ddmm is None or len(value) < degree_digits:
        return None
    degrees = _parse_int(value[:degree_digits])
    if degrees is None:
        return None
    minutes = ddmm - degrees * 100  # strip the degree digits, leaving mm.mmmm
    decimal_degrees = degrees + minutes / 60.0
    if hemisphere.upper() == negative:
        return -decimal_degrees
    return decimal_degrees
