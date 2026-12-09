"""Broadcaster ghost-client handling and watchdog liveness (ADR-0039)."""

from __future__ import annotations

import socket
import sys

import pytest

from flightdeck_pi.app_state import AppState
from flightdeck_pi.broadcaster import Broadcaster, configure_client_socket
from flightdeck_pi.config import BroadcastConfig


def _tcp_pair() -> tuple[socket.socket, socket.socket]:
    """A connected pair of real TCP sockets on localhost (socketpair can't do
    AF_INET on macOS)."""
    with socket.create_server(("127.0.0.1", 0)) as server:
        client = socket.create_connection(server.getsockname())
        accepted, _ = server.accept()
    return accepted, client


def test_client_socket_gets_keepalive_and_send_timeout() -> None:
    """Accepted sockets enable SO_KEEPALIVE and a finite send timeout."""
    a, b = _tcp_pair()
    try:
        configure_client_socket(a)
        assert a.getsockopt(socket.SOL_SOCKET, socket.SO_KEEPALIVE) != 0
        assert a.gettimeout() == pytest.approx(10.0)
    finally:
        a.close()
        b.close()


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="Linux-only TCP options")
def test_linux_keepalive_timings_are_set() -> None:
    """On Linux the keepalive probes start after 10 s, every 5 s, 3 probes."""
    a, b = _tcp_pair()
    try:
        configure_client_socket(a)
        # Looked up by name: these constants exist only on Linux, and mypy also
        # type-checks this file against macOS.
        expected = {"TCP_KEEPIDLE": 10, "TCP_KEEPINTVL": 5, "TCP_KEEPCNT": 3}
        for option, value in expected.items():
            assert a.getsockopt(socket.IPPROTO_TCP, getattr(socket, option)) == value
    finally:
        a.close()
        b.close()


def test_broadcaster_liveness_for_the_watchdog() -> None:
    """is_alive tracks the acceptor thread; stopping turns on with stop()."""
    caster = Broadcaster(BroadcastConfig(tcp_port=0), AppState(), host="127.0.0.1")
    assert not caster.is_alive()
    caster.start()
    try:
        assert caster.is_alive()
        assert not caster.stopping
    finally:
        caster.stop()
    assert not caster.is_alive()
    assert caster.stopping
