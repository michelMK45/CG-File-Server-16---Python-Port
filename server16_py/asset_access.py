"""Recover write access to a game asset CGFS is about to replace, without elevation.

Ported from the FIFA Friends fork of this project (igor1043, Server16 0.2.29-0.2.33,
`asset_access.py`) and extended with the read-only attribute case.

Two ordinary reasons an overwrite fails with "access denied" on Windows:

* The file carries FILE_ATTRIBUTE_READONLY. `shutil.copy2` copies the source's mode, so a
  pack extracted read-only (archive, CD, a downloaded folder) installs read-only files that
  the next copy can no longer overwrite.
* The file or folder has a *protected* DACL (inheritance switched off, e.g. by an installer
  or a manual ACL change), so the game folder's normal permissions don't reach it.

`make_writable` clears the attribute. `restore_asset_inheritance` unprotects the DACL with
the current user's own rights: no ownership change, no privilege, no NULL DACL, no UAC, no
subprocess. Explicit entries stay; Windows applies the parent's inherited ones again. When
the user is not allowed to edit the ACL it returns False and Windows stays the authority.
"""
from __future__ import annotations

import ctypes
import os
import stat
from ctypes import wintypes
from functools import lru_cache
from pathlib import Path

DACL_SECURITY_INFORMATION = 0x00000004
UNPROTECTED_DACL_SECURITY_INFORMATION = 0x20000000
SE_DACL_PROTECTED = 0x1000
SE_FILE_OBJECT = 1
FILE_ATTRIBUTE_REPARSE_POINT = 0x400


@lru_cache(maxsize=1)
def _api():
    advapi = ctypes.WinDLL("advapi32", use_last_error=True)
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    pointer = ctypes.c_void_p
    advapi.GetNamedSecurityInfoW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD,
        pointer, pointer, ctypes.POINTER(pointer), pointer, ctypes.POINTER(pointer)]
    advapi.GetNamedSecurityInfoW.restype = wintypes.DWORD
    advapi.GetSecurityDescriptorControl.argtypes = [pointer, ctypes.POINTER(wintypes.WORD),
        ctypes.POINTER(wintypes.DWORD)]
    advapi.GetSecurityDescriptorControl.restype = wintypes.BOOL
    advapi.SetNamedSecurityInfoW.argtypes = [wintypes.LPWSTR, wintypes.DWORD, wintypes.DWORD,
        pointer, pointer, pointer, pointer]
    advapi.SetNamedSecurityInfoW.restype = wintypes.DWORD
    kernel.LocalFree.argtypes = [pointer]
    kernel.LocalFree.restype = pointer
    return advapi, kernel


def make_writable(path: str | Path) -> bool:
    """Clear the read-only attribute of an existing file. True if it was set."""
    try:
        mode = os.stat(path).st_mode
    except OSError:
        return False
    if mode & stat.S_IWRITE:
        return False
    try:
        os.chmod(path, mode | stat.S_IWRITE)
    except OSError:
        return False
    return True


def dacl_is_protected(path: str | Path) -> bool | None:
    """True/False for an existing path's DACL protection; None if it can't be read."""
    if os.name != "nt":
        return None
    descriptor, dacl = ctypes.c_void_p(), ctypes.c_void_p()
    advapi, kernel = _api()
    try:
        error = advapi.GetNamedSecurityInfoW(str(Path(path).absolute()), SE_FILE_OBJECT,
            DACL_SECURITY_INFORMATION, None, None, ctypes.byref(dacl), None, ctypes.byref(descriptor))
        if error:
            return None
        control, revision = wintypes.WORD(), wintypes.DWORD()
        if not advapi.GetSecurityDescriptorControl(descriptor, ctypes.byref(control), ctypes.byref(revision)):
            return None
        return bool(control.value & SE_DACL_PROTECTED)
    finally:
        if descriptor.value:
            kernel.LocalFree(descriptor)


def restore_asset_inheritance(path: str | Path, log=None) -> bool:
    """Unprotect one existing file's or folder's DACL when the current user may do so.

    Returns True only when a protected DACL was actually unprotected. Paths under a link or
    mount point are refused, so an unrelated directory is never changed through one.
    """
    if os.name != "nt":
        return False
    path = Path(path).absolute()
    descriptor, dacl = ctypes.c_void_p(), ctypes.c_void_p()
    kernel = None
    try:
        for current in (path, *path.parents):
            if getattr(current.lstat(), "st_file_attributes", 0) & FILE_ATTRIBUTE_REPARSE_POINT:
                return False
        advapi, kernel = _api()
        error = advapi.GetNamedSecurityInfoW(str(path), SE_FILE_OBJECT, DACL_SECURITY_INFORMATION,
            None, None, ctypes.byref(dacl), None, ctypes.byref(descriptor))
        if error:
            raise ctypes.WinError(error)
        control, revision = wintypes.WORD(), wintypes.DWORD()
        if not advapi.GetSecurityDescriptorControl(descriptor, ctypes.byref(control), ctypes.byref(revision)):
            raise ctypes.WinError(ctypes.get_last_error())
        # Never pass a NULL DACL: that would grant everyone full access.
        if not control.value & SE_DACL_PROTECTED or not dacl.value:
            return False
        error = advapi.SetNamedSecurityInfoW(str(path), SE_FILE_OBJECT,
            DACL_SECURITY_INFORMATION | UNPROTECTED_DACL_SECURITY_INFORMATION, None, None, dacl, None)
        if error:
            raise ctypes.WinError(error)
        if callable(log):
            log(f"Asset access: permission inheritance restored without elevation: {path}")
        return True
    except OSError as exc:
        if callable(log):
            log(f"Asset access: current user cannot restore permission inheritance: {path}", exc)
        return False
    finally:
        if descriptor.value and kernel is not None:
            kernel.LocalFree(descriptor)


def repair_destination(dst: str | Path, log=None) -> bool:
    """After an access-denied overwrite of `dst`: clear its read-only attribute and restore
    the DACL inheritance of the file and of its folder. True if anything changed, so the
    caller retries once; False means retrying is pointless."""
    dst = Path(dst)
    changed = False
    if dst.is_file() and make_writable(dst):
        changed = True
        if callable(log):
            log(f"Asset access: cleared the read-only attribute of {dst}")
    if dst.parent.is_dir() and restore_asset_inheritance(dst.parent, log):
        changed = True
    if dst.exists() and restore_asset_inheritance(dst, log):
        changed = True
    return changed
