"""FatalExit: a dead critical worker becomes a graceful shutdown + exit code 70 (ADR-0039)."""

from __future__ import annotations

import os
import signal

from flightdeck_pi.main import EXIT_WORKER_DIED, FatalExit
from tests._helpers import wait_until


def test_first_call_sends_sigterm_once_and_records_the_worker() -> None:
    """The first death signals this process once; later calls are ignored."""
    kills: list[tuple[int, int]] = []
    fatal = FatalExit(kill=lambda pid, sig: kills.append((pid, sig)), exit_now=lambda code: None)
    fatal("logger")
    fatal("broadcaster")
    assert kills == [(os.getpid(), signal.SIGTERM)]
    assert fatal.worker == "logger"


def test_safety_net_exits_with_code_70_if_shutdown_hangs() -> None:
    """If the graceful shutdown never finishes, the timer exits with EXIT_WORKER_DIED."""
    codes: list[int] = []
    fatal = FatalExit(kill=lambda pid, sig: None, exit_now=codes.append, grace_s=0.01)
    fatal("logger")
    assert wait_until(lambda: codes == [EXIT_WORKER_DIED])
    assert EXIT_WORKER_DIED == 70
