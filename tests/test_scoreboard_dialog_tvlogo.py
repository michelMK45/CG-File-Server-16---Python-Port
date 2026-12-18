from __future__ import annotations

import tempfile
import tkinter as tk
import unittest
from pathlib import Path

from server16_py.dialogs import ScoreboardDialog


class _FakeApp:
    """What ScoreboardDialog reads from the app; like the real one, it parents
    dialogs to a separate window (`_window()`), so the dialog's Tk master is
    NOT the app -- the resolver must be found through `dialog.app`."""

    def __init__(self, root: tk.Tk, preview: Path) -> None:
        self.root = root
        self.preview = preview
        self.calls: list[str] = []

    def _window(self) -> tk.Tk:
        return self.root

    def tr(self, key: str, **kwargs) -> str:
        return key

    def _resolve_tvlogo_pack_preview(self, name: str) -> Path:
        self.calls.append(name)
        return self.preview

    def _resolve_scoreboard_pack_preview(self, name: str) -> Path:
        self.calls.append(f"sb:{name}")
        return self.preview


class ScoreboardDialogTvLogoPreviewTests(unittest.TestCase):
    def setUp(self) -> None:
        try:
            self.root = tk.Tk()
        except tk.TclError as exc:  # pragma: no cover - no display / broken Tcl
            self.skipTest(f"Tk unavailable: {exc}")
        self.root.withdraw()
        self.addCleanup(self.root.destroy)
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        tmp = Path(self._tmp.name)
        (tmp / "TVLogoGBD" / "BT SPORTS").mkdir(parents=True)
        (tmp / "ScoreBoardGBD" / "UEFA").mkdir(parents=True)
        self.preview = tmp / "logo.png"
        from PIL import Image
        Image.new("RGBA", (64, 16), (255, 255, 255, 255)).save(self.preview)
        self.app = _FakeApp(self.root, self.preview)
        self.dialog = ScoreboardDialog(self.app, tmp)
        self.addCleanup(lambda: self.dialog.winfo_exists() and self.dialog.destroy())

    def test_default_previews_are_shown_on_open(self) -> None:
        self.assertEqual(self.app.calls, ["default", "sb:default"])
        self.assertIn("tvlogo", self.dialog._preview_images)
        self.assertIn("scoreboard", self.dialog._preview_images)

    def test_selecting_a_scoreboard_uses_the_app_resolver(self) -> None:
        names = self.dialog._sb_list.get(0, "end")
        self.dialog._sb_list.selection_clear(0, "end")
        self.dialog._sb_list.selection_set(names.index("UEFA"))
        self.dialog._on_sb_select()
        self.assertEqual(self.app.calls[-1], "sb:UEFA")

    def test_selecting_a_pack_uses_the_app_resolver(self) -> None:
        names = self.dialog._tvlogo_list.get(0, "end")
        index = names.index("BT SPORTS")
        self.dialog._tvlogo_list.selection_clear(0, "end")
        self.dialog._tvlogo_list.selection_set(index)
        self.dialog._on_tvlogo_select()
        self.assertEqual(self.app.calls[-1], "BT SPORTS")
        self.assertIn("tvlogo", self.dialog._preview_images)


if __name__ == "__main__":
    unittest.main()
