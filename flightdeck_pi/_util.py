"""Small shared helpers for the data-path threads.

Threading role: none of its own — these are tiny utilities used by the worker
threads. Kept separate so both the serial reader and the broadcaster can share
one implementation.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable


class RateLimiter:
    """Allow an action at most once per ``min_interval_s``.

    Used to keep high-frequency events (malformed sentences, broadcast drops)
    from flooding the event log. The clock is injectable so tests are
    deterministic; it defaults to ``time.monotonic``.

    Thread-safe: ``allow()`` is guarded by a lock because a single limiter may
    be shared across threads (the broadcaster's drop limiter is called from
    every per-client sender thread). The lock is uncontended in the common
    single-writer cases (reader, logger).
    """

    def __init__(
        self, min_interval_s: float, *, clock: Callable[[], float] = time.monotonic
    ) -> None:
        self._min_interval_s = min_interval_s
        self._clock = clock
        self._last_allowed: float | None = None
        self._lock = threading.Lock()

    def allow(self) -> bool:
        """Return True if enough time has passed **since the last allowed call**.

        Note the semantic: it throttles calls that come too close together, it does
        not meter "one per fixed window". An idle period never resets it — the very
        first call after a long quiet stretch is always allowed.
        """
        with self._lock:
            now = self._clock()
            if self._last_allowed is None or (now - self._last_allowed) >= self._min_interval_s:
                self._last_allowed = now
                return True
            return False
