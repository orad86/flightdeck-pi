"""Tests for the deployment files (deploy/*.service, scripts/*.sh).

They can't run systemd or NetworkManager here, so they pin the security
properties in the text: the service never runs as root and is sandboxed, the
JSON server has no fixed identity, the hotspot password never comes from the
command line, and every shell script at least parses.
"""

from __future__ import annotations

import configparser
import shutil
import subprocess
from pathlib import Path

import pytest

_ROOT = Path(__file__).resolve().parent.parent
_DEPLOY = _ROOT / "deploy"
_SCRIPTS = _ROOT / "scripts"


def _service_section(name: str) -> configparser.SectionProxy:
    """The [Service] section of a unit template (systemd syntax is INI-like)."""
    parser = configparser.ConfigParser(strict=False, interpolation=None)
    parser.optionxform = str  # type: ignore[assignment,method-assign]  # keep key case
    parser.read_string((_DEPLOY / name).read_text(encoding="utf-8"))
    return parser["Service"]


def test_main_service_runs_as_unprivileged_user() -> None:
    """The datalogger runs as the flightdeck user, never root."""
    svc = _service_section("flightdeck-pi.service")
    assert svc["User"] == "flightdeck"
    assert svc["Group"] == "flightdeck"


def test_main_service_is_sandboxed() -> None:
    """The datalogger unit carries the systemd sandbox and writes only its own paths."""
    svc = _service_section("flightdeck-pi.service")
    for key in ("NoNewPrivileges", "ProtectHome", "PrivateTmp", "RestrictSUIDSGID"):
        assert svc[key] == "yes", key
    assert svc["ProtectSystem"] == "strict"
    writable = svc["ReadWritePaths"].split()
    assert "/var/lib/flightdeck-pi" in writable
    assert "-/media/usb" in writable  # optional: may not exist at start
    assert "PrivateDevices" not in svc  # needs the USB serial ports


def test_json_server_has_no_fixed_identity() -> None:
    """dump1090-json runs as a throwaway DynamicUser with a read-only system."""
    svc = _service_section("dump1090-json.service")
    assert svc["DynamicUser"] == "yes"
    assert svc["ProtectSystem"] == "strict"
    assert "User" not in svc


def test_install_renders_every_placeholder() -> None:
    """install.sh's sed fills every __PLACEHOLDER__ in the main unit template."""
    unit = (_DEPLOY / "flightdeck-pi.service").read_text(encoding="utf-8")
    rendered = unit.replace("__INSTALL_DIR__", "/opt/x").replace("__EXEC__", "/opt/x/bin")
    assert "__" not in rendered


def test_hotspot_password_is_never_an_argument() -> None:
    """setup-hotspot.sh prompts for the password and keeps it off nmcli's argv."""
    script = (_SCRIPTS / "setup-hotspot.sh").read_text(encoding="utf-8")
    assert 'read -r -s -p "WiFi password' in script
    assert 'wifi-sec.psk "$PASSWORD"' not in script  # would show in `ps`
    assert "nmcli connection edit" in script


@pytest.mark.skipif(shutil.which("bash") is None, reason="needs bash")
@pytest.mark.parametrize("gain", ["-10", "49.6", "0"])
def test_adsb_gain_accepts_numbers(gain: str) -> None:
    """The gain check in setup-adsb.sh accepts plain numbers."""
    assert _gain_ok(gain)


@pytest.mark.skipif(shutil.which("bash") is None, reason="needs bash")
@pytest.mark.parametrize("gain", ["abc", "1;reboot", "49.6 --x", ""])
def test_adsb_gain_rejects_non_numbers(gain: str) -> None:
    """Anything but a number is refused before it reaches the systemd unit."""
    assert not _gain_ok(gain)


def _gain_ok(gain: str) -> bool:
    """Run setup-adsb.sh's own gain regex (extracted from the script) in bash."""
    script = (_SCRIPTS / "setup-adsb.sh").read_text(encoding="utf-8")
    line = next(ln for ln in script.splitlines() if '[[ "$GAIN" =~' in ln)
    regex = line.split("=~", 1)[1].split("]]", 1)[0].strip()
    result = subprocess.run(
        ["bash", "-c", f'GAIN="$1"; [[ "$GAIN" =~ {regex} ]]', "bash", gain],
        check=False,
    )
    return result.returncode == 0


@pytest.mark.skipif(shutil.which("bash") is None, reason="needs bash")
@pytest.mark.parametrize("script", sorted(p.name for p in _SCRIPTS.glob("*.sh")))
def test_shell_scripts_parse(script: str) -> None:
    """Every shell script is valid bash syntax (bash -n)."""
    subprocess.run(["bash", "-n", str(_SCRIPTS / script)], check=True)
