// bridge_core_test.cpp - host-side tests for bridge_core.h (pure logic, no Windows/FIFA dependencies).
// Built and run by build.bat test; main returns the number of failed checks.

#include <cstdint>
#include <cstdio>
#include <map>
#include <stdexcept>
#include <string>
#include <utility>
#include <vector>

#include "bridge_arm.h"
#include "bridge_core.h"
#include "menu_protocol.h"

namespace {

int g_checks = 0;
int g_failures = 0;

}  // namespace

#define CHECK(expr)                                                         \
    do {                                                                    \
        ++g_checks;                                                         \
        if (!(expr)) {                                                      \
            ++g_failures;                                                   \
            std::printf("%s:%d: CHECK failed: %s\n", __FILE__, __LINE__, #expr); \
        }                                                                   \
    } while (0)

static void TestPing() {
    CHECK(bridge::Answer("PING") == "PONG|spike-1");
}

static int CountLines(const std::string& s) {
    int n = 1;
    for (char c : s) n += (c == '\n');
    return n;
}

static void TestEcho() {
    CHECK(bridge::Answer("ECHO|hola") == "ECHO|hola");
    CHECK(bridge::Answer("ECHO|hola \xC3\xB1 \xE2\x82\xAC") == "ECHO|hola \xC3\xB1 \xE2\x82\xAC");
    CHECK(bridge::Answer("ECHO|a|b\nc") == "ECHO|a|b\nc");
    CHECK(bridge::Answer("ECHO|") == "ECHO|");
    CHECK(bridge::Answer("ECHO") == "ERR|ECHO");
}

static void TestList() {
    CHECK(bridge::Answer("LIST|0|3|") == "LIST|5000|0|Estadio 0001\nEstadio 0002\nEstadio 0003");
    CHECK(bridge::Answer("LIST|4999|10|") == "LIST|5000|4999|Estadio 5000");
    CHECK(bridge::Answer("LIST|9999|5|") == "LIST|5000|5000|");
    CHECK(bridge::Answer("LIST|0|500|").rfind("LIST|5000|0|Estadio 0001\n", 0) == 0);
    CHECK(CountLines(bridge::Answer("LIST|0|500|")) == 50);
    CHECK(bridge::Answer("LIST|0|5|0007") == "LIST|1|0|Estadio 0007");
    CHECK(bridge::Answer("LIST|0|5|zzz") == "LIST|0|0|");
    CHECK(bridge::Answer("LIST|0|0|") == "LIST|5000|0|");
    CHECK(bridge::Answer("LIST|-3|2|") == "LIST|5000|0|Estadio 0001\nEstadio 0002");
    CHECK(bridge::Answer("LIST|0|-1|") == "LIST|5000|0|");
    CHECK(bridge::Answer("LIST|2|2|") == "LIST|5000|2|Estadio 0003\nEstadio 0004");
    // Filter: case-insensitive ASCII substring.
    CHECK(bridge::Answer("LIST|0|1|ESTADIO 0100") == "LIST|1|0|Estadio 0100");
    CHECK(bridge::Answer("LIST|0|1|estadio 0100") == "LIST|1|0|Estadio 0100");
    CHECK(bridge::Answer("LIST|0|2|Estadio 000") ==
          "LIST|9|0|Estadio 0001\nEstadio 0002");
    CHECK(bridge::Answer("LIST|8|5|Estadio 000") == "LIST|9|8|Estadio 0009");
    // Filter may itself contain '|'; it simply matches nothing.
    CHECK(bridge::Answer("LIST|0|5|a|b") == "LIST|0|0|");
    // Huge numbers saturate instead of overflowing.
    CHECK(bridge::Answer("LIST|99999999999999999999999|5|") == "LIST|5000|5000|");
}

static void TestErrors() {
    CHECK(bridge::Answer("LIST|x|5|") == "ERR|LIST");
    CHECK(bridge::Answer("LIST|0|y|") == "ERR|LIST");
    CHECK(bridge::Answer("LIST||5|") == "ERR|LIST");
    CHECK(bridge::Answer("LIST|-|5|") == "ERR|LIST");
    CHECK(bridge::Answer("LIST|0|5") == "ERR|LIST");
    CHECK(bridge::Answer("LIST|0") == "ERR|LIST");
    CHECK(bridge::Answer("LIST") == "ERR|LIST");
    CHECK(bridge::Answer("") == "ERR|empty");
    CHECK(bridge::Answer("|x") == "ERR|empty");
    CHECK(bridge::Answer("FOO") == "ERR|FOO");
    CHECK(bridge::Answer("FOO|1|2") == "ERR|FOO");
    CHECK(bridge::Answer("ping") == "ERR|ping");
}

static void TestTruncation() {
    const std::vector<std::string> rows = {"aaaa", "bbbb", "cccc"};
    // Header "LIST|10|0|" is 10 bytes; rows are joined by '\n'.
    CHECK(bridge::detail::FormatList(10, 0, rows, 1000) == "LIST|10|0|aaaa\nbbbb\ncccc");
    CHECK(bridge::detail::FormatList(10, 0, rows, 24) == "LIST|10|0|aaaa\nbbbb\ncccc");
    // One byte short for the third row: it is dropped whole, never cut.
    CHECK(bridge::detail::FormatList(10, 0, rows, 23) == "LIST|10|0|aaaa\nbbbb");
    CHECK(bridge::detail::FormatList(10, 0, rows, 19) == "LIST|10|0|aaaa\nbbbb");
    CHECK(bridge::detail::FormatList(10, 0, rows, 18) == "LIST|10|0|aaaa");
    CHECK(bridge::detail::FormatList(10, 0, rows, 14) == "LIST|10|0|aaaa");
    CHECK(bridge::detail::FormatList(10, 0, rows, 13) == "LIST|10|0|");
    // Even if the limit is smaller than the header, the header is kept.
    CHECK(bridge::detail::FormatList(10, 0, rows, 5) == "LIST|10|0|");
    // Multi-byte UTF-8 rows count in bytes.
    const std::vector<std::string> utf = {"\xE2\x82\xAC\xE2\x82\xAC", "x"};  // 6 bytes, 1 byte
    CHECK(bridge::detail::FormatList(2, 0, utf, 16) == "LIST|2|0|\xE2\x82\xAC\xE2\x82\xAC");
    CHECK(bridge::detail::FormatList(2, 0, utf, 17) == "LIST|2|0|\xE2\x82\xAC\xE2\x82\xAC\nx");
    // The real limit is a named constant and real answers respect it.
    static_assert(bridge::kMaxAnswerBytes == 16384, "protocol limit");
    CHECK(bridge::Answer("LIST|0|50|").size() <= bridge::kMaxAnswerBytes);
}

// ---------------------------------------------------------------------------------------------------------
// Arming logic (bridge_arm.h) against a fake memory.
// ---------------------------------------------------------------------------------------------------------

namespace {

constexpr uint64_t kAbsBase = 0x140000000ull;
constexpr uint64_t kTrampoline = 0x7FF612340000ull;
constexpr uint64_t kScratch = 0x145000000ull;  // absolute (pre-rebase) area for FF 25 qword slots

struct FakeMem : bridge::Mem {
    std::map<uint64_t, uint8_t> bytes;
    std::map<std::string, uint64_t> exports;
    std::vector<std::pair<uint64_t, uint64_t>> writes;

    bool Read64(uint64_t addr, uint64_t* out) override {
        uint64_t v = 0;
        for (int i = 0; i < 8; ++i) {
            auto it = bytes.find(addr + i);
            if (it == bytes.end()) return false;
            v |= static_cast<uint64_t>(it->second) << (8 * i);
        }
        *out = v;
        return true;
    }
    bool Read8(uint64_t addr, uint8_t* out, size_t n) override {
        for (size_t i = 0; i < n; ++i) {
            auto it = bytes.find(addr + i);
            if (it == bytes.end()) return false;
            out[i] = it->second;
        }
        return true;
    }
    void Write64(uint64_t addr, uint64_t value) override {
        writes.emplace_back(addr, value);
        Put64(addr, value);
    }
    uint64_t Export(const char* name) override {
        auto it = exports.find(name);
        return it == exports.end() ? 0 : it->second;
    }

    void Put64(uint64_t addr, uint64_t value) {
        for (int i = 0; i < 8; ++i) bytes[addr + i] = static_cast<uint8_t>(value >> (8 * i));
    }
    void PutBytes(uint64_t addr, std::initializer_list<uint8_t> list) {
        for (uint8_t b : list) bytes[addr++] = b;
    }
    void Erase(uint64_t addr, int n) {
        for (int i = 0; i < n; ++i) bytes.erase(addr + i);
    }
    uint64_t Get64(uint64_t addr) {
        uint64_t v = 0;
        Read64(addr, &v);
        return v;
    }
};

struct StubInfo {
    const char* name;
    uint64_t stub;
    uint64_t impl;
};
const StubInfo kStubs[] = {
    {"StubApt_70", 0x144892770ull, 0x143a751d0ull},  {"StubApt_69", 0x144892760ull, 0x143a88db0ull},
    {"StubApt_66", 0x144892730ull, 0x143a7b380ull},  {"StubApt_30", 0x144892430ull, 0x143a95a10ull},
    {"StubApt_161", 0x144892c30ull, 0x144507fe0ull},
};

constexpr uint64_t kIonObj = 0x2000000000ull;   // heap objects (not rebased)
constexpr uint64_t kNativeObj = 0x3000000000ull;

// Writes an E9 rel32 jump at `stub` to `target`.
void PutE9(FakeMem& m, uint64_t stub, uint64_t target) {
    const int32_t rel = static_cast<int32_t>(target - (stub + 5));
    m.PutBytes(stub, {0xE9, static_cast<uint8_t>(rel), static_cast<uint8_t>(rel >> 8),
                      static_cast<uint8_t>(rel >> 16), static_cast<uint8_t>(rel >> 24)});
}
// Writes FF 25 disp32 at `stub`, with the target qword stored at `slot`.
void PutFF25(FakeMem& m, uint64_t stub, uint64_t slot, uint64_t target) {
    const int32_t disp = static_cast<int32_t>(slot - (stub + 6));
    m.PutBytes(stub, {0xFF, 0x25, static_cast<uint8_t>(disp), static_cast<uint8_t>(disp >> 8),
                      static_cast<uint8_t>(disp >> 16), static_cast<uint8_t>(disp >> 24)});
    m.Put64(slot, target);
}

// A fully valid FIFA image at `base`: every check passes. Stubs alternate E9 and FF 25.
void SetupGood(FakeMem& m, uint64_t base, uint64_t ion = kIonObj, uint64_t obj = kNativeObj) {
    auto R = [&](uint64_t a) { return base + (a - kAbsBase); };
    m.Put64(R(0x14351A498ull), ion);
    m.Put64(R(0x1435192D8ull), obj);
    m.Put64(ion, R(0x14222fef0ull));
    m.Put64(obj, R(0x14210ee50ull));
    m.Put64(obj + 0x40, R(0x1444f6e20ull));
    int i = 0;
    for (const StubInfo& s : kStubs) {
        if (i % 2 == 0) {
            PutE9(m, R(s.stub), R(s.impl));
        } else {
            PutFF25(m, R(s.stub), R(kScratch) + 8 * i, R(s.impl));
        }
        ++i;
    }
    m.exports["?GetInternalBuffer@EAStringC@@AEBAPEADXZ"] = R(0x143a7a6a0ull);
}

bool Contains(const std::string& s, const char* sub) { return s.find(sub) != std::string::npos; }

}  // namespace

static void TestNotReady() {
    const bridge::Addrs a{kAbsBase};
    {   // global holds null ion
        FakeMem m;
        SetupGood(m, kAbsBase);
        m.Put64(0x14351A498ull, 0);
        bridge::ArmState st;
        CHECK(bridge::TryArm(m, a, st, kTrampoline) == bridge::ArmResult::NotReady);
        CHECK(m.writes.empty());
        CHECK(!st.armed);
    }
    {   // null obj
        FakeMem m;
        SetupGood(m, kAbsBase);
        m.Put64(0x1435192D8ull, 0);
        bridge::ArmState st;
        CHECK(bridge::TryArm(m, a, st, kTrampoline) == bridge::ArmResult::NotReady);
        CHECK(m.writes.empty());
    }
    {   // global unreadable
        FakeMem m;
        SetupGood(m, kAbsBase);
        m.Erase(0x14351A498ull, 8);
        bridge::ArmState st;
        CHECK(bridge::TryArm(m, a, st, kTrampoline) == bridge::ArmResult::NotReady);
        CHECK(m.writes.empty());
    }
    {   // nothing mapped at all
        FakeMem m;
        bridge::ArmState st;
        CHECK(bridge::TryArm(m, a, st, kTrampoline) == bridge::ArmResult::NotReady);
        CHECK(m.writes.empty());
    }
}

static void TestMismatches() {
    const bridge::Addrs a{kAbsBase};
    {   // ION_Settings vtable
        FakeMem m;
        SetupGood(m, kAbsBase);
        m.Put64(kIonObj, 0x140123456ull);
        bridge::ArmState st;
        CHECK(bridge::TryArm(m, a, st, kTrampoline) == bridge::ArmResult::Mismatch);
        CHECK(Contains(st.why, "ION_Settings vtable"));
        CHECK(Contains(st.why, "0x140123456"));
        CHECK(Contains(st.why, "0x14222fef0"));
        CHECK(m.writes.empty());
        CHECK(!st.armed);
    }
    {   // ION vtable unreadable
        FakeMem m;
        SetupGood(m, kAbsBase);
        m.Erase(kIonObj, 8);
        bridge::ArmState st;
        CHECK(bridge::TryArm(m, a, st, kTrampoline) == bridge::ArmResult::Mismatch);
        CHECK(Contains(st.why, "ION_Settings vtable"));
        CHECK(m.writes.empty());
    }
    {   // native object vtable
        FakeMem m;
        SetupGood(m, kAbsBase);
        m.Put64(kNativeObj, 0x140999999ull);
        bridge::ArmState st;
        CHECK(bridge::TryArm(m, a, st, kTrampoline) == bridge::ArmResult::Mismatch);
        CHECK(Contains(st.why, "native object vtable"));
        CHECK(m.writes.empty());
    }
    {   // native fn pointer already something else (e.g. somebody else patched it)
        FakeMem m;
        SetupGood(m, kAbsBase);
        m.Put64(kNativeObj + 0x40, 0x7FF600001000ull);
        bridge::ArmState st;
        CHECK(bridge::TryArm(m, a, st, kTrampoline) == bridge::ArmResult::Mismatch);
        CHECK(Contains(st.why, "native function pointer"));
        CHECK(Contains(st.why, "0x1444f6e20"));
        CHECK(m.writes.empty());
    }
    {   // each stub: not a jump / jumps elsewhere / unreadable
        for (const StubInfo& s : kStubs) {
            {
                FakeMem m;
                SetupGood(m, kAbsBase);
                m.PutBytes(s.stub, {0x90, 0x90, 0x90, 0x90, 0x90, 0x90});
                bridge::ArmState st;
                CHECK(bridge::TryArm(m, a, st, kTrampoline) == bridge::ArmResult::Mismatch);
                CHECK(Contains(st.why, s.name));
                CHECK(m.writes.empty());
            }
            {
                FakeMem m;
                SetupGood(m, kAbsBase);
                PutE9(m, s.stub, s.impl + 0x10);
                bridge::ArmState st;
                CHECK(bridge::TryArm(m, a, st, kTrampoline) == bridge::ArmResult::Mismatch);
                CHECK(Contains(st.why, s.name));
                CHECK(m.writes.empty());
            }
            {
                FakeMem m;
                SetupGood(m, kAbsBase);
                m.Erase(s.stub, 6);
                bridge::ArmState st;
                CHECK(bridge::TryArm(m, a, st, kTrampoline) == bridge::ArmResult::Mismatch);
                CHECK(Contains(st.why, s.name));
                CHECK(m.writes.empty());
            }
        }
    }
    {   // export missing
        FakeMem m;
        SetupGood(m, kAbsBase);
        m.exports.clear();
        bridge::ArmState st;
        CHECK(bridge::TryArm(m, a, st, kTrampoline) == bridge::ArmResult::Mismatch);
        CHECK(Contains(st.why, "GetInternalBuffer"));
        CHECK(m.writes.empty());
    }
    {   // export resolves elsewhere
        FakeMem m;
        SetupGood(m, kAbsBase);
        m.exports["?GetInternalBuffer@EAStringC@@AEBAPEADXZ"] = 0x143a7a6a8ull;
        bridge::ArmState st;
        CHECK(bridge::TryArm(m, a, st, kTrampoline) == bridge::ArmResult::Mismatch);
        CHECK(Contains(st.why, "GetInternalBuffer"));
        CHECK(m.writes.empty());
    }
    {   // null trampoline is never written
        FakeMem m;
        SetupGood(m, kAbsBase);
        bridge::ArmState st;
        CHECK(bridge::TryArm(m, a, st, 0) == bridge::ArmResult::Mismatch);
        CHECK(m.writes.empty());
    }
    {   // order: the first failing check is reported (ION vtable before obj vtable before fn pointer)
        FakeMem m;
        SetupGood(m, kAbsBase);
        m.Put64(kIonObj, 1);
        m.Put64(kNativeObj, 2);
        m.Put64(kNativeObj + 0x40, 3);
        m.exports.clear();
        bridge::ArmState st;
        CHECK(bridge::TryArm(m, a, st, kTrampoline) == bridge::ArmResult::Mismatch);
        CHECK(Contains(st.why, "ION_Settings vtable"));
        m.Put64(kIonObj, 0x14222fef0ull);
        CHECK(bridge::TryArm(m, a, st, kTrampoline) == bridge::ArmResult::Mismatch);
        CHECK(Contains(st.why, "native object vtable"));
        m.Put64(kNativeObj, 0x14210ee50ull);
        CHECK(bridge::TryArm(m, a, st, kTrampoline) == bridge::ArmResult::Mismatch);
        CHECK(Contains(st.why, "native function pointer"));
        m.Put64(kNativeObj + 0x40, 0x1444f6e20ull);
        CHECK(bridge::TryArm(m, a, st, kTrampoline) == bridge::ArmResult::Mismatch);
        CHECK(Contains(st.why, "GetInternalBuffer"));
        CHECK(m.writes.empty());
    }
}

static void TestArmed() {
    const bridge::Addrs a{kAbsBase};
    FakeMem m;
    SetupGood(m, kAbsBase);
    bridge::ArmState st;
    CHECK(bridge::TryArm(m, a, st, kTrampoline) == bridge::ArmResult::Armed);
    CHECK(m.writes.size() == 1);
    CHECK(m.writes.size() == 1 && m.writes[0].first == kNativeObj + 0x40);
    CHECK(m.writes.size() == 1 && m.writes[0].second == kTrampoline);
    CHECK(st.armed);
    CHECK(!st.registered);
    CHECK(st.ion == kIonObj);
    CHECK(st.obj == kNativeObj);
    CHECK(st.orig == 0x1444f6e20ull);
    CHECK(m.Get64(kNativeObj + 0x40) == kTrampoline);
    // Calling again while armed (trampoline not hit yet): nothing to do, no second write.
    CHECK(bridge::TryArm(m, a, st, kTrampoline) == bridge::ArmResult::AlreadyDone);
    CHECK(m.writes.size() == 1);
}

static void TestAlreadyDoneAndRearm() {
    const bridge::Addrs a{kAbsBase};
    FakeMem m;
    SetupGood(m, kAbsBase);
    bridge::ArmState st;
    CHECK(bridge::TryArm(m, a, st, kTrampoline) == bridge::ArmResult::Armed);
    // The trampoline ran: registered, slot restored.
    st.registered = true;
    bridge::Disarm(m, st);
    m.writes.clear();
    CHECK(bridge::TryArm(m, a, st, kTrampoline) == bridge::ArmResult::AlreadyDone);
    CHECK(m.writes.empty());

    // ION_Settings rebuilt: new ion (new native object too) -> arms once more for the new pair.
    const uint64_t ion2 = 0x2100000000ull, obj2 = 0x3100000000ull;
    SetupGood(m, kAbsBase, ion2, obj2);
    CHECK(bridge::TryArm(m, a, st, kTrampoline) == bridge::ArmResult::Armed);
    CHECK(m.writes.size() == 1);
    CHECK(m.writes.size() == 1 && m.writes[0].first == obj2 + 0x40);
    CHECK(st.ion == ion2 && st.obj == obj2);
    CHECK(st.armed && !st.registered);
    st.registered = true;
    bridge::Disarm(m, st);
    m.writes.clear();
    CHECK(bridge::TryArm(m, a, st, kTrampoline) == bridge::ArmResult::AlreadyDone);

    // Only the native object is rebuilt (same ion): also re-arms.
    const uint64_t obj3 = 0x3200000000ull;
    SetupGood(m, kAbsBase, ion2, obj3);
    CHECK(bridge::TryArm(m, a, st, kTrampoline) == bridge::ArmResult::Armed);
    CHECK(m.writes.size() == 1 && m.writes[0].first == obj3 + 0x40);

    // Only ion changes while armed and unregistered: the old slot is restored first, then re-armed.
    const uint64_t ion4 = 0x2400000000ull;
    m.writes.clear();
    SetupGood(m, kAbsBase, ion4, obj3);  // SetupGood resets obj3+0x40; put our trampoline back
    m.Put64(obj3 + 0x40, kTrampoline);
    m.writes.clear();
    CHECK(bridge::TryArm(m, a, st, kTrampoline) == bridge::ArmResult::Armed);
    CHECK(m.writes.size() == 2);
    CHECK(m.writes.size() == 2 && m.writes[0].first == obj3 + 0x40 && m.writes[0].second == 0x1444f6e20ull);
    CHECK(m.writes.size() == 2 && m.writes[1].first == obj3 + 0x40 && m.writes[1].second == kTrampoline);
    CHECK(st.ion == ion4 && st.orig == 0x1444f6e20ull);
}

static void TestJumpTarget() {
    FakeMem m;
    // E9 forward and backward.
    PutE9(m, 0x144892770ull, 0x143a751d0ull);
    CHECK(bridge::JumpTarget(m, 0x144892770ull) == 0x143a751d0ull);
    PutE9(m, 0x1000, 0x2000);
    CHECK(bridge::JumpTarget(m, 0x1000) == 0x2000);
    // FF 25 [rip+disp32]
    PutFF25(m, 0x144892760ull, kScratch, 0x143a88db0ull);
    CHECK(bridge::JumpTarget(m, 0x144892760ull) == 0x143a88db0ull);
    PutFF25(m, 0x5000, 0x4000, 0xCAFEBABE12ull);  // negative displacement
    CHECK(bridge::JumpTarget(m, 0x5000) == 0xCAFEBABE12ull);
    // Not a jump.
    m.PutBytes(0x6000, {0x48, 0x89, 0x5C, 0x24, 0x08, 0x57});
    CHECK(bridge::JumpTarget(m, 0x6000) == 0);
    m.PutBytes(0x6100, {0xFF, 0x15, 0, 0, 0, 0});  // call [rip+0], not a jump
    CHECK(bridge::JumpTarget(m, 0x6100) == 0);
    m.PutBytes(0x6200, {0xEB, 0x10, 0x90, 0x90, 0x90, 0x90});  // short jump: unsupported
    CHECK(bridge::JumpTarget(m, 0x6200) == 0);
    // Unreadable stub / unreadable qword slot.
    CHECK(bridge::JumpTarget(m, 0x7000) == 0);
    m.PutBytes(0x8000, {0xFF, 0x25, 0x00, 0x10, 0x00, 0x00});  // slot at 0x9006: not mapped
    CHECK(bridge::JumpTarget(m, 0x8000) == 0);
}

static void TestDisarm() {
    const bridge::Addrs a{kAbsBase};
    {   // restores when the slot still holds our trampoline
        FakeMem m;
        SetupGood(m, kAbsBase);
        bridge::ArmState st;
        CHECK(bridge::TryArm(m, a, st, kTrampoline) == bridge::ArmResult::Armed);
        m.writes.clear();
        bridge::Disarm(m, st);
        CHECK(m.writes.size() == 1);
        CHECK(m.writes.size() == 1 && m.writes[0].first == kNativeObj + 0x40);
        CHECK(m.writes.size() == 1 && m.writes[0].second == 0x1444f6e20ull);
        CHECK(!st.armed);
        bridge::Disarm(m, st);  // idempotent
        CHECK(m.writes.size() == 1);
    }
    {   // somebody else changed the slot: leave it alone
        FakeMem m;
        SetupGood(m, kAbsBase);
        bridge::ArmState st;
        CHECK(bridge::TryArm(m, a, st, kTrampoline) == bridge::ArmResult::Armed);
        m.Put64(kNativeObj + 0x40, 0x7FF600002000ull);
        m.writes.clear();
        bridge::Disarm(m, st);
        CHECK(m.writes.empty());
        CHECK(m.Get64(kNativeObj + 0x40) == 0x7FF600002000ull);
        CHECK(!st.armed);
    }
    {   // slot no longer readable: no write
        FakeMem m;
        SetupGood(m, kAbsBase);
        bridge::ArmState st;
        CHECK(bridge::TryArm(m, a, st, kTrampoline) == bridge::ArmResult::Armed);
        m.Erase(kNativeObj + 0x40, 8);
        m.writes.clear();
        bridge::Disarm(m, st);
        CHECK(m.writes.empty());
        CHECK(!st.armed);
    }
    {   // never armed: nothing happens
        FakeMem m;
        SetupGood(m, kAbsBase);
        bridge::ArmState st;
        bridge::Disarm(m, st);
        CHECK(m.writes.empty());
    }
}

static void TestRebased() {
    const uint64_t base = 0x150000000ull;
    const bridge::Addrs a{base};
    {
        FakeMem m;
        SetupGood(m, base);
        bridge::ArmState st;
        CHECK(bridge::TryArm(m, a, st, kTrampoline) == bridge::ArmResult::Armed);
        CHECK(m.writes.size() == 1 && m.writes[0].first == kNativeObj + 0x40);
        CHECK(st.orig == base + (0x1444f6e20ull - kAbsBase));
    }
    {   // an image mapped at a different base than the one given: the globals are not there yet
        FakeMem m;
        SetupGood(m, kAbsBase);
        bridge::ArmState st;
        CHECK(bridge::TryArm(m, a, st, kTrampoline) == bridge::ArmResult::NotReady);
        CHECK(m.writes.empty());
    }
    {   // each rebased check is actually rebased: break one at a time
        FakeMem m;
        SetupGood(m, base);
        m.Put64(kIonObj, 0x14222fef0ull);  // the unrebased value is wrong at this base
        bridge::ArmState st;
        CHECK(bridge::TryArm(m, a, st, kTrampoline) == bridge::ArmResult::Mismatch);
        CHECK(Contains(st.why, "ION_Settings vtable"));
        CHECK(Contains(st.why, "0x15222fef0"));
        CHECK(m.writes.empty());
    }
    {
        FakeMem m;
        SetupGood(m, base);
        m.exports["?GetInternalBuffer@EAStringC@@AEBAPEADXZ"] = 0x143a7a6a0ull;  // unrebased export
        bridge::ArmState st;
        CHECK(bridge::TryArm(m, a, st, kTrampoline) == bridge::ArmResult::Mismatch);
        CHECK(m.writes.empty());
    }
}

static void TestOnFirstCall() {
    const bridge::Addrs a{kAbsBase};
    for (int mode = 0; mode < 3; ++mode) {  // 0 = succeeds, 1 = fails, 2 = throws
        FakeMem m;
        SetupGood(m, kAbsBase);
        bridge::ArmState st;
        CHECK(bridge::TryArm(m, a, st, kTrampoline) == bridge::ArmResult::Armed);
        m.writes.clear();
        int calls = 0;
        auto fn = [&]() -> bool {
            ++calls;
            if (mode == 2) throw std::runtime_error("boom");
            return mode == 0;
        };
        const uint64_t ret = bridge::OnFirstCall(m, a, st, fn);
        CHECK(ret == 0x1444f6e20ull);
        CHECK(calls == 1);
        CHECK(st.registered);                       // even when it failed: no retry for this ion
        CHECK(!st.armed);
        CHECK(m.Get64(kNativeObj + 0x40) == 0x1444f6e20ull);  // original pointer restored
        CHECK(m.writes.size() == 1);

        // Second call (another thread / next frame): register_fn must not run again.
        const uint64_t ret2 = bridge::OnFirstCall(m, a, st, fn);
        CHECK(ret2 == 0x1444f6e20ull);
        CHECK(calls == 1);
        CHECK(m.writes.size() == 1);
        // The same ion is never re-armed after a failed registration either.
        CHECK(bridge::TryArm(m, a, st, kTrampoline) == bridge::ArmResult::AlreadyDone);
        CHECK(m.writes.size() == 1);

        // A rebuilt ION_Settings gets a fresh attempt.
        SetupGood(m, kAbsBase, 0x2100000000ull, 0x3100000000ull);
        CHECK(bridge::TryArm(m, a, st, kTrampoline) == bridge::ArmResult::Armed);
        CHECK(!st.registered);
        CHECK(bridge::OnFirstCall(m, a, st, fn) == 0x1444f6e20ull);
        CHECK(calls == 2);
    }
    {   // re-entrant: register_fn calls GetCurrentLanguageCode itself -> the nested call must not recurse
        FakeMem m;
        SetupGood(m, kAbsBase);
        bridge::ArmState st;
        CHECK(bridge::TryArm(m, a, st, kTrampoline) == bridge::ArmResult::Armed);
        int calls = 0;
        std::function<bool()> fn = [&]() -> bool {
            ++calls;
            CHECK(m.Get64(kNativeObj + 0x40) == 0x1444f6e20ull);  // already restored while registering
            CHECK(bridge::OnFirstCall(m, a, st, fn) == 0x1444f6e20ull);
            return true;
        };
        CHECK(bridge::OnFirstCall(m, a, st, fn) == 0x1444f6e20ull);
        CHECK(calls == 1);
    }
    {   // empty register_fn counts as a failed registration
        FakeMem m;
        SetupGood(m, kAbsBase);
        bridge::ArmState st;
        CHECK(bridge::TryArm(m, a, st, kTrampoline) == bridge::ArmResult::Armed);
        CHECK(bridge::OnFirstCall(m, a, st, std::function<bool()>()) == 0x1444f6e20ull);
        CHECK(st.registered && !st.armed);
        CHECK(m.Get64(kNativeObj + 0x40) == 0x1444f6e20ull);
    }
}

static void TestOnFirstCallNeverReturnsNull() {
    for (uint64_t base : {kAbsBase, 0x150000000ull}) {
        const bridge::Addrs a{base};
        const uint64_t want = base + (0x1444f6e20ull - kAbsBase);
        int calls = 0;
        auto fn = [&]() -> bool {
            ++calls;
            return true;
        };
        {   // (b) never armed: constant, no register_fn, no write
            FakeMem m;
            SetupGood(m, base);
            bridge::ArmState st;
            CHECK(bridge::OnFirstCall(m, a, st, fn) == want);
            CHECK(calls == 0);
            CHECK(m.writes.empty());
            CHECK(!st.registered);
        }
        {   // (a) armed, then the native object is swapped for one whose checks mismatch
            FakeMem m;
            SetupGood(m, base);
            bridge::ArmState st;
            CHECK(bridge::TryArm(m, a, st, kTrampoline) == bridge::ArmResult::Armed);
            const uint64_t objB = 0x3300000000ull;
            SetupGood(m, base, kIonObj, objB);
            m.Put64(objB, 0x1111);  // wrong native object vtable
            m.writes.clear();
            CHECK(bridge::TryArm(m, a, st, kTrampoline) == bridge::ArmResult::Mismatch);
            // (c) the old object's slot was given back, with exactly one guarded write
            CHECK(m.writes.size() == 1);
            CHECK(m.writes.size() == 1 && m.writes[0].first == kNativeObj + 0x40 && m.writes[0].second == want);
            CHECK(m.Get64(kNativeObj + 0x40) == want);
            CHECK(st.orig == 0);  // state was reset...
            m.writes.clear();
            // ...but a call that still comes through forwards to a real function, registers nothing, writes nothing
            CHECK(bridge::OnFirstCall(m, a, st, fn) == want);
            CHECK(calls == 0);
            CHECK(m.writes.empty());
        }
        {   // (c) the old slot no longer holds our trampoline: it is not written
            FakeMem m;
            SetupGood(m, base);
            bridge::ArmState st;
            CHECK(bridge::TryArm(m, a, st, kTrampoline) == bridge::ArmResult::Armed);
            m.Put64(kNativeObj + 0x40, 0x7FF600009000ull);
            const uint64_t objB = 0x3300000000ull;
            SetupGood(m, base, kIonObj, objB);
            m.writes.clear();
            CHECK(bridge::TryArm(m, a, st, kTrampoline) == bridge::ArmResult::Armed);  // objB is valid
            CHECK(m.writes.size() == 1 && m.writes[0].first == objB + 0x40);          // only the new arm
            CHECK(m.Get64(kNativeObj + 0x40) == 0x7FF600009000ull);
        }
        {   // (c) old object memory gone (unreadable): no write to it
            FakeMem m;
            SetupGood(m, base);
            bridge::ArmState st;
            CHECK(bridge::TryArm(m, a, st, kTrampoline) == bridge::ArmResult::Armed);
            m.Erase(kNativeObj + 0x40, 8);
            const uint64_t objB = 0x3300000000ull;
            SetupGood(m, base, kIonObj, objB);
            m.writes.clear();
            CHECK(bridge::TryArm(m, a, st, kTrampoline) == bridge::ArmResult::Armed);
            CHECK(m.writes.size() == 1 && m.writes[0].first == objB + 0x40);
        }
        {   // armed obj swapped while the state is registered-less: trampoline of the NEW pair still works
            FakeMem m;
            SetupGood(m, base);
            bridge::ArmState st;
            CHECK(bridge::TryArm(m, a, st, kTrampoline) == bridge::ArmResult::Armed);
            const uint64_t objB = 0x3300000000ull;
            SetupGood(m, base, kIonObj, objB);
            CHECK(bridge::TryArm(m, a, st, kTrampoline) == bridge::ArmResult::Armed);
            CHECK(bridge::OnFirstCall(m, a, st, fn) == want);
            CHECK(calls == 1);
            CHECK(m.Get64(objB + 0x40) == want);
        }
    }
}

// --- menu-1 protocol (menu_protocol.h) ---------------------------------------------------------------------

namespace {

struct FakeFiles : bridge::Files {
    std::map<std::wstring, std::string> files;  // full path -> bytes
    std::vector<std::wstring> dirs;
    bool fail_write = false;
    bool Read(const std::wstring& path, std::string* data) override {
        auto it = files.find(path);
        if (it == files.end()) return false;
        *data = it->second;
        return true;
    }
    bool WriteAtomic(const std::wstring& path, const std::string& data) override {
        if (fail_write) return false;
        files[path] = data;
        return true;
    }
    std::vector<std::wstring> List(const std::wstring& dir) override {
        std::vector<std::wstring> out;
        const std::wstring prefix = dir + L"\\";
        for (const auto& kv : files) {
            if (kv.first.compare(0, prefix.size(), prefix) == 0 &&
                kv.first.find(L'\\', prefix.size()) == std::wstring::npos) {
                out.push_back(kv.first.substr(prefix.size()));
            }
        }
        return out;
    }
    bool MakeDir(const std::wstring& dir) override {
        dirs.push_back(dir);
        return true;
    }
};

const std::wstring kDir = L"C:\\game\\data\\ui\\cgfs16";
const std::wstring kMenuTxt = kDir + L"\\menu.txt";
const std::wstring kOut = kDir + L"\\menu_out";

std::string Ask(FakeFiles& f, bridge::MenuState& s, const std::string& request) {
    return bridge::AnswerMenu(request, f, s, kDir);
}

}  // namespace

static void TestMenuOpenMissing() {
    FakeFiles f;
    bridge::MenuState s;
    CHECK(Ask(f, s, "OPEN") == "ERR|nodata");
    CHECK(Ask(f, s, "DATA|0") == "ERR|DATA");
}

static void TestMenuOpenAndData() {
    FakeFiles f;
    bridge::MenuState s;
    CHECK(Ask(f, s, "DATA|0") == "ERR|DATA");  // before any OPEN
    f.files[kMenuTxt] = std::string("A=1\nB=2") + '\x1e' + "C=3" + '\x1e' + "STADIUM+=x|\xC3\xB1|\xE2\x82\xAC";
    CHECK(Ask(f, s, "OPEN") == "OK|menu-1|3");
    CHECK(Ask(f, s, "DATA|0") == "A=1\nB=2");
    CHECK(Ask(f, s, "DATA|1") == "C=3");
    CHECK(Ask(f, s, "DATA|2") == "STADIUM+=x|\xC3\xB1|\xE2\x82\xAC");  // UTF-8 bytes untouched
    CHECK(Ask(f, s, "DATA|3") == "ERR|DATA");
    CHECK(Ask(f, s, "DATA|-1") == "ERR|DATA");
    CHECK(Ask(f, s, "DATA|x") == "ERR|DATA");
    CHECK(Ask(f, s, "DATA") == "ERR|DATA");
}

static void TestMenuSnapshot() {
    FakeFiles f;
    bridge::MenuState s;
    f.files[kMenuTxt] = std::string("old0") + '\x1e' + "old1";
    CHECK(Ask(f, s, "OPEN") == "OK|menu-1|2");
    f.files[kMenuTxt] = std::string("new0") + '\x1e' + "new1" + '\x1e' + "new2";  // the app rewrote it
    CHECK(Ask(f, s, "DATA|1") == "old1");
    CHECK(Ask(f, s, "OPEN") == "OK|menu-1|3");
    CHECK(Ask(f, s, "DATA|1") == "new1");
    f.files.erase(kMenuTxt);
    CHECK(Ask(f, s, "OPEN") == "ERR|nodata");
    CHECK(Ask(f, s, "DATA|0") == "ERR|DATA");  // state cleared
}

static void TestMenuOversizedChunk() {
    FakeFiles f;
    bridge::MenuState s;
    f.files[kMenuTxt] = std::string(bridge::kMaxAnswerBytes + 1, 'x');
    CHECK(Ask(f, s, "OPEN") == "OK|menu-1|1");
    CHECK(Ask(f, s, "DATA|0") == "ERR|DATA");
}

static void TestMenuSave() {
    FakeFiles f;
    bridge::MenuState s;
    const std::string rec = "CGFS16OUT|v1|1|SCOREBOARD=2:Marcador \xC3\xB1|END";
    CHECK(Ask(f, s, "SAVE|" + rec) == "OK|1");
    CHECK(f.files[kOut + L"\\00000001.txt"] == rec);
    CHECK(!f.dirs.empty() && f.dirs.back() == kOut);
    CHECK(Ask(f, s, "SAVE|" + rec) == "OK|2");
    CHECK(f.files.count(kOut + L"\\00000002.txt") == 1);
}

static void TestMenuSaveContinuesNumbering() {
    FakeFiles f;
    bridge::MenuState s;
    f.files[kOut + L"\\00000007.txt"] = "x";
    f.files[kOut + L"\\junk.txt"] = "x";
    f.files[kOut + L"\\123.txt"] = "x";
    const std::string rec = "CGFS16OUT|v1|3|END";
    CHECK(Ask(f, s, "SAVE|" + rec) == "OK|8");
    CHECK(f.files.count(kOut + L"\\00000008.txt") == 1);
    CHECK(Ask(f, s, "SAVE|" + rec) == "OK|9");
}

static void TestMenuSaveErrors() {
    FakeFiles f;
    bridge::MenuState s;
    CHECK(Ask(f, s, "SAVE|hello") == "ERR|record");
    CHECK(Ask(f, s, "SAVE|CGFS16OUT|v1|1|A=1:x|") == "ERR|record");
    CHECK(Ask(f, s, "SAVE") == "ERR|record");
    CHECK(f.files.empty());
    f.fail_write = true;
    CHECK(Ask(f, s, "SAVE|CGFS16OUT|v1|1|END") == "ERR|write");
}

static void TestMenuPingAndUnknown() {
    FakeFiles f;
    bridge::MenuState s;
    CHECK(Ask(f, s, "PING") == "PONG|menu-1");
    CHECK(Ask(f, s, "LIST|0|5|") == "ERR|LIST");
    CHECK(Ask(f, s, "") == "ERR|empty");
}

int main() {
    TestPing();
    TestEcho();
    TestList();
    TestErrors();
    TestTruncation();
    TestNotReady();
    TestMismatches();
    TestArmed();
    TestAlreadyDoneAndRearm();
    TestJumpTarget();
    TestDisarm();
    TestRebased();
    TestOnFirstCall();
    TestOnFirstCallNeverReturnsNull();
    TestMenuOpenMissing();
    TestMenuOpenAndData();
    TestMenuSnapshot();
    TestMenuOversizedChunk();
    TestMenuSave();
    TestMenuSaveContinuesNumbering();
    TestMenuSaveErrors();
    TestMenuPingAndUnknown();
    std::printf("%d checks, %d failed\n", g_checks, g_failures);
    return g_failures;
}
