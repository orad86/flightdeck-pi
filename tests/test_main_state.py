"""build_state: the persisted operator choices win over the config defaults."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path

from flightdeck_pi import storage
from flightdeck_pi.config import default_config
from flightdeck_pi.main import build_state


def test_imu_log_mode_comes_from_config_until_the_ui_sets_it(tmp_path: Path) -> None:
    base = default_config()
    state_file = str(tmp_path / "state.json")
    config = replace(
        base,
        logging=replace(base.logging, state_file=state_file),
        imu_logging=replace(base.imu_logging, mode="separate"),
    )
    assert build_state(config).snapshot().logging.imu_log_mode == "separate"
    storage.write_logging_state(state_file, device="internal", enabled=True, imu_log_mode="unified")
    assert build_state(config).snapshot().logging.imu_log_mode == "unified"
