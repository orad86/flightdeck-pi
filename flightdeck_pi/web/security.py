"""Request guard for the web layer: same-origin writes, JSON bodies, body-size cap,
plus the browser security headers on every response.

Threading role: pure ASGI middleware on the asyncio web layer (ADR-0004) — it never
touches the data path. State ownership: none (immutable settings only). Failure mode:
a rejected request gets a small JSON error; nothing else is affected.

Why (ADR-0036): the device has no login (ADR-0011), so the hotspot's WPA2 is the
boundary for *clients*. But a page the pilot's own browser loads (an ad, while the
iPad also has cellular data) could still POST to ``192.168.4.1`` and, say, switch to
Simulator mode — which pauses the readers and stops recording in flight. Browsers
always send ``Origin`` (or at least ``Referer``) on such a request, so we refuse any
state-changing request whose origin isn't the device itself. Non-browser clients
(curl, scripts, agents) send neither header and are unaffected. The same check runs on
the ``/ws`` handshake so no foreign page can stream live position.
"""

from __future__ import annotations

import ipaddress
import json
from collections.abc import Awaitable, Callable, MutableMapping
from typing import Any
from urllib.parse import urlsplit

from starlette.middleware.trustedhost import TrustedHostMiddleware

Scope = MutableMapping[str, Any]
Message = MutableMapping[str, Any]
Receive = Callable[[], Awaitable[Message]]
Send = Callable[[Message], Awaitable[None]]
ASGIApp = Callable[[Scope, Receive, Send], Awaitable[None]]

# Methods that can change state. GET/HEAD/OPTIONS never do in this API.
_UNSAFE_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})

# Default cap for request bodies on ordinary JSON routes. The largest legitimate body
# is a map-objects document (≤ 20k small records); 8 MiB is generous for that and
# still keeps a runaway client from exhausting a Pi's RAM.
DEFAULT_MAX_BODY_BYTES = 8 * 1024 * 1024

# Streaming upload routes enforce their own (larger) caps chunk by chunk, so the
# generic cap and the JSON content-type rule don't apply to them.
_UPLOAD_PREFIXES = ("/api/overlays/", "/api/playback/recordings/")


# Browser security headers, sent on every HTTP response (ADR-0036 amendment).
# The UI loads nothing from other origins, so the Content-Security-Policy can be
# strict: if an escaping bug ever let markup into the page, injected script still
# could not run or send data elsewhere.
# * style-src 'unsafe-inline': the UI and Leaflet build markup with style="…"
#   attributes. Inline *styles* can't execute code; inline *scripts* stay blocked.
# * img-src data: blob: : Leaflet's marker icons and the exported/rendered images.
# * worker-src blob: data: : the terrain library decodes GeoTIFFs in a web worker
#   it creates from a blob URL.
# * connect-src ws: wss: : older iPad Safari doesn't treat the same-origin
#   WebSocket as 'self'.
CONTENT_SECURITY_POLICY = "; ".join(
    (
        "default-src 'self'",
        "script-src 'self'",
        "style-src 'self' 'unsafe-inline'",
        "img-src 'self' data: blob:",
        "font-src 'self'",
        "connect-src 'self' ws: wss:",
        "worker-src 'self' blob: data:",
        "object-src 'none'",
        "base-uri 'self'",
        "form-action 'self'",
        "frame-ancestors 'none'",
    )
)
SECURITY_HEADERS: tuple[tuple[bytes, bytes], ...] = (
    (b"content-security-policy", CONTENT_SECURITY_POLICY.encode("ascii")),
    (b"x-content-type-options", b"nosniff"),  # never guess a script out of a data file
    (b"referrer-policy", b"no-referrer"),
    (b"cross-origin-opener-policy", b"same-origin"),
    (b"x-frame-options", b"DENY"),  # frame-ancestors for older browsers
)


# The page, its scripts and its styles must always match each other: a browser that
# reuses yesterday's app.js with today's index.html can fail to boot (it did, after the
# Log pane was removed). ``no-cache`` still lets the browser keep a copy but makes it
# revalidate every time, which costs one 304 per file on the LAN. Map tiles, charts and
# terrain keep normal caching: they're large and never depend on the code version.
_REVALIDATE_SUFFIXES = (".html", ".js", ".css")


def _must_revalidate(path: str) -> bool:
    return path.endswith("/") or path.endswith(_REVALIDATE_SUFFIXES)


class SecurityHeaders:
    """ASGI middleware adding :data:`SECURITY_HEADERS` to every HTTP response,
    and ``Cache-Control: no-cache`` to the page, scripts and styles."""

    def __init__(self, app: ASGIApp) -> None:
        self._app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self._app(scope, receive, send)
            return

        revalidate = _must_revalidate(scope.get("path", ""))

        async def send_with_headers(message: Message) -> None:
            if message["type"] == "http.response.start":
                present = {bytes(key).lower() for key, _ in message.get("headers", [])}
                extra = [(k, v) for k, v in SECURITY_HEADERS if k not in present]
                if revalidate and b"cache-control" not in present:
                    extra.append((b"cache-control", b"no-cache"))
                message["headers"] = [*message.get("headers", []), *extra]
            await send(message)

        await self._app(scope, receive, send_with_headers)


class IpLiteralHosts:
    """Let requests addressed to a bare IP through; send the rest to the host check.

    The DNS-rebinding guard (TrustedHostMiddleware with ``web.allowed_hosts``) exists
    because an attacker's *hostname* can be re-pointed at the Pi. A Host header that is
    an IP literal (``172.20.10.4:8080``, ``[fe80::1]:8080``) means the user typed the
    address, which a rebinding attack can't produce, so it needs no allow-list. That
    lets the UI work by IP on any network, not only at the hotspot gateway.
    """

    def __init__(self, app: ASGIApp, *, allowed_hosts: list[str]) -> None:
        self._app = app
        self._host_check = TrustedHostMiddleware(app, allowed_hosts=allowed_hosts)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] in ("http", "websocket") and _is_ip_literal(_header(scope, b"host")):
            await self._app(scope, receive, send)
        else:
            await self._host_check(scope, receive, send)


def _is_ip_literal(host: str | None) -> bool:
    """True for ``1.2.3.4``, ``1.2.3.4:80``, ``[::1]`` or ``[::1]:80``."""
    if not host:
        return False
    host = host.strip()
    if host.startswith("["):
        address = host[1 : host.find("]")] if "]" in host else ""
    else:
        address = host.rsplit(":", 1)[0] if host.count(":") == 1 else host
    try:
        ipaddress.ip_address(address)
    except ValueError:
        return False
    return True


class RequestGuard:
    """ASGI middleware enforcing same-origin writes, JSON POST bodies and a body cap."""

    def __init__(self, app: ASGIApp, *, max_body_bytes: int = DEFAULT_MAX_BODY_BYTES) -> None:
        self._app = app
        self._max_body_bytes = max_body_bytes

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "websocket":
            if not _same_origin(scope):
                # Closing before accept makes the server answer the handshake with 403.
                await send({"type": "websocket.close", "code": 1008})
                return
        elif scope["type"] == "http" and scope["method"] in _UNSAFE_METHODS:
            problem = self._check_http(scope)
            if problem is not None:
                await _reject(send, *problem)
                return
            if not _is_upload(scope):
                body = await _read_capped(receive, self._max_body_bytes)
                if body is None:
                    await _reject(send, 413, f"request body exceeds {self._max_body_bytes} bytes")
                    return
                receive = _replay(body, receive)
        await self._app(scope, receive, send)

    def _check_http(self, scope: Scope) -> tuple[int, str] | None:
        """Return ``(status, detail)`` when the request must be refused, else None."""
        if not _same_origin(scope):
            return 403, "cross-origin request refused"
        if _is_upload(scope):
            return None
        length = _content_length(scope)
        if length is not None and length > self._max_body_bytes:
            return 413, f"request body exceeds {self._max_body_bytes} bytes"
        # A POST with a body must be JSON. The CORS-"simple" types (form, multipart,
        # text/plain, or none) are exactly what a cross-site form or no-cors fetch can
        # send without a preflight, so refusing them is a second line of defence.
        has_body = (length or 0) > 0 or _header(scope, b"transfer-encoding") is not None
        if scope["method"] == "POST" and has_body:
            ctype = (_header(scope, b"content-type") or "").split(";")[0].strip().lower()
            if ctype != "application/json":
                return 415, "request body must be application/json"
        return None


def _same_origin(scope: Scope) -> bool:
    """True when the request carries no foreign Origin/Referer.

    ``Origin`` wins when present (``null`` — a sandboxed or file page — is foreign);
    otherwise ``Referer`` is checked. Neither header means a non-browser client.
    """
    host = (_header(scope, b"host") or "").strip().lower()
    origin = _header(scope, b"origin")
    if origin is not None:
        return _netloc(origin) == host and host != ""
    referer = _header(scope, b"referer")
    if referer is not None:
        return _netloc(referer) == host and host != ""
    return True


def _netloc(url: str) -> str | None:
    """The ``host[:port]`` of a URL, lower-cased, or None when it has none."""
    try:
        netloc = urlsplit(url.strip()).netloc
    except ValueError:
        return None
    return netloc.lower() or None


def _header(scope: Scope, name: bytes) -> str | None:
    """The first value of a request header, decoded as latin-1, or None."""
    for key, value in scope.get("headers", []):
        if key.lower() == name:
            return bytes(value).decode("latin-1")
    return None


def _content_length(scope: Scope) -> int | None:
    raw = _header(scope, b"content-length")
    if raw is None:
        return None
    try:
        return int(raw)
    except ValueError:
        return None


def _is_upload(scope: Scope) -> bool:
    return scope["method"] == "PUT" and str(scope.get("path", "")).startswith(_UPLOAD_PREFIXES)


async def _read_capped(receive: Receive, limit: int) -> bytes | None:
    """Read a whole (small, JSON) request body, or None once it exceeds ``limit``.

    Buffering is fine here: upload routes are exempt, and every other body is a small
    JSON document. This also catches a body without (or lying about) Content-Length.
    """
    chunks: list[bytes] = []
    seen = 0
    while True:
        message = await receive()
        if message["type"] != "http.request":
            break  # client went away; let the app see an empty body
        chunk = bytes(message.get("body", b""))
        seen += len(chunk)
        if seen > limit:
            return None
        chunks.append(chunk)
        if not message.get("more_body", False):
            break
    return b"".join(chunks)


def _replay(body: bytes, receive: Receive) -> Receive:
    """A ``receive`` that hands the app the buffered body once, then defers upstream."""
    sent = False

    async def wrapped() -> Message:
        nonlocal sent
        if not sent:
            sent = True
            return {"type": "http.request", "body": body, "more_body": False}
        return await receive()

    return wrapped


async def _reject(send: Send, status: int, detail: str) -> None:
    body = json.dumps({"detail": detail}).encode("utf-8")
    await send(
        {
            "type": "http.response.start",
            "status": status,
            "headers": [
                (b"content-type", b"application/json"),
                (b"content-length", str(len(body)).encode("ascii")),
            ],
        }
    )
    await send({"type": "http.response.body", "body": body})
