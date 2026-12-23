"""Plugins of the third-party FIFA Plugin Loader (``winmm.dll`` next to ``fifa16.exe``).

What the loader does (Ghidra, FIP test install's ``winmm.dll``, sha256 7136fc75…):
``FindFirstFileW("plugins\\*.asi")`` / ``FindNextFileW`` → ``LoadLibraryW`` on every non-directory
match whose name is not already loaded. No count limit, no subfolders, order is whatever Windows
returns. ``*.asi.disabled`` does not match, so renaming is the ON/OFF switch. ``plugins\\loader.ini``
``[LOADER]`` only has ``DEBUG_MODE`` (0 silent; 1/2 message boxes, incl. "Failed to load plugin %s
(error %d)") and ``ANY_PROCESS``. Forum thread: ``LOADER_THREAD_URL``.

Turning a plugin OFF only stops it from loading next time; whatever it installed (DB tables,
assets) stays. CGFS16 never touches FIFA memory here: the "loaded" state comes from the module
list Windows reports for the FIFA process (``Memory.list_module_paths``).

See docs/superpowers/specs/2026-11-20-plugins-tab-design.md.
"""
from __future__ import annotations

import shutil
import os
from dataclasses import dataclass
from pathlib import Path

LOADER_DLL_NAME = "winmm.dll"
PLUGINS_DIR_NAME = "plugins"
PLUGIN_SUFFIX = ".asi"
DISABLED_SUFFIX = ".disabled"
LOADER_THREAD_URL = "https://soccergaming.com/forums/threads/fifa-16-plugin-loader.6475276/"
_LOADER_MARKER = "FIFA Plugin Loader".encode("utf-16-le")


@dataclass(frozen=True)
class PluginEntry:
    name: str               # display name: file name without ".asi" / ".asi.disabled"
    path: Path              # the file as it is now (the ".asi" one when both exist)
    enabled: bool
    ini_path: Path | None
    conflict: bool = False  # both X.asi and X.asi.disabled exist


def plugins_dir(game_dir: Path) -> Path:
    return Path(game_dir) / PLUGINS_DIR_NAME


def find_file(folder: Path, file_name: str) -> tuple[Path, bool] | None:
    """(file, enabled) of a plugin in `folder`, or None. An enabled copy wins over a switched-off one."""
    for path, enabled in ((folder / file_name, True),
                          (folder / (file_name + DISABLED_SUFFIX), False)):
        if path.is_file():
            return path, enabled
    return None


def same_file(a: Path, b: Path) -> bool:
    try:
        return a.stat().st_size == b.stat().st_size and a.read_bytes() == b.read_bytes()
    except OSError:
        return False


# Our own plugins (bin/, installed by Setup): plugin_state() results
STATE_INSTALLED = "installed"
STATE_OUTDATED = "outdated"    # differs from the copy bundled with this Server
STATE_DISABLED = "disabled"    # only <name>.asi.disabled (switched off in the Plugins tab)
STATE_MISSING = "missing"
STATE_NO_LOADER = "no_loader"  # no ASI loader (FIFA Plugin Loader winmm.dll or another) installed: no .asi can load


def bundled_plugin(resource_dir: Path | None, file_name: str) -> Path | None:
    """The plugin shipped with this Server (<resource_dir>/bin/), or None when this build has none."""
    if resource_dir is None:
        return None
    path = Path(resource_dir) / "bin" / file_name
    return path if path.is_file() else None


def plugin_state(game_dir: Path, file_name: str, bundled: Path | None) -> str:
    """One of the STATE_* values. A missing loader comes first: without it no plugin loads."""
    # Any ASI loader will do (FIFA Friends loads plugins through its own chained dinput8.dll).
    if not asi_loader_installed(game_dir):
        return STATE_NO_LOADER
    found = find_file(plugins_dir(game_dir), file_name)
    if found is None:
        return STATE_MISSING
    path, enabled = found
    if not enabled:
        return STATE_DISABLED
    if bundled is not None and not same_file(path, bundled):
        return STATE_OUTDATED
    return STATE_INSTALLED


def install_plugin(game_dir: Path, file_name: str, bundled: Path) -> Path:
    """Copies the bundled plugin into <game>/plugins/. A copy switched off in the Plugins tab is
    updated in place and stays off. Raises OSError (PermissionError while FIFA has it loaded)."""
    folder = plugins_dir(game_dir)
    found = find_file(folder, file_name)
    target = found[0] if found else folder / file_name
    folder.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(bundled, target)
    return target


def is_loader_installed(game_dir: Path) -> bool:
    """True when the game-root winmm.dll is the FIFA Plugin Loader itself."""
    try:
        return _LOADER_MARKER in (Path(game_dir) / LOADER_DLL_NAME).read_bytes()
    except OSError:
        return False


# Other ASI loaders also load plugins\*.asi, from a proxy DLL in the game root (FIFA picks DLLs from
# its own folder before System32). Example: FIFA Friends ships "FIFA 16 CompData Patcher" as winmm.dll
# (not a loader) plus a 5 KB chained dinput8.dll that loads dinput8FF.dll (its patcher), then
# FindFirstFileA("plugins\*.asi") -> LoadLibraryA, then forwards DirectInput8Create to System32's
# dinput8 (strings/bytes checked 2026-12-06; "*.asi" is built on the stack, so no ".asi" string).
# Heuristic: a proxy name + a "plugins" string + a directory scan + LoadLibrary. Patchers that are no
# loaders (CompData Patcher, Expanded World Career / FIFA Friends dinput8, Entrance version.dll,
# Gameplay Extender XInput9_1_0.dll) have no "plugins" string (FIP test install checked 2026-12-06).
_PROXY_DLL_NAMES = (
    "winmm.dll", "dinput8.dll", "version.dll", "d3d11.dll", "dsound.dll", "xinput1_3.dll",
    "xinput9_1_0.dll", "dbghelp.dll", "winhttp.dll",
)
_PROXY_MAX_BYTES = 32 * 1024 * 1024
_PLUGINS_ASCII = b"plugins"
_PLUGINS_WIDE = "plugins".encode("utf-16-le")


def _looks_like_asi_loader(data: bytes) -> bool:
    lower = data.lower()
    has_plugins = _PLUGINS_ASCII in lower or _PLUGINS_WIDE in lower
    return has_plugins and b"FindFirstFile" in data and b"LoadLibrary" in data


def other_asi_loader(game_dir: Path) -> Path | None:
    """A game-root proxy DLL, other than the FIFA Plugin Loader, that looks like an ASI loader
    (loads plugins\\*.asi), else None. File content only; nothing is loaded or executed."""
    plugin_loader_present = is_loader_installed(game_dir)
    for name in _PROXY_DLL_NAMES:
        if name == LOADER_DLL_NAME and plugin_loader_present:
            continue
        path = Path(game_dir) / name
        try:
            if not path.is_file() or path.stat().st_size > _PROXY_MAX_BYTES:
                continue
            data = path.read_bytes()
        except OSError:
            continue
        if _looks_like_asi_loader(data):
            return path
    return None


def asi_loader_installed(game_dir: Path) -> bool:
    """True when something in the game root loads plugins\\*.asi: the FIFA Plugin Loader or another loader."""
    return is_loader_installed(game_dir) or other_asi_loader(game_dir) is not None


# Graphics mods ship Ultimate ASI Loader renamed to d3d11.dll in the game root. Next to winmm.dll it is
# a second ASI loader in the process and FIFA crashes/hangs at every start (confirmed live 2026-11-21:
# 0-byte crash.dmp, process alive with no window; renaming d3d11.dll fixed it and the mod's .asi
# plugins kept loading through winmm.dll). FIFA itself ships no d3d11.dll in its folder.
SECOND_LOADER_DLL_NAME = "d3d11.dll"


def second_loader_conflict(game_dir: Path) -> Path | None:
    """The game-root d3d11.dll when the Plugin Loader is installed too (likely startup crash), else None."""
    path = Path(game_dir) / SECOND_LOADER_DLL_NAME
    if path.is_file() and is_loader_installed(game_dir):
        return path
    return None


def _split_plugin_name(file_name: str) -> tuple[str, bool] | None:
    """(display name, enabled) for an .asi / .asi.disabled file name, else None."""
    lower = file_name.lower()
    if lower.endswith(PLUGIN_SUFFIX + DISABLED_SUFFIX):
        return file_name[: -len(PLUGIN_SUFFIX + DISABLED_SUFFIX)], False
    if lower.endswith(PLUGIN_SUFFIX):
        return file_name[: -len(PLUGIN_SUFFIX)], True
    return None


def _find_ini(game_dir: Path, name: str) -> Path | None:
    wanted = (name + ".ini").casefold()
    for folder in (plugins_dir(game_dir), Path(game_dir)):
        try:
            candidates = sorted(folder.iterdir())
        except OSError:
            continue
        for candidate in candidates:
            if candidate.name.casefold() == wanted and candidate.is_file():
                return candidate
    return None


def scan(game_dir: Path) -> list[PluginEntry]:
    folder = plugins_dir(game_dir)
    try:
        files = [path for path in folder.iterdir() if path.is_file()]
    except OSError:
        return []
    found: dict[str, dict[bool, Path]] = {}
    names: dict[str, str] = {}
    for path in files:
        parsed = _split_plugin_name(path.name)
        if parsed is None or not parsed[0]:
            continue
        name, enabled = parsed
        key = name.casefold()
        found.setdefault(key, {})[enabled] = path
        if enabled or key not in names:
            names[key] = name
    entries = []
    for key, forms in found.items():
        name = names[key]
        enabled = True in forms
        entries.append(PluginEntry(
            name=name,
            path=forms[True] if enabled else forms[False],
            enabled=enabled,
            ini_path=_find_ini(game_dir, name),
            conflict=len(forms) == 2,
        ))
    return sorted(entries, key=lambda entry: entry.name.casefold())


def set_enabled(entry: PluginEntry, enabled: bool) -> Path:
    """Rename ``X.asi`` <-> ``X.asi.disabled``; returns the plugin's new path. Raises
    ``FileExistsError`` for a conflict entry (both files exist) and lets other ``OSError``s through.
    Takes effect the next time FIFA starts (a loaded DLL can still be renamed on Windows)."""
    if entry.conflict:
        raise FileExistsError(f"both {entry.name}.asi and {entry.name}.asi.disabled exist")
    if entry.enabled == enabled:
        return entry.path
    if enabled:
        target = entry.path.with_name(entry.path.name[: -len(DISABLED_SUFFIX)])
    else:
        target = entry.path.with_name(entry.path.name + DISABLED_SUFFIX)
    entry.path.rename(target)
    return target


def _norm(path: str | Path) -> str:
    return os.path.normcase(os.path.abspath(str(path)))


def loaded_states(entries: list[PluginEntry], module_paths: list[str],
                  toggled: set[str]) -> dict[str, bool | None]:
    """Per plugin name: True = loaded in FIFA now, False = ON but not loaded (failed), None = no
    icon (OFF and not loaded, or switched during this FIFA session so the answer would mislead).
    An empty module list means the snapshot failed (a live process always has modules): all None."""
    if not module_paths:
        return {entry.name: None for entry in entries}
    loaded = {_norm(path) for path in module_paths}
    result: dict[str, bool | None] = {}
    for entry in entries:
        expected = _norm(entry.path.parent / (entry.name + PLUGIN_SUFFIX))
        if expected in loaded:
            result[entry.name] = True
        elif entry.enabled and entry.name not in toggled:
            result[entry.name] = False
        else:
            result[entry.name] = None
    return result
