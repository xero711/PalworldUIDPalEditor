from __future__ import annotations

from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

import pytest

from uid_pal_editor import safety


def _make_save_folder(tmp_path: Path) -> Path:
    save = tmp_path / "world"
    players = save / "Players"
    players.mkdir(parents=True)
    (save / "Level.sav").write_bytes(b"level-original")
    (save / "LevelMeta.sav").write_bytes(b"meta")
    (save / "WorldOption.sav").write_bytes(b"options")
    (players / "01234567000000000000000000000000.sav").write_bytes(b"player")
    nested = players / "nested"
    nested.mkdir()
    (nested / "extra.sav").write_bytes(b"extra")
    (players / "empty-directory").mkdir()
    return save


def _temporary_candidates(save: Path) -> list[Path]:
    return list(save.glob(".Level.sav.*.tmp"))


def test_resolve_save_location_accepts_folder_and_level_path(tmp_path: Path):
    save = _make_save_folder(tmp_path)

    from_folder = safety.resolve_save_location(save)
    from_file = safety.resolve_save_location(save / "Level.sav")

    assert from_folder == from_file
    assert from_folder.save_folder == save.resolve()
    assert from_folder.level_sav == (save / "Level.sav").resolve()
    assert safety.resolve_level_path(save) == (save / "Level.sav").resolve()


def test_resolve_save_location_rejects_missing_level(tmp_path: Path):
    empty_folder = tmp_path / "empty"
    empty_folder.mkdir()

    with pytest.raises(safety.SaveLocationError):
        safety.resolve_save_location(empty_folder)


def test_create_backup_copies_and_verifies_all_components(tmp_path: Path):
    save = _make_save_folder(tmp_path)
    fixed_time = datetime(2026, 7, 14, 3, 8, 24)

    backup = safety.create_backup(save, now=fixed_time)

    assert backup == save / "tool_backups" / "2026-07-14_03-08-24"
    assert (backup / "Level.sav").read_bytes() == b"level-original"
    assert (backup / "LevelMeta.sav").read_bytes() == b"meta"
    assert (backup / "WorldOption.sav").read_bytes() == b"options"
    assert (
        backup / "Players" / "01234567000000000000000000000000.sav"
    ).read_bytes() == b"player"
    assert (backup / "Players" / "nested" / "extra.sav").read_bytes() == b"extra"
    assert (backup / "Players" / "empty-directory").is_dir()
    assert safety.verify_backup(save, backup)


def test_create_backup_uses_collision_safe_suffix(tmp_path: Path):
    save = _make_save_folder(tmp_path)
    fixed_time = datetime(2026, 7, 14, 3, 8, 24)
    occupied = save / "tool_backups" / "2026-07-14_03-08-24"
    occupied.mkdir(parents=True)

    backup = safety.create_backup(save, now=fixed_time)

    assert backup.name == "2026-07-14_03-08-24_01"
    assert occupied.is_dir()
    assert safety.verify_backup(save, backup)


def test_verify_backup_detects_tampering(tmp_path: Path):
    save = _make_save_folder(tmp_path)
    backup = safety.create_backup(save)
    (backup / "Players" / "nested" / "extra.sav").write_bytes(b"tampered")

    with pytest.raises(safety.BackupVerificationError):
        safety.verify_backup(save, backup)


def test_detect_palserver_processes_matches_both_server_names(monkeypatch):
    output = (
        '"PalServer.exe","100","Console","1","10,000 K"\n'
        '"PalServer-Win64-Shipping-Cmd.exe","101","Console","1","20,000 K"\n'
        '"unrelated.exe","102","Console","1","1,000 K"\n'
    )
    monkeypatch.setattr(
        safety.subprocess,
        "run",
        lambda *args, **kwargs: SimpleNamespace(
            returncode=0, stdout=output, stderr=""
        ),
    )
    monkeypatch.setattr(
        safety,
        "_detect_palserver_processes_toolhelp",
        lambda: pytest.fail("Toolhelp fallback must not run after tasklist success"),
    )

    status = safety.detect_palserver_processes()

    assert status.inspection_succeeded
    assert status.running
    assert status.should_warn
    assert set(status.detected_names) == {
        "PalServer.exe",
        "PalServer-Win64-Shipping-Cmd.exe",
    }
    assert set(safety.running_palserver_processes()) == set(status.detected_names)


def test_process_detection_failure_is_fail_safe(monkeypatch):
    def fail(*args, **kwargs):
        raise FileNotFoundError("tasklist unavailable")

    monkeypatch.setattr(safety.subprocess, "run", fail)
    monkeypatch.setattr(
        safety,
        "_detect_palserver_processes_toolhelp",
        lambda: safety.ServerProcessStatus(False, error="Toolhelp unavailable"),
    )

    status = safety.detect_palserver_processes()

    assert not status.inspection_succeeded
    assert not status.running
    assert status.should_warn
    assert safety.is_palserver_running()
    with pytest.raises(safety.ProcessInspectionError):
        safety.running_palserver_processes()


def test_tasklist_nonzero_uses_toolhelp_running_result(monkeypatch):
    monkeypatch.setattr(
        safety.subprocess,
        "run",
        lambda *args, **kwargs: SimpleNamespace(
            returncode=1,
            stdout="",
            stderr="Access denied",
        ),
    )
    expected = safety.ServerProcessStatus(
        True,
        ("PalServer.exe", "PalServer-Win64-Shipping-Cmd.exe"),
    )
    monkeypatch.setattr(
        safety,
        "_detect_palserver_processes_toolhelp",
        lambda: expected,
    )

    assert safety.detect_palserver_processes() == expected


def test_tasklist_timeout_uses_toolhelp_stopped_result(monkeypatch):
    def timeout(*args, **kwargs):
        raise safety.subprocess.TimeoutExpired("tasklist.exe", 5)

    monkeypatch.setattr(safety.subprocess, "run", timeout)
    stopped = safety.ServerProcessStatus(True)
    monkeypatch.setattr(
        safety,
        "_detect_palserver_processes_toolhelp",
        lambda: stopped,
    )

    status = safety.detect_palserver_processes()

    assert status == stopped
    assert not status.running
    assert not status.should_warn


def test_tasklist_and_toolhelp_failure_remains_fail_closed(monkeypatch):
    monkeypatch.setattr(
        safety.subprocess,
        "run",
        lambda *args, **kwargs: SimpleNamespace(
            returncode=1,
            stdout="",
            stderr="tasklist denied",
        ),
    )
    monkeypatch.setattr(
        safety,
        "_detect_palserver_processes_toolhelp",
        lambda: safety.ServerProcessStatus(False, error="snapshot denied"),
    )

    status = safety.detect_palserver_processes()

    assert not status.inspection_succeeded
    assert not status.running
    assert status.should_warn
    assert "tasklist denied" in str(status.error)
    assert "snapshot denied" in str(status.error)


def test_toolhelp_fallback_enumerates_exact_server_image_names(monkeypatch):
    names = iter(
        (
            "unrelated.exe",
            "PalServer.exe",
            "PALSERVER-WIN64-SHIPPING-CMD.EXE",
        )
    )
    closed: list[int] = []

    class FakeFunction:
        def __init__(self, function):
            self.function = function
            self.argtypes = None
            self.restype = None

        def __call__(self, *args):
            return self.function(*args)

    first_name = next(names)

    def first(_snapshot, entry_pointer):
        entry_pointer._obj.szExeFile = first_name
        return 1

    def following(_snapshot, entry_pointer):
        try:
            entry_pointer._obj.szExeFile = next(names)
            return 1
        except StopIteration:
            return 0

    fake_kernel32 = SimpleNamespace(
        CreateToolhelp32Snapshot=FakeFunction(lambda _flags, _pid: 123),
        Process32FirstW=FakeFunction(first),
        Process32NextW=FakeFunction(following),
        CloseHandle=FakeFunction(lambda handle: closed.append(handle) or 1),
    )
    monkeypatch.setattr(safety, "_load_toolhelp_kernel32", lambda: fake_kernel32)
    monkeypatch.setattr(
        safety,
        "_win32_last_error",
        lambda: safety.ERROR_NO_MORE_FILES,
    )

    status = safety._detect_palserver_processes_toolhelp()

    assert status.inspection_succeeded
    assert status.running
    assert set(status.detected_names) == {
        "PalServer.exe",
        "PALSERVER-WIN64-SHIPPING-CMD.EXE",
    }
    assert closed == [123]


def test_toolhelp_fallback_succeeds_when_no_server_process_matches(monkeypatch):
    names = iter(("unrelated.exe", "python.exe"))

    class FakeFunction:
        def __init__(self, function):
            self.function = function
            self.argtypes = None
            self.restype = None

        def __call__(self, *args):
            return self.function(*args)

    first_name = next(names)

    def first(_snapshot, entry_pointer):
        entry_pointer._obj.szExeFile = first_name
        return 1

    def following(_snapshot, entry_pointer):
        try:
            entry_pointer._obj.szExeFile = next(names)
            return 1
        except StopIteration:
            return 0

    fake_kernel32 = SimpleNamespace(
        CreateToolhelp32Snapshot=FakeFunction(lambda _flags, _pid: 123),
        Process32FirstW=FakeFunction(first),
        Process32NextW=FakeFunction(following),
        CloseHandle=FakeFunction(lambda _handle: 1),
    )
    monkeypatch.setattr(safety, "_load_toolhelp_kernel32", lambda: fake_kernel32)
    monkeypatch.setattr(
        safety,
        "_win32_last_error",
        lambda: safety.ERROR_NO_MORE_FILES,
    )

    status = safety._detect_palserver_processes_toolhelp()

    assert status.inspection_succeeded
    assert not status.running
    assert not status.should_warn
    assert status.detected_names == ()


def test_atomic_write_replaces_only_after_validation(tmp_path: Path):
    save = _make_save_folder(tmp_path)
    validation_observations: list[bytes] = []

    def writer(path: Path):
        path.write_bytes(b"new-level")

    def validator(path: Path):
        validation_observations.append(path.read_bytes())
        return True

    result = safety.atomic_write_validated(save, writer, validator)

    assert result == (save / "Level.sav").resolve()
    assert (save / "Level.sav").read_bytes() == b"new-level"
    assert validation_observations == [b"new-level"]
    assert _temporary_candidates(save) == []


def test_atomic_write_runs_last_moment_guard_before_replace(tmp_path: Path):
    save = _make_save_folder(tmp_path)
    original = (save / "Level.sav").read_bytes()
    events: list[str] = []

    def writer(path: Path):
        events.append("write")
        path.write_bytes(b"new-level")

    def validator(path: Path):
        events.append("validate")
        return path.read_bytes() == b"new-level"

    def before_replace():
        events.append("guard")
        raise RuntimeError("server started during validation")

    with pytest.raises(RuntimeError, match="server started"):
        safety.atomic_write_validated(
            save,
            writer,
            validator,
            before_replace=before_replace,
        )

    assert events == ["write", "validate", "guard"]
    assert (save / "Level.sav").read_bytes() == original
    assert _temporary_candidates(save) == []


def test_atomic_write_writer_failure_keeps_original_and_cleans_temp(tmp_path: Path):
    save = _make_save_folder(tmp_path)
    original = (save / "Level.sav").read_bytes()

    def failing_writer(path: Path):
        path.write_bytes(b"partial-save")
        raise RuntimeError("simulated save failure")

    with pytest.raises(RuntimeError, match="simulated save failure"):
        safety.atomic_write_level_sav(save, failing_writer, lambda path: True)

    assert (save / "Level.sav").read_bytes() == original
    assert _temporary_candidates(save) == []


def test_atomic_write_validator_failure_keeps_original_and_cleans_temp(tmp_path: Path):
    save = _make_save_folder(tmp_path)
    original = (save / "Level.sav").read_bytes()

    with pytest.raises(safety.AtomicValidationError):
        safety.atomic_write_level_sav(
            save,
            lambda path: path.write_bytes(b"invalid-level"),
            lambda path: False,
        )

    assert (save / "Level.sav").read_bytes() == original
    assert _temporary_candidates(save) == []


def test_atomic_write_replace_failure_keeps_original_and_cleans_temp(
    tmp_path: Path, monkeypatch
):
    save = _make_save_folder(tmp_path)
    original = (save / "Level.sav").read_bytes()

    def replace_failure(source, destination):
        raise OSError("simulated replace failure")

    monkeypatch.setattr(safety.os, "replace", replace_failure)

    with pytest.raises(OSError, match="simulated replace failure"):
        safety.atomic_write_level_sav(
            save,
            lambda path: path.write_bytes(b"new-level"),
            lambda path: True,
        )

    assert (save / "Level.sav").read_bytes() == original
    assert _temporary_candidates(save) == []
