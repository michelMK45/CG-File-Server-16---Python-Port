from __future__ import annotations

import json
import tempfile
import tkinter as tk
import unittest
from pathlib import Path
from types import SimpleNamespace

from server16_py.dialogs import StadiumDialog

REPO = Path(__file__).resolve().parents[1]
EN = json.loads((REPO / "server16_py" / "locales" / "en.json").read_text(encoding="utf-8"))


def _tk_available() -> bool:
    try:
        root = tk.Tk()
        root.destroy()
        return True
    except tk.TclError:
        return False


_TK_AVAILABLE = _tk_available()

NAMES = ["SPA - Camp Nou", "ESP - Bernabeu", "HOL - Kuip", "NED - Arena", "Anfield"]


@unittest.skipUnless(_TK_AVAILABLE, "requires a Tk display")
class StadiumDialogCountryTests(unittest.TestCase):
    """The Assign Stadium dialog groups its country filter by full country
    name (legacy spellings merged) and searches with the shared catalog."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.exedir = Path(self._tmp.name)
        for name in NAMES:
            (self.exedir / "StadiumGBD" / name).mkdir(parents=True)

        self.root = tk.Tk()
        self.root.withdraw()
        self.addCleanup(self.root.destroy)
        self.addCleanup(self.root.update_idletasks)
        for name, value in dict(
            bg="#000000", panel="#333333", panel_alt="#444444", card="#111111", card_soft="#222222",
            fg="#ffffff", muted="#888888", accent="#00ff00", gold="#ffff00",
        ).items():
            setattr(self.root, name, value)

        def tr(key: str, **kwargs) -> str:
            text = EN.get(key, key)
            return text.format(**kwargs) if kwargs else text

        self.root.tr = tr
        self.root.settings_ini = SimpleNamespace()
        self.root.stadium_runtime = SimpleNamespace()
        self.root._add_tooltip = lambda *_args: None
        self.dialog = StadiumDialog(self.root, self.exedir)
        self.addCleanup(lambda: self.dialog.winfo_exists() and self.dialog.destroy())

    def listed(self) -> list[str]:
        return list(self.dialog.stadiums.get(0, "end"))

    def test_country_values_are_full_names_with_aliases_merged(self) -> None:
        all_label = EN["dialog.stadium.all_countries"]
        self.assertEqual(list(self.dialog.country_group_combo.cget("values")),
                         [f"{all_label} (5)", "Netherlands (2)", "Spain (2)", "Other (1)"])

    def test_picking_a_country_lists_its_real_names(self) -> None:
        self.dialog.country_group_var.set("Spain (2)")
        self.dialog._on_country_group_changed()
        self.assertEqual(self.listed(), ["ESP - Bernabeu", "SPA - Camp Nou"])

    def test_search_tolerates_a_typo(self) -> None:
        self.dialog.search_var.set("bernabeo")
        self.dialog._on_search_changed()
        self.assertEqual(self.listed(), ["ESP - Bernabeu"])

    def test_search_by_country_name(self) -> None:
        self.dialog.search_var.set("netherlands")
        self.dialog._on_search_changed()
        self.assertEqual(self.listed(), ["NED - Arena", "HOL - Kuip"])

    def test_all_keeps_none_first_when_not_searching(self) -> None:
        self.assertEqual(self.listed()[0], "None")
        self.assertEqual(sorted(self.listed()[1:]), sorted(NAMES))


if __name__ == "__main__":
    unittest.main()
