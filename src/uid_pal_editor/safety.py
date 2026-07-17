from __future__ import annotations

import csv
import ctypes
import hashlib
import os
import shutil
import subprocess
import tempfile
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Callable


BACKUP_COMPONENTS = ("Level.sav", "LevelMeta.sav", "WorldOption.sav", "Players")
PALSERVER_PROCESS_NAMES = frozenset(
    {
        "palserver.exe",
        "palserver",
        "palserver-win64-shipping-cmd.exe",
        "palserver-win64-shipping-cmd",
    }
)

TH32CS_SNAPPROCESS = 0x00000002
ERROR_NO_MORE_FILES = 18
MAX_PATH = 260


class _WinTypes:
    """Minimal fixed-width Win32 ctypes used by the frozen distribution."""

    DWORD = ctypes.c_uint32
    LONG = ctypes.c_int32
    HANDLE = ctypes.c_void_p
    BOOL = ctypes.c_int


wintypes = _WinTypes()


class _PROCESSENTRY32W(ctypes.Structure):
    """Win32 PROCESSENTRY32W used by the dependency-free Toolhelp fallback."""

    _fields_ = (
        ("dwSize", wintypes.DWORD),
        ("cntUsage", wintypes.DWORD),
        ("th32ProcessID", wintypes.DWORD),
        ("th32DefaultHeapID", ctypes.c_size_t),
        ("th32ModuleID", wintypes.DWORD),
        ("cntThreads", wintypes.DWORD),
        ("th32ParentProcessID", wintypes.DWORD),
        ("pcPriClassBase", wintypes.LONG),
        ("dwFlags", wintypes.DWORD),
        ("szExeFile", ctypes.c_wchar * MAX_PATH),
    )


class SafetyError(RuntimeError):
    """Base exception for save-safety operations."""


class SaveLocationError(SafetyError):
    """Raised when a save folder or Level.sav cannot be resolved safely."""


class BackupError(SafetyError):
    """Raised when a backup cannot be created."""


class BackupVerificationError(BackupError):
    """Raised when a backup differs from the source snapshot."""


class AtomicWriteError(SafetyError):
    """Raised when a candidate save is not safe to install."""


class AtomicValidationError(AtomicWriteError):
    """Raised when the candidate validator rejects a temporary save."""


class ConcurrentSaveModificationError(AtomicWriteError):
    """Raised when Level.sav changes while a replacement is being prepared."""


class ProcessInspectionError(SafetyError):
    """Raised when Windows process state cannot be determined."""


@dataclass(frozen=True)
class SaveLocation:
    save_folder: Path
    level_sav: Path


@dataclass(frozen=True)
class FileFingerprint:
    size: int
    sha256: str


@dataclass(frozen=True)
class BackupManifest:
    files: tuple[tuple[str, FileFingerprint], ...]
    directories: tuple[str, ...]


@dataclass(frozen=True)
class ServerProcessStatus:
    """Result of a PalServer process inspection.

    ``should_warn`` intentionally becomes true when inspection itself fails. A
    caller must never infer that the server is stopped from an unavailable
    process API.
    """

    inspection_succeeded: bool
    detected_names: tuple[str, ...] = ()
    error: str | None = None

    @property
    def running(self) -> bool:
        return bool(self.detected_names)

    @property
    def should_warn(self) -> bool:
        return self.running or not self.inspection_succeeded


PathLike = str | os.PathLike[str]
SaveWriter = Callable[[Path], object]
SaveValidator = Callable[[Path], object]
BeforeReplace = Callable[[], object]


def resolve_save_location(path: PathLike) -> SaveLocation:
    """Resolve either a save directory or its Level.sav.

    The returned paths are absolute and symlink-resolved. Level.sav must
    already exist; save operations never guess or create a world directory.
    """

    candidate = Path(path).expanduser()
    if candidate.is_dir():
        save_folder = candidate.resolve(strict=True)
        level_sav = save_folder / "Level.sav"
    elif candidate.is_file():
        if candidate.name.casefold() != "level.sav":
            raise SaveLocationError(f"Level.savを指定してください。指定値: {candidate}")
        level_sav = candidate.resolve(strict=True)
        save_folder = level_sav.parent
    else:
        raise SaveLocationError(f"セーブフォルダーまたはLevel.savが存在しません: {candidate}")

    if not level_sav.is_file():
        raise SaveLocationError(f"Level.savが存在しません: {level_sav}")
    return SaveLocation(save_folder=save_folder, level_sav=level_sav)


def resolve_save_folder(path: PathLike) -> Path:
    return resolve_save_location(path).save_folder


def resolve_level_sav(path: PathLike) -> Path:
    return resolve_save_location(path).level_sav


def resolve_level_path(path: PathLike) -> Path:
    """Engine-facing alias for resolving a save folder or Level.sav path."""

    return resolve_level_sav(path)


def _fingerprint(path: Path) -> FileFingerprint:
    digest = hashlib.sha256()
    size = 0
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            size += len(block)
            digest.update(block)
    return FileFingerprint(size=size, sha256=digest.hexdigest().upper())


def _component_paths(root: Path) -> tuple[list[Path], list[Path]]:
    level_sav = root / "Level.sav"
    if not level_sav.is_file():
        raise BackupVerificationError(f"Level.savが見つかりません: {level_sav}")

    files = [level_sav]
    for name in ("LevelMeta.sav", "WorldOption.sav"):
        candidate = root / name
        if candidate.exists() and not candidate.is_file():
            raise BackupVerificationError(f"ファイルではありません: {candidate}")
        if candidate.is_file():
            files.append(candidate)

    players = root / "Players"
    if players.exists() and not players.is_dir():
        raise BackupVerificationError(f"フォルダーではありません: {players}")
    directories: list[Path] = []
    if players.is_dir():
        directories.append(players)
        directories.extend(path for path in players.rglob("*") if path.is_dir())
        files.extend(path for path in players.rglob("*") if path.is_file())

    files.sort(key=lambda item: item.relative_to(root).as_posix().casefold())
    directories.sort(key=lambda item: item.relative_to(root).as_posix().casefold())
    return files, directories


def _backup_manifest(root: Path) -> BackupManifest:
    files, directories = _component_paths(root)
    entries = tuple(
        (path.relative_to(root).as_posix(), _fingerprint(path)) for path in files
    )
    directory_entries = tuple(path.relative_to(root).as_posix() for path in directories)
    return BackupManifest(files=entries, directories=directory_entries)


def verify_backup(save: PathLike, backup_folder: PathLike) -> bool:
    """Verify all supported save components by relative path, size and SHA-256."""

    source = resolve_save_location(save).save_folder
    backup = Path(backup_folder).expanduser().resolve(strict=True)
    if not backup.is_dir():
        raise BackupVerificationError(f"バックアップフォルダーが存在しません: {backup}")
    if _backup_manifest(source) != _backup_manifest(backup):
        raise BackupVerificationError(
            f"バックアップ検証に失敗しました: 元データ={source}, バックアップ={backup}"
        )
    return True


def _reserve_backup_folder(root: Path, timestamp: str) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    for number in range(10_000):
        suffix = "" if number == 0 else f"_{number:02d}"
        candidate = root / f"{timestamp}{suffix}"
        try:
            candidate.mkdir()
        except FileExistsError:
            continue
        return candidate
    raise BackupError(f"一意のバックアップフォルダーを作成できません: {root}")


def create_backup(
    save: PathLike,
    *,
    backup_root: PathLike | None = None,
    now: datetime | None = None,
) -> Path:
    """Create and verify a complete editor backup.

    Only Palworld save components are copied, so a default ``tool_backups``
    directory inside the world folder can never recursively copy itself.
    Source manifests are taken both before and after the copy to detect a live
    server changing files during backup.
    """

    location = resolve_save_location(save)
    source = location.save_folder
    destination_root = (
        Path(backup_root).expanduser()
        if backup_root is not None
        else source / "tool_backups"
    ).resolve(strict=False)

    players = source / "Players"
    if players.is_dir():
        try:
            destination_root.relative_to(players.resolve(strict=True))
        except ValueError:
            pass
        else:
            raise BackupError("バックアップ先をPlayersフォルダー内には指定できません")

    timestamp = (now or datetime.now()).strftime("%Y-%m-%d_%H-%M-%S")
    destination = _reserve_backup_folder(destination_root, timestamp)
    try:
        before = _backup_manifest(source)
        for name in ("Level.sav", "LevelMeta.sav", "WorldOption.sav"):
            source_file = source / name
            if source_file.is_file():
                shutil.copy2(source_file, destination / name)
        if players.is_dir():
            shutil.copytree(players, destination / "Players")

        after = _backup_manifest(source)
        copied = _backup_manifest(destination)
        if before != after:
            raise BackupVerificationError(
                "バックアップ作成中にセーブファイルが変更されました。"
                "サーバーを停止してから再試行してください"
            )
        if copied != before:
            raise BackupVerificationError(
                f"バックアップ検証に失敗しました: 元データ={source}, "
                f"バックアップ={destination}"
            )
    except BaseException:
        shutil.rmtree(destination, ignore_errors=True)
        raise
    return destination


def _load_toolhelp_kernel32():
    """Return kernel32 with isolated Win32 last-error state."""

    if os.name != "nt":
        raise OSError("Win32 Toolhelpによるプロセス確認にはWindowsが必要です")
    win_dll = getattr(ctypes, "WinDLL", None)
    if win_dll is None:
        raise OSError("ctypes.WinDLLを利用できません")
    return win_dll("kernel32", use_last_error=True)


def _win32_last_error() -> int:
    getter = getattr(ctypes, "get_last_error", None)
    if getter is None:
        return 0
    try:
        return int(getter())
    except Exception:
        return 0


def _set_win32_last_error(code: int = 0) -> None:
    """Clear stale thread-local Win32 errors before a fallible API call."""

    setter = getattr(ctypes, "set_last_error", None)
    if setter is not None:
        try:
            setter(code)
        except Exception:
            pass


def _toolhelp_error(action: str, code: int | None = None) -> str:
    error_code = _win32_last_error() if code is None else int(code)
    detail = ""
    formatter = getattr(ctypes, "FormatError", None)
    if formatter is not None and error_code:
        try:
            detail = str(formatter(error_code)).strip()
        except Exception:
            detail = ""
    suffix = f" (WinError {error_code}{': ' + detail if detail else ''})"
    return action + suffix


def _detect_palserver_processes_toolhelp() -> ServerProcessStatus:
    """Enumerate process image names using the stdlib Win32 Toolhelp API."""

    try:
        kernel32 = _load_toolhelp_kernel32()
        create_snapshot = kernel32.CreateToolhelp32Snapshot
        process_first = kernel32.Process32FirstW
        process_next = kernel32.Process32NextW
        close_handle = kernel32.CloseHandle

        create_snapshot.argtypes = (wintypes.DWORD, wintypes.DWORD)
        create_snapshot.restype = wintypes.HANDLE
        process_first.argtypes = (
            wintypes.HANDLE,
            ctypes.POINTER(_PROCESSENTRY32W),
        )
        process_first.restype = wintypes.BOOL
        process_next.argtypes = process_first.argtypes
        process_next.restype = wintypes.BOOL
        close_handle.argtypes = (wintypes.HANDLE,)
        close_handle.restype = wintypes.BOOL
    except Exception as exc:
        return ServerProcessStatus(
            False,
            error=f"Win32 Toolhelpによるプロセス確認を利用できません: {exc}",
        )

    snapshot = None
    try:
        _set_win32_last_error()
        snapshot = create_snapshot(TH32CS_SNAPPROCESS, 0)
        snapshot_value = (
            snapshot
            if isinstance(snapshot, int)
            else getattr(snapshot, "value", None)
        )
        invalid_handle = ctypes.c_void_p(-1).value
        if snapshot_value in (None, 0, invalid_handle):
            return ServerProcessStatus(
                False,
                error=_toolhelp_error("CreateToolhelp32Snapshotに失敗しました"),
            )

        entry = _PROCESSENTRY32W()
        entry.dwSize = ctypes.sizeof(_PROCESSENTRY32W)
        _set_win32_last_error()
        if not process_first(snapshot, ctypes.byref(entry)):
            error_code = _win32_last_error()
            if error_code in (0, ERROR_NO_MORE_FILES):
                return ServerProcessStatus(True)
            return ServerProcessStatus(
                False,
                error=_toolhelp_error("Process32FirstWに失敗しました", error_code),
            )

        detected: set[str] = set()
        while True:
            process_name = str(entry.szExeFile).strip()
            if Path(process_name).name.casefold() in PALSERVER_PROCESS_NAMES:
                detected.add(process_name)

            _set_win32_last_error()
            if process_next(snapshot, ctypes.byref(entry)):
                continue
            error_code = _win32_last_error()
            if error_code not in (0, ERROR_NO_MORE_FILES):
                return ServerProcessStatus(
                    False,
                    error=_toolhelp_error("Process32NextWに失敗しました", error_code),
                )
            return ServerProcessStatus(
                True,
                tuple(sorted(detected, key=str.casefold)),
            )
    except Exception as exc:
        return ServerProcessStatus(
            False,
            error=f"Win32 Toolhelpによるプロセス確認に失敗しました: {exc}",
        )
    finally:
        if snapshot is not None:
            snapshot_value = (
                snapshot
                if isinstance(snapshot, int)
                else getattr(snapshot, "value", None)
            )
            if snapshot_value not in (None, 0, ctypes.c_void_p(-1).value):
                try:
                    close_handle(snapshot)
                except Exception:
                    pass


def _process_inspection_failure(
    tasklist_error: str, fallback: ServerProcessStatus
) -> ServerProcessStatus:
    if fallback.inspection_succeeded:
        return fallback
    fallback_error = fallback.error or "Win32 Toolhelpの不明なエラー"
    return ServerProcessStatus(
        False,
        error=f"{tasklist_error}; 代替確認も失敗: {fallback_error}",
    )


def detect_palserver_processes(*, timeout: float = 5.0) -> ServerProcessStatus:
    """Inspect Windows processes with tasklist and a stdlib Win32 fallback."""

    creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    try:
        result = subprocess.run(
            ["tasklist.exe", "/FO", "CSV", "/NH"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            check=False,
            creationflags=creationflags,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        return _process_inspection_failure(
            f"tasklistによるプロセス確認に失敗しました: {exc}",
            _detect_palserver_processes_toolhelp(),
        )

    if result.returncode != 0:
        detail = (result.stderr or result.stdout or "tasklistの不明なエラー").strip()
        return _process_inspection_failure(
            f"tasklistによるプロセス確認に失敗しました: {detail}",
            _detect_palserver_processes_toolhelp(),
        )

    detected: set[str] = set()
    try:
        rows = csv.reader(result.stdout.splitlines())
        for row in rows:
            if not row:
                continue
            process_name = Path(row[0].strip()).name.casefold()
            if process_name in PALSERVER_PROCESS_NAMES:
                detected.add(row[0].strip())
    except (csv.Error, TypeError) as exc:
        return _process_inspection_failure(
            f"tasklistの出力を解析できませんでした: {exc}",
            _detect_palserver_processes_toolhelp(),
        )

    return ServerProcessStatus(True, tuple(sorted(detected, key=str.casefold)))


def is_palserver_running(*, timeout: float = 5.0) -> bool:
    """Return true for a running server *or* an inconclusive inspection."""

    return detect_palserver_processes(timeout=timeout).should_warn


def running_palserver_processes(*, timeout: float = 5.0) -> tuple[str, ...]:
    """Return matching process names, raising if inspection is inconclusive.

    Raising instead of returning an empty tuple on inspection failure prevents
    the engine from incorrectly treating an unknown process state as stopped.
    """

    status = detect_palserver_processes(timeout=timeout)
    if not status.inspection_succeeded:
        raise ProcessInspectionError(status.error or "プロセス状態を確認できませんでした")
    return status.detected_names


def _fsync_file(path: Path) -> None:
    # Windows' _commit (used by os.fsync) requires a writable descriptor.
    # The candidate is still isolated from Level.sav at this point.
    with path.open("r+b") as handle:
        handle.flush()
        os.fsync(handle.fileno())


def _fsync_directory_best_effort(path: Path) -> None:
    """Flush a replaced directory entry where the platform supports it."""

    flags = getattr(os, "O_RDONLY", 0)
    directory_flag = getattr(os, "O_DIRECTORY", 0)
    try:
        descriptor = os.open(path, flags | directory_flag)
    except (OSError, TypeError):
        return
    try:
        os.fsync(descriptor)
    except OSError:
        pass
    finally:
        os.close(descriptor)


def atomic_write_level_sav(
    save: PathLike,
    writer: SaveWriter,
    validator: SaveValidator,
    *,
    before_replace: BeforeReplace | None = None,
) -> Path:
    """Write, validate and atomically replace Level.sav.

    ``writer`` receives a unique, already-created path in the same directory as
    Level.sav. ``validator`` receives that path after the writer returns. A
    false validator result rejects the candidate; ``None`` is treated as
    success so validators that raise on failure remain convenient.
    """

    target = resolve_level_sav(save)
    original = _fingerprint(target)
    descriptor, temporary_name = tempfile.mkstemp(
        dir=target.parent,
        prefix=f".{target.name}.",
        suffix=".tmp",
    )
    os.close(descriptor)
    temporary = Path(temporary_name)
    try:
        writer(temporary)
        if temporary.is_symlink() or not temporary.is_file():
            raise AtomicWriteError(f"一時保存処理が通常ファイルを作成しませんでした: {temporary}")
        if temporary.stat().st_size <= 0:
            raise AtomicWriteError(f"一時保存処理が空のセーブを作成しました: {temporary}")

        validation_result = validator(temporary)
        if validation_result is False:
            raise AtomicValidationError(f"保存候補が検証で拒否されました: {temporary}")
        if temporary.is_symlink() or not temporary.is_file():
            raise AtomicWriteError(f"検証処理が保存候補を削除しました: {temporary}")
        if temporary.stat().st_size <= 0:
            raise AtomicWriteError(f"検証後の保存候補が空です: {temporary}")

        _fsync_file(temporary)
        if before_replace is not None:
            before_replace()
        if _fingerprint(target) != original:
            raise ConcurrentSaveModificationError(
                "置き換え準備中にLevel.savが変更されました"
            )

        os.replace(temporary, target)
        _fsync_directory_best_effort(target.parent)
        return target
    finally:
        try:
            temporary.unlink(missing_ok=True)
        except OSError:
            # A cleanup failure must not trigger a second, unsafe write attempt.
            pass


def atomic_write_validated(
    destination: PathLike,
    writer: SaveWriter,
    validator: SaveValidator,
    *,
    before_replace: BeforeReplace | None = None,
) -> Path:
    """Engine-facing name for validated, same-directory atomic replacement."""

    return atomic_write_level_sav(
        destination,
        writer,
        validator,
        before_replace=before_replace,
    )


__all__ = [
    "AtomicValidationError",
    "AtomicWriteError",
    "BackupError",
    "BackupVerificationError",
    "ConcurrentSaveModificationError",
    "ProcessInspectionError",
    "SaveLocation",
    "SaveLocationError",
    "ServerProcessStatus",
    "atomic_write_level_sav",
    "atomic_write_validated",
    "create_backup",
    "detect_palserver_processes",
    "is_palserver_running",
    "resolve_level_path",
    "resolve_level_sav",
    "resolve_save_folder",
    "resolve_save_location",
    "running_palserver_processes",
    "verify_backup",
]
