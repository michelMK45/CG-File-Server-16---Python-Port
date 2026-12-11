from __future__ import annotations

import json
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace

from server16_py.app_overlay import OverlayMixin
from server16_py.assignment_runtime import AssignmentRuntime
from server16_py.ini_file import SessionIniFile
from server16_py.stadium_runtime import StadiumRuntime

REPO = Path(__file__).resolve().parents[1]
EN = json.loads((REPO / "server16_py" / "locales" / "en.json").read_text(encoding="utf-8"))

STADIUMS = ["ARG - La Bombonera - Boca Juniors", "ARG - Monumental", "BRA - Maracana", "Anfield"]


class FakeInjector:
    def __init__(self) -> None:
        self.header = ""
        self.browser: list = []          # every set_stadium_browser() argument, in order
        self.content: list = []          # (items, thumbs) of every set_menu_content()
        self.preview_paths: list[str] = []
        self.events: list[tuple[int, int, int]] = []

    def set_menu_loading(self, _value) -> None:
        pass

    def set_list_header(self, header: str) -> None:
        self.header = header

    def set_menu_content(self, items, _sel, _scroll, thumb_paths=None, **_kwargs) -> None:
        self.content.append((list(items), list(thumb_paths) if thumb_paths is not None else None))

    def set_window_info(self, *_args) -> None:
        pass

    def set_dashboard_content(self, _items) -> None:
        pass

    def set_match_score_time(self, *_args) -> None:
        pass

    def set_preview_image(self, path: str) -> None:
        self.preview_paths.append(path)

    def set_stadium_browser(self, state) -> None:
        self.browser.append(state)

    def get_menu_event(self):
        return self.events[-1] if self.events else (0, 0, 0)

    def push_menu_event(self, _value) -> None:
        pass

    def set_menu_state(self, *_args) -> None:
        pass


class FakeOverlayApp(OverlayMixin):
    """Real OverlayMixin list/wizard code on a minimal host."""

    def __init__(self, exedir: Path, ini_path: Path, team_names: dict[str, str] | None = None) -> None:
        self.exedir = exedir
        self.targetpath = exedir / "StadiumGBD"
        self.settings_ini = SessionIniFile(ini_path)
        self.assignment_runtime = AssignmentRuntime(self)
        self.assignment_runtime.refresh_context_for_assignment = lambda: None
        self.stadium_runtime = SimpleNamespace(
            _parse_stadium_entries=StadiumRuntime._parse_stadium_entries,
            _read_goalpost_override_names=StadiumRuntime._read_goalpost_override_names,
        )
        self.team_db = SimpleNamespace(team_cache=dict(team_names or {})) if team_names is not None else None
        self.localization = SimpleNamespace(language="en")
        self.preview_requests: list[str] = []

        self._d3d_injector = FakeInjector()
        self._d3d_menu_visible = True
        self.movie_preview_runtime = SimpleNamespace(stop=lambda: None)
        self.overlay_performance_mode_var = SimpleNamespace(get=lambda: False)
        self.labels: dict = {}
        self.info_labels: dict = {}

        self._overlay_tab_names = ["scoreboards", "stadiums", "movies", "tvlogos", "kits"]
        self._overlay_tab_index = 1
        self._overlay_scope_phase = False
        self._overlay_selected_scope = "0"
        self._overlay_stadium_group = None
        self._overlay_stadium_query = ""
        self._overlay_osk_open = False
        self._overlay_osk_focus = 10
        self._overlay_stadium_names: list[str] = []
        self._overlay_stadium_catalog_cache = None
        self._overlay_chip_window_base = 0
        self._overlay_stadium_thumb_cache: dict[str, str] = {}
        self._overlay_visible_rows = 20
        self._overlay_selected_index = 0
        self._overlay_scroll_offset = 0
        self._overlay_items: list[str] = []
        self._overlay_item_count = 0
        self._overlay_window_base = 0
        self._overlay_list_header = ""
        self._overlay_kit_preview_cache: dict[str, str] = {}
        self._overlay_kit_preview_pending: set[str] = set()
        self._overlay_goalpost_render_lock = threading.Lock()
        self._stadium_picker_pending = False
        self._stadium_picker_resolved = False
        self._stadium_picker_chosen = None
        self._stadium_picker_signature = None
        self._kickoff_generation = 1
        self.HID = "456"
        self.AID = "10"
        self.TOURNAME = "1"
        self.TOURROUNDID = "2"
        self._clear_overlay_wizard_state()

    def tr(self, key: str, **kwargs) -> str:
        text = EN.get(key, key)
        return text.format(**kwargs) if kwargs else text

    def log(self, *_args, **_kwargs) -> None:
        pass

    def _resolve_stadium_preview_path_or_default(self, name: str):
        self.preview_requests.append(name)
        return Path(f"{name}.png")

    def _uninstall_mouse_wheel_hook(self) -> None:
        pass

    def _uninstall_keyboard_hook(self) -> None:
        pass

    def _publish_overlay_menu_state(self) -> None:
        pass

    @property
    def inj(self) -> FakeInjector:
        return self._d3d_injector

    def last_browser(self):
        return self.inj.browser[-1] if self.inj.browser else None


class StadiumBrowserListTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        root = Path(self._tmp.name)
        self.exedir = root / "fifa"
        for name in STADIUMS:
            folder = self.exedir / "StadiumGBD" / name
            folder.mkdir(parents=True)
            (folder / "model.rx3").write_bytes(b"rx3")
        self.ini_path = root / "settings.ini"
        self.app = FakeOverlayApp(self.exedir, self.ini_path)
        self.app._update_menu_content()

    def test_rows_are_titles_and_names_are_real(self) -> None:
        self.assertEqual(self.app._overlay_items,
                         ["La Bombonera - Boca Juniors", "Monumental", "Maracana", "Anfield"])
        self.assertEqual(self.app._overlay_stadium_names, STADIUMS)

    def test_row_shows_the_club_when_known(self) -> None:
        app = FakeOverlayApp(self.exedir, self.ini_path, team_names={"1": "Boca Juniors"})
        app._update_menu_content()
        self.assertEqual(app._overlay_items[0], "La Bombonera - Boca Juniors · Boca Juniors")

    def test_filtered_pick_starts_wizard_with_real_name(self) -> None:
        self.app._set_stadium_query("maracana")
        self.assertEqual(self.app._overlay_items, ["Maracana"])
        self.app._overlay_selected_index = 0
        self.app._activate_overlay_selected_item("test")
        self.assertEqual(self.app._overlay_wizard_stadium, "BRA - Maracana")
        self.assertEqual(self.app._overlay_wizard_phase, "police")

    def test_preview_uses_real_name_of_filtered_row(self) -> None:
        self.app._set_stadium_query("maracana")
        self.assertEqual(self.app.inj.preview_paths[-1], "BRA - Maracana.png")
        items, thumbs = self.app.inj.content[-1]
        self.assertEqual(items, ["Maracana"])
        self.assertEqual(thumbs, ["BRA - Maracana.png"])

    def test_cycle_country(self) -> None:
        seen = []
        for _ in range(4):
            self.app._overlay_selected_index = 1
            self.app._cycle_stadium_country(1)
            seen.append(self.app._overlay_stadium_group)
            self.assertEqual(self.app._overlay_selected_index, 0)
        # Argentina, Brazil, Other, then back to All.
        self.assertEqual(seen, ["ARG", "BRA", "", None])
        self.app._cycle_stadium_country(-1)
        self.assertEqual(self.app._overlay_stadium_group, "")
        self.assertEqual(self.app._overlay_stadium_names, ["Anfield"])

    def test_no_match_gives_empty_list_and_activate_is_noop(self) -> None:
        self.app._set_stadium_query("zzzz")
        self.assertEqual(self.app._overlay_items, [])
        self.app._activate_overlay_selected_item("test")
        self.assertIsNone(self.app._overlay_wizard_phase)
        self.assertEqual(self.app.last_browser().count_text, "0 of 4 stadiums")

    def test_query_is_capped(self) -> None:
        self.app._set_stadium_query("x" * 60)
        self.assertEqual(len(self.app._overlay_stadium_query), 40)

    def test_browser_published_on_list_step(self) -> None:
        state = self.app.last_browser()
        self.assertIsNotNone(state)
        self.assertEqual(state.count_text, "4 of 4 stadiums")
        self.assertEqual(state.placeholder, EN["overlay.stadiums.search_placeholder"])
        self.assertEqual([label for label, _flag in state.chips],
                         ["All (4)", "Argentina (2)", "Brazil (1)", "Other (1)"])
        self.assertTrue(state.chips[1][1].endswith("ar.png"))
        self.assertEqual(state.selected_slot, 0)
        self.assertEqual(len(state.key_labels), 42)
        self.assertEqual(state.key_labels[10], "Q")
        self.assertEqual(state.key_labels[41], EN["overlay.osk.done"])

    def test_browser_hidden_off_the_list_step(self) -> None:
        self.app._overlay_selected_index = 0
        self.app._activate_overlay_selected_item("test")   # into the wizard
        self.assertIsNone(self.app.last_browser())
        self.app._wizard_back()
        self.assertIsNotNone(self.app.last_browser())
        self.app._overlay_scope_phase = True
        self.app._update_menu_content()
        self.assertIsNone(self.app.last_browser())
        self.app._overlay_scope_phase = False
        self.app._overlay_tab_index = 2
        self.app._update_menu_content()
        self.assertIsNone(self.app.last_browser())

    def test_filter_survives_a_trip_through_the_wizard(self) -> None:
        self.app._set_stadium_query("monumental")
        self.app._overlay_selected_index = 0
        self.app._activate_overlay_selected_item("test")
        self.app._wizard_back()
        self.assertEqual(self.app._overlay_items, ["Monumental"])

    def test_header_has_no_filter_suffix(self) -> None:
        self.app._cycle_stadium_country(1)
        self.assertNotIn("Filter", self.app.inj.header)

    def test_clear_resets_query_and_country(self) -> None:
        self.app._set_stadium_query("mara")
        self.app._cycle_stadium_country(1)
        self.app._clear_stadium_browser()
        self.assertEqual((self.app._overlay_stadium_query, self.app._overlay_stadium_group), ("", None))
        self.assertEqual(len(self.app._overlay_items), 4)


class ChipWindowTests(unittest.TestCase):
    def test_chip_window_keeps_selected_visible(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            exedir = Path(tmp) / "fifa"
            codes = ["ARG", "BRA", "CHI", "COL", "ECU", "ESP", "FRA", "GER", "ITA", "MEX", "URU"]
            for code in codes:
                (exedir / "StadiumGBD" / f"{code} - Stadium").mkdir(parents=True)
            app = FakeOverlayApp(exedir, Path(tmp) / "settings.ini")
            app._update_menu_content()
            for _ in range(10):
                app._cycle_stadium_country(1)
            state = app.last_browser()
            self.assertEqual(len(state.chips), 8)
            self.assertGreaterEqual(state.selected_slot, 0)
            self.assertTrue(state.chips[state.selected_slot][0].startswith(EN[f"country.{app._overlay_stadium_group}"]))
            self.assertTrue(state.can_left)
            app._cycle_stadium_country(1)   # 11th country = last chip
            self.assertFalse(app.last_browser().can_right)


if __name__ == "__main__":
    unittest.main()
