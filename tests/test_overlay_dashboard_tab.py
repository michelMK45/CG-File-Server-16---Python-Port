"""F12 Dashboard tab (phase 2): the tab list, publishing, card navigation.

Real OverlayMixin code on the stadium-browser test host; the dashboard's data
comes from a stub collector so nothing here reads FIFA, Tk or the disk.
"""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from server16_py.overlay_dashboard import DashboardSources, dashboard_module_names
from server16_py.overlay_dashboard_nav import (
    CARDS, FEED, MODULES, PLUGINS, SETTING_OPACITY, SETTING_PAUSE_MOVIE, SETTINGS,
)
from server16_py.settings_store import SettingsStore
from server16_py.app_overlay import OverlayMixin
from server16_py.win32_types import (
    VK_DOWN, VK_F12, VK_LEFT, VK_RIGHT, XINPUT_GAMEPAD_A, XINPUT_GAMEPAD_DPAD_DOWN, XINPUT_GAMEPAD_DPAD_LEFT,
    XINPUT_GAMEPAD_DPAD_RIGHT, XINPUT_GAMEPAD_DPAD_UP,
)
from tests.test_overlay_stadium_browser import FakeOverlayApp, InputApp

TABS = ["dashboard", "scoreboards", "stadiums", "movies", "tvlogos", "kits"]


class DashInjector:
    """Records what the dashboard side of the injector receives."""

    def __init__(self, inner) -> None:
        self._inner = inner
        self.dashboards: list = []
        self.tab_events: list[int] = []
        self.focus: list[int] = []
        self.opacity: list[int] = []

    def set_dashboard_focus(self, code) -> None:
        self.focus.append(code)

    def set_panel_opacity(self, percent) -> None:
        if not self.opacity or self.opacity[-1] != percent:
            self.opacity.append(percent)

    def set_dashboard(self, state) -> None:
        self.dashboards.append(state)

    def push_menu_event(self, value) -> None:
        self.tab_events.append(value)

    def __getattr__(self, name):
        return getattr(self._inner, name)


class _Var:
    def __init__(self, value: bool) -> None:
        self.value = value

    def get(self) -> bool:
        return self.value

    def set(self, value: bool) -> None:
        self.value = value


class _ModulesHost:
    """The app.py side the Modules panel toggles through (Tk vars + the
    same handlers the Tk Modules card calls), recorded instead of run."""

    def _init_modules(self, exedir: Path) -> None:
        self.settings = SettingsStore(exedir.parent / "app_settings.json")
        self.module_states = {name: name in {"Stadium", "DiscordRPC"} for name in dashboard_module_names()}
        self.module_vars = {name: _Var(on) for name, on in self.module_states.items()}
        self.toggled: list[tuple[str, bool]] = []

    def _on_module_toggle(self, name, var) -> None:
        self.module_states[name] = var.get()
        self.toggled.append((name, var.get()))

    def _toggle_discord_rpc(self) -> None:
        on = self.module_vars["DiscordRPC"].get()
        self.module_states["DiscordRPC"] = on
        self.toggled.append(("DiscordRPC", on))


class DashboardTabApp(_ModulesHost, FakeOverlayApp):
    def __init__(self, exedir: Path, ini_path: Path) -> None:
        super().__init__(exedir, ini_path)
        self._init_modules(exedir)
        self._d3d_injector = DashInjector(self._d3d_injector)
        self._overlay_tab_names = list(TABS)
        self._overlay_tab_index = 0
        self._overlay_scope_phase = True
        self._overlay_selected_scope = None
        self._overlay_kit_mode_last = None   # read when a test lands on the Kits tab
        self.collects = 0
        from server16_py.overlay_dashboard import FeedEvent
        self.sources = DashboardSources(
            attached=True, stadium="Benito Villamarin", stadium_type="Home Team",
            scoreboard="LaLiga 15-16", tvlogo="default", movie="Intro",
            feed=tuple(FeedEvent("21:0%d" % i, f"event {i}", False) for i in range(4)),
        )

        def collect():
            from dataclasses import replace
            self.collects += 1
            return replace(self.sources,
                           modules=tuple(self.module_states.items()),
                           open_on_dashboard=self.settings.overlay_open_on_dashboard,
                           pause_movie_preview=self.settings.overlay_pause_movie_preview)

        self._overlay_dashboard_collector = SimpleNamespace(collect=collect)
        self.closed = False

    def _overlay_label_text(self, _key, default="-"):
        return default


class DashboardTabTests(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        (root / "fifa" / "StadiumGBD").mkdir(parents=True)
        self.app = DashboardTabApp(root / "fifa", root / "settings.ini")
        self.inj = self.app._d3d_injector

    def test_app_lists_dashboard_as_the_first_tab(self) -> None:
        # Must match the C++ TAB_* defines and menu.rml's #tab0..#tab5.
        src = (Path(__file__).resolve().parents[1] / "server16_py" / "app.py").read_text(encoding="utf-8")
        self.assertIn(f"self._overlay_tab_names = {TABS!r}", src.replace('"', "'"))

    def test_menu_content_publishes_the_dashboard_and_its_focus(self) -> None:
        self.app._update_menu_content()
        self.assertTrue(self.inj.dashboards, "set_dashboard not called")
        self.assertTrue(self.inj.dashboards[-1].attached)
        # The dashboard drives its own 2D focus: the generic list stays empty,
        # so the list's up/down/wheel handling never runs on this tab.
        self.assertEqual(self.app._overlay_items, [])
        self.assertEqual(self.app._overlay_item_count, 0)
        self.assertEqual(self.app._overlay_list_header, "")
        self.assertEqual(self.inj.focus[-1], 0)   # stadium card

    def test_cards_point_at_the_real_tab_indices(self) -> None:
        self.app._update_menu_content()
        cards = self.inj.dashboards[-1].cards
        self.assertEqual(cards[0].target_tab, TABS.index("stadiums"))
        self.assertEqual(cards[1].target_tab, TABS.index("scoreboards"))

    def test_other_tabs_do_not_publish_the_dashboard(self) -> None:
        self.app._set_overlay_tab(TABS.index("movies"), "test")
        self.inj.dashboards.clear()
        self.app._update_menu_content()
        self.assertEqual(self.inj.dashboards, [])

    def test_ticks_are_rate_limited(self) -> None:
        self.app._update_menu_content()
        before = self.app.collects
        for _ in range(5):
            self.app._push_overlay_dashboard(self.inj)
        self.assertEqual(self.app.collects, before)

    def test_activating_a_card_opens_its_tab(self) -> None:
        self.app._update_menu_content()
        self.app._activate_overlay_selected_item("test")   # focus starts on the stadium card
        self.assertEqual(TABS[self.app._overlay_tab_index], "stadiums")

    def test_kits_card_opens_the_kits_tab(self) -> None:
        self.app._update_menu_content()
        kits = [c.label for c in self.inj.dashboards[-1].cards].index("Kits")
        self.app._overlay_dashboard_nav.focus_on(CARDS, kits)
        self.app._activate_overlay_selected_item("test")
        self.assertEqual(TABS[self.app._overlay_tab_index], "kits")

    def test_card_click_event_opens_its_tab(self) -> None:
        self.app._update_menu_content()
        self.app._rmlui_menu_event_last_seq = 0
        self.inj.events.append((1, 16, 1))  # EVK_DASH_CARD, scoreboard card
        self.app._handle_rmlui_menu_event(self.inj, 0.0)
        self.assertEqual(TABS[self.app._overlay_tab_index], "scoreboards")

    def test_card_click_out_of_range_is_ignored(self) -> None:
        self.app._update_menu_content()
        self.app._rmlui_menu_event_last_seq = 0
        self.inj.events.append((1, 16, 99))
        self.app._handle_rmlui_menu_event(self.inj, 0.0)
        self.assertEqual(TABS[self.app._overlay_tab_index], "dashboard")

    def test_activating_a_list_row_does_nothing(self) -> None:
        self.app._update_menu_content()
        self.app._overlay_dashboard_nav.focus_on(FEED, 1)
        self.app._activate_overlay_selected_item("test")
        self.assertEqual(TABS[self.app._overlay_tab_index], "dashboard")

    def test_arrows_move_in_2d_and_publish_the_focus(self) -> None:
        self.app._update_menu_content()
        self.app._dashboard_nav_step(0, 1, "test")
        self.app._dashboard_nav_step(1, 0, "test")
        self.assertEqual(self.app._overlay_dashboard_nav.focus, (CARDS, 2))
        self.assertEqual(self.inj.focus[-1], 2)
        self.app._dashboard_nav_step(1, 0, "test")
        self.assertEqual(self.inj.focus[-1], 2000)   # no plugins view -> activity list

    def test_fresh_key_press_at_an_edge_switches_tab(self) -> None:
        self.app._update_menu_content()
        self.app._dashboard_nav_step(-1, 0, "key", edge_switches_tab=True)   # into the Modules panel
        self.assertEqual(self.app._overlay_dashboard_nav.focus, (MODULES, 0))
        self.app._dashboard_nav_step(-1, 0, "key", edge_switches_tab=True)   # its left edge
        self.assertEqual(TABS[self.app._overlay_tab_index], "kits")

    def test_held_or_pad_move_at_an_edge_stays(self) -> None:
        self.app._update_menu_content()
        self.app._dashboard_nav_step(-1, 0, "pad")
        self.assertEqual(TABS[self.app._overlay_tab_index], "dashboard")

    def test_focus_is_published_only_when_it_changes(self) -> None:
        self.app._update_menu_content()
        before = len(self.inj.focus)
        self.app._dashboard_nav_step(0, -1, "test")   # already on the top row
        self.assertEqual(len(self.inj.focus), before)

    def test_wheel_scrolls_the_focused_list(self) -> None:
        self.app._update_menu_content()
        self.app._overlay_dashboard_nav.focus_on(FEED, 0)
        self.app._dashboard_scroll(2)
        self.assertEqual(self.inj.focus[-1], 2002)

    def test_row_click_event_focuses_the_row(self) -> None:
        self.app._update_menu_content()
        self.app._rmlui_menu_event_last_seq = 0
        self.inj.events.append((1, 17, 2003))   # EVK_DASH_ROW, activity row 3
        self.app._handle_rmlui_menu_event(self.inj, 0.0)
        self.assertEqual(self.app._overlay_dashboard_nav.focus, (FEED, 3))
        self.assertEqual(self.inj.focus[-1], 2003)

    def test_back_on_the_dashboard_closes_the_menu(self) -> None:
        self.app._update_menu_content()
        self.app._overlay_back_or_close(0.0, "test")
        self.assertFalse(self.app._d3d_menu_visible)

    def test_collector_failure_keeps_the_menu_working(self) -> None:
        def boom():
            raise RuntimeError("collector down")

        self.app._overlay_dashboard_collector = SimpleNamespace(collect=boom)
        self.app._update_menu_content()
        self.assertEqual(self.app._overlay_items, [])
        self.assertEqual(self.inj.dashboards, [])
        self.app._activate_overlay_selected_item("test")   # no state: harmless
        self.assertEqual(TABS[self.app._overlay_tab_index], "dashboard")


class DashboardInputApp(_ModulesHost, InputApp):
    """The real menu input tick (_sync_d3d_menu_input) on the Dashboard tab."""

    _push_overlay_dashboard = OverlayMixin._push_overlay_dashboard

    def __init__(self, exedir: Path, ini_path: Path) -> None:
        super().__init__(exedir, ini_path)
        self._init_modules(exedir)
        self.module_states = {}          # no Modules panel rows: the grid's left edge is the tab edge
        self._d3d_injector = DashInjector(self._d3d_injector)
        self.hotkey_edges: set[int] = set()
        self._overlay_tab_names = list(TABS)
        self._overlay_tab_index = 0
        self._overlay_scope_phase = True
        self._overlay_selected_scope = None
        self._overlay_kit_mode_last = None
        from server16_py.overlay_dashboard import FeedEvent
        sources = DashboardSources(attached=True, stadium="Anfield", scoreboard="EPL", tvlogo="Sky",
                                   movie="Intro",
                                   feed=tuple(FeedEvent("10:0%d" % i, f"e{i}", False) for i in range(3)))
        self._overlay_dashboard_collector = SimpleNamespace(collect=lambda: sources)

    def _overlay_label_text(self, _key, default="-"):
        return default

    def _consume_hotkey_edge(self, vk: int) -> bool:
        if vk in self.hotkey_edges:
            self.hotkey_edges.discard(vk)
            return True
        return False


class DashboardInputTests(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        (root / "fifa" / "StadiumGBD").mkdir(parents=True)
        self.app = DashboardInputApp(root / "fifa", root / "settings.ini")
        self.app._update_menu_content()

    def focus(self):
        return self.app._overlay_dashboard_nav.focus

    def test_dpad_moves_in_every_direction(self) -> None:
        self.app.press_button(XINPUT_GAMEPAD_DPAD_DOWN)
        self.assertEqual(self.focus(), (CARDS, 1))
        self.app.press_button(XINPUT_GAMEPAD_DPAD_RIGHT)
        self.assertEqual(self.focus(), (CARDS, 2))
        self.app.press_button(XINPUT_GAMEPAD_DPAD_RIGHT)
        self.assertEqual(self.focus(), (FEED, 0))     # no plugins view in this host
        self.app.press_button(XINPUT_GAMEPAD_DPAD_DOWN)
        self.assertEqual(self.focus(), (FEED, 1))
        self.app.press_button(XINPUT_GAMEPAD_DPAD_LEFT)
        self.assertEqual(self.focus(), (CARDS, 2))
        self.app.press_button(XINPUT_GAMEPAD_DPAD_UP)
        self.assertEqual(self.focus(), (CARDS, 0))

    def test_dpad_at_the_edge_keeps_the_tab(self) -> None:
        self.app.press_button(XINPUT_GAMEPAD_DPAD_LEFT)
        self.assertEqual(TABS[self.app._overlay_tab_index], "dashboard")

    def test_arrow_keys_move_and_switch_tab_at_the_edge(self) -> None:
        self.app.press_key(VK_DOWN)
        self.app.press_key(VK_RIGHT)
        self.assertEqual(self.focus(), (CARDS, 2))
        self.assertEqual(TABS[self.app._overlay_tab_index], "dashboard")
        self.app.press_key(VK_RIGHT)                   # into the activity list
        self.app.press_key(VK_RIGHT)                   # right edge
        self.assertEqual(TABS[self.app._overlay_tab_index], "scoreboards")

    def test_left_key_on_the_first_column_goes_to_the_previous_tab(self) -> None:
        self.app.press_key(VK_LEFT)
        self.assertEqual(TABS[self.app._overlay_tab_index], "kits")

    def test_left_stick_moves_once_then_repeats(self) -> None:
        self.app.stick_lx = 20000
        self.app.tick()
        self.assertEqual(self.focus(), (FEED, 0))
        self.app.tick()                                 # still held, before the repeat delay
        self.assertEqual(self.focus(), (FEED, 0))
        self.app.stick_lx = 0
        self.app.tick()

    def test_wheel_scrolls_the_focused_list(self) -> None:
        self.app.press_button(XINPUT_GAMEPAD_DPAD_RIGHT)
        self.app._overlay_mouse_wheel_steps = -2       # two notches down
        self.app.tick()
        self.assertEqual(self.focus(), (FEED, 2))
        self.assertEqual(self.app._overlay_mouse_wheel_steps, 0)

    def test_a_opens_the_focused_card(self) -> None:
        self.app.press_button(XINPUT_GAMEPAD_A)
        self.assertEqual(TABS[self.app._overlay_tab_index], "stadiums")

    def go_to_opacity(self) -> None:
        for _ in range(4):
            self.app.press_button(XINPUT_GAMEPAD_DPAD_DOWN)   # card rows 0..2, then settings row 0
        for _ in range(SETTING_OPACITY):
            self.app.press_button(XINPUT_GAMEPAD_DPAD_DOWN)
        self.assertEqual(self.focus(), (SETTINGS, SETTING_OPACITY))

    def test_left_right_on_the_opacity_row_change_the_value(self) -> None:
        self.go_to_opacity()
        start = self.app.settings.overlay_panel_opacity
        self.app.press_button(XINPUT_GAMEPAD_DPAD_RIGHT)
        self.assertEqual(self.app.settings.overlay_panel_opacity, start + 5)
        self.app.press_button(XINPUT_GAMEPAD_DPAD_LEFT)
        self.app.press_button(XINPUT_GAMEPAD_DPAD_LEFT)
        self.assertEqual(self.app.settings.overlay_panel_opacity, start - 5)
        self.assertEqual(self.focus(), (SETTINGS, SETTING_OPACITY))
        self.assertEqual(self.app._d3d_injector.opacity[-1], start - 5)

    def test_arrow_keys_on_the_opacity_row_never_switch_tab(self) -> None:
        self.go_to_opacity()
        for _ in range(4):
            self.app.press_key(VK_RIGHT)
        self.assertEqual(TABS[self.app._overlay_tab_index], "dashboard")
        self.assertEqual(self.app.settings.overlay_panel_opacity, 100)

    def open_with_f12(self) -> None:
        self.app._d3d_menu_visible = False
        self.app.hotkey_edges.add(VK_F12)
        self.app.tick()

    def test_f12_opens_on_the_last_tab_by_default(self) -> None:
        self.app._set_overlay_tab(TABS.index("movies"), "test")
        self.open_with_f12()
        self.assertTrue(self.app._d3d_menu_visible)
        self.assertEqual(TABS[self.app._overlay_tab_index], "movies")

    def test_f12_opens_on_the_dashboard_when_set(self) -> None:
        self.app.settings.overlay_open_on_dashboard = True
        self.app._set_overlay_tab(TABS.index("movies"), "test")
        self.open_with_f12()
        self.assertTrue(self.app._d3d_menu_visible)
        self.assertEqual(TABS[self.app._overlay_tab_index], "dashboard")


class ModulesAndSettingsTabTests(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        (root / "fifa" / "StadiumGBD").mkdir(parents=True)
        self.app = DashboardTabApp(root / "fifa", root / "settings.ini")
        self.inj = self.app._d3d_injector
        self.app._rmlui_menu_event_last_seq = 0
        self.app._update_menu_content()
        self.names = dashboard_module_names()

    def click(self, kind: int, index: int) -> None:
        events = self.inj.events
        events.append(((events[-1][0] if events else 0) + 1, kind, index))
        self.app._handle_rmlui_menu_event(self.inj, 0.0)

    def test_every_module_is_published_in_catalog_order(self) -> None:
        mods = self.inj.dashboards[-1].modules
        self.assertEqual(len(mods), len(self.names))
        self.assertTrue(mods[self.names.index("Stadium")].on)
        self.assertFalse(mods[self.names.index("Ball")].on)

    def test_a_on_a_module_toggles_it_like_the_tk_switch(self) -> None:
        ball = self.names.index("Ball")
        self.app._overlay_dashboard_nav.focus_on(MODULES, ball)
        self.app._activate_overlay_selected_item("test")
        self.assertEqual(self.app.toggled, [("Ball", True)])
        self.assertTrue(self.app.module_vars["Ball"].get())
        self.assertTrue(self.inj.dashboards[-1].modules[ball].on)   # republished at once

    def test_discord_goes_through_its_own_handler(self) -> None:
        self.app._overlay_dashboard_nav.focus_on(MODULES, self.names.index("DiscordRPC"))
        self.app._activate_overlay_selected_item("test")
        self.assertEqual(self.app.toggled, [("DiscordRPC", False)])
        self.assertFalse(self.app.module_vars["DiscordRPC"].get())

    def test_a_module_row_click_toggles_it(self) -> None:
        self.click(17, MODULES * 1000 + self.names.index("Stadium"))
        self.assertEqual(self.app.toggled, [("Stadium", False)])
        self.assertEqual(self.app._overlay_dashboard_nav.focus, (MODULES, self.names.index("Stadium")))

    def test_a_plugin_row_click_only_focuses(self) -> None:
        self.app.sources = DashboardSources(attached=True)
        self.click(17, PLUGINS * 1000)
        self.assertEqual(self.app.toggled, [])

    def test_open_on_dashboard_toggles_from_a_and_from_a_click(self) -> None:
        self.app._overlay_dashboard_nav.focus_on(SETTINGS, 0)
        self.app._activate_overlay_selected_item("test")
        self.assertTrue(self.app.settings.overlay_open_on_dashboard)
        self.assertTrue(self.inj.dashboards[-1].opt_open_on)
        self.click(17, SETTINGS * 1000)
        self.assertFalse(self.app.settings.overlay_open_on_dashboard)
        self.assertFalse(self.inj.dashboards[-1].opt_open_on)

    def test_pause_movie_preview_toggles_from_a_and_from_a_click(self) -> None:
        self.app._overlay_dashboard_nav.focus_on(SETTINGS, SETTING_PAUSE_MOVIE)
        self.app._activate_overlay_selected_item("test")
        self.assertTrue(self.app.settings.overlay_pause_movie_preview)
        self.assertTrue(SettingsStore(self.app.settings.path).overlay_pause_movie_preview)
        self.assertTrue(self.inj.dashboards[-1].opt_pause_on)
        self.assertEqual(self.inj.dashboards[-1].opt_pause_label, "Pause movie preview")
        self.click(17, SETTINGS * 1000 + SETTING_PAUSE_MOVIE)
        self.assertFalse(self.app.settings.overlay_pause_movie_preview)
        self.assertFalse(self.inj.dashboards[-1].opt_pause_on)
        self.assertFalse(self.app.settings.overlay_open_on_dashboard)   # the other switch untouched

    def test_a_on_the_opacity_row_does_nothing(self) -> None:
        self.app._overlay_dashboard_nav.focus_on(SETTINGS, SETTING_OPACITY)
        before = self.app.settings.overlay_panel_opacity
        self.app._activate_overlay_selected_item("test")
        self.assertEqual(self.app.settings.overlay_panel_opacity, before)
        self.assertEqual(TABS[self.app._overlay_tab_index], "dashboard")

    def test_slider_event_sets_and_saves_the_opacity(self) -> None:
        self.click(18, 60)                               # EVK_DASH_OPACITY
        self.assertEqual(self.app.settings.overlay_panel_opacity, 60)
        self.assertEqual(SettingsStore(self.app.settings.path).overlay_panel_opacity, 60)
        self.assertEqual(self.inj.opacity[-1], 60)

    def test_opacity_is_published_on_every_tab(self) -> None:
        self.app.settings.overlay_panel_opacity = 95
        self.app._set_overlay_tab(TABS.index("movies"), "test")
        self.app._push_overlay_dashboard(self.inj)
        self.assertEqual(self.inj.opacity[-1], 95)


REPO = Path(__file__).resolve().parents[1]
MENU_CPP = REPO / "server16_py" / "d3d_overlay" / "cgfs16_rmlui_menu.cpp"
MENU_RML = REPO / "resources" / "rmlui" / "menu.rml"


class DllSourceAgreementTests(unittest.TestCase):
    """The DLL can't be built here: check its sources agree with Python."""

    def setUp(self) -> None:
        self.cpp = MENU_CPP.read_text(encoding="utf-8")
        self.rml = MENU_RML.read_text(encoding="utf-8")

    def test_tab_defines_follow_the_python_order(self) -> None:
        import re
        self.assertRegex(self.cpp, rf"#define NUM_MENU_TABS\s+{len(TABS)}\b")
        for index, name in enumerate(TABS):
            self.assertRegex(self.cpp, rf"#define TAB_{name.upper()}\s+{index}\b")
        labels = re.findall(r'<div id="tab(\d)" class="tab">', self.rml)
        self.assertEqual(labels, [str(i) for i in range(len(TABS))])
        self.assertIn('<div id="tab0" class="tab"><div class="tab-label">Dashboard</div></div>', self.rml)

    def test_card_and_row_click_events(self) -> None:
        self.assertIn("EVK_DASH_CARD = 16", self.cpp)
        self.assertIn("EVK_DASH_ROW = 17", self.cpp)
        self.assertIn("EVK_DASH_OPACITY = 18", self.cpp)

    def test_opacity_slider_matches_the_python_range(self) -> None:
        from server16_py import d3d_injector as inj
        self.assertIn(f'<input id="dt-opacity" type="range" min="{inj.PANEL_OPACITY_MIN}" '
                      f'max="{inj.PANEL_OPACITY_MAX}" step="{inj.PANEL_OPACITY_STEP}" '
                      f'value="{inj.PANEL_OPACITY_DEFAULT}"/>', self.rml)
        self.assertIn("#panel {", self.rml)
        self.assertIn("background-color: #0C101CD9;", self.rml)   # D9 = PANEL_OPACITY_DEFAULT 85%
        self.assertEqual(round(0xD9 / 255 * 100), inj.PANEL_OPACITY_DEFAULT)

    def test_zone_defines_follow_the_python_nav(self) -> None:
        from server16_py import overlay_dashboard_nav as nav
        header = (MENU_CPP.parent / "cgfs16_dashboard_shared.h").read_text(encoding="utf-8")
        for name in ("CARDS", "PLUGINS", "FEED", "SETTINGS", "MODULES"):
            self.assertRegex(header, rf"#define DASH_ZONE_{name}\s+{getattr(nav, name)}\b")

    def test_every_dashboard_id_the_dll_looks_up_exists(self) -> None:
        import re
        ids = set(re.findall(r'byId\("(d[at][-\w]*)"\)', self.cpp))
        from server16_py import d3d_injector as inj
        for fmt, count in (("dt-title%d", 6), ("dt-padnote%d", 2), ("dt-srow%d", 6), ("dt-card%d", 7),
                           ("dt-plug%d", inj._DASH_PLUGINS), ("dt-feed%d", inj._DASH_FEED), ("dt-pad%d", 4),
                           ("dt-mod%d", inj._DASH_MODULES), ("dt-opt%d", 2)):
            self.assertIn(f'"{fmt}"', self.cpp)
            ids.update(fmt % i for i in range(count))
        self.assertIn("dash-tab", ids)
        for element_id in sorted(ids):
            self.assertEqual(self.rml.count(f'id="{element_id}"'), 1, element_id)


if __name__ == "__main__":
    unittest.main()
