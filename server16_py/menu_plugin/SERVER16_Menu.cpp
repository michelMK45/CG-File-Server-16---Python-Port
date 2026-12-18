// SERVER16_Menu.cpp - FIFA Plugin Loader plugin (plugins\SERVER16_Menu.asi), ION bridge spike.
//
// Skeleton: on load it only opens (truncates) SERVER16_Menu.log next to the .asi and writes one line with
// bridge::kVersion. No threads, no memory access, no hooks yet. Pure logic lives in bridge_core.h.
//
// Build: build.bat in this folder -> build\menu_plugin\SERVER16_Menu.asi (not bundled in build_exe.bat).

#define WIN32_LEAN_AND_MEAN
#define _CRT_SECURE_NO_WARNINGS
#define NOMINMAX
#include <windows.h>

#include <cstdio>
#include <string>

#include "bridge_core.h"

namespace {

void WriteLoadLog(HMODULE module) {
    wchar_t path[MAX_PATH] = {};
    const DWORD n = GetModuleFileNameW(module, path, MAX_PATH);
    if (n == 0 || n >= MAX_PATH) return;
    std::wstring log_path(path, n);
    const size_t dot = log_path.find_last_of(L'.');
    const size_t slash = log_path.find_last_of(L"\\/");
    if (dot != std::wstring::npos && (slash == std::wstring::npos || dot > slash)) log_path.resize(dot);
    log_path += L".log";  // SERVER16_Menu.asi -> SERVER16_Menu.log, next to the .asi

    FILE* log = _wfopen(log_path.c_str(), L"w");
    if (!log) return;
    std::fprintf(log, "SERVER16_Menu.asi loaded, bridge version %s\n", bridge::kVersion);
    std::fclose(log);
}

}  // namespace

BOOL APIENTRY DllMain(HMODULE module, DWORD reason, LPVOID) {
    if (reason == DLL_PROCESS_ATTACH) {
        DisableThreadLibraryCalls(module);
        WriteLoadLog(module);
    }
    return TRUE;
}
