// rich_typing.h - the PC keyboard for the Rich menu. FIFA gives its menus no characters (prueba 23), so while the
// search field is active the plugin reads the keys itself, by polling GetAsyncKeyState from its own thread.
// Not with a WH_KEYBOARD_LL hook: Windows never calls one that lives in a process that registered raw keyboard input,
// as FIFA does (prueba 26: hook installed, no key ever came; reproduced with a minimal program 2026-12-22: 0 of 10
// events hooked, 5 of 5 presses polled).
// rich_keyblock.h keeps the same keys from FIFA. What still gets through FIFA reports as KEY|<code>, and the core
// ignores those while a text key is down or was typed a moment ago (RichState::last_typed_ms).
//
// This header: the rules, pure (tested by bridge_core_test.cpp). rich_typing.cpp: the thread and the devices.
#pragma once

#include <array>
#include <functional>

#include "menu_protocol.h"

namespace rich_typing {

constexpr unsigned kVkBack = 0x08, kVkReturn = 0x0D, kVkEscape = 0x1B, kVkSpace = 0x20;

// the keys that edit the text: letters, digits, space, punctuation, the numeric pad's digits and signs, Backspace,
// Enter, Esc. Never arrows, F keys, Tab, or a Ctrl / Alt / Win combination (Ctrl+Alt is AltGr: text)
inline bool Takes(unsigned vk, bool ctrl, bool alt, bool win) {
    if (win || ctrl != alt) return false;
    if (vk == kVkBack || vk == kVkReturn || vk == kVkEscape) return !ctrl;
    return vk == kVkSpace || (vk >= '0' && vk <= '9') || (vk >= 'A' && vk <= 'Z') || (vk >= 0x60 && vk <= 0x6F) ||
           (vk >= 0xBA && vk <= 0xC0) || (vk >= 0xDB && vk <= 0xDF) || vk == 0xE2;
}

// key levels in, typed keys out: one per press, then repeats while it is held
class KeyPoller {
public:
    static constexpr unsigned long long kRepeatDelayMs = 450, kRepeatMs = 40;

    // the field opened: a key already down (the Enter that opened it) counts from its next press
    void Reset() { keys_ = {}; fresh_ = true; }
    // after every key was given once
    void EndPass() { fresh_ = false; }
    // down: the key is down now; tapped: it went down since the last look (a press shorter than a pass);
    // takes: Takes() with the modifiers of now, asked only of a new press
    bool Step(unsigned vk, bool down, bool tapped, bool takes, unsigned long long now) {
        State& k = keys_[vk & 0xFF];
        if (!down) {
            const bool was = k.down;
            k = State();
            return !was && tapped && takes && !fresh_;
        }
        if (!k.down) {
            k.down = true;
            k.taken = takes && !fresh_;
            k.next = now + kRepeatDelayMs;
            return k.taken;
        }
        if (!k.taken || now < k.next) return false;
        k.next = now + kRepeatMs;
        return true;
    }

private:
    struct State {
        bool down = false, taken = false;
        unsigned long long next = 0;
    };
    std::array<State, 256> keys_{};
    bool fresh_ = true;
};

// wants: bridge::RichWantsTyping now; typed: applies one key (both called on the typing thread)
bool Start(std::function<bool()> wants, std::function<void(const bridge::TypedKey&)> typed);
// after every request of the host: wakes the thread when the field became active (cheap, never waits)
void Wake();
// the thread reads keys, or waits for the last ones to be released after the field closed
bool Active();
// a key Takes() accepts is physically down
bool TextKeyDown();
// a keyboard key is physically down
bool AnyKeyDown();
// an XInput controller is connected (asks every slot: not for every frame)
bool PadConnected();
// the direction is physically held: the keyboard's arrow, or an XInput pad's cross, left stick or trigger
bool HoldDown(bridge::Hold hold);

}  // namespace rich_typing
