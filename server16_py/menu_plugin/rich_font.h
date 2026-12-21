// rich_font.h - which font the Rich panel (SERVER16_Menu.asi) gives RmlUi. Pure: the renderer (rich_render.cpp)
// passes read(i) (file i readable into its buffer) and load(i) (RmlUi accepted buffer i); i = 0 is FIFA's own
// eahelveticaneuemed-mod.ttf, i = 1 is C:\Windows\Fonts\segoeui.ttf. The game font is preferred; a game font
// RmlUi / FreeType rejects (it is modded in FIP) falls back to the system font instead of failing the renderer.
// ChooseFallback picks the CJK fallback face (below). Tested by bridge_core_test.cpp.

#pragma once

namespace rich_font {

constexpr int kGame = 0, kSystem = 1;

enum class Result {
    Game,                          // game font read and loaded
    SystemGameUnreadable,          // game font not readable; system font loaded
    SystemAfterGameRejected,       // game font rejected by RmlUi; system font loaded
    GameRejectedSystemUnreadable,  // game font rejected; system font not readable -> renderer fails
    NoneReadable,                  // neither file readable -> renderer fails
    Failed,                        // the readable font(s) rejected -> renderer fails
};

inline bool Ok(Result r) {
    return r == Result::Game || r == Result::SystemGameUnreadable || r == Result::SystemAfterGameRejected;
}

template <typename Read, typename Load>
Result Choose(Read read, Load load) {
    if (read(kGame)) {
        if (load(kGame)) return Result::Game;
        if (!read(kSystem)) return Result::GameRejectedSystemUnreadable;
        return load(kSystem) ? Result::SystemAfterGameRejected : Result::Failed;
    }
    if (!read(kSystem)) return Result::NoneReadable;
    return load(kSystem) ? Result::SystemGameUnreadable : Result::Failed;
}

// CJK fallback face (spec 6.5): neither the game font nor segoeui.ttf has Chinese glyphs (zh menu texts). Candidate
// i: 0 = C:\Windows\Fonts\msyh.ttc, 1 = msyh.ttf, 2 = simsun.ttc (the renderer's table). The first readable one
// RmlUi accepts (LoadFontFace with fallback_face=true) is kept; a rejected one tries the next. Missing or rejected
// fallbacks never fail the renderer: they are only logged.
constexpr int kFallbackCount = 3;

enum class FallbackResult {
    Loaded,    // index = the candidate RmlUi accepted
    NotFound,  // no candidate readable
    Rejected,  // every readable candidate rejected by RmlUi
};

struct Fallback {
    FallbackResult result;
    int index;  // -1 unless Loaded
};

template <typename Read, typename Load>
Fallback ChooseFallback(Read read, Load load) {
    bool any = false;
    for (int i = 0; i < kFallbackCount; ++i) {
        if (!read(i)) continue;
        any = true;
        if (load(i)) return {FallbackResult::Loaded, i};
    }
    return {any ? FallbackResult::Rejected : FallbackResult::NotFound, -1};
}

}  // namespace rich_font
