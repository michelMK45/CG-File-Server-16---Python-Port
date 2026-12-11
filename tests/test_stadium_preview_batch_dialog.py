"""STADIUM BAY "Generate previews" dialog: drives rx3_preview.PreviewBatch (faked here)."""
from __future__ import annotations

import tempfile
import tkinter as tk
import unittest
from pathlib import Path
from unittest import mock

from server16_py.dialogs import StadiumPreviewBatchDialog


def _tk_available() -> bool:
    try:
        root = tk.Tk()
        root.destroy()
        return True
    except tk.TclError:
        return False


class FakeBatch:
    instances: list["FakeBatch"] = []

    def __init__(self, app, stadium_gbd, overwrite=False, names=None) -> None:
        self.stadium_gbd, self.overwrite, self.names = stadium_gbd, overwrite, names
        self.pending: list[dict] = []
        self.cancelled = False
        FakeBatch.instances.append(self)

    def poll(self):
        out, self.pending = self.pending, []
        return out

    def cancel(self):
        self.cancelled = True


@unittest.skipUnless(_tk_available(), "requires a Tk display")
class StadiumPreviewBatchDialogTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.gbd = Path(self._tmp.name) / "StadiumGBD"
        self.gbd.mkdir()
        for name in ("ARG - Boca.zip", "ESP - Racing.rar", "ITA - Olimpico.zip"):
            (self.gbd / name).write_bytes(b"x")
        (self.gbd / "ESP - Café").mkdir()
        previews = self.gbd / "render" / "thumbnail" / "stadium"
        previews.mkdir(parents=True)
        (previews / "ESP - Racing.png").write_bytes(b"x")   # an author's preview
        self.root = tk.Tk()
        self.root.withdraw()
        self.addCleanup(self.root.destroy)
        self.root.tr = lambda key, **kwargs: f"{key} {kwargs}" if kwargs else key
        self.logs: list[str] = []
        self.root.log = self.logs.append
        self.finished: list[bool] = []
        FakeBatch.instances = []
        patcher = mock.patch("server16_py.rx3_preview.PreviewBatch", FakeBatch)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.dialog = StadiumPreviewBatchDialog(self.root, self.gbd, on_finished=lambda: self.finished.append(True))
        self.addCleanup(lambda: self.dialog.winfo_exists() and self.dialog.destroy())

    def test_not_modal_so_the_server_stays_usable(self) -> None:
        self.assertEqual(self.dialog.grab_status(), None)

    def test_progress_bar_uses_the_app_accent_style(self) -> None:
        self.assertEqual(str(self.dialog.progress_bar.cget("style")), "Accent.Horizontal.TProgressbar")

    def _rows(self) -> list[tuple[str, tuple]]:
        tree = self.dialog.tree
        return [(tree.item(i, "text"), tuple(tree.item(i, "values"))) for i in tree.get_children()]

    def test_list_ticks_the_stadiums_without_a_preview(self) -> None:
        rows = self._rows()
        self.assertEqual(len(rows), 4)
        texts = {text.split("  ", 1)[1]: (text[0], values) for text, values in rows}
        self.assertEqual(texts["ESP - Racing"], ("\u2610", ("dialog.stadium_previews.has_preview",)))
        self.assertEqual(texts["ARG - Boca"][0], "\u2611")
        self.assertEqual(texts["ESP - Café"][0], "\u2611")
        self.assertFalse(self.dialog.select_all_var.get())
        self.assertIn("'checked': 3, 'total': 4", self.dialog.count_var.get())

    def test_search_and_select_all_work_on_the_shown_rows(self) -> None:
        self.dialog.search_var.set("esp")
        self.assertEqual(len(self._rows()), 2)
        self.dialog.select_all_var.set(True)
        self.dialog._on_select_all()
        self.assertIn("ESP - Racing", self.dialog.checked)
        self.dialog.select_all_var.set(False)
        self.dialog._on_select_all()
        self.assertEqual(self.dialog.checked, {"ARG - Boca", "ITA - Olimpico"})   # hidden rows untouched
        self.dialog.search_var.set("")
        self.assertEqual(len(self._rows()), 4)

    def test_clicking_a_row_toggles_it(self) -> None:
        first = self.dialog.tree.get_children()[0]
        name = self.dialog._visible[0]
        was = name in self.dialog.checked
        self.dialog._toggle(first)
        self.assertEqual(name in self.dialog.checked, not was)
        self.assertTrue(self.dialog.tree.item(first, "text").startswith("\u2610" if was else "\u2611"))

    def test_only_ticked_stadiums_are_sent(self) -> None:
        self.dialog.checked = {"ITA - Olimpico", "ESP - Racing"}
        self.dialog._start()
        self.assertEqual(FakeBatch.instances[-1].names, ["ESP - Racing", "ITA - Olimpico"])

    def test_nothing_ticked(self) -> None:
        self.dialog.checked = set()
        self.dialog._start()
        self.assertEqual(FakeBatch.instances, [])
        self.assertEqual(self.dialog.status_var.get(), "dialog.stadium_previews.none_selected")

    def test_run_shows_progress_and_summary(self) -> None:
        self.dialog.overwrite_var.set(True)
        self.dialog._start()
        batch = FakeBatch.instances[-1]
        self.assertTrue(batch.overwrite)
        self.assertEqual(str(self.dialog.select_all_check.cget("state")), "disabled")
        self.assertEqual(str(self.dialog.start_button.cget("state")), "disabled")
        batch.pending = [{"t": "start", "total": 4},
                         {"t": "progress", "i": 1, "total": 4, "name": "A", "status": "ok"},
                         {"t": "progress", "i": 2, "total": 4, "name": "B", "status": "skip"}]
        self.dialog._poll()
        self.assertAlmostEqual(self.dialog.progress_var.get(), 50.0)
        self.assertIn("'name': 'B'", self.dialog.status_var.get())
        batch.pending = [{"t": "progress", "i": 3, "total": 4, "name": "C", "status": "error", "error": "no model"},
                         {"t": "progress", "i": 4, "total": 4, "name": "D", "status": "ok"},
                         {"t": "done"}, {"t": "exit", "code": 0}]
        self.dialog._poll()
        status = self.dialog.status_var.get()
        self.assertIn("'made': 2, 'skipped': 1, 'failed': 1", status)
        self.assertIn("'names': 'C'", status)
        self.assertEqual(self.finished, [True])
        self.assertEqual(str(self.dialog.start_button.cget("state")), "normal")
        self.assertTrue(any("C: no model" in line for line in self.logs))

    def test_wrong_format_packs_are_named_apart_from_failures(self) -> None:
        self.dialog._start()
        batch = FakeBatch.instances[-1]
        batch.pending = [{"t": "progress", "i": 1, "total": 2, "name": "YEM - Al Thawra", "status": "error",
                          "reason": "format", "error": "no model .rx3 inside YEM - Al Thawra.rar"},
                         {"t": "progress", "i": 2, "total": 2, "name": "B", "status": "error", "error": "CRC"},
                         {"t": "exit", "code": 0}]
        self.dialog._poll()
        status = self.dialog.status_var.get()
        self.assertIn("dialog.stadium_previews.bad_format {'names': 'YEM - Al Thawra'}", status)
        self.assertIn("dialog.stadium_previews.failed_list {'names': 'B'}", status)

    def test_stop_and_close_cancel_the_run(self) -> None:
        self.dialog._start()
        batch = FakeBatch.instances[-1]
        batch.pending = [{"t": "progress", "i": 1, "total": 9, "name": "A", "status": "ok"}]
        self.dialog._stop()
        self.assertTrue(batch.cancelled)
        self.assertTrue(self.dialog.status_var.get().startswith("dialog.stadium_previews.stopped"))
        self.assertIn("'made': 1", self.dialog.status_var.get())
        self.dialog._start()
        second = FakeBatch.instances[-1]
        self.dialog._close()
        self.assertTrue(second.cancelled)
        self.assertFalse(self.dialog.winfo_exists())

    def test_missing_folder(self) -> None:
        self.dialog.stadium_gbd = self.gbd / "missing"
        self.dialog._start()
        self.assertEqual(FakeBatch.instances, [])
        self.assertIn("no_folder", self.dialog.status_var.get())


if __name__ == "__main__":
    unittest.main()
