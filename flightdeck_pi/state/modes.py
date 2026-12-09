"""Modes store: live / simulator / playback and the active mode's readout (ADR-0014).

Set from the web command path via the ModeController, never from a data-path
thread. The simulator (ADR-0015) and playback (ADR-0016) engines publish their
readouts here.
"""

from __future__ import annotations

import threading
from dataclasses import dataclass, replace
from typing import Literal

Mode = Literal["live", "simulator", "playback"]


@dataclass(frozen=True)
class SimReadout:
    """The simulated aircraft's live state, shown in the UI in simulator mode.

    It is ``None`` in :class:`ModeStatus` whenever the active mode is not ``simulator``.
    """

    lat: float = 0.0
    lon: float = 0.0
    alt_ft: float = 0.0
    heading_deg: float = 0.0
    ground_speed_kn: float = 0.0
    vertical_speed_fpm: float = 0.0
    bank_deg: float = 0.0
    pitch_deg: float = 0.0


@dataclass(frozen=True)
class TransportStatus:
    """Playback transport state driving the play-bar (ADR-0016).

    ``elapsed_s`` / ``total_s`` drive the progress bar; ``state`` drives the
    play/pause/stop control. ``None`` in :class:`ModeStatus` unless the mode is
    ``playback``.
    """

    state: Literal["stopped", "playing", "paused"] = "stopped"
    elapsed_s: float = 0.0
    total_s: float = 0.0
    file_name: str | None = None
    speed: float = 1.0


@dataclass(frozen=True)
class ModeStatus:
    """The active operating mode plus the active mode's live readout.

    At most one of ``sim`` / ``transport`` is set, matching ``mode``; both are
    ``None`` in Live.
    """

    mode: Mode = "live"
    sim: SimReadout | None = None
    transport: TransportStatus | None = None


class ModeStore:
    """The operating mode. Keeps ``sim`` set ⟺ simulator and ``transport`` set ⟺ playback."""

    def __init__(self, lock: threading.Lock) -> None:
        self._lock = lock
        self.status = ModeStatus()

    def set_mode(self, mode: Mode) -> None:
        """Switch the active operating mode, clearing the inactive mode's readout."""
        with self._lock:
            sim = self.status.sim if mode == "simulator" else None
            transport = self.status.transport if mode == "playback" else None
            self.status = ModeStatus(mode=mode, sim=sim, transport=transport)

    def set_sim_readout(self, readout: SimReadout) -> None:
        """Publish the simulated aircraft's state. A no-op unless in simulator mode,
        so a last engine tick after a mode switch can't make the snapshot inconsistent."""
        with self._lock:
            if self.status.mode == "simulator":
                self.status = replace(self.status, sim=readout)

    def set_transport(self, transport: TransportStatus) -> None:
        """Publish the playback transport state. A no-op unless in playback mode."""
        with self._lock:
            if self.status.mode == "playback":
                self.status = replace(self.status, transport=transport)
