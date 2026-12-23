/**
 * cgfs16_overlay.cpp  -  DXGI/D3D11 SwapChain::Present hook for FIFA 16
 *
 * FIFA 16 (FIFA Infinity mod) uses D3D11 + a dxgi.dll proxy.
 * We create a tiny D3D11 device+SwapChain to get the Present function address,
 * then install an inline (detour) hook on it.
 * The hook fires for every frame FIFA renders, regardless of which dxgi.dll proxy
 * is in use, because the proxy must call through to the real Present body.
 *
 * Overlay: D3D11 colored quads (VS/PS compiled at runtime).
 *   Text: GDI offscreen DIBSection -> D3D11 BGRA texture (no GetDC crash).
 *   Image: WIC -> D3D11 BGRA texture for stadium preview.
 */
#define WIN32_LEAN_AND_MEAN
#define NOMINMAX
#include <windows.h>
#include <objbase.h>     // CoInitializeEx, CoCreateInstance
#include <initguid.h>    // must precede wincodec.h to define GUIDs inline
#include <wincodec.h>    // WIC
#include <d3d11.h>
#include <dxgi.h>
#include <dxgi1_2.h>
#include <d3dcompiler.h>
#include <stdarg.h>
#include <stdio.h>
#include "cgfs16_dashboard_shared.h"
#include <string.h>
#include <stdint.h>
#include <algorithm>
#include <vector>
#include <tlhelp32.h>

#include "cgfs16_rmlui.h"
#include "ui_pipeline_state.h"
#include "present_chain.h"

#pragma comment(lib, "d3d11.lib")
#pragma comment(lib, "dxgi.lib")
#pragma comment(lib, "d3dcompiler.lib")
#pragma comment(lib, "user32.lib")
#pragma comment(lib, "gdi32.lib")
#pragma comment(lib, "ole32.lib")

// ---------------------------------------------------------------------------
// Shared memory (same layout as Python _OverlayShared)
// ---------------------------------------------------------------------------
#define SHMEM_NAME  L"Local\\CGFS16_Overlay_v2"
#define MAX_STR          256
#define MAX_IMG          512
#define MAX_MENU_ITEM_LEN 80
#define MAX_MENU_ITEMS    256
#define MAX_DASH_ITEMS    10
#define MAX_TOASTS        6
#define MAX_ICON          32
// Was 8 (one screenful, no scrolling) -- raised so a multi-stadium
// assignment is no longer artificially capped at what fit on screen at
// once now that SyncStadiumPicker's #list scrolls (native RmlUi
// overflow-y:auto + ScrollIntoView on keyboard/gamepad nav, wheel forwarded
// via stadium_picker_wheel_delta below). 64 is far beyond any realistic
// per-key stadium assignment; see settings_editor.py's MAX_ASSIGNED_STADIUMS,
// which must match.
#define MAX_STADIUM_PICKER_ITEMS 64

struct ToastEntry {
    volatile LONG visible;       // 0 = hidden, 1 = shown
    wchar_t title[MAX_STR];
    wchar_t body[MAX_STR];
    volatile LONG style;         // 0 = info (blue), 1 = warning (amber)
    // Lowercase key naming a file under resources/rmlui/icons/<icon>.png
    // ("tv", "scoreboard", "movie", "goalpost", ...) — empty (the default)
    // or a name with no matching file falls back to the app icon, see
    // ResolveToastIconPath in cgfs16_rmlui.cpp.
    wchar_t icon[MAX_ICON];
};

// Kits tab, Team Kits editor (PES-style two-kit screen) — one half per side
// of the match, written by Python's set_kit_editor() (d3d_injector.py, MUST
// match _KitEditorSide/_KitEditorShared there), drawn by cgfs16_rmlui_menu.cpp's
// SyncKitEditor. Which row has the cursor is NOT here: it is the menu's own
// menu_selected_index over the 12 rows Python still publishes as menu_items
// (side = index / KIT_EDITOR_ROWS, row = index % KIT_EDITOR_ROWS), so the
// list's keyboard/gamepad navigation drives the editor unchanged.
#define KIT_EDITOR_ROWS   6   // combination, kit, shirt, shorts, socks, goalkeeper
#define KIT_EDITOR_LAYERS 3   // socks, shorts, shirt — bottom to top
#define KIT_EDITOR_TEXT   96
#define KIT_EDITOR_LABEL  32

struct KitEditorSide {
    wchar_t badge[KIT_EDITOR_LABEL];          // "HOME" / "AWAY", localized
    wchar_t team_name[KIT_EDITOR_TEXT];
    wchar_t crest_path[MAX_IMG];              // "" = no crest
    // One transparent PNG per garment, all the size of the whole drawing, so
    // stacking them gives the kit (kit_classic_art.make_kit_layer); "" = not
    // drawn yet (Python renders them in the background).
    wchar_t layer_paths[KIT_EDITOR_LAYERS][MAX_IMG];
    wchar_t gk_path[MAX_IMG];                 // forced goalkeeper kit drawing, "" = automatic / not drawn yet
    wchar_t row_values[KIT_EDITOR_ROWS][KIT_EDITOR_TEXT];
    volatile LONG row_pending[KIT_EDITOR_ROWS]; // 1 = garment changed, not saved yet
};

// F12 Stadiums list step: search field, country strip and on-screen keyboard.
// MUST match _StadiumBrowserShared in d3d_injector.py (set_stadium_browser,
// `active` written last). Drawn by cgfs16_rmlui_menu.cpp's SyncStadiumBrowser.
#define MAX_COUNTRY_CHIPS   8
#define OSK_KEYS            42   // len(stadium_keyboard.KEYS); menu.rml key0..key41
#define BROWSER_SEARCH      96
#define BROWSER_SHORT       64
#define BROWSER_CHIP_LABEL  48
#define BROWSER_KEY_LABEL   16
#define BROWSER_RESET_LABEL 32
#define BROWSER_ROW_FLAG    8
struct StadiumBrowserShared {
    volatile LONG active;
    wchar_t search_text[BROWSER_SEARCH];
    wchar_t search_placeholder[BROWSER_SHORT];
    wchar_t count_text[BROWSER_SHORT];
    volatile LONG search_focused;
    volatile LONG chip_count;          // chips in this window (<= MAX_COUNTRY_CHIPS)
    volatile LONG chip_selected_slot;  // -1 = selected chip outside the window
    volatile LONG strip_can_left;
    volatile LONG strip_can_right;
    wchar_t chip_label[MAX_COUNTRY_CHIPS][BROWSER_CHIP_LABEL];
    wchar_t chip_flag[MAX_COUNTRY_CHIPS][MAX_IMG];   // abs PNG path or empty
    volatile LONG keyboard_visible;
    volatile LONG keyboard_focus_key;  // index into stadium_keyboard.KEYS
    wchar_t key_labels[OSK_KEYS][BROWSER_KEY_LABEL];
    // Keyboard names of the previous/next country keys (PgUp/PgDn), drawn
    // beside the strip in keyboard mode. Appended 2026-12-11 (was 10784).
    wchar_t strip_hint_left[BROWSER_KEY_LABEL];
    wchar_t strip_hint_right[BROWSER_KEY_LABEL];
    // "Reset filters" hint inside the search field (Y held / Delete), empty
    // while there is nothing to clear. Appended 2026-12-11 (was 10848).
    wchar_t reset_hint_gamepad[BROWSER_RESET_LABEL];
    wchar_t reset_hint_keyboard[BROWSER_RESET_LABEL];
    wchar_t reset_key[BROWSER_KEY_LABEL];
    // Under All, the flag before each row's name: flag file stem (ISO code,
    // "" = none) per menu_items[] slot, same window, plus the folder of the
    // PNGs. Appended 2026-12-11 (was 11008).
    wchar_t row_flag[MAX_MENU_ITEMS][BROWSER_ROW_FLAG];
    wchar_t flag_dir[MAX_IMG];
};

struct KitEditorShared {
    volatile LONG active;      // 1 = draw the editor instead of the Kits list; written LAST by Python
    volatile LONG editable;    // 0 = read only (no Rev Mod V1.3.5 player.lua): arrows/save dimmed
    wchar_t message[MAX_STR];  // non-empty = no halves, just this (no match / no FIFA folder)
    wchar_t save_label[KIT_EDITOR_LABEL];
    wchar_t row_names[KIT_EDITOR_ROWS][KIT_EDITOR_LABEL];
    KitEditorSide sides[2];    // home, away
};

struct OverlayShared {
    volatile LONG visible;
    volatile LONG progress_x100;
    wchar_t stadium_name[MAX_STR];
    wchar_t detail_text[MAX_STR];
    wchar_t image_path[MAX_IMG];  // path to stadium preview image (PNG/JPG/BMP)
    volatile LONG menu_visible;   // 0 = hidden, 1 = shown
    volatile LONG active_tab;     // controlled by Python app loop for now
    volatile LONG last_input_event;
    volatile LONG reserved0;      // menu viewport width  (runtime telemetry)
        volatile LONG menu_item_count;          // 0..MAX_MENU_ITEMS valid items
        volatile LONG menu_selected_index;      // highlighted row (0-based)
        volatile LONG menu_scroll_offset;       // first visible row
        volatile LONG reserved1;                // menu viewport height (runtime telemetry)
        volatile LONG dashboard_item_count;
        volatile LONG reserved2;                // swapchain output HWND (runtime telemetry)
        wchar_t dashboard_items[MAX_DASH_ITEMS][MAX_MENU_ITEM_LEN];
        wchar_t  menu_items[MAX_MENU_ITEMS][MAX_MENU_ITEM_LEN];
        // Virtual-scroll fields: written by Python, read by C++ for scrollbar.
        volatile LONG menu_total_count;   // real list size (may exceed MAX_MENU_ITEMS)
        volatile LONG menu_window_base;   // real index of menu_items[0]
    // Team crest image paths — written by Python, read by C++ for dashboard render
    wchar_t home_crest_path[MAX_IMG];  // PNG path for home team crest (empty = none)
    wchar_t away_crest_path[MAX_IMG];  // PNG path for away team crest (empty = none)
    wchar_t list_header[MAX_STR];      // wizard step header text shown above list (empty = hidden)
    // Toast notification stack — each slot is independently shown/hidden
    ToastEntry toasts[MAX_TOASTS];
    // Overrides the DrawOverlay11 panel's hardcoded "Loading Stadium" header
    // line — empty (the default) keeps that exact text, so every existing
    // stadium-loading caller needs no changes.
    wchar_t panel_title[MAX_STR];
    // Absolute directory containing the bundled gamepad button icon PNGs
    // (a.png/b.png/dpad.png/lb.png/rb.png/rs.png) — written once by Python
    // after injection, read by C++ to render the gamepad hint bar with real
    // button glyphs instead of text badges.
    wchar_t gamepad_icon_dir[MAX_IMG];
    // Absolute directory containing the bundled keyboard key icon PNGs
    // (up.png/down.png/left.png/right.png/enter.png/esc.png/mouse.png) —
    // written once by Python after injection, read by C++ to render the
    // keyboard hint bar with real key glyphs instead of text badges.
    wchar_t keyboard_icon_dir[MAX_IMG];
    // Absolute directory containing the loose .rml/.rcss documents for the
    // RmlUi-rendered screens (resources/rmlui/ — toast.rml, stadium_panel.rml)
    // — written once by Python after injection, read by cgfs16_rmlui.cpp so
    // those documents can be edited on disk without recompiling this DLL.
    wchar_t rmlui_content_dir[MAX_IMG];
    // DLL -> Python: how many item rows fit in the RmlUi menu's list area at
    // the current viewport size, computed once per frame by
    // cgfs16_rmlui_menu.cpp's RmlMenu_Sync from its own RCSS-derived layout
    // (replaces the old hand-rolled DrawMenuOverlay11/Python
    // _compute_d3d_menu_layout duplication — see CLAUDE.md's Phase 2
    // migration notes).
    volatile LONG menu_visible_rows;
    // Live mouse feed into the RmlUi Context. Written every ~80ms from
    // _sync_d3d_menu_input (same cadence as every other input source in this
    // codebase today), in the same window-coordinate space (0,0 = top-left
    // client area) as menu_visible_rows' viewport telemetry above. left_down
    // is the RAW continuous button state, not an edge/click event — the DLL
    // does its own down/up edge detection each Present call, since Present
    // fires far more often than this field is updated.
    volatile LONG rmlui_menu_mouse_x;
    volatile LONG rmlui_menu_mouse_y;
    volatile LONG rmlui_menu_mouse_left_down;
    // DLL -> Python "last event wins" click/scroll signal, written by
    // cgfs16_rmlui_menu.cpp's MenuEventListener (Click on tabs/rows/
    // scrollbar-track, Drag on the scrollbar thumb) and polled once per
    // ~80ms tick in Python (_handle_rmlui_menu_event). A single slot, not a
    // queue: safe because every payload (a tab index, absolute item index,
    // or absolute scroll target) is fully self-contained, so only the latest
    // matters. Written in kind/index-then-seq order (seq last, via
    // InterlockedIncrement) so a torn read either sees the old or the new
    // event, never a mix — same "write the flag last" principle as `visible`
    // for the stadium-loading panel (see CLAUDE.md), just DLL->Python here.
    volatile LONG menu_event_seq;    // increments on every event; 0 = none yet
    volatile LONG menu_event_kind;   // 0=none, 1=tab_click, 2=item_click, 3=scroll_to, 4=hero_activate, 5=close_click
    volatile LONG menu_event_index;  // tab index / absolute item index / absolute scroll target
    // Phase 3 (visual redesign): per-item row thumbnail image paths, parallel
    // to menu_items[] and windowed identically (same index i belongs to the
    // same logical item, same windowBase applies) — written by Python only
    // when the active tab is Stadiums, left blank (and ignored) otherwise.
    // Unlike image_path (one path, for the currently-selected item's big
    // hero preview), this can have many entries alive on screen at once as
    // the list scrolls, so cgfs16_rmlui_menu.cpp caches these behind a small
    // bounded LRU texture cache rather than the single-slot reload-on-change
    // pattern image_path/home_crest_path/away_crest_path use.
    wchar_t menu_item_thumb_paths[MAX_MENU_ITEMS][MAX_IMG];
    // Which hint bar cgfs16_rmlui_menu.cpp should show: 0 = keyboard/mouse,
    // 1 = gamepad. Written every ~80ms by Python's _sync_d3d_menu_input from
    // whichever device produced input most recently (button/key down or
    // meaningful analog stick movement, mouse move/click) — never both hint
    // rows are shown at once. Defaults to 0 (keyboard/mouse) until the first
    // input is observed.
    volatile LONG input_mode;
    // 1 while Python's _update_menu_content() is (synchronously) computing a
    // new item list for the wizard/tab it just navigated to — e.g. the
    // Stadiums tab's discover_stadium_names() filesystem scan, which can
    // take a moment. Set immediately before that work starts and cleared
    // right after, so cgfs16_rmlui_menu.cpp can show a loading spinner in
    // place of the (stale, about-to-be-replaced) row list for exactly that
    // window — rendering keeps running on FIFA's own Present thread the
    // whole time even though Python's main thread is blocked doing the scan,
    // which is what makes the spinner actually animate instead of freezing.
    volatile LONG menu_loading;
    // Compact scoreboard widget (dashboard, right side, next to the team
    // crests) — "2 x 1" / "23:45", independent of dashboard_items[] (the
    // generic stat-line list) since these render as their own large text
    // beside the crests rather than one more line in that list. Written by
    // Python's set_match_score_time(), read via RmlOverlay_ScoreText()/
    // RmlOverlay_MatchTimeText() below.
    wchar_t score_text[MAX_STR];
    wchar_t match_time_text[MAX_STR];
    // 1 while the keyboard/gamepad "activate" input (Enter / A) is
    // currently held — drives #hero-btn.hero-pressed's press-shrink in
    // menu.rml for those two input methods, which (unlike a real mouse
    // click) never touch RmlUi's own :active pseudo-class. Written by
    // Python's set_menu_activate_down(), read via
    // RmlOverlay_MenuActivateDown() below.
    volatile LONG menu_activate_down;
    // Retired with the Stadiums filter bubble (replaced by
    // StadiumBrowserShared at the end of this struct). Kept, unused, so no
    // later field moves — d3d_injector.py has the same reserved_* names.
    volatile LONG reserved_filter_hint;
    volatile LONG reserved_filter_open;
    volatile LONG reserved_item_checked[MAX_MENU_ITEMS];
    volatile LONG reserved_filter_cols;
    // Kit-cycling carousel notification (F7-F10) — a fully independent
    // panel/doc from the stadium-loading one above (own visible flag), unlike
    // the old approach of reusing `visible`/`image_path`/etc. for it, which
    // meant a kit-cycle notification had to be skipped outright whenever a
    // stadium load happened to be in progress. See kit_carousel.rml /
    // SyncKitCarousel in cgfs16_rmlui.cpp.
    volatile LONG kit_carousel_visible;
    wchar_t kit_carousel_title[MAX_STR];   // e.g. "Home: Real Madrid"
    wchar_t kit_carousel_detail[MAX_STR];  // e.g. "Kit: 42" / "Default kit"
    wchar_t kit_carousel_hint[MAX_STR];    // localized control legend
    wchar_t kit_carousel_image_prev[MAX_IMG];
    wchar_t kit_carousel_image_current[MAX_IMG];
    wchar_t kit_carousel_image_next[MAX_IMG];
    // "Last event wins" signal for a genuine F7-F10 cycle step (same shape as
    // menu_event_seq above) — incremented by show_kit_carousel() every time,
    // never touched by update_kit_carousel_images()'s background-prefetch
    // pop-ins. SyncKitCarousel diffs this against the last seq it saw to
    // decide whether THIS frame's slot content changes should slide in
    // (a real cycle, direction -1/+1) or just crossfade in place (a
    // prefetched thumbnail arriving late).
    volatile LONG kit_carousel_cycle_seq;
    volatile LONG kit_carousel_direction;
    // Manual stadium picker (multi-stadium assignments, random-selection
    // checkbox unchecked) — a fully independent panel/doc from the
    // stadium-loading modal and the kit carousel above (own visible flag),
    // same rationale as kit_carousel_visible: the passive stadium panel may
    // already be mid-flight (`visible`/`image_path`) at the exact moment a
    // *different* multi-stadium assignment needs the player to choose one.
    // See show_stadium_picker()/stadium_picker.rml/SyncStadiumPicker in
    // cgfs16_rmlui.cpp. MUST match _MAX_STADIUM_PICKER_ITEMS in
    // d3d_injector.py.
    volatile LONG stadium_picker_visible;
    wchar_t stadium_picker_header[MAX_STR];
    volatile LONG stadium_picker_item_count;
    wchar_t stadium_picker_items[MAX_STADIUM_PICKER_ITEMS][MAX_MENU_ITEM_LEN];
    wchar_t stadium_picker_thumbs[MAX_STADIUM_PICKER_ITEMS][MAX_IMG];
    // Python -> DLL: which row keyboard/gamepad navigation currently has
    // highlighted (drives the big preview panel) — mouse hover is handled
    // RmlUi-side once the pointer is over a row, same as the general menu.
    volatile LONG stadium_picker_selected_index;
    // DLL -> Python "last event wins" signal, same shape as
    // menu_event_seq/kit_carousel_cycle_seq. kind: 0=none,
    // 1=item_click/confirm, 2=close. index is the candidate row index,
    // item_click only.
    volatile LONG stadium_picker_event_seq;
    volatile LONG stadium_picker_event_kind;
    volatile LONG stadium_picker_event_index;
    // Python -> DLL: mouse-wheel notches accumulated since this field was
    // last consumed (positive/negative, one WM_MOUSEWHEEL notch = +-1) --
    // see add_stadium_picker_wheel_delta() in d3d_injector.py. Read-and-reset
    // once per frame by RmlOverlay_StadiumPickerConsumeWheelDelta() and
    // forwarded to Rml::Context::ProcessMouseWheel so #list's native
    // overflow-y:auto scroll actually moves under the cursor -- single
    // writer (Python, plain +=), so no InterlockedIncrement is needed on
    // that side, same reasoning as kit_carousel_cycle_seq above.
    volatile LONG stadium_picker_wheel_delta;
    // Kits tab, Team Kits editor — see KitEditorShared above. Kept as the
    // last field so the layout of everything before it is untouched.
    KitEditorShared kit_editor;
    // Kit carousel: abs path to the stepped side's crest PNG (empty = no
    // crest). Appended after kit_editor (2026-12-08) so every earlier offset
    // stays put; set by show_kit_carousel() before it bumps the cycle seq.
    wchar_t kit_carousel_crest[MAX_IMG];
    // F12 Stadiums search/country strip/on-screen keyboard — see
    // StadiumBrowserShared. Appended after kit_carousel_crest (2026-12-11) so
    // every earlier offset stays put.
    StadiumBrowserShared stadium_browser;
    // F12 Dashboard tab — see cgfs16_dashboard_shared.h (a shared type, read
    // whole through RmlOverlay_DashboardSnapshot's seqlock). Appended after
    // stadium_browser (2026-12-17) so every earlier offset stays put.
    DashboardShared dashboard;
};
#ifdef CGFS16_LAYOUT_CHECK
// Same numbers ctypes gives (tests/test_overlay_shared_layout.py,
// tests/test_overlay_dashboard_shared.py).
static_assert(offsetof(OverlayShared, kit_editor) == 402564, "kit_editor moved");
static_assert(offsetof(OverlayShared, kit_carousel_crest) == 416636, "kit_carousel_crest moved");
static_assert(offsetof(OverlayShared, stadium_browser) == 417660, "stadium_browser offset");
static_assert(sizeof(StadiumBrowserShared) == 16128, "StadiumBrowserShared size");
static_assert(offsetof(OverlayShared, dashboard) == 433788, "dashboard offset");
static_assert(sizeof(OverlayShared) == 471408, "OverlayShared size");
static_assert(sizeof(DashboardShared) == 37620, "DashboardShared size");
static_assert(sizeof(DashStatusRow) == 200 && sizeof(DashCard) == 584 && sizeof(DashPlugin) == 324 &&
              sizeof(DashFeedLine) == 276 && sizeof(DashPad) == 404 && sizeof(DashNote) == 68 &&
              sizeof(DashModule) == 132,
              "dashboard row sizes");
static_assert(offsetof(DashboardShared, status) == 1296 && offsetof(DashboardShared, cards) == 2500 &&
              offsetof(DashboardShared, stadium_preview_path) == 6588 &&
              offsetof(DashboardShared, plugins) == 7748 && offsetof(DashboardShared, feed) == 18376 &&
              offsetof(DashboardShared, pad_notes) == 25000 && offsetof(DashboardShared, pads) == 25136 &&
              offsetof(DashboardShared, focus) == 26752,
              "dashboard field offsets");
static_assert(offsetof(DashboardShared, modules_title) == 26756 &&
              offsetof(DashboardShared, opt_open_on) == 27140 &&
              offsetof(DashboardShared, modules) == 27148 &&
              offsetof(DashboardShared, panel_opacity) == 30316,
              "dashboard modules/settings offsets");
static_assert(offsetof(DashboardShared, card_thumbs) == 30320, "dashboard card_thumbs offset");
static_assert(offsetof(DashboardShared, opt_pause_label) == 37488 &&
              offsetof(DashboardShared, opt_pause_on) == 37616, "dashboard opt_pause offsets");
#endif

static HANDLE        g_hMap  = NULL;
static OverlayShared *g_data = NULL;

// ---------------------------------------------------------------------------
// Movies-tab live video preview — a SECOND, separate named mapping from
// OverlayShared above (MUST match _OverlayVideoShared in d3d_injector.py).
// One decoded frame (~690KB of raw BGRA) is far too large/frequent a payload
// to fold into OverlayShared's small string/scalar fields — this buffer is
// only ever touched by movie_preview_runtime.py (writer) and
// cgfs16_rmlui.cpp's EnsureVideoTexture/UpdateVideoTexture (reader, drawn as
// a manually-updated D3D11 texture — RmlUi's own LoadTexture/GenerateTexture
// only ever produce a texture ONCE per source, unsuitable for a frame that
// changes ~15-30x/second; see cgfs16_rmlui.cpp's header comment on
// EnsureVideoTexture for the full reasoning).
// ---------------------------------------------------------------------------
#define VIDEO_SHMEM_NAME  L"Local\\CGFS16_OverlayVideo_v1"
#define OVERLAY_VIDEO_W   560
#define OVERLAY_VIDEO_H   315

struct OverlayVideoShared {
    volatile LONG frame_seq;  // 0 = no frame written yet; bumped by Python on every write_video_frame() call
    volatile LONG playing;    // 1 while Python's decode loop is actively feeding the currently-selected movie
    // Absolute path to the bundled mute.png/unmute.png icon matching the
    // current mute state — resolved by Python (rmlui_icon_path()), same
    // "Python resolves the full path, C++ just binds it to an <img> src"
    // convention image_path/home_crest_path/away_crest_path already use
    // (OverlayShared, above). Empty = hide #hero-mute-btn's icon.
    wchar_t mute_icon_path[MAX_IMG];
    unsigned char pixels[OVERLAY_VIDEO_W * OVERLAY_VIDEO_H * 4];  // BGRA, tightly packed, top-down
};

static HANDLE             g_hVideoMap  = NULL;
static OverlayVideoShared *g_videoData = NULL;

bool RmlOverlay_VideoPlaying() {
    return g_videoData && InterlockedCompareExchange(&g_videoData->playing, 0, 0) != 0;
}
const wchar_t *RmlOverlay_VideoMuteIconPath() { return g_videoData ? g_videoData->mute_icon_path : L""; }
long RmlOverlay_VideoFrameSeq() {
    return g_videoData ? InterlockedCompareExchange(&g_videoData->frame_seq, 0, 0) : 0;
}
const unsigned char *RmlOverlay_VideoPixels() {
    return g_videoData ? g_videoData->pixels : nullptr;
}

// ---------------------------------------------------------------------------
// Narrow accessors into OverlayShared for cgfs16_rmlui.cpp (the toast +
// stadium-loading-panel RmlUi renderer, Phase 1 of the migration) — kept as
// plain scalar/pointer getters rather than sharing OverlayShared's full type
// across the translation-unit boundary, so that file never has to duplicate
// (and risk drifting out of sync with) this struct's layout.
// ---------------------------------------------------------------------------
bool RmlOverlay_ToastVisible(int slot) {
    return g_data && slot >= 0 && slot < MAX_TOASTS &&
           InterlockedCompareExchange(&g_data->toasts[slot].visible, 0, 0) != 0;
}
bool RmlOverlay_ToastWarning(int slot) {
    return g_data && slot >= 0 && slot < MAX_TOASTS &&
           InterlockedCompareExchange(&g_data->toasts[slot].style, 0, 0) != 0;
}
const wchar_t *RmlOverlay_ToastTitle(int slot) {
    return (g_data && slot >= 0 && slot < MAX_TOASTS) ? g_data->toasts[slot].title : L"";
}
const wchar_t *RmlOverlay_ToastBody(int slot) {
    return (g_data && slot >= 0 && slot < MAX_TOASTS) ? g_data->toasts[slot].body : L"";
}
const wchar_t *RmlOverlay_ToastIcon(int slot) {
    return (g_data && slot >= 0 && slot < MAX_TOASTS) ? g_data->toasts[slot].icon : L"";
}
bool RmlOverlay_StadiumPanelVisible() {
    return g_data && InterlockedCompareExchange(&g_data->visible, 0, 0) != 0;
}
int RmlOverlay_ProgressX100() {
    return g_data ? (int)InterlockedCompareExchange(&g_data->progress_x100, 0, 0) : 0;
}
const wchar_t *RmlOverlay_StadiumName() { return g_data ? g_data->stadium_name : L""; }
const wchar_t *RmlOverlay_DetailText()  { return g_data ? g_data->detail_text  : L""; }
const wchar_t *RmlOverlay_ImagePath()   { return g_data ? g_data->image_path   : L""; }
const wchar_t *RmlOverlay_PanelTitle()  { return g_data ? g_data->panel_title  : L""; }
const wchar_t *RmlOverlay_ContentDir()  { return g_data ? g_data->rmlui_content_dir : L""; }
bool RmlOverlay_KitCarouselVisible() {
    return g_data && InterlockedCompareExchange(&g_data->kit_carousel_visible, 0, 0) != 0;
}
const wchar_t *RmlOverlay_KitCarouselTitle()   { return g_data ? g_data->kit_carousel_title   : L""; }
const wchar_t *RmlOverlay_KitCarouselDetail()  { return g_data ? g_data->kit_carousel_detail  : L""; }
const wchar_t *RmlOverlay_KitCarouselHint()    { return g_data ? g_data->kit_carousel_hint    : L""; }
const wchar_t *RmlOverlay_KitCarouselImagePrev()    { return g_data ? g_data->kit_carousel_image_prev    : L""; }
const wchar_t *RmlOverlay_KitCarouselImageCurrent() { return g_data ? g_data->kit_carousel_image_current : L""; }
const wchar_t *RmlOverlay_KitCarouselImageNext()    { return g_data ? g_data->kit_carousel_image_next    : L""; }
const wchar_t *RmlOverlay_KitCarouselCrest()        { return g_data ? g_data->kit_carousel_crest         : L""; }
int RmlOverlay_KitCarouselCycleSeq() {
    return g_data ? (int)InterlockedCompareExchange(&g_data->kit_carousel_cycle_seq, 0, 0) : 0;
}
int RmlOverlay_KitCarouselDirection() {
    return g_data ? (int)InterlockedCompareExchange(&g_data->kit_carousel_direction, 0, 0) : 0;
}
bool RmlOverlay_StadiumPickerVisible() {
    return g_data && InterlockedCompareExchange(&g_data->stadium_picker_visible, 0, 0) != 0;
}
const wchar_t *RmlOverlay_StadiumPickerHeader() { return g_data ? g_data->stadium_picker_header : L""; }
int RmlOverlay_StadiumPickerItemCount() {
    return g_data ? (int)InterlockedCompareExchange(&g_data->stadium_picker_item_count, 0, 0) : 0;
}
const wchar_t *RmlOverlay_StadiumPickerItemText(int index) {
    return (g_data && index >= 0 && index < MAX_STADIUM_PICKER_ITEMS) ? g_data->stadium_picker_items[index] : L"";
}
const wchar_t *RmlOverlay_StadiumPickerItemThumbPath(int index) {
    return (g_data && index >= 0 && index < MAX_STADIUM_PICKER_ITEMS) ? g_data->stadium_picker_thumbs[index] : L"";
}
LONG RmlOverlay_StadiumPickerSelectedIndex() {
    return g_data ? InterlockedCompareExchange(&g_data->stadium_picker_selected_index, 0, 0) : 0;
}
// Writer for the stadium picker's own "last event wins" click signal — same
// kind/index-then-seq write order as RmlOverlay_PushMenuEvent.
void RmlOverlay_PushStadiumPickerEvent(int kind, int index) {
    if (!g_data) return;
    InterlockedExchange(&g_data->stadium_picker_event_kind, (LONG)kind);
    InterlockedExchange(&g_data->stadium_picker_event_index, (LONG)index);
    InterlockedIncrement(&g_data->stadium_picker_event_seq);
}
// Reads and zeroes stadium_picker_wheel_delta atomically -- called once per
// frame by SyncStadiumPicker, which forwards the result to
// Rml::Context::ProcessMouseWheel. Returning the pre-reset value (not 0)
// means a caller that skips a frame never loses accumulated notches.
int RmlOverlay_StadiumPickerConsumeWheelDelta() {
    return g_data ? (int)InterlockedExchange(&g_data->stadium_picker_wheel_delta, 0) : 0;
}

// ---------------------------------------------------------------------------
// Narrow accessors for cgfs16_rmlui_menu.cpp (Phase 2 of the migration — the
// real F12 menu). Same rationale as the accessors above: no shared struct
// type across the translation-unit boundary. MAX_MENU_ITEMS/MAX_MENU_ITEM_LEN/
// MAX_DASH_ITEMS/NUM_MENU_TABS must match the same constants here and in
// d3d_injector.py.
// ---------------------------------------------------------------------------
// F12 Dashboard tab: seqlock reader for the `dashboard` block (protocol in
// cgfs16_dashboard_shared.h). The interlocked reads before and after the copy
// are full barriers; a seq that is odd, unchanged, or moved during the copy
// means "nothing new / torn" and the caller keeps what it already shows.
bool RmlOverlay_DashboardSnapshot(DashboardShared *out, long *lastSeq) {
    if (!g_data || !out || !lastSeq) return false;
    DashboardShared *src = &g_data->dashboard;
    LONG s1 = InterlockedCompareExchange(&src->seq, 0, 0);
    if (s1 == 0 || (s1 & 1) || s1 == (LONG)*lastSeq) return false;
    memcpy((void *)out, (const void *)src, sizeof(DashboardShared));
    LONG s2 = InterlockedCompareExchange(&src->seq, 0, 0);
    if (s2 != s1) return false;
    *lastSeq = (long)s1;
    return true;
}
long RmlOverlay_DashboardFocus() {
    return g_data ? (long)InterlockedCompareExchange(&g_data->dashboard.focus, 0, 0) : -1;
}
// F12 panel background opacity, percent; 0 = not set (see DashboardShared).
long RmlOverlay_PanelOpacity() {
    return g_data ? (long)InterlockedCompareExchange(&g_data->dashboard.panel_opacity, 0, 0) : 0;
}
// The F12 menu's visibility — the single source of truth for whether the
// RmlUi menu document (cgfs16_rmlui_menu.cpp) should be showing and
// processing input, now that it's the only menu renderer (Phase 2 cutover).
bool RmlOverlay_MenuVisible() {
    return g_data && InterlockedCompareExchange(&g_data->menu_visible, 0, 0) != 0;
}
// DLL -> Python: written by RmlMenu_Sync once per frame from its own
// RCSS-derived layout math; read by d3d_injector.py's get_menu_metrics().
void RmlOverlay_SetMenuVisibleRows(int rows) {
    if (g_data) InterlockedExchange(&g_data->menu_visible_rows, (LONG)rows);
}
// DLL -> Python: swapchain output viewport width/height/HWND, written by
// RmlMenu_Sync whenever the menu is visible. Formerly written directly by
// DrawMenuOverlay11 (now removed); reads (get_menu_metrics()) are unchanged
// — mouse coordinate transforms and menu-window focus detection both depend
// on this. reserved0/1/2 are pre-existing field names (see OverlayShared);
// kept as-is rather than renamed, to avoid an unrelated wire-format churn.
void RmlOverlay_SetMenuViewportTelemetry(int vpW, int vpH, void *outputWindow) {
    if (!g_data) return;
    InterlockedExchange(&g_data->reserved0, (LONG)vpW);
    InterlockedExchange(&g_data->reserved1, (LONG)vpH);
    InterlockedExchange(&g_data->reserved2, (LONG)(LONG_PTR)outputWindow);
}
LONG RmlOverlay_ActiveTab() {
    return g_data ? InterlockedCompareExchange(&g_data->active_tab, 0, 0) : 0;
}
LONG RmlOverlay_MenuItemCount() {
    return g_data ? InterlockedCompareExchange(&g_data->menu_item_count, 0, 0) : 0;
}
LONG RmlOverlay_MenuSelectedIndex() {
    return g_data ? InterlockedCompareExchange(&g_data->menu_selected_index, 0, 0) : 0;
}
LONG RmlOverlay_MenuScrollOffset() {
    return g_data ? InterlockedCompareExchange(&g_data->menu_scroll_offset, 0, 0) : 0;
}
LONG RmlOverlay_MenuTotalCount() {
    return g_data ? InterlockedCompareExchange(&g_data->menu_total_count, 0, 0) : 0;
}
LONG RmlOverlay_MenuWindowBase() {
    return g_data ? InterlockedCompareExchange(&g_data->menu_window_base, 0, 0) : 0;
}
const wchar_t *RmlOverlay_MenuItemText(int index) {
    return (g_data && index >= 0 && index < MAX_MENU_ITEMS) ? g_data->menu_items[index] : L"";
}
// Phase 3: per-item row thumbnail path (see the OverlayShared field comment
// on menu_item_thumb_paths) — empty string means "no thumbnail for this row",
// which the renderer treats identically to "not loaded yet".
const wchar_t *RmlOverlay_MenuItemThumbPath(int index) {
    return (g_data && index >= 0 && index < MAX_MENU_ITEMS) ? g_data->menu_item_thumb_paths[index] : L"";
}
LONG RmlOverlay_DashboardItemCount() {
    return g_data ? InterlockedCompareExchange(&g_data->dashboard_item_count, 0, 0) : 0;
}
const wchar_t *RmlOverlay_DashboardItemText(int index) {
    return (g_data && index >= 0 && index < MAX_DASH_ITEMS) ? g_data->dashboard_items[index] : L"";
}
const wchar_t *RmlOverlay_HomeCrestPath()   { return g_data ? g_data->home_crest_path   : L""; }
const wchar_t *RmlOverlay_AwayCrestPath()   { return g_data ? g_data->away_crest_path   : L""; }
const wchar_t *RmlOverlay_ScoreText()       { return g_data ? g_data->score_text        : L""; }
const wchar_t *RmlOverlay_MatchTimeText()   { return g_data ? g_data->match_time_text   : L""; }
const wchar_t *RmlOverlay_ListHeader()      { return g_data ? g_data->list_header       : L""; }
const wchar_t *RmlOverlay_GamepadIconDir()  { return g_data ? g_data->gamepad_icon_dir  : L""; }
const wchar_t *RmlOverlay_KeyboardIconDir() { return g_data ? g_data->keyboard_icon_dir : L""; }
// Phase 2 Step 3: raw mouse feed (Python writes every ~80ms; the reader does
// its own down/up edge detection each Present call — see the field comments
// on OverlayShared above).
LONG RmlOverlay_MenuMouseX() { return g_data ? InterlockedCompareExchange(&g_data->rmlui_menu_mouse_x, 0, 0) : 0; }
LONG RmlOverlay_MenuMouseY() { return g_data ? InterlockedCompareExchange(&g_data->rmlui_menu_mouse_y, 0, 0) : 0; }
bool RmlOverlay_MenuMouseLeftDown() {
    return g_data && InterlockedCompareExchange(&g_data->rmlui_menu_mouse_left_down, 0, 0) != 0;
}
// Phase 2 Step 4: writer for the "last event wins" click/scroll signal (see
// the OverlayShared field comments for the kind/index-then-seq write order).
void RmlOverlay_PushMenuEvent(int kind, int index) {
    if (!g_data) return;
    InterlockedExchange(&g_data->menu_event_kind, (LONG)kind);
    InterlockedExchange(&g_data->menu_event_index, (LONG)index);
    InterlockedIncrement(&g_data->menu_event_seq);
}
// Which hint bar to show — see the OverlayShared::input_mode field comment.
LONG RmlOverlay_InputMode() {
    return g_data ? InterlockedCompareExchange(&g_data->input_mode, 0, 0) : 0;
}
// See the OverlayShared::menu_loading field comment.
bool RmlOverlay_MenuLoading() {
    return g_data && InterlockedCompareExchange(&g_data->menu_loading, 0, 0) != 0;
}
// See the OverlayShared::menu_activate_down field comment.
bool RmlOverlay_MenuActivateDown() {
    return g_data && InterlockedCompareExchange(&g_data->menu_activate_down, 0, 0) != 0;
}
// F12 Stadiums search/country strip/keyboard — see StadiumBrowserShared.
// Out-of-range indexes read as empty/false/-1.
static const StadiumBrowserShared *Browser() { return g_data ? &g_data->stadium_browser : nullptr; }
bool RmlOverlay_BrowserActive() {
    return g_data && InterlockedCompareExchange(&g_data->stadium_browser.active, 0, 0) != 0;
}
const wchar_t *RmlOverlay_BrowserSearchText()  { return Browser() ? Browser()->search_text        : L""; }
const wchar_t *RmlOverlay_BrowserPlaceholder() { return Browser() ? Browser()->search_placeholder : L""; }
const wchar_t *RmlOverlay_BrowserCountText()   { return Browser() ? Browser()->count_text         : L""; }
bool RmlOverlay_BrowserSearchFocused() { return Browser() && Browser()->search_focused != 0; }
int  RmlOverlay_BrowserChipCount() {
    if (!Browser()) return 0;
    LONG n = Browser()->chip_count;
    return n < 0 ? 0 : (n > MAX_COUNTRY_CHIPS ? MAX_COUNTRY_CHIPS : (int)n);
}
int  RmlOverlay_BrowserChipSelectedSlot() { return Browser() ? (int)Browser()->chip_selected_slot : -1; }
bool RmlOverlay_BrowserStripCanLeft()  { return Browser() && Browser()->strip_can_left != 0; }
bool RmlOverlay_BrowserStripCanRight() { return Browser() && Browser()->strip_can_right != 0; }
const wchar_t *RmlOverlay_BrowserChipLabel(int slot) {
    return (Browser() && slot >= 0 && slot < MAX_COUNTRY_CHIPS) ? Browser()->chip_label[slot] : L"";
}
const wchar_t *RmlOverlay_BrowserChipFlag(int slot) {
    return (Browser() && slot >= 0 && slot < MAX_COUNTRY_CHIPS) ? Browser()->chip_flag[slot] : L"";
}
bool RmlOverlay_BrowserKeyboardVisible() { return Browser() && Browser()->keyboard_visible != 0; }
int  RmlOverlay_BrowserKeyboardFocus()   { return Browser() ? (int)Browser()->keyboard_focus_key : 0; }
const wchar_t *RmlOverlay_BrowserKeyLabel(int key) {
    return (Browser() && key >= 0 && key < OSK_KEYS) ? Browser()->key_labels[key] : L"";
}
const wchar_t *RmlOverlay_BrowserStripHint(int side) {
    if (!Browser()) return L"";
    return side ? Browser()->strip_hint_right : Browser()->strip_hint_left;
}
const wchar_t *RmlOverlay_BrowserRowFlag(int index) {
    return (Browser() && index >= 0 && index < MAX_MENU_ITEMS) ? Browser()->row_flag[index] : L"";
}
const wchar_t *RmlOverlay_BrowserFlagDir() { return Browser() ? Browser()->flag_dir : L""; }
// which: 0 gamepad label, 1 keyboard label, 2 keyboard key name.
const wchar_t *RmlOverlay_BrowserResetHint(int which) {
    if (!Browser()) return L"";
    if (which == 0) return Browser()->reset_hint_gamepad;
    return which == 1 ? Browser()->reset_hint_keyboard : Browser()->reset_key;
}
// Kits tab, Team Kits editor — see KitEditorShared. side 0 = home, 1 = away;
// out-of-range indexes read as empty/false.
static const KitEditorSide *KitEditorSideAt(int side) {
    return (g_data && side >= 0 && side < 2) ? &g_data->kit_editor.sides[side] : nullptr;
}
bool RmlOverlay_KitEditorActive() {
    return g_data && InterlockedCompareExchange(&g_data->kit_editor.active, 0, 0) != 0;
}
bool RmlOverlay_KitEditorEditable() {
    return g_data && InterlockedCompareExchange(&g_data->kit_editor.editable, 0, 0) != 0;
}
const wchar_t *RmlOverlay_KitEditorMessage()   { return g_data ? g_data->kit_editor.message    : L""; }
const wchar_t *RmlOverlay_KitEditorSaveLabel() { return g_data ? g_data->kit_editor.save_label : L""; }
const wchar_t *RmlOverlay_KitEditorRowName(int row) {
    return (g_data && row >= 0 && row < KIT_EDITOR_ROWS) ? g_data->kit_editor.row_names[row] : L"";
}
const wchar_t *RmlOverlay_KitEditorBadge(int side) {
    const KitEditorSide *s = KitEditorSideAt(side);
    return s ? s->badge : L"";
}
const wchar_t *RmlOverlay_KitEditorTeamName(int side) {
    const KitEditorSide *s = KitEditorSideAt(side);
    return s ? s->team_name : L"";
}
const wchar_t *RmlOverlay_KitEditorCrestPath(int side) {
    const KitEditorSide *s = KitEditorSideAt(side);
    return s ? s->crest_path : L"";
}
const wchar_t *RmlOverlay_KitEditorLayerPath(int side, int layer) {
    const KitEditorSide *s = KitEditorSideAt(side);
    return (s && layer >= 0 && layer < KIT_EDITOR_LAYERS) ? s->layer_paths[layer] : L"";
}
const wchar_t *RmlOverlay_KitEditorGkPath(int side) {
    const KitEditorSide *s = KitEditorSideAt(side);
    return s ? s->gk_path : L"";
}
const wchar_t *RmlOverlay_KitEditorRowValue(int side, int row) {
    const KitEditorSide *s = KitEditorSideAt(side);
    return (s && row >= 0 && row < KIT_EDITOR_ROWS) ? s->row_values[row] : L"";
}
bool RmlOverlay_KitEditorRowPending(int side, int row) {
    if (!g_data || side < 0 || side >= 2 || row < 0 || row >= KIT_EDITOR_ROWS) return false;
    return InterlockedCompareExchange(&g_data->kit_editor.sides[side].row_pending[row], 0, 0) != 0;
}
static HMODULE       g_selfModule = NULL;
static volatile LONG g_unloading = 0;

// XInput hook removed — inline hooking XInputGetState is unsafe with DLL thunks.
// Gamepad suppression while the overlay menu is open is handled by the Python host
// which polls XInput directly and owns the input dispatch loop.

// Forward declaration. Not static: cgfs16_rmlui.cpp (RmlUi renderer, its own
// translation unit) calls this too, so both share the one log file.
void Log(const char *fmt, ...);

// TryInstallXInputHook removed — see comment above.


// ---------------------------------------------------------------------------
// Log -> %TEMP%\cgfs16_overlay.log
// ---------------------------------------------------------------------------
static char g_logPath[MAX_PATH] = {};
static CRITICAL_SECTION g_logCs;

static void InitLog() {
    InitializeCriticalSection(&g_logCs);
    char tmp[MAX_PATH] = {};
    GetTempPathA(MAX_PATH, tmp);
    snprintf(g_logPath, MAX_PATH, "%scgfs16_overlay.log", tmp);
    FILE *f = nullptr; fopen_s(&f, g_logPath, "w");
    if (f) { fprintf(f, "[DLL] log: %s\n", g_logPath); fclose(f); }
}
void Log(const char *fmt, ...) {
    if (!g_logPath[0]) return;
    EnterCriticalSection(&g_logCs);
    FILE *f = nullptr; fopen_s(&f, g_logPath, "a");
    if (f) {
        va_list a; va_start(a, fmt);
        vfprintf(f, fmt, a); va_end(a);
        fputc('\n', f); fclose(f);
    }
    LeaveCriticalSection(&g_logCs);
}

// ---------------------------------------------------------------------------
// Hook state
// Strategy (vtable-only, ReShade-safe):
//   HookThread creates a temporary D3D11 device+swapchain to read vtable[8]
//   (IDXGISwapChain::Present) and installs a vtable hook there.
//   On the first HookedPresent call we also patch FIFA's real swapchain vtable
//   if it differs from the temporary one.
//   Each patched table keeps its own "next" (present_chain::Nexts): a call is
//   forwarded by the table of its swap chain, so a hook another module chained
//   on the probe table stays in the path and a proxy that forwards F -> T never
//   loops back into F's original. A per-thread depth counter makes a nested call
//   (reached by forwarding from our own outer call) forward only, never draw.
//   We NEVER write inline bytes to the Present function body, so we cannot
//   conflict with ReShade (or any other injected DLL) that also hooks Present.
// ---------------------------------------------------------------------------
typedef HRESULT (WINAPI *PFN_Present)(IDXGISwapChain*, UINT, UINT);

// next_probe: probe vtable[8] before our hook (HookThread); next_fifa: FIFA's
// vtable[8] before our hook (first Present, only when FIFA's table differs).
static present_chain::Nexts g_presentNext;
static thread_local int t_presentDepth = 0;
static PFN_Present NextPresent(IDXGISwapChain *sc) {
    return reinterpret_cast<PFN_Present>(
        present_chain::NextFor(g_presentNext, *reinterpret_cast<void***>(sc)));
}

static void      **g_tmpVtbl             = nullptr;  // vtable of the probe swapchain
static void      **g_fifaVtbl            = nullptr;  // FIFA's swapchain vtable (may differ)
static bool        g_hookSwitched        = false;    // set after first real-sc patch

static CRITICAL_SECTION g_drawCs;
static LONG g_frameCount = 0;

// ---------------------------------------------------------------------------
// WIC -> D3D11 texture (generic, reused for preview and team crests).
// Releases *outTex/*outSRV before loading. outW/outH are optional. Shared
// across translation units: called from cgfs16_rmlui.cpp's RenderInterface
// (Phase 1+ of the RmlUi migration) — that's the only remaining caller now
// that the hand-rolled DrawMenuOverlay11/DrawToast11/DrawOverlay11 renderers
// (former callers) have all been removed.
//
// premultiplyAlpha: RmlUi's RenderInterface (cgfs16_rmlui.cpp) uses
// premultiplied-alpha blending — RmlUi's own generated content (glyph
// atlases) already comes out premultiplied, but WIC-decoded PNGs do not, so
// any semi-transparent pixel (most icon-style PNGs have anti-aliased edges)
// would composite with a visible bright fringe if handed to that pipeline
// unmultiplied. Pass true only from that RenderInterface's LoadTexture.
// ---------------------------------------------------------------------------
bool LoadWICTexture(ID3D11Device *dev, const wchar_t *path,
    ID3D11Texture2D **outTex, ID3D11ShaderResourceView **outSRV,
    int *outW = nullptr, int *outH = nullptr, bool premultiplyAlpha = false)
{
    if (*outTex) { (*outTex)->Release(); *outTex = nullptr; }
    if (*outSRV) { (*outSRV)->Release(); *outSRV = nullptr; }
    if (outW) *outW = 0;
    if (outH) *outH = 0;

    IWICImagingFactory *wicF = nullptr;
    HRESULT hr = CoCreateInstance(CLSID_WICImagingFactory, nullptr,
        CLSCTX_INPROC_SERVER, __uuidof(IWICImagingFactory), (void**)&wicF);
    if (FAILED(hr)) { Log("[WIC] CoCreateInstance hr=0x%08X", (unsigned)hr); return false; }

    IWICBitmapDecoder *dec = nullptr;
    hr = wicF->CreateDecoderFromFilename(path, nullptr, GENERIC_READ,
        WICDecodeMetadataCacheOnDemand, &dec);
    if (FAILED(hr)) {
        Log("[WIC] CreateDecoderFromFilename hr=0x%08X", (unsigned)hr);
        wicF->Release(); return false;
    }

    IWICBitmapFrameDecode *frame = nullptr;
    dec->GetFrame(0, &frame);
    dec->Release();
    if (!frame) { wicF->Release(); return false; }

    IWICFormatConverter *conv = nullptr;
    wicF->CreateFormatConverter(&conv);
    hr = conv->Initialize(frame, GUID_WICPixelFormat32bppBGRA,
        WICBitmapDitherTypeNone, nullptr, 0.0, WICBitmapPaletteTypeCustom);
    frame->Release();
    if (FAILED(hr)) { if (conv) conv->Release(); wicF->Release(); return false; }

    UINT w = 0, h = 0;
    conv->GetSize(&w, &h);
    if (!w || !h) { conv->Release(); wicF->Release(); return false; }

    std::vector<BYTE> pixels((size_t)w * h * 4);
    conv->CopyPixels(nullptr, w * 4, (UINT)pixels.size(), pixels.data());
    conv->Release();
    wicF->Release();

    if (premultiplyAlpha) {
        BYTE *px = pixels.data();
        for (size_t i = 0, n = (size_t)w * h; i < n; i++) {
            BYTE a = px[3];
            px[0] = (BYTE)((int)px[0] * a / 255);
            px[1] = (BYTE)((int)px[1] * a / 255);
            px[2] = (BYTE)((int)px[2] * a / 255);
            px += 4;
        }
    }

    D3D11_TEXTURE2D_DESC td = {};
    td.Width            = w;
    td.Height           = h;
    td.MipLevels        = 1;
    td.ArraySize        = 1;
    td.Format           = DXGI_FORMAT_B8G8R8A8_UNORM;
    td.SampleDesc.Count = 1;
    td.Usage            = D3D11_USAGE_IMMUTABLE;
    td.BindFlags        = D3D11_BIND_SHADER_RESOURCE;

    D3D11_SUBRESOURCE_DATA srd = {};
    srd.pSysMem     = pixels.data();
    srd.SysMemPitch = w * 4;

    hr = dev->CreateTexture2D(&td, &srd, outTex);
    if (FAILED(hr)) { Log("[WIC] CreateTexture2D hr=0x%08X", (unsigned)hr); return false; }
    dev->CreateShaderResourceView(*outTex, nullptr, outSRV);
    if (outW) *outW = (int)w;
    if (outH) *outH = (int)h;
    Log("[WIC] loaded '%ls' %dx%d", path, w, h);
    return true;
}

// ---------------------------------------------------------------------------
// DrawMenuOverlay11 (the last hand-rolled D3D11 screen — tab bar, dashboard,
// item list, scrollbar, split-preview, hint bars) removed at Phase 2 cutover
// — replaced entirely by RmlOverlay_RenderFrame / cgfs16_rmlui_menu.cpp's
// RmlMenu_Sync (see CLAUDE.md's migration notes). Its one non-drawing side
// effect (writing reserved0/1/2 viewport telemetry) moved to
// RmlOverlay_SetMenuViewportTelemetry, called from RmlMenu_Sync.
// ---------------------------------------------------------------------------

// ---------------------------------------------------------------------------
// DrawToast11 / DrawOverlay11 (toast notifications, stadium-loading panel)
// removed — replaced by RmlOverlay_RenderFrame in cgfs16_rmlui.cpp (Phase 1
// of the RmlUi migration). See the plan at
// C:\Users\Miguel\.claude\plans\lazy-tumbling-balloon.md.
// ---------------------------------------------------------------------------

// ---------------------------------------------------------------------------
// XInput suppression — forward declarations (defined after HookThread helpers)
// ---------------------------------------------------------------------------
typedef void (WINAPI *PFN_XInputEnable_t)(BOOL);
static PFN_XInputEnable_t g_XInputEnable      = nullptr;
static LONG               g_menuWasSuppressed = 0;
static void InitXInputEnable();

// ---------------------------------------------------------------------------
// Hooked IDXGISwapChain::Present
// ---------------------------------------------------------------------------
static HRESULT WINAPI HookedPresent(IDXGISwapChain *sc, UINT syncInterval, UINT flags);

// First Present only. FIFA's table F gets its own next (g_presentNext.next_fifa), never the probe's.
static void SwitchToFifaTable(IDXGISwapChain *sc) {
    void **scVtbl = *reinterpret_cast<void***>(sc);
    if (scVtbl == g_tmpVtbl) {
        g_fifaVtbl = g_tmpVtbl;
        Log("[Present] FIFA uses same vtable as probe sc=%p", sc);
        return;
    }
    void *cur = scVtbl[8];
    if (cur == reinterpret_cast<void*>(HookedPresent)) {  // never forward to ourselves
        g_fifaVtbl = scVtbl;
        Log("[Present] FIFA vtable already hooked sc=%p vtbl=%p: probe next only", sc, scVtbl);
        return;
    }
    // Another thread may present through F as soon as ChainSlot writes it: next first, table second.
    g_presentNext.next_fifa = cur;
    g_presentNext.fifa_vtbl = scVtbl;
    g_fifaVtbl = scVtbl;
    void *prev = present_chain::ChainSlot(scVtbl, 8, reinterpret_cast<void*>(HookedPresent));
    if (prev) {
        g_presentNext.next_fifa = prev;
        Log("[Present] patched FIFA vtable sc=%p vtbl=%p next=%p probeNext=%p",
            sc, scVtbl, prev, g_presentNext.next_probe);
    } else if (scVtbl[8] == reinterpret_cast<void*>(HookedPresent)) {
        Log("[Present] FIFA vtable already hooked sc=%p vtbl=%p next=%p", sc, scVtbl, cur);
    } else {
        g_presentNext.next_fifa = nullptr;  // not chained: reached only by forwarding through the probe table
        Log("[Present] patching FIFA vtable FAILED sc=%p vtbl=%p err=%lu (VirtualProtect)",
            sc, scVtbl, GetLastError());
    }
}

static HRESULT WINAPI HookedPresent(IDXGISwapChain *sc, UINT syncInterval, UINT flags) {
    // Nested (reached by forwarding from our own outer call on this thread), or unloading: forward only.
    if (t_presentDepth > 0 || InterlockedCompareExchange(&g_unloading, 0, 0) != 0) {
        PFN_Present next = NextPresent(sc);
        ++t_presentDepth;
        HRESULT hr = next ? next(sc, syncInterval, flags) : S_OK;
        --t_presentDepth;
        return hr;
    }

    // If FIFA's real swapchain differs from our probe swapchain, patch its vtable too.
    if (!g_hookSwitched) {
        g_hookSwitched = true;
        SwitchToFifaTable(sc);
    }

    LONG n = InterlockedIncrement(&g_frameCount);
    if (n==1 || (n%600)==0)
        Log("[Present] frame=%ld visible=%d menu=%d", n,
            g_data?(int)g_data->visible:-1,
            g_data?(int)g_data->menu_visible:-1);

    // Suppress / restore gamepad input for FIFA when the overlay menu OR the
    // stadium picker opens or closes. XInputEnable(FALSE) sets a flag inside
    // xinput*.dll that makes all XInputGetState calls in this process return
    // zero — covers IAT, cached GetProcAddress, and any other call path.
    // Python runs in a separate process and is unaffected.
    // Originally gated on menu_visible alone — the stadium picker is a
    // separate document/flag (see stadium_picker_visible's comment above)
    // that this check knew nothing about, so a controller's D-pad/A/B still
    // reached FIFA underneath the picker even though the mouse/keyboard
    // hooks (Python-side) already knew to block for it. Confirmed live.
    if (!g_XInputEnable) InitXInputEnable();
    if (g_XInputEnable && g_data) {
        LONG menuVis = InterlockedCompareExchange(&g_data->menu_visible, 0, 0) ? 1 : 0;
        LONG pickerVis = InterlockedCompareExchange(&g_data->stadium_picker_visible, 0, 0) ? 1 : 0;
        LONG suppress = (menuVis || pickerVis) ? 1 : 0;
        if (InterlockedExchange(&g_menuWasSuppressed, suppress) != suppress) {
            g_XInputEnable(suppress == 0 ? TRUE : FALSE);
            Log("[XInput] XInputEnable(%s) menu_visible=%d stadium_picker_visible=%d",
                suppress ? "FALSE" : "TRUE", menuVis, pickerVis);
        }
    }

    EnterCriticalSection(&g_drawCs);
    HRESULT presentResult = S_OK;
    __try {
        // Menu, stadium-loading panel, and toasts are all RmlUi-rendered now
        // (DrawMenuOverlay11 — the last hand-rolled D3D11 screen — was
        // deleted at Phase 2 cutover; see CLAUDE.md's migration notes). One
        // call drives all three, since they share a single Rml::Context; it
        // no-ops immediately if none is currently visible.
        {
            ID3D11Device *dev = nullptr;
            if (SUCCEEDED(sc->GetDevice(__uuidof(ID3D11Device), (void**)&dev))) {
                ID3D11DeviceContext *ctx = nullptr;
                dev->GetImmediateContext(&ctx);
                // Draw with the native context and the device that owns it
                // (see ui_pipeline_state.h): ReShade 0.16 caches OM state in
                // its Context1 wrapper. Same pair every frame, so RmlUi's
                // device resources (created on the first frame) always match.
                ID3D11Device *proxyDev = dev;
                ID3D11DeviceContext *proxyCtx = ctx;
                cgfs16::UseNativeDeviceContext(dev, ctx);
                static bool s_nativeLogged = false;
                if (!s_nativeLogged) {
                    s_nativeLogged = true;
                    Log("[Present] draw context: swapchain dev=%p ctx=%p -> native dev=%p ctx=%p%s",
                        proxyDev, proxyCtx, dev, ctx,
                        (dev != proxyDev || ctx != proxyCtx) ? " (proxy bypassed)" : "");
                }
                RmlOverlay_RenderFrame(sc, dev, ctx);
                ctx->Release(); dev->Release();
            }
        }
        // Call original Present inside the SEH guard so any AV in the
        // chain below is caught and logged rather than crashing silently.
        PFN_Present next = NextPresent(sc);
        ++t_presentDepth;
        presentResult = next ? next(sc, syncInterval, flags) : S_OK;
    }
    __except (EXCEPTION_EXECUTE_HANDLER) {
        Log("[Present] EXCEPTION (code=0x%08lX)", GetExceptionCode());
        presentResult = DXGI_ERROR_DRIVER_INTERNAL_ERROR;
    }
    t_presentDepth = 0;  // outermost call (also after an exception inside the chain)
    LeaveCriticalSection(&g_drawCs);
    return presentResult;
}

// ---------------------------------------------------------------------------
// Inline hook helpers (x64: FF 25 00000000 [8-byte addr] = 14 bytes)
// ---------------------------------------------------------------------------
static uint8_t *InstallInlineHook(uint8_t *fn, void *hook, uint8_t *saved) {
    DWORD old=0;
    if (!VirtualProtect(fn,14,PAGE_EXECUTE_READWRITE,&old)) {
        Log("[Hook] VirtualProtect failed %lu fn=%p", GetLastError(),fn); return nullptr;
    }
    memcpy(saved,fn,14);
    fn[0]=0xFF; fn[1]=0x25;
    *reinterpret_cast<DWORD*>(fn+2)=0;
    *reinterpret_cast<void**>(fn+6)=hook;
    VirtualProtect(fn,14,old,&old);
    FlushInstructionCache(GetCurrentProcess(),fn,14);

    uint8_t *t=(uint8_t*)VirtualAlloc(nullptr,64,MEM_COMMIT|MEM_RESERVE,PAGE_EXECUTE_READWRITE);
    if (!t){ Log("[Hook] VirtualAlloc failed %lu",GetLastError()); return nullptr; }
    memcpy(t,saved,14);
    t[14]=0xFF; t[15]=0x25;
    *reinterpret_cast<DWORD*>(t+16)=0;
    *reinterpret_cast<void**>(t+20)=fn+14;
    return t;
}

static void RemoveInlineHook(uint8_t *fn, uint8_t *tramp, const uint8_t *saved) {
    if (!fn||!tramp) return;
    DWORD old=0;
    VirtualProtect(fn,14,PAGE_EXECUTE_READWRITE,&old);
    memcpy(fn,saved,14);
    VirtualProtect(fn,14,old,&old);
    FlushInstructionCache(GetCurrentProcess(),fn,14);
    VirtualFree(tramp,0,MEM_RELEASE);
}

// ---------------------------------------------------------------------------
// XInput IAT hook — zeroes gamepad state for FIFA while the overlay menu is open.
//
// Strategy: scan the IAT of EVERY loaded module (main EXE + all DLLs) and
// replace every XInputGetState pointer with our hook.  This covers both
// static-link imports and DLLs that statically import XInput on FIFA's behalf.
// Each replacement is a single aligned pointer write — atomic on x64, no
// trampoline, no inline-byte patching, no crash risk.
// Struct defined inline so xinput.h / xinput.lib are not required.
// ---------------------------------------------------------------------------
struct CGFS_XINPUT_GAMEPAD {
    WORD  wButtons;
    BYTE  bLeftTrigger, bRightTrigger;
    SHORT sThumbLX, sThumbLY, sThumbRX, sThumbRY;
};
struct CGFS_XINPUT_STATE {
    DWORD dwPacketNumber;
    CGFS_XINPUT_GAMEPAD Gamepad;
};
typedef DWORD (WINAPI *PFN_XInputGetState_t)(DWORD, CGFS_XINPUT_STATE*);
static PFN_XInputGetState_t g_origXInputGetState = nullptr;

static DWORD WINAPI HookedXInputGetState(DWORD idx, CGFS_XINPUT_STATE *pState) {
    DWORD r = g_origXInputGetState(idx, pState);
    // While the overlay menu OR the stadium picker is open, zero all
    // buttons/axes so FIFA doesn't see the same inputs the user sends to
    // whichever one is up (see the matching XInputEnable() fix above for
    // why menu_visible alone isn't enough anymore).
    // dwPacketNumber is left intact so the game still sees a live controller.
    if (r == 0 && pState && g_data &&
        (InterlockedCompareExchange(&g_data->menu_visible, 0, 0) != 0 ||
         InterlockedCompareExchange(&g_data->stadium_picker_visible, 0, 0) != 0))
        pState->Gamepad = {};
    return r;
}

static void TryInstallXInputIATHook() {
    // Enumerate every module currently loaded in this process and patch any
    // IAT entry that imports XInputGetState from an xinput*.dll.
    HANDLE snap = CreateToolhelp32Snapshot(TH32CS_SNAPMODULE, GetCurrentProcessId());
    if (snap == INVALID_HANDLE_VALUE) {
        Log("[XInput] CreateToolhelp32Snapshot failed err=%lu", GetLastError());
        return;
    }
    int patches = 0;
    MODULEENTRY32 me = { sizeof(me) };
    if (Module32First(snap, &me)) {
        do {
            HMODULE hMod = me.hModule;
            __try {
                auto *dos = reinterpret_cast<IMAGE_DOS_HEADER*>(hMod);
                if (dos->e_magic != IMAGE_DOS_SIGNATURE) continue;
                auto *nt = reinterpret_cast<IMAGE_NT_HEADERS*>((BYTE*)hMod + dos->e_lfanew);
                auto &imp = nt->OptionalHeader.DataDirectory[IMAGE_DIRECTORY_ENTRY_IMPORT];
                if (!imp.VirtualAddress) continue;
                auto *desc = reinterpret_cast<IMAGE_IMPORT_DESCRIPTOR*>((BYTE*)hMod + imp.VirtualAddress);
                for (; desc->Name; ++desc) {
                    const char *dn = reinterpret_cast<const char*>((BYTE*)hMod + desc->Name);
                    if (_strnicmp(dn, "xinput", 6) != 0) continue;
                    if (!desc->OriginalFirstThunk) continue;
                    auto *orig = reinterpret_cast<IMAGE_THUNK_DATA*>((BYTE*)hMod + desc->OriginalFirstThunk);
                    auto *iat  = reinterpret_cast<IMAGE_THUNK_DATA*>((BYTE*)hMod + desc->FirstThunk);
                    for (; orig->u1.AddressOfData; ++orig, ++iat) {
                        if (IMAGE_SNAP_BY_ORDINAL(orig->u1.Ordinal)) continue;
                        auto *ibn = reinterpret_cast<IMAGE_IMPORT_BY_NAME*>((BYTE*)hMod + orig->u1.AddressOfData);
                        if (strcmp(ibn->Name, "XInputGetState") != 0) continue;
                        auto existing = reinterpret_cast<PFN_XInputGetState_t>(iat->u1.Function);
                        if (existing == HookedXInputGetState) continue; // already patched
                        if (!g_origXInputGetState) g_origXInputGetState = existing;
                        DWORD old = 0;
                        if (VirtualProtect(&iat->u1.Function, sizeof(void*), PAGE_EXECUTE_READWRITE, &old)) {
                            iat->u1.Function = reinterpret_cast<ULONG_PTR>(HookedXInputGetState);
                            VirtualProtect(&iat->u1.Function, sizeof(void*), old, &old);
                            ++patches;
                            Log("[XInput] patched %s in module %s", dn, me.szModule);
                        }
                    }
                }
            } __except (EXCEPTION_EXECUTE_HANDLER) {
                // Skip modules whose PE headers are not readable
            }
        } while (Module32Next(snap, &me));
    }
    CloseHandle(snap);
    if (patches > 0)
        Log("[XInput] %d XInputGetState IAT patch(es) installed", patches);
    else
        Log("[XInput] XInputGetState not found in any module IAT");
}

// XInputEnable(FALSE/TRUE) — process-wide XInput suppression.
// Works regardless of how FIFA loaded XInput (IAT, GetProcAddress cache, etc.)
// because the flag lives inside xinput*.dll and is checked by every XInputGetState call.
static void InitXInputEnable() {
    static const char * const kNames[] = {
        "xinput1_4.dll", "xinput1_3.dll", "xinput9_1_0.dll", nullptr
    };
    for (int i = 0; kNames[i]; ++i) {
        HMODULE h = GetModuleHandleA(kNames[i]);
        if (!h) continue;
        auto fn = reinterpret_cast<PFN_XInputEnable_t>(GetProcAddress(h, "XInputEnable"));
        if (!fn) continue;
        g_XInputEnable = fn;
        Log("[XInput] XInputEnable found in %s at %p", kNames[i], fn);
        return;
    }
}

// ---------------------------------------------------------------------------
// Hook setup: temp D3D11 device+swapchain -> vtable hook (NO inline bytes)
// ---------------------------------------------------------------------------
static DWORD WINAPI HookThread(LPVOID) {
    Log("[HookThread] started pid=%lu", GetCurrentProcessId());
    Sleep(500);

    WNDCLASSEXW wc={}; wc.cbSize=sizeof(wc);
    wc.lpfnWndProc=DefWindowProcW;
    wc.hInstance=GetModuleHandleW(nullptr);
    wc.lpszClassName=L"_CGFS16DXGI";
    RegisterClassExW(&wc);
    HWND hw=CreateWindowExW(0,L"_CGFS16DXGI",L"",WS_POPUP,0,0,1,1,
        nullptr,nullptr,wc.hInstance,nullptr);

    ID3D11Device *tmpDev=nullptr; IDXGISwapChain *tmpSC=nullptr;
    D3D_FEATURE_LEVEL fl=D3D_FEATURE_LEVEL_11_0;
    DXGI_SWAP_CHAIN_DESC scd={};
    scd.BufferCount=1; scd.BufferDesc.Format=DXGI_FORMAT_R8G8B8A8_UNORM;
    scd.BufferUsage=DXGI_USAGE_RENDER_TARGET_OUTPUT;
    scd.OutputWindow=hw; scd.SampleDesc.Count=1; scd.Windowed=TRUE;

    HRESULT hr=D3D11CreateDeviceAndSwapChain(nullptr,D3D_DRIVER_TYPE_HARDWARE,
        nullptr,0,nullptr,0,D3D11_SDK_VERSION,&scd,&tmpSC,&tmpDev,&fl,nullptr);
    Log("[HookThread] D3D11CreateDeviceAndSwapChain(HW) hr=0x%08X sc=%p",(unsigned)hr,tmpSC);

    if (FAILED(hr)||!tmpSC) {
        hr=D3D11CreateDeviceAndSwapChain(nullptr,D3D_DRIVER_TYPE_WARP,
            nullptr,0,nullptr,0,D3D11_SDK_VERSION,&scd,&tmpSC,&tmpDev,&fl,nullptr);
        Log("[HookThread] WARP fallback hr=0x%08X sc=%p",(unsigned)hr,tmpSC);
    }

    if (FAILED(hr)||!tmpSC) {
        Log("[HookThread] cannot create D3D11 SwapChain, aborting");
        DestroyWindow(hw); UnregisterClassW(wc.lpszClassName,wc.hInstance);
        return 0;
    }

    // Install vtable hook on the probe swapchain — no inline byte patching.
    // This is safe with ReShade and any other injected hook because we never
    // overwrite function body bytes that another hook may have already patched.
    void **vt = *reinterpret_cast<void***>(tmpSC);
    g_tmpVtbl = vt;

    // Log where Present lives (for diagnostics)
    uint8_t *presentAddr = reinterpret_cast<uint8_t*>(vt[8]);
    MEMORY_BASIC_INFORMATION mbi={};
    VirtualQuery(presentAddr,&mbi,sizeof(mbi));
    char modPath[MAX_PATH]="(unknown)";
    GetModuleFileNameA((HMODULE)mbi.AllocationBase,modPath,MAX_PATH);
    Log("[HookThread] SwapChain::Present at %p in %s", presentAddr, modPath);

    // Save original vtable[8] then replace with our hook
    g_presentNext.next_probe = vt[8];
    g_presentNext.probe_vtbl = vt;
    void *probePrev = present_chain::ChainSlot(vt, 8, reinterpret_cast<void*>(HookedPresent));
    if (probePrev) {
        g_presentNext.next_probe = probePrev;
        Log("[HookThread] vtable hook installed on probe sc=%p vt=%p origFn=%p",
            tmpSC, vt, probePrev);
    } else {
        Log("[HookThread] vtable hook on probe failed err=%lu", GetLastError());
        g_presentNext.next_probe = nullptr;
        g_presentNext.probe_vtbl = nullptr;
    }

    // Keep probe SC alive until FIFA's first Present (then g_hookSwitched handles the rest).
    // Release device; the SC holds its own ref on the device internally.
    tmpSC->Release(); if (tmpDev) tmpDev->Release();
    DestroyWindow(hw); UnregisterClassW(wc.lpszClassName,wc.hInstance);

    // Patch FIFA's XInputGetState IAT entry so gamepad input is suppressed
    // while the overlay menu is open.  Must run after FIFA has finished
    // loading its import table, hence inside HookThread (500 ms after attach).
    TryInstallXInputIATHook();

    Log("[HookThread] done");
    return 0;
}

// ---------------------------------------------------------------------------
// DllMain
// ---------------------------------------------------------------------------
BOOL WINAPI DllMain(HINSTANCE hInst, DWORD reason, LPVOID reserved) {
    if (reason == DLL_PROCESS_ATTACH) {
        DisableThreadLibraryCalls(hInst);
        InitializeCriticalSection(&g_drawCs);
        InterlockedExchange(&g_unloading, 0);
        InitLog();
        Log("[DllMain] ATTACH pid=%lu", GetCurrentProcessId());

        HMODULE selfModule = NULL;
        if (GetModuleHandleExW(GET_MODULE_HANDLE_EX_FLAG_FROM_ADDRESS |
                               GET_MODULE_HANDLE_EX_FLAG_PIN,
                               reinterpret_cast<LPCWSTR>(&DllMain),
                               &selfModule)) {
            g_selfModule = selfModule;
            Log("[DllMain] module pinned hmod=%p", g_selfModule);
        } else {
            Log("[DllMain] module pin failed err=%lu", GetLastError());
        }

        g_hMap=CreateFileMappingW(INVALID_HANDLE_VALUE,nullptr,
            PAGE_READWRITE,0,sizeof(OverlayShared),SHMEM_NAME);
        DWORD shmemErr=GetLastError();
        if (g_hMap) {
            g_data=reinterpret_cast<OverlayShared*>(
                MapViewOfFile(g_hMap,FILE_MAP_ALL_ACCESS,0,0,sizeof(OverlayShared)));
            if (!g_data)
                Log("[DllMain] MapViewOfFile failed err=%lu (shmem size mismatch? expected %zu bytes)",
                    GetLastError(), sizeof(OverlayShared));
        } else {
            Log("[DllMain] CreateFileMappingW failed err=%lu", shmemErr);
        }
        Log("[DllMain] shmem hMap=%p data=%p visible=%d (struct=%zu bytes)",
            g_hMap,g_data,g_data?(int)g_data->visible:-1, sizeof(OverlayShared));

        g_hVideoMap=CreateFileMappingW(INVALID_HANDLE_VALUE,nullptr,
            PAGE_READWRITE,0,sizeof(OverlayVideoShared),VIDEO_SHMEM_NAME);
        DWORD videoShmemErr=GetLastError();
        if (g_hVideoMap) {
            g_videoData=reinterpret_cast<OverlayVideoShared*>(
                MapViewOfFile(g_hVideoMap,FILE_MAP_ALL_ACCESS,0,0,sizeof(OverlayVideoShared)));
            if (!g_videoData)
                Log("[DllMain] Video MapViewOfFile failed err=%lu (shmem size mismatch? expected %zu bytes)",
                    GetLastError(), sizeof(OverlayVideoShared));
        } else {
            Log("[DllMain] Video CreateFileMappingW failed err=%lu", videoShmemErr);
        }
        Log("[DllMain] video shmem hMap=%p data=%p (struct=%zu bytes)",
            g_hVideoMap, g_videoData, sizeof(OverlayVideoShared));

        HANDLE ht=CreateThread(nullptr,0,HookThread,nullptr,0,nullptr);
        if (ht) CloseHandle(ht);

    } else if (reason==DLL_PROCESS_DETACH) {
        Log("[DllMain] DETACH reserved=%p", reserved);
        InterlockedExchange(&g_unloading, 1);
        // Do NOT restore hooks during DETACH — game threads may still be
        // executing through them, causing a race condition crash. The process
        // is dying; the OS will reclaim all memory and handles automatically.
        // Null g_data first so any concurrent HookedPresent/HookedXInput call
        // becomes a safe no-op.
        g_data = nullptr;
        g_videoData = nullptr;
    }
    return TRUE;
}
