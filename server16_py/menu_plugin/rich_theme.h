// rich_theme.h - colours of the Rich panel (SERVER16_Menu.asi). Pure: backbuffer texels in, a theme out.
// The renderer (rich_render.cpp) copies one texel of FIFA's header strip and a grid of its panel body once per open
// (SampleNow), takes the grid's Common colour and asks FromPixels for the rest; any format it cannot read gives
// Default(). The rules (Palette, Highlight) are those of EWCM's Rich UI (its dinput8.dll).
// Tested by bridge_core_test.cpp.

#pragma once

#include <dxgiformat.h>

#include <algorithm>
#include <cstddef>
#include <cstdlib>

namespace rich_theme {

struct Rgb {
    unsigned char r, g, b;
};

struct Theme {
    Rgb header, panel, text, highlight, on_highlight;
    Rgb band;    // tab strip, table heading, on-screen keys
    Rgb stripe;  // every other row
    Rgb card;    // behind the picture
    Rgb line;    // the lines between them
    bool sampled;  // true when header/panel came from the backbuffer
};

// FIFA fades the screen in when the panel appears: a sample taken at once reads near black (#040403). The first
// open draws with Default and samples this long after its first drawn frame; the later ones keep its colours.
constexpr unsigned long long kSampleDelayMs = 500;
inline bool SampleNow(bool sampled, unsigned long long first_draw_ms, unsigned long long now_ms) {
    return !sampled && now_ms >= first_draw_ms && now_ms - first_draw_ms >= kSampleDelayMs;
}

// The colours are kept for the FIFA session: they are the theme's once two samples kSampleAgainMs apart agree (FIFA
// was not fading any more), or after kSampleTries.
constexpr unsigned long long kSampleAgainMs = 200;
constexpr int kSampleTries = 6;
inline bool Settled(const Theme& before, const Theme& now, int tries) {
    const auto same = [](Rgb a, Rgb b) {
        return std::abs(a.r - b.r) <= 4 && std::abs(a.g - b.g) <= 4 && std::abs(a.b - b.b) <= 4;
    };
    return tries >= kSampleTries || (tries > 1 && same(before.header, now.header) && same(before.panel, now.panel));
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

}  // namespace detail

inline int Luma(Rgb c) { return (77 * c.r + 150 * c.g + 29 * c.b) >> 8; }  // 0..255
inline bool IsLight(Rgb panel) { return Luma(panel) >= 135; }

// `amount` (0..1) of `b` over `a`
inline Rgb Mix(Rgb a, Rgb b, double amount) {
    const auto mix = [amount](unsigned char x, unsigned char y) {
        return static_cast<unsigned char>(x + (y - x) * amount + 0.5);
    };
    return {mix(a.r, b.r), mix(a.g, b.g), mix(a.b, b.b)};
}

// The selected row / tab: the theme's title bar colour, as EWCM's Rich UI does (its dinput8.dll, same limits on a
// 0..255 luma and same replacements): near white or near black on a light panel, near black on a dark one, a fixed
// blue instead. Ours: a title of about the panel's colour is moved away from it, or the selection would not show.
inline Rgb Highlight(Rgb title, Rgb panel) {
    const bool light = IsLight(panel);
    Rgb h = title;
    if (light && Luma(h) > 205) h = {0x3D, 0x5A, 0x80};
    else if (light && Luma(h) < 25) h = {0x34, 0x41, 0x5A};
    else if (!light && Luma(h) < 42) h = {0x5B, 0x7C, 0xFA};
    const int apart = (std::max)({std::abs(h.r - panel.r), std::abs(h.g - panel.g), std::abs(h.b - panel.b)});
    if (apart < 32) {
        const int to = Luma(panel) >= 100 ? 0 : 255;
        const auto move = [to](unsigned char v) { return static_cast<unsigned char>(v + (to - v) * 2 / 5); };
        h = {move(h.r), move(h.g), move(h.b)};
    }
    return h;
}

// Every colour of the panel from FIFA's two.
inline Theme Palette(Rgb header, Rgb panel) {
    constexpr Rgb white = {0xFF, 0xFF, 0xFF}, black = {0x00, 0x00, 0x00};
    const bool light = IsLight(panel);
    Theme t = {};
    t.header = header;
    t.panel = Luma(panel) < 16 ? Rgb{0x1B, 0x20, 0x2C} : panel;
    t.text = light ? Rgb{0x19, 0x1D, 0x2A} : Rgb{0xF0, 0xF2, 0xF8};
    t.highlight = Highlight(header, t.panel);
    t.on_highlight = Luma(t.highlight) < 170 ? white : Rgb{0x1C, 0x20, 0x2E};
    t.band = Mix(t.panel, header, 0.25);  // EWCM reads it from its own screen's; about the same
    t.stripe = Mix(t.panel, white, light ? 0.2 : 0.05);
    t.card = light ? Mix(t.panel, white, 0.56) : Mix(t.panel, black, 0.22);
    t.line = Mix(t.band, t.highlight, 0.35);
    return t;
}

// FIFA 16's Default theme as the live log measured it (pruebas 24 and 25): what the first open draws with until its
// sample.
inline Theme Default() { return Palette({0x05, 0x04, 0x02}, {0xDD, 0xDD, 0xDD}); }

// The texel (4 bytes each, n >= 1) with the most others of about its colour: the panel's, whatever FIFA has on it. One
// fixed texel is not enough: FIFA shows its own rows again under ours when the screen loads, and the selected one was
// there (the purple theme gave #7041D3, its highlight, for a panel of #E3DAF6).
inline const unsigned char* Common(const unsigned char* px, std::size_t n) {
    const auto near_by = [](const unsigned char* a, const unsigned char* b) {
        return std::abs(a[0] - b[0]) <= 8 && std::abs(a[1] - b[1]) <= 8 && std::abs(a[2] - b[2]) <= 8;
    };
    const unsigned char* best = px;
    std::size_t most = 0;
    for (std::size_t i = 0; i < n; ++i) {
        std::size_t like = 0;
        for (std::size_t j = 0; j < n; ++j) like += near_by(px + i * 4, px + j * 4);
        if (like > most) {
            most = like;
            best = px + i * 4;
        }
    }
    return best;
}

// header_px / panel_px: the 4 bytes of one texel each, in the backbuffer's own byte order.
inline Theme FromPixels(DXGI_FORMAT fmt, const unsigned char header_px[4], const unsigned char panel_px[4]) {
    if (!detail::IsBgra(fmt) && !detail::IsRgba(fmt)) return Default();
    Theme t = Palette(detail::Read(fmt, header_px), detail::Read(fmt, panel_px));
    t.sampled = true;
    return t;
}

}  // namespace rich_theme
