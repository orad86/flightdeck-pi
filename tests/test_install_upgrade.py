"""install.sh upgrade path: find the install being replaced and bring its charts across.

Runs the script's own blocks (cut out of install.sh, so the test can't drift from it)
against a temporary tree. Needs bash and GNU tar (``--skip-old-files``): the Pi and
the Linux CI runners have both; elsewhere the test is skipped.
"""

from __future__ import annotations

import re
import shutil
import subprocess
from pathlib import Path

import pytest

_INSTALL = Path(__file__).resolve().parents[1] / "scripts" / "install.sh"
_STATIC = "flightdeck_pi/web/static"


def _gnu_tar() -> bool:
    tar = shutil.which("tar")
    if tar is None:
        return False
    out = subprocess.run([tar, "--version"], capture_output=True, text=True, check=False)
    return "GNU tar" in out.stdout


pytestmark = pytest.mark.skipif(
    shutil.which("bash") is None or not _gnu_tar(), reason="needs bash and GNU tar"
)


def _blocks() -> str:
    """The OLD_DIR detection and the asset copy, exactly as install.sh has them."""
    text = _INSTALL.read_text()
    detect = re.search(r'^OLD_DIR="".*?^fi\n', text, re.S | re.M)
    copy = re.search(r'^if \[ -n "\$OLD_DIR" \].*?^fi\n', text, re.S | re.M)
    assert detect and copy, "install.sh blocks moved; update this test"
    return detect.group(0) + copy.group(0)


def _run(tmp_path: Path, exec_start: str) -> subprocess.CompletedProcess[str]:
    unit = tmp_path / "unit"
    unit.write_text(f"[Service]\nExecStart={exec_start} --config /etc/x.yaml\n")
    script = (
        "set -euo pipefail\n"
        f"UNIT={unit}\nINSTALL_DIR={tmp_path / 'opt'}\nSTATIC_SUBDIR={_STATIC}\n"
        + _blocks()
        + 'echo "OLD_DIR=$OLD_DIR"\n'
    )
    return subprocess.run(["bash", "-c", script], capture_output=True, text=True, check=True)


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)


def test_charts_and_tiles_come_across_without_overwriting(tmp_path: Path) -> None:
    old, new = tmp_path / "old" / _STATIC, tmp_path / "opt" / _STATIC
    _write(old / "charts/krav/chart.json", "old")
    _write(old / "charts/krav/8/1/2.png", "tile")
    _write(old / "tiles/8/3/4.png", "base")
    _write(new / "charts/krav/chart.json", "kept")

    result = _run(tmp_path, f"{tmp_path / 'old'}/.venv/bin/flightdeck-pi")

    assert f"OLD_DIR={tmp_path / 'old'}" in result.stdout
    assert (new / "charts/krav/chart.json").read_text() == "kept"  # never overwritten
    assert (new / "charts/krav/8/1/2.png").read_text() == "tile"
    assert (new / "tiles/8/3/4.png").read_text() == "base"


def test_reinstall_in_place_copies_nothing(tmp_path: Path) -> None:
    (tmp_path / "opt" / _STATIC).mkdir(parents=True)
    result = _run(tmp_path, f"{tmp_path / 'opt'}/.venv/bin/flightdeck-pi")
    assert result.stdout.strip().endswith("OLD_DIR=")


def test_missing_old_directory_is_ignored(tmp_path: Path) -> None:
    result = _run(tmp_path, f"{tmp_path / 'gone'}/.venv/bin/flightdeck-pi")
    assert result.stdout.strip().endswith("OLD_DIR=")
