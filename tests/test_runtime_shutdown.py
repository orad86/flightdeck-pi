"""The Runtime stops workers in the integrity-preserving order.

The single most important shutdown invariant (ADR-0004 / logger.py): readers stop
first (no new data), the broadcaster next, and the **logger last** so it drains
everything still queued before the process exits. This test records the order the
Runtime tears workers down and pins that contract, so a future worker added in the
wrong place is caught.
"""

from __future__ import annotations

from typing import cast

from flightdeck_pi.broadcaster import Broadcaster
from flightdeck_pi.logger import Logger
from flightdeck_pi.main import Runtime
from flightdeck_pi.serial_reader import SerialReader
from flightdeck_pi.threads import Watchdog


class _RecordingWorker:
    """A stand-in worker that records when it is asked to stop (request_stop/join)."""

    def __init__(self, name: str, order: list[str]) -> None:
        self._name = name
        self._order = order

    def request_stop(self) -> None:
        self._order.append(self._name)

    def join(self, timeout: float | None = None) -> None:  # Runtime calls join() after stop
        pass


class _RecordingBroadcaster:
    """The broadcaster is torn down via ``stop()`` (not request_stop/join)."""

    def __init__(self, name: str, order: list[str]) -> None:
        self._name = name
        self._order = order

    def stop(self) -> None:
        self._order.append(self._name)


def test_shutdown_stops_readers_first_and_logger_last() -> None:
    """Reader → (watchdog) → broadcaster → logger: the logger drains last."""
    order: list[str] = []
    reader = _RecordingWorker("reader", order)
    logger = _RecordingWorker("logger", order)
    watchdog = _RecordingWorker("watchdog", order)
    broadcaster = _RecordingBroadcaster("broadcaster", order)

    runtime = Runtime(
        cast(SerialReader, reader),
        cast(Logger, logger),
        cast(Broadcaster, broadcaster),
        watchdog=cast(Watchdog, watchdog),
    )
    runtime.stop()

    assert order[-1] == "logger"  # the logger is always the last to be stopped
    assert order.index("reader") < order.index("broadcaster")  # readers before the sink
    assert order.index("broadcaster") < order.index("logger")  # broadcaster before the logger
    assert order.index("watchdog") < order.index("logger")  # watchdog off before the drain
