// SERVER16_Menu.cpp - FIFA Plugin Loader plugin (plugins\SERVER16_Menu.asi), ION bridge spike.
//
// What it does in FIFA 16 (x64):
//   - DllMain only records paths, initialises the locks and starts one worker thread (nothing is logged under
//     the loader lock).
//   - The worker truncates SERVER16_Menu.log, reads SERVER16_Menu.ini ([Menu] Enabled=1 default) and calls
//     bridge::TryArm every 250 ms (1 s once our native is registered). TryArm does all checks and, only when
//     every one passes, the single 8-byte write obj+0x40 = &Trampoline (see bridge_arm.h).
//   - Trampoline: the first time FIFA's Apt calls ION_Settings.GetCurrentLanguageCode, bridge::OnFirstCall puts
//     the original pointer back and registers ION_Settings.CGFS16Call with FIFA's own StubApt_70/69; the call is
//     then forwarded unchanged to the original native.
//   - CGFS16Call(request) reads its string argument (StubApt_66/30 + EAStringC::GetInternalBuffer), answers it
//     with bridge::Answer and returns a new Apt string (StubApt_161).
// Pure logic lives in bridge_core.h / bridge_arm.h (tested by bridge_core_test.cpp); this file is Win32 glue.
//
// Build: build.bat in this folder -> build\menu_plugin\SERVER16_Menu.asi (not bundled in build_exe.bat).

#define WIN32_LEAN_AND_MEAN
#define _CRT_SECURE_NO_WARNINGS
#define NOMINMAX
#include <windows.h>

#include <cstdarg>
#include <cstdint>
#include <cstdio>
#include <cstring>
#include <functional>
#include <string>

#include "bridge_arm.h"
#include "bridge_core.h"

namespace {

// FIFA calls a native's C function through the native-function object; the exact register arguments do not
// matter to us (bridge study): the trampoline forwards RCX/RDX/R8/R9 unchanged and returns RAX unchanged.
using NativeFn = void* (*)(void*, void*, void*, void*);

// FIFA's Apt helpers. We call the implementations (TryArm verified each StubApt_N jumps there).
using Apt70Fn = void* (*)(void* c_function);                               // new native-function Apt object
using Apt69Fn = void (*)(void* object, const char* name, void* value);     // object.name = value
using Apt66Fn = void* (*)(int index);                                      // native argument `index` (0 = first)
using Apt30Fn = void* (*)(void* value);                                    // unwrap a value
using Apt161Fn = void* (*)(const void* holder);                            // new Apt string from *(char**)holder
using GetBufferFn = const char* (*)(const void* eastring);                 // EAStringC::GetInternalBuffer

constexpr uint64_t kImpl70 = 0x143a751d0ull;
constexpr uint64_t kImpl69 = 0x143a88db0ull;
constexpr uint64_t kImpl66 = 0x143a7b380ull;
constexpr uint64_t kImpl30 = 0x143a95a10ull;
constexpr uint64_t kImpl161 = 0x144507fe0ull;
// Must be the very implementations TryArm checks.
static_assert(bridge::addr::kStubs[0].impl == kImpl70, "StubApt_70 impl");
static_assert(bridge::addr::kStubs[1].impl == kImpl69, "StubApt_69 impl");
static_assert(bridge::addr::kStubs[2].impl == kImpl66, "StubApt_66 impl");
static_assert(bridge::addr::kStubs[3].impl == kImpl30, "StubApt_30 impl");
static_assert(bridge::addr::kStubs[4].impl == kImpl161, "StubApt_161 impl");

constexpr const char* kNativeName = "CGFS16Call";
constexpr DWORD kPollMs = 250;
constexpr DWORD kPollRegisteredMs = 1000;
constexpr ULONGLONG kMismatchGiveUpMs = 10ull * 60 * 1000;
constexpr int kLoggedRequests = 20;
constexpr size_t kLoggedRequestChars = 120;

wchar_t g_log_path[MAX_PATH] = {};
wchar_t g_ini_path[MAX_PATH] = {};
FILE* g_log = nullptr;
CRITICAL_SECTION g_log_lock;
ULONGLONG g_start_tick = 0;

CRITICAL_SECTION g_state_lock;  // guards g_state and g_registered_ok (worker's TryArm, trampoline's OnFirstCall)
bridge::ArmState g_state;
bridge::Addrs g_addrs{0};
bool g_registered_ok = false;
GetBufferFn g_get_buffer = nullptr;  // set by the worker before the first TryArm
volatile LONG g_calls = 0;
volatile LONG g_exception_logged = 0;

void Log(const char* fmt, ...) {
    EnterCriticalSection(&g_log_lock);
    if (g_log) {
        const ULONGLONG ms = GetTickCount64() - g_start_tick;
        std::fprintf(g_log, "[%7llu.%03llu] ", ms / 1000, ms % 1000);
        va_list args;
        va_start(args, fmt);
        std::vfprintf(g_log, fmt, args);
        va_end(args);
        std::fputc('\n', g_log);
        std::fflush(g_log);
    }
    LeaveCriticalSection(&g_log_lock);
}

unsigned long long Hex(uint64_t v) { return static_cast<unsigned long long>(v); }

// ---- memory -------------------------------------------------------------------------------------------------

bool IsReadable(const void* address, size_t size) {
    const uint8_t* p = static_cast<const uint8_t*>(address);
    const uint8_t* end = p + size;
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

// No C++ objects here (__try): the page can still be freed between VirtualQuery and the copy.
bool SafeCopy(void* dst, const void* src, size_t n) {
    __try {
        std::memcpy(dst, src, n);
    } __except (EXCEPTION_EXECUTE_HANDLER) {
        return false;
    }
    return true;
}

volatile LONG g_write_refusal_logged = 0;

// The 8-byte slot must lie inside one committed, non-guard, read-write region (a heap data page).
bool IsWritableSlot(uint64_t addr) {
    MEMORY_BASIC_INFORMATION mbi = {};
    if (!VirtualQuery(reinterpret_cast<const void*>(addr), &mbi, sizeof(mbi))) return false;
    if (mbi.State != MEM_COMMIT || (mbi.Protect & PAGE_GUARD)) return false;
    const DWORD prot = mbi.Protect & 0xFF;
    if (prot != PAGE_READWRITE && prot != PAGE_EXECUTE_READWRITE) return false;
    const uint64_t begin = reinterpret_cast<uint64_t>(mbi.BaseAddress);
    return addr >= begin && addr + 8 <= begin + mbi.RegionSize;
}

// No C++ objects here (__try). 0 or the exception code.
DWORD SehExchange64(uint64_t addr, uint64_t value) {
    __try {
        InterlockedExchange64(reinterpret_cast<volatile LONG64*>(addr), static_cast<LONG64>(value));
    } __except (EXCEPTION_EXECUTE_HANDLER) {
        return GetExceptionCode();
    }
    return 0;
}

struct RealMem : bridge::Mem {
    bool Read64(uint64_t addr, uint64_t* out) override { return Read8(addr, reinterpret_cast<uint8_t*>(out), 8); }
    bool Read8(uint64_t addr, uint8_t* out, size_t n) override {
        const void* p = reinterpret_cast<const void*>(addr);
        return addr != 0 && IsReadable(p, n) && SafeCopy(out, p, n);
    }
    void Write64(uint64_t addr, uint64_t value) override {
        if (addr == 0 || (addr & 7) != 0) {  // TryArm only writes the aligned heap slot obj+0x40
            Log("write refused: unaligned or null address 0x%llx", Hex(addr));
            return;
        }
        const char* why = IsWritableSlot(addr) ? nullptr : "slot not committed read-write memory";
        DWORD code = 0;
        if (!why && (code = SehExchange64(addr, value)) != 0) why = "exception during the exchange";
        if (why && InterlockedExchange(&g_write_refusal_logged, 1) == 0)
            Log("write refused at 0x%llx: %s (0x%08lX); nothing written", Hex(addr), why, code);
    }
    uint64_t Export(const char* name) override {
        return reinterpret_cast<uint64_t>(GetProcAddress(GetModuleHandleW(nullptr), name));
    }
};
RealMem g_mem;

template <typename T>
T Fifa(uint64_t absolute) {
    return reinterpret_cast<T>(bridge::detail::Rebase(g_addrs, absolute));
}

// ---- CGFS16Call ---------------------------------------------------------------------------------------------

// Reads native argument 0 as text ("" when missing or not a string). No C++ objects (__try). 0 or the
// exception code.
DWORD SehReadRequest(const char** out) {
    __try {
        const char* text = "";
        void* v = Fifa<Apt66Fn>(kImpl66)(0);
        if (v && ((*reinterpret_cast<const uint32_t*>(static_cast<char*>(v) + 8) >> 4) & 1) && g_get_buffer) {
            char* unwrapped = static_cast<char*>(Fifa<Apt30Fn>(kImpl30)(v));
            const char* buf = unwrapped ? g_get_buffer(unwrapped + 0x10) : nullptr;
            if (buf) text = buf;
        }
        *out = text;
        return 0;
    } __except (EXCEPTION_EXECUTE_HANDLER) {
        return GetExceptionCode();
    }
}

// Wraps `text` (NUL-terminated, owned by the caller until this returns) into a new Apt string.
DWORD SehMakeAptString(const char* text, void** out) {
    __try {
        struct Holder {
            const char* p;
        } holder{text};
        *out = Fifa<Apt161Fn>(kImpl161)(&holder);
        return 0;
    } __except (EXCEPTION_EXECUTE_HANDLER) {
        return GetExceptionCode();
    }
}

void LogRequest(const std::string& request) {
    const LONG n = InterlockedIncrement(&g_calls);
    if (n <= kLoggedRequests) {
        std::string shown = request.substr(0, kLoggedRequestChars);
        for (char& c : shown)
            if (static_cast<unsigned char>(c) < 0x20) c = '.';
        Log("CGFS16Call #%ld: '%s'%s (%zu bytes)", n, shown.c_str(), request.size() > kLoggedRequestChars ? "..." : "",
            request.size());
    } else if (n % 100 == 0) {
        Log("CGFS16Call: %ld requests so far", n);
    }
}

void LogExceptionOnce(const char* where, DWORD code) {
    if (InterlockedExchange(&g_exception_logged, 1) == 0) Log("exception 0x%08lX in CGFS16Call (%s)", code, where);
}

// ION_Settings.CGFS16Call(request): FIFA's Apt VM calls this on its own thread, only after registration.
void* CGFS16Call(void*, void*, void*, void*) {
    std::string answer;  // alive until StubApt_161 has copied it
    const char* text = "";
    DWORD code = SehReadRequest(&text);
    if (code) {
        LogExceptionOnce("reading the request", code);
        answer = "ERR|exception";
    } else {
        try {  // /EHa: also catches a fault while reading `text`
            const std::string request(text);
            LogRequest(request);
            answer = bridge::Answer(request);
        } catch (...) {
            LogExceptionOnce("answering", 0);
            answer = "ERR|exception";
        }
    }
    void* result = nullptr;
    code = SehMakeAptString(answer.c_str(), &result);
    if (code) {
        LogExceptionOnce("StubApt_161", code);
        return nullptr;
    }
    return result;
}

// ---- registration and trampoline ----------------------------------------------------------------------------

DWORD SehRegister(uint64_t ion, void** native_out) {
    __try {
        void* native = Fifa<Apt70Fn>(kImpl70)(reinterpret_cast<void*>(&CGFS16Call));
        *native_out = native;
        if (native) Fifa<Apt69Fn>(kImpl69)(reinterpret_cast<void*>(ion), kNativeName, native);
        return 0;
    } __except (EXCEPTION_EXECUTE_HANDLER) {
        return GetExceptionCode();
    }
}

// Runs inside OnFirstCall, under g_state_lock, on FIFA's Apt thread, after the slot was restored.
bool RegisterNative() {
    const uint64_t ion = g_state.ion;
    void* native = nullptr;
    const DWORD code = SehRegister(ion, &native);
    if (code) {
        Log("registration raised exception 0x%08lX (ion 0x%llx); no retry for this ion", code, Hex(ion));
        return false;
    }
    if (!native) {
        Log("registration failed: StubApt_70 returned null (ion 0x%llx); no retry for this ion", Hex(ion));
        return false;
    }
    g_registered_ok = true;
    Log("registered ION_Settings.%s (ion 0x%llx, native object 0x%llx)", kNativeName, Hex(ion),
        Hex(reinterpret_cast<uint64_t>(native)));
    return true;
}

const std::function<bool()> g_register_fn = &RegisterNative;

// Written into obj+0x40 by TryArm. Same signature as the original native; forwards everything unchanged.
void* Trampoline(void* a, void* b, void* c, void* d) {
    EnterCriticalSection(&g_state_lock);
    const bool was_armed = g_state.armed;
    const uint64_t orig = bridge::OnFirstCall(g_mem, g_addrs, g_state, g_register_fn);
    LeaveCriticalSection(&g_state_lock);
    if (was_armed) Log("trampoline: first call, original pointer 0x%llx restored", Hex(orig));
    return reinterpret_cast<NativeFn>(orig)(a, b, c, d);
}

// ---- worker -------------------------------------------------------------------------------------------------

const char* ResultName(bridge::ArmResult r) {
    switch (r) {
        case bridge::ArmResult::NotReady: return "NotReady (ION_Settings not built yet)";
        case bridge::ArmResult::Mismatch: return "Mismatch";
        case bridge::ArmResult::Armed: return "Armed";
        case bridge::ArmResult::AlreadyDone: return "AlreadyDone";
    }
    return "?";
}

void OpenLog() {
    g_log = _wfopen(g_log_path, L"w");  // truncated at every start
}

DWORD WINAPI Worker(LPVOID) {
    OpenLog();
    Log("SERVER16_Menu.asi loaded, bridge version %s", bridge::kVersion);
    if (GetPrivateProfileIntW(L"Menu", L"Enabled", 1, g_ini_path) == 0) {
        Log("disabled by ini ([Menu] Enabled=0)");
        return 0;
    }
    g_addrs.base = reinterpret_cast<uint64_t>(GetModuleHandleW(nullptr));
    g_get_buffer = reinterpret_cast<GetBufferFn>(g_mem.Export(bridge::addr::kGetInternalBufferName));
    Log("exe base 0x%llx, polling every %lu ms", Hex(g_addrs.base), kPollMs);

    bool have_last = false;
    bridge::ArmResult last = bridge::ArmResult::NotReady;
    std::string last_why;
    ULONGLONG mismatch_since = 0;
    const uint64_t trampoline = reinterpret_cast<uint64_t>(&Trampoline);
    for (;;) {
        EnterCriticalSection(&g_state_lock);
        const bridge::ArmResult r = bridge::TryArm(g_mem, g_addrs, g_state, trampoline);
        const bridge::ArmState st = g_state;
        const bool registered = g_registered_ok;
        LeaveCriticalSection(&g_state_lock);
        // TryArm only sets `why` on Mismatch; NotReady returns early and would show a stale one.
        const std::string why = r == bridge::ArmResult::Mismatch ? st.why : std::string();

        if (r == bridge::ArmResult::Armed) {
            Log("Armed: ion=0x%llx obj=0x%llx orig=0x%llx trampoline=0x%llx", Hex(st.ion), Hex(st.obj),
                Hex(st.orig), Hex(st.trampoline));
        } else if (!have_last || r != last || why != last_why) {
            Log("TryArm: %s%s%s", ResultName(r), why.empty() ? "" : ": ", why.c_str());
        }
        have_last = true;
        last = r;
        last_why = why;

        if (r == bridge::ArmResult::Mismatch) {
            const ULONGLONG now = GetTickCount64();
            if (mismatch_since == 0) mismatch_since = now;
            if (now - mismatch_since >= kMismatchGiveUpMs) {
                Log("giving up: 10 minutes of continuous Mismatch (%s); nothing was written", st.why.c_str());
                return 0;
            }
        } else {
            mismatch_since = 0;
        }
        Sleep(registered ? kPollRegisteredMs : kPollMs);
    }
}

void Start(HMODULE module) {
    InitializeCriticalSection(&g_log_lock);
    InitializeCriticalSection(&g_state_lock);
    g_start_tick = GetTickCount64();

    wchar_t path[MAX_PATH] = {};
    const DWORD n = GetModuleFileNameW(module, path, MAX_PATH);
    if (n == 0 || n >= MAX_PATH) return;  // no log, no ini: do nothing at all
    std::wstring base(path, n);
    const size_t dot = base.find_last_of(L'.');
    const size_t slash = base.find_last_of(L"\\/");
    if (dot != std::wstring::npos && (slash == std::wstring::npos || dot > slash)) base.resize(dot);
    if (base.size() + 5 > MAX_PATH) return;
    wcscpy(g_log_path, (base + L".log").c_str());  // SERVER16_Menu.asi -> SERVER16_Menu.log, next to the .asi
    wcscpy(g_ini_path, (base + L".ini").c_str());

    if (HANDLE thread = CreateThread(nullptr, 0, Worker, nullptr, 0, nullptr)) CloseHandle(thread);
}

}  // namespace

BOOL APIENTRY DllMain(HMODULE module, DWORD reason, LPVOID) {
    if (reason == DLL_PROCESS_ATTACH) {
        DisableThreadLibraryCalls(module);
        Start(module);
    }
    return TRUE;
}
