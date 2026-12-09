"""IMU and ADS-B traffic blocks of the telemetry.

Threading role: none; pure functions over frozen ``state.sensors`` values.
"""

from __future__ import annotations

from typing import Any

from flightdeck_pi.adsb_model import Aircraft
from flightdeck_pi.app_state import (
    StateSnapshot,
)
from flightdeck_pi.web.serializers.common import fresh

_MPS_TO_FPM = 196.8503937  # 1 m/s = 196.85 ft/min, for the advisory vertical speed


def imu_payload(
    snapshot: StateSnapshot, heading_offset_deg: float, now: float, imu_stale_s: float
) -> dict[str, Any]:
    """Build the IMU/attitude block, preferring the fused AhrsState when fresh.

    Falls back to the raw UM7 ``ImuState`` (mode UNAIDED) when GPS-aided fusion is
    disabled or has gone stale, so the horizon always shows something truthful.
    ``heading_offset_deg`` (a magnetic mounting correction) is applied only to
    magnetic headings — never to the GPS-true fused heading.
    """
    imu = snapshot.imu
    ahrs = snapshot.ahrs
    if fresh(snapshot.ahrs_last_rx_monotonic, now, imu_stale_s):
        mag = ahrs.mag_heading_deg
        heading = ahrs.heading_deg + (0.0 if ahrs.heading_is_true else heading_offset_deg)
        vspeed = ahrs.vertical_speed_mps
        return {
            "rollDeg": ahrs.roll_deg,
            "pitchDeg": ahrs.pitch_deg,
            "headingDeg": heading % 360,
            "headingIsTrue": ahrs.heading_is_true,
            "magHeadingDeg": (mag + heading_offset_deg) % 360 if mag is not None else None,
            "gpsTrackDeg": ahrs.gps_track_deg,
            "verticalSpeedFpm": vspeed * _MPS_TO_FPM if vspeed is not None else None,
            "flightPathDeg": ahrs.flight_path_deg,
            "fusionMode": ahrs.mode.value,
            "synthetic": False,
        }
    # Unaided fallback: raw UM7 magnetic heading + the static mounting offset.
    mag_heading = (
        (imu.heading_deg + heading_offset_deg) % 360 if imu.heading_deg is not None else None
    )
    # Synthetic (GPS-derived) attitude during playback of a GPS-only recording is a
    # coordinated-turn estimate, not a measured one — flag it so the PFD labels it.
    synthetic = imu.source == "synthetic"
    return {
        "rollDeg": imu.roll_deg,
        "pitchDeg": imu.pitch_deg,
        "headingDeg": mag_heading,
        "headingIsTrue": False,
        "magHeadingDeg": mag_heading,
        "gpsTrackDeg": None,
        "verticalSpeedFpm": None,
        "flightPathDeg": None,
        "fusionMode": "SYNTHETIC" if synthetic else "UNAIDED",
        "synthetic": synthetic,
    }


def aircraft_payload(aircraft: Aircraft) -> dict[str, Any]:
    """One ADS-B target in the camelCase shape the traffic layer renders."""
    return {
        "hex": aircraft.hex,
        "flight": aircraft.flight,
        "lat": aircraft.lat,
        "lon": aircraft.lon,
        "altFt": aircraft.alt_ft,
        "gsKn": aircraft.gs_kn,
        "trackDeg": aircraft.track_deg,
        "vertRateFpm": aircraft.vert_rate_fpm,
        "squawk": aircraft.squawk,
        "seenS": aircraft.seen_s,
    }
