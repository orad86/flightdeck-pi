"""The PlaybackEngine replays a recorded log into AppState, paced and classified.

The recordings here are generated with the *simulator's* encoders, so this also
pins the record-then-replay round-trip end to end.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from flightdeck_pi.app_state import AppState
from flightdeck_pi.config import PlaybackConfig
from flightdeck_pi.playback.engine import PlaybackEngine
from flightdeck_pi.sim.kinematics import SimState
from flightdeck_pi.sim.nmea_encode import encode_pchra, gnss_sentences
from tests._helpers import wait_until


def _recording(seconds: int) -> list[bytes]:
    """An eastbound recording: one GPS fix bundle + a $PCHRA per second."""
    lines: list[bytes] = []
    base = datetime(2026, 7, 1, 12, 0, 0, tzinfo=UTC)
    for i in range(seconds + 1):
        sim = SimState(
            lat=32.0,
            lon=34.0 + i * 0.01,
            alt_ft=1500.0,
            heading_deg=90.0,
            ground_speed_kn=120.0,
            track_deg=90.0,
        )
        lines.extend(gnss_sentences(sim, utc=base + timedelta(seconds=i)))
        lines.append(encode_pchra(sim, time_s=float(i)))
    return lines


def _engine(state: AppState) -> tuple[PlaybackEngine, list[float]]:
    clock = [1000.0]
    engine = PlaybackEngine(
        state, PlaybackConfig(max_gap_s=5.0, default_speed=1.0), clock=lambda: clock[0]
    )
    return engine, clock


def test_load_publishes_transport_with_total() -> None:
    """Loading a log arms it stopped at the start, with the right duration + name."""
    state = AppState()
    state.modes.set_mode("playback")
    engine, _ = _engine(state)
    engine.load(_recording(3), file_name="flight.nmea")
    transport = state.snapshot().mode.transport
    assert transport is not None
    assert transport.state == "stopped"
    assert transport.total_s == 3.0
    assert transport.file_name == "flight.nmea"


def test_play_replays_position_and_attitude_into_state() -> None:
    """Playing the recording drives GPS + IMU and ends parked at EOF."""
    state = AppState()
    state.modes.set_mode("playback")
    engine, clock = _engine(state)
    engine.load(_recording(3), file_name="flight.nmea")
    engine.play()
    engine._tick(clock[0])  # emit the t=0 frame (dt=0)
    for _ in range(8):  # advance well past the 3 s duration
        clock[0] += 0.5
        engine._tick(clock[0])

    snap = state.snapshot()
    assert snap.gnss.has_fix is True
    assert snap.gnss.longitude is not None and abs(snap.gnss.longitude - 34.03) < 0.01
    assert snap.imu.heading_deg is not None and abs(snap.imu.heading_deg - 90.0) < 1.0
    transport = snap.mode.transport
    assert transport is not None and transport.state == "stopped"  # EOF
    assert abs(transport.elapsed_s - 3.0) < 1e-6


def test_seek_skips_ahead_and_stop_rewinds() -> None:
    """Seek jumps the cursor; stop rewinds to the start."""
    state = AppState()
    state.modes.set_mode("playback")
    engine, clock = _engine(state)
    engine.load(_recording(5), file_name="f.nmea")

    engine.seek(2.0)
    assert state.snapshot().mode.transport is not None
    engine.play()
    engine._tick(clock[0])  # emits the frame at offset 2.0, not the earlier ones
    lon = state.snapshot().gnss.longitude
    assert lon is not None and lon > 34.015  # at/after the t=2 fix (34.02)

    engine.stop()
    transport = state.snapshot().mode.transport
    assert transport is not None and transport.state == "stopped" and transport.elapsed_s == 0.0


def test_set_speed_scales_advance_and_pause_holds() -> None:
    """A speed multiplier scales the clock; pause freezes elapsed."""
    state = AppState()
    state.modes.set_mode("playback")
    engine, clock = _engine(state)
    engine.load(_recording(5), file_name="f.nmea")
    engine.set_speed(2.0)
    engine.play()
    engine._tick(clock[0])  # dt=0, elapsed stays 0
    clock[0] += 1.0
    engine._tick(clock[0])  # 1 s of real time at 2x speed -> elapsed 2.0

    moving = state.snapshot().mode.transport
    assert moving is not None and abs(moving.elapsed_s - 2.0) < 1e-6 and moving.speed == 2.0

    engine.pause()
    clock[0] += 1.0
    engine._tick(clock[0])  # paused → no advance
    held = state.snapshot().mode.transport
    assert held is not None and held.state == "paused" and abs(held.elapsed_s - 2.0) < 1e-6


def test_load_resets_tick_clock_to_avoid_a_burst() -> None:
    """Loading a new log while running resets the tick clock (no large-dt burst)."""
    state = AppState()
    state.modes.set_mode("playback")
    engine, clock = _engine(state)
    engine.load(_recording(3), file_name="a.nmea")
    engine.play()
    engine._tick(clock[0])  # first tick establishes _last_tick
    assert engine._last_tick == clock[0]

    # A load must clear _last_tick so the next tick starts fresh (dt=0), rather than
    # seeing (now - the pre-load timestamp) and emitting many lines at once.
    engine.load(_recording(3), file_name="b.nmea")
    assert engine._last_tick is None


def _gps_only_turn(seconds: int) -> list[bytes]:
    """A GPS-only recording (no $PCHRA) turning right at 3°/s and climbing ~1000 fpm."""
    lines: list[bytes] = []
    base = datetime(2026, 7, 1, 12, 0, 0, tzinfo=UTC)
    track = 90.0
    alt = 1500.0
    for i in range(seconds + 1):
        sim = SimState(
            lat=32.0,
            lon=34.0,
            alt_ft=alt,
            heading_deg=track % 360.0,
            ground_speed_kn=120.0,
            track_deg=track % 360.0,
        )
        lines.extend(gnss_sentences(sim, utc=base + timedelta(seconds=i)))
        track += 3.0
        alt += 16.67
    return lines


def _replay(engine: PlaybackEngine, clock: list[float], *, ticks: int) -> None:
    engine.play()
    engine._tick(clock[0])  # t=0 frame (dt=0)
    for _ in range(ticks):
        clock[0] += 0.5
        engine._tick(clock[0])


def test_gps_only_recording_synthesizes_attitude() -> None:
    """A GPS-only replay derives a synthetic horizon (banked into the turn), tagged so."""
    state = AppState()
    state.modes.set_mode("playback")
    engine, clock = _engine(state)
    engine.load(_gps_only_turn(8), file_name="gps.nmea")
    _replay(engine, clock, ticks=20)

    imu = state.snapshot().imu
    assert imu.source == "synthetic"
    assert imu.roll_deg is not None and imu.roll_deg > 5.0  # right-wing-down in the turn
    assert imu.pitch_deg is not None and imu.pitch_deg > 1.0  # nose up in the climb


def test_recording_with_real_imu_is_not_synthesized() -> None:
    """A recording that already carries $PCHRA replays as-is (never overwritten)."""
    state = AppState()
    state.modes.set_mode("playback")
    engine, clock = _engine(state)
    engine.load(_recording(3), file_name="withimu.nmea")  # includes encode_pchra lines
    _replay(engine, clock, ticks=10)
    assert state.snapshot().imu.source == "imu"


def test_synth_imu_can_be_disabled() -> None:
    """With synth_imu off, a GPS-only replay leaves the horizon blank (no fake attitude)."""
    state = AppState()
    state.modes.set_mode("playback")
    clock = [1000.0]
    engine = PlaybackEngine(
        state,
        PlaybackConfig(max_gap_s=5.0, default_speed=1.0, synth_imu=False),
        clock=lambda: clock[0],
    )
    engine.load(_gps_only_turn(6), file_name="gps.nmea")
    _replay(engine, clock, ticks=16)
    assert state.snapshot().imu.roll_deg is None  # nothing synthesized


def test_engine_thread_replays_only_once_resumed() -> None:
    """The engine starts parked; resuming + play replays via the run loop."""
    state = AppState()
    state.modes.set_mode("playback")
    engine = PlaybackEngine(state, PlaybackConfig(max_gap_s=5.0, default_speed=4.0))
    engine.load(_recording(2), file_name="f.nmea")
    engine.start()
    try:
        assert not wait_until(lambda: state.snapshot().gnss.has_fix, timeout=0.2)  # parked
        engine.resume()
        engine.play()
        assert wait_until(lambda: state.snapshot().gnss.has_fix)  # replaying
    finally:
        engine.request_stop()
        engine.join(timeout=2)
