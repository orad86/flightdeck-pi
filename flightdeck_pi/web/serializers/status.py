"""The top-level ``/ws`` / ``/api/status`` telemetry payload and its recording block.

Threading role: none; pure functions over a ``StateSnapshot``. Assembles the
per-area blocks from the sibling modules.
"""

from __future__ import annotations

import time
from typing import Any

from flightdeck_pi.app_state import (
    LoggingStatus,
    StateSnapshot,
)
from flightdeck_pi.navigation import (
    CdiTuning,
)
from flightdeck_pi.web.serializers.common import fresh
from flightdeck_pi.web.serializers.modes import mode_payload
from flightdeck_pi.web.serializers.nav import DEFAULT_CDI_TUNING, fd_payload, nav_payload
from flightdeck_pi.web.serializers.sensors import aircraft_payload, imu_payload

# Human-readable labels for the GGA fix-quality indicator (0-8).
FIX_QUALITY_LABELS = {
    0: "No fix",
    1: "GPS",
    2: "DGPS",
    3: "PPS",
    4: "RTK Fixed",
    5: "RTK Float",
    6: "Estimated",
    7: "Manual",
    8: "Simulated",
}


def logging_payload(logging: LoggingStatus) -> dict[str, Any]:
    return {
        "device": logging.device,
        "enabled": logging.enabled,
        "recording": logging.enabled,
        "fileName": logging.file_name,
        "bytesLogged": logging.bytes_logged,
        "lastWriteUtc": logging.last_write_utc,
        "writeFailing": logging.write_failing,
        "fellBackToInternal": logging.fell_back_to_internal,
        "linesLost": logging.lines_lost,
        "imuLogMode": logging.imu_log_mode,
    }


def status_payload(
    snapshot: StateSnapshot,
    *,
    heading_offset_deg: float = 0.0,
    now_monotonic: float | None = None,
    gps_stale_s: float = 5.0,
    imu_stale_s: float = 5.0,
    adsb_stale_s: float = 5.0,
    cdi_tuning: CdiTuning = DEFAULT_CDI_TUNING,
) -> dict[str, Any]:
    """Serialise a snapshot to the camelCase shape the frontend expects.

    Per-sensor ``connection`` flags are derived from data freshness, not just
    port state: GPS = port open AND recent bytes; IMU = recent valid $PCHRA;
    ADS-B = recent successful dump1090 poll. The frontend shows/hides each
    sensor tile from these flags. ``now_monotonic`` defaults to the current
    monotonic clock; tests inject it for determinism.
    """
    now = time.monotonic() if now_monotonic is None else now_monotonic
    gnss = snapshot.gnss
    broadcast = snapshot.broadcast
    serial = snapshot.serial
    imu = snapshot.imu

    gps_connected = serial.connected and fresh(serial.last_rx_monotonic, now, gps_stale_s)
    imu_connected = fresh(snapshot.imu_last_rx_monotonic, now, imu_stale_s)
    adsb_connected = fresh(snapshot.adsb_last_rx_monotonic, now, adsb_stale_s)

    # Build the imu + nav blocks once: both feed the top-level telemetry AND the
    # flight-director command law (fd block), so we compute them here to avoid a
    # second compute_nav pass.
    imu_block = (
        imu_payload(snapshot, heading_offset_deg, now, imu_stale_s)
        if (imu_connected and imu.roll_deg is not None)
        else None
    )
    nav_block = nav_payload(snapshot, cdi_tuning)

    return {
        "connection": {
            "gps": gps_connected,
            "imu": imu_connected,
            "adsb": adsb_connected,
        },
        "status": {
            "timeUtc": gnss.time_utc,
            "hasFix": gnss.has_fix,
            "fixQuality": FIX_QUALITY_LABELS.get(gnss.fix_quality, "Unknown"),
            "latitude": gnss.latitude,
            "longitude": gnss.longitude,
            "elevationM": gnss.elevation_m,
            "groundSpeedKn": gnss.ground_speed_kn,
            "courseDeg": gnss.course_deg,
            "pdop": gnss.pdop,
            "satsInUse": gnss.sats_in_use,
            "satsTracked": gnss.sats_tracked,
        },
        "logging": logging_payload(snapshot.logging),
        "broadcast": {
            "clients": broadcast.clients,
            "sentencesSent": broadcast.sentences_sent,
            "dropped": broadcast.dropped,
        },
        "serial": {
            "connected": serial.connected,
            "bytesIn": serial.bytes_in,
            "sentencesValid": serial.sentences_valid,
            "sentencesInvalid": serial.sentences_invalid,
            "reconnects": serial.reconnects,
        },
        # imu is null unless the IMU is currently connected (recent valid $PCHRA);
        # the frontend hides the IMU tile when this is null. When GPS-aided fusion
        # is running (ADR-0008) the angles come from the fused AhrsState and carry
        # a fusionMode pill; otherwise they pass through the raw UM7 (mode UNAIDED).
        "imu": imu_block,
        # adsb traffic for the TCAS-style map layer; aircraft is [] when no
        # targets, and the tile is hidden unless connection.adsb is true.
        "adsb": {
            "aircraft": [aircraft_payload(a) for a in snapshot.adsb.aircraft],
        },
        # Active-flight-plan guidance for the PFD needles + map route; null when no
        # route is active (same null-means-hidden convention as imu).
        "nav": nav_block,
        # Flight-director command bars (ADR-0028): advisory single-cue V-bar guidance
        # the pilot hand-flies. valid=false ⇒ the PFD hides the bar (FD off / no attitude).
        "fd": fd_payload(snapshot, imu_block, nav_block),
        # Standard climb/descent rates the VNAV path is built from (ADR-0017); the
        # FPL pane reads + edits these.
        "vProfile": {
            "descentAngleDeg": snapshot.vprofile.descent_angle_deg,
            "climbRateFpm": snapshot.vprofile.climb_rate_fpm,
        },
        # Operating mode (live/simulator/playback) + the active mode's live readout
        # (sim aircraft / playback transport); both null in Live (ADR-0014).
        "mode": mode_payload(snapshot.mode),
        # Mode-control selects (the ALT SEL / heading / course "bugs"). Server-
        # authoritative so every client sets the same references; null = unset.
        "selects": {
            "altFt": snapshot.selected_alt_ft,
            "hdgDeg": snapshot.selected_hdg_deg,
            "crsDeg": snapshot.selected_crs_deg,
            "vnavOn": snapshot.vnav_enabled,
            # Flight-director mode-control state (ADR-0028); the mode panel
            # both read these back to highlight the active modes.
            "fdOn": snapshot.fd_on,
            "lateralMode": snapshot.fd_lateral,
            "verticalMode": snapshot.fd_vertical,
            "vsFpm": snapshot.selected_vs_fpm,
        },
    }
