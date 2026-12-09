"""Operating modes: switch + drive the simulator / playback (ADR-0014).

All off the data path: a switch only flips the workers' pause flags and sets
``AppState.mode``; sim/playback commands touch only their (paused-when-inactive)
engine. None of this can disturb logging or broadcast. The mode-control endpoints
report 503 when the app was built without a ``ModeController`` (Live only).
"""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from typing import Any

from fastapi import APIRouter, HTTPException, Request

from flightdeck_pi import storage
from flightdeck_pi.app_state import AppState, Mode
from flightdeck_pi.mode_controller import ModeController
from flightdeck_pi.playback.engine import PlaybackEngine
from flightdeck_pi.web.context import AppContext
from flightdeck_pi.web.models import (
    ModeIn,
    SimControlsIn,
    TransportIn,
)
from flightdeck_pi.web.paths import active_dir, require_safe_name
from flightdeck_pi.web.serializers import mode_payload, sim_controls_payload
from flightdeck_pi.web.uploads import stream_to_file

# An imported recording shares the writable volume with the live logs, so an upload must
# never fill the disk and stop recording: cap the body and keep a free-space floor.
_MAX_RECORDING_BYTES = 1024 * 1024 * 1024  # 1 GiB — days of NMEA fit comfortably
_MIN_FREE_BYTES = 256 * 1024 * 1024  # keep at least this much free for recording


def build_modes_router(ctx: AppContext) -> APIRouter:
    router = APIRouter()
    config, state = ctx.config, ctx.state

    @router.get("/api/mode")
    def get_mode() -> dict[str, Any]:
        return mode_payload(state.snapshot().mode)

    @router.post("/api/mode")
    def set_mode(update: ModeIn) -> dict[str, Any]:
        controller = _require_modes(ctx.mode_controller)
        target = _parse_mode(update.mode)
        if target == "playback":
            engine = controller.playback_engine
            if engine is None:
                raise HTTPException(status_code=503, detail="playback is not available")
            # A file is optional: entering Playback with none gives an idle play-bar
            # the operator then picks a recording from (a missing file still 404s).
            if update.file is not None:
                _load_recording(ctx, engine, update.file)
        controller.switch(target)
        return mode_payload(state.snapshot().mode)

    @router.get("/api/sim/controls")
    def get_sim_controls() -> dict[str, Any]:
        controller = _require_modes(ctx.mode_controller)
        return sim_controls_payload(controller.sim_engine.current_controls())

    @router.post("/api/sim/controls")
    def set_sim_controls(update: SimControlsIn) -> dict[str, Any]:
        controller = _require_modes(ctx.mode_controller)
        _require_mode(state, "simulator")
        sim = controller.sim_engine
        current = sim.current_controls()
        sim.set_controls(
            replace(
                current,
                turn_rate_dps=_pick(update.turnRateDps, current.turn_rate_dps),
                airspeed_kn=_pick(update.airspeedKn, current.airspeed_kn),
                vertical_speed_fpm=_pick(update.verticalSpeedFpm, current.vertical_speed_fpm),
                wind_dir_deg=_pick(update.windDirDeg, current.wind_dir_deg),
                wind_speed_kn=_pick(update.windSpeedKn, current.wind_speed_kn),
            )
        )
        return sim_controls_payload(sim.current_controls())

    @router.post("/api/sim/reset")
    def reset_sim() -> dict[str, Any]:
        controller = _require_modes(ctx.mode_controller)
        _require_mode(state, "simulator")
        controller.sim_engine.reset()
        return sim_controls_payload(controller.sim_engine.current_controls())

    @router.get("/api/playback/logs")
    def list_playback_logs() -> dict[str, Any]:
        """The recordings available to replay (the .nmea files on the active device)."""
        files = storage.list_log_files(active_dir(config, state))
        return {
            "logs": [
                {"name": f.name, "sizeBytes": f.size_bytes, "modifiedUtc": f.modified_utc}
                for f in files
                if f.name.endswith(".nmea")
            ]
        }

    @router.put("/api/playback/recordings/{name}")
    async def import_recording(name: str, request: Request) -> dict[str, Any]:
        """Import (upload) a `.nmea` recording so it appears in the Playback picker.

        Streamed straight to disk (no multipart dependency), like the overlay upload.
        Recordings share the writable volume with live logs, so the body is size-capped
        and a free-space floor is enforced first — an import must never fill the disk and
        starve recording (ADR-0004/0016). The name is sanitised and forced to `.nmea`.
        """
        directory = Path(active_dir(config, state))
        directory.mkdir(parents=True, exist_ok=True)
        stem = require_safe_name(name)
        if stem.lower().endswith(".nmea"):
            stem = stem[: -len(".nmea")]
        if not stem:
            raise HTTPException(status_code=422, detail=f"invalid recording name: {name!r}")
        final = directory / f"{stem}.nmea"
        # Never overwrite: a same-named import would destroy a recording — or, worse, the
        # session the logger is writing right now (ADR-0036).
        if final.exists():
            raise HTTPException(status_code=409, detail=f"a recording named {final.name} exists")
        written = await stream_to_file(
            request,
            final,
            max_bytes=_MAX_RECORDING_BYTES,
            min_free_bytes=_MIN_FREE_BYTES,
            what="recording",
            allow_empty=False,
        )
        return {"name": f"{stem}.nmea", "sizeBytes": written}

    @router.post("/api/playback/transport")
    def playback_transport(update: TransportIn) -> dict[str, Any]:
        controller = _require_modes(ctx.mode_controller)
        _require_mode(state, "playback")
        engine = controller.playback_engine
        if engine is None:
            raise HTTPException(status_code=503, detail="playback is not available")
        _apply_transport(engine, update)
        return mode_payload(state.snapshot().mode)

    return router


# --------------------------------------------------------------------------- #
# Small dispatch/guard helpers (pure; no state of their own).                  #
# --------------------------------------------------------------------------- #


def _require_modes(controller: ModeController | None) -> ModeController:
    """Narrow the optional controller to a present one, or 503 if modes are off."""
    if controller is None:
        raise HTTPException(status_code=503, detail="operating modes are not enabled")
    return controller


def _require_mode(state: AppState, mode: Mode) -> None:
    """Reject a command that only applies in a specific mode (422 otherwise)."""
    if state.snapshot().mode.mode != mode:
        raise HTTPException(status_code=422, detail=f"not in {mode} mode")


def _parse_mode(value: str) -> Mode:
    """Validate + narrow a client-supplied mode string to a ``Mode`` literal."""
    if value == "simulator":
        return "simulator"
    if value == "playback":
        return "playback"
    if value == "live":
        return "live"
    raise HTTPException(status_code=400, detail="mode must be live, simulator, or playback")


def _pick(new: float | None, current: float) -> float:
    """Partial-update merge: keep ``current`` unless ``new`` was supplied."""
    return current if new is None else new


def _load_recording(ctx: AppContext, engine: PlaybackEngine, name: str) -> None:
    """Load a recording, plus its ``.pchr`` IMU twin if one was recorded alongside."""
    directory = active_dir(ctx.config, ctx.state)
    path = storage.resolve_log_file(directory, name)
    if path is None or not path.is_file():
        raise HTTPException(status_code=404, detail="recording not found")
    twin = storage.find_imu_twin(directory, name)
    imu_lines, imu_start_s = (_read_lines(twin[0]), twin[1]) if twin else ([], 0.0)
    engine.load(_read_lines(path), file_name=name, imu_lines=imu_lines, imu_start_s=imu_start_s)


def _read_lines(path: Path) -> list[bytes]:
    """Read a recording's lines for replay."""
    # Read line by line (not read_bytes + split) so a large recording is never held in
    # memory twice while the playback index is built (ADR-0036).
    lines: list[bytes] = []
    try:
        with path.open("rb") as f:
            lines.extend(raw.rstrip(b"\n") for raw in f)
    except OSError as exc:
        raise HTTPException(status_code=500, detail="cannot read recording") from exc
    return lines


def _apply_transport(engine: PlaybackEngine, update: TransportIn) -> None:
    """Dispatch one play-bar command to the playback engine."""
    action = update.action
    if action == "play":
        engine.play()
    elif action == "pause":
        engine.pause()
    elif action == "stop":
        engine.stop()
    elif action == "seek":
        if update.elapsedS is None:
            raise HTTPException(status_code=400, detail="seek requires elapsedS")
        engine.seek(update.elapsedS)
    elif action == "speed":
        if update.speed is None:
            raise HTTPException(status_code=400, detail="speed requires speed")
        engine.set_speed(update.speed)
    else:
        raise HTTPException(
            status_code=400, detail="action must be play, pause, stop, seek, or speed"
        )
