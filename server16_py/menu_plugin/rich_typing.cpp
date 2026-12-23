// rich_typing.cpp - the thread of rich_typing.h and the device reads.
//
// One thread, asleep on an event while no search field is active. Awake it looks at the text keys every kPassMs; it
// goes back to sleep once the field closed (by any path: RichWantsTyping) and its keys were released.

#include <windows.h>
#include <xinput.h>

#include <atomic>
#include <string>
#include <utility>

#include "rich_keyblock.h"
#include "rich_rml_dx11.h"  // rich::Log
#include "rich_typing.h"

namespace {

constexpr DWORD kPassMs = 8;

std::function<bool()> g_wants;
std::function<void(const bridge::TypedKey&)> g_typed;
HANDLE g_wake = nullptr;
std::atomic<bool> g_active{false};

bool Down(int vk) { return (GetAsyncKeyState(vk) & 0x8000) != 0; }

bool FifaInFront() {
    DWORD pid = 0;
    GetWindowThreadProcessId(GetForegroundWindow(), &pid);
    return pid == GetCurrentProcessId();
}

// the key's text in the layout of FIFA's window, without touching its dead-key state (flag 4)
std::string TextOf(unsigned vk, bool altgr) {
    BYTE state[256] = {};
    if (Down(VK_SHIFT)) state[VK_SHIFT] = 0x80;
    if (altgr) state[VK_CONTROL] = state[VK_MENU] = 0x80;
    if (GetKeyState(VK_CAPITAL) & 1) state[VK_CAPITAL] = 1;
    const HKL layout = GetKeyboardLayout(GetWindowThreadProcessId(GetForegroundWindow(), nullptr));
    wchar_t wide[8] = {};
    const int n = ToUnicodeEx(vk, MapVirtualKeyExW(vk, MAPVK_VK_TO_VSC, layout), state, wide, 8, 4, layout);
    if (n <= 0) return std::string();  // a dead key alone: the letter after it comes plain, which the search accepts
    char utf8[32] = {};
    const int bytes = WideCharToMultiByte(CP_UTF8, 0, wide, n, utf8, sizeof(utf8), nullptr, nullptr);
    return std::string(utf8, bytes > 0 ? static_cast<size_t>(bytes) : 0);
}

// one look at every text key; returns how many were typed
int Pass(rich_typing::KeyPoller& poller) {
    int typed = 0;
    const bool ctrl = Down(VK_CONTROL), alt = Down(VK_MENU), win = Down(VK_LWIN) || Down(VK_RWIN);
    const unsigned long long now = GetTickCount64();
    for (unsigned vk = 8; vk < 256; ++vk) {
        if (!rich_typing::Takes(vk, false, false, false)) continue;
        const SHORT level = GetAsyncKeyState(static_cast<int>(vk));
        if (!poller.Step(vk, (level & 0x8000) != 0, (level & 1) != 0, rich_typing::Takes(vk, ctrl, alt, win), now))
            continue;
        bridge::TypedKey key;
        if (vk == rich_typing::kVkBack) {
            key.kind = bridge::TypedKey::Erase;
        } else if (vk == rich_typing::kVkReturn || vk == rich_typing::kVkEscape) {
            key.kind = bridge::TypedKey::Done;
        } else {
            key.utf8 = TextOf(vk, ctrl && alt);
            if (key.utf8.empty()) continue;
        }
        g_typed(key);
        ++typed;
    }
    poller.EndPass();
    return typed;
}

DWORD WINAPI TypingThread(LPVOID) {
    rich_typing::KeyPoller poller;
    for (;;) {
        WaitForSingleObject(g_wake, INFINITE);
        bool reading = false;
        int typed = 0;
        for (;;) {
            bool wants = false;
            try {
                wants = g_wants();
                const bool front = FifaInFront();
                if (wants && front) {
                    if (!reading) {
                        reading = true;
                        g_active = true;
                        poller.Reset();
                        rich_keyblock::Block(true);
                        rich::Log("[Rich] typing on");
                    }
                    typed += Pass(poller);
                } else if (reading) {
                    reading = false;
                    rich::Log("[Rich] typing off (%s), %d keys", wants ? "FIFA is not in front" : "the field closed",
                              typed);  // never which keys
                    typed = 0;
                }
                if (!wants && (!front || !rich_typing::TextKeyDown())) break;
            } catch (...) {
                break;
            }
            Sleep(kPassMs);
        }
        rich_keyblock::Block(false);  // the last key was released: FIFA never sees its end either
        g_active = false;
    }
}

using XInputGetStateFn = DWORD(WINAPI*)(DWORD, XINPUT_STATE*);

XInputGetStateFn LoadXInput() {
    for (const wchar_t* name : {L"xinput1_4.dll", L"xinput1_3.dll", L"xinput9_1_0.dll"}) {
        if (HMODULE dll = LoadLibraryW(name)) {
            if (FARPROC fn = GetProcAddress(dll, "XInputGetState")) return reinterpret_cast<XInputGetStateFn>(fn);
        }
    }
    return nullptr;
}

bool PadHolds(const XINPUT_GAMEPAD& p, bridge::Hold hold) {
    constexpr int kStick = 16000, kTrigger = 100;
    switch (hold) {
    case bridge::Hold::Up: return (p.wButtons & XINPUT_GAMEPAD_DPAD_UP) != 0 || p.sThumbLY > kStick;
    case bridge::Hold::Down: return (p.wButtons & XINPUT_GAMEPAD_DPAD_DOWN) != 0 || p.sThumbLY < -kStick;
    case bridge::Hold::Left: return (p.wButtons & XINPUT_GAMEPAD_DPAD_LEFT) != 0 || p.sThumbLX < -kStick;
    case bridge::Hold::Right: return (p.wButtons & XINPUT_GAMEPAD_DPAD_RIGHT) != 0 || p.sThumbLX > kStick;
    case bridge::Hold::PageUp: return p.bLeftTrigger > kTrigger;
    case bridge::Hold::PageDown: return p.bRightTrigger > kTrigger;
    default: return false;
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

bool rich_typing::Active() { return g_active; }

bool rich_typing::TextKeyDown() {
    for (unsigned vk = 8; vk < 256; ++vk) {
        if (Takes(vk, false, false, false) && Down(static_cast<int>(vk))) return true;
    }
    return false;
}

bool rich_typing::AnyKeyDown() {
    for (int vk = 8; vk < 0xFF; ++vk) {
        if ((vk < 0xC3 || vk > 0xDA) && Down(vk)) return true;  // C3-DA: Windows' names for a controller's buttons
    }
    return false;
}

bool rich_typing::PadConnected() {
    const XInputGetStateFn get_state = LoadXInput();
    XINPUT_STATE state = {};
    for (DWORD i = 0; get_state && i < 4; ++i) {
        if (get_state(i, &state) == ERROR_SUCCESS) return true;
    }
    return false;
}

// Render thread only. An empty XInput slot is slow to ask: they are looked for once per hold.
bool rich_typing::HoldDown(bridge::Hold hold) {
    static bridge::Hold last = bridge::Hold::None;
    static DWORD slots = 0;
    if (hold == bridge::Hold::None) {
        last = hold;
        return false;
    }
    if (!FifaInFront()) return false;
    const int arrow = hold == bridge::Hold::Up     ? VK_UP
                      : hold == bridge::Hold::Down ? VK_DOWN
                      : hold == bridge::Hold::Left ? VK_LEFT
                      : hold == bridge::Hold::Right ? VK_RIGHT
                                                    : 0;
    if (arrow && Down(arrow)) return true;
    static const XInputGetStateFn get_state = LoadXInput();
    if (!get_state) return false;
    const bool look = hold != last;
    if (look) slots = 0;
    last = hold;
    for (DWORD i = 0; i < 4; ++i) {
        if (!look && !(slots & (1u << i))) continue;
        XINPUT_STATE state = {};
        if (get_state(i, &state) != ERROR_SUCCESS) continue;
        slots |= 1u << i;
        if (PadHolds(state.Gamepad, hold)) return true;
    }
    return false;
}
