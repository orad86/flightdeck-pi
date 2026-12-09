"""Load, default and validate ``config.yaml`` into the frozen :mod:`.schema` tree.

Threading role: none; runs once at start-up. A bad value raises
:class:`ConfigError` naming the offending ``section.key``.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import Any

import yaml

from flightdeck_pi.config.schema import (
    AdsbConfig,
    AppConfig,
    BroadcastConfig,
    DiskThresholds,
    FilterConfig,
    HotspotConfig,
    ImuFusionConfig,
    ImuLoggingConfig,
    ImuSerialConfig,
    LoggingConfig,
    ModesConfig,
    NavConfig,
    PlaybackConfig,
    ReconnectBackoff,
    SerialConfig,
    SimDefaultsConfig,
    WebConfig,
)


class ConfigError(Exception):
    """Raised when the config file is malformed or a value is out of range."""


# --------------------------------------------------------------------------- #
# Schema — one frozen dataclass per config section.                           #
# --------------------------------------------------------------------------- #


# Allowed values for the enum-like string keys.
_DEVICES = ("internal", "external")
_IMU_LOG_MODES = ("unified", "separate")
_MODES = ("live", "simulator", "playback")

# Serial read/stale timeouts must be strictly positive — a 0 read timeout makes
# pyserial non-blocking, busy-spinning the read loop. A small floor is plenty.
_MIN_TIMEOUT_S = 0.001


def default_config() -> AppConfig:
    """Return the configuration with every value at its default."""
    return AppConfig()


def load_config(path: Path) -> AppConfig:
    """Load and validate a YAML config file into an :class:`AppConfig`.

    Missing keys fall back to defaults. Raises :class:`ConfigError` (naming the
    offending key) on malformed YAML, wrong types, or out-of-range values.
    """
    try:
        raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    except OSError as exc:
        raise ConfigError(f"cannot read config file {path}: {exc}") from exc
    except yaml.YAMLError as exc:
        raise ConfigError(f"invalid YAML in {path}: {exc}") from exc

    if raw is None:
        raw = {}
    if not isinstance(raw, Mapping):
        raise ConfigError("top-level config must be a mapping of sections")

    return _build_config(raw)


def _build_config(raw: Mapping[str, Any]) -> AppConfig:
    """Assemble an AppConfig from a parsed mapping, section by section."""
    serial = _Section("serial", raw.get("serial", {}))
    backoff = serial.section("reconnect_backoff")
    broadcast = _Section("broadcast", raw.get("broadcast", {}))
    logging_ = _Section("logging", raw.get("logging", {}))
    disk = logging_.section("disk")
    filters = _Section("filter", raw.get("filter", {}))
    web = _Section("web", raw.get("web", {}))
    hotspot = _Section("hotspot", raw.get("hotspot", {}))
    imu_serial = _Section("imu_serial", raw.get("imu_serial", {}))
    imu_backoff = imu_serial.section("reconnect_backoff")
    imu_fusion = _Section("imu_fusion", raw.get("imu_fusion", {}))
    imu_logging = _Section("imu_logging", raw.get("imu_logging", {}))
    adsb = _Section("adsb", raw.get("adsb", {}))
    nav = _Section("nav", raw.get("nav", {}))
    modes = _Section("modes", raw.get("modes", {}))
    modes_sim = modes.section("simulator")
    modes_play = modes.section("playback")

    config = AppConfig(
        serial=SerialConfig(
            port=serial.text("port", "auto"),
            baud=serial.integer("baud", 115200, minimum=1),
            read_chunk_bytes=serial.integer("read_chunk_bytes", 4096, minimum=1),
            # Must be > 0: pyserial treats a 0 timeout as non-blocking, turning
            # the read loop into a CPU-burning busy-spin.
            read_timeout_s=serial.number("read_timeout_s", 0.2, minimum=_MIN_TIMEOUT_S),
            stale_timeout_s=serial.number("stale_timeout_s", 5.0, minimum=_MIN_TIMEOUT_S),
            reconnect_backoff=ReconnectBackoff(
                initial_s=backoff.number("initial_s", 1.0, minimum=0.0),
                max_s=backoff.number("max_s", 30.0, minimum=0.0),
            ),
        ),
        broadcast=BroadcastConfig(
            tcp_port=broadcast.integer("tcp_port", 10110, minimum=1, maximum=65535),
            queue_size=broadcast.integer("queue_size", 256, minimum=1),
            max_clients=broadcast.integer("max_clients", 8, minimum=1),
        ),
        logging=LoggingConfig(
            internal_dir=logging_.text("internal_dir", "/var/lib/flightdeck-pi/logs"),
            external_mount=logging_.text("external_mount", "/media/usb"),
            default_device=logging_.choice("default_device", "internal", _DEVICES),
            autostart=logging_.flag("autostart", default=True),
            state_file=logging_.text("state_file", "/var/lib/flightdeck-pi/state.json"),
            fsync_interval_s=logging_.number("fsync_interval_s", 2.0, minimum=0.0),
            backlog_warn=logging_.integer("backlog_warn", 10000, minimum=1),
            external_require_mount=logging_.flag("external_require_mount", default=True),
            retry_buffer_lines=logging_.integer("retry_buffer_lines", 50000, minimum=1),
            disk=DiskThresholds(
                warn_pct=disk.number("warn_pct", 10.0, minimum=0.0, maximum=100.0),
                crit_pct=disk.number("crit_pct", 2.0, minimum=0.0, maximum=100.0),
            ),
        ),
        filters=FilterConfig(
            allow_talkers=filters.text_list("allow_talkers", ("GN", "GP", "GA", "GL", "GB", "GQ")),
            allow_sentences=filters.text_list(
                "allow_sentences", ("GGA", "RMC", "GSA", "GSV", "VTG", "GLL")
            ),
            strict_checksum=filters.flag("strict_checksum", default=True),
        ),
        web=WebConfig(
            host=web.text("host", "0.0.0.0"),
            port=web.integer("port", 8080, minimum=1, maximum=65535),
            refresh_hz=web.number("refresh_hz", 10.0, minimum=0.1),
            allowed_hosts=web.text_list("allowed_hosts", ("localhost", "127.0.0.1", "*.local")),
        ),
        hotspot=HotspotConfig(
            ssid=hotspot.text("ssid", "FlightDeck-Pi"),
            gateway_ip=hotspot.text("gateway_ip", "192.168.4.1"),
        ),
        imu_serial=ImuSerialConfig(
            enabled=imu_serial.flag("enabled", default=False),
            port=imu_serial.text("port", "auto"),
            baud=imu_serial.integer("baud", 115200, minimum=1),
            read_chunk_bytes=imu_serial.integer("read_chunk_bytes", 4096, minimum=1),
            read_timeout_s=imu_serial.number("read_timeout_s", 0.2, minimum=_MIN_TIMEOUT_S),
            stale_timeout_s=imu_serial.number("stale_timeout_s", 5.0, minimum=_MIN_TIMEOUT_S),
            heading_offset_deg=imu_serial.number("heading_offset_deg", 0.0),
            reconnect_backoff=ReconnectBackoff(
                initial_s=imu_backoff.number("initial_s", 1.0, minimum=0.0),
                max_s=imu_backoff.number("max_s", 30.0, minimum=0.0),
            ),
        ),
        imu_fusion=ImuFusionConfig(
            enabled=imu_fusion.flag("enabled", default=False),
            gnss_refresh_interval_s=imu_fusion.number("gnss_refresh_interval_s", 0.2, minimum=0.0),
            attitude_tau_s=imu_fusion.number("attitude_tau_s", 1.0, minimum=0.0),
            heading_tau_s=imu_fusion.number("heading_tau_s", 2.0, minimum=0.0),
            heading_min_speed_mps=imu_fusion.number("heading_min_speed_mps", 5.0, minimum=0.0),
            maneuver_accel_threshold_mps2=imu_fusion.number(
                "maneuver_accel_threshold_mps2", 0.5, minimum=0.0
            ),
            maneuver_accel_max_envelope_mps2=imu_fusion.number(
                "maneuver_accel_max_envelope_mps2", 4.0, minimum=0.0
            ),
            max_dt_s=imu_fusion.number("max_dt_s", 0.5, minimum=0.0),
            accel_lowpass_tau_s=imu_fusion.number("accel_lowpass_tau_s", 0.5, minimum=0.0),
            vspeed_lowpass_tau_s=imu_fusion.number("vspeed_lowpass_tau_s", 1.0, minimum=0.0),
            vaccel_lowpass_tau_s=imu_fusion.number("vaccel_lowpass_tau_s", 1.5, minimum=0.0),
            kin_dt_max_s=imu_fusion.number("kin_dt_max_s", 3.0, minimum=0.0),
            gravity_recovery_enabled=imu_fusion.flag("gravity_recovery_enabled", default=False),
            gravity_recovery_max_g_dev=imu_fusion.number(
                "gravity_recovery_max_g_dev", 0.35, minimum=0.0, maximum=1.0
            ),
            auto_declination_enabled=imu_fusion.flag("auto_declination_enabled", default=False),
        ),
        imu_logging=ImuLoggingConfig(
            mode=imu_logging.choice("mode", "unified", _IMU_LOG_MODES),
        ),
        adsb=AdsbConfig(
            enabled=adsb.flag("enabled", default=False),
            host=adsb.text("host", "127.0.0.1"),
            port=adsb.integer("port", 8081, minimum=1, maximum=65535),
            path=adsb.text("path", "/data/aircraft.json"),
            poll_interval_s=adsb.number("poll_interval_s", 1.0, minimum=0.1),
            request_timeout_s=adsb.number("request_timeout_s", 2.0, minimum=0.1),
            stale_timeout_s=adsb.number("stale_timeout_s", 5.0, minimum=0.0),
            max_aircraft=adsb.integer("max_aircraft", 100, minimum=1),
        ),
        nav=NavConfig(
            obs_enabled=nav.flag("obs_enabled", default=True),
            approach_enabled=nav.flag("approach_enabled", default=True),
            # Angular CDI full-scales must be in (0, 90) so tan() is finite and positive.
            vor_fullscale_deg=nav.number("vor_fullscale_deg", 10.0, minimum=0.1, maximum=89.0),
            ils_loc_fullscale_deg=nav.number(
                "ils_loc_fullscale_deg", 5.0, minimum=0.1, maximum=89.0
            ),
            ils_gs_fullscale_deg=nav.number("ils_gs_fullscale_deg", 0.7, minimum=0.1, maximum=89.0),
            cdi_min_nm=nav.number("cdi_min_nm", 0.10, minimum=0.0),
            cdi_max_nm=nav.number("cdi_max_nm", 5.0, minimum=0.1),
        ),
        modes=ModesConfig(
            enabled=modes.flag("enabled", default=True),
            default=modes.choice("default", "live", _MODES),
            simulator=SimDefaultsConfig(
                start_lat=modes_sim.number("start_lat", 32.0, minimum=-90.0, maximum=90.0),
                start_lon=modes_sim.number("start_lon", 34.9, minimum=-180.0, maximum=180.0),
                start_alt_ft=modes_sim.number("start_alt_ft", 1000.0),
                start_heading_deg=modes_sim.number(
                    "start_heading_deg", 90.0, minimum=0.0, maximum=360.0
                ),
                start_speed_kn=modes_sim.number("start_speed_kn", 120.0, minimum=0.0),
                rate_hz=modes_sim.number("rate_hz", 5.0, minimum=0.1, maximum=50.0),
                turn_rate_dps=modes_sim.number("turn_rate_dps", 3.0, minimum=0.0),
                wind_dir_deg=modes_sim.number("wind_dir_deg", 0.0, minimum=0.0, maximum=360.0),
                wind_speed_kn=modes_sim.number("wind_speed_kn", 0.0, minimum=0.0),
            ),
            playback=PlaybackConfig(
                max_gap_s=modes_play.number("max_gap_s", 5.0, minimum=0.0),
                default_speed=modes_play.number("default_speed", 1.0, minimum=0.1, maximum=16.0),
                synth_imu=modes_play.flag("synth_imu", default=True),
            ),
        ),
    )
    _validate_cross_fields(config)
    return config


def _validate_cross_fields(config: AppConfig) -> None:
    """Validate relationships *between* keys (each is already in range on its own).

    Per-key range checks can't catch a pair that is individually valid but jointly
    nonsensical — e.g. ``crit_pct`` above ``warn_pct`` would mean the low-disk
    warning never fires before the critical one, silently disabling the early
    warning. We reject these up front (the app refuses to start on a bad config)
    with a message naming both keys, rather than limping along surprisingly.
    """
    disk = config.logging.disk
    if disk.crit_pct > disk.warn_pct:
        raise ConfigError(
            f"logging.disk.crit_pct ({disk.crit_pct}) must be <= "
            f"logging.disk.warn_pct ({disk.warn_pct})"
        )
    for label, backoff in (
        ("serial", config.serial.reconnect_backoff),
        ("imu_serial", config.imu_serial.reconnect_backoff),
    ):
        if backoff.initial_s > backoff.max_s:
            raise ConfigError(
                f"{label}.reconnect_backoff.initial_s ({backoff.initial_s}) must be <= "
                f"max_s ({backoff.max_s})"
            )
    fusion = config.imu_fusion
    if fusion.maneuver_accel_threshold_mps2 > fusion.maneuver_accel_max_envelope_mps2:
        raise ConfigError(
            f"imu_fusion.maneuver_accel_threshold_mps2 "
            f"({fusion.maneuver_accel_threshold_mps2}) must be <= "
            f"maneuver_accel_max_envelope_mps2 ({fusion.maneuver_accel_max_envelope_mps2})"
        )
    if config.nav.cdi_min_nm > config.nav.cdi_max_nm:
        raise ConfigError(
            f"nav.cdi_min_nm ({config.nav.cdi_min_nm}) must be <= "
            f"nav.cdi_max_nm ({config.nav.cdi_max_nm})"
        )


class _Section:
    """A typed, validating view over one config section (a mapping).

    Each getter returns the configured value or ``default`` when the key is
    absent, and raises :class:`ConfigError` (naming ``section.key``) on the
    wrong type or an out-of-range value. This keeps :func:`_build_config`
    readable and puts all the validation logic in one place.
    """

    def __init__(self, name: str, data: Any) -> None:
        # ``data`` is the section's own mapping (or {} when the section is
        # absent). Anything else is a config error named after the section.
        if data is None:
            data = {}
        if not isinstance(data, Mapping):
            raise ConfigError(f"'{name}' must be a mapping")
        self._name = name
        self._data: Mapping[str, Any] = data

    def section(self, key: str) -> _Section:
        """Return a nested section (e.g. serial.reconnect_backoff)."""
        return _Section(f"{self._name}.{key}", self._data.get(key, {}))

    def integer(
        self, key: str, default: int, *, minimum: int | None = None, maximum: int | None = None
    ) -> int:
        if key not in self._data:
            return default
        value = self._data[key]
        # bool is a subclass of int; reject it so "true" isn't read as 1.
        if isinstance(value, bool) or not isinstance(value, int):
            raise ConfigError(f"{self._qualify(key)} must be an integer")
        self._check_range(key, value, minimum, maximum)
        return int(value)  # int() keeps mypy happy; value is already an int here

    def number(
        self,
        key: str,
        default: float,
        *,
        minimum: float | None = None,
        maximum: float | None = None,
    ) -> float:
        if key not in self._data:
            return default
        value = self._data[key]
        if isinstance(value, bool) or not isinstance(value, int | float):
            raise ConfigError(f"{self._qualify(key)} must be a number")
        number = float(value)
        self._check_range(key, number, minimum, maximum)
        return number

    def text(self, key: str, default: str) -> str:
        if key not in self._data:
            return default
        value = self._data[key]
        if not isinstance(value, str):
            raise ConfigError(f"{self._qualify(key)} must be a string")
        return value

    def flag(self, key: str, *, default: bool) -> bool:
        if key not in self._data:
            return default
        value = self._data[key]
        if not isinstance(value, bool):
            raise ConfigError(f"{self._qualify(key)} must be true or false")
        return value

    def choice(self, key: str, default: str, options: Iterable[str]) -> str:
        value = self.text(key, default)
        allowed = tuple(options)
        if value not in allowed:
            raise ConfigError(f"{self._qualify(key)} must be one of {allowed}")
        return value

    def text_list(self, key: str, default: tuple[str, ...]) -> tuple[str, ...]:
        if key not in self._data:
            return default
        value = self._data[key]
        if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
            raise ConfigError(f"{self._qualify(key)} must be a list of strings")
        return tuple(value)

    def _qualify(self, key: str) -> str:
        return f"{self._name}.{key}"

    def _check_range(
        self, key: str, value: float, minimum: float | None, maximum: float | None
    ) -> None:
        if minimum is not None and value < minimum:
            raise ConfigError(f"{self._qualify(key)} must be >= {minimum}")
        if maximum is not None and value > maximum:
            raise ConfigError(f"{self._qualify(key)} must be <= {maximum}")
