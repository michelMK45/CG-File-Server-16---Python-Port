// menu_model.h - the Rich menu's model: what FIFA's native R3 menu (cgfs-ingame tools/menudata.py, the AS2 data
// movie) shows for a menu.txt, as plain data the plugin can draw. A port of M.build and the list-tab code
// (M.setupList / listView / openEdit / summary) and clip.imageOf. Nothing here changes a value: the edit half is
// menu_session.h, over a copy of the Prepared menu.
// When this and the AS2 disagree, the AS2 is right (golden views in golden/, written from the movie in aptsim by
// cgfs-ingame tests/rich_golden.py; TestModelGolden compares Dump with them).
//
//   Parse(menu_file)            the whole menu.txt: data chunks ('\x1e') read as the menu reads them, the stadium
//                               catalog after '\x1d' kept (unused this phase)
//   Build(model, nav, lang)     the tab strip and the rows of the current tab (a list tab: its list, or the entry
//                               nav opened), each with label / shown value / description / image
//   Dump(model, lang, tab)      every tab's rows in the golden view format (tests/rich_golden.py docstring)
//
// `lang` is the language the host sends (its M.lang); like M.resolveLang a code the text table does not know falls
// back to the data's LANG, else no language (the tokens then render in English, as M.word).
// Pure: no Windows, no files, no clock. Everything is inline.
#pragma once

#include <cmath>
#include <cstddef>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <map>
#include <string>
#include <utility>
#include <vector>

#include "rich_texts.h"
#include "rich_tokens.h"

namespace menu_model {

// The menu.txt as read, before any language: KEY=value lines (first '=' splits; a later line replaces the value),
// KEY+=more continuation lines (datafile.pack) and the order the keys first came in.
struct Model {
    std::map<std::string, std::string> kv;
    std::map<std::string, std::vector<std::string>> cont;
    std::vector<std::string> names;
    std::string catalog;  // after '\x1d': the picker's stadiums (the bridge parses it: MenuState::stadiums)
};

// What the earlier saves of this FIFA session left (the AS2's _global state): kept by the caller between opens.
// While the app has not applied the last one (ACK < save_seq) the plain rows show these values, not the data's.
struct Saved {
    long long seq = 0;       // the last record number (the host's too: both menus share it)
    long long save_seq = 0;  // the last record saved by this menu; 0: none
    std::map<std::string, std::pair<double, std::string>> rows;  // plain row -> value and its text
};

// Where the player is: tab index, highlighted row of the rows shown, the list entry opened (list tabs).
// first_visible is the first row of the window the view shows (kVisibleRows rows around the selection); Build
// corrects it to keep the selection inside and View::first_visible says what it settled on.
struct Nav {
    int tab = 0;
    int row = 0;
    int entry = 0;
    bool in_entry = false;
    int first_visible = 0;
};

struct ViewRow {
    std::string name;   // the row's data name (STADIUMSCOPE, STADIUMENTRY0...)
    std::string label;  // its title
    std::string value;  // labels()[current]; empty for rows without a value ("+ Agregar", entries)
    std::string desc;   // row.description(): its text, '\n', the data's INFO
    std::string image;  // clip.imageOf (relative to data/ui; empty: the logo / none)
    std::string video;  // clip.videoOf (VID_: "data\\ui\\...vp8", FIFA's own player shows it; empty: none)
    bool selected = false;  // marks rows[selected_row - first_visible] of the View (window-relative)
    int entry = -1;     // a list tab's entry row in its list: the entry's position in the list (ADVANCE opens it);
                        // not relative to the window; -1 for any other row
    bool arrows = false;  // LEFT / RIGHT change its value (more than one, and not locked)
    std::string icon;     // a country's flag (relative to data/ui): before the value of a filter, else before the label
};

// rows the panel shows at once; a longer list is windowed around the selection
constexpr int kVisibleRows = 12;

struct View {
    std::vector<std::string> tabs;  // rendered labels
    int current_tab = 0;
    bool in_entry = false;          // the rows are an opened entry's
    int entry = -1;
    std::vector<ViewRow> rows;      // the window: at most kVisibleRows of the total_rows, from first_visible
    int first_visible = 0;          // position (in all the rows) of rows[pinned]
    int pinned = 0;                 // the first rows, always shown: the window is of the ones after them
    int total_rows = 0;             // all the rows of the tab (or entry)
    int columns = 0;                // > 0: the rows are cells of a grid (the countries), left to right
    int selected_row = 0;           // position of the selected row in ALL the rows (absolute, not window-relative)
    bool typing = false;            // the search field takes text (the selected row is it)
    bool osk_visible = false;       // the on-screen keyboard is shown
    int osk_focus = 0;              // its focused key (menu_session::kOskKeys)
    bool pad = true;                // the player uses a controller: button pictures, else arrows to click (rich_core.h)
    bool video = false;             // FIFA plays the selected row's video where the picture goes: the panel leaves a hole
    std::string notice;             // the data has no tabs: what to say instead (no rows then)
    bool server_off = false;        // the notice is that Server 16 is closed: its pictures go under it
    std::uint64_t version = 0;      // a hash of everything above but pad: changes whenever anything shown changes

    int Position(int i) const { return i < pinned ? i : first_visible + i - pinned; }  // of rows[i], in all the rows
};

namespace detail {

constexpr char kChunkSep = '\x1e';
constexpr char kCatalogSep = '\x1d';

// texts of the menu itself (menudata.py LIST_TEXTS): used when the data does not send its own
constexpr const char* kAddTitle = "+ Agregar";
constexpr const char* kAddDesc = "Pulsa A para añadir uno nuevo.";
constexpr const char* kSaveTitle = "Guardar";
constexpr const char* kSaveDesc = "Pulsa A para guardarlo y volver a la lista. Atrás: volver sin guardar.";
constexpr const char* kDelTitle = "Quitar";
constexpr const char* kDelDesc = "Pulsa A para quitarlo de la lista.";
constexpr const char* kMatchTitle = "En el partido";
constexpr const char* kMatchDesc = "Cuál se usa en este partido.";
constexpr const char* kEntryDesc = "Pulsa A para cambiarlo.";
constexpr const char* kRandom = "Selector/Al azar";
constexpr const char* kBehind = " · tu último guardado aún no ha llegado a la app";

// the built-in structure (model.TOGGLES): a tab per row, used for what the data does not name
struct BuiltIn {
    const char* name;
    const char* label;
    const char* title;
    const char* desc;
    std::vector<std::string> values;
};

inline const std::vector<BuiltIn>& BuiltIns() {
    static const std::vector<BuiltIn> rows = {
        {"STADIUM", "Estadio", "Estadio del partido", "El estadio que el Server 16 pondrá en el próximo partido.",
         {"Automático (Server 16)", "Camp Nou", "Santiago Bernabéu", "Old Trafford", "Allianz Arena",
          "Estadio Azteca"}},
        {"SCOREBOARD", "Marcador", "Marcador por defecto",
         "El marcador de los amistosos y de los partidos sin otra asignación (Default / Friendly del Server 16).",
         {"Original de FIFA 16", "LaLiga", "Premier League", "Champions League", "Mundial"}},
        {"TVLOGO", "Logo TV", "Logo de TV por defecto",
         "La mosca de televisión de los amistosos y de los partidos sin otra asignación (Default / Friendly).",
         {"Ninguno", "Movistar+", "Sky Sports", "DAZN"}},
        {"MOVIES", "Vídeos", "Vídeos de entrada", "Vídeos de introducción y salida de los equipos.",
         {"Activados", "Desactivados"}},
        {"KITS", "Equipaciones", "Equipaciones", "Qué equipaciones carga el Kit Mixer.",
         {"Originales", "Clásicas", "Personalizadas"}},
    };
    return rows;
}

inline const BuiltIn* FindBuiltIn(const std::string& name) {
    for (const BuiltIn& b : BuiltIns()) {
        if (name == b.name) return &b;
    }
    return nullptr;
}

// String.split: always at least one part ("" -> [""])
inline std::vector<std::string> Split(const std::string& s, char sep) {
    std::vector<std::string> out;
    std::size_t start = 0;
    for (;;) {
        const std::size_t at = s.find(sep, start);
        out.push_back(s.substr(start, at == std::string::npos ? std::string::npos : at - start));
        if (at == std::string::npos) return out;
        start = at + 1;
    }
}

// M.split: undefined or '' -> []
inline std::vector<std::string> SplitM(const std::string* s, char sep) {
    if (s == nullptr || s->empty()) return {};
    return Split(*s, sep);
}

// Number(text): NaN for anything that is not a whole number text (an empty text too)
inline double Number(const std::string& text) {
    std::size_t a = 0, b = text.size();
    while (a < b && (text[a] == ' ' || text[a] == '\t')) ++a;
    while (b > a && (text[b - 1] == ' ' || text[b - 1] == '\t')) --b;
    if (a == b) return std::nan("");
    const std::string t = text.substr(a, b - a);
    char* end = nullptr;
    const double v = std::strtod(t.c_str(), &end);
    if (end == nullptr || *end != '\0') return std::nan("");
    return v;
}

// a number as ActionScript writes it (n + '')
inline std::string NumStr(double v) {
    if (std::isnan(v)) return "NaN";
    char buf[64];
    if (v == std::floor(v) && std::fabs(v) < 1e15) {
        std::snprintf(buf, sizeof(buf), "%lld", static_cast<long long>(v));
    } else {
        std::snprintf(buf, sizeof(buf), "%.15g", v);
    }
    return buf;
}

// list[i], or nullptr (undefined) when i is not a whole index inside it
inline const std::string* At(const std::vector<std::string>& list, double i) {
    if (!(i >= 0) || i != std::floor(i) || i >= static_cast<double>(list.size())) return nullptr;
    return &list[static_cast<std::size_t>(i)];
}

inline bool ValidIndex(double i, std::size_t size) { return i >= 0 && i < static_cast<double>(size); }

struct Row {
    std::string name, title, desc;
    std::vector<std::string> L, img, vid;
    std::vector<std::vector<std::string>> groups, img_groups, vid_groups;
    int parent = -1;
    std::vector<int> children;
    double def = 0;
    bool named = false;   // a list tab's entry row: its one value is a stadium's name
    int position = -1;    // a pool row: the entry it shows
    bool plain = true;    // in the record as NAME=<sel>:<text> (not a row the menu made, not one of a list tab)
};

struct Tab {
    std::string key, name;
    std::vector<int> settings;  // the rows shown (a list tab: its list view)
    // list tab (LIST_<key>)
    int entry = -1, scope = -1, add = -1, del = -1, save = -1, match = -1;
    std::string first_match, entry_desc;
    std::vector<int> edit_new;    // a new one's rows: the entry row and its dependents, Guardar
    std::vector<int> edit_entry;  // an entry's rows: the same with Quitar before Guardar
    std::vector<int> pool;        // entry rows, made once
    std::map<std::string, std::vector<std::string>> lists, list_imgs;
    std::map<std::string, double> match_sel;
};

// M after M.build in one language (and the list views made)
struct Menu {
    std::string lang;  // "" = no language (M.lang undefined)
    std::map<std::string, std::string> kv;
    std::map<std::string, std::vector<std::string>> cont;
    std::string info;
    std::vector<Tab> tabs;
    std::vector<Row> rows;
    std::map<std::string, int> by_name;
    std::map<std::string, double> work, memo;

    const std::string* Kv(const std::string& key) const {
        const auto it = kv.find(key);
        return it == kv.end() ? nullptr : &it->second;
    }
    std::string Def(const std::string& key, const std::string& other) const {
        const std::string* v = Kv(key);
        return v != nullptr ? *v : other;
    }
    double Work(const std::string& name) const {
        const auto it = work.find(name);
        return it == work.end() ? std::nan("") : it->second;
    }

    // M.list: a|b|c and its KEY+= continuation lines
    std::vector<std::string> List(const std::string& key) const {
        const std::string* value = Kv(key);
        const auto extra = cont.find(key);
        if (extra == cont.end()) return SplitM(value, '|');
        std::vector<std::string> out = Split(value != nullptr ? *value : std::string(), '|');
        for (const std::string& more : extra->second) {
            for (const std::string& part : Split(more, '|')) out.push_back(part);
        }
        return out;
    }

    // M.images: IMG_<key> with IMGPRE_/IMGSUF_ put back around every non-empty name
    std::vector<std::string> Images(const std::string& key) const {
        std::vector<std::string> out = List("IMG_" + key);
        const std::string* pre = Kv("IMGPRE_" + key);
        if (pre == nullptr) return out;
        const std::string suf = Def("IMGSUF_" + key, "");
        for (std::string& path : out) {
            if (!path.empty()) path = *pre + path + suf;
        }
        return out;
    }

    // M.pathKey: the values of the rows above, top-down, joined by '.' (a named row by its value's text)
    std::string PathKey(int row) const {
        std::string key;
        bool first = true;
        for (int above = rows[row].parent; above >= 0; above = rows[above].parent) {
            const Row& a = rows[above];
            std::string part;
            if (a.named) {
                const std::string* text = At(a.L, Work(a.name));
                part = text != nullptr ? *text : "undefined";
            } else {
                part = NumStr(Work(a.name));
            }
            key = first ? part : part + "." + key;
            first = false;
        }
        return key;
    }

    // M.selFor: what this visit left on the path, else the data's NAME_SEL@<path>, else NAME_DEF
    double SelFor(int row) const {
        const Row& r = rows[row];
        const std::string path = PathKey(row);
        double sel = 0;
        bool found = false;
        const auto m = memo.find(r.name + "@" + path);
        if (m != memo.end()) {
            sel = m->second;
            found = true;
        } else if (const std::string* v = Kv(r.name + "_SEL@" + path)) {
            sel = Number(*v);
            found = true;
        }
        if (!found || !ValidIndex(sel, r.L.size())) sel = ValidIndex(r.def, r.L.size()) ? r.def : 0;
        return sel;
    }

    // M.pick. saved: null unless the app is behind (then the data's _SEL is older than the player's choice)
    double Pick(int row, const Saved* saved) const {
        const Row& r = rows[row];
        double sel = -1;
        if (saved == nullptr) {
            if (const std::string* v = Kv(r.name + "_SEL")) sel = Number(*v);
        } else {
            const auto was = saved->rows.find(r.name);
            if (was != saved->rows.end()) {
                for (std::size_t i = 0; i < r.L.size(); ++i) {
                    if (r.L[i] == was->second.second) sel = static_cast<double>(i);
                }
                if (sel == -1 && r.parent < 0) sel = was->second.first;
            }
        }
        if (!ValidIndex(sel, r.L.size())) sel = ValidIndex(r.def, r.L.size()) ? r.def : 0;
        return sel;
    }

    // M.setGroup
    void SetGroup(int row, double g) {
        Row& r = rows[row];
        if (r.named) return;
        const bool ok = g >= 0 && g == std::floor(g);
        const std::size_t i = ok ? static_cast<std::size_t>(g) : 0;
        r.L = ok && i < r.groups.size() ? r.groups[i] : std::vector<std::string>{"-"};
        r.img = ok && i < r.img_groups.size() ? r.img_groups[i] : std::vector<std::string>{};
        r.vid = ok && i < r.vid_groups.size() ? r.vid_groups[i] : std::vector<std::string>{};
    }

    // M.refreshBelow
    void RefreshBelow(int row) {
        const std::vector<int> children = rows[row].children;
        for (int child : children) {
            SetGroup(child, Work(rows[row].name));
            work[rows[child].name] = SelFor(child);
            RefreshBelow(child);
        }
    }

    // M.addRow
    int AddRow(const std::string& name, const std::string& title, const std::string& desc,
               const std::vector<std::string>& labels) {
        Row r;
        r.name = name;
        r.title = title;
        r.desc = desc;
        r.L = labels;
        r.plain = false;
        rows.push_back(r);
        const int id = static_cast<int>(rows.size()) - 1;
        work[name] = 0;
        by_name[name] = id;
        return id;
    }

    // M.listPath / M.listOf (the 'p' + path key)
    std::string ListPath(const Tab& tab) const {
        return tab.scope >= 0 ? NumStr(Work(rows[tab.scope].name)) : std::string();
    }
    std::vector<std::string> ListOf(Tab& tab) {
        const std::string path = ListPath(tab);
        const std::string key = "p" + path;
        if (tab.lists.find(key) == tab.lists.end()) {
            const std::string suffix = path.empty() ? std::string() : "@" + path;
            const std::string& n = rows[tab.entry].name;
            const std::vector<std::string> parts = List(n + "_LIST" + suffix);
            const std::vector<std::string> pics = Images(n + "LIST" + suffix);
            std::vector<std::string> list, imgs;
            for (std::size_t i = 0; i < parts.size(); ++i) {
                if (parts[i].empty()) continue;
                list.push_back(parts[i]);
                imgs.push_back(i < pics.size() ? pics[i] : std::string());
            }
            double sel = Number(Def(n + "MATCH_SEL" + suffix, "0"));
            if (!(sel >= 0 && sel <= static_cast<double>(list.size()))) sel = 0;
            tab.lists[key] = list;
            tab.list_imgs[key] = imgs;
            tab.match_sel[key] = sel;
        }
        return tab.lists[key];
    }

    // M.poolRow
    int PoolRow(Tab& tab, std::size_t k) {
        while (tab.pool.size() <= k) {
            tab.pool.push_back(AddRow(rows[tab.entry].name + "ENTRY" + std::to_string(tab.pool.size()), "",
                                      tab.entry_desc, {""}));
        }
        return tab.pool[k];
    }

    // M.summary: "<title>: <value>. " per dependent row of the entry, for that entry
    std::string Summary(const Tab& tab, const std::string& name) {
        Row& entry = rows[tab.entry];
        const std::vector<std::string> keep = entry.L;
        entry.L = {name};
        std::string text;
        for (int child : rows[tab.entry].children) {
            const std::string* value = At(rows[child].L, SelFor(child));
            text += rows[child].title + ": " + (value != nullptr ? *value : std::string("undefined")) + ". ";
        }
        rows[tab.entry].L = keep;
        return text;
    }

    // M.listView: [scope] [+ Agregar] [match] [an entry row per stadium of the scope's list]
    void ListView(Tab& tab) {
        std::vector<int> ids;
        if (tab.scope >= 0) ids.push_back(tab.scope);
        ids.push_back(tab.add);
        ids.push_back(tab.match);
        const std::vector<std::string> list = ListOf(tab);
        const std::vector<std::string> pics = tab.list_imgs["p" + ListPath(tab)];
        std::vector<std::string> labels = {tab.first_match}, imgs = {""};
        for (std::size_t k = 0; k < list.size(); ++k) {
            const int r = PoolRow(tab, k);
            const std::string pic = k < pics.size() ? pics[k] : std::string();
            rows[r].title = list[k];
            rows[r].position = static_cast<int>(k);
            rows[r].img = {pic};
            rows[r].desc = tab.entry_desc + "\n" + Summary(tab, list[k]);
            ids.push_back(r);
            labels.push_back(list[k]);
            imgs.push_back(pic);
        }
        rows[tab.match].L = labels;
        rows[tab.match].img = imgs;
        work[rows[tab.match].name] = tab.match_sel["p" + ListPath(tab)];
        tab.settings = ids;
    }

    // M.setupList (the picker is menu_session.h's: its rows are not made here)
    void SetupList(Tab& tab) {
        const std::string* list_row = Kv("LIST_" + tab.key);
        if (list_row == nullptr) return;
        const auto found = by_name.find(*list_row);
        if (found == by_name.end()) return;
        const int entry = found->second;
        const std::string n = rows[entry].name;
        tab.entry = entry;
        tab.scope = rows[entry].parent;
        rows[entry].named = true;
        rows[entry].L = {"-"};
        rows[entry].img.clear();
        work[n] = 0;
        std::vector<int> listed;
        bool seen = false;
        for (int r : tab.settings) {
            rows[r].plain = false;
            if (r == entry) seen = true;
            if (seen) listed.push_back(r);
        }
        tab.add = AddRow(n + "ADD", Def("TITLE_" + n + "ADD", kAddTitle), Def("DESC_" + n + "ADD", kAddDesc), {""});
        tab.del = AddRow(n + "DEL", Def("TITLE_" + n + "DEL", kDelTitle), Def("DESC_" + n + "DEL", kDelDesc), {""});
        tab.save = AddRow(n + "SAVE", Def("TITLE_" + n + "SAVE", kSaveTitle), Def("DESC_" + n + "SAVE", kSaveDesc),
                          {""});
        tab.match = AddRow(n + "MATCH", Def("TITLE_" + n + "MATCH", kMatchTitle),
                           Def("DESC_" + n + "MATCH", kMatchDesc), {kRandom});
        tab.first_match = Def(n + "MATCH_FIRST", kRandom);
        tab.entry_desc = Def("DESC_" + n + "ENTRY", kEntryDesc);
        tab.edit_new = listed;
        tab.edit_new.push_back(tab.save);
        tab.edit_entry = listed;
        tab.edit_entry.push_back(tab.del);
        tab.edit_entry.push_back(tab.save);
        ListView(tab);
    }

    // M.openEdit for entry `position` of the list (the stadium row shows that one stadium)
    void OpenEdit(Tab& tab, std::size_t position) {
        const std::vector<std::string> list = ListOf(tab);
        const std::vector<std::string> pics = tab.list_imgs["p" + ListPath(tab)];
        Row& entry = rows[tab.entry];
        entry.L = {position < list.size() ? list[position] : std::string("undefined")};
        entry.img = {position < pics.size() ? pics[position] : std::string()};
        work[entry.name] = 0;
        RefreshBelow(tab.entry);
        tab.settings = tab.edit_entry;
    }

    // clip.imageOf: the row's own for its value; a row without images borrows its first dependent's, else its
    // parent's
    std::string ImageOf(int row) const { return MediaOf(row, &Row::img); }
    std::string VideoOf(int row) const { return MediaOf(row, &Row::vid); }  // clip.videoOf: the same rule

    std::string MediaOf(int row, std::vector<std::string> Row::* list) const {
        const Row& r = rows[row];
        const std::string* path = nullptr;
        if (!(r.*list).empty()) {
            path = At(r.*list, Work(r.name));
        } else if (!r.children.empty()) {
            const Row& c = rows[r.children[0]];
            path = At(c.*list, Work(c.name));
        } else if (r.parent >= 0) {
            const Row& p = rows[r.parent];
            path = At(p.*list, Work(p.name));
        }
        return path != nullptr ? *path : std::string();
    }

    std::string Shown(int row) const {
        const std::string* value = At(rows[row].L, Work(rows[row].name));
        return value != nullptr ? *value : std::string();
    }

    std::string Description(int row) const { return rows[row].desc + "\n" + info; }
};

// M.pickLang: one of the table's languages for a code ('spa', 'SPA', 'spa_es', 'es', 'es-ES', 'spa,es'), else ""
inline std::string PickLang(const std::string& code) {
    std::string text = code;
    for (char& c : text) {
        if (c >= 'A' && c <= 'Z') c = static_cast<char>(c - 'A' + 'a');
    }
    if (text.empty() || text == "undefined") return "";
    auto known = [](const std::string& name) {
        for (const rich_texts::Language& l : rich_texts::kLanguages) {
            if (name == l.name) return true;
        }
        return false;
    };
    if (known(text)) return text;
    const std::string head = Split(Split(Split(text, '_')[0], '-')[0], ',')[0];
    if (known(head)) return head;
    static const std::map<std::string, std::string> two = {
        {"en", "eng"}, {"es", "spa"}, {"fr", "fre"}, {"de", "ger"}, {"it", "ita"}, {"pt", "por"},
        {"nl", "dut"}, {"sv", "swe"}, {"no", "nor"}, {"nb", "nor"}, {"da", "dan"}, {"pl", "pol"},
        {"ru", "rus"}, {"cs", "cze"}, {"tr", "tur"}, {"ar", "ara"}, {"zh", "chi"}};
    const auto it = two.find(head);
    return it != two.end() ? it->second : std::string();
}

// M.build for one language (saved: what earlier saves left; null: nothing)
inline Menu Make(const Model& model, const std::string& lang_in, const Saved* saved = nullptr) {
    Menu m;
    m.kv = model.kv;
    m.cont = model.cont;
    m.lang = PickLang(lang_in);
    if (m.lang.empty()) {
        const auto app = model.kv.find("LANG");
        if (app != model.kv.end()) m.lang = PickLang(app->second);
    }
    // the app's keys in the language: every value and continuation (M.tr)
    for (const std::string& name : model.names) {
        m.kv[name] = rich_tokens::Render(m.kv[name], m.lang);
        const auto extra = m.cont.find(name);
        if (extra != m.cont.end()) {
            for (std::string& more : extra->second) more = rich_tokens::Render(more, m.lang);
        }
    }
    const std::string* info = m.Kv("INFO");
    m.info = info != nullptr ? *info
                             : "Datos de la app (" + m.Def("SOURCE", "undefined") + ", " + m.Def("STAMP", "undefined") + ")";
    const std::string* ack = m.Kv("ACK");
    const bool behind = saved != nullptr && saved->save_seq > 0 &&
                        (ack == nullptr || Number(*ack) < static_cast<double>(saved->save_seq));
    if (behind) m.info += m.Def("BEHIND", kBehind);
    std::vector<std::string> tab_names;
    if (const std::string* tabs = m.Kv("TABS")) {
        tab_names = SplitM(tabs, '|');
    } else {
        for (const BuiltIn& b : BuiltIns()) tab_names.push_back(b.name);
    }
    for (const std::string& tname : tab_names) {
        Tab tab;
        tab.key = tname;
        const BuiltIn* tab_built_in = FindBuiltIn(tname);
        if (const std::string* label = m.Kv("TAB_" + tname)) {
            tab.name = *label;
        } else if (!m.lang.empty() && tab_built_in != nullptr) {
            std::string word = "tab_" + tname;
            for (std::size_t i = 4; i < word.size(); ++i) {
                if (word[i] >= 'A' && word[i] <= 'Z') word[i] = static_cast<char>(word[i] - 'A' + 'a');
            }
            tab.name = rich_tokens::Render("{{" + word + "}}", m.lang);
        } else {
            tab.name = tab_built_in != nullptr ? tab_built_in->label : tname;
        }
        const std::vector<std::string> row_names =
            m.Kv("ROWS_" + tname) != nullptr ? SplitM(m.Kv("ROWS_" + tname), '|') : std::vector<std::string>{tname};
        for (const std::string& name : row_names) {
            const BuiltIn* known = FindBuiltIn(name);
            Row row;
            row.name = name;
            row.title = m.Def("TITLE_" + name, known != nullptr ? known->title : name);
            row.desc = m.Def("DESC_" + name, known != nullptr ? known->desc : "");
            row.L = m.Kv(name) != nullptr ? m.List(name) : (known != nullptr ? known->values : std::vector<std::string>{});
            if (row.L.empty()) row.L = {"-"};
            row.img = m.Images(name);
            row.vid = m.List("VID_" + name);
            const std::string* def = m.Kv(name + "_DEF");
            row.def = def != nullptr ? Number(*def) : 0;
            int parent = -1;
            if (const std::string* p = m.Kv("PARENT_" + name)) {
                const auto it = m.by_name.find(*p);
                if (it != m.by_name.end()) parent = it->second;
            }
            m.rows.push_back(row);
            const int id = static_cast<int>(m.rows.size()) - 1;
            if (parent >= 0) {
                Row& r = m.rows[id];
                r.parent = parent;
                for (std::size_t g = 0; g < m.rows[parent].L.size(); ++g) {
                    const std::string key = name + "@" + std::to_string(g);
                    std::vector<std::string> group = m.Kv(key) != nullptr ? m.List(key) : r.L;
                    if (group.empty()) group = {"-"};
                    r.groups.push_back(group);
                    r.img_groups.push_back(m.Kv("IMG_" + key) != nullptr ? m.Images(key) : r.img);
                    r.vid_groups.push_back(m.Kv("VID_" + key) != nullptr ? m.List("VID_" + key) : r.vid);
                }
                m.rows[parent].children.push_back(id);
                m.SetGroup(id, m.Work(m.rows[parent].name));
            }
            double sel = parent >= 0 && !behind ? m.SelFor(id) : m.Pick(id, behind ? saved : nullptr);
            if (parent >= 0 && !behind && m.Kv(name + "_SEL@" + m.PathKey(id)) == nullptr) {
                if (const std::string* plain = m.Kv(name + "_SEL")) {
                    const double v = Number(*plain);
                    if (v < static_cast<double>(m.rows[id].L.size())) sel = v;  // (no lower bound, as the AS2)
                }
            }
            m.work[name] = sel;
            if (parent >= 0) m.memo[name + "@" + m.PathKey(id)] = sel;
            m.by_name[name] = id;
            tab.settings.push_back(id);
        }
        m.tabs.push_back(tab);
    }
    for (Tab& tab : m.tabs) m.SetupList(tab);
    return m;
}

inline std::string Escape(const std::string& field) {
    std::string out;
    for (char c : field) {
        if (c == '\n') {
            out += "\\n";
        } else {
            out += c;
        }
    }
    return out;
}

inline void Hash(std::uint64_t& h, const std::string& s) {
    for (unsigned char c : s) {
        h ^= c;
        h *= 1099511628211ull;
    }
    h ^= 0xff;  // a field boundary
    h *= 1099511628211ull;
}

inline int Clamp(int v, int lo, int hi) { return v < lo ? lo : (v > hi ? hi : v); }

// where a window of kVisibleRows starts: it stays while the selection is in it, else it moves just enough
inline int FirstVisible(int first, int selected, int total, int window = kVisibleRows) {
    if (total <= window) return 0;
    first = Clamp(first, 0, total - window);
    if (selected < first) first = selected;
    if (selected >= first + window) first = selected - window + 1;
    return first;
}

// View::version: a hash of everything shown
inline std::uint64_t HashView(const View& v) {
    std::uint64_t h = 14695981039346656037ull;
    for (const std::string& t : v.tabs) Hash(h, t);
    Hash(h, std::to_string(v.current_tab) + (v.in_entry ? "+" : "-") + std::to_string(v.entry));
    Hash(h, std::to_string(v.first_visible) + "/" + std::to_string(v.total_rows) + "/" + std::to_string(v.columns) + "/" +
                std::to_string(v.pinned));
    Hash(h, std::string(v.typing ? "t" : "-") + (v.osk_visible ? "k" : "-") + std::to_string(v.osk_focus));
    for (const ViewRow& r : v.rows) {
        Hash(h, r.name);
        Hash(h, r.label);
        Hash(h, r.value);
        Hash(h, r.desc);
        Hash(h, r.image);
        Hash(h, r.video);
        Hash(h, r.icon);
        Hash(h, std::string(r.selected ? "1" : "0") + (r.arrows ? "a" : "-"));
    }
    Hash(h, v.notice);
    Hash(h, v.server_off ? "off" : "");
    return h;
}

}  // namespace detail

// The whole menu.txt as the menu reads it (M.build's reading of the chunks the plugin serves).
inline Model Parse(const std::string& menu_file) {
    Model model;
    const std::size_t cat = menu_file.find(detail::kCatalogSep);
    const std::string data = menu_file.substr(0, cat);
    if (cat != std::string::npos) model.catalog = menu_file.substr(cat + 1);
    for (const std::string& chunk : detail::Split(data, detail::kChunkSep)) {
        for (const std::string& line : detail::SplitM(&chunk, '\n')) {
            const std::size_t eq = line.find('=');
            if (eq == std::string::npos) continue;
            const std::string key = line.substr(0, eq);
            const std::string value = line.substr(eq + 1);
            const std::vector<std::string> plus = detail::Split(key, '+');
            if (plus.size() == 2 && plus[1].empty() && model.kv.count(plus[0]) != 0) {
                model.cont[plus[0]].push_back(value);
                continue;
            }
            if (model.kv.count(key) == 0) model.names.push_back(key);
            model.kv[key] = value;
        }
    }
    return model;
}

// The menu as M.build leaves it in one language, made once per open: the model is read-only while the menu is open,
// so every view of it is a Build from this (Make renders every value and list, which is not free).
using Prepared = detail::Menu;

inline Prepared Prepare(const Model& model, const std::string& lang, const Saved* saved = nullptr) {
    return detail::Make(model, lang, saved);
}

// What the panel shows for nav (out-of-range parts of nav are clamped; an entry that is not there is not opened).
// windowed: only the kVisibleRows around the selection (first_visible settled from nav.first_visible); false: every row
// (the key rules navigate the whole list). `base` is not changed: an opened entry is built on a copy.
inline View BuildFrom(const Prepared& base, const Nav& nav, bool windowed = true) {
    View v;
    for (const detail::Tab& tab : base.tabs) v.tabs.push_back(tab.name);
    if (base.tabs.empty()) {
        v.notice = rich_tokens::Render("{{no_data}}", base.lang);
    } else {
        v.current_tab = detail::Clamp(nav.tab, 0, static_cast<int>(base.tabs.size()) - 1);
        const std::size_t tab_index = static_cast<std::size_t>(v.current_tab);
        const detail::Menu* shown = &base;
        detail::Menu opened;  // a copy, only when an entry is opened (OpenEdit changes the rows and their values)
        if (base.tabs[tab_index].entry >= 0 && nav.in_entry && nav.entry >= 0) {
            opened = base;
            detail::Tab& tab = opened.tabs[tab_index];
            if (static_cast<std::size_t>(nav.entry) < opened.ListOf(tab).size()) {
                opened.OpenEdit(tab, static_cast<std::size_t>(nav.entry));
                v.in_entry = true;
                v.entry = nav.entry;
                shown = &opened;
            }
        }
        const detail::Menu& m = *shown;
        const detail::Tab& tab = m.tabs[tab_index];
        std::vector<ViewRow> all;
        for (int id : tab.settings) {
            ViewRow row;
            row.name = m.rows[id].name;
            row.label = m.rows[id].title;
            row.value = m.Shown(id);
            row.desc = m.Description(id);
            row.image = m.ImageOf(id);
            row.video = m.VideoOf(id);
            if (!v.in_entry && tab.entry >= 0) {
                for (int p : tab.pool) {
                    if (p == id) row.entry = m.rows[id].position;
                }
            }
            all.push_back(row);
        }
        v.total_rows = static_cast<int>(all.size());
        if (!all.empty()) {
            v.selected_row = detail::Clamp(nav.row, 0, v.total_rows - 1);
            all[static_cast<std::size_t>(v.selected_row)].selected = true;
        }
        if (!windowed || v.total_rows <= kVisibleRows) {
            v.rows = std::move(all);
        } else {
            const int first = detail::FirstVisible(nav.first_visible, v.selected_row, v.total_rows);
            v.first_visible = first;
            v.rows.assign(all.begin() + first, all.begin() + first + kVisibleRows);
        }
    }
    v.version = detail::HashView(v);
    return v;
}

inline View Build(const Model& model, const Nav& nav, const std::string& lang) {
    return BuildFrom(Prepare(model, lang), nav);
}

// Every tab's rows, a list tab's entries and its rows with entry 0 opened, in the golden view format.
inline std::string Dump(const Model& model, const std::string& lang, int tab_index) {
    detail::Menu m = detail::Make(model, lang);
    const std::string tab_text = std::to_string(tab_index);
    std::string out = "#LANG=" + lang + "\n#TAB=" + tab_text + "\nTABS=";
    for (std::size_t t = 0; t < m.tabs.size(); ++t) out += (t > 0 ? "|" : "") + detail::Escape(m.tabs[t].name);
    out += "\nTAB=" + tab_text + "\n";
    auto row_line = [&m](const char* kind, std::size_t t, int id) {
        return std::string(kind) + "|" + std::to_string(t) + "|" + detail::Escape(m.rows[id].name) + "|" +
               detail::Escape(m.rows[id].title) + "|" + detail::Escape(m.Shown(id)) + "|" +
               detail::Escape(m.Description(id)) + "|" + detail::Escape(m.ImageOf(id)) + "\n";
    };
    for (std::size_t t = 0; t < m.tabs.size(); ++t) {
        for (int id : m.tabs[t].settings) out += row_line("ROW", t, id);
    }
    for (std::size_t t = 0; t < m.tabs.size(); ++t) {
        detail::Tab& tab = m.tabs[t];
        if (tab.entry < 0) continue;
        int n = 0;
        for (int id : tab.settings) {
            for (int p : tab.pool) {
                if (p != id) continue;
                out += "ENTRY|" + std::to_string(t) + "|" + std::to_string(n++) + "|" + detail::Escape(m.rows[id].title) +
                       "\n";
            }
        }
        if (n == 0) continue;
        m.OpenEdit(tab, 0);
        for (int id : tab.settings) out += row_line("EROW", t, id);
    }
    return out;
}

}  // namespace menu_model
