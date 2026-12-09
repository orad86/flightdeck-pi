"""The Broadcaster: a TCP server that streams NMEA to nav apps on port 10110.

Threading role: one acceptor thread plus one sender thread per connected
client. It owns the listening socket and the set of clients (guarded by a lock).

Each client has its own **bounded** queue. When a client is too slow and its
queue is full, we drop the **oldest** queued sentence (a nav app needs a fresh
fix, not a backlog), count the drop, and emit a rate-limited event. A slow or
dead client therefore degrades only its own stream.

The serial reader calls :meth:`broadcast` for each sentence; that call never
blocks (per-client enqueue is non-blocking with drop-oldest).

Ghost clients (ADR-0039): an iPad that leaves WiFi range never closes its socket,
so without help it would hold one of the ``max_clients`` slots for a long time.
TCP keepalive and a send timeout notice a vanished peer within about half a
minute and free its slot.

Failure mode: a client socket error disconnects just that client; the server
keeps running. The watchdog watches the acceptor thread through
:meth:`Broadcaster.is_alive`.
"""

from __future__ import annotations

import socket
import threading
from collections.abc import Callable
from queue import Empty, Full, Queue

from flightdeck_pi._util import RateLimiter
from flightdeck_pi.app_state import AppState
from flightdeck_pi.config import BroadcastConfig
from flightdeck_pi.events import EventCode, emit_event

# Sentences go out terminated with CRLF, per NMEA 0183.
_LINE_TERMINATOR = b"\r\n"
# How long a sender/acceptor blocks before re-checking the stop flag.
_POLL_TIMEOUT_S = 0.5
# A client whose socket can't take one sentence for this long is gone (its send
# buffer is full because the peer stopped ACKing). Generous for a slow WiFi link,
# short enough to free the slot quickly.
_SEND_TIMEOUT_S = 10.0
# TCP keepalive for idle clients: first probe after 10 s of silence, then every
# 5 s, give up after 3 missed probes, so a vanished peer is dropped in about 25 s.
# Linux-only options; on macOS (dev) only SO_KEEPALIVE is set.
_KEEPALIVE_IDLE_S = 10
_KEEPALIVE_INTERVAL_S = 5
_KEEPALIVE_PROBES = 3


def configure_client_socket(conn: socket.socket) -> None:
    """Apply the send timeout and TCP keepalive to an accepted client socket."""
    conn.settimeout(_SEND_TIMEOUT_S)
    conn.setsockopt(socket.SOL_SOCKET, socket.SO_KEEPALIVE, 1)
    for option, value in (
        ("TCP_KEEPIDLE", _KEEPALIVE_IDLE_S),
        ("TCP_KEEPINTVL", _KEEPALIVE_INTERVAL_S),
        ("TCP_KEEPCNT", _KEEPALIVE_PROBES),
    ):
        if hasattr(socket, option):
            conn.setsockopt(socket.IPPROTO_TCP, getattr(socket, option), value)


class Broadcaster:
    # The watchdog identifies watched workers by name (threads.Watchdog).
    name = "broadcaster"

    def __init__(self, config: BroadcastConfig, state: AppState, *, host: str = "") -> None:
        self._config = config
        self._state = state
        self._host = host  # "" = all interfaces (reachable from the hotspot subnet)
        self._server: socket.socket | None = None
        self._acceptor: threading.Thread | None = None
        self._stop_event = threading.Event()
        self._lock = threading.Lock()
        self._clients: dict[int, _Client] = {}
        self._next_client_id = 0
        self._drop_event_limiter = RateLimiter(1.0)

    @property
    def port(self) -> int:
        """The port actually bound (useful when the config asks for port 0)."""
        if self._server is None:
            raise RuntimeError("broadcaster is not started")
        return int(self._server.getsockname()[1])

    @property
    def stopping(self) -> bool:
        """True once :meth:`stop` was called (the watchdog then expects quiet)."""
        return self._stop_event.is_set()

    def is_alive(self) -> bool:
        """True while the acceptor thread runs. False before start or if it died."""
        return self._acceptor is not None and self._acceptor.is_alive()

    def start(self) -> None:
        """Bind, listen, and start accepting clients."""
        server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        server.bind((self._host, self._config.tcp_port))
        server.listen(self._config.max_clients)
        server.settimeout(_POLL_TIMEOUT_S)  # so accept() periodically checks the stop flag
        self._server = server
        self._acceptor = threading.Thread(target=self._accept_loop, name="broadcast-acceptor")
        self._acceptor.start()

    def broadcast(self, sentence: bytes) -> None:
        """Offer one sentence to every connected client (non-blocking)."""
        with self._lock:
            clients = list(self._clients.values())
        if not clients:
            return
        for client in clients:
            client.enqueue(sentence)
        self._state.broadcast.record_sent()

    def stop(self) -> None:
        """Stop accepting, disconnect all clients, and wait for threads to finish."""
        self._stop_event.set()
        if self._server is not None:
            self._server.close()
        if self._acceptor is not None:
            self._acceptor.join()
        with self._lock:
            clients = list(self._clients.values())
        for client in clients:
            client.stop()

    # ------------------------------------------------------------------ internal
    def _accept_loop(self) -> None:
        """Accept connections until stopped, enforcing the client limit."""
        assert self._server is not None
        while not self._stop_event.is_set():
            try:
                conn, addr = self._server.accept()
            except TimeoutError:
                continue  # periodic wakeup to re-check the stop flag
            except OSError:
                break  # server socket closed during shutdown
            self._register(conn, addr)

    def _register(self, conn: socket.socket, addr: tuple[str, int]) -> None:
        """Add a new client, or refuse it if we are at capacity."""
        with self._lock:
            if len(self._clients) >= self._config.max_clients:
                conn.close()  # at capacity — refuse politely
                return
            try:
                configure_client_socket(conn)
            except OSError:
                conn.close()  # the peer is already gone
                return
            client_id = self._next_client_id
            self._next_client_id += 1
            client = _Client(
                client_id,
                conn,
                maxsize=self._config.queue_size,
                on_drop=self._on_drop,
                on_disconnect=self._remove_client,
            )
            self._clients[client_id] = client
            # Start the sender thread *inside* the lock: stop() snapshots
            # self._clients under the same lock and joins each thread, so a
            # client must never be registered-but-not-yet-started (joining an
            # unstarted thread raises RuntimeError).
            client.start()
        self._state.broadcast.client_connected()
        emit_event(EventCode.BROADCAST_CLIENT_CONNECT, peer=f"{addr[0]}:{addr[1]}")

    def _remove_client(self, client_id: int) -> None:
        """Called by a client's sender thread when its socket fails or closes."""
        with self._lock:
            client = self._clients.pop(client_id, None)
        if client is None:
            return
        self._state.broadcast.client_disconnected()
        emit_event(EventCode.BROADCAST_CLIENT_DISCONNECT)

    def _on_drop(self) -> None:
        """Record a per-client drop; emit a rate-limited event."""
        self._state.broadcast.record_drop()
        if self._drop_event_limiter.allow():
            emit_event(EventCode.BROADCAST_DROP)


class _Client:
    """One connected nav app: a socket, a bounded queue, and a sender thread."""

    def __init__(
        self,
        client_id: int,
        conn: socket.socket,
        *,
        maxsize: int,
        on_drop: Callable[[], None],
        on_disconnect: Callable[[int], None],
    ) -> None:
        self._id = client_id
        self._conn = conn
        self._queue: Queue[bytes] = Queue(maxsize=maxsize)
        self._on_drop = on_drop
        self._on_disconnect = on_disconnect
        self._stop_event = threading.Event()
        self._thread = threading.Thread(
            target=self._send_loop, name=f"broadcast-client-{client_id}"
        )

    def start(self) -> None:
        self._thread.start()

    def enqueue(self, sentence: bytes) -> None:
        """Queue a sentence, dropping the oldest if the client is too slow.

        Every sentence that fails to be delivered is counted (ADR-0002). The paths:
        the fast path enqueues and returns; when full, we evict the oldest (counting
        it as one drop) to make room for the freshest fix. Two races with the sender
        thread are handled: if it drained the queue between our Full and the evict,
        the evict finds it empty (no drop counted, there's room now); if it is still
        full after the evict, the new sentence is dropped too (counted separately).
        The counter is therefore exact in every path.
        """
        try:
            self._queue.put_nowait(sentence)
            return
        except Full:
            pass
        # Full: drop the oldest to make room for the freshest fix.
        try:
            self._queue.get_nowait()
            self._on_drop()  # the evicted oldest sentence is a counted drop
        except Empty:
            pass  # sender just drained it; there may be room now
        try:
            self._queue.put_nowait(sentence)
        except Full:
            self._on_drop()  # still full (sender racing) — this sentence is dropped too

    def stop(self) -> None:
        """Signal the sender to finish, close the socket, and join."""
        self._stop_event.set()
        self._conn.close()
        self._thread.join()

    def _send_loop(self) -> None:
        """Pull sentences from the queue and write them to the socket."""
        try:
            while not self._stop_event.is_set():
                try:
                    sentence = self._queue.get(timeout=_POLL_TIMEOUT_S)
                except Empty:
                    continue
                self._conn.sendall(sentence + _LINE_TERMINATOR)
        except OSError:
            pass  # client went away; fall through to disconnect
        finally:
            self._conn.close()  # release the server-side socket
            self._on_disconnect(self._id)
