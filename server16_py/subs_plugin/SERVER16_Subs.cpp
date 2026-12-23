// SERVER16_Subs.cpp - FIFA Plugin Loader plugin (plugins\SERVER16_Subs.asi): substitutions per team and
// match, in every mode (kick-off, career, tournaments...). English ini and log.
// Credits: NonoLoko made the substitutions unlock work; this plugin only packages it.
//
// It does exactly what dinput8 L9.120's L9-39 [Wechsel] does (same address, same bytes; see
// subs_stub.h), without the rest of L9: Expanded World Career's own dinput8.dll already covers L9's
// other fixes, and it has no substitution count of its own. Do not switch on both this plugin and
// L9's [Wechsel]: whichever patches first wins, the other one gives up and says so in its log.
//
// Flow: DllMain (only in fifa16.exe) reads plugins\SERVER16_Subs.ini (creates it with the defaults if
// missing), opens plugins\SERVER16_Subs.log and starts a thread that
//   1. waits until DSN.dll has unpacked fifa16.exe's code (the original bytes appear; 10 min max),
//   2. puts the stub in a fresh page within 2 GB of the exe and writes the 10-byte jmp,
//   3. then once a second copies the stub's event ring into the log ("match build, team N: ...").
//
// The ini is read once, at FIFA start. CG File Server 16 edits Enabled/Count while FIFA is closed and
// reads the log back. Build: build.bat in this folder, or build_exe.bat at the repo root.

#define WIN32_LEAN_AND_MEAN
#define _CRT_SECURE_NO_WARNINGS
#define NOMINMAX
#include <windows.h>

#include <cstdarg>
#include <cstdint>
#include <cstdio>
#include <cstring>
#include <cwchar>
#include <string>

#include "subs_stub.h"

namespace {

constexpr char kVersion[] = "1.0";
constexpr DWORD kUnpackTimeoutMs = 10 * 60 * 1000;  // as L9: give up after 10 minutes
constexpr DWORD kUnpackPollMs = 20;
constexpr uint64_t kStubSearchLimit = 0x70000000;   // as L9: stay well inside rel32 range
constexpr int kMaxLogLines = 4000;

HMODULE g_module = nullptr;
std::wstring g_ini_path;
std::wstring g_log_path;
FILE* g_log = nullptr;
int g_log_lines = 0;
ULONGLONG g_start_tick = 0;
CRITICAL_SECTION g_log_lock;

struct Settings {
    bool enabled = true;
    int count = 5;
    bool force = true;
    bool valid = true;
};
Settings g_settings;

void Log(const char* fmt, ...) {
    EnterCriticalSection(&g_log_lock);
    if (g_log && g_log_lines < kMaxLogLines) {
        ++g_log_lines;
        const ULONGLONG ms = GetTickCount64() - g_start_tick;
        std::fprintf(g_log, "[%7llu.%03llu] ", ms / 1000, ms % 1000);
        va_list args;
        va_start(args, fmt);
        std::vfprintf(g_log, fmt, args);
        va_end(args);
        if (g_log_lines == kMaxLogLines) std::fputs(" (log line limit reached)", g_log);
        std::fputc('\n', g_log);
        std::fflush(g_log);
    }
    LeaveCriticalSection(&g_log_lock);
}

// ---------------------------------------------------------------------------------------------
// ini (plugins\SERVER16_Subs.ini)
// ---------------------------------------------------------------------------------------------
const char kDefaultIni[] =
    "; SERVER16_Subs.asi - substitutions per team and match for FIFA 16 (CG File Server 16).\r\n"
    "; Works in every mode: kick-off, career, tournaments. Read once when FIFA starts:\r\n"
    "; restart FIFA after a change. What was applied: plugins\\SERVER16_Subs.log\r\n"
    "; Same patch as dinput8 L9's [Wechsel] (L9-39): do not switch both on.\r\n"
    "; Credits: NonoLoko made the substitutions unlock work - this plugin only packages it.\r\n"
    "\r\n"
    "[Substitutions]\r\n"
    "; 1 = on, 0 = off (FIFA's own rules)\r\n"
    "Enabled=1\r\n"
    "; substitutions per team and match, 1 to 12\r\n"
    "Count=5\r\n"
    "; 1 = in every match; 0 = only when the game gives 3 or fewer (keeps a higher competition rule)\r\n"
    "Force=1\r\n";

std::wstring ModuleDir() {
    wchar_t path[MAX_PATH] = {};
    const DWORD len = GetModuleFileNameW(g_module, path, MAX_PATH);
    std::wstring dir(path, len);
    const size_t slash = dir.find_last_of(L"\\/");
    return slash == std::wstring::npos ? std::wstring() : dir.substr(0, slash + 1);
}

// Reads an integer key. Missing key -> fallback. Anything but digits -> error (logged), fallback.
int IniInt(const wchar_t* key, int fallback, int min, int max, bool& valid) {
    wchar_t buf[64] = {};
    GetPrivateProfileStringW(L"Substitutions", key, L"", buf, 64, g_ini_path.c_str());
    std::wstring text(buf);
    const size_t first = text.find_first_not_of(L" \t");
    if (first == std::wstring::npos) return fallback;
    text = text.substr(first, text.find_last_not_of(L" \t") - first + 1);
    bool digits = !text.empty() && text.size() <= 6;
    for (wchar_t c : text) digits = digits && c >= L'0' && c <= L'9';
    const int value = digits ? _wtoi(text.c_str()) : -1;
    if (!digits || value < min || value > max) {
        Log("ini error: [Substitutions] %ls=%ls - must be %d to %d", key, text.c_str(), min, max);
        valid = false;
        return fallback;
    }
    return value;
}

void LoadIni() {
    if (GetFileAttributesW(g_ini_path.c_str()) == INVALID_FILE_ATTRIBUTES) {
        if (FILE* f = _wfopen(g_ini_path.c_str(), L"wb")) {
            std::fwrite(kDefaultIni, 1, sizeof(kDefaultIni) - 1, f);
            std::fclose(f);
            Log("ini: %ls was missing - created with the defaults", g_ini_path.c_str());
        }
    }
    Settings s;
    s.enabled = IniInt(L"Enabled", 1, 0, 1, s.valid) != 0;
    s.count = IniInt(L"Count", 5, 1, 12, s.valid);
    s.force = IniInt(L"Force", 1, 0, 1, s.valid) != 0;
    g_settings = s;
    Log("ini: [Substitutions] Enabled=%d Count=%d Force=%d%s", s.enabled ? 1 : 0, s.count, s.force ? 1 : 0,
        s.valid ? "" : " (ini error - substitutions NOT changed)");
}

// ---------------------------------------------------------------------------------------------
// Patch
// ---------------------------------------------------------------------------------------------
bool IsReadable(const uint8_t* address, size_t size) {
    const uint8_t* end = address + size;
    const uint8_t* p = address;
    while (p < end) {
        MEMORY_BASIC_INFORMATION mbi = {};
        if (!VirtualQuery(p, &mbi, sizeof(mbi))) return false;
        if (mbi.State != MEM_COMMIT || (mbi.Protect & (PAGE_GUARD | PAGE_NOACCESS))) return false;
        const DWORD readable = PAGE_READONLY | PAGE_READWRITE | PAGE_WRITECOPY | PAGE_EXECUTE_READ |
                               PAGE_EXECUTE_READWRITE | PAGE_EXECUTE_WRITECOPY;
        if (!(mbi.Protect & readable)) return false;
        p = static_cast<const uint8_t*>(mbi.BaseAddress) + mbi.RegionSize;
    }
    return true;
}

// A 64 KB-aligned free spot above (then below) the hook, inside kStubSearchLimit.
uint8_t* AllocateStubPages(uint64_t hook) {
    for (int direction = 0; direction < 2; ++direction) {
        uint64_t candidate = (hook + 0xFFFF) & ~0xFFFFull;
        if (direction == 1) candidate = (hook & ~0xFFFFull) - 0x10000;
        while (direction == 0 ? candidate - hook < kStubSearchLimit : hook - candidate < kStubSearchLimit) {
            MEMORY_BASIC_INFORMATION mbi = {};
            if (!VirtualQuery(reinterpret_cast<void*>(candidate), &mbi, sizeof(mbi))) break;
            if (mbi.State == MEM_FREE && subs::InRel32Range(hook, candidate) && subs::InRel32Range(hook, candidate + 0x2000)) {
                void* p = VirtualAlloc(reinterpret_cast<void*>(candidate), 0x2000, MEM_RESERVE | MEM_COMMIT, PAGE_READWRITE);
                if (p) return static_cast<uint8_t*>(p);
            }
            if (direction == 0) {
                const uint64_t next = reinterpret_cast<uint64_t>(mbi.BaseAddress) + mbi.RegionSize;
                candidate = std::max<uint64_t>((next + 0xFFFF) & ~0xFFFFull, candidate + 0x10000);
            } else {
                const uint64_t base = reinterpret_cast<uint64_t>(mbi.AllocationBase ? mbi.AllocationBase : mbi.BaseAddress);
                candidate = std::min<uint64_t>((base & ~0xFFFFull) - 0x10000, candidate - 0x10000);
            }
        }
    }
    return nullptr;
}

// Every "NOT applied" exit of PatchThread ends here instead of returning: the thread sleeps for the
// rest of the session. A thread that ends during FIFA's first seconds frees its stack while the
// protector is still reading memory it listed a moment before, and the protector then reads freed
// memory -> DSN.dll's crash.dmp (startup-crash bisect 2026-12-07, docs/plugins-tab.md). One idle
// thread costs nothing; keeping it alive removes that event.
DWORD ParkThread() {
    for (;;) Sleep(INFINITE);
}

DWORD WINAPI PatchThread(LPVOID) {
    auto* exe = reinterpret_cast<uint8_t*>(GetModuleHandleW(nullptr));
    uint8_t* check = exe + subs::kCheckRva;
    uint8_t* hook = exe + subs::kHookRva;

    Log("waiting for the game to unpack exe+%X", subs::kHookRva);
    const ULONGLONG started = GetTickCount64();
    bool ready = false;
    while (GetTickCount64() - started < kUnpackTimeoutMs) {
        if (IsReadable(check, sizeof(subs::kOriginal))) {
            if (std::memcmp(check, subs::kOriginal, sizeof(subs::kOriginal)) == 0) {
                ready = true;
                break;
            }
            // Unpacked but already redirected (jmp + 5 nops, the rest original): another mod got there first.
            const size_t at = subs::kHookRva - subs::kCheckRva;
            if (hook[0] == 0xE9 && std::memcmp(hook + 5, "\x90\x90\x90\x90\x90", 5) == 0 &&
                std::memcmp(check, subs::kOriginal, at) == 0 &&
                std::memcmp(hook + subs::kHookSize, subs::kOriginal + at + subs::kHookSize,
                            sizeof(subs::kOriginal) - at - subs::kHookSize) == 0) {
                Log("NOT applied: exe+%X is already patched by another mod (dinput8 L9 with [Wechsel] Aktiv=1?)",
                    subs::kHookRva);
                return ParkThread();
            }
        }
        Sleep(kUnpackPollMs);
    }
    if (!ready) {
        Log("NOT applied: exe+%X never showed the original bytes in %lu s (other fifa16.exe build, or another mod changed it)",
            subs::kHookRva, kUnpackTimeoutMs / 1000);
        return ParkThread();
    }
    Log("game unpacked after %llu ms", GetTickCount64() - started);

    uint8_t* stub = AllocateStubPages(reinterpret_cast<uint64_t>(hook));
    if (!stub) {
        Log("NOT applied: no free page for the code within 2 GB of fifa16.exe");
        return ParkThread();
    }
    uint8_t* ring = stub + 0x1000;  // data page, stays PAGE_READWRITE
    std::memset(stub, 0xCC, 0x1000);
    const size_t stub_size = subs::BuildStub(stub, reinterpret_cast<uint64_t>(ring),
                                             reinterpret_cast<uint64_t>(exe + subs::kReturnRva),
                                             g_settings.count, g_settings.force);
    DWORD old = 0;
    if (!VirtualProtect(stub, 0x1000, PAGE_EXECUTE_READ, &old)) {
        Log("NOT applied: VirtualProtect (code page) error %lu", GetLastError());
        return ParkThread();
    }
    FlushInstructionCache(GetCurrentProcess(), stub, stub_size);

    uint8_t patch[subs::kHookSize];
    subs::BuildHook(patch, reinterpret_cast<uint64_t>(hook), reinterpret_cast<uint64_t>(stub));
    if (!VirtualProtect(hook, subs::kHookSize, PAGE_EXECUTE_READWRITE, &old)) {
        Log("NOT applied: VirtualProtect exe+%X error %lu", subs::kHookRva, GetLastError());
        return ParkThread();
    }
    std::memcpy(hook, patch, subs::kHookSize);
    DWORD restored = 0;
    VirtualProtect(hook, subs::kHookSize, old, &restored);
    FlushInstructionCache(GetCurrentProcess(), hook, subs::kHookSize);
    if (std::memcmp(hook, patch, subs::kHookSize) != 0) {
        Log("NOT applied: read-back of exe+%X differs", subs::kHookRva);
        return ParkThread();
    }
    Log("applied: exe+%X -> %d substitutions per team and match, %s (kick-off default was 3), code at %p",
        subs::kHookRva, g_settings.count,
        g_settings.force ? "in every match" : "only when the game gives 3 or fewer", static_cast<void*>(stub));

    // Copy the stub's events into the log; note once if something overwrites the patch.
    volatile LONG* counter = reinterpret_cast<volatile LONG*>(ring + subs::kRingCounterOffset);
    LONG seen = 0;
    bool intact = true;
    for (;;) {
        Sleep(1000);
        const LONG now = *counter;
        if (now - seen > subs::kRingEntries) {
            Log("%ld match-build events lost (ring of %d)", now - subs::kRingEntries - seen, subs::kRingEntries);
            seen = now - subs::kRingEntries;
        }
        for (; seen < now; ++seen) {
            subs::RingEntry e;
            std::memcpy(&e, ring + subs::kRingFirstEntry + (seen & (subs::kRingEntries - 1)) * sizeof(subs::RingEntry),
                        sizeof(e));
            // Team number and "block field +80" are printed as L9 prints them (meaning not researched).
            Log("match build, team %d: game gives %d substitutions -> %d%s (block field +80 = %lu)",
                e.team_index + 1, e.game_value, e.value_set,
                e.game_value == e.value_set ? " (unchanged)" : "", e.block_field);
        }
        const bool still = std::memcmp(hook, patch, subs::kHookSize) == 0;
        if (still != intact) {
            Log(still ? "patch at exe+%X is back" : "patch at exe+%X was overwritten by something else", subs::kHookRva);
            intact = still;
        }
    }
}

bool IsFifa16Process() {
    wchar_t path[MAX_PATH] = {};
    const DWORD len = GetModuleFileNameW(nullptr, path, MAX_PATH);
    std::wstring exe(path, len);
    const size_t slash = exe.find_last_of(L"\\/");
    if (slash != std::wstring::npos) exe = exe.substr(slash + 1);
    return _wcsicmp(exe.c_str(), L"fifa16.exe") == 0;
}

void Start() {
    if (!IsFifa16Process()) return;  // the Plugin Loader may run in other processes (ANY_PROCESS=1)
    InitializeCriticalSection(&g_log_lock);
    g_start_tick = GetTickCount64();
    const std::wstring dir = ModuleDir();
    g_ini_path = dir + L"SERVER16_Subs.ini";
    g_log_path = dir + L"SERVER16_Subs.log";
    g_log = _wfopen(g_log_path.c_str(), L"w");
    Log("SERVER16_Subs v%s loaded (built " __DATE__ " " __TIME__ ")", kVersion);
    LoadIni();
    if (!g_settings.valid) return;
    if (!g_settings.enabled) {
        Log("off (Enabled=0): FIFA's own substitution rules");
        return;
    }
    if (HANDLE thread = CreateThread(nullptr, 0, PatchThread, nullptr, 0, nullptr)) {
        CloseHandle(thread);
    } else {
        Log("NOT applied: CreateThread error %lu", GetLastError());
    }
}

}  // namespace

BOOL APIENTRY DllMain(HMODULE module, DWORD reason, LPVOID) {
    if (reason == DLL_PROCESS_ATTACH) {
        g_module = module;
        DisableThreadLibraryCalls(module);
        Start();
    }
    return TRUE;
}
