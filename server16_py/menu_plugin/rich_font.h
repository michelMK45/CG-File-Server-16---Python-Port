// rich_font.h - which font the Rich panel (SERVER16_Menu.asi) gives RmlUi. Pure: the renderer (rich_render.cpp)
// passes read(i) (file i readable into its buffer) and load(i) (RmlUi accepted buffer i); i = 0 is FIFA's own
// eahelveticaneuemed-mod.ttf, i = 1 is C:\Windows\Fonts\segoeui.ttf. The game font is preferred; a game font
// RmlUi / FreeType rejects (it is modded in FIP) falls back to the system font instead of failing the renderer.
// Tested by bridge_core_test.cpp.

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

}  // namespace rich_font
