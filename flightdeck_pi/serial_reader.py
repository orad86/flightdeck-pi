"""The SerialReader thread: read NMEA from the F9P and fan it out.

Threading role: one thread. It is the *source* of the data path. It owns the
serial connection and the read buffer; it writes to the raw-log queue, hands
filtered sentences to the broadcaster, and updates AppState. It owns no locks
of its own (AppState and the queues are internally synchronised).

Flow per sentence (order matters for recording integrity):
  1. Put the raw line on the **unbounded** log queue *before* validating, so a
     parser or filter quirk can never cost us a recorded sentence.
  2. Validate; on success update AppState and, if it passes the filter, give it
     to the broadcaster. On failure, count it and emit a (rate-limited) event.

Reconnect: a serial error or a stale stream (no bytes for ``stale_timeout_s``)
closes the port and reconnects with exponential backoff.

Failure mode: never raises out of ``run``; serial errors become reconnects.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from queue import Queue
from typing import Protocol

from flightdeck_pi._util import RateLimiter
from flightdeck_pi.app_state import AppState
from flightdeck_pi.config import FilterConfig, SerialConfig
from flightdeck_pi.events import EventCode, emit_event
from flightdeck_pi.parser import passes_filter, validate
from flightdeck_pi.threads import StoppableThread

# A well-behaved receiver frames every NMEA sentence with a newline, so the
# residual buffer (a partial final sentence) is always tiny — the NMEA 0183 line
# limit is 82 bytes. A misconfigured or damaged device could stream newline-free
# bytes forever; without a cap the buffer would grow unbounded. Discard it past
# this (generous) ceiling — nothing valid is ever this long. Defensive only.
_MAX_BUFFER_BYTES = 65536


class SerialPort(Protocol):
    """The minimal serial interface we need — pyserial's ``Serial`` satisfies it.

    ``read`` returns up to ``size`` bytes, or ``b""`` when its timeout elapses
    with no data (so the reader stays responsive to shutdown and stale streams).
    """

    def read(self, size: int) -> bytes: ...
    def close(self) -> None: ...


# A factory the reader calls to (re)open the port. Injecting this keeps the
# reader testable: production passes a pyserial opener, tests pass a fake.
PortFactory = Callable[[], SerialPort]


class _Broadcastable(Protocol):
    """The slice of Broadcaster the reader uses (kept narrow for testing)."""

    def broadcast(self, sentence: bytes) -> None: ...


class SerialReader(StoppableThread):
    def __init__(
        self,
        config: SerialConfig,
        filters: FilterConfig,
        state: AppState,
        raw_log_queue: Queue[bytes],
        broadcaster: _Broadcastable,
        *,
        open_port: PortFactory,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        super().__init__(name="serial-reader")
        self._config = config
        self._filters = filters
        self._state = state
        self._log_queue = raw_log_queue
        self._broadcaster = broadcaster
        self._open_port = open_port
        self._clock = clock
        self._buffer = b""
        # Don't let a storm of malformed sentences flood the event log.
        self._malformed_limiter = RateLimiter(1.0, clock=clock)

    def run(self) -> None:
        """Connect, read, and reconnect until asked to stop."""
        backoff = self._config.reconnect_backoff.initial_s
        while not self.stopping:
            # Park here while paused (port stays closed): the mode controller
            # pauses the reader so Simulator/Playback drives the UI (ADR-0014).
            # A stop also wakes us, and the loop guard then breaks us out.
            if self.paused:
                self._wait_while_paused()
                continue
            try:
                self._run_one_connection()
                backoff = self._config.reconnect_backoff.initial_s  # clean exit: reset
            except OSError as exc:
                # Any serial-level error: close, count, back off, and retry.
                self._state.gnss.set_connected(connected=False)
                self._state.gnss.record_reconnect()
                emit_event(EventCode.PORT_RECONNECT, error=str(exc), backoff_s=backoff)
                if self._sleep_or_stop(backoff):
                    break
                backoff = min(backoff * 2, self._config.reconnect_backoff.max_s)

    def _run_one_connection(self) -> None:
        """Open the port and read until stop, pause, stale stream, or an error."""
        port = self._open_port()
        self._state.gnss.set_connected(connected=True)
        emit_event(EventCode.PORT_OPEN)
        last_rx = self._clock()
        try:
            while not self.stopping and not self.paused:
                data = port.read(self._config.read_chunk_bytes)
                if not data:
                    # A deliberate stop/pause is a clean exit, NOT a stale stream:
                    # breaking here avoids a spurious reconnect + backoff.
                    if self._should_pause_or_stop():
                        break
                    if self._clock() - last_rx > self._config.stale_timeout_s:
                        emit_event(EventCode.STALE_STREAM)
                        raise OSError("stale stream: no data within stale_timeout_s")
                    continue
                last_rx = self._clock()
                # Stamp last-rx so the UI's GPS "data flowing" check sees fresh bytes.
                self._state.gnss.record_serial_bytes(len(data), ts_monotonic=last_rx)
                self._consume(data)
        finally:
            port.close()
            self._state.gnss.set_connected(connected=False)
            emit_event(EventCode.PORT_CLOSED)

    def _consume(self, data: bytes) -> None:
        """Append bytes and process every complete line in the buffer."""
        self._buffer += data
        # Sentences are newline-terminated; split keeps any partial tail.
        while b"\n" in self._buffer:
            line, _, self._buffer = self._buffer.partition(b"\n")
            self._handle_line(line.rstrip(b"\r"))
        # Defensive: if the tail (no newline yet) has grown past the ceiling, the
        # stream is not framed NMEA — drop it so the buffer can't grow unbounded,
        # and note it (rate-limited) so a damaged device is diagnosable in the field.
        if len(self._buffer) > _MAX_BUFFER_BYTES:
            self._buffer = b""
            self._state.gnss.record_invalid_sentence()
            if self._malformed_limiter.allow():
                emit_event(EventCode.PARSER_MALFORMED)

    def _handle_line(self, line: bytes) -> None:
        """Log the raw line, then validate / route it."""
        if not line:
            return
        # 1. Log first, unconditionally — recording integrity comes before parsing.
        self._log_queue.put(line)

        # 2. Validate and route. (validate enforces the checksum; strict_checksum
        # is honoured-as-true for now — a lenient path is not yet implemented.)
        parsed = validate(line)
        if parsed is None:
            self._state.gnss.record_invalid_sentence()
            if self._malformed_limiter.allow():
                emit_event(EventCode.PARSER_MALFORMED)
            return

        self._state.gnss.record_valid_sentence()
        self._state.gnss.apply_nmea(parsed)
        if passes_filter(
            parsed,
            allow_talkers=self._filters.allow_talkers,
            allow_sentences=self._filters.allow_sentences,
        ):
            self._broadcaster.broadcast(line)
