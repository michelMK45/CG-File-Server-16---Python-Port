"""bh_index (read-only BH check) and its app glue (app_bh_check)."""

from __future__ import annotations

import queue
import struct
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from server16_py.app_bh_check import BhCheckMixin
from server16_py.bh_index import BhIndex, bh_hash, read_bh_hashes, read_big_names, slot_predicate

CAMS = "data/bcdata/camera/bcstadiumcams_176.dat"


def write_big(path: Path, names: list[str]) -> None:
    directory = b"".join(struct.pack(">II", 0, 1) + n.encode("ascii") + b"\0" for n in names)
    end = 16 + len(directory)
    path.write_bytes(b"BIG4" + struct.pack("<I", end) + struct.pack(">II", len(names), end) + directory)


def write_bh(path: Path, names: list[str], released: set[str] = frozenset(), count: int | None = None) -> None:
    count = len(names) if count is None else count
    total = 16 + 20 * count + 20
    body = b"".join(struct.pack(">IIIQ", 0, 1, 0, 0 if n in released else bh_hash(n)) for n in names[:count])
    path.write_bytes(b"ViV4" + struct.pack("<I", total) + struct.pack(">II", count, total) + body + b"\0" * 20)


class BhFormatTests(unittest.TestCase):
    def test_hash_matches_a_real_fifa_entry(self) -> None:
        # data_front_end.bh of the FIP test install, 2026-12-10.
        self.assertEqual(bh_hash(CAMS), 0x83E2E3A60BC8CD38)
        self.assertEqual(bh_hash(CAMS.upper().replace("/", "\\")), 0x83E2E3A60BC8CD38)

    def test_reads_names_and_hashes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            big, bh = Path(tmp) / "a.big", Path(tmp) / "a.bh"
            write_big(big, ["data/x.rx3", CAMS])
            write_bh(bh, ["data/x.rx3", CAMS], released={CAMS})
            self.assertEqual(read_big_names(big), ["data/x.rx3", CAMS])
            self.assertEqual(read_bh_hashes(bh, 2), [bh_hash("data/x.rx3"), 0])
            with self.assertRaises(ValueError):
                read_bh_hashes(bh, 3)


class BhIndexTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.game = Path(self._tmp.name)
        self.names = [CAMS, "data/bcdata/camera/bcstadiumcams_261.dat",
                      "data/sceneassets/stadium/stadium_176.rx3", "data/ui/artassets/stadium/stadium_176_0.big",
                      "data/released_gone.rx3"]
        write_big(self.game / "data_front_end.big", self.names)
        write_bh(self.game / "data_front_end.bh", self.names,
                 released={"data/sceneassets/stadium/stadium_176.rx3", "data/released_gone.rx3"})
        for name in (CAMS, "data/sceneassets/stadium/stadium_176.rx3", "data/ui/artassets/stadium/stadium_176_0.big"):
            self.loose(name)
        self.index = BhIndex(self.game)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def loose(self, name: str) -> None:
        path = self.game / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"x")

    def test_scan_finds_shadowed_and_released_missing(self) -> None:
        report = self.index.scan()
        self.assertEqual(report.archives, 1)
        self.assertEqual(report.entries, 5)
        self.assertEqual(sorted(n for _a, n in report.shadowed),
                         [CAMS, "data/ui/artassets/stadium/stadium_176_0.big"])
        self.assertEqual(report.released_missing, [("data_front_end.big", "data/released_gone.rx3")])
        self.assertTrue(report.needs_regen)
        self.assertIn("2 loose file(s) not in use", report.summary())
        self.assertIn(CAMS, report.summary())

    def test_slot_check_only_looks_at_that_slots_scene_files(self) -> None:
        self.assertEqual(self.index.shadowed_among(slot_predicate("176")), [("data_front_end.big", CAMS)])
        self.assertEqual(self.index.shadowed_among(slot_predicate("261")), [])

    def test_lookup(self) -> None:
        self.index.refresh()
        self.assertEqual(self.index.lookup(CAMS), ("data_front_end.big", False))
        self.assertEqual(self.index.lookup("DATA\\sceneassets\\stadium\\stadium_176.rx3"), ("data_front_end.big", True))
        self.assertIsNone(self.index.lookup("data/only_loose.rx3"))

    def test_stale_indexes_are_reported_not_trusted(self) -> None:
        write_bh(self.game / "data_front_end.bh", self.names, count=3)
        report = self.index.scan()
        self.assertEqual(report.archives, 0)
        self.assertTrue(report.stale and "3 entries for a BIG with 5" in report.stale[0])
        self.assertTrue(report.needs_regen)

    def test_index_from_another_big_is_stale(self) -> None:
        write_bh(self.game / "data_front_end.bh", list(reversed(self.names)))
        report = self.index.scan()
        self.assertIn("do not match", report.stale[0])

    def test_missing_bh_is_stale(self) -> None:
        (self.game / "data_front_end.bh").unlink()
        self.assertIn("missing", self.index.scan().stale[0])

    def test_regenerated_index_is_reloaded(self) -> None:
        self.assertTrue(self.index.scan().shadowed)
        time.sleep(0.01)
        write_bh(self.game / "data_front_end.bh", self.names,
                 released={CAMS, "data/sceneassets/stadium/stadium_176.rx3",
                           "data/ui/artassets/stadium/stadium_176_0.big"})
        report = self.index.scan()
        self.assertEqual(report.shadowed, [])
        self.assertFalse(report.needs_regen)


class FakeApp(BhCheckMixin):
    def __init__(self, game: Path) -> None:
        self.fifaEXE = str(game / "fifa16.exe")
        self.exedir = game
        self._worker_queue: queue.Queue = queue.Queue()
        self.logged: list[str] = []
        self.statuses: list[tuple] = []

    def log_from_any_thread(self, message, error=None) -> None:
        self.logged.append(message)

    def log(self, message, error=None) -> None:
        self.logged.append(message)

    def tr(self, key, **kwargs) -> str:
        return key + (f":{kwargs['count']}" if "count" in kwargs else "")

    def _set_setup_status(self, key, ok, text) -> None:
        self.statuses.append((key, ok, text))


class BhCheckMixinTests(BhIndexTests):
    def test_slot_check_logs_and_flags_the_setup_row(self) -> None:
        app = FakeApp(self.game)
        app.check_bh_after_slot_install("176")
        self.assertTrue(any("ignored by FIFA" in m and CAMS in m for m in app.logged))
        kind, callback = app._worker_queue.get_nowait()
        self.assertEqual(kind, "call")
        callback()
        self.assertEqual(app.statuses[-1], ("bh_index", None, "setup.status.bh_unchecked"))
        app._bh_report = app._bh_index.scan()
        app._refresh_bh_row()
        self.assertEqual(app.statuses[-1], ("bh_index", False, "setup.status.bh_shadowed:2"))

    def test_clean_slot_check_logs_nothing(self) -> None:
        app = FakeApp(self.game)
        app.check_bh_after_slot_install("261")
        self.assertEqual(app.logged, [])

    def test_row_states(self) -> None:
        app = FakeApp(self.game)
        app._refresh_bh_status(app._set_setup_status)
        self.assertEqual(app.statuses[-1][2], "setup.status.bh_unchecked")
        app._bh_check_running = True
        app._refresh_bh_status(app._set_setup_status)
        self.assertEqual(app.statuses[-1][2], "setup.status.bh_checking")
        app._bh_check_running = False
        write_bh(self.game / "data_front_end.bh", self.names,
                 released={CAMS, "data/sceneassets/stadium/stadium_176.rx3",
                           "data/ui/artassets/stadium/stadium_176_0.big"})
        app._bh_report = app._bh_index_for_game().scan()
        app._refresh_bh_status(app._set_setup_status)
        self.assertEqual(app.statuses[-1], ("bh_index", True, "setup.status.bh_ok"))
        app.fifaEXE = "default"
        app._refresh_bh_status(app._set_setup_status)
        self.assertEqual(app.statuses[-1][2], "setup.status.not_applicable")

    def test_a_check_asked_for_while_one_runs_is_done_after_it(self) -> None:
        # Refresh pressed during Regen BH must not swallow the check after it
        app = FakeApp(self.game)
        reports = []
        app.after = lambda _ms, func: reports.append(func)
        with mock.patch("server16_py.app_bh_check.threading.Thread") as thread:
            thread.side_effect = lambda target, **_kw: SimpleNamespace(start=target)
            app._start_bh_check("Refresh")
            app._start_bh_check("after Regen BH")
            self.assertEqual(len(reports), 1)
            reports.pop()()
            self.assertEqual(len(reports), 1)
            reports.pop()()
        self.assertEqual((reports, app._bh_check_running), ([], False))
        self.assertTrue(any("[after Regen BH]" in str(line) for line in app.logged))

    def test_full_check_runs_on_a_worker_and_reports_on_the_tk_thread(self) -> None:
        app = FakeApp(self.game)
        pending = []
        app.after = lambda _ms, fn: pending.append(fn)
        with mock.patch("server16_py.app_bh_check.threading.Thread") as thread:
            thread.return_value.start.side_effect = lambda: thread.call_args.kwargs["target"]()
            app._start_bh_check("test")
        while pending:
            pending.pop(0)()
        self.assertFalse(app._bh_check_running)
        self.assertTrue(any(m.startswith("BH check: 1 archive(s)") and m.endswith("[test]") for m in app.logged))
        self.assertTrue(any("until Regen BH" in m for m in app.logged))
        self.assertEqual(app.statuses[-1], ("bh_index", False, "setup.status.bh_shadowed:2"))


if __name__ == "__main__":
    unittest.main()
