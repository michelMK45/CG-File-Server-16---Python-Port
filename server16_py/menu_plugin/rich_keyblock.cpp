// rich_keyblock.cpp - the hooks of rich_keyblock.h.

#define DIRECTINPUT_VERSION 0x0800
#include <windows.h>
#include <dinput.h>

#include <mutex>

#include "../d3d_overlay/present_chain.h"
#include "rich_keyblock.h"
#include "rich_rml_dx11.h"  // rich::Log
#include "rich_typing.h"

namespace {

std::atomic<bool> g_blocking{false};
std::atomic<int> g_hidden_input{0}, g_hidden_messages{0};
HHOOK g_messages = nullptr;  // typing thread only

// ---- DirectInput ----
// [0] the ANSI device table, [1] the Unicode one; both stay hooked (another hook may chain on them) and only pass
// calls on while nothing is typed
constexpr int kGetDeviceState = 9, kGetDeviceData = 10;
using StateFn = HRESULT(STDMETHODCALLTYPE*)(IDirectInputDevice8W*, DWORD, void*);
using DataFn = HRESULT(STDMETHODCALLTYPE*)(IDirectInputDevice8W*, DWORD, DIDEVICEOBJECTDATA*, DWORD*, DWORD);
StateFn g_state_next[2] = {};
DataFn g_data_next[2] = {};
rich_keyblock::DownFilter g_events;  // FIFA's input thread

// the last device of each kind, so that FIFA's every read does not ask again
bool IsKind(IDirectInputDevice8W* device, DWORD kind) {
    static std::atomic<void*> keyboard{nullptr}, mouse{nullptr}, other{nullptr};
    if (device == keyboard) return kind == DI8DEVTYPE_KEYBOARD;
    if (device == mouse) return kind == DI8DEVTYPE_MOUSE;
    if (device == other) return false;
    DIDEVCAPS caps = {};
    caps.dwSize = sizeof(caps);
    const DWORD is = SUCCEEDED(device->GetCapabilities(&caps)) ? GET_DIDEVICE_TYPE(caps.dwDevType) : 0;
    (is == DI8DEVTYPE_KEYBOARD ? keyboard : is == DI8DEVTYPE_MOUSE ? mouse : other) = device;
    return is == kind;
}
bool IsKeyboard(IDirectInputDevice8W* device) { return IsKind(device, DI8DEVTYPE_KEYBOARD); }

// ---- the mouse ----
std::atomic<bool> g_drawing{false}, g_over{false};
std::atomic<bool> g_message_down[2] = {}, g_device_down[2] = {};
std::atomic<int> g_wheel{0};
enum WheelSource { kNoSource, kMessages, kDeviceState, kDeviceData };
std::atomic<int> g_wheel_source{kNoSource};  // one notch may come every way: the first that brings one is the one used
rich_keyblock::DownFilter g_mouse_events;
HHOOK g_mouse_messages = nullptr;  // render thread only

void NoteWheel(WheelSource source, int delta) {
    int none = kNoSource;
    if (delta != 0 && (g_wheel_source.compare_exchange_strong(none, source) || none == source)) g_wheel += delta;
}

template <int N>
HRESULT STDMETHODCALLTYPE GetState(IDirectInputDevice8W* self, DWORD size, void* out) {
    const HRESULT hr = g_state_next[N](self, size, out);
    if (g_blocking && SUCCEEDED(hr) && out && size == 256 && IsKeyboard(self)) {
        BYTE* keys = static_cast<BYTE*>(out);
        for (unsigned k = 0; k < 256; ++k) {
            if ((keys[k] & 0x80) == 0 || !rich_keyblock::TextScan(k)) continue;
            keys[k] = 0;
            ++g_hidden_input;
        }
    }
    if (g_drawing && SUCCEEDED(hr) && out && (size == sizeof(DIMOUSESTATE) || size == sizeof(DIMOUSESTATE2)) &&
        IsKind(self, DI8DEVTYPE_MOUSE)) {
        DIMOUSESTATE* m = static_cast<DIMOUSESTATE*>(out);
        for (int b = 0; b < 2; ++b) g_device_down[b] = (m->rgbButtons[b] & 0x80) != 0;
        NoteWheel(kDeviceState, m->lZ);
        if (g_over) {
            m->lZ = 0;
            m->rgbButtons[0] = m->rgbButtons[1] = 0;
        }
    }
    return hr;
}

template <int N>
HRESULT STDMETHODCALLTYPE GetData(IDirectInputDevice8W* self, DWORD size, DIDEVICEOBJECTDATA* out, DWORD* count,
                                  DWORD flags) {
    const HRESULT hr = g_data_next[N](self, size, out, count, flags);
    if (SUCCEEDED(hr) && out && count && *count && size == sizeof(DIDEVICEOBJECTDATA) && !(flags & DIGDD_PEEK) &&
        IsKeyboard(self)) {
        DWORD kept = 0;
        for (DWORD i = 0; i < *count; ++i) {
            const unsigned key = out[i].dwOfs;
            if (key < 256 && g_events.Drop(key, (out[i].dwData & 0x80) != 0, g_blocking && rich_keyblock::TextScan(key))) {
                ++g_hidden_input;
                continue;
            }
            if (kept != i) out[kept] = out[i];
            ++kept;
        }
        *count = kept;
    } else if (g_drawing && SUCCEEDED(hr) && out && count && *count && size == sizeof(DIDEVICEOBJECTDATA) &&
               !(flags & DIGDD_PEEK) && IsKind(self, DI8DEVTYPE_MOUSE)) {
        DWORD kept = 0;
        for (DWORD i = 0; i < *count; ++i) {
            const DWORD what = out[i].dwOfs;
            bool drop = false;
            if (what == DIMOFS_Z) {
                NoteWheel(kDeviceData, static_cast<int>(out[i].dwData));
                drop = g_over;
            } else if (what == DIMOFS_BUTTON0 || what == DIMOFS_BUTTON1) {
                const bool down = (out[i].dwData & 0x80) != 0;
                g_device_down[what - DIMOFS_BUTTON0] = down;
                drop = g_mouse_events.Drop(what, down, g_over);
            }
            if (drop) continue;
            if (kept != i) out[kept] = out[i];
            ++kept;
        }
        *count = kept;
    }
    return hr;
}

template <int N>
bool HookTable(void** table) {
    // the next pointer first: the hook may run at once
    g_state_next[N] = reinterpret_cast<StateFn>(table[kGetDeviceState]);
    g_data_next[N] = reinterpret_cast<DataFn>(table[kGetDeviceData]);
    return present_chain::ChainSlot(table, kGetDeviceState, reinterpret_cast<void*>(&GetState<N>)) != nullptr &&
           present_chain::ChainSlot(table, kGetDeviceData, reinterpret_cast<void*>(&GetData<N>)) != nullptr;
}

// A device of our own, never acquired, only for its table: every device of the same kind shares it.
template <class Direct, class Device>
void** TableOf(REFIID iid) {
    using CreateFn = HRESULT(WINAPI*)(HINSTANCE, DWORD, REFIID, void**, IUnknown*);
    const HMODULE dll = GetModuleHandleW(L"dinput8.dll");  // the one FIFA calls (FIP has a wrapper there)
    const CreateFn create = dll ? reinterpret_cast<CreateFn>(GetProcAddress(dll, "DirectInput8Create")) : nullptr;
    Direct* direct = nullptr;
    if (!create || FAILED(create(GetModuleHandleW(nullptr), DIRECTINPUT_VERSION, iid, reinterpret_cast<void**>(&direct),
                                 nullptr)) || !direct)
        return nullptr;
    void** table = nullptr;
    Device* device = nullptr;
    static const GUID kKeyboard = {0x6F1D2B61, 0xD5A0, 0x11CF, {0xBF, 0xC7, 0x44, 0x45, 0x53, 0x54, 0x00, 0x00}};
    if (SUCCEEDED(direct->CreateDevice(kKeyboard, &device, nullptr)) && device) {
        table = *reinterpret_cast<void***>(device);
        device->Release();
    }
    direct->Release();
    return table;
}

void HookDirectInput() {
    static const GUID kIidA = {0xBF798030, 0x483A, 0x4DA2, {0xAA, 0x99, 0x5D, 0x64, 0xED, 0x36, 0x97, 0x00}};
    static const GUID kIidW = {0xBF798031, 0x483A, 0x4DA2, {0xAA, 0x99, 0x5D, 0x64, 0xED, 0x36, 0x97, 0x00}};
    void** a = TableOf<IDirectInput8A, IDirectInputDevice8A>(kIidA);
    void** w = TableOf<IDirectInput8W, IDirectInputDevice8W>(kIidW);
    const bool a_ok = a && HookTable<0>(a);
    const bool w_ok = w && w != a && HookTable<1>(w);
    rich::Log("[Rich] DirectInput filter ansi=%d unicode=%d", a_ok ? 1 : 0, w_ok ? 1 : 0);
}

DWORD SehHookDirectInput() {
    __try {
        HookDirectInput();
    } __except (EXCEPTION_EXECUTE_HANDLER) {
        return GetExceptionCode();
    }
    return 0;
}

DWORD WINAPI HookDirectInputOnce(LPVOID) {
    static std::once_flag once;
    std::call_once(once, [] {
        if (const DWORD code = SehHookDirectInput()) rich::Log("[Rich] DirectInput not filtered (exception 0x%08lX)", code);
    });
    return 0;
}

// ---- window messages (FIFA's window thread) ----
LRESULT CALLBACK MouseMessageHook(int code, WPARAM removed, LPARAM lparam) {
    static rich_keyblock::DownFilter buttons;
    if (code == HC_ACTION && removed == PM_REMOVE) {
        MSG* m = reinterpret_cast<MSG*>(lparam);
        bool drop = false;
        if (m->message == WM_MOUSEWHEEL) {
            NoteWheel(kMessages, GET_WHEEL_DELTA_WPARAM(m->wParam));
            drop = g_over;
        } else if (m->message >= WM_LBUTTONDOWN && m->message <= WM_RBUTTONDBLCLK) {
            const int button = m->message >= WM_RBUTTONDOWN ? 1 : 0;
            const bool down = m->message != WM_LBUTTONUP && m->message != WM_RBUTTONUP;
            g_message_down[button] = down;
            drop = buttons.Drop(button, down, g_over);
        }
        if (drop) {
            m->message = WM_NULL;
            m->wParam = 0;
            m->lParam = 0;
        }
    }
    return CallNextHookEx(nullptr, code, removed, lparam);
}

LRESULT CALLBACK MessageHook(int code, WPARAM removed, LPARAM lparam) {
    static rich_keyblock::DownFilter keys;
    if (code == HC_ACTION && removed == PM_REMOVE) {
        MSG* m = reinterpret_cast<MSG*>(lparam);
        bool drop = false;
        if (m->message == WM_KEYDOWN || m->message == WM_KEYUP) {
            const unsigned vk = static_cast<unsigned>(m->wParam) & 0xFF;
            drop = keys.Drop(vk, m->message == WM_KEYDOWN, g_blocking && rich_typing::Takes(vk, false, false, false));
        } else if (m->message == WM_CHAR || m->message == WM_DEADCHAR) {
            drop = g_blocking;
        }
        if (drop) {
            m->message = WM_NULL;
            m->wParam = 0;
            m->lParam = 0;
            ++g_hidden_messages;
        }
    }
    return CallNextHookEx(nullptr, code, removed, lparam);
}

}  // namespace

void rich_keyblock::Block(bool on) {
    if (on) {
        g_hidden_input = g_hidden_messages = 0;
        g_blocking = true;
        if (!g_messages) {
            const DWORD thread = GetWindowThreadProcessId(GetForegroundWindow(), nullptr);  // FIFA is in front
            g_messages = SetWindowsHookExW(WH_GETMESSAGE, MessageHook, nullptr, thread);
            if (!g_messages) rich::Log("[Rich] typing: window messages not filtered (err=%lu)", GetLastError());
        }
        HookDirectInputOnce(nullptr);
        return;
    }
    if (!g_blocking) return;
    g_blocking = false;
    if (g_messages) UnhookWindowsHookEx(g_messages);
    g_messages = nullptr;
    rich::Log("[Rich] typing: hidden from FIFA: %d DirectInput, %d messages", g_hidden_input.load(),
              g_hidden_messages.load());
}

void rich_keyblock::BlockMouse(bool drawing, bool over) {
    g_over = drawing && over;
    if (drawing == g_drawing) return;
    if (drawing) {
        g_wheel = 0;
        for (int b = 0; b < 2; ++b) g_message_down[b] = g_device_down[b] = false;
        const DWORD thread = GetWindowThreadProcessId(GetForegroundWindow(), nullptr);  // rich_mouse saw FIFA in front
        g_mouse_messages = SetWindowsHookExW(WH_GETMESSAGE, MouseMessageHook, nullptr, thread);
        if (!g_mouse_messages) rich::Log("[Rich] mouse: window messages not read (err=%lu)", GetLastError());
        static bool asked = false;  // it makes a device: not on the render thread
        if (!asked) {
            asked = true;
            if (HANDLE t = CreateThread(nullptr, 0, HookDirectInputOnce, nullptr, 0, nullptr)) CloseHandle(t);
        }
    } else {
        if (g_mouse_messages) UnhookWindowsHookEx(g_mouse_messages);
        g_mouse_messages = nullptr;
    }
    g_drawing = drawing;
}

bool rich_keyblock::ButtonSeen(int button) { return g_drawing && (g_message_down[button] || g_device_down[button]); }

int rich_keyblock::TakeWheel() {
    int now = g_wheel;
    while (!g_wheel.compare_exchange_weak(now, now % WHEEL_DELTA)) {
    }
    return now / WHEEL_DELTA;
}
