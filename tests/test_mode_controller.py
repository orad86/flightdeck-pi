"""The ModeController pauses/activates the right source for each mode."""

from __future__ import annotations

from flightdeck_pi.app_state import AppState
from flightdeck_pi.config import PlaybackConfig, SimDefaultsConfig
from flightdeck_pi.mode_controller import ModeController
from flightdeck_pi.playback.engine import PlaybackEngine
from flightdeck_pi.sim.engine import SimEngine
from flightdeck_pi.threads import StoppableThread


class _FakeReader(StoppableThread):
    """A reader stand-in — never started; we only check its pause flag."""

    def __init__(self) -> None:
        super().__init__(name="fake-reader")

    def run(self) -> None:  # pragma: no cover - never started in these tests
        pass


def _paused(worker: StoppableThread) -> bool:
    """Read the pause flag via a call so mypy doesn't narrow it across switches."""
    return worker.paused


def test_simulator_pauses_readers_and_activates_engine() -> None:
    """Entering Simulator silences the live readers and runs the sim engine."""
    state = AppState()
    reader = _FakeReader()
    engine = SimEngine(state, SimDefaultsConfig())  # constructed paused
    controller = ModeController(state, readers=[reader], sim_engine=engine)

    controller.switch("simulator")
    assert _paused(reader)  # live source silenced
    assert not _paused(engine)  # sim engine active
    assert state.snapshot().mode.mode == "simulator"


def test_live_resumes_readers_and_parks_engine() -> None:
    """Returning to Live resumes the readers and parks the sim engine."""
    state = AppState()
    reader = _FakeReader()
    engine = SimEngine(state, SimDefaultsConfig())
    controller = ModeController(state, readers=[reader], sim_engine=engine)

    controller.switch("simulator")
    controller.switch("live")
    assert not _paused(reader)  # readers run again
    assert _paused(engine)  # sim engine parked
    assert state.snapshot().mode.mode == "live"


def test_playback_falls_back_to_live_until_its_engine_exists() -> None:
    """Switching to an unavailable mode degrades to Live, never wedging startup."""
    state = AppState()
    engine = SimEngine(state, SimDefaultsConfig())
    controller = ModeController(state, readers=[], sim_engine=engine)
    engaged = controller.switch("playback")
    assert engaged == "live"
    assert state.snapshot().mode.mode == "live"


def test_playback_activates_its_engine_and_parks_the_rest() -> None:
    """With a playback engine wired up, Playback runs it and parks readers + sim."""
    state = AppState()
    reader = _FakeReader()
    sim = SimEngine(state, SimDefaultsConfig())
    playback = PlaybackEngine(state, PlaybackConfig())
    controller = ModeController(state, readers=[reader], sim_engine=sim, playback_engine=playback)

    engaged = controller.switch("playback")
    assert engaged == "playback"
    assert _paused(reader)  # live source silenced
    assert _paused(sim)  # simulator parked
    assert not _paused(playback)  # playback active
    assert state.snapshot().mode.mode == "playback"
