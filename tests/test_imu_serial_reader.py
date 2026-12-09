"""Tests for ImuSerialReader's fusion wiring (no hardware).

Serial framing is covered by test_serial_reader (identical mechanism); here we
drive ``_handle_line`` directly to pin the GPS-aided fusion path: $PCHRR rates
plus $PCHRA attitude produce a fused AhrsState, and fusion stays off by default.
"""

from __future__ import annotations

from queue import Queue
from typing import cast

from flightdeck_pi.ahrs_fusion import FusionMode
from flightdeck_pi.app_state import AppState
from flightdeck_pi.config import ImuFusionConfig, ImuSerialConfig
from flightdeck_pi.imu_serial_reader import ImuPort, ImuSerialReader


def _checksum(body: str) -> str:
    cs = 0
    for ch in body:
        cs ^= ord(ch)
    return f"{cs:02X}"


def _sentence(body: str) -> bytes:
    return f"${body}*{_checksum(body)}".encode("ascii")


def _reader(state: AppState, *, fusion: ImuFusionConfig | None) -> ImuSerialReader:
    clock = iter(i * 0.05 for i in range(1, 10_000))
    return ImuSerialReader(
        ImuSerialConfig(),
        state,
        Queue(),
        # never opened — we drive _handle_line directly, so a dummy port suffices.
        open_port=lambda: cast(ImuPort, object()),
        clock=lambda: next(clock),
        fusion=fusion,
    )


def test_fusion_disabled_leaves_ahrs_untouched() -> None:
    """With fusion off, $PCHRA updates only the raw ImuState — no AhrsState."""
    state = AppState()
    reader = _reader(state, fusion=ImuFusionConfig(enabled=False))
    reader._handle_line(_sentence("PCHRA,10.0,1.0,2.0,180.0,"))
    snap = state.snapshot()
    assert snap.imu.roll_deg == 1.0
    assert snap.ahrs_last_rx_monotonic is None  # fusion never ran


def test_fusion_combines_rates_and_attitude() -> None:
    """$PCHRR rates cached, then $PCHRA folds them into a fused AhrsState."""
    state = AppState()
    reader = _reader(state, fusion=ImuFusionConfig(enabled=True))
    # Real $PCHRR layout: time, processed triple (always 0), then the raw gyro.
    reader._handle_line(_sentence("PCHRR,10.0,0.00,0.00,0.00,1.5,-2.0,0.5,"))  # body rates
    reader._handle_line(_sentence("PCHRA,10.1,5.0,3.0,180.0,"))  # attitude
    snap = state.snapshot()
    assert snap.ahrs_last_rx_monotonic is not None  # fusion ran
    # Rates are present (all zero), so this is a real fusion step, not UNAIDED.
    assert snap.ahrs.mode in (FusionMode.FUSED, FusionMode.DEGRADED)
    assert snap.imu.roll_deg == 5.0  # raw ImuState still updated for liveness


def test_fusion_without_rates_is_unaided() -> None:
    """$PCHRA alone (no $PCHRR seen yet) yields an UNAIDED pass-through."""
    state = AppState()
    reader = _reader(state, fusion=ImuFusionConfig(enabled=True))
    reader._handle_line(_sentence("PCHRA,10.0,7.0,1.0,90.0,"))
    snap = state.snapshot()
    assert snap.ahrs.mode is FusionMode.UNAIDED
    assert snap.ahrs.roll_deg == 7.0


def test_newline_free_garbage_never_grows_the_buffer_unbounded() -> None:
    """Bytes with no line ending (wrong baud, noise) are capped, then normal lines still parse."""
    state = AppState()
    reader = _reader(state, fusion=None)
    for _ in range(200):
        reader._consume(b"\xff" * 1024)  # 200 KB with no newline
    assert len(reader._buffer) <= 65536
    reader._consume(b"\n" + _sentence("PCHRA,1.0,2.0,3.0,4.0") + b"\r\n")
    assert reader._buffer == b""
