from __future__ import annotations

import sys
import tempfile
import tkinter as tk
import unittest
from pathlib import Path
from unittest import mock

from server16_py import app_logging
from server16_py.app_logging import LogMixin


class FakeLoggerApp(LogMixin):
    """Minimal host for LogMixin.log(), matching the pattern used elsewhere
    in this test suite for mixin classes that expect to live on Server16App."""

    def __init__(self, log_path: Path) -> None:
        self.log_path = log_path
        self.log_widget = None


class LogExcInfoContractTests(unittest.TestCase):
    """LogMixin.log()'s `exc_info` parameter only ever accepts None or a real
    sys.exc_info()-shaped 3-tuple -- it is passed straight to
    traceback.format_exception(*exc_info). Every call site in this codebase
    must use `exc_info=sys.exc_info()`, never the bare `exc_info=True` that
    Python's stdlib `logging` module accepts as a "capture the current
    exception" shortcut; `log()` does not implement that shortcut. Passing
    `True` used to raise `TypeError: traceback.format_exception() argument
    after * must be an iterable, not bool` from INSIDE the except block that
    was trying to log the original failure -- confirmed live 2026-09-27 in a
    user-supplied runtime/server16.log, where it fired from
    substitution_runtime.py's poll tick and masked the real read failure
    behind a second, unrelated exception. Found to also affect six call
    sites in app.py's apply_all_runtime() (Ball/Referee/Wipe/Scoreboard/
    Movie/Adboard runtime error handlers) -- the higher-risk set, since that
    method runs at the start of every single match, not just occasionally
    during a substitution.
    """

    def test_log_accepts_a_real_exc_info_tuple(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            app = FakeLoggerApp(Path(tmp) / "test.log")
            try:
                raise RuntimeError("boom")
            except RuntimeError as exc:
                # Must not raise -- this is exactly how every fixed call site
                # in server16_py now calls log().
                app.log("Something failed", exc, exc_info=sys.exc_info())
            self.assertIn("Something failed: boom", app.log_path.read_text(encoding="utf-8"))

    def test_no_source_file_passes_the_bare_exc_info_true_shortcut(self) -> None:
        # Regression guard for the whole class of bug, not just the two
        # files fixed live: LogMixin.log() has no support for a bare `True`
        # (unlike stdlib logging), so any future call site written that way
        # would carry the exact same latent crash. Cheaper to catch here than
        # to wait for it to fire in a live session again.
        repo_root = Path(__file__).resolve().parent.parent
        offenders = []
        for path in (repo_root / "server16_py").rglob("*.py"):
            text = path.read_text(encoding="utf-8")
            if "exc_info=True" in text:
                offenders.append(str(path.relative_to(repo_root)))
        self.assertEqual(offenders, [])


class LogBoundsTests(unittest.TestCase):
    """server16.log and the Log tab stay bounded; the file keeps the session
    header and the newest lines, the Log tab the newest lines."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.app = FakeLoggerApp(Path(self._tmp.name) / "server16.log")
        self.app.log_path.write_text("Mapped executable: x\n", encoding="utf-8")
        self.app._runtime_log_header = "Mapped executable: x\n"

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_file_over_the_limit_keeps_header_marker_and_newest_lines(self) -> None:
        with mock.patch.object(app_logging, "LOG_FILE_MAX_BYTES", 4000), \
                mock.patch.object(app_logging, "LOG_FILE_KEEP_BYTES", 1000):
            for i in range(200):
                self.app.log(f"line {i:04d} " + "x" * 20)
        text = self.app.log_path.read_text(encoding="utf-8")
        lines = text.splitlines()
        self.assertEqual(lines[0], "Mapped executable: x")
        self.assertIn("Log trimmed: oldest", text)
        self.assertTrue(lines[-1].endswith("line 0199 " + "x" * 20))
        self.assertNotIn("line 0000", text)
        self.assertLess(self.app.log_path.stat().st_size, 4000 + 200)
        # Every kept line is whole (the cut lands on a line start).
        for line in lines[2:]:
            self.assertRegex(line, r"^\[\d{4}-\d\d-\d\d \d\d:\d\d:\d\d\] line \d{4} x{20}$")

    def test_file_under_the_limit_is_untouched(self) -> None:
        for i in range(50):
            self.app.log(f"line {i}")
        text = self.app.log_path.read_text(encoding="utf-8")
        self.assertNotIn("Log trimmed", text)
        self.assertIn("line 0", text)

    def test_log_tab_keeps_only_the_newest_lines(self) -> None:
        try:
            root = tk.Tk()
        except tk.TclError as exc:
            self.skipTest(f"no Tk: {exc}")
        try:
            widget = tk.Text(root)
            self.app.log_widget = widget
            self.app._log_filter_pointer_trace = False
            self.app._log_filter_discord_rpc = False
            self.app._log_autofollow = True
            with mock.patch.object(app_logging, "LOG_WIDGET_MAX_LINES", 100), \
                    mock.patch.object(app_logging, "LOG_WIDGET_TRIM_SLACK", 20):
                for i in range(300):
                    self.app.log(f"entry {i}")
            lines = widget.get("1.0", "end-1c").splitlines()
            self.assertLessEqual(len(lines), 120)
            self.assertGreaterEqual(len(lines), 100)
            self.assertTrue(lines[-1].endswith("entry 299"))
            # The file still has everything.
            self.assertIn("entry 0\n", self.app.log_path.read_text(encoding="utf-8"))
        finally:
            root.destroy()


if __name__ == "__main__":
    unittest.main()
