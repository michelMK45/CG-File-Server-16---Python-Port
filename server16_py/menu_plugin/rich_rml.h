// rich_rml.h - the RmlUi document of the Rich panel (SERVER16_Menu.asi), built from a menu_model::View. Pure: no
// D3D, no RmlUi, no Windows; the renderer (rich_render.cpp) loads the text BuildDocument returns whenever the view it
// copied, the sampled theme or the backbuffer size changes. Tested by bridge_core_test.cpp.
//
// Layout (pixels, computed here from the backbuffer so nothing depends on RmlUi's percentage rules), inside the
// panel rect (PanelRect, the phase-1 fractions):
//   #tabs     the top strip, between the panel and the title: the LB button, the tab labels (the current one in the highlight
//             colour), the RB button; both only when there is more than one tab
//   #rows     left two thirds: the window of the view (at most kVisibleRows rows), label left, value right-aligned,
//             the selected row in the highlight colour
//   #track, #thumb  the scrollbar right of the rows (or cells), only when they do not all fit; it only shows the place
//   #imagebox right third, 16:9; holds <img id="image" src="<the selected row's image>"/> only when that row has
//             an image: a path relative to FIFA's data\ui that the render interface's LoadTexture reads as DDS
//             (rich_dds.h); a missing or bad file draws nothing
//   #desc     under the rows: the selected row's description, its '\n' as line breaks
//   #notice   instead of rows / image / description when the view has a notice (the data has no tab)
// Every text from the view goes through EscapeRml: markup characters, '{' / '}' (RmlUi would read "{{" as a data
// binding), control characters and broken UTF-8 (shown as '?') can never change the document's structure.

#pragma once

#include <algorithm>
#include <cmath>
#include <cstddef>
#include <cstdio>
#include <string>

#include "menu_model.h"
#include "menu_session.h"
#include "rich_theme.h"

namespace rich_rml {

// FIFA draws its 1280x720 screens as large as they fit, centred (measured on prueba 24's screenshot). In those units:
// the panel is where the native menu's was, from its title bar (y 55-91) to the end of its base panel.
constexpr double kUiW = 1280, kUiH = 720;
constexpr double kPanelLeft = 145, kPanelTop = 91, kPanelRight = 1135, kPanelBottom = 606;
constexpr double kFontUi = 21.6;  // body font size

struct Rect {
    int left, top, right, bottom;
};

inline double UiScale(int w, int h) { return (std::min)(w / kUiW, h / kUiH); }
inline double UiX(int w, int h, double x) { return (w - kUiW * UiScale(w, h)) / 2 + x * UiScale(w, h); }
inline double UiY(int w, int h, double y) { return (h - kUiH * UiScale(w, h)) / 2 + y * UiScale(w, h); }

inline Rect PanelRect(int w, int h) {  // whole pixels, never less than the native panel's
    return Rect{static_cast<int>(std::floor(UiX(w, h, kPanelLeft))), static_cast<int>(std::floor(UiY(w, h, kPanelTop))),
                static_cast<int>(std::ceil(UiX(w, h, kPanelRight))), static_cast<int>(std::ceil(UiY(w, h, kPanelBottom)))};
}

inline std::string Hex(rich_theme::Rgb c) {
    char buf[8];
    std::snprintf(buf, sizeof(buf), "#%02X%02X%02X", c.r, c.g, c.b);
    return buf;
}

// Black or white, whichever reads on `background`.
// `amount` (0..1) of `b` over `a`: the table's stripes and heading, from the theme's own colours
inline rich_theme::Rgb Mix(rich_theme::Rgb a, rich_theme::Rgb b, double amount) {
    const auto mix = [amount](unsigned char x, unsigned char y) {
        return static_cast<unsigned char>(x + (y - x) * amount + 0.5);
    };
    return {mix(a.r, b.r), mix(a.g, b.g), mix(a.b, b.b)};
}

inline rich_theme::Rgb TextOn(rich_theme::Rgb background) {
    return rich_theme::detail::Luminance(background) > 0.6 ? rich_theme::Rgb{0, 0, 0}
                                                           : rich_theme::Rgb{255, 255, 255};
}

namespace detail {

// Length of the valid UTF-8 sequence at s[i] (2..4), or 0 when it is not one (ASCII is handled by the caller).
inline std::size_t Utf8Length(const std::string& s, std::size_t i) {
    const unsigned char c = static_cast<unsigned char>(s[i]);
    std::size_t len = 0;
    unsigned char lo = 0x80, hi = 0xBF;  // allowed range of the second byte
    if (c >= 0xC2 && c <= 0xDF) {
        len = 2;
    } else if (c >= 0xE0 && c <= 0xEF) {
        len = 3;
        if (c == 0xE0) lo = 0xA0;
        if (c == 0xED) hi = 0x9F;  // no surrogates
    } else if (c >= 0xF0 && c <= 0xF4) {
        len = 4;
        if (c == 0xF0) lo = 0x90;
        if (c == 0xF4) hi = 0x8F;
    } else {
        return 0;
    }
    if (i + len > s.size()) return 0;
    for (std::size_t k = 1; k < len; ++k) {
        const unsigned char b = static_cast<unsigned char>(s[i + k]);
        if (k == 1 ? (b < lo || b > hi) : (b < 0x80 || b > 0xBF)) return 0;
    }
    return len;
}

inline std::string Px(int v) { return std::to_string(v) + "px"; }

inline std::string PxF(double v) {
    char buf[32];
    std::snprintf(buf, sizeof(buf), "%.1fpx", v);
    return buf;
}

}  // namespace detail

// Text for an RmlUi text node or a double-quoted attribute: < & > " ' as entities, { } as numeric entities (never a
// data binding), control characters as a space, a broken UTF-8 sequence as one '?'. Valid UTF-8 is kept as is.
inline std::string EscapeRml(const std::string& text) {
    std::string out;
    out.reserve(text.size() + 16);
    for (std::size_t i = 0; i < text.size();) {
        const unsigned char c = static_cast<unsigned char>(text[i]);
        if (c < 0x80) {
            switch (c) {
            case '<': out += "&lt;"; break;
            case '>': out += "&gt;"; break;
            case '&': out += "&amp;"; break;
            case '"': out += "&quot;"; break;
            case '\'': out += "&#39;"; break;
            case '{': out += "&#123;"; break;
            case '}': out += "&#125;"; break;
            default: out += (c < 0x20 || c == 0x7F) ? ' ' : static_cast<char>(c); break;
            }
            ++i;
            continue;
        }
        const std::size_t len = detail::Utf8Length(text, i);
        if (len) {
            out.append(text, i, len);
            i += len;
            continue;
        }
        out += '?';  // the broken sequence: its lead byte and the continuation bytes after it
        ++i;
        while (i < text.size() && (static_cast<unsigned char>(text[i]) & 0xC0) == 0x80) ++i;
    }
    return out;
}

// EscapeRml for a text with line breaks: each '\n' becomes <br/>.
inline std::string EscapeRmlLines(const std::string& text) {
    std::string out;
    std::size_t start = 0;
    for (;;) {
        const std::size_t at = text.find('\n', start);
        out += EscapeRml(text.substr(start, at == std::string::npos ? std::string::npos : at - start));
        if (at == std::string::npos) return out;
        out += "<br/>";
        start = at + 1;
    }
}

// The whole document for `view` on a w x h backbuffer. Same arguments, same text.
inline std::string BuildDocument(const menu_model::View& view, const rich_theme::Theme& theme, int w, int h) {
    using detail::Px;
    using detail::PxF;
    w = (std::max)(w, 1);
    h = (std::max)(h, 1);
    const Rect panel = PanelRect(w, h);
    const int pw = (std::max)(panel.right - panel.left, 1), ph = (std::max)(panel.bottom - panel.top, 1);
    const double font = kFontUi * UiScale(w, h);
    const int pad = (std::max)(ph / 50, 1);
    const int tab_h = (std::max)(ph * 9 / 100, 1);
    const int hint_w = (std::max)(pw / 12, 1);
    const int rows_top = tab_h + pad;
    const int row_h = (std::max)(ph * 62 / 100 / menu_model::kVisibleRows, 1);
    const int rows_h = row_h * menu_model::kVisibleRows;
    const int rows_w = (std::max)((pw - 3 * pad) * 2 / 3, 1);
    const int img_left = pad + rows_w + pad;
    const int img_w = (std::max)(pw - img_left - pad, 1);
    // with the on-screen keyboard under it the picture leaves it 2/5 of the height (ultrawide: a wide picture box)
    const int img_max = view.osk_visible ? rows_h * 3 / 5 - pad : rows_h;
    const int img_h = (std::max)((std::min)(img_w * 9 / 16, img_max), 1);
    const int desc_top = rows_top + rows_h + pad;
    const int desc_h = (std::max)(ph - desc_top - pad, 1);
    // the on-screen keyboard: under the image box
    const int osk_top = rows_top + img_h + pad;
    const int key_w = (std::max)(img_w / menu_session::kOskColumns, 1);
    const int key_rows = menu_session::kOskKeys / menu_session::kOskColumns;
    const int key_h = (std::max)((std::min)((rows_top + rows_h - osk_top) / key_rows, key_w * 5 / 4), 1);
    const double key_font = (std::min)(key_h * 0.6, key_w * 0.6);
    const double tab_font = (std::min)(font * 0.9, tab_h * 0.5);
    // a list's entries are a table under the tab's other rows: a separator (half a line) and a heading (one line)
    bool table = false;
    bool table_flags = false;  // a stadium without one keeps its place: the names line up
    const auto in_table = [&view](const menu_model::ViewRow& row) {  // the picker's stadiums too (after its filters)
        return row.entry >= 0 || (view.pinned > 0 && &row - view.rows.data() >= view.pinned);
    };
    for (const menu_model::ViewRow& row : view.rows) {
        table = table || in_table(row);
        table_flags = table_flags || (in_table(row) && !row.icon.empty());
    }
    const int line_h = table ? (std::max)(rows_h * 2 / (2 * menu_model::kVisibleRows + 3), 1) : row_h;
    const double row_font = (std::min)(font * 0.8, line_h * 0.6);
    const double desc_font = font * 0.7;

    const int cell_w = view.columns > 0 ? (std::max)((pw - 2 * pad) / view.columns, 1) : 0;

    // the scrollbar, in the gap right of the rows: when the lines below the pinned rows do not all fit
    const int cells = view.columns > 0 ? view.columns : 1;
    const int lines = (view.total_rows - view.pinned + cells - 1) / cells;
    const int shown = menu_model::kVisibleRows - view.pinned;
    const int bar_w = (std::max)(pad / 2, 2);
    const int bar_left = (view.columns > 0 ? pw - pad : pad + rows_w) + (pad - bar_w) / 2;
    const int sep_h = (std::max)(line_h / 4, 1), sep_gap = (std::max)(line_h / 4 - 2, 1);
    const int track_top = rows_top + (view.pinned > 0 ? (view.pinned + 1) * line_h + sep_h + 2 + sep_gap : 0);
    const int track_h = view.pinned > 0 ? (std::min)(shown * line_h, rows_top + rows_h - track_top) : rows_h;
    const int thumb_h = lines > shown ? (std::max)(track_h * shown / lines, (std::min)(line_h, track_h)) : 0;

    const std::string header = Hex(theme.header);
    // the tab strip and the on-screen keys: between the panel and the title, which may be the highlight itself
    const rich_theme::Rgb band = Mix(theme.panel, theme.header, 0.25);
    const std::string strip = Hex(band), on_strip = Hex(TextOn(band));
    const std::string highlight = Hex(theme.highlight), on_highlight = Hex(TextOn(theme.highlight));

    std::string d;
    d.reserve(6144);
    d += "<rml>\n<head>\n<style>\n";
    d += "body { display: block; position: absolute; font-family: rich; font-weight: normal; left: " +
         Px(panel.left) + "; top: " + Px(panel.top) + "; width: " + Px(pw) + "; height: " + Px(ph) +
         "; font-size: " + PxF(font) + "; background-color: " + Hex(theme.panel) + "; color: " + Hex(theme.text) +
         "; }\n";
    d += "div { display: block; }\n";
    d += "#tabs { position: absolute; left: 0; top: 0; width: " + Px(pw) + "; height: " + Px(tab_h) +
         "; line-height: " + Px(tab_h) + "; font-size: " + PxF(tab_font) + "; background-color: " + strip +
         "; color: " + on_strip + "; white-space: nowrap; overflow: hidden; }\n";
    d += "#hintl { position: absolute; left: 0; top: 0; width: " + Px(hint_w) + "; text-align: center; }\n";
    d += "#hintr { position: absolute; right: 0; top: 0; width: " + Px(hint_w) + "; text-align: center; }\n";
    d += "#tabstrip { position: absolute; left: " + Px(hint_w) + "; top: 0; width: " +
         Px((std::max)(pw - 2 * hint_w, 1)) + "; height: " + Px(tab_h) +
         "; text-align: center; white-space: nowrap; overflow: hidden; }\n";
    d += ".button { display: inline-block; vertical-align: middle; width: " + Px(tab_h * 2 / 3) + "; height: " +
         Px(tab_h * 2 / 3) + "; }\n";
    d += ".arrow { font-size: 2.4em; }\n";
    d += ".tab { display: inline-block; padding: 0 0.8em; }\n";
    d += ".tab.current { background-color: " + highlight + "; color: " + on_highlight + "; }\n";
    d += "#rows { position: absolute; left: " + Px(pad) + "; top: " + Px(rows_top) + "; width: " + Px(rows_w) +
         "; height: " + Px(rows_h) + "; font-size: " + PxF(row_font) + "; overflow: hidden; }\n";
    d += ".row { height: " + Px(line_h) + "; line-height: " + Px(line_h) +
         "; padding: 0 0.5em; white-space: nowrap; overflow: hidden; }\n";
    if (table) {
        d += ".sep { height: " + Px(sep_h) + "; margin-bottom: " + Px(sep_gap) +
             "; border-bottom: 2px " + header + "; }\n";
        d += ".head { background-color: " + Hex(Mix(theme.panel, theme.header, 0.25)) + "; color: " +
             Hex(TextOn(Mix(theme.panel, theme.header, 0.25))) + "; }\n";
        d += ".odd { background-color: " + Hex(Mix(theme.panel, theme.header, 0.08)) + "; }\n";
        d += ".num { float: left; width: 2.5em; margin-right: 0.8em; text-align: center; }\n";
        d += ".name { float: left; width: 88%; overflow: hidden; }\n";
    }
    d += ".row.selected { background-color: " + highlight + "; color: " + on_highlight + "; }\n";
    d += ".label { float: left; width: 38%; overflow: hidden; }\n";
    d += ".label.alone { width: 100%; }\n";
    d += ".value { float: right; width: 60%; text-align: right; overflow: hidden; }\n";
    d += ".prev { padding: 0 0.7em 0 1.2em; }\n.next { padding: 0 0.5em 0 0.7em; }\n";  // wide enough for the mouse
    d += "#imagebox { position: absolute; left: " + Px(img_left) + "; top: " + Px(rows_top) + "; width: " +
         Px(img_w) + "; height: " + Px(img_h) + "; border: 2px " + header + "; }\n";
    // the box's own size (not 100%): the picture is stretched to the 16:9 box whatever the file's size
    d += "#image { display: block; width: " + Px(img_w) + "; height: " + Px(img_h) + "; }\n";
    d += "#desc { position: absolute; left: " + Px(pad) + "; top: " + Px(desc_top) + "; width: " +
         Px((std::max)(pw - 2 * pad, 1)) + "; height: " + Px(desc_h) + "; font-size: " + PxF(desc_font) +
         "; overflow: hidden; }\n";
    if (view.columns > 0) {  // the countries: the panel's whole width, no picture
        d += "#grid { position: absolute; left: " + Px(pad) + "; top: " + Px(rows_top) + "; width: " +
             Px((std::max)(pw - 2 * pad, 1)) + "; height: " + Px(rows_h) + "; overflow: hidden; }\n";
        d += ".cell { position: absolute; width: " + Px((std::max)(cell_w - row_h / 3 - 2, 1)) + "; height: " + Px(row_h) +
             "; line-height: " + Px(row_h) + "; padding-left: " + Px(row_h / 3) + "; font-size: " +
             PxF((std::min)(row_font * 0.9, cell_w * 0.075)) + "; white-space: nowrap; overflow: hidden; }\n";
        d += ".cell.selected { background-color: " + highlight + "; color: " + on_highlight + "; }\n";
    }
    d += ".flag { display: inline-block; width: " + Px(row_h * 3 / 4) + "; height: " + Px(row_h / 2) +
         "; margin-right: 0.4em; vertical-align: middle; }\n";
    d += ".key { position: absolute; text-align: center; background-color: " + strip + "; color: " + on_strip +
         "; width: " + Px((std::max)(key_w - 2, 1)) + "; height: " + Px((std::max)(key_h - 2, 1)) + "; line-height: " +
         Px((std::max)(key_h - 2, 1)) + "; font-size: " + PxF(key_font) + "; }\n";
    d += ".key.focus { background-color: " + highlight + "; color: " + on_highlight + "; }\n";
    d += "#track, #thumb { position: absolute; width: " + Px(bar_w) + "; }\n#track { background-color: " + strip +
         "; }\n#thumb { background-color: " + highlight + "; }\n";
    d += "#notice { position: absolute; left: " + Px(pad) + "; top: " + Px(rows_top) + "; width: " +
         Px((std::max)(pw - 2 * pad, 1)) + "; text-align: center; }\n";
    d += "</style>\n</head>\n<body id=\"panel\">\n";

    const auto hint = [&view](const char* button, const char* arrow) {  // both can be clicked
        return view.pad ? std::string("<img class=\"button\" src=\"button/") + button + "\"/>"
                        : std::string("<span class=\"arrow\">") + arrow + "</span>";
    };
    d += "<div id=\"tabs\">";
    if (view.tabs.size() > 1) d += "<div id=\"hintl\">" + hint("lb", "\xE2\x80\xB9") + "</div>";
    d += "<div id=\"tabstrip\">";
    for (std::size_t i = 0; i < view.tabs.size(); ++i) {
        d += static_cast<int>(i) == view.current_tab ? "<div class=\"tab current\">" : "<div class=\"tab\">";
        d += EscapeRml(view.tabs[i]);
        d += "</div>";
    }
    d += "</div>";
    if (view.tabs.size() > 1) d += "<div id=\"hintr\">" + hint("rb", "\xE2\x80\xBA") + "</div>";
    d += "</div>\n";

    if (!view.notice.empty()) {
        d += "<div id=\"notice\">" + EscapeRml(view.notice) + "</div>\n";
    } else if (!view.rows.empty()) {
        const menu_model::ViewRow* selected = nullptr;
        d += view.columns > 0 ? "<div id=\"grid\">" : "<div id=\"rows\">";
        bool headed = false;
        for (const menu_model::ViewRow& row : view.rows) {
            if (row.selected && !selected) selected = &row;
            if (view.columns > 0) {
                const int i = static_cast<int>(&row - view.rows.data());
                d += std::string("<div class=\"") + (row.selected ? "cell selected" : "cell") + "\" style=\"left: " +
                     Px(i % view.columns * cell_w) + "; top: " + Px(i / view.columns * row_h) + ";\">";
                if (!row.icon.empty()) d += "<img class=\"flag\" src=\"" + EscapeRml(row.icon) + "\"/>";
                d += EscapeRml(row.label + " (" + row.value + ")") + "</div>";
                continue;
            }
            if (in_table(row)) {
                const bool numbered = row.entry >= 0;
                const int at = view.Position(static_cast<int>(&row - view.rows.data())) - view.pinned;
                if (!headed) {
                    if (&row != &view.rows.front()) d += "<div class=\"sep\"></div>";
                    d += std::string("<div class=\"row head\">") + (numbered ? "<div class=\"num\">#</div>" : "") + "<div class=\"name\">" +
                         EscapeRml(view.tabs[static_cast<std::size_t>(view.current_tab)]) + "</div></div>";
                    headed = true;
                }
                d += row.selected ? "<div class=\"row selected\">" : (numbered ? row.entry : at) % 2 == 0 ? "<div class=\"row odd\">" : "<div class=\"row\">";
                if (numbered) d += "<div class=\"num\">" + std::to_string(row.entry + 1) + "</div>";
                d += "<div class=\"name\">";
                if (!row.icon.empty())
                    d += "<img class=\"flag\" src=\"" + EscapeRml(row.icon) + "\"/>";
                else if (table_flags)
                    d += "<div class=\"flag\"></div>";
                d += EscapeRml(row.label) + "</div></div>";
                continue;
            }
            d += row.selected ? "<div class=\"row selected\">" : "<div class=\"row\">";
            d += row.value.empty() && !row.arrows && !view.typing ? "<div class=\"label alone\">" : "<div class=\"label\">";
            d += EscapeRml(row.label) + "</div>";
            const bool arrows = row.selected && row.arrows;
            d += std::string("<div class=\"value\">") + (arrows ? "<span class=\"prev\">\xE2\x80\xB9</span>" : "") +
                 (row.icon.empty() ? "" : "<img class=\"flag\" src=\"" + EscapeRml(row.icon) + "\"/>") + EscapeRml(row.value) + (arrows ? "<span class=\"next\">\xE2\x80\xBA</span>" : "") + (row.selected && view.typing ? "|" : "") + "</div>";
            d += "</div>";
        }
        d += "</div>\n";
        if (thumb_h > 0) {
            const int first = (std::min)((view.first_visible - view.pinned) / cells, lines - shown);
            const auto bar = [&](const char* id, int top, int height) {
                d += std::string("<div id=\"") + id + "\" style=\"left: " + Px(bar_left) + "; top: " + Px(top) +
                     "; height: " + Px(height) + ";\"></div>";
            };
            bar("track", track_top, track_h);
            bar("thumb", track_top + (track_h - thumb_h) * first / (lines - shown), thumb_h);
        }
        if (view.columns == 0) {
            d += "<div id=\"imagebox\">";
            if (selected && !selected->image.empty())
                d += "<img id=\"image\" src=\"" + EscapeRml(selected->image) + "\"/>";
            d += "</div>\n";
        }
        d += "<div id=\"desc\">" + (selected ? EscapeRmlLines(selected->desc) : std::string()) + "</div>\n";
    }
    if (view.osk_visible) {
        for (int k = 0; k < menu_session::kOskKeys; ++k) {
            d += k == view.osk_focus ? "<div class=\"key focus\"" : "<div class=\"key\"";
            d += " style=\"left: " + Px(img_left + k % menu_session::kOskColumns * key_w) + "; top: " +
                 Px(osk_top + k / menu_session::kOskColumns * key_h) + ";\">" + EscapeRml(menu_session::OskLabel(k)) +
                 "</div>";
        }
        d += "\n";
    }
    d += "</body>\n</rml>\n";
    return d;
}

// The mouse pointer, for when Windows' own is hidden: a document of its own, moved by its left / top.
inline std::string BuildPointer(int h) {
    using detail::Px;
    const int u = (std::max)(h / 1080, 1);
    std::string d = "<rml>\n<head>\n<style>\nbody { display: block; position: absolute; width: " + Px(14 * u) +
                    "; height: " + Px(20 * u) + "; pointer-events: none; }\ndiv { display: block; position: absolute; height: " +
                    Px(u) + "; }\n.o { background-color: #000000; }\n.i { background-color: #FFFFFF; }\n</style>\n</head>\n<body>";
    const auto bar = [&](const char* cls, int x, int y, int n) {
        d += std::string("<div class=\"") + cls + "\" style=\"left: " + Px(x * u) + "; top: " + Px(y * u) + "; width: " +
             Px(n * u) + ";\"></div>";
    };
    for (int y = 0; y < 18; ++y) {  // the arrow's edge, then its tail
        const int n = y < 13 ? y + 1 : 18 - y;
        bar("o", 0, y, n);
        if (y > 1 && n > 2) bar("i", 1, y, n - 2);
    }
    return d + "</body>\n</rml>\n";
}

}  // namespace rich_rml
