"""Installs the CGFS16 in-game menu (FIFA 16's own UI, built by the cgfs-ingame project) into the game.

The menu's files come prebuilt in the release package resources/ingame/mod (cgfs-ingame:
`python tools/ingame.py release --out ../repository/resources/ingame/mod`): its screens, data movie and
images, one hooked KickOffHub movie (R3 on the pre-match hub) per known original of that file, and the hook's
assembly text: any other KickOffHub (a FIFA theme's) is hooked at install time by ingame_kickhook.py. Only a
KickOffHub that is not FIFA's screen class gets the menu without R3 (and so without a way in).
The menu itself is drawn by SERVER16_Menu.asi (server16_py/menu_plugin, bundled in bin/), a FIFA Plugin Loader
plugin: install(), repair() and uninstall() take care of it with the rest, so the screen and the plugin that draws
over it are always of the same build. A copy switched off in the Plugins tab is updated but stays off.
SERVER 16 Safe Loading (safe_loading.py) hooks the same KickOffHub on top of ours: install() and uninstall() take it
off first and put it back on what they leave (safe_loading.suspended).
FIFA themes replace the KickOffHub and the nav flows the menu hooks into: drift() sees it and repair() installs
again (the theme's KickOffHub becomes the original that uninstall puts back); the app runs it at start and
before it launches FIFA.
The text patches (the nav flows that load the KickOffHub; between CGFS16-INGAME markers) are applied to
whatever files the game has now. The old CGFS16 tile in Customise > Edit Teams is no longer installed and is
taken out of a game that still has it (ingame_hubpatch.RETIRED).

ingame_modinstall.py, ingame_hubpatch.py and ingame_kickhook.py are byte-identical copies of cgfs-ingame's
modinstall.py, hubpatch.py and kickhook.py (stdlib only; kickhook is generated, the Apt toolchain inside), so
an install made with either tool is updated or removed by the other: both keep
<game>/_cgfs16_ingame/manifest.json. FIFA 16 must be closed (its .bh files are changed).
"""
from __future__ import annotations

import json
import os
import shutil
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from . import ingame_hubpatch, ingame_modinstall, plugin_loader, safe_loading
from .file_tools import _bundled_resource_path, bundled_bin_path

PACKAGE_INFO = "ingame/mod/" + ingame_modinstall.PACKAGE_INFO
GENERATED_DIR = Path("data/ui/cgfs16")   # menu.txt, menu_out and the previews the app makes (ingame_images.py)
SOURCE = "CG Server 16"
PLUGIN_FILE = "SERVER16_Menu.asi"
PLUGIN_LOG = "SERVER16_Menu.log"

# plugin_state() results
PLUGIN_OK = "ok"
PLUGIN_OUTDATED = "outdated"    # not the one this app brings
PLUGIN_MISSING = "missing"
PLUGIN_DISABLED = "disabled"    # switched off in the Plugins tab
PLUGIN_NO_LOADER = "no_loader"  # nothing in the game loads plugins


class FifaRunning(RuntimeError):
    """FIFA 16 is open: the menu can only be installed or removed with it closed."""


@dataclass
class MenuStatus:
    installed: str | None      # build of the installed menu ("2026-11-11 12:53"), None if not installed
    bundled: str | None        # build of the package in this app, None if the app has none
    without_r3: bool = False   # installed, but the game's KickOffHub is not one the package knows
    plugin: str = PLUGIN_OK    # PLUGIN_*, of an installed menu

    @property
    def up_to_date(self) -> bool:
        return self.installed is not None and self.installed == self.bundled

    @property
    def outdated(self) -> bool:
        """Installed, and this app has a newer build ("2026-12-22 15:58": they sort as text)."""
        return bool(self.installed and self.bundled and self.installed < self.bundled)


def package_dir() -> Path | None:
    info = _bundled_resource_path(PACKAGE_INFO)
    return info.parent if info is not None else None


def bundled_build() -> str | None:
    folder = package_dir()
    if folder is None:
        return None
    try:
        return json.loads((folder / ingame_modinstall.PACKAGE_INFO).read_text(encoding="utf-8")).get("installed")
    except (OSError, ValueError):
        return None


def _game(exedir: str | Path) -> ingame_modinstall.GameFiles:
    return ingame_modinstall.GameFiles(str(exedir))


def _package(folder: Path) -> tuple[dict, dict]:
    from . import ingame_kickhook   # the Apt toolchain: loaded only when a package is

    return ingame_modinstall.load_package(str(folder), hook=ingame_kickhook.hook_movie)


def bundled_plugin() -> Path | None:
    return bundled_bin_path(PLUGIN_FILE)


def _plugin_stale(exedir: str | Path) -> bool:
    """The game has no plugin, or not the one this app brings."""
    bundled = bundled_plugin()
    if bundled is None:
        return False
    found = plugin_loader.find_file(plugin_loader.plugins_dir(Path(exedir)), PLUGIN_FILE)
    return found is None or not plugin_loader.same_file(found[0], bundled)


def plugin_state(exedir: str | Path) -> str:
    if not plugin_loader.asi_loader_installed(Path(exedir)):
        return PLUGIN_NO_LOADER
    found = plugin_loader.find_file(plugin_loader.plugins_dir(Path(exedir)), PLUGIN_FILE)
    if found is None:
        return PLUGIN_MISSING
    if not found[1]:
        return PLUGIN_DISABLED
    return PLUGIN_OUTDATED if _plugin_stale(exedir) else PLUGIN_OK


def install_plugin(exedir: str | Path, log: Callable[[str], None]) -> None:
    """Copies the bundled plugin to <game>/plugins/ if the game does not have that one. Raises OSError."""
    bundled = bundled_plugin()
    if bundled is None:
        log(f"In-game menu: {PLUGIN_FILE} is not in this build, the menu cannot be drawn without it")
        return
    if _plugin_stale(exedir):
        folder = plugin_loader.plugins_dir(Path(exedir))
        found = plugin_loader.find_file(folder, PLUGIN_FILE)
        target = found[0] if found else folder / PLUGIN_FILE
        folder.mkdir(parents=True, exist_ok=True)
        temp = target.with_name(target.name + ".tmp")   # never a half-written plugin
        shutil.copyfile(bundled, temp)
        os.replace(temp, target)
        log(f"In-game menu: {'updated' if found else 'installed'} plugins/{target.name}")
    state = plugin_state(exedir)
    if state == PLUGIN_NO_LOADER:
        log("In-game menu: this game has no plugin loader (FIFA Plugin Loader, see the Plugins tab): the menu needs it")
    elif state == PLUGIN_DISABLED:
        log(f"In-game menu: {PLUGIN_FILE} is switched off in the Plugins tab: the menu needs it on")


def status(exedir: str | Path) -> MenuStatus:
    man = None
    try:
        man = ingame_modinstall.load_manifest(_game(exedir))
    except (OSError, ValueError):
        pass
    if not man or not man.get("created"):
        return MenuStatus(None, bundled_build())
    return MenuStatus(man.get("installed") or "?", bundled_build(), bool(man.get("skipped")),
                      plugin_state(exedir))


def install(exedir: str | Path, log: Callable[[str], None]) -> MenuStatus:
    """Installs or updates the menu from the bundled package. Raises FifaRunning, FileNotFoundError (no
    package / not a FIFA 16 folder) or ValueError (a game file lacks what a patch anchors on)."""
    folder = package_dir()
    if folder is None:
        raise FileNotFoundError("resources/ingame/mod (the in-game menu package) is not in this build")
    if ingame_modinstall.game_running():
        raise FifaRunning("FIFA 16 is running")
    game = _game(exedir)
    info, files = _package(folder)
    info["source"] = SOURCE
    with safe_loading.suspended(exedir, log):   # its hook rides on the KickOffHub this rewrites
        man = ingame_modinstall.install(game, files, ingame_hubpatch.PATCHES, info,
                                        check=ingame_hubpatch.check_patched, log=lambda m: log(f"In-game menu: {m}"),
                                        unpatch=ingame_hubpatch.UNPATCH)   # also takes out the old hub tile
    install_plugin(exedir, log)
    log(f"In-game menu: installed (build {info.get('installed')}, {len(man['created'])} files, "
        f"{len(man['patched'])} patched{', no R3: unknown KickOffHub' if man.get('skipped') else ''})")
    return status(exedir)


def drift(exedir: str | Path) -> list[str]:
    """What changed in the installed menu's files since the install (a FIFA theme replaces the KickOffHub and
    the nav flows): [] when it is not installed, there is no package, or nothing changed. Reads only."""
    folder = package_dir()
    if folder is None:
        return []
    try:
        game = _game(exedir)
        if not ingame_modinstall.load_manifest(game):
            return []
        _info, files = _package(folder)
    except (OSError, ValueError):   # not a FIFA 16 folder, unreadable manifest or package
        return []
    return ingame_modinstall.drift(game, files, ingame_hubpatch.PATCHES)


def repair(exedir: str | Path, log: Callable[[str], None]) -> bool:
    """Installs again when this app brings a newer build than the installed one, or drift() finds something, or
    only the plugin when that is what is missing or different (see install for what it raises). False if nothing to do. An older app never puts its build over a newer one here."""
    st = status(exedir)
    if st.installed is not None and st.up_to_date and not drift(exedir) and _plugin_stale(exedir):
        if ingame_modinstall.game_running():
            raise FifaRunning("FIFA 16 is running")
        install_plugin(exedir, log)
        return True
    if st.outdated:
        log(f"In-game menu: updating the installed build {st.installed} to {st.bundled}")
    else:
        found = drift(exedir)
        if not found:
            return False
        log(f"In-game menu: changed since the install (a FIFA theme?): {'; '.join(found)}")
    install(exedir, log)
    return True


def uninstall(exedir: str | Path, log: Callable[[str], None]) -> bool:
    """Removes the menu (also its plugin, and the data and previews the app wrote for it). False if it was not installed."""
    if ingame_modinstall.game_running():
        raise FifaRunning("FIFA 16 is running")
    with safe_loading.suspended(exedir, log):   # back on the KickOffHub the menu's uninstall puts back
        removed = ingame_modinstall.uninstall(_game(exedir), ingame_hubpatch.PATCHES,
                                              log=lambda m: log(f"In-game menu: {m}"),
                                              unpatch=ingame_hubpatch.UNPATCH)
    shutil.rmtree(Path(exedir) / GENERATED_DIR, ignore_errors=True)
    plugins = plugin_loader.plugins_dir(Path(exedir))
    for name in (PLUGIN_FILE, PLUGIN_FILE + plugin_loader.DISABLED_SUFFIX, PLUGIN_LOG):
        (plugins / name).unlink(missing_ok=True)
    if removed:
        log("In-game menu: uninstalled")
    return removed
