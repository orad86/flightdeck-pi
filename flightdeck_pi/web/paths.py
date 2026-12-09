"""Filesystem path helpers + safe writes shared by the web routers.

Threading role: none — these are small pure/IO helpers used by request handlers
(off the data path, ADR-0004). They centralise two things every writable-file
endpoint needs: turning a client-supplied name into a traversal-safe id, and
writing a file *durably* (``atomic_write_text``, re-exported from ``storage``) so
a power loss on the field device never leaves a torn file. All runtime files live next to the
logging ``state_file`` on the writable volume.
"""

from __future__ import annotations

import re
from pathlib import Path

from fastapi import HTTPException

from flightdeck_pi.app_state import AppState
from flightdeck_pi.config import AppConfig

# The durable-write helper lives in ``storage`` (it has no web dependency, and the
# data path uses it too); re-exported here for the routers that already import it.
from flightdeck_pi.storage import atomic_write_text as atomic_write_text


def safe_name(name: str) -> str:
    """A filesystem-safe id: keep word chars/dot/dash, collapse the rest, no traversal."""
    return re.sub(r"[^A-Za-z0-9._-]", "-", name).strip("-.")


def require_safe_name(name: str) -> str:
    """A filesystem-safe id, or HTTP 422 when ``name`` sanitises to empty.

    Without this an input like ``"."`` or ``"../"`` collapses to ``""`` and would
    silently operate on a degenerate path (e.g. ``.json``) or collide with another
    plan; reject it explicitly instead so callers (and agents) get a clear error.
    """
    safe = safe_name(name)
    if not safe:
        raise HTTPException(status_code=422, detail=f"invalid name: {name!r}")
    return safe


def active_dir(config: AppConfig, state: AppState) -> str:
    """The log directory for the currently selected device."""
    if state.snapshot().logging.device == "external":
        return config.logging.external_mount
    return config.logging.internal_dir


def objects_file(config: AppConfig) -> Path:
    """Where the persisted map-objects document lives (a writable runtime dir)."""
    return Path(config.logging.state_file).parent / "objects.json"


def overlays_dir(config: AppConfig) -> Path:
    """Where uploaded overlay GeoTIFFs live (rendered client-side; a writable dir)."""
    return Path(config.logging.state_file).parent / "overlays"


def flightplan_file(config: AppConfig) -> Path:
    """Where the persisted *active* flight plan lives (a writable runtime dir)."""
    return Path(config.logging.state_file).parent / "flightplan.json"


def flightplans_dir(config: AppConfig) -> Path:
    """Where named saved flight plans live (one JSON per plan)."""
    return Path(config.logging.state_file).parent / "flightplans"
