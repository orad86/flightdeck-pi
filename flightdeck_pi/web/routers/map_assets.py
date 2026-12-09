"""Map assets: pre-tiled charts, persisted map objects, and GeoTIFF overlays.

Charts are pre-tiled georeferenced basemaps (ADR-0006). Map objects (waypoints +
imported GPX routes/tracks) are stored as one document so each stays individually
editable and survives restarts. Overlays are raw GeoTIFFs stored server-side and
decoded client-side (no GDAL on the device). All off the data path — and an
overlay upload must never fill the disk and stop recording, so the body is capped
and a free-space floor is enforced.
"""

from __future__ import annotations

import json
import shutil
from pathlib import Path
from typing import Any

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse

from flightdeck_pi.web.context import AppContext
from flightdeck_pi.web.map_objects import read_objects, write_objects
from flightdeck_pi.web.models import ObjectsDoc
from flightdeck_pi.web.paths import (
    overlays_dir,
    require_safe_name,
)
from flightdeck_pi.web.uploads import stream_to_file

# The frontend's static dir (web/static): this file is web/routers/map_assets.py.
STATIC_DIR = Path(__file__).resolve().parent.parent / "static"

# Overlay GeoTIFFs share the writable runtime volume with the logs, so an upload
# must never be allowed to fill the disk and stop recording. Cap the body size,
# and refuse to start (or finish) if free space would drop below the floor.
_MAX_OVERLAY_BYTES = 256 * 1024 * 1024  # 256 MiB — generous for a tiled chart
_MIN_FREE_BYTES = 256 * 1024 * 1024  # keep at least this much free for recording


def iter_charts(static_dir: Path) -> list[dict[str, Any]]:
    """List pre-tiled charts under ``static_dir/charts/<id>/chart.json``.

    Each ``chart.json`` (written by ``scripts/build-chart-tiles.sh``) holds the
    display name, WGS84 bounds, and zoom range; we add the tile-URL template the
    frontend feeds to Leaflet. Unreadable/malformed entries are skipped, never
    raised — a bad chart must not break the API.
    """
    charts_dir = static_dir / "charts"
    if not charts_dir.is_dir():
        return []
    charts: list[dict[str, Any]] = []
    for meta in sorted(charts_dir.glob("*/chart.json")):
        try:
            data = json.loads(meta.read_text())
        except (OSError, ValueError):
            continue
        chart_id = meta.parent.name
        charts.append(
            {
                "id": chart_id,
                "name": data.get("name", chart_id),
                "bounds": data.get("bounds"),
                "minZoom": data.get("minZoom"),
                "maxZoom": data.get("maxZoom"),
                "url": f"charts/{chart_id}/{{z}}/{{x}}/{{y}}.png",
            }
        )
    return charts


def build_map_assets_router(ctx: AppContext) -> APIRouter:
    router = APIRouter()
    config = ctx.config

    # ---- Pre-tiled charts (basemaps). ----
    @router.get("/api/charts")
    def list_charts() -> dict[str, Any]:
        """Pre-tiled georeferenced charts available as Map-tab basemaps (ADR-0006)."""
        return {"charts": iter_charts(STATIC_DIR)}

    @router.delete("/api/charts/{chart_id}")
    def delete_chart(chart_id: str) -> dict[str, Any]:
        """Remove a pre-tiled chart (its whole tile directory)."""
        charts_dir = STATIC_DIR / "charts"
        target = charts_dir / require_safe_name(chart_id)
        if target.parent != charts_dir or not target.is_dir():
            raise HTTPException(status_code=404, detail="chart not found")
        shutil.rmtree(target)
        return {"deleted": chart_id}

    # ---- Persisted map objects (waypoints + GPX routes/tracks). ----
    # The whole set is saved as one document so every object — including each
    # waypoint exploded from a loaded GPX — stays individually editable and
    # survives restarts until removed.
    @router.get("/api/objects")
    def get_objects() -> dict[str, Any]:
        # One store for every client (ADR-0011).
        return {"objects": read_objects(config)}

    @router.put("/api/objects")
    def put_objects(doc: ObjectsDoc) -> dict[str, Any]:
        write_objects(config, doc.objects)
        return {"saved": len(doc.objects)}

    # ---- Overlay charts: GeoTIFFs stored server-side, rendered client-side. ----
    # We just store/serve the raw .tif (the browser decodes it with georaster);
    # storing it means an overlay survives a restart. Uploaded as the raw request
    # body (streamed to disk) so there's no multipart dependency.
    @router.get("/api/overlays")
    def list_overlays() -> dict[str, Any]:
        odir = overlays_dir(config)
        if not odir.is_dir():
            return {"overlays": []}
        return {"overlays": [{"id": p.stem, "name": p.stem} for p in sorted(odir.glob("*.tif"))]}

    @router.put("/api/overlays/{overlay_id}")
    async def add_overlay(overlay_id: str, request: Request) -> dict[str, Any]:
        odir = overlays_dir(config)
        odir.mkdir(parents=True, exist_ok=True)
        oid = require_safe_name(overlay_id)
        await stream_to_file(
            request,
            odir / f"{oid}.tif",
            max_bytes=_MAX_OVERLAY_BYTES,
            min_free_bytes=_MIN_FREE_BYTES,
            what="overlay",
        )
        return {"id": oid, "name": oid}

    @router.get("/api/overlays/{overlay_id}")
    def get_overlay(overlay_id: str) -> FileResponse:
        path = overlays_dir(config) / f"{require_safe_name(overlay_id)}.tif"
        if not path.is_file():
            raise HTTPException(status_code=404, detail="overlay not found")
        return FileResponse(path, media_type="image/tiff")

    @router.delete("/api/overlays/{overlay_id}")
    def delete_overlay(overlay_id: str) -> dict[str, Any]:
        path = overlays_dir(config) / f"{require_safe_name(overlay_id)}.tif"
        if not path.is_file():
            raise HTTPException(status_code=404, detail="overlay not found")
        path.unlink()
        return {"deleted": overlay_id}

    return router
