"""Web API for operating modes: switch, simulator controls, playback transport."""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from flightdeck_pi.app_state import AppState
from flightdeck_pi.config import AppConfig, default_config
from flightdeck_pi.mode_controller import ModeController
from flightdeck_pi.playback.engine import PlaybackEngine
from flightdeck_pi.sim.engine import SimEngine
from flightdeck_pi.sim.kinematics import SimState
from flightdeck_pi.sim.nmea_encode import encode_pchra, gnss_sentences
from flightdeck_pi.web.app import create_app
from tests._helpers import LocalClient


def _config(tmp_path: Path) -> AppConfig:
    base = default_config()
    return replace(
        base,
        logging=replace(
            base.logging,
            internal_dir=str(tmp_path / "logs"),
            external_mount=str(tmp_path / "usb"),
            state_file=str(tmp_path / "state.json"),
        ),
    )


def _recording(seconds: int) -> bytes:
    """A small eastbound recording as a .nmea byte blob (CRLF-terminated)."""
    lines: list[bytes] = []
    base = datetime(2026, 7, 1, 12, 0, 0, tzinfo=UTC)
    for i in range(seconds + 1):
        sim = SimState(lat=32.0, lon=34.0 + i * 0.01, alt_ft=1500.0, heading_deg=90.0)
        lines.extend(gnss_sentences(sim, utc=base + timedelta(seconds=i)))
        lines.append(encode_pchra(sim, time_s=float(i)))
    return b"\r\n".join(lines) + b"\r\n"


@pytest.fixture
def modes(tmp_path: Path) -> tuple[LocalClient, AppState]:
    """An app with the mode controller wired up and one recording on disk."""
    state = AppState(device="internal", enabled=False)
    config = _config(tmp_path)
    logs = Path(config.logging.internal_dir)
    logs.mkdir(parents=True, exist_ok=True)
    (logs / "flight.nmea").write_bytes(_recording(3))
    sim = SimEngine(state, config.modes.simulator)
    playback = PlaybackEngine(state, config.modes.playback)
    controller = ModeController(state, readers=[], sim_engine=sim, playback_engine=playback)
    return LocalClient(create_app(config, state, mode_controller=controller)), state


def test_mode_defaults_to_live_in_telemetry(modes: tuple[LocalClient, AppState]) -> None:
    """The status payload carries a mode block; it starts Live with no readout."""
    client, _ = modes
    block = client.get("/api/status").json()["mode"]
    assert block["mode"] == "live"
    assert block["sim"] is None and block["transport"] is None
    assert client.get("/api/mode").json()["mode"] == "live"


def test_switch_to_simulator_and_drive_controls(modes: tuple[LocalClient, AppState]) -> None:
    """Switching to Simulator works; controls merge and are rejected elsewhere."""
    client, _ = modes
    assert client.post("/api/mode", json={"mode": "simulator"}).json()["mode"] == "simulator"

    resp = client.post("/api/sim/controls", json={"turnRateDps": 3.0, "airspeedKn": 150.0})
    assert resp.status_code == 200
    controls = resp.json()
    assert controls["turnRateDps"] == 3.0 and controls["airspeedKn"] == 150.0

    # A partial update keeps the unset fields.
    again = client.post("/api/sim/controls", json={"verticalSpeedFpm": 500.0}).json()
    assert again["airspeedKn"] == 150.0 and again["verticalSpeedFpm"] == 500.0

    assert client.post("/api/sim/reset").status_code == 200


def test_sim_controls_rejected_outside_simulator(modes: tuple[LocalClient, AppState]) -> None:
    """Driving the simulator while in Live is a 422."""
    client, _ = modes
    assert client.post("/api/sim/controls", json={"airspeedKn": 100.0}).status_code == 422


def test_playback_load_and_transport(modes: tuple[LocalClient, AppState]) -> None:
    """Switching to Playback loads the file; transport commands drive it."""
    client, _ = modes
    resp = client.post("/api/mode", json={"mode": "playback", "file": "flight.nmea"})
    assert resp.status_code == 200
    transport = resp.json()["transport"]
    assert transport["state"] == "stopped"
    assert transport["totalS"] == 3.0
    assert transport["fileName"] == "flight.nmea"

    assert client.post("/api/playback/transport", json={"action": "play"}).status_code == 200
    assert client.get("/api/status").json()["mode"]["transport"]["state"] == "playing"
    paused = client.post("/api/playback/transport", json={"action": "pause"}).json()
    assert paused["transport"]["state"] == "paused"
    seeked = client.post("/api/playback/transport", json={"action": "seek", "elapsedS": 1.5}).json()
    assert seeked["transport"]["elapsedS"] == 1.5
    sped = client.post("/api/playback/transport", json={"action": "speed", "speed": 2.0}).json()
    assert sped["transport"]["speed"] == 2.0


def test_playback_without_file_is_idle_and_missing_file_404s(
    modes: tuple[LocalClient, AppState],
) -> None:
    """Entering Playback with no file is allowed (idle); a missing file is a 404."""
    client, _ = modes
    idle = client.post("/api/mode", json={"mode": "playback"})
    assert idle.status_code == 200
    assert idle.json()["transport"]["totalS"] == 0.0  # nothing loaded yet
    assert (
        client.post("/api/mode", json={"mode": "playback", "file": "nope.nmea"}).status_code == 404
    )


def test_playback_transport_rejected_outside_playback(modes: tuple[LocalClient, AppState]) -> None:
    """A transport command while not in Playback is a 422."""
    client, _ = modes
    assert client.post("/api/playback/transport", json={"action": "play"}).status_code == 422


def test_list_playback_logs(modes: tuple[LocalClient, AppState]) -> None:
    """The recordings list surfaces the .nmea files on the active device."""
    client, _ = modes
    logs = client.get("/api/playback/logs").json()["logs"]
    assert any(entry["name"] == "flight.nmea" for entry in logs)


def test_import_recording_appears_in_the_list_and_replays(
    modes: tuple[LocalClient, AppState],
) -> None:
    """A PUT-uploaded recording is stored, listed, and loadable for playback."""
    client, _ = modes
    body = _recording(4)
    resp = client.put("/api/playback/recordings/imported flight.nmea", content=body)
    assert resp.status_code == 200
    assert resp.json()["name"] == "imported-flight.nmea"  # name sanitised, .nmea kept

    listed = [e["name"] for e in client.get("/api/playback/logs").json()["logs"]]
    assert "imported-flight.nmea" in listed
    # It loads into the playback engine like any other recording.
    loaded = client.post("/api/mode", json={"mode": "playback", "file": "imported-flight.nmea"})
    assert loaded.status_code == 200
    assert loaded.json()["transport"]["fileName"] == "imported-flight.nmea"


def test_import_recording_forces_nmea_and_rejects_empty(
    modes: tuple[LocalClient, AppState],
) -> None:
    """A name without .nmea gets it appended; an empty body is a 422."""
    client, _ = modes
    ok = client.put("/api/playback/recordings/track42", content=_recording(1))
    assert ok.status_code == 200 and ok.json()["name"] == "track42.nmea"
    assert client.put("/api/playback/recordings/empty.nmea", content=b"").status_code == 422


def test_invalid_mode_is_rejected(modes: tuple[LocalClient, AppState]) -> None:
    client, _ = modes
    assert client.post("/api/mode", json={"mode": "bogus"}).status_code == 400


def test_recording_blocked_outside_live(modes: tuple[LocalClient, AppState]) -> None:
    """Starting a recording in Simulator/Playback is a 409 (they never log)."""
    client, _ = modes
    client.post("/api/mode", json={"mode": "simulator"})
    assert client.post("/api/logging", json={"enabled": True}).status_code == 409


def test_mode_endpoints_503_when_modes_disabled(tmp_path: Path) -> None:
    """Without a controller (modes off), the control endpoints report 503."""
    state = AppState()
    client = LocalClient(create_app(_config(tmp_path), state))  # no mode_controller
    assert client.get("/api/mode").json()["mode"] == "live"  # read still works
    assert client.post("/api/mode", json={"mode": "simulator"}).status_code == 503
    assert client.post("/api/sim/controls", json={"airspeedKn": 100.0}).status_code == 503


def test_playback_merges_the_pchr_twin(tmp_path: Path) -> None:
    """A separate-mode recording replays with its IMU: the .pchr twin is merged in."""
    state = AppState(device="internal", enabled=False)
    config = _config(tmp_path)
    logs = Path(config.logging.internal_dir)
    logs.mkdir(parents=True, exist_ok=True)
    recording = _recording(3).split(b"\r\n")
    gnss = [line for line in recording if line and not line.startswith(b"$PCHR")]
    imu = [line for line in recording if line.startswith(b"$PCHR")]
    (logs / "2026-07-01T12-00-00Z.nmea").write_bytes(b"\r\n".join(gnss) + b"\r\n")
    (logs / "2026-07-01T12-00-00Z.pchr").write_bytes(b"\r\n".join(imu) + b"\r\n")
    playback = PlaybackEngine(state, config.modes.playback)
    sim = SimEngine(state, config.modes.simulator)
    controller = ModeController(state, readers=[], sim_engine=sim, playback_engine=playback)
    client = LocalClient(create_app(config, state, mode_controller=controller))

    resp = client.post("/api/mode", json={"mode": "playback", "file": "2026-07-01T12-00-00Z.nmea"})
    assert resp.status_code == 200
    index = playback._index
    assert index.has_imu
    assert sum(1 for r in index.records if r.kind == "imu") == len(imu)
