// cgfs16_rmlui_menu.cpp
// -----------------------
// The real, interactive F12 menu (tabs, dashboard, item list, wizard header,
// scrollbar, split-preview, hint bars) — Phase 2 of the RmlUi migration,
// replacing the former hand-rolled DrawMenuOverlay11 in cgfs16_overlay.cpp
// (deleted at cutover). See CLAUDE.md's migration notes / the "Phase 2"
// section of C:\Users\Miguel\.claude\plans\lazy-tumbling-balloon.md for the
// full history (the migration went through a static-shell-only pass behind
// a temporary F6 dev-preview toggle, then live mouse feed, then click/drag
// event reporting, before this file became the sole menu renderer).
//
// This file's layout math is the authoritative source for menu_visible_rows
// and the viewport telemetry (reserved0/1/2, see
// RmlOverlay_SetMenuViewportTelemetry) — both formerly derived independently
// by DrawMenuOverlay11 in C++ and _compute_d3d_menu_layout in Python; the
// Python copy is gone, this is now the only place that geometry is computed.
#include "cgfs16_rmlui_menu.h"

#include <windows.h>
#include <cstdio>
#include <cstring>
#include <string>
#include <algorithm>
#include <cmath>
#include <climits>

#include "cgfs16_dashboard_shared.h"

// Shared with cgfs16_overlay.cpp / cgfs16_rmlui.cpp (same %TEMP%\cgfs16_overlay.log).
void Log(const char *fmt, ...);

// Narrow accessors into OverlayShared, defined in cgfs16_overlay.cpp — see
// the comment above their definitions there for why this file doesn't share
// OverlayShared's struct layout directly. Must match the real field sizes in
// cgfs16_overlay.cpp / d3d_injector.py exactly.
bool RmlOverlay_MenuVisible();
void RmlOverlay_SetMenuVisibleRows(int rows);
void RmlOverlay_SetMenuViewportTelemetry(int vpW, int vpH, void *outputWindow);
long RmlOverlay_ActiveTab();
long RmlOverlay_MenuItemCount();
long RmlOverlay_MenuSelectedIndex();
long RmlOverlay_MenuScrollOffset();
long RmlOverlay_MenuTotalCount();
long RmlOverlay_MenuWindowBase();
const wchar_t *RmlOverlay_MenuItemText(int index);
const wchar_t *RmlOverlay_MenuItemThumbPath(int index);
long RmlOverlay_DashboardItemCount();
const wchar_t *RmlOverlay_DashboardItemText(int index);
const wchar_t *RmlOverlay_HomeCrestPath();
const wchar_t *RmlOverlay_AwayCrestPath();
const wchar_t *RmlOverlay_ScoreText();
const wchar_t *RmlOverlay_MatchTimeText();
const wchar_t *RmlOverlay_ListHeader();
const wchar_t *RmlOverlay_ImagePath();
const wchar_t *RmlOverlay_GamepadIconDir();
const wchar_t *RmlOverlay_KeyboardIconDir();
long RmlOverlay_MenuMouseX();
long RmlOverlay_MenuMouseY();
bool RmlOverlay_MenuMouseLeftDown();
void RmlOverlay_PushMenuEvent(int kind, int index);
long RmlOverlay_InputMode();
bool RmlOverlay_MenuLoading();
bool RmlOverlay_MenuActivateDown();
const wchar_t *RmlOverlay_ContentDir();   // resources/rmlui, absolute (set by Python)
// F12 Stadiums list step: search field, country strip and on-screen
// keyboard — see StadiumBrowserShared in cgfs16_overlay.cpp.
#define MAX_COUNTRY_CHIPS 8
#define OSK_KEYS          42
bool RmlOverlay_BrowserActive();
const wchar_t *RmlOverlay_BrowserSearchText();
const wchar_t *RmlOverlay_BrowserPlaceholder();
const wchar_t *RmlOverlay_BrowserCountText();
bool RmlOverlay_BrowserSearchFocused();
int  RmlOverlay_BrowserChipCount();
int  RmlOverlay_BrowserChipSelectedSlot();
bool RmlOverlay_BrowserStripCanLeft();
bool RmlOverlay_BrowserStripCanRight();
const wchar_t *RmlOverlay_BrowserChipLabel(int slot);
const wchar_t *RmlOverlay_BrowserChipFlag(int slot);
bool RmlOverlay_BrowserKeyboardVisible();
int  RmlOverlay_BrowserKeyboardFocus();
const wchar_t *RmlOverlay_BrowserKeyLabel(int key);
const wchar_t *RmlOverlay_BrowserStripHint(int side);  // 0 = previous, 1 = next
const wchar_t *RmlOverlay_BrowserResetHint(int which); // 0 gamepad label, 1 keyboard label, 2 key
const wchar_t *RmlOverlay_BrowserRowFlag(int index);   // flag stem per menu_items[] slot, "" = none
const wchar_t *RmlOverlay_BrowserFlagDir();
// Kits tab, Team Kits editor — see KitEditorShared in cgfs16_overlay.cpp.
#define KIT_EDITOR_ROWS   6
#define KIT_EDITOR_LAYERS 3
bool RmlOverlay_KitEditorActive();
bool RmlOverlay_KitEditorEditable();
const wchar_t *RmlOverlay_KitEditorMessage();
const wchar_t *RmlOverlay_KitEditorSaveLabel();
const wchar_t *RmlOverlay_KitEditorRowName(int row);
const wchar_t *RmlOverlay_KitEditorBadge(int side);
const wchar_t *RmlOverlay_KitEditorTeamName(int side);
const wchar_t *RmlOverlay_KitEditorCrestPath(int side);
const wchar_t *RmlOverlay_KitEditorLayerPath(int side, int layer);
const wchar_t *RmlOverlay_KitEditorGkPath(int side);
const wchar_t *RmlOverlay_KitEditorRowValue(int side, int row);
bool RmlOverlay_KitEditorRowPending(int side, int row);
// Movies tab live video preview — see OverlayVideoShared's header comment in
// cgfs16_overlay.cpp. RmlOverlay_VideoPlaying() decides whether #hero-fade
// should be hidden (see below); RmlOverlay_SetVideoHeroRect (defined in
// cgfs16_rmlui.cpp, next to the code that actually draws the quad) is how
// this file hands over WHERE to draw it, computed from #hero-img-wrap's own
// RmlUi layout, which only this file has access to.
bool RmlOverlay_VideoPlaying();
void RmlOverlay_SetVideoHeroRect(bool visible, float x, float y, float w, float h);
const wchar_t *RmlOverlay_VideoMuteIconPath();
#define OVERLAY_VIDEO_W 560
#define OVERLAY_VIDEO_H 315

#define MAX_MENU_ITEMS    256
#define MAX_DASH_ITEMS    10
#define NUM_MENU_TABS     6
#define MAX_IMG           512
// Matches MAX_MENU_ITEMS, so the row pool is never what limits how many rows
// fit, whatever the screen size (a single-column list only ever needs enough
// slots to cover the tallest viewport).
#define ROW_POOL          256
// Navigate/Scroll/Close only — Select (A/Enter) and Tab (LB+RB / Left+Right)
// moved out of the bottom hint bar into contextual spots (hero button /
// selected-or-hovered row, and beside the tab strip respectively). See
// RmlMenu_Sync's hero-btn-icon / row-action-hint / tab-hint-l/r handling.
#define NUM_HINT_ITEMS    3
// Tab indices — must stay in sync with app.py's _overlay_tab_names ordering
// and menu.rml's #tab0..#tab5:
// ["dashboard", "scoreboards", "stadiums", "movies", "tvlogos", "kits"].
// The Dashboard tab (2026-12-17) went in first, so every other index moved up
// by one; Python and this DLL must ship in the same build.
#define TAB_DASHBOARD     0
#define TAB_SCOREBOARDS   1
// The only tab whose rows get a thumbnail image + taller row height.
#define TAB_STADIUMS      2
#define TAB_MOVIES        3
#define TAB_TVLOGOS       4
#define TAB_KITS          5

// Zoom+fade in/out played each time the menu opens/closes (#panel only —
// see the RmlMenu_Sync call site and ApplyPanelOpenAnim/ApplyPanelCloseAnim
// below). Deliberately NOT an RCSS `transition`: #panel's transform/opacity
// computed style survives Hide()/Show() as whatever the PREVIOUS session
// settled on — a `transition` declared here would tween FROM that stale
// settled value (e.g. an instant full-size flash on open, then a shrink-away
// in the wrong direction) rather than from a fresh pose, because RmlUi only
// ever diffs against the last value Context::Update() actually committed,
// hidden document or not — same category of hazard as g_gliderTabCache
// further down, just solved by manually driving every frame from a real
// elapsed-time clock instead of a write-once guard.
static bool g_panelOpenAnimActive = false;
static ULONGLONG g_panelOpenAnimStartTick = 0;
static const float PANEL_OPEN_ANIM_MS = 220.f;
static const float PANEL_OPEN_START_SCALE = 0.85f;
// Close animation: #panel shrinks/fades back out to the same pose the open
// animation starts from, slightly quicker than the open (snappier exit is
// the usual UI convention). Runs AFTER menu_visible has already flipped to
// 0 in shared memory — RmlMenu_Sync keeps the document Shown() and RmlUi
// content untouched (nothing has actually changed except #panel's own
// transform/opacity) until the animation finishes, only THEN calling
// Hide(). See RmlMenu_DocShown()/its call site in cgfs16_rmlui.cpp for why
// RmlOverlay_RenderFrame must keep invoking RmlMenu_Sync every frame while
// this is active, even though menu_visible itself already reads false.
static bool g_panelCloseAnimActive = false;
static ULONGLONG g_panelCloseAnimStartTick = 0;
static const float PANEL_CLOSE_ANIM_MS = 160.f;

static Rml::String WideToUtf8(const wchar_t *s) {
    if (!s || !s[0]) return Rml::String();
    int len = WideCharToMultiByte(CP_UTF8, 0, s, -1, nullptr, 0, nullptr, nullptr);
    if (len <= 0) return Rml::String();
    std::string out(len - 1, '\0');
    WideCharToMultiByte(CP_UTF8, 0, s, -1, out.data(), len, nullptr, nullptr);
    return Rml::String(out);
}

static void SetPx(Rml::Element *el, const char *prop, float px) {
    if (!el) return;
    char buf[24];
    snprintf(buf, sizeof(buf), "%.1fpx", px);
    el->SetProperty(prop, buf);
}
static void SetRectPx(Rml::Element *el, float left, float top, float w, float h) {
    SetPx(el, "left", left);
    SetPx(el, "top", top);
    SetPx(el, "width", w);
    SetPx(el, "height", h);
}
static void SetVisible(Rml::Element *el, bool visible, const char *shownDisplay = "block") {
    if (!el) return;
    el->SetProperty("display", visible ? shownDisplay : "none");
}

// Drives #panel's open-in zoom (see g_panelOpenAnimActive's comment for why
// this is a manual per-frame tween rather than an RCSS `transition`). Ease-
// out cubic: fast start, gentle settle into the final scale(1)/opacity(1)
// pose, which is set explicitly (rather than left at the last interpolated
// value) once t reaches 1 so floating-point drift never leaves the panel a
// hair short of fully opaque/full-size.
static void ApplyPanelOpenAnim(Rml::Element *el) {
    if (!el || !g_panelOpenAnimActive) return;
    float elapsedMs = (float)(GetTickCount64() - g_panelOpenAnimStartTick);
    float t = (std::min)(1.f, elapsedMs / PANEL_OPEN_ANIM_MS);
    float eased = 1.f - powf(1.f - t, 3.f);
    float scale = PANEL_OPEN_START_SCALE + (1.f - PANEL_OPEN_START_SCALE) * eased;
    char buf[32];
    if (t >= 1.f) {
        g_panelOpenAnimActive = false;
        el->SetProperty("transform", "none");
        el->SetProperty("opacity", "1");
        return;
    }
    snprintf(buf, sizeof(buf), "scale(%.4f)", scale);
    el->SetProperty("transform", buf);
    snprintf(buf, sizeof(buf), "%.4f", eased);
    el->SetProperty("opacity", buf);
}

// Drives #panel's close-out zoom — mirror of ApplyPanelOpenAnim, ease-in
// cubic (slow start, fast finish) shrinking/fading from the settled
// scale(1)/opacity(1) pose back down to PANEL_OPEN_START_SCALE/0. Returns
// true once the animation has finished (caller is then responsible for
// actually Hide()-ing the document — this function only ever touches
// #panel's own properties, never document visibility).
static bool ApplyPanelCloseAnim(Rml::Element *el) {
    if (!el) return true;
    float elapsedMs = (float)(GetTickCount64() - g_panelCloseAnimStartTick);
    float t = (std::min)(1.f, elapsedMs / PANEL_CLOSE_ANIM_MS);
    if (t >= 1.f) return true;
    float eased = t * t * t;
    float scale = 1.f - (1.f - PANEL_OPEN_START_SCALE) * eased;
    float opacity = 1.f - eased;
    char buf[32];
    snprintf(buf, sizeof(buf), "scale(%.4f)", scale);
    el->SetProperty("transform", buf);
    snprintf(buf, sizeof(buf), "%.4f", opacity);
    el->SetProperty("opacity", buf);
    return false;
}

// ---------------------------------------------------------------------------
// Hint definitions — duplicated from cgfs16_overlay.cpp's GpIcon/KeyIcon/
// kHints/kKeyHints (cgfs16_overlay.cpp:279-331) so this file can build icon
// <img> src paths and set each hint's label text once at load time. Small,
// static, transition-only duplication: DrawMenuOverlay11 (the source of
// truth for these tables today) gets deleted at cutover, at which point only
// this copy remains.
// ---------------------------------------------------------------------------
// GP_LT/GP_RT (triggers) and GP_LSS/GP_RSS (stick clicks, L3/R3): only the
// Team Kits editor's side and goalkeeper hints use them (SyncKitEditor).
enum GpIcon { GP_DPAD = 0, GP_RS, GP_LB, GP_RB, GP_A, GP_B, GP_X, GP_Y, GP_LT, GP_RT, GP_LSS, GP_RSS,
              GP_ICON_COUNT };
static const wchar_t * const kGpIconFiles[GP_ICON_COUNT] = {
    L"dpad.png", L"rs.png", L"lb.png", L"rb.png", L"a.png", L"b.png", L"x.png", L"y.png",
    L"lt.png", L"rt.png", L"lss.png", L"rss.png",
};
struct HintDef { int icons[2]; const wchar_t *description; };
// Tab (LB+RB) and Select (A) live beside the tab strip / hero button / row
// now — see RmlMenu_Sync — not in this bottom bar.
static const HintDef kGpHints[NUM_HINT_ITEMS] = {
    { { GP_DPAD, -1    }, L"Navigate" },
    { { GP_RS,   -1    }, L"Scroll"   },
    { { GP_B,    -1    }, L"Close"    },
};
enum KeyIcon { KEY_UP = 0, KEY_DOWN, KEY_LEFT, KEY_RIGHT, KEY_ENTER, KEY_ESC, KEY_MOUSE, KEY_ICON_COUNT };
static const wchar_t * const kKeyIconFiles[KEY_ICON_COUNT] = {
    L"up.png", L"down.png", L"left.png", L"right.png", L"enter.png", L"esc.png", L"mouse.png",
};
// Tab (Left+Right) and Select (Enter) live beside the tab strip / hero
// button / row now — see RmlMenu_Sync — not in this bottom bar.
static const HintDef kKeyHints[NUM_HINT_ITEMS] = {
    { { KEY_UP,    KEY_DOWN  }, L"Navigate" },
    { { KEY_MOUSE, -1        }, L"Scroll"   },
    { { KEY_ESC,   -1        }, L"Close"    },
};

// ---------------------------------------------------------------------------
// Module state
// ---------------------------------------------------------------------------
static Rml::ElementDocument *g_menuDoc = nullptr;
static bool g_menuDocShown = false;

static Rml::Element *g_panel = nullptr;
static Rml::Element *g_panelAccent = nullptr;
static Rml::Element *g_brandTitle = nullptr;
// Bottom-right corner resize handle — see g_panelUserPositioned above.
static Rml::Element *g_resizeGrip = nullptr;
static Rml::Element *g_tabStrip = nullptr;
static Rml::Element *g_tabGlider = nullptr;
static Rml::Element *g_tab[NUM_MENU_TABS] = {};
static Rml::Element *g_contentBg = nullptr;
static Rml::Element *g_wizardHeader = nullptr;
static Rml::Element *g_wizardHeaderText = nullptr;
static Rml::Element *g_listArea = nullptr;
static Rml::Element *g_row[ROW_POOL] = {};
// .row-text/.row-thumb children (Phase 3) — text is set on g_rowText, not
// g_row itself, because SetInnerRML replaces ALL children of its target,
// which would wipe out the sibling <img class="row-thumb"> every frame.
static Rml::Element *g_rowText[ROW_POOL] = {};
static Rml::Element *g_rowThumb[ROW_POOL] = {};
// .row-flag (F12 Stadiums under All): the country flag before the name.
static const int     BROWSER_ROW_FLAG_FILE = 16;   // "<iso>.png"
static Rml::Element *g_rowFlag[ROW_POOL] = {};
static wchar_t        g_rowFlagLoaded[ROW_POOL][MAX_IMG] = {};
static int            g_rowFlagShown[ROW_POOL];
static std::wstring  g_rowTextCache[ROW_POOL];
static std::wstring  g_rowThumbPathLoaded[ROW_POOL];
static bool           g_rowShown[ROW_POOL] = {};
static bool           g_rowSelected[ROW_POOL] = {};
static bool           g_rowStadiumStyled[ROW_POOL] = {};
static Rml::Element *g_emptyState = nullptr;
static Rml::Element *g_loadingSpinner = nullptr;
static Rml::Element *g_scrollTrack = nullptr;
static Rml::Element *g_scrollThumb = nullptr;
static Rml::Element *g_splitPreview = nullptr;
static Rml::Element *g_previewImg = nullptr;
static wchar_t        g_previewPathLoaded[MAX_IMG] = {};
// Movies tab live video hero — g_heroImgWrap's own absolute layout rect is
// where RmlMenu_Sync computes the letterboxed video quad position/size to
// hand to RmlOverlay_SetVideoHeroRect (cgfs16_rmlui.cpp); g_heroFade (the
// title-legibility gradient normally overlaid on a static preview image, see
// menu.rml's #hero-fade) is hidden while a video is actively playing, since
// the quad is drawn AFTER Context::Render() and would otherwise sit on top
// of it with nothing left to fade.
static Rml::Element *g_heroImgWrap = nullptr;
static Rml::Element *g_heroFade = nullptr;
// Hero panel enrichment (Phase 3): title mirrors the selected item's own row
// text (no separate data source exists for a "tag"/description beyond the
// item name — see the Phase 3 plan notes on this gap, deliberately not
// faked here). g_heroBtn fires EVK_HERO_ACTIVATE on click — activates the
// already-selected item immediately, unlike a row Click (which only selects;
// activation there needs a second click/dblclick).
static Rml::Element *g_heroTitle = nullptr;
static Rml::Element *g_heroBtn = nullptr;
static Rml::Element *g_heroBtnIcon = nullptr;
static wchar_t        g_heroBtnIconLoaded[MAX_IMG] = {};
static std::wstring  g_heroTitleTextLoaded;
// Movies tab mute toggle beside #hero-btn (see menu.rml's #hero-mute-btn) —
// g_heroMuteIcon is the mute.png/unmute.png state icon (full path handed
// over by Python, RmlOverlay_VideoMuteIconPath(), reload-on-change cached
// the same way g_previewImg's imgPath is); g_heroMuteGpIcon is the small
// gamepad-X hint badge beside it, shown only in gamepad mode (dir+filename
// composed via SetIconSrcCached, same as g_heroBtnIcon's A/Enter swap).
static Rml::Element *g_heroMuteBtn = nullptr;
static Rml::Element *g_heroMuteIcon = nullptr;
static wchar_t        g_heroMuteIconPathLoaded[MAX_IMG] = {};
static Rml::Element *g_heroMuteGpIcon = nullptr;
static wchar_t        g_heroMuteGpIconLoaded[MAX_IMG] = {};
// .hero-pressed mirrors real mouse :active for the keyboard/gamepad
// "activate" inputs (Enter/A), which never touch RmlUi's own :active
// pseudo-class since they're not a mouse button. Cached to avoid redundant
// SetClass calls, same pattern as g_tabActiveCache/g_tabOnGliderCache.
// (There used to also be a .hero-highlight, forcing a permanent :hover-like
// glow for the whole time gamepadMode was true — removed 2026-09-15, see
// the fuller comment at its former SetClass call site further down.)
static bool g_heroPressedCache = false;
// Floating "press A/Enter" icon for tabs with no hero button (Movies is the
// only one left, see showSplit) — attached to whichever row is hovered
// (mouse) or, failing that, the keyboard/gamepad-selected row. See its
// handling in RmlMenu_Sync's row loop.
static Rml::Element *g_rowActionHint = nullptr;
static wchar_t        g_rowActionHintIconLoaded[MAX_IMG] = {};
// L/R (gamepad) or Left/Right (keyboard) tab-switch hints, flanking the tab
// strip rather than living in the bottom hint bar.
static Rml::Element *g_tabHintL = nullptr;
static Rml::Element *g_tabHintR = nullptr;
static wchar_t        g_tabHintLIconLoaded[MAX_IMG] = {};
static wchar_t        g_tabHintRIconLoaded[MAX_IMG] = {};
// F12 Stadiums list step (menu.rml's #stadium-search, #stadium-count,
// #country-strip and #osk), filled by SyncStadiumBrowser from
// StadiumBrowserShared. Optional like the Team Kits editor: one missing
// element disables the browser as a whole (the list still works).
static Rml::Element *g_stadiumSearch = nullptr;
static Rml::Element *g_searchIcon = nullptr;
static Rml::Element *g_searchText = nullptr;
static Rml::Element *g_searchPlaceholder = nullptr;
static Rml::Element *g_searchCaret = nullptr;
static Rml::Element *g_stadiumCount = nullptr;
static Rml::Element *g_countryStrip = nullptr;
static Rml::Element *g_stripLeft = nullptr;
static Rml::Element *g_stripRight = nullptr;
static Rml::Element *g_chip[MAX_COUNTRY_CHIPS] = {};
static Rml::Element *g_chipFlag[MAX_COUNTRY_CHIPS] = {};
static Rml::Element *g_chipLabel[MAX_COUNTRY_CHIPS] = {};
static Rml::Element *g_osk = nullptr;
static Rml::Element *g_oskKey[OSK_KEYS] = {};
// Previous/next country hints at the ends of the strip: LT/RT glyphs with a
// gamepad, PgUp/PgDn keycaps with the keyboard. Optional on their own (a
// menu.rml without them still gets the strip, just no hint).
static Rml::Element *g_stripHint[2] = {};
static Rml::Element *g_stripHintIcon[2] = {};
static Rml::Element *g_stripHintCap[2] = {};
static wchar_t        g_stripHintIconLoaded[2][MAX_IMG] = {};
static std::wstring   g_stripHintCapCache[2];
static int            g_stripHintIconShown[2] = {-1, -1}, g_stripHintCapShown[2] = {-1, -1};
// "Reset filters" hint at the right of the search field: Y glyph + "Hold:
// reset filters" with a gamepad, Del keycap + "Reset filters" with the
// keyboard; hidden while nothing is filtered. Optional like the strip hints.
static Rml::Element *g_resetHint = nullptr, *g_resetHintIcon = nullptr;
static Rml::Element *g_resetHintCap = nullptr, *g_resetHintLabel = nullptr;
static wchar_t        g_resetHintIconLoaded[MAX_IMG] = {};
static std::wstring   g_resetHintCapCache, g_resetHintLabelCache;
static int            g_resetHintShown = -1, g_resetHintIconShown = -1, g_resetHintCapShown = -1;
static bool           g_browserReady = false;
static wchar_t        g_searchIconLoaded[MAX_IMG] = {};
static std::wstring   g_searchTextCache, g_searchPlaceholderCache, g_countTextCache;
static std::wstring   g_chipLabelCache[MAX_COUNTRY_CHIPS], g_chipFlagCache[MAX_COUNTRY_CHIPS];
static std::wstring   g_oskKeyLabelCache[OSK_KEYS];
// SetVisibleCached/SetClassCached states (-1 = not applied yet); reset in
// RmlMenu_Load together with the elements they describe.
static int g_browserShown = -1, g_oskShown = -1, g_searchFocused = -1;
static int g_placeholderShown = -1, g_caretShown = -1, g_searchIconShown = -1;
static int g_stripLeftOff = -1, g_stripRightOff = -1;
static int g_chipShown[MAX_COUNTRY_CHIPS], g_chipSelected[MAX_COUNTRY_CHIPS];
static int g_oskKeyFocused[OSK_KEYS];
static float g_oskLaidOutW = -1.f;
static Rml::Element *g_dashboard = nullptr;
static Rml::Element *g_dashScore = nullptr;
static Rml::Element *g_homeCrest = nullptr;
static Rml::Element *g_awayCrest = nullptr;
static wchar_t        g_homeCrestPathLoaded[MAX_IMG] = {};
static wchar_t        g_awayCrestPathLoaded[MAX_IMG] = {};
static Rml::Element *g_dashScoreText = nullptr;
static Rml::Element *g_dashTimeText = nullptr;
static Rml::Element *g_dashLine[MAX_DASH_ITEMS] = {};

static Rml::Element *g_hintKeyRow = nullptr;
static Rml::Element *g_hintGpRow = nullptr;
static Rml::Element *g_hintKeyIcon1[NUM_HINT_ITEMS] = {};
static Rml::Element *g_hintKeyIcon2[NUM_HINT_ITEMS] = {};
static Rml::Element *g_hintGpIcon1[NUM_HINT_ITEMS] = {};
static Rml::Element *g_hintGpIcon2[NUM_HINT_ITEMS] = {};
static wchar_t        g_gpIconDirLoaded[MAX_IMG] = {};
static wchar_t        g_keyIconDirLoaded[MAX_IMG] = {};
// The "Close" hint item (index 2 in both kKeyHints/kGpHints below) doubles as
// a clickable button — same close/back action as the Esc key / gamepad B
// button, reported via EVK_CLOSE_CLICK. Captured from the same hintkey2/
// hintgp2 lookup the icon/label loop already does below, just kept around
// instead of discarded, so MenuEventListener can compare against them.
static Rml::Element *g_hintCloseKey = nullptr;
static Rml::Element *g_hintCloseGp = nullptr;

static bool g_tabActiveCache[NUM_MENU_TABS] = {};
// Distinct from g_tabActiveCache: .active marks the real selected tab
// (unaffected by hover), .on-glider marks whichever tab the glider is
// CURRENTLY sitting under (hovered tab if any, else the active tab) — the
// one that gets the dark on-glider text color. Mirrors overlay.html's own
// split between `.tab-btn.active` and the hover-driven text-color rules
// (see the glider-position block below for the hover-detection logic that
// feeds this).
static bool g_tabOnGliderCache[NUM_MENU_TABS] = {};
static long g_lastActiveTabForClear = -1;
// Last gliderTab (hovered-or-active tab index)/tabStripW the glider's
// C++-driven tween (see RetargetTabGliderAnim/ApplyTabGliderAnim further
// down) was last retargeted for — just a plain "did the desired slot
// change" check so RetargetTabGliderAnim is only called on an actual
// change, not every frame; g_gliderTabCache < 0 also doubles as the
// "never positioned yet" sentinel RetargetTabGliderAnim checks to skip
// animating in from (0,0) on the menu's very first open.
static long g_gliderTabCache = -1;
static float g_gliderTabStripWCache = -1.f;

// Tab-glider slide — manual per-frame tween, same reasoning as
// ApplyPanelOpenAnim/g_panelOpenAnimActive's comment further up: RCSS
// `transition` only fires from ElementStyle::TransitionPropertyChanges,
// which runs on a stylesheet-DEFINITION change (a class/pseudo-class toggle
// causing different RCSS rules to match) — never for a plain inline
// SetProperty() call, which is exactly what SetRectPx does every time this
// element needs to move. A `transition` declared on #tab-glider in menu.rml
// would (and did, before this) have zero actual effect. 300ms ease-out-cubic
// approximates overlay.html's own `transition: all 0.3s cubic-bezier(0.25,
// 1, 0.5, 1)` — RCSS has no arbitrary-bezier support to match it exactly
// (see the file's other cubic-bezier comments), and this is plain C++ now
// anyway, not RCSS, so there's no keyword-table restriction left to work
// around; ease-out-cubic is simply the same curve already used above.
static bool      g_gliderAnimActive = false;
static ULONGLONG g_gliderAnimStartTick = 0;
static float     g_gliderAnimStartLeft = 0.f, g_gliderAnimStartWidth = 0.f;
static float     g_gliderAnimTargetLeft = 0.f, g_gliderAnimTargetWidth = 0.f;
static const float GLIDER_ANIM_MS = 300.f;

// Starts (or redirects) the glider's slide toward (targetLeft, targetWidth).
// Called only when the target actually changed (see RmlMenu_Sync's
// gliderTab/tabStripW guard) — redirecting mid-flight (e.g. the mouse
// sweeps from tab 1 straight to tab 3 before the first slide finishes)
// captures wherever THIS leg had actually eased to as the new leg's start,
// rather than snapping back to the old target first — same "redirect
// smoothly, don't snap" principle as g_panelCloseAnimActive's reopen-cancel
// handling further up.
static void RetargetTabGliderAnim(float targetLeft, float targetWidth) {
    float curLeft = g_gliderAnimTargetLeft;
    float curWidth = g_gliderAnimTargetWidth;
    bool firstEver = (g_gliderTabCache < 0);
    if (g_gliderAnimActive) {
        float elapsedMs = (float)(GetTickCount64() - g_gliderAnimStartTick);
        float t = (std::min)(1.f, elapsedMs / GLIDER_ANIM_MS);
        float eased = 1.f - powf(1.f - t, 3.f);
        curLeft  = g_gliderAnimStartLeft  + (g_gliderAnimTargetLeft  - g_gliderAnimStartLeft)  * eased;
        curWidth = g_gliderAnimStartWidth + (g_gliderAnimTargetWidth - g_gliderAnimStartWidth) * eased;
    }
    g_gliderAnimStartLeft   = curLeft;
    g_gliderAnimStartWidth  = curWidth;
    g_gliderAnimTargetLeft  = targetLeft;
    g_gliderAnimTargetWidth = targetWidth;
    if (firstEver) {
        // No previous position to slide from — snap straight to the
        // initial slot instead of visibly sliding in from (0,0) the first
        // time the menu ever opens.
        g_gliderAnimActive = false;
    } else {
        g_gliderAnimStartTick = GetTickCount64();
        g_gliderAnimActive = true;
    }
}

// Renders this frame's eased in-flight rect, or the settled target once the
// slide has finished (or never started) — called unconditionally every
// frame RmlMenu_Sync runs, same pattern as ApplyPanelOpenAnim; harmless to
// keep re-applying the same settled value every frame once t reaches 1,
// same as every other per-frame geometry call in this file.
static void ApplyTabGliderAnim(Rml::Element *el, float height) {
    if (!el) return;
    if (g_gliderAnimActive) {
        float elapsedMs = (float)(GetTickCount64() - g_gliderAnimStartTick);
        float t = (std::min)(1.f, elapsedMs / GLIDER_ANIM_MS);
        if (t >= 1.f) {
            g_gliderAnimActive = false;
        } else {
            float eased = 1.f - powf(1.f - t, 3.f);
            float left  = g_gliderAnimStartLeft  + (g_gliderAnimTargetLeft  - g_gliderAnimStartLeft)  * eased;
            float width = g_gliderAnimStartWidth + (g_gliderAnimTargetWidth - g_gliderAnimStartWidth) * eased;
            SetRectPx(el, left, 0.f, width, height);
            return;
        }
    }
    SetRectPx(el, g_gliderAnimTargetLeft, 0.f, g_gliderAnimTargetWidth, height);
}

// Kits tab, Team Kits editor (menu.rml's #kit-editor, drawn by SyncKitEditor
// below in place of the list/scrollbar/hero preview). Optional: a menu.rml
// without it just never shows the editor.
// Height / width of a kit drawing — kit_classic_art.ART_ASPECT; every garment
// layer has the whole drawing's size, so one box fits all three.
static const float KIT_ART_ASPECT = 1.2f;
struct KitSideUi {
    Rml::Element *root = nullptr, *crest = nullptr, *badge = nullptr, *team = nullptr;
    Rml::Element *stage = nullptr, *figure = nullptr, *gk = nullptr;
    Rml::Element *layer[KIT_EDITOR_LAYERS] = {};
    Rml::Element *row[KIT_EDITOR_ROWS] = {}, *left[KIT_EDITOR_ROWS] = {}, *right[KIT_EDITOR_ROWS] = {};
    Rml::Element *name[KIT_EDITOR_ROWS] = {}, *value[KIT_EDITOR_ROWS] = {};
    Rml::Element *save = nullptr, *saveIcon = nullptr, *saveLabel = nullptr;
    // Gamepad-only hints: LT/RT (focus this side) in the head, LS/RS click
    // (cycle this side's goalkeeper) on the goalkeeper row. Optional: a
    // menu.rml without them just shows no hint.
    Rml::Element *sideHint = nullptr, *gkHint = nullptr;
    wchar_t sideHintLoaded[MAX_IMG] = {}, gkHintLoaded[MAX_IMG] = {};
    int sideHintShown = -1, gkHintShown = -1;
    // Reload-on-change caches (same idea as g_rowTextCache/g_previewPathLoaded):
    // a text/src/class is only touched when what Python wrote differs.
    std::wstring badgeText, teamText, crestPath, gkPath, saveText;
    std::wstring layerPath[KIT_EDITOR_LAYERS];
    std::wstring nameText[KIT_EDITOR_ROWS], valueText[KIT_EDITOR_ROWS];
    wchar_t saveIconLoaded[MAX_IMG] = {};
    int shown = -1, focused = -1, savePressed = -1;
    int rowFocused[KIT_EDITOR_ROWS] = {-1, -1, -1, -1, -1, -1};
    int rowPending[KIT_EDITOR_ROWS] = {-1, -1, -1, -1, -1, -1};
    float figW = -1.f, figH = -1.f;
};
static Rml::Element *g_kitEditor = nullptr;
static Rml::Element *g_kitMessage = nullptr;
static KitSideUi      g_kitSides[2];
static bool           g_kitEditorReady = false;
static int            g_kitEditorShown = -1, g_kitMessageShown = -1, g_kitReadonly = -1;
static std::wstring   g_kitMessageText;

// F12 Dashboard tab (#dash-tab, TAB_DASHBOARD) — filled from the
// DashboardShared block (cgfs16_dashboard_shared.h). Optional like the kit
// editor: one missing id disables the tab's content (the tab itself still
// exists, it just shows nothing). Children of repeated rows are found with
// QuerySelector on their row root, so menu.rml only needs ids on the roots.
struct DashCardUi { Rml::Element *root, *icon, *label, *badge, *value, *detail, *thumbWrap, *thumb; };
struct DashStatusUi { Rml::Element *root, *label, *value, *bar, *fill; };
struct DashPlugUi { Rml::Element *root, *dot, *name, *info, *state; };
struct DashFeedUi { Rml::Element *root, *time, *text; };
struct DashPadUi { Rml::Element *root, *slot, *name, *info, *state; };
struct DashModUi { Rml::Element *root, *group, *label; };
struct DashOptUi { Rml::Element *root, *label; };
// settings rows (= overlay_dashboard_nav.SETTING_*): 0 = always open on Dashboard
// (switch), 1 = pause movie preview (switch), 2 = panel opacity (slider)
#define DASH_OPTS 3
#define DASH_OPT_OPEN_ON_DASH 0
#define DASH_OPT_PAUSE_MOVIE 1
#define DASH_OPT_OPACITY 2
static Rml::Element *g_dashTab = nullptr;
static Rml::Element *g_dtTitle[DASH_SECTIONS] = {};
static Rml::Element *g_dtStatusDot = nullptr, *g_dtStatusText = nullptr, *g_dtStatusDetail = nullptr;
static Rml::Element *g_dtMatchTitle = nullptr, *g_dtHomeName = nullptr, *g_dtAwayName = nullptr;
static Rml::Element *g_dtHomeCrest = nullptr, *g_dtAwayCrest = nullptr, *g_dtScore = nullptr, *g_dtClock = nullptr;
static Rml::Element *g_dtFootL = nullptr, *g_dtFootR = nullptr;
static Rml::Element *g_dtStadiumImg = nullptr, *g_dtPluginsNote = nullptr, *g_dtPlugMore = nullptr, *g_dtPluginsEmpty = nullptr;
static Rml::Element *g_dtPadNote[DASH_PAD_NOTES] = {};
static DashStatusUi g_dtStatus[DASH_STATUS_ROWS] = {};
static DashCardUi   g_dtCard[DASH_CARDS] = {};
static DashPlugUi   g_dtPlug[DASH_PLUGINS] = {};
static DashFeedUi   g_dtFeed[DASH_FEED] = {};
static DashPadUi    g_dtPad[DASH_PADS] = {};
static DashModUi    g_dtMod[DASH_MODULES] = {};
static DashOptUi    g_dtOpt[DASH_OPTS] = {};
static Rml::Element *g_dtModTitle = nullptr, *g_dtSetTitle = nullptr;
static Rml::Element *g_dtOpacity = nullptr, *g_dtOpacityValue = nullptr;   // <input type="range">, "85%"
static int          g_dtModSelected[DASH_MODULES];
static int          g_dtOptSelected[DASH_OPTS] = { -1, -1, -1 };
static long         g_dtOpacityShown = -1;      // value last put into #dt-opacity / #dt-opacity-value
static long         g_panelOpacityApplied = -1; // #panel background alpha last set (0 = menu.rml's own)
static bool         g_dashReady = false;
static int          g_dashTabShown = -1;
static int          g_dtCardSelected[DASH_CARDS] = { -1, -1, -1, -1, -1, -1, -1 };
// .selected caches of the list rows (filled with -1 in RmlMenu_Load) and the
// focus code (DashboardShared.focus) last applied; LONG_MIN = apply again.
static int          g_dtPlugSelected[DASH_PLUGINS];
static int          g_dtFeedSelected[DASH_FEED];
static long         g_dtFocusApplied = LONG_MIN;
// Hint bar Dashboard action item ("Open tab" / "Toggle" / "Adjust", see
// DashFocusAction), shown while the focused element does something.
static Rml::Element *g_hintOpenKey = nullptr, *g_hintOpenGp = nullptr;
static Rml::Element *g_hintOpenKeyIcon = nullptr, *g_hintOpenGpIcon = nullptr, *g_hintOpenKeyIcon2 = nullptr;
static Rml::Element *g_hintOpenKeyLabel = nullptr, *g_hintOpenGpLabel = nullptr;
static wchar_t      g_hintOpenKeyIconLoaded[MAX_IMG] = {}, g_hintOpenGpIconLoaded[MAX_IMG] = {};
static wchar_t      g_hintOpenKeyIcon2Loaded[MAX_IMG] = {};
static int          g_hintActionShown = -1;
static int          g_dtCardClickable[DASH_CARDS] = { -1, -1, -1, -1, -1, -1, -1 };
static int          g_dtScoreShown = -1;
// Last stable copy of the block (seqlock reader, RmlOverlay_DashboardSnapshot)
// — 14.8 KB, static so it never sits on the render thread's stack.
static DashboardShared g_dashSnap;
static long         g_dashSnapSeq = 0;
static std::wstring g_dtCardIconPath[DASH_CARDS];
static std::wstring g_dtCardThumbPath[DASH_CARDS];   // .dt-thumb src (cards 1..6; card 0 has the stadium preview)
static int          g_dtCardThumbShown[DASH_CARDS] = { -1, -1, -1, -1, -1, -1, -1 };
static std::wstring g_dtHomeCrestPath, g_dtAwayCrestPath, g_dtStadiumImgPath, g_dtScoreText, g_dtClockText;

// Phase 2 Step 4: click/scroll event reporting state.
// g_rowAbsIndex[k] = the ABSOLUTE index (into the current tab's full item
// list, not just the visible window) that row pool slot k currently shows —
// refreshed every frame in RmlMenu_Sync's row loop, read back when a Click
// fires on that row. windowBase/scrollOffset/totalCount/visibleRows are
// cached the same way so the scrollbar handlers below (which run from an
// event callback, not from RmlMenu_Sync's own call stack) can convert a
// drag/click position into an absolute scroll target without re-deriving
// the whole layout.
static long g_rowAbsIndex[ROW_POOL] = {};
static long g_cachedTotalCount = 0;
static long g_cachedVisibleRows = 1;
static long g_cachedWindowBase = 0;
static long g_cachedScrollOffset = 0;
// Where within the thumb the drag grabbed it (Dragstart), so Drag doesn't
// snap the thumb's top edge to the cursor — same anchor technique as
// RmlUi's own built-in scrollbar (Source/Core/WidgetScroll.cpp).
static float g_thumbDragAnchorY = 0.f;

// User-driven panel move/resize (drag #brand-title to move, #resize-grip's
// bottom-right corner to resize) — "window" behavior layered on top of the
// panel geometry block's normal auto-centered/ratio-sized default. Until
// the user actually drags something, g_panelUserPositioned stays false and
// RmlMenu_Sync keeps computing mx/my/MW/MH the original way; the first
// Dragstart on either handle seeds these from the panel's own current
// (auto) box via GetAbsoluteOffset()/GetBox() so nothing jumps, then every
// later frame uses (and re-clamps, in case the game's output resolution
// changed) these instead. Persists for the rest of the DLL's lifetime,
// including across menu close/reopen — same "remember where I left it"
// expectation as a real desktop window, not reset per-open.
static bool  g_panelUserPositioned = false;
static float g_panelUserX = 0.f, g_panelUserY = 0.f;
static float g_panelUserW = 0.f, g_panelUserH = 0.f;
// Offset from the mouse to the panel's top-left at move-Dragstart, so Drag
// doesn't snap the panel's corner to the cursor — same anchor technique as
// g_thumbDragAnchorY above.
static float g_panelDragAnchorX = 0.f, g_panelDragAnchorY = 0.f;
// Panel size + mouse position at resize-Dragstart; Drag then applies the
// mouse's delta from these on top of the starting size, so growth tracks
// the corner precisely instead of jumping to (mouse - grip's own origin).
static float g_panelResizeStartMouseX = 0.f, g_panelResizeStartMouseY = 0.f;
static float g_panelResizeStartW = 0.f, g_panelResizeStartH = 0.f;

// Reports every raw click as item_click/tab_click/scroll_to over the
// menu_event_* "last event wins" slot — never distinguishes click vs.
// double-click itself (see the migration plan's "C++ listens only to
// RmlUi's Click event, never Dblclick" note): Python's own, unchanged
// double-click detection in _handle_rmlui_menu_event keeps deciding
// select-vs-activate, exactly as it already does for the old renderer's
// mouse hit-testing.
class MenuEventListener : public Rml::EventListener {
public:
    void ProcessEvent(Rml::Event &event) override;
};
static MenuEventListener g_menuEventListener;

// Sets a single standalone icon <img>'s src to "<iconDir>\<iconFile>",
// skipping the SetAttribute call (which triggers a real texture load) when
// the resolved path already matches *cache — used for the hero-btn/row-
// action/tab-hint icons, which (unlike RmlMenu_LoadIconRow's fixed hint-bar
// icons) switch file every time input_mode flips between keyboard and
// gamepad, so this runs every frame rather than only when iconDir changes.
static void SetIconSrcCached(Rml::Element *el, wchar_t *cache, size_t cacheLen,
                              const wchar_t *iconDir, const wchar_t *iconFile) {
    if (!el || !iconDir || !iconDir[0] || !iconFile) return;
    size_t dirLen = wcslen(iconDir);
    bool hasSlash = dirLen > 0 && (iconDir[dirLen - 1] == L'\\' || iconDir[dirLen - 1] == L'/');
    wchar_t path[MAX_IMG] = {};
    _snwprintf_s(path, MAX_IMG, _TRUNCATE, hasSlash ? L"%s%s" : L"%s\\%s", iconDir, iconFile);
    if (wcscmp(path, cache) != 0) {
        wcsncpy_s(cache, cacheLen, path, _TRUNCATE);
        el->SetAttribute("src", WideToUtf8(path));
    }
}

static bool RmlMenu_LoadIconRow(Rml::Element *(&icon1)[NUM_HINT_ITEMS],
                                 Rml::Element *(&icon2)[NUM_HINT_ITEMS],
                                 const HintDef *hints,
                                 const wchar_t * const *iconFiles,
                                 const wchar_t *iconDir) {
    if (!iconDir || !iconDir[0]) return false;
    size_t dirLen = wcslen(iconDir);
    bool hasSlash = dirLen > 0 && (iconDir[dirLen - 1] == L'\\' || iconDir[dirLen - 1] == L'/');
    for (int i = 0; i < NUM_HINT_ITEMS; i++) {
        for (int k = 0; k < 2; k++) {
            Rml::Element *img = (k == 0) ? icon1[i] : icon2[i];
            if (!img) continue;
            int iconIdx = hints[i].icons[k];
            if (iconIdx < 0) {
                img->SetProperty("display", "none");
                continue;
            }
            wchar_t path[MAX_IMG] = {};
            _snwprintf_s(path, MAX_IMG, _TRUNCATE, hasSlash ? L"%s%s" : L"%s\\%s",
                         iconDir, iconFiles[iconIdx]);
            img->SetAttribute("src", WideToUtf8(path));
            img->SetProperty("display", "block");
        }
    }
    return true;
}

bool RmlMenu_Load(Rml::Context *context, const Rml::String &content_dir) {
    if (!context || content_dir.empty()) {
        Log("[RmlMenu] Load: empty context or content_dir");
        return false;
    }
    Rml::String path = content_dir + "\\menu.rml";
    g_menuDoc = context->LoadDocument(path);
    if (!g_menuDoc) {
        Log("[RmlMenu] LoadDocument failed for '%s'", path.c_str());
        return false;
    }

    g_panel = g_menuDoc->GetElementById("panel");
    g_panelAccent = g_menuDoc->GetElementById("panel-accent");
    g_brandTitle = g_menuDoc->GetElementById("brand-title");
    g_resizeGrip = g_menuDoc->GetElementById("resize-grip");
    g_tabStrip = g_menuDoc->GetElementById("tabstrip");
    g_tabGlider = g_menuDoc->GetElementById("tab-glider");
    for (int i = 0; i < NUM_MENU_TABS; i++) {
        char idBuf[8];
        snprintf(idBuf, sizeof(idBuf), "tab%d", i);
        g_tab[i] = g_menuDoc->GetElementById(idBuf);
    }
    g_tabHintL = g_menuDoc->GetElementById("tab-hint-l");
    g_tabHintR = g_menuDoc->GetElementById("tab-hint-r");
    // F12 Stadiums list step — optional, see g_browserReady.
    g_stadiumSearch = g_menuDoc->GetElementById("stadium-search");
    g_stadiumCount = g_menuDoc->GetElementById("stadium-count");
    g_countryStrip = g_menuDoc->GetElementById("country-strip");
    g_stripLeft = g_menuDoc->GetElementById("strip-left");
    g_stripRight = g_menuDoc->GetElementById("strip-right");
    g_osk = g_menuDoc->GetElementById("osk");
    for (int s = 0; s < 2; s++) {
        g_stripHint[s] = g_menuDoc->GetElementById(s ? "strip-hint-r" : "strip-hint-l");
        g_stripHintIcon[s] = g_stripHint[s] ? g_stripHint[s]->QuerySelector("img") : nullptr;
        g_stripHintCap[s] = g_stripHint[s] ? g_stripHint[s]->QuerySelector(".keycap") : nullptr;
        if (!g_stripHintIcon[s] || !g_stripHintCap[s]) g_stripHint[s] = nullptr;
        g_stripHintIconLoaded[s][0] = L'\0';
        g_stripHintCapCache[s].clear();
        g_stripHintIconShown[s] = g_stripHintCapShown[s] = -1;
    }
    g_resetHint = g_stadiumSearch ? g_stadiumSearch->QuerySelector(".reset-hint") : nullptr;
    g_resetHintIcon = g_resetHint ? g_resetHint->QuerySelector("img") : nullptr;
    g_resetHintCap = g_resetHint ? g_resetHint->QuerySelector(".keycap") : nullptr;
    g_resetHintLabel = g_resetHint ? g_resetHint->QuerySelector(".label") : nullptr;
    if (!g_resetHintIcon || !g_resetHintCap || !g_resetHintLabel) g_resetHint = nullptr;
    g_resetHintIconLoaded[0] = L'\0';
    g_resetHintCapCache.clear();
    g_resetHintLabelCache.clear();
    g_resetHintShown = g_resetHintIconShown = g_resetHintCapShown = -1;
    if (g_stadiumSearch) {
        g_searchIcon = g_stadiumSearch->QuerySelector(".search-icon");
        g_searchText = g_stadiumSearch->QuerySelector(".text");
        g_searchPlaceholder = g_stadiumSearch->QuerySelector(".placeholder");
        g_searchCaret = g_stadiumSearch->QuerySelector(".caret");
    }
    g_browserReady = g_stadiumSearch && g_searchIcon && g_searchText && g_searchPlaceholder && g_searchCaret &&
                     g_stadiumCount && g_countryStrip && g_stripLeft && g_stripRight && g_osk;
    for (int i = 0; i < MAX_COUNTRY_CHIPS; i++) {
        char idBuf[12];
        snprintf(idBuf, sizeof(idBuf), "chip%d", i);
        g_chip[i] = g_menuDoc->GetElementById(idBuf);
        g_chipFlag[i] = g_chip[i] ? g_chip[i]->QuerySelector(".flag") : nullptr;
        g_chipLabel[i] = g_chip[i] ? g_chip[i]->QuerySelector(".chip-label") : nullptr;
        if (!g_chip[i] || !g_chipFlag[i] || !g_chipLabel[i]) g_browserReady = false;
        g_chipShown[i] = g_chipSelected[i] = -1;
        g_chipLabelCache[i].clear();
        g_chipFlagCache[i].clear();
    }
    for (int i = 0; i < OSK_KEYS; i++) {
        char idBuf[12];
        snprintf(idBuf, sizeof(idBuf), "key%d", i);
        g_oskKey[i] = g_menuDoc->GetElementById(idBuf);
        if (!g_oskKey[i]) g_browserReady = false;
        g_oskKeyFocused[i] = -1;
        g_oskKeyLabelCache[i].clear();
    }
    g_browserShown = g_oskShown = g_searchFocused = -1;
    g_placeholderShown = g_caretShown = g_searchIconShown = -1;
    g_stripLeftOff = g_stripRightOff = -1;
    g_oskLaidOutW = -1.f;
    g_searchIconLoaded[0] = L'\0';
    g_searchTextCache.clear();
    g_searchPlaceholderCache.clear();
    g_countTextCache.clear();
    if (!g_browserReady) Log("[RmlMenu] stadium search/country strip elements missing - disabled");
    g_contentBg = g_menuDoc->GetElementById("content-bg");
    g_wizardHeader = g_menuDoc->GetElementById("wizard-header");
    g_wizardHeaderText = g_menuDoc->GetElementById("wizard-header-text");
    g_listArea = g_menuDoc->GetElementById("list-area");
    for (int i = 0; i < ROW_POOL; i++) {
        char idBuf[8];
        snprintf(idBuf, sizeof(idBuf), "row%d", i);
        g_row[i] = g_menuDoc->GetElementById(idBuf);
        if (g_row[i]) {
            g_rowText[i]  = g_row[i]->QuerySelector(".row-text");
            g_rowThumb[i] = g_row[i]->QuerySelector(".row-thumb");
            g_rowFlag[i]  = g_row[i]->QuerySelector(".row-flag");
        }
        g_rowFlagLoaded[i][0] = L'\0';
        g_rowFlagShown[i] = -1;
    }
    g_emptyState = g_menuDoc->GetElementById("empty-state");
    g_rowActionHint = g_menuDoc->GetElementById("row-action-hint");
    g_loadingSpinner = g_menuDoc->GetElementById("loading-spinner");
    g_scrollTrack = g_menuDoc->GetElementById("scrollbar-track");
    g_scrollThumb = g_menuDoc->GetElementById("scrollbar-thumb");
    g_splitPreview = g_menuDoc->GetElementById("split-preview");
    g_previewImg = g_menuDoc->GetElementById("preview-img");
    g_heroImgWrap = g_menuDoc->GetElementById("hero-img-wrap");
    g_heroFade = g_menuDoc->GetElementById("hero-fade");
    g_heroTitle = g_menuDoc->GetElementById("hero-title");
    g_heroBtn = g_menuDoc->GetElementById("hero-btn");
    if (g_heroBtn) g_heroBtnIcon = g_heroBtn->QuerySelector(".hero-btn-icon");
    g_heroMuteBtn = g_menuDoc->GetElementById("hero-mute-btn");
    if (g_heroMuteBtn) {
        g_heroMuteIcon = g_heroMuteBtn->QuerySelector(".hero-mute-icon");
        g_heroMuteGpIcon = g_heroMuteBtn->QuerySelector(".hero-mute-gp-icon");
    }
    g_dashboard = g_menuDoc->GetElementById("dashboard");
    g_dashScore = g_menuDoc->GetElementById("dash-score");
    g_homeCrest = g_menuDoc->GetElementById("home-crest");
    g_awayCrest = g_menuDoc->GetElementById("away-crest");
    g_dashScoreText = g_menuDoc->GetElementById("dash-score-text");
    g_dashTimeText = g_menuDoc->GetElementById("dash-time-text");
    for (int i = 0; i < MAX_DASH_ITEMS; i++) {
        char idBuf[8];
        snprintf(idBuf, sizeof(idBuf), "dash%d", i);
        g_dashLine[i] = g_menuDoc->GetElementById(idBuf);
    }
    g_hintKeyRow = g_menuDoc->GetElementById("hint-key-row");
    g_hintGpRow = g_menuDoc->GetElementById("hint-gp-row");
    for (int i = 0; i < NUM_HINT_ITEMS; i++) {
        char idBuf[16];
        snprintf(idBuf, sizeof(idBuf), "hintkey%d", i);
        Rml::Element *item = g_menuDoc->GetElementById(idBuf);
        if (item) {
            g_hintKeyIcon1[i] = item->QuerySelector(".icon1");
            g_hintKeyIcon2[i] = item->QuerySelector(".icon2");
            Rml::Element *label = item->QuerySelector(".label");
            if (label) label->SetInnerRML(WideToUtf8(kKeyHints[i].description));
            if (i == 2) g_hintCloseKey = item;
        }
        snprintf(idBuf, sizeof(idBuf), "hintgp%d", i);
        item = g_menuDoc->GetElementById(idBuf);
        if (item) {
            g_hintGpIcon1[i] = item->QuerySelector(".icon1");
            g_hintGpIcon2[i] = item->QuerySelector(".icon2");
            Rml::Element *label = item->QuerySelector(".label");
            if (label) label->SetInnerRML(WideToUtf8(kGpHints[i].description));
            if (i == 2) g_hintCloseGp = item;
        }
    }

    bool ok = g_panel && g_panelAccent && g_brandTitle && g_resizeGrip && g_tabStrip && g_tabGlider && g_contentBg &&
              g_listArea && g_dashboard && g_dashScore && g_dashScoreText && g_dashTimeText &&
              g_scrollTrack && g_scrollThumb &&
              g_splitPreview && g_previewImg && g_heroImgWrap && g_heroFade && g_heroTitle && g_heroBtn && g_heroBtnIcon &&
              g_heroMuteBtn && g_heroMuteIcon && g_heroMuteGpIcon &&
              g_hintKeyRow && g_hintGpRow && g_hintCloseKey && g_hintCloseGp &&
              g_rowActionHint && g_tabHintL && g_tabHintR && g_loadingSpinner;
    if (!ok) {
        Log("[RmlMenu] Load: one or more required elements missing after GetElementById");
        return false;
    }

    // Step 4: click/scroll listeners. Registered once here, not per-frame —
    // RmlUi keeps the listener alive on the element for its lifetime, and
    // these elements are never destroyed/recreated (fixed pool, see the
    // file's top comment).
    for (int i = 0; i < NUM_MENU_TABS; i++)
        if (g_tab[i]) g_tab[i]->AddEventListener(Rml::EventId::Click, &g_menuEventListener);
    for (int k = 0; k < ROW_POOL; k++)
        if (g_row[k]) g_row[k]->AddEventListener(Rml::EventId::Click, &g_menuEventListener);
    g_scrollTrack->AddEventListener(Rml::EventId::Click, &g_menuEventListener);
    // "drag" (not "drag-drop"/"clone") — plain reposition-on-drag, same as
    // RmlUi's own built-in scrollbar thumb (Source/Core/WidgetScroll.cpp).
    g_scrollThumb->SetProperty("drag", "drag");
    g_scrollThumb->AddEventListener(Rml::EventId::Dragstart, &g_menuEventListener);
    g_scrollThumb->AddEventListener(Rml::EventId::Drag, &g_menuEventListener);
    // Window-style move (drag the brand/title area) and resize (drag the
    // bottom-right corner grip) — see g_panelUserPositioned's comment.
    g_brandTitle->SetProperty("drag", "drag");
    g_brandTitle->AddEventListener(Rml::EventId::Dragstart, &g_menuEventListener);
    g_brandTitle->AddEventListener(Rml::EventId::Drag, &g_menuEventListener);
    g_resizeGrip->SetProperty("drag", "drag");
    g_resizeGrip->AddEventListener(Rml::EventId::Dragstart, &g_menuEventListener);
    g_resizeGrip->AddEventListener(Rml::EventId::Drag, &g_menuEventListener);
    // Phase 3: hero panel's "Select" button — activates the already-selected
    // item on a single click (see EVK_HERO_ACTIVATE).
    g_heroBtn->AddEventListener(Rml::EventId::Click, &g_menuEventListener);
    // Movies tab mute toggle beside it (see EVK_MUTE_TOGGLE).
    g_heroMuteBtn->AddEventListener(Rml::EventId::Click, &g_menuEventListener);
    // "Close" hint item — same close/back action as Esc/B, now also
    // clickable (see EVK_CLOSE_CLICK). Only one of the two rows is ever
    // visible at once (see the input_mode guard in ProcessEvent below), but
    // both get a listener since either could be the visible one.
    g_hintCloseKey->AddEventListener(Rml::EventId::Click, &g_menuEventListener);
    g_hintCloseGp->AddEventListener(Rml::EventId::Click, &g_menuEventListener);
    // F12 Stadiums list step: search field (opens the on-screen keyboard),
    // strip arrows, country chips and keyboard keys (EVK_SEARCH ..
    // EVK_OSK_KEY). Optional (see g_browserReady).
    if (g_browserReady) {
        g_stadiumSearch->AddEventListener(Rml::EventId::Click, &g_menuEventListener);
        g_stripLeft->AddEventListener(Rml::EventId::Click, &g_menuEventListener);
        g_stripRight->AddEventListener(Rml::EventId::Click, &g_menuEventListener);
        for (int i = 0; i < MAX_COUNTRY_CHIPS; i++) g_chip[i]->AddEventListener(Rml::EventId::Click, &g_menuEventListener);
        for (int i = 0; i < OSK_KEYS; i++) g_oskKey[i]->AddEventListener(Rml::EventId::Click, &g_menuEventListener);
    }

    // Kits tab, Team Kits editor — optional (see g_kitEditor). Every element is
    // looked up by id (kit<side>-<part><row>, see menu.rml); one missing piece
    // disables the editor as a whole rather than drawing half of it.
    g_kitEditor = g_menuDoc->GetElementById("kit-editor");
    g_kitMessage = g_menuDoc->GetElementById("kit-message");
    g_kitEditorReady = g_kitEditor && g_kitMessage;
    for (int s = 0; s < 2 && g_kitEditorReady; s++) {
        KitSideUi &ui = g_kitSides[s];
        auto byId = [&](const char *part, int index) -> Rml::Element * {
            char idBuf[40];
            if (index >= 0) snprintf(idBuf, sizeof(idBuf), "kit%d-%s%d", s, part, index);
            else snprintf(idBuf, sizeof(idBuf), "kit%d-%s", s, part);
            Rml::Element *el = g_menuDoc->GetElementById(idBuf);
            if (!el) g_kitEditorReady = false;
            return el;
        };
        char sideId[16];
        snprintf(sideId, sizeof(sideId), "kit-side%d", s);
        ui.root = g_menuDoc->GetElementById(sideId);
        if (!ui.root) g_kitEditorReady = false;
        ui.crest = byId("crest", -1);
        ui.badge = byId("badge", -1);
        ui.team = byId("team", -1);
        ui.stage = byId("stage", -1);
        ui.figure = byId("figure", -1);
        ui.gk = byId("gk", -1);
        for (int l = 0; l < KIT_EDITOR_LAYERS; l++) ui.layer[l] = byId("layer", l);
        for (int r = 0; r < KIT_EDITOR_ROWS; r++) {
            ui.row[r] = byId("row", r);
            ui.left[r] = byId("left", r);
            ui.right[r] = byId("right", r);
            ui.name[r] = byId("name", r);
            ui.value[r] = byId("value", r);
        }
        ui.save = byId("save", -1);
        ui.saveIcon = byId("save-icon", -1);
        ui.saveLabel = byId("save-label", -1);
        char hintId[24];
        snprintf(hintId, sizeof(hintId), "kit%d-side-hint", s);
        ui.sideHint = g_menuDoc->GetElementById(hintId);
        snprintf(hintId, sizeof(hintId), "kit%d-gk-hint", s);
        ui.gkHint = g_menuDoc->GetElementById(hintId);
    }
    if (g_kitEditorReady) {
        for (int s = 0; s < 2; s++) {
            KitSideUi &ui = g_kitSides[s];
            for (int r = 0; r < KIT_EDITOR_ROWS; r++) {
                ui.row[r]->AddEventListener(Rml::EventId::Click, &g_menuEventListener);
                ui.left[r]->AddEventListener(Rml::EventId::Click, &g_menuEventListener);
                ui.right[r]->AddEventListener(Rml::EventId::Click, &g_menuEventListener);
            }
            ui.save->AddEventListener(Rml::EventId::Click, &g_menuEventListener);
        }
    } else {
        Log("[RmlMenu] Load: Team Kits editor elements missing — editor disabled");
    }

    // F12 Dashboard tab — optional (see g_dashReady).
    {
        bool ok = true;
        auto byId = [&](const char *id) -> Rml::Element * {
            Rml::Element *el = g_menuDoc->GetElementById(id);
            if (!el) ok = false;
            return el;
        };
        auto child = [&](Rml::Element *root, const char *sel) -> Rml::Element * {
            Rml::Element *el = root ? root->QuerySelector(sel) : nullptr;
            if (!el) ok = false;
            return el;
        };
        char idBuf[24];
        g_dashTab = byId("dash-tab");
        for (int i = 0; i < DASH_SECTIONS; i++) {
            snprintf(idBuf, sizeof(idBuf), "dt-title%d", i);
            g_dtTitle[i] = byId(idBuf);
        }
        g_dtStatusDot = byId("dt-status-dot");
        g_dtStatusText = byId("dt-status-text");
        g_dtStatusDetail = byId("dt-status-detail");
        g_dtMatchTitle = byId("dt-match-title");
        g_dtHomeName = byId("dt-home-name");
        g_dtAwayName = byId("dt-away-name");
        g_dtHomeCrest = byId("dt-home-crest");
        g_dtAwayCrest = byId("dt-away-crest");
        g_dtScore = byId("dt-score");
        g_dtClock = byId("dt-clock");
        g_dtFootL = byId("dt-foot-l");
        g_dtFootR = byId("dt-foot-r");
        g_dtStadiumImg = byId("dt-stadium-img");
        g_dtPluginsNote = byId("dt-plugins-note");
        g_dtPlugMore = byId("dt-plug-more");
        g_dtPluginsEmpty = byId("dt-plugins-empty");
        for (int i = 0; i < DASH_PAD_NOTES; i++) {
            snprintf(idBuf, sizeof(idBuf), "dt-padnote%d", i);
            g_dtPadNote[i] = byId(idBuf);
        }
        for (int i = 0; i < DASH_STATUS_ROWS; i++) {
            snprintf(idBuf, sizeof(idBuf), "dt-srow%d", i);
            DashStatusUi &ui = g_dtStatus[i];
            ui.root = byId(idBuf);
            ui.label = child(ui.root, ".dt-srow-label");
            ui.value = child(ui.root, ".dt-srow-value");
            ui.bar = child(ui.root, ".dt-bar");
            ui.fill = child(ui.root, ".dt-bar-fill");
        }
        for (int i = 0; i < DASH_CARDS; i++) {
            snprintf(idBuf, sizeof(idBuf), "dt-card%d", i);
            DashCardUi &ui = g_dtCard[i];
            ui.root = byId(idBuf);
            ui.icon = child(ui.root, ".dt-icon");
            ui.label = child(ui.root, ".dt-asset-label");
            ui.badge = child(ui.root, ".dt-badge");
            ui.value = child(ui.root, ".dt-asset-value");
            ui.detail = child(ui.root, ".dt-asset-detail");
            // Optional (card 0 has the stadium preview instead): not child(),
            // which would flag the document as incomplete.
            ui.thumbWrap = ui.root ? ui.root->QuerySelector(".dt-thumb-wrap") : nullptr;
            ui.thumb = ui.root ? ui.root->QuerySelector(".dt-thumb") : nullptr;
        }
        for (int i = 0; i < DASH_PLUGINS; i++) {
            snprintf(idBuf, sizeof(idBuf), "dt-plug%d", i);
            DashPlugUi &ui = g_dtPlug[i];
            ui.root = byId(idBuf);
            ui.dot = child(ui.root, ".dt-dot");
            ui.name = child(ui.root, ".dt-plug-name");
            ui.info = child(ui.root, ".dt-plug-info");
            ui.state = child(ui.root, ".dt-plug-state");
        }
        for (int i = 0; i < DASH_FEED; i++) {
            snprintf(idBuf, sizeof(idBuf), "dt-feed%d", i);
            DashFeedUi &ui = g_dtFeed[i];
            ui.root = byId(idBuf);
            ui.time = child(ui.root, ".dt-feed-time");
            ui.text = child(ui.root, ".dt-feed-text");
        }
        for (int i = 0; i < DASH_PADS; i++) {
            snprintf(idBuf, sizeof(idBuf), "dt-pad%d", i);
            DashPadUi &ui = g_dtPad[i];
            ui.root = byId(idBuf);
            ui.slot = child(ui.root, ".dt-pad-slot");
            ui.name = child(ui.root, ".dt-pad-name");
            ui.info = child(ui.root, ".dt-pad-info");
            ui.state = child(ui.root, ".dt-pad-state");
        }
        g_dtModTitle = byId("dt-mod-title");
        g_dtSetTitle = byId("dt-set-title");
        g_dtOpacity = byId("dt-opacity");
        g_dtOpacityValue = byId("dt-opacity-value");
        for (int i = 0; i < DASH_MODULES; i++) {
            snprintf(idBuf, sizeof(idBuf), "dt-mod%d", i);
            DashModUi &ui = g_dtMod[i];
            ui.root = byId(idBuf);
            ui.group = child(ui.root, ".dt-mod-group");
            ui.label = child(ui.root, ".dt-mod-label");
        }
        for (int i = 0; i < DASH_OPTS; i++) {
            snprintf(idBuf, sizeof(idBuf), "dt-opt%d", i);
            DashOptUi &ui = g_dtOpt[i];
            ui.root = byId(idBuf);
            ui.label = child(ui.root, ".dt-opt-label");
        }
        g_dashReady = ok;
        for (int i = 0; i < DASH_PLUGINS; i++) g_dtPlugSelected[i] = -1;
        for (int i = 0; i < DASH_FEED; i++) g_dtFeedSelected[i] = -1;
        for (int i = 0; i < DASH_MODULES; i++) g_dtModSelected[i] = -1;
        // Dashboard action hint items — optional, the tab works without them.
        g_hintOpenKey = g_menuDoc->GetElementById("hintkey-open");
        g_hintOpenGp = g_menuDoc->GetElementById("hintgp-open");
        g_hintOpenKeyIcon = g_hintOpenKey ? g_hintOpenKey->QuerySelector(".icon1") : nullptr;
        g_hintOpenKeyIcon2 = g_hintOpenKey ? g_hintOpenKey->QuerySelector(".icon2") : nullptr;
        g_hintOpenGpIcon = g_hintOpenGp ? g_hintOpenGp->QuerySelector(".icon1") : nullptr;
        g_hintOpenKeyLabel = g_hintOpenKey ? g_hintOpenKey->QuerySelector(".label") : nullptr;
        g_hintOpenGpLabel = g_hintOpenGp ? g_hintOpenGp->QuerySelector(".label") : nullptr;
        if (g_dashReady) {
            // Cards report EVK_DASH_CARD; Python decides what (if anything) a
            // card opens (its target_tab), so a static card's click is harmless.
            // List / settings rows report EVK_DASH_ROW (Python focuses it and
            // toggles a module or the open-on-Dashboard switch). The opacity
            // row has no click listener on purpose: a click on its slider
            // would otherwise overwrite the slider's EVK_DASH_OPACITY in the
            // one-slot event box before Python reads it.
            for (int i = 0; i < DASH_CARDS; i++) g_dtCard[i].root->AddEventListener(Rml::EventId::Click, &g_menuEventListener);
            for (int i = 0; i < DASH_PLUGINS; i++) g_dtPlug[i].root->AddEventListener(Rml::EventId::Click, &g_menuEventListener);
            for (int i = 0; i < DASH_FEED; i++) g_dtFeed[i].root->AddEventListener(Rml::EventId::Click, &g_menuEventListener);
            for (int i = 0; i < DASH_MODULES; i++) g_dtMod[i].root->AddEventListener(Rml::EventId::Click, &g_menuEventListener);
            g_dtOpt[DASH_OPT_OPEN_ON_DASH].root->AddEventListener(Rml::EventId::Click, &g_menuEventListener);
            g_dtOpt[DASH_OPT_PAUSE_MOVIE].root->AddEventListener(Rml::EventId::Click, &g_menuEventListener);
            g_dtOpacity->AddEventListener(Rml::EventId::Change, &g_menuEventListener);
        } else {
            Log("[RmlMenu] Load: Dashboard tab elements missing — dashboard content disabled");
        }
    }

    Log("[RmlMenu] Load ok ('%s')", path.c_str());
    return true;
}

// menu_event_kind values — must match d3d_injector.py's get_menu_event() /
// app_overlay.py's _handle_rmlui_menu_event() docstrings exactly.
// The three EVK_KIT_* are the Team Kits editor's: KIT_ROW index = the row's
// flat index (side * KIT_EDITOR_ROWS + row, the same numbering as
// menu_selected_index), KIT_ARROW index = flat index * 2 + (1 for ›, 0 for ‹),
// KIT_SAVE index = side.
// The four Stadiums list-step kinds: CHIP index = chip slot (0..7, in the
// window Python sent), STRIP_ARROW index = 0 for ‹ / 1 for ›, SEARCH index 0,
// OSK_KEY index = key id (stadium_keyboard.KEYS).
// 6 and 7 were the retired Stadiums filter bubble's; never reuse them.
enum MenuEventKind { EVK_TAB_CLICK = 1, EVK_ITEM_CLICK = 2, EVK_SCROLL_TO = 3, EVK_HERO_ACTIVATE = 4, EVK_CLOSE_CLICK = 5, EVK_RETIRED_6 = 6, EVK_RETIRED_7 = 7, EVK_MUTE_TOGGLE = 8,
                     EVK_KIT_ROW = 9, EVK_KIT_ARROW = 10, EVK_KIT_SAVE = 11,
                     EVK_CHIP = 12, EVK_STRIP_ARROW = 13, EVK_SEARCH = 14, EVK_OSK_KEY = 15,
                     EVK_DASH_CARD = 16,    // F12 Dashboard: index = card slot (0..DASH_CARDS-1)
                     EVK_DASH_ROW = 17,     // F12 Dashboard list row: index = zone * 1000 + row
                     EVK_DASH_OPACITY = 18 };  // F12 Dashboard opacity slider: index = value (%)

// Converts a relative position along the scrollbar track [0, 1] into an
// absolute scroll target, using the same maxScrollTotal = totalCount -
// visibleRows relationship RmlMenu_Sync's own thumb-positioning math uses
// (just inverted) — see the "── Scrollbar" block above.
static long RmlMenu_RelPosToAbsScroll(float relPos) {
    long maxScrollTotal = (std::max)(0L, g_cachedTotalCount - g_cachedVisibleRows);
    if (maxScrollTotal <= 0) return 0;
    relPos = (std::max)(0.f, (std::min)(1.f, relPos));
    return (std::max)(0L, (std::min)(maxScrollTotal, (long)lroundf(relPos * (float)maxScrollTotal)));
}

void MenuEventListener::ProcessEvent(Rml::Event &event) {
    Rml::Element *cur = event.GetCurrentElement();
    if (!cur) return;

    // Only the Dashboard opacity slider listens for Change (WidgetSlider
    // dispatches it with the new value while it is dragged / clicked).
    if (event == Rml::EventId::Change) {
        if (g_dashReady && cur == g_dtOpacity) {
            float v = event.GetParameter<float>("value", -1.f);
            if (v >= (float)DASH_OPACITY_MIN && v <= (float)DASH_OPACITY_MAX)
                RmlOverlay_PushMenuEvent(EVK_DASH_OPACITY, (int)lroundf(v));
        }
        return;
    }

    if (event == Rml::EventId::Click) {
        if (cur == g_heroBtn) {
            RmlOverlay_PushMenuEvent(EVK_HERO_ACTIVATE, 0);
            return;
        }
        if (cur == g_heroMuteBtn) {
            RmlOverlay_PushMenuEvent(EVK_MUTE_TOGGLE, 0);
            return;
        }
        if (g_browserReady) {
            if (cur == g_stadiumSearch) {
                RmlOverlay_PushMenuEvent(EVK_SEARCH, 0);
                return;
            }
            if (cur == g_stripLeft || cur == g_stripRight) {
                RmlOverlay_PushMenuEvent(EVK_STRIP_ARROW, cur == g_stripRight ? 1 : 0);
                return;
            }
            for (int i = 0; i < MAX_COUNTRY_CHIPS; i++) {
                if (cur == g_chip[i]) {
                    RmlOverlay_PushMenuEvent(EVK_CHIP, i);
                    return;
                }
            }
            for (int i = 0; i < OSK_KEYS; i++) {
                if (cur == g_oskKey[i]) {
                    RmlOverlay_PushMenuEvent(EVK_OSK_KEY, i);
                    return;
                }
            }
        }
        if (g_dashReady) {
            for (int i = 0; i < DASH_CARDS; i++) {
                if (cur == g_dtCard[i].root) {
                    RmlOverlay_PushMenuEvent(EVK_DASH_CARD, i);
                    return;
                }
            }
            for (int i = 0; i < DASH_PLUGINS; i++) {
                if (cur == g_dtPlug[i].root) {
                    RmlOverlay_PushMenuEvent(EVK_DASH_ROW, DASH_ZONE_PLUGINS * 1000 + i);
                    return;
                }
            }
            for (int i = 0; i < DASH_FEED; i++) {
                if (cur == g_dtFeed[i].root) {
                    RmlOverlay_PushMenuEvent(EVK_DASH_ROW, DASH_ZONE_FEED * 1000 + i);
                    return;
                }
            }
            for (int i = 0; i < DASH_MODULES; i++) {
                if (cur == g_dtMod[i].root) {
                    RmlOverlay_PushMenuEvent(EVK_DASH_ROW, DASH_ZONE_MODULES * 1000 + i);
                    return;
                }
            }
            for (int i : { DASH_OPT_OPEN_ON_DASH, DASH_OPT_PAUSE_MOVIE }) {
                if (cur == g_dtOpt[i].root) {
                    RmlOverlay_PushMenuEvent(EVK_DASH_ROW, DASH_ZONE_SETTINGS * 1000 + i);
                    return;
                }
            }
        }
        if (g_kitEditorReady) {
            for (int s = 0; s < 2; s++) {
                const KitSideUi &ui = g_kitSides[s];
                if (cur == ui.save) {
                    RmlOverlay_PushMenuEvent(EVK_KIT_SAVE, s);
                    return;
                }
                for (int r = 0; r < KIT_EDITOR_ROWS; r++) {
                    int flat = s * KIT_EDITOR_ROWS + r;
                    if (cur == ui.left[r] || cur == ui.right[r]) {
                        // The arrow sits inside its row, which has a listener
                        // of its own: without this the click would bubble on
                        // and the row's EVK_KIT_ROW would overwrite this event
                        // in the single "last event wins" slot.
                        event.StopPropagation();
                        RmlOverlay_PushMenuEvent(EVK_KIT_ARROW, flat * 2 + (cur == ui.right[r] ? 1 : 0));
                        return;
                    }
                    if (cur == ui.row[r]) {
                        RmlOverlay_PushMenuEvent(EVK_KIT_ROW, flat);
                        return;
                    }
                }
            }
        }
        if (cur == g_hintCloseKey || cur == g_hintCloseGp) {
            // Guard against a click landing on the currently-hidden hint row
            // (mirrors the g_rowShown[k] check the row-click branch below
            // uses for the same reason) — only the row matching the live
            // input mode should ever actually close/back out of the menu.
            bool gamepadMode = RmlOverlay_InputMode() != 0;
            if (cur == (gamepadMode ? g_hintCloseGp : g_hintCloseKey)) {
                RmlOverlay_PushMenuEvent(EVK_CLOSE_CLICK, 0);
            }
            return;
        }
        for (int i = 0; i < NUM_MENU_TABS; i++) {
            if (cur == g_tab[i]) {
                RmlOverlay_PushMenuEvent(EVK_TAB_CLICK, i);
                return;
            }
        }
        for (int k = 0; k < ROW_POOL; k++) {
            if (cur == g_row[k] && g_rowShown[k]) {
                RmlOverlay_PushMenuEvent(EVK_ITEM_CLICK, (int)g_rowAbsIndex[k]);
                return;
            }
        }
        if (cur == g_scrollTrack && g_scrollThumb) {
            // Page up/down toward the click, same behavior as RmlUi's own
            // built-in scrollbar track (WidgetScroll::ProcessEvent's Click
            // handling) — simpler than the old renderer's click-in-thumb=
            // jump/click-outside=page split, and this is a separate,
            // independently-testable click path (old renderer untouched).
            float clickY = event.GetParameter<float>("mouse_y", 0.f);
            float trackTop = g_scrollTrack->GetAbsoluteOffset().y;
            float trackH = g_scrollTrack->GetBox().GetSize().y;
            float thumbH = g_scrollThumb->GetBox().GetSize().y;
            float traversable = (std::max)(1.f, trackH - thumbH);
            long curAbsScroll = g_cachedScrollOffset + g_cachedWindowBase;
            long maxScrollTotal = (std::max)(0L, g_cachedTotalCount - g_cachedVisibleRows);
            float curThumbY = maxScrollTotal > 0 ? ((float)curAbsScroll / (float)maxScrollTotal) * traversable : 0.f;
            long pageSize = (std::max)(1L, g_cachedVisibleRows);
            long target = curAbsScroll + ((clickY - trackTop) < curThumbY ? -pageSize : pageSize);
            target = (std::max)(0L, (std::min)(maxScrollTotal, target));
            RmlOverlay_PushMenuEvent(EVK_SCROLL_TO, (int)target);
        }
    } else if (event == Rml::EventId::Dragstart) {
        if (cur == g_scrollThumb) {
            g_thumbDragAnchorY = event.GetParameter<float>("mouse_y", 0.f) - g_scrollThumb->GetAbsoluteOffset().y;
        } else if (cur == g_brandTitle && g_panel) {
            float mouseX = event.GetParameter<float>("mouse_x", 0.f);
            float mouseY = event.GetParameter<float>("mouse_y", 0.f);
            Rml::Vector2f panelPos = g_panel->GetAbsoluteOffset();
            g_panelDragAnchorX = mouseX - panelPos.x;
            g_panelDragAnchorY = mouseY - panelPos.y;
            if (!g_panelUserPositioned) {
                // First-ever drag: seed size from the panel's current
                // (auto-computed) box so switching into "user positioned"
                // mode this frame doesn't also jump the size.
                Rml::Vector2f sz = g_panel->GetBox().GetSize();
                g_panelUserW = sz.x;
                g_panelUserH = sz.y;
            }
        } else if (cur == g_resizeGrip && g_panel) {
            g_panelResizeStartMouseX = event.GetParameter<float>("mouse_x", 0.f);
            g_panelResizeStartMouseY = event.GetParameter<float>("mouse_y", 0.f);
            Rml::Vector2f sz = g_panel->GetBox().GetSize();
            g_panelResizeStartW = sz.x;
            g_panelResizeStartH = sz.y;
            if (!g_panelUserPositioned) {
                // Same seeding as above, but for position instead of size —
                // resizing from the corner keeps the top-left anchored, so
                // it's the position that must not jump on the first drag.
                Rml::Vector2f pos = g_panel->GetAbsoluteOffset();
                g_panelUserX = pos.x;
                g_panelUserY = pos.y;
            }
        }
    } else if (event == Rml::EventId::Drag) {
        if (cur == g_scrollThumb && g_scrollTrack) {
            float mouseY = event.GetParameter<float>("mouse_y", 0.f);
            float trackTop = g_scrollTrack->GetAbsoluteOffset().y;
            float trackH = g_scrollTrack->GetBox().GetSize().y;
            float thumbH = g_scrollThumb->GetBox().GetSize().y;
            float traversable = trackH - thumbH;
            float relPos = traversable > 0.f ? (mouseY - g_thumbDragAnchorY - trackTop) / traversable : 0.f;
            RmlOverlay_PushMenuEvent(EVK_SCROLL_TO, (int)RmlMenu_RelPosToAbsScroll(relPos));
        } else if (cur == g_brandTitle) {
            // Raw, unclamped intent — RmlMenu_Sync re-clamps to the current
            // viewport every frame (also covers a mid-drag resolution
            // change), so there's no need to duplicate those bounds here.
            g_panelUserX = event.GetParameter<float>("mouse_x", 0.f) - g_panelDragAnchorX;
            g_panelUserY = event.GetParameter<float>("mouse_y", 0.f) - g_panelDragAnchorY;
            g_panelUserPositioned = true;
        } else if (cur == g_resizeGrip) {
            float mouseX = event.GetParameter<float>("mouse_x", 0.f);
            float mouseY = event.GetParameter<float>("mouse_y", 0.f);
            g_panelUserW = g_panelResizeStartW + (mouseX - g_panelResizeStartMouseX);
            g_panelUserH = g_panelResizeStartH + (mouseY - g_panelResizeStartMouseY);
            g_panelUserPositioned = true;
        }
    }
}

// Text handed to SetInnerRML is parsed as RML: a team called "Brighton &
// Hove Albion" must not be read as markup.
static Rml::String EscapeRml(const Rml::String &text) {
    Rml::String out;
    out.reserve(text.size());
    for (char c : text) {
        switch (c) {
            case '&': out += "&amp;"; break;
            case '<': out += "&lt;"; break;
            case '>': out += "&gt;"; break;
            default: out += c; break;
        }
    }
    return out;
}
static void SetTextCached(Rml::Element *el, std::wstring &cache, const wchar_t *text) {
    if (!el || cache == text) return;
    cache = text;
    el->SetInnerRML(EscapeRml(WideToUtf8(text)));
}
// "" hides the <img> (its RCSS default is display:none, matching the empty cache).
static void SetImgCached(Rml::Element *el, std::wstring &cache, const wchar_t *path) {
    if (!el || cache == path) return;
    cache = path;
    if (path[0]) {
        el->SetAttribute("src", WideToUtf8(path));
        el->SetProperty("display", "block");
    } else {
        el->SetProperty("display", "none");
    }
}
static void SetClassCached(Rml::Element *el, const char *name, bool on, int &cache) {
    if (!el || cache == (on ? 1 : 0)) return;
    cache = on ? 1 : 0;
    el->SetClass(name, on);
}
static void SetVisibleCached(Rml::Element *el, bool visible, const char *display, int &cache) {
    if (!el || cache == (visible ? 1 : 0)) return;
    cache = visible ? 1 : 0;
    SetVisible(el, visible, display);
}

// Kits tab, Team Kits editor: fills #kit-editor from KitEditorShared and puts
// it at (x, y, w, h), panel-local — the rect the list + scrollbar would use.
// The highlighted row is the menu's own selection (selIdx: side * ROWS + row),
// so the list's keyboard/gamepad navigation moves it without anything new on
// the Python side. Layout inside is RCSS flex, except the drawing's box,
// sized here from the stage's last laid-out size (a frame behind, settles on
// the next one).
static void SyncKitEditor(bool active, float x, float y, float w, float h, long selIdx,
                          bool gamepadMode, const wchar_t *gpDir, const wchar_t *keyDir) {
    if (!g_kitEditorReady) return;
    SetVisibleCached(g_kitEditor, active, "flex", g_kitEditorShown);
    if (!active) return;
    SetRectPx(g_kitEditor, x, y, w, h);
    SetClassCached(g_kitEditor, "readonly", !RmlOverlay_KitEditorEditable(), g_kitReadonly);

    const wchar_t *message = RmlOverlay_KitEditorMessage();
    bool showMessage = message[0] != L'\0';
    SetVisibleCached(g_kitMessage, showMessage, "flex", g_kitMessageShown);
    if (showMessage) SetTextCached(g_kitMessage, g_kitMessageText, message);

    long focusSide = selIdx / KIT_EDITOR_ROWS;
    long focusRow = selIdx % KIT_EDITOR_ROWS;
    bool activateDown = RmlOverlay_MenuActivateDown();
    for (int s = 0; s < 2; s++) {
        KitSideUi &ui = g_kitSides[s];
        SetVisibleCached(ui.root, !showMessage, "flex", ui.shown);
        if (showMessage) continue;
        bool sideFocused = (s == focusSide);
        SetClassCached(ui.root, "focused", sideFocused, ui.focused);
        SetTextCached(ui.badge, ui.badgeText, RmlOverlay_KitEditorBadge(s));
        SetTextCached(ui.team, ui.teamText, RmlOverlay_KitEditorTeamName(s));
        SetImgCached(ui.crest, ui.crestPath, RmlOverlay_KitEditorCrestPath(s));
        for (int l = 0; l < KIT_EDITOR_LAYERS; l++)
            SetImgCached(ui.layer[l], ui.layerPath[l], RmlOverlay_KitEditorLayerPath(s, l));
        SetImgCached(ui.gk, ui.gkPath, RmlOverlay_KitEditorGkPath(s));

        // Largest 1 : KIT_ART_ASPECT box that fits the stage, minus a margin.
        Rml::Vector2f stage = ui.stage->GetBox().GetSize();
        float figH = floorf((std::max)(0.f, (std::min)(stage.y - 12.f, (stage.x - 12.f) * KIT_ART_ASPECT)));
        float figW = floorf(figH / KIT_ART_ASPECT);
        if (figW != ui.figW || figH != ui.figH) {
            SetPx(ui.figure, "width", figW);
            SetPx(ui.figure, "height", figH);
            ui.figW = figW;
            ui.figH = figH;
        }

        for (int r = 0; r < KIT_EDITOR_ROWS; r++) {
            SetTextCached(ui.name[r], ui.nameText[r], RmlOverlay_KitEditorRowName(r));
            SetTextCached(ui.value[r], ui.valueText[r], RmlOverlay_KitEditorRowValue(s, r));
            SetClassCached(ui.row[r], "focused", sideFocused && r == focusRow, ui.rowFocused[r]);
            SetClassCached(ui.row[r], "pending", RmlOverlay_KitEditorRowPending(s, r), ui.rowPending[r]);
        }
        SetTextCached(ui.saveLabel, ui.saveText, RmlOverlay_KitEditorSaveLabel());
        // Same A / Enter glyph as #hero-btn; the focused side's button shrinks
        // while Enter/A is held, like .hero-pressed.
        if (gamepadMode) SetIconSrcCached(ui.saveIcon, ui.saveIconLoaded, MAX_IMG, gpDir, kGpIconFiles[GP_A]);
        else SetIconSrcCached(ui.saveIcon, ui.saveIconLoaded, MAX_IMG, keyDir, kKeyIconFiles[KEY_ENTER]);
        SetClassCached(ui.save, "pressed", sideFocused && activateDown, ui.savePressed);

        // LT / RT moves the highlight to this side; L3 / R3 steps this side's
        // goalkeeper (Python: the Team Kits block of _sync_d3d_menu_input).
        // Gamepad mode only; the goalkeeper one also hides when read-only.
        SetVisibleCached(ui.sideHint, gamepadMode, "block", ui.sideHintShown);
        SetVisibleCached(ui.gkHint, gamepadMode && RmlOverlay_KitEditorEditable(), "block", ui.gkHintShown);
        if (gamepadMode) {
            SetIconSrcCached(ui.sideHint, ui.sideHintLoaded, MAX_IMG, gpDir, kGpIconFiles[s == 0 ? GP_LT : GP_RT]);
            SetIconSrcCached(ui.gkHint, ui.gkHintLoaded, MAX_IMG, gpDir, kGpIconFiles[s == 0 ? GP_LSS : GP_RSS]);
        }
    }
}

// F12 Stadiums list step: the search row (field + match count), the country
// strip and the on-screen keyboard, all panel-local. (x, y, w) = the list
// column's left edge, the search row's top and the column's full width (list
// + scrollbar); the keyboard is drawn at oskY, oskH tall, while oskOn. Key
// geometry follows stadium_keyboard.py's navigation model on a grid 10.5 keys
// wide: three rows of ten (the third shifted half a key), a row of eight
// shifted a whole key, then Space (4 keys wide), Delete, Clear (2) and Done
// (1) — so Up/Down land on the key that looks nearest.
static void SyncStadiumBrowser(bool active, bool oskOn, float x, float y, float w, float searchH, float stripH,
                               float oskY, float oskH, bool gamepadMode, const wchar_t *gpDir) {
    if (!g_browserReady) return;
    SetVisibleCached(g_stadiumSearch, active, "flex", g_browserShown);
    SetVisible(g_stadiumCount, active, "block");
    SetVisible(g_countryStrip, active, "flex");
    SetVisibleCached(g_osk, active && oskOn, "block", g_oskShown);
    if (!active) return;

    // Search row: the field, then "N of M stadiums" right-aligned beside it.
    const float COUNT_W = 170.f;
    const float fieldW = (std::max)(80.f, w - COUNT_W - 8.f);
    SetRectPx(g_stadiumSearch, x, y, fieldW, searchH);
    SetRectPx(g_stadiumCount, x + fieldW + 8.f, y, (std::max)(0.f, w - fieldW - 8.f), searchH);
    SetTextCached(g_stadiumCount, g_countTextCache, RmlOverlay_BrowserCountText());
    const wchar_t *text = RmlOverlay_BrowserSearchText();
    const bool focused = RmlOverlay_BrowserSearchFocused();
    SetClassCached(g_stadiumSearch, "focused", focused, g_searchFocused);
    SetTextCached(g_searchText, g_searchTextCache, text);
    SetTextCached(g_searchPlaceholder, g_searchPlaceholderCache, RmlOverlay_BrowserPlaceholder());
    SetVisibleCached(g_searchPlaceholder, text[0] == L'\0', "block", g_placeholderShown);
    // The caret shows where typing goes: always with a physical keyboard
    // (letters type straight into the search there), with a gamepad only
    // while the on-screen keyboard is open.
    SetVisibleCached(g_searchCaret, focused || !gamepadMode, "block", g_caretShown);
    // Gamepad, keyboard closed: the Y glyph says which button opens it.
    const bool showY = gamepadMode && !focused;
    if (showY) SetIconSrcCached(g_searchIcon, g_searchIconLoaded, MAX_IMG, gpDir, kGpIconFiles[GP_Y]);
    SetVisibleCached(g_searchIcon, showY, "block", g_searchIconShown);
    // Reset hint (right of the field): only while a search or country is set.
    if (g_resetHint) {
        const wchar_t *label = RmlOverlay_BrowserResetHint(gamepadMode ? 0 : 1);
        const bool resetOn = label[0] != L'\0';
        SetVisibleCached(g_resetHint, resetOn, "flex", g_resetHintShown);
        if (resetOn) {
            if (gamepadMode)
                SetIconSrcCached(g_resetHintIcon, g_resetHintIconLoaded, MAX_IMG, gpDir, kGpIconFiles[GP_Y]);
            else
                SetTextCached(g_resetHintCap, g_resetHintCapCache, RmlOverlay_BrowserResetHint(2));
            SetVisibleCached(g_resetHintIcon, gamepadMode, "block", g_resetHintIconShown);
            SetVisibleCached(g_resetHintCap, !gamepadMode, "block", g_resetHintCapShown);
            SetTextCached(g_resetHintLabel, g_resetHintLabelCache, label);
        }
    }

    // Country strip: ‹ chips › — Python sends the window of chips to show
    // (the selected one always inside it) and whether there are more on
    // either side. The selected chip keeps its full width; the others give
    // way (ellipsis) when the column is narrow.
    SetRectPx(g_countryStrip, x, y + searchH + 4.f, w, stripH);
    SetClassCached(g_stripLeft, "disabled", !RmlOverlay_BrowserStripCanLeft(), g_stripLeftOff);
    SetClassCached(g_stripRight, "disabled", !RmlOverlay_BrowserStripCanRight(), g_stripRightOff);
    // Which button changes the country: LT/RT glyphs or PgUp/PgDn keycaps.
    for (int s = 0; s < 2; s++) {
        if (!g_stripHint[s]) continue;
        if (gamepadMode)
            SetIconSrcCached(g_stripHintIcon[s], g_stripHintIconLoaded[s], MAX_IMG, gpDir,
                             kGpIconFiles[s ? GP_RT : GP_LT]);
        else
            SetTextCached(g_stripHintCap[s], g_stripHintCapCache[s], RmlOverlay_BrowserStripHint(s));
        SetVisibleCached(g_stripHintIcon[s], gamepadMode, "block", g_stripHintIconShown[s]);
        SetVisibleCached(g_stripHintCap[s], !gamepadMode && RmlOverlay_BrowserStripHint(s)[0] != L'\0',
                         "block", g_stripHintCapShown[s]);
    }
    const int chipCount = RmlOverlay_BrowserChipCount();
    const int selectedSlot = RmlOverlay_BrowserChipSelectedSlot();
    for (int i = 0; i < MAX_COUNTRY_CHIPS; i++) {
        const bool shown = i < chipCount;
        SetVisibleCached(g_chip[i], shown, "flex", g_chipShown[i]);
        if (!shown) continue;
        SetClassCached(g_chip[i], "selected", i == selectedSlot, g_chipSelected[i]);
        SetTextCached(g_chipLabel[i], g_chipLabelCache[i], RmlOverlay_BrowserChipLabel(i));
        SetImgCached(g_chipFlag[i], g_chipFlagCache[i], RmlOverlay_BrowserChipFlag(i));
    }

    if (!oskOn) return;
    const float PAD = 4.f, GAP = 4.f, KEY_H = 34.f;
    SetRectPx(g_osk, x, oskY, w, oskH);
    if (fabsf(w - g_oskLaidOutW) > 0.5f) {
        g_oskLaidOutW = w;
        static const int kRowStart[4] = {0, 10, 20, 30};
        static const float kRowOffset[4] = {0.f, 0.f, 0.5f, 1.f};
        static const float kBottomLeft[4] = {0.5f, 4.5f, 6.5f, 8.5f};
        static const float kBottomWidth[4] = {4.f, 2.f, 2.f, 1.f};
        const float unit = (std::max)(1.f, (w - 2.f * PAD) / 10.5f);
        for (int k = 0; k < OSK_KEYS; k++) {
            const int row = (k < 10) ? 0 : (k < 20) ? 1 : (k < 30) ? 2 : (k < 38) ? 3 : 4;
            float left, width;
            if (row < 4) {
                left = (float)(k - kRowStart[row]) + kRowOffset[row];
                width = 1.f;
            } else {
                left = kBottomLeft[k - 38];
                width = kBottomWidth[k - 38];
            }
            SetRectPx(g_oskKey[k], PAD + left * unit + GAP / 2.f, PAD + (float)row * (KEY_H + GAP),
                      (std::max)(1.f, width * unit - GAP), KEY_H);
        }
    }
    const int focus = RmlOverlay_BrowserKeyboardFocus();
    for (int k = 0; k < OSK_KEYS; k++) {
        SetTextCached(g_oskKey[k], g_oskKeyLabelCache[k], RmlOverlay_BrowserKeyLabel(k));
        SetClassCached(g_oskKey[k], "focused", k == focus, g_oskKeyFocused[k]);
    }
}

// ── F12 Dashboard tab ───────────────────────────────────────────────────────
// Tone/badge values (DASH_TONE_*, DASH_BADGE_*) become classes; Python sends
// finished, localized text for everything else.
static void DashSetTone(Rml::Element *el, long tone) {
    if (!el) return;
    el->SetClass("tone-ok", tone == DASH_TONE_OK);
    el->SetClass("tone-warn", tone == DASH_TONE_WARN);
    el->SetClass("tone-muted", tone == DASH_TONE_MUTED);
    el->SetClass("tone-accent", tone == DASH_TONE_ACCENT);
}
static void DashSetText(Rml::Element *el, const wchar_t *text) {
    if (el) el->SetInnerRML(EscapeRml(WideToUtf8(text)));
}
// Text + show/hide in one go: "" hides the element.
static void DashSetLine(Rml::Element *el, const wchar_t *text, const char *display = "block") {
    if (!el) return;
    bool on = text && text[0];
    SetVisible(el, on, display);
    if (on) DashSetText(el, text);
}

// Applies a fresh DashboardShared snapshot to every element. Runs only when
// RmlOverlay_DashboardSnapshot hands back a new stable version (Python writes
// at most every 500 ms and only on change), so no per-element caches here.
static void DashApplySnapshot(const DashboardShared &d) {
    for (int i = 0; i < DASH_SECTIONS; i++) DashSetText(g_dtTitle[i], d.section_titles[i]);
    DashSetText(g_dtStatusText, d.header_status);
    DashSetTone(g_dtStatusDot, d.header_status_tone);
    DashSetText(g_dtStatusDetail, d.header_detail);
    DashSetText(g_dtMatchTitle, d.match_title);
    DashSetText(g_dtHomeName, d.home_name);
    DashSetText(g_dtAwayName, d.away_name);
    DashSetText(g_dtFootL, d.match_footer_left);
    DashSetText(g_dtFootR, d.match_footer_right);

    long statusCount = (std::max)(0L, (std::min)((long)DASH_STATUS_ROWS, (long)d.status_count));
    for (int i = 0; i < DASH_STATUS_ROWS; i++) {
        const DashStatusUi &ui = g_dtStatus[i];
        bool on = i < statusCount;
        SetVisible(ui.root, on, "flex");
        if (!on) continue;
        const DashStatusRow &row = d.status[i];
        DashSetText(ui.label, row.label);
        DashSetText(ui.value, row.value);
        DashSetTone(ui.value, row.tone);
        bool bar = row.progress_x100 >= 0;
        SetVisible(ui.bar, bar, "block");
        if (bar) {
            DashSetTone(ui.bar, row.tone);
            long p = (std::min)(10000L, (long)row.progress_x100);
            char w[24];
            snprintf(w, sizeof(w), "%.2f%%", (double)p / 100.0);
            ui.fill->SetProperty("width", w);
        }
    }

    long cardCount = (std::max)(0L, (std::min)((long)DASH_CARDS, (long)d.card_count));
    for (int i = 0; i < DASH_CARDS; i++) {
        const DashCardUi &ui = g_dtCard[i];
        bool on = i < cardCount;
        // Hidden cards keep their slot in the two-per-row layout (visibility,
        // not display:none), so a short list never stretches one card across
        // a whole row.
        ui.root->SetProperty("visibility", on ? "visible" : "hidden");
        if (!on) continue;
        const DashCard &c = d.cards[i];
        DashSetText(ui.label, c.label);
        DashSetText(ui.value, c.value);
        DashSetLine(ui.detail, c.detail);
        DashSetLine(ui.badge, c.badge);
        ui.badge->SetClass("badge-team", c.badge_kind == DASH_BADGE_TEAM);
        ui.badge->SetClass("badge-tour", c.badge_kind == DASH_BADGE_TOURNAMENT);
        ui.badge->SetClass("badge-round", c.badge_kind == DASH_BADGE_ROUND);
        ui.badge->SetClass("badge-kit", c.badge_kind == DASH_BADGE_KIT_MIXER);
        // Absolute <content dir>\icons\<icon>.png: a src relative to menu.rml
        // does not resolve through this overlay's file interface (rendered as
        // blank white squares live, 2026-12-17) — same path the toasts build.
        wchar_t iconPath[MAX_IMG] = {};
        if (c.icon[0] && RmlOverlay_ContentDir()[0])
            _snwprintf_s(iconPath, MAX_IMG, _TRUNCATE, L"%s\\icons\\%s.png", RmlOverlay_ContentDir(), c.icon);
        SetImgCached(ui.icon, g_dtCardIconPath[i], iconPath);
        SetClassCached(ui.root, "static", c.target_tab < 0, g_dtCardClickable[i]);
        // Thumbnail (the TV logo card's installed logo): Python resolves the
        // absolute path; the wrap collapses when there is none.
        SetImgCached(ui.thumb, g_dtCardThumbPath[i], d.card_thumbs[i]);
        SetVisibleCached(ui.thumbWrap, d.card_thumbs[i][0] != 0, "flex", g_dtCardThumbShown[i]);
    }
    SetImgCached(g_dtStadiumImg, g_dtStadiumImgPath, cardCount > 0 ? d.stadium_preview_path : L"");
    // A row of two cards with neither in use collapses (cards 5/6 today), so
    // the Overlay settings card below gets its space.
    for (int first = 1; first + 1 < DASH_CARDS; first += 2) {
        Rml::Element *row = g_dtCard[first].root->GetParentNode();
        if (row) SetVisible(row, first < cardCount, "flex");
    }

    DashSetText(g_dtPluginsNote, d.plugins_note);
    long plugCount = (std::max)(0L, (std::min)((long)DASH_PLUGINS, (long)d.plugin_count));
    for (int i = 0; i < DASH_PLUGINS; i++) {
        const DashPlugUi &ui = g_dtPlug[i];
        bool on = i < plugCount;
        SetVisible(ui.root, on, "flex");
        if (!on) continue;
        const DashPlugin &pl = d.plugins[i];
        DashSetText(ui.name, pl.name);
        DashSetLine(ui.info, pl.info);
        DashSetText(ui.state, pl.state);
        DashSetTone(ui.dot, pl.tone);
        DashSetTone(ui.name, pl.tone == DASH_TONE_OK ? DASH_TONE_NORMAL : pl.tone);
        DashSetTone(ui.state, pl.tone);
    }
    long more = (long)d.plugin_total - plugCount;
    if (more > 0) {
        wchar_t moreText[16];
        _snwprintf_s(moreText, 16, _TRUNCATE, L"+%ld", more);
        DashSetLine(g_dtPlugMore, moreText);
    } else {
        DashSetLine(g_dtPlugMore, L"");
    }
    DashSetLine(g_dtPluginsEmpty, plugCount == 0 ? d.plugins_empty : L"");

    long feedCount = (std::max)(0L, (std::min)((long)DASH_FEED, (long)d.feed_count));
    for (int i = 0; i < DASH_FEED; i++) {
        const DashFeedUi &ui = g_dtFeed[i];
        bool on = i < feedCount;
        SetVisible(ui.root, on, "flex");
        if (!on) continue;
        DashSetText(ui.time, d.feed[i].time);
        DashSetText(ui.text, d.feed[i].text);
        DashSetTone(ui.text, d.feed[i].tone);
    }

    DashSetText(g_dtModTitle, d.modules_title);
    long modCount = (std::max)(0L, (std::min)((long)DASH_MODULES, (long)d.module_count));
    for (int i = 0; i < DASH_MODULES; i++) {
        const DashModUi &ui = g_dtMod[i];
        bool on = i < modCount;
        SetVisible(ui.root, on, "flex");
        if (!on) continue;
        const DashModule &m = d.modules[i];
        DashSetLine(ui.group, m.group);
        DashSetText(ui.label, m.label);
        ui.root->SetClass("on", m.on != 0);
    }
    DashSetText(g_dtSetTitle, d.settings_title);
    DashSetText(g_dtOpt[DASH_OPT_OPEN_ON_DASH].label, d.opt_open_label);
    g_dtOpt[DASH_OPT_OPEN_ON_DASH].root->SetClass("on", d.opt_open_on != 0);
    DashSetText(g_dtOpt[DASH_OPT_PAUSE_MOVIE].label, d.opt_pause_label);
    g_dtOpt[DASH_OPT_PAUSE_MOVIE].root->SetClass("on", d.opt_pause_on != 0);
    DashSetText(g_dtOpt[DASH_OPT_OPACITY].label, d.opt_opacity_label);

    for (int i = 0; i < DASH_PAD_NOTES; i++) {
        DashSetLine(g_dtPadNote[i], d.pad_notes[i].text);
        DashSetTone(g_dtPadNote[i], d.pad_notes[i].tone);
    }
    for (int i = 0; i < DASH_PADS; i++) {
        const DashPadUi &ui = g_dtPad[i];
        const DashPad &pad = d.pads[i];
        bool on = pad.slot[0] != L'\0';
        ui.root->SetProperty("visibility", on ? "visible" : "hidden");
        if (!on) continue;
        DashSetText(ui.slot, pad.slot);
        DashSetText(ui.name, pad.name);
        DashSetLine(ui.info, pad.info);
        DashSetText(ui.state, pad.state);
        DashSetTone(ui.root, pad.tone == DASH_TONE_MUTED ? DASH_TONE_MUTED : DASH_TONE_NORMAL);
        DashSetTone(ui.state, pad.tone);
    }
}

// Keyboard/gamepad focus (DashboardShared.focus, Python's DashboardNav):
// .selected on the focused card or list row only, and a focused list row is
// scrolled into view inside its .dt-list (Nearest: stepping one row near the
// middle never re-snaps the list) — same call the stadium picker uses.
static void DashApplyFocus(long focus) {
    long zone = focus >= 0 ? focus / 1000 : -1;
    long row = focus >= 0 ? focus % 1000 : -1;
    for (int i = 0; i < DASH_CARDS; i++)
        SetClassCached(g_dtCard[i].root, "selected", zone == DASH_ZONE_CARDS && row == i, g_dtCardSelected[i]);
    for (int i = 0; i < DASH_PLUGINS; i++)
        SetClassCached(g_dtPlug[i].root, "selected", zone == DASH_ZONE_PLUGINS && row == i, g_dtPlugSelected[i]);
    for (int i = 0; i < DASH_FEED; i++)
        SetClassCached(g_dtFeed[i].root, "selected", zone == DASH_ZONE_FEED && row == i, g_dtFeedSelected[i]);
    for (int i = 0; i < DASH_MODULES; i++)
        SetClassCached(g_dtMod[i].root, "selected", zone == DASH_ZONE_MODULES && row == i, g_dtModSelected[i]);
    for (int i = 0; i < DASH_OPTS; i++)
        SetClassCached(g_dtOpt[i].root, "selected", zone == DASH_ZONE_SETTINGS && row == i, g_dtOptSelected[i]);
    Rml::Element *target = nullptr;
    if (zone == DASH_ZONE_PLUGINS && row >= 0 && row < DASH_PLUGINS) target = g_dtPlug[row].root;
    else if (zone == DASH_ZONE_FEED && row >= 0 && row < DASH_FEED) target = g_dtFeed[row].root;
    else if (zone == DASH_ZONE_MODULES && row >= 0 && row < DASH_MODULES) target = g_dtMod[row].root;
    if (target) {
        target->ScrollIntoView(Rml::ScrollIntoViewOptions(
            Rml::ScrollAlignment::Nearest, Rml::ScrollAlignment::Nearest, Rml::ScrollBehavior::Instant));
    }
}

// What A / Enter (or Left/Right) does on the focused Dashboard element — the
// hint bar's action item (RmlMenu_Sync) follows it.
enum DashAction { DASH_ACT_NONE = 0, DASH_ACT_OPEN_TAB, DASH_ACT_TOGGLE, DASH_ACT_ADJUST };
static int DashFocusAction() {
    if (!g_dashReady) return DASH_ACT_NONE;
    long focus = RmlOverlay_DashboardFocus();
    if (focus < 0) return DASH_ACT_NONE;
    long zone = focus / 1000, row = focus % 1000;
    if (zone == DASH_ZONE_CARDS)
        return row < (long)g_dashSnap.card_count && row < DASH_CARDS && g_dashSnap.cards[row].target_tab >= 0
            ? DASH_ACT_OPEN_TAB : DASH_ACT_NONE;
    if (zone == DASH_ZONE_MODULES) return DASH_ACT_TOGGLE;
    if (zone == DASH_ZONE_SETTINGS) return row == DASH_OPT_OPACITY ? DASH_ACT_ADJUST : DASH_ACT_TOGGLE;
    return DASH_ACT_NONE;
}

// Panel background opacity (DashboardShared.panel_opacity, every tab):
// #panel keeps menu.rml's colour (#0C101C, alpha D9 = 85%) with the alpha
// Python asks for; 0 = never written -> menu.rml's own value.
static void ApplyPanelOpacity() {
    if (!g_panel) return;
    long op = RmlOverlay_PanelOpacity();
    if (op != 0) op = (std::max)((long)DASH_OPACITY_MIN, (std::min)((long)DASH_OPACITY_MAX, op));
    if (op == g_panelOpacityApplied) return;
    g_panelOpacityApplied = op;
    if (op == 0) {
        g_panel->RemoveProperty("background-color");
        return;
    }
    char colour[16];
    snprintf(colour, sizeof(colour), "#0C101C%02X", (unsigned)((op * 255 + 50) / 100));
    g_panel->SetProperty("background-color", colour);
}

// Shows #dash-tab at (x, y, w, h), panel-local, and keeps it current: pulls a
// new snapshot when Python published one, then the per-frame bits (crests,
// score and clock come from the same accessors as the old bottom band; the
// highlight is DashboardShared.focus, see DashApplyFocus).
static void SyncDashboardTab(bool active, float x, float y, float w, float h) {
    if (!g_dashReady) return;
    SetVisibleCached(g_dashTab, active, "flex", g_dashTabShown);
    if (!active) {
        g_dtFocusApplied = LONG_MIN;   // re-apply (and re-scroll) on the way back in
        return;
    }
    SetRectPx(g_dashTab, x, y, w, h);
    bool fresh = RmlOverlay_DashboardSnapshot(&g_dashSnap, &g_dashSnapSeq);
    if (fresh) DashApplySnapshot(g_dashSnap);
    // Opacity slider + its "85%" label follow the shared value (Python echoes
    // a drag back, and Left/Right on the row change it from Python's side).
    long op = RmlOverlay_PanelOpacity();
    if (op <= 0) op = 85;
    if (op != g_dtOpacityShown) {
        g_dtOpacityShown = op;
        char value[16];
        snprintf(value, sizeof(value), "%ld", op);
        if (g_dtOpacity->GetAttribute<Rml::String>("value", "") != value) g_dtOpacity->SetAttribute("value", value);
        snprintf(value, sizeof(value), "%ld%%", op);
        g_dtOpacityValue->SetInnerRML(value);
    }
    long focus = RmlOverlay_DashboardFocus();
    if (fresh || focus != g_dtFocusApplied) {
        DashApplyFocus(focus);
        g_dtFocusApplied = focus;
    }

    const wchar_t *homePath = RmlOverlay_HomeCrestPath();
    const wchar_t *awayPath = RmlOverlay_AwayCrestPath();
    SetImgCached(g_dtHomeCrest, g_dtHomeCrestPath, homePath);
    SetImgCached(g_dtAwayCrest, g_dtAwayCrestPath, awayPath);
    // Score and clock only once there is a match context (a crest or a team
    // name), same rule as the old band's #dash-score.
    bool scoreOn = homePath[0] || awayPath[0] || g_dashSnap.home_name[0] || g_dashSnap.away_name[0];
    SetVisibleCached(g_dtScore, scoreOn, "block", g_dtScoreShown);
    SetVisible(g_dtClock, scoreOn, "block");
    if (scoreOn) {
        SetTextCached(g_dtScore, g_dtScoreText, RmlOverlay_ScoreText());
        SetTextCached(g_dtClock, g_dtClockText, RmlOverlay_MatchTimeText());
    }

    // Movie card: while Python plays the installed movie on this tab
    // (app_overlay._sync_dashboard_movie_playback, same movie_preview_runtime
    // and video buffer as the Movies tab), draw its frames over the card's
    // thumbnail box, letterboxed like the Movies hero below. RmlMenu_Sync
    // clears the rect every frame before this (no split panel on this tab),
    // so leaving the tab or stopping playback leaves nothing behind. The
    // box comes from the previous frame's layout, as the hero's does.
    const int DASH_MOVIE_CARD = 3;   // stadium, scoreboard, tvlogo, movie, kits (overlay_dashboard.py)
    Rml::Element *movieWrap = g_dtCard[DASH_MOVIE_CARD].thumbWrap;
    if (RmlOverlay_VideoPlaying() && movieWrap && g_dtCardThumbShown[DASH_MOVIE_CARD] == 1) {
        Rml::Vector2f wrapPos = movieWrap->GetAbsoluteOffset();
        Rml::Vector2f wrapSize = movieWrap->GetBox().GetSize();
        if (wrapSize.x > 0.f && wrapSize.y > 0.f) {
            const float videoAspect = (float)OVERLAY_VIDEO_W / (float)OVERLAY_VIDEO_H;
            float qw = wrapSize.x, qh = wrapSize.x / videoAspect;
            if (qh > wrapSize.y) { qh = wrapSize.y; qw = qh * videoAspect; }
            RmlOverlay_SetVideoHeroRect(true, wrapPos.x + (wrapSize.x - qw) / 2.f,
                                        wrapPos.y + (wrapSize.y - qh) / 2.f, qw, qh);
        }
    }
}

void RmlMenu_Sync(int vpW, int vpH, void *outputWindow) {
    if (!g_menuDoc) return;

    bool visible = RmlOverlay_MenuVisible();
    if (!visible) {
        if (g_panelCloseAnimActive) {
            // Still finishing the close-out from the frame the menu closed
            // on (see ApplyPanelCloseAnim) — keep driving it until it
            // finishes, then actually Hide(). Nothing else needs
            // recomputing: content/layout are unchanged since the last open
            // frame, only #panel's own transform/opacity move.
            if (ApplyPanelCloseAnim(g_panel)) {
                g_menuDoc->Hide();
                g_menuDocShown = false;
                g_panelCloseAnimActive = false;
            }
        } else if (g_menuDocShown) {
            // Just transitioned open -> closed this frame: kick off the
            // close-out instead of hiding immediately.
            g_panelOpenAnimActive = false; // don't fight an interrupted open
            g_panelCloseAnimActive = true;
            g_panelCloseAnimStartTick = GetTickCount64();
            ApplyPanelCloseAnim(g_panel);
        }
        return;
    }
    if (g_panelCloseAnimActive) {
        // Reopened before a pending close-out finished — cancel it and
        // re-arm the open animation so #panel reverses smoothly from
        // wherever the close-out had gotten to, rather than being left
        // stuck at that partial scale/opacity forever (ApplyPanelOpenAnim
        // below is a no-op whenever g_panelOpenAnimActive is false, so
        // without this it would never touch #panel again after a
        // cancelled close-out).
        g_panelCloseAnimActive = false;
        g_panelOpenAnimActive = true;
        g_panelOpenAnimStartTick = GetTickCount64();
    }
    RmlOverlay_SetMenuViewportTelemetry(vpW, vpH, outputWindow);

    long activeTab = RmlOverlay_ActiveTab();
    if (activeTab < 0 || activeTab >= NUM_MENU_TABS) activeTab = 0;
    long itemCount = (std::max)(0L, (std::min)((long)MAX_MENU_ITEMS, RmlOverlay_MenuItemCount()));
    long selIdx = (std::max)(0L, RmlOverlay_MenuSelectedIndex());
    long scrollOffset = (std::max)(0L, RmlOverlay_MenuScrollOffset());
    long totalCount = (std::max)((long)itemCount, RmlOverlay_MenuTotalCount());
    long windowBase = (std::max)(0L, RmlOverlay_MenuWindowBase());
    const wchar_t *listHeaderW = RmlOverlay_ListHeader();
    // F12 Dashboard tab: #dash-tab takes the whole content area (everything
    // between the tab strip and the hint bar), so the list and everything
    // that hangs off it — wizard header, rows, empty state, spinner,
    // scrollbar, hero panel and the old bottom dashboard band — stays hidden.
    const bool dashTab = (activeTab == TAB_DASHBOARD);
    bool showHeader = !dashTab && listHeaderW && listHeaderW[0] != L'\0';
    // Kits tab, Team Kits editor (see SyncKitEditor): replaces the list, its
    // scrollbar and the hero preview. Gated on TAB_KITS defensively (Python
    // only sets it on that tab, but a stale flag lingering across a fast
    // tab-switch frame must never show it on another one).
    bool kitEditor = (activeTab == TAB_KITS) && g_kitEditorReady && RmlOverlay_KitEditorActive();
    // Stadiums list step: search field + country strip above the list, and
    // the on-screen keyboard under it while open (SyncStadiumBrowser). Gated
    // on TAB_STADIUMS for the same reason as kitEditor.
    bool browserOn = g_browserReady && (activeTab == TAB_STADIUMS) && RmlOverlay_BrowserActive();
    bool oskOn = browserOn && RmlOverlay_BrowserKeyboardVisible();
    bool showSplit = (activeTab == TAB_SCOREBOARDS || activeTab == TAB_STADIUMS || activeTab == TAB_MOVIES ||
                       activeTab == TAB_TVLOGOS || activeTab == TAB_KITS) && !kitEditor;
    // Computed once here (not down at the bottom hint bar anymore) since the
    // tab-strip hints, hero-btn icon, and row-action hint all need it too.
    bool gamepadMode = RmlOverlay_InputMode() != 0;
    const wchar_t *gpDir = RmlOverlay_GamepadIconDir();
    const wchar_t *keyDir = RmlOverlay_KeyboardIconDir();
    // True while Python's _update_menu_content() is still computing the item
    // list this frame's activeTab/wizard step actually wants (menu_items[]
    // etc. are stale, about-to-be-replaced data until it clears this) — see
    // the loading-spinner block below, which is the only thing that reacts
    // to it directly; row/empty-state/split-preview visibility below are
    // gated on it too so nothing stale flashes underneath the spinner.
    bool loading = RmlOverlay_MenuLoading() && !dashTab;

    float vw = (float)(vpW > 0 ? vpW : 1280);
    float vh = (float)(vpH > 0 ? vpH : 720);

    // ── Panel geometry — mirrors DrawMenuOverlay11's math exactly
    //    (cgfs16_overlay.cpp:882-929); "l*" vars are panel-local (mx/my
    //    subtracted out), since every element below is nested inside #panel.
    const float MENU_RATIO_W = 0.88f, MENU_RATIO_H = 0.90f;
    const float MENU_MIN_W = 1240.f, MENU_MIN_H = 760.f;
    const float VIEW_MARGIN = 20.f;
    const float availW = (std::max)(320.f, vw - 2.f * VIEW_MARGIN);
    const float availH = (std::max)(240.f, vh - 2.f * VIEW_MARGIN);
    float MW, MH, mx, my;
    if (g_panelUserPositioned) {
        // User has dragged/resized at least once this session (see
        // g_panelUserPositioned's comment) — use that instead of the
        // auto-centered/ratio-sized default, but still re-clamp to the
        // current viewport every frame: keeps the panel fully on-screen and
        // no smaller than MENU_MIN_W/H even if the game's output resolution
        // changes mid-session, without needing a separate "reset" action.
        MW = (std::max)(MENU_MIN_W, (std::min)(availW, g_panelUserW));
        MH = (std::max)(MENU_MIN_H, (std::min)(availH, g_panelUserH));
        float maxX = (std::max)(VIEW_MARGIN, vw - VIEW_MARGIN - MW);
        float maxY = (std::max)(VIEW_MARGIN, vh - VIEW_MARGIN - MH);
        mx = floorf((std::max)(VIEW_MARGIN, (std::min)(maxX, g_panelUserX)));
        my = floorf((std::max)(VIEW_MARGIN, (std::min)(maxY, g_panelUserY)));
        MW = floorf(MW);
        MH = floorf(MH);
        // Write the clamped values back so next frame's clamp starts from
        // an already-valid state (and so a drag that's mid-flight when the
        // viewport changes doesn't fight this frame's correction).
        g_panelUserX = mx; g_panelUserY = my; g_panelUserW = MW; g_panelUserH = MH;
    } else {
        MW = (std::min)(availW, (std::max)(MENU_MIN_W, floorf(vw * MENU_RATIO_W)));
        MH = (std::min)(availH, (std::max)(MENU_MIN_H, floorf(vh * MENU_RATIO_H)));
        mx = floorf((vw - MW) / 2.f);
        my = floorf((vh - MH) / 2.f);
    }
    const float TAB_H = 56.f;
    const float HINT_H = 38.f;
    // Only one hint row is ever shown at once (keyboard/mouse XOR gamepad,
    // picked below from RmlOverlay_InputMode) — single-row zone, not double.
    const float HINT_ZONE = HINT_H + 6.f;
    const float DASH_H = (std::max)(220.f, (std::min)(320.f, floorf(MH * 0.28f)));
    // Stadiums rows are taller than every other tab's (Phase 3 visual
    // redesign) so their .row-thumb is an actually-recognizable photo, not
    // a color chip — must stay in sync with menu.rml's `.row`/`.row.stadium-
    // row` height RCSS (28px/56px), since the real per-row height comes from
    // flex layout there, not from this file's pixel math; ITEM_H here only
    // drives visibleRows/scrollbar sizing to match what flex actually renders.
    const float ITEM_H_DEFAULT = 28.f;
    const float ITEM_H_STADIUMS = 56.f;
    const float ITEM_H = (activeTab == TAB_STADIUMS) ? ITEM_H_STADIUMS : ITEM_H_DEFAULT;
    const float SCROLL_W = 12.f;
    const float SCROLL_GAP = 6.f;
    const float HEADER_H = 30.f;
    const float SPLIT_FRAC = 0.60f;

    const float lListX = 4.f;
    const float lListY = TAB_H + 4.f;
    const float lListYMax = MH - DASH_H - HINT_ZONE - 14.f;
    const float lDashX = 10.f;
    const float lDashY = MH - DASH_H - HINT_ZONE - 6.f;
    const float lDashW = MW - 20.f;
    const float lHintY = MH - 2.f - HINT_H;
    const float lHintX = 2.f;
    const float lHintW = MW - 4.f;

    const float baseContentW = MW - 8.f;
    const float listSideW = showSplit ? floorf(baseContentW * SPLIT_FRAC) : baseContentW;
    // #split-preview carries its own box-shadow glow (0 0 20px, see menu.rml)
    // which #panel doesn't clip (no overflow:hidden there) — a plain 4px
    // right margin, same as every other edge in this file, left only 4px of
    // clearance for a 20px blur, so the glow (and at high output resolutions
    // even the border itself) visibly bled past #panel's own right edge into
    // the game behind it. 24px = 20px blur radius + the usual 4px margin.
    const float PREVIEW_RIGHT_MARGIN = 24.f;
    const float prevSideW = showSplit ? (baseContentW - listSideW - PREVIEW_RIGHT_MARGIN) : 0.f;
    const float lPrevX = 4.f + listSideW + 4.f;
    const float lPrevY = TAB_H + 4.f;
    const float prevSideH = lListYMax - lPrevY;
    const float adjListW = listSideW - SCROLL_W - SCROLL_GAP;
    const float lScrollX = lListX + adjListW + SCROLL_GAP;
    // Stadiums list step: the search row (SEARCH_H) and the country strip
    // (STRIP_H) sit between the wizard header and the list; the on-screen
    // keyboard (5 rows of 34px + 4px gaps, plus its padding) takes the bottom
    // of the list column only — the hero preview keeps its full height.
    const float SEARCH_H = 32.f;
    const float STRIP_H = 44.f;
    const float OSK_H = 194.f;
    const float lBrowserY = lListY + (showHeader ? (HEADER_H + 4.f) : 0.f);
    const float lAdjListY = lBrowserY + (browserOn ? (SEARCH_H + 4.f + STRIP_H + 4.f) : 0.f);
    const float lListColYMax = lListYMax - (oskOn ? (OSK_H + 4.f) : 0.f);
    const float adjScrollH = (std::max)(1.f, lListColYMax - lAdjListY);
    const int visibleRows = (std::max)(1, (int)floorf(adjScrollH / ITEM_H));
    RmlOverlay_SetMenuVisibleRows(visibleRows);
    // Step 4: cache for the scrollbar event handlers (MenuEventListener),
    // which run from an event callback outside this function's call stack.
    g_cachedTotalCount = totalCount;
    g_cachedVisibleRows = visibleRows;
    g_cachedWindowBase = windowBase;
    g_cachedScrollOffset = scrollOffset;

    if (!g_menuDocShown) {
        g_menuDoc->Show(Rml::ModalFlag::None, Rml::FocusFlag::None);
        g_menuDocShown = true;
        g_panelOpenAnimActive = true;
        g_panelOpenAnimStartTick = GetTickCount64();
    }

    SetRectPx(g_panel, mx, my, MW, MH);
    ApplyPanelOpenAnim(g_panel);
    // Resize grip, tucked into #panel's own bottom-right rounded corner.
    const float GRIP_SIZE = 20.f;
    const float GRIP_MARGIN = 3.f;
    SetRectPx(g_resizeGrip, MW - GRIP_SIZE - GRIP_MARGIN, MH - GRIP_SIZE - GRIP_MARGIN, GRIP_SIZE, GRIP_SIZE);
    // Top accent bar (mirrors the sketch's #game-hud::before — RCSS has no
    // ::before/::after, so this is a real element instead, positioned with
    // explicit left/width rather than RCSS `right:`, per this file's
    // established caution around untested right+width interaction).
    SetRectPx(g_panelAccent, 40.f, -1.f, (std::max)(0.f, MW - 80.f), 3.f);
    // Brand title (mirrors the sketch's .top-bar: a fixed-width branding
    // block on the left, tabs occupying the rest of the row) — reserved
    // BEFORE the tab strip's own rect is computed, so the strip fills
    // exactly what's left rather than running under/over the brand block.
    // Wide enough for "CGFS" at 38px Teko + the "PORT v2.0" badge at 18px
    // (overlay.html's exact brand-title/brand-badge text and sizes) — may
    // need a visual tuning pass once seen live, no font-metrics API used
    // here to measure it precisely.
    const float BRAND_W = 270.f;
    const float BRAND_GAP = 10.f;
    SetRectPx(g_brandTitle, 12.f, 2.f, BRAND_W, TAB_H - 2.f);
    // Tab-switch (LB+RB / Left+Right) hint icons, flanking the tab strip
    // itself instead of living in the bottom hint bar — carve out fixed
    // space for them on each side the same way BRAND_W already does for the
    // brand block, rather than overlapping the strip's own flex-laid-out
    // tabs.
    const float TAB_HINT_SIZE = 26.f;
    const float TAB_HINT_GAP = 8.f;
    const float tabStripX = 4.f + BRAND_W + BRAND_GAP + TAB_HINT_SIZE + TAB_HINT_GAP;
    const float tabStripW = (std::max)(0.f, MW - tabStripX - TAB_HINT_GAP - TAB_HINT_SIZE - 2.f);
    SetRectPx(g_tabStrip, tabStripX, 2.f, tabStripW, TAB_H - 2.f);
    SetRectPx(g_contentBg, 2.f, TAB_H + 2.f, MW - 4.f, MH - TAB_H - 4.f);
    {
        float tabHintY = 2.f + (TAB_H - 2.f - TAB_HINT_SIZE) / 2.f;
        SetVisible(g_tabHintL, true, "block");
        SetVisible(g_tabHintR, true, "block");
        SetRectPx(g_tabHintL, tabStripX - TAB_HINT_GAP - TAB_HINT_SIZE, tabHintY, TAB_HINT_SIZE, TAB_HINT_SIZE);
        SetRectPx(g_tabHintR, tabStripX + tabStripW + TAB_HINT_GAP, tabHintY, TAB_HINT_SIZE, TAB_HINT_SIZE);
        if (gamepadMode) {
            SetIconSrcCached(g_tabHintL, g_tabHintLIconLoaded, MAX_IMG, gpDir, kGpIconFiles[GP_LB]);
            SetIconSrcCached(g_tabHintR, g_tabHintRIconLoaded, MAX_IMG, gpDir, kGpIconFiles[GP_RB]);
        } else {
            SetIconSrcCached(g_tabHintL, g_tabHintLIconLoaded, MAX_IMG, keyDir, kKeyIconFiles[KEY_LEFT]);
            SetIconSrcCached(g_tabHintR, g_tabHintRIconLoaded, MAX_IMG, keyDir, kKeyIconFiles[KEY_RIGHT]);
        }
    }

    // Which tab the mouse is actually over right now, if any — RmlUi already
    // tracks :hover internally from the mouse feed _sync_rmlui_menu_mouse_feed
    // writes every ~80ms (see cgfs16_rmlui.cpp's ProcessMouseMove call), so
    // this is just reading that state back, not detecting it ourselves.
    // First match wins on the (practically never happening) chance two
    // skewed tabs' boxes both report hover at a shared boundary pixel.
    int hoveredTab = -1;
    for (int i = 0; i < NUM_MENU_TABS; i++) {
        if (g_tab[i] && g_tab[i]->IsPseudoClassSet("hover")) {
            hoveredTab = i;
            break;
        }
    }
    // Animated tab-glider — slides to the hovered tab's slot if the mouse is
    // over one, else back to the active tab's (mirrors overlay.html's own
    // mouseenter/mouseleave moveGliderTo calls, which likewise re-target the
    // glider to whichever is relevant rather than always following the
    // clicked/active tab). Also re-slides on tabStripW changes (viewport
    // resize). Only calls RetargetTabGliderAnim when the target actually
    // changed — see ApplyTabGliderAnim's own comment for why the render
    // call below is unconditional every frame regardless.
    const long gliderTab = (hoveredTab >= 0) ? (long)hoveredTab : activeTab;
    {
        const float tabW = tabStripW / (float)NUM_MENU_TABS;
        if (gliderTab != g_gliderTabCache || fabsf(tabStripW - g_gliderTabStripWCache) > 0.5f) {
            RetargetTabGliderAnim((float)gliderTab * tabW, tabW);
            g_gliderTabCache = gliderTab;
            g_gliderTabStripWCache = tabStripW;
        }
        ApplyTabGliderAnim(g_tabGlider, TAB_H - 2.f);
    }

    for (int i = 0; i < NUM_MENU_TABS; i++) {
        bool active = (i == (int)activeTab);
        if (g_tab[i] && active != g_tabActiveCache[i]) {
            g_tab[i]->SetClass("active", active);
            g_tabActiveCache[i] = active;
        }
        // Dark text follows the glider itself, not the real active state —
        // see g_tabOnGliderCache's comment.
        bool onGlider = (i == (int)gliderTab);
        if (g_tab[i] && onGlider != g_tabOnGliderCache[i]) {
            g_tab[i]->SetClass("on-glider", onGlider);
            g_tabOnGliderCache[i] = onGlider;
        }
    }

    // ── Wizard header band
    SetVisible(g_wizardHeader, showHeader);
    if (showHeader) {
        SetRectPx(g_wizardHeader, lListX, lListY, adjListW + SCROLL_W + SCROLL_GAP, HEADER_H);
        if (g_wizardHeaderText) g_wizardHeaderText->SetInnerRML(WideToUtf8(listHeaderW));
    }

    // ── Stadiums list step: search field, match count, country strip and
    // the on-screen keyboard (under the list, in the same column).
    SyncStadiumBrowser(browserOn, oskOn, lListX, lBrowserY, adjListW + SCROLL_W + SCROLL_GAP,
                       SEARCH_H, STRIP_H, lListColYMax + 4.f, OSK_H, gamepadMode, gpDir);

    // ── Item list (fixed ROW_POOL-row pool; pool slot k = real item scrollOffset+k)
    // Hidden under the Team Kits editor, which takes the list + scrollbar's
    // rect (showSplit is off there, so that is the full content width).
    SetVisible(g_listArea, !kitEditor && !dashTab, "flex");
    SetRectPx(g_listArea, lListX, lAdjListY, adjListW, adjScrollH);
    // Row action hint (A/Enter) tracking — see its positioning block right
    // after this loop. Rows are plain flex-column in-flow (no per-row
    // SetRectPx), so pool slot k's panel-local rect is derivable directly:
    // top = lAdjListY + k*ITEM_H, same left/width as #list-area itself.
    long rowHintHoverAbsIndex = -1;
    float rowHintHoverLocalY = 0.f;
    long rowHintSelAbsIndex = -1;
    float rowHintSelLocalY = 0.f;
    float mouseXAbs = (float)RmlOverlay_MenuMouseX();
    float mouseYAbs = (float)RmlOverlay_MenuMouseY();
    for (int k = 0; k < ROW_POOL; k++) {
        long realIndex = scrollOffset + k;
        // Step 4: absolute index (into the full list, not just this window)
        // for MenuEventListener to report on a Click — cached even for
        // out-of-window slots for simplicity; the listener only trusts it
        // when g_rowShown[k] is also true.
        g_rowAbsIndex[k] = windowBase + realIndex;
        // !loading: hide every row while a new list is still being computed
        // rather than showing the previous (stale) one under the spinner.
        bool inWindow = !loading && !kitEditor && !dashTab && (k < visibleRows) && (realIndex < itemCount);
        if (inWindow != g_rowShown[k]) {
            // "flex", not "block": .row lays its optional .row-thumb and
            // .row-text side by side (see menu.rml) — needed for every tab,
            // not just Stadiums, since row-text must still get flex:1 1 auto
            // to fill the row when the thumb is hidden.
            SetVisible(g_row[k], inWindow, "flex");
            g_rowShown[k] = inWindow;
        }
        if (!inWindow) continue;
        bool selected = (realIndex == selIdx);
        if (selected != g_rowSelected[k]) {
            if (g_row[k]) g_row[k]->SetClass("selected", selected);
            g_rowSelected[k] = selected;
        }
        if (!showSplit) {
            float rowTopLocal = lAdjListY + (float)k * ITEM_H;
            // Hover only tested in keyboard/mouse mode — a gamepad user's
            // mouse cursor may be resting anywhere (stale position, not a
            // deliberate hover), and pressing A always activates the
            // selected row regardless, so trusting hover there would show
            // the hint on a row A won't actually activate.
            if (!gamepadMode) {
                float rowLeftAbs = mx + lListX;
                float rowTopAbs = my + rowTopLocal;
                if (mouseXAbs >= rowLeftAbs && mouseXAbs < rowLeftAbs + adjListW &&
                    mouseYAbs >= rowTopAbs && mouseYAbs < rowTopAbs + ITEM_H) {
                    rowHintHoverAbsIndex = realIndex;
                    rowHintHoverLocalY = rowTopLocal;
                }
            }
            if (selected) {
                rowHintSelAbsIndex = realIndex;
                rowHintSelLocalY = rowTopLocal;
            }
        }
        const wchar_t *text = RmlOverlay_MenuItemText((int)realIndex);
        if (g_rowTextCache[k] != text) {
            g_rowTextCache[k] = text;
            if (g_rowText[k]) g_rowText[k]->SetInnerRML(WideToUtf8(text));
        }

        // ── Row thumbnail (Phase 3, Stadiums tab only). RmlUi's own
        // RenderManager/FileTextureDatabase already caches loaded textures
        // by source path (Source/Core/TextureDatabase.h) — repeatedly
        // setting the same src across frames/elements is cheap and shared,
        // so no separate texture cache is needed here, just a per-row
        // reload guard to avoid redundant SetAttribute calls every frame.
        bool stadiumRow = (activeTab == TAB_STADIUMS);
        if (stadiumRow != g_rowStadiumStyled[k]) {
            if (g_row[k]) g_row[k]->SetClass("stadium-row", stadiumRow);
            g_rowStadiumStyled[k] = stadiumRow;
        }
        const wchar_t *thumbPath = stadiumRow ? RmlOverlay_MenuItemThumbPath((int)realIndex) : L"";
        if (g_rowThumbPathLoaded[k] != thumbPath) {
            g_rowThumbPathLoaded[k] = thumbPath;
            if (g_rowThumb[k]) {
                if (thumbPath[0]) {
                    g_rowThumb[k]->SetAttribute("src", WideToUtf8(thumbPath));
                    g_rowThumb[k]->SetProperty("display", "block");
                } else {
                    g_rowThumb[k]->SetProperty("display", "none");
                }
            }
        }
        // Country flag before the name (Stadiums under All; Python leaves
        // row_flag empty everywhere else).
        if (g_rowFlag[k]) {
            const wchar_t *flag = stadiumRow ? RmlOverlay_BrowserRowFlag((int)realIndex) : L"";
            const bool flagOn = flag[0] != L'\0' && RmlOverlay_BrowserFlagDir()[0] != L'\0';
            if (flagOn) {
                wchar_t file[BROWSER_ROW_FLAG_FILE] = {};
                _snwprintf_s(file, BROWSER_ROW_FLAG_FILE, _TRUNCATE, L"%s.png", flag);
                SetIconSrcCached(g_rowFlag[k], g_rowFlagLoaded[k], MAX_IMG, RmlOverlay_BrowserFlagDir(), file);
            }
            SetVisibleCached(g_rowFlag[k], flagOn, "block", g_rowFlagShown[k]);
        }
    }

    // ── Row action hint (A/Enter) — the split-preview tabs (Scoreboards/
    // Stadiums/TV Logos/Kits) get this inside their hero button instead (see
    // showSplit below); every other tab (just Movies) attaches it to
    // whichever row is hovered, falling back to the selected row when
    // nothing is (see the tracking above the loop).
    {
        long targetAbsIndex = (rowHintHoverAbsIndex >= 0) ? rowHintHoverAbsIndex : rowHintSelAbsIndex;
        float targetLocalY = (rowHintHoverAbsIndex >= 0) ? rowHintHoverLocalY : rowHintSelLocalY;
        bool showRowHint = !showSplit && !kitEditor && !dashTab && targetAbsIndex >= 0;
        SetVisible(g_rowActionHint, showRowHint, "block");
        if (showRowHint) {
            const float ROW_HINT_SIZE = 20.f;
            SetRectPx(g_rowActionHint, lListX + adjListW - ROW_HINT_SIZE - 6.f,
                      targetLocalY + (ITEM_H - ROW_HINT_SIZE) / 2.f, ROW_HINT_SIZE, ROW_HINT_SIZE);
            if (gamepadMode) {
                SetIconSrcCached(g_rowActionHint, g_rowActionHintIconLoaded, MAX_IMG, gpDir, kGpIconFiles[GP_A]);
            } else {
                SetIconSrcCached(g_rowActionHint, g_rowActionHintIconLoaded, MAX_IMG, keyDir, kKeyIconFiles[KEY_ENTER]);
            }
        }
    }

    // ── Empty state (overlays the same rect as the list area)
    bool empty = !loading && !kitEditor && !dashTab && (itemCount == 0);
    SetVisible(g_emptyState, empty, "flex");
    if (empty) SetRectPx(g_emptyState, lListX, lAdjListY, adjListW, adjScrollH);

    // ── Kits tab, Team Kits editor — same rect as the list + scrollbar;
    // hidden while a new list is being computed, like the rows above.
    SyncKitEditor(kitEditor && !loading, lListX, lAdjListY, adjListW + SCROLL_GAP + SCROLL_W, adjScrollH,
                  selIdx, gamepadMode, gpDir, keyDir);

    // ── Loading spinner — replaces the (stale) row list/empty-state while
    // Python computes a new one (see the `loading` comment above). Centered
    // over the same rect empty-state uses.
    SetVisible(g_loadingSpinner, loading, "block");
    if (loading) {
        const float SPIN_SIZE = 44.f;
        SetRectPx(g_loadingSpinner,
                  lListX + (adjListW - SPIN_SIZE) / 2.f,
                  lAdjListY + (adjScrollH - SPIN_SIZE) / 2.f,
                  SPIN_SIZE, SPIN_SIZE);
    }

    // ── Scrollbar (none under the Team Kits editor: its 12 rows always fit)
    SetVisible(g_scrollTrack, !kitEditor && !dashTab, "block");
    SetRectPx(g_scrollTrack, lScrollX, lAdjListY, SCROLL_W, adjScrollH);
    long maxScrollTotal = (std::max)(0L, totalCount - (long)visibleRows);
    if (!loading && !kitEditor && !dashTab && maxScrollTotal > 0) {
        long realScroll = scrollOffset + windowBase;
        float thumbH = (std::max)(22.f, adjScrollH * ((float)visibleRows / (float)totalCount));
        if (thumbH > adjScrollH) thumbH = adjScrollH;
        float thumbRange = (std::max)(1.f, adjScrollH - thumbH);
        float thumbY = ((float)realScroll / (float)maxScrollTotal) * thumbRange;
        SetVisible(g_scrollThumb, true);
        SetRectPx(g_scrollThumb, 1.f, thumbY, SCROLL_W - 2.f, thumbH);
    } else {
        SetVisible(g_scrollThumb, false);
    }

    // ── Split preview / hero panel (scoreboards/stadiums/tvlogos/kits tabs)
    SetVisible(g_splitPreview, showSplit && !loading, "flex");
    // The Movies video quad is only ever positioned from inside the block
    // below; with no hero panel (Team Kits editor, Stadiums filter bubble)
    // nothing must be left drawing where it last was.
    if (!showSplit) RmlOverlay_SetVideoHeroRect(false, 0.f, 0.f, 0.f, 0.f);
    if (showSplit) {
        SetRectPx(g_splitPreview, lPrevX, lPrevY, prevSideW, prevSideH);
        const wchar_t *imgPath = RmlOverlay_ImagePath();
        if (wcscmp(imgPath, g_previewPathLoaded) != 0) {
            wcscpy_s(g_previewPathLoaded, imgPath);
            if (g_previewImg) {
                if (imgPath[0]) {
                    g_previewImg->SetAttribute("src", WideToUtf8(imgPath));
                    g_previewImg->SetProperty("display", "block");
                } else {
                    g_previewImg->SetProperty("display", "none");
                }
            }
        }
        // Hero title mirrors the selected item's own row text — no separate
        // "tag"/description data source exists (see the g_heroTitle comment
        // above), so this is deliberately just the item name, not the
        // sketch's fuller flavor copy.
        const wchar_t *heroText = RmlOverlay_MenuItemText((int)selIdx);
        if (g_heroTitleTextLoaded != heroText) {
            g_heroTitleTextLoaded = heroText;
            if (g_heroTitle) g_heroTitle->SetInnerRML(WideToUtf8(heroText));
        }
        // Movies tab live video hero — see OverlayVideoShared's header
        // comment in cgfs16_overlay.cpp for the whole pipeline. While
        // Python is actively streaming frames (movie_preview_runtime.py
        // leaves image_path empty for this case, so the block above already
        // hides #preview-img for us), hide #hero-fade too — its title-
        // legibility gradient would otherwise render UNDER the video quad
        // (drawn after Context::Render(), see RmlOverlay_RenderFrame) with
        // nothing left to fade — and hand the actual draw target rect over
        // to cgfs16_rmlui.cpp, letterboxed to fit #hero-img-wrap the same
        // way #preview-img's own max-width/max-height:100% + centered flex
        // layout would for a static image.
        bool movieHeroActive = (activeTab == TAB_MOVIES) && RmlOverlay_VideoPlaying();
        if (g_heroFade) g_heroFade->SetProperty("display", movieHeroActive ? "none" : "block");
        // Mute toggle — only meaningful (and only shown) while a video is
        // genuinely playing; muting a placeholder icon makes no sense. Icon
        // src is a full path Python already resolved to mute.png/unmute.png
        // (RmlOverlay_VideoMuteIconPath — same "Python resolves, C++ just
        // binds src" convention #preview-img's own imgPath block above
        // uses), reload-on-change cached the same way.
        SetVisible(g_heroMuteBtn, movieHeroActive, "flex");
        if (movieHeroActive) {
            const wchar_t *muteIconPath = RmlOverlay_VideoMuteIconPath();
            if (wcscmp(muteIconPath, g_heroMuteIconPathLoaded) != 0) {
                wcscpy_s(g_heroMuteIconPathLoaded, muteIconPath);
                if (g_heroMuteIcon) {
                    if (muteIconPath[0]) {
                        g_heroMuteIcon->SetAttribute("src", WideToUtf8(muteIconPath));
                        g_heroMuteIcon->SetProperty("display", "block");
                    } else {
                        g_heroMuteIcon->SetProperty("display", "none");
                    }
                }
            }
            // Gamepad-X hint badge beside it — hidden in keyboard/mouse mode
            // (click is self-explanatory there), same role .hero-btn-icon
            // plays for the Select button, just as a second icon instead of
            // swapping the one icon in place (this button has no text label
            // to sit next to).
            if (g_heroMuteGpIcon) {
                if (gamepadMode) {
                    SetIconSrcCached(g_heroMuteGpIcon, g_heroMuteGpIconLoaded, MAX_IMG, gpDir, kGpIconFiles[GP_X]);
                    g_heroMuteGpIcon->SetProperty("display", "block");
                } else {
                    g_heroMuteGpIcon->SetProperty("display", "none");
                }
            }
        }
        if (movieHeroActive && g_heroImgWrap) {
            Rml::Vector2f wrapPos = g_heroImgWrap->GetAbsoluteOffset();
            Rml::Vector2f wrapSize = g_heroImgWrap->GetBox().GetSize();
            if (wrapSize.x > 0.f && wrapSize.y > 0.f) {
                float wrapAspect = wrapSize.x / wrapSize.y;
                const float videoAspect = (float)OVERLAY_VIDEO_W / (float)OVERLAY_VIDEO_H;
                float qw, qh;
                if (videoAspect > wrapAspect) { qw = wrapSize.x; qh = qw / videoAspect; }
                else                          { qh = wrapSize.y; qw = qh * videoAspect; }
                float qx = wrapPos.x + (wrapSize.x - qw) / 2.f;
                float qy = wrapPos.y + (wrapSize.y - qh) / 2.f;
                RmlOverlay_SetVideoHeroRect(true, qx, qy, qw, qh);
            } else {
                RmlOverlay_SetVideoHeroRect(false, 0.f, 0.f, 0.f, 0.f);
            }
        } else {
            RmlOverlay_SetVideoHeroRect(false, 0.f, 0.f, 0.f, 0.f);
        }
        // Select (A/Enter) hint, inline next to the "Select" label — the row
        // action hint (above) is deliberately skipped for these tabs instead.
        if (gamepadMode) {
            SetIconSrcCached(g_heroBtnIcon, g_heroBtnIconLoaded, MAX_IMG, gpDir, kGpIconFiles[GP_A]);
        } else {
            SetIconSrcCached(g_heroBtnIcon, g_heroBtnIconLoaded, MAX_IMG, keyDir, kKeyIconFiles[KEY_ENTER]);
        }
        // Press feedback for input methods that don't drive RmlUi's own
        // :active pseudo-class — see g_heroPressedCache's comment. Used to
        // also force a permanent .hero-highlight (mirroring :hover) for the
        // whole time gamepadMode was true, tied to "is a gamepad the active
        // input method at all" rather than any real per-frame hover/focus
        // signal — reported live 2026-09-15 as looking wrong: the button sat
        // permanently grown/glowing from the moment the menu opened, with no
        // in/out transition ever visible, unlike keyboard/mouse where the
        // button sits flat until a real :hover actually happens (which is
        // rare — the resting look IS the normal look there). Removed rather
        // than fixed-to-be-transient: with a gamepad there's no cursor to
        // meaningfully hover in the first place, so there was no real event
        // to gate it on other than "gamepad connected" — reusing that read
        // exactly reproduced the reported bug. The on-screen A/Enter icon
        // (g_heroBtnIcon, just above) already conveys "this is what
        // activates" without an always-on glow.
        if (g_heroBtn) {
            bool activateDown = RmlOverlay_MenuActivateDown();
            if (activateDown != g_heroPressedCache) {
                g_heroBtn->SetClass("hero-pressed", activateDown);
                g_heroPressedCache = activateDown;
            }
        }
    }

    // ── F12 Dashboard tab — from just under the tab strip down to the hint
    // bar, full panel width (same 4px side margins as the list).
    ApplyPanelOpacity();
    SyncDashboardTab(dashTab, lListX, lListY, MW - 8.f, (std::max)(1.f, lHintY - 6.f - lListY));

    // ── Dashboard band (every tab except Dashboard, which shows the same
    // match block itself)
    SetVisible(g_dashboard, !dashTab, "flex");
    SetRectPx(g_dashboard, lDashX, lDashY, lDashW, DASH_H);
    const wchar_t *homePath = RmlOverlay_HomeCrestPath();
    if (wcscmp(homePath, g_homeCrestPathLoaded) != 0) {
        wcscpy_s(g_homeCrestPathLoaded, homePath);
        if (g_homeCrest) {
            if (homePath[0]) {
                g_homeCrest->SetAttribute("src", WideToUtf8(homePath));
                g_homeCrest->SetProperty("display", "block");
            } else {
                g_homeCrest->SetProperty("display", "none");
            }
        }
    }
    const wchar_t *awayPath = RmlOverlay_AwayCrestPath();
    if (wcscmp(awayPath, g_awayCrestPathLoaded) != 0) {
        wcscpy_s(g_awayCrestPathLoaded, awayPath);
        if (g_awayCrest) {
            if (awayPath[0]) {
                g_awayCrest->SetAttribute("src", WideToUtf8(awayPath));
                g_awayCrest->SetProperty("display", "block");
            } else {
                g_awayCrest->SetProperty("display", "none");
            }
        }
    }
    // #dash-score (crest/score/crest + match clock) only makes sense once a
    // team context exists — same signal ("do we have a crest to show")
    // individual crests already gated on pre-redesign — rather than showing
    // a bare "0 x 0 / 00:00" with no crests on menu screens with no match
    // context (Setup tab, main menu, etc.).
    SetVisible(g_dashScore, homePath[0] != L'\0' || awayPath[0] != L'\0', "flex");
    if (g_dashScoreText) g_dashScoreText->SetInnerRML(WideToUtf8(RmlOverlay_ScoreText()));
    if (g_dashTimeText) g_dashTimeText->SetInnerRML(WideToUtf8(RmlOverlay_MatchTimeText()));
    long dashCount = (std::max)(0L, (std::min)((long)MAX_DASH_ITEMS, RmlOverlay_DashboardItemCount()));
    for (int i = 0; i < MAX_DASH_ITEMS; i++) {
        bool show = (i < dashCount);
        SetVisible(g_dashLine[i], show, "block");
        if (show && g_dashLine[i]) g_dashLine[i]->SetInnerRML(WideToUtf8(RmlOverlay_DashboardItemText(i)));
    }

    // ── Hint bar — only one row shown at a time (keyboard/mouse XOR gamepad,
    // see gamepadMode above). Both rows are still positioned identically
    // every frame (viewport-dependent); icons/labels are only (re)loaded
    // when the icon directory changes (set once by Python shortly after
    // injection, so that's a rare, not per-frame, operation).
    SetVisible(g_hintKeyRow, !gamepadMode, "flex");
    SetVisible(g_hintGpRow, gamepadMode, "flex");
    SetRectPx(g_hintKeyRow, lHintX, lHintY, lHintW, HINT_H);
    SetRectPx(g_hintGpRow, lHintX, lHintY, lHintW, HINT_H);
    if (wcscmp(gpDir, g_gpIconDirLoaded) != 0 &&
        RmlMenu_LoadIconRow(g_hintGpIcon1, g_hintGpIcon2, kGpHints, kGpIconFiles, gpDir)) {
        wcscpy_s(g_gpIconDirLoaded, gpDir);
    }
    if (wcscmp(keyDir, g_keyIconDirLoaded) != 0 &&
        RmlMenu_LoadIconRow(g_hintKeyIcon1, g_hintKeyIcon2, kKeyHints, kKeyIconFiles, keyDir)) {
        wcscpy_s(g_keyIconDirLoaded, keyDir);
    }
    // F12 Dashboard: what the focused element does, next to Close — "Open tab"
    // (A / Enter) on a card with a tab, "Toggle" (A / Enter) on a module or
    // the open-on-Dashboard switch, "Adjust" (D-pad / Left Right) on the
    // opacity slider. Replaces the old "A / click = open its tab" line.
    {
        int action = dashTab ? DashFocusAction() : DASH_ACT_NONE;
        bool on = action != DASH_ACT_NONE;
        SetVisible(g_hintOpenKey, on && !gamepadMode, "flex");
        SetVisible(g_hintOpenGp, on && gamepadMode, "flex");
        if (on) {
            bool adjust = action == DASH_ACT_ADJUST;
            if (gamepadMode)
                SetIconSrcCached(g_hintOpenGpIcon, g_hintOpenGpIconLoaded, MAX_IMG, gpDir,
                                 kGpIconFiles[adjust ? GP_DPAD : GP_A]);
            else
                SetIconSrcCached(g_hintOpenKeyIcon, g_hintOpenKeyIconLoaded, MAX_IMG, keyDir,
                                 kKeyIconFiles[adjust ? KEY_LEFT : KEY_ENTER]);
            if (!gamepadMode && adjust)
                SetIconSrcCached(g_hintOpenKeyIcon2, g_hintOpenKeyIcon2Loaded, MAX_IMG, keyDir, kKeyIconFiles[KEY_RIGHT]);
            SetVisible(g_hintOpenKeyIcon2, adjust, "block");
            if (action != g_hintActionShown) {
                g_hintActionShown = action;
                const char *text = action == DASH_ACT_OPEN_TAB ? "Open tab"
                                 : action == DASH_ACT_TOGGLE ? "Toggle" : "Adjust";
                if (g_hintOpenKeyLabel) g_hintOpenKeyLabel->SetInnerRML(text);
                if (g_hintOpenGpLabel) g_hintOpenGpLabel->SetInnerRML(text);
            }
        }
    }

    // Live mouse feed used to be fed into the shared Rml::Context right here
    // — moved to RmlOverlay_RenderFrame (cgfs16_rmlui.cpp), which now does it
    // ONCE per frame against the one Context every document (this menu, the
    // stadium panel, the stadium picker, ...) actually shares, rather than
    // living inside this function specifically. Being here meant it only
    // ever ran while THIS document's own `visible` was true (this function
    // returns early above when it isn't) — so a mouse click aimed at the
    // stadium picker while the general menu was closed never reached RmlUi's
    // mouse processing AT ALL, confirmed live (arrows/Enter worked once the
    // keyboard-hook-side bugs were fixed; clicks still did nothing until
    // this was relocated). See RmlOverlay_RenderFrame's own comment.
}

// See the declaration in cgfs16_rmlui_menu.h — lets RmlOverlay_RenderFrame
// know it still has to call RmlMenu_Sync (and thus keep rendering) even
// though menu_visible itself has already flipped to 0, so the close-out
// animation above actually gets frames to run in and its Hide()/state-reset
// eventually happens instead of being starved forever.
bool RmlMenu_DocShown() {
    return g_menuDocShown;
}
