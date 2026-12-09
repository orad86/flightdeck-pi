"""A tiny base class for the data-path worker threads, plus a watchdog.

Threading role: infrastructure. Each worker (serial reader, logger,
broadcaster) is a small subclass with a ``run()`` loop that checks
``self.stopping`` and exits promptly when asked to stop. Workers may call
:meth:`heartbeat` once per loop so the :class:`Watchdog` can detect a thread
that has wedged (e.g. the logger stuck in a hung ``fsync`` on a yanked USB).

Keeping this one place means every worker starts, stops, and joins the same
way — easy for a new maintainer to learn once and reuse.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable, Sequence
from typing import Protocol

from flightdeck_pi._util import RateLimiter
from flightdeck_pi.events import EventCode, emit_event

# How often the watchdog re-checks worker liveness.
_WATCHDOG_INTERVAL_S = 1.0
# Don't re-emit a stall event for the same wedged worker more than this often.
_WATCHDOG_EVENT_INTERVAL_S = 30.0


class StoppableThread(threading.Thread):
    """A ``Thread`` with a cooperative stop signal and a liveness heartbeat.

    Subclasses implement ``run()`` and loop ``while not self.stopping``. Call
    :meth:`request_stop` to ask it to finish, then :meth:`join` to wait. A
    worker that wants watchdog coverage calls :meth:`heartbeat` once per loop.

    Workers may also be *paused* (:meth:`request_pause` / :meth:`resume`): the
    operating-mode controller (ADR-0014) pauses a data-path reader at runtime so
    Simulator/Playback can drive the UI without the live reader fighting them. A
    paused worker parks on the resume event and does no work; :meth:`request_stop`
    also releases that event so shutdown still works while paused.
    """

    def __init__(self, name: str, *, monotonic: Callable[[], float] = time.monotonic) -> None:
        # daemon=False: we want clean joins on shutdown (the logger especially
        # must finish draining before the process exits).
        super().__init__(name=name, daemon=False)
        self._stop_event = threading.Event()
        # Set == running, cleared == paused. Starts running so existing workers
        # behave exactly as before unless something explicitly pauses them.
        self._resume_event = threading.Event()
        self._resume_event.set()
        self._monotonic = monotonic
        # Last time the worker made progress; the watchdog compares this to now.
        self._last_beat = monotonic()

    @property
    def stopping(self) -> bool:
        """True once a stop has been requested."""
        return self._stop_event.is_set()

    def request_stop(self) -> None:
        """Ask the thread to finish its current loop and exit."""
        self._stop_event.set()
        # Release a paused worker so it observes the stop and exits, rather than
        # parking on the resume event forever.
        self._resume_event.set()

    # ----------------------------------------------------------------- pause
    @property
    def paused(self) -> bool:
        """True while a pause has been requested and not yet resumed."""
        return not self._resume_event.is_set()

    def request_pause(self) -> None:
        """Ask the worker to leave its read loop (closing its port) and park."""
        self._resume_event.clear()

    def resume(self) -> None:
        """Wake a paused worker so it reconnects and runs again."""
        self._resume_event.set()

    def _wait_while_paused(self) -> None:
        """Block while paused, returning when resumed or asked to stop.

        ``request_stop`` also sets the resume event, so a parked worker wakes on
        shutdown; the caller's next ``self.stopping`` check then breaks the loop.
        """
        self._resume_event.wait()

    def _should_pause_or_stop(self) -> bool:
        """True if a read loop should exit cleanly (a pause or a stop was asked).

        A method, not an inline ``self.stopping or self.paused``, so a ``while``
        guard's narrowing doesn't make the in-loop check look like dead code.
        """
        return self.stopping or self.paused

    def heartbeat(self) -> None:
        """Stamp 'I am making progress' for the watchdog. Call once per loop."""
        self._last_beat = self._monotonic()

    @property
    def last_beat(self) -> float:
        """Monotonic timestamp of the most recent :meth:`heartbeat`."""
        return self._last_beat

    def _sleep_or_stop(self, seconds: float) -> bool:
        """Sleep up to ``seconds``, waking early if asked to stop.

        Returns True if a stop was requested during the wait (so callers can
        break out of a retry loop instead of sleeping the full time).
        """
        return self._stop_event.wait(timeout=seconds)


class _Watched(Protocol):
    """The slice of a worker the watchdog needs to see that it is still alive."""

    name: str

    @property
    def stopping(self) -> bool: ...
    def is_alive(self) -> bool: ...


class _Heartbeating(_Watched, Protocol):
    """A watched worker that also stamps a heartbeat (checked for stalls)."""

    @property
    def last_beat(self) -> float: ...


class Watchdog(StoppableThread):
    """Watches the data-path workers: stalls (``EVT_WORKER_STALL``) and deaths
    (``EVT_WORKER_DIED``).

    Threading role: one thread, off the data path. It owns nothing; it only reads
    each worker's liveness and :attr:`~StoppableThread.last_beat`.

    * **Stalled**: a heartbeating worker that is alive, not stopping, and has not
      beaten within ``stall_after_s``. The classic case is the logger wedged in a
      hung ``fsync`` on a disconnected USB drive. Reported only.
    * **Died**: a worker that is not alive and was never asked to stop, i.e. its
      ``run()`` ended on an unexpected exception. For a ``critical`` worker (GNSS
      reader, logger, broadcaster) recording or broadcast has silently stopped, so
      the watchdog calls ``on_fatal`` and the app exits for systemd to restart it
      (ADR-0039). An ``optional`` worker (IMU, ADS-B) is display-only (ADR-0007):
      its death is reported but never restarts the app, so it can't disturb
      GNSS logging.

    Failure mode: ``run`` never raises. Each death is reported once.
    """

    def __init__(
        self,
        workers: Sequence[_Heartbeating],
        *,
        stall_after_s: float,
        critical: Sequence[_Watched] = (),
        optional: Sequence[_Watched] = (),
        on_fatal: Callable[[str], None] | None = None,
        interval_s: float = _WATCHDOG_INTERVAL_S,
        monotonic: Callable[[], float] = time.monotonic,
    ) -> None:
        super().__init__(name="watchdog", monotonic=monotonic)
        self._workers = list(workers)
        self._critical = list(critical)
        self._optional = list(optional)
        self._on_fatal = on_fatal
        self._stall_after_s = stall_after_s
        self._interval_s = interval_s
        # One limiter per worker so a stall on one doesn't mute a stall on another.
        self._limiters = {
            w.name: RateLimiter(_WATCHDOG_EVENT_INTERVAL_S, clock=monotonic) for w in workers
        }
        self._reported_dead: set[str] = set()

    def run(self) -> None:
        while not self.stopping:
            now = self._monotonic()
            for worker in self._workers:
                self._check(worker, now)
            for watched in self._critical:
                self._check_alive(watched, critical=True)
            for watched in self._optional:
                self._check_alive(watched, critical=False)
            if self._sleep_or_stop(self._interval_s):
                break

    def _check(self, worker: _Heartbeating, now: float) -> None:
        """Flag a live worker whose heartbeat is too old (a stall)."""
        if worker.stopping or not worker.is_alive():
            return  # a stopping worker goes quiet; a dead one is _check_alive's job
        age = now - worker.last_beat
        if age > self._stall_after_s and self._limiters[worker.name].allow():
            emit_event(EventCode.WORKER_STALL, worker=worker.name, stalled_s=round(age, 1))

    def _check_alive(self, worker: _Watched, *, critical: bool) -> None:
        """Report a worker that died without being asked to stop (once)."""
        if worker.stopping or worker.is_alive() or worker.name in self._reported_dead:
            return
        self._reported_dead.add(worker.name)
        emit_event(EventCode.WORKER_DIED, worker=worker.name, critical=critical)
        if critical and self._on_fatal is not None:
            self._on_fatal(worker.name)
