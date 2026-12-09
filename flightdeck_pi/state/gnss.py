"""GNSS store: the running fix and the receiver serial counters.

Written by the GNSS serial reader (and the simulator/playback engines, which
stand in for it). Read through ``AppState.snapshot()`` / ``gnss_snapshot()``.
"""

from __future__ import annotations

import threading
from dataclasses import dataclass, replace

from flightdeck_pi.nmea_model import GnssState, apply_sentence
from flightdeck_pi.parser import ParsedSentence


@dataclass(frozen=True)
class SerialStats:
    """Counters describing the receiver connection.

    ``last_rx_monotonic`` is the ``time.monotonic()`` of the most recent byte
    read; the web layer compares it against a stale window to decide whether the
    receiver is "connected AND data flowing" (distinct from the port merely
    being open). None until the first read.
    """

    connected: bool = False
    bytes_in: int = 0
    sentences_valid: int = 0
    sentences_invalid: int = 0
    reconnects: int = 0
    last_rx_monotonic: float | None = None


class GnssStore:
    """The GNSS fix and serial counters. ``fix`` and ``serial`` are frozen values,
    replaced (never mutated) under the shared lock; read them only via a snapshot."""

    def __init__(self, lock: threading.Lock) -> None:
        self._lock = lock
        self.fix = GnssState()
        self.serial = SerialStats()

    def apply_nmea(self, parsed: ParsedSentence) -> None:
        """Fold a parsed sentence into the running GNSS state."""
        with self._lock:
            self.fix = apply_sentence(self.fix, parsed)

    def set_connected(self, *, connected: bool) -> None:
        with self._lock:
            self.serial = replace(self.serial, connected=connected)

    def record_serial_bytes(self, count: int, *, ts_monotonic: float | None = None) -> None:
        """Add to the byte counter and, when given, stamp the last-rx time.

        ``ts_monotonic`` (the reader's ``time.monotonic()``) feeds the GPS
        "data flowing" liveness check. Optional so callers that only care about
        the counter can omit it.
        """
        with self._lock:
            self.serial = replace(
                self.serial,
                bytes_in=self.serial.bytes_in + count,
                last_rx_monotonic=(
                    ts_monotonic if ts_monotonic is not None else self.serial.last_rx_monotonic
                ),
            )

    def record_valid_sentence(self) -> None:
        with self._lock:
            self.serial = replace(self.serial, sentences_valid=self.serial.sentences_valid + 1)

    def record_invalid_sentence(self) -> None:
        with self._lock:
            self.serial = replace(self.serial, sentences_invalid=self.serial.sentences_invalid + 1)

    def record_reconnect(self) -> None:
        with self._lock:
            self.serial = replace(self.serial, reconnects=self.serial.reconnects + 1)
