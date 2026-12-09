"""Tests for the FastAPI web layer (REST + WebSocket) via LocalClient."""

from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path

import pytest

from flightdeck_pi.adsb_model import Aircraft
from flightdeck_pi.app_state import AppState
from flightdeck_pi.config import AppConfig, default_config
from flightdeck_pi.parser import validate
from flightdeck_pi.web.app import _iter_charts, _safe_name, _status_payload, create_app
from tests._helpers import LocalClient


def _config(tmp_path: Path) -> AppConfig:
    """A config with logging paths under tmp_path and a fast WS refresh."""
    base = default_config()
    return replace(
        base,
        logging=replace(
            base.logging,
            internal_dir=str(tmp_path / "logs"),
            external_mount=str(tmp_path / "usb"),
            state_file=str(tmp_path / "state.json"),
        ),
        web=replace(base.web, refresh_hz=50.0),
    )


@pytest.fixture
def client_and_state(tmp_path: Path) -> tuple[LocalClient, AppState, AppConfig]:
    state = AppState(device="internal", enabled=True)
    config = _config(tmp_path)
    return LocalClient(create_app(config, state)), state, config


def test_status_reflects_applied_nmea(
    client_and_state: tuple[LocalClient, AppState, AppConfig],
) -> None:
    """GET /api/status mirrors the GNSS state, including a fix from a GGA."""
    client, state, _ = client_and_state
    before = client.get("/api/status").json()
    assert before["status"]["hasFix"] is False

    parsed = validate("$GPGGA,123519,4807.038,N,01131.000,E,1,08,0.9,545.4,M,46.9,M,,*47")
    assert parsed is not None
    state.gnss.apply_nmea(parsed)

    after = client.get("/api/status").json()
    assert after["status"]["hasFix"] is True
    assert after["status"]["fixQuality"] == "GPS"
    assert after["status"]["satsInUse"] == 8


def test_status_includes_ground_speed_and_course(
    client_and_state: tuple[LocalClient, AppState, AppConfig],
) -> None:
    """RMC ground speed + course surface in the status payload for the Map tab."""
    client, state, _ = client_and_state
    rmc = validate("$GPRMC,123519,A,4807.038,N,01131.000,E,022.4,084.4,230394,003.1,W*6A")
    assert rmc is not None
    state.gnss.apply_nmea(rmc)

    status = client.get("/api/status").json()["status"]
    assert status["groundSpeedKn"] == 22.4
    assert status["courseDeg"] == 84.4


def test_websocket_pushes_status(
    client_and_state: tuple[LocalClient, AppState, AppConfig],
) -> None:
    """The WebSocket pushes at least one status snapshot."""
    client, _, _ = client_and_state
    with client.websocket_connect("/ws") as ws:
        message = ws.receive_json()
    assert "status" in message
    assert "logging" in message


def _connection(state: AppState, *, now: float, window: float = 5.0) -> dict[str, bool]:
    """Render the connection block from the current state at a fixed clock."""
    payload = _status_payload(
        state.snapshot(),
        now_monotonic=now,
        gps_stale_s=window,
        imu_stale_s=window,
        adsb_stale_s=window,
    )
    connection: dict[str, bool] = payload["connection"]
    return connection


def test_connection_gps_needs_port_open_and_fresh_bytes() -> None:
    """GPS is connected only when the port is open AND bytes are recent."""
    state = AppState()
    state.gnss.set_connected(connected=True)
    state.gnss.record_serial_bytes(100, ts_monotonic=10.0)

    # Within the window: connected. Past it: stale -> disconnected.
    assert _connection(state, now=12.0)["gps"] is True
    assert _connection(state, now=20.0)["gps"] is False

    # Fresh bytes but the port has dropped -> not connected.
    state.gnss.set_connected(connected=False)
    assert _connection(state, now=10.5)["gps"] is False


def test_connection_imu_follows_pchra_freshness() -> None:
    """IMU is connected while $PCHRA keeps arriving and reverts when it stops."""
    state = AppState()
    assert _connection(state, now=1.0)["imu"] is False  # never seen
    state.sensors.apply_pchra("$PCHRA,10.0,1.0,2.0,180.0,*5F", ts_monotonic=10.0)
    assert _connection(state, now=12.0)["imu"] is True
    assert _connection(state, now=20.0)["imu"] is False  # stream went stale


def test_imu_payload_null_when_disconnected() -> None:
    """The imu angles object is null unless the IMU is currently connected."""
    state = AppState()
    state.sensors.apply_pchra("$PCHRA,10.0,1.0,2.0,180.0,*5F", ts_monotonic=10.0)
    fresh = _status_payload(state.snapshot(), now_monotonic=12.0, imu_stale_s=5.0)
    assert fresh["imu"] is not None
    assert fresh["imu"]["rollDeg"] == 1.0
    stale = _status_payload(state.snapshot(), now_monotonic=99.0, imu_stale_s=5.0)
    assert stale["imu"] is None  # hidden in the UI


def test_imu_payload_unaided_when_fusion_idle() -> None:
    """With no fusion step, the imu block is the raw UM7 attitude, mode UNAIDED."""
    state = AppState()
    state.sensors.apply_pchra("$PCHRA,10.0,1.0,2.0,180.0,*5F", ts_monotonic=10.0)
    payload = _status_payload(state.snapshot(), now_monotonic=12.0, imu_stale_s=5.0)
    assert payload["imu"]["fusionMode"] == "UNAIDED"
    assert payload["imu"]["headingIsTrue"] is False
    assert payload["imu"]["rollDeg"] == 1.0


def test_imu_payload_uses_fused_state_when_fresh() -> None:
    """A fresh AhrsState drives the imu block, exposing fusionMode and GPS track."""
    from flightdeck_pi.ahrs_fusion import AhrsState, FusionMode

    state = AppState()
    state.sensors.apply_pchra("$PCHRA,10.0,1.0,2.0,180.0,*5F", ts_monotonic=10.0)
    state.sensors.apply_ahrs(
        AhrsState(
            roll_deg=12.0,
            pitch_deg=-3.0,
            heading_deg=95.0,
            heading_is_true=True,
            gps_track_deg=95.0,
            mag_heading_deg=180.0,
            mode=FusionMode.FUSED,
        ),
        ts_monotonic=10.0,
    )
    imu = _status_payload(state.snapshot(), now_monotonic=12.0, imu_stale_s=5.0)["imu"]
    assert imu["fusionMode"] == "FUSED"
    assert imu["headingIsTrue"] is True
    assert imu["rollDeg"] == 12.0
    assert imu["headingDeg"] == pytest.approx(95.0)  # GPS-true: no mounting offset applied
    assert imu["gpsTrackDeg"] == 95.0


def test_connection_adsb_and_traffic_payload() -> None:
    """ADS-B is connected after a fresh poll; aircraft surface in the payload."""
    state = AppState()
    assert _connection(state, now=1.0)["adsb"] is False
    state.sensors.update_adsb(
        (Aircraft(hex="abc123", flight="TEST1", lat=1.0, lon=2.0, alt_ft=10000.0),),
        ts_monotonic=10.0,
    )
    payload = _status_payload(state.snapshot(), now_monotonic=12.0, adsb_stale_s=5.0)
    assert payload["connection"]["adsb"] is True
    assert payload["adsb"]["aircraft"][0]["hex"] == "abc123"
    assert payload["adsb"]["aircraft"][0]["altFt"] == 10000.0
    # Past the window the tile hides, even though the last targets remain.
    assert _connection(state, now=99.0)["adsb"] is False


def test_post_logging_updates_and_persists(
    client_and_state: tuple[LocalClient, AppState, AppConfig],
) -> None:
    """POST /api/logging changes state and writes it to the state file."""
    client, state, config = client_and_state
    response = client.post("/api/logging", json={"device": "external", "enabled": False})
    assert response.status_code == 200
    body = response.json()
    assert body["device"] == "external"
    assert body["enabled"] is False
    assert state.snapshot().logging.device == "external"
    assert Path(config.logging.state_file).exists()  # persisted for next restart


def test_post_logging_sets_and_persists_imu_log_mode(
    client_and_state: tuple[LocalClient, AppState, AppConfig],
) -> None:
    """The IMU log mode is a server setting: applied, echoed and persisted."""
    client, state, config = client_and_state
    body = client.post("/api/logging", json={"imuLogMode": "separate"}).json()
    assert body["imuLogMode"] == "separate"
    assert state.snapshot().logging.imu_log_mode == "separate"
    assert json.loads(Path(config.logging.state_file).read_text())["imuLogMode"] == "separate"
    assert client.get("/api/status").json()["logging"]["imuLogMode"] == "separate"
    assert client.post("/api/logging", json={"imuLogMode": "both"}).status_code == 400


def test_post_logging_rejects_bad_device(
    client_and_state: tuple[LocalClient, AppState, AppConfig],
) -> None:
    """An unknown device is a 400."""
    client, _, _ = client_and_state
    assert client.post("/api/logging", json={"device": "floppy"}).status_code == 400


def test_charts_endpoint_returns_a_list(
    client_and_state: tuple[LocalClient, AppState, AppConfig],
) -> None:
    """GET /api/charts returns a (possibly empty) list of charts."""
    client, _, _ = client_and_state
    body = client.get("/api/charts").json()
    assert isinstance(body["charts"], list)


def test_iter_charts_reads_chart_json(tmp_path: Path) -> None:
    """A pre-tiled chart is discovered from its chart.json; bad ones are skipped."""
    good = tmp_path / "charts" / "demo"
    good.mkdir(parents=True)
    (good / "chart.json").write_text(
        json.dumps({"name": "Demo", "bounds": [[1, 2], [3, 4]], "minZoom": 8, "maxZoom": 12})
    )
    bad = tmp_path / "charts" / "bad"
    bad.mkdir()
    (bad / "chart.json").write_text("{ not json")

    charts = _iter_charts(tmp_path)
    assert len(charts) == 1
    chart = charts[0]
    assert chart["id"] == "demo"
    assert chart["name"] == "Demo"
    assert chart["bounds"] == [[1, 2], [3, 4]]
    assert chart["maxZoom"] == 12
    assert chart["url"] == "charts/demo/{z}/{x}/{y}.png"


def test_iter_charts_missing_dir_is_empty(tmp_path: Path) -> None:
    """No charts directory yields an empty list (never raises)."""
    assert _iter_charts(tmp_path) == []


def test_objects_persist_across_the_api(
    client_and_state: tuple[LocalClient, AppState, AppConfig],
) -> None:
    """The map-objects document round-trips and persists (survives a restart)."""
    client, _, config = client_and_state
    assert client.get("/api/objects").json()["objects"] == []  # nothing yet

    objects = [
        {
            "kind": "waypoint",
            "name": "TLV",
            "symbol": "▲",
            "color": "#ff5a1f",
            "lat": 32.0,
            "lon": 34.8,
        },
        {
            "kind": "track",
            "name": "Leg 1",
            "color": "#d6392a",
            "latlngs": [[32.0, 34.8], [32.1, 34.9]],
        },
    ]
    assert client.put("/api/objects", json={"objects": objects}).json()["saved"] == 2

    # A fresh app over the SAME config (a "restart") still sees them.
    restarted = LocalClient(create_app(config, AppState()))
    restored = restarted.get("/api/objects").json()["objects"]
    assert restored == objects


def test_overlay_tiff_persists_across_the_api(
    client_and_state: tuple[LocalClient, AppState, AppConfig],
) -> None:
    """An overlay GeoTIFF uploads (raw body), lists, downloads, and deletes."""
    client, _, _ = client_and_state
    assert client.get("/api/overlays").json()["overlays"] == []

    put = client.put("/api/overlays/my chart", content=b"II*\x00fake-tiff-bytes")
    assert put.status_code == 200
    oid = put.json()["id"]  # sanitised id

    assert any(o["id"] == oid for o in client.get("/api/overlays").json()["overlays"])
    got = client.get(f"/api/overlays/{oid}")
    assert got.status_code == 200
    assert got.content.startswith(b"II")  # the raw file comes back

    assert client.delete(f"/api/overlays/{oid}").status_code == 200
    assert client.get(f"/api/overlays/{oid}").status_code == 404


def test_delete_missing_chart_is_404(
    client_and_state: tuple[LocalClient, AppState, AppConfig],
) -> None:
    """Deleting a chart that does not exist is a 404, not a crash."""
    client, _, _ = client_and_state
    assert client.delete("/api/charts/does-not-exist").status_code == 404


def test_safe_name_blocks_path_traversal() -> None:
    """Layer/chart ids are sanitised so they can't escape their directory."""
    assert "/" not in _safe_name("../../etc/passwd")
    assert ".." not in _safe_name("..")


def test_devices_endpoint_lists_internal(
    client_and_state: tuple[LocalClient, AppState, AppConfig],
) -> None:
    """GET /api/devices always includes an available internal device."""
    client, _, _ = client_and_state
    devices = {d["id"]: d for d in client.get("/api/devices").json()["devices"]}
    assert devices["internal"]["available"] is True


def test_file_list_download_and_delete(
    client_and_state: tuple[LocalClient, AppState, AppConfig],
) -> None:
    """Files in the active device dir can be listed, downloaded, and deleted."""
    client, _, config = client_and_state
    logs = Path(config.logging.internal_dir)
    logs.mkdir(parents=True)
    (logs / "2026-06-07.nmea").write_bytes(b"$GPGGA,test*00\r\n")

    listing = client.get("/api/files").json()["files"]
    assert listing[0]["name"] == "2026-06-07.nmea"

    download = client.get("/api/files/2026-06-07.nmea")
    assert download.status_code == 200
    assert download.content == b"$GPGGA,test*00\r\n"

    assert client.delete("/api/files/2026-06-07.nmea").status_code == 200
    assert not (logs / "2026-06-07.nmea").exists()


def test_active_recording_cannot_be_deleted(
    client_and_state: tuple[LocalClient, AppState, AppConfig],
) -> None:
    """Deleting the file being recorded (or its .pchr twin) is refused with 409."""
    client, state, config = client_and_state
    logs = Path(config.logging.internal_dir)
    logs.mkdir(parents=True)
    for name in ("2026-01-01T10-00-00Z.nmea", "2026-01-01T10-00-00Z.pchr", "old.nmea"):
        (logs / name).write_bytes(b"$X\r\n")
    state.recording.record_log_file("2026-01-01T10-00-00Z.nmea")  # recording into this one

    assert client.delete("/api/files/2026-01-01T10-00-00Z.nmea").status_code == 409
    assert client.delete("/api/files/2026-01-01T10-00-00Z.pchr").status_code == 409
    assert (logs / "2026-01-01T10-00-00Z.nmea").exists()
    assert client.delete("/api/files/old.nmea").status_code == 200

    state.recording.stop()  # once stopped, the finished file can be deleted
    assert client.delete("/api/files/2026-01-01T10-00-00Z.nmea").status_code == 200


def test_devices_require_a_real_mount_for_external(
    client_and_state: tuple[LocalClient, AppState, AppConfig],
) -> None:
    """An empty mount-point folder is not a USB drive: external stays unavailable."""
    client, _, config = client_and_state
    Path(config.logging.external_mount).mkdir(parents=True)  # folder, nothing mounted
    devices = {d["id"]: d for d in client.get("/api/devices").json()["devices"]}
    assert devices["external"]["available"] is False


def test_missing_or_unsafe_file_is_404(
    client_and_state: tuple[LocalClient, AppState, AppConfig],
) -> None:
    """A missing file and a traversal attempt both 404 (never escape the dir)."""
    client, _, _ = client_and_state
    assert client.get("/api/files/nope.nmea").status_code == 404
    assert client.get("/api/files/..%2F..%2Fetc.nmea").status_code == 404


def test_root_serves_frontend(
    client_and_state: tuple[LocalClient, AppState, AppConfig],
) -> None:
    """The bundled frontend (web/static/index.html) is served at the root."""
    client, _, _ = client_and_state
    response = client.get("/")
    assert response.status_code == 200
    assert "text/html" in response.headers["content-type"]
    assert "FlightDeck Pi" in response.text


def test_api_routes_take_precedence_over_static_mount(
    client_and_state: tuple[LocalClient, AppState, AppConfig],
) -> None:
    """The static mount at '/' must not shadow the JSON API routes."""
    client, _, _ = client_and_state
    assert client.get("/api/status").headers["content-type"].startswith("application/json")


# --------------------------------------------------------------------------- #
# Flight plan + navigation (the same REST surface humans and AI agents use).   #
# --------------------------------------------------------------------------- #


def _nmea(body: str) -> str:
    """Build a checksummed NMEA sentence from its body (between '$' and '*')."""
    checksum = 0
    for ch in body:
        checksum ^= ord(ch)
    return f"${body}*{checksum:02X}"


def _feed_fix(state: AppState) -> None:
    """Apply a GPS fix at (0,0), 100 m elevation, 100 kt on a 090 track."""
    gga = validate(_nmea("GPGGA,123519,0000.0000,N,00000.0000,E,1,08,0.9,100.0,M,,M,,"))
    rmc = validate(_nmea("GPRMC,123519,A,0000.0000,N,00000.0000,E,100.0,090.0,230394,,"))
    assert gga is not None and rmc is not None
    state.gnss.apply_nmea(gga)
    state.gnss.apply_nmea(rmc)


def test_put_flightplan_with_explicit_coords_activates_and_shows_in_nav(
    client_and_state: tuple[LocalClient, AppState, AppConfig],
) -> None:
    """PUT a route → it activates and surfaces as the nav block route."""
    client, _, _ = client_and_state
    body = {
        "points": [
            {"ident": "A", "lat": 0.0, "lon": 0.0, "targetAltFt": 1000},
            {"ident": "B", "lat": 0.0, "lon": 1.0, "targetAltFt": 5000, "altType": "above"},
        ]
    }
    assert client.put("/api/flightplan", json=body).status_code == 200
    nav = client.get("/api/status").json()["nav"]
    assert nav["active"] is True
    assert [leg["ident"] for leg in nav["route"]] == ["A", "B"]


def test_nav_guidance_appears_with_a_fix(
    client_and_state: tuple[LocalClient, AppState, AppConfig],
) -> None:
    """With a fix, the nav block carries live guidance + VNAV deviation."""
    client, state, _ = client_and_state
    client.put(
        "/api/flightplan",
        json={
            "points": [
                {"ident": "A", "lat": 0.0, "lon": 0.0, "targetAltFt": 1000},
                {"ident": "B", "lat": 0.0, "lon": 1.0, "targetAltFt": 5000},
            ]
        },
    )
    _feed_fix(state)
    nav = client.get("/api/status").json()["nav"]
    assert nav["toWaypoint"] == "B"
    assert abs(nav["desiredTrackDeg"] - 90.0) < 1.0
    assert nav["phase"] == "ENR" and nav["cdiScaleNm"] == 2.0
    assert nav["vnavActive"] is True
    # GPS alt 100 m (~328 ft) is below the ~1000 ft target at leg start → negative.
    assert nav["verticalDeviationFt"] < 0


def test_nav_block_surfaces_vnav_toc_marker(
    client_and_state: tuple[LocalClient, AppState, AppConfig],
) -> None:
    """A climb leg surfaces a display-only TOC marker in the nav block (table-only)."""
    client, state, _ = client_and_state
    client.put(
        "/api/flightplan",
        json={
            "points": [
                {"ident": "A", "lat": 0.0, "lon": 0.0, "targetAltFt": 1000},
                {"ident": "B", "lat": 0.0, "lon": 1.0, "targetAltFt": 5000},
            ]
        },
    )
    _feed_fix(state)  # 100 kt ground speed paces the climb
    markers = client.get("/api/status").json()["nav"]["vnavMarkers"]
    toc = [m for m in markers if m["kind"] == "toc"]
    assert len(toc) == 1 and toc[0]["legIndex"] == 1
    assert toc[0]["altFt"] == 5000 and toc[0]["disFromPrevNm"] > 0


def test_put_flightplan_unknown_ident_is_422(
    client_and_state: tuple[LocalClient, AppState, AppConfig],
) -> None:
    """An ident with no coordinates that the navdb can't resolve is rejected."""
    client, _, _ = client_and_state
    r = client.put(
        "/api/flightplan",
        json={
            "points": [
                {"ident": "ZZNOPE"},
                {"ident": "ZZALSO"},
            ]
        },
    )
    assert r.status_code == 422
    assert "ZZNOPE" in r.json()["detail"]


def test_direct_to_requires_a_fix(
    client_and_state: tuple[LocalClient, AppState, AppConfig],
) -> None:
    """Direct-To needs a present position; without a fix it is a 409."""
    client, state, _ = client_and_state
    r = client.post("/api/flightplan/direct-to", json={"ident": "B", "lat": 0.0, "lon": 1.0})
    assert r.status_code == 409
    _feed_fix(state)
    ok = client.post("/api/flightplan/direct-to", json={"ident": "B", "lat": 0.0, "lon": 1.0})
    assert ok.status_code == 200
    assert ok.json()["directTo"] is True
    assert [p["ident"] for p in ok.json()["points"]] == ["PPOS", "B"]


def test_clear_flightplan_removes_nav(
    client_and_state: tuple[LocalClient, AppState, AppConfig],
) -> None:
    """DELETE clears navigation; the nav block goes null."""
    client, _, _ = client_and_state
    client.put(
        "/api/flightplan",
        json={
            "points": [
                {"ident": "A", "lat": 0.0, "lon": 0.0},
                {"ident": "B", "lat": 0.0, "lon": 1.0},
            ]
        },
    )
    assert client.delete("/api/flightplan").json()["cleared"] is True
    assert client.get("/api/status").json()["nav"] is None


def test_saved_plan_library_crud_and_activate(
    client_and_state: tuple[LocalClient, AppState, AppConfig],
) -> None:
    """Save → list → activate (load + EXEC) → delete a named plan."""
    client, _, _ = client_and_state
    client.put(
        "/api/flightplans/demo",
        json={
            "points": [
                {"ident": "A", "lat": 0.0, "lon": 0.0},
                {"ident": "B", "lat": 0.0, "lon": 1.0},
            ]
        },
    )
    listed = client.get("/api/flightplans").json()["plans"]
    assert any(p["name"] == "demo" and p["legs"] == 1 for p in listed)
    act = client.post("/api/flightplans/demo/activate")
    assert act.status_code == 200 and act.json()["active"] is True
    assert client.get("/api/status").json()["nav"]["active"] is True
    assert client.delete("/api/flightplans/demo").status_code == 200
    assert client.get("/api/flightplans/demo").status_code == 404


def test_agent_can_build_route_from_idents_only(
    client_and_state: tuple[LocalClient, AppState, AppConfig],
) -> None:
    """The agent path: search → save by ident only → activate, no coords supplied.

    Uses real navdata idents (committed) so the backend resolves them. Proves an
    AI agent can navigate with identifiers alone, end to end, with no browser.
    """
    client, _, _ = client_and_state
    found = client.get("/api/navdb", params={"q": "LLBG"}).json()["results"]
    assert any(r["ident"] == "LLBG" for r in found)
    save = client.put(
        "/api/flightplans/agent",
        json={
            "points": [
                {"ident": "LLBG", "targetAltFt": 1200},
                {"ident": "BGN", "targetAltFt": 5000},
            ]
        },
    )
    assert save.status_code == 200
    # Coordinates were filled in by the navdb resolver.
    assert all(p["lat"] is not None for p in save.json()["points"])
    client.post("/api/flightplans/agent/activate")
    nav = client.get("/api/status").json()["nav"]
    assert [leg["ident"] for leg in nav["route"]] == ["LLBG", "BGN"]


def test_active_flightplan_persists_across_restart(tmp_path: Path) -> None:
    """A PUT survives a process restart (re-create_app loads flightplan.json)."""
    config = _config(tmp_path)
    first = LocalClient(create_app(config, AppState()))
    first.put(
        "/api/flightplan",
        json={
            "points": [
                {"ident": "A", "lat": 0.0, "lon": 0.0},
                {"ident": "B", "lat": 0.0, "lon": 1.0},
            ]
        },
    )
    # A brand-new state + app with the same config should restore the route.
    second = LocalClient(create_app(config, AppState()))
    restored = second.get("/api/flightplan").json()
    assert restored["active"] is True
    assert [p["ident"] for p in restored["points"]] == ["A", "B"]


# --- PR 2: web-layer robustness ---


def test_rejects_oversized_route(
    client_and_state: tuple[LocalClient, AppState, AppConfig],
) -> None:
    """A route past the points cap is rejected (would be re-serialised every tick)."""
    client, _, _ = client_and_state
    points = [{"ident": "A", "lat": 0.0, "lon": 0.0} for _ in range(1001)]
    assert client.put("/api/flightplan", json={"points": points}).status_code == 422


def test_rejects_out_of_range_coordinates(
    client_and_state: tuple[LocalClient, AppState, AppConfig],
) -> None:
    """A latitude outside [-90, 90] is rejected before it reaches the nav math."""
    client, _, _ = client_and_state
    body = {
        "points": [{"ident": "A", "lat": 999.0, "lon": 0.0}, {"ident": "B", "lat": 0.0, "lon": 1.0}]
    }
    assert client.put("/api/flightplan", json=body).status_code == 422


def test_rejects_out_of_range_active_leg(
    client_and_state: tuple[LocalClient, AppState, AppConfig],
) -> None:
    """An activeLeg beyond the number of legs is a 422, not a silent clamp."""
    client, _, _ = client_and_state
    body = {
        "points": [{"ident": "A", "lat": 0.0, "lon": 0.0}, {"ident": "B", "lat": 0.0, "lon": 1.0}],
        "activeLeg": 5,
    }
    assert client.put("/api/flightplan", json=body).status_code == 422


def test_rejects_empty_sanitised_plan_name(
    client_and_state: tuple[LocalClient, AppState, AppConfig],
) -> None:
    """A name that sanitises to empty (only special chars) is rejected, not collided."""
    client, _, _ = client_and_state
    body = {
        "points": [{"ident": "A", "lat": 0.0, "lon": 0.0}, {"ident": "B", "lat": 0.0, "lon": 1.0}]
    }
    assert client.put("/api/flightplans/!!!", json=body).status_code == 422


def test_overlay_upload_rejects_oversized(
    client_and_state: tuple[LocalClient, AppState, AppConfig],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """An upload past the byte ceiling is refused (can't fill the logging volume)."""
    import flightdeck_pi.web.routers.map_assets as map_assets

    client, _, _ = client_and_state
    monkeypatch.setattr(map_assets, "_MAX_OVERLAY_BYTES", 16)
    resp = client.put("/api/overlays/chart", content=b"x" * 64)
    assert resp.status_code == 413


def test_overlay_upload_refused_when_disk_low(
    client_and_state: tuple[LocalClient, AppState, AppConfig],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """If free space is below the floor, an overlay upload is refused up front (507)."""
    import flightdeck_pi.web.routers.map_assets as map_assets

    client, _, _ = client_and_state
    monkeypatch.setattr(map_assets, "_MIN_FREE_BYTES", 10**18)  # more than any real disk
    resp = client.put("/api/overlays/chart", content=b"data")
    assert resp.status_code == 507


def test_objects_round_trip(
    client_and_state: tuple[LocalClient, AppState, AppConfig],
) -> None:
    """Map objects persist and read back verbatim (atomic write)."""
    client, _, _ = client_and_state
    objects = [{"type": "waypoint", "name": "WP1"}, {"type": "track", "pts": [1, 2, 3]}]
    assert client.put("/api/objects", json={"objects": objects}).json()["saved"] == 2
    assert client.get("/api/objects").json()["objects"] == objects


def test_obs_engages_and_drives_the_nav_block(
    client_and_state: tuple[LocalClient, AppState, AppConfig],
) -> None:
    """POST /api/flightplan/obs engages OBS; with a fix the nav block reads OBS."""
    client, state, _ = client_and_state
    r = client.post(
        "/api/flightplan/obs", json={"ident": "VOR1", "lat": 0.0, "lon": 1.0, "course": 90}
    )
    assert r.status_code == 200
    assert r.json()["mode"] == "obs" and r.json()["obsCourseDeg"] == 90
    _feed_fix(state)  # aircraft at (0,0); station is due east on course 090
    nav = client.get("/api/status").json()["nav"]
    assert nav["mode"] == "obs" and nav["phase"] == "OBS"
    assert nav["toWaypoint"] == "VOR1"
    assert nav["toFrom"] == "TO"  # flying 090 toward the eastward station


def test_obs_redial_without_ident_keeps_station(
    client_and_state: tuple[LocalClient, AppState, AppConfig],
) -> None:
    """Re-dialing the course only (the course-bug path) keeps the current station."""
    client, _, _ = client_and_state
    client.post("/api/flightplan/obs", json={"ident": "VOR1", "lat": 0.0, "lon": 1.0, "course": 90})
    r = client.post("/api/flightplan/obs", json={"course": 270})
    assert r.status_code == 200
    assert r.json()["obsCourseDeg"] == 270
    assert [p["ident"] for p in r.json()["points"]] == ["VOR1"]


def test_obs_redial_without_a_station_is_409(
    client_and_state: tuple[LocalClient, AppState, AppConfig],
) -> None:
    """A course-only re-dial with no OBS engaged has no station → 409."""
    client, _, _ = client_and_state
    assert client.post("/api/flightplan/obs", json={"course": 270}).status_code == 409


def test_obs_disabled_in_config_is_403(tmp_path: Path) -> None:
    """With nav.obs_enabled false the endpoint refuses to engage OBS."""
    base = _config(tmp_path)
    config = replace(base, nav=replace(base.nav, obs_enabled=False))
    client = LocalClient(create_app(config, AppState()))
    r = client.post(
        "/api/flightplan/obs", json={"ident": "V", "lat": 0.0, "lon": 1.0, "course": 90}
    )
    assert r.status_code == 403


def test_obs_plan_persists_across_restart(tmp_path: Path) -> None:
    """An engaged OBS radial is restored after a restart (single station + course)."""
    config = _config(tmp_path)
    c1 = LocalClient(create_app(config, AppState()))
    c1.post("/api/flightplan/obs", json={"ident": "VOR1", "lat": 0.0, "lon": 1.0, "course": 123})
    # A fresh app over the same state dir restores the OBS plan.
    plan = LocalClient(create_app(config, AppState())).get("/api/flightplan").json()
    assert plan["mode"] == "obs" and plan["obsCourseDeg"] == 123
    assert [p["ident"] for p in plan["points"]] == ["VOR1"]


def test_obs_without_ident_uses_active_waypoint(
    client_and_state: tuple[LocalClient, AppState, AppConfig],
) -> None:
    """The PFD NAV toggle POSTs only a course; OBS engages to the active TO waypoint."""
    client, _, _ = client_and_state
    client.put(
        "/api/flightplan",
        json={
            "points": [
                {"ident": "A", "lat": 0.0, "lon": 0.0},
                {"ident": "B", "lat": 0.0, "lon": 1.0},
            ]
        },
    )
    r = client.post("/api/flightplan/obs", json={"course": 90})
    assert r.status_code == 200
    # Active leg 1 runs A→B, so the TO waypoint (the OBS station) is B.
    assert r.json()["mode"] == "obs" and r.json()["obsCourseDeg"] == 90
    assert [p["ident"] for p in r.json()["points"]] == ["B"]


def test_resume_route_restores_the_pre_obs_route(
    client_and_state: tuple[LocalClient, AppState, AppConfig],
) -> None:
    """NAV→FMS: resume leaves OBS and restores the route it was engaged from."""
    client, _, _ = client_and_state
    client.put(
        "/api/flightplan",
        json={
            "points": [
                {"ident": "A", "lat": 0.0, "lon": 0.0},
                {"ident": "B", "lat": 0.0, "lon": 1.0},
            ]
        },
    )
    client.post("/api/flightplan/obs", json={"course": 90})  # engage NAV from the route
    r = client.post("/api/flightplan/resume")
    assert r.status_code == 200
    assert r.json()["mode"] == "normal"
    assert [p["ident"] for p in r.json()["points"]] == ["A", "B"]


def test_resume_without_a_stashed_route_is_409(
    client_and_state: tuple[LocalClient, AppState, AppConfig],
) -> None:
    """Resume with nothing to restore (OBS engaged without a prior route) is a 409."""
    client, _, _ = client_and_state
    client.post("/api/flightplan/obs", json={"ident": "V", "lat": 0.0, "lon": 1.0, "course": 90})
    assert client.post("/api/flightplan/resume").status_code == 409


def test_put_flightplan_approach_activates_approach_mode(
    client_and_state: tuple[LocalClient, AppState, AppConfig],
) -> None:
    """PUT with approach:true (an approach appended to the destination) → approach mode."""
    client, _, _ = client_and_state
    body = {
        "points": [
            {"ident": "A", "lat": 0.0, "lon": 0.0},
            {"ident": "LLBG", "lat": 0.0, "lon": 1.0, "kind": "airport"},
            {"ident": "RW26", "lat": 0.0, "lon": 1.1, "kind": "approach"},
        ],
        "approach": True,
    }
    assert client.put("/api/flightplan", json=body).status_code == 200
    assert client.get("/api/flightplan").json()["mode"] == "approach"


def test_put_flightplan_approach_disabled_in_config_is_403(tmp_path: Path) -> None:
    """With nav.approach_enabled false, an approach PUT is refused."""
    base = _config(tmp_path)
    config = replace(base, nav=replace(base.nav, approach_enabled=False))
    client = LocalClient(create_app(config, AppState()))
    body = {
        "points": [
            {"ident": "A", "lat": 0.0, "lon": 0.0},
            {"ident": "B", "lat": 0.0, "lon": 1.0},
        ],
        "approach": True,
    }
    assert client.put("/api/flightplan", json=body).status_code == 403


def test_vprofile_defaults_and_update_reflect_in_telemetry(
    client_and_state: tuple[LocalClient, AppState, AppConfig],
) -> None:
    """The VNAV standards default to 3°/750 fpm, are settable, and show in telemetry."""
    client, _, _ = client_and_state
    assert client.get("/api/nav/vprofile").json() == {"descentAngleDeg": 3.0, "climbRateFpm": 750.0}
    r = client.post("/api/nav/vprofile", json={"descentAngleDeg": 3.5, "climbRateFpm": 500})
    assert r.status_code == 200
    assert r.json() == {"descentAngleDeg": 3.5, "climbRateFpm": 500.0}
    assert client.get("/api/status").json()["vProfile"] == {
        "descentAngleDeg": 3.5,
        "climbRateFpm": 500.0,
    }


def test_vprofile_out_of_range_is_422(
    client_and_state: tuple[LocalClient, AppState, AppConfig],
) -> None:
    """Values outside the accepted-standard bounds (2.5-4 deg / 200-3000 fpm) are rejected."""
    client, _, _ = client_and_state
    assert (
        client.post(
            "/api/nav/vprofile", json={"descentAngleDeg": 5.0, "climbRateFpm": 750}
        ).status_code
        == 422
    )
    assert (
        client.post(
            "/api/nav/vprofile", json={"descentAngleDeg": 3.0, "climbRateFpm": 100}
        ).status_code
        == 422
    )


def test_routes_list_includes_bundled_approaches(
    client_and_state: tuple[LocalClient, AppState, AppConfig],
) -> None:
    """GET /api/routes surfaces the bundled approach database for the pickers."""
    client, _, _ = client_and_state
    routes = client.get("/api/routes").json()["routes"]
    assert routes, "expected bundled routes to be present"
    assert all("type" in r and "id" in r for r in routes)
    assert any(r["type"] == "approach" for r in routes)


def test_load_route_activates_in_approach_mode(
    client_and_state: tuple[LocalClient, AppState, AppConfig],
) -> None:
    """Loading a bundled approach activates it in approach mode (ILS guidance)."""
    client, _, _ = client_and_state
    rid = next(
        r["id"] for r in client.get("/api/routes").json()["routes"] if r["type"] == "approach"
    )
    r = client.post("/api/flightplan/load-route", json={"id": rid})
    assert r.status_code == 200 and r.json()["mode"] == "approach"
    assert client.get("/api/status").json()["nav"]["mode"] == "approach"


def test_load_route_unknown_id_is_404(
    client_and_state: tuple[LocalClient, AppState, AppConfig],
) -> None:
    client, _, _ = client_and_state
    assert client.post("/api/flightplan/load-route", json={"id": "nope"}).status_code == 404


def test_import_route_lands_in_library_and_exports(
    client_and_state: tuple[LocalClient, AppState, AppConfig],
) -> None:
    """Import a route document → it joins the library and round-trips on export."""
    client, _, _ = client_and_state
    doc = {
        "schemaVersion": 1,
        "name": "mine",
        "type": "route",
        "points": [
            {"ident": "A", "lat": 0.0, "lon": 0.0},
            {"ident": "B", "lat": 0.0, "lon": 1.0, "altFt": 3000},
        ],
    }
    assert client.post("/api/flightplans/mine/import", json=doc).status_code == 200
    plans = client.get("/api/flightplans").json()["plans"]
    assert any(p["name"] == "mine" and p["type"] == "route" for p in plans)
    exported = client.get("/api/flightplans/mine/export").json()
    assert exported["type"] == "route"
    assert exported["points"][1]["altFt"] == 3000  # canonical altFt key, not targetAltFt


def test_import_unknown_ident_is_422(
    client_and_state: tuple[LocalClient, AppState, AppConfig],
) -> None:
    client, _, _ = client_and_state
    r = client.post(
        "/api/flightplans/bad/import", json={"points": [{"ident": "ZZNOPE"}, {"ident": "ZZALSO"}]}
    )
    assert r.status_code == 422 and "ZZNOPE" in r.json()["detail"]


def test_imported_approach_activates_in_approach_mode(
    client_and_state: tuple[LocalClient, AppState, AppConfig],
) -> None:
    """A saved approach re-activates with ILS guidance (type honoured on activate)."""
    client, _, _ = client_and_state
    doc = {
        "type": "approach",
        "name": "appr1",
        "runway": "09",
        "points": [
            {"ident": "AF1", "lat": 0.0, "lon": 0.0, "altFt": 2000},
            {"ident": "RW09", "lat": 0.0, "lon": 0.2, "altFt": 100},
        ],
    }
    client.post("/api/flightplans/appr1/import", json=doc)
    r = client.post("/api/flightplans/appr1/activate")
    assert r.status_code == 200 and r.json()["mode"] == "approach"


def test_load_route_disabled_in_config_is_403(tmp_path: Path) -> None:
    """With nav.approach_enabled false, loading an approach is refused."""
    base = _config(tmp_path)
    config = replace(base, nav=replace(base.nav, approach_enabled=False))
    client = LocalClient(create_app(config, AppState()))
    rid = next(
        r["id"] for r in client.get("/api/routes").json()["routes"] if r["type"] == "approach"
    )
    assert client.post("/api/flightplan/load-route", json={"id": rid}).status_code == 403


def test_approach_plan_persists_mode_across_restart(tmp_path: Path) -> None:
    """An active approach restores in approach mode after a restart."""
    config = _config(tmp_path)
    c1 = LocalClient(create_app(config, AppState()))
    rid = next(r["id"] for r in c1.get("/api/routes").json()["routes"] if r["type"] == "approach")
    c1.post("/api/flightplan/load-route", json={"id": rid})
    plan = LocalClient(create_app(config, AppState())).get("/api/flightplan").json()
    assert plan["mode"] == "approach"


def test_fd_endpoints_drive_selects_and_fd_block(
    client_and_state: tuple[LocalClient, AppState, AppConfig],
) -> None:
    """The FD REST endpoints (ADR-0028) set server-authoritative selects + the fd block."""
    client, _, _ = client_and_state
    assert client.post("/api/nav/fd", json={"on": True}).status_code == 200
    assert client.post("/api/nav/lateral-mode", json={"mode": "hdg"}).status_code == 200
    assert client.post("/api/nav/vertical-mode", json={"mode": "vs"}).status_code == 200
    assert client.post("/api/nav/selected-vs", json={"vsFpm": -500}).status_code == 200

    payload = client.get("/api/status").json()
    sel = payload["selects"]
    assert sel["fdOn"] is True
    assert sel["lateralMode"] == "hdg"
    assert sel["verticalMode"] == "vs"
    assert sel["vsFpm"] == -500
    # The fd command block is always present (valid only with attitude, absent here).
    assert payload["fd"]["on"] is True
    assert payload["fd"]["valid"] is False


def test_vnav_toggle_maps_to_vertical_mode(
    client_and_state: tuple[LocalClient, AppState, AppConfig],
) -> None:
    """vnavOn stays derived from the vertical mode so the VNAV gate is unchanged."""
    client, _, _ = client_and_state
    client.post("/api/nav/vertical-mode", json={"mode": "vnav"})
    assert client.get("/api/status").json()["selects"]["vnavOn"] is True
    # Selecting ALT disarms VNAV; the legacy /api/nav/vnav toggle re-arms it.
    client.post("/api/nav/vertical-mode", json={"mode": "alt"})
    assert client.get("/api/status").json()["selects"]["vnavOn"] is False
    client.post("/api/nav/vnav", json={"enabled": True})
    status = client.get("/api/status").json()["selects"]
    assert status["vnavOn"] is True and status["verticalMode"] == "vnav"


def test_lateral_mode_rejects_invalid_enum(
    client_and_state: tuple[LocalClient, AppState, AppConfig],
) -> None:
    """An out-of-range lateral mode is rejected at parse time (422)."""
    client, _, _ = client_and_state
    assert client.post("/api/nav/lateral-mode", json={"mode": "bogus"}).status_code == 422


def test_lateral_mode_null_is_wings_level(
    client_and_state: tuple[LocalClient, AppState, AppConfig],
) -> None:
    """A null lateral mode clears it (wings level)."""
    client, _, _ = client_and_state
    client.post("/api/nav/lateral-mode", json={"mode": "nav"})
    client.post("/api/nav/lateral-mode", json={"mode": None})
    assert client.get("/api/status").json()["selects"]["lateralMode"] is None
