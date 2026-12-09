"""The pure playback transport state machine."""

from __future__ import annotations

from flightdeck_pi.playback.transport import (
    Transport,
    advance,
    pause,
    play,
    seek,
    set_speed,
    stop,
)


def test_play_from_stopped_begins_at_current_position() -> None:
    assert play(Transport(), total_s=10.0).state == "playing"


def test_play_from_eof_restarts_at_the_beginning() -> None:
    ended = Transport(state="stopped", elapsed_s=10.0, cursor=5)
    resumed = play(ended, total_s=10.0)
    assert resumed.state == "playing" and resumed.elapsed_s == 0.0 and resumed.cursor == 0


def test_advance_only_moves_while_playing() -> None:
    paused = advance(Transport(state="paused", elapsed_s=2.0), dt_s=1.0, total_s=10.0)
    assert paused.elapsed_s == 2.0
    playing = advance(Transport(state="playing", elapsed_s=2.0), dt_s=1.0, total_s=10.0)
    assert playing.elapsed_s == 3.0


def test_advance_applies_the_speed_multiplier() -> None:
    fast = advance(Transport(state="playing", speed=2.0), dt_s=1.0, total_s=10.0)
    assert fast.elapsed_s == 2.0


def test_advance_parks_stopped_at_eof() -> None:
    ended = advance(Transport(state="playing", elapsed_s=9.5), dt_s=1.0, total_s=10.0)
    assert ended.elapsed_s == 10.0 and ended.state == "stopped"


def test_stop_rewinds_and_seek_repositions() -> None:
    stopped = stop(Transport(state="playing", elapsed_s=5.0, cursor=3))
    assert stopped.state == "stopped" and stopped.elapsed_s == 0.0 and stopped.cursor == 0
    sought = seek(Transport(), elapsed_s=4.0, cursor=7)
    assert sought.elapsed_s == 4.0 and sought.cursor == 7
    assert pause(Transport(state="playing")).state == "paused"
    assert set_speed(Transport(), speed=4.0).speed == 4.0
