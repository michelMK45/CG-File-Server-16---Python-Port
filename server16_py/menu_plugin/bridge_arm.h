// bridge_arm.h - checks and one-shot arming of the ION_Settings bridge (spike). Pure logic, no Windows or FIFA
// dependencies: all memory access goes through bridge::Mem, so bridge_core_test.cpp runs it against a fake.
//
// What it guards: the plugin swaps ONE aligned 8-byte heap pointer, obj+0x40 (the C function pointer of FIFA's
// GetCurrentLanguageCode native object), to a trampoline. On its first call the trampoline registers our native
// and puts the original pointer back. TryArm decides whether that write is safe (every check, in the order of
// the Global Constraints) and does the single write; it never writes when any check fails. Nothing else is ever
// written: no code pages, no breakpoints.
//
// All constants are absolute addresses for image base 0x140000000 (FIFA 16 1.07, FIP); they are rebased with
// Addrs::base. No statics here: thread-safety (a lock around these calls) is the caller's job.

#pragma once

#include <cstddef>
#include <cstdint>
#include <cstdio>
#include <functional>
#include <string>

namespace bridge {

struct Mem {  // what the plugin needs from memory; the test passes a fake
    virtual ~Mem() = default;
    virtual bool Read64(uint64_t addr, uint64_t* out) = 0;    // false when not readable
    virtual bool Read8(uint64_t addr, uint8_t* out, size_t n) = 0;
    virtual void Write64(uint64_t addr, uint64_t value) = 0;  // aligned, atomic
    virtual uint64_t Export(const char* name) = 0;            // 0 when missing
};

struct Addrs {
    uint64_t base;  // actual image base of fifa16.exe; every constant below is for 0x140000000
};

enum class ArmResult { NotReady, Mismatch, Armed, AlreadyDone };

struct ArmState {
    uint64_t ion = 0, obj = 0, orig = 0;
    bool armed = false, registered = false;
    std::string why;           // plain-English first failed check after a Mismatch
    uint64_t trampoline = 0;   // what we wrote into obj+0x40 (so Disarm only undoes our own write)
};

namespace addr {

constexpr uint64_t kImageBase = 0x140000000ull;
constexpr uint64_t kIonGlobal = 0x14351A498ull;     // global holding the ION_Settings object pointer
constexpr uint64_t kObjGlobal = 0x1435192D8ull;     // global holding the GetCurrentLanguageCode native object
constexpr uint64_t kIonVtable = 0x14222fef0ull;     // *(ion)
constexpr uint64_t kObjVtable = 0x14210ee50ull;     // *(obj)
constexpr uint64_t kNativeFn = 0x1444f6e20ull;      // expected *(obj + kObjFnOffset)
constexpr uint64_t kObjFnOffset = 0x40;
constexpr uint64_t kGetInternalBuffer = 0x143a7a6a0ull;
constexpr const char* kGetInternalBufferName = "?GetInternalBuffer@EAStringC@@AEBAPEADXZ";

struct Stub {
    const char* name;
    uint64_t stub;  // StubApt_N: a jump to impl
    uint64_t impl;
};
constexpr Stub kStubs[] = {
    {"StubApt_70", 0x144892770ull, 0x143a751d0ull},
    {"StubApt_69", 0x144892760ull, 0x143a88db0ull},
    {"StubApt_66", 0x144892730ull, 0x143a7b380ull},
    {"StubApt_30", 0x144892430ull, 0x143a95a10ull},
    {"StubApt_161", 0x144892c30ull, 0x144507fe0ull},
};

}  // namespace addr

namespace detail {

inline uint64_t Rebase(const Addrs& a, uint64_t absolute) { return a.base + (absolute - addr::kImageBase); }

inline std::string Hex(uint64_t v) {
    char buf[24];
    std::snprintf(buf, sizeof(buf), "0x%llx", static_cast<unsigned long long>(v));
    return buf;
}

// "<what> mismatch: got 0x..., want 0x..." ("got unreadable" when the read failed).
inline std::string Why(const char* what, bool readable, uint64_t got, uint64_t want) {
    std::string s = std::string(what) + " mismatch: got " + (readable ? Hex(got) : std::string("unreadable")) +
                    ", want " + Hex(want);
    return s;
}

}  // namespace detail

// Target of the jump at `stub`: E9 rel32 (target = stub + 5 + rel32) or FF 25 disp32 (indirect through the qword
// at stub + 6 + disp32; target = that qword). 0 for anything else or unreadable bytes.
inline uint64_t JumpTarget(Mem& mem, uint64_t stub) {
    uint8_t b[6] = {0, 0, 0, 0, 0, 0};
    if (!mem.Read8(stub, b, 5)) return 0;  // every jump form is at least 5 bytes
    if (b[0] == 0xE9) {
        const int32_t rel = static_cast<int32_t>(static_cast<uint32_t>(b[1]) | (static_cast<uint32_t>(b[2]) << 8) |
                                                 (static_cast<uint32_t>(b[3]) << 16) |
                                                 (static_cast<uint32_t>(b[4]) << 24));
        return stub + 5 + static_cast<uint64_t>(static_cast<int64_t>(rel));
    }
    if (b[0] == 0xFF && b[1] == 0x25) {
        if (!mem.Read8(stub + 5, b + 5, 1)) return 0;
        const int32_t disp = static_cast<int32_t>(static_cast<uint32_t>(b[2]) | (static_cast<uint32_t>(b[3]) << 8) |
                                                  (static_cast<uint32_t>(b[4]) << 16) |
                                                  (static_cast<uint32_t>(b[5]) << 24));
        uint64_t target = 0;
        if (!mem.Read64(stub + 6 + static_cast<uint64_t>(static_cast<int64_t>(disp)), &target)) return 0;
        return target;
    }
    return 0;
}

// Restores obj+0x40 = orig, but only if the slot still holds our trampoline (never overwrites somebody else's
// value, never writes to an unreadable slot). Always leaves state.armed == false. Idempotent.
inline void Disarm(Mem& mem, ArmState& st) {
    if (st.armed && st.obj != 0 && st.orig != 0) {
        const uint64_t slot = st.obj + addr::kObjFnOffset;
        uint64_t cur = 0;
        if (mem.Read64(slot, &cur) && cur == st.trampoline) mem.Write64(slot, st.orig);
    }
    st.armed = false;
}

// Checks everything, then (and only then) writes `trampoline` to obj+0x40.
//   NotReady     ion or obj global null/unreadable (the game has not built ION_Settings yet): retry later
//   Mismatch     any other failed check; st.why names the first one; nothing was written
//   Armed        wrote the trampoline (exactly one 8-byte write)
//   AlreadyDone  this ion/obj pair is already armed or registered: nothing to do, no write
// A new ion or obj (ION_Settings rebuilt) resets the state and goes through the checks again.
inline ArmResult TryArm(Mem& mem, const Addrs& a, ArmState& st, uint64_t trampoline) {
    using namespace addr;
    using detail::Rebase;

    uint64_t ion = 0, obj = 0;
    if (!mem.Read64(Rebase(a, kIonGlobal), &ion) || ion == 0) return ArmResult::NotReady;
    if (!mem.Read64(Rebase(a, kObjGlobal), &obj) || obj == 0) return ArmResult::NotReady;

    if (ion == st.ion && obj == st.obj && (st.armed || st.registered)) return ArmResult::AlreadyDone;

    // A different pair: forget the old state. If our trampoline is still installed in the old native object,
    // give the original pointer back first (guarded: only if the slot still reads exactly our trampoline), so
    // a slot is never left pointing at a trampoline the state no longer knows about.
    if (st.armed) Disarm(mem, st);
    st = ArmState();
    st.ion = ion;
    st.obj = obj;

    uint64_t got = 0;
    bool ok = mem.Read64(ion, &got);
    if (!ok || got != Rebase(a, kIonVtable)) {
        st.why = detail::Why("ION_Settings vtable", ok, got, Rebase(a, kIonVtable));
        return ArmResult::Mismatch;
    }
    got = 0;
    ok = mem.Read64(obj, &got);
    if (!ok || got != Rebase(a, kObjVtable)) {
        st.why = detail::Why("native object vtable", ok, got, Rebase(a, kObjVtable));
        return ArmResult::Mismatch;
    }
    got = 0;
    ok = mem.Read64(obj + kObjFnOffset, &got);
    if (!ok || got != Rebase(a, kNativeFn)) {
        st.why = detail::Why("native function pointer", ok, got, Rebase(a, kNativeFn));
        return ArmResult::Mismatch;
    }
    for (const Stub& s : kStubs) {
        const uint64_t target = JumpTarget(mem, Rebase(a, s.stub));
        if (target != Rebase(a, s.impl)) {
            st.why = target == 0 ? std::string(s.name) + " is not a readable jump, want target " +
                                       detail::Hex(Rebase(a, s.impl))
                                 : detail::Why(s.name, true, target, Rebase(a, s.impl));
            return ArmResult::Mismatch;
        }
    }
    const uint64_t exp = mem.Export(kGetInternalBufferName);
    if (exp != Rebase(a, kGetInternalBuffer)) {
        st.why = exp == 0 ? std::string("GetInternalBuffer export missing, want ") +
                                detail::Hex(Rebase(a, kGetInternalBuffer))
                          : detail::Why("GetInternalBuffer export", true, exp, Rebase(a, kGetInternalBuffer));
        return ArmResult::Mismatch;
    }
    if (trampoline == 0) {
        st.why = "trampoline address is null";
        return ArmResult::Mismatch;
    }

    st.orig = got;  // == Rebase(kNativeFn), verified above
    st.trampoline = trampoline;
    mem.Write64(obj + kObjFnOffset, trampoline);
    st.armed = true;
    return ArmResult::Armed;
}

// The trampoline's logic. Returns the pointer the caller must forward to; NEVER 0: st.orig when known, else the
// verified constant Rebase(kNativeFn) (the slot only ever held that value before we armed it).
// Registration runs only for a state that is armed for the slot the call came through: never armed / reset by a
// newer ion/obj -> nothing is registered and nothing is written, the constant is just returned.
// For an armed state it runs register_fn at most once per ion (st.registered is set even when it fails or
// throws: no retry for the same ion) and puts the original pointer back. The slot is restored BEFORE register_fn
// runs, so a nested call into GetCurrentLanguageCode made by the registration itself goes straight to the
// original function instead of recursing into the trampoline.
inline uint64_t OnFirstCall(Mem& mem, const Addrs& a, ArmState& st, const std::function<bool()>& register_fn) {
    const uint64_t orig = st.orig != 0 ? st.orig : detail::Rebase(a, addr::kNativeFn);
    if (!st.armed) return orig;
    const bool first = !st.registered;
    st.registered = true;
    Disarm(mem, st);
    if (first && register_fn) {
        try {
            (void)register_fn();  // failure is the caller's to log; we must not retry for this ion
        } catch (...) {
        }
    }
    return orig;
}

}  // namespace bridge
