"""
d3d_injector.py
───────────────
Manages the D3D overlay DLL injection into FIFA 16 and the shared-memory
channel used to control what the overlay displays.

Usage (from app.py):
    injector = D3DOverlayInjector(dll_path="runtime/cgfs16_overlay.dll")
    injector.inject(fifa_pid)       # call once when FIFA is detected
    injector.show("Bernabéu", "Copying files...", 0.0)
    injector.update(42.0, "Copying files...")
    injector.hide()
    injector.destroy()              # call on app exit
"""
from __future__ import annotations

import ctypes
import ctypes.wintypes as wintypes
import logging
import os
import threading
from dataclasses import dataclass, field
from pathlib import Path

log = logging.getLogger(__name__)

# ─────────────────────────────────────────────────────────────────────────────
# Shared memory layout — MUST match OverlayShared in cgfs16_overlay.cpp
# ─────────────────────────────────────────────────────────────────────────────
_SHMEM_NAME = "Local\\CGFS16_Overlay_v2"
_MAX_STR    = 256
_MAX_IMG    = 512
_MAX_MENU_ITEM_LEN = 80
_MAX_MENU_ITEMS    = 256  # must match MAX_MENU_ITEMS in the compiled DLL
_MAX_DASH_ITEMS    = 10
_MAX_TOASTS        = 6    # must match MAX_TOASTS in the compiled DLL
_MAX_ICON          = 32   # must match MAX_ICON in the compiled DLL
_MAX_STADIUM_PICKER_ITEMS = 64  # must match MAX_STADIUM_PICKER_ITEMS in the compiled DLL


class _ToastEntry(ctypes.Structure):
    _fields_ = [
        ("visible", ctypes.c_long),
        ("title",   ctypes.c_wchar * _MAX_STR),
        ("body",    ctypes.c_wchar * _MAX_STR),
        ("style",   ctypes.c_long),   # 0 = info (blue), 1 = warning (amber)
        # Lowercase key naming a file under resources/rmlui/icons/<icon>.png
        # ("tv", "scoreboard", "movie", "goalpost", ...) — empty (the
        # default) or a name with no matching file falls back to the app
        # icon, see ResolveToastIconPath in cgfs16_rmlui.cpp.
        ("icon",    ctypes.c_wchar * _MAX_ICON),
    ]


# Kits tab, Team Kits editor (PES-style two-kit screen) — MUST match
# KitEditorSide/KitEditorShared and the KIT_EDITOR_* constants in
# cgfs16_overlay.cpp. The cursor is not here: the editor's 12 rows are still
# published as menu_items and menu_selected_index picks the highlighted one
# (side = index // _KIT_EDITOR_ROWS, row = index % _KIT_EDITOR_ROWS).
_KIT_EDITOR_ROWS   = 6   # combination, kit, shirt, shorts, socks, goalkeeper
_KIT_EDITOR_LAYERS = 3   # socks, shorts, shirt — bottom to top
_KIT_EDITOR_TEXT   = 96
_KIT_EDITOR_LABEL  = 32


class _KitEditorSide(ctypes.Structure):
    _fields_ = [
        ("badge",       ctypes.c_wchar * _KIT_EDITOR_LABEL),
        ("team_name",   ctypes.c_wchar * _KIT_EDITOR_TEXT),
        ("crest_path",  ctypes.c_wchar * _MAX_IMG),
        # One transparent PNG per garment (kit_classic_art.make_kit_layer),
        # stacked by the DLL; "" = not drawn yet.
        ("layer_paths", (ctypes.c_wchar * _MAX_IMG) * _KIT_EDITOR_LAYERS),
        ("gk_path",     ctypes.c_wchar * _MAX_IMG),   # "" = automatic / not drawn yet
        ("row_values",  (ctypes.c_wchar * _KIT_EDITOR_TEXT) * _KIT_EDITOR_ROWS),
        ("row_pending", ctypes.c_long * _KIT_EDITOR_ROWS),   # 1 = garment not saved yet
    ]


class _KitEditorShared(ctypes.Structure):
    _fields_ = [
        ("active",     ctypes.c_long),   # written LAST by set_kit_editor()
        ("editable",   ctypes.c_long),
        ("message",    ctypes.c_wchar * _MAX_STR),   # non-empty = no halves, just this text
        ("save_label", ctypes.c_wchar * _KIT_EDITOR_LABEL),
        ("row_names",  (ctypes.c_wchar * _KIT_EDITOR_LABEL) * _KIT_EDITOR_ROWS),
        ("sides",      _KitEditorSide * 2),   # home, away
    ]


# F12 Stadiums list step: search field, country strip and on-screen keyboard
# (see set_stadium_browser). MUST match StadiumBrowserShared in cgfs16_overlay.cpp.
_MAX_COUNTRY_CHIPS = 8   # chips drawn at once; Python publishes a window of them
_OSK_KEYS = 42           # len(stadium_keyboard.KEYS); menu.rml has key0..key41
_BROWSER_SEARCH = 96
_BROWSER_SHORT = 64
_BROWSER_CHIP_LABEL = 48
_BROWSER_KEY_LABEL = 16
_BROWSER_RESET_LABEL = 32
_BROWSER_ROW_FLAG = 8


class _StadiumBrowserShared(ctypes.Structure):
    _fields_ = [
        ("active",             ctypes.c_long),   # written LAST by set_stadium_browser()
        ("search_text",        ctypes.c_wchar * _BROWSER_SEARCH),
        ("search_placeholder", ctypes.c_wchar * _BROWSER_SHORT),
        ("count_text",         ctypes.c_wchar * _BROWSER_SHORT),
        ("search_focused",     ctypes.c_long),   # caret + highlight on the field
        ("chip_count",         ctypes.c_long),   # chips in this window (<= _MAX_COUNTRY_CHIPS)
        ("chip_selected_slot", ctypes.c_long),   # -1 = the selected chip is outside the window
        ("strip_can_left",     ctypes.c_long),
        ("strip_can_right",    ctypes.c_long),
        ("chip_label",         (ctypes.c_wchar * _BROWSER_CHIP_LABEL) * _MAX_COUNTRY_CHIPS),
        ("chip_flag",          (ctypes.c_wchar * _MAX_IMG) * _MAX_COUNTRY_CHIPS),  # abs PNG path or ""
        ("keyboard_visible",   ctypes.c_long),
        ("keyboard_focus_key", ctypes.c_long),   # index into stadium_keyboard.KEYS
        ("key_labels",         (ctypes.c_wchar * _BROWSER_KEY_LABEL) * _OSK_KEYS),
        # Keyboard names of the previous/next country keys (PgUp/PgDn), shown
        # beside the strip in keyboard mode (gamepad mode draws LT/RT icons).
        # Appended 2026-12-11: nothing above moves.
        ("strip_hint_left",    ctypes.c_wchar * _BROWSER_KEY_LABEL),
        ("strip_hint_right",   ctypes.c_wchar * _BROWSER_KEY_LABEL),
        # "Reset filters" hint inside the search field, shown only while a
        # search or a country is set: gamepad label (Y glyph, "hold"),
        # keyboard label and the keyboard key's name (Del). Empty = hidden.
        # Appended 2026-12-11: nothing above moves.
        ("reset_hint_gamepad", ctypes.c_wchar * _BROWSER_RESET_LABEL),
        ("reset_hint_keyboard", ctypes.c_wchar * _BROWSER_RESET_LABEL),
        ("reset_key",          ctypes.c_wchar * _BROWSER_KEY_LABEL),
        # Under All, the flag before each row's name: the flag file's stem
        # (ISO code, "" = none) per menu_items[] slot, windowed identically
        # (set_menu_content writes both), and the folder holding the PNGs.
        # Appended 2026-12-11: nothing above moves.
        ("row_flag",           (ctypes.c_wchar * _BROWSER_ROW_FLAG) * _MAX_MENU_ITEMS),
        ("flag_dir",           ctypes.c_wchar * _MAX_IMG),
    ]


@dataclass
class StadiumBrowserState:
    """What set_stadium_browser() publishes for the F12 Stadiums list step."""
    search_text: str = ""
    placeholder: str = ""
    count_text: str = ""
    search_focused: bool = False
    chips: list = field(default_factory=list)   # [(label, flag path or "")], at most 8 used
    selected_slot: int = -1
    can_left: bool = False
    can_right: bool = False
    keyboard_visible: bool = False
    keyboard_focus: int = 0
    key_labels: list = field(default_factory=list)  # one per stadium_keyboard.KEYS entry
    strip_hints: tuple = ("", "")                   # previous / next country key names
    reset_hints: tuple = ("", "", "")               # gamepad label, keyboard label, key name
    flag_dir: str = ""                              # folder of the row flags (<iso>.png)


# F12 Dashboard tab (see set_dashboard and docs/overlay-dashboard.md). MUST match
# DashboardShared and its row structs in cgfs16_overlay.cpp. Python sends finished,
# localized text; the DLL only maps tone/badge_kind to CSS classes.
_DASH_TITLE = 32
_DASH_LABEL = 32
_DASH_VALUE = 64
_DASH_DETAIL = 128
_DASH_TIME = 8
_DASH_SECTIONS = 6       # match, state, active assets, plugins, activity, gamepads
_DASH_STATUS_ROWS = 6
_DASH_CARDS = 7          # card 0 = stadium
_DASH_PLUGINS = 32       # whole list, scrolled by the DLL (overflow-y: auto)
_DASH_FEED = 24          # activity history, newest first, scrolled the same way
_DASH_PADS = 4           # gamepad_bridge_runtime.SLOT_COUNT
_DASH_PAD_NOTES = 2      # HidHide, ViGEmBus
_DASH_MODULES = 24       # Modules panel ([Modules] of FSW/settings.ini, 20 today)
# F12 panel background opacity, percent (Dashboard "Overlay" settings; 0 in
# the block = never written -> the DLL keeps menu.rml's own #panel colour).
PANEL_OPACITY_MIN = 40
PANEL_OPACITY_MAX = 100
PANEL_OPACITY_DEFAULT = 85   # = menu.rml #panel background alpha D9
PANEL_OPACITY_STEP = 5

DASH_TONE_NORMAL = 0
DASH_TONE_OK = 1
DASH_TONE_WARN = 2
DASH_TONE_MUTED = 3
DASH_TONE_ACCENT = 4

DASH_BADGE_NONE = 0
DASH_BADGE_TEAM = 1
DASH_BADGE_TOURNAMENT = 2
DASH_BADGE_ROUND = 3
DASH_BADGE_KIT_MIXER = 4
DASH_BADGE_RANDOM = 5


class _DashStatusRowShared(ctypes.Structure):
    _fields_ = [
        ("label",         ctypes.c_wchar * _DASH_LABEL),
        ("value",         ctypes.c_wchar * _DASH_VALUE),
        ("tone",          ctypes.c_long),
        ("progress_x100", ctypes.c_long),   # -1 = no bar
    ]


class _DashCardShared(ctypes.Structure):
    _fields_ = [
        ("label",      ctypes.c_wchar * _DASH_LABEL),
        ("badge",      ctypes.c_wchar * _DASH_LABEL),
        ("value",      ctypes.c_wchar * _DASH_VALUE),
        ("detail",     ctypes.c_wchar * _DASH_DETAIL),
        ("icon",       ctypes.c_wchar * _DASH_LABEL),   # resources/rmlui/icons/<icon>.png
        ("badge_kind", ctypes.c_long),
        ("target_tab", ctypes.c_long),                  # -1 = not clickable
    ]


class _DashPluginShared(ctypes.Structure):
    _fields_ = [
        ("name",  ctypes.c_wchar * _DASH_VALUE),
        ("info",  ctypes.c_wchar * _DASH_VALUE),
        ("state", ctypes.c_wchar * _DASH_LABEL),
        ("tone",  ctypes.c_long),
    ]


class _DashFeedLineShared(ctypes.Structure):
    _fields_ = [
        ("time", ctypes.c_wchar * _DASH_TIME),
        ("text", ctypes.c_wchar * _DASH_DETAIL),
        ("tone", ctypes.c_long),
    ]


class _DashPadShared(ctypes.Structure):
    _fields_ = [
        ("slot",  ctypes.c_wchar * _DASH_TIME),
        ("name",  ctypes.c_wchar * _DASH_VALUE),
        ("info",  ctypes.c_wchar * _DASH_VALUE),
        ("state", ctypes.c_wchar * _DASH_VALUE),
        ("tone",  ctypes.c_long),   # DASH_TONE_MUTED = empty slot
    ]


class _DashNoteShared(ctypes.Structure):
    _fields_ = [
        ("text", ctypes.c_wchar * _DASH_LABEL),
        ("tone", ctypes.c_long),
    ]


class _DashModuleShared(ctypes.Structure):
    _fields_ = [
        ("label", ctypes.c_wchar * _DASH_LABEL),
        ("group", ctypes.c_wchar * _DASH_LABEL),   # category heading, only on a group's first row
        ("on",    ctypes.c_long),
    ]


class _DashboardShared(ctypes.Structure):
    _fields_ = [
        # Seqlock (set_dashboard): odd while Python writes, even when stable,
        # 0 = never written. The DLL copies the block only on an even seq that
        # is unchanged after the copy.
        ("seq",                ctypes.c_long),
        ("active",             ctypes.c_long),   # 0 = "no data" placeholder
        ("section_titles",     (ctypes.c_wchar * _DASH_TITLE) * _DASH_SECTIONS),
        ("header_status",      ctypes.c_wchar * _DASH_VALUE),
        ("header_status_tone", ctypes.c_long),
        ("header_detail",      ctypes.c_wchar * _DASH_VALUE),
        ("match_title",        ctypes.c_wchar * _DASH_DETAIL),
        ("home_name",          ctypes.c_wchar * _DASH_LABEL),
        ("away_name",          ctypes.c_wchar * _DASH_LABEL),
        ("match_footer_left",  ctypes.c_wchar * _DASH_VALUE),
        ("match_footer_right", ctypes.c_wchar * _DASH_VALUE),
        ("status_count",       ctypes.c_long),
        ("status",             _DashStatusRowShared * _DASH_STATUS_ROWS),
        ("card_count",         ctypes.c_long),
        ("cards",              _DashCardShared * _DASH_CARDS),
        ("stadium_preview_path", ctypes.c_wchar * _MAX_IMG),
        ("plugins_note",       ctypes.c_wchar * _DASH_VALUE),
        ("plugin_count",       ctypes.c_long),   # rows filled (<= _DASH_PLUGINS)
        ("plugin_total",       ctypes.c_long),   # real count; > plugin_count = "+N"
        ("plugins",            _DashPluginShared * _DASH_PLUGINS),
        ("plugins_empty",      ctypes.c_wchar * _DASH_DETAIL),
        ("feed_count",         ctypes.c_long),
        ("feed",               _DashFeedLineShared * _DASH_FEED),   # newest first
        ("pad_notes",          _DashNoteShared * _DASH_PAD_NOTES),
        ("pads",               _DashPadShared * _DASH_PADS),
        # Keyboard/gamepad focus, written on its own by set_dashboard_focus()
        # (NOT under the seqlock, so moving the highlight never waits for a
        # content rebuild): zone * 1000 + row, zones 0 cards / 1 plugins /
        # 2 activity; -1 = nothing focused.
        ("focus",              ctypes.c_long),
        # --- appended 2026-12-17: Modules panel + Overlay settings strip ---
        ("modules_title",      ctypes.c_wchar * _DASH_TITLE),
        ("settings_title",     ctypes.c_wchar * _DASH_TITLE),
        ("opt_open_label",     ctypes.c_wchar * _DASH_VALUE),   # "Always open on Dashboard"
        ("opt_opacity_label",  ctypes.c_wchar * _DASH_VALUE),   # "Panel opacity"
        ("opt_open_on",        ctypes.c_long),
        ("module_count",       ctypes.c_long),
        ("modules",            _DashModuleShared * _DASH_MODULES),
        # F12 panel background opacity in percent, written on its own by
        # set_panel_opacity() (NOT under the seqlock: it applies on every
        # tab, not only the Dashboard). 0 = never written.
        ("panel_opacity",      ctypes.c_long),
        # --- appended 2026-12-17: per-card thumbnail (the TV logo card shows
        # the installed logo); "" = none. Under the seqlock, from DashCard.thumb.
        ("card_thumbs",        (ctypes.c_wchar * _MAX_IMG) * _DASH_CARDS),
        # --- appended 2026-12-18: "Pause movie preview" settings row (the
        # movie card shows its still instead of playing). Under the seqlock.
        ("opt_pause_label",    ctypes.c_wchar * _DASH_VALUE),
        ("opt_pause_on",       ctypes.c_long),
    ]


@dataclass(frozen=True)
class DashStatusRow:
    label: str
    value: str
    tone: int = DASH_TONE_NORMAL
    progress_x100: int = -1


@dataclass(frozen=True)
class DashCard:
    label: str
    badge: str
    value: str
    detail: str = ""
    icon: str = ""
    badge_kind: int = DASH_BADGE_NONE
    target_tab: int = -1
    thumb: str = ""          # image path shown at the card's right (_DashboardShared.card_thumbs)


@dataclass(frozen=True)
class DashPlugin:
    name: str
    info: str
    state: str
    tone: int = DASH_TONE_NORMAL


@dataclass(frozen=True)
class DashFeedLine:
    time: str
    text: str
    tone: int = DASH_TONE_NORMAL


@dataclass(frozen=True)
class DashPad:
    slot: str
    name: str
    info: str
    state: str
    tone: int = DASH_TONE_NORMAL


@dataclass(frozen=True)
class DashNote:
    text: str
    tone: int = DASH_TONE_NORMAL


@dataclass(frozen=True)
class DashModule:
    label: str
    group: str = ""          # category heading; "" = same group as the row above
    on: bool = False


@dataclass(frozen=True)
class DashboardState:
    """What set_dashboard() publishes for the F12 Dashboard tab. Frozen with
    tuples so two states compare by value (unchanged = not rewritten)."""
    attached: bool = False
    section_titles: tuple = ()
    header_status: str = ""
    header_status_tone: int = DASH_TONE_NORMAL
    header_detail: str = ""
    match_title: str = ""
    home_name: str = ""
    away_name: str = ""
    footer_left: str = ""
    footer_right: str = ""
    status: tuple = ()          # DashStatusRow
    cards: tuple = ()           # DashCard, card 0 = stadium
    stadium_preview_path: str = ""
    plugins_note: str = ""
    plugins: tuple = ()         # DashPlugin
    plugin_total: int = 0
    plugins_empty: str = ""
    feed: tuple = ()            # DashFeedLine, newest first
    pad_notes: tuple = ()       # DashNote
    pads: tuple = ()            # DashPad
    modules_title: str = ""
    settings_title: str = ""
    opt_open_label: str = ""
    opt_opacity_label: str = ""
    opt_open_on: bool = False
    modules: tuple = ()         # DashModule
    opt_pause_label: str = ""
    opt_pause_on: bool = False


_DASH_NEVER = object()   # set_dashboard(): nothing written yet (None is a real state)


def _dash_text(value, limit: int) -> str:
    """Fit display text into a wchar[limit] (NUL included); a cut ends in '…'
    (RmlUi has no text-overflow: ellipsis)."""
    text = str(value or "")
    if len(text) <= limit - 1:
        return text
    return text[:limit - 2] + "…"


def _dash_path(value) -> str:
    """A path that does not fit is dropped, never cut into a wrong path."""
    text = str(value or "")
    return text if len(text) <= _MAX_IMG - 1 else ""


class _OverlayShared(ctypes.Structure):
    _fields_ = [
        ("visible",       ctypes.c_long),           # 0 = hide, 1 = show
        ("progress_x100", ctypes.c_long),           # progress * 100  (0–10000)
        ("stadium_name",  ctypes.c_wchar * _MAX_STR),
        ("detail_text",   ctypes.c_wchar * _MAX_STR),
        ("image_path",    ctypes.c_wchar * _MAX_IMG),  # abs path to preview image
        ("menu_visible",  ctypes.c_long),           # 0 = menu hidden, 1 = menu shown
        ("active_tab",    ctypes.c_long),           # overlay tab index
        ("last_input_event", ctypes.c_long),        # app-defined input event id
        ("reserved0",     ctypes.c_long),           # menu viewport width telemetry
            ("menu_item_count",     ctypes.c_long),    # 0..MAX_MENU_ITEMS valid items
            ("menu_selected_index", ctypes.c_long),    # highlighted row
            ("menu_scroll_offset",  ctypes.c_long),    # first visible row
            ("reserved1",           ctypes.c_long),    # menu viewport height telemetry
            ("dashboard_item_count", ctypes.c_long),
            ("reserved2",            ctypes.c_long),    # menu swapchain output hwnd telemetry
            ("dashboard_items",      (ctypes.c_wchar * _MAX_MENU_ITEM_LEN) * _MAX_DASH_ITEMS),
            ("menu_items",          (ctypes.c_wchar * _MAX_MENU_ITEM_LEN) * _MAX_MENU_ITEMS),
            # Virtual-scroll telemetry: written by Python, read by C++ for scrollbar.
            ("menu_total_count",    ctypes.c_long),    # real list size (may exceed MAX_MENU_ITEMS)
            ("menu_window_base",    ctypes.c_long),    # real index of menu_items[0]
            # Team crest image paths (PNG) for dashboard panel — written by Python
            ("home_crest_path",     ctypes.c_wchar * _MAX_IMG),
            ("away_crest_path",     ctypes.c_wchar * _MAX_IMG),
            # Wizard step header text shown above the item list (empty = hidden)
            ("list_header",         ctypes.c_wchar * _MAX_STR),
        # Toast notification stack — each slot is independently shown/hidden
        ("toasts",              _ToastEntry * _MAX_TOASTS),
        # Overrides DrawOverlay11's hardcoded "Loading Stadium" header line —
        # empty (the default) keeps that exact text, so existing stadium-
        # loading callers of show() need no changes.
        ("panel_title",          ctypes.c_wchar * _MAX_STR),
        # Absolute directory holding the bundled gamepad button icon PNGs
        # (a.png/b.png/dpad.png/lb.png/rb.png/rs.png) — written once after
        # injection so the gamepad hint bar can render real button glyphs.
        ("gamepad_icon_dir",     ctypes.c_wchar * _MAX_IMG),
        # Absolute directory holding the bundled keyboard key icon PNGs
        # (up.png/down.png/left.png/right.png/enter.png/esc.png/mouse.png) —
        # written once after injection so the keyboard hint bar can render
        # real key glyphs instead of text badges.
        ("keyboard_icon_dir",    ctypes.c_wchar * _MAX_IMG),
        # Absolute directory holding the loose .rml documents rendered by
        # cgfs16_rmlui.cpp (resources/rmlui/toast.rml, stadium_panel.rml) —
        # written once after injection so those documents can be edited on
        # disk without recompiling the DLL.
        ("rmlui_content_dir",    ctypes.c_wchar * _MAX_IMG),
        # DLL -> Python: item rows that fit in the RmlUi menu's list area at
        # the current viewport size, computed once per frame by
        # cgfs16_rmlui_menu.cpp's RmlMenu_Sync from its own RCSS-derived
        # layout — replaces the old DrawMenuOverlay11/_compute_d3d_menu_layout
        # duplication (see get_menu_metrics()).
        ("menu_visible_rows", ctypes.c_long),
        # Live mouse feed into the RmlUi Context — written every ~80ms from
        # _sync_d3d_menu_input (see set_rmlui_menu_mouse()), window-coordinate
        # space (0,0 = top-left client area), same space as the viewport
        # telemetry above. left_down is the raw continuous button state; the
        # DLL does its own down/up edge detection. Only acted on while the
        # menu is visible — zero effect on the game otherwise.
        ("rmlui_menu_mouse_x", ctypes.c_long),
        ("rmlui_menu_mouse_y", ctypes.c_long),
        ("rmlui_menu_mouse_left_down", ctypes.c_long),
        # DLL -> Python "last event wins" click/scroll signal — see
        # get_menu_event(). kind: 0=none, 1=tab_click, 2=item_click,
        # 3=scroll_to, 4=hero_activate, 5=close_click; index is a tab index /
        # absolute item index / absolute scroll target / unused(0) depending
        # on kind.
        # Written by cgfs16_rmlui_menu.cpp's
        # MenuEventListener in kind/index-then-seq order (seq last), so a
        # torn read here can only see a fully-old or fully-new event.
        ("menu_event_seq", ctypes.c_long),
        ("menu_event_kind", ctypes.c_long),
        ("menu_event_index", ctypes.c_long),
        # Phase 3 (visual redesign): per-item row thumbnail image paths,
        # parallel to menu_items[] and windowed identically (index i is the
        # same logical item in both arrays, same menu_window_base applies) —
        # only populated by Python while the active tab is Stadiums, left
        # blank otherwise. See set_menu_content()'s thumb_paths parameter.
        ("menu_item_thumb_paths", (ctypes.c_wchar * _MAX_IMG) * _MAX_MENU_ITEMS),
        # Which hint bar the DLL should show: 0 = keyboard/mouse, 1 = gamepad.
        # See set_input_mode().
        ("input_mode", ctypes.c_long),
        # 1 while _update_menu_content() is synchronously computing a new
        # item list (e.g. the Stadiums tab's filesystem scan) — see
        # set_menu_loading().
        ("menu_loading", ctypes.c_long),
        # Compact scoreboard widget (dashboard, right side, next to the team
        # crests) — "2 x 1" / "23:45", independent of dashboard_items[] (the
        # generic stat-line list) since these render as their own large text
        # beside the crests rather than one more line in that list. See
        # set_match_score_time().
        ("score_text",      ctypes.c_wchar * _MAX_STR),
        ("match_time_text", ctypes.c_wchar * _MAX_STR),
        # 1 while the keyboard/gamepad "activate" input (Enter / A) is
        # currently held — drives #hero-btn.hero-pressed's press-shrink in
        # menu.rml for those two input methods, which (unlike a real mouse
        # click) never touch RmlUi's own :active pseudo-class. See
        # set_menu_activate_down().
        ("menu_activate_down", ctypes.c_long),
        # Unused since 2026-12-11: were the Stadiums country "Filter" bubble
        # (hint flag, open flag, per-row checked flags, grid column count),
        # replaced by stadium_browser at the end. Kept so no later offset moves.
        ("reserved_filter_hint", ctypes.c_long),
        ("reserved_filter_open", ctypes.c_long),
        ("reserved_item_checked", ctypes.c_long * _MAX_MENU_ITEMS),
        ("reserved_filter_cols", ctypes.c_long),
        # Kit-cycling carousel notification (F7-F10) — a fully independent
        # panel/doc from the stadium-loading one above (own visible flag),
        # unlike the old approach of reusing show()/visible/image_path for
        # it, which meant a kit-cycle notification had to be skipped outright
        # whenever a stadium load happened to be in progress. See
        # show_kit_carousel()/kit_carousel.rml/SyncKitCarousel in
        # cgfs16_rmlui.cpp.
        ("kit_carousel_visible",       ctypes.c_long),
        ("kit_carousel_title",         ctypes.c_wchar * _MAX_STR),
        ("kit_carousel_detail",        ctypes.c_wchar * _MAX_STR),
        ("kit_carousel_hint",          ctypes.c_wchar * _MAX_STR),
        ("kit_carousel_image_prev",    ctypes.c_wchar * _MAX_IMG),
        ("kit_carousel_image_current", ctypes.c_wchar * _MAX_IMG),
        ("kit_carousel_image_next",    ctypes.c_wchar * _MAX_IMG),
        # "Last event wins" signal for a genuine F7-F10 cycle step (mirrors
        # menu_event_seq's shape) — bumped by show_kit_carousel() every call,
        # never touched by update_kit_carousel_images()'s background-prefetch
        # pop-ins, so cgfs16_rmlui.cpp can tell a real cycle (slide the
        # changed slots in `direction`) apart from a late thumbnail arriving
        # (crossfade only, no motion). Single-writer (Python only), so a
        # plain += is fine — no InterlockedIncrement needed on this side.
        ("kit_carousel_cycle_seq",  ctypes.c_long),
        ("kit_carousel_direction",  ctypes.c_long),  # -1 (prev) / +1 (next)
        # Manual stadium picker (multi-stadium assignments, random-selection
        # checkbox unchecked) — a fully independent panel/doc from the
        # stadium-loading modal and the kit carousel above (own visible
        # flag), same rationale as kit_carousel_visible: the passive stadium
        # panel may already be mid-flight (`visible`/`image_path`) at the
        # exact moment a *different* multi-stadium assignment needs the
        # player to choose one. See show_stadium_picker()/
        # stadium_picker.rml/SyncStadiumPicker in cgfs16_rmlui.cpp.
        ("stadium_picker_visible",     ctypes.c_long),
        ("stadium_picker_header",      ctypes.c_wchar * _MAX_STR),
        ("stadium_picker_item_count",  ctypes.c_long),
        ("stadium_picker_items",       (ctypes.c_wchar * _MAX_MENU_ITEM_LEN) * _MAX_STADIUM_PICKER_ITEMS),
        ("stadium_picker_thumbs",      (ctypes.c_wchar * _MAX_IMG) * _MAX_STADIUM_PICKER_ITEMS),
        # Python -> DLL: which row keyboard/gamepad navigation currently has
        # highlighted (drives the big preview panel) — mouse hover is handled
        # RmlUi-side once the pointer is over a row, same as the general menu.
        ("stadium_picker_selected_index", ctypes.c_long),
        # DLL -> Python "last event wins" signal, same shape as
        # menu_event_seq/kit_carousel_cycle_seq. kind: 0=none,
        # 1=item_click/confirm, 2=close. index is the candidate row index,
        # item_click only.
        ("stadium_picker_event_seq",   ctypes.c_long),
        ("stadium_picker_event_kind",  ctypes.c_long),
        ("stadium_picker_event_index", ctypes.c_long),
        # Python -> DLL: accumulated mouse-wheel notches for the picker's
        # scrollable #list (one WM_MOUSEWHEEL notch = +-1) -- see
        # add_stadium_picker_wheel_delta(). Read-and-reset once per frame by
        # cgfs16_rmlui.cpp and forwarded to Rml::Context::ProcessMouseWheel.
        # Single writer (this process), so a plain += is fine.
        ("stadium_picker_wheel_delta", ctypes.c_long),
        # Kits tab, Team Kits editor — see _KitEditorShared / set_kit_editor().
        # Kept as the last field so everything before it keeps its offset.
        ("kit_editor", _KitEditorShared),
        # Kit carousel: the stepped side's crest PNG (empty = none). Appended
        # after kit_editor (2026-12-08) so every earlier offset stays put —
        # MUST match OverlayShared::kit_carousel_crest in cgfs16_overlay.cpp.
        ("kit_carousel_crest", ctypes.c_wchar * _MAX_IMG),
        # F12 Stadiums search/country strip/on-screen keyboard — see
        # _StadiumBrowserShared / set_stadium_browser(). Appended after
        # kit_carousel_crest (2026-12-11) so every earlier offset stays put.
        ("stadium_browser", _StadiumBrowserShared),
        # F12 Dashboard tab — see _DashboardShared / set_dashboard(). Appended
        # after stadium_browser (2026-12-16) so every earlier offset stays put.
        ("dashboard", _DashboardShared),
    ]


# ─────────────────────────────────────────────────────────────────────────────
# Movies-tab live video preview — a SECOND, separate named mapping from
# OverlayShared above (MUST match OverlayVideoShared in cgfs16_overlay.cpp).
# One decoded frame (~690KB of raw BGRA) is far too large/frequent a payload
# to fold into OverlayShared's small string/scalar fields, so it gets its own
# dedicated mapping — only movie_preview_runtime.py ever touches this one.
# ─────────────────────────────────────────────────────────────────────────────
_VIDEO_SHMEM_NAME = "Local\\CGFS16_OverlayVideo_v1"
_VIDEO_W = 560   # must match OVERLAY_VIDEO_W in cgfs16_overlay.cpp/cgfs16_rmlui_menu.cpp
_VIDEO_H = 315   # must match OVERLAY_VIDEO_H in cgfs16_overlay.cpp/cgfs16_rmlui_menu.cpp
_VIDEO_FRAME_BYTES = _VIDEO_W * _VIDEO_H * 4  # BGRA, tightly packed, top-down


class _OverlayVideoShared(ctypes.Structure):
    _fields_ = [
        ("frame_seq", ctypes.c_long),  # 0 = no frame yet; bumped on every write_video_frame() call
        ("playing",   ctypes.c_long),  # 1 while a decode loop is actively feeding a movie
        # Absolute path to the bundled mute.png/unmute.png icon matching the
        # runtime's current mute state (see MoviePreviewRuntime.is_muted) —
        # resolved by Python (rmlui_icon_path()), same "Python resolves the
        # full path, C++ just binds it to an <img> src" convention image_path/
        # home_crest_path/away_crest_path already use. Empty = hide the icon.
        ("mute_icon_path", ctypes.c_wchar * _MAX_IMG),
        ("pixels",    ctypes.c_ubyte * _VIDEO_FRAME_BYTES),
    ]


# ─────────────────────────────────────────────────────────────────────────────
# Win32 constants & kernel32 setup
# ─────────────────────────────────────────────────────────────────────────────
_PROCESS_CREATE_THREAD    = 0x0002
_PROCESS_VM_OPERATION     = 0x0008
_PROCESS_VM_WRITE         = 0x0020
_PROCESS_VM_READ          = 0x0010
_PROCESS_QUERY_INFORMATION = 0x0400
_MEM_COMMIT               = 0x1000
_MEM_RESERVE              = 0x2000
_MEM_RELEASE              = 0x8000
_PAGE_READWRITE           = 0x04
_FILE_MAP_ALL_ACCESS      = 0xF001F
_INVALID_HANDLE_VALUE     = ctypes.c_void_p(-1).value


def _configure_kernel32() -> ctypes.WinDLL:
    k = ctypes.WinDLL("kernel32", use_last_error=True)

    HANDLE  = wintypes.HANDLE
    BOOL    = wintypes.BOOL
    DWORD   = wintypes.DWORD
    LPCWSTR = wintypes.LPCWSTR
    LPVOID  = ctypes.c_void_p
    SIZE_T  = ctypes.c_size_t

    k.OpenProcess.argtypes  = [DWORD, BOOL, DWORD]
    k.OpenProcess.restype   = HANDLE

    k.VirtualAllocEx.argtypes = [HANDLE, LPVOID, SIZE_T, DWORD, DWORD]
    k.VirtualAllocEx.restype  = LPVOID

    k.WriteProcessMemory.argtypes = [
        HANDLE, LPVOID, LPVOID, SIZE_T, ctypes.POINTER(SIZE_T)]
    k.WriteProcessMemory.restype  = BOOL

    k.VirtualFreeEx.argtypes  = [HANDLE, LPVOID, SIZE_T, DWORD]
    k.VirtualFreeEx.restype   = BOOL

    k.CreateRemoteThread.argtypes = [
        HANDLE, LPVOID, SIZE_T, LPVOID, LPVOID, DWORD, ctypes.POINTER(DWORD)]
    k.CreateRemoteThread.restype  = HANDLE

    k.WaitForSingleObject.argtypes = [HANDLE, DWORD]
    k.WaitForSingleObject.restype  = DWORD

    k.CloseHandle.argtypes  = [HANDLE]
    k.CloseHandle.restype   = BOOL

    k.GetModuleHandleW.argtypes = [LPCWSTR]
    k.GetModuleHandleW.restype  = wintypes.HMODULE

    k.GetProcAddress.argtypes = [wintypes.HMODULE, ctypes.c_char_p]
    k.GetProcAddress.restype  = LPVOID

    k.CreateFileMappingW.argtypes = [
        HANDLE, LPVOID, DWORD, DWORD, DWORD, LPCWSTR]
    k.CreateFileMappingW.restype  = HANDLE

    k.MapViewOfFile.argtypes = [HANDLE, DWORD, DWORD, DWORD, SIZE_T]
    k.MapViewOfFile.restype  = LPVOID

    k.UnmapViewOfFile.argtypes = [LPVOID]
    k.UnmapViewOfFile.restype  = BOOL

    return k


_k32 = _configure_kernel32()


# ─────────────────────────────────────────────────────────────────────────────
# D3DOverlayInjector
# ─────────────────────────────────────────────────────────────────────────────
class D3DOverlayInjector:
    """Injects cgfs16_overlay.dll into FIFA 16 and drives it via shared memory."""

    def __init__(self, dll_path: str | Path) -> None:
        self._dll_path     = str(Path(dll_path).resolve())
        self._hmap: int    = 0
        self._shared_ptr   = 0          # raw address returned by MapViewOfFile
        self._shared: _OverlayShared | None = None
        self._injected_pid = 0
        self._lock         = threading.Lock()
        self._ready        = False
        self._hmap_video: int = 0
        self._shared_video_ptr = 0
        self._shared_video: _OverlayVideoShared | None = None

        self._open_shared_memory()
        self._open_video_shared_memory()

    # ── Public ────────────────────────────────────────────────────────────────

    def is_ready(self) -> bool:
        """True if shared memory is mapped, the DLL exists, and the injector exe exists."""
        return (self._ready
                and os.path.isfile(self._dll_path)
                and self._find_inject_exe() is not None)

    def is_injected(self, pid: int = 0) -> bool:
        if pid:
            return self._injected_pid == pid
        return self._injected_pid != 0

    def inject(self, pid: int) -> bool:
        """Inject the DLL into *pid*.  Safe to call multiple times for the same pid."""
        if not self._ready:
            log.error("D3DOverlay: shared memory not ready")
            return False
        if not os.path.isfile(self._dll_path):
            log.error("D3DOverlay: DLL not found: %s", self._dll_path)
            return False
        with self._lock:
            if self._injected_pid == pid:
                return True
            ok = self._do_inject(pid)
            if ok:
                self._injected_pid = pid
            return ok

    def show(self, stadium_name: str, detail: str = "", progress: float = 0.0,
             image_path: str = "", panel_title: str = "") -> None:
        if not self._ready or self._shared is None:
            return
        self._shared.stadium_name  = stadium_name[:_MAX_STR - 1]
        self._shared.detail_text   = detail[:_MAX_STR - 1]
        self._shared.image_path    = image_path[:_MAX_IMG - 1]
        self._shared.panel_title   = panel_title[:_MAX_STR - 1]
        self._shared.progress_x100 = int(max(0.0, min(100.0, progress)) * 100)
        # Write visible LAST so the DLL sees consistent data
        self._shared.visible = 1

    def update(self, progress: float, detail: str = "") -> None:
        if not self._ready or self._shared is None:
            return
        if detail:
            self._shared.detail_text = detail[:_MAX_STR - 1]
        self._shared.progress_x100 = int(max(0.0, min(100.0, progress)) * 100)

    def hide(self) -> None:
        if self._shared is not None:
            self._shared.visible = 0

    def set_menu_state(self, visible: bool, active_tab: int) -> None:
        if not self._ready or self._shared is None:
            return
        self._shared.active_tab = max(0, int(active_tab))
        self._shared.menu_visible = 1 if visible else 0

    def push_menu_event(self, event_id: int) -> None:
        if not self._ready or self._shared is None:
            return
        self._shared.last_input_event = int(event_id)

    def set_menu_content(
        self,
        items: list,
        selected: int = 0,
        scroll: int = 0,
        thumb_paths: list | None = None,
        row_flags: list | None = None,
    ) -> None:
        """thumb_paths, if given, must be the same length/order as items —
        one row-thumbnail path per item (empty string = no thumbnail for
        that row). Only meaningful for the Stadiums tab today; pass None
        (the default) for every other tab so stale thumbnails don't linger
        in shared memory after switching tabs."""
        if not self._ready or self._shared is None:
            return
        count = min(len(items), _MAX_MENU_ITEMS)
        # Row flags (F12 Stadiums under All) ride with the items so the
        # window can never pair a row with another row's flag.
        flags = self._shared.stadium_browser.row_flag
        for i in range(_MAX_MENU_ITEMS):
            flag = str(row_flags[i]) if row_flags and i < count and i < len(row_flags) and row_flags[i] else ""
            flags[i].value = flag[:_BROWSER_ROW_FLAG - 1]
        for i in range(count):
            text = str(items[i])[:_MAX_MENU_ITEM_LEN - 1]
            self._shared.menu_items[i].value = text
            thumb = ""
            if thumb_paths and i < len(thumb_paths) and thumb_paths[i]:
                thumb = str(thumb_paths[i])[:_MAX_IMG - 1]
            self._shared.menu_item_thumb_paths[i].value = thumb
        for i in range(count, _MAX_MENU_ITEMS):
            self._shared.menu_items[i].value = ""
            self._shared.menu_item_thumb_paths[i].value = ""
        self._shared.menu_item_count = count
        if count <= 0:
            self._shared.menu_selected_index = 0
            self._shared.menu_scroll_offset = 0
            return
        max_selected = count - 1
        safe_selected = max(0, min(int(selected), max_selected))
        safe_scroll = max(0, min(int(scroll), safe_selected))
        self._shared.menu_selected_index = safe_selected
        self._shared.menu_scroll_offset = safe_scroll

    def set_stadium_browser(self, state: StadiumBrowserState | None) -> None:
        """F12 Stadiums list step: search field, country strip window and
        on-screen keyboard; None hides them. `active` is written last."""
        if not self._ready or self._shared is None:
            return
        block = self._shared.stadium_browser
        if state is None:
            block.active = 0
            return

        def text(value, limit: int) -> str:
            return str(value or "")[:limit - 1]

        block.search_text = text(state.search_text, _BROWSER_SEARCH)
        block.search_placeholder = text(state.placeholder, _BROWSER_SHORT)
        block.count_text = text(state.count_text, _BROWSER_SHORT)
        block.search_focused = 1 if state.search_focused else 0
        chips = list(state.chips or [])[:_MAX_COUNTRY_CHIPS]
        for slot in range(_MAX_COUNTRY_CHIPS):
            label, flag = chips[slot] if slot < len(chips) else ("", "")
            block.chip_label[slot].value = text(label, _BROWSER_CHIP_LABEL)
            block.chip_flag[slot].value = text(flag, _MAX_IMG)
        block.chip_count = len(chips)
        block.chip_selected_slot = int(state.selected_slot) if 0 <= state.selected_slot < len(chips) else -1
        block.strip_can_left = 1 if state.can_left else 0
        block.strip_can_right = 1 if state.can_right else 0
        labels = list(state.key_labels or [])
        for key in range(_OSK_KEYS):
            block.key_labels[key].value = text(labels[key] if key < len(labels) else "", _BROWSER_KEY_LABEL)
        hints = tuple(state.strip_hints or ("", "")) + ("", "")
        block.strip_hint_left = text(hints[0], _BROWSER_KEY_LABEL)
        block.strip_hint_right = text(hints[1], _BROWSER_KEY_LABEL)
        reset = tuple(state.reset_hints or ()) + ("", "", "")
        block.reset_hint_gamepad = text(reset[0], _BROWSER_RESET_LABEL)
        block.reset_hint_keyboard = text(reset[1], _BROWSER_RESET_LABEL)
        block.reset_key = text(reset[2], _BROWSER_KEY_LABEL)
        block.flag_dir = text(state.flag_dir, _MAX_IMG)
        block.keyboard_focus_key = max(0, min(int(state.keyboard_focus), _OSK_KEYS - 1))
        block.keyboard_visible = 1 if state.keyboard_visible else 0
        block.active = 1

    def set_dashboard(self, state: DashboardState | None) -> None:
        """F12 Dashboard tab (see _DashboardShared); None = no data. Written
        only when `state` differs from the last one, under the seqlock: seq
        odd while the fields change, even again once they are all written."""
        if not self._ready or self._shared is None:
            return
        if state == getattr(self, "_last_dashboard", _DASH_NEVER):
            return
        block = self._shared.dashboard
        block.seq += 1
        if state is None:
            block.active = 0
        else:
            self._write_dashboard(block, state)
            block.active = 1 if state.attached else 0
        block.seq += 1
        self._last_dashboard = state

    def set_dashboard_focus(self, code: int) -> None:
        """F12 Dashboard keyboard/gamepad focus (see _DashboardShared.focus):
        one aligned LONG, so a plain store is atomic for the DLL's reader."""
        if not self._ready or self._shared is None:
            return
        self._shared.dashboard.focus = int(code)

    def set_panel_opacity(self, percent: int) -> None:
        """F12 panel background opacity (see _DashboardShared.panel_opacity),
        clamped to PANEL_OPACITY_MIN..MAX. Compared with the block itself, so
        a freshly injected DLL (block zeroed) gets it on the next call."""
        if not self._ready or self._shared is None:
            return
        value = max(PANEL_OPACITY_MIN, min(int(percent), PANEL_OPACITY_MAX))
        if self._shared.dashboard.panel_opacity != value:
            self._shared.dashboard.panel_opacity = value

    @staticmethod
    def _write_dashboard(block, state: DashboardState) -> None:
        text = _dash_text
        titles = tuple(state.section_titles or ())
        for i in range(_DASH_SECTIONS):
            block.section_titles[i].value = text(titles[i] if i < len(titles) else "", _DASH_TITLE)
        block.header_status = text(state.header_status, _DASH_VALUE)
        block.header_status_tone = int(state.header_status_tone)
        block.header_detail = text(state.header_detail, _DASH_VALUE)
        block.match_title = text(state.match_title, _DASH_DETAIL)
        block.home_name = text(state.home_name, _DASH_LABEL)
        block.away_name = text(state.away_name, _DASH_LABEL)
        block.match_footer_left = text(state.footer_left, _DASH_VALUE)
        block.match_footer_right = text(state.footer_right, _DASH_VALUE)

        rows = tuple(state.status or ())[:_DASH_STATUS_ROWS]
        for i in range(_DASH_STATUS_ROWS):
            row = rows[i] if i < len(rows) else DashStatusRow("", "")
            dst = block.status[i]
            dst.label = text(row.label, _DASH_LABEL)
            dst.value = text(row.value, _DASH_VALUE)
            dst.tone = int(row.tone)
            dst.progress_x100 = max(-1, min(int(row.progress_x100), 10000))
        block.status_count = len(rows)

        cards = tuple(state.cards or ())[:_DASH_CARDS]
        for i in range(_DASH_CARDS):
            card = cards[i] if i < len(cards) else DashCard("", "", "")
            dst = block.cards[i]
            dst.label = text(card.label, _DASH_LABEL)
            dst.badge = text(card.badge, _DASH_LABEL)
            dst.value = text(card.value, _DASH_VALUE)
            dst.detail = text(card.detail, _DASH_DETAIL)
            dst.icon = text(card.icon, _DASH_LABEL)
            dst.badge_kind = int(card.badge_kind)
            dst.target_tab = int(card.target_tab)
            block.card_thumbs[i].value = _dash_path(card.thumb)
        block.card_count = len(cards)
        block.stadium_preview_path = _dash_path(state.stadium_preview_path)

        block.plugins_note = text(state.plugins_note, _DASH_VALUE)
        plugins = tuple(state.plugins or ())[:_DASH_PLUGINS]
        for i in range(_DASH_PLUGINS):
            plugin = plugins[i] if i < len(plugins) else DashPlugin("", "", "")
            dst = block.plugins[i]
            dst.name = text(plugin.name, _DASH_VALUE)
            dst.info = text(plugin.info, _DASH_VALUE)
            dst.state = text(plugin.state, _DASH_LABEL)
            dst.tone = int(plugin.tone)
        block.plugin_count = len(plugins)
        block.plugin_total = max(int(state.plugin_total), len(plugins))
        block.plugins_empty = text(state.plugins_empty, _DASH_DETAIL)

        feed = tuple(state.feed or ())[:_DASH_FEED]
        for i in range(_DASH_FEED):
            line = feed[i] if i < len(feed) else DashFeedLine("", "")
            dst = block.feed[i]
            dst.time = text(line.time, _DASH_TIME)
            dst.text = text(line.text, _DASH_DETAIL)
            dst.tone = int(line.tone)
        block.feed_count = len(feed)

        notes = tuple(state.pad_notes or ())[:_DASH_PAD_NOTES]
        for i in range(_DASH_PAD_NOTES):
            note = notes[i] if i < len(notes) else DashNote("")
            block.pad_notes[i].text = text(note.text, _DASH_LABEL)
            block.pad_notes[i].tone = int(note.tone)
        pads = tuple(state.pads or ())[:_DASH_PADS]
        for i in range(_DASH_PADS):
            pad = pads[i] if i < len(pads) else DashPad("", "", "", "")
            dst = block.pads[i]
            dst.slot = text(pad.slot, _DASH_TIME)
            dst.name = text(pad.name, _DASH_VALUE)
            dst.info = text(pad.info, _DASH_VALUE)
            dst.state = text(pad.state, _DASH_VALUE)
            dst.tone = int(pad.tone)

        block.modules_title = text(state.modules_title, _DASH_TITLE)
        block.settings_title = text(state.settings_title, _DASH_TITLE)
        block.opt_open_label = text(state.opt_open_label, _DASH_VALUE)
        block.opt_opacity_label = text(state.opt_opacity_label, _DASH_VALUE)
        block.opt_open_on = 1 if state.opt_open_on else 0
        block.opt_pause_label = text(state.opt_pause_label, _DASH_VALUE)
        block.opt_pause_on = 1 if state.opt_pause_on else 0
        modules = tuple(state.modules or ())[:_DASH_MODULES]
        for i in range(_DASH_MODULES):
            module = modules[i] if i < len(modules) else DashModule("")
            dst = block.modules[i]
            dst.label = text(module.label, _DASH_LABEL)
            dst.group = text(module.group, _DASH_LABEL)
            dst.on = 1 if module.on else 0
        block.module_count = len(modules)

    def set_kit_editor(self, state: dict | None) -> None:
        """Kits tab, Team Kits editor (see _KitEditorShared); None hides it.

        state: editable (bool), message (str, non-empty = no halves), save_label,
        row_names (6 str), sides (home, away dicts: badge, team_name, crest_path,
        layer_paths = 3 paths bottom to top, gk_path, row_values = 6 str,
        row_pending = 6 bools). `active` is written last, so the DLL never picks
        up a half-written first frame (later updates are eventually consistent,
        like every other field here)."""
        if not self._ready or self._shared is None:
            return
        editor = self._shared.kit_editor
        if state is None:
            editor.active = 0
            return

        def text(value, limit: int) -> str:
            return str(value or "")[:limit - 1]

        def item(values, index: int):
            return values[index] if values is not None and index < len(values) else None

        editor.editable = 1 if state.get("editable") else 0
        editor.message = text(state.get("message"), _MAX_STR)
        editor.save_label = text(state.get("save_label"), _KIT_EDITOR_LABEL)
        names = state.get("row_names")
        for row in range(_KIT_EDITOR_ROWS):
            editor.row_names[row].value = text(item(names, row), _KIT_EDITOR_LABEL)
        sides = state.get("sides") or ()
        for index in range(2):
            data = sides[index] if index < len(sides) else {}
            side = editor.sides[index]
            side.badge = text(data.get("badge"), _KIT_EDITOR_LABEL)
            side.team_name = text(data.get("team_name"), _KIT_EDITOR_TEXT)
            side.crest_path = text(data.get("crest_path"), _MAX_IMG)
            layers = data.get("layer_paths")
            for layer in range(_KIT_EDITOR_LAYERS):
                side.layer_paths[layer].value = text(item(layers, layer), _MAX_IMG)
            side.gk_path = text(data.get("gk_path"), _MAX_IMG)
            values, pending = data.get("row_values"), data.get("row_pending")
            for row in range(_KIT_EDITOR_ROWS):
                side.row_values[row].value = text(item(values, row), _KIT_EDITOR_TEXT)
                side.row_pending[row] = 1 if item(pending, row) else 0
        editor.active = 1

    def set_window_info(self, total_count: int, window_base: int) -> None:
        """Write virtual-scroll metadata so the C++ scrollbar reflects the real list size."""
        if not self._ready or self._shared is None:
            return
        self._shared.menu_total_count = int(total_count)
        self._shared.menu_window_base = int(window_base)

    def set_team_crests(self, home_path: str = "", away_path: str = "") -> None:
        """Write team crest PNG paths so the C++ dashboard panel can render them."""
        if not self._ready or self._shared is None:
            return
        self._shared.home_crest_path = home_path[:_MAX_IMG - 1]
        self._shared.away_crest_path = away_path[:_MAX_IMG - 1]

    def set_match_score_time(self, score_text: str = "", time_text: str = "") -> None:
        """Write the compact score ("2 x 1") and match clock ("23:45") text
        shown next to the crests in the dashboard's #dash-score widget —
        independent of set_dashboard_content()'s generic stat-line list."""
        if not self._ready or self._shared is None:
            return
        self._shared.score_text = score_text[:_MAX_STR - 1]
        self._shared.match_time_text = time_text[:_MAX_STR - 1]

    def set_preview_image(self, path: str) -> None:
        """Update the preview image path in shared memory without changing visible state."""
        if not self._ready or self._shared is None:
            return
        self._shared.image_path = (path or "")[:_MAX_IMG - 1]

    def write_video_frame(self, bgra: bytes) -> None:
        """Streams one decoded Movies-tab preview frame (see
        movie_preview_runtime.py) into the video shared-memory buffer for
        the D3D overlay to draw as a live D3D11 texture. `bgra` must be
        exactly _VIDEO_W*_VIDEO_H*4 bytes (BGRA, tightly packed, top-down);
        a mismatched length is silently ignored rather than raising, matching
        this module's existing tolerance for preview-path problems never
        interrupting the app."""
        if self._shared_video is None or len(bgra) != _VIDEO_FRAME_BYTES:
            return
        ctypes.memmove(self._shared_video.pixels, bgra, _VIDEO_FRAME_BYTES)
        self._shared_video.frame_seq = (self._shared_video.frame_seq + 1) & 0x7FFFFFFF

    def set_video_playing(self, playing: bool) -> None:
        """Tells the DLL whether to draw the video quad at all — see
        RmlOverlay_VideoPlaying() in cgfs16_overlay.cpp. False also hides
        whatever frame is currently in the buffer (the overlay falls back to
        the static movie.png placeholder instead)."""
        if self._shared_video is None:
            return
        self._shared_video.playing = 1 if playing else 0

    def set_video_mute_icon(self, path: str) -> None:
        """Absolute path to the mute.png/unmute.png icon matching the current
        mute state — see the #hero-mute-btn handling in
        cgfs16_rmlui_menu.cpp. Empty string hides the button entirely."""
        if self._shared_video is None:
            return
        self._shared_video.mute_icon_path = (path or "")[:_MAX_IMG - 1]

    def show_toast(self, title: str, body: str = "", style: int = 0, icon: str = "") -> int:
        """Occupy the first free slot. Returns slot index (0-3) or -1 if all full.

        `icon` names a file under resources/rmlui/icons/<icon>.png (e.g.
        "tv", "scoreboard", "movie", "goalpost") — leave empty to use the
        default app icon, or if the asset type has no dedicated icon.
        """
        if not self._ready or self._shared is None:
            return -1
        for i in range(_MAX_TOASTS):
            if self._shared.toasts[i].visible == 0:
                self._shared.toasts[i].title   = title[:_MAX_STR - 1]
                self._shared.toasts[i].body    = body[:_MAX_STR - 1]
                self._shared.toasts[i].style   = style
                self._shared.toasts[i].icon    = (icon or "")[:_MAX_ICON - 1]
                self._shared.toasts[i].visible = 1
                return i
        return -1

    def hide_toast(self, slot: int = -1) -> None:
        """Hide a specific slot (0-3) or all slots when slot=-1."""
        if self._shared is None:
            return
        if slot == -1:
            for i in range(_MAX_TOASTS):
                self._shared.toasts[i].visible = 0
                self._shared.toasts[i].style   = 0
        elif 0 <= slot < _MAX_TOASTS:
            self._shared.toasts[slot].visible = 0
            self._shared.toasts[slot].style   = 0

    def show_kit_carousel(self, title: str, detail: str, hint: str,
                          image_prev: str, image_current: str, image_next: str,
                          direction: int = 0, crest: str = "") -> None:
        """Show the kit-cycling carousel notification (F7-F10) — a dedicated
        panel/doc, independent of the stadium-loading show()/update()/hide()
        above, so the two never fight over one shared visible flag.

        `direction` (-1 = prev, +1 = next, 0 = no directional slide, e.g. the
        very first reveal) drives which way cgfs16_rmlui.cpp slides the
        changed slots in — see kit_carousel_cycle_seq's field comment.
        `crest`: the stepped side's crest PNG, drawn under the text (empty =
        none)."""
        if not self._ready or self._shared is None:
            return
        self._shared.kit_carousel_title         = title[:_MAX_STR - 1]
        self._shared.kit_carousel_detail        = detail[:_MAX_STR - 1]
        self._shared.kit_carousel_hint          = hint[:_MAX_STR - 1]
        self._shared.kit_carousel_image_prev    = (image_prev or "")[:_MAX_IMG - 1]
        self._shared.kit_carousel_image_current = (image_current or "")[:_MAX_IMG - 1]
        self._shared.kit_carousel_image_next    = (image_next or "")[:_MAX_IMG - 1]
        self._shared.kit_carousel_crest         = (crest or "")[:_MAX_IMG - 1]
        self._shared.kit_carousel_direction = int(direction)
        self._shared.kit_carousel_cycle_seq += 1
        # Write visible LAST so the DLL sees consistent data
        self._shared.kit_carousel_visible = 1

    def update_kit_carousel_images(self, image_prev: str, image_current: str, image_next: str) -> None:
        """Refresh the carousel's thumbnails in place (no re-trigger of the
        open animation) — used once a prefetched neighbor thumbnail finishes
        rendering in the background, after the panel is already showing."""
        if not self._ready or self._shared is None:
            return
        self._shared.kit_carousel_image_prev    = (image_prev or "")[:_MAX_IMG - 1]
        self._shared.kit_carousel_image_current = (image_current or "")[:_MAX_IMG - 1]
        self._shared.kit_carousel_image_next    = (image_next or "")[:_MAX_IMG - 1]

    def hide_kit_carousel(self) -> None:
        if self._shared is not None:
            self._shared.kit_carousel_visible = 0

    def show_stadium_picker(self, header: str, items: list, thumb_paths: list | None = None,
                             selected: int = 0) -> None:
        """Show the manual stadium-picker panel — a dedicated panel/doc,
        independent of the stadium-loading show()/update()/hide() above and
        of the kit carousel, so none of the three ever fight over one shared
        visible flag. `items`/`thumb_paths` are truncated to
        MAX_STADIUM_PICKER_ITEMS; `thumb_paths`, if given, must be the same
        length/order as `items` (empty string = no preview for that row)."""
        if not self._ready or self._shared is None:
            return
        count = min(len(items), _MAX_STADIUM_PICKER_ITEMS)
        for i in range(count):
            self._shared.stadium_picker_items[i].value = str(items[i])[:_MAX_MENU_ITEM_LEN - 1]
            thumb = ""
            if thumb_paths and i < len(thumb_paths) and thumb_paths[i]:
                thumb = str(thumb_paths[i])[:_MAX_IMG - 1]
            self._shared.stadium_picker_thumbs[i].value = thumb
        for i in range(count, _MAX_STADIUM_PICKER_ITEMS):
            self._shared.stadium_picker_items[i].value = ""
            self._shared.stadium_picker_thumbs[i].value = ""
        self._shared.stadium_picker_header = (header or "")[:_MAX_STR - 1]
        self._shared.stadium_picker_item_count = count
        self._shared.stadium_picker_selected_index = max(0, min(int(selected), max(0, count - 1)))
        # Write visible LAST so the DLL sees consistent data.
        self._shared.stadium_picker_visible = 1

    def set_stadium_picker_selection(self, index: int) -> None:
        """Update the keyboard/gamepad-highlighted row without re-sending the
        whole item list — see _sync_d3d_menu_input-style nav polling."""
        if not self._ready or self._shared is None:
            return
        count = int(self._shared.stadium_picker_item_count)
        if count <= 0:
            return
        self._shared.stadium_picker_selected_index = max(0, min(int(index), count - 1))

    def add_stadium_picker_wheel_delta(self, steps: int) -> None:
        """Accumulate mouse-wheel notches for the picker's scrollable #list --
        consumed (and reset to 0) once per frame by cgfs16_rmlui.cpp, which
        forwards it to RmlUi's Context::ProcessMouseWheel so the native
        overflow-y:auto scroll actually moves. Purely a view-scroll signal;
        never touches stadium_picker_selected_index."""
        if not self._ready or self._shared is None:
            return
        self._shared.stadium_picker_wheel_delta += int(steps)

    def hide_stadium_picker(self) -> None:
        if self._shared is not None:
            self._shared.stadium_picker_visible = 0

    def get_stadium_picker_event(self) -> tuple[int, int, int]:
        """Return (seq, kind, index) from the DLL's "last event wins" click
        signal for the stadium picker — see StadiumPickerEventListener in
        cgfs16_rmlui.cpp. kind: 0=none, 1=item_click/confirm, 2=close.
        Callers should compare seq against their own last-seen value and only
        act when it changed (a single slot, not a queue)."""
        if not self._ready or self._shared is None:
            return (0, 0, 0)
        return (int(self._shared.stadium_picker_event_seq), int(self._shared.stadium_picker_event_kind),
                int(self._shared.stadium_picker_event_index))

    def set_gamepad_icon_dir(self, path: str) -> None:
        """Write the bundled gamepad button-icon directory (call once after inject)."""
        if not self._ready or self._shared is None:
            return
        self._shared.gamepad_icon_dir = (path or "")[:_MAX_IMG - 1]

    def set_keyboard_icon_dir(self, path: str) -> None:
        """Write the bundled keyboard key-icon directory (call once after inject)."""
        if not self._ready or self._shared is None:
            return
        self._shared.keyboard_icon_dir = (path or "")[:_MAX_IMG - 1]

    def set_rmlui_content_dir(self, path: str) -> None:
        """Write the resources/rmlui/ directory holding the loose .rml documents
        (call once after inject)."""
        if not self._ready or self._shared is None:
            return
        self._shared.rmlui_content_dir = (path or "")[:_MAX_IMG - 1]

    def set_rmlui_menu_mouse(self, x: int, y: int, left_down: bool) -> None:
        """Live mouse feed for the RmlUi menu's Context — x/y in the
        same window-coordinate space as get_menu_metrics()' viewport telemetry
        (0,0 = top-left client area). left_down is the raw continuous button
        state, not a click edge — cgfs16_rmlui_menu.cpp does its own down/up
        edge detection. Only consumed while the menu is visible."""
        if not self._ready or self._shared is None:
            return
        self._shared.rmlui_menu_mouse_x = int(x)
        self._shared.rmlui_menu_mouse_y = int(y)
        self._shared.rmlui_menu_mouse_left_down = 1 if left_down else 0

    def set_input_mode(self, gamepad: bool) -> None:
        """Tell cgfs16_rmlui_menu.cpp which hint bar to show: gamepad=True
        shows the gamepad hint row, gamepad=False shows the keyboard/mouse
        one. Never both at once — see OverlayShared::input_mode."""
        if not self._ready or self._shared is None:
            return
        self._shared.input_mode = 1 if gamepad else 0

    def set_menu_activate_down(self, down: bool) -> None:
        """Tell cgfs16_rmlui_menu.cpp whether the keyboard/gamepad "activate"
        input (Enter / A) is currently held, so #hero-btn can show the same
        press-shrink feedback a real mouse click already gets for free from
        RmlUi's own :active pseudo-class. See OverlayShared::menu_activate_down."""
        if not self._ready or self._shared is None:
            return
        self._shared.menu_activate_down = 1 if down else 0

    def set_menu_loading(self, loading: bool) -> None:
        """Tell cgfs16_rmlui_menu.cpp to show a loading spinner in place of
        the item list — call with True immediately before a (synchronous)
        item-list scan that might take a moment (e.g. the Stadiums tab's
        discover_stadium_names()), and False right after. See
        OverlayShared::menu_loading."""
        if not self._ready or self._shared is None:
            return
        self._shared.menu_loading = 1 if loading else 0

    def set_list_header(self, text: str) -> None:
        """Set the wizard step header text shown above the menu item list (empty = hidden)."""
        if not self._ready or self._shared is None:
            return
        self._shared.list_header = (text or "")[:_MAX_STR - 1]

    def set_menu_selection(self, selected: int, scroll: int) -> None:
        if not self._ready or self._shared is None:
            return
        count = int(self._shared.menu_item_count)
        if count <= 0:
            self._shared.menu_selected_index = 0
            self._shared.menu_scroll_offset = 0
            return
        max_selected = count - 1
        safe_selected = max(0, min(int(selected), max_selected))
        safe_scroll = max(0, min(int(scroll), safe_selected))
        self._shared.menu_selected_index = safe_selected
        self._shared.menu_scroll_offset = safe_scroll

    def set_dashboard_content(self, items: list[str]) -> None:
        if not self._ready or self._shared is None:
            return
        count = min(len(items), _MAX_DASH_ITEMS)
        for i in range(count):
            text = str(items[i])[:_MAX_MENU_ITEM_LEN - 1]
            self._shared.dashboard_items[i].value = text
        for i in range(count, _MAX_DASH_ITEMS):
            self._shared.dashboard_items[i].value = ""
        self._shared.dashboard_item_count = count

    def get_menu_metrics(self) -> tuple[int, int, int, int]:
        """Return runtime menu telemetry as
        (output_hwnd, viewport_w, viewport_h, visible_rows). visible_rows is
        0 whenever cgfs16_rmlui_menu.cpp's RmlMenu_Sync hasn't run yet this
        session (neither the real F12 menu nor the F6 dev preview has ever
        opened) — callers should fall back to their own row estimate in
        that case."""
        if not self._ready or self._shared is None:
            return (0, 0, 0, 0)
        vw = int(self._shared.reserved0)
        vh = int(self._shared.reserved1)
        # Shared from x86 DLL as LONG; normalize into an unsigned handle value.
        hwnd = int(ctypes.c_uint32(int(self._shared.reserved2)).value)
        rows = int(self._shared.menu_visible_rows)
        if vw < 0:
            vw = 0
        if vh < 0:
            vh = 0
        if rows < 0:
            rows = 0
        return (hwnd, vw, vh, rows)

    def get_menu_event(self) -> tuple[int, int, int]:
        """Return (seq, kind, index) from the DLL's "last event wins"
        click/scroll signal — see MenuEventListener in cgfs16_rmlui_menu.cpp.
        kind: 0=none, 1=tab_click, 2=item_click, 3=scroll_to, 4=hero_activate,
        5=close_click, 6=filter_toggle, 7=filter_clear, 8=mute_toggle. Callers should compare seq against their own
        last-seen value and only act when it changed (a single slot, not a
        queue)."""
        if not self._ready or self._shared is None:
            return (0, 0, 0)
        return (int(self._shared.menu_event_seq), int(self._shared.menu_event_kind),
                int(self._shared.menu_event_index))

    def reset_injected(self) -> None:
        """Call when FIFA exits so we re-inject on the next launch."""
        with self._lock:
            self._injected_pid = 0

    def destroy(self) -> None:
        self.hide()
        if self._shared_ptr:
            try:
                _k32.UnmapViewOfFile(self._shared_ptr)
            except Exception:
                pass
            self._shared_ptr = 0
            self._shared     = None
        if self._hmap:
            try:
                _k32.CloseHandle(self._hmap)
            except Exception:
                pass
            self._hmap = 0
        if self._shared_video_ptr:
            try:
                _k32.UnmapViewOfFile(self._shared_video_ptr)
            except Exception:
                pass
            self._shared_video_ptr = 0
            self._shared_video     = None
        if self._hmap_video:
            try:
                _k32.CloseHandle(self._hmap_video)
            except Exception:
                pass
            self._hmap_video = 0
        self._ready = False

    # ── Private ───────────────────────────────────────────────────────────────

    def _open_video_shared_memory(self) -> None:
        hmap = _k32.CreateFileMappingW(
            _INVALID_HANDLE_VALUE, None, _PAGE_READWRITE,
            0, ctypes.sizeof(_OverlayVideoShared),
            _VIDEO_SHMEM_NAME)
        if not hmap:
            log.error("D3DOverlay: video CreateFileMappingW failed (err=%d)",
                      ctypes.get_last_error())
            return
        ptr = _k32.MapViewOfFile(
            hmap, _FILE_MAP_ALL_ACCESS, 0, 0,
            ctypes.sizeof(_OverlayVideoShared))
        if not ptr:
            log.error("D3DOverlay: video MapViewOfFile failed (err=%d)",
                      ctypes.get_last_error())
            _k32.CloseHandle(hmap)
            return
        self._hmap_video       = hmap
        self._shared_video_ptr = ptr
        self._shared_video     = _OverlayVideoShared.from_address(ptr)
        self._shared_video.frame_seq = 0
        self._shared_video.playing   = 0
        self._shared_video.mute_icon_path = ""

    def _open_shared_memory(self) -> None:
        hmap = _k32.CreateFileMappingW(
            _INVALID_HANDLE_VALUE, None, _PAGE_READWRITE,
            0, ctypes.sizeof(_OverlayShared),
            _SHMEM_NAME)
        if not hmap:
            log.error("D3DOverlay: CreateFileMappingW failed (err=%d)",
                      ctypes.get_last_error())
            return

        ptr = _k32.MapViewOfFile(
            hmap, _FILE_MAP_ALL_ACCESS, 0, 0,
            ctypes.sizeof(_OverlayShared))
        if not ptr:
            log.error("D3DOverlay: MapViewOfFile failed (err=%d)",
                      ctypes.get_last_error())
            _k32.CloseHandle(hmap)
            return

        self._hmap       = hmap
        self._shared_ptr = ptr
        self._shared     = _OverlayShared.from_address(ptr)
        # Reset to hidden on startup
        self._shared.visible          = 0
        self._shared.progress_x100    = 0
        self._shared.stadium_name     = ""
        self._shared.detail_text      = ""
        self._shared.image_path       = ""
        self._shared.menu_visible     = 0
        self._shared.active_tab       = 0
        self._shared.last_input_event = 0
        self._shared.reserved0        = 0
        self._shared.menu_item_count = 0
        self._shared.menu_selected_index = 0
        self._shared.menu_scroll_offset = 0
        self._shared.reserved1 = 0
        self._shared.dashboard_item_count = 0
        self._shared.reserved2 = 0
        for i in range(_MAX_DASH_ITEMS):
            self._shared.dashboard_items[i].value = ""
        for i in range(_MAX_MENU_ITEMS):
            self._shared.menu_items[i].value = ""
            self._shared.menu_item_thumb_paths[i].value = ""
        for i in range(_MAX_TOASTS):
            self._shared.toasts[i].visible = 0
            self._shared.toasts[i].title   = ""
            self._shared.toasts[i].body    = ""
            self._shared.toasts[i].icon    = ""
        self._shared.gamepad_icon_dir = ""
        self._shared.keyboard_icon_dir = ""
        self._shared.rmlui_content_dir = ""
        self._shared.menu_visible_rows = 0
        self._shared.rmlui_menu_mouse_x = 0
        self._shared.rmlui_menu_mouse_y = 0
        self._shared.rmlui_menu_mouse_left_down = 0
        self._shared.menu_event_seq = 0
        self._shared.menu_event_kind = 0
        self._shared.menu_event_index = 0
        self._shared.kit_carousel_visible = 0
        self._shared.kit_carousel_title = ""
        self._shared.kit_carousel_detail = ""
        self._shared.kit_carousel_hint = ""
        self._shared.kit_carousel_crest = ""
        self._shared.stadium_browser.active = 0
        self._shared.kit_carousel_image_prev = ""
        self._shared.kit_carousel_image_current = ""
        self._shared.kit_carousel_image_next = ""
        self._shared.kit_carousel_cycle_seq = 0
        self._shared.kit_carousel_direction = 0
        self._shared.stadium_picker_visible = 0
        self._shared.stadium_picker_header = ""
        self._shared.stadium_picker_item_count = 0
        for i in range(_MAX_STADIUM_PICKER_ITEMS):
            self._shared.stadium_picker_items[i].value = ""
            self._shared.stadium_picker_thumbs[i].value = ""
        self._shared.stadium_picker_selected_index = 0
        self._shared.stadium_picker_event_seq = 0
        self._shared.stadium_picker_event_kind = 0
        self._shared.stadium_picker_event_index = 0
        self._ready = True
        log.debug("D3DOverlay: shared memory opened at 0x%X, size=%d",
                  ptr, ctypes.sizeof(_OverlayShared))

    def _find_inject_exe(self) -> str | None:
        """Locate the x86 injector helper exe (next to DLL or in runtime/)."""
        dll_p = Path(self._dll_path)
        candidates = [
            dll_p.parent / "cgfs16_inject.exe",           # e.g. bin/
            dll_p.parent.parent / "runtime" / "cgfs16_inject.exe",
        ]
        for c in candidates:
            if c.exists():
                return str(c)
        return None

    def _do_inject(self, pid: int) -> bool:
        """Inject via the x86 cgfs16_inject.exe helper.

        FIFA 16 is a 32-bit process.  Our Python host is 64-bit, so any
        GetProcAddress(LoadLibraryW) we obtain here is a 64-bit address
        that is invalid inside the 32-bit target.  The x86 helper exe
        solves this: being 32-bit itself, it holds the correct 32-bit
        LoadLibraryW address for the WOW64 target.
        """
        import subprocess

        injector = self._find_inject_exe()
        if not injector:
            log.error("D3DOverlay: cgfs16_inject.exe not found "
                      "(run build.bat to compile it)")
            return False

        log.debug("D3DOverlay: running injector: %s %s %s",
                  injector, pid, self._dll_path)
        try:
            result = subprocess.run(
                [injector, str(pid), self._dll_path],
                capture_output=True,
                timeout=12,
                creationflags=subprocess.CREATE_NO_WINDOW,
            )
        except subprocess.TimeoutExpired:
            log.error("D3DOverlay: cgfs16_inject.exe timed out")
            return False
        except Exception as exc:
            log.error("D3DOverlay: failed to run injector: %s", exc)
            return False

        # The C exe writes narrow (ANSI) text to stderr/stdout even though
        # it uses fwprintf — on Windows pipes the CRT converts wide chars
        # to the ANSI codepage, so decode with 'mbcs' (system ANSI codepage).
        def _decode(b: bytes) -> str:
            for enc in ('mbcs', 'latin-1', 'utf-8'):
                try:
                    return b.decode(enc, errors='replace').strip()
                except Exception:
                    continue
            return repr(b)

        stdout = _decode(result.stdout)
        stderr = _decode(result.stderr)
        log.debug("D3DOverlay: inject helper stdout=%r stderr=%r rc=%d",
                  stdout, stderr, result.returncode)
        if result.returncode != 0:
            log.error("D3DOverlay: inject helper failed (rc=%d): %s",
                      result.returncode, stderr or stdout)
            return False

        log.info("D3DOverlay: DLL injected into pid %d (%s)", pid, stdout)
        return True
