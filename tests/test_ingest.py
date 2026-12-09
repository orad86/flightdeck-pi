"""Tests for the synthetic/replay ingest path (ingest.py) — UI only (ADR-0014).

``ingest_gnss_line`` / ``ingest_imu_line`` are what the Simulator and Playback
engines call to fold synthetic or replayed sentences into ``AppState``. They are
the serial reader's ``_handle_line`` **minus** the log queue and the broadcaster,
so these tests pin that they update display state + liveness but never log/broadcast.
"""

from __future__ import annotations

from flightdeck_pi.app_state import AppState
from flightdeck_pi.ingest import ingest_gnss_line, ingest_imu_line

# A canonical GGA (checksum 0x47) — same fixture the serial-reader tests use.
GGA = b"$GPGGA,123519,4807.038,N,01131.000,E,1,08,0.9,545.4,M,46.9,M,,*47"


def test_ingest_gnss_line_marks_live_and_applies_a_valid_fix() -> None:
    """A valid GNSS line sets connected + fresh bytes and folds the fix into state."""
    state = AppState()
    ingest_gnss_line(state, GGA, ts=10.0)
    snap = state.snapshot()
    assert snap.serial.connected is True
    assert snap.serial.last_rx_monotonic == 10.0
    assert snap.serial.sentences_valid == 1
    assert snap.serial.sentences_invalid == 0
    assert snap.gnss.has_fix is True


def test_ingest_gnss_line_counts_a_malformed_line_without_applying() -> None:
    """A garbage line is counted invalid and never crashes or applies a fix."""
    state = AppState()
    ingest_gnss_line(state, b"not-a-sentence", ts=5.0)
    snap = state.snapshot()
    assert snap.serial.sentences_invalid == 1
    assert snap.serial.sentences_valid == 0
    assert snap.gnss.has_fix is False


def test_ingest_imu_line_updates_attitude_and_stamps_liveness() -> None:
    """A valid $PCHRA updates the IMU state and its last-rx freshness timestamp."""
    state = AppState()
    ingest_imu_line(state, "$PCHRA,10.0,1.0,2.0,180.0,*5F", ts=7.0)
    snap = state.snapshot()
    assert snap.imu.roll_deg == 1.0
    assert snap.imu.pitch_deg == 2.0
    assert snap.imu_last_rx_monotonic == 7.0


def test_ingest_imu_line_accepts_bytes_and_ignores_garbage() -> None:
    """The IMU line accepts bytes (decoded) and a non-$PCHRA line is left untouched."""
    state = AppState()
    ingest_imu_line(state, b"not-a-pchra-line", ts=1.0)  # unparseable → ignored
    assert state.snapshot().imu.roll_deg is None
    assert state.snapshot().imu_last_rx_monotonic is None
    # A valid line supplied as bytes is decoded to text and applied.
    ingest_imu_line(state, b"$PCHRA,10.0,1.0,2.0,180.0,*5F", ts=2.0)
    assert state.snapshot().imu.roll_deg == 1.0
    assert state.snapshot().imu_last_rx_monotonic == 2.0


def test_ingest_never_touches_logging_or_broadcast_counters() -> None:
    """Ingest is display-only: it must never move logging/broadcast counters (ADR-0014)."""
    state = AppState()
    before = state.snapshot()
    ingest_gnss_line(state, GGA, ts=1.0)
    ingest_imu_line(state, "$PCHRA,10.0,1.0,2.0,180.0,*5F", ts=1.0)
    after = state.snapshot()
    assert after.broadcast == before.broadcast  # no sentences_sent / dropped / clients
    assert after.logging.bytes_logged == before.logging.bytes_logged
