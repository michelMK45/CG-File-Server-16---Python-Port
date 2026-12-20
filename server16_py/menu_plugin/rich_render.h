// rich_render.h - the Rich panel renderer of SERVER16_Menu.asi: an IDXGISwapChain::Present hook (chained with
// present_chain.h, so the F12 overlay's hook keeps running in either install order) that draws an RmlUi panel
// over FIFA's R3 screen while bridge::RichShouldDraw says so. See rich_render.cpp for the design.

#pragma once

#ifndef WIN32_LEAN_AND_MEAN
#define WIN32_LEAN_AND_MEAN
#endif
#ifndef NOMINMAX
#define NOMINMAX
#endif
#include <windows.h>

#include <string>

#include "menu_protocol.h"

namespace rich {

// Defined by the host (SERVER16_Menu.cpp): appends one line to SERVER16_Menu.log. One-time messages only.
void Log(const char* fmt, ...);

// Once, before Install: the lock CGFS16Call holds while it answers, and the RichState it answers from. The
// renderer reads that state each frame (TryEnter: it never waits for CGFS16Call) and sets renderer_ready /
// failed on it.
void Bind(CRITICAL_SECTION* lock, bridge::RichState* state);

// From a thread of the plugin's own (never DllMain, never the bridge's worker loop: it may block in
// D3D11CreateDeviceAndSwapChain). game_dir is FIFA's folder (for the game font). Probes a
// device + swap chain on a hidden window and chains the Present slot of its table. false: no hook, nothing
// written, RichState.renderer_ready stays false (the host keeps showing the native menu).
bool Install(const std::wstring& game_dir);

}  // namespace rich
