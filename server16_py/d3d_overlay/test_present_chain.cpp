// WARP-free regression test for present_chain.h (pure pointer logic; no D3D needed).
#include "present_chain.h"
#include <cstdio>
#include <string>

static int g_checks = 0, g_failed = 0;
#define CHECK(c) do { ++g_checks; if (!(c)) { ++g_failed; std::printf("FAIL line %d: %s\n", __LINE__, #c); } } while (0)

static std::string g_trace;
typedef void (*Fn)();

static void Original() { g_trace += 'X'; }

// Each hook appends its letter and calls its own saved next.
static Fn g_nextO = nullptr, g_nextP = nullptr, g_nextA = nullptr;
static void HookO() { g_trace += 'O'; if (g_nextO) g_nextO(); }
static void HookP() { g_trace += 'P'; if (g_nextP) g_nextP(); }
static void HookA() { g_trace += 'A'; if (g_nextA) g_nextA(); }

// A read-only (after fill) page, like a real vtable, so VirtualProtect is exercised.
static void** NewTable() {
    void** t = (void**)VirtualAlloc(nullptr, 4096, MEM_COMMIT | MEM_RESERVE, PAGE_READWRITE);
    for (int i = 0; i < 16; ++i) t[i] = (void*)Original;
    DWORD old;
    VirtualProtect(t, 4096, PAGE_READONLY, &old);
    return t;
}
static bool IsReadOnly(void** t) {
    MEMORY_BASIC_INFORMATION m;
    VirtualQuery(t, &m, sizeof(m));
    return m.Protect == PAGE_READONLY;
}
static std::string Run(void** t) { g_trace.clear(); ((Fn)t[8])(); return g_trace; }

static void TestChainReturnsPrevious() {
    void** vt = NewTable();
    void* prev = present_chain::ChainSlot(vt, 8, (void*)HookA);
    CHECK(prev == (void*)Original);
    CHECK(vt[8] == (void*)HookA);
    CHECK(IsReadOnly(vt));
    CHECK(vt[7] == (void*)Original);
}

static void TestChainSameHookTwice() {
    void** vt = NewTable();
    present_chain::ChainSlot(vt, 8, (void*)HookA);
    void* again = present_chain::ChainSlot(vt, 8, (void*)HookA);
    CHECK(again == nullptr);
    CHECK(vt[8] == (void*)HookA);
    CHECK(IsReadOnly(vt));
}

static void TestChainFailsOnBadMemory() {
    // Reserved-but-uncommitted memory: VirtualProtect fails, nothing is written.
    void** vt = (void**)VirtualAlloc(nullptr, 4096, MEM_RESERVE, PAGE_NOACCESS);
    CHECK(present_chain::ChainSlot(vt, 8, (void*)HookA) == nullptr);
    CHECK(present_chain::ChainSlot(nullptr, 8, (void*)HookA) == nullptr);
}

static void TestChainTwoHooksAnyOrder() {
    // Plugin P is in FIFA's table F first; overlay O patched the probe table T (T != F), then F.
    {
        void** T = NewTable(); void** F = NewTable();
        g_nextP = (Fn)present_chain::ChainSlot(F, 8, (void*)HookP);
        g_nextO = (Fn)present_chain::ChainSlot(T, 8, (void*)HookO);   // HookThread
        CHECK(g_nextO == Original);
        void* prev = present_chain::ChainSlot(F, 8, (void*)HookO);    // first present
        CHECK(prev == (void*)HookP);
        g_nextO = (Fn)prev;
        CHECK(Run(F) == "OPX");
    }
    // Overlay first on F (probe == FIFA table), plugin installed afterwards.
    {
        void** F = NewTable();
        g_nextO = (Fn)present_chain::ChainSlot(F, 8, (void*)HookO);
        g_nextP = (Fn)present_chain::ChainSlot(F, 8, (void*)HookP);
        CHECK(Run(F) == "POX");
    }
    // Overlay on probe T, plugin patches F, then overlay chains onto F: same as the first case
    // but plugin installed between HookThread and first present.
    {
        void** T = NewTable(); void** F = NewTable();
        g_nextO = (Fn)present_chain::ChainSlot(T, 8, (void*)HookO);
        g_nextP = (Fn)present_chain::ChainSlot(F, 8, (void*)HookP);
        g_nextO = (Fn)present_chain::ChainSlot(F, 8, (void*)HookO);
        CHECK(Run(F) == "OPX");
    }
}

int main() {
    TestChainReturnsPrevious();
    TestChainSameHookTwice();
    TestChainFailsOnBadMemory();
    TestChainTwoHooksAnyOrder();
    std::printf("%d checks, %d failed\n", g_checks, g_failed);
    return g_failed ? 1 : 0;
}
