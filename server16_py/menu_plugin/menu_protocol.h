// menu_protocol.h - the menu-1 protocol of SERVER16_Menu.asi: the in-game R3 menu's data and saves through
// ION_Settings.CGFS16Call. Pure logic over a Files interface (the plugin passes Win32 files, the host test a
// fake), so bridge_core_test.cpp builds and runs it on the host. Everything is inline.
//
// Files in data_dir = <game>\data\ui\cgfs16:
//   menu.txt                  written by the app: the menu's data text in chunks separated by '\x1e'
//   menu_out\NNNNNNNN.txt     written here: one menu save (a CGFS16OUT record) per file, read by the app
//
// Requests (text in, text out):
//   OPEN            -> OK|menu-1|<n chunks>  (menu.txt read and kept: DATA serves this snapshot until the next
//                      OPEN, so the app replacing the file meanwhile never mixes two versions) | ERR|nodata
//   DATA|<k>        -> chunk k of the last OPEN | ERR|DATA (no OPEN, bad k, or a chunk over kMaxAnswerBytes)
//   SAVE|<record>   -> OK|<seq> (record written to menu_out\<seq>.txt) | ERR|record | ERR|write
//                      record = "CGFS16OUT|v1|...|END"; seq continues after the highest NNNNNNNN.txt found
//   PING            -> PONG|menu-1
//   anything else   -> ERR|<command, or "empty">

#pragma once

#include <cstdint>
#include <cstdio>
#include <string>
#include <string_view>
#include <vector>

#include "bridge_core.h"

namespace bridge {

constexpr const char* kProtocol = "menu-1";
constexpr char kChunkSep = '\x1e';

struct Files {
    virtual ~Files() = default;
    virtual bool Read(const std::wstring& path, std::string* data) = 0;  // false: missing or unreadable
    virtual bool WriteAtomic(const std::wstring& path, const std::string& data) = 0;
    virtual std::vector<std::wstring> List(const std::wstring& dir) = 0;  // file names only
    virtual bool MakeDir(const std::wstring& dir) = 0;
};

struct MenuState {
    std::vector<std::string> chunks;
    bool opened = false;
    uint32_t next_seq = 0;  // 0: not looked at menu_out yet
};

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

inline std::string Open(Files& files, MenuState& state, const std::wstring& data_dir) {
    state.chunks.clear();
    state.opened = false;
    std::string data;
    if (!files.Read(data_dir + L"\\menu.txt", &data)) return "ERR|nodata";
    size_t start = 0;
    for (;;) {
        const size_t sep = data.find(kChunkSep, start);
        state.chunks.push_back(data.substr(start, sep == std::string::npos ? std::string::npos : sep - start));
        if (sep == std::string::npos) break;
        start = sep + 1;
    }
    state.opened = true;
    return std::string("OK|") + kProtocol + "|" + std::to_string(state.chunks.size());
}

inline std::string Data(std::string_view args, const MenuState& state) {
    long long k = 0;
    if (!state.opened || !detail::ParseInt(args, k) || k < 0 ||
        k >= static_cast<long long>(state.chunks.size())) {
        return "ERR|DATA";
    }
    const std::string& chunk = state.chunks[static_cast<size_t>(k)];
    if (chunk.size() > kMaxAnswerBytes) return "ERR|DATA";
    return chunk;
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

inline std::string AnswerMenu(std::string_view request, Files& files, MenuState& state,
                              const std::wstring& data_dir) {
    const size_t bar = request.find('|');
    const std::string_view command = request.substr(0, bar);
    const std::string_view args = bar == std::string_view::npos ? std::string_view() : request.substr(bar + 1);
    if (command == "OPEN" && bar == std::string_view::npos) return menu_detail::Open(files, state, data_dir);
    if (command == "DATA") return bar == std::string_view::npos ? "ERR|DATA" : menu_detail::Data(args, state);
    if (command == "SAVE") return menu_detail::Save(args, files, state, data_dir);
    if (command == "PING" && bar == std::string_view::npos) return std::string("PONG|") + kProtocol;
    return detail::Err(command);
}

}  // namespace bridge
