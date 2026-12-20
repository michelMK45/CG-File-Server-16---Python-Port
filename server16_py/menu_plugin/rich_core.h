// rich_core.h - the rich-1 requests of SERVER16_Menu.asi: the pure state machine behind the "Rich" menu (an
// overlay the plugin draws itself while FIFA's ActionScript host feeds it keys). No Windows, no files, no clock:
// the caller passes now_ms. Included by menu_protocol.h right after MenuState (AnswerRich reads menu.style), so
// include menu_protocol.h, not this file. Everything is inline.
//
// Requests (routed from AnswerMenu; text in, text out):
//   RICH|open|rich-1|<NAME>=<code>|...  -> RICH|on  when menu.style == "rich" and the renderer is ready, has
//                                          not failed and its hook ran in the last 500 ms: open (not shown yet),
//                                          row 0, key names stored, tick = now
//                                          RICH|off otherwise (another protocol, no STYLE=rich, no renderer, no
//                                          hooked frame lately): the host then shows the native menu
//   RICH|tick                           -> OK (tick = now, shown) while open, else OFF; also OFF (and closed)
//                                          when the renderer saw no frame for 500 ms (the hook is no longer
//                                          reached: another mod rewrote the slot, ...)
//   RICH|close                          -> OK, closed
//   KEY|<code>                          -> while open: UI_UP / UI_DOWN move row 0..2 -> SND|IMMEDIATE_MOVE_CURSOR,
//                                          ADVANCE -> SND|PRIMARY_SELECT, BACK -> EXIT (closed), any other
//                                          code -> OK; last_key and tick always updated
//                                          not open or failed: OFF (and closed)
// The names are the INPUTCODE names the host sends: UI_UP, UI_DOWN, ADVANCE, BACK. A code may belong to several
// names; any name that maps to it counts.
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

namespace bridge {

constexpr const char* kRichProtocol = "rich-1";
constexpr unsigned long long kRichTickTimeoutMs = 2000;  // the host ticks every ~500 ms; silence = menu gone
constexpr unsigned long long kRichFrameTimeoutMs = 500;  // FIFA presents every ~16 ms; silence = hook not reached
constexpr int kRichRows = 3;

struct RichState {
    bool open = false, failed = false, renderer_ready = false;
    int row = 0;                       // highlighted demo row 0..2
    int last_key = 0;                  // shown on the panel
    unsigned long long last_tick_ms = 0;
    bool shown = false;                    // false from RICH|open until the host's first RICH|tick
    unsigned long long last_frame_ms = 0;  // last hooked Present (renderer, every frame)
    std::map<std::string, int> keys;   // INPUTCODE name -> code, from RICH|open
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
    for (size_t i = 2; i < parts.size(); ++i) {
        const size_t eq = parts[i].find('=');
        long long code = 0;
        if (eq == std::string_view::npos || eq == 0 || !detail::ParseInt(parts[i].substr(eq + 1), code)) continue;
        rich.keys[std::string(parts[i].substr(0, eq))] = static_cast<int>(code);
    }
    rich.open = true;
    rich.row = 0;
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
    if (HasKey(rich, "UI_UP", code)) {
        if (rich.row > 0) --rich.row;
        return "SND|IMMEDIATE_MOVE_CURSOR";
    }
    if (HasKey(rich, "UI_DOWN", code)) {
        if (rich.row < kRichRows - 1) ++rich.row;
        return "SND|IMMEDIATE_MOVE_CURSOR";
    }
    if (HasKey(rich, "ADVANCE", code)) return "SND|PRIMARY_SELECT";
    if (HasKey(rich, "BACK", code)) {
        rich.open = false;
        return "EXIT";
    }
    return "OK";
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
