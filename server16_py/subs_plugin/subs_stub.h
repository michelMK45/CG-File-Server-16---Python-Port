// subs_stub.h - the code patch of SERVER16_Subs.asi, kept apart so selftest.cpp can check its bytes.
//
// Same patch as dinput8 L9.120's L9-39 [Wechsel] (closed source, Modern Kickoff package), confirmed
// live 2026-12-04 on the FIP test install (3 -> 5 substitutions in every match). The bytes below were
// transcribed from L9's installer (function 0xD4B0 of the L9.120 dll, template at .rdata 0x3AFA0 /
// 0x3B020 / 0x3B030) and must stay byte-identical: this is the only footprint proven safe in FIFA.
//
// fifa16.exe+0x4B89094 is inside the match build (function exe+0x4B88F00), which copies the rule value
// "substitutions per match" into both teams before kick-off, in every mode:
//     41 8B 47 0C           mov eax, [r15+0Ch]        ; rule value
//     89 86 E0 01 00 00     mov [rsi+1E0h], eax       ; team's substitutions
// Those 10 bytes become a jmp to the stub + 5 nops. The stub logs the event into a ring in its own data
// page, replaces the value (always, or only when the game gives 3 or fewer), writes it back to the rule
// value and to the team, and jumps back to exe+0x4B8909E.
#pragma once

#include <cstddef>
#include <cstdint>
#include <cstring>
#include <initializer_list>

namespace subs {

constexpr uint32_t kCheckRva = 0x4B89089;  // start of the original-bytes check
constexpr uint32_t kHookRva = 0x4B89094;   // patched instruction pair (10 bytes)
constexpr uint32_t kReturnRva = 0x4B8909E; // the stub jumps back here
constexpr size_t kHookSize = 10;

// exe+0x4B89089..0x4B890A5. Unpacked fifa16.exe (any build L9 supports); before DSN.dll unpacks the
// code these bytes are something else, so this check is also the "wait until unpacked" condition.
constexpr uint8_t kOriginal[29] = {
    0x48, 0xC7, 0x86, 0xC0, 0xFD, 0xFF, 0xFF, 0x00, 0x00, 0x00, 0x00,  // mov qword [rsi-240h], 0
    0x41, 0x8B, 0x47, 0x0C,                                            // mov eax, [r15+0Ch]   <- hook
    0x89, 0x86, 0xE0, 0x01, 0x00, 0x00,                                // mov [rsi+1E0h], eax
    0x41, 0x8B, 0x47, 0x0C,                                            // mov eax, [r15+0Ch]   <- return
    0x89, 0x9E, 0x04, 0x02,                                            // mov [rsi+204h], ebx (first 4 bytes)
};

// Data page layout (written by the stub): [0] event counter (lock xadd), events at
// 0x40 + (n & 31) * 16 = { game value, rules-block field [r15-28h], value set, team index }.
constexpr size_t kRingCounterOffset = 0;
constexpr size_t kRingFirstEntry = 0x40;
constexpr int kRingEntries = 32;
struct RingEntry {
    int32_t game_value;
    uint32_t block_field;
    int32_t value_set;
    int32_t team_index;
};

constexpr size_t kStubMaxSize = 0x70;

// Writes the stub; returns its size. count 1..12; force: true = every match, false = only when the
// game gives 3 or fewer (a competition rule above 3 is kept).
inline size_t BuildStub(uint8_t* out, uint64_t ring_page, uint64_t return_address, int32_t count, bool force) {
    size_t n = 0;
    auto put = [&](std::initializer_list<uint8_t> bytes) {
        for (uint8_t b : bytes) out[n++] = b;
    };
    auto put32 = [&](uint32_t v) { std::memcpy(out + n, &v, 4); n += 4; };
    auto put64 = [&](uint64_t v) { std::memcpy(out + n, &v, 8); n += 8; };

    put({0x41, 0x8B, 0x47, 0x0C});                    // mov eax, [r15+0Ch]
    put({0x49, 0xBA}); put64(ring_page);              // mov r10, ring_page
    put({0x41, 0xBB, 0x01, 0x00, 0x00, 0x00});        // mov r11d, 1
    put({0xF0, 0x45, 0x0F, 0xC1, 0x1A});              // lock xadd [r10], r11d
    put({0x41, 0x83, 0xE3, 0x1F});                    // and r11d, 1Fh
    put({0x41, 0xC1, 0xE3, 0x04});                    // shl r11d, 4
    put({0x4F, 0x8D, 0x5C, 0x1A, 0x40});              // lea r11, [r10+r11+40h]
    put({0x41, 0x89, 0x03});                          // mov [r11], eax          game value
    put({0x41, 0x8B, 0x47, 0xD8});                    // mov eax, [r15-28h]
    put({0x41, 0x89, 0x43, 0x04});                    // mov [r11+4], eax        rules-block field
    put({0x8B, 0x84, 0x24, 0xF0, 0x00, 0x00, 0x00});  // mov eax, [rsp+0F0h]
    put({0x41, 0x89, 0x43, 0x0C});                    // mov [r11+0Ch], eax      team index
    put({0x41, 0x8B, 0x47, 0x0C});                    // mov eax, [r15+0Ch]
    if (!force) put({0x83, 0xF8, 0x03, 0x7F, 0x05});  // cmp eax, 3 / jg +5 (keep a higher rule)
    put({0xB8}); put32(static_cast<uint32_t>(count)); // mov eax, count
    put({0x41, 0x89, 0x43, 0x08});                    // mov [r11+8], eax        value set
    put({0x41, 0x89, 0x47, 0x0C});                    // mov [r15+0Ch], eax
    put({0x89, 0x86, 0xE0, 0x01, 0x00, 0x00});        // mov [rsi+1E0h], eax     (the replaced instruction)
    put({0xFF, 0x25, 0x00, 0x00, 0x00, 0x00});        // jmp [rip+0]
    put64(return_address);                            //   -> exe+0x4B8909E
    return n;
}

// The 10 bytes written at exe+0x4B89094: jmp rel32 to the stub, then 5 nops.
inline void BuildHook(uint8_t (&out)[kHookSize], uint64_t hook_address, uint64_t stub_address) {
    const int64_t rel = static_cast<int64_t>(stub_address) - static_cast<int64_t>(hook_address + 5);
    const int32_t rel32 = static_cast<int32_t>(rel);
    out[0] = 0xE9;
    std::memcpy(out + 1, &rel32, 4);
    std::memset(out + 5, 0x90, 5);
}

inline bool InRel32Range(uint64_t hook_address, uint64_t stub_address) {
    const int64_t rel = static_cast<int64_t>(stub_address) - static_cast<int64_t>(hook_address + 5);
    return rel >= INT32_MIN && rel <= INT32_MAX;
}

}  // namespace subs
