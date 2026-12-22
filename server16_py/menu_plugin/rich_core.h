// rich_core.h - the rich-1 requests of SERVER16_Menu.asi: the pure state machine behind the "Rich" menu (an
// overlay the plugin draws itself while FIFA's ActionScript host feeds it keys). No Windows, no files, no clock:
// the caller passes now_ms. Included by menu_protocol.h right after MenuState, so
// include menu_protocol.h, not this file. Everything is inline.
//
// Requests (routed from AnswerMenu; text in, text out):
//   RICH|open|rich-1|<NAME>=<code>|...  -> RICH|on  when the renderer is ready, has
//                                          not failed and its hook ran in the last 2 s: open (not shown yet),
//            [|LANG=<code>]                first tab, row 0, key names stored, the model parsed from the menu
//                                          text of the bridge's last OPEN (menu.text: the same text the host
//                                          read; a later OPEN is used only at the next RICH|open), LANG = the
//                                          host's language (menu_model resolves it), tick = now
//                                          RICH|off otherwise (another protocol, no renderer, no hooked frame
//                                          lately): the host then shows a notice
//   RICH|tick                           -> OK (tick = now, shown) while open, else OFF; also OFF (and closed)
//                                          when the renderer saw no frame for 2 s (the hook is no longer
//                                          reached: another mod rewrote the slot, ...)
//   RICH|themed                         -> RICH|yes once the renderer took FIFA's colours from the panel under its
//                                          own (the host may hide that one), else RICH|no
//   RICH|video|<playing>                -> where FIFA's own player shows the selected row's movie (rich_detail::Video)
//   RICH|filters                        -> RICH|yes while OPTION_TOP (Y) goes to the picker's filters and back (the
//                                          host's button legend says so), else RICH|no
//   RICH|close                          -> OK, closed (what was changed is dropped)
// The host sent SEQ=<its last record number> at RICH|open: the menu edits (a menu_session::Session answers the keys)
//   KEY|<code>                          -> UI_UP / UI_DOWN: a row, L1 / R1: a page of rows, UI_LEFT / UI_RIGHT: the
//                                          row's value, L2 / R2: tab, ADVANCE, BACK, OPTION_TOP (menu_session.h); the answer is
//                                          the sound to play: SND|IMMEDIATE_MOVE_CURSOR, SND|TOGGLE_UPDATE (a value or
//                                          a tab), SND|PRIMARY_SELECT, SND|CANCEL; OK: nothing happened; or
//                                          EXIT|<seq>: closed, what changed is saved (pending_record: AnswerMenu
//                                          writes it) and <seq> is the last record number now
//   RICH|exit                           -> the host leaves by itself: saved as BACK does, EXIT|<seq> (OFF: not open)
// No SEQ= (an older host): read only, as follows
//   KEY|<code>                          -> while open:
//                                          UI_UP / UI_DOWN: previous / next of the rows shown, clamped (no wrap)
//                                            -> SND|IMMEDIATE_MOVE_CURSOR when the row changed, else OK
//                                          L2 / R2: previous / next tab, wrapping, row 0, out of an entry
//                                            -> SND|TOGGLE_UPDATE (what FIFA's BasePageToggle.next/previous
//                                            plays when GameSettings changes tab); OK with one tab or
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
// The names are the INPUTCODE names the host sends: UI_UP, UI_DOWN, UI_LEFT, UI_RIGHT, ADVANCE, BACK, L1, R1, L2, R2.
// FIFA names the shoulders the other way round (HelpManager.GetIconName): its L1 / R1 are LT / RT, L2 / R2 are
// LB / RB. A
// code may belong to several names; the first rule above whose name maps to it wins.
// The renderer (Task 3) sets renderer_ready / failed / last_frame_ms and reads the rest under the same lock as
// AnswerMenu.
// `shown`: RICH|open arrives at data load, before the host's initGUI, while FIFA still shows the outgoing hub;
// only the host's first RICH|tick (sent from initGUI / late load) lets the renderer draw (and sample the theme).

#pragma once

#include <map>
#include <memory>
#include <string>
#include <string_view>
#include <vector>

#include "bridge_core.h"
#include "menu_model.h"
#include "menu_session.h"
#include "rich_rml.h"  // VideoUiRect

namespace bridge {

constexpr const char* kRichProtocol = "rich-1";
constexpr unsigned long long kRichTickTimeoutMs = 2000;  // the host ticks every ~500 ms; silence = menu gone
constexpr unsigned long long kRichTypedEchoMs = 150;     // a typed key FIFA may still report as a menu key
constexpr unsigned long long kRichHitchMs = 2000;        // FIFA presents every ~16 ms; silence = hook not reached (or a disk hitch)
constexpr unsigned long long kRichFrameTimeoutMs = 500;  // the same for reading the PC keyboard: sooner

// a direction (or page key) that may be held: the panel repeats it itself, FIFA's own repeat is slow
enum class Hold { None, Up, Down, Left, Right, PageUp, PageDown };
constexpr unsigned long long kRichRepeatDelayMs = 400;  // as the F12 menu's country change (0.40 s, then every tick)
constexpr unsigned long long kRichRepeatMs = 40;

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
    int view_version = 0;              // changes whenever `view` was rebuilt (open, a key that changed something)
    std::unique_ptr<menu_session::Session> session;  // the menu being edited (SEQ= sent); null: read only
    menu_model::Saved saved;           // what the saves of this FIFA session left: kept between opens
    menu_model::Saved pending_saved;   // `saved` once pending_record is written
    std::string pending_record;        // a record to write (AnswerMenu does, in the same request)
    unsigned long long last_typed_ms = 0;  // the last TypedKey
    Hold hold = Hold::None;            // the direction pressed last, while it may still be held (RichRepeat)
    unsigned long long hold_next_ms = 0;
    bool hold_repeating = false;
    bool pad = true;                   // the last input came from a controller (kept between opens): RichDevice
    bool themed = false;               // the renderer has the theme's colours: the host may hide FIFA's panel
    bool theme_known = false;          // sampled in this FIFA session: later opens are `themed` from the start
    std::string video_wanted;          // RICH|video: the selected row's video, and since when
    unsigned long long video_wanted_ms = 0;
    unsigned long long video_playing_ms = 0;  // since when FIFA plays it (0: not yet)
    std::string video_live;            // the one the panel leaves a hole for
    std::string log;                   // a line for the plugin's log (the caller takes it)
};

// one key of the PC keyboard while the search field takes text (rich_typing.h)
struct TypedKey {
    enum Kind { Char, Erase, Done } kind = Char;
    std::string utf8;  // Char
};

// what the mouse did since the last frame, over the document of view_version
struct MouseInput {
    enum Target { None, Tab, TabPrev, TabNext, Row, Prev, Next, Key } target = None;
    int index = 0;  // Tab, Key: which one; Row, Prev, Next: the row of the window
    int view_version = 0;
    bool moved = false, click = false;
    int wheel = 0;  // notches, up > 0
};

// The renderer is ready but its hook has not run for kRichFrameTimeoutMs: nothing would be drawn.
inline bool RichFramesStale(const RichState& rich, unsigned long long now_ms,
                            unsigned long long timeout_ms = kRichFrameTimeoutMs) {
    return rich.renderer_ready && now_ms > rich.last_frame_ms && now_ms - rich.last_frame_ms > timeout_ms;
}

// The renderer draws only once the host has ticked (shown) and while it keeps ticking.
inline bool RichShouldDraw(const RichState& rich, unsigned long long now_ms) {
    return rich.open && rich.shown && !rich.failed &&
           (now_ms <= rich.last_tick_ms || now_ms - rich.last_tick_ms <= kRichTickTimeoutMs);
}

// The search field takes text and the panel is on screen: the plugin reads the PC keyboard.
inline bool RichWantsTyping(const RichState& rich, unsigned long long now_ms) {
    return RichShouldDraw(rich, now_ms) && !RichFramesStale(rich, now_ms) && rich.session && rich.session->typing();
}

constexpr unsigned long long kRichVideoDelayMs = 300;   // the selection stays that long before its video is loaded
constexpr unsigned long long kRichVideoStartMs = 700;   // FIFA's player shows its first picture; the still until then

namespace rich_detail {

inline std::string SelectedVideo(const menu_model::View& view) {
    if (!view.notice.empty() || view.osk_visible || view.columns > 0) return std::string();
    for (const menu_model::ViewRow& row : view.rows) {
        if (row.selected) return row.video;
    }
    return std::string();
}

inline void Publish(RichState& rich) {
    rich.view = rich.session->view();
    rich.view.pad = rich.pad;
    rich.view.video = !rich.video_live.empty() && SelectedVideo(rich.view) == rich.video_live;
    rich.row = rich.view.selected_row;
    ++rich.view_version;
}

// closed without saving
inline void Drop(RichState& rich, const char* why) {
    if (rich.open && rich.session && rich.session->changed())
        rich.log = std::string("[Rich] changes dropped: ") + why;
    rich.open = false;
    rich.session.reset();
}

// Server 16 is not running: only a notice, no rows; Back leaves
inline void ShowOff(RichState& rich) {
    Drop(rich, "Server 16 is not running");
    rich.open = true;
    rich.prepared = menu_model::Prepare(menu_model::Parse("TABS="), rich.lang);
    rich.nav = menu_model::Nav();
    rich.hold = Hold::None;
    rich.hold_repeating = false;
    rich.view = menu_model::BuildFrom(rich.prepared, rich.nav);
    rich.view.notice = rich_tokens::Render("{{bridge_off}}", rich.prepared.lang);
    rich.view.server_off = true;
    rich.row = 0;
    ++rich.view_version;
}

// RICH|video|<the video FIFA's player plays now, for the host>: what it should play where the picture goes,
// "RICH|video|x|y|w|h|<video>|<still>" (1280x720 units); "RICH|video" for nothing; "RICH|wait": as it is.
inline std::string Video(std::string_view playing, RichState& rich, unsigned long long now_ms) {
    if (!rich.open || !rich.session) return "RICH|video";
    const std::string wanted = SelectedVideo(rich.view);
    if (wanted != rich.video_wanted) {
        rich.video_wanted = wanted;
        rich.video_wanted_ms = now_ms;
        rich.video_playing_ms = 0;
    }
    if (wanted.empty()) {
        rich.video_live.clear();  // (its hole went with the selection)
        return "RICH|video";
    }
    if (playing != wanted) {
        rich.video_playing_ms = 0;
        rich.video_live.clear();
        if (rich.view.video) Publish(rich);
        if (now_ms - rich.video_wanted_ms < kRichVideoDelayMs) return "RICH|wait";
    } else if (rich.video_playing_ms == 0) {
        rich.video_playing_ms = now_ms;
    } else if (now_ms - rich.video_playing_ms >= kRichVideoStartMs && !rich.view.video) {
        rich.video_live = wanted;
        Publish(rich);
    }
    std::string still;
    for (const menu_model::ViewRow& row : rich.view.rows) {
        if (row.selected) still = row.image;
    }
    const rich_rml::Rect r = rich_rml::VideoUiRect();
    return "RICH|video|" + std::to_string(r.left) + "|" + std::to_string(r.top) + "|" + std::to_string(r.right - r.left) +
           "|" + std::to_string(r.bottom - r.top) + "|" + wanted + "|" + still;
}

inline bool HasKey(const RichState& rich, const char* name, long long code) {
    const auto it = rich.keys.find(name);
    return it != rich.keys.end() && it->second == code;
}

// a code Key acts on: one of the names it handles, as the host sent them at RICH|open (release codes 1538/1540,
// 501, UI_LEFT / UI_RIGHT ... are not: Key answers them OK without building the list)
inline bool IsMappedKey(const RichState& rich, long long code) {
    for (const char* name : {"UI_UP", "UI_DOWN", "L1", "R1", "L2", "R2", "ADVANCE", "BACK", "OPTION_TOP"}) {
        if (HasKey(rich, name, code)) return true;
    }
    return false;
}

inline std::string Open(std::string_view args, const MenuState& menu, RichState& rich, unsigned long long now_ms) {
    Drop(rich, "opened again");
    rich.shown = false;
    rich.themed = rich.theme_known;
    rich.video_wanted.clear();
    rich.video_live.clear();
    rich.video_playing_ms = 0;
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
    if (!rich.renderer_ready || rich.failed || RichFramesStale(rich, now_ms, kRichHitchMs))
        return "RICH|off";
    rich.keys.clear();
    rich.lang.clear();
    bool editable = false;
    for (size_t i = 2; i < parts.size(); ++i) {
        const size_t eq = parts[i].find('=');
        if (eq == std::string_view::npos || eq == 0) continue;
        if (parts[i].substr(0, eq) == "LANG") {
            rich.lang = std::string(parts[i].substr(eq + 1));
            continue;
        }
        long long code = 0;
        if (!detail::ParseInt(parts[i].substr(eq + 1), code)) continue;
        if (parts[i].substr(0, eq) == "SEQ") {  // both menus number their records together: the app skips a repeated one
            editable = true;
            if (code > rich.saved.seq) rich.saved.seq = code;
            continue;
        }
        rich.keys[std::string(parts[i].substr(0, eq))] = static_cast<int>(code);
    }
    rich.model = menu_model::Parse(menu.text);
    rich.nav = menu_model::Nav();
    rich.last_typed_ms = 0;
    rich.hold = Hold::None;
    rich.hold_repeating = false;
    if (menu.app_off) {
        ShowOff(rich);
    } else if (editable) {
        rich.session = std::make_unique<menu_session::Session>(rich.model, rich.lang, rich.saved, menu.stadiums,
                                                               menu.groups);
        Publish(rich);
    } else {
        rich.prepared = menu_model::Prepare(rich.model, rich.lang);
        rich.view = menu_model::BuildFrom(rich.prepared, rich.nav);
        rich.row = 0;
        ++rich.view_version;
    }
    rich.open = true;
    rich.last_tick_ms = now_ms;
    return "RICH|on";
}

// leaves the editable menu: the record of what changed goes to pending_record
inline std::string Exit(RichState& rich) {
    rich.pending_saved = rich.saved;
    rich.pending_record = rich.session->TakeRecord(rich.pending_saved);
    rich.session.reset();
    rich.open = false;
    return "EXIT|" + std::to_string(rich.pending_record.empty() ? rich.saved.seq : rich.pending_saved.seq);
}

inline Hold HoldOf(const RichState& rich, long long code) {
    static constexpr std::pair<const char*, Hold> kHolds[] = {{"UI_UP", Hold::Up},     {"UI_DOWN", Hold::Down},
                                                              {"UI_LEFT", Hold::Left}, {"UI_RIGHT", Hold::Right},
                                                              {"L1", Hold::PageUp},    {"R1", Hold::PageDown}};
    for (const auto& h : kHolds) {
        if (HasKey(rich, h.first, code)) return h.second;
    }
    return Hold::None;
}

inline menu_session::Effect Go(menu_session::Session& s, Hold hold) {
    switch (hold) {
    case Hold::Up: return s.Move(-1);
    case Hold::Down: return s.Move(1);
    case Hold::Left: return s.Toggle(-1);
    case Hold::Right: return s.Toggle(1);
    case Hold::PageUp: return s.typing() ? menu_session::Effect::None : s.Move(-s.PageRows());
    case Hold::PageDown: return s.typing() ? menu_session::Effect::None : s.Move(s.PageRows());
    default: return menu_session::Effect::None;
    }
}

inline std::string SessionKey(long long code, RichState& rich, unsigned long long now_ms) {
    using menu_session::Effect;
    // a key typed in the search is not a menu key too, should FIFA have seen it
    if (rich.last_typed_ms != 0 && now_ms - rich.last_typed_ms < kRichTypedEchoMs) return "OK";
    menu_session::Session& s = *rich.session;
    Effect effect = Effect::None;
    const Hold hold = HoldOf(rich, code);
    if (hold == Hold::None && IsMappedKey(rich, code)) rich.hold = Hold::None;
    if (hold != Hold::None) {
        if (hold == rich.hold && rich.hold_repeating) return "SND|IMMEDIATE_MOVE_CURSOR";  // FIFA's own repeat: only heard
        effect = Go(s, hold);
        if (hold != rich.hold) {
            rich.hold = hold;
            rich.hold_next_ms = now_ms + kRichRepeatDelayMs;
            rich.hold_repeating = false;
        }
    } else if (HasKey(rich, "L2", code) || HasKey(rich, "R2", code)) {
        effect = s.Tabs(HasKey(rich, "R2", code) ? 1 : -1);
    } else if (HasKey(rich, "ADVANCE", code)) {
        effect = s.Advance();
    } else if (HasKey(rich, "BACK", code)) {
        effect = s.Back();
    } else if (HasKey(rich, "OPTION_TOP", code)) {
        effect = s.ToFilters();
    }
    if (effect == Effect::None) return "OK";
    if (effect == Effect::Exit) return Exit(rich);
    Publish(rich);
    if (effect == Effect::Moved) return "SND|IMMEDIATE_MOVE_CURSOR";
    if (effect == Effect::Changed) return "SND|TOGGLE_UPDATE";
    return effect == Effect::Selected ? "SND|PRIMARY_SELECT" : "SND|CANCEL";
}

inline std::string Key(std::string_view args, RichState& rich, unsigned long long now_ms) {
    if (!rich.open || rich.failed) {
        Drop(rich, "the renderer failed");
        return "OFF";
    }
    rich.last_tick_ms = now_ms;
    long long code = 0;
    if (!detail::ParseInt(args, code)) return "OK";
    rich.last_key = static_cast<int>(code);
    if (rich.session) return SessionKey(code, rich, now_ms);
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
    } else if (HasKey(rich, "L2", code) || HasKey(rich, "R2", code)) {
        if (tabs > 1) {
            nav.tab = (nav.tab + (HasKey(rich, "R2", code) ? 1 : tabs - 1)) % tabs;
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

// The player changed between the controller and the keyboard / mouse: the panel's hints follow.
inline void RichDevice(RichState& rich, bool pad) {
    if (rich.pad == pad) return;
    rich.pad = pad;
    if (rich.open && rich.session) rich_detail::Publish(rich);
}

// Before a KEY request is answered. FIFA does not say where a key comes from: a keyboard key that is down now means the
// keyboard; a mouse used just now may have clicked FIFA's button legend (it sends that button); else the controller.
inline void RichKeyDevice(RichState& rich, std::string_view request, bool keyboard, bool mouse) {
    long long code = 0;
    if (!rich.open || request.substr(0, 4) != "KEY|" || !detail::ParseInt(request.substr(4), code)) return;
    if (!rich_detail::IsMappedKey(rich, code) && rich_detail::HoldOf(rich, code) == Hold::None) return;  // a release
    if (keyboard || !mouse) RichDevice(rich, !keyboard);
}

// Every frame while a direction is pressed: down = it is physically held (rich_typing::HoldDown). Repeats it.
inline void RichRepeat(RichState& rich, bool down, unsigned long long now_ms) {
    if (rich.hold == Hold::None) return;
    if (!down || !rich.session || !RichShouldDraw(rich, now_ms)) {
        rich.hold = Hold::None;
        rich.hold_repeating = false;
        return;
    }
    if (now_ms < rich.hold_next_ms) return;
    rich.hold_repeating = true;
    rich.hold_next_ms = now_ms + kRichRepeatMs;
    if (rich_detail::Go(*rich.session, rich.hold) != menu_session::Effect::None) rich_detail::Publish(rich);
}

// The mouse over the panel: moving highlights, the left button is A (or the arrow / tab / key under it), the wheel
// moves the highlight. The right button does nothing (the user's choice, prueba 29).
inline void RichMouse(RichState& rich, const MouseInput& in, unsigned long long now_ms) {
    using menu_session::Effect;
    if (!rich.session || !RichShouldDraw(rich, now_ms)) return;
    menu_session::Session& s = *rich.session;
    bool changed = false;
    const auto did = [&changed](Effect e) { changed = changed || e != Effect::None; };
    if (in.wheel != 0 && !s.typing()) {
        const int step = rich.view.columns == 0 && rich.view.total_rows > menu_model::kVisibleRows ? 3 : 1;
        did(s.Move(-in.wheel * step));
    } else if (in.view_version == rich.view_version && (in.moved || in.click)) {  // else: the target is an old one
        const bool row = in.target == MouseInput::Row || in.target == MouseInput::Prev || in.target == MouseInput::Next;
        const int at = rich.view.Position(in.index);
        if (in.target == MouseInput::Key) {
            did(s.PointKey(in.index));
            if (in.click) did(s.Advance());
        } else if (in.click && s.typing()) {  // anywhere else closes the search field
            s.EndTyping();
            changed = true;
            did(s.Point(row ? at : -1));
        } else if (row) {
            did(s.Point(at));
            if (in.click)
                did(in.target == MouseInput::Prev ? s.Toggle(-1) : in.target == MouseInput::Next ? s.Toggle(1) : s.Click());
        } else if (in.click && in.target == MouseInput::Tab) {
            did(s.TabTo(in.index));
        } else if (in.click && in.target != MouseInput::None) {
            did(s.Tabs(in.target == MouseInput::TabNext ? 1 : -1));
        }
    }
    if (changed) {
        rich.hold = Hold::None;
        rich.hold_repeating = false;
        rich_detail::Publish(rich);
    }
}

// One key of the PC keyboard, read by the plugin while RichWantsTyping.
inline void RichTyped(RichState& rich, const TypedKey& key, unsigned long long now_ms) {
    if (!rich.open || !rich.session || !rich.session->typing()) return;
    if (key.kind == TypedKey::Char) {
        rich.session->Type(key.utf8);
    } else if (key.kind == TypedKey::Erase) {
        rich.session->Erase();
    } else {
        rich.session->EndTyping();
    }
    rich.last_typed_ms = now_ms;
    rich.pad = false;
    rich_detail::Publish(rich);
}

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
        if (!rich.open || rich.failed || RichFramesStale(rich, now_ms, kRichHitchMs)) {
            rich_detail::Drop(rich, "the panel is not drawn any more");
            return "OFF";
        }
        rich.last_tick_ms = now_ms;
        rich.shown = true;
        return "OK";
    }
    if (sub == "themed") return rich.open && rich.themed ? "RICH|yes" : "RICH|no";
    if (sub == "video") return rich_detail::Video(args.size() > 6 ? args.substr(6) : std::string_view(), rich, now_ms);
    if (sub == "filters") return rich.open && rich.session && rich.session->HasFilters() ? "RICH|yes" : "RICH|no";
    if (sub == "close") {
        rich_detail::Drop(rich, "closed by the host");
        return "OK";
    }
    if (sub == "exit") {
        if (!rich.open) return "OFF";
        if (rich.session) return rich_detail::Exit(rich);
        rich.open = false;
        return "EXIT";
    }
    return "ERR|RICH";
}

}  // namespace bridge
