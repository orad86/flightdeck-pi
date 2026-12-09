"""Integration tests for the TCP broadcaster (delivery, drop-oldest, capacity)."""

from __future__ import annotations

import socket
from collections.abc import Iterator

import pytest

from flightdeck_pi.app_state import AppState
from flightdeck_pi.broadcaster import Broadcaster, _Client
from flightdeck_pi.config import BroadcastConfig
from tests._helpers import wait_until


def _broadcaster(state: AppState, **overrides: int) -> Broadcaster:
    config = BroadcastConfig(
        tcp_port=overrides.get("tcp_port", 0),  # 0 = ephemeral port chosen by the OS
        queue_size=overrides.get("queue_size", 8),
        max_clients=overrides.get("max_clients", 4),
    )
    return Broadcaster(config, state, host="127.0.0.1")


@pytest.fixture
def running() -> Iterator[tuple[Broadcaster, AppState]]:
    """A started broadcaster on a loopback ephemeral port, stopped on teardown."""
    state = AppState()
    broadcaster = _broadcaster(state)
    broadcaster.start()
    try:
        yield broadcaster, state
    finally:
        broadcaster.stop()


def test_client_drops_oldest_when_full() -> None:
    """A full per-client queue drops the OLDEST sentence and counts the drop."""
    sock_a, sock_b = socket.socketpair()
    drops: list[int] = []
    client = _Client(
        0, sock_a, maxsize=2, on_drop=lambda: drops.append(1), on_disconnect=lambda _: None
    )
    try:
        client.enqueue(b"first")
        client.enqueue(b"second")
        client.enqueue(b"third")  # queue full -> drop "first"
        assert drops == [1]
        # The two freshest sentences remain, oldest-first.
        assert client._queue.get_nowait() == b"second"
        assert client._queue.get_nowait() == b"third"
    finally:
        sock_a.close()
        sock_b.close()


def test_counts_both_drops_when_requeue_races(monkeypatch: pytest.MonkeyPatch) -> None:
    """If the queue is still full after evicting the oldest (sender racing), BOTH
    the evicted sentence and the new one are counted (ADR-0002: never silently drop)."""
    from queue import Empty, Full

    drops: list[int] = []
    sock_a, sock_b = socket.socketpair()
    client = _Client(
        0, sock_a, maxsize=2, on_drop=lambda: drops.append(1), on_disconnect=lambda _: None
    )

    class _AlwaysFull:
        """Holds an oldest item to evict, but never accepts a put (stays full)."""

        def __init__(self) -> None:
            self._items = [b"oldest"]

        def put_nowait(self, _: bytes) -> None:
            raise Full

        def get_nowait(self) -> bytes:
            if self._items:
                return self._items.pop(0)
            raise Empty

    client._queue = _AlwaysFull()  # type: ignore[assignment]
    try:
        client.enqueue(b"new")  # put fails -> evict oldest (drop 1) -> put fails (drop 2)
        assert drops == [1, 1]
    finally:
        sock_a.close()
        sock_b.close()


def test_delivers_sentence_to_connected_client(
    running: tuple[Broadcaster, AppState],
) -> None:
    """A broadcast sentence reaches a connected client, CRLF-terminated."""
    broadcaster, state = running
    with socket.create_connection(("127.0.0.1", broadcaster.port), timeout=2) as client:
        assert wait_until(lambda: state.snapshot().broadcast.clients == 1)
        broadcaster.broadcast(b"$GPGGA,test*00")
        client.settimeout(2)
        assert client.recv(1024) == b"$GPGGA,test*00\r\n"
        assert state.snapshot().broadcast.sentences_sent == 1


def test_disconnect_is_detected(running: tuple[Broadcaster, AppState]) -> None:
    """Closing a client eventually drops the visible client count back to zero."""
    broadcaster, state = running
    client = socket.create_connection(("127.0.0.1", broadcaster.port), timeout=2)
    assert wait_until(lambda: state.snapshot().broadcast.clients == 1)
    client.close()

    def gone() -> bool:
        # Each send attempt is what surfaces the dead socket to the sender thread.
        broadcaster.broadcast(b"$GPGGA,x*00")
        return state.snapshot().broadcast.clients == 0

    assert wait_until(gone, timeout=3)


def test_refuses_beyond_max_clients() -> None:
    """At capacity, a further connection is accepted then closed immediately."""
    state = AppState()
    broadcaster = _broadcaster(state, max_clients=1)
    broadcaster.start()
    try:
        first = socket.create_connection(("127.0.0.1", broadcaster.port), timeout=2)
        assert wait_until(lambda: state.snapshot().broadcast.clients == 1)

        refused = socket.create_connection(("127.0.0.1", broadcaster.port), timeout=2)
        refused.settimeout(2)
        assert refused.recv(16) == b""  # server closed the refused connection
        assert state.snapshot().broadcast.clients == 1

        first.close()
        refused.close()
    finally:
        broadcaster.stop()
