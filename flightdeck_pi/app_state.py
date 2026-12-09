"""Thread-safe shared state with an immutable snapshot for the UI.

Threading role: the single rendezvous point between the data-path threads
(which *write* counters and GNSS state) and the web layer (which *reads*).

Structure (ADR-0042): ``AppState`` is a small facade over six per-area stores in
``flightdeck_pi/state/``, one attribute each::

    state.gnss       # GNSS fix + receiver serial counters
    state.broadcast  # TCP broadcast counters
    state.recording  # recording session (Start/Stop, device, logger reports)
    state.sensors    # IMU, fused AHRS, ADS-B
    state.nav        # flight plan, VNAV profile, reference bugs, flight director
    state.modes      # live / simulator / playback

Design rules that keep it safe and simple:

  * All stores share **one** ``threading.Lock``. Every mutator takes it for a
    tiny critical section (a counter bump, a field set) and never does I/O.
  * Readers never touch store fields directly: they call :meth:`AppState.snapshot`,
    which takes the lock once and returns a frozen, internally-consistent copy
    that is safe to read without holding the lock. A web failure can never
    block a data-path thread.
"""

from __future__ import annotations

import threading
from dataclasses import dataclass

from flightdeck_pi.adsb_model import AdsbState
from flightdeck_pi.ahrs_fusion import AhrsState
from flightdeck_pi.flight_director import LateralMode, VerticalMode
from flightdeck_pi.imu_model import ImuState
from flightdeck_pi.navigation import FlightPlan, VProfile
from flightdeck_pi.nmea_model import GnssState
from flightdeck_pi.state.broadcast import BroadcastStats, BroadcastStore
from flightdeck_pi.state.gnss import GnssStore, SerialStats
from flightdeck_pi.state.modes import Mode, ModeStatus, ModeStore, SimReadout, TransportStatus
from flightdeck_pi.state.nav import NavStore
from flightdeck_pi.state.recording import LoggingStatus, RecordingStore
from flightdeck_pi.state.sensors import SensorStore

# The value types live with their stores; they are re-exported here because this
# is the module every caller already imports them from.
__all__ = [
    "AppState",
    "BroadcastStats",
    "LoggingStatus",
    "Mode",
    "ModeStatus",
    "SerialStats",
    "SimReadout",
    "StateSnapshot",
    "TransportStatus",
]


@dataclass(frozen=True)
class StateSnapshot:
    """A consistent, read-only copy of everything the UI displays.

    The ``*_last_rx_monotonic`` fields carry the last-data timestamp for each
    sensor so the web layer can derive a per-sensor "connected" flag from data
    freshness (GPS bytes, IMU $PCHRA, ADS-B poll), not just port state.
    """

    gnss: GnssState
    serial: SerialStats
    broadcast: BroadcastStats
    logging: LoggingStatus
    imu: ImuState
    imu_last_rx_monotonic: float | None
    ahrs: AhrsState
    ahrs_last_rx_monotonic: float | None
    adsb: AdsbState
    adsb_last_rx_monotonic: float | None
    # The active flight plan (display/navigation only, off the recording path).
    flight_plan: FlightPlan
    # Standard climb/descent rates the VNAV path is built from (ADR-0017).
    vprofile: VProfile
    # The active operating mode + its live readout (display/control only; ADR-0014).
    mode: ModeStatus
    # Pilot-set reference "bugs" (the mode-control selects): altitude preselect
    # (ALT SEL), heading bug, and course. Display/advisory references — the pilot may
    # set them, but they never fly the aircraft. None until set.
    selected_alt_ft: float | None = None
    selected_hdg_deg: float | None = None
    selected_crs_deg: float | None = None
    # Flight-director state (ADR-0028): master switch + lateral/vertical modes + the
    # selected vertical speed (the VS knob). Display/advisory only — the FD draws
    # command bars the pilot hand-flies; it never controls the aircraft.
    fd_on: bool = False
    fd_lateral: LateralMode | None = None  # hdg | nav | fms; None ⇒ wings level
    fd_vertical: VerticalMode = "vnav"  # alt | vs | vnav
    selected_vs_fpm: float | None = None
    # The altitude ALT-hold holds — captured when ALT engages (present altitude) or when
    # VS captures the preselect. ALT holds THIS, not the preselect (which only guards VS).
    alt_hold_ft: float | None = None
    # VNAV armed (the glideslope/VNAV mode). Derived from the vertical mode so the
    # the VNAV gate keeps working: VNAV is armed iff the vertical mode is
    # ``vnav``. When off, VNAV guidance + alerting are inhibited and altitude is
    # judged against the preselect.
    vnav_enabled: bool = True


class AppState:
    """The shared state: six per-area stores behind one lock, plus :meth:`snapshot`.

    Construct once at startup and pass to every worker. Writers call the store
    for their area (``state.recording.start()``); readers use :meth:`snapshot`.
    """

    def __init__(
        self,
        *,
        device: str = "internal",
        enabled: bool = True,
        imu_log_mode: str = "unified",
    ) -> None:
        self._lock = threading.Lock()
        self.gnss = GnssStore(self._lock)
        self.broadcast = BroadcastStore(self._lock)
        self.recording = RecordingStore(
            self._lock, device=device, enabled=enabled, imu_log_mode=imu_log_mode
        )
        self.sensors = SensorStore(self._lock)
        self.nav = NavStore(self._lock, self.gnss)
        self.modes = ModeStore(self._lock)

    def snapshot(self) -> StateSnapshot:
        """Return an immutable, consistent copy of all state (one lock acquire).

        Every stored value is a frozen dataclass or a plain immutable value, so the
        returned snapshot is safe to read after the lock is released.
        """
        nav, sensors = self.nav, self.sensors
        with self._lock:
            return StateSnapshot(
                gnss=self.gnss.fix,
                serial=self.gnss.serial,
                broadcast=self.broadcast.stats,
                logging=self.recording.status,
                imu=sensors.imu,
                imu_last_rx_monotonic=sensors.imu_last_rx,
                ahrs=sensors.ahrs,
                ahrs_last_rx_monotonic=sensors.ahrs_last_rx,
                adsb=sensors.adsb,
                adsb_last_rx_monotonic=sensors.adsb_last_rx,
                flight_plan=nav.flight_plan,
                vprofile=nav.vprofile,
                mode=self.modes.status,
                selected_alt_ft=nav.selected_alt_ft,
                selected_hdg_deg=nav.selected_hdg_deg,
                selected_crs_deg=nav.selected_crs_deg,
                fd_on=nav.fd_on,
                fd_lateral=nav.fd_lateral,
                fd_vertical=nav.fd_vertical,
                selected_vs_fpm=nav.selected_vs_fpm,
                alt_hold_ft=nav.alt_hold_ft,
                vnav_enabled=nav.fd_vertical == "vnav",
            )

    def gnss_snapshot(self) -> GnssState:
        """Return just the current GNSS fix (one lock acquire).

        A narrow, read-only accessor for the IMU thread's AHRS fusion, which needs
        GPS velocity (ADR-0008). The IMU path observes GPS but never mutates it,
        preserving the ADR-0007 isolation guarantee.
        """
        with self._lock:
            return self.gnss.fix
