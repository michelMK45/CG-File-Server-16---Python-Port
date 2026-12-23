// present_chain.h — header-only helper shared by the F12 overlay and the in-game menu plugin.
//
// Both hook IDXGISwapChain::Present (vtable slot 8) in the same process. Whoever patches the
// table second must keep what was there (the other hook, or the real dxgi function) as its
// "next" so that both run, in either install order.
#pragma once
#include <windows.h>

namespace present_chain {

// Writes `hook` into vtbl[slot] (VirtualProtect around the write, protection restored) and
// returns the pointer that was there. Returns nullptr and writes nothing when the slot already
// holds `hook` or when VirtualProtect fails.
inline void* ChainSlot(void** vtbl, int slot, void* hook) {
    if (!vtbl || !hook) return nullptr;
    void** p = &vtbl[slot];
    DWORD old = 0;
    if (!VirtualProtect(p, sizeof(void*), PAGE_EXECUTE_READWRITE, &old)) return nullptr;
    void* prev = *p;
    if (prev != hook) *p = hook;
    DWORD ignored = 0;
    VirtualProtect(p, sizeof(void*), old, &ignored);
    return prev == hook ? nullptr : prev;
}

// The F12 overlay hooks slot 8 of up to two tables: the probe's T (HookThread) and FIFA's F (first present,
// only when F != T). Each table keeps its own previous value: a call is forwarded to the next of the table its
// swap chain uses (*(void***)sc). One shared "next" dropped a hook chained on T from F's path and, when F's
// original forwards through T (a proxy such as ReShade), made the hook call F's original again: recursion.
struct Nexts {
    void** probe_vtbl = nullptr;
    void* next_probe = nullptr;  // T[8] before the hook (another hook, or dxgi)
    void** fifa_vtbl = nullptr;
    void* next_fifa = nullptr;   // F[8] before the hook; nullptr while F is not chained (failed / already ours)
};

// The next for a call whose swap chain has table `vtbl`: F's own next for F, otherwise (T, an unknown table, or
// F not chained) the probe's; the FIFA one only when the probe hook does not exist.
inline void* NextFor(const Nexts& n, void** vtbl) {
    if (vtbl && vtbl == n.fifa_vtbl && n.next_fifa) return n.next_fifa;
    return n.next_probe ? n.next_probe : n.next_fifa;
}

// Per-thread nesting counter (the caller passes a thread_local int): a nested call is one reached by
// forwarding from an outer call of the same hook on the same thread; it must only forward, never draw.
struct Depth {
    int& d;
    explicit Depth(int& depth) : d(depth) { ++d; }
    ~Depth() { --d; }
    Depth(const Depth&) = delete;
    Depth& operator=(const Depth&) = delete;
    bool nested() const { return d > 1; }
};

}  // namespace present_chain
