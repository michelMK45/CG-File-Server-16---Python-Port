"""Per-FIFA-session diagnostic zip (upstream FIFA Friends item 11, reduced).

While FIFA runs, a thread watches the process from outside: it never reads or
writes FIFA's memory (OpenProcess with SYNCHRONIZE | QUERY_LIMITED only, plus
Toolhelp module snapshots, which are an OS query). When FIFA exits, or Server 16
closes first, it writes runtime/diagnostics/fifa_<time>_pid<pid>.zip with:

- summary.json / README.txt: exit code, run time, last page seen, peak memory,
  every module FIFA loaded (when it appeared, its version, and which ones are
  not from Windows: ReShade, ASI loaders, injectors...);
- crash evidence: Windows "Application Error"/"Application Hang" events for
  FIFA (faulting module + offset even with no dump), and any .dmp written
  during the session (exception code, faulting module + RVA; small dumps are
  included);
- the session's part of server16.log, the overlay DLL log, and the .log files
  in the FIFA folder / plugins that changed during the session (tails only).

The newest KEEP_REPORTS zips are kept. A forum user can attach one file.
"""

from __future__ import annotations

import ctypes
import json
import os
import platform
import struct
import subprocess
import threading
import time
import zipfile
from ctypes import wintypes
from datetime import datetime
from pathlib import Path

from .memory_access import MODULEENTRY32W

KEEP_REPORTS = 5
SERVER_LOG_LIMIT = 2 * 1024 * 1024
OTHER_LOG_LIMIT = 256 * 1024
OTHER_LOG_COUNT = 12
DUMP_INCLUDE_LIMIT = 8 * 1024 * 1024
CRASH_EVENT_WAIT_S = 6.0

SYNCHRONIZE = 0x00100000
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
WAIT_OBJECT_0 = 0
TH32CS_SNAPMODULE = 0x08
TH32CS_SNAPMODULE32 = 0x10
INVALID_HANDLE_VALUE = ctypes.c_void_p(-1).value

EXIT_CODE_NAMES = {
    0x00000000: "normal exit",
    0x00000001: "ended with code 1 (often: closed from Task Manager)",
    0xC0000005: "access violation",
    0xC0000094: "integer divide by zero",
    0xC00000FD: "stack overflow",
    0xC0000374: "heap corruption",
    0xC0000409: "stack buffer overrun / fail-fast",
    0xC000001D: "illegal instruction",
    0x80000003: "breakpoint",
    0xE06D7363: "unhandled C++ exception",
    0xCFFFFFFF: "application hang (ended by Windows)",
}


def _kernel32():
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel.OpenProcess.restype = wintypes.HANDLE
    kernel.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    kernel.WaitForSingleObject.restype = wintypes.DWORD
    kernel.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel.CreateToolhelp32Snapshot.argtypes = [wintypes.DWORD, wintypes.DWORD]
    kernel.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
    kernel.Module32FirstW.argtypes = [wintypes.HANDLE, ctypes.POINTER(MODULEENTRY32W)]
    kernel.Module32NextW.argtypes = kernel.Module32FirstW.argtypes
    return kernel


def module_snapshot(pid: int) -> list[dict]:
    """Modules of pid (name, path, base, size); [] if the snapshot is refused."""
    kernel = _kernel32()
    snapshot = kernel.CreateToolhelp32Snapshot(TH32CS_SNAPMODULE | TH32CS_SNAPMODULE32, pid)
    if not snapshot or snapshot == INVALID_HANDLE_VALUE:
        return []
    modules = []
    try:
        entry = MODULEENTRY32W()
        entry.dwSize = ctypes.sizeof(MODULEENTRY32W)
        ok = kernel.Module32FirstW(snapshot, ctypes.byref(entry))
        while ok:
            base = ctypes.cast(entry.modBaseAddr, ctypes.c_void_p).value or 0
            modules.append({"name": entry.szModule, "path": entry.szExePath,
                            "base": hex(base), "size": int(entry.modBaseSize)})
            ok = kernel.Module32NextW(snapshot, ctypes.byref(entry))
    finally:
        kernel.CloseHandle(snapshot)
    return modules


def version_info(path: str) -> dict:
    """FileVersion / ProductName / CompanyName of a PE file ({} if none)."""
    try:
        api = ctypes.WinDLL("version", use_last_error=True)
        api.GetFileVersionInfoSizeW.argtypes = [wintypes.LPCWSTR, ctypes.c_void_p]
        api.GetFileVersionInfoW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p]
        api.VerQueryValueW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR,
                                       ctypes.POINTER(ctypes.c_void_p), ctypes.POINTER(wintypes.UINT)]
        size = api.GetFileVersionInfoSizeW(path, None)
        if not 0 < size <= 1024 * 1024:
            return {}
        data = ctypes.create_string_buffer(size)
        if not api.GetFileVersionInfoW(path, 0, size, data):
            return {}
        pointer, length = ctypes.c_void_p(), wintypes.UINT()
        result = {}
        if api.VerQueryValueW(data, "\\", ctypes.byref(pointer), ctypes.byref(length)) and length.value >= 16:
            words = ctypes.cast(pointer, ctypes.POINTER(ctypes.c_uint32))
            high, low = words[2], words[3]
            result["version"] = f"{high >> 16}.{high & 0xFFFF}.{low >> 16}.{low & 0xFFFF}"
        language, codepage = 0x0409, 0x04B0
        if (api.VerQueryValueW(data, "\\VarFileInfo\\Translation", ctypes.byref(pointer), ctypes.byref(length))
                and length.value >= 4):
            pair = ctypes.cast(pointer, ctypes.POINTER(ctypes.c_uint16))
            language, codepage = pair[0], pair[1]
        for name in ("ProductName", "CompanyName", "FileDescription"):
            key = f"\\StringFileInfo\\{language:04x}{codepage:04x}\\{name}"
            if api.VerQueryValueW(data, key, ctypes.byref(pointer), ctypes.byref(length)) and length.value:
                result[name] = ctypes.wstring_at(pointer, min(length.value, 256)).rstrip("\0")
        return result
    except (OSError, ValueError):
        return {}


def is_windows_module(path: str) -> bool:
    windir = os.environ.get("SystemRoot") or r"C:\Windows"
    return Path(path).resolve().as_posix().casefold().startswith(Path(windir).as_posix().casefold() + "/")


def minidump_summary(path: Path) -> dict:
    """Exception code, faulting module and RVA from a minidump's header streams.
    The faulting module is where it crashed, not proof of what caused it."""
    result: dict = {}
    try:
        with Path(path).open("rb") as stream:
            header = stream.read(32)
            if len(header) != 32 or header[:4] != b"MDMP":
                return {"format": "not a minidump"}
            count, directory = struct.unpack_from("<II", header, 8)
            if count > 256:
                return {"format": "minidump", "error": "stream count unsupported"}

            def read(at: int, size: int) -> bytes:
                if at < 0 or size > 1024 * 1024:
                    raise ValueError("unsupported size")
                stream.seek(at)
                data = stream.read(size)
                if len(data) != size:
                    raise ValueError("truncated")
                return data

            streams = {kind: (size, at) for kind, size, at in struct.iter_unpack("<III", read(directory, count * 12))}
            result["format"] = "minidump"
            if 15 in streams and streams[15][0] >= 12:  # MiscInfoStream
                misc = read(streams[15][1], 12)
                if struct.unpack_from("<I", misc, 4)[0] & 1:
                    result["pid"] = struct.unpack_from("<I", misc, 8)[0]
            if 6 in streams and streams[6][0] >= 40:  # ExceptionStream
                exception = read(streams[6][1], 40)
                code = struct.unpack_from("<I", exception, 8)[0]
                fault = struct.unpack_from("<Q", exception, 24)[0]
                result["exception_code"] = f"0x{code:08x}"
                result["exception"] = EXIT_CODE_NAMES.get(code, "")
                result["fault_address"] = hex(fault)
                if 4 in streams:  # ModuleListStream
                    at = streams[4][1]
                    (modules,) = struct.unpack("<I", read(at, 4))
                    if modules > 4096:
                        raise ValueError("module count unsupported")
                    for i in range(modules):
                        base, size, _checksum, _stamp, name_at = struct.unpack("<QIIII", read(at + 4 + i * 108, 24))
                        if base <= fault < base + size:
                            (length,) = struct.unpack("<I", read(name_at, 4))
                            result["fault_module"] = read(name_at + 4, min(length, 8192)).decode("utf-16-le", "replace")
                            result["fault_rva"] = hex(fault - base)
                            break
    except (OSError, ValueError, struct.error) as exc:
        result["error"] = str(exc)
    return result


def crash_events(since: float, process_name: str = "fifa16.exe", pid: int = 0) -> list[str]:
    """Text of Windows Application Error (1000) / Application Hang (1002) events
    for process_name since `since` (epoch seconds), newest first; those naming
    pid (its hex "process id" field) when any does."""
    window_ms = max(1000, int((time.time() - since) * 1000) + 60_000)
    query = ("*[System[Provider[@Name='Application Error' or @Name='Application Hang'] and "
             f"(EventID=1000 or EventID=1002) and TimeCreated[timediff(@SystemTime) <= {window_ms}]]]")
    try:
        result = subprocess.run(
            ["wevtutil", "qe", "Application", f"/q:{query}", "/f:text", "/rd:true", "/c:20"],
            # Piped, wevtutil writes in the ANSI code page ("mbcs"): localized labels keep their accents.
            stdin=subprocess.DEVNULL, capture_output=True, text=True, encoding="mbcs", errors="replace",
            timeout=15, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except (OSError, subprocess.SubprocessError, LookupError):
        return []
    events, current = [], []
    for line in result.stdout.splitlines():
        if line.startswith("Event[") and current:
            events.append("\n".join(current))
            current = []
        current.append(line)
    if current:
        events.append("\n".join(current))
    needle = process_name.casefold()
    matching = [event.strip() for event in events if needle in event.casefold()]
    if pid:
        own = [event for event in matching if f"0x{pid:x}" in event.casefold()]
        return own or matching
    return matching


def _tail(path: Path, limit: int, start: int = 0) -> bytes:
    size = path.stat().st_size
    if start > size:  # the file was rewritten since: take it all
        start = 0
    with path.open("rb") as handle:
        handle.seek(max(start, size - limit))
        return handle.read(limit)


def exit_code_text(code: int | None) -> str:
    if code is None:
        return "not observed"
    name = EXIT_CODE_NAMES.get(code)
    return f"0x{code:08x}" + (f" ({name})" if name else "")


class FifaSessionReport:
    """One watcher per FIFA process; start() on attach, page_seen() from the
    page poll, stop() on app close. Thread-safe; all heavy work on its thread."""

    def __init__(self, base_dir: Path, version: str, log, overlay_log: Path | None = None) -> None:
        self.folder = Path(base_dir) / "runtime" / "diagnostics"
        self.version = version
        self.log = log
        self.overlay_log = overlay_log if overlay_log is not None else (
            Path(os.environ.get("TEMP", ".")) / "cgfs16_overlay.log")
        self._lock = threading.Lock()
        self._watch: _Watch | None = None

    def start(self, pid: int, server_log: Path, game_dir: Path | None = None) -> None:
        with self._lock:
            if self._watch is not None and self._watch.pid == pid and self._watch.thread.is_alive():
                return
            previous, self._watch = self._watch, _Watch(self, pid, Path(server_log), game_dir)
        if previous is not None:
            previous.stopped.set()
        self._watch.thread.start()

    def page_seen(self, page: str) -> None:
        watch = self._watch
        if watch is not None and page and page != watch.page:
            watch.page, watch.page_at = page, time.monotonic()

    def stop(self) -> None:
        """App closing: the watcher writes its zip and ends (bounded); not joined."""
        watch = self._watch
        if watch is not None:
            watch.stopped.set()


class _Watch:
    def __init__(self, owner: FifaSessionReport, pid: int, server_log: Path, game_dir: Path | None) -> None:
        self.owner, self.pid, self.server_log = owner, pid, server_log
        self.game_dir = game_dir
        self.started_wall = time.time()
        self.started = time.monotonic()
        self.page, self.page_at = "", self.started
        self.stopped = threading.Event()
        try:
            self.server_log_start = server_log.stat().st_size
        except OSError:
            self.server_log_start = 0
        self.modules: dict[str, dict] = {}
        self.peak_working_set = 0
        self.exit_code: int | None = None
        self.status = "watching"
        # Not a daemon: a report still being written when Server 16 closes is finished (bounded).
        self.thread = threading.Thread(target=self.run, name=f"FifaSessionReport-{pid}", daemon=False)

    # ----------------------------------------------------------------- watching

    def _capture_modules(self) -> None:
        elapsed = round(time.monotonic() - self.started, 1)
        for module in module_snapshot(self.pid):
            key = module["path"].casefold()
            if key not in self.modules:
                module["first_seen_s"] = elapsed
                self.modules[key] = module

    def _sample_memory(self) -> None:
        try:
            import psutil

            self.peak_working_set = max(self.peak_working_set, psutil.Process(self.pid).memory_info().rss)
        except Exception:
            pass

    def run(self) -> None:
        kernel = _kernel32()
        handle = kernel.OpenProcess(SYNCHRONIZE | PROCESS_QUERY_LIMITED_INFORMATION, False, self.pid)
        try:
            try:
                import psutil

                self.game_dir = self.game_dir or Path(psutil.Process(self.pid).exe()).parent
            except Exception:
                pass
            next_sample = 0.0
            while not self.stopped.is_set():
                if handle:
                    if kernel.WaitForSingleObject(handle, 500) == WAIT_OBJECT_0:
                        code = wintypes.DWORD()
                        if kernel.GetExitCodeProcess(handle, ctypes.byref(code)):
                            self.exit_code = code.value
                        self.status = "FIFA exited"
                        break
                else:
                    import psutil

                    if not psutil.pid_exists(self.pid):
                        self.status = "FIFA exited (exit code unavailable)"
                        break
                    self.stopped.wait(0.5)
                now = time.monotonic()
                if now >= next_sample:
                    self._capture_modules()
                    self._sample_memory()
                    next_sample = now + (2.0 if now - self.started < 180 else 15.0)
            else:
                self.status = "Server 16 closed while FIFA was running"
        except Exception as exc:
            self.status = f"watcher error: {type(exc).__name__}: {exc}"
        finally:
            if handle:
                kernel.CloseHandle(handle)
        try:
            path = self.write_report()
            self.owner.log(f"FIFA session report: {path} ({self.status}, exit {exit_code_text(self.exit_code)}, "
                           f"last page '{self.page or '-'}')")
        except Exception as exc:
            self.owner.log("FIFA session report could not be written", exc)

    # ----------------------------------------------------------------- report

    def _crash_evidence(self) -> tuple[list[str], list[dict], list[Path]]:
        crashed = self.exit_code not in (None, 0)
        events: list[str] = []
        if crashed:
            # Windows records the crash a few seconds after the process is gone.
            deadline = time.monotonic() + CRASH_EVENT_WAIT_S
            while True:
                events = crash_events(self.started_wall, pid=self.pid)
                if events or time.monotonic() >= deadline:
                    break
                time.sleep(1.0)
        dumps, include = [], []
        folders = [self.game_dir] if self.game_dir else []
        local = os.environ.get("LOCALAPPDATA")
        if local:
            folders.append(Path(local) / "CrashDumps")
        for folder in folders:
            try:
                candidates = sorted(folder.glob("*.dmp"))
            except OSError:
                continue
            for path in candidates:
                try:
                    info = path.stat()
                    if info.st_mtime < self.started_wall - 2 or (
                            folder.name == "CrashDumps" and not path.name.casefold().startswith("fifa16")):
                        continue
                    summary = minidump_summary(path)
                    if summary.get("pid", self.pid) != self.pid:
                        continue
                    dumps.append({"path": str(path), "bytes": info.st_size, **summary})
                    if info.st_size <= DUMP_INCLUDE_LIMIT:
                        include.append(path)
                except OSError:
                    continue
        return events, dumps, include

    def _logs(self) -> list[tuple[str, bytes]]:
        collected: list[tuple[str, bytes]] = []
        try:
            collected.append(("logs/server16.log", _tail(self.server_log, SERVER_LOG_LIMIT, self.server_log_start)))
        except OSError:
            pass
        overlay = self.owner.overlay_log
        try:
            if overlay.is_file() and overlay.stat().st_mtime >= self.started_wall - 2:
                collected.append(("logs/cgfs16_overlay.log", _tail(overlay, SERVER_LOG_LIMIT)))
        except OSError:
            pass
        if self.game_dir:
            others = []
            for folder in (self.game_dir, self.game_dir / "plugins", self.game_dir / "scripts"):
                try:
                    others.extend(p for p in folder.glob("*.log") if p.is_file()
                                  and p.stat().st_mtime >= self.started_wall - 2)
                except OSError:
                    continue
            for path in sorted(others, key=lambda p: p.stat().st_mtime, reverse=True)[:OTHER_LOG_COUNT]:
                try:
                    relative = path.relative_to(self.game_dir).as_posix()
                    collected.append((f"logs/game/{relative}", _tail(path, OTHER_LOG_LIMIT)))
                except (OSError, ValueError):
                    continue
        return collected

    def write_report(self) -> Path:
        ended = time.monotonic()
        events, dumps, include = self._crash_evidence()
        modules = sorted(self.modules.values(), key=lambda m: (m["first_seen_s"], m["name"].casefold()))
        third_party = []
        for module in modules:
            if not is_windows_module(module["path"]):
                module.update(version_info(module["path"]))
                third_party.append(module["path"])
        summary = {
            "schema": 1,
            "server_version": self.owner.version,
            "windows": platform.platform(),
            "pid": self.pid,
            "game_dir": str(self.game_dir or ""),
            "started": datetime.fromtimestamp(self.started_wall).isoformat(timespec="seconds"),
            "run_time_s": round(ended - self.started, 1),
            "status": self.status,
            "exit_code": None if self.exit_code is None else f"0x{self.exit_code:08x}",
            "exit_code_meaning": exit_code_text(self.exit_code),
            "last_page": self.page,
            "last_page_for_s": round(ended - self.page_at, 1) if self.page else None,
            "peak_working_set_mb": round(self.peak_working_set / (1024 * 1024), 1),
            "crash_events": len(events),
            "crash_dumps": dumps,
            "non_windows_modules": third_party,
            "modules": modules,
        }
        readme = [
            f"FIFA 16 session report - Server 16 {self.owner.version}",
            f"Started: {summary['started']}   run time: {summary['run_time_s']} s   pid {self.pid}",
            f"Status: {self.status}",
            f"Exit code: {exit_code_text(self.exit_code)}",
            f"Last page: {self.page or '-'}",
            f"Peak memory: {summary['peak_working_set_mb']} MB",
            "",
            "Modules loaded into FIFA that are not part of Windows (load order):",
            *[f"  +{m['first_seen_s']:>7}s  {m['path']}  {m.get('version', '')} {m.get('CompanyName', '')}".rstrip()
              for m in modules if m["path"] in third_party],
            "",
            "Crash dumps from this session: " + (", ".join(Path(d["path"]).name for d in dumps) or "none"),
            *[f"  {Path(d['path']).name}: {d.get('exception_code', '?')} {d.get('exception', '')} in "
              f"{d.get('fault_module', 'unknown module')} + {d.get('fault_rva', '?')}" for d in dumps],
            f"Windows crash/hang events for fifa16.exe: {len(events)} (crash_events.txt)",
            "",
            "A faulting module is where the crash happened, not proof of what caused it.",
            "No saves, settings or credentials are included.",
        ]
        self.owner.folder.mkdir(parents=True, exist_ok=True)
        stamp = datetime.fromtimestamp(self.started_wall).strftime("%Y%m%d_%H%M%S")
        target = self.owner.folder / f"fifa_{stamp}_pid{self.pid}.zip"
        temporary = target.with_suffix(".zip.tmp")
        with zipfile.ZipFile(temporary, "w", zipfile.ZIP_DEFLATED) as archive:
            archive.writestr("README.txt", "\r\n".join(readme) + "\r\n")
            archive.writestr("summary.json", json.dumps(summary, indent=2, ensure_ascii=False))
            if events:
                archive.writestr("crash_events.txt", "\r\n\r\n".join(events) + "\r\n")
            for name, data in self._logs():
                archive.writestr(name, data)
            for path in include:
                try:
                    archive.write(path, f"crash/{path.name}")
                except OSError:
                    continue
        os.replace(temporary, target)
        self._prune()
        return target

    def _prune(self) -> None:
        reports = sorted(self.owner.folder.glob("fifa_*_pid*.zip"), key=lambda p: p.stat().st_mtime, reverse=True)
        for old in reports[KEEP_REPORTS:]:
            try:
                old.unlink()
            except OSError:
                pass
