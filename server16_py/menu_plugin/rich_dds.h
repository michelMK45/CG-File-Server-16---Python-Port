// rich_dds.h - the row images of the Rich panel (SERVER16_Menu.asi): the DDS files the app writes
// (server16_py/ingame_images.py dds_a8r8g8b8) read into RGBA, and the image path of a menu row checked before it
// becomes a file name. Pure: no D3D, no RmlUi, no Windows; rich_rml_dx11.cpp's LoadTexture reads the file and
// uploads what Parse returns. Tested by bridge_core_test.cpp.
//
// Parse accepts exactly what the app writes and nothing else: "DDS ", a 124-byte DDS_HEADER with CAPS | HEIGHT |
// WIDTH | PIXELFORMAT (PITCH optional, then width * 4), DDPF_RGB | DDPF_ALPHAPIXELS, no FourCC, 32 bpp, masks
// R=0x00FF0000 G=0x0000FF00 B=0x000000FF A=0xFF000000 (BGRA bytes), one 2D level (mipmap count 0 or 1, no cube map,
// no volume), width and height 1..kMaxDimension, and exactly width * height * 4 pixel bytes after the header.
// Anything else (compressed, DX10, truncated, oversized) returns false with an empty Image; nothing throws.

#pragma once

#include <cstddef>
#include <cstdint>
#include <new>
#include <string>
#include <vector>

namespace rich_dds {

constexpr std::uint32_t kMaxDimension = 4096;  // the app writes 320x180; the file read is capped too (LoadTexture)
constexpr std::size_t kHeaderBytes = 4 + 124;  // magic + DDS_HEADER

struct Image {
    int width = 0;
    int height = 0;
    std::vector<unsigned char> rgba;  // width * height * 4, rows top-down, straight (not premultiplied) alpha
};

namespace detail {

inline std::uint32_t Read32(const unsigned char* p) {
    return static_cast<std::uint32_t>(p[0]) | static_cast<std::uint32_t>(p[1]) << 8 |
           static_cast<std::uint32_t>(p[2]) << 16 | static_cast<std::uint32_t>(p[3]) << 24;
}

// DDS_HEADER flags / DDS_PIXELFORMAT flags / caps (ddraw names).
constexpr std::uint32_t kCaps = 0x1, kHeight = 0x2, kWidth = 0x4, kPitch = 0x8, kPixelFormat = 0x1000,
                        kDepth = 0x800000;
constexpr std::uint32_t kAlphaPixels = 0x1, kRgb = 0x40;

}  // namespace detail

// `data` / `size`: the whole file. True: *out holds the picture as RGBA. False: *out is empty.
inline bool Parse(const unsigned char* data, std::size_t size, Image* out) {
    using namespace detail;
    *out = Image();
    if (!data || size < kHeaderBytes) return false;
    if (data[0] != 'D' || data[1] != 'D' || data[2] != 'S' || data[3] != ' ') return false;
    const unsigned char* h = data + 4;  // DDS_HEADER
    const std::uint32_t header_size = Read32(h + 0), flags = Read32(h + 4), height = Read32(h + 8),
                        width = Read32(h + 12), pitch = Read32(h + 16), depth = Read32(h + 20),
                        mipmaps = Read32(h + 24);
    const unsigned char* pf = h + 72;  // DDS_PIXELFORMAT
    const std::uint32_t pf_size = Read32(pf + 0), pf_flags = Read32(pf + 4), fourcc = Read32(pf + 8),
                        bits = Read32(pf + 12), r_mask = Read32(pf + 16), g_mask = Read32(pf + 20),
                        b_mask = Read32(pf + 24), a_mask = Read32(pf + 28);
    const std::uint32_t caps2 = Read32(h + 108);
    const std::uint32_t required = kCaps | kHeight | kWidth | kPixelFormat;
    if (header_size != 124 || (flags & required) != required || (flags & kDepth) || depth > 1) return false;
    if (pf_size != 32 || pf_flags != (kRgb | kAlphaPixels) || fourcc != 0 || bits != 32) return false;
    if (r_mask != 0x00FF0000 || g_mask != 0x0000FF00 || b_mask != 0x000000FF || a_mask != 0xFF000000) return false;
    if (caps2 != 0 || mipmaps > 1) return false;
    if (width == 0 || height == 0 || width > kMaxDimension || height > kMaxDimension) return false;
    if ((flags & kPitch) && pitch != width * 4) return false;
    const std::size_t pixels = static_cast<std::size_t>(width) * height;  // <= 4096 * 4096: no overflow
    if (size - kHeaderBytes != pixels * 4) return false;
    try {
        out->rgba.resize(pixels * 4);
    } catch (const std::bad_alloc&) {
        out->rgba = std::vector<unsigned char>();
        return false;
    }
    const unsigned char* src = data + kHeaderBytes;
    unsigned char* dst = out->rgba.data();
    for (std::size_t i = 0; i < pixels; ++i, src += 4, dst += 4) {  // BGRA -> RGBA
        dst[0] = src[2];
        dst[1] = src[1];
        dst[2] = src[0];
        dst[3] = src[3];
    }
    out->width = static_cast<int>(width);
    out->height = static_cast<int>(height);
    return true;
}

// RGBA (or BGRA) in place: colour * alpha / 255, what the render interface's blend state expects (as LoadWICTexture).
inline void Premultiply(std::vector<unsigned char>* px) {
    for (std::size_t i = 0; i + 3 < px->size(); i += 4) {
        const unsigned a = (*px)[i + 3];
        for (std::size_t c = 0; c < 3; ++c)
            (*px)[i + c] = static_cast<unsigned char>((*px)[i + c] * a / 255u);
    }
}

// A row's image path (relative to FIFA's data\ui, as the menu's IMGPRE + IMG_<row> + IMGSUF) as a relative Windows
// path with backslashes. False (and *out empty) for anything that could leave data\ui or is not a plain file name:
// empty, rooted ('/' or '\' first), a drive (':'), an empty part ("a//b", a trailing slash), a ".." or "." part,
// control characters or wildcards, longer than 259 bytes.
inline bool ImageRelativePath(const std::string& rel, std::string* out) {
    out->clear();
    if (rel.empty() || rel.size() > 259) return false;
    std::string result;
    result.reserve(rel.size());
    std::size_t part_start = 0;
    for (std::size_t i = 0; i <= rel.size(); ++i) {
        const char c = i < rel.size() ? rel[i] : '/';
        if (c == '/' || c == '\\') {
            const std::string part = rel.substr(part_start, i - part_start);
            if (part.empty() || part == "." || part == "..") return false;
            if (i < rel.size()) result += '\\';
            part_start = i + 1;
            continue;
        }
        const unsigned char u = static_cast<unsigned char>(c);
        if (u < 0x20 || u == 0x7F || c == ':' || c == '*' || c == '?' || c == '"' || c == '<' || c == '>' || c == '|')
            return false;
        result += c;
    }
    *out = result;
    return true;
}

}  // namespace rich_dds
