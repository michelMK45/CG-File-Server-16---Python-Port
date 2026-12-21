// rich_core.h - the rich-1 requests of SERVER16_Menu.asi: the pure state machine behind the "Rich" menu (an
// overlay the plugin draws itself while FIFA's ActionScript host feeds it keys). No Windows, no files, no clock:
// the caller passes now_ms. Included by menu_protocol.h right after MenuState (AnswerRich reads menu.style), so
// include menu_protocol.h, not this file. Everything is inline.
//
// Requests (routed from AnswerMenu; text in, text out):
//   RICH|open|rich-1|<NAME>=<code>|...  -> RICH|on  when menu.style == "rich" and the renderer is ready, has
//                                          not failed and its hook ran in the last 500 ms: open (not shown yet),
//            [|LANG=<code>]                first tab, row 0, key names stored, the model parsed from the menu
//                                          text of the bridge's last OPEN (menu.text: the same text the host
//                                          read; a later OPEN is used only at the next RICH|open), LANG = the
//                                          host's language (menu_model resolves it), tick = now
//                                          RICH|off otherwise (another protocol, no STYLE=rich, no renderer, no
//                                          hooked frame lately): the host then shows the native menu
//   RICH|tick                           -> OK (tick = now, shown) while open, else OFF; also OFF (and closed)
//                                          when the renderer saw no frame for 500 ms (the hook is no longer
//                                          reached: another mod rewrote the slot, ...)
//   RICH|close                          -> OK, closed
//   KEY|<code>                          -> while open (read only: no value changes in phase 2):
//                                          UI_UP / UI_DOWN: previous / next of the rows shown, clamped (no wrap)
//                                            -> SND|IMMEDIATE_MOVE_CURSOR when the row changed, else OK
//                                          L1 / R1: previous / next tab, wrapping, row 0, out of an entry
//                                            -> SND|TOGGLE_UPDATE (what FIFA's BasePageToggle.next/previous
//                                            plays when GameSettings changes tab on L1/R1); OK with one tab or
//                                            none (the shell toggles only with more than one)
//                                          ADVANCE on a list tab's entry -> its rows, on the first asset,
//                                            SND|PRIMARY_SELECT; elsewhere OK
//                                          BACK in an entry -> the list, on that entry, SND|CANCEL;
//                                            elsewhere EXIT (closed)
//                                          UI_LEFT / UI_RIGHT and any other code -> OK
//                                          last_key and tick always updated
//                                          not open or failed: OFF (and closed)
// The view the panel draws is built here, on the thread of the request: RICH|open and every key that changed
// something store it in RichState::view (12 rows around the selection, the no-data notice when the data has no tab),
// so the renderer copies a snapshot (view_version says it changed) and never builds one at Present.
// The names are the INPUTCODE names the host sends: UI_UP, UI_DOWN, UI_LEFT, UI_RIGHT, ADVANCE, BACK, L1, R1. A
// code may belong to several names; the first rule above whose name maps to it wins.
// The renderer (Task 3) sets renderer_ready / failed / last_frame_ms and reads the rest under the same lock as
// AnswerMenu.
// `shown`: RICH|open arrives at data load, before the host's initGUI, while FIFA still shows the outgoing hub;
// only the host's first RICH|tick (sent from initGUI / late load) lets the renderer draw (and sample the theme).

#pragma once

#include <map>
#include <string>
#include <string_view>
#include <vector>

#include "bridge_core.h"
#include "menu_model.h"

namespace bridge {

constexpr const char* kRichProtocol = "rich-1";
constexpr unsigned long long kRichTickTimeoutMs = 2000;  // the host ticks every ~500 ms; silence = menu gone
constexpr unsigned long long kRichFrameTimeoutMs = 500;  // FIFA presents every ~16 ms; silence = hook not reached

struct RichState {
    bool open = false, failed = false, renderer_ready = false;
    int row = 0;                       // the highlighted row (nav.row; the panel draws `view`, not this)
    int last_key = 0;                  // the last KEY code (not drawn)
    unsigned long long last_tick_ms = 0;
    bool shown = false;                    // false from RICH|open until the host's first RICH|tick
    unsigned long long last_frame_ms = 0;  // last hooked Present (renderer, every frame)
    std::map<std::string, int> keys;   // INPUTCODE name -> code, from RICH|open
    menu_model::Model model;           // the menu text of the bridge's OPEN, parsed at RICH|open (kept while open)
    menu_model::Prepared prepared;     // the model in the open's language, made once per open (read only while open)
    menu_model::Nav nav;
    menu_model::View view;             // the snapshot the renderer copies: built here (Open / Key), never at Present.
                                       // Valid only while `open`: after close / EXIT / OFF / a refused open it is stale,
                                       // so the renderer gates on RichShouldDraw before using it
    std::string lang;                  // LANG= of RICH|open (the host's language); empty: none sent
    int l1 = -1, r1 = -1;              // L1= / R1= of RICH|open; -1: not sent (an older host)
    int view_version = 0;              // changes whenever `view` was rebuilt (open, a key that changed something)
};

// The renderer is ready but its hook has not run for kRichFrameTimeoutMs: nothing would be drawn.
inline bool RichFramesStale(const RichState& rich, unsigned long long now_ms) {
    return rich.renderer_ready && now_ms > rich.last_frame_ms && now_ms - rich.last_frame_ms > kRichFrameTimeoutMs;
}

// The renderer draws only once the host has ticked (shown) and while it keeps ticking.
inline bool RichShouldDraw(const RichState& rich, unsigned long long now_ms) {
    return rich.open && rich.shown && !rich.failed &&
           (now_ms <= rich.last_tick_ms || now_ms - rich.last_tick_ms <= kRichTickTimeoutMs);
}

namespace rich_detail {

inline bool HasKey(const RichState& rich, const char* name, long long code) {
    const auto it = rich.keys.find(name);
    return it != rich.keys.end() && it->second == code;
}

// a code Key acts on: one of the names it handles, as the host sent them at RICH|open (release codes 1538/1540,
// 501, UI_LEFT / UI_RIGHT ... are not: Key answers them OK without building the list)
inline bool IsMappedKey(const RichState& rich, long long code) {
    for (const char* name : {"UI_UP", "UI_DOWN", "L1", "R1", "ADVANCE", "BACK"}) {
        if (HasKey(rich, name, code)) return true;
    }
    return false;
}

inline std::string Open(std::string_view args, const MenuState& menu, RichState& rich, unsigned long long now_ms) {
    rich.open = false;
    rich.shown = false;
    // args = "open|<protocol>|NAME=code|..."
    std::vector<std::string_view> parts;
    size_t start = 0;
    for (;;) {
        const size_t at = args.find('|', start);
        parts.push_back(args.substr(start, at == std::string_view::npos ? std::string_view::npos : at - start));
        if (at == std::string_view::npos) break;
        start = at + 1;
    }
    if (parts.size() < 2 || parts[1] != kRichProtocol) return "RICH|off";
    if (menu.style != "rich" || !rich.renderer_ready || rich.failed || RichFramesStale(rich, now_ms))
        return "RICH|off";
    rich.keys.clear();
    rich.lang.clear();
    for (size_t i = 2; i < parts.size(); ++i) {
        const size_t eq = parts[i].find('=');
        if (eq == std::string_view::npos || eq == 0) continue;
        if (parts[i].substr(0, eq) == "LANG") {
            rich.lang = std::string(parts[i].substr(eq + 1));
            continue;
        }
        long long code = 0;
        if (!detail::ParseInt(parts[i].substr(eq + 1), code)) continue;
        rich.keys[std::string(parts[i].substr(0, eq))] = static_cast<int>(code);
    }
    const auto l1 = rich.keys.find("L1");
    const auto r1 = rich.keys.find("R1");
    rich.l1 = l1 != rich.keys.end() ? l1->second : -1;
    rich.r1 = r1 != rich.keys.end() ? r1->second : -1;
    rich.model = menu_model::Parse(menu.text);
    rich.prepared = menu_model::Prepare(rich.model, rich.lang);
    rich.nav = menu_model::Nav();
    rich.view = menu_model::BuildFrom(rich.prepared, rich.nav);
    rich.open = true;
    rich.row = 0;
    ++rich.view_version;
    rich.last_tick_ms = now_ms;
    return "RICH|on";
}

inline std::string Key(std::string_view args, RichState& rich, unsigned long long now_ms) {
    if (!rich.open || rich.failed) {
        rich.open = false;
        return "OFF";
    }
    rich.last_tick_ms = now_ms;
    long long code = 0;
    if (!detail::ParseInt(args, code)) return "OK";
    rich.last_key = static_cast<int>(code);
    if (!IsMappedKey(rich, code)) return "OK";  // nothing to do: never build the list for it
    // the whole list (not the window): the keys navigate every row; nav as shown (Build clamps it)
    const menu_model::View view = menu_model::BuildFrom(rich.prepared, rich.nav, false);
    menu_model::Nav nav = rich.nav;
    nav.tab = view.current_tab;
    nav.in_entry = view.in_entry;
    nav.row = 0;
    for (size_t i = 0; i < view.rows.size(); ++i) {
        if (view.rows[i].selected) nav.row = static_cast<int>(i);
    }
    const int rows = static_cast<int>(view.rows.size());
    const int tabs = static_cast<int>(view.tabs.size());
    std::string answer = "OK";
    if (HasKey(rich, "UI_UP", code)) {
        if (nav.row > 0) {
            --nav.row;
            answer = "SND|IMMEDIATE_MOVE_CURSOR";
        }
    } else if (HasKey(rich, "UI_DOWN", code)) {
        if (nav.row < rows - 1) {
            ++nav.row;
            answer = "SND|IMMEDIATE_MOVE_CURSOR";
        }
    } else if (HasKey(rich, "L1", code) || HasKey(rich, "R1", code)) {
        if (tabs > 1) {
            nav.tab = (nav.tab + (HasKey(rich, "R1", code) ? 1 : tabs - 1)) % tabs;
            nav.row = 0;
            nav.in_entry = false;
            nav.first_visible = 0;
            answer = "SND|TOGGLE_UPDATE";
        }
    } else if (HasKey(rich, "ADVANCE", code)) {
        if (!view.in_entry && nav.row < rows && view.rows[static_cast<size_t>(nav.row)].entry >= 0) {
            nav.in_entry = true;
            nav.entry = view.rows[static_cast<size_t>(nav.row)].entry;
            nav.first_visible = 0;
            nav.row = 0;
            const menu_model::View opened = menu_model::BuildFrom(rich.prepared, nav, false);
            nav.row = opened.rows.size() > 1 ? 1 : 0;  // the stadium is fixed: on its first asset (as the AS2)
            answer = "SND|PRIMARY_SELECT";
        }
    } else if (HasKey(rich, "BACK", code)) {
        if (!view.in_entry) {
            rich.open = false;
            return "EXIT";
        }
        nav.in_entry = false;
        nav.first_visible = 0;
        nav.row = 0;
        const menu_model::View list = menu_model::BuildFrom(rich.prepared, nav, false);
        for (size_t i = 0; i < list.rows.size(); ++i) {
            if (list.rows[i].entry == nav.entry) nav.row = static_cast<int>(i);
        }
        answer = "SND|CANCEL";
    }
    if (answer != "OK") {
        // publish the new snapshot; first_visible is kept in nav so the window moves by one row at a time
        rich.view = menu_model::BuildFrom(rich.prepared, nav);
        nav.first_visible = rich.view.first_visible;
        rich.nav = nav;
        rich.row = nav.row;
        ++rich.view_version;
    }
    return answer;
}

}  // namespace rich_detail

// request is "RICH" or "KEY" with its arguments after the first '|' (args; empty when there is no bar).
inline std::string AnswerRich(std::string_view request, const MenuState& menu, RichState& rich,
                              unsigned long long now_ms) {
    const size_t bar = request.find('|');
    const std::string_view command = request.substr(0, bar);
    const std::string_view args = bar == std::string_view::npos ? std::string_view() : request.substr(bar + 1);
    if (command == "KEY") return rich_detail::Key(args, rich, now_ms);
    if (command != "RICH") return detail::Err(command);
    const std::string_view sub = args.substr(0, args.find('|'));
    if (sub == "open") return rich_detail::Open(args, menu, rich, now_ms);
    if (sub == "tick") {
        if (!rich.open || rich.failed || RichFramesStale(rich, now_ms)) {
            rich.open = false;
            return "OFF";
        }
        rich.last_tick_ms = now_ms;
        rich.shown = true;
        return "OK";
    }
    if (sub == "close") {
        rich.open = false;
        return "OK";
    }
    return "ERR|RICH";
}

}  // namespace bridge
