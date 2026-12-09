"""Playback indexing paces by embedded UTC and classifies lines correctly."""

from __future__ import annotations

from datetime import UTC, datetime

from flightdeck_pi.playback.index import build_index
from flightdeck_pi.sim.kinematics import SimState
from flightdeck_pi.sim.nmea_encode import encode_gga, encode_pchra


def _gga(hour: int, minute: int, second: int) -> bytes:
    """A valid GGA carrying a specific UTC time."""
    when = datetime(2026, 7, 1, hour, minute, second, tzinfo=UTC)
    return encode_gga(SimState(lat=32.0, lon=34.0), utc=when)


def _pchra() -> bytes:
    return encode_pchra(SimState(), time_s=0.0)


def test_offsets_track_embedded_utc() -> None:
    """Each GGA fixes a wall offset from the first one; total is the last offset."""
    index = build_index([_gga(12, 0, 0), _gga(12, 0, 1), _gga(12, 0, 3)], max_gap_s=5.0)
    assert [r.offset_s for r in index.records] == [0.0, 1.0, 3.0]
    assert index.total_s == 3.0


def test_untimed_lines_inherit_their_neighbour_offset() -> None:
    """A $PCHRA (no UTC) replays adjacent to the preceding GPS fix."""
    index = build_index([_gga(12, 0, 0), _pchra(), _gga(12, 0, 1), _pchra()], max_gap_s=5.0)
    assert [r.offset_s for r in index.records] == [0.0, 0.0, 1.0, 1.0]
    assert [r.kind for r in index.records] == ["gnss", "imu", "gnss", "imu"]


def test_long_gap_is_clamped() -> None:
    """A 30 s recording gap is clamped to max_gap_s so playback doesn't stall."""
    index = build_index([_gga(12, 0, 0), _gga(12, 0, 30)], max_gap_s=5.0)
    assert index.records[1].offset_s == 5.0


def test_utc_midnight_rollover() -> None:
    """A UTC wrap (23:59:59 → 00:00:01) advances 2 s, not back 86398 s."""
    index = build_index([_gga(23, 59, 59), _gga(0, 0, 1)], max_gap_s=10.0)
    assert index.records[1].offset_s == 2.0


def test_cursor_and_due_helpers() -> None:
    """cursor_for finds the seek point; due_from collects everything due by a time."""
    index = build_index([_gga(12, 0, 0), _gga(12, 0, 1), _gga(12, 0, 2)], max_gap_s=5.0)
    assert index.cursor_for(0.0) == 0
    assert index.cursor_for(1.5) == 2  # first offset >= 1.5 is the 2.0 record
    cursor, due = index.due_from(0, 1.0)
    assert cursor == 2 and len(due) == 2  # the 0.0 and 1.0 records


def test_pchr_twin_is_merged_by_imu_clock() -> None:
    """A separate-mode .pchr is paced by its IMU clock and merged into the timeline."""
    gnss = [_gga(12, 0, 0), _gga(12, 0, 1), _gga(12, 0, 2)]
    imu = [
        b"$PCHRA,100.0,1.0,2.0,3.0,*00",
        b"$PCHRS,0,100.5,0.1,0.2,0.3,*00",
        b"$PCHRA,101.5,1.0,2.0,3.0,*00",
    ]
    index = build_index(gnss, max_gap_s=5.0, imu_lines=imu)
    assert [(r.offset_s, r.kind) for r in index.records] == [
        (0.0, "gnss"),
        (0.0, "imu"),
        (0.5, "imu"),
        (1.0, "gnss"),
        (1.5, "imu"),
        (2.0, "gnss"),
    ]
    assert index.has_imu


def test_pchr_twin_start_offset_and_imu_restart() -> None:
    """The twin's start offset shifts it; a backwards IMU clock never rewinds."""
    imu = [b"$PCHRA,50.0,0,0,0,*00", b"$PCHRA,2.0,0,0,0,*00", b"$PCHRA,3.0,0,0,0,*00"]
    index = build_index([_gga(12, 0, 0)], max_gap_s=5.0, imu_lines=imu, imu_start_s=2.0)
    assert [r.offset_s for r in index.records if r.kind == "imu"] == [2.0, 2.0, 3.0]
    assert index.total_s == 3.0
