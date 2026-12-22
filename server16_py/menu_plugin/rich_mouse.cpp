// rich_mouse.cpp - see rich_mouse.h.

#include <windows.h>

#include <cstdlib>

#include "rich_keyblock.h"
#include "rich_mouse.h"

namespace {

constexpr unsigned long long kPointerMs = 3000;  // our pointer goes away when the mouse rests (pad players)

bool g_first = true;
POINT g_last = {};
bool g_left = false, g_right = false;
unsigned long long g_used_ms = 0;

bool Down(int button) {  // 0: the main one, as Windows is set up
    const bool swapped = GetSystemMetrics(SM_SWAPBUTTON) != 0;
    const int vk = (button == 0) != swapped ? VK_LBUTTON : VK_RBUTTON;
    return (GetAsyncKeyState(vk) & 0x8000) != 0 || rich_keyblock::ButtonSeen(button);
}

DWORD WINAPI EscapeThread(LPVOID) {
    INPUT key = {};
    key.type = INPUT_KEYBOARD;
    key.ki.wVk = VK_ESCAPE;
    key.ki.wScan = static_cast<WORD>(MapVirtualKeyW(VK_ESCAPE, MAPVK_VK_TO_VSC));
    SendInput(1, &key, sizeof(key));
    Sleep(60);  // some frames: FIFA looks at the keyboard once per frame
    key.ki.dwFlags = KEYEVENTF_KEYUP;
    SendInput(1, &key, sizeof(key));
    return 0;
}

}  // namespace

void rich_mouse::Reset() { g_first = true; }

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
    const bool left = Down(0), right = Down(1);
    const int wheel = rich_keyblock::TakeWheel();
    const unsigned long long now = GetTickCount64();
    if (g_first) {
        g_first = false;
        g_last = at;
        g_used_ms = 0;
    } else {
        look.moved = std::abs(at.x - g_last.x) + std::abs(at.y - g_last.y) > 2;
        look.click = left && !g_left;
        look.back = right && !g_right;
        look.wheel = wheel;
    }
    g_left = left;
    g_right = right;
    if (look.moved) g_last = at;
    if (look.moved || look.click || look.back || look.wheel) g_used_ms = now;
    CURSORINFO info = {};
    info.cbSize = sizeof(info);
    const bool windows_own = GetCursorInfo(&info) && (info.flags & CURSOR_SHOWING) != 0 && info.hCursor;
    look.draw_pointer = !windows_own && g_used_ms != 0 && now - g_used_ms < kPointerMs;
    return look;
}

void rich_mouse::PressEscape() {
    if (HANDLE thread = CreateThread(nullptr, 0, EscapeThread, nullptr, 0, nullptr)) CloseHandle(thread);
}
