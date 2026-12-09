"""The playback transport state machine — pure (ADR-0016).

Threading role: none — immutable :class:`Transport` plus pure transitions, so the
play/pause/stop/seek/speed logic is unit-testable without threads. The engine
holds a ``Transport`` and replaces it (under its lock) as commands and ticks
arrive; the snapshot-facing :class:`~flightdeck_pi.app_state.TransportStatus` is
derived from it for the UI play-bar.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from typing import Literal

PlayState = Literal["stopped", "playing", "paused"]


@dataclass(frozen=True)
class Transport:
    """Where playback is: state, elapsed time, the next line to emit, and rate."""

    state: PlayState = "stopped"
    elapsed_s: float = 0.0
    cursor: int = 0  # index of the next record to emit
    speed: float = 1.0


def play(transport: Transport, *, total_s: float) -> Transport:
    """Start (or resume) playing. From the end (EOF), restart at the beginning."""
    if transport.elapsed_s >= total_s:
        return replace(transport, state="playing", elapsed_s=0.0, cursor=0)
    return replace(transport, state="playing")


def pause(transport: Transport) -> Transport:
    """Hold position; the play-bar keeps showing where we are."""
    return replace(transport, state="paused")


def stop(transport: Transport) -> Transport:
    """Stop and rewind to the start."""
    return replace(transport, state="stopped", elapsed_s=0.0, cursor=0)


def seek(transport: Transport, *, elapsed_s: float, cursor: int) -> Transport:
    """Jump to ``elapsed_s`` (the caller computes ``cursor`` from the index)."""
    return replace(transport, elapsed_s=elapsed_s, cursor=cursor)


def set_speed(transport: Transport, *, speed: float) -> Transport:
    """Change the playback rate multiplier."""
    return replace(transport, speed=speed)


def advance(transport: Transport, *, dt_s: float, total_s: float) -> Transport:
    """Advance elapsed by ``dt_s * speed`` while playing; park stopped at EOF."""
    if transport.state != "playing":
        return transport
    elapsed = min(transport.elapsed_s + dt_s * transport.speed, total_s)
    state: PlayState = "stopped" if elapsed >= total_s else "playing"
    return replace(transport, elapsed_s=elapsed, state=state)
