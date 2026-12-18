// bridge_core.h - pure logic of the SERVER16_Menu.asi bridge (spike). No Windows or FIFA dependencies, so
// bridge_core_test.cpp can build and run it on the host. Everything is inline.
//
// Spike protocol (text in, text out, fields separated by '|'; rows by '\n'):
//   PING                          -> PONG|spike-1
//   ECHO|<text>                   -> ECHO|<text>            (bytes unchanged, UTF-8 included)
//   LIST|<from>|<count>|<filter>  -> LIST|<total>|<from>|<row>\n<row>...
//       fake rows "Estadio 0001".."Estadio 5000"; filter = case-insensitive ASCII substring (empty = all);
//       count clamped to 0..kMaxListRows, from clamped to [0, total]; total = rows matching the filter.
//   anything else (empty, unknown command, bad numbers) -> ERR|<command, or "empty">

#pragma once

#include <cstddef>
#include <cstdio>
#include <string>
#include <string_view>
#include <vector>

namespace bridge {

constexpr const char* kVersion = "spike-1";
constexpr size_t kMaxAnswerBytes = 16384;  // a whole answer (header included) never exceeds this
constexpr size_t kMaxListRows = 50;
constexpr int kFakeRowCount = 5000;

namespace detail {

inline std::string Err(std::string_view command) {
    std::string out = "ERR|";
    out += command.empty() ? std::string_view("empty") : command;
    return out;
}

// Builds "LIST|<total>|<from>|<row>\n<row>...". Whole rows are dropped from the end until the answer is at
// most `limit` bytes; the header is always kept, even if it alone exceeds the limit.
inline std::string FormatList(size_t total, size_t from, const std::vector<std::string>& rows, size_t limit) {
    std::string out = "LIST|" + std::to_string(total) + "|" + std::to_string(from) + "|";
    bool first = true;
    for (const std::string& row : rows) {
        const size_t extra = row.size() + (first ? 0 : 1);
        if (out.size() + extra > limit) break;
        if (!first) out += '\n';
        out += row;
        first = false;
    }
    return out;
}

// Parses an optionally negative decimal integer, saturating at +/-1e12 (no overflow). False if malformed.
inline bool ParseInt(std::string_view s, long long& value) {
    bool negative = false;
    if (!s.empty() && s.front() == '-') {
        negative = true;
        s.remove_prefix(1);
    }
    if (s.empty()) return false;
    long long v = 0;
    for (char c : s) {
        if (c < '0' || c > '9') return false;
        if (v < 1000000000000LL) v = v * 10 + (c - '0');
    }
    value = negative ? -v : v;
    return true;
}

inline char LowerAscii(char c) { return (c >= 'A' && c <= 'Z') ? static_cast<char>(c - 'A' + 'a') : c; }

inline bool ContainsNoCase(std::string_view haystack, std::string_view needle) {
    if (needle.empty()) return true;
    if (needle.size() > haystack.size()) return false;
    for (size_t i = 0; i + needle.size() <= haystack.size(); ++i) {
        size_t j = 0;
        while (j < needle.size() && LowerAscii(haystack[i + j]) == LowerAscii(needle[j])) ++j;
        if (j == needle.size()) return true;
    }
    return false;
}

inline std::string FakeRow(int number) {
    char buf[32];
    std::snprintf(buf, sizeof(buf), "Estadio %04d", number);
    return buf;
}

inline std::string AnswerList(std::string_view args) {
    // args = "<from>|<count>|<filter>"; the filter is everything after the second '|' (it may contain '|').
    const size_t p1 = args.find('|');
    if (p1 == std::string_view::npos) return Err("LIST");
    const size_t p2 = args.find('|', p1 + 1);
    if (p2 == std::string_view::npos) return Err("LIST");
    long long from = 0, count = 0;
    if (!ParseInt(args.substr(0, p1), from) || !ParseInt(args.substr(p1 + 1, p2 - p1 - 1), count)) {
        return Err("LIST");
    }
    const std::string_view filter = args.substr(p2 + 1);

    std::vector<std::string> matches;
    for (int n = 1; n <= kFakeRowCount; ++n) {
        std::string row = FakeRow(n);
        if (ContainsNoCase(row, filter)) matches.push_back(std::move(row));
    }
    const size_t total = matches.size();
    if (count < 0) count = 0;
    if (count > static_cast<long long>(kMaxListRows)) count = static_cast<long long>(kMaxListRows);
    if (from < 0) from = 0;
    if (from > static_cast<long long>(total)) from = static_cast<long long>(total);

    const size_t begin = static_cast<size_t>(from);
    const size_t end = begin + static_cast<size_t>(count) < total ? begin + static_cast<size_t>(count) : total;
    const std::vector<std::string> page(matches.begin() + begin, matches.begin() + end);
    return FormatList(total, begin, page, kMaxAnswerBytes);
}

}  // namespace detail

// Answers one text request from the in-game menu (see the protocol at the top of this file).
inline std::string Answer(std::string_view request) {
    const size_t bar = request.find('|');
    const std::string_view command = request.substr(0, bar);  // npos -> whole request
    const bool hasArgs = bar != std::string_view::npos;
    const std::string_view args = hasArgs ? request.substr(bar + 1) : std::string_view();

    if (command == "PING" && !hasArgs) return std::string("PONG|") + kVersion;
    if (command == "ECHO" && hasArgs) return std::string(request);
    if (command == "LIST" && hasArgs) return detail::AnswerList(args);
    return detail::Err(command);
}

}  // namespace bridge
