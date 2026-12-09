"""Integration test for the SerialReader thread using a pty loopback.

No hardware: ``pty.openpty`` gives us a master/slave pair. We put the slave in
raw mode (so the tty does not rewrite bytes), have the reader read from the
slave, and write NMEA into the master to play the role of the receiver.
"""

from __future__ import annotations

import os
import pty
import select
import threading
import tty
from queue import Queue

from flightdeck_pi.app_state import AppState
from flightdeck_pi.config import FilterConfig, SerialConfig
from flightdeck_pi.serial_reader import SerialReader
from tests._helpers import wait_until

# Canonical, externally-known-good sentences (their checksums are 0x47 / 0x6A).
GGA = b"$GPGGA,123519,4807.038,N,01131.000,E,1,08,0.9,545.4,M,46.9,M,,*47"
RMC = b"$GPRMC,123519,A,4807.038,N,01131.000,E,022.4,084.4,230394,003.1,W*6A"


class _FdPort:
    """A SerialPort backed by a file descriptor, with a select-based read timeout."""

    def __init__(self, fd: int) -> None:
        self._fd = fd

    def read(self, size: int) -> bytes:
        ready, _, _ = select.select([self._fd], [], [], 0.1)
        return os.read(self._fd, size) if ready else b""

    def close(self) -> None:
        # The test owns the pty fds and closes them in its teardown.
        pass


class _FakeBroadcaster:
    """Records the sentences the reader chose to broadcast."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._sent: list[bytes] = []

    def broadcast(self, sentence: bytes) -> None:
        with self._lock:
            self._sent.append(sentence)

    def received(self) -> list[bytes]:
        with self._lock:
            return list(self._sent)


def test_reads_frames_parses_and_fans_out() -> None:
    """The reader frames NMEA (even split across writes), logs raw, parses, broadcasts."""
    master, slave = pty.openpty()
    tty.setraw(slave)
    state = AppState()
    log_queue: Queue[bytes] = Queue()
    broadcaster = _FakeBroadcaster()
    reader = SerialReader(
        SerialConfig(read_chunk_bytes=4096, stale_timeout_s=100.0),
        FilterConfig(),
        state,
        log_queue,
        broadcaster,
        open_port=lambda: _FdPort(slave),
    )
    reader.start()
    try:
        os.write(master, GGA + b"\r\n")
        os.write(master, b"garbage-not-nmea\r\n")  # malformed: should be counted, not broadcast
        # A sentence split across two writes must still be framed correctly.
        os.write(master, RMC[:20])
        os.write(master, RMC[20:] + b"\r\n")

        assert wait_until(lambda: state.snapshot().serial.sentences_valid >= 2)
        assert wait_until(lambda: state.snapshot().serial.sentences_invalid >= 1)
        # The valid GGA gives us a fix and is broadcast.
        assert wait_until(lambda: state.snapshot().gnss.has_fix is True)
        assert wait_until(lambda: any(b"GGA" in s for s in broadcaster.received()))
        # The raw log gets every non-empty line, including the malformed one.
        assert wait_until(lambda: log_queue.qsize() >= 3)
        assert not any(b"garbage" in s for s in broadcaster.received())
    finally:
        reader.request_stop()
        reader.join(timeout=2)
        os.close(master)
        os.close(slave)


def test_consume_drops_unbounded_buffer_on_newline_free_stream() -> None:
    """A newline-free (non-NMEA) stream can't grow the read buffer without bound."""
    from flightdeck_pi.serial_reader import _MAX_BUFFER_BYTES

    state = AppState()
    log_queue: Queue[bytes] = Queue()
    reader = SerialReader(
        SerialConfig(),
        FilterConfig(),
        state,
        log_queue,
        _FakeBroadcaster(),
        open_port=lambda: _FdPort(-1),  # never opened: we drive _consume directly
    )
    # Feed more than the ceiling with no newline: the buffer must be dropped, not kept.
    reader._consume(b"x" * (_MAX_BUFFER_BYTES + 10))
    assert reader._buffer == b""
    assert state.snapshot().serial.sentences_invalid == 1  # the junk was counted
    assert log_queue.qsize() == 0  # no complete line was ever framed, so nothing logged

    # After the drop the reader still frames a following well-formed sentence.
    reader._consume(GGA + b"\r\n")
    assert log_queue.qsize() == 1
    assert state.snapshot().serial.sentences_valid == 1


def test_pause_stops_ingestion_without_reconnect_and_resume_continues() -> None:
    """Pausing closes the port and halts ingestion (no stale reconnect); resume drains."""
    master, slave = pty.openpty()
    tty.setraw(slave)
    state = AppState()
    log_queue: Queue[bytes] = Queue()
    broadcaster = _FakeBroadcaster()
    reader = SerialReader(
        SerialConfig(read_chunk_bytes=4096, stale_timeout_s=100.0),
        FilterConfig(),
        state,
        log_queue,
        broadcaster,
        open_port=lambda: _FdPort(slave),
    )
    reader.start()
    try:
        os.write(master, GGA + b"\r\n")
        assert wait_until(lambda: state.snapshot().serial.sentences_valid >= 1)
        assert state.snapshot().serial.connected is True

        reader.request_pause()
        # Leaving the read loop closes the port → the UI sees GPS disconnect.
        assert wait_until(lambda: state.snapshot().serial.connected is False)
        assert reader.paused is True
        valid_when_paused = state.snapshot().serial.sentences_valid

        # Bytes arriving while paused are not ingested (they wait in the pty buffer).
        os.write(master, RMC + b"\r\n")
        assert not wait_until(
            lambda: state.snapshot().serial.sentences_valid > valid_when_paused, timeout=0.3
        )
        # Pausing is a clean exit — it must never be counted as a reconnect.
        assert state.snapshot().serial.reconnects == 0

        # Resume: the reader reopens and drains the buffered sentence.
        reader.resume()
        assert wait_until(lambda: state.snapshot().serial.sentences_valid > valid_when_paused)
        assert state.snapshot().serial.connected is True
        assert state.snapshot().serial.reconnects == 0
    finally:
        reader.request_stop()
        reader.join(timeout=2)
        os.close(master)
        os.close(slave)
