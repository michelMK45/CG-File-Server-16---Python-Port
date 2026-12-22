"""One Server 16 per install folder (upstream FIFA Friends item 12, adapted).

Two copies of the app for the same folder would both copy stadiums into the
two engine slots (176/261), both inject the overlay and both write
FSW/settings.ini. main.py takes a named mutex keyed on the install folder before
the splash appears; a second launch brings the running window to the front
and exits instead.

The mutex lives in the session's Local\\ namespace and Windows releases it when
the process ends, crash included, so it can never be left stale. The holder
also publishes its PID in a small named mapping so the second launch can find
its window. A launch made while the previous copy is still shutting down
(e.g. a quick close and reopen) waits a few seconds before giving up.
"""

from __future__ import annotations

import ctypes
import hashlib
import mmap
import os
import struct
import sys
import time
from ctypes import wintypes
from pathlib import Path

ERROR_ALREADY_EXISTS = 183
ERROR_ACCESS_DENIED = 5  # mutex created by an elevated copy, opened from a non-elevated one
SW_RESTORE = 9
_PID_SIZE = 8
_held_name = ""  # the mutex this process holds (held_name)


def instance_key(base_dir: str | Path) -> str:
    folder = str(Path(base_dir).resolve()).casefold()
    return hashlib.sha256(folder.encode("utf-8")).hexdigest()[:24]


def _names(base_dir: str | Path) -> tuple[str, str]:
    key = instance_key(base_dir)
    return f"Local\\CGFS16_Server16_{key}", f"Local\\CGFS16_Server16_{key}_pid"


class InstanceLock:
    """Held for the life of the process (closing it is optional: exit releases it)."""

    def __init__(self, handle: int, pid_map: mmap.mmap | None) -> None:
        self.handle = handle
        self._pid_map = pid_map

    def release(self) -> None:
        global _held_name
        _held_name = ""
        if self._pid_map is not None:
            self._pid_map.close()
            self._pid_map = None
        if self.handle:
            _kernel32().CloseHandle(self.handle)
            self.handle = 0


def _kernel32():
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.CreateMutexW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR]
    kernel.CreateMutexW.restype = wintypes.HANDLE
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel.CloseHandle.restype = wintypes.BOOL
    return kernel


def _try_create(name: str) -> int | None:
    """Mutex handle if this process now owns the name, None if another one does."""
    kernel = _kernel32()
    ctypes.set_last_error(0)
    handle = kernel.CreateMutexW(None, False, name)
    error = ctypes.get_last_error()
    if handle and error != ERROR_ALREADY_EXISTS:
        return handle
    if handle:
        kernel.CloseHandle(handle)
        return None
    if error == ERROR_ACCESS_DENIED:
        return None
    raise ctypes.WinError(error)


def acquire(base_dir: str | Path, wait_s: float = 4.0) -> InstanceLock | None:
    """Take the folder's lock, or None if another live copy holds it after wait_s."""
    global _held_name
    mutex_name, pid_name = _names(base_dir)
    deadline = time.monotonic() + wait_s
    while True:
        handle = _try_create(mutex_name)
        if handle is not None:
            break
        if time.monotonic() >= deadline:
            return None
        time.sleep(0.2)
    pid_map = None
    try:
        pid_map = mmap.mmap(-1, _PID_SIZE, tagname=pid_name)
        pid_map[:_PID_SIZE] = struct.pack("<Q", os.getpid())
    except OSError:
        pid_map = None  # only used to find the window; the lock still holds
    _held_name = mutex_name
    return InstanceLock(handle, pid_map)


def held_name() -> str:
    """Name of the mutex this process holds, "" if none. The in-game menu's plugin (SERVER16_Menu.asi) gets it in
    menu.txt and shows a notice instead of the menu when the mutex is gone, that is, when the app is closed."""
    return _held_name


def running_pid(base_dir: str | Path) -> int:
    """PID published by the copy holding the lock (0 if unknown)."""
    _mutex_name, pid_name = _names(base_dir)
    try:
        view = mmap.mmap(-1, _PID_SIZE, tagname=pid_name)
    except OSError:
        return 0
    try:
        return struct.unpack("<Q", view[:_PID_SIZE])[0]
    finally:
        view.close()


def bring_to_front(pid: int) -> bool:
    """Restore and focus the visible, unowned top-level window(s) of pid."""
    if not pid:
        return False
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    found: list[int] = []
    enum_proc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    user32.EnumWindows.argtypes = [enum_proc, wintypes.LPARAM]
    user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    user32.GetWindow.argtypes = [wintypes.HWND, wintypes.UINT]
    user32.GetWindow.restype = wintypes.HWND
    user32.IsWindowVisible.argtypes = [wintypes.HWND]
    user32.IsIconic.argtypes = [wintypes.HWND]
    user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
    user32.SetForegroundWindow.argtypes = [wintypes.HWND]

    def visit(hwnd, _lparam):
        owner_pid = wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(owner_pid))
        if (owner_pid.value == pid and user32.IsWindowVisible(hwnd)
                and not user32.GetWindow(hwnd, 4)):  # GW_OWNER: skip dialogs/tooltips
            found.append(hwnd)
        return True

    user32.EnumWindows(enum_proc(visit), 0)
    for hwnd in found:
        if user32.IsIconic(hwnd):
            user32.ShowWindow(hwnd, SW_RESTORE)
        user32.SetForegroundWindow(hwnd)
    return bool(found)


def app_base_dir() -> Path:
    """Same folder Server16App._resolve_base_dir uses."""
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent.parent


def _already_running_text(base_dir: Path) -> tuple[str, str]:
    import json

    from .localization import LocalizationManager

    language = "en"
    try:
        data = json.loads((base_dir / "runtime" / "settings.json").read_text(encoding="utf-8"))
        language = str(data.get("LANGUAGE", "en"))
    except (OSError, ValueError, AttributeError):
        pass
    resource_dir = Path(getattr(sys, "_MEIPASS", base_dir))
    strings = LocalizationManager(resource_dir / "server16_py" / "locales", language)
    return (strings.translate("app.title"),
            strings.translate("message.already_running", folder=str(base_dir)))


def claim_or_hand_over(base_dir: Path | None = None) -> InstanceLock | None:
    """main.py entry: the lock, or None after handing over to the running copy
    (its window brought to the front, or a message if it has none yet)."""
    base_dir = app_base_dir() if base_dir is None else base_dir
    try:
        lock = acquire(base_dir, wait_s=0)
        if lock is not None:
            return lock
        if bring_to_front(running_pid(base_dir)):
            return None
        # No window: the other copy is still starting up or shutting down.
        lock = acquire(base_dir)
    except OSError:
        return InstanceLock(0, None)  # cannot tell: never block the app over the check
    if lock is not None:
        return lock
    if not bring_to_front(running_pid(base_dir)):
        title, text = _already_running_text(base_dir)
        ctypes.windll.user32.MessageBoxW(None, text, title, 0x40 | 0x10000)  # MB_ICONINFORMATION | MB_SETFOREGROUND
    return None
