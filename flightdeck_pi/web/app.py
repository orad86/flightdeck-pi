"""FastAPI application factory: wire the context, lifespan, and routers.

Threading role: this is the asyncio web layer, kept strictly **off** the data
path. It only ever *reads* shared state via ``AppState.snapshot()`` and applies
operator commands through ``AppState``'s thread-safe mutators — so a slow or
failing web request can never block the serial reader, logger, or broadcaster.

State ownership: none. It holds references to the immutable config and the shared
``AppState``; the optional ``pipeline`` (the data-path threads) is started and
stopped by the app lifespan when running for real.

The endpoints themselves live in small per-domain routers under ``web/routers/``;
the request schemas in ``web/models.py``; the pure snapshot→JSON serialisers in
``web/serializers/``; flight-plan persistence in ``web/flightplan_store.py``;
and filesystem helpers in ``web/paths.py``. This module just assembles them.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
from collections.abc import AsyncIterator, Awaitable, Callable
from typing import Protocol

from fastapi import FastAPI
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles

from flightdeck_pi.app_state import AppState
from flightdeck_pi.config import AppConfig
from flightdeck_pi.mode_controller import ModeController
from flightdeck_pi.web.context import build_context
from flightdeck_pi.web.flightplan_store import read_flightplan
from flightdeck_pi.web.paths import flightplan_file, safe_name
from flightdeck_pi.web.routers import (
    build_flightplan_router,
    build_logging_files_router,
    build_map_assets_router,
    build_modes_router,
    build_plan_library_router,
    build_status_router,
)
from flightdeck_pi.web.routers.map_assets import STATIC_DIR, iter_charts
from flightdeck_pi.web.security import IpLiteralHosts, RequestGuard, SecurityHeaders
from flightdeck_pi.web.serializers import status_payload

# Re-exported at their historical import site so existing tests (and any external
# caller) can keep importing these helpers from ``web.app``; the implementations
# now live in the split modules above.
_status_payload = status_payload
_safe_name = safe_name
_iter_charts = iter_charts

_LOG = logging.getLogger(__name__)

# Restart delays for a crashed background web task: start quick, double up to a
# ceiling so a task that fails every time can't spin the Pi's CPU or flood the log.
_TASK_RESTART_MIN_S = 1.0
_TASK_RESTART_MAX_S = 30.0


async def supervise(
    name: str,
    loop: Callable[[], Awaitable[None]],
    *,
    sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
) -> None:
    """Run a background web task, restarting it with backoff if it raises.

    Without this, one unexpected exception would end the task silently: the
    leg auto-sequencing or the flight-log detector would just stop while the UI
    kept running. A loop that *returns* (e.g. its feature is disabled) is done.
    Cancellation (app shutdown) passes straight through.
    """
    delay = _TASK_RESTART_MIN_S
    while True:
        try:
            await loop()
            return
        except asyncio.CancelledError:
            raise
        except Exception:
            _LOG.exception("web task %r crashed; restarting in %.0f s", name, delay)
            await sleep(delay)
            delay = min(delay * 2, _TASK_RESTART_MAX_S)


class Pipeline(Protocol):
    """The data-path threads, started/stopped by the app lifespan."""

    def start(self) -> None: ...
    def stop(self) -> None: ...


def create_app(
    config: AppConfig,
    state: AppState,
    *,
    pipeline: Pipeline | None = None,
    mode_controller: ModeController | None = None,
) -> FastAPI:
    """Build the FastAPI app.

    Pass ``pipeline`` when running for real so the data-path threads start with
    the server and stop with it (logger last). Tests omit it and exercise the
    API against an ``AppState`` they drive directly.

    Pass ``mode_controller`` to enable the operating-mode command path
    (switch / simulator controls / playback transport, ADR-0014); without it the
    mode-control endpoints report 503 and only Live is reachable.
    """

    ctx = build_context(config, state, mode_controller)

    # Restore any previously-active flight plan so a field reboot keeps navigating.
    persisted = read_flightplan(flightplan_file(config))
    if persisted is not None:
        state.nav.set_flight_plan(persisted)

    @contextlib.asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        if pipeline is not None:
            pipeline.start()
        # Background web-layer tasks, each the single owner of its concern and all
        # strictly off the data path: leg auto-sequencing.
        tasks = [
            asyncio.create_task(supervise("auto-sequence", _auto_sequence_loop)),
        ]
        try:
            yield
        finally:
            for task in tasks:
                task.cancel()
            for task in tasks:
                with contextlib.suppress(asyncio.CancelledError):
                    await task
            if pipeline is not None:
                pipeline.stop()

    async def _auto_sequence_loop() -> None:
        """The sole driver of leg auto-sequencing, ticking at the UI refresh rate."""
        interval = 1.0 / config.web.refresh_hz
        while True:
            here = state.gnss_snapshot()
            state.nav.advance_flight_plan(here.latitude, here.longitude)
            # Advance the flight-director vertical capture (VS → ALT at the preselect guard).
            alt_ft = here.elevation_m * 3.28084 if here.elevation_m is not None else None
            state.nav.tick_flight_director(alt_ft)
            await asyncio.sleep(interval)

    app = FastAPI(title="FlightDeck Pi", lifespan=lifespan)
    # Request hardening (ADR-0036). Starlette runs the LAST-added middleware first, so a
    # request meets TrustedHost (DNS-rebinding guard) before the same-origin/body guard.
    app.add_middleware(RequestGuard)
    allowed_hosts = [*config.web.allowed_hosts, config.hotspot.gateway_ip]
    # A bare-IP Host can't come from DNS rebinding, so it skips the allow-list.
    app.add_middleware(IpLiteralHosts, allowed_hosts=allowed_hosts)
    # Outermost, so even the guards' own rejections carry the security headers.
    app.add_middleware(SecurityHeaders)
    app.include_router(build_status_router(ctx))
    app.include_router(build_logging_files_router(ctx))
    app.include_router(build_modes_router(ctx))
    app.include_router(build_flightplan_router(ctx))
    app.include_router(build_plan_library_router(ctx))
    app.include_router(build_map_assets_router(ctx))

    # Serve the frontend if it has been built into web/static (Phase 5).
    if STATIC_DIR.is_dir():
        app.mount("/", StaticFiles(directory=str(STATIC_DIR), html=True), name="static")
    else:

        @app.get("/")
        def root() -> JSONResponse:
            return JSONResponse({"service": "flightdeck-pi", "status": "/api/status"})

    return app
