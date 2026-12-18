// cgfs16_dashboard_shared.h
// --------------------------
// F12 Dashboard tab block of OverlayShared (cgfs16_overlay.cpp keeps it as the
// last field, `dashboard`). Unlike the rest of OverlayShared this one block is
// a shared type: cgfs16_rmlui_menu.cpp copies it whole through
// RmlOverlay_DashboardSnapshot() instead of calling ~60 narrow accessors, and
// one definition here means the two translation units cannot drift apart.
//
// MUST match _DashboardShared and its row structs in d3d_injector.py
// (tests/test_overlay_dashboard_shared.py pins every size/offset; the
// static_asserts under CGFS16_LAYOUT_CHECK in cgfs16_overlay.cpp pin the same
// numbers on this side). Every member is wchar_t or LONG: 4-byte alignment,
// no padding surprises between MSVC and ctypes. Design and protocol:
// docs/overlay-dashboard.md.
//
// Seqlock: Python (single writer) makes `seq` odd, writes every field, sets
// `active`, makes `seq` even again. Readers copy only on an even seq and drop
// the copy if seq moved during it (RmlOverlay_DashboardSnapshot).
#pragma once
#include <windows.h>

#define DASH_TITLE        32
#define DASH_LABEL        32
#define DASH_VALUE        64
#define DASH_DETAIL       128
#define DASH_TIME         8
#define DASH_IMG          512   // = MAX_IMG
#define DASH_SECTIONS     6     // match, state, active assets, plugins, activity, gamepads
#define DASH_STATUS_ROWS  6
#define DASH_CARDS        7     // card 0 = stadium
#define DASH_PLUGINS      32    // whole list; #dt-plug-list scrolls (overflow-y: auto)
#define DASH_FEED         24    // activity history, newest first; #dt-feed-list scrolls
#define DASH_PADS         4     // gamepad_bridge_runtime.SLOT_COUNT
#define DASH_PAD_NOTES    2     // HidHide, ViGEmBus
#define DASH_MODULES      24    // Modules panel ([Modules] of FSW/settings.ini); #dt-mod-list scrolls
// Panel background opacity (percent), = d3d_injector.PANEL_OPACITY_*.
#define DASH_OPACITY_MIN  40
#define DASH_OPACITY_MAX  100

// tone: 0 normal, 1 ok (green), 2 warning (amber), 3 muted (grey), 4 accent (cyan)
#define DASH_TONE_NORMAL  0
#define DASH_TONE_OK      1
#define DASH_TONE_WARN    2
#define DASH_TONE_MUTED   3
#define DASH_TONE_ACCENT  4
// badge_kind: 0 none, 1 team, 2 tournament, 3 round, 4 kit mixer, 5 random
#define DASH_BADGE_NONE        0
#define DASH_BADGE_TEAM        1
#define DASH_BADGE_TOURNAMENT  2
#define DASH_BADGE_ROUND       3
#define DASH_BADGE_KIT_MIXER   4
#define DASH_BADGE_RANDOM      5

struct DashStatusRow {                           // 200 bytes
    wchar_t label[DASH_LABEL];
    wchar_t value[DASH_VALUE];
    volatile LONG tone;
    volatile LONG progress_x100;                 // -1 = no bar, 0..10000
};
struct DashCard {                                // 584 bytes
    wchar_t label[DASH_LABEL];
    wchar_t badge[DASH_LABEL];
    wchar_t value[DASH_VALUE];
    wchar_t detail[DASH_DETAIL];
    wchar_t icon[DASH_LABEL];                    // resources/rmlui/icons/<icon>.png, "" = none
    volatile LONG badge_kind;
    volatile LONG target_tab;                    // -1 = not clickable
};
struct DashPlugin {                              // 324 bytes
    wchar_t name[DASH_VALUE];
    wchar_t info[DASH_VALUE];
    wchar_t state[DASH_LABEL];
    volatile LONG tone;
};
struct DashFeedLine {                            // 276 bytes
    wchar_t time[DASH_TIME];
    wchar_t text[DASH_DETAIL];
    volatile LONG tone;
};
struct DashPad {                                 // 404 bytes
    wchar_t slot[DASH_TIME];
    wchar_t name[DASH_VALUE];
    wchar_t info[DASH_VALUE];
    wchar_t state[DASH_VALUE];
    volatile LONG tone;                          // DASH_TONE_MUTED = empty slot
};
struct DashNote {                                // 68 bytes
    wchar_t text[DASH_LABEL];
    volatile LONG tone;
};

struct DashModule {                              // 132 bytes
    wchar_t label[DASH_LABEL];
    wchar_t group[DASH_LABEL];                   // category heading, only on a group's first row
    volatile LONG on;
};
struct DashboardShared {                         // 37620 bytes
    volatile LONG seq;                           // seqlock: odd = writing, even = stable, 0 = never written
    volatile LONG active;                        // 0 = "no data" (FIFA not attached)
    wchar_t section_titles[DASH_SECTIONS][DASH_TITLE];
    wchar_t header_status[DASH_VALUE];
    volatile LONG header_status_tone;
    wchar_t header_detail[DASH_VALUE];
    wchar_t match_title[DASH_DETAIL];
    wchar_t home_name[DASH_LABEL];
    wchar_t away_name[DASH_LABEL];
    wchar_t match_footer_left[DASH_VALUE];
    wchar_t match_footer_right[DASH_VALUE];
    volatile LONG status_count;
    DashStatusRow status[DASH_STATUS_ROWS];
    volatile LONG card_count;
    DashCard cards[DASH_CARDS];
    wchar_t stadium_preview_path[DASH_IMG];
    wchar_t plugins_note[DASH_VALUE];
    volatile LONG plugin_count;                  // rows filled (<= DASH_PLUGINS)
    volatile LONG plugin_total;                  // real count; > plugin_count = "+N"
    DashPlugin plugins[DASH_PLUGINS];
    wchar_t plugins_empty[DASH_DETAIL];
    volatile LONG feed_count;
    DashFeedLine feed[DASH_FEED];                // newest first
    DashNote pad_notes[DASH_PAD_NOTES];
    DashPad pads[DASH_PADS];
    // Keyboard/gamepad focus, written by Python on its own (NOT under the
    // seqlock — read it with RmlOverlay_DashboardFocus(), not from a
    // snapshot): zone * 1000 + row, zones DASH_ZONE_*; -1 = nothing focused.
    volatile LONG focus;
    // --- appended 2026-12-17: Modules panel + Overlay settings strip ---
    wchar_t modules_title[DASH_TITLE];
    wchar_t settings_title[DASH_TITLE];
    wchar_t opt_open_label[DASH_VALUE];          // "Always open on Dashboard"
    wchar_t opt_opacity_label[DASH_VALUE];       // "Panel opacity"
    volatile LONG opt_open_on;
    volatile LONG module_count;
    DashModule modules[DASH_MODULES];
    // F12 panel background opacity in percent, written by Python on its own
    // (NOT under the seqlock — read it with RmlOverlay_PanelOpacity(); it
    // applies on every tab). 0 = never written: keep menu.rml's #panel colour.
    volatile LONG panel_opacity;
    // --- appended 2026-12-17: per-card thumbnail shown at the card's right
    // (the TV logo card: the installed logo, tvlogo_preview.py); "" = none.
    // Written under the seqlock with the cards.
    wchar_t card_thumbs[DASH_CARDS][DASH_IMG];
    // --- appended 2026-12-18: "Pause movie preview" settings row (settings
    // row 1; the movie card then shows its still instead of playing).
    // Written under the seqlock.
    wchar_t opt_pause_label[DASH_VALUE];
    volatile LONG opt_pause_on;
};

// Focus zones (= overlay_dashboard_nav.py CARDS..MODULES).
#define DASH_ZONE_CARDS    0
#define DASH_ZONE_PLUGINS  1
#define DASH_ZONE_FEED     2
#define DASH_ZONE_SETTINGS 3                     // row 0 open-on-Dashboard switch, row 1 opacity slider
#define DASH_ZONE_MODULES  4

// Defined in cgfs16_overlay.cpp. Copies the block into *out when Python has
// published a stable version different from *lastSeq; returns true (and
// updates *lastSeq) only for a copy that is known not to be torn.
bool RmlOverlay_DashboardSnapshot(DashboardShared *out, long *lastSeq);
long RmlOverlay_DashboardFocus();
long RmlOverlay_PanelOpacity();
