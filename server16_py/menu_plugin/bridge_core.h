// bridge_core.h - pure logic of the SERVER16_Menu.asi bridge (spike). No Windows or FIFA dependencies, so
// bridge_core_test.cpp can build and run it on the host. Everything is inline.

#pragma once

#include <string>
#include <string_view>

namespace bridge {

constexpr const char* kVersion = "spike-1";

// Answers one text request from the in-game menu. Spike: only "PING" is known.
inline std::string Answer(std::string_view request) {
    if (request == "PING") return std::string("PONG|") + kVersion;
    return std::string("ERR|unknown request");
}

}  // namespace bridge
