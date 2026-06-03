from __future__ import annotations

import atexit
import errno
import os
import shutil
import subprocess
import sys
from pathlib import Path

PYINSTALLER_TEMP_PREFIX = "_MEI"
MARKER_FILENAME = ".war3_tool_onefile"
LEGACY_WAR3_MARKERS = (
    Path("war3_tool") / "resources",
)


def register_pyinstaller_temp_cleanup() -> list[Path]:
    """Clean stale PyInstaller onefile extraction dirs for this app."""
    current_dir = current_pyinstaller_extraction_dir()
    if current_dir is None:
        return []

    write_extraction_marker(current_dir)
    removed = cleanup_stale_extraction_dirs(current_dir.parent, current_dir=current_dir)
    atexit.register(schedule_extraction_dir_cleanup, current_dir)
    return removed


def current_pyinstaller_extraction_dir() -> Path | None:
    if not getattr(sys, "frozen", False):
        return None

    raw_path = getattr(sys, "_MEIPASS", None)
    if not raw_path:
        return None

    path = Path(raw_path)
    if not path.name.startswith(PYINSTALLER_TEMP_PREFIX):
        return None
    return path


def write_extraction_marker(path: Path) -> None:
    try:
        marker = path / MARKER_FILENAME
        marker.write_text(
            f"pid={os.getpid()}\nexe={sys.executable}\n",
            encoding="utf-8",
        )
    except OSError:
        return


def cleanup_stale_extraction_dirs(parent: Path, current_dir: Path | None = None) -> list[Path]:
    removed: list[Path] = []
    try:
        current_resolved = current_dir.resolve() if current_dir is not None else None
        parent_resolved = parent.resolve()
    except OSError:
        return removed

    try:
        candidates = list(parent.iterdir())
    except OSError:
        return removed

    for candidate in candidates:
        if not is_stale_war3_extraction_dir(candidate, parent_resolved, current_resolved):
            continue

        try:
            shutil.rmtree(candidate)
        except OSError:
            continue
        removed.append(candidate)

    return removed


def is_stale_war3_extraction_dir(
    path: Path,
    parent_resolved: Path,
    current_resolved: Path | None = None,
) -> bool:
    if not path.name.startswith(PYINSTALLER_TEMP_PREFIX):
        return False
    if not path.is_dir() or path.is_symlink():
        return False

    try:
        resolved = path.resolve()
    except OSError:
        return False

    if resolved.parent != parent_resolved:
        return False
    if current_resolved is not None and resolved == current_resolved:
        return False

    marker = path / MARKER_FILENAME
    if marker.exists():
        return not _marker_process_is_running(marker)

    return any((path / legacy_marker).exists() for legacy_marker in LEGACY_WAR3_MARKERS)


def _marker_process_is_running(marker: Path) -> bool:
    pid = _marker_pid(marker)
    if pid is None or pid == os.getpid():
        return False
    return _process_is_running(pid)


def _marker_pid(marker: Path) -> int | None:
    try:
        lines = marker.read_text(encoding="utf-8", errors="ignore").splitlines()
    except OSError:
        return None
    for line in lines:
        key, separator, value = line.partition("=")
        if separator and key.strip().lower() == "pid":
            try:
                return int(value.strip())
            except ValueError:
                return None
    return None


def _process_is_running(pid: int) -> bool:
    if pid <= 0:
        return False
    if sys.platform == "win32":
        return _windows_process_is_running(pid)
    try:
        os.kill(pid, 0)
    except OSError as exc:
        return exc.errno == errno.EPERM
    return True


def _windows_process_is_running(pid: int) -> bool:
    try:
        import ctypes
        from ctypes import wintypes
    except ImportError:
        return False

    process_query_limited_information = 0x1000
    still_active = 259
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    handle = kernel32.OpenProcess(process_query_limited_information, False, pid)
    if not handle:
        return False
    try:
        exit_code = wintypes.DWORD()
        if not kernel32.GetExitCodeProcess(handle, ctypes.byref(exit_code)):
            return False
        return exit_code.value == still_active
    finally:
        kernel32.CloseHandle(handle)


def schedule_extraction_dir_cleanup(path: Path) -> None:
    if os.environ.get("WAR3_TOOL_DISABLE_ONEFILE_TEMP_CLEANUP") == "1":
        return

    if sys.platform == "win32":
        _schedule_windows_cleanup(path)
        return

    _schedule_posix_cleanup(path)


def _schedule_windows_cleanup(path: Path) -> None:
    command = (
        f'for /l %i in (1,1,60) do @(rmdir /s /q "{path}" 2>nul '
        f"&& exit /b 0 || timeout /t 1 /nobreak >nul) & exit /b 0"
    )
    creation_flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    _start_cleanup_process(
        [os.environ.get("COMSPEC", "cmd.exe"), "/d", "/c", command],
        creation_flags,
    )


def _schedule_posix_cleanup(path: Path) -> None:
    script = 'for i in $(seq 1 60); do rm -rf "$1" 2>/dev/null && exit 0; sleep 1; done'
    _start_cleanup_process(["/bin/sh", "-c", script, "war3-tool-cleanup", str(path)], 0)


def _start_cleanup_process(command: list[str], creation_flags: int) -> None:
    try:
        subprocess.Popen(
            command,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=creation_flags,
        )
    except OSError:
        return
