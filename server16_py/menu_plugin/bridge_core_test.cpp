// bridge_core_test.cpp - host-side tests for bridge_core.h (pure logic, no Windows/FIFA dependencies).
// Built and run by build.bat test; main returns the number of failed checks.

#include <cstdint>
#include <algorithm>
#include <cstdio>
#include <filesystem>
#include <fstream>
#include <map>
#include <sstream>
#include <stdexcept>
#include <string>
#include <utility>
#include <vector>

#include "bridge_arm.h"
#include "bridge_core.h"
#include "menu_model.h"
#include "menu_protocol.h"
#include "rich_dds.h"
#include "rich_font.h"
#include "rich_hook.h"
#include "rich_rml.h"
#include "rich_texts.h"
#include "rich_theme.h"
#include "rich_tokens.h"
#include "rich_keyblock.h"
#include "rich_typing.h"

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

static void TestParseIntAndLimit() {
    long long v = 0;
    CHECK(bridge::detail::ParseInt("42", v) && v == 42);
    CHECK(bridge::detail::ParseInt("-3", v) && v == -3);
    CHECK(bridge::detail::ParseInt("99999999999999999999999", v) && v >= 1000000000000LL);
    CHECK(!bridge::detail::ParseInt("", v) && !bridge::detail::ParseInt("-", v) && !bridge::detail::ParseInt("1x", v));
    CHECK(bridge::detail::Err("") == "ERR|empty");
    static_assert(bridge::kMaxAnswerBytes == 16384, "protocol limit");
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
    std::string running;  // the only lock name that is alive
    bool AppRunning(const std::string& lock) override { return lock == running; }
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
    bridge::RichState rich;  // the menu-2 tests never touch rich-1
    return bridge::AnswerMenu(request, f, s, kDir, rich, 0);
}

std::string AskRich(FakeFiles& f, bridge::MenuState& s, bridge::RichState& rich, const std::string& request,
                    unsigned long long now_ms = 0) {
    return bridge::AnswerMenu(request, f, s, kDir, rich, now_ms);
}

const char* const kRichOpen = "RICH|open|rich-1|UI_UP=38|UI_DOWN=40|ADVANCE=13|BACK=27";

// opens a menu.txt that carries STYLE=rich: one tab of three rows (R0..R2)
void OpenRichMenu(FakeFiles& f, bridge::MenuState& s) {
    f.files[kMenuTxt] = std::string("A=1\nSTYLE=rich\nTABS=T\nROWS_T=R0|R1|R2") + '\x1e' + "C=3";
    Ask(f, s, "OPEN");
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
    CHECK(Ask(f, s, "OPEN") == "OK|menu-2|3");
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
    CHECK(Ask(f, s, "OPEN") == "OK|menu-2|2");
    f.files[kMenuTxt] = std::string("new0") + '\x1e' + "new1" + '\x1e' + "new2";  // the app rewrote it
    CHECK(Ask(f, s, "DATA|1") == "old1");
    CHECK(Ask(f, s, "OPEN") == "OK|menu-2|3");
    CHECK(Ask(f, s, "DATA|1") == "new1");
    f.files.erase(kMenuTxt);
    CHECK(Ask(f, s, "OPEN") == "ERR|nodata");
    CHECK(Ask(f, s, "DATA|0") == "ERR|DATA");  // state cleared
}

static void TestMenuOversizedChunk() {
    FakeFiles f;
    bridge::MenuState s;
    f.files[kMenuTxt] = std::string(bridge::kMaxAnswerBytes + 1, 'x');
    CHECK(Ask(f, s, "OPEN") == "OK|menu-2|1");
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
    CHECK(Ask(f, s, "PING") == "PONG|menu-2");
    CHECK(Ask(f, s, "LIST|0|5|") == "ERR|LIST");
    CHECK(Ask(f, s, "") == "ERR|empty");
}

// a menu.txt with two chunks and a catalog: '*', ESP (2 stadiums), ENG (1), XX (no S lines)
static std::string CatalogFile() {
    return std::string("A=1") + '\x1e' + "B=2" + '\x1d' +
           "G\t*\tTodos\t3\nG\tESP\tEspa\xC3\xB1" "a\t2\nG\tENG\tInglaterra\t1\n"
           "S\tESP - Santiago Bernab\xC3\xA9u\tSantiago Bernab\xC3\xA9u\tESP\tS\tsantiago bernabeu espana spain esp real madrid\tcgfs16/img/s/1.dds\n"
           "S\tENG - Anfield\tAnfield\tENG\tA\tanfield england eng liverpool\t\n"
           "S\tESP - 1860\t1860\tESP\t#\tmunich 1860 espana\tp.dds\n"
           "S\tshort\tline\n"
           "X\tignored";
}

static void TestMenuCatalogOpenAndGroups() {
    FakeFiles f;
    bridge::MenuState s;
    CHECK(Ask(f, s, "GROUPS") == "GROUPS|0");  // before OPEN
    f.files[kMenuTxt] = CatalogFile();
    CHECK(Ask(f, s, "OPEN") == "OK|menu-2|2");
    CHECK(Ask(f, s, "DATA|1") == "B=2");  // the catalog is not a chunk
    CHECK(Ask(f, s, "DATA|2") == "ERR|DATA");
    CHECK(Ask(f, s, "GROUPS") == "GROUPS|3\n*\tTodos\t3\nESP\tEspa\xC3\xB1" "a\t2\nENG\tInglaterra\t1");
    CHECK(s.stadiums.size() == 3);
}

static void TestMenuCatalogStep1File() {
    FakeFiles f;
    bridge::MenuState s;
    f.files[kMenuTxt] = std::string("A=1") + '\x1e' + "B=2";
    CHECK(Ask(f, s, "OPEN") == "OK|menu-2|2");
    CHECK(Ask(f, s, "GROUPS") == "GROUPS|0");
    CHECK(Ask(f, s, "STADIUMS|0|20|*|*|") == "LIST|0|0|");
}

static void TestMenuStadiumsFilters() {
    FakeFiles f;
    bridge::MenuState s;
    f.files[kMenuTxt] = CatalogFile();
    Ask(f, s, "OPEN");
    CHECK(Ask(f, s, "STADIUMS|0|20|*|*|") ==
          "LIST|3|0|AS#\nESP - Santiago Bernab\xC3\xA9u\tSantiago Bernab\xC3\xA9u\tcgfs16/img/s/1.dds\n"
          "ENG - Anfield\tAnfield\t\nESP - 1860\t1860\tp.dds");
    CHECK(Ask(f, s, "STADIUMS|0|20|ESP|*|") ==
          "LIST|2|0|S#\nESP - Santiago Bernab\xC3\xA9u\tSantiago Bernab\xC3\xA9u\tcgfs16/img/s/1.dds\nESP - 1860\t1860\tp.dds");
    CHECK(Ask(f, s, "STADIUMS|0|20|ESP|#|") == "LIST|1|0|S#\nESP - 1860\t1860\tp.dds");  // letters ignore the letter
    CHECK(Ask(f, s, "STADIUMS|0|20|XX|*|") == "LIST|0|0|");
}

static void TestMenuStadiumsQuery() {
    FakeFiles f;
    bridge::MenuState s;
    f.files[kMenuTxt] = CatalogFile();
    Ask(f, s, "OPEN");
    const std::string bernabeu = "ESP - Santiago Bernab\xC3\xA9u\tSantiago Bernab\xC3\xA9u\tcgfs16/img/s/1.dds";
    CHECK(Ask(f, s, "STADIUMS|0|20|*|*|bernab") == "LIST|1|0|S\n" + bernabeu);
    CHECK(Ask(f, s, "STADIUMS|0|20|*|*|real mad") == "LIST|1|0|S\n" + bernabeu);   // every word
    CHECK(Ask(f, s, "STADIUMS|0|20|*|*|REAL") == "LIST|1|0|S\n" + bernabeu);       // ASCII case folded
    CHECK(Ask(f, s, "STADIUMS|0|20|*|*|  espana  ") == "LIST|2|0|S#\n" + bernabeu + "\nESP - 1860\t1860\tp.dds");
    CHECK(Ask(f, s, "STADIUMS|0|20|*|*|real zzz") == "LIST|0|0|");
    CHECK(Ask(f, s, "STADIUMS|0|20|ENG|*|madrid") == "LIST|0|0|");
}

static void TestMenuStadiumsPages() {
    FakeFiles f;
    bridge::MenuState s;
    std::string cat = std::string("A=1") + '\x1d' + "G\t*\tAll\t45";
    for (int i = 0; i < 45; ++i) {
        char row[96];
        std::snprintf(row, sizeof row, "\nS\tS%02d\tT%02d\tESP\tT\tt%02d\t", i, i, i);
        cat += row;
    }
    f.files[kMenuTxt] = cat;
    Ask(f, s, "OPEN");
    const std::string p1 = Ask(f, s, "STADIUMS|20|20|*|*|");
    CHECK(p1.rfind("LIST|45|20|T\nS20\tT20\t\n", 0) == 0);
    CHECK(std::count(p1.begin(), p1.end(), '\n') == 20);
    const std::string p2 = Ask(f, s, "STADIUMS|40|20|*|*|");
    CHECK(std::count(p2.begin(), p2.end(), '\n') == 5);
    CHECK(Ask(f, s, "STADIUMS|60|20|*|*|") == "LIST|45|60|T");
    CHECK(Ask(f, s, "STADIUMS|0|0|*|*|") == "ERR|STADIUMS");
    CHECK(Ask(f, s, "STADIUMS|0|51|*|*|") == "ERR|STADIUMS");
    CHECK(Ask(f, s, "STADIUMS|x|20|*|*|") == "ERR|STADIUMS");
    CHECK(Ask(f, s, "STADIUMS|-1|20|*|*|") == "ERR|STADIUMS");
    CHECK(Ask(f, s, "STADIUMS|0|20|*|*") == "ERR|STADIUMS");  // five fields
}

static void TestMenuStadiumsAnswerLimit() {
    FakeFiles f;
    bridge::MenuState s;
    std::string cat = std::string("A=1") + '\x1d';
    const std::string big(400, 'n');
    for (int i = 0; i < 50; ++i) cat += "S\t" + big + std::to_string(i) + "\t" + big + "\tESP\tN\tx\t\n";
    f.files[kMenuTxt] = cat;
    Ask(f, s, "OPEN");
    const std::string a = Ask(f, s, "STADIUMS|0|50|*|*|");
    CHECK(a.size() <= bridge::kMaxAnswerBytes);
    CHECK(a.rfind("LIST|50|0|N\n", 0) == 0);
    CHECK(a.back() == '\t' || a.back() != '\n');  // ends at a full row (its preview is empty)
    const size_t rows = static_cast<size_t>(std::count(a.begin(), a.end(), '\n'));
    CHECK(rows > 0 && rows < 50);
}

static void TestMenuLogAndPing() {
    FakeFiles f;
    bridge::MenuState s;
    CHECK(Ask(f, s, "LOG|key code=4 ascii=98 row=STADIUMSEARCH") == "OK");
    CHECK(Ask(f, s, "PING") == "PONG|menu-2");
}

// --- rich-1 (rich_core.h) ----------------------------------------------------------------------------------

static void TestRichOffByDefault() {
    FakeFiles f;
    bridge::MenuState s;
    bridge::RichState r;
    f.files[kMenuTxt] = "A=1";
    Ask(f, s, "OPEN");
    CHECK(AskRich(f, s, r, kRichOpen) == "RICH|off");  // no renderer
    CHECK(!r.open);
    r.renderer_ready = true;
    f.files[kMenuTxt] = "STYLE=native\nTABS=T";  // (an older app's line: there is one menu now)
    Ask(f, s, "OPEN");
    CHECK(AskRich(f, s, r, kRichOpen) == "RICH|on");
}

static void TestRichOn() {
    FakeFiles f;
    bridge::MenuState s;
    bridge::RichState r;
    r.renderer_ready = true;
    r.last_frame_ms = 4990;  // the hook is running
    OpenRichMenu(f, s);
    CHECK(AskRich(f, s, r, kRichOpen, 5000) == "RICH|on");
    CHECK(r.open && !r.failed && r.row == 0 && r.last_tick_ms == 5000);
    CHECK(r.keys.size() == 4 && r.keys["UI_UP"] == 38 && r.keys["BACK"] == 27);
}

static void TestRichNotReady() {
    FakeFiles f;
    bridge::MenuState s;
    bridge::RichState r;  // renderer_ready false
    OpenRichMenu(f, s);
    CHECK(AskRich(f, s, r, kRichOpen) == "RICH|off");
    CHECK(!r.open);
    r.renderer_ready = true;
    r.failed = true;
    CHECK(AskRich(f, s, r, kRichOpen) == "RICH|off");
    CHECK(!r.open);
}

static void TestRichKeys() {
    FakeFiles f;
    bridge::MenuState s;
    bridge::RichState r;
    r.renderer_ready = true;
    OpenRichMenu(f, s);
    AskRich(f, s, r, kRichOpen);
    CHECK(AskRich(f, s, r, "KEY|40", 10) == "SND|IMMEDIATE_MOVE_CURSOR");
    CHECK(r.row == 1 && r.last_key == 40 && r.last_tick_ms == 10);
    CHECK(AskRich(f, s, r, "KEY|40") == "SND|IMMEDIATE_MOVE_CURSOR");
    CHECK(r.row == 2);
    CHECK(AskRich(f, s, r, "KEY|40") == "OK");  // clamped: no move, no sound
    CHECK(r.row == 2);
    CHECK(AskRich(f, s, r, "KEY|38") == "SND|IMMEDIATE_MOVE_CURSOR");
    CHECK(r.row == 1);
    CHECK(AskRich(f, s, r, "KEY|13") == "OK");  // A on a plain row: nothing (read only)
    CHECK(r.row == 1 && r.open);
    // a code shared by several names counts for any of them
    AskRich(f, s, r, "RICH|open|rich-1|UI_DOWN=7|ADVANCE=7");
    CHECK(AskRich(f, s, r, "KEY|7") == "SND|IMMEDIATE_MOVE_CURSOR");
    // up at the top stays at 0
    AskRich(f, s, r, kRichOpen);
    CHECK(AskRich(f, s, r, "KEY|38") == "OK");
    CHECK(r.row == 0);
}

static void TestRichUnknownKeyAndBack() {
    FakeFiles f;
    bridge::MenuState s;
    bridge::RichState r;
    r.renderer_ready = true;
    OpenRichMenu(f, s);
    AskRich(f, s, r, kRichOpen);
    CHECK(AskRich(f, s, r, "KEY|1538") == "OK");
    CHECK(r.last_key == 1538 && r.open);
    CHECK(AskRich(f, s, r, "KEY|27") == "EXIT");
    CHECK(!r.open);
    CHECK(AskRich(f, s, r, "KEY|38") == "OFF");  // closed now
}

// Phase 2 final review, finding 4: a code mapped to no key name (release codes 1538/1540, 501) answers OK at once,
// before the list is built, and never moves the view.
static void TestRichUnmappedKeyAnswersOkEarly() {
    FakeFiles f;
    bridge::MenuState s;
    bridge::RichState r;
    r.renderer_ready = true;
    OpenRichMenu(f, s);
    AskRich(f, s, r, kRichOpen);
    for (long long code : {38LL, 40LL, 13LL, 27LL})  // the names kRichOpen sends
        CHECK(bridge::rich_detail::IsMappedKey(r, code));
    for (long long code : {1538LL, 1540LL, 501LL, 33LL, 0LL, -1LL})  // 33: L1 code, not sent by kRichOpen
        CHECK(!bridge::rich_detail::IsMappedKey(r, code));
    r.keys["UI_LEFT"] = 37;  // sent by the real host, but Key has nothing to do for it
    CHECK(!bridge::rich_detail::IsMappedKey(r, 37));
    const int version = r.view_version;
    const int row = r.row;
    for (const char* key : {"KEY|1538", "KEY|1540", "KEY|501", "KEY|37"}) {
        CHECK(AskRich(f, s, r, key) == "OK");
        CHECK(r.view_version == version && r.row == row && r.open);
    }
    CHECK(r.last_key == 37);
}

static void TestRichTickClose() {
    FakeFiles f;
    bridge::MenuState s;
    bridge::RichState r;
    r.renderer_ready = true;
    CHECK(AskRich(f, s, r, "RICH|tick") == "OFF");  // not open
    CHECK(AskRich(f, s, r, "KEY|38") == "OFF");
    OpenRichMenu(f, s);
    AskRich(f, s, r, kRichOpen, 100);
    r.last_frame_ms = 890;  // the hook is running
    CHECK(AskRich(f, s, r, "RICH|tick", 900) == "OK");
    CHECK(r.last_tick_ms == 900);
    CHECK(AskRich(f, s, r, "RICH|close", 950) == "OK");
    CHECK(!r.open);
    CHECK(AskRich(f, s, r, "RICH|tick") == "OFF");
    CHECK(AskRich(f, s, r, "RICH|bogus") == "ERR|RICH");
}

static void TestRichTickTimeout() {
    bridge::RichState r;
    CHECK(!bridge::RichShouldDraw(r, 0));  // not open
    r.open = true;
    r.last_tick_ms = 1000;
    CHECK(!bridge::RichShouldDraw(r, 1000));  // not shown: the host has not ticked since RICH|open
    r.shown = true;
    CHECK(bridge::RichShouldDraw(r, 1000));
    CHECK(bridge::RichShouldDraw(r, 3000));
    CHECK(!bridge::RichShouldDraw(r, 3001));
    CHECK(bridge::RichShouldDraw(r, 500));  // clock before the tick (never underflows)
    r.failed = true;
    CHECK(!bridge::RichShouldDraw(r, 1000));
}

static void TestRichFailWhileOpen() {
    FakeFiles f;
    bridge::MenuState s;
    bridge::RichState r;
    r.renderer_ready = true;
    OpenRichMenu(f, s);
    CHECK(AskRich(f, s, r, kRichOpen) == "RICH|on");
    r.failed = true;
    CHECK(AskRich(f, s, r, "KEY|38") == "OFF");
    CHECK(!r.open);
    r.open = true;
    CHECK(AskRich(f, s, r, "RICH|tick") == "OFF");
}

static void TestRichOtherProtocol() {
    FakeFiles f;
    bridge::MenuState s;
    bridge::RichState r;
    r.renderer_ready = true;
    OpenRichMenu(f, s);
    CHECK(AskRich(f, s, r, "RICH|open|rich-9|UI_UP=38") == "RICH|off");
    CHECK(!r.open);
    CHECK(AskRich(f, s, r, "RICH|open") == "RICH|off");
}

// Finding 1: RICH|open (sent at data load, before initGUI) must not draw yet; the first RICH|tick shows the panel.
static void TestRichShownOnlyAfterFirstTick() {
    FakeFiles f;
    bridge::MenuState s;
    bridge::RichState r;
    r.renderer_ready = true;
    r.shown = true;  // left over from an earlier visit
    OpenRichMenu(f, s);
    CHECK(AskRich(f, s, r, kRichOpen, 100) == "RICH|on");
    CHECK(r.open && !r.shown);
    CHECK(!bridge::RichShouldDraw(r, 100));  // the outgoing hub is still on screen
    CHECK(AskRich(f, s, r, "KEY|40", 150) == "SND|IMMEDIATE_MOVE_CURSOR");
    CHECK(!r.shown && !bridge::RichShouldDraw(r, 150));  // only a tick shows it
    CHECK(AskRich(f, s, r, "RICH|tick", 200) == "OK");
    CHECK(r.shown && bridge::RichShouldDraw(r, 200));
    CHECK(AskRich(f, s, r, "RICH|close", 300) == "OK");
    CHECK(!bridge::RichShouldDraw(r, 300));
    CHECK(AskRich(f, s, r, kRichOpen, 400) == "RICH|on");  // reopened: hidden again until its tick
    CHECK(!r.shown && !bridge::RichShouldDraw(r, 400));
}

// Finding 2: the renderer publishes last_frame_ms every hooked frame; no frame for 2 s = hook not reached.
static void TestRichNoFramesAnswersOff() {
    FakeFiles f;
    bridge::MenuState s;
    bridge::RichState r;
    r.renderer_ready = true;
    r.last_frame_ms = 1000;
    OpenRichMenu(f, s);
    CHECK(AskRich(f, s, r, kRichOpen, 3000) == "RICH|on");   // 2 s: still fine (a loading hitch)
    CHECK(AskRich(f, s, r, "RICH|tick", 3000) == "OK");
    CHECK(AskRich(f, s, r, "RICH|tick", 3001) == "OFF");     // longer without a frame
    CHECK(!r.open);
    CHECK(AskRich(f, s, r, "KEY|38", 3002) == "OFF");        // closed by the stale tick
    CHECK(AskRich(f, s, r, kRichOpen, 3100) == "RICH|off");  // and it does not reopen
    CHECK(!r.open);
    r.last_frame_ms = 3090;                                  // frames again
    CHECK(AskRich(f, s, r, kRichOpen, 3100) == "RICH|on");
    CHECK(AskRich(f, s, r, kRichOpen, 1000) == "RICH|on");   // clock before the frame (never underflows)
    bridge::RichState n;                                     // renderer not ready: frames do not matter (off anyway)
    n.last_frame_ms = 0;
    CHECK(!bridge::RichFramesStale(n, 100000));
}

// ---------------------------------------------------------------------------------------------------------
// Rich theme (rich_theme.h): two backbuffer texels -> panel colours.
// ---------------------------------------------------------------------------------------------------------

static bool SameRgb(rich_theme::Rgb a, rich_theme::Rgb b) { return a.r == b.r && a.g == b.g && a.b == b.b; }

// ---- rich_dds.h: the DDS files server16_py/ingame_images.py writes (dds_a8r8g8b8) ----------------------------

void Put32(std::vector<unsigned char>& b, std::size_t at, std::uint32_t v) {
    for (int i = 0; i < 4; ++i) b[at + i] = static_cast<unsigned char>(v >> (8 * i));
}

// Byte for byte what dds_a8r8g8b8 writes for a w x h picture whose pixel i is BGRA (i, 2i, 3i, 255 - i).
std::vector<unsigned char> AppDds(std::uint32_t w, std::uint32_t h) {
    std::vector<unsigned char> b(128 + static_cast<std::size_t>(w) * h * 4, 0);
    b[0] = 'D', b[1] = 'D', b[2] = 'S', b[3] = ' ';
    Put32(b, 4, 124);                                // dwSize
    Put32(b, 8, 0x1 | 0x2 | 0x4 | 0x8 | 0x1000);    // CAPS | HEIGHT | WIDTH | PITCH | PIXELFORMAT
    Put32(b, 12, h);
    Put32(b, 16, w);
    Put32(b, 20, w * 4);                             // pitch
    // depth 0, mipmap count 0, 11 reserved dwords (24..75)
    Put32(b, 76, 32);                                // DDS_PIXELFORMAT.dwSize
    Put32(b, 80, 0x1 | 0x40);                        // ALPHAPIXELS | RGB
    Put32(b, 84, 0);                                 // no FourCC
    Put32(b, 88, 32);
    Put32(b, 92, 0x00FF0000);
    Put32(b, 96, 0x0000FF00);
    Put32(b, 100, 0x000000FF);
    Put32(b, 104, 0xFF000000);
    Put32(b, 108, 0x1000);                           // DDSCAPS_TEXTURE
    for (std::size_t i = 0; i < static_cast<std::size_t>(w) * h; ++i) {
        b[128 + i * 4 + 0] = static_cast<unsigned char>(i);
        b[128 + i * 4 + 1] = static_cast<unsigned char>(2 * i);
        b[128 + i * 4 + 2] = static_cast<unsigned char>(3 * i);
        b[128 + i * 4 + 3] = static_cast<unsigned char>(255 - i);
    }
    return b;
}

bool ParseDds(const std::vector<unsigned char>& b, rich_dds::Image* img) {
    return rich_dds::Parse(b.data(), b.size(), img);
}

static void TestDdsParse() {
    // what the app writes: 3x2, BGRA in the file -> RGBA out, rows top-down as stored
    const std::vector<unsigned char> good = AppDds(3, 2);
    CHECK(good.size() == 128 + 3 * 2 * 4);
    rich_dds::Image img;
    CHECK(ParseDds(good, &img));
    CHECK(img.width == 3 && img.height == 2 && img.rgba.size() == 3 * 2 * 4);
    bool pixels_ok = img.rgba.size() == 24;
    for (std::size_t i = 0; pixels_ok && i < 6; ++i)
        pixels_ok = img.rgba[i * 4 + 0] == static_cast<unsigned char>(3 * i) &&
                    img.rgba[i * 4 + 1] == static_cast<unsigned char>(2 * i) &&
                    img.rgba[i * 4 + 2] == static_cast<unsigned char>(i) &&
                    img.rgba[i * 4 + 3] == static_cast<unsigned char>(255 - i);
    CHECK(pixels_ok);
    // the menu's size (320x180, ~230 KB)
    rich_dds::Image big;
    CHECK(ParseDds(AppDds(320, 180), &big) && big.width == 320 && big.height == 180 &&
          big.rgba.size() == 320u * 180u * 4u);

    // anything else is rejected, and the output is left empty
    auto rejects = [](std::vector<unsigned char> b) {
        rich_dds::Image out;
        out.width = 7;
        out.rgba.assign(4, 1);
        return !ParseDds(b, &out) && out.width == 0 && out.height == 0 && out.rgba.empty();
    };
    CHECK(rejects({}));
    CHECK(rejects(std::vector<unsigned char>(good.begin(), good.begin() + 100)));  // header cut
    CHECK(rejects(std::vector<unsigned char>(good.begin(), good.end() - 1)));      // pixels cut
    {
        std::vector<unsigned char> b = good;
        b.push_back(0);  // more than the app writes (mipmaps of another writer, junk)
        CHECK(rejects(b));
    }
    {
        std::vector<unsigned char> b = good;
        b[0] = 'X';  // magic
        CHECK(rejects(b));
    }
    {
        std::vector<unsigned char> b = good;
        Put32(b, 4, 120);  // header size
        CHECK(rejects(b));
    }
    {
        std::vector<unsigned char> b = good;  // DXT5 (compressed)
        Put32(b, 80, 0x4);
        b[84] = 'D', b[85] = 'X', b[86] = 'T', b[87] = '5';
        Put32(b, 88, 0);
        CHECK(rejects(b));
    }
    {
        std::vector<unsigned char> b = good;  // DX10 extended header
        Put32(b, 80, 0x4);
        b[84] = 'D', b[85] = 'X', b[86] = '1', b[87] = '0';
        CHECK(rejects(b));
    }
    {
        std::vector<unsigned char> b = good;  // a FourCC next to the RGB flags
        b[84] = 'D', b[85] = 'X', b[86] = '1', b[87] = '0';
        CHECK(rejects(b));
    }
    {
        std::vector<unsigned char> b = good;  // 24 bpp
        Put32(b, 88, 24);
        CHECK(rejects(b));
    }
    {
        std::vector<unsigned char> b = good;  // RGBA order (A8B8G8R8): not what the app writes
        Put32(b, 92, 0x000000FF);
        Put32(b, 100, 0x00FF0000);
        CHECK(rejects(b));
    }
    {
        std::vector<unsigned char> b = good;  // no alpha
        Put32(b, 80, 0x40);
        Put32(b, 104, 0);
        CHECK(rejects(b));
    }
    {
        std::vector<unsigned char> b = good;  // mipmaps
        Put32(b, 28, 2);
        CHECK(rejects(b));
    }
    {
        std::vector<unsigned char> b = good;  // a cube map
        Put32(b, 112, 0x200 | 0xFC00);
        CHECK(rejects(b));
    }
    {
        std::vector<unsigned char> b = good;  // a volume
        Put32(b, 8, 0x100F | 0x800000);
        Put32(b, 24, 2);
        CHECK(rejects(b));
    }
    {
        std::vector<unsigned char> b = good;  // a pitch that is not width * 4
        Put32(b, 20, 16);
        CHECK(rejects(b));
    }
    CHECK(rejects([&] {  // zero width
        std::vector<unsigned char> b(128, 0);
        std::copy(good.begin(), good.begin() + 128, b.begin());
        Put32(b, 16, 0);
        Put32(b, 20, 0);
        return b;
    }()));
    {
        // oversized dimensions: rejected from the header alone (no allocation of w*h*4, no overflow)
        std::vector<unsigned char> b(good.begin(), good.begin() + 128);
        Put32(b, 12, 0xFFFFFFFF);
        Put32(b, 16, 0xFFFFFFFF);
        Put32(b, 20, 0xFFFFFFFC);
        CHECK(rejects(b));
        Put32(b, 12, rich_dds::kMaxDimension + 1);
        Put32(b, 16, 1);
        Put32(b, 20, 4);
        CHECK(rejects(b));
    }
    CHECK(!rich_dds::Parse(nullptr, 128, &img) && img.rgba.empty());
}

static void TestDdsPremultiply() {
    std::vector<unsigned char> px = {200, 100, 50, 255, 200, 100, 50, 0, 255, 255, 255, 128};
    rich_dds::Premultiply(&px);
    CHECK((px == std::vector<unsigned char>{200, 100, 50, 255, 0, 0, 0, 0, 128, 128, 128, 128}));
}

static void TestImageRelativePath() {
    std::string out;
    CHECK(rich_dds::ImageRelativePath("cgfs16/img/scoreboard/470e2bafcc43acb6.dds", &out) &&
          out == "cgfs16\\img\\scoreboard\\470e2bafcc43acb6.dds");
    CHECK(rich_dds::ImageRelativePath("cgfs16\\img\\std\\placeholder.dds", &out) &&
          out == "cgfs16\\img\\std\\placeholder.dds");
    // only a plain path under data\ui: nothing absolute, no drive, no '..', no empty part
    for (const char* bad : {"", "/cgfs16/a.dds", "\\cgfs16\\a.dds", "C:\\x.dds", "c:x.dds", "..\\x.dds",
                            "cgfs16/../../x.dds", "cgfs16/..", "cgfs16//a.dds", "cgfs16/a.dds/", "\\\\server\\x.dds",
                            "cgfs16/a\x01.dds", "cgfs16/a?.dds", "cgfs16/a*.dds"}) {
        out = "keep";
        CHECK(!rich_dds::ImageRelativePath(bad, &out) && out.empty());
    }
    CHECK(rich_dds::ImageRelativePath("cgfs16/a..b.dds", &out) && out == "cgfs16\\a..b.dds");  // '..' only as a part
    CHECK(!rich_dds::ImageRelativePath(std::string(600, 'a'), &out));                      // longer than MAX_PATH
}

static void TestThemeFromPixelsBgra() {
    const unsigned char header[4] = {0x6F, 0x3B, 0x1B, 0xFF};  // B, G, R, A
    const unsigned char panel[4] = {0x2B, 0x1A, 0x0E, 0xFF};
    const rich_theme::Theme t = rich_theme::FromPixels(DXGI_FORMAT_B8G8R8A8_UNORM, header, panel);
    CHECK(t.sampled);
    CHECK(SameRgb(t.header, {0x1B, 0x3B, 0x6F}));
    CHECK(SameRgb(t.panel, {0x0E, 0x1A, 0x2B}));
    CHECK(SameRgb(t.text, {0xF0, 0xF2, 0xF8}));                      // dark panel -> light text
    CHECK(SameRgb(t.highlight, {0x1B, 0x3B, 0x6F}));                 // the title bar's colour
    const rich_theme::Theme s = rich_theme::FromPixels(DXGI_FORMAT_B8G8R8A8_UNORM_SRGB, header, panel);
    CHECK(s.sampled && SameRgb(s.header, {0x1B, 0x3B, 0x6F}));
}

static void TestThemeFromPixelsRgbaLightPanel() {
    const unsigned char header[4] = {0x1B, 0x3B, 0x6F, 0xFF};  // R, G, B, A
    const unsigned char panel[4] = {0xEE, 0xEE, 0xEE, 0xFF};
    const rich_theme::Theme t = rich_theme::FromPixels(DXGI_FORMAT_R8G8B8A8_UNORM, header, panel);
    CHECK(t.sampled);
    CHECK(SameRgb(t.header, {0x1B, 0x3B, 0x6F}));
    CHECK(SameRgb(t.panel, {0xEE, 0xEE, 0xEE}));
    CHECK(SameRgb(t.text, {0x19, 0x1D, 0x2A}));                      // light panel -> dark text
    CHECK(rich_theme::FromPixels(DXGI_FORMAT_R8G8B8A8_UNORM_SRGB, header, panel).sampled);
}

static void TestThemeFromPixelUnknownFormat() {
    const unsigned char px[4] = {0x10, 0x20, 0x30, 0xFF};
    const rich_theme::Theme t = rich_theme::FromPixels(DXGI_FORMAT_R10G10B10A2_UNORM, px, px);
    const rich_theme::Theme d = rich_theme::Default();
    CHECK(!t.sampled);
    CHECK(!d.sampled);
    CHECK(SameRgb(t.header, d.header) && SameRgb(t.panel, d.panel) && SameRgb(t.text, d.text) &&
          SameRgb(t.highlight, d.highlight));
    CHECK(SameRgb(d.header, {0x05, 0x04, 0x02}) && SameRgb(d.panel, {0xDD, 0xDD, 0xDD}) &&
          SameRgb(d.text, {0x19, 0x1D, 0x2A}) && SameRgb(d.highlight, {0x34, 0x41, 0x5A}));
}

// The rule of EWCM's Rich UI: the title bar's colour, replaced when it would not read on the panel.
static void TestHighlightFollowsTheTheme() {
    const rich_theme::Rgb light = {0xDD, 0xDD, 0xDD}, dark = {0x10, 0x18, 0x28}, teal = {0x23, 0x97, 0xAC};
    CHECK(SameRgb(rich_theme::Highlight({0x38, 0x6B, 0x7D}, teal), {0x38, 0x6B, 0x7D}));   // prueba 31's theme
    CHECK(SameRgb(rich_theme::Highlight({0x6C, 0x3F, 0xCD}, light), {0x6C, 0x3F, 0xCD}));
    CHECK(SameRgb(rich_theme::Highlight({0x05, 0x04, 0x02}, light), {0x34, 0x41, 0x5A}));  // black title, light panel
    CHECK(SameRgb(rich_theme::Highlight({0xF0, 0xF0, 0xF0}, light), {0x3D, 0x5A, 0x80}));  // white title, light panel
    CHECK(SameRgb(rich_theme::Highlight({0x05, 0x04, 0x02}, dark), {0x5B, 0x7C, 0xFA}));   // black title, dark panel
    // a title of the panel's own colour: moved away from it, or the selected row would not show
    for (const rich_theme::Rgb c : {teal, rich_theme::Rgb{0xC0, 0xC0, 0xC0}, rich_theme::Rgb{0x40, 0x40, 0x60}}) {
        const rich_theme::Rgb h = rich_theme::Highlight(c, c);
        CHECK(std::abs(h.r - c.r) >= 32 || std::abs(h.g - c.g) >= 32 || std::abs(h.b - c.b) >= 32);
    }
}

// The rest of the palette, against EWCM's own screen in the purple theme (title #6C3FCD, lists #DED3F1).
static void TestPaletteOfThePurpleTheme() {
    const rich_theme::Theme t = rich_theme::Palette({0x6C, 0x3F, 0xCD}, {0xDE, 0xD3, 0xF1});
    CHECK(SameRgb(t.highlight, {0x6C, 0x3F, 0xCD}) && SameRgb(t.on_highlight, {0xFF, 0xFF, 0xFF}));
    CHECK(SameRgb(t.panel, {0xDE, 0xD3, 0xF1}) && SameRgb(t.text, {0x19, 0x1D, 0x2A}));
    CHECK(SameRgb(t.stripe, {0xE5, 0xDC, 0xF4}));  // 20 % white
    CHECK(SameRgb(t.card, {0xF0, 0xEC, 0xF9}));    // 56 % white: its right-hand side
    CHECK(SameRgb(t.band, {0xC2, 0xAE, 0xE8}));    // 25 % title
    // dark panels: stripes a little lighter, the card darker; a black one is replaced
    const rich_theme::Theme d = rich_theme::Palette({0xD4, 0xAF, 0x37}, {0x20, 0x28, 0x3C});
    CHECK(SameRgb(d.on_highlight, {0x1C, 0x20, 0x2E}) && SameRgb(d.text, {0xF0, 0xF2, 0xF8}));
    CHECK(SameRgb(d.stripe, {0x2B, 0x33, 0x46}) && SameRgb(d.card, {0x19, 0x1F, 0x2F}));
    CHECK(SameRgb(rich_theme::Palette({0xD4, 0xAF, 0x37}, {0x02, 0x02, 0x02}).panel, {0x1B, 0x20, 0x2C}));
}

// The panel's colour is the one most of its texels have: FIFA's rows (its selected one, their text) can be on it.
static void TestPanelColourIsTheCommonOne() {
    std::vector<unsigned char> px;
    const auto add = [&px](int n, unsigned char r, unsigned char g, unsigned char b) {
        for (int i = 0; i < n; ++i) px.insert(px.end(), {r, g, b, 0xFF});
    };
    add(40, 0x70, 0x41, 0xD3);  // the selected row, all of one colour and read first
    for (unsigned char i = 0; i < 60; ++i) add(1, 0xDC + i % 4, 0xD2 + i % 3, 0xF0 + i % 2);  // the panel, a bit see-through
    add(10, 0x00, 0x00, 0x00);
    const unsigned char* p = rich_theme::Common(px.data(), px.size() / 4);
    CHECK(p[0] >= 0xDC && p[0] <= 0xDF && p[1] >= 0xD2 && p[1] <= 0xD4 && p[2] >= 0xF0);
    CHECK(rich_theme::Common(px.data(), 1) == px.data());
}

// Finding 6: a game font RmlUi rejects (modded in FIP) falls back to segoeui.ttf instead of failing the renderer.
static void TestFontChoice() {
    using rich_font::Choose;
    using rich_font::Result;
    struct Fake {
        bool readable[2], loads[2];
        std::vector<int> loaded;
    };
    auto run = [](Fake& f) {
        return Choose([&](int i) { return f.readable[i]; },
                      [&](int i) {
                          f.loaded.push_back(i);
                          return f.loads[i];
                      });
    };
    Fake ok{{true, true}, {true, true}, {}};
    CHECK(run(ok) == Result::Game && ok.loaded == std::vector<int>({0}));
    Fake rejected{{true, true}, {false, true}, {}};
    CHECK(run(rejected) == Result::SystemAfterGameRejected && rejected.loaded == std::vector<int>({0, 1}));
    Fake both_rejected{{true, true}, {false, false}, {}};
    CHECK(run(both_rejected) == Result::Failed);
    Fake rejected_no_system{{true, false}, {false, true}, {}};
    CHECK(run(rejected_no_system) == Result::GameRejectedSystemUnreadable && rejected_no_system.loaded.size() == 1);
    Fake no_game{{false, true}, {true, true}, {}};
    CHECK(run(no_game) == Result::SystemGameUnreadable && no_game.loaded == std::vector<int>({1}));
    Fake none{{false, false}, {true, true}, {}};
    CHECK(run(none) == Result::NoneReadable && none.loaded.empty());
    CHECK(rich_font::Ok(Result::Game) && rich_font::Ok(Result::SystemAfterGameRejected) &&
          rich_font::Ok(Result::SystemGameUnreadable) && !rich_font::Ok(Result::Failed) &&
          !rich_font::Ok(Result::NoneReadable) && !rich_font::Ok(Result::GameRejectedSystemUnreadable));
}

// Phase 2 final review, finding 2 (spec 6.5): the CJK fallback face is the first readable candidate RmlUi accepts
// (msyh.ttc, msyh.ttf, simsun.ttc); none readable or all rejected never fails the renderer, it is only logged.
static void TestFallbackFontChoice() {
    using rich_font::ChooseFallback;
    using rich_font::FallbackResult;
    static_assert(rich_font::kFallbackCount == 3, "msyh.ttc, msyh.ttf, simsun.ttc");
    struct Fake {
        bool readable[3], loads[3];
        std::vector<int> loaded;
    };
    auto run = [](Fake& f) {
        return ChooseFallback([&](int i) { return f.readable[i]; },
                              [&](int i) {
                                  f.loaded.push_back(i);
                                  return f.loads[i];
                              });
    };
    Fake first{{true, true, true}, {true, true, true}, {}};
    rich_font::Fallback r = run(first);
    CHECK(r.result == FallbackResult::Loaded && r.index == 0 && first.loaded == std::vector<int>({0}));
    Fake no_ttc{{false, true, true}, {true, true, true}, {}};
    r = run(no_ttc);
    CHECK(r.result == FallbackResult::Loaded && r.index == 1 && no_ttc.loaded == std::vector<int>({1}));
    Fake rejected_then_simsun{{true, false, true}, {false, true, true}, {}};
    r = run(rejected_then_simsun);
    CHECK(r.result == FallbackResult::Loaded && r.index == 2 &&
          rejected_then_simsun.loaded == std::vector<int>({0, 2}));
    Fake none{{false, false, false}, {true, true, true}, {}};
    r = run(none);
    CHECK(r.result == FallbackResult::NotFound && r.index == -1 && none.loaded.empty());
    Fake all_rejected{{true, true, true}, {false, false, false}, {}};
    r = run(all_rejected);
    CHECK(r.result == FallbackResult::Rejected && r.index == -1 && all_rejected.loaded == std::vector<int>({0, 1, 2}));
}

// FIFA's own Present table is never chained (rich_hook.h): only "same table" or "reached by forwarding".
static void TestFifaTableDecision() {
    using rich_hook::Decide;
    using rich_hook::FifaTable;
    int probe_tbl = 0, fifa_tbl = 0;
    void** probe = reinterpret_cast<void**>(&probe_tbl);
    void** fifa = reinterpret_cast<void**>(&fifa_tbl);
    CHECK(Decide(probe, probe, 1) == FifaTable::SameTable);
    CHECK(Decide(probe, fifa, 1) == FifaTable::NotChained);  // reached by forwarding: already in the chain
    CHECK(Decide(probe, fifa, 2) == FifaTable::RefuseNested);
    CHECK(Decide(probe, probe, 2) == FifaTable::RefuseNested);
    CHECK(Decide(nullptr, fifa, 1) == FifaTable::NotChained);
}

// rich_texts.h / rich_tokens.h: every vector is what ingame_menu_texts.render returned when the header was generated.
static void TestRenderVectors() {
    for (std::size_t i = 0; i < rich_texts::kRenderVectorCount; ++i) {
        const rich_texts::RenderVector& v = rich_texts::kRenderVectors[i];
        const std::string got = rich_tokens::Render(v.value, v.lang);
        if (got != v.expected) {
            std::printf("vector %zu (%s): \"%s\" -> \"%s\", expected \"%s\"\n", i, v.lang, v.value, got.c_str(),
                        v.expected);
        }
        CHECK(got == v.expected);
    }
}

static void TestTextsFind() {
    const char* eng = rich_texts::Find("eng", "home");
    CHECK(eng != nullptr && std::string(eng) == "Home team ({team})");
    CHECK(rich_texts::Find("eng", "no_such_key") == nullptr);
    CHECK(rich_texts::Find("xxx", "home") == nullptr);
    CHECK(rich_texts::Find("spa", "home") != nullptr);
}

static void TestRenderFallsBackToEnglish() {
    // A key a language lacks renders in English; with no field the {field} placeholder stays.
    CHECK(rich_tokens::Render("{{home~team:X}}", "eng") == "Home team (X)");
    CHECK(rich_tokens::Render("{{derby~home:A}}", "eng") == "Derby (A - {away})");
    CHECK(rich_tokens::Render("{{home~team:X}}", "xxx") == "Home team (X)");
    CHECK(rich_tokens::Render("{{home~team:X}}", "") == "Home team (X)");
    CHECK(rich_tokens::Render("{{not_a_key}}", "spa") == "not_a_key");
}

static void TestRenderUnknownLanguage() {
    CHECK(rich_tokens::Render("{{default}}", "xxx") == rich_tokens::Render("{{default}}", "eng"));
    CHECK(rich_tokens::Render("no tokens here", "xxx") == "no tokens here");
    CHECK(rich_tokens::Render("{{unterminated", "eng") == "unterminated");
    CHECK(rich_tokens::Render("a{{{home~team:A}}}b", "eng") == "a{home}b");
}

// --- the Rich menu model (menu_model.h) and its read-only navigation (rich_core.h) --------------------------

namespace {

// golden/ next to this source (cl is given its full path, so __FILE__ is absolute); else from the working dir
std::filesystem::path GoldenDir() {
    const std::filesystem::path here = std::filesystem::path(__FILE__).parent_path() / "golden";
    if (std::filesystem::is_directory(here)) return here;
    return std::filesystem::path("server16_py") / "menu_plugin" / "golden";
}

std::string ReadBytes(const std::filesystem::path& path) {
    std::ifstream in(path, std::ios::binary);
    std::ostringstream text;
    text << in.rdbuf();
    return text.str();
}

// "#NAME=value" first lines of a golden view
std::string Header(const std::string& view, const std::string& name) {
    const std::string head = "#" + name + "=";
    std::istringstream lines(view);
    for (std::string line; std::getline(lines, line);) {
        if (line.compare(0, head.size(), head) == 0) return line.substr(head.size());
    }
    return std::string();
}

// a list tab (scope, two stadiums in scope 0, one in scope 1, a police row per stadium) and a plain tab
const char* const kNavMenu =
    "SOURCE=S\nSTAMP=T\nSTYLE=rich\nTABS=STADIUM|SCOREBOARD\n"
    "ROWS_STADIUM=STADIUMSCOPE|STADIUM|STADIUMPOLICE\nPARENT_STADIUM=STADIUMSCOPE\nLIST_STADIUM=STADIUM\n"
    "STADIUMSCOPE=Home|Tour\nSTADIUMSCOPE_SEL=0\nSTADIUM_LIST@0=Camp Nou|Wembley\nSTADIUM_LIST@1=San Siro\n"
    "STADIUMPOLICE=1|2|3\nPARENT_STADIUMPOLICE=STADIUM\nSTADIUMPOLICE_SEL@0.Wembley=2\n"
    "SCOREBOARD=Default|LaLiga\nSCOREBOARD_SEL=1";

const char* const kNavOpen =
    "RICH|open|rich-1|UI_UP=38|UI_DOWN=40|UI_LEFT=37|UI_RIGHT=39|ADVANCE=13|BACK=27|L2=100|R2=101|LANG=eng";

menu_model::View ViewOf(const bridge::RichState& r) { return menu_model::Build(r.model, r.nav, r.lang); }

}  // namespace

static void TestModelGolden() {
    const std::filesystem::path dir = GoldenDir();
    int cases = 0;
    std::error_code ec;
    for (const auto& item : std::filesystem::directory_iterator(dir, ec)) {
        const std::string file = item.path().filename().string();
        const std::string suffix = ".menu.txt";
        if (file.size() <= suffix.size() || file.compare(file.size() - suffix.size(), suffix.size(), suffix) != 0)
            continue;
        const std::string name = file.substr(0, file.size() - suffix.size());
        const std::string want = ReadBytes(dir / (name + ".view.txt"));
        CHECK(!want.empty());
        const std::string lang = Header(want, "LANG");
        const int tab = std::atoi(Header(want, "TAB").c_str());
        const std::string got = menu_model::Dump(menu_model::Parse(ReadBytes(item.path())), lang, tab);
        ++cases;
        if (got != want) {
            std::istringstream a(got), b(want);
            std::string la, lb;
            int line = 1;
            while (true) {
                const bool more_a = static_cast<bool>(std::getline(a, la));
                const bool more_b = static_cast<bool>(std::getline(b, lb));
                if (!more_a && !more_b) break;
                if (!more_a) la = "<end>";
                if (!more_b) lb = "<end>";
                if (la != lb) {
                    std::printf("golden %s line %d:\n  got:  %s\n  want: %s\n", name.c_str(), line, la.c_str(),
                                lb.c_str());
                    break;
                }
                ++line;
            }
        }
        CHECK(got == want);
    }
    if (cases == 0) std::printf("golden: no *.menu.txt in %s (%s)\n", dir.string().c_str(), ec.message().c_str());
    CHECK(cases >= 7);  // never pass on zero fixtures
}

static void TestModelBuildView() {
    const menu_model::Model model = menu_model::Parse(kNavMenu);
    menu_model::Nav nav;
    menu_model::View v = menu_model::Build(model, nav, "eng");
    CHECK(v.tabs.size() == 2 && v.current_tab == 0 && !v.in_entry && v.notice.empty());
    // list view: scope, + Agregar, match, the two entries of scope 0
    CHECK(v.rows.size() == 5);
    CHECK(v.rows.size() == 5 && v.rows[0].name == "STADIUMSCOPE" && v.rows[0].value == "Home" && v.rows[0].selected);
    CHECK(v.rows.size() == 5 && v.rows[1].name == "STADIUMADD" && v.rows[1].entry == -1);
    CHECK(v.rows.size() == 5 && v.rows[3].label == "Camp Nou" && v.rows[3].entry == 0 && !v.rows[3].selected);
    CHECK(v.rows.size() == 5 && v.rows[4].label == "Wembley" && v.rows[4].entry == 1);
    CHECK(v.rows.size() == 5 && v.rows[4].desc == "Pulsa A para cambiarlo.\nSTADIUMPOLICE: 3. \nDatos de la app (S, T)");
    nav.in_entry = true;
    nav.entry = 1;
    nav.row = 1;
    const menu_model::View e = menu_model::Build(model, nav, "eng");
    CHECK(e.in_entry && e.entry == 1);
    CHECK(e.rows.size() == 4);  // the stadium, its police, Quitar, Guardar
    CHECK(e.rows.size() == 4 && e.rows[0].value == "Wembley" && e.rows[1].value == "3" && e.rows[1].selected);
    CHECK(e.version != v.version);
    nav.entry = 7;  // not in the list: the list view
    CHECK(!menu_model::Build(model, nav, "eng").in_entry);
    nav = menu_model::Nav();
    nav.tab = 9;  // clamped
    const menu_model::View s = menu_model::Build(model, nav, "eng");
    CHECK(s.current_tab == 1 && s.rows.size() == 1 && s.rows[0].value == "LaLiga");
    CHECK(menu_model::Build(model, nav, "eng").version == s.version);  // same view, same version
    // no tab: the notice, no rows
    const menu_model::View none = menu_model::Build(menu_model::Parse("TABS="), menu_model::Nav(), "spa");
    CHECK(none.tabs.empty() && none.rows.empty());
    CHECK(none.notice == "Sin datos de la app: valores de ejemplo. Abre el CG Server 16 y vuelve a entrar.");
}

static void TestRichNavKeys() {
    FakeFiles f;
    bridge::MenuState s;
    bridge::RichState r;
    r.renderer_ready = true;
    f.files[kMenuTxt] = kNavMenu;
    Ask(f, s, "OPEN");
    CHECK(AskRich(f, s, r, kNavOpen) == "RICH|on");
    int version = r.view_version;
    CHECK(AskRich(f, s, r, "KEY|38") == "OK");  // up at the top: no move, no sound
    CHECK(r.nav.row == 0 && r.view_version == version);
    CHECK(AskRich(f, s, r, "KEY|40") == "SND|IMMEDIATE_MOVE_CURSOR");
    CHECK(r.nav.row == 1 && r.row == 1 && r.view_version != version);
    CHECK(AskRich(f, s, r, "KEY|13") == "OK");  // A on "+ Agregar": the picker is phase 3
    CHECK(!r.nav.in_entry);
    AskRich(f, s, r, "KEY|40");
    AskRich(f, s, r, "KEY|40");
    AskRich(f, s, r, "KEY|40");
    CHECK(r.nav.row == 4);
    version = r.view_version;
    CHECK(AskRich(f, s, r, "KEY|40") == "OK");  // clamped at the last row
    CHECK(r.nav.row == 4 && r.view_version == version);
    CHECK(AskRich(f, s, r, "KEY|37") == "OK");  // left / right: nothing in phase 2
    CHECK(AskRich(f, s, r, "KEY|39") == "OK");
    CHECK(r.view_version == version);
    // A on entry 1 (Wembley): its rows, on the first asset
    CHECK(AskRich(f, s, r, "KEY|13") == "SND|PRIMARY_SELECT");
    CHECK(r.nav.in_entry && r.nav.entry == 1 && r.nav.row == 1 && r.view_version != version);
    CHECK(ViewOf(r).rows.size() == 4 && ViewOf(r).rows[0].value == "Wembley");
    CHECK(AskRich(f, s, r, "KEY|13") == "OK");  // A inside the entry: nothing
    CHECK(AskRich(f, s, r, "KEY|39") == "OK");
    // B inside the entry: back to the list, on that entry
    CHECK(AskRich(f, s, r, "KEY|27") == "SND|CANCEL");
    CHECK(r.open && !r.nav.in_entry && r.nav.row == 4);
    // R2 / L2 (RB / LB): next / previous tab, wrapping, row 0, out of an entry
    AskRich(f, s, r, "KEY|13");
    CHECK(r.nav.in_entry);
    CHECK(AskRich(f, s, r, "KEY|101") == "SND|TOGGLE_UPDATE");
    CHECK(r.nav.tab == 1 && r.nav.row == 0 && !r.nav.in_entry);
    CHECK(ViewOf(r).current_tab == 1 && ViewOf(r).rows[0].value == "LaLiga");
    CHECK(AskRich(f, s, r, "KEY|101") == "SND|TOGGLE_UPDATE");
    CHECK(r.nav.tab == 0);
    CHECK(AskRich(f, s, r, "KEY|100") == "SND|TOGGLE_UPDATE");
    CHECK(r.nav.tab == 1);
    CHECK(AskRich(f, s, r, "KEY|100") == "SND|TOGGLE_UPDATE");
    CHECK(r.nav.tab == 0);
    // B outside an entry: leave
    CHECK(AskRich(f, s, r, "KEY|27") == "EXIT");
    CHECK(!r.open);
    // one tab: L2 / R2 do nothing (the shell toggles only with more than one tab)
    f.files[kMenuTxt] = "STYLE=rich\nTABS=T\nT=a|b";
    Ask(f, s, "OPEN");
    CHECK(AskRich(f, s, r, kNavOpen) == "RICH|on");
    CHECK(AskRich(f, s, r, "KEY|101") == "OK");
    CHECK(AskRich(f, s, r, "KEY|40") == "OK");  // one row
    // no tab at all: keys move nothing, B leaves
    f.files[kMenuTxt] = "STYLE=rich\nTABS=";
    Ask(f, s, "OPEN");
    CHECK(AskRich(f, s, r, kNavOpen) == "RICH|on");
    CHECK(AskRich(f, s, r, "KEY|40") == "OK");
    CHECK(AskRich(f, s, r, "KEY|13") == "OK");
    CHECK(AskRich(f, s, r, "KEY|101") == "OK");
    CHECK(AskRich(f, s, r, "KEY|27") == "EXIT");
}

// Review focus 5: the app rewrites menu.txt while the menu is open: the open menu keeps its model; the next open
// reads the new one.
static void TestRichModelKeptWhileOpen() {
    FakeFiles f;
    bridge::MenuState s;
    bridge::RichState r;
    r.renderer_ready = true;
    f.files[kMenuTxt] = "STYLE=rich\nTABS=T\nT=old|x";
    Ask(f, s, "OPEN");
    CHECK(AskRich(f, s, r, kNavOpen) == "RICH|on");
    CHECK(ViewOf(r).rows.size() == 1 && ViewOf(r).rows[0].value == "old");
    f.files[kMenuTxt] = "STYLE=rich\nTABS=T\nT=new|y";
    Ask(f, s, "OPEN");  // the bridge now serves the new text
    CHECK(AskRich(f, s, r, "KEY|40") == "OK");
    CHECK(ViewOf(r).rows.size() == 1 && ViewOf(r).rows[0].value == "old");
    CHECK(AskRich(f, s, r, "RICH|close") == "OK");
    CHECK(AskRich(f, s, r, kNavOpen) == "RICH|on");
    CHECK(ViewOf(r).rows.size() == 1 && ViewOf(r).rows[0].value == "new");
}

static void TestRichOpenReadsLangAndTabKeys() {
    FakeFiles f;
    bridge::MenuState s;
    bridge::RichState r;
    r.renderer_ready = true;
    f.files[kMenuTxt] = std::string(kNavMenu) + "\nTAB_STADIUM={{tab_stadium}}";
    Ask(f, s, "OPEN");
    CHECK(AskRich(f, s, r, "RICH|open|rich-1|UI_UP=38|L2=4|R2=5|LANG=spa") == "RICH|on");
    CHECK(r.lang == "spa");
    CHECK(r.keys["L2"] == 4 && r.keys["R2"] == 5 && r.keys.count("LANG") == 0);
    CHECK(ViewOf(r).tabs.size() == 2 && ViewOf(r).tabs[0] == "Estadio");
    CHECK(AskRich(f, s, r, "KEY|5") == "SND|TOGGLE_UPDATE");
    // an older host: no tab keys, no language (the data's LANG, else English tokens)
    CHECK(AskRich(f, s, r, kRichOpen) == "RICH|on");
    CHECK(r.keys.count("L2") == 0 && r.lang.empty() && r.nav.tab == 0);
    CHECK(ViewOf(r).tabs.size() == 2 && ViewOf(r).tabs[0] == "Stadium");
    CHECK(AskRich(f, s, r, "KEY|5") == "OK");
}

namespace {

// a plain tab of `n` one-value rows R0..R<n-1>
std::string ManyRowsMenu(int n) {
    std::string rows;
    for (int i = 0; i < n; ++i) rows += (i > 0 ? "|R" : "R") + std::to_string(i);
    return "STYLE=rich\nTABS=T\nROWS_T=" + rows;
}

int Count(const std::string& text, const std::string& what) {
    int n = 0;
    for (size_t at = text.find(what); at != std::string::npos; at = text.find(what, at + what.size())) ++n;
    return n;
}

// the window invariants of a published view: exactly one selected row, inside the window, the window inside the list
bool WindowSound(const menu_model::View& v, int row) {
    if (v.total_rows < static_cast<int>(v.rows.size()) || static_cast<int>(v.rows.size()) > menu_model::kVisibleRows)
        return false;
    if (v.first_visible < v.pinned || v.Position(static_cast<int>(v.rows.size()) - 1) >= v.total_rows) return false;
    if (v.selected_row != row) return false;
    int selected = 0;
    for (size_t i = 0; i < v.rows.size(); ++i) {
        if (!v.rows[i].selected) continue;
        ++selected;
        if (v.Position(static_cast<int>(i)) != row) return false;
    }
    return selected == 1;
}

}  // namespace

static void TestRichViewWindowAroundSelection() {
    static_assert(menu_model::kVisibleRows == 12, "the panel shows 12 rows");
    FakeFiles f;
    bridge::MenuState s;
    bridge::RichState r;
    r.renderer_ready = true;
    f.files[kMenuTxt] = ManyRowsMenu(64);
    Ask(f, s, "OPEN");
    CHECK(AskRich(f, s, r, kNavOpen) == "RICH|on");
    // the snapshot is published at open: the first 12 of the 64 rows, the first selected
    CHECK(r.view.rows.size() == 12 && r.view.total_rows == 64 && r.view.first_visible == 0);
    CHECK(r.view.rows.size() == 12 && r.view.rows[0].name == "R0" && r.view.rows[11].name == "R11");
    CHECK(WindowSound(r.view, 0));
    // down to the last row of the window: the window stays
    for (int i = 0; i < 11; ++i) CHECK(AskRich(f, s, r, "KEY|40") == "SND|IMMEDIATE_MOVE_CURSOR");
    CHECK(r.nav.row == 11 && r.nav.first_visible == 0 && r.view.first_visible == 0 && WindowSound(r.view, 11));
    // one more: the window moves by one, the selection sits on its last row
    CHECK(AskRich(f, s, r, "KEY|40") == "SND|IMMEDIATE_MOVE_CURSOR");
    CHECK(r.nav.row == 12 && r.nav.first_visible == 1 && r.view.first_visible == 1);
    CHECK(r.view.rows.size() == 12 && r.view.rows[0].name == "R1" && r.view.rows[11].name == "R12" &&
          r.view.rows[11].selected);
    CHECK(WindowSound(r.view, 12));
    // all the way down: always inside, moves by one, clamped at the last row with the last window
    for (int i = 13; i <= 63; ++i) {
        CHECK(AskRich(f, s, r, "KEY|40") == "SND|IMMEDIATE_MOVE_CURSOR");
        CHECK(r.nav.row == i && r.nav.first_visible == i - 11 && WindowSound(r.view, i));
    }
    CHECK(r.view.first_visible == 52 && r.view.rows[0].name == "R52" && r.view.rows[11].name == "R63");
    const int version = r.view_version;
    CHECK(AskRich(f, s, r, "KEY|40") == "OK");
    CHECK(r.view_version == version && r.view.first_visible == 52 && WindowSound(r.view, 63));
    // back up: the window stays until the selection leaves its top, then follows one by one
    for (int i = 62; i >= 52; --i) {
        CHECK(AskRich(f, s, r, "KEY|38") == "SND|IMMEDIATE_MOVE_CURSOR");
        CHECK(r.nav.row == i && r.view.first_visible == 52 && WindowSound(r.view, i));
    }
    for (int i = 51; i >= 0; --i) {
        CHECK(AskRich(f, s, r, "KEY|38") == "SND|IMMEDIATE_MOVE_CURSOR");
        CHECK(r.nav.row == i && r.nav.first_visible == i && r.view.first_visible == i && WindowSound(r.view, i));
    }
    CHECK(AskRich(f, s, r, "KEY|38") == "OK");
    // first_visible is kept between keys, so a build from the stored nav gives the published view
    for (int i = 0; i < 30; ++i) AskRich(f, s, r, "KEY|40");
    CHECK(r.nav.row == 30 && r.nav.first_visible == 19);
    CHECK(menu_model::Build(r.model, r.nav, r.lang).version == r.view.version);
    // a stale first_visible is brought back around the selection
    menu_model::Nav nav;
    nav.row = 40;
    nav.first_visible = 0;
    menu_model::View v = menu_model::Build(r.model, nav, "eng");
    CHECK(v.first_visible == 29 && WindowSound(v, 40));
    nav.row = 3;
    nav.first_visible = 50;
    v = menu_model::Build(r.model, nav, "eng");
    CHECK(v.first_visible == 3 && WindowSound(v, 3));
    nav.row = 63;
    nav.first_visible = 99;  // past the end
    v = menu_model::Build(r.model, nav, "eng");
    CHECK(v.first_visible == 52 && WindowSound(v, 63));
    // a tab change starts at the top again
    f.files[kMenuTxt] = ManyRowsMenu(20) + "\nTABS=T|U\nU=a|b";
    Ask(f, s, "OPEN");
    CHECK(AskRich(f, s, r, kNavOpen) == "RICH|on");
    for (int i = 0; i < 15; ++i) AskRich(f, s, r, "KEY|40");
    CHECK(r.nav.first_visible == 4 && r.view.first_visible == 4);
    CHECK(AskRich(f, s, r, "KEY|101") == "SND|TOGGLE_UPDATE");
    CHECK(r.nav.first_visible == 0 && r.view.first_visible == 0 && r.view.current_tab == 1 && r.view.rows.size() == 1);
    // fewer rows than the window: all of them, no window
    f.files[kMenuTxt] = ManyRowsMenu(12);
    Ask(f, s, "OPEN");
    CHECK(AskRich(f, s, r, kNavOpen) == "RICH|on");
    for (int i = 0; i < 20; ++i) AskRich(f, s, r, "KEY|40");
    CHECK(r.view.rows.size() == 12 && r.view.first_visible == 0 && r.view.total_rows == 12 && WindowSound(r.view, 11));
    f.files[kMenuTxt] = ManyRowsMenu(5);
    Ask(f, s, "OPEN");
    CHECK(AskRich(f, s, r, kNavOpen) == "RICH|on");
    CHECK(r.view.rows.size() == 5 && r.view.total_rows == 5 && r.view.first_visible == 0 && WindowSound(r.view, 0));
}

// the entry rows of a list tab are windowed too, and BACK finds the entry whatever the window
static void TestRichViewWindowInList() {
    std::string menu = "STYLE=rich\nTABS=T\nROWS_T=E\nLIST_T=E\nE_LIST=";
    for (int i = 0; i < 40; ++i) menu += (i > 0 ? "|S" : "S") + std::to_string(i);
    FakeFiles f;
    bridge::MenuState s;
    bridge::RichState r;
    r.renderer_ready = true;
    f.files[kMenuTxt] = menu;
    Ask(f, s, "OPEN");
    CHECK(AskRich(f, s, r, kNavOpen) == "RICH|on");
    CHECK(r.view.total_rows == 42 && r.view.rows.size() == 12);  // + Agregar, match, 40 entries
    for (int i = 0; i < 30; ++i) AskRich(f, s, r, "KEY|40");
    CHECK(r.nav.row == 30 && r.nav.first_visible == 19 && WindowSound(r.view, 30));
    CHECK(r.view.rows[11].selected && r.view.rows[11].entry == 28);
    CHECK(AskRich(f, s, r, "KEY|13") == "SND|PRIMARY_SELECT");  // opens entry 28
    CHECK(r.nav.in_entry && r.nav.entry == 28 && r.view.in_entry && r.nav.first_visible == 0);
    CHECK(r.view.total_rows == static_cast<int>(r.view.rows.size()) && WindowSound(r.view, r.nav.row));
    CHECK(AskRich(f, s, r, "KEY|27") == "SND|CANCEL");  // back: on that entry again, the window around it
    CHECK(!r.nav.in_entry && r.nav.row == 30 && WindowSound(r.view, 30));
}

namespace {

bool SameRow(const menu_model::ViewRow& a, const menu_model::ViewRow& b) {
    return a.name == b.name && a.label == b.label && a.value == b.value && a.desc == b.desc && a.image == b.image &&
           a.selected == b.selected && a.entry == b.entry;
}

bool SameView(const menu_model::View& a, const menu_model::View& b) {
    if (a.tabs != b.tabs || a.current_tab != b.current_tab || a.in_entry != b.in_entry || a.entry != b.entry ||
        a.first_visible != b.first_visible || a.total_rows != b.total_rows || a.selected_row != b.selected_row ||
        a.notice != b.notice || a.version != b.version || a.rows.size() != b.rows.size())
        return false;
    for (size_t i = 0; i < a.rows.size(); ++i) {
        if (!SameRow(a.rows[i], b.rows[i])) return false;
    }
    return true;
}

}  // namespace

// Make runs once per open and every view is built from that Prepared: opening an entry (which changes rows) must not
// leak into the views built after it from the same Prepared.
static void TestPreparedReuseEqualsFreshBuild() {
    struct Step {
        int tab, row, first, entry;  // entry < 0: not opened
    };
    const Step steps[] = {
        {0, 0, 0, -1}, {1, 0, 0, -1},  {0, 3, 0, -1}, {0, 1, 0, 0},  {0, 2, 0, 5},   {0, 0, 0, 0},
        {0, 40, 10, -1}, {1, 0, 0, -1}, {0, 1, 0, 63}, {0, 0, 0, 2}, {0, 4, 0, -1},  {0, 0, 0, -1},
    };
    for (const char* name : {"big", "stadium"}) {
        const std::filesystem::path dir = GoldenDir();
        const std::string want = ReadBytes(dir / (std::string(name) + ".view.txt"));
        const std::string lang = Header(want, "LANG");
        const menu_model::Model model = menu_model::Parse(ReadBytes(dir / (std::string(name) + ".menu.txt")));
        const menu_model::Prepared prepared = menu_model::Prepare(model, lang);
        int opened = 0;
        for (int round = 0; round < 2; ++round) {
            for (const Step& st : steps) {
                menu_model::Nav nav;
                nav.tab = st.tab;
                nav.row = st.row;
                nav.first_visible = st.first;
                nav.in_entry = st.entry >= 0;
                nav.entry = st.entry >= 0 ? st.entry : 0;
                for (const bool windowed : {true, false}) {
                    const menu_model::View reused = menu_model::BuildFrom(prepared, nav, windowed);
                    const menu_model::View fresh = menu_model::BuildFrom(menu_model::Prepare(model, lang), nav, windowed);
                    if (!SameView(reused, fresh)) std::printf("prepared reuse %s differs (tab %d entry %d)\n", name, st.tab, st.entry);
                    CHECK(SameView(reused, fresh));
                    if (windowed) CHECK(SameView(reused, menu_model::Build(model, nav, lang)));
                    if (reused.in_entry) ++opened;
                }
            }
        }
        CHECK(opened >= 4);  // entries really were opened (stadium has 3 entries, big has 64)
    }
}

static void TestRichViewNoData() {
    FakeFiles f;
    bridge::MenuState s;
    bridge::RichState r;
    r.renderer_ready = true;
    f.files[kMenuTxt] = ReadBytes(GoldenDir() / "nodata.menu.txt");
    CHECK(!f.files[kMenuTxt].empty());
    Ask(f, s, "OPEN");
    CHECK(AskRich(f, s, r, "RICH|open|rich-1|UI_UP=38|UI_DOWN=40|ADVANCE=13|BACK=27|L2=100|R2=101|LANG=spa") ==
          "RICH|on");
    const std::string spa = rich_tokens::Render("{{no_data}}", "spa");
    const std::string eng = rich_tokens::Render("{{no_data}}", "eng");
    CHECK(!spa.empty() && !eng.empty() && spa != eng);
    CHECK(r.view.notice == spa);
    CHECK(r.view.rows.empty() && r.view.tabs.empty() && r.view.total_rows == 0 && r.view.first_visible == 0);
    const unsigned long long version = r.view.version;
    CHECK(AskRich(f, s, r, "KEY|40") == "OK");
    CHECK(AskRich(f, s, r, "KEY|38") == "OK");
    CHECK(AskRich(f, s, r, "KEY|13") == "OK");
    CHECK(AskRich(f, s, r, "KEY|100") == "OK");
    CHECK(AskRich(f, s, r, "KEY|101") == "OK");
    CHECK(AskRich(f, s, r, "KEY|37") == "OK");
    CHECK(r.open && r.view.notice == spa && r.view.rows.empty() && r.view.version == version);
    CHECK(AskRich(f, s, r, "KEY|27") == "EXIT");
    CHECK(!r.open);
    // the notice follows the language of the open
    CHECK(AskRich(f, s, r, "RICH|open|rich-1|UI_UP=38|BACK=27|LANG=eng") == "RICH|on");
    CHECK(r.view.notice == eng && r.view.rows.empty());
    CHECK(AskRich(f, s, r, "KEY|27") == "EXIT");
}

// --- the editing session (menu_session.h) ---------------------------------------------------------------------

namespace {

using menu_session::Effect;
using menu_session::Session;

menu_model::Saved SavedAt(long long seq) {
    menu_model::Saved saved;
    saved.seq = seq;
    return saved;
}

// a session on a whole menu.txt, with its catalog as the bridge reads it
Session OpenSession(const std::string& menu_file, const std::string& lang, const menu_model::Saved& saved) {
    FakeFiles f;
    bridge::MenuState s;
    f.files[kMenuTxt] = menu_file;
    Ask(f, s, "OPEN");
    return Session(menu_model::Parse(menu_file), lang, saved, s.stadiums, s.groups);
}

const menu_model::ViewRow* Highlighted(const Session& s) {
    for (const menu_model::ViewRow& r : s.view().rows) {
        if (r.selected) return &r;
    }
    return nullptr;
}

std::string RowLine(Session& s, const std::string& name) {
    if (!s.Select(name)) return "no row " + name;
    const menu_model::ViewRow r = *Highlighted(s);
    std::string line = "ROW";
    for (const std::string& field : {r.name, r.label, r.value, r.desc, r.image})
        line += "|" + menu_model::detail::Escape(field);
    return line;
}

// "+ Agregar" and the stadium of that name in the picker
bool AddStadium(Session& s, const std::string& row, const std::string& stadium) {
    if (!s.Select(row + "ADD") || s.Advance() != Effect::Selected) return false;
    for (int k = 0; s.Select(row + "PICK" + std::to_string(k)); ++k) {
        if (Highlighted(s)->desc.find("\n" + stadium + "\n") == std::string::npos) continue;
        return s.Advance() == Effect::Selected && s.view().in_entry;
    }
    return false;
}

std::string RunScript(Session& s, const std::string& script, menu_model::Saved& saved) {
    std::istringstream lines(script);
    std::string out;
    for (std::string line; std::getline(lines, line);) {
        const std::vector<std::string> p = menu_model::detail::Split(line, '|');
        bool ok = true;
        if (line[0] == '#') {
        } else if (p[0] == "TAB") {
            while (ok && s.view().current_tab != std::atoi(p[1].c_str())) ok = s.Tabs(1) == Effect::Changed;
        } else if (p[0] == "SET") {
            ok = s.Select(p[1]) && s.SetValue(std::atoi(p[2].c_str()));
        } else if (p[0] == "OPEN") {
            ok = s.Select("STADIUMENTRY" + p[1]) && s.Advance() == Effect::Selected && s.view().selected_row == 1;
        } else if (p[0] == "ADD") {
            ok = AddStadium(s, "STADIUM", p[1]);
        } else if (p[0] == "SAVE") {
            ok = s.Select("STADIUMSAVE") && s.Advance() == Effect::Selected && !s.view().in_entry;
        } else if (p[0] == "REMOVE") {
            ok = s.Select("STADIUMDEL") && s.Advance() == Effect::Selected && !s.view().in_entry;
        } else if (p[0] == "BACK") {
            ok = s.Back() == Effect::Cancelled;
        } else if (p[0] == "ROW") {
            line = RowLine(s, p[1]);
        } else {
            const std::string record = s.TakeRecord(saved);
            line = "RECORD=" + record;
        }
        out += (ok ? line : "FAILED " + line) + "\n";
    }
    return out;
}

// five stadiums of two countries, no other data
const char* const kPickMenu =
    "SOURCE=S\nSTAMP=T\nSTYLE=rich\nTABS=STADIUM\nROWS_STADIUM=STADIUM|STADIUMPOLICE\nLIST_STADIUM=STADIUM\n"
    "STADIUM_LIST=Camp Nou\nSTADIUMPOLICE=1|2|3\nPARENT_STADIUMPOLICE=STADIUM\nFLAGS=ARG:ar|ESP:es\n"
    "STADIUMPICK_NONE=None\x1d"
    "G\t*\tAll\t5\nG\tARG\tArgentina\t2\nG\tESP\tSpain\t3\n"
    "S\tARG - A\tAlberto J Armando\tARG\tA\talberto j armando boca argentina\ta.dds\n"
    "S\tARG - M\tMonumental\tARG\tM\tmonumental river argentina\t\n"
    "S\tESP - B\tBalaidos\tESP\tB\tbalaidos espana spain\tb.dds\n"
    "S\tESP - C\tCamp Nou\tESP\tC\tcamp nou espana spain\tc.dds\n"
    "S\tESP - R\tRiazor\tESP\tR\triazor espana spain\tr.dds";

}  // namespace

static void TestEditGolden() {
    const std::filesystem::path dir = GoldenDir();
    int cases = 0;
    for (const auto& item : std::filesystem::directory_iterator(dir)) {
        const std::string file = item.path().filename().string();
        const std::string suffix = ".edit.txt";
        if (file.size() <= suffix.size() || file.compare(file.size() - suffix.size(), suffix.size(), suffix) != 0)
            continue;
        const std::string want = ReadBytes(item.path());
        menu_model::Saved saved = SavedAt(std::atoi(Header(want, "SEQ").c_str()));
        Session s = OpenSession(ReadBytes(dir / (Header(want, "MENU") + ".menu.txt")), Header(want, "LANG"), saved);
        const std::string got = RunScript(s, want, saved);
        ++cases;
        if (got != want) {
            std::istringstream a(got), b(want);
            for (std::string la, lb; std::getline(a, la) && std::getline(b, lb);) {
                if (la == lb) continue;
                std::printf("edit %s:\n  got:  %s\n  want: %s\n", file.c_str(), la.c_str(), lb.c_str());
                break;
            }
        }
        CHECK(got == want);
    }
    CHECK(cases >= 14);
}

namespace {

const std::string kEditOpen = std::string(kNavOpen) + "|L2=100|R2=101|L1=102|R1=103|SEQ=";  // FIFA's L2 / R2 = LB / RB: the tabs

// the menu of `text` opened for editing, the host's last record `seq`, and on screen
struct RichMenu {
    FakeFiles f;
    bridge::MenuState s;
    bridge::RichState r;
    explicit RichMenu(const std::string& text) {
        r.renderer_ready = true;
        f.files[kMenuTxt] = text;
    }
    std::string Open(const std::string& seq, unsigned long long now = 0) {
        Ask(f, s, "OPEN");
        const std::string answer = AskRich(f, s, r, kEditOpen + seq, now);
        AskRich(f, s, r, "RICH|tick", now);
        return answer;
    }
    std::string Key(int code, unsigned long long now = 0) {
        return AskRich(f, s, r, "KEY|" + std::to_string(code), now);
    }
    size_t Records() { return f.List(kOut).size(); }
};

}  // namespace

static void TestRichToggleAndSound() {
    RichMenu m(kNavMenu);
    CHECK(m.Open("0") == "RICH|on" && m.r.session);
    int version = m.r.view_version;
    CHECK(m.Key(39) == "SND|TOGGLE_UPDATE" && m.r.view_version != version && m.r.view.rows[0].value == "Tour");
    CHECK(m.Key(37) == "SND|TOGGLE_UPDATE" && m.r.view.rows[0].value == "Home");
    CHECK(m.Key(40) == "SND|IMMEDIATE_MOVE_CURSOR" && m.r.row == 1);
    version = m.r.view_version;
    CHECK(m.Key(39) == "OK" && m.Key(1538) == "OK" && m.r.view_version == version);
    CHECK(m.Key(13) == "SND|PRIMARY_SELECT" && m.r.view.rows[0].name == "STADIUMGROUP");
    CHECK(m.Key(27) == "SND|CANCEL");
    CHECK(m.Key(101) == "SND|TOGGLE_UPDATE" && m.r.view.current_tab == 1);
}

static void TestRichPageKeys() {
    RichMenu m(ManyRowsMenu(64));
    m.Open("0");
    CHECK(m.Key(103) == "SND|IMMEDIATE_MOVE_CURSOR" && m.r.row == 12);
    CHECK(m.Key(102) == "SND|IMMEDIATE_MOVE_CURSOR" && m.r.row == 0);
    CHECK(m.Key(102) == "OK");
}

static void TestRichExitWritesTheRecord() {
    RichMenu m(kNavMenu);
    m.Open("0");
    CHECK(m.Key(27) == "EXIT|0" && !m.r.open && m.Records() == 0 && m.r.log.empty());  // nothing changed
    m.Open("0");
    m.Key(101);
    m.Key(39);
    CHECK(m.Key(27) == "EXIT|1" && !m.r.open);
    CHECK(m.f.files[kOut + L"\\00000001.txt"] == "CGFS16OUT|v1|1|LANG=0:eng|SCOREBOARD=0:Default|END");
    CHECK(m.r.log.find("[Rich] saved #1 (") == 0 && m.r.log.find("-> OK|1") != std::string::npos && m.r.saved.seq == 1 && m.r.saved.save_seq == 1);
    // the app has not applied it (no ACK): the player's choice is still shown; leaving through the host saves too
    m.Open("1");
    m.Key(101);
    CHECK(m.r.view.rows[0].value == "Default");
    m.Key(39);
    CHECK(AskRich(m.f, m.s, m.r, "RICH|exit") == "EXIT|2" && m.Records() == 2);
    CHECK(AskRich(m.f, m.s, m.r, "RICH|exit") == "OFF" && m.Records() == 2);
}

static void TestRichExitWriteFails() {
    RichMenu m(kNavMenu);
    m.f.fail_write = true;
    m.Open("4");
    m.Key(101);
    m.Key(39);
    CHECK(m.Key(27) == "EXIT|5" && !m.r.open);  // never trapped
    CHECK(m.r.log.find("ERR|write") != std::string::npos && m.r.saved.save_seq == 0 && m.r.saved.rows.empty());
    m.f.fail_write = false;
    m.Open("5");
    m.Key(101);
    CHECK(m.r.view.rows[0].value == "LaLiga");  // the app's again: nothing was saved
}

static void TestRichTypingSwallowsKeys() {
    RichMenu m(kPickMenu);
    m.Open("0");
    m.Key(13);  // the picker
    m.Key(38);  // Buscar
    CHECK(!bridge::RichWantsTyping(m.r, 0));
    CHECK(m.Key(13) == "SND|PRIMARY_SELECT" && bridge::RichWantsTyping(m.r, 0));
    const int version = m.r.view_version;
    bridge::RichTyped(m.r, {bridge::TypedKey::Char, "r"}, 1000);
    CHECK(m.r.view_version != version && m.r.view.rows[1].value == "r");
    CHECK(m.Key(13, 1050) == "OK" && m.Key(27, 1050) == "OK" && m.r.session->typing());
    bridge::RichTyped(m.r, {bridge::TypedKey::Erase, ""}, 1100);
    CHECK(m.r.session->query().empty());
    CHECK(m.Key(27, 1300) == "SND|CANCEL" && !m.r.session->typing() && m.r.open);
    m.Key(13, 1300);
    bridge::RichTyped(m.r, {bridge::TypedKey::Done, ""}, 2000);
    CHECK(!m.r.session->typing());
    bridge::RichTyped(m.r, {bridge::TypedKey::Char, "x"}, 2001);  // late: the field is closed
    CHECK(m.r.session->query().empty());
}

static void TestRichWantsTyping() {
    const auto typing = [](RichMenu& m) {
        m.r.last_frame_ms = 1000;
        m.Open("0", 1000);
        m.Key(13, 1000);
        m.Key(38, 1000);
        m.Key(13, 1000);
        return bridge::RichWantsTyping(m.r, 1000);
    };
    RichMenu m(kPickMenu);
    CHECK(typing(m));
    CHECK(!bridge::RichWantsTyping(m.r, 1000 + bridge::kRichTickTimeoutMs + 1));  // the host went away
    m.r.last_frame_ms = 1000;
    CHECK(!bridge::RichWantsTyping(m.r, 1000 + bridge::kRichFrameTimeoutMs + 1));  // nothing is drawn
    AskRich(m.f, m.s, m.r, "RICH|close", 1000);
    CHECK(!bridge::RichWantsTyping(m.r, 1000));
    CHECK(typing(m));
    AskRich(m.f, m.s, m.r, "RICH|exit", 1000);
    CHECK(!bridge::RichWantsTyping(m.r, 1000));
    CHECK(typing(m));
    m.r.failed = true;
    CHECK(!bridge::RichWantsTyping(m.r, 1000));
}

static void TestRichSeqShared() {
    RichMenu m(kNavMenu);
    m.r.saved.seq = 5;
    m.Open("7");
    m.Key(101);
    m.Key(39);
    CHECK(m.Key(27) == "EXIT|8");
    m.Open("3");  // a host that lost count
    m.Key(101);
    m.Key(39);
    CHECK(m.Key(27) == "EXIT|9");
}

static void TestRichReadOnlyWithoutSeq() {
    RichMenu m(kNavMenu);
    Ask(m.f, m.s, "OPEN");
    CHECK(AskRich(m.f, m.s, m.r, kNavOpen) == "RICH|on" && !m.r.session);
    CHECK(m.Key(39) == "OK" && m.Key(27) == "EXIT" && m.Records() == 0);
}

static void TestRichCloseDropsChanges() {
    RichMenu m(kNavMenu);
    m.Open("0");
    m.Key(101);
    m.Key(39);
    CHECK(AskRich(m.f, m.s, m.r, "RICH|close") == "OK" && m.Records() == 0 && !m.r.session);
    CHECK(m.r.log == "[Rich] changes dropped: closed by the host");
}

static void TestTypingTakes() {
    using rich_typing::Takes;
    for (unsigned vk : {0x08u, 0x0Du, 0x1Bu, 0x20u, 0x41u, 0x5Au, 0x30u, 0x39u, 0x60u, 0xBDu, 0xC0u, 0xDEu})
        CHECK(Takes(vk, false, false, false));
    for (unsigned vk : {0x25u, 0x26u, 0x27u, 0x28u, 0x09u, 0x70u, 0x7Bu, 0x10u, 0x11u, 0x5Bu, 0x2Cu})
        CHECK(!Takes(vk, false, false, false));  // arrows, Tab, F1, F12, modifiers, Print Screen
    CHECK(!Takes('C', true, false, false) && !Takes('F', false, true, false) && !Takes('D', false, false, true));
    CHECK(Takes('2', true, true, false));  // AltGr
    CHECK(!Takes(0x0D, false, true, false) && !Takes(0x1B, true, true, false));  // Alt+Enter is FIFA's / Windows'
}

static void TestTypingPoller() {
    rich_typing::KeyPoller k;
    const auto step = [&](unsigned vk, bool down, bool tapped, bool takes, unsigned long long now) {
        const bool typed = k.Step(vk, down, tapped, takes, now);
        k.EndPass();
        return typed;
    };
    k.Reset();
    CHECK(!step(0x0D, true, true, true, 0) && !step(0x0D, true, true, true, 2000));  // the Enter that opened the field
    CHECK(!step(0x0D, false, false, true, 2010) && step(0x0D, true, true, true, 2020));
    CHECK(step('A', true, true, true, 3000) && !step('A', true, true, true, 3400));
    CHECK(step('A', true, true, true, 3450) && !step('A', true, true, true, 3480) && step('A', true, true, true, 3490));
    CHECK(!step('A', false, true, true, 3500));   // the released key's own flag is no new press
    CHECK(!step('A', false, false, true, 3510));
    CHECK(step('B', false, true, true, 3520));    // a tap between two looks
    CHECK(!step('V', true, true, false, 4000) && !step('V', true, true, true, 5000));  // Ctrl+V, Ctrl released first
    CHECK(!step('V', false, false, true, 5010));
    k.Reset();
    CHECK(!step('B', false, true, true, 6000));   // pressed before the field opened
}

static void TestKeyBlock() {
    for (unsigned dik : {0x21u, 0x1Eu, 0x27u, 0x39u, 0x01u, 0x1Cu, 0x0Eu, 0x0Bu}) CHECK(rich_keyblock::TextScan(dik));  // F A ; space Esc Enter Back 0
    for (unsigned dik : {0xC8u, 0xD0u, 0xCBu, 0xCDu, 0x58u, 0x3Bu, 0x0Fu, 0x2Au, 0x1Du, 0x38u})
        CHECK(!rich_keyblock::TextScan(dik));  // arrows, F12, F1, Tab, Shift, Ctrl, Alt
    rich_keyblock::DownFilter k;
    CHECK(!k.Drop(0x1C, true, false) && !k.Drop(0x1C, false, true));  // FIFA saw the press: the release too
    CHECK(k.Drop(0x21, true, true) && k.Drop(0x21, true, true) && k.Drop(0x21, false, false));  // neither
    CHECK(!k.Drop(0x21, false, false));
}

static void TestStadiumTable() {
    Session s = OpenSession(kPickMenu, "eng", SavedAt(0));
    s.Select("STADIUMADD");
    s.Advance();
    s.Move(1);
    s.Advance();  // Camp Nou or another: a new entry
    const std::string name = s.view().rows[0].value;
    s.Select("STADIUMSAVE");
    s.Advance();
    const menu_model::View& v = s.view();
    int entries = 0;
    for (const menu_model::ViewRow& row : v.rows) {
        if (row.entry < 0) continue;
        CHECK(row.entry == entries++);
        CHECK(row.icon.empty() || row.label.find(" - ") == std::string::npos);
    }
    CHECK(entries > 0 && !v.rows.back().icon.empty());
    const std::string d = rich_rml::BuildDocument(v, rich_theme::Default(), 2560, 1361);
    const size_t sep = d.find("<div class=\"sep\">"), head = d.find("<div class=\"row head\">");
    CHECK(sep != std::string::npos && head > sep && d.find("<div class=\"row head\">", head + 1) == std::string::npos);
    CHECK(d.find("<div class=\"num\">1</div><div class=\"name\">") > head);
    s.Advance();  // an opened entry is no table
    CHECK(rich_rml::BuildDocument(s.view(), rich_theme::Default(), 2560, 1361).find("class=\"num\"") == std::string::npos);
}

static void TestRichMouse() {
    using bridge::MouseInput;
    FakeFiles f;
    bridge::MenuState st;
    f.files[kMenuTxt] = kPickMenu;
    Ask(f, st, "OPEN");
    bridge::RichState rich;
    rich.open = rich.shown = rich.renderer_ready = true;
    rich.last_tick_ms = rich.last_frame_ms = 1000;
    rich.session = std::make_unique<Session>(menu_model::Parse(kPickMenu), "eng", SavedAt(0), st.stadiums, st.groups);
    bridge::rich_detail::Publish(rich);
    const auto mouse = [&rich](MouseInput::Target t, int i, bool click) {
        MouseInput in;
        in.target = t;
        in.index = i;
        in.view_version = rich.view_version;
        in.moved = !click;
        in.click = click;
        bridge::RichMouse(rich, in, 1000);
    };
    const auto rowOf = [&rich](const char* name) {
        for (size_t i = 0; i < rich.view.rows.size(); ++i)
            if (rich.view.rows[i].name == name) return static_cast<int>(i);
        return -1;
    };
    const auto wheel = [&rich](int n) {
        MouseInput in;
        in.wheel = n;
        bridge::RichMouse(rich, in, 1000);
    };
    // moving highlights, a still or late mouse does not
    const int add = rowOf("STADIUMADD");
    CHECK(add >= 0);
    const int other = add == 0 ? 1 : 0;
    mouse(MouseInput::Row, other, false);
    CHECK(rich.view.selected_row == other);
    MouseInput late;
    late.target = MouseInput::Row;
    late.index = add;
    late.view_version = rich.view_version - 1;
    late.moved = late.click = true;
    bridge::RichMouse(rich, late, 1000);
    CHECK(rich.view.selected_row == other);

    // a click opens the picker; the wheel walks it; the country's arrows and its name
    mouse(MouseInput::Row, add, true);
    CHECK(rich.view.rows.size() > 2 && rich.view.rows[0].arrows);
    const int all = rich.view.total_rows;
    wheel(20);
    CHECK(rich.view.selected_row == 0);
    wheel(-1);
    CHECK(rich.view.selected_row == 1);
    mouse(MouseInput::Next, 0, true);
    CHECK(rich.view.selected_row == 0 && rich.view.total_rows < all);
    mouse(MouseInput::Prev, 0, true);
    CHECK(rich.view.total_rows == all);
    mouse(MouseInput::Row, 0, true);
    CHECK(rich.view.columns > 0);
    mouse(MouseInput::Row, 1, true);  // a country of the grid
    CHECK(rich.view.columns == 0 && rich.view.total_rows < all);
    mouse(MouseInput::Prev, 0, true);

    // the search: keys by mouse, rows wait until a click closes it
    mouse(MouseInput::Row, 1, true);
    CHECK(rich.view.typing && rich.view.osk_visible);
    mouse(MouseInput::Row, 0, false);
    CHECK(rich.view.typing && rich.view.selected_row == 1);
    mouse(MouseInput::Key, 3, false);
    CHECK(rich.view.osk_focus == 3);
    mouse(MouseInput::Key, 1, true);
    CHECK(rich.session->query().size() == 1);
    mouse(MouseInput::None, 0, true);
    CHECK(!rich.view.typing);

    rich.session->Back();
    bridge::rich_detail::Publish(rich);
    CHECK(rowOf("STADIUMADD") >= 0);

    // nothing on a panel that is not drawn
    const int version = rich.view_version;
    rich.shown = false;
    mouse(MouseInput::Row, add, true);
    CHECK(rich.view_version == version);

    // tabs
    Session tabs = Session(menu_model::Parse(ReadBytes(GoldenDir() / "big.menu.txt")), "eng", SavedAt(0), {}, {});
    CHECK(tabs.TabTo(1) == menu_session::Effect::Changed && tabs.view().current_tab == 1);
    CHECK(tabs.TabTo(1) == menu_session::Effect::None && tabs.TabTo(9) == menu_session::Effect::None);
}

// the hints: button pictures for a controller, arrows for the keyboard and the mouse
static void TestRichDevice() {
    RichMenu m(kNavMenu);
    m.Open("0");
    const auto doc = [&m] { return rich_rml::BuildDocument(m.r.view, rich_theme::Default(), 1920, 1080); };
    const auto key = [&m](const char* request, bool keyboard, bool mouse) { bridge::RichKeyDevice(m.r, request, keyboard, mouse); };
    CHECK(doc().find("src=\"button/lb\"") != std::string::npos && doc().find("src=\"button/rb\"") != std::string::npos);
    int version = m.r.view_version;
    key("KEY|39", true, false);  // the arrow key
    CHECK(!m.r.view.pad && m.r.view_version == version + 1);
    CHECK(doc().find("button/") == std::string::npos && Count(doc(), "class=\"arrow\"") == 2);
    key("KEY|1040", false, false);  // a release, 501: say nothing
    key("KEY|501", false, false);
    key("RICH|tick", false, false);
    key("KEY|103", false, true);  // R1 (RT) clicked in FIFA's legend
    CHECK(!m.r.view.pad && m.r.view_version == version + 1);
    key("KEY|103", false, false);  // R1 (RT) on the controller
    CHECK(m.r.view.pad && m.r.view_version == version + 2);
    m.Key(40);
    CHECK(m.r.view.pad);
    bridge::RichDevice(m.r, false);  // the mouse moved
    m.Key(40);
    CHECK(!m.r.view.pad);
    AskRich(m.f, m.s, m.r, "RICH|close");
    version = m.r.view_version;
    key("KEY|40", false, false);
    CHECK(!m.r.pad && m.r.view_version == version);  // closed
    m.Open("0");
    CHECK(!m.r.view.pad);  // kept for the next open
}

static void TestRichThemed() {
    RichMenu m(kNavMenu);
    const auto ask = [&m] { return AskRich(m.f, m.s, m.r, "RICH|themed"); };
    CHECK(ask() == "RICH|no");
    m.Open("0");
    CHECK(ask() == "RICH|no");
    m.r.themed = m.r.theme_known = true;  // (the renderer, once settled)
    CHECK(ask() == "RICH|yes");
    m.Open("0");
    CHECK(ask() == "RICH|yes");  // its colours are kept: FIFA's panel can go at once
}

// where FIFA draws its native menu (prueba 24's screenshot, 2560x1361: 1280x720 units, centred)
static void TestPanelRectIsTheNativeMenus() {
    const auto is = [](int w, int h, int l, int t, int r, int b) {
        const rich_rml::Rect p = rich_rml::PanelRect(w, h);
        return p.left == l && p.top == t && p.right == r && p.bottom == b;
    };
    CHECK(is(1280, 720, 145, 91, 1135, 606));
    CHECK(is(2560, 1440, 290, 182, 2270, 1212));
    CHECK(is(1920, 1080, 217, 136, 1703, 909));
    CHECK(is(1280, 1024, 145, 243, 1135, 758));  // bars above and below
    const rich_rml::Rect wide = rich_rml::PanelRect(2560, 1361);
    CHECK(std::abs(wide.left - 344) <= 1 && std::abs(wide.right - 2216) <= 1 && std::abs(wide.top - 172) <= 1);
}

static void TestRichHoldRepeats() {
    RichMenu m(ManyRowsMenu(64));
    m.r.last_frame_ms = 1000;
    m.Open("0", 1000);
    CHECK(m.Key(40, 1000) == "SND|IMMEDIATE_MOVE_CURSOR" && m.r.row == 1);
    bridge::RichRepeat(m.r, true, 1000 + bridge::kRichRepeatDelayMs - 1);
    CHECK(m.r.row == 1);
    CHECK(m.Key(40, 1200) == "SND|IMMEDIATE_MOVE_CURSOR" && m.r.row == 2);  // FIFA's slow repeat, until ours starts
    const int version = m.r.view_version;
    for (int i = 0; i < 10; ++i)
        bridge::RichRepeat(m.r, true, 1000 + bridge::kRichRepeatDelayMs + i * bridge::kRichRepeatMs);
    CHECK(m.r.row == 12 && m.r.view_version == version + 10);
    CHECK(m.Key(40, 1800) == "SND|IMMEDIATE_MOVE_CURSOR" && m.r.row == 12);
    CHECK(m.Key(1040, 1800) == "OK");  // FIFA's release codes do not matter: the device does
    bridge::RichRepeat(m.r, false, 1810);
    bridge::RichRepeat(m.r, true, 2900);
    CHECK(m.r.row == 12 && m.r.hold == bridge::Hold::None);
    m.Key(40, 2900);
    m.Key(27, 2910);  // left the menu with it held
    bridge::RichRepeat(m.r, true, 2950 + bridge::kRichRepeatDelayMs);
    CHECK(m.r.hold == bridge::Hold::None);
}

static void TestCountryGrid() {
    std::vector<menu_session::Group> groups;
    for (int i = 0; i < 80; ++i) groups.push_back({"G" + std::to_string(i), "Country " + std::to_string(i), "1"});
    FakeFiles f;
    bridge::MenuState st;
    f.files[kMenuTxt] = kPickMenu;
    Ask(f, st, "OPEN");
    Session s(menu_model::Parse(kPickMenu), "eng", SavedAt(0), st.stadiums, groups);
    s.Advance();
    s.Move(-2);
    CHECK(s.view().columns == 0);
    s.Advance();
    CHECK(s.view().columns == 6 && s.view().rows.size() == 72 && s.view().total_rows == 80);
    CHECK(s.Toggle(-1) == Effect::None && s.Toggle(1) == Effect::Moved && s.view().selected_row == 1);
    CHECK(s.Move(1) == Effect::Moved && s.view().selected_row == 7);
    CHECK(s.Move(12) == Effect::Moved && s.view().selected_row == 79 && s.view().first_visible == 12);  // short last line
    CHECK(s.view().rows.size() == 68 && s.Move(1) == Effect::None && s.Toggle(1) == Effect::None);
    const rich_theme::Theme theme = rich_theme::Default();
    const std::string d = rich_rml::BuildDocument(s.view(), theme, 2560, 1361);
    CHECK(d.find("<div id=\"grid\">") != std::string::npos && d.find("<div id=\"imagebox\">") == std::string::npos);
    CHECK(d.find("<div class=\"cell selected\"") != std::string::npos && d.find("Country 79 (1)</div>") != std::string::npos);
    CHECK(s.Advance() == Effect::Selected && s.view().columns == 0 && s.view().rows[0].value == "Country 79 (1)");
}

static void TestRichStallKeepsChanges() {
    RichMenu m(kNavMenu);
    const auto tick = [&](unsigned long long now) { return AskRich(m.f, m.s, m.r, "RICH|tick", now); };
    m.r.last_frame_ms = 1000;
    m.Open("0", 1000);
    m.Key(101, 1000);
    m.Key(39, 1000);
    CHECK(tick(1000 + bridge::kRichFrameTimeoutMs + 200) == "OK" && m.r.session->changed());  // a hitch
    CHECK(tick(1000 + bridge::kRichHitchMs + 1) == "OFF" && !m.r.session);
    m.r.last_frame_ms = 9000;
    m.Open("0", 9000);
    CHECK(tick(9000 + bridge::kRichHitchMs + 1) == "OFF");
}

// The app's lock (APP=, held while Server 16 runs) is gone: a notice instead of the menu, native or Rich.
static void TestServerOffShowsOnlyANotice() {
    const std::string text = std::string("APP=Local\\S16\nLANG=spa\n") + kNavMenu;
    const std::string spa = rich_tokens::Render("{{bridge_off}}", "spa");
    const std::string open = kEditOpen + "0|LANG=spa";
    RichMenu m(text);
    m.f.running = "Local\\S16";
    Ask(m.f, m.s, "OPEN");
    CHECK(AskRich(m.f, m.s, m.r, open, 0) == "RICH|on" && m.r.session && m.r.view.notice.empty());
    // it closes while the menu is open: no more rows, what was changed is not saved
    CHECK(m.Key(39) == "SND|TOGGLE_UPDATE");
    CHECK(AskRich(m.f, m.s, m.r, "RICH|tick", 500) == "OK" && m.r.session);
    m.r.last_frame_ms = 1000;  // still drawing
    m.f.running.clear();
    const int version = m.r.view_version;
    CHECK(AskRich(m.f, m.s, m.r, "RICH|tick", 1000) == "OK");
    CHECK(m.r.open && !m.r.session && m.r.view_version != version && m.r.view.notice == spa && m.r.view.rows.empty());
    CHECK(m.Key(40, 1000) == "OK" && m.Key(13, 1000) == "OK" && m.Key(39, 1000) == "OK" && m.r.view.notice == spa);
    CHECK(AskRich(m.f, m.s, m.r, "RICH|filters", 1000) == "RICH|no");
    CHECK(m.Key(27, 1000) == "EXIT" && !m.r.open && m.Records() == 0);
    m.r.last_frame_ms = 2000;  // still drawing
    // opened without it: the data the native menu gets is the notice too, and nothing of the app's
    CHECK(Ask(m.f, m.s, "OPEN") == "OK|menu-2|1");
    const std::string data = Ask(m.f, m.s, "DATA|0");
    CHECK(data.find("DESC_NOTICE={{bridge_off}}") != std::string::npos && data.find("LANG=spa") != std::string::npos);
    CHECK(data.find("STADIUM") == std::string::npos && m.s.stadiums.empty() && m.s.groups.empty());
    CHECK(AskRich(m.f, m.s, m.r, open, 2000) == "RICH|on");
    CHECK(!m.r.session && m.r.view.notice == spa && m.r.view.rows.empty());
    CHECK(m.r.view.server_off);
    CHECK(m.Key(27, 2000) == "EXIT" && m.Records() == 0);
    m.r.last_frame_ms = 3000;  // still drawing
    // back on: the menu again
    m.f.running = "Local\\S16";
    Ask(m.f, m.s, "OPEN");
    CHECK(AskRich(m.f, m.s, m.r, open, 3000) == "RICH|on" && m.r.session && m.r.view.notice.empty());
    CHECK(!m.r.view.server_off);
    // an app that does not name its lock cannot be checked: never blocked
    RichMenu old(kNavMenu);
    CHECK(old.Open("0") == "RICH|on" && old.r.session);
}

// Movies: FIFA's own player shows them where the picture goes; the panel leaves it a hole once it plays.
static void TestRichMovieVideo() {
    const std::string A = "data\\ui\\cgfs16\\mov\\a.vp8", B = "data\\ui\\cgfs16\\mov\\b.vp8";
    RichMenu m("TABS=MOVIES|T\nROWS_MOVIES=MOVIES\nROWS_T=T\nT=x\nMOVIES=None|Pack A|Pack B\nVID_MOVIES=|" + A + "|" + B +
               "\nIMG_MOVIES=|a.dds|b.dds");
    const auto ask = [&m](const std::string& playing, unsigned long long now) {
        m.r.last_frame_ms = now;
        return AskRich(m.f, m.s, m.r, "RICH|video|" + playing, now);
    };
    const auto doc = [&m] { return rich_rml::BuildDocument(m.r.view, rich_theme::Default(), 1280, 720); };
    CHECK(ask("", 0) == "RICH|video");  // not open
    m.Open("0");
    CHECK(ask("", 10) == "RICH|video");  // "None"
    CHECK(m.Key(39, 20) == "SND|TOGGLE_UPDATE");
    CHECK(ask("", 100) == "RICH|wait");  // only once the selection stays
    CHECK(m.Key(39, 200) == "SND|TOGGLE_UPDATE");
    CHECK(ask("", 350) == "RICH|wait" && ask("", 600) == "RICH|wait");
    const std::string play = "RICH|video|805|147|323|183|";
    CHECK(ask("", 650) == play + B + "|b.dds");
    CHECK(ask(B, 700) == play + B + "|b.dds" && !m.r.view.video);  // it plays: the still for its first moments
    CHECK(doc().find("src=\"b.dds\"") != std::string::npos && doc().find("class=\"fill\"") == std::string::npos);
    const int version = m.r.view_version;
    ask(B, 1399);
    CHECK(!m.r.view.video && m.r.view_version == version);
    ask(B, 1400);
    CHECK(m.r.view.video && m.r.view_version != version);
    CHECK(doc().find("src=\"b.dds\"") == std::string::npos && doc().find("class=\"fill\"") != std::string::npos);
    CHECK(m.Key(37, 1500) == "SND|TOGGLE_UPDATE" && !m.r.view.video);  // another one: the panel is whole at once
    CHECK(ask(B, 1510) == "RICH|wait" && ask(B, 1900) == play + A + "|a.dds");
    CHECK(m.Key(37, 2000) == "SND|TOGGLE_UPDATE" && ask(A, 2010) == "RICH|video" && !m.r.view.video);
    AskRich(m.f, m.s, m.r, "RICH|close", 2020);
    CHECK(ask("", 2030) == "RICH|video");
}

// The hole is where VideoUiRect puts the player, at any size; the fills around it leave nothing else open.
static void TestVideoHole() {
    const rich_rml::Rect ui = rich_rml::VideoUiRect();
    for (const auto& size : {std::pair<int, int>{1280, 720}, {1920, 1080}, {2560, 1361}, {3440, 1440}}) {
        const int w = size.first, h = size.second;
        const rich_rml::Rect p = rich_rml::PanelRect(w, h);
        const rich_rml::Frame f = rich_rml::MakeFrame(w, h);
        const rich_rml::Rect one = rich_rml::PanelRect(1280, 720);
        const double k = static_cast<double>(p.bottom - p.top) / (one.bottom - one.top);
        const double left = p.left + (ui.left - one.left) * k, top = p.top + (ui.top - one.top) * k;
        CHECK(left <= p.left + f.img_left + 2 && top <= p.top + f.rows_top + 2);
        CHECK(left + (ui.right - ui.left) * k >= p.left + f.img_left + 2 + f.img_w - 1.5 * k);
        CHECK(top + (ui.bottom - ui.top) * k >= p.top + f.rows_top + 2 + f.img_h - 1.5 * k);
    }
}

static void TestPanelTitleBar() {
    CHECK(rich_rml::TitleHeight(1280, 720) == 36);  // FIFA's own bar: 55-91
    RichMenu m(kNavMenu);
    m.Open("0");
    const std::string d = rich_rml::BuildDocument(m.r.view, rich_theme::Default(), 1280, 720);
    CHECK(d.find("<div id=\"title\">SERVER 16</div>") != std::string::npos && d.find("top: -36px") != std::string::npos);
}

static void TestThemeKeptUntilSample() {
    CHECK(!rich_theme::SampleNow(false, 1000, 1000) && !rich_theme::SampleNow(false, 1000, 1499));
    CHECK(rich_theme::SampleNow(false, 1000, 1500) && !rich_theme::SampleNow(true, 1000, 9000));
    rich_theme::Theme a = rich_theme::Default(), b = a;
    b.panel.r = static_cast<unsigned char>(b.panel.r > 100 ? b.panel.r - 40 : b.panel.r + 40);
    CHECK(!rich_theme::Settled(a, a, 1) && rich_theme::Settled(a, a, 2));       // two equal samples in a row
    CHECK(!rich_theme::Settled(a, b, 2) && rich_theme::Settled(a, b, rich_theme::kSampleTries));  // still fading: no for ever
}

static void TestBuildDocumentEditing() {
    const auto count = [](const std::string& text, const std::string& what) {
        int n = 0;
        for (size_t at = text.find(what); at != std::string::npos; at = text.find(what, at + 1)) ++n;
        return n;
    };
    const rich_theme::Theme theme = rich_theme::Default();
    Session s = OpenSession(kPickMenu, "eng", SavedAt(0));
    CHECK(count(rich_rml::BuildDocument(s.view(), theme, 1920, 1080), "class=\"prev\"") == 0);  // "+ Agregar": no value
    s.Advance();
    s.Move(-2);
    const std::string list = rich_rml::BuildDocument(s.view(), theme, 1920, 1080);
    CHECK(list.find("<div class=\"value\"><span class=\"prev\">\xE2\x80\xB9</span>All (5)<span class=\"next\">\xE2\x80\xBA</span></div>") != std::string::npos);
    CHECK(count(list, "<img class=\"flag\" src=\"cgfs16/img/flag/") == 5);  // the stadiums, not "All"
    CHECK(count(list, "class=\"key") == 0);
    // a country's flag goes with its name, between the arrows, not before "Country"
    s.Toggle(1);
    const std::string country = rich_rml::BuildDocument(s.view(), theme, 1920, 1080);
    CHECK(country.find("\xE2\x80\xB9</span><img class=\"flag\" src=\"cgfs16/img/flag/ar.dds\"/>Argentina (2)<span class=\"next\">") != std::string::npos);
    CHECK(country.find("<div class=\"label\"><img") == std::string::npos);
    s.Toggle(-1);
    s.Move(1);
    s.Advance();
    const std::string osk = rich_rml::BuildDocument(s.view(), theme, 1920, 1080);
    CHECK(count(osk, "<div class=\"key") == menu_session::kOskKeys && count(osk, "class=\"key focus\"") == 1);
    s.Type("<b");
    const std::string typed = rich_rml::BuildDocument(s.view(), theme, 1920, 1080);
    CHECK(typed.find("<div class=\"value\">&lt;b|</div>") != std::string::npos && count(typed, "<div class=\"key") == 0);
    // the keys stay inside the panel
    s.Move(1);
    const int sizes[][2] = {{1280, 720}, {2560, 1440}, {2560, 1361}, {1024, 768}, {2560, 1080}, {3440, 1440}, {5120, 1440}};
    for (const auto& size : sizes) {
        const std::string d = rich_rml::BuildDocument(s.view(), theme, size[0], size[1]);
        const rich_rml::Rect p = rich_rml::PanelRect(size[0], size[1]);
        int left = 0, top = 0;
        const size_t last = d.rfind("<div class=\"key");
        left = std::atoi(d.c_str() + d.find("left: ", last) + 6);
        top = std::atoi(d.c_str() + d.find("top: ", last) + 5);
        const int key_h = std::atoi(d.c_str() + d.find("; height: ", d.find(".key {")) + 10);
        CHECK(key_h >= (p.bottom - p.top) / 30);  // readable, ultrawide included
        CHECK(left > 0 && left < p.right - p.left && top > 0 && top < (p.bottom - p.top) * 3 / 4);
    }
}

static void TestSessionToggleWraps() {
    Session s = OpenSession(std::string(kNavMenu), "eng", SavedAt(0));
    CHECK(s.view().rows.size() == 5 && s.view().rows[0].arrows && !s.view().rows[1].arrows && s.view().rows[2].arrows);
    CHECK(s.Toggle(-1) == Effect::Changed);  // Home -> Tour (wraps): its own list
    CHECK(s.view().rows.size() == 4 && s.view().rows[0].value == "Tour" && s.view().rows[3].label == "San Siro");
    CHECK(s.view().selected_row == 0);
    CHECK(s.Toggle(1) == Effect::Changed && s.view().rows.size() == 5);
    s.Move(1);
    const unsigned long long version = s.view().version;
    CHECK(s.Toggle(1) == Effect::None && s.view().version == version);  // "+ Agregar": one value
    s.Select("STADIUMENTRY1");
    s.Advance();
    s.Move(-1);
    CHECK(Highlighted(s)->value == "Wembley" && !Highlighted(s)->arrows && s.Toggle(1) == Effect::None);  // locked
}

static void TestSessionNoChangeNoRecord() {
    menu_model::Saved saved = SavedAt(3);
    Session s = OpenSession(std::string(kNavMenu), "eng", saved);
    CHECK(!s.changed() && s.TakeRecord(saved).empty() && saved.seq == 3 && saved.save_seq == 0);
    s.Tabs(1);
    s.Toggle(1);
    CHECK(s.changed());
    s.Toggle(1);
    CHECK(!s.changed() && s.TakeRecord(saved).empty() && saved.seq == 3);
}

static void TestSessionBehindKeepsChoice() {
    const std::string data = "SOURCE=S\nSTAMP=T\nTABS=T|U\nT=a|b|c\nT_SEL=0\nU=x|y\nU_SEL=0\nBEHIND= (late)\nACK=";
    menu_model::Saved saved = SavedAt(2);
    Session s = OpenSession(data + "2", "eng", saved);
    s.Toggle(-1);
    CHECK(s.TakeRecord(saved) == "CGFS16OUT|v1|3|LANG=0:eng|T=2:c|U=0:x|END");
    CHECK(saved.seq == 3 && saved.save_seq == 3);
    Session late = OpenSession(data + "2", "eng", saved);
    CHECK(late.view().rows[0].value == "c" && !late.changed());
    CHECK(late.view().rows[0].desc.find("(late)") != std::string::npos);
    Session done = OpenSession(data + "3", "eng", saved);  // applied: the data again
    CHECK(done.view().rows[0].value == "a" && done.view().rows[0].desc.find("(late)") == std::string::npos);
    // the list changed meanwhile: by its text; its text gone: by its position
    Session moved = OpenSession("TABS=T\nT=c|a\nT_SEL=1\nACK=2", "eng", saved);
    CHECK(moved.view().rows[0].value == "c");
    Session gone = OpenSession("TABS=T\nT=q|a|z\nT_SEL=1\nACK=2", "eng", saved);
    CHECK(gone.view().rows[0].value == "z");
}

static void TestSessionTabDiscardsEdit() {
    menu_model::Saved saved = SavedAt(0);
    Session s = OpenSession(std::string(kNavMenu), "eng", saved);
    s.Select("STADIUMENTRY1");
    s.Advance();
    CHECK(s.Toggle(1) == Effect::Changed && Highlighted(s)->value == "1");
    CHECK(s.Tabs(1) == Effect::Changed && !s.view().in_entry && s.view().current_tab == 1);
    s.Tabs(1);
    s.Select("STADIUMENTRY1");
    CHECK(Highlighted(s)->desc.find("STADIUMPOLICE: 3.") != std::string::npos);
    s.Advance();
    s.Toggle(1);
    CHECK(s.TakeRecord(saved).empty());  // left with an edit open: not saved
}

static void TestSessionBackRestoresWindow() {
    const std::filesystem::path dir = GoldenDir();
    Session s = OpenSession(ReadBytes(dir / "big.menu.txt"), "eng", SavedAt(0));
    CHECK(s.Move(12) == Effect::Moved && s.Move(12) == Effect::Moved && s.Move(12) == Effect::Moved);
    s.Move(-3);
    const int row = s.view().selected_row, first = s.view().first_visible;
    CHECK(row == 33 && first > 0 && first < 33);
    s.Advance();
    CHECK(s.view().in_entry && s.view().selected_row == 1);
    CHECK(s.Back() == Effect::Cancelled);
    CHECK(s.view().selected_row == row && s.view().first_visible == first);
    CHECK(s.Back() == Effect::Exit);
    CHECK(s.Move(1000) == Effect::Moved && s.Move(1) == Effect::None);  // clamped
}

static void TestPickerFilters() {
    Session s = OpenSession(kPickMenu, "eng", SavedAt(0));
    s.Select("STADIUMADD");
    CHECK(s.Advance() == Effect::Selected);
    CHECK(s.view().total_rows == 7 && s.view().selected_row == 2 && Highlighted(s)->label == "Alberto J Armando");
    CHECK(Highlighted(s)->icon == "cgfs16/img/flag/ar.dds" && Highlighted(s)->image == "a.dds");
    CHECK(s.view().rows[0].value == "All (5)" && s.view().rows[0].icon.empty() && s.view().rows[0].arrows);
    s.Move(-2);
    CHECK(s.Toggle(-1) == Effect::Changed);  // wraps to Spain, the highlight stays
    CHECK(s.view().rows[0].value == "Spain (3)" && s.view().rows[0].icon == "cgfs16/img/flag/es.dds");
    CHECK(s.view().total_rows == 5 && s.view().selected_row == 0);
    s.Move(1);
    CHECK(s.Toggle(1) == Effect::None);
    s.Advance();
    for (const char* c : {"N", "O", "U", " ", "c", "a"}) s.Type(c);
    CHECK(s.view().total_rows == 3 && s.view().rows[2].label == "Camp Nou");
    CHECK(menu_session::Matches("espana penarol", "Pe\xC3\x91" "arol") && menu_session::Matches("saint denis", "Saint-Denis"));
    CHECK(!menu_session::Matches("espana", "francia"));
}

// Y: from the stadiums to the filters and back to the same stadium
static void TestPickerToFilters() {
    Session s = OpenSession(kPickMenu, "eng", SavedAt(0));
    CHECK(!s.HasFilters() && s.ToFilters() == Effect::None);  // the tab's own rows
    s.Select("STADIUMADD");
    s.Advance();
    s.Move(3);
    const std::string on = Highlighted(s)->name;
    CHECK(s.HasFilters() && s.view().selected_row == 5);
    CHECK(s.ToFilters() == Effect::Moved && s.view().selected_row == 0);
    CHECK(s.ToFilters() == Effect::Moved && Highlighted(s)->name == on);
    s.ToFilters();
    s.Toggle(1);  // another country: its first stadium
    CHECK(s.ToFilters() == Effect::Moved && s.view().selected_row == 2);
    s.ToFilters();
    s.Move(1);
    s.Advance();  // typing: Y is a letter there
    CHECK(!s.HasFilters() && s.ToFilters() == Effect::None && s.typing());
    s.EndTyping();
    s.Move(-1);
    s.Advance();  // the countries
    CHECK(!s.HasFilters() && s.ToFilters() == Effect::None);
}

static void TestRichFiltersKey() {
    RichMenu m(kPickMenu);
    const auto ask = [&m] { return AskRich(m.f, m.s, m.r, "RICH|filters"); };
    CHECK(ask() == "RICH|no");  // not open
    m.Open("0|OPTION_TOP=305");
    CHECK(ask() == "RICH|no" && m.Key(305) == "OK");
    m.r.session->Select("STADIUMADD");
    m.Key(13);
    CHECK(ask() == "RICH|yes" && m.r.view.selected_row >= 2);
    CHECK(m.Key(305) == "SND|IMMEDIATE_MOVE_CURSOR" && m.r.view.selected_row == 0);
}

static void TestScrollbar() {
    const rich_theme::Theme theme = rich_theme::Default();
    struct Bar { int top = -1, height = -1; };
    const auto part = [](const std::string& d, const std::string& id) {
        Bar b;
        const size_t at = d.find("<div id=\"" + id + "\"");
        if (at == std::string::npos) return b;
        b.top = std::atoi(d.c_str() + d.find("top: ", at) + 5);
        b.height = std::atoi(d.c_str() + d.find("height: ", at) + 8);
        return b;
    };
    const auto doc = [&theme](const menu_model::View& v) { return rich_rml::BuildDocument(v, theme, 1920, 1080); };
    Session s = OpenSession(ReadBytes(GoldenDir() / "big.menu.txt"), "eng", SavedAt(0));
    std::string d = doc(s.view());
    const Bar track = part(d, "track"), top = part(d, "thumb");
    CHECK(track.height > 0 && top.height > 0 && top.height < track.height && top.top == track.top);
    s.Move(1000);
    const Bar end = part(doc(s.view()), "thumb");
    CHECK(end.height == top.height && end.top + end.height == track.top + track.height);
    s.Advance();
    CHECK(doc(s.view()).find("id=\"track\"") == std::string::npos);  // everything fits: none
    // the picker: beside its stadiums only, not the filters
    menu_model::View v;
    v.tabs = {"T"};
    v.pinned = 2;
    v.total_rows = 102;
    v.first_visible = 47;
    for (int i = 0; i < 12; ++i) {
        v.rows.emplace_back();
        v.rows.back().label = "r";
        v.rows.back().selected = i == 3;
    }
    const Bar pick = part(doc(v), "track"), mid = part(doc(v), "thumb");
    CHECK(pick.top > track.top && pick.top + pick.height <= track.top + track.height);
    CHECK(std::abs((mid.top + mid.height / 2) - (pick.top + pick.height / 2)) <= 2);  // half way
    // the countries: by lines of cells
    v.pinned = 0;
    v.columns = 6;
    v.first_visible = 0;
    v.total_rows = 72;
    CHECK(doc(v).find("id=\"track\"") == std::string::npos);
    v.total_rows = 73;
    CHECK(doc(v).find("id=\"track\"") != std::string::npos);
}

static void TestPickerCountries() {
    Session s = OpenSession(kPickMenu, "eng", SavedAt(0));
    s.Select("STADIUMADD");
    s.Advance();
    s.Move(-2);
    CHECK(s.Advance() == Effect::Selected);
    CHECK(s.view().total_rows == 3 && s.view().rows[1].label == "Argentina" && s.view().rows[1].value == "2");
    CHECK(s.view().rows[0].icon.empty() && s.view().rows[1].icon == "cgfs16/img/flag/ar.dds");
    s.Toggle(1);
    CHECK(s.Back() == Effect::Cancelled && s.view().rows[0].value == "All (5)" && s.view().selected_row == 0);
    s.Advance();
    s.Toggle(1);
    CHECK(s.Advance() == Effect::Selected);  // Argentina: on its first stadium
    CHECK(s.view().total_rows == 4 && s.view().selected_row == 2 && s.view().rows[0].value == "Argentina (2)");
    s.Move(-2);
    s.Advance();
    CHECK(s.view().selected_row == 1);  // opens on the current country
}

static void TestPickerBackChain() {
    Session s = OpenSession(kPickMenu, "eng", SavedAt(0));
    s.Select("STADIUMADD");
    s.Advance();
    s.Move(3);
    CHECK(Highlighted(s)->label == "Camp Nou");
    s.Advance();
    CHECK(s.view().in_entry && s.view().rows.size() == 3 && s.view().rows[0].value == "ESP - C");  // no Quitar
    CHECK(s.Back() == Effect::Cancelled && Highlighted(s)->label == "Camp Nou");
    CHECK(s.Back() == Effect::Cancelled && Highlighted(s)->name == "STADIUMADD");
    CHECK(s.Back() == Effect::Exit && !s.changed());
}

static void TestPickerTyping() {
    Session s = OpenSession(kPickMenu, "eng", SavedAt(0));
    s.Select("STADIUMADD");
    s.Advance();
    s.Move(-1);
    CHECK(!s.typing());
    s.Type("x");  // not in the field
    CHECK(s.query().empty());
    CHECK(s.Advance() == Effect::Selected && s.typing() && s.view().typing && s.view().osk_visible);
    s.Type("r");
    CHECK(!s.view().osk_visible && s.query() == "r" && Highlighted(s)->value == "r");
    s.Type("|");
    s.Type("\n");
    CHECK(s.query() == "r");
    s.Type("\xC3\xB1");
    s.Erase();
    CHECK(s.query() == "r");  // the whole character went
    s.Erase();
    s.Erase();
    CHECK(s.query().empty());
    for (int i = 0; i < 35; ++i) s.Type("\xC3\xB1");
    CHECK(s.query().size() == 60);  // 30 characters
    CHECK(s.view().total_rows == 3 && s.view().rows[2].name == "STADIUMPICKNONE");
    CHECK(s.Tabs(1) == Effect::None && s.typing());
    CHECK(s.Back() == Effect::Cancelled && !s.typing() && s.query().size() == 60);
    CHECK(s.view().total_rows == 3 && Highlighted(s)->name == "STADIUMSEARCH");
}

static void TestPickerOsk() {
    Session s = OpenSession(kPickMenu, "eng", SavedAt(0));
    s.Select("STADIUMADD");
    s.Advance();
    s.Move(-1);
    s.Advance();
    CHECK(s.view().osk_focus == 0);
    s.Toggle(-1);
    CHECK(s.view().osk_focus == 9);
    s.Toggle(1);
    s.Move(-1);
    CHECK(s.view().osk_focus == 30);
    s.Move(1);
    s.Toggle(1);
    CHECK(s.Advance() == Effect::Selected && s.query() == "b" && s.view().osk_visible);
    s.Type("a");
    CHECK(!s.view().osk_visible);
    s.Move(1);
    CHECK(s.view().osk_visible && s.view().osk_focus == 1);  // the first arrow only shows it
    s.Move(-1);                                               // 31
    s.Toggle(-1);
    s.Toggle(-1);
    CHECK(s.view().osk_focus == menu_session::kOskDone);
    CHECK(s.Advance() == Effect::Selected && !s.typing() && s.query() == "ba");
    s.Advance();
    s.Move(-1);
    s.Toggle(-1);
    s.Toggle(-1);
    CHECK(s.view().osk_focus == menu_session::kOskErase);
    s.Advance();
    CHECK(s.query() == "b" && s.typing());
}

static void TestPickerWholeCatalog() {
    std::string menu = "TABS=STADIUM\nROWS_STADIUM=STADIUM\nLIST_STADIUM=STADIUM\x1dG\t*\tAll\t900";
    for (int i = 0; i < 900; ++i) {
        const std::string n = std::to_string(i);
        menu += "\nS\tS" + n + "\tS" + n + "\tESP\tS\ts" + n + "\t";
    }
    Session s = OpenSession(menu, "eng", SavedAt(0));
    s.Advance();
    CHECK(s.view().total_rows == 902);
    bool sound = true;
    for (int i = 0; i < 200; ++i) {
        CHECK(s.Move(1) == Effect::Moved);
        sound = sound && WindowSound(s.view(), s.view().selected_row) && s.view().rows.size() == 12;
    }
    CHECK(sound && Highlighted(s)->label == "S200");
    // the filters stay on top of the window, which the mouse may leave for them without losing its place
    const int first = s.view().first_visible;
    CHECK(first > 2 && s.view().rows[0].name == "STADIUMGROUP" && s.view().rows[1].name == "STADIUMSEARCH");
    CHECK(s.view().Position(1) == 1 && s.view().Position(2) == first && s.PageRows() == 10);
    s.Point(1);
    CHECK(s.view().first_visible == first && Highlighted(s)->name == "STADIUMSEARCH" && WindowSound(s.view(), 1));
    const std::string d = rich_rml::BuildDocument(s.view(), rich_theme::Default(), 1920, 1080);
    const size_t sep = d.find("<div class=\"sep\">"), head = d.find("<div class=\"row head\"><div class=\"name\">");
    CHECK(sep != std::string::npos && head > sep && d.find("class=\"num\"") == std::string::npos);
    CHECK(Count(d.substr(0, sep), "class=\"row") == 2 && Count(d.substr(head), "class=\"row") == 11);
    s.Advance();  // the search: from the top again
    s.Type("s1");
    CHECK(s.view().first_visible == 2 && s.view().rows[2].label == "S1");
}

static void TestPickerNoCatalog() {
    Session s = OpenSession(std::string(kNavMenu), "eng", SavedAt(0));
    s.Select("STADIUMADD");
    CHECK(s.Advance() == Effect::Selected && s.view().total_rows == 3 && s.view().selected_row == 0);
    CHECK(s.Advance() == Effect::None && s.Toggle(1) == Effect::None);
    s.Move(2);
    CHECK(s.Advance() == Effect::None);
    CHECK(s.Back() == Effect::Cancelled && Highlighted(s)->name == "STADIUMADD");
    // no tab at all
    Session none = OpenSession("TABS=", "eng", SavedAt(0));
    CHECK(!none.view().notice.empty() && none.Move(1) == Effect::None && none.Toggle(1) == Effect::None);
    CHECK(none.Advance() == Effect::None && none.Tabs(1) == Effect::None && none.Back() == Effect::Exit);
}


// ---------------------------------------------------------------------------------------------------------
// The Rich panel's document (rich_rml.h), from real views of the golden menus.
// ---------------------------------------------------------------------------------------------------------

namespace {

menu_model::View GoldenView(const char* name, int tab, int row, int first = 0) {
    const std::filesystem::path dir = GoldenDir();
    const std::string want = ReadBytes(dir / (std::string(name) + ".view.txt"));
    const menu_model::Model model = menu_model::Parse(ReadBytes(dir / (std::string(name) + ".menu.txt")));
    menu_model::Nav nav;
    nav.tab = tab;
    nav.row = row;
    nav.first_visible = first;
    return menu_model::Build(model, nav, Header(want, "LANG"));
}

}  // namespace

static void TestRmlEscape() {
    CHECK(rich_rml::EscapeRml("<&>\"'") == "&lt;&amp;&gt;&quot;&#39;");
    CHECK(rich_rml::EscapeRml("a{{b}}") == "a&#123;&#123;b&#125;&#125;");  // never a data binding
    CHECK(rich_rml::EscapeRml("Maracanã 球場") == "Maracanã 球場");        // UTF-8 kept as is
    CHECK(rich_rml::EscapeRml("a\nb\tc") == "a b c");                     // control characters: a space
    CHECK(rich_rml::EscapeRml(std::string("x\xff" "y\xe7\x90", 5)) == "x?y?");  // broken UTF-8: '?'
    CHECK(rich_rml::EscapeRml("") == "");
    CHECK(rich_rml::EscapeRmlLines("a<b\nc&d\n") == "a&lt;b<br/>c&amp;d<br/>");
}

static void TestBuildDocumentShowsTabsRowsDesc() {
    const rich_theme::Theme theme = rich_theme::Default();
    // stadium: one tab, six rows; row 3 (San Siro) has an image, row 0 has none
    const menu_model::View v0 = GoldenView("stadium", 0, 0);
    CHECK(v0.rows.size() == 6 && v0.rows[0].image.empty() && !v0.rows[3].image.empty());
    const std::string d0 = rich_rml::BuildDocument(v0, theme, 1920, 1080);
    CHECK(d0.compare(0, 5, "<rml>") == 0 && d0.find("</rml>") != std::string::npos);
    CHECK(Count(d0, "class=\"tab") == 1 && Count(d0, "class=\"tab current\"") == 1);
    CHECK(d0.find(">Estadio</div>") != std::string::npos);
    CHECK(Count(d0, "class=\"row") == 7 && Count(d0, "class=\"row selected\"") == 1);
    CHECK(d0.find("<div class=\"row selected\"><div class=\"label\">Asignar a</div><div class=\"value\">Torneo (12)</div>") !=
          std::string::npos);
    CHECK(d0.find("<div class=\"num\">3</div><div class=\"name\">Maracanã</div>") != std::string::npos);
    CHECK(d0.find("id=\"desc\">A quién se asignan los estadios, como en el overlay (F12): equipo local, ronda o "
                  "torneo.<br/>Datos de la app") != std::string::npos);
    CHECK(d0.find("id=\"imagebox\"") != std::string::npos);
    CHECK(d0.find("id=\"image\"") == std::string::npos);  // the selected row has no image
    CHECK(d0.find("id=\"notice\"") == std::string::npos);
    CHECK(d0.find(rich_rml::Hex(theme.line)) != std::string::npos);
    CHECK(d0.find(rich_rml::Hex(theme.highlight)) != std::string::npos);

    const menu_model::View v3 = GoldenView("stadium", 0, 3);
    const std::string d3 = rich_rml::BuildDocument(v3, theme, 1920, 1080);
    CHECK(Count(d3, "class=\"row selected\"") == 1);
    CHECK(d3.find("<div class=\"row selected\"><div class=\"num\">1</div><div class=\"name\">San Siro</div>") != std::string::npos);
    CHECK(Count(d3, "id=\"image\"") == 1 && d3.find("<img id=\"image\" src=\"cgfs16/img/std/san_siro.dds\"/>") != std::string::npos);
    CHECK(d3.find("data-src") == std::string::npos);
    CHECK(Count(d3, "<img") == 1 && Count(d0, "<img") == 0);  // only the selected row's image, only when it has one
    // the image path goes through EscapeRml like every other text of the view
    menu_model::View quoted = v3;
    for (menu_model::ViewRow& row : quoted.rows)
        if (row.selected) row.image = "a\"b<c>{d}.dds";
    const std::string dq = rich_rml::BuildDocument(quoted, theme, 1920, 1080);
    CHECK(dq.find("src=\"a&quot;b&lt;c&gt;&#123;d&#125;.dds\"") != std::string::npos);
    CHECK(d3.find("Policía: 9.") != std::string::npos);
    CHECK(d3 != d0);

    // big: 66 rows, the window of 12 drawn; two tabs, the second one current
    const menu_model::View big = GoldenView("big", 0, 40, 30);
    CHECK(big.total_rows > menu_model::kVisibleRows && static_cast<int>(big.rows.size()) == menu_model::kVisibleRows);
    const std::string db = rich_rml::BuildDocument(big, theme, 1280, 720);
    CHECK(Count(db, "class=\"row") == menu_model::kVisibleRows + 1 && Count(db, "class=\"row selected\"") == 1);
    CHECK(Count(db, "class=\"tab") == 2 && db.find("class=\"tab current\">Stadium</div>") != std::string::npos);
    const menu_model::View big1 = GoldenView("big", 1, 0);
    const std::string db1 = rich_rml::BuildDocument(big1, theme, 1280, 720);
    CHECK(db1.find("class=\"tab current\">Scoreboard</div>") != std::string::npos &&
          db1.find("class=\"tab\">Stadium</div>") != std::string::npos);

    // Chinese labels pass through untouched; a label with markup is escaped
    const menu_model::View chi = GoldenView("chi", 0, 0);
    const std::string dc = rich_rml::BuildDocument(chi, theme, 1920, 1080);
    CHECK(dc.find(">球場</div>") != std::string::npos && dc.find(">指派給</div>") != std::string::npos);
    menu_model::View odd = v0;
    odd.rows[1].label = "<b>&co";
    odd.tabs[0] = "a\"b";
    const std::string dodd = rich_rml::BuildDocument(odd, theme, 1920, 1080);
    CHECK(dodd.find("&lt;b&gt;&amp;co") != std::string::npos && dodd.find("<b>") == std::string::npos);
    CHECK(dodd.find("a&quot;b") != std::string::npos);
    // same view, same document (the renderer rebuilds on a version change only)
    CHECK(rich_rml::BuildDocument(v0, theme, 1920, 1080) == d0);
    // the panel rect follows the backbuffer
    const rich_rml::Rect r = rich_rml::PanelRect(1920, 1080);
    CHECK(r.left > 0 && r.top > 0 && r.right < 1920 && r.bottom < 1080 && r.left < r.right && r.top < r.bottom);
    char left[32];
    std::snprintf(left, sizeof(left), "left: %dpx", r.left);
    CHECK(d0.find(left) != std::string::npos);
    CHECK(rich_rml::BuildDocument(v0, theme, 1, 1).find("<rml>") == 0);  // degenerate size: still a document
}

static void TestBuildDocumentNotice() {
    const rich_theme::Theme theme = rich_theme::Default();
    const menu_model::View v = GoldenView("nodata", 0, 0);
    CHECK(!v.notice.empty() && v.rows.empty() && v.tabs.empty());
    const std::string d = rich_rml::BuildDocument(v, theme, 1920, 1080);
    CHECK(d.find("id=\"notice\">" + rich_rml::EscapeRml(v.notice) + "</div>") != std::string::npos);
    CHECK(Count(d, "class=\"row") == 0 && Count(d, "class=\"tab") == 0);
    CHECK(d.find("id=\"image\"") == std::string::npos && d.find("id=\"desc\"") == std::string::npos);
    CHECK(d.find("<img") == std::string::npos);
    menu_model::View off = v;  // Server 16 closed: its logo, the unplugged cable and FIFA's logo under the text
    off.server_off = true;
    const std::string o = rich_rml::BuildDocument(off, theme, 1920, 1080);
    size_t at = o.find(rich_rml::EscapeRml(v.notice));
    for (const char* source : {"icon/server16", "icon/disconnected", "icon/fifa16"}) {
        const size_t icon = o.find(std::string("src=\"") + source + "\"/>");
        CHECK(at != std::string::npos && icon != std::string::npos && icon > at);
        at = icon;
    }
    // an empty view (the renderer's document before the first open) is a valid document too
    const std::string e = rich_rml::BuildDocument(menu_model::View(), theme, 1920, 1080);
    CHECK(e.compare(0, 5, "<rml>") == 0 && Count(e, "class=\"row") == 0);
}

// the panel's document for a look in a browser: bridge_core_test.exe --dump <menu.txt> <out>
static int DumpDocument(const char* in, const char* out) {
    std::ifstream file(in, std::ios::binary);
    const std::string text((std::istreambuf_iterator<char>(file)), std::istreambuf_iterator<char>());
    FakeFiles f;
    bridge::MenuState st;
    f.files[kMenuTxt] = text;
    Ask(f, st, "OPEN");
    Session s(menu_model::Parse(text), "spa", SavedAt(0), st.stadiums, st.groups);
    s.Move(3);
    std::ofstream(out, std::ios::binary) << rich_rml::BuildDocument(s.view(), rich_theme::Default(), 2000, 1063);
    return 0;
}

int main(int argc, char** argv) {
    if (argc == 4 && std::string(argv[1]) == "--dump") return DumpDocument(argv[2], argv[3]);
    TestRenderVectors();
    TestTextsFind();
    TestRenderFallsBackToEnglish();
    TestRenderUnknownLanguage();
    TestParseIntAndLimit();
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
    TestMenuCatalogOpenAndGroups();
    TestMenuCatalogStep1File();
    TestMenuStadiumsFilters();
    TestMenuStadiumsQuery();
    TestMenuStadiumsPages();
    TestMenuStadiumsAnswerLimit();
    TestMenuLogAndPing();
    TestRichOffByDefault();
    TestRichOn();
    TestRichNotReady();
    TestRichKeys();
    TestRichUnknownKeyAndBack();
    TestRichUnmappedKeyAnswersOkEarly();
    TestRichTickClose();
    TestRichTickTimeout();
    TestRichFailWhileOpen();
    TestRichOtherProtocol();
    TestRichShownOnlyAfterFirstTick();
    TestRichNoFramesAnswersOff();
    TestModelGolden();
    TestModelBuildView();
    TestRichNavKeys();
    TestRichModelKeptWhileOpen();
    TestRichOpenReadsLangAndTabKeys();
    TestRichViewWindowAroundSelection();
    TestRichViewWindowInList();
    TestPreparedReuseEqualsFreshBuild();
    TestRichViewNoData();
    TestEditGolden();
    TestRichToggleAndSound();
    TestRichPageKeys();
    TestRichExitWritesTheRecord();
    TestRichExitWriteFails();
    TestRichTypingSwallowsKeys();
    TestRichWantsTyping();
    TestRichSeqShared();
    TestRichReadOnlyWithoutSeq();
    TestRichCloseDropsChanges();
    TestTypingTakes();
    TestTypingPoller();
    TestKeyBlock();
    TestStadiumTable();
    TestRichMouse();
    TestRichDevice();
    TestRichThemed();
    TestPanelRectIsTheNativeMenus();
    TestRichHoldRepeats();
    TestCountryGrid();
    TestRichStallKeepsChanges();
    TestServerOffShowsOnlyANotice();
    TestThemeKeptUntilSample();
    TestRichMovieVideo();
    TestVideoHole();
    TestPanelTitleBar();
    TestBuildDocumentEditing();
    TestSessionToggleWraps();
    TestSessionNoChangeNoRecord();
    TestSessionBehindKeepsChoice();
    TestSessionTabDiscardsEdit();
    TestSessionBackRestoresWindow();
    TestPickerFilters();
    TestPickerCountries();
    TestPickerToFilters();
    TestRichFiltersKey();
    TestScrollbar();
    TestPickerBackChain();
    TestPickerTyping();
    TestPickerOsk();
    TestPickerWholeCatalog();
    TestPickerNoCatalog();
    TestRmlEscape();
    TestBuildDocumentShowsTabsRowsDesc();
    TestBuildDocumentNotice();
    TestDdsParse();
    TestDdsPremultiply();
    TestImageRelativePath();
    TestThemeFromPixelsBgra();
    TestThemeFromPixelsRgbaLightPanel();
    TestPaletteOfThePurpleTheme();
    TestPanelColourIsTheCommonOne();
    TestHighlightFollowsTheTheme();
    TestThemeFromPixelUnknownFormat();
    TestFifaTableDecision();
    TestFontChoice();
    TestFallbackFontChoice();
    std::printf("%d checks, %d failed\n", g_checks, g_failures);
    return g_failures;
}
