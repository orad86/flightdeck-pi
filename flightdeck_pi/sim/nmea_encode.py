"""Encode a :class:`SimState` into NMEA + $PCHRA sentences (ADR-0015).

Threading role: none — pure functions. These are the repo's first NMEA *encoders*
(everything else only parses). Each is the exact inverse of the matching field
reader in :mod:`flightdeck_pi.nmea_model` / :mod:`flightdeck_pi.imu_model`, so
a sentence encoded here parses straight back into the expected state — the
round-trip is pinned by tests. The XOR checksum matches
:func:`flightdeck_pi.parser.validate`.

GGA carries ``fix_quality = 8`` ("Simulated"), so the UI's fix badge reads
honestly rather than impersonating a real GPS fix.
"""

from __future__ import annotations

from datetime import datetime

from flightdeck_pi.sim.kinematics import SimState

# Conversions used by the encoders.
_M_PER_FT = 0.3048
_KMH_PER_KN = 1.852

# A simulated fix advertises GGA quality 8 ("Simulated"); see _FIX_QUALITY_LABELS
# in the web layer. Fixed, plausible DOP/sat values keep the status readout sane.
_SIM_FIX_QUALITY = 8
_SIM_SATS = 12
_SIM_HDOP = 0.8
_SIM_PDOP = 1.2
_SIM_VDOP = 0.9


def _checksum(body: str) -> str:
    """Two-hex-digit XOR of every character in ``body`` (NMEA convention)."""
    cs = 0
    for ch in body:
        cs ^= ord(ch)
    return f"{cs:02X}"


def _compose(body: str) -> bytes:
    """Wrap an address+fields body as a full ``$...*CS`` sentence (ASCII bytes)."""
    return f"${body}*{_checksum(body)}".encode("ascii")


def _format_lat(deg: float) -> tuple[str, str]:
    """Decimal degrees → ("ddmm.mmmm", "N"|"S"), the inverse of ``_parse_lat``."""
    hemi = "N" if deg >= 0 else "S"
    a = abs(deg)
    whole = int(a)
    minutes = (a - whole) * 60.0
    return f"{whole:02d}{minutes:07.4f}", hemi


def _format_lon(deg: float) -> tuple[str, str]:
    """Decimal degrees → ("dddmm.mmmm", "E"|"W"), the inverse of ``_parse_lon``."""
    hemi = "E" if deg >= 0 else "W"
    a = abs(deg)
    whole = int(a)
    minutes = (a - whole) * 60.0
    return f"{whole:03d}{minutes:07.4f}", hemi


def encode_gga(state: SimState, *, utc: datetime) -> bytes:
    """GGA: UTC, position, fix quality (8 = simulated), sats, altitude (metres)."""
    lat, ns = _format_lat(state.lat)
    lon, ew = _format_lon(state.lon)
    alt_m = state.alt_ft * _M_PER_FT
    body = (
        f"GPGGA,{utc:%H%M%S}.00,{lat},{ns},{lon},{ew},"
        f"{_SIM_FIX_QUALITY},{_SIM_SATS:02d},{_SIM_HDOP:.1f},{alt_m:.1f},M,0.0,M,,"
    )
    return _compose(body)


def encode_rmc(state: SimState, *, utc: datetime) -> bytes:
    """RMC: UTC, A(ctive) status, position, ground speed, course-over-ground."""
    lat, ns = _format_lat(state.lat)
    lon, ew = _format_lon(state.lon)
    body = (
        f"GPRMC,{utc:%H%M%S}.00,A,{lat},{ns},{lon},{ew},"
        f"{state.ground_speed_kn:.1f},{state.track_deg:.1f},{utc:%d%m%y},,"
    )
    return _compose(body)


def encode_vtg(state: SimState) -> bytes:
    """VTG: course-over-ground (true) and ground speed (knots + km/h)."""
    kmh = state.ground_speed_kn * _KMH_PER_KN
    body = f"GPVTG,{state.track_deg:.1f},T,,M,{state.ground_speed_kn:.1f},N,{kmh:.1f},K"
    return _compose(body)


def encode_gsa() -> bytes:
    """GSA: a fixed 3D fix with plausible PDOP/HDOP/VDOP (field 14 = PDOP)."""
    sats = ["01", "02", "03", "04"] + [""] * 8  # 12 sat slots (fields 2-13)
    body = "GPGSA,A,3," + ",".join(sats) + f",{_SIM_PDOP:.1f},{_SIM_HDOP:.1f},{_SIM_VDOP:.1f}"
    return _compose(body)


def encode_gsv() -> bytes:
    """GSV: a minimal one-message report whose field 2 carries sats-in-view."""
    return _compose(f"GPGSV,1,1,{_SIM_SATS:02d}")


def encode_pchra(state: SimState, *, time_s: float) -> bytes:
    """$PCHRA: roll(=bank), pitch, magnetic heading — the inverse of ``apply_pchra``.

    The trailing comma before ``*`` is part of the body the UM7 checksum covers.
    """
    body = f"PCHRA,{time_s:.3f},{state.bank_deg:.2f},{state.pitch_deg:.2f},{state.heading_deg:.2f},"
    return _compose(body)


def gnss_sentences(state: SimState, *, utc: datetime) -> list[bytes]:
    """The per-tick GNSS bundle (GGA/RMC/VTG/GSA/GSV) a real receiver emits."""
    return [
        encode_gga(state, utc=utc),
        encode_rmc(state, utc=utc),
        encode_vtg(state),
        encode_gsa(),
        encode_gsv(),
    ]
