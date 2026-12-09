"""Tests for the config schema, loader, and validation."""

from __future__ import annotations

from pathlib import Path

import pytest

from flightdeck_pi.config import AppConfig, ConfigError, default_config, load_config

# The example config that ships in the repo — a real end-to-end load.
EXAMPLE_CONFIG = Path(__file__).resolve().parent.parent / "config" / "config.example.yaml"


def test_default_config_has_expected_anchors() -> None:
    """Defaults match the documented values."""
    cfg = default_config()
    assert cfg.broadcast.tcp_port == 10110
    assert cfg.web.port == 8080
    assert cfg.logging.default_device == "internal"


def test_example_config_loads() -> None:
    """The shipped example file parses and validates cleanly."""
    cfg = load_config(EXAMPLE_CONFIG)
    assert isinstance(cfg, AppConfig)
    assert cfg.broadcast.tcp_port == 10110
    assert "GN" in cfg.filters.allow_talkers


def test_dev_example_config_loads_with_auto_ports() -> None:
    """The shipped dev example parses and pins no machine-specific serial device."""
    cfg = load_config(EXAMPLE_CONFIG.with_name("config.dev.example.yaml"))
    assert cfg.serial.port == "auto"
    assert cfg.imu_serial.port == "auto"
    assert cfg.imu_serial.enabled is True


def test_imu_fusion_defaults_off_and_loads(tmp_path: Path) -> None:
    """The imu_fusion section defaults to disabled and accepts overrides."""
    cfg = default_config()
    assert cfg.imu_fusion.enabled is False
    assert cfg.imu_fusion.heading_min_speed_mps == 5.0
    path = tmp_path / "c.yaml"
    path.write_text("imu_fusion:\n  enabled: true\n  attitude_tau_s: 0.5\n", encoding="utf-8")
    loaded = load_config(path)
    assert loaded.imu_fusion.enabled is True
    assert loaded.imu_fusion.attitude_tau_s == 0.5


def test_imu_fusion_rejects_negative_time_constant(tmp_path: Path) -> None:
    """A negative fusion time constant is named and rejected."""
    path = tmp_path / "c.yaml"
    path.write_text("imu_fusion:\n  attitude_tau_s: -1.0\n", encoding="utf-8")
    with pytest.raises(ConfigError, match="imu_fusion.attitude_tau_s"):
        load_config(path)


def test_zero_read_timeout_is_rejected(tmp_path: Path) -> None:
    """read_timeout_s must be > 0: pyserial treats 0 as a CPU-burning busy-spin."""
    path = tmp_path / "c.yaml"
    path.write_text("serial:\n  read_timeout_s: 0\n", encoding="utf-8")
    with pytest.raises(ConfigError, match="serial.read_timeout_s"):
        load_config(path)


def test_backlog_warn_default_and_override(tmp_path: Path) -> None:
    """logging.backlog_warn defaults to 10000 and accepts a positive override."""
    assert default_config().logging.backlog_warn == 10000
    path = tmp_path / "c.yaml"
    path.write_text("logging:\n  backlog_warn: 500\n", encoding="utf-8")
    assert load_config(path).logging.backlog_warn == 500


def test_missing_keys_fall_back_to_defaults(tmp_path: Path) -> None:
    """A sparse config keeps defaults for everything it does not mention."""
    path = tmp_path / "c.yaml"
    path.write_text("web:\n  port: 9000\n", encoding="utf-8")
    cfg = load_config(path)
    assert cfg.web.port == 9000  # overridden
    assert cfg.broadcast.tcp_port == 10110  # default preserved


def test_empty_file_is_all_defaults(tmp_path: Path) -> None:
    """An empty config file yields the default configuration."""
    path = tmp_path / "empty.yaml"
    path.write_text("", encoding="utf-8")
    assert load_config(path) == default_config()


def test_out_of_range_value_names_the_key(tmp_path: Path) -> None:
    """A port above 65535 is rejected, and the error names the offending key."""
    path = tmp_path / "c.yaml"
    path.write_text("broadcast:\n  tcp_port: 99999\n", encoding="utf-8")
    with pytest.raises(ConfigError, match="broadcast.tcp_port"):
        load_config(path)


def test_wrong_type_is_rejected(tmp_path: Path) -> None:
    """A string where an integer is expected is a config error."""
    path = tmp_path / "c.yaml"
    path.write_text("web:\n  port: not-a-number\n", encoding="utf-8")
    with pytest.raises(ConfigError, match="web.port"):
        load_config(path)


def test_bool_is_not_accepted_as_integer(tmp_path: Path) -> None:
    """`true` must not be silently read as the integer 1."""
    path = tmp_path / "c.yaml"
    path.write_text("web:\n  port: true\n", encoding="utf-8")
    with pytest.raises(ConfigError, match="web.port"):
        load_config(path)


def test_invalid_choice_is_rejected(tmp_path: Path) -> None:
    """An unknown logging device is rejected with a helpful message."""
    path = tmp_path / "c.yaml"
    path.write_text("logging:\n  default_device: floppy\n", encoding="utf-8")
    with pytest.raises(ConfigError, match="logging.default_device"):
        load_config(path)


def test_section_must_be_a_mapping(tmp_path: Path) -> None:
    """A scalar where a section mapping is expected is rejected."""
    path = tmp_path / "c.yaml"
    path.write_text("serial: 12345\n", encoding="utf-8")
    with pytest.raises(ConfigError, match="serial"):
        load_config(path)


def test_modes_defaults_to_live_enabled() -> None:
    """The modes section defaults to enabled, Live, with the documented sim/playback anchors."""
    modes = default_config().modes
    assert modes.enabled is True
    assert modes.default == "live"
    assert modes.simulator.start_speed_kn == 120.0
    assert modes.simulator.rate_hz == 5.0
    assert modes.playback.max_gap_s == 5.0


def test_modes_override(tmp_path: Path) -> None:
    """Nested simulator/playback keys round-trip through the loader."""
    path = tmp_path / "c.yaml"
    path.write_text(
        "modes:\n"
        "  default: simulator\n"
        "  simulator:\n"
        "    start_speed_kn: 90.0\n"
        "  playback:\n"
        "    default_speed: 2.0\n",
        encoding="utf-8",
    )
    cfg = load_config(path)
    assert cfg.modes.default == "simulator"
    assert cfg.modes.simulator.start_speed_kn == 90.0
    assert cfg.modes.playback.default_speed == 2.0


def test_modes_invalid_default_is_rejected(tmp_path: Path) -> None:
    """An unknown mode is rejected with a message naming modes.default."""
    path = tmp_path / "c.yaml"
    path.write_text("modes:\n  default: bogus\n", encoding="utf-8")
    with pytest.raises(ConfigError, match="modes.default"):
        load_config(path)


# --- Cross-field validation: pairs that are each in range but jointly invalid. ---


def test_disk_crit_pct_above_warn_pct_is_rejected(tmp_path: Path) -> None:
    """crit_pct must be <= warn_pct, else the low-disk warning never fires first."""
    path = tmp_path / "c.yaml"
    path.write_text("logging:\n  disk:\n    warn_pct: 5.0\n    crit_pct: 10.0\n", encoding="utf-8")
    with pytest.raises(ConfigError, match="crit_pct"):
        load_config(path)


def test_reconnect_backoff_initial_above_max_is_rejected(tmp_path: Path) -> None:
    """reconnect_backoff.initial_s must be <= max_s (naming the section)."""
    path = tmp_path / "c.yaml"
    path.write_text(
        "serial:\n  reconnect_backoff:\n    initial_s: 30.0\n    max_s: 5.0\n",
        encoding="utf-8",
    )
    with pytest.raises(ConfigError, match="reconnect_backoff.initial_s"):
        load_config(path)


def test_imu_fusion_maneuver_threshold_above_envelope_is_rejected(tmp_path: Path) -> None:
    """The maneuver-accel threshold must be <= the max envelope."""
    path = tmp_path / "c.yaml"
    path.write_text(
        "imu_fusion:\n"
        "  maneuver_accel_threshold_mps2: 5.0\n"
        "  maneuver_accel_max_envelope_mps2: 4.0\n",
        encoding="utf-8",
    )
    with pytest.raises(ConfigError, match="maneuver_accel_threshold_mps2"):
        load_config(path)


def test_nav_cdi_min_above_max_is_rejected(tmp_path: Path) -> None:
    """nav.cdi_min_nm must be <= nav.cdi_max_nm."""
    path = tmp_path / "c.yaml"
    path.write_text("nav:\n  cdi_min_nm: 6.0\n", encoding="utf-8")  # default max is 5.0
    with pytest.raises(ConfigError, match="cdi_min_nm"):
        load_config(path)
