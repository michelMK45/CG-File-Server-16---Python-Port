// rich_mouse.h - the PC mouse over the Rich panel. Render thread only, once per drawn frame: where the pointer is on
// the backbuffer and what was pressed. bridge::RichMouse (rich_core.h) says what it does; rich_keyblock.h keeps the
// clicks made on the panel from FIFA.
#pragma once

namespace rich_mouse {

struct Look {
    int x = 0, y = 0;         // backbuffer pixels
    bool valid = false;       // FIFA is in front
    bool moved = false, click = false, back = false;
    int wheel = 0;
    bool draw_pointer = false;  // it is in use and Windows' own pointer is hidden
};

void Reset();                 // the panel opened: what is already pressed or where it rests does not count
Look Read(int w, int h);      // w x h: the backbuffer
void PressEscape();           // FIFA's own Back key: the way out of the menu (sound and save are the host's)

}  // namespace rich_mouse
