// menu_session.h - one visit to the Rich menu: the editing half of the native R3 menu (cgfs-ingame
// tools/menudata.py: SetCurrentSettingValue, openEdit / saveEdit / removeEdit / discardEdit, the record of
// goToPreviousScreen) over a copy of the prepared model (menu_model.h), plus the Rich stadium picker.
// When this and the AS2 disagree, the AS2 is right (golden/*.edit.txt, TestEditGolden), except for the picker's
// looks: no page row (the list is windowed), a list of countries, and a search typed in the panel itself.
//
// A session is made at RICH|open and dropped when the menu closes; nothing it does is kept until TakeRecord.
// Pure: no Windows, no files, no clock. Everything is inline.
#pragma once

#include <algorithm>
#include <cstddef>
#include <map>
#include <string>
#include <string_view>
#include <utility>
#include <vector>

#include "menu_model.h"

namespace menu_session {

// the app's stadium catalog (menu_protocol.h ReadCatalog)
struct Stadium { std::string name, title, group, letter, search, preview; };
struct Group { std::string group, label, count; };

constexpr std::size_t kMaxEntries = 64;  // a list's stadiums, as the app (MAX_STADIUMS): the oldest goes
constexpr int kMaxQuery = 30;            // characters of the search, as the native menu

// the on-screen keyboard: 4 rows of 10
constexpr int kGridColumns = 6;  // the countries: 12 lines of 6 on screen at once
constexpr int kOskColumns = 10;
constexpr int kOskKeys = 40;
constexpr int kOskSpace = 37, kOskErase = 38, kOskDone = 39;
inline std::string OskLabel(int key) {
    static const std::string keys = "ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789-";
    if (key >= 0 && key < static_cast<int>(keys.size())) return keys.substr(static_cast<std::size_t>(key), 1);
    if (key == kOskSpace) return "_";
    if (key == kOskErase) return "\xE2\x80\xB9";  // U+2039
    return key == kOskDone ? "OK" : "";
}

// lower case without accents for the letters people type (ASCII, Latin-1, Cyrillic case): the app's search texts are
// folded that way (stadium_catalog.normalize), so "Peñarol" finds "penarol"
inline std::string Fold(std::string_view text) {
    static const char* const latin =  // U+00C0..U+00FF, '?' = kept as it is
        "aaaaaa?ceeeeiiii?nooooo?ouuuuy??aaaaaa?ceeeeiiii?nooooo?ouuuuy?y";
    std::string out;
    out.reserve(text.size());
    for (std::size_t i = 0; i < text.size(); ++i) {
        const unsigned char c = static_cast<unsigned char>(text[i]);
        const unsigned char d = i + 1 < text.size() ? static_cast<unsigned char>(text[i + 1]) : 0;
        if (c >= 'A' && c <= 'Z') {
            out += static_cast<char>(c - 'A' + 'a');
        } else if (c == 0xC3 && d >= 0x80 && d <= 0xBF && latin[d - 0x80] != '?') {
            out += latin[d - 0x80];
            ++i;
        } else if (c == 0xD0 && d >= 0x90 && d <= 0x9F) {
            out += {static_cast<char>(0xD0), static_cast<char>(d + 0x20)};
            ++i;
        } else if (c == 0xD0 && d >= 0xA0 && d <= 0xAF) {
            out += {static_cast<char>(0xD1), static_cast<char>(d - 0x20)};
            ++i;
        } else {
            out += static_cast<char>(c);
        }
    }
    return out;
}

// every space-separated word of query is in search (both folded)
inline bool Matches(std::string_view search, std::string_view query) {
    const std::string in = Fold(search);
    std::string words = Fold(query);
    for (char& c : words) {
        if (c > ' ' && c < '0') c = ' ';  // the search texts hold no punctuation ("Saint-Denis", "l'Aube")
    }
    for (const std::string& word : menu_model::detail::Split(words, ' ')) {
        if (!word.empty() && in.find(word) == std::string::npos) return false;
    }
    return true;
}

// what a key did: the sound the host plays, or that the menu must close
enum class Effect { None, Moved, Changed, Selected, Cancelled, Exit };

class Session {
public:
    Session(const menu_model::Model& model, const std::string& lang, const menu_model::Saved& saved,
            std::vector<Stadium> stadiums, std::vector<Group> groups)
        : m_(menu_model::Prepare(model, lang, &saved)), stadiums_(std::move(stadiums)), groups_(std::move(groups)) {
        for (const Row& row : m_.rows) {
            if (row.plain) base_[row.name] = m_.Work(row.name);
        }
        for (Tab& tab : m_.tabs) {
            ListState st;
            if (tab.entry >= 0) {
                m_.ListOf(tab);
                st.match_base = tab.match_sel;
            }
            lists_.push_back(st);
        }
        for (const std::string& pair : m_.List("FLAGS")) {
            const std::size_t at = pair.find(':');
            if (at != std::string::npos && at > 0 && at + 1 < pair.size())
                flags_[pair.substr(0, at)] = "cgfs16/img/flag/" + pair.substr(at + 1) + ".dds";
        }
        Compose();
    }

    const menu_model::View& view() const { return view_; }
    bool typing() const { return typing_; }
    int PageRows() const { return menu_model::kVisibleRows - (mode_ == Mode::Picker ? kPickHead : 0); }
    const std::string& query() const { return query_; }

    // UP / DOWN (and a page of rows): clamped
    Effect Move(int delta) {
        if (typing_) return OskMove(0, delta > 0 ? 1 : -1);
        if (mode_ == Mode::Countries) return GridMove(delta);
        const int to = menu_model::detail::Clamp(row_ + delta, 0, Count() > 0 ? Count() - 1 : 0);
        if (to == row_) return Effect::None;
        row_ = to;
        Compose();
        return Effect::Moved;
    }

    // L1 / R1: wraps; an open edit is dropped as with BACK
    Effect Tabs(int dir) {
        const int n = static_cast<int>(m_.tabs.size());
        if (typing_ || n < 2) return Effect::None;
        LeaveSubview();
        tab_ = (tab_ + (dir > 0 ? 1 : n - 1)) % n;
        row_ = first_ = 0;
        Compose();
        return Effect::Changed;
    }

    // LEFT / RIGHT on the row: wraps, as FIFA's toggle
    Effect Toggle(int dir) {
        if (typing_) return OskMove(dir, 0);
        if (mode_ == Mode::Countries) return GridTo(row_ + (dir > 0 ? 1 : -1));
        if (mode_ == Mode::Picker) {
            const int n = static_cast<int>(groups_.size());
            if (row_ != 0 || n < 2) return Effect::None;
            group_ = (group_ + (dir > 0 ? 1 : n - 1)) % n;
            Filter();
            Compose();
            return Effect::Changed;
        }
        const int id = RowId(row_);
        if (id < 0 || !Changeable(id)) return Effect::None;
        const int n = static_cast<int>(m_.rows[id].L.size());
        const int now = static_cast<int>(m_.Work(m_.rows[id].name));
        SetRow(id, (now + (dir > 0 ? 1 : n - 1)) % n);
        return Effect::Changed;
    }

    // A
    Effect Advance() {
        if (typing_) return OskPress();
        if (mode_ == Mode::Countries) {
            group_ = row_;
            Filter();
            OpenPicker();
            return Effect::Selected;
        }
        if (mode_ == Mode::Picker) {
            if (row_ == 0) {
                if (groups_.empty()) return Effect::None;
                mode_ = Mode::Countries;
                row_ = group_;
                first_ = 0;
            } else if (row_ == 1) {
                typing_ = osk_ = true;
                osk_focus_ = 0;
            } else {
                const int hit = row_ - kPickHead;
                if (hit >= static_cast<int>(hits_.size())) return Effect::None;
                const Stadium& st = stadiums_[hits_[static_cast<std::size_t>(hit)]];
                picker_ = {row_, first_};
                OpenEdit(-1, st.name, st.preview);
            }
            Compose();
            return Effect::Selected;
        }
        const int id = RowId(row_);
        if (id < 0 || !IsList()) return Effect::None;
        Tab& tab = m_.tabs[static_cast<std::size_t>(tab_)];
        if (mode_ == Mode::List && id == tab.add) {
            list_ = {row_, first_};
            Filter();
            OpenPicker();
        } else if (mode_ == Mode::List && m_.rows[id].position >= 0) {
            list_ = {row_, first_};
            OpenEdit(m_.rows[id].position, "", "");
            Compose();
        } else if (mode_ == Mode::Edit && id == tab.save) {
            ShowList(EntryRow(tab, SaveEdit(tab)));
        } else if (mode_ == Mode::Edit && id == tab.del) {
            const int gone = RemoveEdit(tab);
            const int left = static_cast<int>(m_.ListOf(tab).size());
            // on the entry that took its place, else the last one, else "+ Agregar"
            ShowList(left == 0 ? (tab.scope >= 0 ? 1 : 0) : EntryRow(tab, gone < left ? gone : left - 1));
        } else {
            return Effect::None;
        }
        return Effect::Selected;
    }

    // Y in the picker: from the stadiums to the first filter; from the filters back to the stadium it left (the
    // first one after another filter)
    bool HasFilters() const { return mode_ == Mode::Picker && !typing_; }
    Effect ToFilters() {
        if (!HasFilters()) return Effect::None;
        if (row_ >= kPickHead) {
            from_ = row_;
            return Point(0);
        }
        return Point(hits_.empty() ? 1 - row_ : (std::max)(from_, kPickHead));
    }

    // B: one step back; Exit from a tab's own rows
    Effect Back() {
        if (typing_) {
            EndTyping();
            return Effect::Cancelled;
        }
        if (mode_ == Mode::List) return Effect::Exit;
        if (mode_ == Mode::Countries) {
            mode_ = Mode::Picker;
            row_ = first_ = 0;
        } else if (mode_ == Mode::Edit && editing_ < 0) {  // a stadium just picked: back to the picker, on it
            DiscardEdit();
            mode_ = Mode::Picker;
            row_ = picker_.row;
            first_ = picker_.first;
        } else {
            LeaveSubview();
            row_ = list_.row;
            first_ = list_.first;
        }
        Compose();
        return Effect::Cancelled;
    }

    // --- the mouse ---
    // the highlight on a row (position in all of them); the keyboard keeps it while the search takes text
    Effect Point(int row) {
        if (typing_ || row == row_ || row < 0 || row >= view_.total_rows) return Effect::None;
        row_ = row;
        Compose();
        return Effect::Moved;
    }
    Effect PointKey(int key) {  // a key of the on-screen keyboard
        if (!typing_ || !osk_ || key == osk_focus_ || key < 0 || key >= kOskKeys) return Effect::None;
        osk_focus_ = key;
        Compose();
        return Effect::Moved;
    }
    Effect TabTo(int tab) {
        if (tab == tab_ || tab < 0 || tab >= static_cast<int>(m_.tabs.size())) return Effect::None;
        LeaveSubview();
        tab_ = tab;
        row_ = first_ = 0;
        Compose();
        return Effect::Changed;
    }
    // a click on the highlighted row: A, or the next value where A does nothing
    Effect Click() {
        const Effect done = Advance();
        return done == Effect::None ? Toggle(1) : done;
    }

    // --- the search field (typing() only) ---
    void Type(const std::string& utf8) {
        if (!typing_) return;
        std::string clean;
        for (char c : utf8) {
            if (static_cast<unsigned char>(c) >= 0x20 && c != '|' && c != 0x7F) clean += c;
        }
        osk_ = false;
        if (!clean.empty() && Length(query_) + Length(clean) <= kMaxQuery) query_ += clean;
        Filter();
        Compose();
    }
    void Erase() {
        if (!typing_) return;
        while (!query_.empty() && (static_cast<unsigned char>(query_.back()) & 0xC0) == 0x80) query_.pop_back();
        if (!query_.empty()) query_.pop_back();
        Filter();
        Compose();
    }
    void EndTyping() {
        if (!typing_) return;
        typing_ = osk_ = false;
        Compose();
    }

    // --- by row name (the golden scripts) ---
    // the highlight on a row shown; false: it is not there
    bool Select(const std::string& name) {
        for (int i = 0; i < Count(); ++i) {
            if (RowAt(i).name != name) continue;
            row_ = i;
            Compose();
            return true;
        }
        return false;
    }
    // the highlighted row's value; false: it has no such value or cannot change
    bool SetValue(int index) {
        const int id = mode_ == Mode::Picker || mode_ == Mode::Countries ? -1 : RowId(row_);
        if (id < 0 || !Changeable(id) || index < 0 || index >= static_cast<int>(m_.rows[id].L.size())) return false;
        SetRow(id, index);
        return true;
    }

    // --- leaving ---
    bool changed() const {
        if (!saves_.empty()) return true;
        for (const auto& row : base_) {
            if (m_.Work(row.first) != row.second) return true;
        }
        for (std::size_t t = 0; t < lists_.size(); ++t) {
            for (const std::string& path : lists_[t].match_paths) {
                if (Match(t, path) != MatchBase(t, path)) return true;
            }
        }
        return false;
    }

    // The record of what changed ("CGFS16OUT|v1|<seq>|...|END"), empty when nothing did; saved then holds it as the
    // last save. An edit still open is not part of it.
    std::string TakeRecord(menu_model::Saved& saved) {
        LeaveSubview();
        if (!changed()) return std::string();
        saved.save_seq = ++saved.seq;
        std::string out = "CGFS16OUT|v1|" + std::to_string(saved.seq) + "|";
        if (!m_.lang.empty()) out += "LANG=0:" + m_.lang + "|";
        for (std::size_t i = 0; i < m_.rows.size(); ++i) {
            const Row& row = m_.rows[i];
            if (!row.plain) continue;
            const int id = static_cast<int>(i);
            saved.rows[row.name] = {m_.Work(row.name), m_.Shown(id)};
            base_[row.name] = m_.Work(row.name);
            out += Field(id) + "|";
        }
        for (std::size_t n = 0; n < saves_.size(); ++n) {
            for (const std::string& field : saves_[n]) out += "SV" + std::to_string(n + 1) + "_" + field + "|";
        }
        saves_.clear();
        for (std::size_t t = 0; t < lists_.size(); ++t) {
            for (const std::string& path : lists_[t].match_paths) {
                const double sel = Match(t, path);
                if (sel == MatchBase(t, path)) continue;
                lists_[t].match_base["p" + path] = sel;
                const Tab& tab = m_.tabs[t];
                const std::string* text = &tab.first_match;
                if (sel > 0) text = menu_model::detail::At(tab.lists.at("p" + path), sel - 1);
                out += "M" + path + "_" + m_.rows[tab.match].name + "=" + menu_model::detail::NumStr(sel) + ":" +
                       (text != nullptr ? *text : std::string()) + "|";
            }
        }
        return out + "END";
    }

private:
    using Menu = menu_model::detail::Menu;
    using Row = menu_model::detail::Row;
    using Tab = menu_model::detail::Tab;

    // List: a tab's own rows (a plain tab, or a list tab's list)
    enum class Mode { List, Edit, Picker, Countries };
    struct Place { int row = 0, first = 0; };
    struct ListState {
        std::map<std::string, double> match_base;  // 'p' + path -> the choice the app knows
        std::vector<std::string> match_paths;      // the paths whose choice changed, in that order
    };
    struct Undo { std::string key; bool had; double value; };
    static constexpr int kPickHead = 2;  // País, Buscar

    Menu m_;
    std::vector<Stadium> stadiums_;
    std::vector<Group> groups_;
    std::map<std::string, std::string> flags_;  // group -> picture
    std::map<std::string, double> base_;        // plain row -> the value the app knows
    std::vector<ListState> lists_;              // per tab
    std::vector<std::vector<std::string>> saves_;
    std::vector<Undo> undo_;
    int tab_ = 0, row_ = 0, first_ = 0;
    Mode mode_ = Mode::List;
    int editing_ = -1;            // Edit: the entry's position, -1 a new one
    Place list_, picker_;         // where BACK returns
    int from_ = 0;                // the picker row Y left
    int group_ = 0;               // the picker's filters are kept for the visit
    std::string query_;
    std::vector<std::size_t> hits_;
    bool typing_ = false, osk_ = false;
    int osk_focus_ = 0;
    menu_model::View view_;

    static int Length(const std::string& s) {
        int n = 0;
        for (char c : s) n += (static_cast<unsigned char>(c) & 0xC0) != 0x80;
        return n;
    }

    bool IsList() const { return !m_.tabs.empty() && m_.tabs[static_cast<std::size_t>(tab_)].entry >= 0; }

    // the rows of the tab as the model has them (List and Edit)
    int RowId(int i) const {
        if (m_.tabs.empty()) return -1;
        const std::vector<int>& ids = m_.tabs[static_cast<std::size_t>(tab_)].settings;
        return i >= 0 && i < static_cast<int>(ids.size()) ? ids[static_cast<std::size_t>(i)] : -1;
    }
    bool Changeable(int id) const { return m_.rows[id].L.size() > 1; }  // the edited stadium has one value

    // the countries' grid: rows of kGridColumns cells
    Effect GridTo(int to) {
        if (to < 0 || to >= Count() || to == row_) return Effect::None;
        row_ = to;
        Compose();
        return Effect::Moved;
    }
    Effect GridMove(int lines) {
        const int last = (Count() - 1) / kGridColumns, line = row_ / kGridColumns;
        const int to = menu_model::detail::Clamp(line + lines, 0, last);
        if (Count() == 0 || to == line) return Effect::None;
        return GridTo((std::min)(to * kGridColumns + row_ % kGridColumns, Count() - 1));  // the last line may be short
    }

    int Count() const {
        if (mode_ == Mode::Countries) return static_cast<int>(groups_.size());
        if (mode_ == Mode::Picker) return kPickHead + (hits_.empty() ? 1 : static_cast<int>(hits_.size()));
        return m_.tabs.empty() ? 0 : static_cast<int>(m_.tabs[static_cast<std::size_t>(tab_)].settings.size());
    }

    std::string Flag(const std::string& group) const {
        const auto it = flags_.find(group);
        return it != flags_.end() ? it->second : std::string();
    }

    menu_model::ViewRow RowAt(int i) const {
        menu_model::ViewRow v;
        if (mode_ == Mode::List || mode_ == Mode::Edit) {
            const int id = RowId(i);
            v.name = m_.rows[id].name;
            v.label = m_.rows[id].title;
            v.value = m_.Shown(id);
            v.desc = m_.Description(id);
            v.image = m_.ImageOf(id);
            v.video = m_.VideoOf(id);
            v.arrows = Changeable(id);
            if (mode_ == Mode::List) v.entry = m_.rows[id].position;
            if (v.entry >= 0) {  // a stadium of the list: its flag, and its name without the country it says
                for (const Stadium& st : stadiums_) {
                    if (st.name != v.label) continue;
                    v.icon = Flag(st.group);
                    if (!v.icon.empty()) v.label = st.title;
                    break;
                }
            }
            return v;
        }
        const std::string n = m_.rows[m_.tabs[static_cast<std::size_t>(tab_)].entry].name;
        const std::size_t k = static_cast<std::size_t>(mode_ == Mode::Countries ? i : i - kPickHead);
        if (mode_ == Mode::Countries) {
            v.name = n + "GROUP" + std::to_string(i);
            v.label = groups_[k].label;
            v.value = groups_[k].count;
            v.icon = Flag(groups_[k].group);
            v.desc = m_.Def("DESC_" + n + "GROUP", "");
        } else if (i == 0) {
            v.name = n + "GROUP";
            v.label = m_.Def("TITLE_" + n + "GROUP", "País");
            v.desc = m_.Def("DESC_" + n + "GROUP", "");
            v.arrows = groups_.size() > 1;
            v.value = "-";
            if (!groups_.empty()) {
                const Group& g = groups_[static_cast<std::size_t>(group_)];
                v.value = g.label + " (" + g.count + ")";
                v.icon = Flag(g.group);
            }
        } else if (i == 1) {
            v.name = n + "SEARCH";
            v.label = m_.Def("TITLE_" + n + "SEARCH", "Buscar");
            v.value = query_.empty() && !typing_ ? m_.Def(n + "SEARCH_EMPTY", "") : query_;
            v.desc = m_.Def("DESC_" + n + "SEARCH", "");
        } else if (hits_.empty()) {
            v.name = n + "PICKNONE";
            v.label = m_.Def(n + "PICK_NONE", "-");
        } else {
            const Stadium& st = stadiums_[hits_[k]];
            v.name = n + "PICK" + std::to_string(k);
            v.label = st.title;
            v.image = st.preview;
            v.icon = Flag(st.group);
            v.desc = m_.Def("DESC_" + n + "PICK", "") + "\n" + st.name;
        }
        v.desc += "\n" + m_.info;
        return v;
    }

    void Compose() {
        menu_model::View v;
        for (const Tab& tab : m_.tabs) v.tabs.push_back(tab.name);
        if (m_.tabs.empty()) v.notice = rich_tokens::Render("{{no_data}}", m_.lang);
        v.current_tab = tab_;
        v.in_entry = mode_ == Mode::Edit;
        v.entry = v.in_entry ? editing_ : -1;
        v.total_rows = Count();
        row_ = menu_model::detail::Clamp(row_, 0, v.total_rows > 0 ? v.total_rows - 1 : 0);
        v.columns = mode_ == Mode::Countries ? kGridColumns : 0;
        const int cells = v.columns > 0 ? v.columns : 1;  // per line
        v.pinned = mode_ == Mode::Picker ? kPickHead : 0;  // the filters stay above the stadiums; first_ is among these
        const int at = row_ < v.pinned ? first_ : row_ - v.pinned;
        first_ = cells * menu_model::detail::FirstVisible(first_ / cells, at / cells,
                                                          (v.total_rows - v.pinned + cells - 1) / cells, PageRows());
        v.selected_row = row_;
        v.first_visible = v.pinned + first_;
        const auto show = [&](int i) {
            v.rows.push_back(RowAt(i));
            v.rows.back().selected = i == row_;
        };
        for (int i = 0; i < v.pinned; ++i) show(i);
        for (int i = v.first_visible; i < v.total_rows && i < v.first_visible + PageRows() * cells; ++i) show(i);
        v.typing = typing_;
        v.osk_visible = osk_;
        v.osk_focus = osk_focus_;
        v.version = menu_model::detail::HashView(v);
        view_ = std::move(v);
    }

    // --- values (M.SetCurrentSettingValue) ---
    void SetRow(int id, int value) {
        const std::string name = m_.rows[id].name;
        m_.work[name] = value;
        if (m_.rows[id].parent >= 0) {
            const std::string key = name + "@" + m_.PathKey(id);
            if (mode_ == Mode::Edit) {
                const auto was = m_.memo.find(key);
                undo_.push_back({key, was != m_.memo.end(), was != m_.memo.end() ? was->second : 0});
            }
            m_.memo[key] = value;
        }
        if (IsList() && mode_ == Mode::List) {
            Tab& tab = m_.tabs[static_cast<std::size_t>(tab_)];
            if (id == tab.match) {
                const std::string path = m_.ListPath(tab);
                tab.match_sel["p" + path] = value;
                std::vector<std::string>& paths = lists_[static_cast<std::size_t>(tab_)].match_paths;
                bool known = false;
                for (const std::string& p : paths) known = known || p == path;
                if (!known) paths.push_back(path);
            }
        }
        m_.RefreshBelow(id);
        if (IsList() && mode_ == Mode::List) {
            Tab& tab = m_.tabs[static_cast<std::size_t>(tab_)];
            if (id == tab.scope) {  // another scope: its own list
                m_.ListOf(tab);
                KeepMatchBase(tab);
                m_.ListView(tab);
            }
        }
        Compose();
    }

    // --- a list tab's edit view ---
    void KeepMatchBase(const Tab& tab) {
        const std::string key = "p" + m_.ListPath(tab);
        std::map<std::string, double>& base = lists_[static_cast<std::size_t>(tab_)].match_base;
        if (base.count(key) == 0) base[key] = tab.match_sel.at(key);
    }
    double Match(std::size_t t, const std::string& path) const { return m_.tabs[t].match_sel.at("p" + path); }
    double MatchBase(std::size_t t, const std::string& path) const { return lists_[t].match_base.at("p" + path); }
    static int EntryRow(const Tab& tab, int position) { return (tab.scope >= 0 ? 3 : 2) + position; }

    std::string Field(int id) const {
        const Row& row = m_.rows[id];
        return row.name + "=" + menu_model::detail::NumStr(m_.Work(row.name)) + ":" + m_.Shown(id);
    }

    // M.openEdit: entry `position`, or a new stadium (-1) with its name and picture; on its first asset
    void OpenEdit(int position, const std::string& name, const std::string& picture) {
        Tab& tab = m_.tabs[static_cast<std::size_t>(tab_)];
        if (position >= 0) {
            m_.OpenEdit(tab, static_cast<std::size_t>(position));
        } else {
            m_.rows[tab.entry].L = {name};
            m_.rows[tab.entry].img = {picture};
            m_.work[m_.rows[tab.entry].name] = 0;
            m_.RefreshBelow(tab.entry);
            tab.settings = tab.edit_new;
        }
        undo_.clear();
        editing_ = position;
        mode_ = Mode::Edit;
        row_ = 1;
        first_ = 0;
    }
    void DiscardEdit() {
        for (std::size_t i = undo_.size(); i > 0; --i) {
            const Undo& u = undo_[i - 1];
            if (u.had) {
                m_.memo[u.key] = u.value;
            } else {
                m_.memo.erase(u.key);
            }
        }
        undo_.clear();
    }
    int SaveEdit(Tab& tab) {
        const std::string name = m_.rows[tab.entry].L[0];
        const std::string key = "p" + m_.ListPath(tab);
        m_.ListOf(tab);
        std::vector<std::string>& list = tab.lists[key];
        std::vector<std::string>& pics = tab.list_imgs[key];
        int at = -1;
        for (std::size_t k = 0; k < list.size(); ++k) {
            if (list[k] == name) at = static_cast<int>(k);
        }
        if (at < 0) {
            if (list.size() >= kMaxEntries) {
                list.erase(list.begin());
                pics.erase(pics.begin());
            }
            list.push_back(name);
            pics.push_back(m_.rows[tab.entry].img[0]);
            at = static_cast<int>(list.size()) - 1;
        }
        std::vector<std::string> fields;
        if (tab.scope >= 0) fields.push_back(Field(tab.scope));
        fields.push_back(Field(tab.entry));
        for (int child : m_.rows[tab.entry].children) fields.push_back(Field(child));
        saves_.push_back(fields);
        undo_.clear();
        return at;
    }
    int RemoveEdit(Tab& tab) {
        const std::string key = "p" + m_.ListPath(tab);
        std::vector<std::string>& list = tab.lists[key];
        const int at = editing_;
        std::vector<std::string> fields;
        if (tab.scope >= 0) fields.push_back(Field(tab.scope));
        fields.push_back(m_.rows[tab.entry].name + "=0:" + list[static_cast<std::size_t>(at)]);
        fields.push_back(m_.rows[tab.del].name + "=0:");
        saves_.push_back(fields);
        DiscardEdit();
        list.erase(list.begin() + at);
        tab.list_imgs[key].erase(tab.list_imgs[key].begin() + at);
        const auto shift = [at](double sel) { return sel == at + 1 ? 0 : (sel > at + 1 ? sel - 1 : sel); };
        tab.match_sel[key] = shift(tab.match_sel[key]);
        double& base = lists_[static_cast<std::size_t>(tab_)].match_base[key];
        base = shift(base);  // the app drops a choice it removes
        return at;
    }
    void ShowList(int row) {
        m_.ListView(m_.tabs[static_cast<std::size_t>(tab_)]);
        mode_ = Mode::List;
        editing_ = -1;
        row_ = row;
        first_ = list_.first;
        Compose();
    }
    // out of the edit view / the picker, nothing kept: the list's own rows again
    void LeaveSubview() {
        typing_ = osk_ = false;
        if (mode_ == Mode::Edit) DiscardEdit();
        if (mode_ != Mode::List) m_.ListView(m_.tabs[static_cast<std::size_t>(tab_)]);
        mode_ = Mode::List;
        editing_ = -1;
    }

    // --- the picker ---
    void Filter() {
        hits_.clear();
        first_ = from_ = 0;
        const std::string group = groups_.empty() ? "*" : groups_[static_cast<std::size_t>(group_)].group;
        for (std::size_t i = 0; i < stadiums_.size(); ++i) {
            if ((group == "*" || stadiums_[i].group == group) && Matches(stadiums_[i].search, query_))
                hits_.push_back(i);
        }
    }
    void OpenPicker() {  // on the first stadium
        mode_ = Mode::Picker;
        row_ = hits_.empty() ? 0 : kPickHead;
        first_ = 0;
        Compose();
    }

    Effect OskMove(int dx, int dy) {
        if (osk_) {
            const int x = (osk_focus_ % kOskColumns + dx + kOskColumns) % kOskColumns;
            const int rows = kOskKeys / kOskColumns;
            osk_focus_ = (osk_focus_ / kOskColumns + dy + rows) % rows * kOskColumns + x;
        }
        osk_ = true;  // hidden by the PC keyboard: the first arrow brings it back
        Compose();
        return Effect::Moved;
    }
    Effect OskPress() {
        if (!osk_ || osk_focus_ == kOskDone) {
            EndTyping();
        } else if (osk_focus_ == kOskErase) {
            Erase();
        } else {
            Type(osk_focus_ == kOskSpace ? std::string(" ") : Fold(OskLabel(osk_focus_)));
            osk_ = true;
            Compose();
        }
        return Effect::Selected;
    }
};

}  // namespace menu_session
