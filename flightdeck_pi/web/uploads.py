"""Stream a raw request body to a file without ever starving live recording.

Threading role: called from async web routes only (ADR-0004), never the data path.
State ownership: none. Failure mode: raises ``HTTPException`` (413 too big, 507 low
disk, 422 empty) and removes the partial file, so a failed upload leaves nothing behind.

Uploads (recordings for playback, overlay GeoTIFFs) share the writable volume with the
raw NMEA logs, so the free-space floor is checked before the first byte **and again
every few MiB while streaming** (ADR-0036). A large upload into a nearly-full disk is
cut off before it can fill the volume and stop recording.
"""

from __future__ import annotations

import os
import shutil
from pathlib import Path

from fastapi import HTTPException, Request

# How often (in bytes written) to re-check free space while streaming. Small enough
# that one interval can't eat the floor, large enough that statvfs isn't per chunk.
_RECHECK_EVERY_BYTES = 8 * 1024 * 1024


async def stream_to_file(
    request: Request,
    final: Path,
    *,
    max_bytes: int,
    min_free_bytes: int,
    what: str,
    allow_empty: bool = True,
) -> int:
    """Write the request body to ``final`` atomically; return the bytes written.

    ``what`` names the thing in error messages ("recording", "overlay").
    """
    directory = final.parent
    if shutil.disk_usage(directory).free < min_free_bytes:
        raise HTTPException(status_code=507, detail=f"insufficient storage for {what}")
    tmp = directory / f"{final.name}.{os.getpid()}.part"
    written = 0
    next_check = _RECHECK_EVERY_BYTES
    try:
        with tmp.open("wb") as f:
            async for chunk in request.stream():
                written += len(chunk)
                if written > max_bytes:
                    raise HTTPException(status_code=413, detail=f"{what} exceeds {max_bytes} bytes")
                f.write(chunk)
                if written >= next_check:
                    next_check += _RECHECK_EVERY_BYTES
                    if shutil.disk_usage(directory).free < min_free_bytes:
                        raise HTTPException(
                            status_code=507, detail=f"insufficient storage for {what}"
                        )
        if written == 0 and not allow_empty:
            raise HTTPException(status_code=422, detail=f"empty {what}")
        os.replace(tmp, final)  # atomic: no torn file if the upload is interrupted
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise
    return written
