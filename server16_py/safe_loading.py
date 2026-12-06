"""SERVER 16 Safe Loading: FIFA 16's "Play Match" stays disabled while the app copies the match's stadium.

Built by the cgfs-ingame project (tools/safeload.py, docs/safeloading.md, pruebas 19-19n) and shipped prebuilt in
resources/ingame/safeloading (`python tools/safeload.py release --out ../repository/resources/ingame/safeloading`):
package.json, hook.asm (the hook as assembly text) and state_template.big.

The hook is one more init action in the pre-match hub movie (data/ui/game/screens/playnow/kickoffhub.big), next to
the in-game menu's R3 one if it is installed (each its own export). It greys the play buttons and swallows their
presses while the newest state it reads says "busy" with a fresh heartbeat. The state reaches FIFA as four small
movies (data/ui/server16_safeloading/state1..4.big, the same state in each) that the hook loads in turn:
SafeLoadingRuntime (safe_loading_runtime.py) rewrites them every 0.5 s while the stadium copy runs.

Separate from the in-game menu (the user's choice): its own Setup row, files and bookkeeping
(<game>/_server16_safeloading/manifest.json, the same folder cgfs-ingame's tool uses). It hooks whatever hub movie
the game has (the menu's, a FIFA theme's, FIFA's own), so the menu installer takes it off before it changes that
movie and puts it back after (suspended(), used by ingame_menu_install), and install()/uninstall() keep the menu
manifest's sha1 of the hub in step (else the menu's drift() would take our movie for a theme's and adopt it as the
original: happened 2026-12-05). FIFA 16 must be closed to install or uninstall (the .bh files may change); writing
the state files is fine while it runs.

Standard library plus ingame_kickhook (the Apt toolchain, loaded only to hook), ingame_modinstall.GameFiles and
ingame_datafile.
"""
from __future__ import annotations

import contextlib
import hashlib
import json
import os
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from . import ingame_datafile, ingame_modinstall
from .file_tools import _bundled_resource_path

PACKAGE_INFO = "ingame/safeloading/package.json"
STATE_DIR = "_server16_safeloading"
BACKUP = "kickoffhub.big"           # the hub movie as it was before (when the game had it loose)
BEAT_WRAP = 2 ** 24                 # FIFA's ActionScript numbers are 32-bit floats (pruebas 19c/19d)


class FifaRunning(RuntimeError):
    """FIFA 16 is open: Safe Loading can only be installed or removed with it closed."""


@dataclass
class Package:
    build: str
    hub: str
    cls: str
    export: str
    asm: str
    template: bytes
    placeholder: str
    states: list[str]
    old_states: list[str]


@dataclass
class SafeLoadingStatus:
    installed: str | None   # build of the installed hook, None if not installed
    bundled: str | None     # build of the package in this app
    replaced: bool = False  # installed, but someone (a FIFA theme) replaced the hub movie since

    @property
    def up_to_date(self) -> bool:
        return self.installed is not None and self.installed == self.bundled and not self.replaced


def sha1(data: bytes) -> str:
    return hashlib.sha1(data).hexdigest()


def load_package(info_path: Path | None = None) -> Package | None:
    """The bundled package, None if this build has none (or it is unreadable)."""
    info_path = info_path or _bundled_resource_path(PACKAGE_INFO)
    if info_path is None:
        return None
    try:
        folder = info_path.parent
        info = json.loads(info_path.read_text(encoding="utf-8"))
        return Package(
            build=info["build"], hub=info["hub"], cls=info["cls"], export=info["export"],
            asm=(folder / info["hook"]).read_text(encoding="utf-8"),
            template=(folder / info["template"]).read_bytes(), placeholder=info["placeholder"],
            states=list(info["states"]), old_states=list(info.get("old_states", [])),
        )
    except (OSError, ValueError, KeyError):
        return None


# --- the state movies ---------------------------------------------------------------------------------

def beat_now() -> int:
    """Tenths of a second modulo 2^24: exact in FIFA's floats; the hook compares beats with wrap-around."""
    return int(time.time() * 10) % BEAT_WRAP


def state_text(state: str, beat: int, label: str = "", src: int | None = None) -> str:
    """SAFELOAD|<beat>|busy|ready|<label>[|<src>] (the hook reads the first four fields)."""
    if state not in ("busy", "ready"):
        raise ValueError(f"state must be busy or ready, not {state!r}")
    if not 0 <= int(beat) < BEAT_WRAP:
        raise ValueError(f"beat {beat} out of 0..{BEAT_WRAP - 1}")
    label = ascii_label(label)
    return f"SAFELOAD|{int(beat)}|{state}|{label}" + ("" if src is None else f"|{src}")


def ascii_label(label: str) -> str:
    """What the state movie can carry: ASCII, no | or line breaks (accents dropped: "Estádio" -> "Estadio")."""
    import unicodedata

    text = unicodedata.normalize("NFKD", label or "").encode("ascii", "ignore").decode("ascii")
    return text.replace("|", "/").replace("\r", " ").replace("\n", " ").strip()


def render(template: bytes, placeholder: str, text: str) -> bytes:
    """The state movie with text in place of the placeholder string of its constant pool."""
    parts = ingame_datafile.big_entries(template)
    blobs = dict(parts)
    entry, items = ingame_datafile.read_const(blobs["1"])
    key = placeholder.encode()
    if sum(1 for t, v in items if t == 1 and v == key) != 1:
        raise ValueError(f"the template does not hold {placeholder} exactly once")
    new = text.encode("ascii")
    items = [(t, new if t == 1 and v == key else v) for t, v in items]
    return ingame_datafile.big4([(n, ingame_datafile.write_const(entry, items) if n == "1" else b) for n, b in parts])


def read_state(state_big: bytes) -> str | None:
    _entry, items = ingame_datafile.read_const(dict(ingame_datafile.big_entries(state_big))["1"])
    for t, v in items:
        if t == 1 and v.startswith(b"SAFELOAD|"):
            return v.decode("ascii")
    return None


def write_states(exedir: str | Path, pkg: Package, state: str, label: str = "", beat: int | None = None) -> int:
    """Writes the state into every state file (one try each, through a temporary file and a rename so FIFA never
    reads half a file): the Tk thread calls this every 0.5 s, so a file FIFA holds open is just skipped this
    time (the hook loads the four in turn). Returns how many were written."""
    beat = beat_now() if beat is None else beat
    written = 0
    for i, rel in enumerate(pkg.states, 1):
        path = Path(exedir, *rel.split("/"))
        tmp = path.with_name(path.name + ".tmp")
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            tmp.write_bytes(render(pkg.template, pkg.placeholder, state_text(state, beat, label, i)))
            os.replace(tmp, path)
            written += 1
        except OSError:
            with contextlib.suppress(OSError):
                tmp.unlink()
    return written


# --- install / uninstall --------------------------------------------------------------------------------

def _game(exedir: str | Path) -> ingame_modinstall.GameFiles:
    return ingame_modinstall.GameFiles(str(exedir))


def _folder(exedir: str | Path) -> Path:
    return Path(exedir, STATE_DIR)


def load_manifest(exedir: str | Path) -> dict | None:
    p = _folder(exedir) / "manifest.json"
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _save_manifest(exedir: str | Path, man: dict) -> None:
    folder = _folder(exedir)
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "manifest.json").write_text(json.dumps(man, indent=1), encoding="utf-8")


def _menu_hub_sha(game: ingame_modinstall.GameFiles, hub: str, old: str, new: str) -> bool:
    """Tells the in-game menu's manifest that its hooked hub movie is now `new` (only while it still says `old`)."""
    man = ingame_modinstall.load_manifest(game)
    info = (man or {}).get("created", {}).get(hub)
    if not info or info.get("sha1") != old:
        return False
    info["sha1"] = new
    ingame_modinstall.save_manifest(game, man)
    return True


def _current_hub(exedir: str | Path, hub: str) -> bytes | None:
    p = Path(exedir, *hub.split("/"))
    try:
        return p.read_bytes()
    except OSError:
        return None


def status(exedir: str | Path, pkg: Package | None = None) -> SafeLoadingStatus:
    pkg = pkg or load_package()
    bundled = pkg.build if pkg else None
    man = load_manifest(exedir)
    if not man:
        return SafeLoadingStatus(None, bundled)
    hub = man.get("hub") or (pkg.hub if pkg else "data/ui/game/screens/playnow/kickoffhub.big")
    current = _current_hub(exedir, hub)
    replaced = current is None or sha1(current) != man.get("hub_after")
    return SafeLoadingStatus(man.get("build") or man.get("installed") or "?", bundled, replaced)


def install(exedir: str | Path, log: Callable[[str], None], pkg: Package | None = None) -> SafeLoadingStatus:
    """Hooks the hub movie the game has now (an older install is taken off first) and writes the four state
    files as "ready". Raises FifaRunning, FileNotFoundError (no package / not a FIFA 16 folder) or ValueError
    (the hub movie is not FIFA's KickOffHub screen, or already carries a Safe Loading hook we did not install)."""
    pkg = pkg or load_package()
    if pkg is None:
        raise FileNotFoundError("resources/ingame/safeloading (the Safe Loading package) is not in this build")
    if ingame_modinstall.game_running():
        raise FifaRunning("FIFA 16 is running")
    game = _game(exedir)
    if load_manifest(exedir):
        _uninstall(exedir, game, log)
    from . import ingame_kickhook   # the Apt toolchain: loaded only to hook

    rel = pkg.hub
    loose = Path(exedir, *rel.split("/"))
    had_loose = loose.exists()
    before = loose.read_bytes() if had_loose else game.read_packed(rel)
    hooked = ingame_kickhook.hook_movie(before, pkg.asm, pkg.cls, pkg.export)   # checked before writing anything
    folder = _folder(exedir)
    folder.mkdir(parents=True, exist_ok=True)
    if had_loose:
        (folder / BACKUP).write_bytes(before)
    loose.parent.mkdir(parents=True, exist_ok=True)
    loose.write_bytes(hooked)
    hashes = []
    if not had_loose and game.in_big(rel) and not game.hash_zeroed(rel):
        hashes = game.zero_hash(rel)   # the game reads the loose file only with its name hash zeroed
    menu = _menu_hub_sha(game, rel, sha1(before), sha1(hooked))
    man = dict(build=pkg.build, installed=time.strftime("%Y-%m-%d %H:%M"), hub=rel, hub_before=sha1(before),
               hub_after=sha1(hooked), had_loose=had_loose, hashes=hashes, created=list(pkg.states),
               menu_manifest=menu, source="CG Server 16")
    _save_manifest(exedir, man)
    write_states(exedir, pkg, "ready")
    log(f"Safe Loading: installed (build {pkg.build}; {rel} hooked"
        f"{', the in-game menu knows it' if menu else ''})")
    return status(exedir, pkg)


def _uninstall(exedir: str | Path, game: ingame_modinstall.GameFiles, log: Callable[[str], None]) -> bool:
    man = load_manifest(exedir)
    if not man:
        return False
    rel = man.get("hub", "data/ui/game/screens/playnow/kickoffhub.big")
    loose = Path(exedir, *rel.split("/"))
    folder = _folder(exedir)
    current = _current_hub(exedir, rel)
    if current is not None and sha1(current) == man.get("hub_after"):
        if man.get("had_loose", True):
            loose.write_bytes((folder / BACKUP).read_bytes())
        else:
            loose.unlink()
            for slot in man.get("hashes", []):
                game.restore_hash(slot)
        _menu_hub_sha(game, rel, man["hub_after"], man.get("hub_before", ""))
        log(f"Safe Loading: {rel} put back")
    else:
        # someone replaced it since (a FIFA theme, the menu installed without us): theirs now; it needs the
        # hashes we zeroed, so they stay zeroed
        log(f"Safe Loading: {rel} was replaced since the install, left as it is")
    pkg = load_package()
    for state in dict.fromkeys(man.get("created", []) + (pkg.states + pkg.old_states if pkg else [])):
        p = Path(exedir, *state.split("/"))
        with contextlib.suppress(OSError):
            p.unlink()
        with contextlib.suppress(OSError):
            p.with_name(p.name + ".tmp").unlink()
        with contextlib.suppress(OSError):
            p.parent.rmdir()   # only when empty
    for name in (BACKUP, "state_template.big", "manifest.json"):   # state_template: cgfs-ingame's tool
        with contextlib.suppress(OSError):
            (folder / name).unlink()
    with contextlib.suppress(OSError):
        folder.rmdir()
    return True


def uninstall(exedir: str | Path, log: Callable[[str], None]) -> bool:
    """Puts the hub movie back (if it is still ours) and removes the state files. False if not installed."""
    if ingame_modinstall.game_running():
        raise FifaRunning("FIFA 16 is running")
    removed = _uninstall(exedir, _game(exedir), log)
    if removed:
        log("Safe Loading: uninstalled")
    return removed


def repair(exedir: str | Path, log: Callable[[str], None], why: str = "") -> bool:
    """Installs again when the hub movie was replaced since (a FIFA theme) or the bundled build is newer.
    False if not installed or nothing to do (see install for what it raises)."""
    pkg = load_package()
    st = status(exedir, pkg)
    if st.installed is None or pkg is None or st.up_to_date:
        return False
    reason = "the hub movie was replaced (a FIFA theme?)" if st.replaced else f"new build {pkg.build}"
    log(f"Safe Loading: installing again{f' ({why})' if why else ''}: {reason}")
    install(exedir, log, pkg)
    return True


@contextlib.contextmanager
def suspended(exedir: str | Path, log: Callable[[str], None]):
    """Takes Safe Loading off the hub movie while the in-game menu's installer changes it, and puts it back on
    whatever movie that leaves (the menu's install hooks R3 from its backup of the original, its uninstall puts
    the original back). Does nothing when Safe Loading is not installed."""
    if not load_manifest(exedir):
        yield
        return
    _uninstall(exedir, _game(exedir), log)
    try:
        yield
    finally:
        try:
            install(exedir, log)
        except Exception as exc:  # noqa: BLE001 -- the menu's change stands; Setup shows Safe Loading as missing
            log(f"Safe Loading: could not be put back after the in-game menu change: {exc}")
