"""Tests for the web request guard and upload hardening (ADR-0036)."""

from __future__ import annotations

from collections import namedtuple
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from starlette.websockets import WebSocketDisconnect

from flightdeck_pi.app_state import AppState
from flightdeck_pi.config import AppConfig, default_config
from flightdeck_pi.mode_controller import ModeController
from flightdeck_pi.playback.engine import PlaybackEngine
from flightdeck_pi.sim.engine import SimEngine
from flightdeck_pi.web import uploads
from flightdeck_pi.web.app import create_app
from flightdeck_pi.web.security import RequestGuard
from tests._helpers import LocalClient

_Usage = namedtuple("_Usage", "total used free")
_HOST = "http://localhost"
_WAYPOINT = {
    "kind": "waypoint",
    "id": "wp-1",
    "name": "A",
    "lat": 32.0,
    "lon": 34.9,
    "symbol": "●",
    "color": "#ff5a1f",
}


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


@pytest.fixture
def client(tmp_path: Path) -> LocalClient:
    return LocalClient(create_app(_config(tmp_path), AppState(device="internal", enabled=True)))


@pytest.fixture
def modes_client(tmp_path: Path) -> LocalClient:
    """An app with the mode controller wired up (for the recording-import route)."""
    state = AppState(device="internal", enabled=False)
    config = _config(tmp_path)
    controller = ModeController(
        state,
        readers=[],
        sim_engine=SimEngine(state, config.modes.simulator),
        playback_engine=PlaybackEngine(state, config.modes.playback),
    )
    return LocalClient(create_app(config, state, mode_controller=controller))


# --------------------------------------------------------------------------- #
# Same-origin writes (H1)                                                     #
# --------------------------------------------------------------------------- #


def test_cross_origin_post_is_refused(client: LocalClient) -> None:
    """A browser POST from a foreign page (e.g. an ad) cannot change device state."""
    resp = client.post(
        "/api/logging", json={"enabled": False}, headers={"Origin": "http://evil.example"}
    )
    assert resp.status_code == 403


def test_same_origin_post_is_allowed(client: LocalClient) -> None:
    """The device's own UI (Origin == Host) works as before."""
    resp = client.post("/api/logging", json={"enabled": False}, headers={"Origin": _HOST})
    assert resp.status_code == 200


def test_post_without_origin_or_referer_is_allowed(client: LocalClient) -> None:
    """Non-browser clients (curl, scripts, agents) send neither header and still work."""
    assert client.post("/api/logging", json={"enabled": False}).status_code == 200


@pytest.mark.parametrize(
    "headers",
    [
        {"Origin": "null"},
        {"Referer": "http://evil.example/page"},
        {"Origin": "http://localhost:9999"},
    ],
)
def test_foreign_origin_variants_are_refused(client: LocalClient, headers: dict[str, str]) -> None:
    """A sandboxed page, a foreign Referer, or a different port are all foreign."""
    resp = client.post("/api/logging", json={"enabled": False}, headers=headers)
    assert resp.status_code == 403


@pytest.mark.parametrize("method", ["put", "delete"])
def test_cross_origin_put_and_delete_are_refused(client: LocalClient, method: str) -> None:
    """Every state-changing method is guarded, not just POST."""
    kwargs: dict[str, Any] = {"headers": {"Origin": "http://evil.example"}}
    if method == "put":
        kwargs["json"] = {"objects": []}
    resp = getattr(client, method)("/api/objects", **kwargs)
    assert resp.status_code == 403


def test_post_body_must_be_json(client: LocalClient) -> None:
    """A text/plain body (what a no-cors fetch can send) is refused with 415."""
    resp = client.post(
        "/api/logging",
        content=b'{"enabled": false}',
        headers={"Content-Type": "text/plain"},
    )
    assert resp.status_code == 415


def test_untrusted_host_is_refused(client: LocalClient) -> None:
    """A Host header outside web.allowed_hosts is refused (DNS-rebinding guard)."""
    resp = client.get("/api/status", headers={"Host": "attacker.example"})
    assert resp.status_code == 400


def test_hotspot_gateway_ip_is_always_trusted(client: LocalClient) -> None:
    """The hotspot gateway address works without listing it in allowed_hosts."""
    assert client.get("/api/status", headers={"Host": "192.168.4.1:8080"}).status_code == 200


@pytest.mark.parametrize("host", ["172.20.10.4:8080", "10.0.0.7", "[fe80::1]:8080", "[::1]"])
def test_ip_literal_hosts_are_allowed(client: LocalClient, host: str) -> None:
    """A bare IP can't come from DNS rebinding, so the UI works by IP on any network."""
    assert client.get("/api/status", headers={"Host": host}).status_code == 200


@pytest.mark.parametrize("host", ["1.2.3.4.evil.example", "evil.example:8080", "1.2.3.4x"])
def test_ip_lookalike_hosts_are_still_refused(client: LocalClient, host: str) -> None:
    assert client.get("/api/status", headers={"Host": host}).status_code == 400


def test_page_scripts_and_styles_must_revalidate(client: LocalClient) -> None:
    """The page, scripts and styles carry no-cache so an update never mixes versions."""
    for path in ("/", "/app.js", "/css/base.css"):
        assert client.get(path).headers.get("cache-control") == "no-cache", path
    assert "cache-control" not in client.get("/api/status").headers


def test_websocket_from_foreign_origin_is_refused(client: LocalClient) -> None:
    """No foreign page can stream live position over /ws."""
    with pytest.raises(WebSocketDisconnect) as denied:  # noqa: SIM117 - the context is the act
        with client.websocket_connect("/ws", headers={"Origin": "http://evil.example"}):
            pass
    assert denied.value.code == 1008  # policy violation; a real server answers 403


def test_websocket_from_own_origin_is_accepted(client: LocalClient) -> None:
    """The device's own UI still gets telemetry."""
    with client.websocket_connect("/ws", headers={"Origin": _HOST}) as ws:
        assert "status" in ws.receive_json()


# --------------------------------------------------------------------------- #
# Body cap (M6)                                                               #
# --------------------------------------------------------------------------- #


def _echo_app() -> FastAPI:
    app = FastAPI()

    @app.post("/echo")
    def echo(doc: dict[str, Any]) -> dict[str, Any]:
        return doc

    app.add_middleware(RequestGuard, max_body_bytes=64)
    return app


def test_oversized_json_body_is_refused() -> None:
    """A body over the cap gets 413 before the route sees it."""
    resp = LocalClient(_echo_app()).post("/echo", json={"x": "y" * 200})
    assert resp.status_code == 413


def test_oversized_chunked_body_is_refused() -> None:
    """A body with no Content-Length is still capped while it is read."""

    def chunks() -> Any:
        yield b'{"x": "'
        yield b"y" * 200
        yield b'"}'

    resp = LocalClient(_echo_app()).post(
        "/echo", content=chunks(), headers={"Content-Type": "application/json"}
    )
    assert resp.status_code == 413


def test_small_json_body_passes_through_intact() -> None:
    """A body under the cap reaches the route unchanged."""
    resp = LocalClient(_echo_app()).post("/echo", json={"x": 1})
    assert resp.status_code == 200
    assert resp.json() == {"x": 1}


# --------------------------------------------------------------------------- #
# Map-object display fields (H2)                                              #
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize(
    "bad",
    [
        {"color": 'x"><img src=x onerror=alert(1)>'},
        {"color": "red"},
        {"symbol": "<script>alert(1)</script>"},
    ],
)
def test_map_objects_reject_html_in_display_fields(
    client: LocalClient, bad: dict[str, str]
) -> None:
    """symbol/color are drawn as HTML on the map, so only safe values are stored."""
    resp = client.put("/api/objects", json={"objects": [_WAYPOINT | bad]})
    assert resp.status_code == 422


def test_map_objects_accept_editor_values(client: LocalClient) -> None:
    """A waypoint from the Layers editor (fixed symbol, #rrggbb colour) is stored."""
    assert client.put("/api/objects", json={"objects": [_WAYPOINT]}).status_code == 200
    assert client.get("/api/objects").json()["objects"][0]["symbol"] == "●"


# --------------------------------------------------------------------------- #
# Upload hardening (M1, M2)                                                   #
# --------------------------------------------------------------------------- #


def test_import_never_overwrites_an_existing_recording(
    modes_client: LocalClient, tmp_path: Path
) -> None:
    """A same-named import is a 409 and the original recording is untouched."""
    logs = tmp_path / "logs"
    logs.mkdir(parents=True, exist_ok=True)
    original = logs / "flight.nmea"
    original.write_bytes(b"$GPGGA,original\r\n")
    resp = modes_client.put("/api/playback/recordings/flight.nmea", content=b"$GPGGA,new\r\n")
    assert resp.status_code == 409
    assert original.read_bytes() == b"$GPGGA,original\r\n"


def test_upload_stops_when_disk_drops_below_floor_mid_stream(
    modes_client: LocalClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Free space is re-checked while streaming, so an upload can't fill the disk."""
    readings = iter([10**12, 0])  # plenty at the start, then the volume fills up
    monkeypatch.setattr(uploads, "_RECHECK_EVERY_BYTES", 16)
    monkeypatch.setattr(
        "flightdeck_pi.web.uploads.shutil.disk_usage", lambda _: _Usage(0, 0, next(readings))
    )
    resp = modes_client.put("/api/playback/recordings/big.nmea", content=b"x" * 64)
    assert resp.status_code == 507
    assert not list((tmp_path / "logs").glob("big.nmea*"))  # no partial file left
