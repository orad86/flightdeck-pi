"""The typed, frozen configuration tree: one dataclass per YAML section.

Threading role: none; immutable values built once at start-up by
:mod:`flightdeck_pi.config.loader` and shared read-only by every thread.
Defaults here are the documented defaults in ``docs/03-config-reference.md``.
"""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True)
class ReconnectBackoff:
    initial_s: float = 1.0
    max_s: float = 30.0


@dataclass(frozen=True)
class SerialConfig:
    port: str = "auto"
    baud: int = 115200
    read_chunk_bytes: int = 4096
    read_timeout_s: float = 0.2
    stale_timeout_s: float = 5.0
    reconnect_backoff: ReconnectBackoff = field(default_factory=ReconnectBackoff)


@dataclass(frozen=True)
class BroadcastConfig:
    tcp_port: int = 10110
    queue_size: int = 256
    max_clients: int = 8


@dataclass(frozen=True)
class DiskThresholds:
    warn_pct: float = 10.0
    crit_pct: float = 2.0


@dataclass(frozen=True)
class LoggingConfig:
    internal_dir: str = "/var/lib/flightdeck-pi/logs"
    external_mount: str = "/media/usb"
    default_device: str = "internal"
    autostart: bool = True  # record from boot (unattended field default); ADR-0005
    state_file: str = "/var/lib/flightdeck-pi/state.json"
    fsync_interval_s: float = 2.0
    # Emit EVT_LOGGER_BACKLOG once the unbounded raw-log queue grows past this
    # many sentences — an early warning that the disk can't keep up (or has
    # stalled) before the queue eats all memory. ~10k sentences ≈ a few seconds
    # of F9P output at full rate.
    backlog_warn: int = 10000
    # Only treat ``external_mount`` as usable when a filesystem is really mounted
    # there (``os.path.ismount``). An empty mount-point folder left behind after
    # the USB stick is pulled must never receive logs, because they would land on
    # the SD card's root filesystem instead (ADR-0039). Dev/test setups that point
    # the external device at a plain folder turn this off.
    external_require_mount: bool = True
    # Lines the logger holds in memory while the disk refuses writes (ADR-0039).
    # ~50k NMEA lines is about 4 MB and about 1.5 h of F9P output at 5 Hz. Lines
    # beyond this are counted as lost, never dropped silently.
    retry_buffer_lines: int = 50000
    disk: DiskThresholds = field(default_factory=DiskThresholds)


@dataclass(frozen=True)
class FilterConfig:
    allow_talkers: tuple[str, ...] = ("GN", "GP", "GA", "GL", "GB", "GQ")
    allow_sentences: tuple[str, ...] = ("GGA", "RMC", "GSA", "GSV", "VTG", "GLL")
    strict_checksum: bool = True


@dataclass(frozen=True)
class WebConfig:
    host: str = "0.0.0.0"  # bind all interfaces so the hotspot subnet can reach it
    port: int = 8080
    # Status pushes per second over the WebSocket. Every tab renders on each push,
    # so this also sets the PFD / Map animation rate; 10 Hz keeps them smooth.
    refresh_hz: float = 10.0
    # Host names/IPs the UI may be reached by (TrustedHost, ADR-0036). A request with any
    # other Host header is refused, which blocks DNS-rebinding attacks. The hotspot
    # gateway IP is always added. "*.local" covers mDNS names; "*" disables the check.
    allowed_hosts: tuple[str, ...] = ("localhost", "127.0.0.1", "*.local")


@dataclass(frozen=True)
class HotspotConfig:
    ssid: str = "FlightDeck-Pi"
    gateway_ip: str = "192.168.4.1"


@dataclass(frozen=True)
class ImuSerialConfig:
    """Serial config for the RSX-UM7 IMU (FTDI FT232R chip).

    ``enabled: false`` by default so the app starts cleanly on a Pi without
    an IMU attached. ``port: auto`` detects the FTDI usbserial device
    automatically, distinct from the F9P CDC-ACM port.

    ``heading_offset_deg`` is added to the reported magnetic heading before
    display; use it to compensate for a consistent mounting offset or local
    magnetic distortion. Positive values rotate the heading clockwise.
    The proper fix is to calibrate the UM7 magnetometer via Redshift Labs'
    Interface software, but a static offset handles simple cases.
    """

    enabled: bool = False
    port: str = "auto"
    baud: int = 115200
    read_chunk_bytes: int = 4096
    read_timeout_s: float = 0.2
    stale_timeout_s: float = 5.0
    heading_offset_deg: float = 0.0
    reconnect_backoff: ReconnectBackoff = field(default_factory=ReconnectBackoff)


@dataclass(frozen=True)
class ImuLoggingConfig:
    """How IMU sentences are stored relative to GNSS data.

    ``unified``: $PCHR sentences are appended to the same .nmea file.
    ``separate``: $PCHR sentences go to a parallel .pchr file opened at the
    same moment, named with the same timestamp prefix as the .nmea file.
    """

    mode: str = "unified"  # "unified" | "separate"


@dataclass(frozen=True)
class ImuFusionConfig:
    """GPS-aided AHRS fusion for the UM7 (ADR-0008) — display-only, off the data path.

    ``enabled: false`` by default: the IMU display then shows the raw UM7
    attitude exactly as before (UNAIDED). When enabled, integrated gyro rates are
    corrected toward the UM7's accel-referenced attitude only when GPS shows the
    platform is *not* accelerating, cancelling the coordinated-turn and
    takeoff-acceleration errors that make an unaided MEMS AHRS unreliable in
    flight. This is a situational-awareness aid, **not** a certified instrument.

    All tuning lives here so it can be adjusted in the field / offline against
    recorded flights without code changes. Time constants are first-order
    low-pass: larger = smoother but more lag. Defaults are conservative.
    """

    enabled: bool = False
    gnss_refresh_interval_s: float = 0.2  # how often the IMU thread re-reads GPS state
    attitude_tau_s: float = 1.0  # complementary blend gyro→UM7 attitude
    heading_tau_s: float = 2.0  # complementary blend gyro→GPS track
    heading_min_speed_mps: float = 5.0  # below this, GPS course is meaningless → magnetic
    maneuver_accel_threshold_mps2: float = 0.5  # full UM7 trust below this horizontal accel
    maneuver_accel_max_envelope_mps2: float = 4.0  # above this, ride the gyro (DEGRADED)
    max_dt_s: float = 0.5  # IMU sample gap beyond this re-seeds the filter
    accel_lowpass_tau_s: float = 0.5  # smoothing on GPS-differentiated acceleration
    vspeed_lowpass_tau_s: float = 1.0  # smoothing on advisory vertical speed
    vaccel_lowpass_tau_s: float = 1.5  # smoothing on vertical accel (2nd deriv of altitude)
    kin_dt_max_s: float = 3.0  # GPS fix gap beyond this re-seeds acceleration
    # Strategy A (ADR-0008): subtract GPS kinematic acceleration from the measured
    # accelerometer to recover the true gravity direction, correcting attitude
    # *through* maneuvers (not just riding the gyro). Needs the UM7 accel ($PCHRS).
    gravity_recovery_enabled: bool = False
    gravity_recovery_max_g_dev: float = 0.35  # reject recovery if |g| strays this far from 1g
    auto_declination_enabled: bool = False  # Phase C; reserved, no effect in v1


@dataclass(frozen=True)
class AdsbConfig:
    """How to ingest ADS-B traffic from a dump1090 receiver (RTL-SDR).

    ``enabled: false`` by default so the app runs without an SDR present. We
    poll dump1090's ``aircraft.json`` HTTP snapshot (dump1090-fa / readsb) with
    the stdlib ``urllib`` — no extra dependency. ADS-B is **display-only**: it
    drives the Status tile and TCAS-style map traffic and is never logged or on
    the recording data path (ADR-0007). ``host`` defaults to localhost since the
    SDR + dump1090 run on the Pi itself; point it elsewhere for a networked
    receiver. ``stale_timeout_s`` is how long after the last good poll the UI
    keeps showing ADS-B as connected.

    ``port`` defaults to **8081**, not dump1090's usual 8080, because the
    datalogger's own web UI owns 8080 on the Pi. ``scripts/setup-adsb.sh`` serves
    dump1090's JSON on 8081 to match.
    """

    enabled: bool = False
    host: str = "127.0.0.1"
    port: int = 8081
    path: str = "/data/aircraft.json"
    poll_interval_s: float = 1.0
    request_timeout_s: float = 2.0
    stale_timeout_s: float = 5.0
    max_aircraft: int = 100


@dataclass(frozen=True)
class NavConfig:
    """Navigation guidance options — OBS/approach modes and CDI sensitivity.

    All display/web-layer only (never on the recording path). The ``*_fullscale_deg``
    values are the **angular** CDI/glideslope full-scale deflections ported from the
    old FMS: full-scale linear deviation = ``distance * tan(angle)``, so the needle
    tightens with range like a real VOR/ILS. ``cdi_min_nm``/``cdi_max_nm`` clamp the
    result so it neither collapses over the station nor grows absurd far out.
    ``vor_fullscale_deg`` drives OBS mode; ``ils_loc``/``ils_gs`` drive approach
    mode. The ``*_enabled`` flags gate the features in the UI command path.
    """

    obs_enabled: bool = True
    approach_enabled: bool = True
    vor_fullscale_deg: float = 10.0
    ils_loc_fullscale_deg: float = 5.0
    ils_gs_fullscale_deg: float = 0.7
    cdi_min_nm: float = 0.10
    cdi_max_nm: float = 5.0


@dataclass(frozen=True)
class SimDefaultsConfig:
    """Initial state + rates for the Simulator (ADR-0015), seeded on each entry.

    The simulated aircraft starts here; the operator hand-flies it from the web UI
    (manual control only — keyboard + sliders). ``rate_hz`` is how often the engine
    steps motion and emits a synthetic fix. ``turn_rate_dps`` is the default
    standard-rate turn. Wind is optional (calm by default); a non-zero wind makes
    GPS track differ from IMU heading, useful for exercising the CDI/PFD.
    """

    start_lat: float = 32.0
    start_lon: float = 34.9
    start_alt_ft: float = 1000.0
    start_heading_deg: float = 90.0
    start_speed_kn: float = 120.0
    rate_hz: float = 5.0
    turn_rate_dps: float = 3.0
    wind_dir_deg: float = 0.0  # direction wind blows FROM; 0 speed = calm
    wind_speed_kn: float = 0.0


@dataclass(frozen=True)
class PlaybackConfig:
    """Playback pacing options (ADR-0016).

    Logs carry no per-line wall-clock stamp, so replay is paced by the UTC time
    embedded in GGA/RMC. ``max_gap_s`` clamps a long inter-line gap (a recording
    pause, or a midnight wrap) so playback never stalls. ``default_speed`` is the
    initial rate multiplier on the play-bar.
    """

    max_gap_s: float = 5.0
    default_speed: float = 1.0
    # When replaying a GPS-only recording (no $PCHRA), synthesize a display-only
    # attitude from successive GPS fixes (coordinated-turn model) so the PFD horizon
    # animates. Tagged synthetic in the UI. A recording that already has IMU is
    # replayed as-is. (ADR-0031.)
    synth_imu: bool = True


@dataclass(frozen=True)
class ModesConfig:
    """Operating-mode layer (ADR-0014): Live / Simulator / Playback.

    ``enabled: false`` keeps today's behavior (Live only). ``default`` is the mode
    the app boots into. Simulator and Playback are UI-only — they pause the live
    readers and drive the display directly, never logging or broadcasting — so
    enabling them is safe on a field unit.
    """

    enabled: bool = True
    default: str = "live"  # "live" | "simulator" | "playback"
    simulator: SimDefaultsConfig = field(default_factory=SimDefaultsConfig)
    playback: PlaybackConfig = field(default_factory=PlaybackConfig)


@dataclass(frozen=True)
class AppConfig:
    """The whole configuration. ``filters`` maps to the YAML ``filter`` section."""

    serial: SerialConfig = field(default_factory=SerialConfig)
    broadcast: BroadcastConfig = field(default_factory=BroadcastConfig)
    logging: LoggingConfig = field(default_factory=LoggingConfig)
    filters: FilterConfig = field(default_factory=FilterConfig)
    web: WebConfig = field(default_factory=WebConfig)
    hotspot: HotspotConfig = field(default_factory=HotspotConfig)
    imu_serial: ImuSerialConfig = field(default_factory=ImuSerialConfig)
    imu_fusion: ImuFusionConfig = field(default_factory=ImuFusionConfig)
    imu_logging: ImuLoggingConfig = field(default_factory=ImuLoggingConfig)
    adsb: AdsbConfig = field(default_factory=AdsbConfig)
    nav: NavConfig = field(default_factory=NavConfig)
    modes: ModesConfig = field(default_factory=ModesConfig)
