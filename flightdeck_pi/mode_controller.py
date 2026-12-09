"""Switch the app between Live / Simulator / Playback at runtime (ADR-0014).

Threading role: orchestration, owned by the web app and run OFF the data path. A
switch only flips the workers' thread-safe pause/resume events and sets the mode
in ``AppState`` — it never starts, stops, or ``join()``s a data-path thread from a
web handler, so it can't stall the event loop or the recording path.

The invariant it enforces: the live readers run **only** in Live; the simulator
engine runs **only** in Simulator; the playback engine runs **only** in Playback.
Whatever is not the active source is paused (parked, doing nothing).
"""

from __future__ import annotations

import logging
import threading
from collections.abc import Sequence

from flightdeck_pi.app_state import AppState, Mode
from flightdeck_pi.playback.engine import PlaybackEngine
from flightdeck_pi.sim.engine import SimEngine
from flightdeck_pi.threads import StoppableThread

_LOG = logging.getLogger("flightdeck_pi")


class ModeController:
    """Engage one operating mode by pausing/resuming the source workers."""

    def __init__(
        self,
        state: AppState,
        *,
        readers: Sequence[StoppableThread],
        sim_engine: SimEngine,
        playback_engine: PlaybackEngine | None = None,
    ) -> None:
        self._state = state
        self._readers = list(readers)
        self._sim = sim_engine
        self._playback = playback_engine
        self._lock = threading.Lock()  # serialise concurrent switch requests

    @property
    def sim_engine(self) -> SimEngine:
        """The simulator engine (the web layer drives its controls / reset)."""
        return self._sim

    @property
    def playback_engine(self) -> PlaybackEngine | None:
        """The playback engine, or None if not wired up (the web loads/transports it)."""
        return self._playback

    def switch(self, target: Mode) -> Mode:
        """Engage ``target`` and record it in ``AppState``; returns the mode engaged.

        Falls back to Live if a mode's engine isn't wired up yet (e.g. playback
        before its PR lands), so a stale config default can't wedge startup.
        """
        with self._lock:
            engaged = self._resolve(target)
            # Set the mode BEFORE engaging: the engines' readout/transport publish
            # is gated on the active mode, so republish() must see it already set.
            self._state.modes.set_mode(engaged)
            self._engage(engaged)
            return engaged

    def apply_default(self, default: str) -> Mode:
        """Engage the configured boot mode (a config string), narrowed to a ``Mode``.

        Called once after the workers start. An unknown value falls back to Live so
        a bad config can never wedge startup.
        """
        if default == "simulator":
            return self.switch("simulator")
        if default == "playback":
            return self.switch("playback")
        return self.switch("live")

    def _resolve(self, target: Mode) -> Mode:
        if target == "playback" and self._playback is None:
            _LOG.warning("playback mode is not available yet; engaging live instead")
            return "live"
        return target

    def _engage(self, mode: Mode) -> None:
        # Readers are the live source — they run only in Live.
        for reader in self._readers:
            if mode == "live":
                reader.resume()
            else:
                reader.request_pause()
        # Simulator engine: active only in Simulator (re-seed on entry).
        if mode == "simulator":
            self._sim.reset()
            self._sim.resume()
        else:
            self._sim.request_pause()
        # Playback engine: active only in Playback. Re-publish its transport on
        # entry so a file loaded just before the switch surfaces on the play-bar.
        if self._playback is not None:
            if mode == "playback":
                self._playback.resume()
                self._playback.republish()
            else:
                self._playback.request_pause()
