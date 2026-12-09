"""Log-file management, device discovery, and logging-state persistence.

Threading role: none — these are plain functions the web layer calls to back the
logging panel (list/download/delete files, choose a device) and to persist the
operator's logging choice across restarts.

Security note: file names that come from the web are validated against a strict
pattern and confined to the log directory, so a request can never reach a path
like ``../../etc/passwd``.
"""

from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

# Log files are *.nmea (GPS) or *.pchr (IMU separate mode); accept only safe,
# extension-checked names with no path separators so downloads/deletes can't
# escape the directory.
_SAFE_NAME = re.compile(r"^[A-Za-z0-9._-]+\.(nmea|pchr)$")


@dataclass(frozen=True)
class LogFile:
    """One log file as the UI lists it."""

    name: str
    size_bytes: int
    modified_utc: str  # ISO-8601


@dataclass(frozen=True)
class Device:
    """A logging target the operator can select."""

    id: str  # "internal" | "external"
    label: str
    available: bool


def list_log_files(directory: str) -> list[LogFile]:
    """List ``*.nmea`` and ``*.pchr`` files in ``directory``, sorted by name.

    Both extensions are produced when ``imu_logging.mode`` is ``separate``;
    only ``*.nmea`` appears in unified mode. A missing directory yields [].
    """
    base = Path(directory)
    if not base.is_dir():
        return []
    paths = [p for ext in ("*.nmea", "*.pchr") for p in base.glob(ext) if p.is_file()]
    files = [_describe(p) for p in paths]
    return sorted(files, key=lambda f: f.name)


def resolve_log_file(directory: str, name: str) -> Path | None:
    """Return the safe path for ``name`` inside ``directory``, or None if invalid.

    Rejects anything that is not a plain ``*.nmea`` file name, and double-checks
    the resolved path really sits inside the directory (defence in depth).
    """
    if not _SAFE_NAME.match(name):
        return None
    base = Path(directory).resolve()
    candidate = (base / name).resolve()
    if candidate.parent != base:
        return None
    return candidate


class ActiveFileError(Exception):
    """Raised when asked to delete the file that is being recorded right now."""


def delete_log_file(directory: str, name: str, *, active_name: str | None = None) -> bool:
    """Delete a log file. Returns True if a file was removed, else False.

    Refuses (raises :class:`ActiveFileError`) to delete ``active_name``, the file
    the logger has open, and its ``.pchr`` twin (same stem, IMU separate mode). On
    Linux the logger would keep writing into the deleted inode, so the rest of the
    recording would be silently lost.
    """
    if active_name is not None and Path(name).stem == Path(active_name).stem:
        raise ActiveFileError(name)
    path = resolve_log_file(directory, name)
    if path is None or not path.is_file():
        return False
    path.unlink()
    return True


# Session files are named by their UTC start time, e.g. 2026-06-08T12-34-56Z.nmea.
_SESSION_STEM_FORMAT = "%Y-%m-%dT%H-%M-%SZ"
# Recordings made before the .pchr took its .nmea's name can start a moment apart.
_TWIN_TOLERANCE_S = 5.0


def find_imu_twin(directory: str, nmea_name: str) -> tuple[Path, float] | None:
    """The ``.pchr`` recorded alongside ``nmea_name``, and its start offset in seconds.

    Same stem is an exact twin (offset 0). Older recordings named the ``.pchr``
    from its own first line, so failing that, the nearest ``.pchr`` whose
    timestamp name is within a few seconds counts, offset by the difference.
    """
    nmea = resolve_log_file(directory, nmea_name)
    if nmea is None or nmea.suffix != ".nmea":
        return None
    exact = nmea.with_suffix(".pchr")
    if exact.is_file():
        return exact, 0.0
    nmea_start = _session_start(nmea.stem)
    if nmea_start is None:
        return None
    best: tuple[Path, float] | None = None
    for candidate in nmea.parent.glob("*.pchr"):
        start = _session_start(candidate.stem)
        if start is None:
            continue
        offset = (start - nmea_start).total_seconds()
        if abs(offset) <= _TWIN_TOLERANCE_S and (best is None or abs(offset) < abs(best[1])):
            best = (candidate, offset)
    return best


def _session_start(stem: str) -> datetime | None:
    try:
        return datetime.strptime(stem, _SESSION_STEM_FORMAT)
    except ValueError:
        return None


def external_present(external_mount: str, *, require_mount: bool = True) -> bool:
    """True when the external device can take logs.

    On the Pi a filesystem must really be mounted at ``external_mount``. Checking
    only that the folder exists is not enough: the empty mount-point folder stays
    behind after the USB stick is pulled, and logs written there would land on the
    SD card's root filesystem (ADR-0039). ``require_mount=False`` is for dev/test
    setups that use a plain folder as the "USB drive".
    """
    if require_mount:
        return os.path.ismount(external_mount)
    return Path(external_mount).is_dir()


def available_devices(
    internal_dir: str, external_mount: str, *, require_mount: bool = True
) -> list[Device]:
    """List logging targets. Internal is always offered; external only if present
    (see :func:`external_present`)."""
    present = external_present(external_mount, require_mount=require_mount)
    return [
        Device(id="internal", label="Internal SD card", available=True),
        Device(id="external", label="USB drive", available=present),
    ]


def read_logging_state(state_file: str) -> tuple[str, bool] | None:
    """Read the persisted (device, enabled) choice, or None if absent/unreadable.

    Returning None lets the caller fall back to the config defaults.
    """
    try:
        data = json.loads(Path(state_file).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    device = data.get("device")
    enabled = data.get("enabled")
    if device in ("internal", "external") and isinstance(enabled, bool):
        return device, enabled
    return None


def read_imu_log_mode(state_file: str) -> str | None:
    """Read the persisted IMU log mode (``unified``/``separate``), or None.

    Kept apart from :func:`read_logging_state` because state files written before
    this setting existed have no such key; None means use the config default.
    """
    try:
        data = json.loads(Path(state_file).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    mode = data.get("imuLogMode") if isinstance(data, dict) else None
    return mode if mode in ("unified", "separate") else None


def write_logging_state(state_file: str, *, device: str, enabled: bool, imu_log_mode: str) -> None:
    """Persist the operator's logging choices so they survive a restart.

    Written atomically: a power cut mid-write must not leave a torn file that
    boots the appliance on the wrong device or with recording off. Every field is
    required so no caller can drop another caller's choice by rewriting the file.
    """
    payload = {"device": device, "enabled": enabled, "imuLogMode": imu_log_mode}
    atomic_write_text(Path(state_file), json.dumps(payload))


def atomic_write_text(path: Path, text: str) -> None:
    """Write text durably: temp file in the same dir, fsync, then atomic rename.

    A truncate-then-write (``Path.write_text``) can leave a half-written, corrupt
    file if power is lost mid-write — a real risk on a field device. ``os.replace``
    is atomic on the same filesystem, so a reader always sees old-or-new, never torn.
    The temp file is removed if anything fails before the rename.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f"{path.name}.{os.getpid()}.part")
    try:
        with tmp.open("w", encoding="utf-8") as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise


def _describe(path: Path) -> LogFile:
    """Build a LogFile from a path's stat info."""
    stat = path.stat()
    modified = datetime.fromtimestamp(stat.st_mtime, tz=UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    return LogFile(name=path.name, size_bytes=stat.st_size, modified_utc=modified)
