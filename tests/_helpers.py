"""Shared test helpers for the thread-worker integration tests."""

from __future__ import annotations

import time
from collections.abc import Callable
from typing import Any

from fastapi.testclient import TestClient


def wait_until(
    predicate: Callable[[], bool], *, timeout: float = 2.0, interval: float = 0.01
) -> bool:
    """Poll ``predicate`` until it is true or ``timeout`` elapses.

    Returns the final result so tests can assert on it. Used instead of fixed
    sleeps so the threaded tests are fast and not flaky.
    """
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(interval)
    return predicate()


class LocalClient(TestClient):
    """A ``TestClient`` that addresses the app as ``localhost``.

    The app refuses unknown Host headers (TrustedHost, ADR-0036) and TestClient's
    default ``testserver`` host is not on the allow-list, so tests use this instead.
    """

    def __init__(self, app: Any, **kwargs: Any) -> None:
        kwargs.setdefault("base_url", "http://localhost")
        super().__init__(app, **kwargs)

    def websocket_connect(self, url: str, *args: Any, **kwargs: Any) -> Any:
        """Starlette's WebSocket test session ignores ``base_url``; set the Host explicitly."""
        headers = dict(kwargs.pop("headers", None) or {})
        headers.setdefault("host", "localhost")
        return super().websocket_connect(url, *args, headers=headers, **kwargs)
