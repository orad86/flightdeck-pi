"""Web robustness: no NaN reaches the browser, security headers, supervised tasks."""

from __future__ import annotations

import asyncio
import json
import math
from dataclasses import replace
from pathlib import Path

import pytest

from flightdeck_pi.adsb_model import parse_aircraft_json
from flightdeck_pi.app_state import AppState
from flightdeck_pi.config import AppConfig, default_config
from flightdeck_pi.imu_model import ImuState, apply_pchra, parse_pchrr
from flightdeck_pi.parser import validate
from flightdeck_pi.web.app import create_app, supervise
from flightdeck_pi.web.security import CONTENT_SECURITY_POLICY
from flightdeck_pi.web.serializers import finite_or_none
from tests._helpers import LocalClient


def _nmea(body: str) -> bytes:
    checksum = 0
    for ch in body:
        checksum ^= ord(ch)
    return f"${body}*{checksum:02X}".encode("ascii")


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


def _strict_json(text: str) -> object:
    """Parse like a browser: NaN/Infinity literals are invalid JSON."""

    def reject(constant: str) -> object:
        raise ValueError(f"invalid JSON constant {constant}")

    return json.loads(text, parse_constant=reject)


# --------------------------------------------------------------------- NaN guard


def test_finite_or_none_replaces_non_finite_floats_everywhere() -> None:
    """NaN and ±Infinity become None at any depth; other values are untouched."""
    payload = {"a": math.nan, "b": [1.5, math.inf, {"c": -math.inf}], "d": "x", "e": 3}
    assert finite_or_none(payload) == {"a": None, "b": [1.5, None, {"c": None}], "d": "x", "e": 3}


def test_nmea_nan_and_inf_fields_are_ignored() -> None:
    """A sentence carrying "nan"/"inf" numbers can't put non-finite values in state."""
    state = AppState()
    for body in (
        "GPGGA,123519,4807.038,N,01131.000,E,1,08,0.9,nan,M,46.9,M,,",
        "GPRMC,123519,A,4807.038,N,01131.000,E,inf,nan,230394,003.1,W",
    ):
        parsed = validate(_nmea(body))
        assert parsed is not None
        state.gnss.apply_nmea(parsed)
    gnss = state.gnss_snapshot()
    assert gnss.elevation_m is None
    assert gnss.ground_speed_kn is None
    assert gnss.course_deg is None


def test_imu_and_adsb_reject_non_finite_numbers() -> None:
    """IMU sentences and dump1090 JSON with NaN/inf are skipped, not stored."""
    before = ImuState(heading_deg=10.0, roll_deg=1.0, pitch_deg=2.0)
    body = "PCHRA,1.0,nan,2.0,3.0,"
    line = _nmea(body).decode()
    assert apply_pchra(before, line) is before
    assert parse_pchrr(_nmea("PCHRR,1,0,0,0,inf,1,2,").decode()) is None
    (aircraft,) = parse_aircraft_json(
        b'{"aircraft":[{"hex":"abc123","lat":32.0,"lon":34.9,'
        b'"alt_baro":Infinity,"track":NaN,"gs":120}]}',
        max_aircraft=10,
    )
    assert aircraft.alt_ft is None
    assert aircraft.track_deg is None
    assert aircraft.gs_kn == 120.0


def test_status_endpoints_are_strict_json_even_with_bad_input(tmp_path: Path) -> None:
    """/api/status and /ws stay valid browser JSON after NaN-laden input."""
    state = AppState(device="internal", enabled=False)
    parsed = validate(_nmea("GPGGA,123519,4807.038,N,01131.000,E,1,08,0.9,nan,M,46.9,M,,"))
    assert parsed is not None
    state.gnss.apply_nmea(parsed)
    client = LocalClient(create_app(_config(tmp_path), state))
    response = client.get("/api/status")
    assert response.status_code == 200
    _strict_json(response.text)
    with client.websocket_connect("/ws") as ws:
        _strict_json(ws.receive_text())


# -------------------------------------------------------------- security headers


@pytest.mark.parametrize("path", ["/", "/api/status"])
def test_security_headers_on_every_response(tmp_path: Path, path: str) -> None:
    """The page and the API both carry the CSP and the hardening headers."""
    client = LocalClient(create_app(_config(tmp_path), AppState()))
    headers = client.get(path).headers
    assert headers["content-security-policy"] == CONTENT_SECURITY_POLICY
    assert "script-src 'self'" in CONTENT_SECURITY_POLICY
    assert "frame-ancestors 'none'" in CONTENT_SECURITY_POLICY
    assert headers["x-content-type-options"] == "nosniff"
    assert headers["referrer-policy"] == "no-referrer"
    assert headers["cross-origin-opener-policy"] == "same-origin"
    assert headers["x-frame-options"] == "DENY"


def test_security_headers_on_guard_rejections(tmp_path: Path) -> None:
    """A request refused by the same-origin guard still gets the headers."""
    client = LocalClient(create_app(_config(tmp_path), AppState()))
    response = client.post(
        "/api/logging", json={"enabled": False}, headers={"Origin": "http://evil.example"}
    )
    assert response.status_code == 403
    assert "content-security-policy" in response.headers


# ------------------------------------------------------------- task supervision


def test_supervise_restarts_a_crashing_task_with_backoff() -> None:
    """A loop that raises is restarted, with growing delays, until it succeeds."""
    calls: list[int] = []
    delays: list[float] = []

    async def flaky() -> None:
        calls.append(1)
        if len(calls) < 3:
            raise RuntimeError("boom")

    async def fake_sleep(seconds: float) -> None:
        delays.append(seconds)

    asyncio.run(supervise("flaky", flaky, sleep=fake_sleep))
    assert len(calls) == 3
    assert delays == [1.0, 2.0]


def test_supervise_lets_cancellation_through() -> None:
    """App shutdown cancels a supervised task instead of it being restarted."""

    async def forever() -> None:
        await asyncio.sleep(3600)

    async def run() -> None:
        task = asyncio.create_task(supervise("forever", forever))
        await asyncio.sleep(0)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    asyncio.run(run())
