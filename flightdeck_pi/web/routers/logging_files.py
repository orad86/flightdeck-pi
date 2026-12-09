"""Recording control + log-file management.

Start/Stop recording and device selection go through ``AppState``'s thread-safe
mutators (the same command path recording control has always used) and are
persisted to the logging state file. File listing/download/delete operate on the
active device's log directory. All off the data path (ADR-0004).
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse

from flightdeck_pi import storage
from flightdeck_pi.web.context import AppContext
from flightdeck_pi.web.models import LoggingUpdate
from flightdeck_pi.web.paths import active_dir
from flightdeck_pi.web.serializers import logging_payload


def build_logging_files_router(ctx: AppContext) -> APIRouter:
    router = APIRouter()
    config, state = ctx.config, ctx.state

    @router.get("/api/logging")
    def get_logging() -> dict[str, Any]:
        return logging_payload(state.snapshot().logging)

    @router.post("/api/logging")
    def set_logging(update: LoggingUpdate) -> dict[str, Any]:
        """Apply a recording change and persist it.

        ``device`` switches the target. ``enabled`` true is a **Start** (opens a
        new session file, also closing any orphaned one); false is a **Stop**.
        ``imuLogMode`` picks one ``.nmea`` file (``unified``) or a ``.pchr`` twin
        (``separate``) for the IMU sentences, from the next IMU line on.
        """
        current = state.snapshot().logging
        if update.imuLogMode is not None:
            if update.imuLogMode not in ("unified", "separate"):
                raise HTTPException(
                    status_code=400, detail="imuLogMode must be unified or separate"
                )
            state.recording.set_imu_log_mode(update.imuLogMode)
        if update.device is not None:
            if update.device not in ("internal", "external"):
                raise HTTPException(status_code=400, detail="device must be internal or external")
            if update.device != current.device:
                state.recording.set_device(device=update.device)
        if update.enabled is not None:
            if update.enabled:
                # Recording is a Live-mode action: Simulator/Playback never write to
                # disk (their engines hold no logger queue), so a Start there would
                # only spin an empty logger and confuse the UI (ADR-0014).
                if state.snapshot().mode.mode != "live":
                    raise HTTPException(
                        status_code=409, detail="recording is only available in live mode"
                    )
                state.recording.start()
            else:
                state.recording.stop()
        new = state.snapshot().logging
        storage.write_logging_state(
            config.logging.state_file,
            device=new.device,
            enabled=new.enabled,
            imu_log_mode=new.imu_log_mode,
        )
        return logging_payload(new)

    @router.get("/api/devices")
    def get_devices() -> dict[str, Any]:
        devices = storage.available_devices(
            config.logging.internal_dir,
            config.logging.external_mount,
            require_mount=config.logging.external_require_mount,
        )
        return {
            "devices": [{"id": d.id, "label": d.label, "available": d.available} for d in devices]
        }

    @router.get("/api/files")
    def list_files() -> dict[str, Any]:
        files = storage.list_log_files(active_dir(config, state))
        return {
            "files": [
                {"name": f.name, "sizeBytes": f.size_bytes, "modifiedUtc": f.modified_utc}
                for f in files
            ]
        }

    @router.get("/api/files/{name}")
    def download_file(name: str) -> FileResponse:
        path = storage.resolve_log_file(active_dir(config, state), name)
        if path is None or not path.is_file():
            raise HTTPException(status_code=404, detail="file not found")
        return FileResponse(path, media_type="application/octet-stream", filename=name)

    @router.delete("/api/files/{name}")
    def delete_file(name: str) -> dict[str, Any]:
        """Delete a recording. The file being recorded right now is refused (409)."""
        logging_now = state.snapshot().logging
        active_name = logging_now.file_name if logging_now.enabled else None
        try:
            deleted = storage.delete_log_file(
                active_dir(config, state), name, active_name=active_name
            )
        except storage.ActiveFileError:
            raise HTTPException(
                status_code=409, detail="cannot delete the file being recorded; stop first"
            ) from None
        if not deleted:
            raise HTTPException(status_code=404, detail="file not found")
        return {"deleted": name}

    return router
