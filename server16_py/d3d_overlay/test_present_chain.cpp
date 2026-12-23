// WARP-free regression test for present_chain.h (pure pointer logic; no D3D needed).
#include "present_chain.h"
#include <cstdio>
#include <string>

static int g_checks = 0, g_failed = 0;
#define CHECK(c) do { ++g_checks; if (!(c)) { ++g_failed; std::printf("FAIL line %d: %s\n", __LINE__, #c); } } while (0)

static std::string g_trace;
typedef void (*Fn)();

static void Original() { g_trace += 'X'; }

// The hook appends its letter and calls its own saved next.
static Fn g_nextA = nullptr;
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

// ---- two hooks, two tables (the shipped design) --------------------------------------------------------
// Calls carry the swap chain's table (the "sc"): FIFA's swap chain has table F, dxgi's real one (and every probe
// swap chain) has table T. When F != T, F's original is a proxy (ReShade-like) that forwards to the real swap
// chain, i.e. calls T[8] with an sc whose table is T.
// The overlay O chains T in HookThread (next_probe) and F at its first present (next_fifa) and picks its next
// by the caller's table (present_chain::NextFor); a per-thread depth counter means "nested: no draw" ('o').
// The menu plugin P chains its probe table T only (rich_render.cpp; never F) with one next.
typedef void (*ScFn)(void** sc);
static void** g_T = nullptr;
static void** g_F = nullptr;
static present_chain::Nexts g_o;
static ScFn g_nextPlugin = nullptr;
static int g_depthO = 0, g_calls = 0;
static void RealT(void**) { g_trace += 'X'; }
static void ProxyF(void**) { g_trace += 'R'; ((ScFn)g_T[8])(g_T); }  // F's original: forwards to the real sc
static void HookO2(void** sc) {
    if (++g_calls > 16) { g_trace += '!'; return; }  // recursion
    present_chain::Depth depth(g_depthO);
    g_trace += depth.nested() ? 'o' : 'O';
    if (ScFn next = (ScFn)present_chain::NextFor(g_o, sc)) next(sc);
}
static void HookP2(void** sc) { g_trace += 'P'; if (g_nextPlugin) g_nextPlugin(sc); }
static void** NewScTable(ScFn fill) {
    void** t = (void**)VirtualAlloc(nullptr, 4096, MEM_COMMIT | MEM_RESERVE, PAGE_READWRITE);
    for (int i = 0; i < 16; ++i) t[i] = (void*)fill;
    DWORD old;
    VirtualProtect(t, 4096, PAGE_READONLY, &old);
    return t;
}
static void ResetTwoTables(bool proxy) {
    g_T = NewScTable(RealT);
    g_F = proxy ? NewScTable(ProxyF) : g_T;
    g_o = present_chain::Nexts();
    g_nextPlugin = nullptr;
    g_depthO = 0;
}
static void OverlayHookThread() {  // probe table (HookThread)
    g_o.probe_vtbl = g_T;
    g_o.next_probe = present_chain::ChainSlot(g_T, 8, (void*)HookO2);
}
static void OverlayFirstPresent() {  // FIFA's table, only when it differs from the probe
    if (g_F == g_T) return;
    g_o.fifa_vtbl = g_F;
    g_o.next_fifa = present_chain::ChainSlot(g_F, 8, (void*)HookO2);
}
static void PluginInstall() { g_nextPlugin = (ScFn)present_chain::ChainSlot(g_T, 8, (void*)HookP2); }
static std::string Present(void** sc) {
    g_trace.clear();
    g_calls = 0;
    ((ScFn)sc[8])(sc);
    return g_trace;
}

static void TestChainTwoHooksAnyOrder() {
    // Realistic order: the plugin chains the probe table first, the overlay later, same table (F == T).
    ResetTwoTables(false);
    PluginInstall();
    OverlayHookThread();
    OverlayFirstPresent();
    CHECK(Present(g_F) == "OPX");
    // Overlay first, plugin later, same table.
    ResetTwoTables(false);
    OverlayHookThread();
    OverlayFirstPresent();
    PluginInstall();
    CHECK(Present(g_F) == "POX");
    // F != T (proxy): plugin on T, overlay on T then F. F's path: O draws, the proxy forwards to T where the
    // nested O only forwards (no second draw) to the plugin, then dxgi. No recursion, the plugin still runs.
    ResetTwoTables(true);
    PluginInstall();
    OverlayHookThread();
    OverlayFirstPresent();
    CHECK(Present(g_F) == "ORoPX");
    CHECK(g_depthO == 0);
    // F != T, overlay on T first, plugin between HookThread and the first present.
    ResetTwoTables(true);
    OverlayHookThread();
    PluginInstall();
    OverlayFirstPresent();
    CHECK(Present(g_F) == "ORPoX");
    // A call through T alone (the real sc) draws once.
    CHECK(Present(g_T) == "POX");
}

static void TestNextForAndDepth() {
    int t = 0, f = 0, other = 0;
    void** T = (void**)&t;
    void** F = (void**)&f;
    present_chain::Nexts n;
    n.probe_vtbl = T;
    n.next_probe = (void*)RealT;
    CHECK(present_chain::NextFor(n, T) == (void*)RealT);
    CHECK(present_chain::NextFor(n, F) == (void*)RealT);  // F not chained yet: the probe's next
    n.fifa_vtbl = F;
    n.next_fifa = (void*)ProxyF;
    CHECK(present_chain::NextFor(n, F) == (void*)ProxyF);
    CHECK(present_chain::NextFor(n, T) == (void*)RealT);
    CHECK(present_chain::NextFor(n, (void**)&other) == (void*)RealT);  // unknown table: the probe's next
    n.next_fifa = nullptr;  // ChainSlot on F failed / already hooked: never forward to ourselves
    CHECK(present_chain::NextFor(n, F) == (void*)RealT);
    present_chain::Nexts only_fifa;  // probe hook failed
    only_fifa.fifa_vtbl = F;
    only_fifa.next_fifa = (void*)ProxyF;
    CHECK(present_chain::NextFor(only_fifa, T) == (void*)ProxyF);
    int d = 0;
    {
        present_chain::Depth a(d);
        CHECK(!a.nested() && d == 1);
        {
            present_chain::Depth b(d);
            CHECK(b.nested() && d == 2);
        }
        CHECK(d == 1);
    }
    CHECK(d == 0);
}

int main() {
    TestChainReturnsPrevious();
    TestChainSameHookTwice();
    TestChainFailsOnBadMemory();
    TestChainTwoHooksAnyOrder();
    TestNextForAndDepth();
    std::printf("%d checks, %d failed\n", g_checks, g_failed);
    return g_failed ? 1 : 0;
}
