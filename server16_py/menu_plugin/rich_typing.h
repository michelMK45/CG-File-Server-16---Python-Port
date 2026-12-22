// rich_typing.h - the PC keyboard for the Rich menu's search field. FIFA gives its menus no characters (prueba 23),
// so while the field is active the plugin reads them itself with a low-level keyboard hook, as the F12 menu's search
// does (app_overlay.py _keyboard_proc). A permanent hook made FIFA's menus sluggish (docs/bugs-overlay-input.md):
// this one exists only while the field takes text and FIFA is in front, and its procedure only queues the key.
//
// This header: the rules, pure (tested by bridge_core_test.cpp). rich_typing.cpp: the thread and the hook.
#pragma once

#include <functional>
#include <set>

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

// what the hook does with each key event: a key-up is eaten only when its key-down was; a key already down when the
// hook was installed (the Enter that opened the field, repeating) is left alone until it is released
class KeyFilter {
public:
    void Held(unsigned vk) { held_.insert(vk); }
    // true: eat the event; *typed: it is a key to apply (a key-down)
    bool Event(unsigned vk, bool down, bool ctrl, bool alt, bool win, bool* typed) {
        *typed = false;
        if (!down) {
            held_.erase(vk);
            return down_.erase(vk) != 0;
        }
        if (held_.count(vk) != 0 || !Takes(vk, ctrl, alt, win)) return false;
        down_.insert(vk);
        *typed = true;
        return true;
    }

private:
    std::set<unsigned> held_, down_;
};

// the hook exists while the field takes text (bridge::RichWantsTyping) and FIFA is the window in front
inline bool HookNeeded(bool wants, bool foreground) { return wants && foreground; }

// wants: bridge::RichWantsTyping now; typed: applies one key (both called on the typing thread, never in the hook)
bool Start(std::function<bool()> wants, std::function<void(const bridge::TypedKey&)> typed);
// after every request of the host: wakes the thread when the field became active (cheap, never waits)
void Wake();

}  // namespace rich_typing
