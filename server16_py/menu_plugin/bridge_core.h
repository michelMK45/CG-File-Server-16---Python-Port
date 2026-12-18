// bridge_core.h - shared helpers of the SERVER16_Menu.asi bridge: the answer limit and request parsing. No
// Windows or FIFA dependencies, so bridge_core_test.cpp can build and run it on the host. Everything is inline.
// The protocol itself is in menu_protocol.h.

#pragma once

#include <cstddef>
#include <string>
#include <string_view>

namespace bridge {

constexpr size_t kMaxAnswerBytes = 16384;  // a whole answer never exceeds this

namespace detail {

inline std::string Err(std::string_view command) {
    std::string out = "ERR|";
    out += command.empty() ? std::string_view("empty") : command;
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

}  // namespace detail

}  // namespace bridge
