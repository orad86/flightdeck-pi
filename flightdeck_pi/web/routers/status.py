"""Status + telemetry: GET /api/status and the /ws push loop.

Both return the same immutable snapshot the whole UI renders. The WebSocket
pushes it at ``web.refresh_hz``; every read is pure (no nav mutation — that is
owned by the app lifespan task).
"""

from __future__ import annotations

import asyncio
import json
from typing import Any

from fastapi import APIRouter, WebSocket, WebSocketDisconnect

from flightdeck_pi.web.context import AppContext


def build_status_router(ctx: AppContext) -> APIRouter:
    router = APIRouter()

    @router.get("/api/status")
    def get_status() -> dict[str, Any]:
        """The full live snapshot the UI renders."""
        return ctx.status_payload()

    @router.websocket("/ws")
    async def status_ws(websocket: WebSocket) -> None:
        """Push the status snapshot at ``web.refresh_hz`` until the client leaves."""
        await websocket.accept()
        interval = 1.0 / ctx.config.web.refresh_hz
        try:
            while True:
                # allow_nan=False: the payload is already sanitised (finite_or_none),
                # so a NaN here is a bug and must fail loudly in tests rather than
                # reach the browser as invalid JSON (send_json would let it through).
                frame = json.dumps(ctx.status_payload(), allow_nan=False, separators=(",", ":"))
                await websocket.send_text(frame)
                await asyncio.sleep(interval)
        except WebSocketDisconnect:
            pass

    return router
