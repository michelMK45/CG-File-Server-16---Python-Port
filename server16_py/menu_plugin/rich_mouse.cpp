// rich_mouse.cpp - see rich_mouse.h.

#include <windows.h>

#include <atomic>
#include <cstdlib>

#include "rich_keyblock.h"
#include "rich_mouse.h"

namespace {

constexpr unsigned long long kPointerMs = 3000;  // our pointer goes away when the mouse rests (pad players)

bool g_first = true;
POINT g_last = {};
bool g_left = false;
std::atomic<unsigned long long> g_used_ms{0};

bool Down() {  // the main button, as Windows is set up
    const int vk = GetSystemMetrics(SM_SWAPBUTTON) ? VK_RBUTTON : VK_LBUTTON;
    return (GetAsyncKeyState(vk) & 0x8000) != 0 || rich_keyblock::MainButtonSeen();
}

}  // namespace

void rich_mouse::Reset() { g_first = true; }

bool rich_mouse::JustUsed() {
    const unsigned long long used = g_used_ms;
    return used != 0 && GetTickCount64() - used < 500;
}

rich_mouse::Look rich_mouse::Read(int w, int h) {
    Look look;
    const HWND front = GetForegroundWindow();
    DWORD pid = 0;
    GetWindowThreadProcessId(front, &pid);
    POINT at = {};
    RECT client = {};
    if (pid != GetCurrentProcessId() || !GetCursorPos(&at) || !ScreenToClient(front, &at) ||
        !GetClientRect(front, &client) || client.right <= 0 || client.bottom <= 0) {
        g_first = true;
        return look;
    }
    look.valid = true;
    look.x = MulDiv(at.x, w, client.right);  // the window may show the picture scaled
    look.y = MulDiv(at.y, h, client.bottom);
    const bool left = Down();
    const int wheel = rich_keyblock::TakeWheel();
    const unsigned long long now = GetTickCount64();
    if (g_first) {
        g_first = false;
        g_last = at;
        g_used_ms = 0;
    } else {
        look.moved = std::abs(at.x - g_last.x) + std::abs(at.y - g_last.y) > 2;
        look.click = left && !g_left;
        look.wheel = wheel;
    }
    g_left = left;
    if (look.moved) g_last = at;
    if (look.moved || look.click || look.wheel) g_used_ms = now;
    CURSORINFO info = {};
    info.cbSize = sizeof(info);
    const bool windows_own = GetCursorInfo(&info) && (info.flags & CURSOR_SHOWING) != 0 && info.hCursor;
    look.draw_pointer = !windows_own && g_used_ms != 0 && now - g_used_ms < kPointerMs;
    return look;
}
