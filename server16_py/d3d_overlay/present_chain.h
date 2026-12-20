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

}  // namespace present_chain
