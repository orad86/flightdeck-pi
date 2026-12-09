"""Tests for the thread-safe AppState and its immutable snapshot."""

from __future__ import annotations

import threading
from itertools import pairwise

from flightdeck_pi.adsb_model import Aircraft
from flightdeck_pi.app_state import AppState, SimReadout, TransportStatus
from flightdeck_pi.parser import validate


def test_defaults() -> None:
    """A fresh AppState reports sensible defaults."""
    state = AppState()
    snap = state.snapshot()
    assert snap.serial.connected is False
    assert snap.broadcast.clients == 0
    assert snap.logging.device == "internal"
    assert snap.gnss.has_fix is False


def test_serial_counters_accumulate() -> None:
    """Byte and sentence counters add up across calls."""
    state = AppState()
    state.gnss.record_serial_bytes(100)
    state.gnss.record_serial_bytes(50)
    state.gnss.record_valid_sentence()
    snap = state.snapshot()
    assert snap.serial.bytes_in == 150
    assert snap.serial.sentences_valid == 1


def test_apply_nmea_updates_gnss() -> None:
    """Folding a parsed sentence in updates the GNSS portion of the snapshot."""
    state = AppState()
    parsed = validate("$GPGGA,123519,4807.038,N,01131.000,E,1,08,0.9,545.4,M,46.9,M,,*47")
    assert parsed is not None
    state.gnss.apply_nmea(parsed)
    assert state.snapshot().gnss.has_fix is True


def test_snapshot_is_a_stable_copy() -> None:
    """A snapshot taken earlier is unaffected by later mutations."""
    state = AppState()
    before = state.snapshot()
    state.gnss.record_serial_bytes(999)
    assert before.serial.bytes_in == 0  # the old snapshot did not change
    assert state.snapshot().serial.bytes_in == 999


def test_stop_and_set_device_preserve_byte_count() -> None:
    """Stop and device change keep the accumulated byte count + timestamp."""
    state = AppState()
    state.recording.record_logged_bytes(2048, ts="2026-06-07T00:00:01Z")
    state.recording.set_device(device="external")
    state.recording.stop()
    snap = state.snapshot()
    assert snap.logging.device == "external"
    assert snap.logging.enabled is False
    assert snap.logging.bytes_logged == 2048
    assert snap.logging.last_write_utc == "2026-06-07T00:00:01Z"


def test_start_recording_opens_new_session() -> None:
    """Start bumps the session and resets the per-session byte count."""
    state = AppState(enabled=True)  # boots recording -> session 1
    state.recording.record_logged_bytes(2048, ts="2026-06-07T00:00:01Z")
    first = state.snapshot().logging.session
    state.recording.start()
    snap = state.snapshot()
    assert snap.logging.session == first + 1  # a new file will be opened
    assert snap.logging.enabled is True
    assert snap.logging.bytes_logged == 0  # fresh session
    assert snap.logging.file_name is None


def test_client_count_never_negative() -> None:
    """Disconnecting more than connected cannot drive the client count below zero."""
    state = AppState()
    state.broadcast.client_connected()
    state.broadcast.client_disconnected()
    state.broadcast.client_disconnected()
    assert state.snapshot().broadcast.clients == 0


def test_record_serial_bytes_stamps_last_rx() -> None:
    """A timestamped read advances serial.last_rx_monotonic (GPS liveness)."""
    state = AppState()
    assert state.snapshot().serial.last_rx_monotonic is None
    state.gnss.record_serial_bytes(10, ts_monotonic=123.0)
    assert state.snapshot().serial.last_rx_monotonic == 123.0
    # An untimed read keeps the previous timestamp (only the counter moves).
    state.gnss.record_serial_bytes(5)
    assert state.snapshot().serial.last_rx_monotonic == 123.0
    assert state.snapshot().serial.bytes_in == 15


def test_apply_pchra_stamps_last_rx_only_on_valid_sentence() -> None:
    """A valid $PCHRA advances imu_last_rx; a bad one leaves it untouched."""
    state = AppState()
    assert state.snapshot().imu_last_rx_monotonic is None

    state.sensors.apply_pchra("$PCHRA,10.0,1.0,2.0,180.0,*5F", ts_monotonic=50.0)
    snap = state.snapshot()
    assert snap.imu_last_rx_monotonic == 50.0
    assert snap.imu.roll_deg == 1.0

    # A checksum failure must not advance the liveness timestamp.
    state.sensors.apply_pchra("$PCHRA,11.0,9.9,9.9,9.9,*00", ts_monotonic=99.0)
    assert state.snapshot().imu_last_rx_monotonic == 50.0


def test_update_adsb_replaces_traffic_and_stamps_last_rx() -> None:
    """A poll replaces the aircraft set and stamps adsb_last_rx (ADS-B liveness)."""
    state = AppState()
    assert state.snapshot().adsb.aircraft == ()
    assert state.snapshot().adsb_last_rx_monotonic is None

    ac = (Aircraft(hex="abc123", lat=1.0, lon=2.0, alt_ft=10000.0),)
    state.sensors.update_adsb(ac, ts_monotonic=77.0)
    snap = state.snapshot()
    assert snap.adsb.aircraft == ac
    assert snap.adsb_last_rx_monotonic == 77.0

    # The next poll fully replaces the previous set.
    state.sensors.update_adsb((), ts_monotonic=78.0)
    assert state.snapshot().adsb.aircraft == ()
    assert state.snapshot().adsb_last_rx_monotonic == 78.0


def test_concurrent_increments_are_not_lost() -> None:
    """Counters are correct under concurrent writers (the lock does its job)."""
    state = AppState()
    iterations = 1000

    def bump() -> None:
        for _ in range(iterations):
            state.broadcast.record_sent()

    threads = [threading.Thread(target=bump) for _ in range(4)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    assert state.snapshot().broadcast.sentences_sent == iterations * 4


# --------------------------------------------------------------- operating mode


def test_mode_defaults_to_live() -> None:
    """A fresh AppState reports Live with no mode-specific readout."""
    mode = AppState().snapshot().mode
    assert mode.mode == "live"
    assert mode.sim is None
    assert mode.transport is None


def test_set_mode_switches_and_clears_inactive_readout() -> None:
    """Switching mode drops the previous mode's readout from the snapshot."""
    state = AppState()
    state.modes.set_mode("simulator")
    state.modes.set_sim_readout(SimReadout(lat=1.0, heading_deg=90.0))
    mode = state.snapshot().mode
    assert mode.mode == "simulator"
    assert mode.sim is not None and mode.sim.lat == 1.0
    assert mode.transport is None

    state.modes.set_mode("playback")  # leaving simulator clears its readout
    mode = state.snapshot().mode
    assert mode.mode == "playback"
    assert mode.sim is None
    assert mode.transport is None


def test_sim_readout_is_ignored_outside_simulator() -> None:
    """A stray sim readout never appears unless simulator is the active mode."""
    state = AppState()  # live
    state.modes.set_sim_readout(SimReadout(lat=5.0))
    assert state.snapshot().mode.sim is None


def test_transport_is_published_in_playback() -> None:
    """Playback transport surfaces on the snapshot for the play-bar."""
    state = AppState()
    state.modes.set_mode("playback")
    state.modes.set_transport(TransportStatus(state="playing", elapsed_s=3.0, total_s=10.0))
    transport = state.snapshot().mode.transport
    assert transport is not None
    assert transport.state == "playing"
    assert transport.elapsed_s == 3.0
    assert transport.total_s == 10.0


def test_stores_share_one_lock_so_snapshots_stay_consistent() -> None:
    """Concurrent writers on different stores never lose a count, and every
    snapshot read in between sees monotonically growing counters (ADR-0042)."""
    state = AppState()
    per_thread = 2000
    seen: list[tuple[int, int]] = []

    def bump_serial() -> None:
        for _ in range(per_thread):
            state.gnss.record_valid_sentence()

    def bump_broadcast() -> None:
        for _ in range(per_thread):
            state.broadcast.record_sent()

    def read() -> None:
        for _ in range(500):
            snap = state.snapshot()
            seen.append((snap.serial.sentences_valid, snap.broadcast.sentences_sent))

    threads = [threading.Thread(target=f) for f in (bump_serial, bump_serial, bump_broadcast, read)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    final = state.snapshot()
    assert final.serial.sentences_valid == 2 * per_thread
    assert final.broadcast.sentences_sent == per_thread
    # Each snapshot is taken under the shared lock, so counters never go backwards.
    for earlier, later in pairwise(seen):
        assert earlier[0] <= later[0]
        assert earlier[1] <= later[1]


def test_alt_hold_captures_present_altitude_from_the_gnss_store() -> None:
    """Engaging ALT reads the current GNSS elevation across stores (nav reads gnss)."""
    body = "GPGGA,123519,4807.038,N,01131.000,E,1,08,0.9,304.8,M,46.9,M,,"
    checksum = 0
    for ch in body:
        checksum ^= ord(ch)
    parsed = validate(f"${body}*{checksum:02X}")
    assert parsed is not None
    state = AppState()
    state.gnss.apply_nmea(parsed)
    state.nav.set_fd_vertical("alt")
    hold = state.snapshot().alt_hold_ft
    assert hold is not None
    assert abs(hold - 1000.0) < 0.5
