"""Pure IMU state model for the RSX-UM7.

Threading role: none — pure functions, no I/O, no globals. Called by
ImuSerialReader to fold $PCHRA (attitude) and $PCHRR (body rates) into state.

$PCHRA sentence format (Redshift Labs UM7 firmware, confirmed from hardware):
    $PCHRA,<time_s>,<roll_deg>,<pitch_deg>,<mag_heading_deg>,*<XOR_checksum>
    Example: $PCHRA,10233.195,0.08,0.60,142.94,*5E

Field notes:
  - time_s: seconds since device power-on (timer, not wall time)
  - roll_deg: positive = right wing down
  - pitch_deg: positive = nose up
  - mag_heading_deg: magnetic heading 0-360 (no declination applied)
  - There is NO true heading field in this sentence

The same UM7 stream also carries $PCHRR (body gyro rates, two triples — see
``parse_pchrr``) and $PCHRS,<idx> sensor packets (idx 0 = gyro, 1 = accel in g,
2 = mag). Only $PCHRA and $PCHRR are parsed here; all are logged raw regardless.

The XOR checksum covers everything between '$' and '*', INCLUDING the
trailing comma before '*'. This is standard NMEA XOR behaviour.
"""

from __future__ import annotations

import math
from dataclasses import dataclass


@dataclass(frozen=True)
class ImuState:
    """Orientation angles from the RSX-UM7.

    All fields are None until the first $PCHRA sentence arrives.
    ``heading_deg`` is the magnetic heading — no declination correction.
    """

    heading_deg: float | None = None  # magnetic heading (degrees, 0-360)
    roll_deg: float | None = None  # roll angle (degrees, + = right wing down)
    pitch_deg: float | None = None  # pitch angle (degrees, + = nose up)
    # Where the attitude came from: "imu" for a real $PCHRA from the UM7, "synthetic"
    # for attitude *derived from GPS* during playback of a GPS-only recording (ADR-0031).
    # The UI labels a synthetic horizon so it is never mistaken for a measured one.
    source: str = "imu"


def apply_pchra(state: ImuState, line: str) -> ImuState:
    """Parse one $PCHRA sentence and return an updated ImuState.

    Returns *state* unchanged on any error (bad checksum, missing fields,
    non-numeric values) so the caller never needs to guard against exceptions.
    """
    if not line.startswith("$PCHRA"):
        return state

    # Partition at '*' to separate body from checksum.
    after_dollar = line[1:]
    body, sep, cs_field = after_dollar.partition("*")
    if not sep:
        return state  # no checksum delimiter

    if not _checksum_ok(body, cs_field.strip()):
        return state

    # Fields: ['PCHRA', time_s, roll_deg, pitch_deg, mag_heading_deg, '']
    parts = body.split(",")
    if len(parts) < 5:
        return state

    try:
        # Normalize heading to [0, 360) — the UM7 can emit negative yaw values
        # (e.g. -10° instead of 350°) which are correct but confusing on the display.
        raw_hdg = _finite(parts[4])
        heading = raw_hdg % 360
        return ImuState(
            heading_deg=heading,
            roll_deg=_finite(parts[2]),
            pitch_deg=_finite(parts[3]),
        )
    except (ValueError, IndexError):
        return state


@dataclass(frozen=True)
class ImuRates:
    """Body angular rates from the RSX-UM7 (degrees/second)."""

    p_dps: float  # roll rate  (gyro x)
    q_dps: float  # pitch rate (gyro y)
    r_dps: float  # yaw rate   (gyro z)


def parse_pchrr(line: str) -> ImuRates | None:
    """Parse one $PCHRR (body rate) sentence into ``ImuRates``, or None on failure.

    Layout **confirmed against a real RSX-UM7 capture** (ADR-0008 Phase 0). The
    sentence carries *two* gyro triples after the timestamp:
        $PCHRR,<time_s>,<proc_x>,<proc_y>,<proc_z>,<raw_x>,<raw_y>,<raw_z>,*<XOR>
    The first (processed) triple reads a constant ``0.00`` in the reference
    firmware — it is not populated — so we use the **second (raw) gyro triple**
    (deg/s), which carries the live body rates (±55°/s seen in turns). The raw
    gyro has a small bias (~0.2-0.5°/s); the fusion's complementary correction
    toward the UM7 attitude during calm flight washes that out (ADR-0008).

    Returns None (never raises) on a bad checksum, missing fields, or non-numeric
    values, so the caller can simply skip the sample. Gyro rates only drive the
    *display* fusion; they are never on the recording path.
    """
    if not line.startswith("$PCHRR"):
        return None
    body, sep, cs_field = line[1:].partition("*")
    if not sep or not _checksum_ok(body, cs_field.strip()):
        return None
    # parts: ['PCHRR', time, proc_x, proc_y, proc_z, raw_x, raw_y, raw_z, '']
    parts = body.split(",")
    if len(parts) < 8:
        return None
    try:
        return ImuRates(p_dps=_finite(parts[5]), q_dps=_finite(parts[6]), r_dps=_finite(parts[7]))
    except (ValueError, IndexError):
        return None


def parse_pchrs(line: str) -> tuple[int, float, float, float] | None:
    """Parse one $PCHRS sensor packet into ``(index, x, y, z)``, or None on failure.

    Layout confirmed from a real RSX-UM7 capture:
        $PCHRS,<index>,<time_s>,<x>,<y>,<z>,*<XOR>
    where ``index`` selects the sensor: 0 = gyro (deg/s), 1 = accelerometer (g,
    body x-fwd/y-right/z-down, ~-1 on z at rest), 2 = magnetometer. The fusion
    uses index 1 (accel) for GPS-aided gravity recovery (ADR-0008 Strategy A).
    Returns None (never raises) on a bad checksum, missing fields, or non-numeric
    values. Like all $PCHR parsing this drives the display only, never logging.
    """
    if not line.startswith("$PCHRS"):
        return None
    body, sep, cs_field = line[1:].partition("*")
    if not sep or not _checksum_ok(body, cs_field.strip()):
        return None
    # parts: ['PCHRS', index, time_s, x, y, z, '']
    parts = body.split(",")
    if len(parts) < 6:
        return None
    try:
        return (int(parts[1]), _finite(parts[3]), _finite(parts[4]), _finite(parts[5]))
    except (ValueError, IndexError):
        return None


def _finite(text: str) -> float:
    """``float(text)``, but "nan"/"inf" raise ValueError like any other bad number,
    so a corrupt sentence is skipped instead of poisoning the display."""
    number = float(text)
    if not math.isfinite(number):
        raise ValueError(f"non-finite number: {text!r}")
    return number


def _checksum_ok(body: str, checksum_hex: str) -> bool:
    """Return True if XOR of all bytes in *body* equals *checksum_hex*."""
    if not checksum_hex:
        return False
    try:
        expected = int(checksum_hex[:2], 16)
    except ValueError:
        return False
    actual = 0
    for ch in body:
        actual ^= ord(ch)
    return actual == expected
