from __future__ import annotations

import ctypes
import queue
from collections import deque
import random
import sys
import threading
import time
import tkinter as tk
from time import perf_counter
from ctypes import wintypes

from PIL import Image, ImageTk

from . import __version__ as APP_VERSION
from .fifa_session_report import FifaSessionReport
from .asset_runtime import AssetRuntime
from .db_patcher import restore_stadium_names
from .assignment_runtime import AssignmentRuntime
from .camera_runtime import CameraPreset, CameraRuntime
from .chants_runtime import ChantsRuntime, MciAudioPlayer
from .entrance_runtime import TeamEntranceRuntime
from .discord_rpc_runtime import DiscordRPCRuntime, StadiumPreviewUploader
from .fifa_db import FifaDatabase
from .file_tools import checkdirs, checkver, copy, copy_if_exists, extra_setup, set_access_logger
from .gamepad_bridge_runtime import VGAMEPAD_IMPORT_ERROR, GamepadBridgeRuntime
from .hidhide_runtime import HidHideRuntime
from .ingame_menu_runtime import InGameMenuRuntime
from .safe_loading_runtime import SafeLoadingRuntime
from .kit_classic import KitClassicRuntime
from .kit_mixer import KitMixRuntime
from .match_string_patcher import MatchStringPatchCoordinator, StadiumDbNamePatchCoordinator
from .memory_access import Memory
from .movie_preview_runtime import MoviePreviewRuntime
from .overlay_dashboard import DashboardFeed
from .localization import LocalizationManager
from .offsets import Offsets
from .settings_editor import SettingsAreaEditor
from .settings_store import SettingsStore
from .stadium_runtime import StadiumRuntime
from .substitution_runtime import SubstitutionRuntime
from .update_checker import GithubReleaseChecker
from .win32_types import RECT, POINT
from . import window_fit

from .app_localization import LocalizationMixin
from .app_logging import LogMixin
from .app_ui import UIMixin
from .app_overlay import OverlayMixin
from .app_game import GameMixin
from .app_settings import SettingsMixin
from .app_plugins import PluginsTabMixin
from .app_bh_check import BhCheckMixin


class Server16App(LocalizationMixin, LogMixin, UIMixin, PluginsTabMixin, BhCheckMixin, OverlayMixin, GameMixin, SettingsMixin, tk.Tk):
    UPDATE_REPO_OWNER = "michelMK45"
    UPDATE_REPO_NAME = "CG-File-Server-16---Python-Port"
    # Official upstream repos for the two optional drivers the Gamepads tab
    # can install -- linked next to their Install/Uninstall Driver buttons
    # so a user who doesn't trust a random "Install Driver" click can verify
    # the project themselves before accepting the UAC prompt.
    VIGEMBUS_REPO_URL = "https://github.com/nefarius/ViGEmBus"
    HIDHIDE_REPO_URL = "https://github.com/nefarius/HidHide"

    def __init__(self, splash=None) -> None:
        super().__init__()
        self._launch_splash = splash
        self.protocol("WM_DELETE_WINDOW", self.on_close)
        self.withdraw()
        self.base_dir = self._resolve_base_dir()
        self.resource_dir = self._resolve_resource_dir()
        self.icon_path = self._resolve_icon_path()
        self._window_icon_image = None
        self.log_path = self.base_dir / "runtime" / "server16.log"
        self.log_path.parent.mkdir(parents=True, exist_ok=True)
        self.settings = SettingsStore(self.base_dir / "runtime" / "settings.json")
        # main() makes this process per-monitor DPI aware so GetCursorPos/
        # ScreenToClient return real screen pixels (see main()'s comment). A
        # side effect: Tk auto-derives its font/widget scaling from the
        # monitor's *real* DPI once it sees this process is DPI aware,
        # enlarging fonts/padding — but every geometry("WxH") call in this
        # app (app_ui.py, dialogs.py, settings_editor.py) is a literal pixel
        # count that doesn't grow to match, so the window box clips its own
        # (now bigger) content, hiding buttons at the top/bottom. Pin Tk's
        # base scaling to the traditional 96-DPI value, independent of the
        # process's real DPI, and layer the user's saved zoom level (see
        # app_ui.py's _apply_ui_zoom / the zoom buttons) on top of that fixed
        # base rather than on whatever the monitor happens to report.
        self._base_tk_scaling = 96 / 72
        self.tk.call("tk", "scaling", self._base_tk_scaling * self.settings.ui_zoom)
        self.show_stadium_loading_var = tk.BooleanVar(value=self.settings.show_stadium_loading_notification)
        self.auto_apply_substitution_var = tk.BooleanVar(value=self.settings.auto_apply_substitution_count)
        self.legacy_features_var = tk.BooleanVar(value=self.settings.legacy_features)
        self.show_overlay_var = tk.BooleanVar(value=self.settings.show_overlay)
        self.overlay_injection_var = tk.BooleanVar(value=self.settings.overlay_injection)
        self.kit_hotkeys_var = tk.BooleanVar(value=self.settings.kit_hotkeys_enabled)
        # Settings tab > Controls (input_bindings.py). Swapped whole, never
        # changed in place: the hotkey poll thread and the keyboard hook read
        # it from their own threads (see _set_input_bindings).
        self.input_bindings = self.settings.input_bindings
        self.keep_open_var = tk.BooleanVar(value=self.settings.keep_open_on_game_close)
        self.auto_clean_cache_var = tk.BooleanVar(value=self.settings.auto_clean_cache_on_startup)
        self.overlay_performance_mode_var = tk.BooleanVar(value=self.settings.overlay_performance_mode)
        self.random_stadium_selection_var = tk.BooleanVar(value=self.settings.random_stadium_selection)
        self.localization = LocalizationManager(self.resource_dir / "server16_py" / "locales", self.settings.language)
        if self._launch_splash is not None:
            self._launch_splash.set_message(self.tr("splash.starting"))
        self.log_backup_path = self.log_path.with_suffix(".previous.log")
        self._prepare_runtime_log()
        # Taken before anything can render a preview: the startup cache cleanup
        # only deletes files older than this (_start_previous_session_cache_cleanup).
        self._session_started_at = time.time()
        self.offsets = Offsets.load()
        self.memory = Memory()
        # Per-FIFA-session diagnostic zip in runtime/diagnostics (fifa_session_report.py).
        self.fifa_session_report = FifaSessionReport(self.base_dir, APP_VERSION, self.log_from_any_thread)
        self.pagechange = False
        self.skillgamechange = False
        self._left_match_reset_done = False
        self._match_loading_since_kickoff = False
        self.bumperpagechange = False
        self.matchstarted = False
        self.lastpagename = ""
        # F12 Dashboard "Activity": the last toasts (fed by _show_toast_notification).
        self.dashboard_feed = DashboardFeed()
        self.curstad = ""
        self.StadName = ""
        self.ScoreboardStadName = ""
        self.stadmovie = False
        # Set when apply_movie_runtime waits for a running stadium copy (asset_runtime.resume_deferred_movie).
        self._movie_apply_after_stadium = False
        self.CCount = "0"
        self.injID = "176"
        self.PoliceNum = "4"
        self.HID = ""
        self.AID = ""
        self.STADID = ""
        self.TOURNAME = ""
        self.TOURROUNDID = ""
        self.LEAGUEID = ""
        self.derby = ""
        self.tvlogoscoreboardtype = "default"
        self._tvlogo_assignment_type = ""
        self._tvlogo_installed_source = None
        self._scoreboard_installed_source = None
        self._scoreboard_assignment_type = ""
        self._movie_assignment_type = ""
        self._stadium_assignment_type = ""
        self._overlay_scope_phase = False
        self._overlay_selected_scope: str | None = None
        self._last_runtime_signature = None
        # Keyed per trace_name (HT-HID, HT-AID, S-FIRST, ...) -- see
        # _try_read_context_int's own docstring/comment for why a single
        # shared slot silently defeated this de-duplication: refresh_live_context
        # checks up to 8 different fields every cycle, and a single shared
        # "last message" got overwritten by whichever field was checked most
        # recently, so every field logged (message + a full 8-line pointer
        # trace dump) on essentially every poll tick during pre-match menus.
        self._last_context_error: dict[str, str] = {}
        self._closing = False
        self._poll_job = None
        self._stats_job = None
        self._kickoff_retry_job = None
        self._overlay_job = None
        self._gamepad_tab_job = None
        self._gamepad_activity_job = None
        self._kickoff_retry_remaining = 0
        self._attached_once = False
        self._logs_visible = False
        self._kickoff_generation = 0
        # Match preparation (see GameMixin._handle_page_transition): the
        # (HID, AID, TOUR, ROUND) the runtime was auto-applied for on
        # KickOffHub, kept until the match starts loading, so returning to
        # KickOffHub from Team Management/Settings does not reload the stadium.
        self._match_prep_context: tuple[str, str, str, str] | None = None
        self._match_prep_ignored_context: tuple[str, str, str, str] | None = None
        self._kickoff_revisit = False
        # Slot-id rewrites done during the current KickOffHub revisit (see
        # GameMixin._keep_stadium_slot_id_on_revisit); capped per revisit.
        self._revisit_slot_rewrites = 0
        # Set on Career/Tournament's post-match career/Results page; the next
        # FluxHub then restores the scoreboard crests (see app_game.py).
        self._career_results_seen = False
        # Tracks whether the scoreboardstdname loading notification
        # (app_game.py's _start_scoreboard_name_progress /
        # _finish_scoreboard_name_progress) is currently showing, so the
        # Team Entrance trigger (see _start_team_entrance below) can hide it
        # the instant it fires -- reaching that trigger means we're already
        # in the stadium/walkout scene, so the notification has nothing
        # left worth reporting on screen.
        self._scoreboard_name_progress_active = False
        self._scoreboard_name_progress_std_name: str | None = None
        self._scoreboard_name_progress_injid: str | None = None
        self._active_ball_runtime: dict | None = None
        self._active_adboard_injected_files: list[str] = []
        self._entrance_sequence = 0
        self._overlay_up_down = False
        self._overlay_down_down = False
        self._overlay_left_down = False
        self._overlay_right_down = False
        self._overlay_escape_down = False
        self._overlay_pgup_down = False
        self._overlay_pgdn_down = False
        self._overlay_home_down = False
        self._overlay_end_down = False
        self._overlay_enter_down = False
        self._overlay_mouse_left_down = False
        self._overlay_mouse_wheel_steps = 0
        # Physical left-button state as captured by the WH_MOUSE_LL hook —
        # see _sync_rmlui_menu_mouse_feed for why this is preferred over
        # GetAsyncKeyState(VK_LBUTTON) polling while the menu is open.
        self._overlay_mouse_left_hook_down = False
        # Which hint bar the overlay menu should show — "keyboard" or
        # "gamepad", updated to whichever device was used most recently (see
        # _sync_d3d_menu_input / _sync_rmlui_menu_mouse_feed) and pushed to
        # the DLL via D3DOverlayInjector.set_input_mode().
        self._overlay_input_mode = "keyboard"
        self._overlay_mouse_last_pos: tuple[int, int] | None = None
        self._kit_hotkey_ready_at = 0.0
        self._kit_cycle_task_running = False
        # F11's fifth step, "Team combination": F7-F10 then step the teams'
        # Kits > Team combinations instead of kit sets of self.kitmix_kittype
        # (see _cycle_kit_type in app_overlay.py). Picking a kit type in the
        # Kits tab turns it off again.
        self._kit_hotkey_team_mode = False
        # The side the gamepad's picked-side kit hotkeys step (right stick
        # left / right picks it — _pick_kit_hotkey_side), and whether the
        # last kit hotkey came from the gamepad (the carousel's legend).
        self._kit_hotkey_side = "home"
        self._kit_hotkey_by_pad = False
        # F7-F10 (kit-cycle carousel) and F11 (kit-type change) notifications
        # now render as two independent, stackable panels (see CLAUDE.md's
        # kit-cycling carousel section) — each needs its own hide-timer job
        # so showing one doesn't cancel/steal the other's pending auto-hide.
        self._kit_carousel_hide_job = None
        self._kit_carousel_shown_at = 0.0
        self._kit_type_hide_job = None
        self._kit_type_shown_at = 0.0
        # Last-seen menu_event_seq, so _handle_rmlui_menu_event only reacts to
        # a NEW click/scroll event rather than replaying the same one every
        # 80ms tick (see cgfs16_rmlui_menu.cpp's MenuEventListener).
        self._rmlui_menu_event_last_seq = 0
        self._overlay_dblclick_last_time = 0.0
        self._overlay_dblclick_last_index = -1
        self._overlay_blocked_key_down = set()
        self._mouse_hook = None
        self._mouse_hook_proc = None
        self._mouse_hook_thread: threading.Thread | None = None
        self._mouse_hook_thread_id = 0
        self._keyboard_hook = None
        self._keyboard_hook_proc = None
        self._keyboard_hook_thread: threading.Thread | None = None
        self._keyboard_hook_thread_id = 0
        # Edge latch for the keyboard hook's navigation keys (arrows/Enter/
        # Esc/PgUp/PgDn/Home/End) — _keyboard_proc adds a vk here on
        # WM_KEYDOWN and never removes it; only _consume_overlay_key_edge
        # (its consumer) clears it. Needed alongside the plain level set
        # above (_overlay_blocked_key_down) because a level comparison
        # (down this Tk tick, not down last Tk tick) can miss a press
        # entirely if its whole down+up cycle completes inside one ~40ms Tk
        # gap — reported live 2026-09-14 as needing several presses before
        # one registers.
        self._overlay_key_edge_pending: set[int] = set()
        # Lightweight, hook-free reliability fix for F12 (open the overlay)
        # and the F7-F11 kit hotkeys — see _hotkey_poll_thread_func in
        # app_overlay.py. Deliberately NOT a WH_KEYBOARD_LL hook: an
        # always-installed low-level hook was tried first (2026-09-14) and
        # reverted the same day after live testing showed it made FIFA's own
        # menu navigation feel sluggish on team-select/pre-kickoff screens —
        # see CLAUDE.md §7.
        self._hotkey_poll_thread: threading.Thread | None = None
        self._hotkey_poll_stop = threading.Event()
        # Same edge-latch reasoning as _overlay_key_edge_pending above, fed
        # by the poll thread instead of the keyboard hook — see
        # _consume_hotkey_edge. One latch per consumer: the overlay's keys
        # and the kit hotkeys' (_consume_kit_hotkey_edge), which may share
        # a key (Settings > Controls, one on the press, one held).
        self._overlay_hotkey_edge_pending: set[int] = set()
        self._kit_hotkey_edge_pending: set[int] = set()
        self._overlay_b_close_pending = False
        self._overlay_toggle_ready_at = 0.0
        self._overlay_tab_ready_at = 0.0
        self._overlay_combo_latched = False
        self._overlay_gp_prev_buttons = 0
        # Continuous-poll gamepad thread + latch (see
        # _install_gamepad_poll_thread in app_overlay.py) — same reliability
        # fix as the hotkey poll thread above, applied to the D3D menu's
        # gamepad buttons/DPAD, which used to be sampled only once per Tk
        # tick with no latching at all.
        self._gamepad_poll_thread: threading.Thread | None = None
        self._gamepad_poll_stop = threading.Event()
        self._gamepad_poll_lock = threading.Lock()
        self._overlay_gp_latched_buttons = 0
        self._overlay_gp_raw_buttons = 0
        self._overlay_gp_raw_rx = 0
        self._overlay_gp_raw_ry = 0
        self._overlay_gp_raw_ly = 0
        self._overlay_gp_raw_lx = 0
        self._overlay_gp_left_pressed_at = 0.0
        self._overlay_gp_right_pressed_at = 0.0
        # Press/hold/tap state of each key and gamepad binding
        # (input_bindings.BindingTracker, by action): the menu's (F12 / F12
        # held, Start-hold / Select-hold by default) and the kit hotkeys'.
        # Reset whenever the bindings change.
        self._overlay_key_trackers: dict = {}
        self._overlay_pad_trackers: dict = {}
        self._kit_key_trackers: dict = {}
        self._kit_pad_trackers: dict = {}
        # The kit hotkeys' own gamepad latch, fed by the same poll thread as
        # _overlay_gp_latched_buttons (one consumer per latch), and the kit
        # presses waiting out _kit_hotkey_ready_at.
        self._kit_gp_latched_buttons = 0
        self._kit_hotkey_pending: set[str] = set()
        # False until _sync_kit_hotkeys has primed its trackers with the
        # current state of the keys and the pad after a pause in its reads.
        self._kit_input_primed = False
        # Gamepad Y on the Stadiums list: tap opens the on-screen keyboard, a
        # 0.6s hold clears search + country (_clear_stadium_browser) — same
        # press/hold-latch pattern as Start above, resolved on release.
        self._overlay_gp_y_pressed_at = 0.0
        self._overlay_gp_y_hold_latched = False
        self._overlay_gp_rstick_repeat_at = 0.0
        self._overlay_gp_lstick_repeat_at = 0.0
        self._overlay_gp_lstick_prev_in_zone = False
        # Left stick X axis (Team Kits editor left/right) — same entered-zone-
        # then-repeat pattern as the Y axis above, in its own state.
        self._overlay_gp_lstick_lr_prev_in_zone = False
        self._active_gamepad_index = 0
        # Order = tab index in the DLL (cgfs16_rmlui_menu.cpp TAB_*, menu.rml
        # #tab0..#tab5). "dashboard" went in first on 2026-12-17; Python and the
        # DLL must ship in the same build.
        self._overlay_tab_names = ["dashboard", "scoreboards", "stadiums", "movies", "tvlogos", "kits"]
        self._overlay_tab_index = 0
        self._overlay_wizard_phase: str | None = None
        self._overlay_wizard_stadium: str | None = None
        self._overlay_wizard_police: str | None = None
        self._overlay_wizard_pitch: str | None = None
        self._overlay_wizard_net: str | None = None
        self._overlay_wizard_goalpost: str | None = None
        # Serializes the 32-bit renders behind the goalpost-texture wizard
        # step's preview — see _resolve_goalpost_texture_menu_preview.
        self._overlay_goalpost_render_lock = threading.Lock()
        self._overlay_selected_kittype: str | None = None
        self._overlay_kit_sets_cache: list[dict | None] = []
        self._overlay_kit_preview_cache: dict[str, str] = {}
        self._overlay_kit_preview_pending: set[str] = set()
        # Kits tab: Team Kits / Custom Kits chooser and the Team Kits editor
        # (wizard phase "teamkits") — see _enter_kits_mode in app_overlay.py.
        self._overlay_kit_mode_last = "team"
        self._overlay_team_kit_sides = None
        self._overlay_team_kit_rows: list[tuple[int, int]] = []
        self._overlay_team_kit_repeat_at = 0.0
        # The editor's kit drawings (_team_kit_art in app_overlay.py): finished
        # ones by (kind, source path), and the render queue its worker drains.
        self._overlay_team_kit_art: dict[tuple, str] = {}
        self._overlay_team_kit_art_dirty = False
        self._overlay_team_kit_jobs: list[tuple] = []
        self._overlay_team_kit_job_keys: set[tuple] = set()
        self._overlay_team_kit_job_lock = threading.Lock()
        self._overlay_team_kit_worker: threading.Thread | None = None
        self._overlay_list_header: str = ""
        # Stadiums list step: country strip + search + on-screen keyboard
        # (_publish_stadium_browser in app_overlay.py). Session-scoped: reset
        # whenever the overlay opens/closes or the tab changes. group None =
        # All, "" = names with no country prefix.
        self._overlay_stadium_group: str | None = None
        self._overlay_stadium_query = ""
        self._overlay_osk_open = False
        self._overlay_osk_focus = 10
        self._overlay_chip_window_base = 0
        # (cache key, catalog entries, country chips) — see
        # _overlay_stadium_catalog_and_chips; dropped on every F12 open.
        self._overlay_stadium_catalog_cache = None
        # Keys typed on the Stadiums list step: (vk, shift) queued by the
        # keyboard hook's thread, drained on the Tk tick
        # (_drain_overlay_typing); the VKs whose press the hook ate.
        self._overlay_typed_queue: deque[tuple[int, bool]] = deque()
        self._overlay_typing_keys_down: set[int] = set()
        self._overlay_country_repeat_at = 0.0
        self._overlay_osk_repeat_at = 0.0
        self._overlay_gp_osk_prev_dir = ""
        # A / Enter press that began on the on-screen keyboard: no "select"
        # button animation until released (see set_menu_activate_down).
        self._overlay_activate_is_typing = False
        self._d3d_menu_visible = False
        self._overlay_items: list[str] = []
        # Real stadium name per row of the Stadiums list (rows show a title).
        self._overlay_stadium_names: list[str] = []
        self._overlay_stadium_row_flags: list[str] = []
        # Resolved row-thumbnail path per stadium name, for the Stadiums tab's
        # per-row image (Phase 3 visual redesign) — stadium names/preview
        # images are stable for the lifetime of a session, so this is a
        # plain unbounded dict, unlike the DLL's own bounded LRU texture
        # cache (which holds actual GPU textures, not path strings).
        self._overlay_stadium_thumb_cache: dict[str, str] = {}
        self._overlay_item_count     = 0
        self._overlay_selected_index = 0
        self._overlay_scroll_offset  = 0
        self._overlay_window_base    = 0
        self._overlay_visible_rows   = 20
        self._overlay_nav_ready_at   = 0.0
        self._overlay_nav_repeat_at  = 0.0
        self._fifa_hwnd = 0
        self._fifa_hwnd_checked_at = 0.0
        self._worker_queue: queue.Queue[tuple] = queue.Queue()
        self._worker_poll_job = None
        self._stadium_task_running = False
        self._stadium_task_signature = None
        self._stadium_task_request_key = None
        self._last_stadium_applied_signature = None
        # Manual stadium-picker state (only used while
        # random_stadium_selection_var is unchecked and the current
        # assignment resolves to more than one valid stadium) — see
        # StadiumRuntime._open_stadium_picker / apply_stadium_runtime.
        self._stadium_picker_pending = False
        self._stadium_picker_signature = None
        self._stadium_picker_resolved = False
        self._stadium_picker_chosen: str | None = None
        # The in-game CGFS16 menu's "Estadio del partido" lives in settings.ini [ForcedStadium]
        # (ingame_menu_runtime.read_forced_stadium / StadiumRuntime._ingame_menu_choice).
        # Remembers the last stadium_signature actually decided by the
        # picker (picked, or closed/cancelled -> random fallback) plus what
        # was decided for it -- unlike _stadium_picker_pending/_resolved
        # (one-shot flags cleared the moment apply_stadium_runtime consumes
        # them), this survives so a LATER re-entrant apply_stadium_runtime
        # call for the exact same signature (e.g. app_game.py's KickOffHub
        # retry loop re-triggering apply_all_runtime as AID keeps resolving
        # after HID already has, changing the (HID,AID,TOUR,ROUND) tuple
        # refresh_live_context gates on even though stadium_signature itself
        # -- which excludes AID -- is unchanged) reuses that decision instead
        # of popping a brand-new picker on top of one the player just closed.
        self._stadium_picker_decided_signature = None
        self._stadium_picker_decided_stadium: str | None = None
        self._stadium_picker_candidates: list[str] = []
        self._stadium_picker_index = 0
        self._stadium_picker_nav_repeat_at = 0.0
        self._stadium_picker_event_last_seq = 0
        # Latch gamepad A/B confirm-cancel until the button is released,
        # same reasoning/pattern as _overlay_b_close_pending above: resolving
        # immediately on the press edge hides the picker (stadium_picker_visible=0)
        # the same frame, and HookedPresent's XInputEnable(TRUE) can fire while
        # the button is still physically held, leaking that same press to FIFA.
        self._stadium_picker_gp_confirm_pending: str | None = None
        self._stadium_picker_gp_cancel_pending = False
        self.labels = {}
        self.stat_title_labels = {}
        self.info_labels = {}
        self.module_vars = {}
        self.module_checks = {}
        self.module_category_labels = {}
        self.module_states = {}
        self.log_widget = None
        self.logs_frame = None
        self.check_update_button = None
        self.check_update_button_wrap = None
        self.check_update_badge = None
        self.locate_fifa_button = None
        self.launch_fifa_button = None
        self.assign_scoreboard_button = None
        self.assign_movie_button = None
        self.substitution_confirm_button = None
        # Substitutions/bench through dinput8 L9's ini (app_ui._refresh_extender_state).
        self._substitution_legacy_frame = None
        self._substitution_l9_frame = None
        self.l9_confirm_button = None
        self.l9_subs_entry = None
        self.l9_bench_entry = None
        self.l9_subs_var = None
        self.l9_bench_var = None
        self.legacy_features_switch = None
        self.extender_status_label = None
        self._extender_status = None
        self._l9_mode = False
        self._l9_game_running = False
        self._l9_save_message = ""
        # Plugins tab (app_plugins.py): plugins switched while this FIFA session runs (no icon for
        # them until FIFA restarts) and whether FIFA is running, as poll_process last saw it.
        self._plugins_toggled: set[str] = set()
        self._plugins_game_running = False
        self._plugins_icons_ready = False   # set by the delayed check after FIFA starts
        self._plugins_session = 0
        self._plugins_rows_frame = None
        self.plugins_tab = None
        self.exclude_competition_button = None
        self.log_status_label = None
        self.log_autofollow_checkbox = None
        self._log_autofollow_var: tk.BooleanVar | None = None
        self._log_filter_pointer_trace = False
        self._log_filter_pointer_trace_var: tk.BooleanVar | None = None
        self._log_filter_discord_rpc = False
        self._log_filter_discord_rpc_var: tk.BooleanVar | None = None
        self.log_follow_button = None
        self.language_label = None
        self.language_combo = None
        self.zoom_label = None
        self.zoom_value_label = None
        self.zoom_out_button = None
        self.zoom_in_button = None
        self.zoom_toggle_button = None
        self.zoom_restart_hint_label = None
        self._zoom_popup = None
        self.language_var = tk.StringVar(value=self.settings.language)
        self._log_autofollow = True
        self.ui_root = None
        self.tabview = None
        self.dashboard_tab = None
        self.logs_tab = None
        self.audio_tab = None
        self.camera_tab = None
        self.setup_tab = None
        self.kits_tab = None
        self.settings_tab = None
        self.notification_switch = None
        self.kit_hotkeys_switch = None
        self.keep_open_switch = None
        self.auto_clean_cache_switch = None
        self.overlay_switch = None
        self.overlay_injection_switch = None
        self.performance_mode_switch = None
        self.random_stadium_switch = None
        self._settings_canvas = None
        self._settings_canvas_body = None
        # Settings tab > Controls card: per action, its widgets (see
        # _build_controls_card), plus the card's own labels/buttons.
        self._controls_rows: dict = {}
        self._controls_texts: list = []
        self._setup_canvas = None
        self._setup_canvas_body = None
        self._gamepads_canvas = None
        self._gamepads_canvas_body = None
        self._assets_canvas = None
        self._assets_canvas_body = None
        self._kits_canvas = None
        self._kits_canvas_body = None
        self._kitsimple_canvas = None
        self._kitsimple_canvas_body = None
        self._kits_sub_notebook = None
        self.kits_classic_subtab = None
        self.kit_classic_view = None
        self.kits_simple_subtab = None
        self.kits_advanced_subtab = None
        self._setup_status_vars: dict = {}
        self._setup_install_vars: dict = {}
        self._assets_extract_vars: dict = {}
        self.banner_title_label = None
        self.help_label = None
        self.page_banner = None
        self.progress_bar = None
        self.progress_text_label = None
        self.progress_value = None
        self.stadium_loading_modal = None
        self.stadium_loading_title = None
        self.stadium_loading_name = None
        self.stadium_loading_detail = None
        self.stadium_loading_value = None
        self.stadium_loading_bar = None
        self._stadium_loading_hwnd = 0
        self._stadium_loading_visible = False
        self._stadium_loading_restore_fullscreen = False
        self._d3d_injector = None
        # FIFA pid already logged as "running without the overlay" (injection off in Settings).
        self._overlay_injection_off_logged_pid = 0
        # Startup page-read logging (app_game.update_page_name): pid whose page
        # name has been read at least once, and pid already logged as "starting".
        self._fifa_page_ready_pid = 0
        self._page_startup_logged_pid = 0
        self._d3d_overlay_shown_at = 0.0
        self._d3d_overlay_hide_job = None
        self._home_crest_png: str = ""
        self._away_crest_png: str = ""
        self._home_crest_png_large: str = ""
        self._away_crest_png_large: str = ""
        self._stadium_loading_hide_job = None
        self.status_pill = None
        self.dashboard_canvas = None
        self.dashboard_scrollbar = None
        self.dashboard_content = None
        self.dashboard_window_id = None
        self._audio_details: dict[str, str] = {}
        self._team_logo_labels: dict[str, tk.Label] = {}
        self._team_logo_images: dict[str, ImageTk.PhotoImage | None] = {}
        self._team_logo_last_id: dict[str, str] = {}
        self._team_crest_pushed_id: dict[str, str] = {}
        self._stadium_preview_label = None
        self._stadium_preview_image: ImageTk.PhotoImage | None = None
        self.stadium_loading_preview = None
        self._stadium_loading_image: ImageTk.PhotoImage | None = None
        self._settings_editors: dict[str, SettingsAreaEditor] = {}
        self._camera_presets: list[CameraPreset] = []
        self._camera_presets_by_name: dict[str, CameraPreset] = {}
        self._camera_preview_cache: dict[tuple[str, str], Image.Image] = {}
        self._camera_preview_render_cache: dict[tuple[str, str, int, int], ImageTk.PhotoImage] = {}
        self._camera_selected_name: str | None = None
        self._camera_preview_source_key: tuple[str, str] | None = None
        self._camera_preview_canvas_window = None
        self.camera_listbox = None
        self.camera_name_label = None
        self.camera_preview_canvas = None
        self.camera_preview_frame = None
        self.camera_preview_image_label = None
        self.camera_preview_status = None
        self.camera_package_label = None
        self.camera_select_button = None
        self.camera_example_var = tk.StringVar(value="")
        self.camera_example_combo = None
        self.camera_instruction_text = None
        self.camera_apply_button = None
        self.camera_library_card = None
        self.camera_preview_card = None
        self.logs_group = None
        self.app_version = APP_VERSION
        self._update_check_in_progress = False
        self._update_available = False
        self._update_checker = GithubReleaseChecker(self.UPDATE_REPO_OWNER, self.UPDATE_REPO_NAME)
        self.chants_thread_started = False
        self._chants_stop = threading.Event()
        self._chants_reset_requested = False
        self._chants_game_active = False
        self._chants_oneshot_stop = None
        self._chants_last_track = None
        self._chants_last_goal_time = 0.0
        self._chants_player: MciAudioPlayer | None = None
        self._chant_track_index = 0
        self._chants_paused = False
        self._chants_target_volume = 0.0
        self._last_score_snapshot = (0, 0)
        self._last_chants_score_snapshot: tuple[int, int] | None = None
        self._chants_resume_after = 0.0
        self._chants_rng = random.Random()
        self._entrance_active = False
        self._entrance_armed = False
        self._entrance_pre_match_guard = False
        self._last_live_score = (0, 0)
        self._last_live_update = ""
        self.assets_runtime = AssetRuntime(self)
        self.match_string_patcher = MatchStringPatchCoordinator(self)
        self.stadium_db_name_patcher = StadiumDbNamePatchCoordinator(self)
        self.stadium_runtime = StadiumRuntime(self)
        self.chants_runtime = ChantsRuntime(self)
        self.entrance_runtime = TeamEntranceRuntime(self)
        self.movie_preview_runtime = MoviePreviewRuntime(self)
        self.assignment_runtime = AssignmentRuntime(self)
        self.camera_runtime = CameraRuntime(self)
        self.gamepad_bridge = GamepadBridgeRuntime(self)
        # HidHide (hidhide_runtime.py) -- a second, optional driver that
        # hides a specific physical gamepad from fifa16.exe specifically.
        # Referenced lazily as self.app.hidhide from GamepadBridgeRuntime
        # (never a constructor dependency) so instantiation order between
        # the two never matters.
        self.hidhide = HidHideRuntime(self)
        self.kit_mixer = KitMixRuntime(self)
        self.kit_classic = KitClassicRuntime(self)
        self.substitution_runtime = SubstitutionRuntime(self)
        # The CGFS16 menu inside FIFA's own UI (cgfs-ingame): menu.txt for it, its saves (menu_out) applied.
        self.ingame_menu = InGameMenuRuntime(self)
        # SERVER 16 Safe Loading: the state files the KickOffHub hook reads while the stadium copies.
        self.safe_loading = SafeLoadingRuntime(self)
        self.safe_loading.start()
        discord_rpc_config = self.settings.data.get("discord_rpc", {})
        client_id = discord_rpc_config.get("client_id", "1495719449700077630")
        self.discord_rpc = DiscordRPCRuntime(client_id, logger=None)
        self._discord_rpc_enabled = discord_rpc_config.get("enabled", False)
        self._discord_rpc_last_presence = None
        _preview_provider = (discord_rpc_config.get("stadium_preview_provider", "discord_webhook") or "discord_webhook").strip().lower()
        _webhook_url = discord_rpc_config.get("stadium_preview_webhook", "")
        _imgur_client_id = (discord_rpc_config.get("stadium_preview_imgur_client_id", "") or "").strip()
        self._stadium_preview_uploader: StadiumPreviewUploader | None = None
        self._rebuild_stadium_preview_uploader()
        if self._discord_rpc_enabled:
            self.discord_rpc.connect()
        self.team_db: FifaDatabase | None = None
        self._team_db_load_token = 0
        self.user32 = ctypes.WinDLL("user32", use_last_error=True)
        self.user32.GetAsyncKeyState.argtypes = [wintypes.INT]
        self.user32.GetAsyncKeyState.restype = wintypes.SHORT
        self.user32.GetForegroundWindow.restype = wintypes.HWND
        self.user32.GetCursorPos.argtypes = [ctypes.POINTER(POINT)]
        self.user32.GetCursorPos.restype = wintypes.BOOL
        self.user32.ScreenToClient.argtypes = [wintypes.HWND, ctypes.POINTER(POINT)]
        self.user32.ScreenToClient.restype = wintypes.BOOL
        self.user32.ClientToScreen.argtypes = [wintypes.HWND, ctypes.POINTER(POINT)]
        self.user32.ClientToScreen.restype = wintypes.BOOL
        self.user32.GetClientRect.argtypes = [wintypes.HWND, ctypes.POINTER(RECT)]
        self.user32.GetClientRect.restype = wintypes.BOOL
        self.user32.WindowFromPoint.argtypes = [POINT]
        self.user32.WindowFromPoint.restype = wintypes.HWND
        self.user32.GetAncestor.argtypes = [wintypes.HWND, ctypes.c_uint]
        self.user32.GetAncestor.restype = wintypes.HWND
        self.user32.IsWindowVisible.argtypes = [wintypes.HWND]
        self.user32.IsWindowVisible.restype = wintypes.BOOL
        self.user32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(RECT)]
        self.user32.GetWindowRect.restype = wintypes.BOOL
        self.user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
        self.user32.GetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int]
        self.user32.GetWindowLongW.restype = ctypes.c_long
        self.user32.SetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_long]
        self.user32.SetWindowLongW.restype = ctypes.c_long
        self.user32.SetWindowPos.argtypes = [
            wintypes.HWND,
            wintypes.HWND,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_uint,
        ]
        self.user32.SetWindowPos.restype = wintypes.BOOL
        self.user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
        self.user32.ShowWindow.restype = wintypes.BOOL
        self.user32.SetForegroundWindow.argtypes = [wintypes.HWND]
        self.user32.SetForegroundWindow.restype = wintypes.BOOL
        self.user32.GetSystemMetrics.argtypes = [ctypes.c_int]
        self.user32.GetSystemMetrics.restype = ctypes.c_int
        self.user32.keybd_event.argtypes = [ctypes.c_ubyte, ctypes.c_ubyte, ctypes.c_uint, ctypes.c_ulong]
        self.user32.keybd_event.restype = None
        self.user32.EnumWindows.argtypes = [ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM), wintypes.LPARAM]
        self.user32.EnumWindows.restype = wintypes.BOOL
        self.user32.SetWindowsHookExW.argtypes = [ctypes.c_int, ctypes.c_void_p, wintypes.HINSTANCE, wintypes.DWORD]
        self.user32.SetWindowsHookExW.restype = ctypes.c_void_p
        self.user32.CallNextHookEx.argtypes = [ctypes.c_void_p, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM]
        self.user32.CallNextHookEx.restype = wintypes.LPARAM
        self.user32.UnhookWindowsHookEx.argtypes = [ctypes.c_void_p]
        self.user32.UnhookWindowsHookEx.restype = wintypes.BOOL
        self.kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        self.kernel32.GetModuleHandleW.argtypes = [wintypes.LPCWSTR]
        self.kernel32.GetModuleHandleW.restype = wintypes.HMODULE
        self._xinput = self._load_xinput_dll()
        self._apply_window_icon(self)
        self._configure_theme()
        self._build_ui()
        self._install_exception_hook()
        self._build_stadium_loading_modal()
        # Before the FIFA-location gate below: the caches don't depend on it.
        self._start_previous_session_cache_cleanup()
        # General Windows input remapping, not a FIFA feature -- started here,
        # before the FIFA-location gate below, so it works even on an
        # unconfigured install with no FIFA path set yet (see
        # gamepad_bridge_runtime.py's own docstring).
        try:
            self.gamepad_bridge.start()
            if not GamepadBridgeRuntime.dependencies_available() and GamepadBridgeRuntime.dependencies_installed():
                self.log(
                    "Gamepad bridge: vgamepad is installed but did not import successfully "
                    f"({VGAMEPAD_IMPORT_ERROR}) -- the Gamepads tab's Install Driver button can "
                    "still find and (re)install ViGEmBus; a fresh app launch after that installs "
                    "cleanly is needed for bridging to become active."
                )
        except Exception:
            pass
        # Slot status (Connected/Active) flips asynchronously on a
        # background thread once a slot starts -- a one-shot refresh right
        # after the user toggles a row is too early to see it, and this app
        # has no other timer touching this tab, so without this loop the
        # status label can be permanently stale even once the bridge is
        # genuinely running (reported live 2026-09-24, confirmed via
        # server16.log: "bridging '...' " logged fine, UI still said
        # "Disconnected"). Cheap no-op whenever the Gamepads tab isn't the
        # one currently selected -- see _gamepad_tab_tick.
        self._gamepad_tab_job = self.after(1000, self._gamepad_tab_tick)
        # The tab's round activity lights need a much faster look than that
        # 1Hz status refresh -- its own loop, idle unless the tab is on screen.
        self._gamepad_activity_job = self.after(1000, self._gamepad_activity_tick)
        self.setuppaths()
        if not self._check_fifa_location():
            return
        self._update_setup_notice()
        self.refresh_camera_catalog()
        self.refresh_modules()
        # Access-denied repairs inside file_tools copies (asset_access.py) report here.
        set_access_logger(self.log_from_any_thread)
        self.log("Bootstrap file writes are deferred until an explicit runtime action")
        # Display diagnostics on every start: an oversized-window report from
        # a 4K/150% machine (window_fit.py) could not be diagnosed because the
        # log said nothing about DPI, work area or scaling.
        self.log(f"Display: {window_fit.describe(self)}")
        splash_warning = getattr(self._launch_splash, "diagnostics", None)
        if splash_warning:
            self.log(f"Splash: {splash_warning}")
        self.log("Application started")
        self._poll_job = self.after(500, self.poll_process)
        self._stats_job = self.after(250, self.stats_loop)
        self._overlay_job = self.after(80, self.overlay_loop)
        self.after(3000, lambda: self.check_updates(silent=True))
        # Read-only: are the loose files really in use, or does a .bh still point FIFA at the BIG?
        self.after(5000, lambda: self._start_bh_check("startup"))
        # Evaluated when it fires (not here): needs the main window up before it may
        # spawn FIFA, and re-reads the Autorun switch -- see _autorun_launch_fifa.
        self.after(1500, self._autorun_launch_fifa)
        # A FIFA theme switched while the app was closed drops the in-game menu's R3 entry: put it back
        # now (worker; Launch FIFA checks again and waits for it).
        self._start_ingame_menu_repair()
        # menu.txt current before FIFA starts: SERVER16_Menu.asi reads its STYLE line only then (Autorun fires later)
        try:
            self.ingame_menu.app_started()
        except Exception as e:  # noqa: BLE001 -- never block the app's start
            self.log(f"In-game menu: menu.txt not written at start: {e}")
        if self.module_enabled("Chants"):
            self._start_chants_runtime()
        if self._discord_rpc_enabled:
            self.log("DiscordRPC initialized (enabled in settings)")
        else:
            self.log("DiscordRPC initialized (disabled in settings)")

    # ── Core runtime orchestration ─────────────────────────────────────────────

    def get_imgbb_api_key(self) -> str:
        """ImgBB key, stored in runtime/settings.json (discord_rpc block)."""
        discord_config = self.settings.data.get("discord_rpc", {})
        return (discord_config.get("stadium_preview_imgbb_api_key", "") or "").strip()

    def set_imgbb_api_key(self, key: str) -> None:
        # Copy the block instead of mutating it in place: it can still be the
        # dict shared with SettingsStore.DEFAULTS when settings.json didn't exist.
        discord_config = dict(self.settings.data.get("discord_rpc", {}))
        discord_config["stadium_preview_imgbb_api_key"] = (key or "").strip()
        self.settings.data["discord_rpc"] = discord_config
        self.settings.save()

    def _rebuild_stadium_preview_uploader(self) -> None:
        """(Re)creates the stadium-preview uploader from current settings, so a
        changed ImgBB key takes effect without restarting the app."""
        discord_config = self.settings.data.get("discord_rpc", {})
        provider = (discord_config.get("stadium_preview_provider", "discord_webhook") or "discord_webhook").strip().lower()
        webhook_url = discord_config.get("stadium_preview_webhook", "")
        imgur_client_id = (discord_config.get("stadium_preview_imgur_client_id", "") or "").strip()
        imgbb_api_key = self.get_imgbb_api_key()
        enabled = (
            bool(webhook_url)
            or (provider == "imgur" and bool(imgur_client_id))
            or (provider == "imgbb" and bool(imgbb_api_key))
        )
        if not enabled:
            self._stadium_preview_uploader = None
            return
        uploader = StadiumPreviewUploader(
            webhook_url,
            provider=provider,
            imgur_client_id=imgur_client_id,
            imgbb_api_key=imgbb_api_key,
        )
        uploader.add_upload_callback(self._on_stadium_preview_uploaded)
        self._stadium_preview_uploader = uploader

    def apply_bootstrap_files(self) -> None:
        if self.fifaEXE == "default":
            return
        started_at = perf_counter()
        self.version = checkver(self.fifaEXE)
        self.log(f"Applying bootstrap files for version: {self.version}")
        for path in (
            self.Pdest,
            self.Ndest,
            self.PitchMowdest,
            self.TVdata,
            self.Scoredata / "game",
            self.exedir / "data" / "sceneassets" / "stadium",
            self.exedir / "data" / "sceneassets" / "fx",
            self.exedir / "data" / "sceneassets" / "crowdplacement",
            self.exedir / "data" / "sceneassets" / "crowdchair",
            self.exedir / "data" / "bcdata" / "camera",
            self.exedir / "data" / "ui" / "nav",
            self.exedir / "data" / "ui" / "TV",
            self.exedir / "data" / "movies",
            self.targetpath,
            self.TVLogo,
            self.ScoreBoard,
            self.Movies,
        ):
            checkdirs(path)
        extra_setup(self.Psource, self.Pdest, "4", "policeofficer", "4")
        extra_setup(self.Psource, self.Pdest, "9", "policeofficer", "9")
        extra_setup(self.Nsource, self.Ndest, "0", "netcolor", "0")
        extra_setup(self.PitchMowsource, self.PitchMowdest, "0", "pitchmowpattern", "0")
        copy(self.exedir / "FSW" / "stadium", self.exedir / "data" / "sceneassets")
        copy(self.exedir / "FSW" / "TVLogo", self.TVdata)
        copy(self.exedir / "FSW" / "ScoreBoard", self.Scoredata / "game")
        if self.module_enabled("Movies"):
            copy_if_exists(self.exedir / "FSW" / "Nav" / "pausemenuflow.nav_new", self.exedir / "data" / "ui" / "nav" / "pausemenuflow.nav")
            copy_if_exists(self.exedir / "FSW" / "Nav" / "bootflowoutro.vp8", self.Movdata)
            copy_if_exists(self.exedir / "FSW" / "Nav" / "bumper.big", self.MOVBUMP)
        else:
            copy_if_exists(self.exedir / "FSW" / "Nav" / "pausemenuflow.nav_Original", self.exedir / "data" / "ui" / "nav" / "pausemenuflow.nav")
            copy_if_exists(self.exedir / "FSW" / "Nav" / "Fbootflowoutro.vp8", self.Movdata)
            copy_if_exists(self.exedir / "FSW" / "Nav" / "bumper.big", self.MOVBUMP)
        self._update_audio_overview()
        self.log(f"Bootstrap files ready in {perf_counter() - started_at:.2f}s")

    def refresh_modules(self) -> None:
        self._load_module_states()
        for name, var in self.module_vars.items():
            if name == "DiscordRPC":
                var.set(self._discord_rpc_enabled)
            else:
                var.set(self.module_enabled(name))
        self._update_audio_overview()

    def toggle_module(self, module: str) -> None:
        if module in self.module_vars:
            self.module_vars[module].set(self.module_enabled(module))

    def _on_module_toggle(self, name: str, var: tk.BooleanVar) -> None:
        enabled = var.get()
        self.settings_ini.write(name, "1" if enabled else "0", "Modules")
        self.settings_ini.save()
        self.module_states[name] = enabled
        self.log(f"Module '{name}' {'enabled' if enabled else 'disabled'} by user")

    # ── Runtime delegation ─────────────────────────────────────────────────────

    def stadium_picker_awaiting_selection(self) -> bool:
        """True while the manual in-game stadium picker (see
        StadiumRuntime._open_stadium_picker/apply_stadium_runtime) is open and the
        player hasn't made a choice yet. Checked by AssetRuntime's toast helpers
        (and the Adboard queued-toast call site, which bypasses them for threading
        reasons) so every OTHER asset's "applied" notification stays quiet while the
        picker is on screen, instead of popping up underneath it before the user has
        picked a stadium -- the stadium's own bcgameplay/goalpost toasts don't need
        the same guard since they only ever fire from run_stadium_copy_job, which
        can't start until a stadium has actually been resolved."""
        return bool(self._stadium_picker_pending and not self._stadium_picker_resolved)

    def apply_all_runtime(self) -> None:
        self.log(f"Applying runtime HID={self.HID} AID={self.AID} TOUR={self.TOURNAME} ROUND={self.TOURROUNDID} STAD={self.STADID} LEAGUE={self.LEAGUEID or '-'}")
        self._set_progress(5, "Applying runtime")
        # Ball is small and timing-sensitive: applied before Stadium/Scoreboard so it
        # doesn't lose the race against the (slower) stadium/scoreboard copy jobs.
        try:
            self.apply_ball_runtime()
        except Exception as exc:
            self.log("Ball runtime error", exc, exc_info=sys.exc_info())
        try:
            self.apply_referee_runtime()
        except Exception as exc:
            self.log("Referee runtime error", exc, exc_info=sys.exc_info())
        try:
            self.apply_wipe_runtime()
        except Exception as exc:
            self.log("Wipe runtime error", exc, exc_info=sys.exc_info())
        if self.module_enabled("Stadium"):
            self.apply_stadium_runtime()
        else:
            self._set_display("stadium", "Stadium Module Disable")
            self.curstad = ""
            self.ScoreboardStadName = ""
            # No stadium this match: a stale True would keep the last stadium's movie over the assigned one.
            self.stadmovie = False
            if self.stadium_runtime.has_assignment():
                self.assets_runtime._show_warning_toast(self.tr("notify.warn.stadium_off"), self.tr("notify.warn.assets_skipped"), icon="stadium")
        try:
            # Before the match loads (net_physics.py): the engine builds the net from the attribdb records then.
            self.assets_runtime.apply_net_physics_early()
        except Exception as exc:
            self.log("Net physics (early) error", exc, exc_info=sys.exc_info())
        try:
            self.apply_scoreboard_runtime()
        except Exception as exc:
            self.log("Scoreboard runtime error", exc, exc_info=sys.exc_info())
        try:
            self.apply_movie_runtime()
        except Exception as exc:
            self.log("Movie runtime error", exc, exc_info=sys.exc_info())
        try:
            self.apply_adboard_runtime()
        except Exception as exc:
            self.log("Adboard runtime error", exc, exc_info=sys.exc_info())
        if not self._stadium_task_running:
            self._set_progress(100, "Runtime ready")

    def apply_stadium_runtime(self) -> None:
        self.stadium_runtime.apply_stadium_runtime()

    def _start_stadium_task(
        self,
        section_id: str,
        section_name: str,
        injid: str,
        stadium_signature: tuple,
        task_request_key: tuple[str, str, str],
        chosen_stadium: str | None = None,
    ) -> None:
        self.stadium_runtime.start_stadium_task(
            section_id, section_name, injid, stadium_signature, task_request_key, chosen_stadium=chosen_stadium,
        )

    def _run_stadium_copy_job(self, hid: str, section: str, injid: str, chosen_stadium: str | None = None) -> dict:
        return self.stadium_runtime.run_stadium_copy_job(hid, section, injid, chosen_stadium=chosen_stadium)

    def _finish_stadium_apply(self, payload: dict) -> None:
        self.stadium_runtime.finish_stadium_apply(payload)

    def _stadium_offsets(self, stadium_type: str) -> list[int]:
        return self.stadium_runtime.stadium_offsets(stadium_type)

    def _play_stadium_loaded_sound(self) -> None:
        self.stadium_runtime.play_stadium_loaded_sound()

    def _update_audio_overview(self) -> None:
        self.assets_runtime.update_audio_overview()

    def apply_scoreboard_runtime(self) -> None:
        self.assets_runtime.apply_scoreboard_runtime()

    def apply_movie_runtime(self) -> None:
        self.assets_runtime.apply_movie_runtime()

    def apply_ball_runtime(self) -> None:
        self.assets_runtime.apply_ball_runtime()

    def apply_referee_runtime(self) -> None:
        self.assets_runtime.apply_referee_runtime()

    def apply_wipe_runtime(self) -> None:
        self.assets_runtime.apply_wipe_runtime()

    def apply_adboard_runtime(self) -> None:
        self.assets_runtime.apply_adboard_runtime()

    def tv_bumper_page(self) -> None:
        self.assets_runtime.tv_bumper_page()

    def _start_chants_runtime(self) -> None:
        self.chants_runtime.start_chants_runtime()

    def _start_team_entrance(self, *, wait_for_kickoff_scene: bool = False) -> bool:
        # Requested live 2026-09-14: whether or not this call actually spins
        # up a new entrance worker (it can no-op for an already-started
        # match, a disabled module, or a missing per-team track), reaching
        # this trigger at all means the walkout/stadium scene has begun --
        # the pre-match presentation screen the scoreboardstdname loading
        # notification exists to report on is already gone, so hide it here
        # unconditionally rather than waiting on its own confirmation/
        # kick-off-detection/deadline logic to eventually catch up.
        self._hide_scoreboard_name_progress_for_stadium_scene()
        return self.entrance_runtime.start_for_match(wait_for_kickoff_scene=wait_for_kickoff_scene)

    def _reset_chants_state(self) -> None:
        self.entrance_runtime.reset()
        self.chants_runtime.reset_chants_state()
        self.match_string_patcher.reset()
        # stadium_db_name_patcher is DELIBERATELY not reset here. Unlike
        # match_string_patcher (keyed per match by HID/AID/kickoff
        # generation -- a genuinely new struct instance every match, so
        # resetting it every time is correct), StadiumDbNamePatchCoordinator
        # is keyed only by (process id, injID/slot) and is explicitly
        # designed to stay valid for the whole FIFA process lifetime (see
        # its class docstring, match_string_patcher.py) -- the loaded DB
        # table's buffer address doesn't move between matches, only between
        # FIFA restarts. Found live 2026-09-11: this call was firing on
        # every KickOffHub visit (_handle_page_transition calls
        # _reset_chants_state() there), wiping get_current_name()'s cache
        # every single match even though the FIFA process never changed. The
        # next match's request_db_name_patch() then resolved old_name back
        # to the ORIGINAL vanilla DB name ("Waldstadion"/"Sanderson Park")
        # instead of whatever the previous match had actually renamed the
        # buffer to -- searching for text that no longer exists in memory,
        # finding 0 candidates, and silently leaving the previous match's
        # custom name stuck on screen. Removing this call also means a
        # SECOND-and-later match in the same FIFA session gets the
        # coordinator's existing "is_rename" fast path (Part 15) for free:
        # once an address is confirmed once, later matches just rewrite it
        # directly with no scan needed at all. If a cached address ever goes
        # stale (FIFA reuses that memory for something else), _patch_one's
        # own re-validation already detects that and falls back to a fresh
        # scan -- no explicit reset is needed for correctness across a
        # genuine FIFA restart either, since _key() already embeds
        # process_id and a new process_id can never match old cached
        # entries.

    def _fade_player(self, player: MciAudioPlayer, start: float, end: float, duration_ms: int) -> None:
        self.chants_runtime.fade_player(player, start, end, duration_ms)

    def _play_club_song_if_exists(self, team_id: str) -> None:
        self.chants_runtime._play_club_song(team_id)

    def _chants_runtime_loop(self) -> None:
        self.chants_runtime.chants_runtime_loop()

    def _refresh_context_for_assignment(self) -> None:
        self.assignment_runtime.refresh_context_for_assignment()

    def _default_scope_for_scoreboard(self) -> str:
        return self.assignment_runtime.default_scope_for_scoreboard()

    def _default_scope_for_movie(self) -> str:
        return self.assignment_runtime.default_scope_for_movie()

    def _default_scope_for_stadium(self) -> str:
        return self.assignment_runtime.default_scope_for_stadium()

    def _resolve_assignment_target(self, scope: str, mapping: dict[str, tuple[str, str]]) -> tuple[str, str] | tuple[None, None]:
        return self.assignment_runtime.resolve_assignment_target(scope, mapping)

    def assign_scoreboard(self) -> None:
        self.assignment_runtime.assign_scoreboard()

    def assign_movie(self) -> None:
        self.assignment_runtime.assign_movie()

    def assign_stadium(self) -> None:
        self.assignment_runtime.assign_stadium()

    def exclude_competition(self) -> None:
        self.assignment_runtime.exclude_competition()

    def scoreboards(self, comp: str, tvlogo: str, scoreboard: str) -> None:
        self.assignment_runtime.scoreboards(comp, tvlogo, scoreboard)

    def teamscoreboards(self, comp: str, tvlogo: str, scoreboard: str) -> None:
        self.assignment_runtime.teamscoreboards(comp, tvlogo, scoreboard)

    def moviesassign(self, comp: str, movie: str, section: str) -> None:
        self.assignment_runtime.moviesassign(comp, movie, section)

    def assignstadium_value(self, comp: str, value: str, section: str) -> None:
        self.assignment_runtime.assignstadium_value(comp, value, section)

    def assigncompstadium(self, comp: str, value: str, section: str) -> None:
        self.assignment_runtime.assigncompstadium(comp, value, section)

    def _assign_with_delete(self, comp: str, key: str, value: str, default_value: str, success_message: str) -> None:
        self.assignment_runtime.assign_with_delete(comp, key, value, default_value, success_message)

    def apply_substitution_count(self, count: int, first_side_timeout_ms: int | None = None) -> None:
        if first_side_timeout_ms is None:
            self.substitution_runtime.apply_substitution_count(count)
        else:
            self.substitution_runtime.apply_substitution_count(count, first_side_timeout_ms)

    # ── Shutdown ───────────────────────────────────────────────────────────────

    def _dismiss_launch_splash(self) -> None:
        splash, self._launch_splash = self._launch_splash, None
        if splash is not None:
            # wait=False: the app keeps running, the fade-out can finish on
            # the splash's own thread without holding up the main window.
            try:
                splash.close(wait=False)
            except Exception:
                pass

    def _show_closing_splash(self):
        """Spinner over the shutdown work below, which can block for a
        while (HidHide calls, thread joins). Shown before the windows are
        hidden so the screen is never left empty."""
        try:
            from .splash import SplashScreen

            splash = SplashScreen(self.tr("splash.closing"))
        except Exception:
            return None
        for child in list(self.winfo_children()):
            if isinstance(child, tk.Toplevel):
                try:
                    child.withdraw()
                except Exception:
                    pass
        return splash

    def on_close(self) -> None:
        self._closing = True
        try:
            self.safe_loading.shutdown()   # never leave "busy" behind for the hook
        except Exception:
            pass
        try:
            self.fifa_session_report.stop()   # the watcher writes its zip and ends on its own
        except Exception:
            pass
        self._dismiss_launch_splash()
        closing_splash = self._show_closing_splash()
        self._chants_stop.set()
        self._reset_chants_state()
        try:
            self.discord_rpc.disconnect()
        except Exception:
            pass
        try:
            if self._poll_job is not None:
                self.after_cancel(self._poll_job)
        except Exception:
            pass
        try:
            if self._stats_job is not None:
                self.after_cancel(self._stats_job)
        except Exception:
            pass
        try:
            if self._overlay_job is not None:
                self.after_cancel(self._overlay_job)
        except Exception:
            pass
        try:
            if self._gamepad_tab_job is not None:
                self.after_cancel(self._gamepad_tab_job)
        except Exception:
            pass
        try:
            if self._gamepad_activity_job is not None:
                self.after_cancel(self._gamepad_activity_job)
        except Exception:
            pass
        try:
            if self._kickoff_retry_job is not None:
                self.after_cancel(self._kickoff_retry_job)
        except Exception:
            pass
        try:
            if self._worker_poll_job is not None:
                self.after_cancel(self._worker_poll_job)
        except Exception:
            pass
        try:
            if getattr(self, "_geometry_guard_job", None) is not None:
                self.after_cancel(self._geometry_guard_job)
        except Exception:
            pass
        try:
            self._cancel_stadium_loading_hide()
        except Exception:
            pass
        try:
            self.substitution_runtime.cancel()
        except Exception:
            pass
        try:
            restore_stadium_names(self)
        except Exception:
            pass
        try:
            self.movie_preview_runtime.stop()
        except Exception:
            pass
        try:
            if self._d3d_injector is not None:
                self._d3d_injector.destroy()
        except Exception:
            pass
        try:
            self._uninstall_mouse_wheel_hook()
        except Exception:
            pass
        try:
            self._uninstall_keyboard_hook()
        except Exception:
            pass
        try:
            self._uninstall_hotkey_poll_thread()
        except Exception:
            pass
        try:
            self._uninstall_gamepad_poll_thread()
        except Exception:
            pass
        try:
            self.gamepad_bridge.release_hidhide_cloaks_on_shutdown()
        except Exception:
            pass
        try:
            self.gamepad_bridge.stop()
        except Exception:
            pass
        try:
            self.memory.close()
        except Exception:
            pass
        if closing_splash is not None:
            # Held a moment so a fast shutdown doesn't just flash it, and
            # joined so its Tk interpreter is gone before the process exits.
            try:
                closing_splash.close(min_visible=0.7)
            except Exception:
                pass
        try:
            self.quit()
        except Exception:
            pass
        self.destroy()


def main(splash=None) -> None:
    # Per-monitor DPI awareness: without this, GetCursorPos()/ScreenToClient()
    # (used to feed mouse input to the RmlUi menu, e.g.
    # app_overlay.py's _sync_rmlui_menu_mouse_feed) return coordinates in this
    # process's own virtualized 96-DPI space rather than real screen pixels
    # whenever Windows display scaling isn't 100% — silently breaking mouse
    # hit-testing against FIFA's real (unscaled) window/backbuffer
    # coordinates without raising any error.
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)  # PROCESS_PER_MONITOR_DPI_AWARE
    except Exception:
        pass
    app = Server16App(splash=splash)
    # __init__ returns early (skipping the rest of its own setup) when the user chose to
    # close the app from the FIFA-location-mismatch warning (see
    # _check_fifa_location / on_close, app_settings.py) -- on_close() already
    # destroyed the window in that case, so entering mainloop() here would just operate on
    # a dead Tcl interpreter.
    if app._closing:
        return
    # Give the main window a moment to map before the splash fades out, so
    # the handoff never shows an empty desktop in between.
    app.after(150, app._dismiss_launch_splash)
    app.mainloop()
