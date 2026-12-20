from __future__ import annotations

import ctypes
import os
import sys
import time
import threading
from ctypes import wintypes
from pathlib import Path
from time import perf_counter

import psutil

from .win32_types import (
    RECT, POINT, MSG, MSLLHOOKSTRUCT, KBDLLHOOKSTRUCT, XINPUT_STATE, XINPUT_GAMEPAD,
    GWL_EXSTYLE, WS_EX_TOOLWINDOW, WS_EX_NOACTIVATE, HWND_TOPMOST,
    SW_RESTORE, SWP_NOMOVE, SWP_NOSIZE, SWP_NOACTIVATE, SWP_SHOWWINDOW,
    VK_ESCAPE, VK_LEFT, VK_UP, VK_RIGHT, VK_DOWN,
    VK_PRIOR, VK_NEXT, VK_HOME, VK_END, VK_MENU, VK_RETURN, VK_LBUTTON,
    KEYEVENTF_KEYUP,
    WH_MOUSE_LL, WH_KEYBOARD_LL, HC_ACTION, GA_ROOT,
    WM_LBUTTONDOWN, WM_LBUTTONUP, WM_RBUTTONDOWN, WM_RBUTTONUP,
    WM_MBUTTONDOWN, WM_MBUTTONUP, WM_MOUSEWHEEL,
    WM_KEYDOWN, WM_KEYUP, WM_SYSKEYDOWN, WM_SYSKEYUP, WM_QUIT,
    XINPUT_GAMEPAD_LEFT_SHOULDER, XINPUT_GAMEPAD_RIGHT_SHOULDER,
    XINPUT_GAMEPAD_A, XINPUT_GAMEPAD_B, XINPUT_GAMEPAD_X, XINPUT_GAMEPAD_Y, XINPUT_SUCCESS,
    XINPUT_GAMEPAD_DPAD_UP, XINPUT_GAMEPAD_DPAD_DOWN,
    XINPUT_GAMEPAD_DPAD_LEFT, XINPUT_GAMEPAD_DPAD_RIGHT,
    XINPUT_GAMEPAD_LEFT_THUMB, XINPUT_GAMEPAD_RIGHT_THUMB,
)
from .xinput_players import bind_capabilities_ex
from .input_bindings import (
    KIT_AWAY_NEXT, KIT_AWAY_PREV, KIT_HOME_NEXT, KIT_HOME_PREV, KIT_SIDE_NEXT, KIT_SIDE_PREV, KIT_PICKED_NEXT,
    KIT_PICKED_PREV, KIT_TYPE, MENU_NAV_VKS, OVERLAY_MENU, PAD_LEFT_TRIGGER, PAD_RIGHT_TRIGGER, PRESS, TEAM_KITS,
    TYPING_VKS,
    BindingTracker, analog_pad_bits, kit_hotkey_hint,
)
from .file_tools import (
    asset_placeholder_path,
    discover_stadium_names,
    kit_ui_placeholder_path,
    resolve_asset_thumbnail_path,
    resolve_goalpost_model_preview_path,
    resolve_goalpost_texture_rx3_path,
    resolve_movie_preview_path,
    rmlui_content_dir,
    rmlui_icon_path,
)
from .d3d_injector import StadiumBrowserState
from .overlay_dashboard import DashboardCollector, build_dashboard_state, dashboard_module_names
from .overlay_dashboard_nav import (
    CARDS as DASH_CARDS_ZONE,
    MODULES as DASH_MODULES_ZONE,
    SETTING_OPACITY,
    SETTING_OPEN_ON_DASHBOARD,
    SETTING_PAUSE_MOVIE,
    SETTINGS as DASH_SETTINGS_ZONE,
    SETTINGS_ROWS as DASH_SETTINGS_ROWS,
    DashboardNav,
)
from .d3d_injector import _DASH_FEED, _DASH_MODULES, _DASH_PLUGINS, PANEL_OPACITY_DEFAULT, PANEL_OPACITY_STEP
from .settings_store import snap_panel_opacity
from .stadium_catalog import (
    assignments_from_ini,
    build_catalog,
    catalog_cache_key,
    country_chips,
    filter_catalog,
    row_flags as stadium_row_flags,
    row_label,
)
from .stadium_keyboard import KEYS as OSK_KEYS, MAX_QUERY_LEN, apply_key as osk_apply_key, char_for_vk, move as osk_move
from .movie_preview_runtime import player_available as movie_player_available
from .movie_still import snapshot_movie
from .net_mesh import resolve_net_mesh_preview_path
from .kit_mixer import KIT_TYPES
from .kit_classic_art import ART_LAYERS
from .kit_classic_editor import (
    AWAY, HOME, NEW, PART_ROWS, ROW_COMBINATION, ROW_GK, ROW_KIT, ROW_SHIRT, ROW_SHORTS, ROW_SOCKS, ROWS,
    TeamKitSide, open_sides, preview_parts, usual_slot,
)

# F12 Stadiums list step (stadium_catalog / stadium_keyboard): the country
# strip shows at most this many chips at once (MAX_COUNTRY_CHIPS in the DLL),
# and the on-screen keyboard opens on "q".
_MAX_COUNTRY_CHIPS = 8
_OSK_START_KEY = 10
_VK_BACK = 0x08
_VK_TAB = 0x09
_VK_DELETE = 0x2E
_VK_SHIFT = 0x10
_OSK_SPECIAL_LABELS = {"SPACE": "overlay.osk.space", "BACK": "overlay.osk.back",
                       "CLEAR": "overlay.osk.clear", "DONE": "overlay.osk.done"}

# Overlay input/render poll cadence. Was a hardcoded 80ms (12.5Hz) tick for a
# long time — held-navigation repeat and every edge-detected press (F12,
# Enter/A, arrows, ...) were bounded by this tick regardless of how fast
# their own internal repeat/hold timers said they could go (e.g. the 0.03s
# held-repeat interval in _sync_d3d_menu_input could never actually fire
# faster than once per tick, since the next opportunity to check it is this
# same 80ms poll). Lowered to improve perceived responsiveness/navigation
# fluidity — the tick body is a handful of cheap Win32 reads (GetAsyncKeyState
# fallbacks aside, mostly just reading already-hook-captured state and a
# shared-memory struct), not real work, so this is expected to have
# negligible CPU cost, but has not been profiled live.
_OVERLAY_POLL_MS = 40

# The Stadiums tab's assign wizard, in step order (police -> ... -> entrance
# camera is the last step, which writes the assignment — see
# _activate_wizard_step). The pack steps mirror the Goalpost Model / Goalpost
# Texture / Net Mesh / Entrance Camera combos of the desktop Assign Stadium
# dialog: each picks a subfolder of FSW/<dir>/ ("None" = no override), saved to
# its own [section] keyed by stadium name, the same folders and sections
# StadiumRuntime reads back.
_STADIUM_WIZARD_PHASES = ("police", "pitch", "net", "goalpost", "goalposttexture", "netmesh", "entrancecam")
_PACK_WIZARD_STEPS: dict[str, tuple[tuple[str, ...], str]] = {
    "goalpost": (("Goalpost", "GoalpostModel"), "stadiumgoalpost"),
    "goalposttexture": (("Goalpost", "GoalpostColor"), "stadiumgoalposttexture"),
    "netmesh": (("NetMesh",), "stadiumnetmesh"),
    "entrancecam": (("Camera", "EntranceScene"), "stadiumentrancecam"),
}

# The kit hotkeys, in the order _sync_kit_hotkeys checks them: (action,
# side, direction). _PICKED_SIDE = whichever side was picked last
# (_kit_hotkey_side); _SWITCH_SIDE = switch the picked side to the other
# team instead of stepping a kit; no side = cycle the shared kit type.
_PICKED_SIDE = "picked"
_SWITCH_SIDE = "switch"
_KIT_HOTKEY_ACTIONS = (
    (KIT_HOME_PREV, "home", -1),
    (KIT_HOME_NEXT, "home", 1),
    (KIT_AWAY_PREV, "away", -1),
    (KIT_AWAY_NEXT, "away", 1),
    (KIT_SIDE_PREV, _SWITCH_SIDE, -1),
    (KIT_SIDE_NEXT, _SWITCH_SIDE, 1),
    (KIT_PICKED_PREV, _PICKED_SIDE, -1),
    (KIT_PICKED_NEXT, _PICKED_SIDE, 1),
    (KIT_TYPE, None, 0),
)

# Pages where a kit hotkey may come from the gamepad: the team select screen
# (its kit choice) and the match hub, nothing else. FIFA gets the same input
# and on other pages its menus use the sticks (squad screens...).
# The keys keep working on every _page_can_have_match_context page.
_PAD_KIT_PAGES = ("selectteam", "kickoffhub")

# Held, the picked side's steps (right stick up / down) repeat: after
# _KIT_REPEAT_DELAY s held the step comes again on every kit hotkey slot
# (the 0.25 s cooldown), so the carousel keeps moving. A step whose kit is
# still being copied is skipped (_kit_cycle_task_running), not queued.
_KIT_REPEAT_ACTIONS = (KIT_PICKED_PREV, KIT_PICKED_NEXT)
_KIT_REPEAT_DELAY = 0.45

# F11's step after the four kit types (KIT_TYPES): F7-F10 then step the
# teams' Kits > Team combinations. Its carousel drawings are 86x103 px
# (kit_classic_art.art_size), the height of the carousel's middle slot.
_KIT_TYPE_TEAM = "team"
_KIT_CAROUSEL_ART_SIZE = 72

# Kits tab, Custom Kits: which side's live team_id the kit set is applied to
# (wizard phase "kitside", between the Team/Custom chooser and "kittype").
_KIT_SIDE_OPTIONS = [("Home Team", "home"), ("Away Team", "away")]

# Kits tab, Team Kits editor: nominal sizes of its drawings
# (kit_classic_art.art_size): each garment layer of the big kits 312x374 px
# (>= FULL_TEXTURE_SIZE, so the textures are used at full resolution, and the
# DLL scales it to the stage), the forced goalkeeper's corner thumbnail 72x86.
_TEAM_KIT_LAYER_SIZE = 260
_TEAM_KIT_GK_SIZE = 60
_TEAM_KIT_ROW_KEYS = {
    ROW_COMBINATION: "overlay.teamkits.row.combination",
    ROW_KIT: "overlay.teamkits.row.kit",
    ROW_SHIRT: "overlay.teamkits.row.shirt",
    ROW_SHORTS: "overlay.teamkits.row.shorts",
    ROW_SOCKS: "overlay.teamkits.row.socks",
    ROW_GK: "overlay.teamkits.row.gk",
}


# The triggers (LT/L2, RT/R2) are analog bytes, not wButtons bits:
# _get_gamepad_snapshot reports them, and the right stick's four directions, as
# extra bits above the 16 XInput button bits (input_bindings.analog_pad_bits),
# so the poll thread's latch, the edge checks and the "gamepad active" test
# treat them like any other button. The triggers drive the Team Kits editor
# and no binding can use them; the stick directions are bindable.
GP_LEFT_TRIGGER = PAD_LEFT_TRIGGER
GP_RIGHT_TRIGGER = PAD_RIGHT_TRIGGER


def _same_bytes(a: Path, b: Path) -> bool:
    """Whether two files hold the same bytes. Not filecmp: its cache keys on
    size + mtime, and Kit Mixer can rewrite a kit file within one mtime tick."""
    return a.stat().st_size == b.stat().st_size and a.read_bytes() == b.read_bytes()


def _rml_pad_icon(file_name: str) -> str:
    """A gamepad button picture for the kit carousel's legend: a {gp:name}
    token the DLL turns into an <img> of resources/buttons/gamepad/name.png
    with an absolute path (cgfs16_rmlui.cpp ExpandGamepadIconTokens). Not the
    <img> itself: a relative src renders as a white box there, and an
    absolute one doesn't fit the 255-char kit_carousel_hint."""
    return "{gp:" + file_name.removesuffix(".png") + "}"


class OverlayMixin:
    """D3D in-game overlay menu, input hooks, and FIFA window tracking — part of Server16App via multiple inheritance."""

    def overlay_loop(self) -> None:
        self._overlay_job = None
        if self._closing:
            return
        try:
            self._sync_d3d_menu_input()
        except Exception as exc:
            self.log("Overlay loop error", exc, exc_info=sys.exc_info())
        try:
            self._sync_kit_hotkeys()
        except Exception as exc:
            self.log("Kit hotkey loop error", exc, exc_info=sys.exc_info())
        if not self._closing:
            self._overlay_job = self.after(_OVERLAY_POLL_MS, self.overlay_loop)

    def _refresh_fifa_hwnd_if_needed(self, now: float) -> None:
        hwnd = self._fifa_hwnd
        if hwnd and not self.user32.IsWindow(hwnd):
            self._fifa_hwnd = 0
            self._fifa_hwnd_checked_at = 0.0
            hwnd = 0
        if not hwnd and now - self._fifa_hwnd_checked_at >= 1.0:
            self._fifa_hwnd_checked_at = now
            self._fifa_hwnd = self._find_fifa_window_handle()

    def _overlay_back_or_close(self, now: float, reason: str) -> None:
        """Contextual back/close, one step at a time: one wizard step back,
        one scope-selection step back, or (at the top level) actually
        closes the menu. Shared by the Esc key handling below and the
        "Close" hint item's click handler (EVK_CLOSE_CLICK) in
        _handle_rmlui_menu_event, so clicking it does exactly what Esc
        already does — not by the gamepad B handling further down, which
        defers its own final close step until B is released (see its own
        comment on XInputEnable timing, which doesn't apply to a mouse
        click). The Stadiums on-screen keyboard closes first (keeping the
        search text)."""
        if self._overlay_osk_open and self._stadium_list_step_active():
            self._set_osk_open(False)
            self._overlay_toggle_ready_at = now + 0.22
        elif self._overlay_wizard_phase is not None:
            self._wizard_back()
            self._overlay_toggle_ready_at = now + 0.22
        elif not self._overlay_scope_phase:
            self._overlay_scope_back()
            self._overlay_toggle_ready_at = now + 0.22
        else:
            self._d3d_menu_visible = False
            self._overlay_toggle_ready_at = now + 0.22
            self.log(f"D3D menu closed via {reason}")
            self._uninstall_mouse_wheel_hook()
            self._uninstall_keyboard_hook()
            self._publish_overlay_menu_state()

    def _sync_d3d_menu_input(self) -> None:
        """Manages the D3D in-game menu (opened with the overlay key / the
        gamepad's overlay binding, F12 / Start held 0.6s by default; the
        Team Kits bindings, F12 / Select held 0.6s by default, go straight
        to Kits > Team Kits — Settings > Controls, input_bindings.py)."""
        if not self._ensure_d3d_overlay_injected(log_errors=False):
            return
        inj = self._d3d_injector
        if inj is None:
            return
        if not self.show_overlay_var.get() and not self._stadium_picker_pending:
            # The stadium picker is deliberately exempt from this gate — it
            # is driven solely by toggle.random_stadium_selection
            # (see stadium_runtime.py's manual_mode), not by "Enable in-game
            # overlay", which only controls the F12 general menu below. If a
            # picker is pending, input syncing must keep running (mouse
            # feed, keyboard/gamepad nav) or it would render but never
            # respond to anything.
            if self._d3d_menu_visible:
                self._d3d_menu_visible = False
                self._clear_overlay_wizard_state()
                self._uninstall_mouse_wheel_hook()
                self._uninstall_keyboard_hook()
                self._publish_overlay_menu_state()
            # Not when the kit hotkeys still poll through them: tearing the
            # hotkey poll thread down here on every tick (as this used to;
            # the DLL is injected even with the overlay disabled, so this
            # branch runs every tick) dropped its pending presses right
            # before _sync_kit_hotkeys respawned it and read them, so with
            # the overlay disabled nearly every kit hotkey press was lost.
            if not self._kit_hotkeys_need_key_poll():
                self._uninstall_hotkey_poll_thread()
            if not self._kit_hotkeys_need_pad_poll():
                self._uninstall_gamepad_poll_thread()
            return
        now = perf_counter()
        self._refresh_fifa_hwnd_if_needed(now)
        # F12/kit-hotkey reliability fix — see _hotkey_poll_thread_func's own
        # docstring for why this is a plain polling thread and not a
        # WH_KEYBOARD_LL hook (a hook was tried here 2026-09-14 and reverted
        # the same day, CLAUDE.md §7). Idempotent: a cheap no-op once the
        # poll thread is already alive.
        self._install_hotkey_poll_thread()
        # Same reliability fix, applied to gamepad buttons/DPAD — see
        # _install_gamepad_poll_thread's own docstring.
        self._install_gamepad_poll_thread()
        foreground = int(self.user32.GetForegroundWindow() or 0)
        overlay_hwnd = 0
        overlay_vw = 0
        overlay_vh = 0
        overlay_visible_rows = 0
        try:
            overlay_hwnd, overlay_vw, overlay_vh, overlay_visible_rows = inj.get_menu_metrics()
        except Exception:
            overlay_hwnd = 0
        fifa_fg = (foreground == self._fifa_hwnd and self._fifa_hwnd != 0)
        overlay_fg = (foreground == int(overlay_hwnd) and int(overlay_hwnd) != 0)
        menu_input_fg = fifa_fg or overlay_fg

        if not self._d3d_menu_visible and not self._stadium_picker_pending:
            # This used to clear on every tick the general menu was closed,
            # full stop — while only the picker was pending that ran EVERY
            # poll tick and wiped out whatever _keyboard_proc's own hook
            # thread had just captured a moment earlier, before
            # _is_overlay_key_down below ever got a chance to read it. Net
            # effect: the hook still ate the keystroke (blocked from
            # reaching FIFA) but the picker never saw it either — total
            # input lockup, confirmed live. Same reasoning as the other two
            # _d3d_menu_visible-only gates already widened for the picker
            # (_mouse_proc's block condition, _keyboard_proc's own capture
            # condition) — this one just hid behind those two until they
            # were fixed.
            self._overlay_blocked_key_down.clear()
            self._overlay_key_edge_pending.clear()

        if overlay_visible_rows > 0:
            # Authoritative: cgfs16_rmlui_menu.cpp's own RCSS-derived layout
            # (RmlMenu_Sync), kept fresh whenever the menu is open — the only
            # source now that DrawMenuOverlay11 and its Python-side layout
            # mirror (_compute_d3d_menu_layout) are gone. Falls through
            # (keeps the last known value) for the one frame-or-two before
            # RmlMenu_Sync has run yet this session.
            self._overlay_visible_rows = overlay_visible_rows

        if self._d3d_menu_visible or self._stadium_picker_pending:
            # Both the general F12 menu and the stadium picker render into
            # the SAME shared Rml::Context (see cgfs16_rmlui.cpp's own header
            # comment) — this feed just needs to run whenever either one is
            # up, or clicks landing on the picker never reach RmlUi's mouse
            # processing at all (confirmed live: the picker rendered fine
            # but was completely unclickable until this was widened from
            # `if self._d3d_menu_visible:` alone).
            self._sync_rmlui_menu_mouse_feed(inj, overlay_hwnd)
        if self._d3d_menu_visible:
            self._handle_rmlui_menu_event(inj, now)
        # Keys typed into the Stadiums search, captured by _keyboard_proc.
        self._drain_overlay_typing()

        key_up_down = self._is_overlay_key_down(VK_UP, menu_input_fg)
        key_down_down = self._is_overlay_key_down(VK_DOWN, menu_input_fg)
        key_left_down = self._is_overlay_key_down(VK_LEFT, menu_input_fg)
        key_right_down = self._is_overlay_key_down(VK_RIGHT, menu_input_fg)
        key_escape_down = self._is_overlay_key_down(VK_ESCAPE, menu_input_fg)
        key_pgup_down = self._is_overlay_key_down(VK_PRIOR, menu_input_fg)
        key_pgdn_down = self._is_overlay_key_down(VK_NEXT, menu_input_fg)
        key_home_down = self._is_overlay_key_down(VK_HOME, menu_input_fg)
        key_end_down = self._is_overlay_key_down(VK_END, menu_input_fg)
        key_enter_down = self._is_overlay_key_down(VK_RETURN, menu_input_fg)
        # gp_edge_buttons: every button seen down since the last tick
        # (possibly already released again) — used ONLY to detect a NEW
        # press below, never as a "currently held" state. gamepad_buttons
        # is this instant's live level, exactly as before this fix, for
        # every hold/repeat/release/deadzone check. See
        # _consume_gamepad_state's own docstring.
        gp_edge_buttons, gamepad_buttons, _stick_rx, stick_ry, stick_ly, stick_lx = self._consume_gamepad_state()
        left_shoulder_down = bool(gamepad_buttons & XINPUT_GAMEPAD_LEFT_SHOULDER)
        right_shoulder_down = bool(gamepad_buttons & XINPUT_GAMEPAD_RIGHT_SHOULDER)
        a_down = bool(gamepad_buttons & XINPUT_GAMEPAD_A)
        b_down = bool(gamepad_buttons & XINPUT_GAMEPAD_B)
        x_down = bool(gamepad_buttons & XINPUT_GAMEPAD_X)
        y_down = bool(gamepad_buttons & XINPUT_GAMEPAD_Y)

        # Which hint bar to show (see set_input_mode()): whichever device
        # produced real input most recently wins. Mouse activity is tracked
        # separately in _sync_rmlui_menu_mouse_feed (called above, earlier
        # this same tick) since it already polls cursor position every tick;
        # this only has to cover keyboard keys and gamepad buttons/sticks.
        STICK_ACTIVITY_DEADZONE = 9000
        gamepad_active = (
            gamepad_buttons != 0
            or abs(int(stick_ry)) > STICK_ACTIVITY_DEADZONE
            or abs(int(stick_ly)) > STICK_ACTIVITY_DEADZONE
            or abs(int(stick_lx)) > STICK_ACTIVITY_DEADZONE
        )
        keyboard_key_active = (
            key_up_down or key_down_down or key_left_down or key_right_down
            or key_escape_down or key_pgup_down or key_pgdn_down
            or key_home_down or key_end_down or key_enter_down
        )
        if gamepad_active:
            self._overlay_input_mode = "gamepad"
        elif keyboard_key_active:
            self._overlay_input_mode = "keyboard"

        prev_buttons = self._overlay_gp_prev_buttons
        left_shoulder_edge = bool(gp_edge_buttons & XINPUT_GAMEPAD_LEFT_SHOULDER) and not bool(prev_buttons & XINPUT_GAMEPAD_LEFT_SHOULDER)
        right_shoulder_edge = bool(gp_edge_buttons & XINPUT_GAMEPAD_RIGHT_SHOULDER) and not bool(prev_buttons & XINPUT_GAMEPAD_RIGHT_SHOULDER)

        if left_shoulder_edge:
            self._overlay_gp_left_pressed_at = now
        if right_shoulder_edge:
            self._overlay_gp_right_pressed_at = now

        # Toggle: opening requires FIFA/the overlay to actually be focused
        # (self._fifa_hwnd != 0 only means the process/window was found, not
        # that it's the active window — F12 or a gamepad Start-hold from an
        # unrelated window must not pop the overlay open). Closing an
        # already-open menu stays unrestricted so it's never stuck open.
        # The stadium picker additionally blocks F12/Start outright while
        # it's pending — it's a one-shot decision the player must resolve
        # (or close) before doing anything else; popping the full F12 menu
        # open on top of it would be confusing and was never intended.
        # Gated on stadium_picker_awaiting_selection(), NOT on
        # _stadium_picker_pending alone: pending stays True after a
        # resolution until apply_stadium_runtime consumes it, and the panel
        # is already off screen by then (_resolve_stadium_picker ->
        # _hide_stadium_picker), so there is nothing left for the player to
        # resolve. Any bug that leaves pending stuck True (one did, see
        # stadium_runtime.py's picker_branch consume) used to kill F12 and
        # Start-hold for the rest of the session with no way back.
        can_toggle = (
            (menu_input_fg or self._d3d_menu_visible)
            and now >= self._overlay_toggle_ready_at
            and not self.stadium_picker_awaiting_selection()
            # The Rich in-game menu draws its own panel over the R3 screen and reads the same
            # keys: F12 must not open the overlay on top of it. Opening only: a menu that is
            # already open still closes.
            and (self._d3d_menu_visible or not self._rich_menu_on_screen())
        )

        # Each key edge below is OR'd with its hook-latched counterpart
        # (_consume_overlay_key_edge) — see that method's docstring: a plain
        # "down this tick, not down last tick" level comparison alone can
        # miss a press whose whole down+up cycle completes inside one Tk
        # gap. The overlay's own keys (Settings > Controls) use the
        # equivalent latch for the hotkey-poll/hook combo
        # (_consume_hotkey_edge), consumed once per key even when both
        # actions share it (F12 / F12 held), and fed with the key's level to
        # a BindingTracker per action (press / hold / tap).
        #
        # Each _consume_overlay_key_edge(...) call below is stored in its
        # own variable and always evaluated, never folded into an
        # `a or b`/`b or a` expression — `or` short-circuits, and skipping
        # the call on a tick where the level check already fired would
        # leave that key's latch un-consumed, ready to fire a SECOND, stale
        # edge on some later, unrelated tick once the level check happens
        # to read False.
        bindings = self.input_bindings
        menu_key_edges = {vk for vk in bindings.menu_hook_vks if self._consume_hotkey_edge(vk)}
        menu_key_toggle = self._update_key_tracker(
            self._overlay_key_trackers, OVERLAY_MENU, bindings, menu_key_edges, now,
        )
        team_kits_key_press = self._update_key_tracker(
            self._overlay_key_trackers, TEAM_KITS, bindings, menu_key_edges, now,
        )
        escape_latched = self._consume_overlay_key_edge(VK_ESCAPE)
        left_latched = self._consume_overlay_key_edge(VK_LEFT)
        right_latched = self._consume_overlay_key_edge(VK_RIGHT)
        up_latched = self._consume_overlay_key_edge(VK_UP)
        down_latched = self._consume_overlay_key_edge(VK_DOWN)
        pgup_latched = self._consume_overlay_key_edge(VK_PRIOR)
        pgdn_latched = self._consume_overlay_key_edge(VK_NEXT)
        home_latched = self._consume_overlay_key_edge(VK_HOME)
        end_latched = self._consume_overlay_key_edge(VK_END)
        enter_latched = self._consume_overlay_key_edge(VK_RETURN)
        key_escape_edge = (key_escape_down and not self._overlay_escape_down) or escape_latched
        key_left_edge = (key_left_down and not self._overlay_left_down) or left_latched
        key_right_edge = (key_right_down and not self._overlay_right_down) or right_latched
        key_up_edge = (key_up_down and not self._overlay_up_down) or up_latched
        key_down_edge = (key_down_down and not self._overlay_down_down) or down_latched
        key_pgup_edge = (key_pgup_down and not self._overlay_pgup_down) or pgup_latched
        key_pgdn_edge = (key_pgdn_down and not self._overlay_pgdn_down) or pgdn_latched
        key_home_edge = (key_home_down and not self._overlay_home_down) or home_latched
        key_end_edge = (key_end_down and not self._overlay_end_down) or end_latched
        key_enter_edge = (
            key_enter_down and not getattr(self, "_overlay_enter_down", False)
        ) or enter_latched
        a_edge = bool(gp_edge_buttons & XINPUT_GAMEPAD_A) and not bool(prev_buttons & XINPUT_GAMEPAD_A)
        b_edge = bool(gp_edge_buttons & XINPUT_GAMEPAD_B) and not bool(prev_buttons & XINPUT_GAMEPAD_B)
        x_edge = bool(gp_edge_buttons & XINPUT_GAMEPAD_X) and not bool(prev_buttons & XINPUT_GAMEPAD_X)
        y_edge = bool(gp_edge_buttons & XINPUT_GAMEPAD_Y) and not bool(prev_buttons & XINPUT_GAMEPAD_Y)
        y_up_edge = (not y_down) and bool(prev_buttons & XINPUT_GAMEPAD_Y)

        # The gamepad's overlay and Team Kits bindings (Start held 0.6s and
        # Select held 0.6s by default): press, hold or tap detection per
        # binding, see input_bindings.BindingTracker. Start and Select held
        # together do neither (combo_held).
        pad_menu_toggle = self._update_pad_tracker(
            self._overlay_pad_trackers, OVERLAY_MENU, bindings, gp_edge_buttons, gamepad_buttons, now,
        )
        pad_team_kits = self._update_pad_tracker(
            self._overlay_pad_trackers, TEAM_KITS, bindings, gp_edge_buttons, gamepad_buttons, now,
        )

        # A Team Kits binding: the Kits tab's Team Kits editor, the same
        # screen as picking Kits -> Team Kits by hand — opens the menu
        # straight on it, or moves an already open menu there. With the
        # overlay on a key's press and Team Kits on the same key held (F12
        # by default), the press opens the menu at once and the hold, 0.6s
        # into that same press, moves it to Team Kits.
        team_kits_trigger = team_kits_key_press or pad_team_kits
        team_kits_source = "Team Kits key" if team_kits_key_press else "gamepad Team Kits binding"
        menu_toggle = menu_key_toggle or pad_menu_toggle or (team_kits_trigger and not self._d3d_menu_visible)
        if menu_toggle and can_toggle:
            self._d3d_menu_visible = not self._d3d_menu_visible
            self._overlay_toggle_ready_at = now + 0.22
            # Opened by a Team Kits binding: on the Kits tab from the first
            # frame (the tab index goes out with the menu state just below).
            open_team_kits = (
                self._d3d_menu_visible and team_kits_trigger and "kits" in self._overlay_tab_names
            )
            if open_team_kits:
                self._overlay_tab_index = self._overlay_tab_names.index("kits")
            elif self._d3d_menu_visible and self._overlay_open_on_dashboard() \
                    and "dashboard" in self._overlay_tab_names:
                # Dashboard "Overlay" setting: every F12 open starts there.
                self._overlay_tab_index = self._overlay_tab_names.index("dashboard")
            self.log(
                f"D3D menu {'opened' if self._d3d_menu_visible else 'closed'}"
                + (f" on Team Kits via {team_kits_source}" if open_team_kits else "")
            )
            self._publish_overlay_menu_state()
            if self._d3d_menu_visible:
                self._install_mouse_wheel_hook()
                self._install_keyboard_hook()
                self._clear_overlay_wizard_state()
                self._overlay_selected_scope = None
                self._overlay_selected_kittype = None
                self._overlay_kit_sets_cache = []
                self._overlay_scope_phase = True
                self._reset_stadium_browser()
                self._overlay_stadium_catalog_cache = None
                if open_team_kits:
                    self._enter_kits_mode("team")
                else:
                    self._update_menu_content()
            else:
                # The press that closed the menu doesn't go on to reopen it
                # on Team Kits once held, when Team Kits is the same
                # key/combination held (F12 / F12 held).
                if menu_key_toggle and bindings.key(TEAM_KITS).vk == bindings.key(OVERLAY_MENU).vk:
                    self._overlay_key_trackers[TEAM_KITS].spend()
                if pad_menu_toggle and bindings.pad(TEAM_KITS).buttons == bindings.pad(OVERLAY_MENU).buttons:
                    self._overlay_pad_trackers[TEAM_KITS].spend()
                self._clear_overlay_wizard_state()
                self._overlay_selected_scope = None
                self._overlay_selected_kittype = None
                self._overlay_kit_sets_cache = []
                self._overlay_scope_phase = False
                self._reset_stadium_browser()
                self._uninstall_mouse_wheel_hook()
                self._uninstall_keyboard_hook()
        elif team_kits_trigger and can_toggle and self._d3d_menu_visible:
            self._show_overlay_team_kits(team_kits_source)

        if (self._d3d_menu_visible or self._stadium_picker_pending) and inj is not None:
            # Shared with the stadium picker (see stadium_picker.rml's
            # #hint-key-row/#hint-gp-row, driven by the same OverlayShared
            # input_mode field SyncStadiumPicker reads) — must be pushed
            # whenever either surface is up, not just the general menu, or
            # the picker's own legend never updates while it's showing
            # without the F12 menu also being open (same "own flag, never
            # entangled with the general menu's state machine" reasoning as
            # the rest of the picker's input handling, see the comment above
            # the `if self._stadium_picker_pending:` block below).
            try:
                inj.set_input_mode(self._overlay_input_mode == "gamepad")
            except Exception:
                pass

        if self._d3d_menu_visible and inj is not None:
            self._push_overlay_dashboard(inj)
            try:
                # Drives #hero-btn's press-shrink for the keyboard/gamepad
                # "activate" inputs (menu.rml's #hero-btn.hero-pressed) —
                # mouse clicks already get the same feedback for free from
                # RmlUi's own :active pseudo-class, but Enter/A never touch
                # the real mouse button state, so C++ has no other way to
                # know they're currently held.
                # Not for a press that began with the Stadiums on-screen
                # keyboard open: A / Enter type its focused key there (and
                # Done closes it mid-press), they don't select a stadium.
                activate_down = bool(key_enter_down or a_down)
                if activate_down and self._overlay_osk_open and self._stadium_list_step_active():
                    self._overlay_activate_is_typing = True
                elif not activate_down:
                    self._overlay_activate_is_typing = False
                inj.set_menu_activate_down(activate_down and not self._overlay_activate_is_typing)
            except Exception:
                pass

        if self._d3d_menu_visible and key_escape_edge and now >= self._overlay_toggle_ready_at:
            self._overlay_back_or_close(now, "keyboard")

        if self._d3d_menu_visible and b_edge and now >= self._overlay_toggle_ready_at:
            if self._overlay_osk_open and self._stadium_list_step_active():
                # The on-screen keyboard closes first, keeping the search.
                self._set_osk_open(False)
                self._overlay_toggle_ready_at = now + 0.22
            elif self._overlay_wizard_phase is not None:
                self._wizard_back()
                self._overlay_toggle_ready_at = now + 0.22
            elif not self._overlay_scope_phase:
                self._overlay_scope_back()
                self._overlay_toggle_ready_at = now + 0.22
            else:
                # Latch the close intent; execute only after B is released so
                # XInputEnable(TRUE) fires when B is already up — preventing the
                # game from seeing the same B press that closed the overlay.
                self._overlay_b_close_pending = True

        if self._overlay_b_close_pending and not b_down:
            self._overlay_b_close_pending = False
            if self._d3d_menu_visible:
                self._d3d_menu_visible = False
                self._overlay_toggle_ready_at = now + 0.22
                self.log("D3D menu closed via gamepad B")
                self._uninstall_mouse_wheel_hook()
                self._uninstall_keyboard_hook()
                self._publish_overlay_menu_state()

        # Stadiums list step: country strip, search and on-screen keyboard
        # (_publish_stadium_browser). Y tap opens/closes the keyboard — read
        # on RELEASE so it can be told from a 0.6s hold, which clears the
        # search and the country (same press/hold latch as Start). LT / RT
        # change the country, keyboard open or not (PgUp / PgDn on the
        # keyboard, see the list block below; Tab / Shift+Tab too, see
        # _drain_overlay_typing). The triggers can't be bound in Settings >
        # Controls and the kit hotkeys are dropped while the menu is open, so
        # they never collide. With the on-screen keyboard open, D-pad / left
        # stick / arrow keys move the focused key, A / Enter press it, X
        # deletes.
        list_step = self._d3d_menu_visible and self._stadium_list_step_active()
        if y_edge:
            self._overlay_gp_y_pressed_at = now
            self._overlay_gp_y_hold_latched = False
        if y_down and self._overlay_gp_y_pressed_at > 0.0 and not self._overlay_gp_y_hold_latched:
            if now - self._overlay_gp_y_pressed_at >= 0.60:
                self._overlay_gp_y_hold_latched = True
                if list_step:
                    self._clear_stadium_browser()
        # A tap whose press and release both fell between two ticks has no
        # up edge of its own (the button was never seen down).
        y_tap = y_up_edge or (y_edge and not y_down)
        if list_step and y_tap and not self._overlay_gp_y_hold_latched:
            self._set_osk_open(not self._overlay_osk_open)
        if not y_down:
            self._overlay_gp_y_pressed_at = 0.0
            self._overlay_gp_y_hold_latched = False

        osk_open = list_step and self._overlay_osk_open
        if osk_open:
            if x_edge:
                self._set_stadium_query(self._overlay_stadium_query[:-1])
            self._sync_osk_focus_input(
                now, gp_edge_buttons, gamepad_buttons, prev_buttons, stick_lx, stick_ly,
                {"up": key_up_down, "down": key_down_down, "left": key_left_down, "right": key_right_down},
                {"up": key_up_edge, "down": key_down_edge, "left": key_left_edge, "right": key_right_edge},
            )
        if list_step:
            trig_l = bool(gamepad_buttons & GP_LEFT_TRIGGER)
            trig_r = bool(gamepad_buttons & GP_RIGHT_TRIGGER)
            trig_l_edge = bool(gp_edge_buttons & GP_LEFT_TRIGGER) and not bool(prev_buttons & GP_LEFT_TRIGGER)
            trig_r_edge = bool(gp_edge_buttons & GP_RIGHT_TRIGGER) and not bool(prev_buttons & GP_RIGHT_TRIGGER)
            if trig_l_edge or trig_r_edge:
                self._cycle_stadium_country(-1 if trig_l_edge else 1)
                self._overlay_country_repeat_at = now + 0.40
            elif (trig_l or trig_r) and now >= self._overlay_country_repeat_at:
                self._cycle_stadium_country(-1 if trig_l else 1)
                self._overlay_country_repeat_at = now + 0.03
            # PgUp / PgDn: previous / next country, here and not in the list
            # navigation block below, which is skipped while the on-screen
            # keyboard is open or the search leaves the list empty — just when
            # switching country is wanted most.
            if key_pgup_edge or key_pgdn_edge:
                self._cycle_stadium_country(-1 if key_pgup_edge else 1)

        # X: Movies-tab mute toggle (#hero-mute-btn's gamepad hint, see
        # menu.rml's .hero-mute-gp-icon) — a single tap, no hold gesture
        # needed unlike Y above, so a plain edge-on-press check is enough.
        # Gated to the Movies tab so a stray X press elsewhere doesn't
        # silently flip a mute state nothing on screen reflects.
        if (self._d3d_menu_visible and x_edge and now >= self._overlay_toggle_ready_at
                and self._overlay_tab_names[self._overlay_tab_index] == "movies"):
            self._toggle_movie_mute()
            self._overlay_toggle_ready_at = now + 0.22

        # Tab switch: same initial-delay-then-repeat feel as list navigation
        # below (hold L/R or Left/Right to keep cycling tabs, not just one
        # step per press). In the Kits tab's Team Kits editor only the arrow
        # keys are taken (they change the highlighted row, see the block
        # right below); LB/RB still switch tabs.
        if self._d3d_menu_visible:
            arrows_free = (not self._overlay_team_kits_active() and not osk_open
                           and not self._overlay_on_dashboard())
            tab_left_down = left_shoulder_down or (key_left_down and arrows_free)
            tab_right_down = right_shoulder_down or (key_right_down and arrows_free)
            if left_shoulder_edge or (key_left_edge and arrows_free):
                self._set_overlay_tab(self._overlay_tab_index - 1, "gamepad-l")
                self._overlay_tab_ready_at = now + 0.40
            elif right_shoulder_edge or (key_right_edge and arrows_free):
                self._set_overlay_tab(self._overlay_tab_index + 1, "gamepad-r")
                self._overlay_tab_ready_at = now + 0.40
            elif (tab_left_down or tab_right_down) and now >= self._overlay_tab_ready_at:
                if tab_left_down:
                    self._set_overlay_tab(self._overlay_tab_index - 1, "gamepad-l")
                else:
                    self._set_overlay_tab(self._overlay_tab_index + 1, "gamepad-r")
                self._overlay_tab_ready_at = now + 0.03

        # Kits tab, Team Kits editor: Left/Right (arrow keys, D-pad, left
        # stick X) change the highlighted row's value — ‹ › in its label.
        # Same press-then-repeat feel as the list, with a slower repeat:
        # each step is a choice (and a combination/goalkeeper step saves).
        if self._overlay_team_kits_active():
            dpad_left_down = bool(gamepad_buttons & XINPUT_GAMEPAD_DPAD_LEFT)
            dpad_right_down = bool(gamepad_buttons & XINPUT_GAMEPAD_DPAD_RIGHT)
            dpad_left_edge = bool(gp_edge_buttons & XINPUT_GAMEPAD_DPAD_LEFT) and not bool(prev_buttons & XINPUT_GAMEPAD_DPAD_LEFT)
            dpad_right_edge = bool(gp_edge_buttons & XINPUT_GAMEPAD_DPAD_RIGHT) and not bool(prev_buttons & XINPUT_GAMEPAD_DPAD_RIGHT)
            lstick_left_down = stick_lx < -STICK_ACTIVITY_DEADZONE
            lstick_right_down = stick_lx > STICK_ACTIVITY_DEADZONE
            lstick_lr_in_zone = lstick_left_down or lstick_right_down
            lstick_lr_entered_zone = lstick_lr_in_zone and not self._overlay_gp_lstick_lr_prev_in_zone
            self._overlay_gp_lstick_lr_prev_in_zone = lstick_lr_in_zone
            held_left = key_left_down or dpad_left_down or lstick_left_down
            held_right = key_right_down or dpad_right_down or lstick_right_down
            if key_left_edge or dpad_left_edge or (lstick_lr_entered_zone and lstick_left_down):
                self._cycle_team_kit_row(-1)
                self._overlay_team_kit_repeat_at = now + 0.40
            elif key_right_edge or dpad_right_edge or (lstick_lr_entered_zone and lstick_right_down):
                self._cycle_team_kit_row(1)
                self._overlay_team_kit_repeat_at = now + 0.40
            elif (held_left or held_right) and now >= self._overlay_team_kit_repeat_at:
                self._cycle_team_kit_row(-1 if held_left else 1)
                self._overlay_team_kit_repeat_at = now + 0.15
            # Shortcuts, one step per press: LT / RT move the highlight to the
            # home / away panel on the same row; L3 / R3 (stick clicks) step
            # the home / away goalkeeper wherever the highlight is.
            for bit, action in (
                (GP_LEFT_TRIGGER, lambda: self._focus_team_kit_side(HOME)),
                (GP_RIGHT_TRIGGER, lambda: self._focus_team_kit_side(AWAY)),
                (XINPUT_GAMEPAD_LEFT_THUMB, lambda: self._cycle_team_kit_gk(HOME)),
                (XINPUT_GAMEPAD_RIGHT_THUMB, lambda: self._cycle_team_kit_gk(AWAY)),
            ):
                if gp_edge_buttons & bit and not prev_buttons & bit:
                    action()
        # A kit drawing the editor was waiting for is ready (its worker thread
        # only flags it — see _team_kit_art_worker): write the screen again.
        if self._overlay_team_kit_art_dirty:
            self._overlay_team_kit_art_dirty = False
            if self._overlay_team_kits_active():
                self._push_team_kit_editor()

        # F12 Dashboard tab: 2D focus (overlay_dashboard_nav.DashboardNav).
        # Arrow keys, D-pad and left stick move between the cards and into the
        # plugins / activity lists; right stick, PgUp/PgDn, Home/End and the
        # wheel scroll the focused list. A fresh Left/Right *key* press at the
        # grid's edge still switches tab (the keyboard has no LB/RB); LB/RB
        # always do (block above). The generic list block below never runs
        # here: the Dashboard publishes no list items.
        if self._d3d_menu_visible and self._overlay_on_dashboard() and not osk_open:
            self._sync_dashboard_input(
                now, gamepad_buttons, gp_edge_buttons, prev_buttons, stick_lx, stick_ly, stick_ry,
                {"up": key_up_down, "down": key_down_down, "left": key_left_down, "right": key_right_down},
                {"up": key_up_edge, "down": key_down_edge, "left": key_left_edge, "right": key_right_edge,
                 "pgup": key_pgup_edge, "pgdn": key_pgdn_edge, "home": key_home_edge, "end": key_end_edge},
            )

        # DPAD up/down: navigate list items (with initial delay + repeat).
        # Not while the Stadiums on-screen keyboard is open: those inputs
        # move its focused key instead (_sync_osk_focus_input).
        if self._d3d_menu_visible and self._overlay_item_count > 0 and not osk_open:
            nav_step = 1
            dpad_up   = bool(gamepad_buttons & XINPUT_GAMEPAD_DPAD_UP)
            dpad_down = bool(gamepad_buttons & XINPUT_GAMEPAD_DPAD_DOWN)
            dpad_up_edge   = bool(gp_edge_buttons & XINPUT_GAMEPAD_DPAD_UP)   and not bool(prev_buttons & XINPUT_GAMEPAD_DPAD_UP)
            dpad_down_edge = bool(gp_edge_buttons & XINPUT_GAMEPAD_DPAD_DOWN) and not bool(prev_buttons & XINPUT_GAMEPAD_DPAD_DOWN)
            nav_up = dpad_up or key_up_down
            nav_down = dpad_down or key_down_down
            if dpad_up_edge or key_up_edge:
                self._navigate_menu_items(-nav_step)
                self._overlay_nav_repeat_at = now + 0.40
            elif dpad_down_edge or key_down_edge:
                self._navigate_menu_items(nav_step)
                self._overlay_nav_repeat_at = now + 0.40
            elif (nav_up or nav_down) and now >= self._overlay_nav_repeat_at:
                self._navigate_menu_items(-nav_step if nav_up else nav_step)
                self._overlay_nav_repeat_at = now + 0.03
            # PgUp / PgDn page the list, except on the Stadiums list step,
            # where they are the previous / next country (handled above).
            if list_step:
                pass
            elif key_pgup_edge:
                self._navigate_menu_items(-self._overlay_visible_rows)
            elif key_pgdn_edge:
                self._navigate_menu_items(self._overlay_visible_rows)
            elif key_home_edge:
                self._set_menu_selection(0)
            elif key_end_edge:
                self._set_menu_selection(self._overlay_item_count - 1)
            wheel_steps = self._overlay_mouse_wheel_steps
            if wheel_steps:
                self._overlay_mouse_wheel_steps = 0
                # One item per notch (matches the arrow keys' own step of 1),
                # not *3: on a short list (e.g. the wizard's 2-option scope
                # picker) a 3-item jump through a 2-item circular list lands
                # on the same index regardless of scroll direction (-3 % 2
                # == 3 % 2 == 1), which is exactly what read as "scroll
                # direction reversed/random" — direction only becomes
                # reliably distinguishable once the step size is 1. A fast
                # real-world scroll already accumulates multiple notches
                # into wheel_steps before this fires (WH_MOUSE_LL hook adds
                # one per notch as they happen), so long lists still move
                # several items on a fast flick — this isn't losing speed,
                # just removing an artificial multiplier on top of it.
                self._navigate_menu_items(-wheel_steps)

            abs_ry = abs(int(stick_ry))
            deadzone = 9000
            if abs_ry > deadzone:
                norm = min(1.0, float(abs_ry - deadzone) / float(32767 - deadzone))
                step = max(1, int(round(1.0 + norm * 9.0)))
                interval = max(0.04, 0.18 - (norm * 0.12))
                if now >= self._overlay_gp_rstick_repeat_at:
                    self._navigate_menu_items(-step if stick_ry > 0 else step)
                    self._overlay_gp_rstick_repeat_at = now + interval
            else:
                self._overlay_gp_rstick_repeat_at = now

            lstick_up = stick_ly > deadzone
            lstick_down = stick_ly < -deadzone
            lstick_in_zone = lstick_up or lstick_down
            lstick_entered_zone = lstick_in_zone and not self._overlay_gp_lstick_prev_in_zone
            self._overlay_gp_lstick_prev_in_zone = lstick_in_zone
            lstick_nav_step = 1
            if lstick_entered_zone:
                self._navigate_menu_items(-lstick_nav_step if lstick_up else lstick_nav_step)
                self._overlay_gp_lstick_repeat_at = now + 0.40
            elif lstick_in_zone and now >= self._overlay_gp_lstick_repeat_at:
                self._navigate_menu_items(-lstick_nav_step if lstick_up else lstick_nav_step)
                self._overlay_gp_lstick_repeat_at = now + 0.03

        if self._d3d_menu_visible and (key_enter_edge or a_edge):
            if osk_open:
                self._press_osk_key(self._overlay_osk_focus)
            else:
                self._activate_overlay_selected_item("confirm")

        # Manual stadium picker (see _open_stadium_picker in
        # stadium_runtime.py) — entirely independent of _d3d_menu_visible's
        # tab/wizard state (same "own flag, never entangled with the general
        # menu's state machine" reasoning as its C++ side, see
        # stadium_picker_visible's field comment in cgfs16_overlay.cpp), so
        # this reads the tick's already-computed key/gamepad edges directly
        # rather than reusing any of the general-menu-gated locals above
        # (those are only assigned when _d3d_menu_visible was already true
        # this tick, which the picker must work without).
        if self._stadium_picker_pending:
            dpad_up_p = bool(gamepad_buttons & XINPUT_GAMEPAD_DPAD_UP)
            dpad_down_p = bool(gamepad_buttons & XINPUT_GAMEPAD_DPAD_DOWN)
            dpad_up_edge_p = bool(gp_edge_buttons & XINPUT_GAMEPAD_DPAD_UP) and not bool(prev_buttons & XINPUT_GAMEPAD_DPAD_UP)
            dpad_down_edge_p = bool(gp_edge_buttons & XINPUT_GAMEPAD_DPAD_DOWN) and not bool(prev_buttons & XINPUT_GAMEPAD_DPAD_DOWN)
            nav_up_p = dpad_up_p or key_up_down
            nav_down_p = dpad_down_p or key_down_down
            if inj is not None:
                wheel_steps = self._overlay_mouse_wheel_steps
                if wheel_steps:
                    self._overlay_mouse_wheel_steps = 0
                    # Pure view-scroll -- see add_stadium_picker_wheel_delta's
                    # docstring. Doesn't touch _stadium_picker_index; RmlUi
                    # scrolls #list natively regardless of which row is
                    # currently keyboard/gamepad-highlighted, same as a real
                    # scrollbar not moving the selection in a normal listbox.
                    try:
                        inj.add_stadium_picker_wheel_delta(wheel_steps)
                    except Exception:
                        pass
            count = len(self._stadium_picker_candidates)
            if count > 0 and inj is not None:
                moved = False
                if dpad_up_edge_p or key_up_edge:
                    self._stadium_picker_index = (self._stadium_picker_index - 1) % count
                    moved = True
                    self._stadium_picker_nav_repeat_at = now + 0.40
                elif dpad_down_edge_p or key_down_edge:
                    self._stadium_picker_index = (self._stadium_picker_index + 1) % count
                    moved = True
                    self._stadium_picker_nav_repeat_at = now + 0.40
                elif (nav_up_p or nav_down_p) and now >= self._stadium_picker_nav_repeat_at:
                    self._stadium_picker_index = (self._stadium_picker_index + (-1 if nav_up_p else 1)) % count
                    moved = True
                    self._stadium_picker_nav_repeat_at = now + 0.10
                if moved:
                    try:
                        inj.set_stadium_picker_selection(self._stadium_picker_index)
                    except Exception:
                        pass
            if count > 0 and key_enter_edge:
                self._resolve_stadium_picker(self._stadium_picker_candidates[self._stadium_picker_index])
            elif count > 0 and a_edge:
                # Gamepad confirm: latch until A is released instead of
                # resolving (and hiding the picker) on the press edge itself —
                # same "wait for release" pattern the general F12 menu already
                # uses for its gamepad-B close (see _overlay_b_close_pending
                # above). Resolving immediately flips stadium_picker_visible
                # to 0, and HookedPresent's XInputEnable(TRUE) can then fire
                # on the very next frame while A is still physically held,
                # letting that same press reach FIFA underneath — diagnosed
                # as the cause of "pressing A also interacts with the game"
                # reports; not yet independently confirmed live beyond that
                # report matching this exact mechanism. Keyboard Enter has no
                # such race (blocked unconditionally by the low-level
                # keyboard hook), so it keeps resolving immediately above.
                self._stadium_picker_gp_confirm_pending = self._stadium_picker_candidates[self._stadium_picker_index]
            elif key_escape_edge:
                self._resolve_stadium_picker(None)
            elif b_edge:
                self._stadium_picker_gp_cancel_pending = True  # same release-latch reasoning as A above
            elif inj is not None:
                self._handle_stadium_picker_event(inj)

            if self._stadium_picker_gp_confirm_pending is not None and not a_down:
                chosen = self._stadium_picker_gp_confirm_pending
                self._stadium_picker_gp_confirm_pending = None
                self._resolve_stadium_picker(chosen)
            if self._stadium_picker_gp_cancel_pending and not b_down:
                self._stadium_picker_gp_cancel_pending = False
                self._resolve_stadium_picker(None)

        self._overlay_up_down = key_up_down
        self._overlay_down_down = key_down_down
        self._overlay_left_down = key_left_down
        self._overlay_right_down = key_right_down
        self._overlay_escape_down = key_escape_down
        self._overlay_pgup_down = key_pgup_down
        self._overlay_pgdn_down = key_pgdn_down
        self._overlay_home_down = key_home_down
        self._overlay_end_down = key_end_down
        self._overlay_enter_down = key_enter_down
        self._overlay_gp_prev_buttons = gamepad_buttons

        if self._d3d_menu_visible and menu_input_fg:
            self._best_effort_neutralize_game_keys()

        # Auto-close if FIFA exits
        if self._d3d_menu_visible and not self._fifa_hwnd:
            self._d3d_menu_visible = False
            self._clear_overlay_wizard_state()
            self._reset_stadium_browser()
            self._uninstall_mouse_wheel_hook()
            self._uninstall_keyboard_hook()
            self._publish_overlay_menu_state()

        if self._stadium_picker_pending and not self._fifa_hwnd:
            self._resolve_stadium_picker(None)

        if not self._fifa_hwnd:
            self._uninstall_hotkey_poll_thread()
            self._uninstall_gamepad_poll_thread()

    def _load_xinput_dll(self):
        # Only xinput1_4 can say which pad a player is (Gamepads tab, see
        # xinput_players.py); stays None on the older DLLs.
        self._xinput_capabilities_ex = None
        for dll_name in ("xinput1_4", "xinput1_3", "xinput9_1_0"):
            try:
                dll = ctypes.WinDLL(dll_name, use_last_error=True)
                dll.XInputGetState.argtypes = [wintypes.DWORD, ctypes.POINTER(XINPUT_STATE)]
                dll.XInputGetState.restype = wintypes.DWORD
                if dll_name == "xinput1_4":
                    self._xinput_capabilities_ex = bind_capabilities_ex(dll)
                self.log(f"XInput initialized from {dll_name}.dll")
                return dll
            except Exception:
                continue
        self.log("XInput unavailable; gamepad overlay controls disabled")
        return None

    def _get_gamepad_snapshot(self) -> tuple[int, int, int, int, int]:
        if self._xinput is None:
            return 0, 0, 0, 0, 0
        indices = [self._active_gamepad_index] + [i for i in range(4) if i != self._active_gamepad_index]
        for index in indices:
            state = XINPUT_STATE()
            try:
                result = int(self._xinput.XInputGetState(index, ctypes.byref(state)))
            except Exception:
                continue
            if result == XINPUT_SUCCESS:
                self._active_gamepad_index = index
                pad = state.Gamepad
                buttons = int(pad.wButtons) | analog_pad_bits(
                    int(pad.bLeftTrigger), int(pad.bRightTrigger), int(pad.sThumbRX), int(pad.sThumbRY),
                )
                return (
                    buttons,
                    int(state.Gamepad.sThumbRX),
                    int(state.Gamepad.sThumbRY),
                    int(state.Gamepad.sThumbLY),
                    int(state.Gamepad.sThumbLX),
                )
        self._active_gamepad_index = 0
        return 0, 0, 0, 0, 0

    def _get_gamepad_buttons(self) -> int:
        buttons, _rx, _ry, _ly, _lx = self._get_gamepad_snapshot()
        return buttons

    def _install_gamepad_poll_thread(self) -> None:
        """Continuous XInput polling thread — same "poll fast on a
        dedicated thread, latch for the slower Tk-tick consumer" pattern as
        _install_hotkey_poll_thread, applied to the D3D menu's gamepad
        buttons/DPAD. Reported live 2026-09-14: gamepad navigation (and,
        separately, keyboard) sometimes needed several presses before one
        registered. Root cause: every gamepad edge in _sync_d3d_menu_input
        used to be computed from a single XInputGetState() sample taken
        once per ~40ms Tk tick, compared against the previous tick's sample
        — a press-and-release cycle (a fast D-pad tap, or any tick merely
        delayed by other work on the Tk main thread) that completed
        entirely inside one tick's gap was never observed as "down" on
        either sampled tick, so the whole press vanished with no edge ever
        firing. This thread polls at ~100Hz, independent of the Tk tick,
        and OR-accumulates every button seen down into a latch consumed
        once per Tk tick (see _consume_gamepad_state) — a transient press
        between two Tk polls is still captured. Idempotent: a cheap no-op
        if the thread is already alive."""
        if self._gamepad_poll_thread is not None and self._gamepad_poll_thread.is_alive():
            return
        self._gamepad_poll_stop.clear()
        t = threading.Thread(target=self._gamepad_poll_thread_func, name="gamepad-poll", daemon=True)
        t.start()
        self._gamepad_poll_thread = t

    def _gamepad_poll_thread_func(self) -> None:
        while not self._gamepad_poll_stop.is_set():
            try:
                buttons, rx, ry, ly, lx = self._get_gamepad_snapshot()
            except Exception:
                buttons, rx, ry, ly, lx = 0, 0, 0, 0, 0
            with self._gamepad_poll_lock:
                self._overlay_gp_latched_buttons |= buttons
                self._kit_gp_latched_buttons |= buttons
                self._overlay_gp_raw_buttons = buttons
                self._overlay_gp_raw_rx = rx
                self._overlay_gp_raw_ry = ry
                self._overlay_gp_raw_ly = ly
                self._overlay_gp_raw_lx = lx
            self._gamepad_poll_stop.wait(0.01)
        with self._gamepad_poll_lock:
            self._overlay_gp_latched_buttons = 0
            self._kit_gp_latched_buttons = 0
            self._overlay_gp_raw_buttons = 0
            self._overlay_gp_raw_rx = 0
            self._overlay_gp_raw_ry = 0
            self._overlay_gp_raw_ly = 0
            self._overlay_gp_raw_lx = 0

    def _uninstall_gamepad_poll_thread(self) -> None:
        self._gamepad_poll_stop.set()
        t = self._gamepad_poll_thread
        if t is not None:
            t.join(timeout=1.0)
            self._gamepad_poll_thread = None
        with self._gamepad_poll_lock:
            self._overlay_gp_latched_buttons = 0
            self._kit_gp_latched_buttons = 0
            self._overlay_gp_raw_buttons = 0

    def _consume_gamepad_state(self) -> tuple[int, int, int, int, int, int]:
        """Returns (edge_buttons, raw_buttons, stick_rx, stick_ry, stick_ly, stick_lx).

        edge_buttons is the OR of every button the poll thread saw down
        since the last call — it may include a button already released by
        now, so it must only ever be used to detect a NEW press
        (edge_buttons & BIT and not prev_raw & BIT), never as a "currently
        held" state. raw_buttons is this instant's live snapshot, for
        level/hold/release checks exactly as before this fix (deadzones,
        "still held" repeat-scroll, B/A release-latching, gamepad_active
        for the input-mode hint). Falls back to a direct single sample —
        the pre-fix behavior — if the poll thread isn't running."""
        if self._gamepad_poll_thread is None or not self._gamepad_poll_thread.is_alive():
            raw, rx, ry, ly, lx = self._get_gamepad_snapshot()
            return raw, raw, rx, ry, ly, lx
        with self._gamepad_poll_lock:
            edge_buttons = self._overlay_gp_latched_buttons
            raw_buttons = self._overlay_gp_raw_buttons
            rx, ry, ly, lx = (
                self._overlay_gp_raw_rx,
                self._overlay_gp_raw_ry,
                self._overlay_gp_raw_ly,
                self._overlay_gp_raw_lx,
            )
            # Reset the latch baseline to the live level: a still-held
            # button stays represented for the next consume, but a bit that
            # was only transiently seen and has since released isn't
            # carried forward indefinitely — it already did its one job,
            # this edge.
            self._overlay_gp_latched_buttons = raw_buttons
        return edge_buttons, raw_buttons, rx, ry, ly, lx

    def _consume_kit_gamepad_state(self) -> tuple[int, int]:
        """(edge_buttons, raw_buttons) for the kit hotkeys — the same latch
        as _consume_gamepad_state, kept separately (_kit_gp_latched_buttons)
        because that one belongs to _sync_d3d_menu_input, which consumes it
        every tick before _sync_kit_hotkeys runs (and doesn't run at all
        with the overlay disabled)."""
        if self._gamepad_poll_thread is None or not self._gamepad_poll_thread.is_alive():
            raw = self._get_gamepad_buttons()
            return raw, raw
        with self._gamepad_poll_lock:
            edge_buttons = self._kit_gp_latched_buttons
            raw_buttons = self._overlay_gp_raw_buttons
            self._kit_gp_latched_buttons = raw_buttons
        return edge_buttons, raw_buttons

    @staticmethod
    def _update_pad_tracker(trackers: dict, action: str, bindings, edge_buttons: int, raw_buttons: int,
                            now: float) -> bool:
        """One input tick of `action`'s gamepad binding: True when it fires
        (pressed, held long enough, or tapped — its pad_mode)."""
        seen, held = bindings.pad_state(action, edge_buttons, raw_buttons)
        return trackers.setdefault(action, BindingTracker()).update(bindings.pad_mode(action), seen, held, now)

    def _update_key_tracker(self, trackers: dict, action: str, bindings, edge_vks: set[int], now: float) -> bool:
        """The same for `action`'s key: `edge_vks` are the bound keys whose
        press was latched since the last tick (already consumed — a key two
        actions share has only one latch)."""
        vk = bindings.key(action).vk
        held = bool(vk) and self._is_hotkey_down(vk)
        return trackers.setdefault(action, BindingTracker()).update(
            bindings.key_mode(action), held or vk in edge_vks, held, now,
        )

    def _set_overlay_tab(self, index: int, source: str) -> None:
        if not self._overlay_tab_names:
            return
        normalized = index % len(self._overlay_tab_names)
        if normalized == self._overlay_tab_index:
            return
        self._overlay_tab_index = normalized
        tab_name = self._overlay_tab_names[self._overlay_tab_index]
        self.log(f"Overlay menu tab changed to {tab_name} via {source}")
        self._clear_overlay_wizard_state()
        self._overlay_selected_scope = None
        self._overlay_selected_kittype = None
        self._overlay_kit_sets_cache = []
        self._overlay_scope_phase = True
        self._reset_stadium_browser()
        self._publish_overlay_menu_state()
        if self._d3d_injector is not None:
            try:
                self._d3d_injector.push_menu_event(100 + self._overlay_tab_index)
            except Exception:
                pass
            if self._d3d_menu_visible:
                self._update_menu_content()

    def _publish_overlay_menu_state(self) -> None:
        if not self._d3d_menu_visible:
            # The menu can close from several different code paths (F12,
            # Escape, gamepad Start-hold/B, timeout...) — all of them funnel
            # through here, so this is the one place that reliably catches
            # every one of them for stopping a live Movies-tab preview too.
            try:
                self.movie_preview_runtime.stop()
            except Exception:
                pass
        if self._d3d_injector is None:
            return
        try:
            self._d3d_injector.set_menu_state(self._d3d_menu_visible, self._overlay_tab_index)
        except Exception:
            pass

    def _update_menu_content(self, preserve_position: bool = False, show_loading: bool = True) -> None:
        """Populate the D3D menu content list for the active tab (or current
        wizard step). preserve_position=True keeps the current selection/
        scroll instead of snapping back to the top. show_loading=False skips
        the loading spinner, which hides the rows and the preview while it is
        up: the Stadiums search / country strip refilter a cached catalog on
        every keystroke or country step, and would make the list flash."""
        inj = self._d3d_injector
        if inj is None:
            return
        if self._overlay_on_dashboard():
            # Entering the tab (or a fresh DLL): send the focus again even if
            # Python thinks the DLL already has it.
            self._overlay_dashboard_focus_sent = None
        self._push_overlay_dashboard(inj, force=True)
        # Loading spinner (cgfs16_rmlui_menu.cpp) while this function does its
        # (synchronous, on this same thread) item-list scan below — e.g.
        # discover_stadium_names() for the Stadiums tab, which can take a
        # moment. try/finally so a stuck-on spinner can't survive an
        # exception anywhere in this function.
        if show_loading:
            try:
                inj.set_menu_loading(True)
            except Exception:
                pass
        try:
            items: list[str] = []
            stadium_names: list[str] = []
            stadium_flags: list[str] = []
            try:
                def _list_dirs(base) -> list[str]:
                    if base is None:
                        return []
                    p = Path(base)
                    if not p.exists():
                        return []
                    return sorted(d.name for d in p.iterdir() if d.is_dir())

                def _list_file_stems(base) -> list[str]:
                    if base is None:
                        return []
                    p = Path(base)
                    if not p.exists():
                        return []
                    return [f.stem for f in sorted(p.iterdir()) if f.is_file()]

                def _first_img_dir(*paths) -> Path | None:
                    for p in paths:
                        if Path(p).exists():
                            return Path(p)
                    return None

                if self._overlay_on_dashboard():
                    # No list rows: the Dashboard moves its own 2D focus
                    # (_sync_dashboard_input), so the list's up/down/wheel
                    # handling stays off on this tab.
                    items = []
                elif self._overlay_scope_phase:
                    tab_name = self._overlay_tab_names[self._overlay_tab_index]
                    scope_options = self._get_scope_options_for_tab(tab_name)
                    items = [label for label, _code in scope_options]
                elif self._overlay_wizard_phase == "police":
                    items = [str(i) for i in range(1, 11)]
                elif self._overlay_wizard_phase == "pitch":
                    exedir = getattr(self, "exedir", None)
                    img_dir = _first_img_dir(
                        Path(exedir) / "FSW" / "Images" / "PitchMowPattern",
                        Path(exedir) / "FSW" / "PitchMowPattern",
                    ) if exedir else None
                    items = _list_file_stems(img_dir) or ["0"]
                elif self._overlay_wizard_phase == "net":
                    exedir = getattr(self, "exedir", None)
                    img_dir = _first_img_dir(
                        Path(exedir) / "FSW" / "Images" / "Nets",
                        Path(exedir) / "FSW" / "Nets",
                    ) if exedir else None
                    items = _list_file_stems(img_dir) or ["0"]
                elif self._overlay_wizard_phase in _PACK_WIZARD_STEPS:
                    # Same list the desktop Assign Stadium dialog's pack combos
                    # offer: a leading "None" (= no override, the stadium keeps
                    # its own GoalpostGBD/EntranceScene/net) then every pack folder.
                    items = ["None"] + _list_dirs(self._overlay_pack_dir(self._overlay_wizard_phase))
                elif self._overlay_wizard_phase == "kittype":
                    items = [self.kitmix_kittype_labels[k] for k in KIT_TYPES]
                elif self._overlay_wizard_phase == "kitside":
                    items = [label for label, _code in _KIT_SIDE_OPTIONS]
                elif self._overlay_wizard_phase == "teamkits":
                    items = self._team_kit_items()
                else:
                    tab_name = self._overlay_tab_names[self._overlay_tab_index]
                    if tab_name == "scoreboards":
                        items = _list_dirs(getattr(self, "ScoreBoard", None))
                    elif tab_name == "stadiums":
                        # Rows show the title (+ club); the real folder/archive
                        # name, which is what gets assigned, is kept parallel.
                        entries = filter_catalog(
                            self._overlay_stadium_catalog(), self._overlay_stadium_query, self._overlay_stadium_group,
                        )
                        stadium_names = [entry.name for entry in entries]
                        items = [row_label(entry) for entry in entries]
                        # Under All every row starts with its country's flag
                        # (none for stadiums without one); a chosen country
                        # would only repeat the same flag on every row.
                        if self._overlay_stadium_group is None:
                            stadium_flags = stadium_row_flags(entries, self._overlay_resources_dir())
                    elif tab_name == "movies":
                        items = _list_dirs(getattr(self, "Movies", None))
                    elif tab_name == "tvlogos":
                        items = _list_dirs(getattr(self, "TVLogo", None))
                    elif tab_name == "chants":
                        exedir = getattr(self, "exedir", None)
                        if exedir:
                            items = _list_dirs(Path(exedir) / "FSV")
                    elif tab_name == "kits":
                        team_id = (self.HID if self._overlay_selected_scope == "home" else self.AID) or ""
                        kittype_code = self._overlay_selected_kittype or "0"
                        kit_sets = self.kit_mixer.list_kit_sets(team_id, kittype_code) if team_id else []
                        # A leading None represents the team's own default/
                        # original kit (what "Restore Original Kit" would revert
                        # to) — same convention as the F7-F10 hotkey cycle, so
                        # it's selectable here as just one more entry.
                        self._overlay_kit_sets_cache = [None] + kit_sets
                        items = ["Default"] + [
                            f"{e['tourn_id']}  —  {'Complete' if e['complete'] else 'Partial'}"
                            for e in kit_sets
                        ]
            except Exception as exc:
                self.log(f"Menu content error (wizard={self._overlay_wizard_phase}): {exc}")
            self._overlay_items = items
            self._overlay_stadium_names = stadium_names if len(stadium_names) == len(items) else []
            self._overlay_stadium_row_flags = stadium_flags if len(stadium_flags) == len(items) else []
            if preserve_position:
                max_index = max(0, len(items) - 1)
                self._overlay_selected_index = max(0, min(self._overlay_selected_index, max_index))
                self._overlay_scroll_offset = max(0, min(self._overlay_scroll_offset, max_index))
            else:
                self._overlay_selected_index = 0
                self._overlay_scroll_offset  = 0
                if self._overlay_wizard_phase in _PACK_WIZARD_STEPS:
                    self._preselect_current_pack(items)
                elif (self._overlay_scope_phase
                        and self._overlay_tab_names[self._overlay_tab_index] == "kits"):
                    # The Team/Custom chooser starts on the mode used last.
                    codes = [code for _label, code in self._get_scope_options_for_tab("kits")]
                    if self._overlay_kit_mode_last in codes and len(items) == len(codes):
                        self._overlay_selected_index = codes.index(self._overlay_kit_mode_last)
            self._overlay_item_count     = len(items)
            self._overlay_window_base    = 0

            # Wizard step header shown above the item list
            phase = self._overlay_wizard_phase
            if self._overlay_on_dashboard():
                header = ""
            elif self._overlay_scope_phase:
                tab_name = self._overlay_tab_names[self._overlay_tab_index]
                if tab_name == "kits":
                    header = self.tr("overlay.kits.mode_header")
                else:
                    header = f"Select scope  ->  {tab_name.rstrip('s').title()}"
            elif phase == "kitside":
                header = self.tr("overlay.kits.side_header")
            elif phase == "teamkits":
                header = self._team_kit_header()
            elif phase == "police":
                header = f"Stadium: {self._overlay_wizard_stadium or '?'}  ->  Police Pattern"
            elif phase == "pitch":
                header = f"Police: {self._overlay_wizard_police or '?'}  ->  Pitch Mow Pattern"
            elif phase == "net":
                header = f"Pitch: {self._overlay_wizard_pitch or '?'}  ->  Net Pattern"
            elif phase == "goalpost":
                header = f"Net: {self._overlay_wizard_net or '?'}  ->  Goalpost Model"
            elif phase == "goalposttexture":
                header = f"Model: {self._overlay_wizard_goalpost or '?'}  ->  Goalpost Texture"
            elif phase == "netmesh":
                header = f"Texture: {self._overlay_wizard_goalpost_texture or '?'}  ->  Net Mesh"
            elif phase == "entrancecam":
                header = f"Net Mesh: {self._overlay_wizard_net_mesh or '?'}  ->  Entrance Camera"
            elif phase == "kittype":
                team_label = "Home Team" if self._overlay_selected_scope == "home" else "Away Team"
                header = f"{team_label}  ->  Select Kit Type"
            else:
                scope_label = ""
                if self._overlay_selected_scope is not None:
                    tab_name = self._overlay_tab_names[self._overlay_tab_index]
                    options = _KIT_SIDE_OPTIONS if tab_name == "kits" else self._get_scope_options_for_tab(tab_name)
                    for label, code in options:
                        if code == self._overlay_selected_scope:
                            scope_label = label
                            break
                if self._overlay_tab_names[self._overlay_tab_index] == "kits" and scope_label:
                    kittype_label = "Home"
                    for key, code in KIT_TYPES.items():
                        if code == self._overlay_selected_kittype:
                            kittype_label = self.kitmix_kittype_labels.get(key, key.capitalize())
                            break
                    header = f"[{scope_label}]  ->  {kittype_label}"
                else:
                    header = f"[{scope_label}]" if scope_label else ""
            self._overlay_list_header = header
            try:
                inj.set_list_header(header)
            except Exception:
                pass

            self._refresh_d3d_window()
            self._update_d3d_preview_image()
            # Shows the Team Kits editor's screen, or clears it on every other
            # tab/step — this runs on every one of those changes.
            self._push_team_kit_editor()
            self._publish_stadium_browser()
        finally:
            try:
                inj.set_menu_loading(False)
            except Exception:
                pass

    def _refresh_d3d_window(self) -> None:
        """Write a sliding window of the current tab's items to shared memory."""
        inj = self._d3d_injector
        if inj is None:
            return
        items = self._overlay_items
        total = len(items)
        scroll = self._overlay_scroll_offset
        sel = self._overlay_selected_index

        from .d3d_injector import _MAX_MENU_ITEMS as _WIN
        # Align window so that the scroll position sits in the lower quarter.
        base = max(0, scroll - _WIN // 4)
        base = min(base, max(0, total - _WIN))
        # Ensure the selection is always inside the window.
        if sel < base:
            base = max(0, sel)
        elif sel >= base + _WIN:
            base = max(0, sel - _WIN + 1)

        self._overlay_window_base = base
        window_items = items[base : base + _WIN]
        window_scroll = max(0, scroll - base)
        window_sel = max(0, sel - base)
        window_names = [self._overlay_item_name(i) for i in range(base, min(total, base + _WIN))]
        window_thumbs = self._resolve_stadium_row_thumbs(window_names)
        window_flags = self._overlay_stadium_row_flags[base:base + _WIN] or None
        try:
            inj.set_menu_content(window_items, window_sel, window_scroll, thumb_paths=window_thumbs,
                                 row_flags=window_flags)
            inj.set_window_info(total, base)
        except Exception:
            pass

    def _resolve_stadium_row_thumbs(self, window_items: list[str]) -> list[str] | None:
        """Per-row thumbnail paths for the Stadiums tab's list (Phase 3 visual
        redesign) — None for every other tab/phase, so set_menu_content()
        clears menu_item_thumb_paths[] instead of leaving stale entries from
        a previous Stadiums visit. Uses the same
        _resolve_stadium_preview_path_or_default() the big hero preview
        already calls for the selected item, cached per stadium name since
        it does real filesystem lookups and the same names recur constantly
        while scrolling."""
        if self._overlay_scope_phase or self._overlay_wizard_phase is not None:
            return None
        if self._overlay_tab_names[self._overlay_tab_index] != "stadiums":
            return None
        if self.overlay_performance_mode_var.get():
            return None
        cache = self._overlay_stadium_thumb_cache
        thumbs: list[str] = []
        for name in window_items:
            cached = cache.get(name)
            if cached is None:
                try:
                    path = self._resolve_stadium_preview_path_or_default(name)
                except Exception:
                    path = None
                cached = str(path) if path else ""
                cache[name] = cached
            thumbs.append(cached)
        return thumbs

    def _get_scope_options_for_tab(self, tab_name: str) -> list[tuple[str, str]]:
        """Return [(display_label, scope_code)] for all valid scopes of the tab."""
        if tab_name in {"scoreboards", "tvlogos"}:
            return [
                ("Home Team", "2"),
                ("Derby", "4"),
                ("Default / Friendly", "3"),
                ("Round", "1"),
                ("Tournament", "0"),
            ]
        if tab_name == "movies":
            return [
                ("Home Team", "3"),
                ("Derby", "2"),
                ("Round", "1"),
                ("Tournament", "0"),
            ]
        if tab_name == "stadiums":
            return [
                ("Home Team", "0"),
                ("Round", "1"),
                ("Tournament", "4"),
            ]
        if tab_name == "kits":
            # The Kits tab's first step is not a scope but the mode: Team Kits
            # (the team's own kit combinations, written to its team_<id>.lua —
            # see _enter_kits_mode) or Custom Kits (kit sets applied straight to
            # a live team_id, HID/AID: side -> kit type -> kit set). The side
            # is its own step there now (_KIT_SIDE_OPTIONS, phase "kitside").
            return [
                (self.tr("overlay.kits.mode_team"), "team"),
                (self.tr("overlay.kits.mode_custom"), "custom"),
            ]
        return []

    def _resolve_overlay_assignment_target(self, tab_name: str, scope_override: str | None = None) -> tuple[str | None, str | None]:
        if tab_name in {"scoreboards", "tvlogos"}:
            scope = scope_override if scope_override is not None else self.assignment_runtime.default_scope_for_scoreboard()
            return self.assignment_runtime.resolve_assignment_target(
                scope,
                {
                    "0": (self.TOURNAME, "Tournament"),
                    "1": (self.TOURROUNDID, "Round"),
                    "2": (self.HID, "Home Team"),
                    "3": ("0", "Default"),
                    "4": (self.derby if self.HID and self.AID else "", "Derby"),
                },
            )
        if tab_name == "movies":
            scope = scope_override if scope_override is not None else self.assignment_runtime.default_scope_for_movie()
            return self.assignment_runtime.resolve_assignment_target(
                scope,
                {
                    "0": (self.TOURNAME, "Tournament"),
                    "1": (self.TOURROUNDID, "Round"),
                    "2": (self.derby if self.HID and self.AID else "", "Derby"),
                    "3": (self.HID, "Home Team"),
                },
            )
        if tab_name == "stadiums":
            scope = scope_override if scope_override is not None else self.assignment_runtime.default_scope_for_stadium()
            return self.assignment_runtime.resolve_assignment_target(
                scope,
                {
                    "0": (self.HID, "Home Team"),
                    "1": (self.TOURROUNDID, "Round"),
                    "4": (self.TOURNAME, "Tournament"),
                },
            )
        return None, None

    def _write_overlay_assignment(self, key: str, comp: str, value: str, source: str, chosen_stadium: str | None = None) -> bool:
        if not comp or not key:
            return False
        try:
            self.settings_ini.write(comp, value, key)
            self.settings_ini.save()
            self.log(f"Overlay assignment ({source}): [{key}] {comp}={value}")
            if self._d3d_menu_visible:
                self._d3d_menu_visible = False
                self._overlay_scope_phase = False
                self._overlay_selected_scope = None
                self._reset_stadium_browser()
                self._clear_overlay_wizard_state()
                self._uninstall_mouse_wheel_hook()
                self._uninstall_keyboard_hook()
                self._publish_overlay_menu_state()
                # Every other close path logs; this one didn't, which is why a
                # session's log could show "D3D menu opened" with no matching
                # "closed" and look like the menu was still open (2026-09-25).
                self.log(f"D3D menu closed after assignment ({source})")
            # Stadium assignments need the full runtime (may trigger loading modal).
            # Movie/scoreboard assignments skip apply_stadium_runtime to avoid
            # triggering a stadium reload as a side effect.
            if key in {"stadium", "comp"}:
                if chosen_stadium:
                    # The player just explicitly picked ONE stadium via this
                    # wizard for the match about to be played -- pre-resolve
                    # the manual stadium picker for the exact signature
                    # apply_stadium_runtime() is about to (re)compute, so it
                    # applies this choice directly instead of popping the
                    # in-game picker to ask again among every stadium
                    # assigned to this key (this entry may already hold
                    # others too -- see _append_overlay_stadium). Mirrors the
                    # state _resolve_stadium_picker() leaves behind after a
                    # real picker click.
                    self._stadium_picker_signature = (self._kickoff_generation, key, comp, value, self.HID, self.TOURNAME, self.TOURROUNDID)
                    self._stadium_picker_pending = True
                    self._stadium_picker_resolved = True
                    self._stadium_picker_chosen = chosen_stadium
                self.apply_all_runtime()
            else:
                self.apply_scoreboard_runtime()
                self.apply_movie_runtime()
            return True
        except Exception as exc:
            self.log(f"Overlay assignment failed ({source})", exc, exc_info=sys.exc_info())
            return False

    def _append_overlay_stadium(self, comp: str, key: str, stadium: str, police: str, pitch: str, net: str) -> str:
        """Compose the settings.ini value for the F12 overlay's stadium-assign
        wizard (_activate_wizard_step's final "entrancecam" phase). If this key already has
        one or more stadiums assigned -- e.g. from the desktop Stadium
        Settings editor's multi-stadium support -- the newly picked one is
        APPENDED, each stadium keeping its own police/pitch/net, instead of
        overwriting the whole entry. Overwriting used to silently drop every
        other stadium already assigned to this key. Re-picking a stadium
        that's already assigned updates its own police/pitch/net in place
        instead of duplicating it. See
        StadiumRuntime._parse_stadium_entries for the per-stadium value
        format this reads/writes."""
        from .d3d_injector import _MAX_STADIUM_PICKER_ITEMS  # same cap the in-game picker itself enforces

        entries: list[tuple[str, str, str, str]] = []
        try:
            if comp and key and self.settings_ini.key_exists(comp, key):
                entries = self.stadium_runtime._parse_stadium_entries(self.settings_ini.read(comp, key))
        except Exception:
            entries = []
        entries = [entry for entry in entries if entry[0] != stadium]
        if len(entries) >= _MAX_STADIUM_PICKER_ITEMS:
            self.log(
                f"Overlay wizard: [{key}] {comp} already has {len(entries)} stadiums "
                f"(max {_MAX_STADIUM_PICKER_ITEMS}); dropping the oldest to add {stadium}"
            )
            entries.pop(0)
        entries.append((stadium, police, pitch, net))
        return ",".join(field for entry in entries for field in entry)

    def _overlay_scope_back(self) -> None:
        """Returns from a tab's final list to its previous step. For most
        tabs that's the shared scope step, but kits has an extra kittype
        wizard step in between scope and the final list (see _wizard_back),
        so its final list backs up to THAT instead of skipping past it."""
        tab_name = self._overlay_tab_names[self._overlay_tab_index]
        if tab_name == "kits":
            self._overlay_wizard_phase = "kittype"
        else:
            self._overlay_scope_phase = True
            self._overlay_selected_scope = None
        self._update_menu_content()

    def _clear_overlay_wizard_state(self) -> None:
        """Drops the Stadiums assign wizard back to "not started": no phase,
        no stadium, none of its per-step picks. Every place that abandons or
        restarts the wizard goes through here so a newly added step's pick
        can't be left stale by one of them forgetting it."""
        self._overlay_wizard_phase = None
        self._overlay_wizard_stadium = None
        self._overlay_wizard_police = None
        self._overlay_wizard_pitch = None
        self._overlay_wizard_net = None
        self._overlay_wizard_goalpost = None
        self._overlay_wizard_goalpost_texture = None
        self._overlay_wizard_net_mesh = None

    def _overlay_pack_dir(self, phase: str) -> Path | None:
        """The FSW/<dir> folder a pack step lists (see _PACK_WIZARD_STEPS) —
        None until the FIFA folder is known."""
        exedir = getattr(self, "exedir", None)
        step = _PACK_WIZARD_STEPS.get(phase)
        if not exedir or not step:
            return None
        return Path(exedir, "FSW", *step[0])

    def _preselect_current_pack(self, items: list[str]) -> None:
        """Puts the cursor on the pack this stadium already has configured, if
        any. Picking "None" here CLEARS the stadium's existing override (same
        as the desktop dialog), so a player who just wants to keep one — e.g.
        re-assigning the stadium to another team, or changing only the model —
        can confirm straight through instead of having to find it again in the
        list. Falls back to row 0 ("None") when nothing is set or the pack no
        longer exists. Reads the raw value, whether or not its module is on."""
        stadium = self._overlay_wizard_stadium
        step = _PACK_WIZARD_STEPS.get(self._overlay_wizard_phase)
        if not stadium or not step:
            return
        try:
            section = step[1]
            current = self.settings_ini.read(stadium, section).strip() if self.settings_ini.key_exists(stadium, section) else ""
        except Exception:
            return
        if current and current in items:
            self._overlay_selected_index = items.index(current)
            self._scroll_to_selection(self._overlay_selected_index)

    def _wizard_back(self) -> None:
        if self._overlay_wizard_phase in _STADIUM_WIZARD_PHASES[1:]:
            # One stadium step back; leaving "police" falls through to the else below.
            phases = _STADIUM_WIZARD_PHASES
            self._overlay_wizard_phase = phases[phases.index(self._overlay_wizard_phase) - 1]
        elif self._overlay_wizard_phase == "kittype":
            # Unlike stadium's police/pitch/net (steps AFTER the final list,
            # refining an already-picked stadium), Custom Kits' steps come
            # BEFORE its final list: chooser -> kitside -> kittype -> kit sets.
            self._overlay_wizard_phase = "kitside"
            self._overlay_selected_scope = None
            self._overlay_selected_kittype = None
        elif self._overlay_wizard_phase in ("kitside", "teamkits"):
            # Back to the Kits tab's Team/Custom chooser (its scope step).
            self._overlay_wizard_phase = None
            self._overlay_scope_phase = True
            self._overlay_selected_scope = None
            self._overlay_selected_kittype = None
        else:
            self._clear_overlay_wizard_state()
        self._update_menu_content()

    # ------------------------------------------------------------------
    # Stadiums list step: country strip + search (stadium_catalog), shown by
    # the DLL from StadiumBrowserShared. Replaced the old country "Filter"
    # bubble (multi-select codes) on 2026-12-11.
    # ------------------------------------------------------------------
    def _stadium_list_step_active(self) -> bool:
        return (
            self._d3d_menu_visible
            and not self._overlay_scope_phase
            and self._overlay_wizard_phase is None
            and self._overlay_tab_names[self._overlay_tab_index] == "stadiums"
        )

    def _reset_stadium_browser(self) -> None:
        """Back to All / no search / keyboard closed (menu open/close, tab change)."""
        self._overlay_stadium_group = None
        self._overlay_stadium_query = ""
        self._overlay_osk_open = False
        self._overlay_osk_focus = _OSK_START_KEY
        self._overlay_chip_window_base = 0

    def _overlay_resources_dir(self) -> Path:
        content = rmlui_content_dir()
        return content.parent if content is not None else Path(".")

    def _overlay_stadium_catalog_and_chips(self):
        """(entries, chips) for StadiumGBD, rebuilt when the folder, the UI
        language or the team DB changes, and on every new F12 visit."""
        root = getattr(self, "targetpath", None)
        if not root:
            return [], []
        team_db = getattr(self, "team_db", None)
        teams = getattr(team_db, "team_cache", None)
        teams = teams if isinstance(teams, dict) else {}
        language = getattr(getattr(self, "localization", None), "language", "en")
        key = catalog_cache_key(Path(root), language, bool(teams))
        cache = self._overlay_stadium_catalog_cache
        if cache is not None and cache[0] == key:
            return cache[1], cache[2]
        entries = build_catalog(
            discover_stadium_names(root), assignments_from_ini(getattr(self, "settings_ini", None)), teams, self.tr,
        )
        chips = country_chips(entries, self.tr, self._overlay_resources_dir())
        self._overlay_stadium_catalog_cache = (key, entries, chips)
        return entries, chips

    def _overlay_stadium_catalog(self):
        return self._overlay_stadium_catalog_and_chips()[0]

    def _overlay_item_name(self, index: int) -> str:
        """What row `index` stands for: the real stadium name on the Stadiums
        list step (rows show a title there), the row text everywhere else."""
        names = self._overlay_stadium_names
        if names and len(names) == len(self._overlay_items) and self._stadium_list_step_active():
            return names[index] if 0 <= index < len(names) else ""
        return self._overlay_items[index] if 0 <= index < len(self._overlay_items) else ""

    def _overlay_selected_stadium_name(self) -> str:
        return self._overlay_item_name(self._overlay_selected_index)

    def _cycle_stadium_country(self, step: int) -> None:
        """Previous/next chip of the country strip ("All" first, wraps)."""
        if not self._stadium_list_step_active():
            return
        _entries, chips = self._overlay_stadium_catalog_and_chips()
        groups = [chip.group for chip in chips] or [None]
        current = groups.index(self._overlay_stadium_group) if self._overlay_stadium_group in groups else 0
        self._overlay_stadium_group = groups[(current + step) % len(groups)]
        self._update_menu_content(show_loading=False)

    def _select_stadium_country(self, group) -> None:
        if self._overlay_stadium_group == group:
            return
        self._overlay_stadium_group = group
        self._update_menu_content(show_loading=False)

    def _set_stadium_query(self, text: str) -> None:
        text = (text or "")[:MAX_QUERY_LEN]
        if text == self._overlay_stadium_query:
            return
        self._overlay_stadium_query = text
        self._update_menu_content(show_loading=False)

    def _clear_stadium_browser(self) -> None:
        """Search and country back to empty/All (gamepad Y held, Delete)."""
        if not self._overlay_stadium_query and self._overlay_stadium_group is None:
            return
        self._overlay_stadium_query = ""
        self._overlay_stadium_group = None
        self._update_menu_content(show_loading=False)

    def _stadium_chip_window(self, chips) -> tuple[int, int]:
        """(first chip shown, slot of the selected chip) — the window follows
        the selection so the selected chip is always on screen."""
        groups = [chip.group for chip in chips]
        selected = groups.index(self._overlay_stadium_group) if self._overlay_stadium_group in groups else 0
        base = self._overlay_chip_window_base
        if selected < base:
            base = selected
        elif selected >= base + _MAX_COUNTRY_CHIPS:
            base = selected - _MAX_COUNTRY_CHIPS + 1
        base = max(0, min(base, max(0, len(chips) - _MAX_COUNTRY_CHIPS)))
        self._overlay_chip_window_base = base
        return base, selected - base

    def _publish_stadium_browser(self) -> None:
        """Search field, country strip window and keyboard for the DLL, or
        None off the Stadiums list step."""
        inj = self._d3d_injector
        if inj is None:
            return
        state = None
        if self._stadium_list_step_active():
            entries, chips = self._overlay_stadium_catalog_and_chips()
            base, slot = self._stadium_chip_window(chips)
            window = chips[base:base + _MAX_COUNTRY_CHIPS]
            state = StadiumBrowserState(
                search_text=self._overlay_stadium_query,
                placeholder=self.tr("overlay.stadiums.search_placeholder"),
                count_text=self.tr("overlay.stadiums.count", shown=len(self._overlay_items), total=len(entries)),
                search_focused=self._overlay_osk_open,
                chips=[(f"{chip.label} ({chip.count})", str(chip.flag) if chip.flag else "") for chip in window],
                selected_slot=slot,
                can_left=base > 0,
                can_right=base + _MAX_COUNTRY_CHIPS < len(chips),
                keyboard_visible=self._overlay_osk_open,
                keyboard_focus=self._overlay_osk_focus,
                key_labels=[self.tr(_OSK_SPECIAL_LABELS[key]) if key in _OSK_SPECIAL_LABELS else key.upper()
                            for key in OSK_KEYS],
                strip_hints=(self.tr("overlay.stadiums.prev_country_key"), self.tr("overlay.stadiums.next_country_key")),
                reset_hints=self._stadium_reset_hints(),
                flag_dir=str(self._overlay_resources_dir() / "rmlui" / "flags"),
            )
        try:
            inj.set_stadium_browser(state)
        except Exception:
            pass

    def _stadium_reset_hints(self) -> tuple:
        """How to clear the search and the country (Y held / Delete), shown
        only while there is something to clear."""
        if not self._overlay_stadium_query and self._overlay_stadium_group is None:
            return ("", "", "")
        return (self.tr("overlay.stadiums.reset_hold"), self.tr("overlay.stadiums.reset"),
                self.tr("overlay.stadiums.reset_key"))

    def _set_osk_open(self, value: bool) -> None:
        """Shows/hides the Stadiums on-screen keyboard; opening puts the focus
        on Q. The search text is kept either way."""
        if self._overlay_osk_open == value:
            return
        self._overlay_osk_open = value
        if value:
            self._overlay_osk_focus = _OSK_START_KEY
        self._publish_stadium_browser()

    def _press_osk_key(self, key_id: int) -> None:
        """On-screen keyboard key `key_id` pressed (A / Enter / a click)."""
        if not 0 <= key_id < len(OSK_KEYS):
            return
        self._overlay_osk_focus = key_id
        text, done = osk_apply_key(self._overlay_stadium_query, OSK_KEYS[key_id])
        if done:
            self._overlay_osk_open = False
        if text != self._overlay_stadium_query:
            self._set_stadium_query(text)
        else:
            self._publish_stadium_browser()

    def _sync_osk_focus_input(self, now, gp_edge_buttons, gamepad_buttons, prev_buttons, stick_lx, stick_ly,
                              keys_down, key_edges) -> None:
        """Moves the on-screen keyboard's focused key: D-pad, left stick and
        arrow keys, a step per press, then repeating while held (slower than
        the list: each step is one key). The mouse wheel keeps scrolling the
        list."""
        deadzone = 9000
        pad = {
            "up": XINPUT_GAMEPAD_DPAD_UP, "down": XINPUT_GAMEPAD_DPAD_DOWN,
            "left": XINPUT_GAMEPAD_DPAD_LEFT, "right": XINPUT_GAMEPAD_DPAD_RIGHT,
        }
        stick = {
            "up": stick_ly > deadzone, "down": stick_ly < -deadzone,
            "left": stick_lx < -deadzone, "right": stick_lx > deadzone,
        }
        order = ("up", "down", "left", "right")
        held = next((d for d in order if gamepad_buttons & pad[d] or stick[d] or keys_down[d]), "")
        edge = next(
            (d for d in order if (gp_edge_buttons & pad[d] and not prev_buttons & pad[d]) or key_edges[d]), "",
        )
        if not edge and held and held != self._overlay_gp_osk_prev_dir:
            edge = held   # the stick just entered a direction
        self._overlay_gp_osk_prev_dir = held
        step = ""
        if edge:
            step = edge
            self._overlay_osk_repeat_at = now + 0.40
        elif held and now >= self._overlay_osk_repeat_at:
            step = held
            self._overlay_osk_repeat_at = now + 0.10
        if step:
            focus = osk_move(self._overlay_osk_focus, step)
            if focus != self._overlay_osk_focus:
                self._overlay_osk_focus = focus
                self._publish_stadium_browser()
        wheel_steps = self._overlay_mouse_wheel_steps
        if wheel_steps:
            self._overlay_mouse_wheel_steps = 0
            self._navigate_menu_items(-wheel_steps)

    def _drain_overlay_typing(self) -> None:
        """Applies the keys _keyboard_proc captured on the Stadiums list
        step: characters and Backspace edit the search, Tab / Shift+Tab
        change the country, Delete clears both (like Y held). Dropped if the
        list step was left meanwhile."""
        queue = self._overlay_typed_queue
        if not queue:
            return
        on_list = self._stadium_list_step_active()
        text = self._overlay_stadium_query
        while queue:
            try:
                vk, shift = queue.popleft()
            except IndexError:
                break
            if not on_list:
                continue
            self._overlay_input_mode = "keyboard"
            if vk == _VK_TAB:
                self._cycle_stadium_country(-1 if shift else 1)
            elif vk == _VK_DELETE:
                self._set_stadium_query(text)
                self._clear_stadium_browser()
                text = ""
            elif vk == _VK_BACK:
                text = text[:-1]
            else:
                char = char_for_vk(vk)
                if char:
                    text, _done = osk_apply_key(text, char)
        if on_list:
            self._set_stadium_query(text)

    def _handle_stadium_browser_event(self, kind: int, index: int) -> bool:
        """Mouse clicks on the Stadiums list step (cgfs16_rmlui_menu.cpp):
        12 a country chip (slot in the shown window), 13 the strip's arrows
        (0 previous, 1 next), 14 the search field (opens the keyboard), 15
        an on-screen keyboard key (key id)."""
        if not self._stadium_list_step_active():
            return False
        if kind == 12:
            _entries, chips = self._overlay_stadium_catalog_and_chips()
            position = self._overlay_chip_window_base + index
            if 0 <= index < _MAX_COUNTRY_CHIPS and position < len(chips):
                self._select_stadium_country(chips[position].group)
        elif kind == 13:
            self._cycle_stadium_country(-1 if index == 0 else 1)
        elif kind == 14:
            self._set_osk_open(True)
        elif kind == 15:
            self._press_osk_key(index)
        else:
            return False
        return True

    def _activate_overlay_selected_item(self, source: str) -> None:
        if self._overlay_on_dashboard():
            self._activate_dashboard_focus(source)
            return
        if self._overlay_scope_phase:
            tab_name = self._overlay_tab_names[self._overlay_tab_index]
            scope_options = self._get_scope_options_for_tab(tab_name)
            if not scope_options:
                return
            sel = max(0, min(self._overlay_selected_index, len(scope_options) - 1))
            _label, code = scope_options[sel]
            if tab_name == "kits":
                self._enter_kits_mode(code)
                return
            self._overlay_selected_scope = code
            self._overlay_scope_phase = False
            self._update_menu_content()
            return

        if self._overlay_wizard_phase is not None:
            self._activate_wizard_step(source)
            return

        tab_name = self._overlay_tab_names[self._overlay_tab_index]
        if tab_name == "kits":
            self._activate_kits_selection(source)
            return

        if not self._overlay_items:
            return
        sel = max(0, min(self._overlay_selected_index, len(self._overlay_items) - 1))
        selected_item = (self._overlay_items[sel] or "").strip()
        if not selected_item:
            return

        self.assignment_runtime.refresh_context_for_assignment()
        comp, resolved = self._resolve_overlay_assignment_target(tab_name, scope_override=self._overlay_selected_scope)
        if not comp:
            self.log(f"Overlay assign skipped ({source}): no usable context for tab={tab_name}")
            return

        if tab_name == "scoreboards":
            key = {"Home Team": "HomeTeamScoreBoard", "Derby": "DerbyScoreBoard"}.get(resolved, "Scoreboard")
            self._write_overlay_assignment(key, comp, selected_item, source)
            return
        if tab_name == "tvlogos":
            key = {"Home Team": "HomeTeamTvLogo", "Derby": "DerbyTvLogo"}.get(resolved, "TVLogo")
            self._write_overlay_assignment(key, comp, selected_item, source)
            return
        if tab_name == "movies":
            if resolved == "Home Team":
                key = "TeamMovies"
            elif resolved == "Derby":
                key = "DerbyMatch"
            else:
                key = "movies"
            self._write_overlay_assignment(key, comp, selected_item, source)
            return
        if tab_name == "stadiums":
            stadium_name = self._overlay_item_name(sel)
            if not stadium_name:
                return
            self._clear_overlay_wizard_state()
            self._overlay_wizard_stadium = stadium_name
            self._overlay_wizard_phase = "police"
            self._update_menu_content()
            return

    def _activate_kits_selection(self, source: str) -> None:
        """Applies the highlighted kit set immediately (live team_id, not a
        settings.ini assignment — see _get_scope_options_for_tab), then
        closes the menu, mirroring _write_overlay_assignment's close-on-apply
        behavior for the other tabs."""
        if not self._overlay_kit_sets_cache:
            return
        sel = max(0, min(self._overlay_selected_index, len(self._overlay_kit_sets_cache) - 1))
        entry = self._overlay_kit_sets_cache[sel]
        team_id = (self.HID if self._overlay_selected_scope == "home" else self.AID) or ""
        kittype_code = self._overlay_selected_kittype or "0"
        if not team_id:
            self.log(f"Overlay kit apply skipped ({source}): no {self._overlay_selected_scope} team context")
            return
        try:
            if entry is None:
                self.kit_mixer.restore_kit_type_linked(team_id, kittype_code)
                self.log(f"Overlay kit restored to default ({source}): team={team_id} kittype={kittype_code}")
            else:
                self.kit_mixer.apply_kit_set_linked(team_id, kittype_code, entry["tourn_id"])
                self.log(f"Overlay kit applied ({source}): team={team_id} kittype={kittype_code} tourn={entry['tourn_id']}")
        except Exception as exc:
            self.log(f"Overlay kit apply failed ({source})", exc, exc_info=sys.exc_info())
            return
        self._d3d_menu_visible = False
        self._overlay_scope_phase = True
        self._overlay_selected_scope = None
        self._overlay_wizard_phase = None
        self._overlay_selected_kittype = None
        self._overlay_kit_sets_cache = []
        self._uninstall_mouse_wheel_hook()
        self._uninstall_keyboard_hook()
        self._publish_overlay_menu_state()

    # ------------------------------------------------------------------
    # Kits tab, Team Kits editor (wizard phase "teamkits"): the teams' own
    # kit combinations (Kits > Team in the main window, same team_<id>.lua),
    # one kit_classic_editor.TeamKitSide per side of the match. Every row is
    # one side's combination, kit, shirt/shorts/socks or goalkeeper; ‹ ›
    # (Left/Right) change it and A/Enter saves the garments. The 12 rows are
    # still the menu's list items (so Up/Down, the wheel and the selection
    # work as in every list), but the DLL draws them as a PES-style two-kit
    # screen (menu.rml's #kit-editor) from what _push_team_kit_editor writes;
    # each kit is three garment layers drawn in the background
    # (_team_kit_art), stacked by the DLL so a garment swaps instantly.
    # ------------------------------------------------------------------
    def _overlay_team_kits_active(self) -> bool:
        return (
            self._d3d_menu_visible
            and not self._overlay_scope_phase
            and self._overlay_wizard_phase == "teamkits"
            and self._overlay_tab_names[self._overlay_tab_index] == "kits"
        )

    def _open_team_kit_sides(self) -> None:
        """(Re)reads both teams of the match from disk. Leaves None (nothing to
        edit) without a FIFA folder or a known home and away team."""
        self._overlay_team_kit_sides = None
        # Drawings are remembered by kit file path only; a kit file can change
        # between visits (Custom Kits copies kit sets onto it), and the disk
        # cache behind layer_path/render_path is keyed by mtime, so asking
        # again is cheap.
        self._overlay_team_kit_art.clear()
        home, away = str(self.HID or "").strip(), str(self.AID or "").strip()
        if getattr(self, "fifaEXE", "default") == "default":
            return
        if not (home.isdigit() and away.isdigit() and int(home) > 0 and int(away) > 0):
            return
        runtime = self.kit_classic
        try:
            runtime.kits(refresh=True)
            self._overlay_team_kit_sides = open_sides(
                runtime, int(home), int(away), lambda n: self.tr("kitclassic.default_name", n=n),
            )
        except Exception as exc:
            self.log("Overlay Team Kits: could not read the teams' Lua files", exc, exc_info=sys.exc_info())
            return
        self._prerender_team_kit_art()

    def _team_kit_items(self) -> list[str]:
        """One row per side and value (kit_classic_editor.ROWS), home side first;
        _overlay_team_kit_rows says which (side, row) each one is. A garment
        changed but not saved yet ends in "•"."""
        sides = self._overlay_team_kit_sides
        self._overlay_team_kit_rows = []
        if sides is None:
            no_fifa = getattr(self, "fifaEXE", "default") == "default"
            return [self.tr("message.warning.select_fifa_first" if no_fifa else "overlay.teamkits.no_match")]
        items = []
        for side in sides:
            tag = self.tr("kitclassic.badge_home" if side.side == HOME else "kitclassic.badge_away")
            for row in ROWS:
                text = f"{tag} · {self.tr(_TEAM_KIT_ROW_KEYS[row])}:  ‹ {self._team_kit_value(side, row)} ›"
                if row in PART_ROWS:
                    part = PART_ROWS.index(row)
                    if side.parts[part] != side.saved_parts[part]:
                        text += "  •"
                items.append(text)
                self._overlay_team_kit_rows.append((side.side, row))
        return items

    def _team_kit_value(self, side, row: int) -> str:
        if row == ROW_COMBINATION:
            cursor = side.combination_cursor
            if cursor is None:
                return self.tr("kitclassic.original_kits")
            if cursor == NEW:
                return self.tr("overlay.teamkits.new_combination")
            return f"{cursor + 1}. {side.tc.items[cursor].name}"
        if row == ROW_KIT:
            return self.tr("kitclassic.card_kit", slot=side.slot)
        if row in PART_ROWS:
            return self.tr("kitclassic.card_kit", slot=side.parts[PART_ROWS.index(row)])
        gk = side.gk
        return self.tr("kitclassic.gk_auto") if gk is None else self.tr("kitclassic.gk_kit", kit=gk)

    def _team_kit_header(self) -> str:
        title = self.tr("overlay.teamkits.title")
        sides = self._overlay_team_kit_sides
        if sides is None:
            return title
        names = [self._resolve_team_name(str(side.team)) or str(side.team) for side in sides]
        header = f"{title}  ·  {names[0]}  vs  {names[1]}"
        if not sides[0].editable:
            header += "  ·  " + self.tr("overlay.teamkits.readonly")
        return header

    def _team_kit_focus(self):
        """(TeamKitSide, row) of the highlighted row, or (None, None)."""
        sides = self._overlay_team_kit_sides
        sel = self._overlay_selected_index
        if sides is None or not 0 <= sel < len(self._overlay_team_kit_rows):
            return None, None
        side_index, row = self._overlay_team_kit_rows[sel]
        return sides[side_index], row

    def _cycle_team_kit_row(self, direction: int) -> None:
        """Left/Right on the highlighted row (see the editor's input block in
        _sync_d3d_menu_input)."""
        if not self._overlay_team_kits_active():
            return
        side, row = self._team_kit_focus()
        if side is None:
            return
        self._cycle_team_kit_value(side, row, direction)

    def _cycle_team_kit_gk(self, side_index: int, direction: int = 1) -> None:
        """L3 / R3: one step of that side's goalkeeper, without moving the
        highlight (saved at once, like ‹ › on its row)."""
        sides = self._overlay_team_kit_sides
        if not self._overlay_team_kits_active() or sides is None:
            return
        self._cycle_team_kit_value(sides[side_index], ROW_GK, direction)

    def _focus_team_kit_side(self, side_index: int) -> None:
        """LT / RT: highlight the same row on the home / away panel."""
        rows = self._overlay_team_kit_rows
        if not self._overlay_team_kits_active() or self._overlay_team_kit_sides is None:
            return
        sel = self._overlay_selected_index
        row = rows[sel][1] if 0 <= sel < len(rows) else ROW_COMBINATION
        if (side_index, row) in rows:
            self._set_menu_selection(rows.index((side_index, row)))

    def _cycle_team_kit_value(self, side, row: int, direction: int) -> None:
        try:
            saved = side.cycle(row, direction)
        except Exception as exc:
            self._team_kit_save_failed(side, exc)
            return
        if saved:
            self._team_kit_saved(side)
        self._refresh_team_kit_rows()

    def _commit_team_kit_row(self, source: str) -> None:
        """A/Enter (or the hero button / a double-click): saves the highlighted
        side's garments, creating a combination on "+ New" or the original kits."""
        side, _row = self._team_kit_focus()
        if side is None:
            return
        try:
            saved = side.commit()
        except Exception as exc:
            self._team_kit_save_failed(side, exc)
            return
        if saved:
            self.log(f"Overlay Team Kits: garments saved ({source}): team {side.team}, kit {side.slot}")
            self._team_kit_saved(side)
        self._refresh_team_kit_rows()

    def _team_kit_saved(self, side) -> None:
        """The main window's Kits > Team tab keeps its own copy of each team: make
        it read this one again."""
        view = getattr(self, "kit_classic_view", None)
        if view is None:
            return
        try:
            view.invalidate(side.team)
        except Exception as exc:
            self.log("Overlay Team Kits: could not refresh the Kits > Team tab", exc, exc_info=sys.exc_info())

    def _team_kit_save_failed(self, side, exc: Exception) -> None:
        """The change didn't reach the file: say why and read both teams again,
        so the rows show what is really saved."""
        self.log(f"Overlay Team Kits: could not save team {side.team}", exc, exc_info=sys.exc_info())
        try:
            self._show_toast_notification(self.tr("overlay.teamkits.title"),
                                          self.tr("kitclassic.status.save_failed", error=exc), 1)
        except Exception:
            pass
        self._open_team_kit_sides()
        self._refresh_team_kit_rows()

    def _refresh_team_kit_rows(self) -> None:
        """Rewrites the rows, header and the editor's screen after a change,
        keeping the cursor. Not _update_menu_content: its loading spinner would
        blink on every Left/Right press."""
        items = self._team_kit_items()
        self._overlay_items = items
        self._overlay_item_count = len(items)
        self._overlay_selected_index = max(0, min(self._overlay_selected_index, len(items) - 1))
        self._overlay_list_header = self._team_kit_header()
        inj = self._d3d_injector
        if inj is not None:
            try:
                inj.set_list_header(self._overlay_list_header)
            except Exception:
                pass
        self._refresh_d3d_window()
        self._update_d3d_preview_image()
        self._push_team_kit_editor()

    def _push_team_kit_editor(self) -> None:
        """Writes the editor's screen to shared memory (set_kit_editor), or hides
        it outside the editor. Called on every menu content change (so leaving
        the editor clears it), after every change in it, and when a drawing it
        was waiting for is ready (_sync_d3d_menu_input)."""
        inj = self._d3d_injector
        if inj is None:
            return
        state = None
        if self._overlay_team_kits_active():
            sides = self._overlay_team_kit_sides
            state = {
                "editable": sides is not None and sides[0].editable,
                "message": "" if sides is not None else (self._overlay_items[0] if self._overlay_items else ""),
                "save_label": self.tr("overlay.teamkits.save"),
                "row_names": [self.tr(_TEAM_KIT_ROW_KEYS[row]) for row in ROWS],
                "sides": [self._team_kit_side_state(side) for side in sides] if sides is not None else [],
            }
        try:
            inj.set_kit_editor(state)
        except Exception:
            pass

    def _team_kit_side_state(self, side) -> dict:
        """One half of the editor's screen (see d3d_injector._KitEditorSide)."""
        home = side.side == HOME
        sources = side.layer_sources()
        gk = side.gk
        if home:
            crest = getattr(self, "_home_crest_png_large", "") or getattr(self, "_home_crest_png", "") or ""
        else:
            crest = getattr(self, "_away_crest_png_large", "") or getattr(self, "_away_crest_png", "") or ""
        saved = side.saved_parts
        return {
            "badge": self.tr("kitclassic.badge_home" if home else "kitclassic.badge_away"),
            "team_name": self._resolve_team_name(str(side.team)) or str(side.team),
            "crest_path": crest,
            "layer_paths": [self._team_kit_art(layer, sources[layer]) for layer in ART_LAYERS],
            "gk_path": self._team_kit_art("gk", side.runtime.kit_path(side.team, 0, gk)) if gk is not None else "",
            "row_values": [self._team_kit_value(side, row) for row in ROWS],
            "row_pending": [row in PART_ROWS and side.parts[PART_ROWS.index(row)] != saved[PART_ROWS.index(row)]
                            for row in ROWS],
        }

    def _team_kit_art(self, kind: str, source) -> str:
        """Path of a drawing the editor shows — `kind` is a garment layer
        (kit_classic_art.ART_LAYERS) of `source`, or "gk" for the whole forced
        goalkeeper kit — or "" until it is drawn; asking puts it first in line."""
        key = (kind, str(source) if source is not None else "")
        path = self._overlay_team_kit_art.get(key)
        if path:
            return path
        self._queue_team_kit_art([(kind, source)], urgent=True)
        return ""

    def _prerender_team_kit_art(self) -> None:
        """Queues every kit both teams can show (all their garment layers and
        goalkeeper kits), behind anything already asked for, so cycling through
        them finds them drawn. Skipped in performance mode, where only what is
        on screen gets drawn. The disk cache keeps them for the next visit."""
        sides = self._overlay_team_kit_sides
        if sides is None or self.overlay_performance_mode_var.get():
            return
        jobs = []
        for side in sides:
            for kit in side.kit_choices():
                source = side.runtime.kit_path(side.team, side.tourn, kit)
                jobs += [(layer, source) for layer in ART_LAYERS]
            for gk in side.gk_choices():
                if gk is not None:
                    jobs.append(("gk", side.runtime.kit_path(side.team, 0, gk)))
        self._queue_team_kit_art(jobs)

    def _queue_team_kit_art(self, jobs, urgent: bool = False) -> None:
        """Adds drawings to the editor's render queue (urgent = to its front)
        and starts its worker thread if it isn't running."""
        start = None
        with self._overlay_team_kit_job_lock:
            for kind, source in jobs:
                key = (kind, str(source) if source is not None else "")
                if key in self._overlay_team_kit_art:
                    continue
                job = (key, kind, source)
                if key in self._overlay_team_kit_job_keys:
                    if urgent:
                        self._overlay_team_kit_jobs[:] = [j for j in self._overlay_team_kit_jobs if j[0] != key]
                        self._overlay_team_kit_jobs.insert(0, job)
                    continue
                self._overlay_team_kit_job_keys.add(key)
                if urgent:
                    self._overlay_team_kit_jobs.insert(0, job)
                else:
                    self._overlay_team_kit_jobs.append(job)
            worker = self._overlay_team_kit_worker
            if self._overlay_team_kit_jobs and (worker is None or not worker.is_alive()):
                start = threading.Thread(target=self._team_kit_art_worker, name="team-kit-art", daemon=True)
                self._overlay_team_kit_worker = start
        if start is not None:
            start.start()

    def _team_kit_art_worker(self) -> None:
        """Draws the queued kits one by one (under the kit drawings' lock, shared
        with the main window's Kits tab) until the queue is empty. Touches no Tk:
        a finished drawing only sets _overlay_team_kit_art_dirty, which the
        input tick turns into a _push_team_kit_editor. Like the other preview
        workers it reports nothing: a kit file that can't be read is already
        drawn grey by IconFactory, and a failed write is simply asked for again
        the next time that kit is on screen."""
        runtime = self.kit_classic
        art, lock = runtime.art, runtime.art_lock
        while True:
            with self._overlay_team_kit_job_lock:
                if not self._overlay_team_kit_jobs:
                    self._overlay_team_kit_worker = None
                    return
                key, kind, source = self._overlay_team_kit_jobs.pop(0)
            path = None
            try:
                with lock:
                    if kind == "gk":
                        path = art.render_path(source, source, source, size=_TEAM_KIT_GK_SIZE)
                    else:
                        path = art.layer_path(source, kind, size=_TEAM_KIT_LAYER_SIZE)
            except Exception:
                path = None
            with self._overlay_team_kit_job_lock:
                self._overlay_team_kit_job_keys.discard(key)
                if path is not None:
                    self._overlay_team_kit_art[key] = str(path)
                    self._overlay_team_kit_art_dirty = True

    def _enter_kits_mode(self, mode: str) -> None:
        """Leaves the Kits tab's Team/Custom chooser (its scope step) for the
        picked mode: Custom Kits -> the side step ("kitside"), then kit type and
        kit set as before; Team Kits -> the editor ("teamkits"), both teams of
        the match read fresh from their team_<id>.lua."""
        self._overlay_kit_mode_last = mode
        self._overlay_scope_phase = False
        self._overlay_selected_scope = None
        self._overlay_selected_kittype = None
        if mode == "team":
            self._open_team_kit_sides()
            self._overlay_wizard_phase = "teamkits"
        else:
            self._overlay_wizard_phase = "kitside"
        self._update_menu_content()

    def _show_overlay_team_kits(self, source: str) -> None:
        """Moves an open menu to the Kits tab's Team Kits editor (Select or F12
        held, see _sync_d3d_menu_input), leaving the tab/step it was on the
        way a tab switch by hand does. A no-op while the editor already shows."""
        if self._overlay_team_kits_active() or "kits" not in self._overlay_tab_names:
            return
        self._overlay_tab_index = self._overlay_tab_names.index("kits")
        self.log(f"Overlay menu moved to Team Kits via {source}")
        self._clear_overlay_wizard_state()
        self._overlay_kit_sets_cache = []
        self._reset_stadium_browser()
        self._publish_overlay_menu_state()
        self._enter_kits_mode("team")

    def _activate_wizard_step(self, source: str) -> None:
        if self._overlay_wizard_phase == "teamkits":
            self._commit_team_kit_row(source)
            return
        if self._overlay_wizard_phase == "kitside":
            sel = max(0, min(self._overlay_selected_index, len(_KIT_SIDE_OPTIONS) - 1))
            self._overlay_selected_scope = _KIT_SIDE_OPTIONS[sel][1]
            self._overlay_selected_kittype = None
            self._overlay_wizard_phase = "kittype"
            self._update_menu_content()
            return
        if not self._overlay_items:
            return
        sel = max(0, min(self._overlay_selected_index, len(self._overlay_items) - 1))
        selected_item = (self._overlay_items[sel] or "").strip()
        if not selected_item:
            return
        if self._overlay_wizard_phase == "kittype":
            key = next((k for k, v in self.kitmix_kittype_labels.items() if v == selected_item), "home")
            self._overlay_selected_kittype = KIT_TYPES.get(key, "0")
            self._overlay_wizard_phase = None
            self._update_menu_content()
        elif self._overlay_wizard_phase == "police":
            self._overlay_wizard_police = selected_item
            self._overlay_wizard_phase = "pitch"
            self._update_menu_content()
        elif self._overlay_wizard_phase == "pitch":
            self._overlay_wizard_pitch = selected_item
            self._overlay_wizard_phase = "net"
            self._update_menu_content()
        elif self._overlay_wizard_phase == "net":
            self._overlay_wizard_net = selected_item
            self._overlay_wizard_phase = "goalpost"
            self._update_menu_content()
        elif self._overlay_wizard_phase == "goalpost":
            self._overlay_wizard_goalpost = selected_item
            self._overlay_wizard_phase = "goalposttexture"
            self._update_menu_content()
        elif self._overlay_wizard_phase == "goalposttexture":
            self._overlay_wizard_goalpost_texture = selected_item
            self._overlay_wizard_phase = "netmesh"
            self._update_menu_content()
        elif self._overlay_wizard_phase == "netmesh":
            self._overlay_wizard_net_mesh = selected_item
            self._overlay_wizard_phase = "entrancecam"
            self._update_menu_content()
        elif self._overlay_wizard_phase == "entrancecam":
            police = self._overlay_wizard_police or "4"
            pitch = self._overlay_wizard_pitch or "0"
            net = self._overlay_wizard_net or "0"
            overrides = {
                "stadiumgoalpost": self._overlay_wizard_goalpost or "None",
                "stadiumgoalposttexture": self._overlay_wizard_goalpost_texture or "None",
                "stadiumnetmesh": self._overlay_wizard_net_mesh or "None",
                "stadiumentrancecam": selected_item,
            }
            stadium = self._overlay_wizard_stadium or ""
            self._clear_overlay_wizard_state()
            if stadium:
                self.assignment_runtime.refresh_context_for_assignment()
                comp, resolved = self._resolve_overlay_assignment_target("stadiums", scope_override=self._overlay_selected_scope)
                if comp:
                    key = "stadium" if resolved == "Home Team" else "comp"
                    payload = self._append_overlay_stadium(comp, key, stadium, police, pitch, net)
                    # Pack picks (goalpost model/texture, net mesh, entrance
                    # camera) live in their own sections keyed by stadium name,
                    # not inside the [stadium]/[comp] value. They must be
                    # written (and saved) BEFORE _write_overlay_assignment,
                    # which ends by applying the stadium — that apply is what
                    # reads them back (StadiumRuntime.resolve_goalpost_sources
                    # and friends). Kept as two fully-completed save cycles
                    # rather than one merged write: the overrides' delete_key()
                    # reloads from disk first, which would discard an unsaved
                    # assignment write made before it. A failure here must not
                    # lose the assignment itself — the packs are optional.
                    try:
                        self.assignment_runtime._write_stadium_goalpost_overrides([stadium], overrides)
                    except Exception as exc:
                        self.log(f"Overlay pack override save failed ({source})", exc, exc_info=sys.exc_info())
                    self._write_overlay_assignment(key, comp, payload, source, chosen_stadium=stadium)
                else:
                    self.log(f"Overlay wizard apply skipped ({source}): no match context")
            self._update_menu_content()

    def _overlay_label_text(self, key: str, fallback: str = "-") -> str:
        """Read a main-window Tk dashboard label's current text — shared by
        _build_overlay_dashboard_lines (the generic stat-line list, whose
        keys like 'stadium'/'match_clock_split' are built via _build_stat
        into self.labels) and _push_overlay_dashboard (the compact
        score/time text next to the crest widget, whose 'score'/'timer'
        keys instead live in self.info_labels — the Matchup card registers
        them with _register_info_label, not _build_stat, since they're
        already live-updated there via _set_display's info_labels loop).
        Checking both here is what actually makes the overlay's score/time
        track the live match instead of being stuck on the fallback."""
        label = self.labels.get(key)
        if label is None:
            info = self.info_labels.get(key)
            label = info[0] if info else None
        if label is None:
            return fallback
        text = str(label.cget("text") or "").strip()
        return text or fallback

    def _build_overlay_dashboard_lines(self) -> list[str]:
        _label_text = self._overlay_label_text

        if self._overlay_wizard_phase == "kittype":
            # Kits' own single-step wizard (picking Home/Away/Keeper/Third)
            # used to fall through to the stadium wizard's block below,
            # showing "STADIUM CONFIG"/Police/Pitch/Net while the player was
            # just choosing a kit type -- unrelated to anything on screen.
            team_label = "Home Team" if self._overlay_selected_scope == "home" else "Away Team"
            return [
                "-- KIT SELECTION --",
                f"Team: {team_label}",
                ">> Select Kit Type <<",
                "",
                "B / Esc = back",
            ]

        if self._overlay_wizard_phase == "kitside":
            return [
                "-- KIT SELECTION --",
                self.tr("overlay.kits.mode_custom"),
                f">> {self.tr('overlay.kits.side_header')} <<",
                "",
                "B / Esc = back",
            ]

        if self._overlay_wizard_phase == "teamkits":
            # The Team Kits editor's controls, until it gets its own screen.
            lines = [
                f"-- {self.tr('overlay.teamkits.title').upper()} --",
                self.tr("overlay.teamkits.help_rows"),
                self.tr("overlay.teamkits.help_change"),
                self.tr("overlay.teamkits.help_sides"),
                self.tr("overlay.teamkits.help_gk"),
                self.tr("overlay.teamkits.help_save"),
                self.tr("overlay.teamkits.help_back"),
                # No blank spacer here: with the conflict line below that is
                # 10 lines, the dashboard's limit (_MAX_DASH_ITEMS).
                self.tr("overlay.teamkits.help_applies"),
                self.tr("overlay.teamkits.help_menu"),
            ]
            sides = self._overlay_team_kit_sides
            conflicts = sides[0].conflicts() if sides is not None and sides[0].tc is sides[1].tc else []
            if conflicts:
                slots = ", ".join(str(slot) for slot in sorted({slot for _tourn, slot in conflicts}))
                lines.append(self.tr("overlay.teamkits.conflict", slots=slots))
            return lines

        if self._overlay_wizard_phase is not None:
            phase = self._overlay_wizard_phase
            phase_labels = {
                "police": "Police",
                "pitch": "Pitch Pattern",
                "net": "Net Pattern",
                "goalpost": "Goalpost Model",
                "goalposttexture": "Goalpost Texture",
                "netmesh": "Net Mesh",
                "entrancecam": "Entrance Camera",
            }
            picks = {
                "police": self._overlay_wizard_police,
                "pitch": self._overlay_wizard_pitch,
                "net": self._overlay_wizard_net,
                "goalpost": self._overlay_wizard_goalpost,
                "goalposttexture": self._overlay_wizard_goalpost_texture,
                "netmesh": self._overlay_wizard_net_mesh,
            }

            def _step_value(step: str) -> str:
                # Already chosen -> the pick, current step -> a marker, a step
                # still ahead -> "-". The last step's own pick is never shown:
                # choosing it applies the assignment and leaves the wizard.
                if step == phase:
                    return "[selecting...]"
                if _STADIUM_WIZARD_PHASES.index(step) > _STADIUM_WIZARD_PHASES.index(phase):
                    return "-"
                return picks.get(step) or "-"

            # Exactly the overlay's 10-line cap (_MAX_DASH_ITEMS): the goalpost
            # model/texture share a line so the net mesh and entrance camera fit.
            return [
                "-- STADIUM CONFIG --",
                f"Stadium: {self._overlay_wizard_stadium or '-'}",
                f"Police:  {_step_value('police')}",
                f"Pitch:   {_step_value('pitch')}",
                f"Net:     {_step_value('net')}",
                f"Goalpost: {_step_value('goalpost')} / {_step_value('goalposttexture')}",
                f"Net mesh: {_step_value('netmesh')}",
                f"Entrance cam: {_step_value('entrancecam')}",
                f">> Select {phase_labels.get(phase, phase)} <<",
                "B / Esc = back",
            ]

        def _with_type(value: str, atype: str) -> str:
            return f"{value} [{atype}]" if atype else value

        return [
            self.tr("card.assets.title"),
            f"{self.tr('stat.current_stadium')}: {_with_type(_label_text('stadium'), self._stadium_assignment_type)}",
            f"{self.tr('stat.scoreboard')}: {_with_type(_label_text('scoreboard', 'default'), self._scoreboard_assignment_type)}",
            f"{self.tr('stat.tv_logo')}: {_with_type(_label_text('tvlogo', 'default'), self._tvlogo_assignment_type)}",
            f"{self.tr('stat.movie')}: {_with_type(_label_text('movie', 'default'), self._movie_assignment_type)}",
            self.tr("card.match.title"),
            f"{self.tr('stat.current_page')}: {_label_text('page')}",
            f"{self.tr('stat.tournament')}: {_label_text('tour')}",
            f"{self.tr('stat.round_id')}: {_label_text('round')}",
            f"{self.tr('stat.status')}: {_label_text('status', self.display_value('idle'))}",
        ]

    # F12 Dashboard tab: how often a tick may rebuild + publish its block
    # (docs/overlay-dashboard.md §4). set_dashboard() also skips unchanged states.
    _DASHBOARD_PUBLISH_S = 0.5

    def _overlay_on_dashboard(self) -> bool:
        names = self._overlay_tab_names
        return bool(names) and 0 <= self._overlay_tab_index < len(names) \
            and names[self._overlay_tab_index] == "dashboard"

    def _overlay_dashboard_state(self, force: bool = False):
        """The Dashboard tab's DashboardState, rebuilt at most every
        _DASHBOARD_PUBLISH_S (force: now). None until a build has worked; a
        failing build keeps the last good one, so the tab never blanks."""
        now = time.monotonic()
        cached = getattr(self, "_overlay_dashboard_cache", None)
        built_at = getattr(self, "_overlay_dashboard_built_at", None)
        if not force and cached is not None and built_at is not None \
                and now - built_at < self._DASHBOARD_PUBLISH_S:
            return cached
        self._overlay_dashboard_built_at = now
        try:
            collector = getattr(self, "_overlay_dashboard_collector", None)
            if collector is None:
                collector = self._overlay_dashboard_collector = DashboardCollector(self)
            state = build_dashboard_state(collector.collect(), self.tr, self._overlay_tab_names)
        except Exception as exc:
            if not getattr(self, "_overlay_dashboard_error_logged", False):
                self._overlay_dashboard_error_logged = True
                self.log(f"Overlay dashboard build failed: {exc}")
            return cached
        self._overlay_dashboard_error_logged = False
        self._overlay_dashboard_cache = state
        self._dashboard_nav().set_counts(
            len(state.cards), min(len(state.plugins), _DASH_PLUGINS), min(len(state.feed), _DASH_FEED),
            DASH_SETTINGS_ROWS, min(len(state.modules), _DASH_MODULES),
        )
        self._publish_dashboard_focus()
        return state

    _DASHBOARD_PAGE = 5   # rows per PgUp/PgDn in a dashboard list

    def _dashboard_nav(self) -> DashboardNav:
        nav = getattr(self, "_overlay_dashboard_nav", None)
        if nav is None:
            nav = self._overlay_dashboard_nav = DashboardNav()
        return nav

    def _publish_dashboard_focus(self, force: bool = False) -> None:
        """Hand the 2D focus to the DLL (DashboardShared.focus, outside the
        seqlock) when it changed, so the highlight moves on the same tick."""
        code = self._dashboard_nav().focus_code
        if not force and code == getattr(self, "_overlay_dashboard_focus_sent", None):
            return
        inj = self._d3d_injector
        if inj is None:
            return
        try:
            inj.set_dashboard_focus(code)
        except Exception:
            return
        self._overlay_dashboard_focus_sent = code

    def _dashboard_nav_step(self, dx: int, dy: int, source: str, edge_switches_tab: bool = False) -> None:
        nav = self._dashboard_nav()
        if dx and nav.focus == (DASH_SETTINGS_ZONE, SETTING_OPACITY):
            # The opacity row is a slider: Left/Right change it, never leave it.
            step = PANEL_OPACITY_STEP if dx > 0 else -PANEL_OPACITY_STEP
            self._set_overlay_panel_opacity(self._overlay_panel_opacity() + step, source)
            return
        edge = nav.move(dx, dy)
        if edge and edge_switches_tab:
            self._set_overlay_tab(self._overlay_tab_index + edge, f"{source}-edge")
            # A key still held must not keep cycling tabs on the next tab.
            self._overlay_tab_ready_at = time.perf_counter() + 0.40
            return
        self._publish_dashboard_focus()

    def _dashboard_scroll(self, delta: int) -> None:
        self._dashboard_nav().scroll(delta)
        self._publish_dashboard_focus()

    def _sync_dashboard_input(self, now: float, buttons: int, edge_buttons: int, prev_buttons: int,
                              stick_lx: int, stick_ly: int, stick_ry: int, keys_down: dict, keys_edge: dict) -> None:
        """One menu tick of Dashboard navigation (see the call site)."""
        def pad(bit) -> bool:
            return bool(buttons & bit)

        def pad_edge(bit) -> bool:
            return bool(edge_buttons & bit) and not bool(prev_buttons & bit)

        deadzone = 9000
        stick = (0, 0)
        if max(abs(int(stick_lx)), abs(int(stick_ly))) > deadzone:
            # Dominant axis only, so a slightly diagonal stick never moves twice.
            if abs(int(stick_lx)) >= abs(int(stick_ly)):
                stick = (1 if stick_lx > 0 else -1, 0)
            else:
                stick = (0, -1 if stick_ly > 0 else 1)
        stick_entered = stick != (0, 0) and stick != getattr(self, "_overlay_dash_stick_prev", (0, 0))
        self._overlay_dash_stick_prev = stick

        dirs = (("up", (0, -1), XINPUT_GAMEPAD_DPAD_UP), ("down", (0, 1), XINPUT_GAMEPAD_DPAD_DOWN),
                ("left", (-1, 0), XINPUT_GAMEPAD_DPAD_LEFT), ("right", (1, 0), XINPUT_GAMEPAD_DPAD_RIGHT))
        fresh, fresh_key, held = None, False, (0, 0)
        for name, vec, bit in dirs:
            if fresh is None and keys_edge.get(name):
                fresh, fresh_key = vec, True
            elif fresh is None and pad_edge(bit):
                fresh = vec
            if held == (0, 0) and (keys_down.get(name) or pad(bit)):
                held = vec
        if fresh is None and stick_entered:
            fresh = stick
        if held == (0, 0):
            held = stick
        if fresh is not None:
            self._dashboard_nav_step(*fresh, "key" if fresh_key else "pad", edge_switches_tab=fresh_key)
            self._overlay_dash_repeat_at = now + 0.40
        elif held != (0, 0) and now >= getattr(self, "_overlay_dash_repeat_at", 0.0):
            self._dashboard_nav_step(*held, "repeat")
            self._overlay_dash_repeat_at = now + 0.12
        if not self._overlay_on_dashboard():
            return   # a key press at the edge just switched tab

        # Right stick: scroll the focused list, faster the further it is pushed.
        abs_ry = abs(int(stick_ry))
        if abs_ry > deadzone:
            if now >= getattr(self, "_overlay_dash_rstick_at", 0.0):
                norm = min(1.0, float(abs_ry - deadzone) / float(32767 - deadzone))
                self._dashboard_scroll(-1 if stick_ry > 0 else 1)
                self._overlay_dash_rstick_at = now + max(0.04, 0.18 - norm * 0.14)
        else:
            self._overlay_dash_rstick_at = now
        if keys_edge.get("pgup"):
            self._dashboard_scroll(-self._DASHBOARD_PAGE)
        elif keys_edge.get("pgdn"):
            self._dashboard_scroll(self._DASHBOARD_PAGE)
        elif keys_edge.get("home"):
            self._dashboard_nav().to_start()
            self._publish_dashboard_focus()
        elif keys_edge.get("end"):
            self._dashboard_nav().to_end()
            self._publish_dashboard_focus()
        wheel_steps = self._overlay_mouse_wheel_steps
        if wheel_steps:
            self._overlay_mouse_wheel_steps = 0
            self._dashboard_scroll(-wheel_steps)

    def _rich_menu_on_screen(self) -> bool:
        """True while FIFA shows the CGFS16 in-game menu in its Rich style (the plugin draws its own panel
        there, so the F12 overlay must not open over it)."""
        menu = getattr(self, "ingame_menu", None)
        return bool(menu is not None and menu.menu_on_screen and menu.menu_style() == "rich")

    def _overlay_open_on_dashboard(self) -> bool:
        settings = getattr(self, "settings", None)
        return bool(getattr(settings, "overlay_open_on_dashboard", False))

    def _overlay_panel_opacity(self) -> int:
        settings = getattr(self, "settings", None)
        try:
            return int(settings.overlay_panel_opacity)
        except Exception:
            return PANEL_OPACITY_DEFAULT

    def _refresh_overlay_dashboard_now(self) -> None:
        inj = self._d3d_injector
        if inj is not None and self._overlay_on_dashboard():
            self._push_overlay_dashboard(inj, force=True)

    def _set_overlay_panel_opacity(self, percent: int, source: str) -> None:
        """Dashboard opacity slider / Left-Right on its row: snapped to the
        step, saved to settings.json (only when it changed) and handed to the
        DLL at once."""
        settings = getattr(self, "settings", None)
        if settings is None:
            return
        value = snap_panel_opacity(int(percent))
        if value != self._overlay_panel_opacity():
            settings.overlay_panel_opacity = value
            self.log(f"Overlay panel opacity -> {value}% via {source}")
        inj = self._d3d_injector
        if inj is not None:
            try:
                inj.set_panel_opacity(value)
            except Exception:
                pass

    def _toggle_overlay_open_on_dashboard(self, source: str) -> None:
        settings = getattr(self, "settings", None)
        if settings is None:
            return
        settings.overlay_open_on_dashboard = not settings.overlay_open_on_dashboard
        self.log(f"Overlay 'always open on Dashboard' -> {settings.overlay_open_on_dashboard} via {source}")
        self._refresh_overlay_dashboard_now()

    def _overlay_pause_movie_preview(self) -> bool:
        settings = getattr(self, "settings", None)
        return bool(getattr(settings, "overlay_pause_movie_preview", False))

    def _toggle_overlay_pause_movie_preview(self, source: str) -> None:
        settings = getattr(self, "settings", None)
        if settings is None:
            return
        settings.overlay_pause_movie_preview = not settings.overlay_pause_movie_preview
        self.log(f"Overlay 'pause movie preview' -> {settings.overlay_pause_movie_preview} via {source}")
        self._refresh_overlay_dashboard_now()   # also starts / stops the card's playback

    def _toggle_dashboard_module(self, index: int, source: str) -> None:
        """Modules panel row: the same switch as the Tk Modules card —
        flips its Tk var and calls the handler the Tk checkbox calls
        (settings.ini [Modules]; DiscordRPC also connects/disconnects)."""
        names = dashboard_module_names()
        if not 0 <= index < len(names):
            return
        name = names[index]
        var = (getattr(self, "module_vars", None) or {}).get(name)
        if var is None:
            self.log(f"Overlay dashboard: module {name} has no switch yet, not toggled")
            return
        enabled = not bool((getattr(self, "module_states", None) or {}).get(name, var.get()))
        var.set(enabled)
        try:
            if name == "DiscordRPC":
                self._toggle_discord_rpc()
            else:
                self._on_module_toggle(name, var)
        except Exception as exc:
            self.log(f"Overlay dashboard: toggling module {name} failed: {exc}")
            return
        self.log(f"Overlay dashboard: module {name} {'enabled' if enabled else 'disabled'} via {source}")
        self._refresh_overlay_dashboard_now()

    def _activate_dashboard_focus(self, source: str) -> None:
        """A / Enter (or a click) on the focused Dashboard element."""
        nav = self._dashboard_nav()
        if nav.focus_code < 0:
            return
        zone, row = nav.focus
        if zone == DASH_CARDS_ZONE:
            self._activate_dashboard_card(row, source)
        elif zone == DASH_SETTINGS_ZONE and row == SETTING_OPEN_ON_DASHBOARD:
            self._toggle_overlay_open_on_dashboard(source)
        elif zone == DASH_SETTINGS_ZONE and row == SETTING_PAUSE_MOVIE:
            self._toggle_overlay_pause_movie_preview(source)
        elif zone == DASH_MODULES_ZONE:
            self._toggle_dashboard_module(row, source)

    def _activate_dashboard_card(self, index: int, source: str) -> None:
        """A on a card (or a click on it): open the tab its asset lives in.
        Cards with no tab (target_tab -1, e.g. chants) do nothing."""
        state = getattr(self, "_overlay_dashboard_cache", None)
        if state is None or not 0 <= index < len(state.cards):
            return
        target = state.cards[index].target_tab
        if not 0 <= target < len(self._overlay_tab_names):
            return
        self.log(f"Overlay dashboard card {index} -> {self._overlay_tab_names[target]} via {source}")
        self._set_overlay_tab(target, f"dashboard-{source}")

    def _sync_dashboard_movie_playback(self) -> None:
        """While the Dashboard tab is shown, play the installed movie in its
        movie card (the DLL draws the frames over the card's thumbnail, like
        the Movies tab hero). Plays a private copy (movie_still.snapshot_movie)
        re-made when the installed file's size/mtime change, so the decoder
        never holds data/movies/bootflowoutro.vp8 open while a match
        preparation copies over it. Performance mode or no ffpyplayer: stop,
        the card keeps its still; so does the "Pause movie preview" setting.
        Leaving the tab / closing the menu stops it (_update_d3d_preview_image,
        _publish_overlay_menu_state)."""
        runtime = getattr(self, "movie_preview_runtime", None)
        if runtime is None:
            return
        movie = getattr(self, "Movdata", None)
        if movie is None or self.overlay_performance_mode_var.get() or self._overlay_pause_movie_preview() \
                or not movie_player_available():
            runtime.stop()
            self._dashboard_movie = None
            return
        try:
            stat = os.stat(movie)
            key = f"{movie}|{stat.st_size}|{stat.st_mtime_ns}"
        except OSError:
            key = ""
        cached = getattr(self, "_dashboard_movie", None)
        if cached is None or cached[0] != key:
            path = None
            if key:
                try:
                    path = snapshot_movie(movie, self.base_dir / "runtime" / "movie_previews")
                except Exception as exc:  # noqa: BLE001
                    self.log(f"Dashboard movie copy failed for {movie}", exc)
            cached = self._dashboard_movie = (key, path)
        if cached[1] is None:
            runtime.stop()
            return
        runtime.start_for_item(cached[1])
        self._push_movie_mute_icon()

    def _push_overlay_dashboard(self, inj, force: bool = False) -> None:
        """Refresh both the generic dashboard stat-line list and the compact
        score/time text shown next to the team crests (see #dash-score in
        menu.rml) — called every ~80ms tick while the menu is open
        (_sync_d3d_menu_input) and once more right after a tab/wizard-step
        change (_update_menu_content). On the Dashboard tab it also publishes
        that tab's block (rate-limited, see _overlay_dashboard_state)."""
        if self._overlay_on_dashboard():
            state = self._overlay_dashboard_state(force=force)
            if state is not None:
                try:
                    inj.set_dashboard(state)
                except Exception:
                    pass
            self._sync_dashboard_movie_playback()
        try:
            # Every tab: the panel background follows the saved opacity
            # (the setter only writes when the block differs, e.g. a freshly
            # injected DLL).
            inj.set_panel_opacity(self._overlay_panel_opacity())
        except Exception:
            pass
        try:
            inj.set_dashboard_content(self._build_overlay_dashboard_lines())
        except Exception:
            pass
        try:
            inj.set_match_score_time(
                self._overlay_label_text("score", "0 - 0"),
                self._overlay_label_text("timer", "00:00"),
            )
        except Exception:
            pass

    def _update_d3d_preview_image(self) -> None:
        """Update shared memory image_path to the preview of the currently highlighted item."""
        inj = self._d3d_injector
        if inj is None:
            return
        sel = self._overlay_selected_index
        selected_item = self._overlay_items[sel] if 0 <= sel < len(self._overlay_items) else ""
        preview_path = ""
        phase = self._overlay_wizard_phase
        tab_name = self._overlay_tab_names[self._overlay_tab_index]
        if tab_name == "dashboard":
            # The Dashboard's movie card plays the installed movie through the
            # same runtime; _sync_dashboard_movie_playback owns it there.
            pass
        elif tab_name != "movies" or not selected_item:
            # Any selection/tab change away from Movies (or an empty
            # Movies list) must stop the live video decode loop (see
            # movie_preview_runtime.py) — cheap/no-op if nothing is
            # currently playing.
            self.movie_preview_runtime.stop()
        if phase == "kittype" and selected_item:
            # Uses the larger (256x256 "crest") PNG app_ui.py converts
            # alongside the small crest50x50 one used for the persistent
            # dashboard icons (self._home_crest_png_large/_away_crest_png_large,
            # refreshed whenever HID/AID changes) — matches the Team Picker's
            # own preview size instead of the small dashboard icon. Falls back
            # to the small crest if no larger asset exists for this team.
            if self._overlay_selected_scope == "home":
                preview_path = self._home_crest_png_large or self._home_crest_png or ""
            else:
                preview_path = self._away_crest_png_large or self._away_crest_png or ""
        elif phase == "kitside" and selected_item:
            # The highlighted side's crest, same images as the kittype step.
            if sel == 0:
                preview_path = self._home_crest_png_large or self._home_crest_png or ""
            else:
                preview_path = self._away_crest_png_large or self._away_crest_png or ""
        elif phase == "teamkits":
            preview_path = ""   # the editor draws its own kits (#kit-editor), no hero preview
        elif phase is not None and selected_item:
            exedir = getattr(self, "exedir", None)
            if exedir:
                _exedir = Path(exedir)
                if phase == "police":
                    for subdir in ("FSW/Images/Police", "FSW/Police"):
                        p = _exedir / subdir / f"{selected_item}.png"
                        if p.exists():
                            preview_path = str(p)
                            break
                elif phase == "pitch":
                    for subdir in ("FSW/Images/PitchMowPattern", "FSW/PitchMowPattern"):
                        p = _exedir / subdir / f"{selected_item}.png"
                        if p.exists():
                            preview_path = str(p)
                            break
                elif phase == "net":
                    for subdir in ("FSW/Images/Nets", "FSW/Nets"):
                        p = _exedir / subdir / f"{selected_item}.png"
                        if p.exists():
                            preview_path = str(p)
                            break
                elif phase == "goalpost":
                    # A model pack's own preview.<ext> (none for "None" or a
                    # pack that hasn't been given one yet — see
                    # resolve_goalpost_model_preview_path).
                    model_dir = self._overlay_pack_dir("goalpost")
                    image = resolve_goalpost_model_preview_path(model_dir, selected_item) if model_dir else None
                    preview_path = str(image) if image else ""
                elif phase == "goalposttexture":
                    preview_path = self._resolve_goalpost_texture_menu_preview(selected_item)
                elif phase == "netmesh":
                    # The pack's pattern image itself (or its preview.<ext>).
                    mesh_dir = self._overlay_pack_dir("netmesh")
                    image = resolve_net_mesh_preview_path(mesh_dir, selected_item) if mesh_dir else None
                    preview_path = str(image) if image else ""
                elif phase == "entrancecam":
                    # Same preview.<ext>-inside-the-pack convention as the goalpost model.
                    cam_dir = self._overlay_pack_dir("entrancecam")
                    image = resolve_goalpost_model_preview_path(cam_dir, selected_item) if cam_dir else None
                    preview_path = str(image) if image else ""
        elif tab_name == "stadiums" and selected_item and not self.overlay_performance_mode_var.get():
            selected_item = self._overlay_item_name(sel)
            # Reuses the same per-name cache _resolve_stadium_row_thumbs
            # already warms a few lines earlier in _navigate_menu_items (via
            # _refresh_d3d_window) — the selected item is always inside the
            # visible window, so this is normally a pure dict hit. Without
            # this cache, holding a direction key to scroll called
            # _resolve_stadium_preview_path_or_default() uncached on every
            # single repeat tick; when a stadium's preview file doesn't match
            # one of the fast direct-filename candidates, that function falls
            # back to a full iterdir()+sorted() scan of the whole preview
            # folder (file_tools.resolve_stadium_preview_path) — repeating
            # that scan every ~80ms while parked on such a stadium is exactly
            # what produced the reported "advances, stalls, advances" stutter
            # during a held hold, confirmed live 2026-09-14.
            cache = self._overlay_stadium_thumb_cache
            cached = cache.get(selected_item)
            if cached is None:
                try:
                    path = self._resolve_stadium_preview_path_or_default(selected_item)
                except Exception:
                    path = None
                cached = str(path) if path else ""
                cache[selected_item] = cached
            preview_path = cached
        elif tab_name == "kits" and selected_item:
            preview_path = self._resolve_kits_menu_preview()
        elif tab_name == "scoreboards" and selected_item:
            preview_path = self._resolve_scoreboard_menu_preview(selected_item)
        elif tab_name == "tvlogos" and selected_item:
            preview_path = self._resolve_tvlogo_menu_preview(selected_item)
        elif tab_name == "movies" and selected_item:
            preview_path = self._resolve_movies_menu_preview(selected_item)
        try:
            inj.set_preview_image(preview_path)
        except Exception:
            pass

    def _resolve_movies_menu_preview(self, selected_item: str) -> str:
        """Starts/keeps the highlighted Movies-tab item's real video playing
        via movie_preview_runtime (see its module docstring for the full
        pipeline) and returns "" so #preview-img stays hidden while it plays
        — cgfs16_rmlui_menu.cpp draws the actual frame as a manual D3D11
        quad instead, see TAB_MOVIES/RmlOverlay_SetVideoHeroRect. Stops
        playback and returns the bundled movie-placeholder.png path when
        there's nothing playable: no ffpyplayer install, performance mode
        (video decode is far heavier than a static thumbnail — unlike the
        Stadiums/ScoreBoard/TVLogo branches above, this still shows a
        placeholder rather than going blank, since a static bundled icon
        costs nothing extra to show), or no bootflowoutro.vp8 in the pack."""
        root = getattr(self, "Movies", None)
        movie_path = None
        if root and not self.overlay_performance_mode_var.get() and movie_player_available():
            try:
                movie_path = resolve_movie_preview_path(Path(root) / selected_item)
            except Exception as exc:
                self.log(f"Movie preview resolve failed for {selected_item!r}", exc, exc_info=sys.exc_info())
                movie_path = None
        if movie_path is not None:
            self.movie_preview_runtime.start_for_item(movie_path)
            self._push_movie_mute_icon()
            return ""
        self.movie_preview_runtime.stop()
        self._push_movie_mute_icon()
        fallback = asset_placeholder_path("movie")
        return str(fallback) if fallback else ""

    def _push_movie_mute_icon(self) -> None:
        """Writes the mute.png/unmute.png path matching the runtime's current
        mute state into shared memory — cgfs16_rmlui_menu.cpp only actually
        shows #hero-mute-btn while a video is playing (movieHeroActive), so
        it's harmless to push this unconditionally even when nothing is
        currently playing."""
        inj = self._d3d_injector
        if inj is None:
            return
        icon = rmlui_icon_path("mute" if self.movie_preview_runtime.is_muted else "unmute")
        try:
            inj.set_video_mute_icon(str(icon) if icon else "")
        except Exception:
            pass

    def _toggle_movie_mute(self) -> None:
        """Mouse click on #hero-mute-btn (EVK_MUTE_TOGGLE) or gamepad X while
        on the Movies tab — see _sync_d3d_menu_input's x_edge handling."""
        self.movie_preview_runtime.toggle_mute()
        self._push_movie_mute_icon()

    def _resolve_scoreboard_or_tvlogo_preview(self, thumb_key: str, placeholder_kind: str, root, selected_item: str) -> str:
        """Preview path for the currently-highlighted ScoreBoard/TVLogo menu
        entry: the pack's own `render/thumbnail/<thumb_key>.*` image (same
        convention/helper the Setup tab's assignment dialog already uses,
        see dialogs.py's _update_preview_for), or the bundled generic
        <placeholder_kind>-placeholder.png when the pack has none of its own,
        performance mode is on (skips the per-pack thumbnail lookup, mirroring
        why _resolve_movies_menu_preview skips video decode in performance
        mode — the bundled placeholder is a fixed, cheap resource either way), or
        `root`/`selected_item` is unset — never blank, matching the Movies
        tab's own "always show something" behavior."""
        path = None
        if root and selected_item and not self.overlay_performance_mode_var.get():
            try:
                path = resolve_asset_thumbnail_path(Path(root) / selected_item, thumb_key)
            except Exception:
                path = None
        if path is not None:
            return str(path)
        fallback = asset_placeholder_path(placeholder_kind)
        return str(fallback) if fallback else ""

    def _resolve_tvlogo_menu_preview(self, selected_item: str) -> str:
        """TVLogo tab hero preview: the logo decoded from the highlighted pack's
        .big (app_ui._resolve_tvlogo_pack_preview -- a cached PNG after the
        first visit, a few ms to render on the first), its render/thumbnail
        picture when the .big has none, else the bundled tv-placeholder.png.
        Performance mode skips the lookup, as for ScoreBoards."""
        path = None
        if selected_item and not self.overlay_performance_mode_var.get():
            try:
                path = self._resolve_tvlogo_pack_preview(selected_item)
            except Exception:
                path = None
        if path is not None:
            return str(path)
        fallback = asset_placeholder_path("tv")
        return str(fallback) if fallback else ""

    def _resolve_scoreboard_menu_preview(self, selected_item: str) -> str:
        """ScoreBoard tab hero preview: the highlighted pack's render/thumbnail
        picture, else the score bar decoded from its overlay_N002.big
        (app_ui._resolve_scoreboard_pack_preview -- a cached PNG after the
        first visit), else the bundled scoreboard-placeholder.png. Performance
        mode skips the lookup, as for TV logos."""
        path = None
        if selected_item and not self.overlay_performance_mode_var.get():
            try:
                path = self._resolve_scoreboard_pack_preview(selected_item)
            except Exception:
                path = None
        if path is not None:
            return str(path)
        fallback = asset_placeholder_path("scoreboard")
        return str(fallback) if fallback else ""

    def _kits_menu_preview_source(self, sel_index: int | None = None) -> tuple[Path | None, str | None]:
        """Resolves (kitui_source_path, cache_key) for a kits-menu list entry
        at the given index (defaults to the live current selection),
        including the synthetic "Default" entry (None in
        _overlay_kit_sets_cache) — for Default, the preview is the team's own
        backed-up original kitui if one exists (KitMixRuntime.backup_path),
        or its current live kitui when nothing's ever been customized (i.e.
        the live file already IS the default)."""
        if self._overlay_tab_names[self._overlay_tab_index] != "kits":
            return None, None
        sel = self._overlay_selected_index if sel_index is None else sel_index
        if not (0 <= sel < len(self._overlay_kit_sets_cache)):
            return None, None
        entry = self._overlay_kit_sets_cache[sel]
        team_id = (self.HID if self._overlay_selected_scope == "home" else self.AID) or ""
        kittype_code = self._overlay_selected_kittype or "0"
        if entry is None:
            live_kitui = self.kit_mixer.live_kitui_path(team_id, kittype_code)
            backup = self.kit_mixer.backup_path(live_kitui)
            if backup.exists() and backup.stat().st_size > 0:
                return backup, f"default_{team_id}_{kittype_code}"
            if live_kitui.exists():
                return live_kitui, f"default_{team_id}_{kittype_code}"
            return None, None
        kitui_path = entry.get("kitui_path")
        if kitui_path is None:
            return None, None
        return kitui_path, f"{entry['tourn_id']}_{kitui_path.name}"

    def _current_kits_preview_cache_key(self) -> str | None:
        _source, cache_key = self._kits_menu_preview_source()
        return cache_key

    def _resolve_kits_menu_preview(self) -> str:
        """Returns a ready-to-show preview path for the currently-highlighted
        kits-menu list entry — synchronous, never blocks: a kitui .dds file
        needs the 32-bit worker to convert it to PNG (KitMixRuntime.
        render_preview), so that conversion always happens on a background
        thread. Returns the cached PNG if one is already ready, kicks off a
        background render if not (so revisiting this same item later is
        instant), and falls back to the generic kit-ui placeholder in the
        meantime — the exact same placeholder-on-missing-or-pending
        convention already used by Simple Mode's preview and the
        hotkey-cycling overlay notification."""
        kitui_path, cache_key = self._kits_menu_preview_source()
        if kitui_path is None or cache_key is None:
            fallback = kit_ui_placeholder_path()
            return str(fallback) if fallback else ""

        cached = self._overlay_kit_preview_cache.get(cache_key)
        if cached:
            return cached

        fallback = kit_ui_placeholder_path()
        fallback_path = str(fallback) if fallback else ""

        if cache_key not in self._overlay_kit_preview_pending:
            self._overlay_kit_preview_pending.add(cache_key)

            def worker() -> None:
                try:
                    png = self.kit_mixer.render_preview(str(kitui_path), "kitui", cache_key=f"menu_{cache_key}")
                    png_str = str(png)
                except Exception:
                    png_str = None
                self._overlay_kit_preview_pending.discard(cache_key)
                if not png_str:
                    return
                self._overlay_kit_preview_cache[cache_key] = png_str
                # Only push a live update if the user is still looking at
                # this exact item — otherwise the next visit will just find
                # it already cached above.
                if self._d3d_menu_visible and self._current_kits_preview_cache_key() == cache_key:
                    inj = self._d3d_injector
                    if inj is not None:
                        try:
                            inj.set_preview_image(png_str)
                        except Exception:
                            pass

            threading.Thread(target=worker, daemon=True).start()

        return fallback_path

    def _goalpost_texture_step_is_on(self, name: str) -> bool:
        """True while the goalpost-texture wizard step is up with `name`
        highlighted — what a background preview render checks before it
        renders, or pushes its result, so it never touches an item the
        player has already scrolled past."""
        if not self._d3d_menu_visible or self._overlay_wizard_phase != "goalposttexture":
            return False
        sel = self._overlay_selected_index
        return 0 <= sel < len(self._overlay_items) and self._overlay_items[sel] == name

    def _resolve_goalpost_texture_menu_preview(self, name: str) -> str:
        """Preview path for the highlighted GoalpostColor pack in the wizard's
        texture step — synchronous and never blocks. Unlike every other wizard
        preview there is no image on disk to point at: the pack ships only an
        .rx3, which the 32-bit FifaLibrary bridge has to render into a PNG
        (StadiumRuntime.render_goalpost_texture_preview, the same call the
        desktop dialog's preview box makes), taking seconds. So this returns
        the cached PNG when one exists, "" (no preview yet) otherwise, and
        renders on a background thread that pushes the image once it's ready —
        the same cache-then-async shape as _resolve_kits_menu_preview, sharing
        its cache/pending sets under a distinct "goalposttex_" key prefix.

        Renders are serialized behind one lock and each re-checks that its
        pack is still highlighted once it gets its turn, so holding Down
        through a long list costs one render for wherever the cursor rests,
        not one 32-bit subprocess per row passed. Skipped in performance mode
        (same rule as the Stadiums tab's thumbnails and video previews) — a
        render there is exactly the kind of extra work that mode exists to
        avoid."""
        color_dir = self._overlay_pack_dir("goalposttexture")
        source_rx3 = resolve_goalpost_texture_rx3_path(color_dir, name) if color_dir else None
        if source_rx3 is None:
            return ""  # "None", or a pack folder with no .rx3 to render
        cache_key = f"goalposttex_{name}"
        cached = self._overlay_kit_preview_cache.get(cache_key)
        if cached:
            return cached
        if self.overlay_performance_mode_var.get() or cache_key in self._overlay_kit_preview_pending:
            return ""
        self._overlay_kit_preview_pending.add(cache_key)

        def worker() -> None:
            png_str = None
            try:
                with self._overlay_goalpost_render_lock:
                    if self._goalpost_texture_step_is_on(name):
                        png_str = str(self.stadium_runtime.render_goalpost_texture_preview(
                            source_rx3, cache_key=name, reuse_cached=True,
                        ))
            except Exception:
                png_str = None
            finally:
                # Discarded even when skipped/failed, so coming back to this
                # pack later starts a fresh attempt instead of finding a
                # permanently "pending" entry.
                self._overlay_kit_preview_pending.discard(cache_key)
            if not png_str:
                return
            self._overlay_kit_preview_cache[cache_key] = png_str
            if self._goalpost_texture_step_is_on(name):
                inj = self._d3d_injector
                if inj is not None:
                    try:
                        inj.set_preview_image(png_str)
                    except Exception:
                        pass

        threading.Thread(target=worker, daemon=True).start()
        return ""

    def _navigate_menu_items(self, delta: int) -> None:
        """Move selection up/down (or, in the Stadiums filter grid, one cell) in the current tab list."""
        count = self._overlay_item_count
        if count == 0:
            return
        sel = (self._overlay_selected_index + delta) % count
        self._overlay_selected_index = sel
        self._scroll_to_selection(sel)
        self._refresh_d3d_window()
        self._update_d3d_preview_image()

    def _set_menu_selection(self, index: int) -> None:
        count = self._overlay_item_count
        if count <= 0:
            return
        sel = max(0, min(int(index), count - 1))
        self._overlay_selected_index = sel
        self._scroll_to_selection(sel)
        self._refresh_d3d_window()
        self._update_d3d_preview_image()

    def _scroll_to_selection(self, sel: int) -> None:
        """Adjusts _overlay_scroll_offset so `sel` stays inside the visible window."""
        scroll = self._overlay_scroll_offset
        visible_rows = max(1, int(self._overlay_visible_rows))
        if sel < scroll:
            scroll = sel
        elif sel >= scroll + visible_rows:
            scroll = sel - visible_rows + 1
        self._overlay_scroll_offset = max(0, scroll)

    def _sync_rmlui_menu_mouse_feed(self, inj, overlay_hwnd: int) -> None:
        """Live mouse feed into the RmlUi menu's Rml::Context — only called
        while self._d3d_menu_visible is True (see the call site in
        _sync_d3d_menu_input). Position: plain GetCursorPos on this same
        ~80ms tick, converted to window-coordinate space (0,0 = top-left
        client area) against self._fifa_hwnd (preferred over overlay_hwnd,
        the DLL-reported swapchain output window/reserved2 — confirmed via
        live testing that the DLL-reported window gives wrong coordinates,
        for reasons not yet root-caused; self._fifa_hwnd is the
        cross-checked-working one).

        Left-button state: read from self._overlay_mouse_left_hook_down
        (captured by the WH_MOUSE_LL hook, _mouse_hook_thread_func) rather
        than polling GetAsyncKeyState(VK_LBUTTON) directly, whenever that
        hook is installed — mirrors _is_overlay_key_down's exact same
        hook-vs-poll split for keyboard. Confirmed via live testing
        (2026-08) that GetAsyncKeyState-based polling for the mouse button
        never observed a "down" state at all while the menu was open and
        FIFA had focus (zero ButtonDown log lines despite repeated clicks),
        while GetAsyncKeyState-based *keyboard* polling already had to be
        bypassed the same way for the same apparent reason — FIFA's
        exclusive-fullscreen input handling appears to prevent other
        processes' GetAsyncKeyState polls from seeing button/key state
        reliably while it holds focus, but low-level hooks (which intercept
        below that) still see every real transition.
        cgfs16_rmlui_menu.cpp does its own down/up edge detection against the
        raw state written here."""
        input_hwnd = int(self._fifa_hwnd or 0) or int(overlay_hwnd)
        if not input_hwnd:
            return
        cursor = POINT()
        if not self.user32.GetCursorPos(ctypes.byref(cursor)):
            return
        if not self.user32.ScreenToClient(input_hwnd, ctypes.byref(cursor)):
            return
        if self._mouse_hook is not None:
            left_down = self._overlay_mouse_left_hook_down
        else:
            left_down = bool(self.user32.GetAsyncKeyState(VK_LBUTTON) & 0x8000)
        # Real mouse activity (moved since last tick, or a click) counts as
        # keyboard/mouse input for the hint-bar mode — plain GetCursorPos
        # would otherwise report "movement" every tick even while the cursor
        # sits still, which would fight gamepad navigation for the hint row.
        pos = (int(cursor.x), int(cursor.y))
        if left_down or pos != self._overlay_mouse_last_pos:
            self._overlay_input_mode = "keyboard"
        self._overlay_mouse_last_pos = pos
        try:
            inj.set_rmlui_menu_mouse(int(cursor.x), int(cursor.y), left_down)
        except Exception:
            pass

    def _handle_rmlui_menu_event(self, inj, tick_now: float) -> None:
        """Poll the DLL's menu_event_* "last event wins" click/scroll slot
        (written by cgfs16_rmlui_menu.cpp's MenuEventListener) once per
        ~80ms tick and replay it through the same tab/selection/activation
        helpers keyboard/gamepad navigation uses — only called while
        self._d3d_menu_visible is True (see the call site in
        _sync_d3d_menu_input). item_click double-click detection uses the
        same _overlay_dblclick_last_index/_overlay_dblclick_last_time state
        (and 0.5s window) as the rest of this class's input handling: C++
        never distinguishes click vs. double-click itself (RmlUi fires
        Dblclick on the second mouse-down but Click on the following
        mouse-up — see the migration plan's notes on
        Context::ProcessMouseButtonDown/Up), it just reports every raw click
        as item_click and lets this Python logic decide select-vs-activate.
        tick_now is _sync_d3d_menu_input's own perf_counter() snapshot for
        this tick — passed through for close_click, which reuses
        _overlay_back_or_close (the same helper the Esc key uses), rather
        than a separately-sampled clock."""
        try:
            seq, kind, index = inj.get_menu_event()
        except Exception:
            return
        if seq == self._rmlui_menu_event_last_seq:
            return
        self._rmlui_menu_event_last_seq = seq
        index = int(index)
        if kind == 1:  # tab_click
            self._set_overlay_tab(index, "rmlui-mouse")
        elif kind == 2:  # item_click — absolute index into the current tab's full list
            if 0 <= index < self._overlay_item_count:
                now = time.monotonic()
                if (index == self._overlay_dblclick_last_index
                        and now - self._overlay_dblclick_last_time < 0.5):
                    self._activate_overlay_selected_item("dblclick")
                    self._overlay_dblclick_last_time = 0.0
                    self._overlay_dblclick_last_index = -1
                else:
                    self._set_menu_selection(index)
                    self._overlay_dblclick_last_time = now
                    self._overlay_dblclick_last_index = index
        elif kind == 3:  # scroll_to — absolute target scroll offset (scrollbar drag/track-click)
            if self._overlay_item_count > 0:
                visible_rows = max(1, int(self._overlay_visible_rows))
                max_scroll = max(0, self._overlay_item_count - visible_rows)
                new_scroll = max(0, min(index, max_scroll))
                self._overlay_scroll_offset = new_scroll
                sel = max(0, min(self._overlay_selected_index, self._overlay_item_count - 1))
                if sel < new_scroll:
                    sel = new_scroll
                elif sel >= new_scroll + visible_rows:
                    sel = max(new_scroll, min(self._overlay_item_count - 1, new_scroll + visible_rows - 1))
                self._overlay_selected_index = sel
                self._refresh_d3d_window()
        elif kind == 4:  # hero_activate — hero panel's "Select" button; activates
            # the already-selected item immediately, no double-click needed
            # (unlike item_click, which only selects on a single click).
            if self._overlay_item_count > 0:
                self._activate_overlay_selected_item("click")
        elif kind == 5:  # close_click — the "Close" hint item; same contextual
            # back/close as the Esc key (one wizard step back, one scope
            # step back, or actually close at the top level).
            self._overlay_back_or_close(tick_now, "rmlui-mouse")
        elif kind == 8:  # mute_toggle — a mouse click on the Movies tab's
            # #hero-mute-btn; same toggle the gamepad X button fires.
            self._toggle_movie_mute()
        elif kind in (12, 13, 14, 15):  # Stadiums country strip / search / on-screen keyboard
            self._handle_stadium_browser_event(kind, index)
        elif kind == 16 and self._overlay_on_dashboard():
            # dash_card — a click on a Dashboard card (index = card slot):
            # focus it and open its tab at once, a card is a button.
            nav = self._dashboard_nav()
            nav.focus_on(DASH_CARDS_ZONE, index)
            if nav.card == index:
                self._publish_dashboard_focus()
                self._activate_dashboard_card(index, "click")
        elif kind == 17 and self._overlay_on_dashboard():
            # dash_row — a click on a list / settings row: index = zone * 1000
            # + row (same code as DashboardShared.focus). Focuses it; a module
            # row or a switch row (always open on Dashboard, pause movie preview) is also toggled, like
            # the Tk switches (plugins / activity rows are read-only).
            nav = self._dashboard_nav()
            nav.focus_on(index // 1000, index % 1000)
            self._publish_dashboard_focus()
            if nav.focus_code == index and (
                    index // 1000 == DASH_MODULES_ZONE
                    or index in (DASH_SETTINGS_ZONE * 1000 + SETTING_OPEN_ON_DASHBOARD,
                                 DASH_SETTINGS_ZONE * 1000 + SETTING_PAUSE_MOVIE)):
                self._activate_dashboard_focus("click")
        elif kind == 18 and self._overlay_on_dashboard():
            # dash_opacity — the opacity slider moved (index = its value, %).
            self._set_overlay_panel_opacity(index, "slider")
        elif kind in (9, 10, 11) and self._overlay_team_kits_active() and self._overlay_team_kit_rows:
            # Team Kits editor (#kit-editor): 9 = a row clicked (index = its
            # flat index, side * rows + row — the list's own numbering),
            # 10 = its ‹ / › (index = flat index * 2 + 1 for ›), 11 = a side's
            # save button (index = side). Same actions as Up/Down, Left/Right
            # and A/Enter.
            per_side = len(ROWS)
            if kind == 9 and 0 <= index < self._overlay_item_count:
                self._set_menu_selection(index)
            elif kind == 10 and 0 <= index // 2 < self._overlay_item_count:
                self._set_menu_selection(index // 2)
                self._cycle_team_kit_row(1 if index % 2 else -1)
            elif kind == 11 and index in (0, 1):
                self._set_menu_selection(index * per_side + self._overlay_selected_index % per_side)
                self._commit_team_kit_row("click")

    def _handle_stadium_picker_event(self, inj) -> None:
        """Poll the DLL's stadium_picker_event_* "last event wins" click
        signal (written by StadiumPickerEventListener in cgfs16_rmlui.cpp)
        — the picker's own mouse-click channel, independent of
        menu_event_*/get_menu_event() so a stray general-menu click can
        never be misread as a picker pick or vice versa."""
        try:
            seq, kind, index = inj.get_stadium_picker_event()
        except Exception:
            return
        if seq == self._stadium_picker_event_last_seq:
            return
        self._stadium_picker_event_last_seq = seq
        if not self._stadium_picker_pending:
            return
        index = int(index)
        if kind == 1:  # item_click
            if 0 <= index < len(self._stadium_picker_candidates):
                self._resolve_stadium_picker(self._stadium_picker_candidates[index])
        elif kind == 2:  # close_click
            self._resolve_stadium_picker(None)

    def _resolve_stadium_picker(self, chosen: str | None) -> None:
        """Record the player's decision (or lack of one) and hide the panel.
        Deliberately does NOT clear _stadium_picker_pending — only
        apply_stadium_runtime() does that, once it has actually consumed
        this resolution and moved on to loading; clearing it here too would
        let the very next apply_stadium_runtime() tick see pending=False
        and reopen a brand-new picker session for the same assignment it
        was just resolved for."""
        if self._stadium_picker_resolved:
            return  # already resolved this session (e.g. a trailing click
            # arriving the same tick as a keyboard confirm) — idempotent.
        self._stadium_picker_chosen = chosen
        self._stadium_picker_resolved = True
        self._hide_stadium_picker()
        # apply_stadium_runtime() is only entered from stats_loop when
        # HID/AID or the match signature actually change — deliberately,
        # per stats_loop's own comment, so it doesn't re-trigger
        # apply_all_runtime (and re-roll the random pick) every 250ms once
        # both are already known. A picker resolution needs a fresh call
        # despite the signature being unchanged, or it would just sit here
        # unconsumed until something else happens to change the signature.
        try:
            self.apply_all_runtime()
        except Exception as exc:
            self.log("Failed to apply runtime after stadium picker resolution", exc)

    def _hide_stadium_picker(self) -> None:
        """Hide the picker panel and release the input hooks it needed —
        purely the visual/hook side; never touches
        pending/resolved/chosen (see _resolve_stadium_picker)."""
        inj = self._d3d_injector
        if inj is not None:
            try:
                inj.hide_stadium_picker()
            except Exception:
                pass
        if not self._d3d_menu_visible:
            self._uninstall_mouse_wheel_hook()
            self._uninstall_keyboard_hook()

    def _is_overlay_input_foreground(self) -> bool:
        fg = int(self.user32.GetForegroundWindow() or 0)
        if fg == 0:
            return False
        if fg == int(self._fifa_hwnd or 0):
            return True
        inj = self._d3d_injector
        if inj is not None:
            try:
                overlay_hwnd, _vw, _vh, _rows = inj.get_menu_metrics()
                if overlay_hwnd and fg == int(overlay_hwnd):
                    return True
            except Exception:
                pass
        return False

    def _install_mouse_wheel_hook(self) -> None:
        if self._mouse_hook_thread is not None and self._mouse_hook_thread.is_alive():
            return
        t = threading.Thread(target=self._mouse_hook_thread_func, name="mouse-hook", daemon=True)
        t.start()
        self._mouse_hook_thread = t

    def _mouse_hook_thread_func(self) -> None:
        """Dedicated Win32 message-pump thread for WH_MOUSE_LL."""
        hook_type = ctypes.WINFUNCTYPE(ctypes.c_longlong, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM)
        block_mouse_messages = {
            WM_LBUTTONDOWN,
            WM_LBUTTONUP,
            WM_RBUTTONDOWN,
            WM_RBUTTONUP,
            WM_MBUTTONDOWN,
            WM_MBUTTONUP,
            WM_MOUSEWHEEL,
        }

        def _mouse_proc(n_code: int, w_param: int, l_param: int) -> int:
            # Blocks clicks meant for the stadium picker the same way the
            # general F12 menu already blocks its own — same accepted
            # DirectInput-passthrough limitation applies to both (see the
            # comment on `blockable` below).
            if n_code == HC_ACTION and (self._d3d_menu_visible or self._stadium_picker_pending):
                msg = int(w_param)
                mouse_x = mouse_y = -1
                try:
                    info = ctypes.cast(l_param, ctypes.POINTER(MSLLHOOKSTRUCT)).contents
                    mouse_x = int(info.pt.x)
                    mouse_y = int(info.pt.y)
                except Exception:
                    pass
                over_fifa = False
                try:
                    fifa_hwnd = int(self._fifa_hwnd or 0)
                    if fifa_hwnd and mouse_x >= 0:
                        # Gate on the CLIENT rect only (the actual render
                        # surface the RmlUi overlay draws into), not the
                        # whole top-level window. WindowFromPoint+GetAncestor
                        # used to be used here alone, but that's true anywhere in
                        # FIFA's window rect INCLUDING its non-client chrome
                        # (title bar minimize/maximize/close buttons, resize
                        # borders) when FIFA isn't running exclusive
                        # fullscreen — so a click on those buttons while the
                        # F12 menu was open got swallowed by this hook before
                        # Windows' own non-client hit-testing ever saw it,
                        # making them unusable for the whole time the menu
                        # stayed open. Client-rect-only keeps blocking every
                        # click that actually lands on the rendered menu/game
                        # view while letting window-chrome clicks fall
                        # through untouched.
                        origin = POINT()
                        origin.x = 0
                        origin.y = 0
                        client_rect = RECT()
                        if (self.user32.ClientToScreen(fifa_hwnd, ctypes.byref(origin))
                                and self.user32.GetClientRect(fifa_hwnd, ctypes.byref(client_rect))):
                            left = origin.x
                            top = origin.y
                            right = left + (client_rect.right - client_rect.left)
                            bottom = top + (client_rect.bottom - client_rect.top)
                            in_fifa_client_rect = (left <= mouse_x < right) and (top <= mouse_y < bottom)
                            if in_fifa_client_rect:
                                # The rect check above is purely geometric —
                                # it can't tell "hovering FIFA/the overlay"
                                # apart from "hovering a totally unrelated
                                # window that happens to overlap this same
                                # screen region" (e.g. FIFA running
                                # borderless-windowed with a browser/Discord
                                # window open on top, on the same monitor).
                                # Without this check, that other window's
                                # mouse wheel got silently eaten by this hook
                                # the whole time the F12 menu was open —
                                # confirmed live 2026-09-14. WindowFromPoint
                                # finds whichever window is ACTUALLY topmost
                                # at this exact point; only trust the rect
                                # match once its top-level ancestor really is
                                # FIFA's own window or the swapchain's output
                                # window (which can differ from _fifa_hwnd —
                                # same overlay_hwnd fallback
                                # _is_overlay_input_foreground already uses).
                                pt = POINT()
                                pt.x = mouse_x
                                pt.y = mouse_y
                                hwnd_at_point = self.user32.WindowFromPoint(pt)
                                root = int(self.user32.GetAncestor(hwnd_at_point, GA_ROOT) or 0) if hwnd_at_point else 0
                                over_fifa = root == fifa_hwnd
                                if not over_fifa and root:
                                    inj = self._d3d_injector
                                    if inj is not None:
                                        try:
                                            overlay_hwnd, _vw, _vh, _rows = inj.get_menu_metrics()
                                            over_fifa = bool(overlay_hwnd) and root == int(overlay_hwnd)
                                        except Exception:
                                            pass
                except Exception:
                    pass
                if msg == WM_MOUSEWHEEL and over_fifa:
                    try:
                        info = ctypes.cast(l_param, ctypes.POINTER(MSLLHOOKSTRUCT)).contents
                        delta = ctypes.c_short((int(info.mouseData) >> 16) & 0xFFFF).value
                        if delta:
                            self._overlay_mouse_wheel_steps += int(delta / 120)
                    except Exception:
                        pass
                # Button clicks are only ours to swallow while FIFA/the overlay
                # is actually focused. Gating on cursor position (over_fifa)
                # alone also ate a click meant to *give* FIFA focus back (e.g.
                # clicking its window after alt-tabbing away), since that click
                # lands inside the FIFA window rect before focus has changed —
                # leaving the taskbar icon as the only click that worked.
                # Wheel scroll keeps the looser position-only gate (harmless to
                # scroll the menu while just hovering, unfocused, over FIFA).
                # Physical left-button state, captured unconditionally (like
                # mouse_x/mouse_y above) — NOT gated on over_fifa/blockable.
                # Mirrors _overlay_blocked_key_down's precedent: FIFA's
                # exclusive-fullscreen input grab appears to make
                # GetAsyncKeyState(VK_LBUTTON) polling from this process
                # unreliable while FIFA holds focus (confirmed: keyboard
                # already had to switch off GetAsyncKeyState polling for the
                # same reason while the menu is open, via this same
                # WH_*_LL-hook-capture pattern) — the low-level hook still
                # sees every real button transition even when polling can't.
                if msg == WM_LBUTTONDOWN:
                    self._overlay_mouse_left_hook_down = True
                elif msg == WM_LBUTTONUP:
                    self._overlay_mouse_left_hook_down = False
                blockable = msg == WM_MOUSEWHEEL or self._is_overlay_input_foreground()
                # Reliably eaten at the Windows-message level (confirmed live:
                # eaten is always True here for a real click) — but FIFA still
                # sees the click regardless, since it reads mouse input via
                # DirectInput exclusive acquisition, which bypasses the
                # window-message pipeline this hook operates on entirely.
                # Known, accepted limitation: fixing it for real would need
                # DirectInput-level interception inside FIFA's own process
                # (mirroring the XInputGetState IAT-patch technique already
                # used for gamepad suppression, see InitXInputEnable/
                # TryInstallXInputIATHook in cgfs16_overlay.cpp) — out of
                # scope unless this becomes a real practical problem.
                if msg in block_mouse_messages and over_fifa and blockable:
                    return 1
            return int(self.user32.CallNextHookEx(self._mouse_hook or 0, n_code, w_param, l_param))

        proc = hook_type(_mouse_proc)
        self._mouse_hook_proc = proc
        module_handle = self.kernel32.GetModuleHandleW(None)
        hook = self.user32.SetWindowsHookExW(WH_MOUSE_LL, proc, module_handle, 0)
        self._mouse_hook = hook
        self._mouse_hook_thread_id = self.kernel32.GetCurrentThreadId()

        win_msg = MSG()
        while self.user32.GetMessageW(ctypes.byref(win_msg), None, 0, 0) > 0:
            self.user32.TranslateMessage(ctypes.byref(win_msg))
            self.user32.DispatchMessageW(ctypes.byref(win_msg))

        if hook:
            try:
                self.user32.UnhookWindowsHookEx(hook)
            except Exception:
                pass
        self._mouse_hook = None
        self._mouse_hook_proc = None
        self._mouse_hook_thread_id = 0
        self._overlay_mouse_left_hook_down = False

    def _uninstall_mouse_wheel_hook(self) -> None:
        tid = self._mouse_hook_thread_id
        if tid:
            self.user32.PostThreadMessageW(tid, WM_QUIT, 0, 0)
        t = self._mouse_hook_thread
        if t is not None:
            t.join(timeout=1.0)
            self._mouse_hook_thread = None
        self._overlay_mouse_left_hook_down = False

    def _install_keyboard_hook(self) -> None:
        # Dedicated Win32 message-pump thread, same reasoning as
        # _install_mouse_wheel_hook/_mouse_hook_thread_func: a WH_*_LL hook's
        # callback only gets invoked promptly while the thread that installed
        # it keeps pumping its own message queue. This hook used to be
        # installed straight on the Tk main thread with no pump of its own —
        # if that thread was ever briefly busy (rendering the menu list, a
        # settings read, ...) right when a key was released, the matching
        # WM_KEYUP could be delayed past that busy window and never reach
        # _keyboard_proc, leaving the key permanently "down" in
        # _overlay_blocked_key_down and the held-navigation repeat loop
        # (_sync_d3d_menu_input's nav_up/nav_down handling) scrolling forever
        # in that direction until the menu was closed. Confirmed live
        # 2026-09-14: holding an arrow key to navigate kept scrolling after
        # release. Giving this hook its own thread, exactly like the mouse
        # hook already has, closes the same class of gap.
        if self._keyboard_hook_thread is not None and self._keyboard_hook_thread.is_alive():
            return
        t = threading.Thread(target=self._keyboard_hook_thread_func, name="keyboard-hook", daemon=True)
        t.start()
        self._keyboard_hook_thread = t

    def _keyboard_hook_thread_func(self) -> None:
        """Dedicated Win32 message-pump thread for WH_KEYBOARD_LL."""
        hook_type = ctypes.WINFUNCTYPE(ctypes.c_longlong, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM)
        # Blocked (eaten from FIFA and tracked here): the menu's navigation
        # keys plus its own keys from Settings > Controls (the overlay key,
        # F12 by default, and the Team Kits key) — read from
        # self.input_bindings on every keystroke, so a change made while the
        # menu is open applies at once.
        key_messages = {WM_KEYDOWN, WM_KEYUP, WM_SYSKEYDOWN, WM_SYSKEYUP}

        def _keyboard_proc(n_code: int, w_param: int, l_param: int) -> int:
            # Must recognize the stadium picker the same way the mouse hook
            # does (_mouse_proc) — otherwise this capture never populates
            # _overlay_blocked_key_down while only the picker is pending, so
            # _is_overlay_key_down's own (correctly-gated) hook-vs-poll check
            # always finds an empty set and reports every key as up. Confirmed
            # live: the picker rendered and even had its mouse feed fixed,
            # but arrows/Enter/Esc still did nothing until this was widened.
            if n_code == HC_ACTION and (self._d3d_menu_visible or self._stadium_picker_pending):
                msg = int(w_param)
                if msg in key_messages:
                    try:
                        info = ctypes.cast(l_param, ctypes.POINTER(KBDLLHOOKSTRUCT)).contents
                        vk = int(info.vkCode)
                        if vk in MENU_NAV_VKS or vk in self.input_bindings.menu_hook_vks:
                            # Only steal the keystroke from FIFA/the overlay itself —
                            # otherwise (user alt-tabbed to another window while the
                            # overlay is still open) let it through untouched instead
                            # of eating it system-wide.
                            if self._is_overlay_input_foreground():
                                if msg in (WM_KEYDOWN, WM_SYSKEYDOWN):
                                    self._overlay_blocked_key_down.add(vk)
                                    # Latched separately from the level set
                                    # above -- never cleared by WM_KEYUP,
                                    # only by whoever consumes it
                                    # (_consume_overlay_key_edge) -- so a
                                    # press is never lost even if its own
                                    # WM_KEYUP arrives before the next Tk
                                    # tick gets a chance to look.
                                    self._overlay_key_edge_pending.add(vk)
                                elif msg in (WM_KEYUP, WM_SYSKEYUP):
                                    self._overlay_blocked_key_down.discard(vk)
                                    # The release goes where its press went.
                                    # A key the system saw go down before
                                    # this hook was in — the overlay key's
                                    # press that opened the menu — is passed
                                    # on: eating its WM_KEYUP left
                                    # GetAsyncKeyState reporting it down
                                    # until a later real release, even with
                                    # the hook gone (checked on Windows 10),
                                    # so after closing the menu with Esc,
                                    # F12 read as still held and "F12 held"
                                    # reopened it on Team Kits 0.6s later.
                                    # Inside the hook GetAsyncKeyState still
                                    # gives the state before this event.
                                    if self.user32.GetAsyncKeyState(vk) & 0x8000:
                                        return int(self.user32.CallNextHookEx(self._keyboard_hook or 0, n_code, w_param, l_param))
                                return 1
                            elif msg in (WM_KEYUP, WM_SYSKEYUP):
                                # Keep the "held" set from getting stuck if focus
                                # changed mid-press.
                                self._overlay_blocked_key_down.discard(vk)
                        elif vk in TYPING_VKS:
                            # The Stadiums search (_drain_overlay_typing):
                            # only on that list step, only plain WM_KEYDOWN
                            # (never Alt+key: Alt+Tab must reach the shell),
                            # and never a key the system already saw go down
                            # (its press went to FIFA — inside the hook
                            # GetAsyncKeyState is the state before this
                            # event). The release goes where the press went.
                            if msg == WM_KEYDOWN:
                                if vk in self._overlay_typing_keys_down or (
                                    self._stadium_list_step_active()
                                    and self._is_overlay_input_foreground()
                                    and not self.user32.GetAsyncKeyState(vk) & 0x8000
                                ):
                                    self._overlay_typing_keys_down.add(vk)
                                    shift = bool(self.user32.GetAsyncKeyState(_VK_SHIFT) & 0x8000)
                                    self._overlay_typed_queue.append((vk, shift))
                                    return 1
                            elif msg in (WM_KEYUP, WM_SYSKEYUP) and vk in self._overlay_typing_keys_down:
                                self._overlay_typing_keys_down.discard(vk)
                                return 1
                    except Exception:
                        pass
            return int(self.user32.CallNextHookEx(self._keyboard_hook or 0, n_code, w_param, l_param))

        proc = hook_type(_keyboard_proc)
        self._keyboard_hook_proc = proc
        module_handle = self.kernel32.GetModuleHandleW(None)
        try:
            hook = self.user32.SetWindowsHookExW(WH_KEYBOARD_LL, proc, module_handle, 0)
        except Exception:
            hook = None
        self._keyboard_hook_thread_id = self.kernel32.GetCurrentThreadId()
        # Seed state for keys already held when the hook is installed —
        # BEFORE publishing self._keyboard_hook: from then on
        # _is_overlay_key_down reads only this set, and the overlay-key-hold
        # check in _sync_d3d_menu_input would take a not-yet-seeded overlay
        # key for a release. The hook only runs once the GetMessageW loop
        # below pumps, so no keystroke is missed meanwhile.
        for vk in MENU_NAV_VKS | self.input_bindings.menu_hook_vks:
            if bool(self.user32.GetAsyncKeyState(vk) & 0x8000):
                self._overlay_blocked_key_down.add(vk)
        self._keyboard_hook = hook

        win_msg = MSG()
        while self.user32.GetMessageW(ctypes.byref(win_msg), None, 0, 0) > 0:
            self.user32.TranslateMessage(ctypes.byref(win_msg))
            self.user32.DispatchMessageW(ctypes.byref(win_msg))

        if hook:
            try:
                self.user32.UnhookWindowsHookEx(hook)
            except Exception:
                pass
        self._keyboard_hook = None
        self._keyboard_hook_proc = None
        self._keyboard_hook_thread_id = 0
        self._overlay_blocked_key_down.clear()
        self._overlay_key_edge_pending.clear()

    def _uninstall_keyboard_hook(self) -> None:
        tid = self._keyboard_hook_thread_id
        if tid:
            self.user32.PostThreadMessageW(tid, WM_QUIT, 0, 0)
        t = self._keyboard_hook_thread
        if t is not None:
            t.join(timeout=1.0)
            self._keyboard_hook_thread = None
        self._overlay_blocked_key_down.clear()
        self._overlay_key_edge_pending.clear()

    def _install_hotkey_poll_thread(self) -> None:
        """Reliability fix for the overlay key (F12 by default) and the kit
        hotkeys (F7-F11 by default) — every key bound in Settings >
        Controls — which, unlike navigation once the menu is already
        open, need to be read while the menu is CLOSED, so they can't use
        the WH_KEYBOARD_LL hook above (that hook only runs while the
        menu/picker is open, by design — see its own docstring history).

        A continuously-installed WH_KEYBOARD_LL hook was tried here instead
        on 2026-09-14 and reverted the same day: live testing showed it made
        FIFA's own menu navigation feel sluggish/sticky specifically on the
        team-select and pre-kickoff screens, where the player is doing the
        most native arrow-key/gamepad navigation. Root cause (see CLAUDE.md
        §7): a low-level keyboard hook is synchronous and system-wide —
        Windows blocks delivery of EVERY keystroke, to every app, until the
        hook callback returns — and a Python callback has to reacquire the
        GIL for every single invocation, so if this process's other threads
        (the Tk main loop, worker threads) are holding the GIL when a key is
        pressed, that keystroke's delivery to FIFA itself is delayed, not
        just whatever the hook intentionally blocks via `return 1`. This is
        a well-documented AutoHotkey/game-overlay-tool failure mode, not
        specific to this codebase.

        A plain polling thread has none of that risk: GetAsyncKeyState only
        ever reads an OS-maintained snapshot, outside the actual input
        delivery pipeline, so no matter how delayed this thread's own
        Python-side processing gets, it can never delay delivery of a
        keystroke to FIFA — it can only ever read a slightly stale snapshot
        on its next iteration. Runs at ~100Hz (independent of the ~40ms Tk
        overlay tick, see _OVERLAY_POLL_MS) specifically so a brief tap is
        very unlikely to land entirely inside the gap between two Tk-side
        reads. Idempotent: a cheap no-op if the poll thread is already
        alive."""
        if self._hotkey_poll_thread is not None and self._hotkey_poll_thread.is_alive():
            return
        self._hotkey_poll_stop.clear()
        t = threading.Thread(target=self._hotkey_poll_thread_func, name="hotkey-poll", daemon=True)
        t.start()
        self._hotkey_poll_thread = t

    def _hotkey_poll_thread_func(self) -> None:
        # The bound keys are re-read every iteration (Settings > Controls
        # swaps self.input_bindings). A key that only joins later starts
        # from its current state instead of "up": it was most likely bound
        # a moment ago by pressing it in the capture dialog, and that press
        # must not be latched as a hotkey.
        vks = self.input_bindings.hotkey_poll_vks
        # Per-key "was it down on the LAST poll iteration" state, local to
        # this thread. Bug fixed 2026-09-15 (see _consume_hotkey_edge's own
        # docstring for the full live report/repro): this loop used to add a
        # key to _overlay_hotkey_edge_pending on EVERY iteration it saw that
        # key down — not just the down-transition — so for as long as F12
        # stayed physically held (an ordinary keypress routinely lasts
        # 100-500ms, well beyond this thread's ~10ms cadence), it kept
        # re-latching a "press" over and over, including the entire time the
        # menu was already open and being tracked by the keyboard hook
        # instead. That re-latching had nothing to stop it from surviving
        # right through the close and past _overlay_toggle_ready_at's 0.22s
        # cooldown, at which point it got consumed as if it were a BRAND NEW
        # press the instant the menu closed by any means (Escape, the
        # on-screen Close button, ...), reopening it with no further input.
        # Tracking the previous sample per key and only latching on a
        # genuine not-down -> down transition means one physical press can
        # only ever arm the pending set once, no matter how long it's held
        # afterward — the same guarantee a real "key just went down" event
        # would give, without needing OS keyboard events on this thread at
        # all.
        prev_down = {vk: False for vk in vks}
        while not self._hotkey_poll_stop.is_set():
            bindings = self.input_bindings
            for vk in bindings.hotkey_poll_vks:
                try:
                    down = bool(self.user32.GetAsyncKeyState(vk) & 0x8000)
                    if down and not prev_down.get(vk, down):
                        # Latched, never cleared here -- only
                        # _consume_hotkey_edge / _consume_kit_hotkey_edge
                        # clear it. A tap that fully completes between two
                        # ~40ms Tk ticks would otherwise never be observed
                        # as "down" by a plain once-per-tick level check,
                        # even though this thread (polling every ~10ms) saw
                        # it happen. One latch per consumer: a key the
                        # overlay and a kit hotkey share (F11 / F11 held)
                        # must reach both.
                        if vk in bindings.menu_hook_vks:
                            self._overlay_hotkey_edge_pending.add(vk)
                        if vk in bindings.kit_vks:
                            self._kit_hotkey_edge_pending.add(vk)
                    prev_down[vk] = down
                except Exception:
                    pass
            self._hotkey_poll_stop.wait(0.01)

    def _uninstall_hotkey_poll_thread(self) -> None:
        self._hotkey_poll_stop.set()
        t = self._hotkey_poll_thread
        if t is not None:
            t.join(timeout=1.0)
            self._hotkey_poll_thread = None
        self._overlay_hotkey_edge_pending = set()
        self._kit_hotkey_edge_pending = set()

    def _consume_hotkey_edge(self, vk: int) -> bool:
        """Edge-triggered check for the overlay menu's own keys bound in
        Settings > Controls (input_bindings.menu_hook_vks: the overlay key
        and the Team Kits key, F12 by default): True the first time `vk` is
        checked after being seen pressed, even if it's already been released
        again by then. The kit hotkeys (F7-F11 by default) have the same
        latch of their own, _consume_kit_hotkey_edge. Everything below about
        F12 holds for whichever keys the overlay menu itself is bound to.

        F12/kit-hotkey presses need reliable detection while the D3D menu
        is CLOSED — the one state the WH_KEYBOARD_LL hook never runs in
        (see _install_keyboard_hook's own docstring for why that hook isn't
        just left installed all the time) — so _hotkey_poll_thread_func
        polls GetAsyncKeyState on a dedicated ~100Hz thread instead and
        OR-accumulates every press it sees into _overlay_hotkey_edge_pending,
        latched until this method consumes it. A plain level comparison
        (down this Tk tick, not down last Tk tick) can miss a press whose
        whole down+up cycle completes inside one ~40ms Tk gap — reported
        live 2026-09-14 as needing several tries before one registers.

        BUT: F12 is also how an ALREADY-OPEN menu gets closed, and while the
        menu is open the keyboard hook IS installed and already reliably
        tracks/eats F12 — the same proven mechanism every other blocked key
        (arrows/Enter/Esc) relies on (see _consume_overlay_key_edge). A
        first version of this method ignored that and always went through
        the poll thread, which broke closing the menu entirely (regression
        found live 2026-09-14, same day as the hook-vs-poll rework) — while
        the menu is open, GetAsyncKeyState-based polling is exactly the API
        this whole feature exists to work around, so routing F12-to-close
        through it too was a straight downgrade from the hook it used to
        use. Hook state takes priority whenever it's actually tracking this
        key (the kit hotkeys never come through here: they always use their
        own poll-thread latch, _consume_kit_hotkey_edge — and drop presses
        while the menu is open anyway).

        Bug fixed 2026-09-15 (reported live: closing the menu via Escape or
        the on-screen Close button made it reopen itself moments later):
        _hotkey_poll_thread_func keeps running, and keeps polling
        GetAsyncKeyState, the WHOLE time the menu is open — it has no idea
        the hook branch above is the one actually being consulted. So for
        as long as the SAME physical F12 press that opened the menu is
        still held down (routinely 100-500ms for an ordinary keypress, and
        this codebase's own history is full of users holding F12 a beat
        longer than that out of doubt it registered — CLAUDE.md §7's whole
        "Overlay input reliability" saga), the poll thread keeps adding it
        to _overlay_hotkey_edge_pending — and nothing ever drains that,
        since every tick while the menu stays open takes the hook branch
        instead, which only ever touches _overlay_key_edge_pending. The
        stale entry then sits there until the menu is closed by ANY means
        (Escape, a mouse click on Close, gamepad B, ...), at which point
        this method starts taking the branch below again and discovers it —
        misread as a BRAND NEW press. If that discovery happens to land
        after the close's own 0.22s _overlay_toggle_ready_at cooldown has
        already elapsed (e.g. the close happened quickly after opening, or
        the original F12 press was simply held a while), the toggle fires
        immediately and reopens the menu with no further input at all.
        Confirmed by direct simulation: an F12 hold as ordinary as ~300ms,
        combined with closing the menu within ~100ms of opening it, is
        already enough to reproduce this every time.

        Fix: drain _overlay_hotkey_edge_pending for F12 every time this
        branch runs (every tick the menu is open), not just when the poll
        branch itself is consulted — so a same-press re-latch from the
        still-running poll thread can never survive past the moment the
        hook stops being the active tracker. A GENUINELY new F12 press,
        arriving after the menu has already closed, still populates the
        poll-based set fresh and is still caught correctly, since the poll
        thread never stops running."""
        if (
            vk in self.input_bindings.menu_hook_vks
            and (self._d3d_menu_visible or self._stadium_picker_pending)
            and self._keyboard_hook is not None
        ):
            self._overlay_hotkey_edge_pending.discard(vk)
            return self._consume_overlay_key_edge(vk)
        pending = self._overlay_hotkey_edge_pending
        if vk in pending:
            pending.discard(vk)
            return True
        return False

    def _consume_kit_hotkey_edge(self, vk: int) -> bool:
        """The kit hotkeys' copy of _consume_hotkey_edge's poll-thread latch
        (_kit_hotkey_edge_pending): a key they share with the overlay
        (F11 / F11 held) reaches both, whichever consumes first."""
        pending = self._kit_hotkey_edge_pending
        if vk in pending:
            pending.discard(vk)
            return True
        return False

    def _is_hotkey_down(self, vk: int) -> bool:
        """Whether a key bound in Settings > Controls is down right now: the
        keyboard hook's view while it eats that key (the menu's own keys
        with the menu open, see _consume_hotkey_edge), GetAsyncKeyState
        otherwise — not _is_overlay_key_down's hook view for every key,
        which takes a kit key held across the menu's close for a new press."""
        if vk in self.input_bindings.menu_hook_vks and (self._d3d_menu_visible or self._stadium_picker_pending):
            return self._is_overlay_key_down(vk, True)
        return bool(self.user32.GetAsyncKeyState(vk) & 0x8000)

    def _is_overlay_key_down(self, vk: int, menu_input_fg: bool) -> bool:
        # The stadium picker (see _open_stadium_picker in stadium_runtime.py)
        # needs the exact same hook-captured reliability fix as the general
        # menu — FIFA's exclusive-fullscreen input handling appears to make
        # GetAsyncKeyState polling from this process unreliable while it
        # holds focus, regardless of which CGFS panel is asking.
        if (self._d3d_menu_visible or self._stadium_picker_pending) and self._keyboard_hook is not None:
            return vk in self._overlay_blocked_key_down
        return bool(self.user32.GetAsyncKeyState(vk) & 0x8000)

    def _consume_overlay_key_edge(self, vk: int) -> bool:
        """Edge-triggered latch for the WH_KEYBOARD_LL-hooked navigation
        keys (arrows/Enter/Esc/PgUp/PgDn/Home/End) — same reasoning as
        _consume_hotkey_edge, just fed by the keyboard hook instead of the
        poll thread: _keyboard_proc adds a vk to _overlay_key_edge_pending
        on WM_KEYDOWN and never removes it there — only this consumer does
        — so a press is captured even if its matching WM_KEYUP arrives
        before the next Tk tick reads it."""
        pending = self._overlay_key_edge_pending
        if vk in pending:
            pending.discard(vk)
            return True
        return False

    def _sync_kit_hotkeys(self) -> None:
        """Home kit previous/next, away kit previous/next (F7/F8, F9/F10 by
        default; keys and gamepad buttons from Settings > Controls) — cycles
        the currently-selected Simple Mode kit type (self.kitmix_kittype)
        for whichever team is loaded. The kit type hotkey (F11) cycles that
        shared kit type itself (Home->Away->Keeper->Third->Team combination->
        Home...) so it can be changed without switching to the CGFS window —
        both sides always cycle within whatever type it last selected,
        matching the single shared combobox Simple Mode already has. On Team
        combination, which has no kit type, they step each team's Kits > Team
        combination instead (_trigger_team_combination_cycle). The gamepad
        does the same steps with a picked side (right stick left / right
        switches it to the other team, up / down steps it, L3 = kit type, by
        default), and only
        on SelectTeam and the match hub (_PAD_KIT_PAGES); held, its steps
        repeat (_KIT_REPEAT_ACTIONS).

        Fires only while FIFA (or the overlay) is the foreground window,
        like the overlay key: with keys bindable to letters, a press typed
        into another window (a chat, a browser) must not change the kit.
        Also only while the D3D menu is closed, and only on pages where a
        kit change is meaningful (team/kit-selection screens, same set as
        _page_can_have_match_context): confirmed live that FIFA does not
        re-read kit textures mid-match (same limitation documented for
        stadium assignment, CLAUDE.md §5.1), so the hotkeys are simply inert
        during actual play rather than silently applying a change nobody
        will see. A press in any of those states is dropped, not kept for
        later: it used to stay latched and fire on reaching the kit screen.

        Each key and each gamepad combination goes through a BindingTracker
        (press / hold / tap, Settings > Controls' Hold switches), fed every
        tick even while presses are dropped, so a hold or a tap is timed from
        the real press."""
        bindings = self.input_bindings
        if not self.kit_hotkeys_var.get() or not self._fifa_hwnd:
            self._kit_input_primed = False
            return
        # Independent of show_overlay_var's own install calls in
        # _sync_d3d_menu_input — kit hotkeys work even with the general
        # overlay disabled, so they need their own guarantee the poll
        # threads exist. Idempotent no-ops if already running either way.
        if bindings.kit_keys_bound:
            self._install_hotkey_poll_thread()
        if bindings.kit_pads_bound:
            self._install_gamepad_poll_thread()
        now = time.monotonic()
        # Latched edges (_consume_kit_hotkey_edge), not only a level
        # comparison — see _consume_hotkey_edge's docstring: a plain "down
        # this tick, not down last tick" check can miss a press whose whole
        # down+up cycle completes inside one Tk gap. Every key is consumed
        # once, even one two actions share (F7 / F7 held).
        edge_vks = {vk for vk in bindings.kit_vks if self._consume_kit_hotkey_edge(vk)}
        held_vks = {vk for vk in bindings.kit_vks if self._is_hotkey_down(vk)}
        edge_buttons, raw_buttons = self._consume_kit_gamepad_state() if bindings.kit_pads_bound else (0, 0)
        pad_page = any(token in (self.lastpagename or "").lower() for token in _PAD_KIT_PAGES)
        pressed: set[str] = set()
        by_pad: bool | None = None
        for action, _side, _direction in _KIT_HOTKEY_ACTIONS:
            vk = bindings.key(action).vk
            key_tracker = self._kit_key_trackers.setdefault(action, BindingTracker())
            pad_tracker = self._kit_pad_trackers.setdefault(action, BindingTracker())
            pad_seen, pad_held = bindings.pad_state(action, edge_buttons, raw_buttons)
            if not self._kit_input_primed:
                # First tick after a pause (kit hotkeys off, FIFA not found,
                # bindings just changed): the poll threads kept latching
                # meanwhile, so the latches hold presses from any time back,
                # and whatever is held right now was pressed before this
                # tick too. Neither may fire.
                key_tracker.prime(vk in held_vks, now)
                pad_tracker.prime(pad_held, now)
                continue
            key_fired = key_tracker.update(bindings.key_mode(action), vk in (edge_vks | held_vks), vk in held_vks, now)
            # The gamepad's tracker is fed on every page (a hold or tap is
            # timed from the real press); only its firing is page-limited.
            pad_fired = pad_tracker.update(bindings.pad_mode(action), pad_seen, pad_held, now) and pad_page
            if key_fired or pad_fired:
                pressed.add(action)
                by_pad = pad_fired and not key_fired
            elif action in _KIT_REPEAT_ACTIONS:
                for tracker, mode, allowed in (
                    (key_tracker, bindings.key_mode(action), True),
                    (pad_tracker, bindings.pad_mode(action), pad_page),
                ):
                    # `spent`: held since before reading started (primed).
                    if (allowed and mode == PRESS and tracker.down and not tracker.spent
                            and now - tracker.pressed_at >= _KIT_REPEAT_DELAY):
                        pressed.add(action)
                        by_pad = tracker is pad_tracker
        self._kit_input_primed = True

        if (
            self._d3d_menu_visible
            or not self._is_overlay_input_foreground()
            or not self._page_can_have_match_context(self.lastpagename)
        ):
            self._kit_hotkey_pending.clear()
            return

        # A press inside the 0.25s cooldown still counts, one step later
        # (one action per step: the rest wait in _kit_hotkey_pending).
        self._kit_hotkey_pending |= pressed
        if by_pad is not None:
            # The carousel's legend shows the device used last.
            self._kit_hotkey_by_pad = by_pad
        if now < self._kit_hotkey_ready_at:
            return
        for action, side, direction in _KIT_HOTKEY_ACTIONS:
            if action not in self._kit_hotkey_pending:
                continue
            self._kit_hotkey_pending.discard(action)
            if side is None:
                self._cycle_kit_type()
            elif side == _SWITCH_SIDE:
                self._switch_kit_hotkey_side(direction)
            else:
                self._trigger_kit_cycle(self._kit_hotkey_side if side == _PICKED_SIDE else side, direction)
            self._kit_hotkey_ready_at = now + 0.25
            break

    def _kit_hotkeys_need_key_poll(self) -> bool:
        """Whether the kit hotkeys still read keys through the hotkey poll
        thread, so it must stay up with the overlay disabled."""
        return bool(self.kit_hotkeys_var.get() and self.input_bindings.kit_keys_bound)

    def _kit_hotkeys_need_pad_poll(self) -> bool:
        return bool(self.kit_hotkeys_var.get() and self.input_bindings.kit_pads_bound)

    def _cycle_kit_type(self) -> None:
        """F11: Home -> Away -> Keeper -> Third -> Team combination -> Home.
        Team combination leaves self.kitmix_kittype alone (the Kits tab keeps
        showing Third) and only sets _kit_hotkey_team_mode; writing the kit
        type again clears it (the trace set up in app_ui.py)."""
        keys = list(KIT_TYPES.keys())  # ["home", "away", "keeper", "third"], stable insertion order
        if self._kit_hotkey_team_mode:
            next_key = keys[0]
        else:
            current_code = self._kitsimple_current_kittype_code()
            current_key = next((k for k, v in KIT_TYPES.items() if v == current_code), keys[0])
            if current_key == keys[-1]:
                self._kit_hotkey_team_mode = True
                self._show_kit_type_notification(_KIT_TYPE_TEAM)
                return
            next_key = keys[keys.index(current_key) + 1]
        self._kit_hotkey_team_mode = False
        self.kitmix_kittype.set(self.kitmix_kittype_labels.get(next_key, next_key.capitalize()))
        self._show_kit_type_notification(next_key)

    def _kit_hotkey_type_label(self, kittype_key: str | None = None) -> str:
        """The kit type the kit hotkeys step (`kittype_key`, default the
        current one), as the notifications name it."""
        if kittype_key is None:
            if self._kit_hotkey_team_mode:
                kittype_key = _KIT_TYPE_TEAM
            else:
                code = self._kitsimple_current_kittype_code()
                kittype_key = next((k for k, v in KIT_TYPES.items() if v == code), "home")
        if kittype_key == _KIT_TYPE_TEAM:
            return self.tr("kitsimple.hotkey_type_team")
        return self.kitmix_kittype_labels.get(kittype_key, kittype_key.capitalize())

    def _switch_kit_hotkey_side(self, direction: int) -> None:
        """Right stick left / right by default: the picked side goes to the
        other team. No end either way — with two teams each step is a
        switch, so two presses the same way come back."""
        sides = ("home", "away")
        current = self._kit_hotkey_side if self._kit_hotkey_side in sides else "home"
        self._pick_kit_hotkey_side(sides[(sides.index(current) + direction) % len(sides)])

    def _pick_kit_hotkey_side(self, side: str) -> None:
        """The side the picked-side hotkeys (right stick up / down) step
        from now on. No panel of its own: the kit carousel shows that side
        as it is (its crest, kit and neighbours), changing nothing —
        _trigger_kit_cycle with direction 0."""
        self._kit_hotkey_side = side
        team_id = str((self.HID if side == "home" else self.AID) or "").strip()
        self.log(f"Kit hotkey: picked the {side} side (team {team_id or '-'})")
        self._trigger_kit_cycle(side, 0)

    def _show_kit_type_notification(self, kittype_key: str) -> None:
        self._show_kit_hotkey_panel(
            self.tr("dialog.kitmix.kit_type"), self._kit_hotkey_type_label(kittype_key),
            self.tr("kitsimple.hotkey_panel_title"),
        )

    def _show_kit_hotkey_panel(self, title: str, detail: str, panel_title: str) -> None:
        """The kit type's / picked side's notification, for 4 s."""
        if self._stadium_task_running:
            return
        inj = self._d3d_injector
        if inj is None or not inj.is_injected():
            return
        if self._kit_type_hide_job is not None:
            try:
                self.after_cancel(self._kit_type_hide_job)
            except Exception:
                pass
            self._kit_type_hide_job = None
        placeholder = kit_ui_placeholder_path()
        inj.show(title, detail, 100.0, str(placeholder) if placeholder else "", panel_title=panel_title)
        self._kit_type_shown_at = time.monotonic()
        self._kit_type_hide_job = self.after(4000, self._hide_kit_type_notification)

    def _hide_kit_type_notification(self) -> None:
        self._kit_type_hide_job = None
        inj = self._d3d_injector
        if inj is not None:
            inj.hide()

    def _trigger_kit_cycle(self, side: str, direction: int) -> None:
        if self._kit_cycle_task_running:
            return
        if self._kit_hotkey_team_mode:
            self._trigger_team_combination_cycle(side, direction)
            return
        team_id = (self.HID if side == "home" else self.AID) or ""
        if not team_id:
            return
        kittype_code = self._kitsimple_current_kittype_code()
        # Third always redirects to the Home live slot (KitMixRuntime.
        # live_kittype_for) — many teams' own kit rotation never references
        # their Third slot at all, so a custom kit staged there would never
        # be picked up in-game no matter what's on disk.
        live_kittype = self.kit_mixer.live_kittype_for(kittype_code)

        kit_sets = self.kit_mixer.list_kit_sets(team_id, kittype_code)
        # A leading None represents the team's own default/original kit —
        # what "Restore Original Kit" would revert to — so cycling always has
        # a way back to vanilla even when no custom packs are configured.
        options: list[dict | None] = [None] + kit_sets

        self._kit_cycle_task_running = True

        def worker() -> None:
            try:
                # Where the side really is, read from the game's kit file on
                # every press (not remembered): a kit set applied from the Kits
                # tab, or restored there, counts too. None = a kit no option is
                # (an Advanced tab mix): shown as it is, the next step goes to
                # the original kit / back to the last kit set.
                current = self._live_kit_set_index(team_id, live_kittype, options)
                count = len(options)
                if direction == 0:
                    new_index = current
                elif current is None:
                    new_index = 0 if direction > 0 else count - 1
                else:
                    new_index = (current + direction) % count
                entry = options[new_index] if new_index is not None else None
                tourn_id = entry["tourn_id"] if entry is not None else None
                if direction == 0:
                    result = {"custom": new_index is None}
                elif entry is None:
                    restore_result = self.kit_mixer.restore_kit_type_linked(team_id, live_kittype)
                    result = {"team_id": team_id, "kittype": kittype_code, "target_kittype": live_kittype, "tourn_id": None, "applied": {}, "gk": restore_result.get("gk")}
                else:
                    result = self.kit_mixer.apply_kit_set_linked(team_id, kittype_code, tourn_id)
                images = self._kit_set_carousel_images(team_id, live_kittype, options, new_index)
                self._worker_queue.put(("kit_cycled", side, team_id, kittype_code, direction, tourn_id, result, images))
            except Exception as exc:
                self._worker_queue.put(("kit_cycle_error", side, team_id, str(exc)))

        threading.Thread(target=worker, daemon=True).start()
        self._schedule_worker_poll()

    def _trigger_team_combination_cycle(self, side: str, direction: int) -> None:
        """F7-F10 with F11 on Team combination: the side's Kits > Team
        combination (KM_HOME / KM_AWAY in team_<id>.lua) steps through the
        original kits and the team's saved combinations, saved at once like
        the F12 editor's Combination row — and like it on the Tk thread,
        since KitClassicRuntime.save logs. Read from disk on every press, so
        whatever the main window or the F12 editor saved meanwhile counts.
        Only the carousel's drawings (prev / current / next choice, each as
        kit_classic_editor.preview_parts draws it: the kit the side usually
        asks for, 0 home / 1 away, or the one the combination changes) are
        made on a worker thread."""
        team_id = str((self.HID if side == "home" else self.AID) or "").strip()
        if getattr(self, "fifaEXE", "default") == "default" or not team_id.isdigit() or int(team_id) <= 0:
            return
        runtime = self.kit_classic
        try:
            kit_side = TeamKitSide(runtime, int(team_id), HOME if side == "home" else AWAY)
            saved = kit_side.step_saved_combination(direction)
        except Exception as exc:
            self.log(f"Kit hotkey: could not change the combination of team {team_id} ({side})", exc, exc_info=sys.exc_info())
            slot = self._show_toast_notification(
                self.tr("kitsimple.hotkey_type_team"), self.tr("kitclassic.status.save_failed", error=exc),
                style=1, icon="problem",
            )
            if slot != -1:
                self.after(5000, lambda s=slot: self._hide_toast_notification(s))
            return
        label = self._team_kit_value(kit_side, ROW_COMBINATION)
        if saved:
            self.log(f"Kit hotkey: team {team_id} ({side}) now uses {label}")
            self._team_kit_saved(kit_side)

        def sources(choice):
            combo = kit_side.tc.items[choice] if choice is not None else None
            tourn, *parts = preview_parts(combo, kit_side.tourn, usual_slot(kit_side.side))
            return runtime.kit_sources(kit_side.team, tourn, *parts)

        # Previous, current, next choice. With two choices the other one is
        # both neighbours: drawn once, below (it used to show twice); with
        # nothing to step to, only the current one.
        choices = [None, *range(len(kit_side.tc.items))]
        count = len(choices)
        index = choices.index(kit_side.selection)
        jobs = [
            sources(choices[(index - 1) % count]) if count > 2 else None,
            sources(choices[index]),
            sources(choices[(index + 1) % count]) if count > 1 else None,
        ]
        if not kit_side.editable:
            detail = self.tr("kitsimple.hotkey_team_unsupported")
        elif not kit_side.tc.items:
            detail = self.tr("kitsimple.hotkey_team_none")
        else:
            detail = label

        self._kit_cycle_task_running = True

        def worker() -> None:
            try:
                art, lock = runtime.art, runtime.art_lock
                placeholder = str(kit_ui_placeholder_path())
                images = []
                for job in jobs:
                    if job is None:
                        images.append("")
                        continue
                    try:
                        with lock:
                            path = art.render_path(*job, size=_KIT_CAROUSEL_ART_SIZE)
                    except Exception:
                        path = None
                    images.append(str(path) if path else placeholder)
                self._worker_queue.put(("team_combo_cycled", side, team_id, direction, detail, images))
            except Exception as exc:
                self._worker_queue.put(("kit_cycle_error", side, team_id, str(exc)))

        threading.Thread(target=worker, daemon=True).start()
        self._schedule_worker_poll()

    def _show_team_combination_notification(self, side: str, team_id: str, direction: int, detail: str, images: list[str]) -> None:
        """The kit carousel for one Team combination step: the side's previous,
        current and next choice drawn as kits (_trigger_team_combination_cycle)."""
        if self._stadium_task_running:
            self.log(f"Kit hotkey: combination saved but skipped overlay notification (stadium loading in progress) team={team_id}")
            return
        inj = self._d3d_injector
        if inj is None or not inj.is_injected():
            return
        team_name = self._resolve_team_name(team_id) or team_id
        side_label = self.tr("team.a") if side == "home" else self.tr("team.b")
        self._present_kit_carousel(f"{side_label}: {team_name}", detail, images[0], images[1], images[2], direction, side)

    def _live_kit_set_index(self, team_id: str, live_kittype: str, options: list) -> int | None:
        """Which of `options` (None = the original kit, then the kit sets)
        the side's live kit file is. Kit Mixer copies a kit set's kit file as
        is (apply_kit_set) and keeps the original as a `.original` backup
        until it is restored, so: no backup = the original; else the kit set
        whose file is byte-for-byte the live one; else None (a kit made in
        the Advanced tab, or a file changed by something else). Reads files:
        worker thread only."""
        live = self.kit_mixer.live_kit_path(team_id, live_kittype)
        backup = self.kit_mixer.backup_path(live)
        try:
            if not backup.exists():
                return 0
            if not live.is_file():
                # An empty backup marks "no loose kit before Kit Mixer's write".
                return 0 if backup.stat().st_size == 0 else None
            for index, entry in enumerate(options):
                if entry is not None and entry.get("kit_path") and _same_bytes(live, Path(entry["kit_path"])):
                    return index
            if backup.stat().st_size and _same_bytes(live, backup):
                return 0
        except OSError:
            pass
        return None

    def _kit_set_art_source(self, team_id: str, live_kittype: str, entry: dict | None) -> Path | None:
        """The kit file a kit-set carousel slot is drawn from: the pack's own
        kit, or for None (the team's original kit) the original Kit Mixer
        backed up before its first write (the live file holds the pack then),
        else the live file itself. None = nothing loose to draw (the original
        lives inside FIFA's archives)."""
        if entry is not None:
            return entry.get("kit_path")
        live = self.kit_mixer.live_kit_path(team_id, live_kittype)
        backup = self.kit_mixer.backup_path(live)
        try:
            if backup.is_file():
                # An empty backup marks "no loose kit here before our write".
                return backup if backup.stat().st_size else None
            return live if live.is_file() else None
        except OSError:
            return None

    def _kit_set_carousel_images(self, team_id: str, live_kittype: str, options: list, index: int | None) -> list[str]:
        """Previous, current and next kit set as kit drawings (the same
        kit_classic_art drawings as the Team combination carousel and the
        Kits tab, not the game's flat kit-select thumbnail). Same neighbour
        rule as _trigger_team_combination_cycle: with two choices the other
        one is drawn once, below. `index` None = the live kit is none of the
        options (_live_kit_set_index): it is drawn as it is, between the last
        option and the original, where its steps go. Worker thread only (it
        renders)."""
        runtime = self.kit_classic
        placeholder = str(kit_ui_placeholder_path())

        def draw(entry, source=None) -> str:
            if source is None:
                source = self._kit_set_art_source(team_id, live_kittype, entry)
            if source is None:
                return placeholder
            try:
                with runtime.art_lock:
                    path = runtime.art.render_path(source, source, source, size=_KIT_CAROUSEL_ART_SIZE)
            except Exception:
                path = None
            return str(path) if path else placeholder

        count = len(options)
        if index is None:
            live = self.kit_mixer.live_kit_path(team_id, live_kittype)
            return [
                draw(options[-1]) if count > 1 else "",
                draw(None, live) if live.is_file() else placeholder,
                draw(options[0]),
            ]
        return [
            draw(options[(index - 1) % count]) if count > 2 else "",
            draw(options[index]),
            draw(options[(index + 1) % count]) if count > 1 else "",
        ]

    def _show_kit_hotkey_notification(self, side: str, team_id: str, kittype_code: str, direction: int, tourn_id,
                                      result: dict, images: list[str]) -> None:
        # Kit-cycle notifications have their own panel/doc now (see
        # show_kit_carousel), independent of the stadium-loading one — but
        # still skipped while a stadium load is running so the two never show
        # at once (they're not designed to stack, see CLAUDE.md §2.3).
        if self._stadium_task_running:
            self.log(f"Kit hotkey: applied but skipped overlay notification (stadium loading in progress) team={team_id} tourn={tourn_id}")
            return
        inj = self._d3d_injector
        if inj is None or not inj.is_injected():
            return
        team_name = self._resolve_team_name(team_id) or team_id
        side_label = self.tr("team.a") if side == "home" else self.tr("team.b")
        title = f"{side_label}: {team_name}"
        if (result or {}).get("custom"):
            detail = self.tr("kitsimple.hotkey_detail_custom")
        elif tourn_id is None:
            detail = self.tr("kitsimple.hotkey_detail_default")
        else:
            detail = self.tr("kitsimple.hotkey_detail", tourn=tourn_id)
        gk_result = (result or {}).get("gk")
        if gk_result:
            detail = f"{detail}  (GK: {gk_result['tourn_id']})"

        numbers_missing_reason = (result or {}).get("numbers_missing_reason")
        if numbers_missing_reason:
            self._warn_kit_numbers_not_applied(numbers_missing_reason)
        self._present_kit_carousel(title, detail, images[0], images[1], images[2], direction, side)

    def _present_kit_carousel(self, title: str, detail: str, image_prev: str, image_current: str,
                              image_next: str, direction: int, side: str = "") -> None:
        """Shows the kit carousel (with the kit hotkeys' legend and `side`'s
        crest) for 4 s, restarting the hide timer of one already showing."""
        inj = self._d3d_injector
        if inj is None:
            return
        hint = kit_hotkey_hint(self.input_bindings, self.tr, gamepad=self._kit_hotkey_by_pad)
        if self._kit_hotkey_by_pad:
            # The gamepad's legend with button pictures ({gp:name} tokens the
            # DLL expands, _rml_pad_icon). kit_carousel_hint holds 255
            # characters and a cut token would show as text: past that, the
            # names.
            pictures = kit_hotkey_hint(self.input_bindings, self.tr, gamepad=True, icon=_rml_pad_icon)
            if len(pictures) < 255:
                hint = pictures
        if self._kit_carousel_hide_job is not None:
            try:
                self.after_cancel(self._kit_carousel_hide_job)
            except Exception:
                pass
            self._kit_carousel_hide_job = None
        if side == "home":
            crest = self._home_crest_png_large or self._home_crest_png
        elif side == "away":
            crest = self._away_crest_png_large or self._away_crest_png
        else:
            crest = ""
        inj.show_kit_carousel(title, detail, hint, image_prev, image_current, image_next,
                              direction=direction, crest=crest or "")
        self._kit_carousel_shown_at = time.monotonic()
        self._kit_carousel_hide_job = self.after(4000, self._hide_kit_hotkey_notification)

    def _hide_kit_hotkey_notification(self) -> None:
        self._kit_carousel_hide_job = None
        inj = self._d3d_injector
        if inj is not None:
            inj.hide_kit_carousel()

    def _warn_kit_numbers_not_applied(self, reason: str) -> None:
        """Separate warning toast (not the carousel panel itself) for
        whenever a kit cycled in via the hotkey carousel had no usable
        SpecificNumberFont source — see KitMixRuntime._resolve_specific_
        kitnumbers, whose "missing"/"ambiguous" reason ends up on
        apply_kit_set's result["numbers_missing_reason"]. Silently applying
        a kit with no numbers would otherwise look like a broken pack with
        no explanation in-game; the actual reason is already logged by
        kit_mixer itself, this just surfaces it where the player can see it
        without having to check runtime/server16.log.

        Title/body are kept deliberately short — toast.rml's .title/.body
        are single-line (white-space: nowrap + text-overflow: ellipsis) at
        a fixed 360px toast width, same constraint every other toast in
        this app already lives within (see notify.warn.* in the locale
        files for the established length budget); the team/kit context is
        already visible on the carousel panel shown alongside this toast,
        so it doesn't need repeating here — the full filenames are already
        in runtime/server16.log for whoever needs them."""
        title_key = "kitsimple.numbers_warning_title_missing" if reason == "missing" else "kitsimple.numbers_warning_title_ambiguous"
        body_key = "kitsimple.numbers_warning_missing" if reason == "missing" else "kitsimple.numbers_warning_ambiguous"
        slot = self._show_toast_notification(
            self.tr(title_key),
            self.tr(body_key),
            style=1, icon="problem",
        )
        if slot != -1:
            self.after(5000, lambda s=slot: self._hide_toast_notification(s))

    def _best_effort_neutralize_game_keys(self) -> None:
        """Release common UI keys so FIFA is less likely to consume held inputs while menu is open."""
        for vk in (VK_UP, VK_DOWN, VK_LEFT, VK_RIGHT, VK_RETURN, VK_PRIOR, VK_NEXT, VK_HOME, VK_END):
            if self.user32.GetAsyncKeyState(vk) & 0x8000:
                self.user32.keybd_event(vk, 0, KEYEVENTF_KEYUP, 0)

    def _apply_noactivate_window_style(self, hwnd: int) -> None:
        if not hwnd:
            return
        try:
            ex_style = int(self.user32.GetWindowLongW(hwnd, GWL_EXSTYLE))
            ex_style |= WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE
            self.user32.SetWindowLongW(hwnd, GWL_EXSTYLE, ex_style)
            self.user32.SetWindowPos(
                hwnd,
                HWND_TOPMOST,
                0, 0, 0, 0,
                SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE | SWP_SHOWWINDOW,
            )
        except Exception:
            pass

    def _focus_fifa_window(self) -> None:
        if not self._fifa_hwnd:
            return
        try:
            self.user32.ShowWindow(self._fifa_hwnd, SW_RESTORE)
        except Exception:
            pass
        try:
            self.user32.SetForegroundWindow(self._fifa_hwnd)
        except Exception:
            pass

    def _is_probable_fullscreen_window(self, hwnd: int) -> bool:
        if not hwnd:
            return False
        rect = RECT()
        if not self.user32.GetWindowRect(hwnd, ctypes.byref(rect)):
            return False
        width = max(1, rect.right - rect.left)
        height = max(1, rect.bottom - rect.top)
        screen_width = max(1, int(self.user32.GetSystemMetrics(0)))
        screen_height = max(1, int(self.user32.GetSystemMetrics(1)))
        tolerance = 8
        return abs(width - screen_width) <= tolerance and abs(height - screen_height) <= tolerance

    def _restore_fifa_fullscreen(self) -> None:
        if not self._fifa_hwnd:
            return
        self._focus_fifa_window()
        try:
            self.user32.keybd_event(VK_MENU, 0, 0, 0)
            self.user32.keybd_event(VK_RETURN, 0, 0, 0)
            self.user32.keybd_event(VK_RETURN, 0, KEYEVENTF_KEYUP, 0)
            self.user32.keybd_event(VK_MENU, 0, KEYEVENTF_KEYUP, 0)
            self.log("Attempted fullscreen restore with Alt+Enter")
        except Exception as exc:
            self.log("Failed to restore FIFA fullscreen", exc, exc_info=sys.exc_info())
        finally:
            self.after(180, self._focus_fifa_window)

    def _find_fifa_window_handle(self) -> int:
        pid = self._resolve_fifa_pid()
        if not pid:
            return 0
        matches: list[int] = []
        callback_type = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

        @callback_type
        def enum_proc(hwnd, _lparam):
            if not self.user32.IsWindowVisible(hwnd):
                return True
            owner_pid = wintypes.DWORD()
            self.user32.GetWindowThreadProcessId(hwnd, ctypes.byref(owner_pid))
            if owner_pid.value == pid:
                rect = RECT()
                if self.user32.GetWindowRect(hwnd, ctypes.byref(rect)):
                    if rect.right > rect.left and rect.bottom > rect.top:
                        matches.append(int(hwnd))
                        return False
            return True

        self.user32.EnumWindows(enum_proc, 0)
        return matches[0] if matches else 0

    def _resolve_fifa_pid(self) -> int:
        if self.memory.process_id and self.memory.is_open():
            return int(self.memory.process_id)
        if not self.MP:
            return 0
        try:
            for proc in psutil.process_iter(["pid", "name"]):
                if Path((proc.info.get("name") or "")).stem.lower() == self.MP.lower():
                    return int(proc.info["pid"])
        except Exception:
            return 0
        return 0
