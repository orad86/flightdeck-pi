"""Sensor store: IMU attitude, fused AHRS and ADS-B traffic (display-only, ADR-0007).

Written by the IMU reader, the playback engine (synthetic attitude) and the
ADS-B poller. Each ``*_last_rx`` timestamp drives that sensor's "connected"
flag in the UI, so a silent sensor reads as disconnected.
"""

from __future__ import annotations

import threading

from flightdeck_pi.adsb_model import AdsbState, Aircraft
from flightdeck_pi.ahrs_fusion import AhrsState
from flightdeck_pi.imu_model import ImuState
from flightdeck_pi.imu_model import apply_pchra as parse_and_apply_pchra


class SensorStore:
    """The optional sensors. None of this ever affects logging or broadcast."""

    def __init__(self, lock: threading.Lock) -> None:
        self._lock = lock
        self.imu = ImuState()
        self.imu_last_rx: float | None = None  # monotonic ts of last valid $PCHRA
        self.ahrs = AhrsState()  # GPS-aided fused attitude (ADR-0008)
        self.ahrs_last_rx: float | None = None  # monotonic ts of last fusion step
        self.adsb = AdsbState()
        self.adsb_last_rx: float | None = None  # monotonic ts of last good dump1090 poll

    def apply_pchra(self, line: str, *, ts_monotonic: float | None = None) -> None:
        """Fold a $PCHRA sentence into the running IMU state.

        The parser returns the *same* object on any parse failure and a fresh
        ``ImuState`` on success, so identity tells us whether the sentence was
        valid. Only a valid sentence stamps ``ts_monotonic``, so a silent or
        garbage stream correctly reads as disconnected.
        """
        with self._lock:
            updated = parse_and_apply_pchra(self.imu, line)
            if updated is not self.imu:
                self.imu = updated
                if ts_monotonic is not None:
                    self.imu_last_rx = ts_monotonic

    def apply_synthetic_attitude(
        self,
        *,
        heading_deg: float,
        roll_deg: float,
        pitch_deg: float,
        ts_monotonic: float,
    ) -> None:
        """Store a GPS-derived synthetic attitude during playback (ADR-0031).

        Used only when replaying a GPS-only recording: the attitude is derived from
        successive fixes, tagged ``source="synthetic"`` so the UI labels it and it is
        never mistaken for a measured attitude. A real ``$PCHRA`` always overrides it.
        """
        with self._lock:
            self.imu = ImuState(
                heading_deg=heading_deg % 360.0,
                roll_deg=roll_deg,
                pitch_deg=pitch_deg,
                source="synthetic",
            )
            self.imu_last_rx = ts_monotonic

    def apply_ahrs(self, ahrs: AhrsState, *, ts_monotonic: float) -> None:
        """Store the latest GPS-aided fused attitude (ADR-0008). ``ts_monotonic``
        lets the UI fall back to the raw UM7 attitude if fusion stops updating."""
        with self._lock:
            self.ahrs = ahrs
            self.ahrs_last_rx = ts_monotonic

    def update_adsb(self, aircraft: tuple[Aircraft, ...], *, ts_monotonic: float) -> None:
        """Replace the tracked-aircraft set from a fresh dump1090 poll."""
        with self._lock:
            self.adsb = AdsbState(aircraft=aircraft)
            self.adsb_last_rx = ts_monotonic
