"""Access-denied recovery for asset copies (asset_access.py + file_tools hooks).

Real Windows files: the read-only attribute and a protected DACL (icacls /inheritance:d,
which keeps the user's access as explicit entries) are set for real, not faked.
"""
from __future__ import annotations

import os
import stat
import subprocess
from pathlib import Path

import pytest

from server16_py import file_tools
from server16_py.asset_access import (
    dacl_is_protected,
    make_writable,
    repair_destination,
    restore_asset_inheritance,
)
from server16_py.file_tools import _copy_file_if_needed, copy_file_atomic


def _read_only(path: Path) -> None:
    os.chmod(path, stat.S_IREAD)


def _is_read_only(path: Path) -> bool:
    return not os.stat(path).st_mode & stat.S_IWRITE


def _protect_dacl(path: Path) -> None:
    subprocess.run(["icacls", str(path), "/inheritance:d"], check=True, capture_output=True)


@pytest.fixture
def files(tmp_path):
    src = tmp_path / "pack" / "stadium.rx3"
    src.parent.mkdir()
    src.write_bytes(b"new stadium")
    dst = tmp_path / "game" / "stadium_176.rx3"
    dst.parent.mkdir()
    dst.write_bytes(b"old")
    yield src, dst
    for path in (src, dst):
        if path.exists():
            make_writable(path)


def test_make_writable_clears_only_a_set_attribute(files):
    _src, dst = files
    assert make_writable(dst) is False
    _read_only(dst)
    assert make_writable(dst) is True
    assert not _is_read_only(dst)


def test_copy_overwrites_a_read_only_destination(files):
    src, dst = files
    _read_only(dst)
    assert _copy_file_if_needed(src, dst) is True
    assert dst.read_bytes() == b"new stadium"


def test_copy_of_a_read_only_pack_stays_overwritable(files):
    src, dst = files
    _read_only(src)
    _copy_file_if_needed(src, dst)
    assert not _is_read_only(dst)


def test_atomic_copy_overwrites_a_read_only_destination(files):
    src, dst = files
    _read_only(src)
    _read_only(dst)
    assert copy_file_atomic(src, dst, retries=2) is True
    assert dst.read_bytes() == b"new stadium"
    assert not _is_read_only(dst)
    assert not list(dst.parent.glob(".*.server16_tmp"))


def test_repair_is_logged_through_the_access_logger(files, monkeypatch):
    src, dst = files
    lines = []
    monkeypatch.setattr(file_tools, "_access_log", lambda message, *rest: lines.append(message))
    _read_only(dst)
    _copy_file_if_needed(src, dst)
    assert any("read-only attribute" in line and dst.name in line for line in lines)


def test_unrepairable_permission_error_is_raised(files, monkeypatch):
    src, dst = files

    def denied(*_args, **_kwargs):
        raise PermissionError(13, "Access is denied")

    monkeypatch.setattr(file_tools.shutil, "copy2", denied)
    with pytest.raises(PermissionError):
        _copy_file_if_needed(src, dst)


def test_restore_inheritance_unprotects_a_protected_dacl(files):
    _src, dst = files
    assert restore_asset_inheritance(dst) is False  # normal file: nothing to do
    _protect_dacl(dst)
    assert dacl_is_protected(dst) is True
    lines = []
    assert restore_asset_inheritance(dst, lambda message, *rest: lines.append(message)) is True
    assert dacl_is_protected(dst) is False
    assert lines and "inheritance restored" in lines[0]
    dst.write_bytes(b"still writable")


def test_repair_destination_fixes_a_protected_folder(files):
    src, dst = files
    _protect_dacl(dst.parent)
    assert repair_destination(dst) is True
    assert dacl_is_protected(dst.parent) is False
    assert repair_destination(dst) is False  # nothing left to repair: no pointless retry
    _copy_file_if_needed(src, dst)
    assert dst.read_bytes() == b"new stadium"
