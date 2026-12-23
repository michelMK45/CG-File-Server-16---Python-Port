// rich_tokens.h - the menu's {{key~field:value~...}} tokens in FIFA's language: the C++ twin of
// ingame_menu_texts.render() (server16_py/ingame_menu_texts.py). Same output for every input: a token's text comes
// from the language, else English, else the key itself; each ~field:value then fills "{field}" in it (a placeholder
// without a field stays as it is). Pure: no Windows, no files. Texts: rich_texts.h (generated).
#pragma once

#include <cstddef>
#include <string>
#include <vector>

#include "rich_texts.h"

namespace rich_tokens {

namespace detail {

inline std::vector<std::string> Split(const std::string& s, char sep) {
    std::vector<std::string> out;
    std::size_t start = 0;
    for (;;) {
        const std::size_t at = s.find(sep, start);
        if (at == std::string::npos) {
            out.push_back(s.substr(start));
            return out;
        }
        out.push_back(s.substr(start, at - start));
        start = at + 1;
    }
}

// str.replace(from, to): every non-overlapping occurrence, left to right (from is never empty here).
inline void ReplaceAll(std::string& s, const std::string& from, const std::string& to) {
    std::size_t at = 0;
    while ((at = s.find(from, at)) != std::string::npos) {
        s.replace(at, from.size(), to);
        at += to.size();
    }
}

// TEXTS.get(lang, {}).get(key) or TEXTS[DEFAULT].get(key) or key  (an empty text counts as missing).
inline std::string WordFor(const std::string& lang, const std::string& key) {
    const char* text = rich_texts::Find(lang, key);
    if (text == nullptr || *text == '\0') text = rich_texts::Find(rich_texts::kDefaultLanguage, key);
    if (text == nullptr || *text == '\0') return key;
    return text;
}

}  // namespace detail

// `value` with its {{...}} tokens replaced by their texts in `lang` (render() in ingame_menu_texts.py).
inline std::string Render(const std::string& value, const std::string& lang) {
    std::size_t open = value.find("{{");
    if (open == std::string::npos) return value;
    std::string out = value.substr(0, open);
    while (open != std::string::npos) {
        const std::size_t start = open + 2;
        const std::size_t next = value.find("{{", start);
        const std::string part = value.substr(start, next == std::string::npos ? std::string::npos : next - start);
        const std::size_t close = part.find("}}");
        const std::string inner = close == std::string::npos ? part : part.substr(0, close);
        const std::string rest = close == std::string::npos ? std::string() : part.substr(close + 2);
        const std::vector<std::string> args = detail::Split(inner, '~');
        std::string word = detail::WordFor(lang, args[0]);
        for (std::size_t i = 1; i < args.size(); ++i) {
            const std::size_t colon = args[i].find(':');
            const std::string name = colon == std::string::npos ? args[i] : args[i].substr(0, colon);
            const std::string arg_value = colon == std::string::npos ? std::string() : args[i].substr(colon + 1);
            detail::ReplaceAll(word, "{" + name + "}", arg_value);
        }
        out += word + rest;
        open = next;
    }
    return out;
}

}  // namespace rich_tokens
