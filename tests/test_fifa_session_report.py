"""fifa_session_report: per-FIFA-session diagnostic zip."""

from __future__ import annotations

import json
import os
import struct
import subprocess
import sys
import tempfile
import time
import unittest
import zipfile
from pathlib import Path
from unittest import mock

from server16_py import fifa_session_report as report
from server16_py.fifa_session_report import FifaSessionReport, crash_events, minidump_summary, module_snapshot


def build_minidump(code: int, fault: int, module_base: int, module_size: int, name: str, pid: int) -> bytes:
    """MDMP header + directory (Misc, Exception, ModuleList) + one module name."""
    streams_at = 32
    directory = b""
    body = bytearray()
    offset = streams_at + 3 * 12
    misc = struct.pack("<III", 12, 1, pid)
    # MINIDUMP_EXCEPTION_STREAM: ThreadId, align, MINIDUMP_EXCEPTION (152 bytes), ThreadContext (8).
    exception = struct.pack("<II", 1, 0) + struct.pack("<IIQQ", code, 0, 0, fault)
    exception += b"\0" * (168 - len(exception))
    name_bytes = name.encode("utf-16-le")
    misc_at = offset
    exception_at = misc_at + len(misc)
    modules_at = exception_at + len(exception)
    name_at = modules_at + 4 + 108
    module = struct.pack("<QIIII", module_base, module_size, 0, 0, name_at) + b"\0" * (108 - 24)
    body += misc + exception + struct.pack("<I", 1) + module + struct.pack("<I", len(name_bytes)) + name_bytes
    directory = (struct.pack("<III", 15, len(misc), misc_at)
                 + struct.pack("<III", 6, len(exception), exception_at)
                 + struct.pack("<III", 4, 4 + 108, modules_at))
    header = b"MDMP" + struct.pack("<I", 0xA793) + struct.pack("<II", 3, streams_at) + b"\0" * 16
    return header + directory + bytes(body)


class HelpersTests(unittest.TestCase):
    def test_minidump_summary_names_the_faulting_module(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "fifa16.dmp"
            path.write_bytes(build_minidump(0xC0000005, 0x7FF0_0000_1234, 0x7FF0_0000_0000, 0x10000,
                                            r"E:\Fifa\plugins\Some.asi", 4242))
            summary = minidump_summary(path)
        self.assertEqual(summary["exception_code"], "0xc0000005")
        self.assertEqual(summary["exception"], "access violation")
        self.assertEqual(summary["fault_module"], r"E:\Fifa\plugins\Some.asi")
        self.assertEqual(summary["fault_rva"], "0x1234")
        self.assertEqual(summary["pid"], 4242)

    def test_minidump_summary_rejects_other_files(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "x.dmp"
            path.write_bytes(b"not a dump at all, just text....")
            self.assertEqual(minidump_summary(path), {"format": "not a minidump"})

    def test_module_snapshot_of_this_process(self) -> None:
        names = {m["name"].casefold() for m in module_snapshot(os.getpid())}
        self.assertIn("kernel32.dll", names)
        self.assertIn(Path(sys.executable).name.casefold(), names)

    def test_windows_modules_are_told_apart(self) -> None:
        windir = os.environ.get("SystemRoot", r"C:\Windows")
        self.assertTrue(report.is_windows_module(str(Path(windir) / "System32" / "kernel32.dll")))
        self.assertFalse(report.is_windows_module(r"E:\Fifa\winmm.dll"))

    def test_crash_events_keep_only_fifa(self) -> None:
        output = ("Event[0]:\n  Source: Application Error\n  Description:\nFaulting application name: fifa16.exe\n"
                  "Event[1]:\n  Source: Application Error\n  Description:\nFaulting application name: other.exe\n")
        completed = subprocess.CompletedProcess([], 0, output, "")
        with mock.patch.object(report.subprocess, "run", return_value=completed):
            events = crash_events(time.time() - 60)
        self.assertEqual(len(events), 1)
        self.assertIn("fifa16.exe", events[0])


class SessionReportTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.base = Path(self._tmp.name)
        (self.base / "runtime").mkdir()
        self.server_log = self.base / "runtime" / "server16.log"
        self.server_log.write_text("before the session\n", encoding="utf-8")
        self.messages: list[str] = []
        self.reporter = FifaSessionReport(self.base, "9.9.9", lambda m, e=None: self.messages.append(m),
                                          overlay_log=self.base / "none.log")
        self.game = self.base / "game"
        (self.game / "plugins").mkdir(parents=True)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def spawn(self, seconds: float, code: int) -> subprocess.Popen:
        return subprocess.Popen([sys.executable, "-c", f"import time,sys; time.sleep({seconds}); sys.exit({code})"])

    def finish(self) -> dict:
        self.reporter._watch.thread.join(30)
        self.assertFalse(self.reporter._watch.thread.is_alive())
        zips = list((self.base / "runtime" / "diagnostics").glob("fifa_*_pid*.zip"))
        self.assertEqual(len(zips), 1, self.messages)
        with zipfile.ZipFile(zips[0]) as archive:
            self.names = set(archive.namelist())
            self.files = {name: archive.read(name) for name in self.names}
        return json.loads(self.files["summary.json"])

    def test_crashed_session_zip_has_exit_code_page_modules_logs_and_events(self) -> None:
        process = self.spawn(2.0, 0xC0000005 - (1 << 32))
        with mock.patch.object(report, "crash_events", return_value=["Event[0]: fifa16.exe crashed"]):
            self.reporter.start(process.pid, self.server_log, game_dir=self.game)
            time.sleep(0.5)
            self.reporter.page_seen("KickOffHub")
            with self.server_log.open("a", encoding="utf-8") as handle:
                handle.write("during the session\n")
            (self.game / "plugins" / "Some.log").write_text("plugin says hi\n", encoding="utf-8")
            process.wait(30)
            summary = self.finish()
        self.assertEqual(summary["exit_code"], "0xc0000005")
        self.assertIn("access violation", summary["exit_code_meaning"])
        self.assertEqual(summary["last_page"], "KickOffHub")
        self.assertEqual(summary["status"], "FIFA exited")
        self.assertIn(Path(sys.executable).name.casefold(), {m["name"].casefold() for m in summary["modules"]})
        self.assertEqual(self.files["logs/server16.log"], b"during the session\r\n"
                         if b"\r\n" in self.files["logs/server16.log"] else b"during the session\n")
        self.assertIn("logs/game/plugins/Some.log", self.names)
        self.assertIn("crash_events.txt", self.names)
        self.assertIn(b"Exit code: 0xc0000005", self.files["README.txt"])
        self.assertTrue(any(m.startswith("FIFA session report:") for m in self.messages))

    def test_clean_exit_skips_the_crash_event_wait(self) -> None:
        process = self.spawn(0.5, 0)
        with mock.patch.object(report, "crash_events") as events:
            self.reporter.start(process.pid, self.server_log, game_dir=self.game)
            process.wait(30)
            summary = self.finish()
        events.assert_not_called()
        self.assertEqual(summary["exit_code"], "0x00000000")
        self.assertNotIn("crash_events.txt", self.names)

    def test_server_closing_first_still_writes_the_report(self) -> None:
        process = self.spawn(60, 0)
        try:
            self.reporter.start(process.pid, self.server_log, game_dir=self.game)
            time.sleep(0.5)
            self.reporter.stop()
            summary = self.finish()
        finally:
            process.kill()
            process.wait(30)
        self.assertEqual(summary["status"], "Server 16 closed while FIFA was running")
        self.assertIsNone(summary["exit_code"])

    def test_only_the_newest_reports_are_kept(self) -> None:
        folder = self.base / "runtime" / "diagnostics"
        folder.mkdir()
        for i in range(8):
            old = folder / f"fifa_20260101_00000{i}_pid{i}.zip"
            old.write_bytes(b"x")
            os.utime(old, (1000 + i, 1000 + i))
        process = self.spawn(0.3, 0)
        self.reporter.start(process.pid, self.server_log, game_dir=self.game)
        process.wait(30)
        self.reporter._watch.thread.join(30)
        kept = sorted(p.name for p in folder.glob("fifa_*.zip"))
        self.assertEqual(len(kept), report.KEEP_REPORTS)
        self.assertNotIn("fifa_20260101_000000_pid0.zip", kept)


if __name__ == "__main__":
    unittest.main()
