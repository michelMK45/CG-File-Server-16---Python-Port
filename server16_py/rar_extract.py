"""Verified RAR extraction (upstream FIFA Friends item 14, adapted).

The release build never had a working `rarfile` (it is not installed where
PyInstaller runs, and a frozen app cannot pip-install it), so every RAR was
extracted by Windows' bsdtar with no check at all: a truncated or failed member
left a half-installed stadium and no error.

Here the RAR headers are read in Python (RAR 1.5-4.x and RAR5: names, sizes,
CRC32, directory and link flags), the whole archive is extracted by the best
tool on the machine (WinRAR's UnRAR, then 7-Zip, then Windows' bsdtar) into a
staging folder next to the destination, every member is checked by size and
CRC32, and only a verified result is moved into the destination. A tool that
fails or produces a bad result is skipped for the next one.
"""

from __future__ import annotations

import os
import shutil
import stat
import struct
import subprocess
import tempfile
import zlib
from dataclasses import dataclass
from pathlib import Path, PureWindowsPath

RAR4_SIGNATURE = b"Rar!\x1a\x07\x00"
RAR5_SIGNATURE = b"Rar!\x1a\x07\x01\x00"
EXTRACT_TIMEOUT_S = 900
_MAX_HEADER = 2 * 1024 * 1024
_MAX_MEMBERS = 200_000
_REPARSE_POINT = 0x400


@dataclass(frozen=True)
class RarMember:
    name: str
    size: int | None
    crc: int | None
    is_dir: bool = False
    is_link: bool = False


class RarFormatError(ValueError):
    """The headers cannot be listed (encrypted, multi-volume, damaged, unknown)."""


# --------------------------------------------------------------------------- headers


def _read_at(handle, pos: int, size: int) -> bytes:
    handle.seek(pos)
    data = handle.read(size)
    if len(data) != size:
        raise RarFormatError("truncated header")
    return data


def _vint(data: bytes, pos: int) -> tuple[int, int]:
    value = shift = 0
    for _ in range(10):
        if pos >= len(data):
            raise RarFormatError("truncated vint")
        byte = data[pos]
        pos += 1
        value |= (byte & 0x7F) << shift
        if not byte & 0x80:
            return value, pos
        shift += 7
    raise RarFormatError("vint too long")


def _rar5_members(handle, archive_size: int) -> list[RarMember]:
    members: list[RarMember] = []
    pos = len(RAR5_SIGNATURE)
    while pos < archive_size:
        prefix = _read_at(handle, pos, min(14, archive_size - pos))
        header_size, body_start = _vint(prefix, 4)
        if not 0 < header_size <= _MAX_HEADER:
            raise RarFormatError("bad header size")
        header = _read_at(handle, pos + body_start, header_size)
        kind, at = _vint(header, 0)
        flags, at = _vint(header, at)
        extra_size = data_size = 0
        if flags & 0x0001:
            extra_size, at = _vint(header, at)
        if flags & 0x0002:
            data_size, at = _vint(header, at)
        if kind == 1:  # main archive header
            archive_flags, _ = _vint(header, at)
            if archive_flags & 0x0001:
                raise RarFormatError("multi-volume archive")
        elif kind == 4:  # archive encryption header: everything after it is ciphertext
            raise RarFormatError("encrypted headers")
        elif kind == 5:  # end of archive
            break
        elif kind == 2:  # file header
            if flags & 0x0018:
                raise RarFormatError("file split across volumes")
            file_flags, at = _vint(header, at)
            size, at = _vint(header, at)
            _attributes, at = _vint(header, at)
            if file_flags & 0x0002:
                at += 4
            crc = None
            if file_flags & 0x0004:
                (crc,) = struct.unpack_from("<I", header, at)
                at += 4
            _compression, at = _vint(header, at)
            _host_os, at = _vint(header, at)
            name_length, at = _vint(header, at)
            name = header[at:at + name_length].decode("utf-8", errors="replace")
            is_link = False
            extra = header[header_size - extra_size:] if extra_size else b""
            epos = 0
            while epos < len(extra):
                record_size, after_size = _vint(extra, epos)
                record_type, _ = _vint(extra, after_size)
                if record_type == 5:  # file system redirection: symlink, junction, hard link
                    is_link = True
                epos = after_size + record_size
            members.append(RarMember(
                name=name,
                size=None if file_flags & 0x0008 else size,
                crc=crc,
                is_dir=bool(file_flags & 0x0001),
                is_link=is_link,
            ))
            if len(members) > _MAX_MEMBERS:
                raise RarFormatError("too many members")
        pos += body_start + header_size + data_size
    return members


def _rar3_unicode_name(plain: bytes, encoded: bytes) -> str:
    """RAR 3.x 'unicode filename' encoding (FHD_UNICODE with a NUL separator)."""
    out: list[int] = []
    pos = 0
    high = encoded[pos]
    pos += 1
    flags = flag_bits = 0
    while pos < len(encoded):
        if flag_bits == 0:
            flags = encoded[pos]
            pos += 1
            flag_bits = 8
        flag_bits -= 2
        mode = (flags >> flag_bits) & 3
        if mode == 0:
            out.append(encoded[pos])
            pos += 1
        elif mode == 1:
            out.append(encoded[pos] | (high << 8))
            pos += 1
        elif mode == 2:
            out.append(encoded[pos] | (encoded[pos + 1] << 8))
            pos += 2
        else:
            length = encoded[pos]
            pos += 1
            if length & 0x80:
                correction = encoded[pos]
                pos += 1
                for _ in range((length & 0x7F) + 2):
                    out.append(((plain[len(out)] + correction) & 0xFF) | (high << 8))
            else:
                for _ in range(length + 2):
                    out.append(plain[len(out)])
    return "".join(map(chr, out))


def _rar4_name(raw: bytes, flags: int) -> str:
    if flags & 0x0200:
        nul = raw.find(b"\0")
        if nul < 0:
            return raw.decode("utf-8", errors="replace")
        try:
            return _rar3_unicode_name(raw[:nul], raw[nul + 1:])
        except IndexError:
            pass
        raw = raw[:nul]
    for encoding in ("utf-8", "cp850"):
        try:
            return raw.decode(encoding)
        except UnicodeDecodeError:
            continue
    return raw.decode("cp1252", errors="replace")


def _rar4_members(handle, archive_size: int) -> list[RarMember]:
    members: list[RarMember] = []
    pos = len(RAR4_SIGNATURE)
    while pos + 7 <= archive_size:
        _crc, kind, flags, header_size = struct.unpack("<HBHH", _read_at(handle, pos, 7))
        if header_size < 7:
            raise RarFormatError("bad block size")
        add_size = 0
        if kind == 0x73:  # main header
            if flags & 0x0001:
                raise RarFormatError("multi-volume archive")
            if flags & 0x0080:
                raise RarFormatError("encrypted headers")
        elif kind == 0x7B:  # end of archive
            break
        elif kind == 0x74:  # file header
            header = _read_at(handle, pos, header_size)
            if flags & 0x0003:
                raise RarFormatError("file split across volumes")
            (pack_size, size, host_os, crc, _time, _version, _method,
             name_size, attributes) = struct.unpack_from("<IIBIIBBHI", header, 7)
            at = 32
            if flags & 0x0100:
                high_pack, high_size = struct.unpack_from("<II", header, at)
                pack_size |= high_pack << 32
                size |= high_size << 32
                at += 8
            name = _rar4_name(header[at:at + name_size], flags)
            members.append(RarMember(
                name=name,
                size=size,
                crc=crc,
                is_dir=(flags & 0x00E0) == 0x00E0,
                # Unix host (3) with S_IFLNK mode bits.
                is_link=host_os == 3 and (attributes & 0xF000) == 0xA000,
            ))
            if len(members) > _MAX_MEMBERS:
                raise RarFormatError("too many members")
            add_size = pack_size
        elif flags & 0x8000:
            (add_size,) = struct.unpack("<I", _read_at(handle, pos + 7, 4))
        pos += header_size + add_size
    return members


def list_rar_members(archive_path: Path) -> list[RarMember]:
    """Members of a single-volume RAR 1.5-4.x or RAR5 archive with plain headers.
    Raises RarFormatError when the headers cannot be listed."""
    archive_path = Path(archive_path)
    size = archive_path.stat().st_size
    with archive_path.open("rb") as handle:
        signature = handle.read(8)
        try:
            if signature == RAR5_SIGNATURE:
                return _rar5_members(handle, size)
            if signature[:7] == RAR4_SIGNATURE:
                return _rar4_members(handle, size)
        except (struct.error, IndexError) as exc:
            raise RarFormatError(f"damaged header: {exc}") from exc
    raise RarFormatError("not a RAR archive")


# --------------------------------------------------------------------------- tools


def _registry_value(key_path: str, names: tuple[str, ...]) -> list[str]:
    try:
        import winreg
    except ImportError:
        return []
    found = []
    for root in (winreg.HKEY_LOCAL_MACHINE, winreg.HKEY_CURRENT_USER):
        for view in (winreg.KEY_WOW64_64KEY, winreg.KEY_WOW64_32KEY):
            try:
                with winreg.OpenKey(root, key_path, 0, winreg.KEY_READ | view) as key:
                    for name in names:
                        try:
                            value, _kind = winreg.QueryValueEx(key, name)
                        except OSError:
                            continue
                        if isinstance(value, str) and value:
                            found.append(value)
            except OSError:
                continue
    return found


def _program_files() -> list[Path]:
    roots = []
    for variable in ("ProgramW6432", "ProgramFiles", "ProgramFiles(x86)"):
        value = os.environ.get(variable)
        if value and Path(value) not in roots:
            roots.append(Path(value))
    return roots


def find_rar_tools() -> list[tuple[str, str]]:
    """[(kind, executable)] in preference order: UnRAR, 7-Zip, Windows bsdtar."""
    tools: list[tuple[str, str]] = []

    def first(kind: str, candidates) -> None:
        for candidate in candidates:
            if candidate and Path(candidate).is_file():
                tools.append((kind, str(Path(candidate))))
                return

    winrar_dirs = [str(Path(value).parent) for value in _registry_value(r"SOFTWARE\WinRAR", ("exe64", "exe32"))]
    first("UnRAR", [shutil.which("unrar"),
                    *(str(Path(d) / "UnRAR.exe") for d in winrar_dirs),
                    *(str(root / "WinRAR" / "UnRAR.exe") for root in _program_files())])
    seven_dirs = _registry_value(r"SOFTWARE\7-Zip", ("Path64", "Path"))
    first("7-Zip", [shutil.which("7z"),
                    *(str(Path(d) / "7z.exe") for d in seven_dirs),
                    *(str(root / "7-Zip" / "7z.exe") for root in _program_files())])
    # Only Windows' own bsdtar reads RAR; a GNU tar earlier on PATH (Git, MSYS) does not.
    system_root = os.environ.get("SystemRoot") or r"C:\Windows"
    first("tar", [str(Path(system_root) / "System32" / "tar.exe"), shutil.which("bsdtar")])
    return tools


def _command(kind: str, executable: str, archive: Path, stage: Path) -> list[str]:
    if kind == "UnRAR":
        # -p- : never prompt for a password; -o+ : overwrite; -idq : quiet.
        return [executable, "x", "-idq", "-o+", "-p-", "-y", "--", str(archive), str(stage) + os.sep]
    if kind == "7-Zip":
        return [executable, "x", "-y", "-p", "-bd", f"-o{stage}", "--", str(archive)]
    return [executable, "-xf", str(archive), "-C", str(stage)]


# --------------------------------------------------------------------------- checks


def _is_link(info: os.stat_result) -> bool:
    return stat.S_ISLNK(info.st_mode) or bool(getattr(info, "st_file_attributes", 0) & _REPARSE_POINT)


def _staged_files(stage: Path) -> dict[str, Path]:
    """Every regular file under stage by lower-cased relative path; links refused."""
    files: dict[str, Path] = {}
    pending = [stage]
    while pending:
        for entry in pending.pop().iterdir():
            info = entry.lstat()
            if _is_link(info):
                raise RuntimeError(f"extracted link not allowed: {entry.relative_to(stage)}")
            if stat.S_ISDIR(info.st_mode):
                pending.append(entry)
            elif stat.S_ISREG(info.st_mode):
                files[entry.relative_to(stage).as_posix().casefold()] = entry
            else:
                raise RuntimeError(f"unsupported extracted entry: {entry.relative_to(stage)}")
    return files


def _crc32(path: Path) -> int:
    crc = 0
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            crc = zlib.crc32(chunk, crc)
    return crc & 0xFFFFFFFF


def _member_key(name: str) -> str:
    return PureWindowsPath(name.replace("\\", "/")).as_posix().casefold()


def _check_member_names(members: list[RarMember]) -> None:
    for member in members:
        path = PureWindowsPath(member.name.replace("\\", "/"))
        if path.drive or path.root or ".." in path.parts:
            raise RuntimeError(f"unsafe path in archive: {member.name}")
        if member.is_link:
            raise RuntimeError(f"links are not allowed in archives: {member.name}")


def verify_stage(stage: Path, members: list[RarMember] | None) -> str:
    """Raise if the staged output is not the archive's content; return how it was checked."""
    files = _staged_files(stage)
    if not files:
        raise RuntimeError("extraction produced no files")
    if members is None:
        return f"{len(files)} file(s), headers unreadable: not verified"
    expected = [m for m in members if not m.is_dir]
    unmatched = dict(files)
    orphans: list[RarMember] = []
    for member in expected:
        path = unmatched.pop(_member_key(member.name), None)
        if path is None:
            orphans.append(member)
            continue
        _check_file(path, member)
    # A tool may spell a legacy-codepage name differently than the header
    # decoding here: accept such a member when an unclaimed file has its content.
    for member in orphans:
        match = None
        for key, path in unmatched.items():
            if member.size is not None and path.stat().st_size != member.size:
                continue
            if member.crc is not None and _crc32(path) != member.crc:
                continue
            match = key
            break
        if match is None:
            raise RuntimeError(f"missing extracted member: {member.name}")
        unmatched.pop(match)
    checked = "size+CRC" if any(m.crc is not None for m in expected) else "size"
    return f"{len(expected)} file(s), {checked} verified"


def _check_file(path: Path, member: RarMember) -> None:
    if member.size is not None and path.stat().st_size != member.size:
        raise RuntimeError(
            f"incomplete extracted member: {member.name} ({path.stat().st_size} of {member.size} bytes)")
    if member.crc is not None and _crc32(path) != member.crc:
        raise RuntimeError(f"CRC mismatch: {member.name}")


# --------------------------------------------------------------------------- publish


def _publish(stage: Path, dest_dir: Path) -> None:
    """Move the verified tree into dest_dir (same volume: rename; else copy)."""
    dest_dir.mkdir(parents=True, exist_ok=True)
    for entry in sorted(stage.iterdir()):
        target = dest_dir / entry.name
        if not target.exists():
            try:
                os.replace(entry, target)
                continue
            except OSError:
                pass
        if entry.is_dir():
            shutil.copytree(entry, target, dirs_exist_ok=True)
        else:
            shutil.copy2(entry, target)


def _short(text: str, limit: int = 300) -> str:
    text = " ".join((text or "").split())
    return text if len(text) <= limit else text[:limit] + "..."


def extract_rar(archive_path: Path, dest_dir: Path, progress_callback=None, *, tools=None) -> str:
    """Extract archive_path into dest_dir; return a one-line summary for the log.
    Raises RuntimeError naming every tool's failure when none produced a verified result."""
    archive_path = Path(archive_path).resolve()
    dest_dir = Path(dest_dir)
    dest_dir.mkdir(parents=True, exist_ok=True)
    try:
        members: list[RarMember] | None = list_rar_members(archive_path)
        header_note = ""
    except RarFormatError as exc:
        members, header_note = None, f" ({exc})"
    if members is not None:
        _check_member_names(members)
    total = max(1, len([m for m in members or [] if not m.is_dir]))
    errors: list[str] = []
    for kind, executable in (find_rar_tools() if tools is None else tools):
        if progress_callback:
            progress_callback(0, total, f"Extracting with {kind}")
        stage = Path(tempfile.mkdtemp(prefix="rar_stage_", dir=dest_dir.parent))
        try:
            try:
                result = subprocess.run(
                    _command(kind, executable, archive_path, stage),
                    stdin=subprocess.DEVNULL, capture_output=True, text=True, errors="replace",
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0), timeout=EXTRACT_TIMEOUT_S,
                )
                if result.returncode != 0:
                    raise RuntimeError(_short(result.stderr or result.stdout) or f"exit code {result.returncode}")
                verified = verify_stage(stage, members)
            except (OSError, RuntimeError, subprocess.SubprocessError) as exc:
                errors.append(f"{kind}: {exc}")
                continue
            _publish(stage, dest_dir)
            if progress_callback:
                progress_callback(total, total, f"Extracted with {kind}")
            return f"{kind}, {verified}{header_note}"
        finally:
            shutil.rmtree(stage, ignore_errors=True)
    details = "; ".join(errors) or "no RAR extractor found (install WinRAR or 7-Zip)"
    raise RuntimeError(f"Failed to extract RAR {archive_path.name}: {details}")
