"""Broadcast store: counters for the NMEA-over-TCP broadcast (ADR-0002).

Written by the broadcaster threads; read through ``AppState.snapshot()``.
"""

from __future__ import annotations

import threading
from dataclasses import dataclass, replace


@dataclass(frozen=True)
class BroadcastStats:
    """Counters describing the TCP broadcast to nav apps."""

    clients: int = 0
    sentences_sent: int = 0
    dropped: int = 0


class BroadcastStore:
    """Client count and sent/dropped counters (every drop is counted, ADR-0004)."""

    def __init__(self, lock: threading.Lock) -> None:
        self._lock = lock
        self.stats = BroadcastStats()

    def client_connected(self) -> None:
        with self._lock:
            self.stats = replace(self.stats, clients=self.stats.clients + 1)

    def client_disconnected(self) -> None:
        with self._lock:
            # Never let the visible client count drop below zero.
            self.stats = replace(self.stats, clients=max(0, self.stats.clients - 1))

    def record_sent(self, count: int = 1) -> None:
        with self._lock:
            self.stats = replace(self.stats, sentences_sent=self.stats.sentences_sent + count)

    def record_drop(self, count: int = 1) -> None:
        with self._lock:
            self.stats = replace(self.stats, dropped=self.stats.dropped + count)
