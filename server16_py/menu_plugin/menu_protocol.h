// menu_protocol.h - the menu-3 protocol of SERVER16_Menu.asi: the in-game R3 menu's data and saves through
// ION_Settings.CGFS16Call. Pure logic over a Files interface (the plugin passes Win32 files, the host test a
// fake), so bridge_core_test.cpp builds and runs it on the host. Everything is inline.
//
// Files in data_dir = <game>\data\ui\cgfs16:
//   menu.txt                  written by the app: the menu's data text in chunks separated by '\x1e', then
//                             '\x1d' and the stadium catalog (a file without it has none):
//                             'G\t<group>\t<label>\t<count>' and 'S\t<name>\t<title>\t<group>\t<letter>\t<search>\t<preview>'
//   menu_out\NNNNNNNN.txt     written here: one menu save ("CGFS16OUT|v1|...|END") per file, read by the app; numbered after
//                             the highest one found
//
// Requests (text in, text out):
//   OPEN            -> OK|menu-3|<the app's language: menu.txt's LANG, may be empty>  (menu.txt read and kept: RICH|open
//                      builds the menu from this snapshot until the next OPEN) | ERR|nodata
//   LOG|<text>      -> OK (the plugin's LogCall writes it to SERVER16_Menu.log)
//   RICH|... , KEY|<code>  -> rich-1, see rich_core.h
//   PING            -> PONG|menu-3
//   anything else   -> ERR|<command, or "empty">

#pragma once

#include <cstdint>
#include <cstdio>
#include <string>
#include <string_view>
#include <vector>

#include "bridge_core.h"
#include "menu_session.h"

namespace bridge {

constexpr const char* kProtocol = "menu-3";
constexpr char kChunkSep = '\x1e';
constexpr char kCatalogSep = '\x1d';

struct Files {
    virtual ~Files() = default;
    virtual bool Read(const std::wstring& path, std::string* data) = 0;  // false: missing or unreadable
    virtual bool WriteAtomic(const std::wstring& path, const std::string& data) = 0;
    virtual std::vector<std::wstring> List(const std::wstring& dir) = 0;  // file names only
    virtual bool MakeDir(const std::wstring& dir) = 0;
    // is the named mutex Server 16 holds for its whole life (menu.txt's APP= line) there?
    virtual bool AppRunning(const std::string& lock) = 0;
};

using Stadium = menu_session::Stadium;  // the catalog's rows (the Rich picker reads the same ones)
using Group = menu_session::Group;

struct MenuState {
    std::vector<Group> groups;      // the catalog of the last OPEN
    std::vector<Stadium> stadiums;
    std::string text;       // the whole menu.txt of the last OPEN (RICH|open builds the Rich menu's model from it)
    std::string app_lock;   // value of its APP= line (empty: an app that does not name its lock)
    bool app_off = false;   // Server 16 was not running at the last OPEN: a notice, no data
    uint32_t next_seq = 0;  // 0: not looked at menu_out yet
};

}  // namespace bridge

#include "rich_core.h"  // RichState + AnswerRich; needs MenuState above

namespace bridge {

namespace menu_detail {

constexpr std::string_view kRecordHead = "CGFS16OUT|v1|";
constexpr std::string_view kRecordTail = "|END";

// "NNNNNNNN.txt" (exactly 8 digits) -> its number; 0 for any other name.
inline uint32_t SeqOfName(const std::wstring& name) {
    if (name.size() != 12 || name.compare(8, 4, L".txt") != 0) return 0;
    uint32_t v = 0;
    for (size_t i = 0; i < 8; ++i) {
        const wchar_t c = name[i];
        if (c < L'0' || c > L'9') return 0;
        v = v * 10 + static_cast<uint32_t>(c - L'0');
    }
    return v;
}

// s split at every `sep` (an empty s gives one empty part)
inline std::vector<std::string_view> SplitView(std::string_view s, char sep) {
    std::vector<std::string_view> out;
    size_t start = 0;
    for (;;) {
        const size_t at = s.find(sep, start);
        out.push_back(s.substr(start, at == std::string_view::npos ? std::string_view::npos : at - start));
        if (at == std::string_view::npos) return out;
        start = at + 1;
    }
}

inline void ReadCatalog(std::string_view text, MenuState& state) {
    for (std::string_view line : SplitView(text, '\n')) {
        if (!line.empty() && line.back() == '\r') line.remove_suffix(1);
        const std::vector<std::string_view> f = SplitView(line, '\t');
        if (f[0] == "G" && f.size() == 4) {
            state.groups.push_back({std::string(f[1]), std::string(f[2]), std::string(f[3])});
        } else if (f[0] == "S" && f.size() == 7) {
            state.stadiums.push_back({std::string(f[1]), std::string(f[2]), std::string(f[3]), std::string(f[4]),
                                      std::string(f[5]), std::string(f[6])});
        }
    }
}

// value of the last "<name><value>" line (name with its '=') of the data text (all chunks, before the catalog); empty
// if none
inline std::string ReadLine(std::string_view data, std::string_view name) {
    std::string value;
    for (std::string_view chunk : SplitView(data, kChunkSep)) {  // a chunk boundary also ends a line
        for (std::string_view line : SplitView(chunk, '\n')) {
            if (!line.empty() && line.back() == '\r') line.remove_suffix(1);
            if (line.substr(0, name.size()) == name) value = std::string(line.substr(name.size()));
        }
    }
    return value;
}

inline bool AppOff(Files& files, const MenuState& state) {
    return !state.app_lock.empty() && !files.AppRunning(state.app_lock);
}

inline std::string Open(Files& files, MenuState& state, const std::wstring& data_dir) {
    state.groups.clear();
    state.stadiums.clear();
    state.text.clear();
    state.app_lock.clear();
    state.app_off = false;
    std::string data;
    if (!files.Read(data_dir + L"\\menu.txt", &data)) return "ERR|nodata";
    const size_t cat = data.find(kCatalogSep);
    const std::string_view app_data = std::string_view(data).substr(0, cat);
    state.app_lock = ReadLine(app_data, "APP=");
    const std::string lang = ReadLine(app_data, "LANG=");
    state.app_off = AppOff(files, state);
    if (state.app_off) {
        data.clear();  // RICH|open shows a notice
    } else if (cat != std::string::npos) {
        ReadCatalog(std::string_view(data).substr(cat + 1), state);
    }
    state.text = std::move(data);
    return std::string("OK|") + kProtocol + "|" + lang;
}

inline std::string Save(std::string_view record, Files& files, MenuState& state, const std::wstring& data_dir) {
    if (record.size() < kRecordHead.size() + kRecordTail.size() ||
        record.substr(0, kRecordHead.size()) != kRecordHead ||
        record.substr(record.size() - kRecordTail.size()) != kRecordTail) {
        return "ERR|record";
    }
    const std::wstring out_dir = data_dir + L"\\menu_out";
    files.MakeDir(out_dir);  // may already exist
    if (state.next_seq == 0) {
        uint32_t highest = 0;
        for (const std::wstring& name : files.List(out_dir)) {
            const uint32_t n = SeqOfName(name);
            if (n > highest) highest = n;
        }
        state.next_seq = highest + 1;
    }
    wchar_t name[16];
    std::swprintf(name, 16, L"%08u.txt", state.next_seq);
    if (!files.WriteAtomic(out_dir + L"\\" + name, std::string(record))) return "ERR|write";
    return "OK|" + std::to_string(state.next_seq++);
}

}  // namespace menu_detail

// rich/now_ms: the plugin's one RichState and the clock (GetTickCount64); the host test passes its own.
inline std::string AnswerMenu(std::string_view request, Files& files, MenuState& state,
                              const std::wstring& data_dir, RichState& rich, unsigned long long now_ms) {
    const size_t bar = request.find('|');
    const std::string_view command = request.substr(0, bar);
    const std::string_view args = bar == std::string_view::npos ? std::string_view() : request.substr(bar + 1);
    if (command == "OPEN" && bar == std::string_view::npos) return menu_detail::Open(files, state, data_dir);
    if (command == "RICH" || command == "KEY") {
        // Server 16 closed while the menu is open (the host ticks twice a second)
        if (request == "RICH|tick" && rich.open && rich.session && menu_detail::AppOff(files, state))
            rich_detail::ShowOff(rich);
        const std::string answer = AnswerRich(request, state, rich, now_ms);
        if (!rich.pending_record.empty()) {  // the Rich menu closed with changes: its record
            const std::string record = std::move(rich.pending_record);
            rich.pending_record.clear();
            const std::string saved = menu_detail::Save(record, files, state, data_dir);
            if (saved.compare(0, 3, "OK|") == 0) rich.saved = rich.pending_saved;
            rich.log = "[Rich] saved #" + std::to_string(rich.pending_saved.seq) + " (" + std::to_string(record.size()) +
                       " bytes) -> " + saved;
        }
        return answer;
    }
    if (command == "LOG") return "OK";
    if (command == "PING" && bar == std::string_view::npos) return std::string("PONG|") + kProtocol;
    return detail::Err(command);
}

}  // namespace bridge
