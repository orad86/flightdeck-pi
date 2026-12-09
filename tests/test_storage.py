"""Tests for log-file management, device discovery, and state persistence."""

from __future__ import annotations

from pathlib import Path

import pytest

from flightdeck_pi import storage


def test_list_is_empty_when_directory_missing(tmp_path: Path) -> None:
    """A directory that doesn't exist yet lists no files (not an error)."""
    assert storage.list_log_files(str(tmp_path / "nope")) == []


def test_list_returns_sorted_files_with_sizes(tmp_path: Path) -> None:
    """Only .nmea files are listed, sorted by name, with byte sizes."""
    (tmp_path / "2026-06-07.nmea").write_bytes(b"hello")
    (tmp_path / "2026-06-06.nmea").write_bytes(b"hi")
    (tmp_path / "notes.txt").write_text("ignored")  # non-.nmea is skipped
    files = storage.list_log_files(str(tmp_path))
    assert [f.name for f in files] == ["2026-06-06.nmea", "2026-06-07.nmea"]
    assert files[1].size_bytes == 5


def test_resolve_rejects_path_traversal_and_bad_names(tmp_path: Path) -> None:
    """Only plain *.nmea names resolve; traversal and other extensions are rejected."""
    assert storage.resolve_log_file(str(tmp_path), "../escape.nmea") is None
    assert storage.resolve_log_file(str(tmp_path), "sub/file.nmea") is None
    assert storage.resolve_log_file(str(tmp_path), "file.txt") is None
    assert storage.resolve_log_file(str(tmp_path), "2026-06-07.nmea") is not None


def test_delete_removes_only_valid_existing_files(tmp_path: Path) -> None:
    """Delete works for a real file; invalid names and missing files return False."""
    (tmp_path / "2026-06-07.nmea").write_bytes(b"x")
    assert storage.delete_log_file(str(tmp_path), "2026-06-07.nmea") is True
    assert not (tmp_path / "2026-06-07.nmea").exists()
    assert storage.delete_log_file(str(tmp_path), "2026-06-07.nmea") is False
    assert storage.delete_log_file(str(tmp_path), "../etc.nmea") is False


def test_available_devices_reflects_external_presence(tmp_path: Path) -> None:
    """Internal is always offered; external only when something is mounted there."""
    internal = tmp_path / "logs"
    external = tmp_path / "usb"
    devices = {d.id: d for d in storage.available_devices(str(internal), str(external))}
    assert devices["internal"].available is True
    assert devices["external"].available is False

    # An empty mount-point folder (left behind after the stick is pulled) is NOT a
    # drive: logs written there would land on the SD root filesystem (ADR-0039).
    external.mkdir()
    devices = {d.id: d for d in storage.available_devices(str(internal), str(external))}
    assert devices["external"].available is False


def test_available_devices_plain_folder_when_mount_not_required(tmp_path: Path) -> None:
    """Dev/test setups (external_require_mount: false) accept a plain folder."""
    external = tmp_path / "usb"
    external.mkdir()
    devices = {
        d.id: d
        for d in storage.available_devices(str(tmp_path), str(external), require_mount=False)
    }
    assert devices["external"].available is True


def test_real_mount_point_is_present() -> None:
    """The filesystem root is always a mount point, so it counts as present."""
    assert storage.external_present("/") is True


def test_delete_refuses_active_file_and_its_pchr_twin(tmp_path: Path) -> None:
    """The file being recorded (and its .pchr twin) can't be deleted."""
    for name in ("a.nmea", "a.pchr", "b.nmea"):
        (tmp_path / name).write_bytes(b"x")
    for name in ("a.nmea", "a.pchr"):
        with pytest.raises(storage.ActiveFileError):
            storage.delete_log_file(str(tmp_path), name, active_name="a.nmea")
    assert storage.delete_log_file(str(tmp_path), "b.nmea", active_name="a.nmea")
    assert (tmp_path / "a.nmea").exists()


def test_atomic_write_leaves_no_temp_file_on_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """If the write fails before the rename, the old file is intact and no .part remains."""
    target = tmp_path / "state.json"
    target.write_text("old")

    def failing_replace(src: object, dst: object) -> None:
        raise OSError("power cut")

    monkeypatch.setattr("os.replace", failing_replace)
    with pytest.raises(OSError):
        storage.atomic_write_text(target, "new")
    assert target.read_text() == "old"
    assert list(tmp_path.iterdir()) == [target]


def test_logging_state_roundtrips(tmp_path: Path) -> None:
    """Persisted device/enabled is read back; missing/invalid yields None."""
    state_file = str(tmp_path / "state.json")
    assert storage.read_logging_state(state_file) is None  # nothing persisted yet
    assert storage.read_imu_log_mode(state_file) is None
    storage.write_logging_state(
        state_file, device="external", enabled=False, imu_log_mode="separate"
    )
    assert storage.read_logging_state(state_file) == ("external", False)
    assert storage.read_imu_log_mode(state_file) == "separate"


def test_imu_log_mode_missing_from_an_old_state_file(tmp_path: Path) -> None:
    """A state file written before the IMU log mode existed falls back to config."""
    state_file = tmp_path / "state.json"
    state_file.write_text('{"device": "internal", "enabled": true}')
    assert storage.read_imu_log_mode(str(state_file)) is None


def test_find_imu_twin(tmp_path: Path) -> None:
    """Same stem is an exact twin; an older .pchr a second apart still pairs."""
    (tmp_path / "2026-01-01T10-00-00Z.nmea").write_bytes(b"")
    (tmp_path / "2026-01-01T10-00-00Z.pchr").write_bytes(b"")
    (tmp_path / "2026-01-01T11-00-01Z.nmea").write_bytes(b"")
    (tmp_path / "2026-01-01T11-00-00Z.pchr").write_bytes(b"")
    (tmp_path / "2026-01-01T12-00-00Z.nmea").write_bytes(b"")
    exact = storage.find_imu_twin(str(tmp_path), "2026-01-01T10-00-00Z.nmea")
    assert exact == (tmp_path / "2026-01-01T10-00-00Z.pchr", 0.0)
    near = storage.find_imu_twin(str(tmp_path), "2026-01-01T11-00-01Z.nmea")
    assert near is not None and near[0].name == "2026-01-01T11-00-00Z.pchr" and near[1] == -1.0
    assert storage.find_imu_twin(str(tmp_path), "2026-01-01T12-00-00Z.nmea") is None
    assert storage.find_imu_twin(str(tmp_path), "../x.nmea") is None
