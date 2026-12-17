from __future__ import annotations

import collections
import ctypes
import json
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from server16_py.app_overlay import OverlayMixin
from server16_py.assignment_runtime import AssignmentRuntime
from server16_py.ini_file import SessionIniFile
from server16_py.input_bindings import (
    OVERLAY_MENU, PAD_LEFT_TRIGGER, PAD_RIGHT_TRIGGER, TYPING_VKS, InputBindings, KeyBinding,
)
from server16_py.stadium_runtime import StadiumRuntime
from server16_py.win32_types import (
    HC_ACTION, KBDLLHOOKSTRUCT, VK_DOWN, VK_ESCAPE, VK_NEXT, VK_PRIOR, VK_RETURN, VK_RIGHT, WM_KEYDOWN, WM_KEYUP,
    XINPUT_GAMEPAD_A, XINPUT_GAMEPAD_B, XINPUT_GAMEPAD_DPAD_DOWN, XINPUT_GAMEPAD_DPAD_LEFT,
    XINPUT_GAMEPAD_DPAD_RIGHT, XINPUT_GAMEPAD_RIGHT_SHOULDER, XINPUT_GAMEPAD_X, XINPUT_GAMEPAD_Y,
)

REPO = Path(__file__).resolve().parents[1]
EN = json.loads((REPO / "server16_py" / "locales" / "en.json").read_text(encoding="utf-8"))

STADIUMS = ["ARG - La Bombonera - Boca Juniors", "ARG - Monumental", "BRA - Maracana", "Anfield"]


class FakeInjector:
    def __init__(self) -> None:
        self.header = ""
        self.browser: list = []          # every set_stadium_browser() argument, in order
        self.content: list = []          # (items, thumbs) of every set_menu_content()
        self.row_flags: list = []        # row_flags of every set_menu_content()
        self.preview_paths: list[str] = []
        self.events: list[tuple[int, int, int]] = []
        self.loading: list[bool] = []    # every set_menu_loading() value, in order
        self.activate_down: list[bool] = []  # every set_menu_activate_down() value

    def set_menu_loading(self, value) -> None:
        self.loading.append(bool(value))

    def set_list_header(self, header: str) -> None:
        self.header = header

    def set_menu_content(self, items, _sel, _scroll, thumb_paths=None, **_kwargs) -> None:
        self.content.append((list(items), list(thumb_paths) if thumb_paths is not None else None))
        self.row_flags.append(_kwargs.get("row_flags"))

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

    def get_menu_metrics(self):
        return 0, 0, 0, 0

    def set_menu_activate_down(self, down) -> None:
        self.activate_down.append(bool(down))

    def __getattr__(self, _name):
        return lambda *_a, **_k: None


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
        self.movie_preview_runtime = SimpleNamespace(stop=lambda: None, is_muted=False)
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
        self._overlay_stadium_row_flags: list[str] = []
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
        # Other (no country) right after All, then Argentina, Brazil, back to All.
        self.assertEqual(seen, ["", "ARG", "BRA", None])
        self.app._cycle_stadium_country(-1)
        self.assertEqual(self.app._overlay_stadium_group, "BRA")
        self.assertEqual(self.app._overlay_stadium_names, ["BRA - Maracana"])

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
                         ["All (4)", "Other (1)", "Argentina (2)", "Brazil (1)"])
        self.assertEqual(state.chips[1][1], "")
        self.assertTrue(state.chips[2][1].endswith("ar.png"))
        self.assertEqual(state.selected_slot, 0)
        self.assertEqual(len(state.key_labels), 42)
        self.assertEqual(state.key_labels[10], "Q")
        self.assertEqual(state.key_labels[41], EN["overlay.osk.done"])
        self.assertEqual(state.strip_hints,
                         (EN["overlay.stadiums.prev_country_key"], EN["overlay.stadiums.next_country_key"]))

    def test_all_rows_start_with_their_country_flag(self) -> None:
        # STADIUMS order: ARG, ARG, BRA, no prefix.
        self.assertEqual(self.app.inj.row_flags[-1], ["ar", "ar", "br", ""])
        self.assertTrue(self.app.last_browser().flag_dir.endswith("flags"))

    def test_rows_have_no_flag_once_a_country_is_chosen(self) -> None:
        self.app._cycle_stadium_country(1)                 # Other
        self.assertIsNone(self.app.inj.row_flags[-1])
        self.app._cycle_stadium_country(1)                 # Argentina
        self.assertIsNone(self.app.inj.row_flags[-1])
        self.app._cycle_stadium_country(-1)
        self.app._cycle_stadium_country(-1)                # All again
        self.assertEqual(self.app.inj.row_flags[-1], ["ar", "ar", "br", ""])

    def test_search_in_all_keeps_the_flags(self) -> None:
        self.app._set_stadium_query("maracana")
        self.assertEqual(self.app.inj.row_flags[-1], ["br"])

    def test_reset_hint_only_while_a_filter_is_active(self) -> None:
        self.assertEqual(self.app.last_browser().reset_hints, ("", "", ""))
        self.app._cycle_stadium_country(1)
        self.assertEqual(self.app.last_browser().reset_hints,
                         (EN["overlay.stadiums.reset_hold"], EN["overlay.stadiums.reset"],
                          EN["overlay.stadiums.reset_key"]))
        self.app._cycle_stadium_country(-1)
        self.app._set_stadium_query("mar")
        self.assertEqual(self.app.last_browser().reset_hints[2], EN["overlay.stadiums.reset_key"])
        self.app._set_stadium_query("")
        self.assertEqual(self.app.last_browser().reset_hints, ("", "", ""))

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

    def test_filtering_never_shows_the_loading_spinner(self) -> None:
        # The DLL hides every row and the preview while menu_loading is set:
        # toggling it on each keystroke / country step made the list flash.
        self.assertIn(True, self.app.inj.loading)       # a real rebuild still shows it
        self.app.inj.loading.clear()
        self.app._set_stadium_query("mar")
        self.app._cycle_stadium_country(1)
        self.app._select_stadium_country("BRA")
        self.app._clear_stadium_browser()
        self.assertNotIn(True, self.app.inj.loading)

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


VK_A, VK_M, VK_R, VK_BACK, VK_TAB, VK_SHIFT, VK_DELETE = 0x41, 0x4D, 0x52, 0x08, 0x09, 0x10, 0x2E


class HookUser32:
    """user32 for the real keyboard hook run on the test thread: keeps the
    installed procedure, records what is passed on (CallNextHookEx returns
    PASSED, an eaten key returns 1), GetAsyncKeyState is the system view."""

    PASSED = 7

    def __init__(self) -> None:
        self.proc = None
        self.passed: list[tuple[int, int]] = []
        self.down: set[int] = set()

    def SetWindowsHookExW(self, _kind, proc, _module, _thread) -> int:
        self.proc = proc
        return 1

    def CallNextHookEx(self, _hook, _code, w_param, l_param) -> int:
        info = ctypes.cast(l_param, ctypes.POINTER(KBDLLHOOKSTRUCT)).contents
        self.passed.append((int(w_param), int(info.vkCode)))
        return self.PASSED

    def GetMessageW(self, *_args) -> int:
        return 0

    def UnhookWindowsHookEx(self, _hook) -> int:
        return 1

    def GetAsyncKeyState(self, vk: int) -> int:
        return 0x8000 if vk in self.down else 0

    def GetForegroundWindow(self) -> int:
        return 1


class InputApp(FakeOverlayApp):
    """FakeOverlayApp plus the real input tick (_sync_d3d_menu_input), fed
    by simulated keys and gamepad buttons on a test-controlled clock."""

    def __init__(self, exedir: Path, ini_path: Path) -> None:
        super().__init__(exedir, ini_path)
        self.show_overlay_var = SimpleNamespace(get=lambda: True)
        self.user32 = HookUser32()
        self.kernel32 = SimpleNamespace(GetModuleHandleW=lambda _name: 0, GetCurrentThreadId=lambda: 1)
        self._fifa_hwnd = 1
        self.clock = 100.0
        self.keys_held: set[int] = set()
        self.key_edges: set[int] = set()
        self.gp_edge = 0
        self.gp_raw = 0
        self.stick_lx = 0
        for name in ("up", "down", "left", "right", "escape", "pgup", "pgdn", "home", "end", "enter"):
            setattr(self, f"_overlay_{name}_down", False)
        self._overlay_mouse_wheel_steps = 0
        self._overlay_input_mode = "keyboard"
        self._overlay_b_close_pending = False
        self._overlay_toggle_ready_at = 0.0
        self._overlay_tab_ready_at = 0.0
        self._overlay_gp_prev_buttons = 0
        for name in ("left", "right", "y"):
            setattr(self, f"_overlay_gp_{name}_pressed_at", 0.0)
        self._overlay_gp_y_hold_latched = False
        self.input_bindings = InputBindings.defaults()
        self._overlay_key_trackers: dict = {}
        self._overlay_pad_trackers: dict = {}
        self._overlay_gp_rstick_repeat_at = 0.0
        self._overlay_gp_lstick_repeat_at = 0.0
        self._overlay_gp_lstick_prev_in_zone = False
        self._overlay_gp_lstick_lr_prev_in_zone = False
        self._overlay_blocked_key_down: set[int] = set()
        self._overlay_key_edge_pending: set[int] = set()
        self._overlay_selected_kittype = None
        self._overlay_kit_sets_cache: list = []
        self._overlay_team_kit_art_dirty = False
        self._overlay_nav_repeat_at = 0.0
        self._rmlui_menu_event_last_seq = 0
        self._overlay_dblclick_last_index = -1
        self._overlay_dblclick_last_time = 0.0
        self._keyboard_hook = None
        self._overlay_typed_queue = collections.deque()
        self._overlay_typing_keys_down: set[int] = set()
        self._overlay_country_repeat_at = 0.0
        self._overlay_osk_repeat_at = 0.0
        self._overlay_gp_osk_prev_dir = ""
        self._overlay_activate_is_typing = False

    # --- the parts of the input tick these tests don't exercise ---
    def _ensure_d3d_overlay_injected(self, log_errors: bool = True) -> bool:
        return True

    def _refresh_fifa_hwnd_if_needed(self, _now: float) -> None:
        pass

    def _install_hotkey_poll_thread(self) -> None:
        pass

    def _install_gamepad_poll_thread(self) -> None:
        pass

    def _sync_rmlui_menu_mouse_feed(self, *_args) -> None:
        pass

    def _push_overlay_dashboard(self, *_args, **_kwargs) -> None:
        pass

    def _best_effort_neutralize_game_keys(self) -> None:
        pass

    def _install_mouse_wheel_hook(self) -> None:
        pass

    def _install_keyboard_hook(self) -> None:
        pass

    def stadium_picker_awaiting_selection(self) -> bool:
        return False

    def _is_overlay_input_foreground(self) -> bool:
        return True

    def _is_overlay_key_down(self, vk: int, _foreground: bool) -> bool:
        return vk in self.keys_held

    def _consume_overlay_key_edge(self, vk: int) -> bool:
        if vk in self.key_edges:
            self.key_edges.discard(vk)
            return True
        return False

    def _consume_hotkey_edge(self, _vk: int) -> bool:
        return False

    def _consume_gamepad_state(self):
        return self.gp_edge, self.gp_raw, 0, 0, 0, self.stick_lx

    # --- drivers ---
    def tick(self, dt: float = 0.1) -> None:
        with mock.patch("server16_py.app_overlay.perf_counter", lambda: self.clock):
            self._sync_d3d_menu_input()
        self.clock += dt

    def press_key(self, vk: int) -> None:
        self.keys_held.add(vk)
        self.key_edges.add(vk)
        self.tick()
        self.keys_held.discard(vk)
        self.tick()

    def press_button(self, bit: int) -> None:
        self.gp_edge = self.gp_raw = bit
        self.tick()
        self.gp_edge = self.gp_raw = 0
        self.tick()

    def click(self, kind: int, index: int) -> None:
        events = self.inj.events
        seq = (events[-1][0] if events else 0) + 1
        events.append((seq, kind, index))
        self._handle_rmlui_menu_event(self.inj, self.clock)

    def type_keys(self, *vks: int, shift: bool = False) -> None:
        for vk in vks:
            self._overlay_typed_queue.append((vk, shift))
        self._drain_overlay_typing()


class _InputTestBase(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        root = Path(self._tmp.name)
        exedir = root / "fifa"
        for name in STADIUMS:
            (exedir / "StadiumGBD" / name).mkdir(parents=True)
        self.app = InputApp(exedir, root / "settings.ini")
        self.app._update_menu_content()


class KeyboardTypingHookTests(_InputTestBase):
    def setUp(self) -> None:
        super().setUp()
        self.app._keyboard_hook_thread_func()   # installs the hook; the loop ends at once
        self.app._keyboard_hook = 1

    def send(self, msg: int, vk: int) -> int:
        info = KBDLLHOOKSTRUCT(vkCode=vk)
        return int(self.app.user32.proc(HC_ACTION, msg, ctypes.addressof(info)))

    def test_typing_vks(self) -> None:
        for vk in (0x41, 0x5A, 0x30, 0x39, 0x20, VK_BACK, VK_TAB, VK_DELETE, 0xBD, 0xDE):
            self.assertIn(vk, TYPING_VKS)
        self.assertNotIn(VK_RETURN, TYPING_VKS)

    def test_typing_keys_only_captured_on_stadium_list_step(self) -> None:
        app = self.app
        self.assertEqual(self.send(WM_KEYDOWN, VK_A), 1)
        self.assertEqual(self.send(WM_KEYUP, VK_A), 1)
        self.assertEqual(list(app._overlay_typed_queue), [(VK_A, False)])
        self.assertEqual(app.user32.passed, [])
        app._overlay_typed_queue.clear()

        def passes(setup) -> None:
            setup()
            app.user32.passed.clear()
            self.assertEqual(self.send(WM_KEYDOWN, VK_A), HookUser32.PASSED)
            self.assertEqual(self.send(WM_KEYUP, VK_A), HookUser32.PASSED)
            self.assertEqual(list(app._overlay_typed_queue), [])

        passes(lambda: setattr(app, "_overlay_tab_index", 2))              # Movies tab
        app._overlay_tab_index = 1
        passes(lambda: setattr(app, "_overlay_wizard_phase", "police"))   # in the wizard
        app._overlay_wizard_phase = None
        passes(lambda: setattr(app, "_overlay_scope_phase", True))         # scope step
        app._overlay_scope_phase = False
        passes(lambda: setattr(app, "_d3d_menu_visible", False))          # menu closed
        app._d3d_menu_visible = True

    def test_a_bound_key_keeps_its_action(self) -> None:
        app = self.app
        app.input_bindings = app.input_bindings.with_key(OVERLAY_MENU, KeyBinding(VK_A))
        self.assertEqual(self.send(WM_KEYDOWN, VK_A), 1)       # eaten as the overlay key...
        self.assertIn(VK_A, app._overlay_key_edge_pending)
        self.assertEqual(list(app._overlay_typed_queue), [])   # ...never typed

    def test_release_goes_where_the_press_went(self) -> None:
        app = self.app
        app._overlay_tab_index = 2
        self.assertEqual(self.send(WM_KEYDOWN, VK_A), HookUser32.PASSED)
        app._overlay_tab_index = 1                              # list step while A is held
        self.assertEqual(self.send(WM_KEYUP, VK_A), HookUser32.PASSED)
        self.assertEqual(self.send(WM_KEYDOWN, VK_M), 1)
        app._overlay_tab_index = 2                              # left the list while M is held
        self.assertEqual(self.send(WM_KEYUP, VK_M), 1)

    def test_alt_tab_is_never_eaten(self) -> None:
        WM_SYSKEYDOWN, WM_SYSKEYUP = 0x0104, 0x0105
        self.assertEqual(self.send(WM_SYSKEYDOWN, VK_TAB), HookUser32.PASSED)
        self.assertEqual(self.send(WM_SYSKEYUP, VK_TAB), HookUser32.PASSED)
        self.assertEqual(list(self.app._overlay_typed_queue), [])

    def test_a_key_already_down_when_the_list_opened_is_left_alone(self) -> None:
        self.app.user32.down.add(VK_A)          # its press went to FIFA: auto-repeat now
        self.assertEqual(self.send(WM_KEYDOWN, VK_A), HookUser32.PASSED)
        self.assertEqual(self.send(WM_KEYUP, VK_A), HookUser32.PASSED)

    def test_shift_is_read_and_never_eaten(self) -> None:
        app = self.app
        app.user32.down.add(VK_SHIFT)
        self.assertEqual(self.send(WM_KEYDOWN, VK_SHIFT), HookUser32.PASSED)
        self.assertEqual(self.send(WM_KEYDOWN, VK_TAB), 1)
        self.assertEqual(list(app._overlay_typed_queue), [(VK_TAB, True)])


class TypingTests(_InputTestBase):
    def test_drain_typing_updates_query_live(self) -> None:
        self.app.type_keys(VK_M, VK_A, VK_R)
        self.assertEqual(self.app._overlay_stadium_query, "mar")
        self.assertEqual(self.app._overlay_items, ["Maracana"])
        self.assertEqual(self.app._overlay_input_mode, "keyboard")

    def test_backspace_and_tab(self) -> None:
        app = self.app
        app.type_keys(VK_M, VK_A, VK_BACK)
        self.assertEqual(app._overlay_stadium_query, "m")
        app.type_keys(VK_BACK)
        app.type_keys(VK_TAB)
        self.assertEqual(app._overlay_stadium_group, "")
        app.type_keys(VK_TAB, shift=True)
        self.assertIsNone(app._overlay_stadium_group)

    def test_delete_clears_search_and_country(self) -> None:
        app = self.app
        app.type_keys(VK_TAB)
        app.type_keys(VK_M, VK_A)
        self.assertEqual((app._overlay_stadium_group, app._overlay_stadium_query), ("", "ma"))
        app.type_keys(VK_DELETE)
        self.assertIsNone(app._overlay_stadium_group)
        self.assertEqual(app._overlay_stadium_query, "")
        self.assertEqual(len(app._overlay_items), len(STADIUMS))
        app.type_keys(VK_DELETE, VK_R)                 # typing goes on from empty
        self.assertEqual(app._overlay_stadium_query, "r")

    def test_typing_off_the_list_step_is_dropped(self) -> None:
        self.app._overlay_tab_index = 2
        self.app.type_keys(VK_M)
        self.assertEqual(self.app._overlay_stadium_query, "")

    def test_typing_runs_every_tick(self) -> None:
        self.app._overlay_typed_queue.append((VK_M, False))
        self.app.tick()
        self.assertEqual(self.app._overlay_stadium_query, "m")


class GamepadBrowserTests(_InputTestBase):
    def test_triggers_cycle_country_on_list_step_only(self) -> None:
        app = self.app
        app.press_button(PAD_RIGHT_TRIGGER)
        self.assertEqual(app._overlay_stadium_group, "")
        self.assertEqual(app._overlay_tab_index, 1)
        app.press_button(PAD_LEFT_TRIGGER)
        self.assertIsNone(app._overlay_stadium_group)
        app._overlay_wizard_phase = "police"
        app.press_button(PAD_RIGHT_TRIGGER)
        self.assertIsNone(app._overlay_stadium_group)

    def test_dpad_left_right_no_longer_change_country(self) -> None:
        app = self.app
        app.press_button(XINPUT_GAMEPAD_DPAD_RIGHT)
        self.assertIsNone(app._overlay_stadium_group)
        app.press_button(XINPUT_GAMEPAD_DPAD_LEFT)
        self.assertIsNone(app._overlay_stadium_group)
        self.assertEqual(app._overlay_tab_index, 1)

    def test_triggers_change_country_with_the_keyboard_open(self) -> None:
        app = self.app
        app.press_button(XINPUT_GAMEPAD_Y)
        app.press_button(PAD_RIGHT_TRIGGER)
        self.assertEqual(app._overlay_stadium_group, "")
        self.assertTrue(app._overlay_osk_open)
        self.assertEqual(app._overlay_osk_focus, 10)

    def test_page_keys_cycle_country_on_list_step(self) -> None:
        app = self.app
        app.press_key(VK_NEXT)
        self.assertEqual(app._overlay_stadium_group, "")
        app.press_key(VK_NEXT)
        self.assertEqual(app._overlay_stadium_group, "ARG")
        app.press_key(VK_PRIOR)
        self.assertEqual(app._overlay_stadium_group, "")
        self.assertEqual(app._overlay_tab_index, 1)

    def test_page_keys_change_country_with_the_keyboard_open(self) -> None:
        app = self.app
        app._set_osk_open(True)
        app.press_key(VK_NEXT)
        self.assertEqual(app._overlay_stadium_group, "")
        self.assertTrue(app._overlay_osk_open)
        app.press_key(VK_PRIOR)
        self.assertIsNone(app._overlay_stadium_group)

    def test_page_keys_change_country_when_the_search_finds_nothing(self) -> None:
        app = self.app
        app.type_keys(VK_A, VK_A, VK_A, VK_A, VK_A)       # no stadium matches
        self.assertEqual(app._overlay_items, [])
        app.press_key(VK_NEXT)
        self.assertEqual(app._overlay_stadium_group, "")
        app.press_key(VK_NEXT)
        self.assertEqual(app._overlay_stadium_group, "ARG")

    def test_page_keys_still_page_other_lists(self) -> None:
        app = self.app
        app._overlay_tab_index = 2           # Movies: no country strip there
        app._overlay_items = [f"m{i}" for i in range(60)]
        app._overlay_item_count = 60
        app.press_key(VK_NEXT)
        self.assertIsNone(app._overlay_stadium_group)
        self.assertGreater(app._overlay_selected_index, 0)

    def test_rt_held_repeats(self) -> None:
        app = self.app
        app.gp_edge = app.gp_raw = PAD_RIGHT_TRIGGER
        app.tick(0.30)              # the press: Other
        app.gp_edge = 0
        app.tick(0.15)              # 0.30 s held: no repeat yet
        self.assertEqual(app._overlay_stadium_group, "")
        app.tick(0.01)              # 0.45 s held: first repeat
        self.assertEqual(app._overlay_stadium_group, "ARG")

    def test_keyboard_right_still_switches_tab(self) -> None:
        self.app.press_key(VK_RIGHT)
        self.assertEqual(self.app._overlay_tab_index, 2)

    def test_y_tap_opens_keyboard_and_hold_clears(self) -> None:
        app = self.app
        app.press_button(XINPUT_GAMEPAD_Y)
        self.assertTrue(app._overlay_osk_open)
        self.assertEqual(app._overlay_osk_focus, 10)
        self.assertTrue(app.last_browser().keyboard_visible)
        app._overlay_osk_open = False
        app._set_stadium_query("mar")
        app._cycle_stadium_country(1)
        app.clock += 1.0
        app.gp_edge = app.gp_raw = XINPUT_GAMEPAD_Y
        app.tick(0.1)
        app.gp_edge = 0
        for _ in range(7):
            app.tick(0.1)
        self.assertEqual((app._overlay_stadium_query, app._overlay_stadium_group), ("", None))
        app.gp_raw = 0
        app.tick()
        self.assertFalse(app._overlay_osk_open)   # the hold's release opens nothing

    def test_osk_navigation_and_keys(self) -> None:
        app = self.app
        app.press_button(XINPUT_GAMEPAD_Y)
        app.press_button(XINPUT_GAMEPAD_A)
        self.assertEqual(app._overlay_stadium_query, "q")
        self.assertIsNone(app._overlay_wizard_phase)            # A typed, it didn't pick a stadium
        app.press_button(XINPUT_GAMEPAD_X)
        self.assertEqual(app._overlay_stadium_query, "")
        app.press_button(XINPUT_GAMEPAD_DPAD_RIGHT)
        self.assertEqual(app._overlay_osk_focus, 11)
        self.assertIsNone(app._overlay_stadium_group)           # D-pad moved the key, not the country
        app.press_button(XINPUT_GAMEPAD_DPAD_DOWN)             # W -> A (ties go to the lower id)
        self.assertEqual(app._overlay_osk_focus, 20)
        self.assertEqual(app._overlay_selected_index, 0)
        app.press_button(XINPUT_GAMEPAD_A)
        self.assertEqual(app._overlay_stadium_query, "a")
        app._overlay_osk_focus = 41                             # Done
        app.press_button(XINPUT_GAMEPAD_A)
        self.assertFalse(app._overlay_osk_open)
        self.assertEqual(app._overlay_stadium_query, "a")

    def test_a_on_the_keyboard_does_not_press_the_select_button(self) -> None:
        # set_menu_activate_down drives #hero-btn's press animation: A / Enter
        # typing a key must not animate "select stadium".
        app = self.app
        app.press_button(XINPUT_GAMEPAD_Y)
        app.inj.activate_down.clear()
        app.press_button(XINPUT_GAMEPAD_A)
        app.press_key(VK_RETURN)
        self.assertEqual(app._overlay_stadium_query, "qq")
        self.assertNotIn(True, app.inj.activate_down)
        app._set_osk_open(False)
        app.gp_edge = app.gp_raw = XINPUT_GAMEPAD_A   # keyboard closed: A still presses it
        app.tick()
        self.assertIn(True, app.inj.activate_down)

    def test_a_held_after_done_does_not_press_the_select_button(self) -> None:
        app = self.app
        app.press_button(XINPUT_GAMEPAD_Y)
        app._overlay_osk_focus = 41                   # Done
        app.inj.activate_down.clear()
        app.gp_edge = app.gp_raw = XINPUT_GAMEPAD_A
        app.tick()                                    # Done: the keyboard closes
        self.assertFalse(app._overlay_osk_open)
        app.gp_edge = 0
        app.tick()                                    # A still held
        self.assertNotIn(True, app.inj.activate_down)
        app.gp_raw = 0
        app.tick()                                    # released
        app.gp_edge = app.gp_raw = XINPUT_GAMEPAD_A
        app.tick()                                    # a new press does
        self.assertIn(True, app.inj.activate_down)

    def test_b_closes_the_keyboard_first(self) -> None:
        app = self.app
        app.press_button(XINPUT_GAMEPAD_Y)
        app.press_button(XINPUT_GAMEPAD_B)
        self.assertFalse(app._overlay_osk_open)
        self.assertTrue(app._d3d_menu_visible)
        self.assertFalse(app._overlay_scope_phase)
        self.assertEqual(app._overlay_tab_index, 1)

    def test_escape_closes_the_keyboard_first(self) -> None:
        app = self.app
        app.press_button(XINPUT_GAMEPAD_Y)
        app.press_key(VK_ESCAPE)
        self.assertFalse(app._overlay_osk_open)
        self.assertFalse(app._overlay_scope_phase)

    def test_arrow_keys_and_enter_drive_the_open_keyboard(self) -> None:
        app = self.app
        app.press_button(XINPUT_GAMEPAD_Y)
        app.press_key(VK_DOWN)
        self.assertEqual(app._overlay_osk_focus, 20)
        app.press_key(VK_RIGHT)
        self.assertEqual(app._overlay_tab_index, 1)
        self.assertEqual(app._overlay_osk_focus, 21)
        app.press_key(VK_RETURN)
        self.assertEqual(app._overlay_stadium_query, "s")
        self.assertIsNone(app._overlay_wizard_phase)

    def test_shoulder_switches_tab_and_closes_keyboard(self) -> None:
        app = self.app
        app.press_button(XINPUT_GAMEPAD_Y)
        app.press_button(XINPUT_GAMEPAD_RIGHT_SHOULDER)
        self.assertEqual(app._overlay_tab_index, 2)
        self.assertFalse(app._overlay_osk_open)


class MouseBrowserEventTests(_InputTestBase):
    def test_mouse_chip_and_key_events(self) -> None:
        app = self.app
        app.click(12, 2)                     # third chip: Argentina
        self.assertEqual(app._overlay_stadium_group, "ARG")
        app.click(13, 1)                     # ▶
        self.assertEqual(app._overlay_stadium_group, "BRA")
        app.click(13, 0)                     # ◀
        self.assertEqual(app._overlay_stadium_group, "ARG")
        app.click(12, 7)                     # empty slot: nothing
        self.assertEqual(app._overlay_stadium_group, "ARG")
        app.click(14, 0)                     # the search field
        self.assertTrue(app._overlay_osk_open)
        app.click(15, 12)                    # "e"
        self.assertEqual(app._overlay_stadium_query, "e")
        self.assertEqual(app._overlay_osk_focus, 12)
        app.click(15, 41)                    # Done
        self.assertFalse(app._overlay_osk_open)

    def test_browser_events_ignored_off_the_list_step(self) -> None:
        app = self.app
        app._overlay_tab_index = 2
        app.click(12, 1)
        app.click(14, 0)
        self.assertIsNone(app._overlay_stadium_group)
        self.assertFalse(app._overlay_osk_open)


if __name__ == "__main__":
    unittest.main()
