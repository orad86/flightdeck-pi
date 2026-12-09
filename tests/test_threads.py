"""Tests for the Watchdog worker-liveness monitor and StoppableThread pause."""

from __future__ import annotations

import contextlib
import json
import logging
import time

import pytest

from flightdeck_pi.threads import StoppableThread, Watchdog
from tests._helpers import wait_until


class _FakeWorker:
    """A stand-in worker with controllable heartbeat/liveness for the watchdog."""

    def __init__(self, name: str, last_beat: float, *, alive: bool = True, stopping: bool = False):
        self.name = name
        self._last_beat = last_beat
        self._alive = alive
        self._stopping = stopping

    @property
    def last_beat(self) -> float:
        return self._last_beat

    @property
    def stopping(self) -> bool:
        return self._stopping

    def is_alive(self) -> bool:
        return self._alive


def _stall_codes(caplog: pytest.LogCaptureFixture) -> list[str]:
    """Event codes captured from the events logger."""
    codes = []
    for record in caplog.records:
        with contextlib.suppress(ValueError, KeyError):
            codes.append(json.loads(record.getMessage())["code"])
    return codes


def _watchdog(worker: _FakeWorker, now: float) -> Watchdog:
    return Watchdog([worker], stall_after_s=10.0, monotonic=lambda: now)


def test_stalled_worker_emits_event(caplog: pytest.LogCaptureFixture) -> None:
    """A live worker whose heartbeat is older than the threshold is flagged."""
    worker = _FakeWorker("logger", last_beat=80.0)
    wd = _watchdog(worker, now=100.0)  # age 20s > 10s threshold
    with caplog.at_level(logging.INFO, logger="flightdeck_pi.events"):
        wd._check(worker, now=100.0)
    assert "EVT_WORKER_STALL" in _stall_codes(caplog)


def test_fresh_worker_is_not_flagged(caplog: pytest.LogCaptureFixture) -> None:
    """A worker beating within the threshold produces no event."""
    worker = _FakeWorker("logger", last_beat=95.0)
    wd = _watchdog(worker, now=100.0)  # age 5s < 10s
    with caplog.at_level(logging.INFO, logger="flightdeck_pi.events"):
        wd._check(worker, now=100.0)
    assert "EVT_WORKER_STALL" not in _stall_codes(caplog)


def test_stopping_or_dead_worker_is_not_flagged(caplog: pytest.LogCaptureFixture) -> None:
    """A stopping or already-dead worker is expected to go quiet — no false alarm."""
    stopping = _FakeWorker("logger", last_beat=0.0, stopping=True)
    dead = _FakeWorker("logger", last_beat=0.0, alive=False)
    with caplog.at_level(logging.INFO, logger="flightdeck_pi.events"):
        _watchdog(stopping, now=100.0)._check(stopping, now=100.0)
        _watchdog(dead, now=100.0)._check(dead, now=100.0)
    assert "EVT_WORKER_STALL" not in _stall_codes(caplog)


def test_stall_event_is_rate_limited(caplog: pytest.LogCaptureFixture) -> None:
    """A persistently stalled worker is reported once, not on every check."""
    worker = _FakeWorker("logger", last_beat=0.0)
    wd = _watchdog(worker, now=100.0)
    with caplog.at_level(logging.INFO, logger="flightdeck_pi.events"):
        wd._check(worker, now=100.0)
        wd._check(worker, now=101.0)  # still stalled, but within the event interval
    assert _stall_codes(caplog).count("EVT_WORKER_STALL") == 1


# --------------------------------------------------------------- pause / resume


class _CountingWorker(StoppableThread):
    """A minimal worker that ticks a counter each loop and parks while paused."""

    def __init__(self) -> None:
        super().__init__(name="counter")
        self.count = 0

    def run(self) -> None:
        while not self.stopping:
            if self.paused:
                self._wait_while_paused()
                continue
            self.count += 1
            time.sleep(0.005)


def test_should_pause_or_stop_reflects_signals() -> None:
    """The read-loop exit predicate tracks both the pause and stop signals."""
    w = _CountingWorker()
    assert w._should_pause_or_stop() is False
    w.request_pause()
    assert w.paused is True
    assert w._should_pause_or_stop() is True
    w.resume()
    assert w._should_pause_or_stop() is False
    w.request_stop()  # a stop also makes the loop want to exit
    assert w._should_pause_or_stop() is True


def test_pause_parks_the_loop_and_resume_continues() -> None:
    """A paused worker makes no progress; resuming lets it run again."""
    w = _CountingWorker()
    w.start()
    try:
        assert wait_until(lambda: w.count > 0)  # it is running
        w.request_pause()
        time.sleep(0.03)  # let any in-flight iteration finish and park
        parked = w.count
        # No further progress while paused (would advance many times if running).
        assert not wait_until(lambda: w.count > parked, timeout=0.1)
        assert w.paused is True
        w.resume()
        assert wait_until(lambda: w.count > parked)  # advances again
        assert w.paused is False
    finally:
        w.request_stop()
        w.join(timeout=2)
        assert not w.is_alive()


def test_request_stop_wakes_a_paused_worker() -> None:
    """Shutdown must release a parked worker so the process can exit."""
    w = _CountingWorker()
    w.start()
    w.request_pause()
    assert wait_until(lambda: w.paused)
    time.sleep(0.03)  # ensure it has parked in _wait_while_paused
    w.request_stop()
    w.join(timeout=2)
    assert not w.is_alive()


# ------------------------------------------------------------ dead workers (ADR-0039)


def _death_watchdog(
    *, critical: list[_FakeWorker], optional: list[_FakeWorker], fatal: list[str]
) -> Watchdog:
    return Watchdog(
        [],
        stall_after_s=10.0,
        critical=critical,
        optional=optional,
        on_fatal=fatal.append,
        monotonic=lambda: 0.0,
    )


def test_dead_critical_worker_triggers_fatal_exit_once(caplog: pytest.LogCaptureFixture) -> None:
    """A critical worker that died unasked emits EVT_WORKER_DIED and calls on_fatal once."""
    dead = _FakeWorker("logger", last_beat=0.0, alive=False)
    fatal: list[str] = []
    wd = _death_watchdog(critical=[dead], optional=[], fatal=fatal)
    with caplog.at_level(logging.INFO, logger="flightdeck_pi.events"):
        wd._check_alive(dead, critical=True)
        wd._check_alive(dead, critical=True)  # the next watchdog pass
    assert fatal == ["logger"]
    assert _stall_codes(caplog).count("EVT_WORKER_DIED") == 1


def test_dead_optional_worker_is_reported_but_not_fatal(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """A dead display-only worker (IMU/ADS-B) is reported but never restarts the app."""
    dead = _FakeWorker("adsb", last_beat=0.0, alive=False)
    fatal: list[str] = []
    wd = _death_watchdog(critical=[], optional=[dead], fatal=fatal)
    with caplog.at_level(logging.INFO, logger="flightdeck_pi.events"):
        wd._check_alive(dead, critical=False)
    assert fatal == []
    assert "EVT_WORKER_DIED" in _stall_codes(caplog)


def test_stopped_or_alive_critical_worker_is_not_fatal() -> None:
    """A worker that was asked to stop, or is still running, is not a death."""
    stopped = _FakeWorker("reader", last_beat=0.0, alive=False, stopping=True)
    running = _FakeWorker("broadcaster", last_beat=0.0)
    fatal: list[str] = []
    wd = _death_watchdog(critical=[stopped, running], optional=[], fatal=fatal)
    wd._check_alive(stopped, critical=True)
    wd._check_alive(running, critical=True)
    assert fatal == []


def test_watchdog_thread_detects_a_worker_that_ended_unasked() -> None:
    """End to end: a real thread whose run() ended without a stop request is a death."""

    class _EndsEarly(StoppableThread):
        def run(self) -> None:
            return  # as if an unexpected exception had ended the loop

    worker = _EndsEarly("serial-reader")
    worker.start()
    worker.join(timeout=2)
    fatal: list[str] = []
    wd = Watchdog([], stall_after_s=10.0, critical=[worker], on_fatal=fatal.append, interval_s=0.01)
    wd.start()
    try:
        assert wait_until(lambda: fatal == ["serial-reader"])
    finally:
        wd.request_stop()
        wd.join(timeout=2)
