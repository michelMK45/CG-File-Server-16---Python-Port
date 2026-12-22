// rich_typing.cpp - the thread and the keyboard hook of rich_typing.h.
//
// One thread, asleep on an event while no search field is active. Awake it pumps messages (a low-level hook runs on
// the thread that installed it) and looks every kCheckMs whether the hook is still needed, so a menu that dies in any
// way never leaves it installed. The hook procedure takes no lock, allocates little and never calls out: it queues
// the key and posts a message to its own thread, which turns it into text and applies it.

#include <windows.h>

#include <utility>
#include <vector>

#include "rich_rml_dx11.h"  // rich::Log
#include "rich_typing.h"

namespace {

constexpr DWORD kCheckMs = 100;

struct RawKey {
    unsigned vk, scan;
    bool shift, altgr, caps;
};

std::function<bool()> g_wants;
std::function<void(const bridge::TypedKey&)> g_typed;
HANDLE g_wake = nullptr;
HHOOK g_hook = nullptr;              // typing thread only, as everything below
rich_typing::KeyFilter g_filter;
std::vector<RawKey> g_queue;
unsigned long long g_last_eaten_ms = 0;

bool Down(int vk) { return (GetAsyncKeyState(vk) & 0x8000) != 0; }

LRESULT CALLBACK HookProc(int code, WPARAM wparam, LPARAM lparam) {
    if (code == HC_ACTION) {
        const KBDLLHOOKSTRUCT& k = *reinterpret_cast<const KBDLLHOOKSTRUCT*>(lparam);
        const bool ctrl = Down(VK_CONTROL), alt = Down(VK_MENU);
        bool typed = false;
        const bool eat = g_filter.Event(k.vkCode, wparam == WM_KEYDOWN || wparam == WM_SYSKEYDOWN, ctrl, alt,
                                        Down(VK_LWIN) || Down(VK_RWIN), &typed);
        if (typed) {
            g_queue.push_back({k.vkCode, k.scanCode, Down(VK_SHIFT), ctrl && alt, (GetKeyState(VK_CAPITAL) & 1) != 0});
            PostThreadMessageW(GetCurrentThreadId(), WM_APP, 0, 0);
        }
        if (eat) {
            g_last_eaten_ms = GetTickCount64();
            return 1;
        }
    }
    return CallNextHookEx(nullptr, code, wparam, lparam);
}

// the key's text in the layout of FIFA's window, without touching its dead-key state (flag 4)
std::string TextOf(const RawKey& key) {
    BYTE state[256] = {};
    if (key.shift) state[VK_SHIFT] = 0x80;
    if (key.altgr) state[VK_CONTROL] = state[VK_MENU] = 0x80;
    if (key.caps) state[VK_CAPITAL] = 1;
    const HKL layout = GetKeyboardLayout(GetWindowThreadProcessId(GetForegroundWindow(), nullptr));
    wchar_t wide[8] = {};
    const int n = ToUnicodeEx(key.vk, key.scan, state, wide, 8, 4, layout);
    if (n <= 0) return std::string();  // a dead key alone: the letter after it comes plain, which the search accepts
    char utf8[32] = {};
    const int bytes = WideCharToMultiByte(CP_UTF8, 0, wide, n, utf8, sizeof(utf8), nullptr, nullptr);
    return std::string(utf8, bytes > 0 ? static_cast<size_t>(bytes) : 0);
}

void Apply() {
    std::vector<RawKey> keys;
    keys.swap(g_queue);
    for (const RawKey& key : keys) {
        bridge::TypedKey typed;
        if (key.vk == VK_BACK) {
            typed.kind = bridge::TypedKey::Erase;
        } else if (key.vk == VK_RETURN || key.vk == VK_ESCAPE) {
            typed.kind = bridge::TypedKey::Done;
        } else {
            typed.utf8 = TextOf(key);
            if (typed.utf8.empty()) continue;
        }
        g_typed(typed);
    }
}

bool FifaInFront() {
    DWORD pid = 0;
    GetWindowThreadProcessId(GetForegroundWindow(), &pid);
    return pid == GetCurrentProcessId();
}

void SetHook(bool on, bool wants) {
    if (on == (g_hook != nullptr)) return;
    if (on) {
        g_filter = rich_typing::KeyFilter();
        for (unsigned vk = 8; vk < 256; ++vk) {
            if (Down(static_cast<int>(vk))) g_filter.Held(vk);
        }
        g_hook = SetWindowsHookExW(WH_KEYBOARD_LL, HookProc, GetModuleHandleW(nullptr), 0);
        static bool logged = false;
        if (g_hook) {
            rich::Log("[Rich] typing on");
        } else if (!logged) {
            logged = true;
            rich::Log("[Rich] typing: no keyboard hook (err=%lu); the on-screen keyboard still works", GetLastError());
        }
    } else {
        UnhookWindowsHookEx(g_hook);
        g_hook = nullptr;
        g_queue.clear();
        rich::Log("[Rich] typing off (%s)", wants ? "FIFA is not in front" : "the field closed");
    }
}

DWORD WINAPI TypingThread(LPVOID) {
    MSG msg;
    PeekMessageW(&msg, nullptr, 0, 0, PM_NOREMOVE);  // makes this thread's message queue
    for (;;) {
        WaitForSingleObject(g_wake, INFINITE);
        for (;;) {
            bool wants = false;
            try {
                Apply();
                wants = g_wants();
            } catch (...) {
            }
            const bool front = FifaInFront();
            const bool drain =
                !wants && g_hook && rich_typing::DrainNeeded(g_filter.Idle(), front, g_last_eaten_ms, GetTickCount64());
            g_filter.Drain(!wants);
            SetHook(rich_typing::HookNeeded(wants, front) || drain, wants);
            if (!wants && !drain) break;
            MsgWaitForMultipleObjects(0, nullptr, FALSE, kCheckMs, QS_ALLINPUT);
            while (PeekMessageW(&msg, nullptr, 0, 0, PM_REMOVE)) {
            }
        }
    }
}

}  // namespace

bool rich_typing::Start(std::function<bool()> wants, std::function<void(const bridge::TypedKey&)> typed) {
    g_wants = std::move(wants);
    g_typed = std::move(typed);
    g_wake = CreateEventW(nullptr, FALSE, FALSE, nullptr);
    if (!g_wake) return false;
    HANDLE thread = CreateThread(nullptr, 0, TypingThread, nullptr, 0, nullptr);
    if (!thread) return false;
    CloseHandle(thread);
    return true;
}

void rich_typing::Wake() {
    if (g_wake) SetEvent(g_wake);
}
