// rich_keyblock.h - keeps the keys typed in the Rich menu's search from FIFA (prueba 27: "f" skipped the music
// track). FIFA reads the keyboard through DirectInput 8 and its window's messages (its imports have no other way), so
// while the search field is active both are filtered inside the process: the keyboard device's GetDeviceState /
// GetDeviceData (table hooks, chained as Present is) and WM_KEYDOWN / WM_KEYUP / WM_CHAR (a WH_GETMESSAGE hook on
// FIFA's window thread). Only the text keys: the arrows still reach FIFA, which reports them to the menu. Neither
// touches GetAsyncKeyState, what rich_typing.cpp reads.
//
// The mouse goes the same two ways: its buttons and wheel are hidden from FIFA while the pointer is over the panel
// (FIFA's own button bar, outside it, still gets them), and noted here for rich_mouse.cpp.
//
// This header: the rules, pure (tested by bridge_core_test.cpp). rich_keyblock.cpp: the hooks.
#pragma once

#include <atomic>
#include <bitset>

namespace rich_keyblock {

// DirectInput keyboard codes (DIK_*) of the keys rich_typing::Takes accepts
inline bool TextScan(unsigned dik) {
    return dik == 0x01 || (dik >= 0x02 && dik <= 0x0E) || (dik >= 0x10 && dik <= 0x1C) || (dik >= 0x1E && dik <= 0x29) ||
           (dik >= 0x2B && dik <= 0x35) || dik == 0x37 || dik == 0x39 || (dik >= 0x47 && dik <= 0x53) || dik == 0x56 ||
           dik == 0x9C || dik == 0xB5;
}

// buffered events: a release is dropped only when its press was (one FIFA saw must end for FIFA too)
class DownFilter {
public:
    bool Drop(unsigned key, bool down, bool blocking) {
        key &= 0xFF;
        if (down) {
            dropped_[key] = blocking;
            return blocking;
        }
        const bool was = dropped_[key];
        dropped_[key] = false;
        return was;
    }

private:
    std::bitset<256> dropped_;
};

// blocking on / off (the typing thread). On: hooks FIFA's window thread, and DirectInput the first time.
void Block(bool on);

// Render thread, every drawn frame. drawing: the panel is on screen; over: the pointer is on it.
void BlockMouse(bool drawing, bool over);
bool ButtonSeen(int button);  // 0 left, 1 right: down, by what FIFA's window or DirectInput was told
int TakeWheel();              // notches since the last call, up > 0

}  // namespace rich_keyblock
