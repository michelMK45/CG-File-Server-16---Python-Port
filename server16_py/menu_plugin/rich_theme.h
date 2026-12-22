// rich_theme.h - colours of the Rich panel (SERVER16_Menu.asi). Pure: two backbuffer texels in, a theme out.
// The renderer (rich_render.cpp) copies one texel of FIFA's header strip and one of its panel body once per open
// (SampleNow) and asks FromPixels for the colours; any format it cannot read gives Default().
// Tested by bridge_core_test.cpp.

#pragma once

#include <dxgiformat.h>

namespace rich_theme {

struct Rgb {
    unsigned char r, g, b;
};

struct Theme {
    Rgb header, panel, text, highlight;
    bool sampled;  // true when header/panel came from the backbuffer
};

// FIFA 16's Default theme as the live log measured it (pruebas 24 and 25): what the first open draws with until its
// sample.
inline Theme Default() {
    return Theme{{0x05, 0x04, 0x02}, {0xDD, 0xDD, 0xDD}, {0x00, 0x00, 0x00}, {0xF2, 0xC2, 0x30}, false};
}

// FIFA fades the screen in when the panel appears: a sample taken at once reads near black (#040403). Each open keeps
// the colours of the last one (the first: Default) and samples once, this long after its first drawn frame.
constexpr unsigned long long kSampleDelayMs = 500;
inline bool SampleNow(bool sampled_this_open, unsigned long long first_draw_ms, unsigned long long now_ms) {
    return !sampled_this_open && now_ms >= first_draw_ms && now_ms - first_draw_ms >= kSampleDelayMs;
}

namespace detail {

inline bool IsBgra(DXGI_FORMAT fmt) {
    return fmt == DXGI_FORMAT_B8G8R8A8_UNORM || fmt == DXGI_FORMAT_B8G8R8A8_UNORM_SRGB;
}

inline bool IsRgba(DXGI_FORMAT fmt) {
    return fmt == DXGI_FORMAT_R8G8B8A8_UNORM || fmt == DXGI_FORMAT_R8G8B8A8_UNORM_SRGB;
}

inline Rgb Read(DXGI_FORMAT fmt, const unsigned char px[4]) {
    return IsBgra(fmt) ? Rgb{px[2], px[1], px[0]} : Rgb{px[0], px[1], px[2]};
}

// Rec. 709 luma of the stored (gamma-encoded) bytes, 0..1.
inline double Luminance(Rgb c) { return (0.2126 * c.r + 0.7152 * c.g + 0.0722 * c.b) / 255.0; }

}  // namespace detail

// header_px / panel_px: the 4 bytes of one texel each, in the backbuffer's own byte order.
inline Theme FromPixels(DXGI_FORMAT fmt, const unsigned char header_px[4], const unsigned char panel_px[4]) {
    if (!detail::IsBgra(fmt) && !detail::IsRgba(fmt)) return Default();
    Theme t = Default();
    t.header = detail::Read(fmt, header_px);
    t.panel = detail::Read(fmt, panel_px);
    t.text = detail::Luminance(t.panel) > 0.6 ? Rgb{0x00, 0x00, 0x00} : Rgb{0xFF, 0xFF, 0xFF};
    t.sampled = true;
    return t;
}

}  // namespace rich_theme
