from __future__ import annotations

import importlib
import json
import os
import random
import re
import shutil
import subprocess
import sys
import time
import unicodedata
import zipfile
from collections.abc import Collection, Mapping
from pathlib import Path

from .asset_access import make_writable, repair_destination

try:
    import rarfile as _rarmod
    # Windows ships with "tar" (bsdtar); tell rarfile to use it so that
    # extraction works even when unrar.exe / 7z are not installed.
    if sys.platform == "win32" and _rarmod.BSDTAR_TOOL == "bsdtar":
        _rarmod.BSDTAR_TOOL = "tar"
except ImportError:
    _rarmod = None


def _try_install_rarfile():
    """Attempt to pip-install/upgrade rarfile and return the module on success, None on failure."""
    if getattr(sys, "frozen", False):
        return None  # running as PyInstaller bundle — sys.executable is the app, not Python
    try:
        subprocess.run(
            [sys.executable, "-m", "pip", "install", "--upgrade", "rarfile"],
            capture_output=True,
            check=True,
        )
        return importlib.import_module("rarfile")
    except Exception:
        return None


def _extract_with_rarmod(archive_path: Path, dest_dir: Path, progress_callback) -> bool:
    """Extract RAR with _rarmod. Returns True on success, False if unrar tool is missing."""
    try:
        with _rarmod.RarFile(archive_path, "r") as rf:
            members = rf.infolist()
            total = len(members)
            for index, member in enumerate(members, start=1):
                rf.extract(member, dest_dir)
                if progress_callback:
                    progress_callback(index, total, member.filename)
        return True
    except Exception as exc:
        if "Cannot find working tool" in str(exc) or exc.__class__.__name__.endswith("CannotExec"):
            return False
        raise

try:
    from win32api import GetFileVersionInfo, HIWORD, LOWORD
except Exception:
    GetFileVersionInfo = None
    HIWORD = LOWORD = None


STADIUM_ARCHIVE_SUFFIXES = {".zip", ".rar"}
STADIUM_PREVIEW_SUFFIXES = {".png", ".jpg", ".jpeg", ".jepg"}


def _normalized_lookup_name(value: str) -> str:
    return unicodedata.normalize("NFC", value or "").casefold()


def stadium_preview_dir(stadium_gbd: str | Path) -> Path:
    return Path(stadium_gbd) / "render" / "thumbnail" / "stadium"


def _bundled_resource_path(filename: str) -> Path | None:
    """Resolves a file under the bundled `resources/` folder.

    Checked against every base dir a `resources/` folder could live under, in the
    same order the app icon is resolved (§9 conventions): the PyInstaller MEIPASS
    bundle dir, then the dir next to the exe/repo root.
    """
    candidate_bases = []
    bundle_dir = getattr(sys, "_MEIPASS", None)
    if bundle_dir:
        candidate_bases.append(Path(bundle_dir))
    if getattr(sys, "frozen", False):
        candidate_bases.append(Path(sys.executable).resolve().parent)
    else:
        candidate_bases.append(Path(__file__).resolve().parent.parent)
    for base in candidate_bases:
        candidate = base / "resources" / filename
        if candidate.is_file():
            return candidate
    return None


def stadium_preview_fallback_path() -> Path | None:
    """Bundled generic image shown when a stadium has no preview of its own."""
    return _bundled_resource_path("stadium-placeholder.png")


def gamepad_button_icon_dir() -> Path | None:
    """Bundled resources/buttons/gamepad folder (a/b/dpad/lb/rb/rs/start icons)
    used by the D3D overlay's gamepad hint bar, or None if not found."""
    marker = _bundled_resource_path("buttons/gamepad/a.png")
    return marker.parent if marker is not None else None


def keyboard_button_icon_dir() -> Path | None:
    """Bundled resources/buttons/keyboard folder (up/down/left/right/enter/esc/
    mouse/space icons) used by the D3D overlay's keyboard hint bar, or None if
    not found."""
    marker = _bundled_resource_path("buttons/keyboard/up.png")
    return marker.parent if marker is not None else None


def rmlui_content_dir() -> Path | None:
    """Bundled resources/rmlui/ folder (toast.rml, stadium_panel.rml) that the
    D3D overlay's RmlUi renderer (cgfs16_rmlui.cpp) loads as loose files at
    runtime instead of from embedded C++ string literals — lets those
    documents be edited and re-tested (relaunch FIFA) without recompiling the
    DLL. Returns None if not found."""
    marker = _bundled_resource_path("rmlui/toast.rml")
    return marker.parent if marker is not None else None


def kit_ui_placeholder_path() -> Path | None:
    """Bundled generic image shown when a kit set has no kit UI thumbnail
    (kitui) of its own — used by the Simple Mode preview and the hotkey
    cycling overlay notification, instead of extracting a jersey texture."""
    return _bundled_resource_path("kit-ui-placeholder.png")


def asset_placeholder_path(kind: str) -> Path | None:
    """Bundled resources/<kind>-placeholder.png — the generic preview image the
    F12 menu shows for a ScoreBoard/TVLogo/Movies entry that has no thumbnail
    of its own (kind = "scoreboard", "tv" or "movie"), the same fallback role
    stadium_preview_fallback_path()/kit_ui_placeholder_path() play for
    stadiums/kits."""
    return _bundled_resource_path(f"{kind}-placeholder.png")


def rmlui_icon_path(name: str) -> Path | None:
    """Bundled resources/rmlui/icons/<name>.png — the small icon set used for
    toast notifications (see D3DOverlayInjector.show_toast's `icon` param) and
    the Movies tab's mute/unmute button. Not the menu's preview placeholders:
    those are asset_placeholder_path()."""
    return _bundled_resource_path(f"rmlui/icons/{name}.png")


def resolve_asset_thumbnail_path(folder: str | Path, key: str) -> Path | None:
    """Looks for a `<folder>/render/thumbnail/<key>.{png,jpg,jpeg}` preview
    image, falling back to the first image file in that thumbnail dir — the
    convention ScoreBoard/TVLogo asset packs use for their own thumbnails
    (originally implemented in dialogs.py's AssignmentDialog for the Setup
    preview panel; extracted here so the D3D overlay's menu preview can reuse
    the exact same lookup)."""
    folder = Path(folder)
    if not folder.is_dir():
        return None
    thumbnail_dir = folder / "render" / "thumbnail"
    if not thumbnail_dir.is_dir():
        return None
    for ext in (".png", ".jpg", ".jpeg"):
        candidate = thumbnail_dir / f"{key}{ext}"
        if candidate.is_file():
            return candidate
    for candidate in sorted(thumbnail_dir.iterdir()):
        if candidate.is_file() and candidate.suffix.lower() in {".png", ".jpg", ".jpeg"}:
            return candidate
    return None


def resolve_movie_preview_path(folder: str | Path) -> Path | None:
    """The .vp8 file a Movies-tab asset folder carries, at the fixed
    filename this codebase has always used for it (asset_runtime.py's
    copy_if_exists() calls, dialogs.py's MovieDialog, settings_editor.py's
    Movies/TeamMovies/DerbyMatch tabs) — None if the folder or the file
    inside it doesn't exist."""
    candidate = Path(folder) / "bootflowoutro.vp8"
    return candidate if candidate.is_file() else None


def resolve_stadium_preview_path(stadium_gbd: str | Path, stadium_name: str) -> Path | None:
    stadium_name = (stadium_name or "").strip()
    if not stadium_name or stadium_name in {"-", "None", "Stadium Module Disable"}:
        return None
    preview_dir = stadium_preview_dir(stadium_gbd)
    if not preview_dir.exists():
        return None

    lookup_names = [stadium_name]
    stadium_suffix = Path(stadium_name).suffix.lower()
    if stadium_suffix in STADIUM_ARCHIVE_SUFFIXES:
        stem_name = Path(stadium_name).stem.strip()
        if stem_name:
            lookup_names.append(stem_name)

    for lookup_name in lookup_names:
        for suffix in sorted(STADIUM_PREVIEW_SUFFIXES):
            candidate = preview_dir / f"{lookup_name}{suffix}"
            if candidate.is_file():
                return candidate

    wanted = {_normalized_lookup_name(name) for name in lookup_names}
    for candidate in sorted(preview_dir.iterdir(), key=lambda path: path.name.lower()):
        if not candidate.is_file() or candidate.suffix.lower() not in STADIUM_PREVIEW_SUFFIXES:
            continue
        if _normalized_lookup_name(candidate.stem) in wanted:
            return candidate
    return None


def resolve_goalpost_model_preview_path(goalpost_model_dir: str | Path, name: str) -> Path | None:
    """Looks for FSW/Goalpost/GoalpostModel/<name>/preview.<ext> -- the
    convention for a model pack's own preview image. Unlike stadium previews
    (resolve_stadium_preview_path), there's no fuzzy any-image-in-the-folder
    fallback here: a model folder holds exactly one .rx3 plus, by
    convention, a file literally named "preview" -- a pack that hasn't been
    renamed to that convention yet just shows no preview, rather than
    guessing which other image in the folder might be it. The net/post
    texture side has no equivalent (see StadiumRuntime.
    render_goalpost_texture_preview, which renders one from the .rx3 itself
    instead)."""
    name = (name or "").strip()
    if not name or name == "None":
        return None
    folder = Path(goalpost_model_dir) / name
    if not folder.is_dir():
        return None
    for suffix in sorted(STADIUM_PREVIEW_SUFFIXES):
        candidate = folder / f"preview{suffix}"
        if candidate.is_file():
            return candidate
    return None


def resolve_goalpost_texture_rx3_path(goalpost_color_dir: str | Path, name: str) -> Path | None:
    """The .rx3 to render a preview from for a GoalpostColor pack (see
    StadiumRuntime.render_goalpost_texture_preview) -- the first .rx3 file
    in the pack's folder, sorted, rather than assuming a fixed filename like
    "specificnetsupportpost_0_0_textures.rx3" (a real pack does use that
    name, but nothing enforces it, and copy_goalpost_sources itself already
    copies whatever's there under any name)."""
    name = (name or "").strip()
    if not name or name == "None":
        return None
    folder = Path(goalpost_color_dir) / name
    if not folder.is_dir():
        return None
    candidates = sorted(folder.glob("*.rx3"))
    return candidates[0] if candidates else None


def match_asset_rx3_files(pack_dir: str | Path) -> list[Path]:
    """Every .rx3 of a Match Asset pack (FSW/balls|referee|wipe|adboards/<name>/),
    sorted by relative path. Searched recursively and case-insensitively because
    that is exactly what the runtimes install (install_tracked_files walks the
    whole pack with rglob), so the preview shows what would really be copied --
    unlike the goalpost packs, which hold a single file. [] for a missing folder."""
    folder = Path(pack_dir)
    if not folder.is_dir():
        return []
    files = [item for item in folder.rglob("*") if item.is_file() and item.suffix.lower() == ".rx3"]
    return sorted(files, key=lambda path: path.relative_to(folder).as_posix().lower())


def discover_stadium_names(stadium_gbd: str | Path) -> list[str]:
    root = Path(stadium_gbd)
    names: dict[str, str] = {}

    def add(name: str) -> None:
        name = (name or "").strip()
        if not name or name == "None":
            return
        names.setdefault(_normalized_lookup_name(name), name)

    if root.exists():
        for item in root.iterdir():
            if item.name.startswith(".") or item.name.casefold() == "render":
                continue
            if item.is_dir():
                add(item.name)
            elif item.is_file() and item.suffix.lower() in STADIUM_ARCHIVE_SUFFIXES:
                add(item.stem)

    # Note: a preview thumbnail (render/thumbnail/stadium/*) never adds a stadium
    # name by itself - it only decorates one already found above via the real
    # folder/archive scan (see resolve_stadium_preview_path). A leftover/renamed
    # thumbnail with no matching model must never surface as a selectable
    # stadium on its own, since applying it crashes the load (no source to copy
    # from; see _resolve_stadium_source).

    return sorted(names.values(), key=lambda value: _normalized_lookup_name(value))


def stadium_country_code(stadium_name: str) -> str:
    """3-letter country-code prefix convention used by community stadium
    packs (e.g. "ARG - Estadio ..."); "Other" for anything that doesn't
    match. Shared by the desktop StadiumDialog country filter and the F12
    overlay's Stadiums country filter panel."""
    stadium_name = (stadium_name or "").strip()
    if not stadium_name or stadium_name == "None":
        return "Other"
    if " - " in stadium_name:
        code = stadium_name.split(" - ", 1)[0].strip().upper()
        if len(code) == 3 and code.isalpha():
            return code
    return "Other"


def stadium_country_counts(stadium_names: list[str]) -> dict[str, int]:
    """Maps country code -> number of stadiums with that code, for building
    a country filter list."""
    counts: dict[str, int] = {}
    for name in stadium_names:
        if name == "None":
            continue
        code = stadium_country_code(name)
        counts[code] = counts.get(code, 0) + 1
    return counts


def is_archive(path: Path) -> bool:
    suffix = path.suffix.lower()
    return suffix in STADIUM_ARCHIVE_SUFFIXES


def extract_archive(archive_path: Path, dest_dir: Path, progress_callback=None) -> None:
    suffix = archive_path.suffix.lower()
    dest_dir.mkdir(parents=True, exist_ok=True)
    if suffix == ".zip":
        with zipfile.ZipFile(archive_path, "r") as zf:
            members = zf.infolist()
            total = len(members)
            for index, member in enumerate(members, start=1):
                zf.extract(member, dest_dir)
                if progress_callback:
                    progress_callback(index, total, member.filename)
    elif suffix == ".rar":
        global _rarmod
        if _rarmod is None:
            _rarmod = _try_install_rarfile()
        if _rarmod is not None and not _extract_with_rarmod(archive_path, dest_dir, progress_callback):
            # RarCannotExec: old rarfile without unrar — try upgrading to 4.x (native RAR5 support)
            upgraded = _try_install_rarfile()
            if upgraded is not None:
                _rarmod = upgraded
            if _rarmod is not None and not _extract_with_rarmod(archive_path, dest_dir, progress_callback):
                _rarmod = None  # upgraded but still broken — fall through to tar
        if _rarmod is None:
            startupinfo = None
            creationflags = 0
            if hasattr(subprocess, "STARTUPINFO") and hasattr(subprocess, "STARTF_USESHOWWINDOW"):
                startupinfo = subprocess.STARTUPINFO()
                startupinfo.dwFlags |= subprocess.STARTF_USESHOWWINDOW
                creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
            try:
                result = subprocess.run(
                    ["tar", "-xf", str(archive_path), "-C", str(dest_dir)],
                    capture_output=True,
                    text=True,
                    check=False,
                    startupinfo=startupinfo,
                    creationflags=creationflags,
                )
            except FileNotFoundError as exc:
                raise RuntimeError("The system tar extractor is not available for RAR support") from exc
            if result.returncode != 0:
                details = (result.stderr or result.stdout or "").strip()
                raise RuntimeError(f"Failed to extract RAR archive {archive_path.name}: {details or 'unknown error'}")
            if progress_callback:
                progress_callback(1, 1, archive_path.name)
    else:
        raise RuntimeError(f"Unsupported archive format: {archive_path.suffix}")


def checkdirs(path: str | Path) -> None:
    Path(path).mkdir(parents=True, exist_ok=True)


def _files_match(src: Path, dst: Path) -> bool:
    try:
        if not dst.exists() or not dst.is_file():
            return False
        src_stat = src.stat()
        dst_stat = dst.stat()
        return src_stat.st_size == dst_stat.st_size and src_stat.st_mtime_ns == dst_stat.st_mtime_ns
    except Exception:
        return False


# Optional logger for asset_access repairs (file_tools has no app reference); the app sets
# it at startup with set_access_logger(app.log). Called as log(message[, exc]).
_access_log = None


def set_access_logger(log) -> None:
    global _access_log
    _access_log = log


def _copy_with_access_repair(src: Path, dst: Path) -> None:
    """shutil.copy2, retried once after repairing dst on an access-denied error (read-only
    attribute or protected DACL, see asset_access). The copy never stays read-only: copy2
    copies the source's mode, and a read-only pack would block the next overwrite."""
    try:
        shutil.copy2(src, dst)
    except PermissionError:
        if not repair_destination(dst, _access_log):
            raise
        shutil.copy2(src, dst)
    make_writable(dst)


def _copy_file_if_needed(src: Path, dst: Path) -> bool:
    dst.parent.mkdir(parents=True, exist_ok=True)
    if _files_match(src, dst):
        return False
    _copy_with_access_repair(src, dst)
    return True


def copy(src: str | Path, dst: str | Path) -> None:
    src_path = Path(src)
    dst_path = Path(dst)
    checkdirs(dst_path)
    if not src_path.exists():
        return
    if src_path.is_file():
        target = dst_path if dst_path.suffix else dst_path / src_path.name
        _copy_file_if_needed(src_path, target)
        return
    for item in src_path.rglob("*"):
        rel = item.relative_to(src_path)
        target = dst_path / rel
        if item.is_dir():
            target.mkdir(parents=True, exist_ok=True)
        else:
            if item.suffix.lower() == ".png":
                continue
            if item.name.lower() in {"desktop.ini", "thumbs.db"}:
                continue
            _copy_file_if_needed(item, target)


def copy_file_atomic(src: Path, dst: Path, *, retries: int = 8) -> bool:
    """Copy src over dst without ever leaving dst truncated.

    Writes a temp file next to dst, checks its size, then os.replace()s it in,
    so FIFA can't read a half-written file (shutil.copy2 straight onto dst can).
    A destination Windows/antivirus has locked for a moment is retried with a
    growing back-off; the last error is raised after `retries` attempts. Skips
    the copy (returns False) when dst already matches src by size and mtime,
    like _copy_file_if_needed. Ported from Nono's _copy_runtime_rx3_verified."""
    dst.parent.mkdir(parents=True, exist_ok=True)
    if _files_match(src, dst):
        return False
    tmp = dst.with_name(f".{dst.name}.server16_tmp")
    last_exc: OSError | None = None
    access_repaired = False
    for attempt in range(1, retries + 1):
        try:
            tmp.unlink(missing_ok=True)
            shutil.copy2(src, tmp)
            # copy2 copies a read-only source's mode; dst must stay overwritable.
            make_writable(tmp)
            if tmp.stat().st_size != src.stat().st_size:
                raise OSError(f"temporary size mismatch {tmp.stat().st_size} != {src.stat().st_size}")
            os.replace(tmp, dst)
            return True
        except OSError as exc:
            last_exc = exc
            # A lock clears up by itself (the back-off below); a read-only dst or a
            # protected DACL does not: repair it once, without elevation.
            if isinstance(exc, PermissionError) and not access_repaired:
                access_repaired = True
                repair_destination(dst, _access_log)
            try:
                tmp.unlink(missing_ok=True)
            except OSError:
                pass
            if attempt < retries:
                time.sleep(0.08 * attempt)
    raise OSError(f"could not copy {src.name} to {dst} after {retries} attempts: {last_exc}")


# Tracked install/restore: copies a pack over files the game itself ships (e.g.
# data/sceneassets/wipe3d/specificwipe_0_996_0.rx3), backing up each original
# the first time it is overwritten so it can be put back later. backup_dir holds
# manifest.json ({"files": {<relative name>: <an original existed>}}) and, for
# every entry whose original existed, its copy under files/. The entry is written
# BEFORE the overwrite, so a crash mid-copy still restores correctly next time.
_TRACKED_MANIFEST = "manifest.json"
_TRACKED_BACKUPS = "files"


def _load_tracked_manifest(backup_dir: Path) -> dict[str, bool]:
    try:
        data = json.loads((backup_dir / _TRACKED_MANIFEST).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    files = data.get("files") if isinstance(data, dict) else None
    if not isinstance(files, dict):
        return {}
    return {str(name): bool(had_original) for name, had_original in files.items()}


def _save_tracked_manifest(backup_dir: Path, files: dict[str, bool]) -> None:
    if files:
        backup_dir.mkdir(parents=True, exist_ok=True)
        (backup_dir / _TRACKED_MANIFEST).write_text(json.dumps({"files": files}, indent=2), encoding="utf-8")
        return
    # Nothing left to restore, so nothing left to remember. Only empty folders are
    # pruned: a backup file still on disk (e.g. its manifest was lost) is never deleted.
    (backup_dir / _TRACKED_MANIFEST).unlink(missing_ok=True)
    if backup_dir.is_dir():
        for path in sorted(backup_dir.rglob("*"), key=lambda p: len(p.parts), reverse=True):
            if path.is_dir():
                try:
                    path.rmdir()
                except OSError:
                    pass
        try:
            backup_dir.rmdir()
        except OSError:
            pass


def list_pack_files(src_dir: Path) -> list[str]:
    """Pack-relative POSIX names install_tracked_files would copy from src_dir
    (same filters as copy(): no .png, desktop.ini or Thumbs.db)."""
    names: list[str] = []
    for item in sorted(src_dir.rglob("*")):
        if not item.is_file() or item.suffix.lower() == ".png":
            continue
        if item.name.lower() in {"desktop.ini", "thumbs.db"}:
            continue
        names.append(item.relative_to(src_dir).as_posix())
    return names


def install_tracked_files(
    src_dir: Path,
    dst_dir: Path,
    backup_dir: Path,
    rename: Mapping[str, str] | None = None,
) -> list[str]:
    """Copy src_dir's files (see list_pack_files) into dst_dir, backing up what
    they overwrite. Anything a PREVIOUS install put in dst_dir that src_dir no
    longer has is restored first, so only the current pack is ever active. A
    file that fails to back up or copy is left alone and reported at the end; the
    rest still go through. `rename` maps a pack-relative name to the name it is
    installed under (see match_asset_ids). Returns the relative names installed."""
    selection: dict[str, Path] = {}
    for rel in list_pack_files(src_dir):
        selection[(rename or {}).get(rel, rel)] = src_dir / rel
    return install_tracked_selection(selection, dst_dir, backup_dir)


def install_tracked_selection(selection: Mapping[str, Path], dst_dir: Path, backup_dir: Path) -> list[str]:
    """install_tracked_files for an explicit {installed relative name: source file}
    selection -- for callers that pick files from several places or split one
    folder between two destinations (Adboard + cornerflags). An empty selection
    restores everything a previous install put in dst_dir."""
    # Manifest keys are lower-cased: Windows treats SpecificWipe_... and specificwipe_...
    # as one file, so a pack that spells it differently must still find its own entry
    # (otherwise its already-installed copy would be backed up as the "original").
    wanted: dict[str, tuple[str, Path]] = {rel.lower(): (rel, item) for rel, item in selection.items()}
    restore_tracked_files(dst_dir, backup_dir, keep=wanted)
    manifest = _load_tracked_manifest(backup_dir)
    installed: list[str] = []
    errors: list[str] = []
    # Every new original is backed up first and the manifest written ONCE, before any overwrite (the
    # crash-safety rule above). Saving it once per file rewrote a growing JSON hundreds of times for a
    # crest pack and slowed the match's asset loading in 1.8.0 (forum report 2026-11-17).
    known = set(manifest)
    pending: list[tuple[str, str, Path, Path]] = []   # (key, rel, source, destination)
    for key, (rel, item) in wanted.items():
        dst = dst_dir / rel
        if key not in manifest:
            try:
                had_original = dst.is_file()
                if had_original:
                    backup = backup_dir / _TRACKED_BACKUPS / key
                    backup.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(dst, backup)
            except OSError as exc:
                errors.append(f"{rel}: {exc}")
                continue
            manifest[key] = had_original
        pending.append((key, rel, item, dst))
    if set(manifest) != known:
        try:
            _save_tracked_manifest(backup_dir, manifest)
        except OSError as exc:
            # untracked overwrites could never be undone: only what the manifest on disk knows goes in
            errors += [f"{rel}: manifest not saved ({exc})" for key, rel, _i, _d in pending if key not in known]
            pending = [entry for entry in pending if entry[0] in known]
    for _key, rel, item, dst in pending:
        try:
            copy_file_atomic(item, dst)
            installed.append(rel)
        except OSError as exc:
            errors.append(f"{rel}: {exc}")
    if errors:
        raise OSError("; ".join(errors))
    return installed


def tracked_names(backup_dir: Path) -> list[str]:
    """Relative (lower-cased) names install_tracked_files currently has installed."""
    return list(_load_tracked_manifest(backup_dir))


def restore_tracked_files(dst_dir: Path, backup_dir: Path, keep: Collection[str] = ()) -> tuple[int, list[str]]:
    """Undo install_tracked_files: put each backed-up original back, and delete
    the files that had no original. Entries named in `keep` stay installed.
    Returns (restored count, names that could NOT be restored). A name whose
    backup file has gone missing is reported and dropped (nothing to retry);
    one that failed on a locked file stays tracked so the next call retries."""
    manifest = _load_tracked_manifest(backup_dir)
    restored = 0
    failed: list[str] = []
    for rel in list(manifest):
        if rel in keep:
            continue
        dst = dst_dir / rel
        backup = backup_dir / _TRACKED_BACKUPS / rel
        try:
            if not manifest[rel]:
                dst.unlink(missing_ok=True)
            elif backup.is_file():
                _move_backup_back(backup, dst)
            else:
                failed.append(rel)
                del manifest[rel]
                continue
        except OSError:
            failed.append(rel)
            continue
        del manifest[rel]
        restored += 1
    if manifest or (backup_dir / _TRACKED_MANIFEST).exists():
        _save_tracked_manifest(backup_dir, manifest)
    return restored, failed


def _move_backup_back(backup: Path, dst: Path) -> None:
    """Puts a tracked backup back over dst and drops the backup. A rename when both are on one volume (the
    usual case: FSW/ and data/ under the game folder) -- atomic like copy_file_atomic, without copying the
    bytes back; otherwise (or with dst locked for a moment) the retried copy, then the unlink."""
    try:
        dst.parent.mkdir(parents=True, exist_ok=True)
        os.replace(backup, dst)
        return
    except OSError:
        pass
    copy_file_atomic(backup, dst)
    backup.unlink()


def copy_goalpost(src_dir: Path, dst_dir: Path, manifest_path: Path, fsw_goalnet_dir: Path | None = None) -> None:
    """Copy GoalpostGBD files to goalnet, tracking them in a manifest for later cleanup."""
    clear_goalpost(dst_dir, manifest_path, fsw_goalnet_dir)
    if not src_dir.is_dir():
        return
    copied: list[str] = []
    for item in src_dir.rglob("*"):
        if not item.is_file() or item.suffix.lower() == ".png":
            continue
        rel = item.relative_to(src_dir)
        _copy_file_if_needed(item, dst_dir / rel)
        copied.append(str(rel))
    if copied:
        manifest_path.parent.mkdir(parents=True, exist_ok=True)
        manifest_path.write_text("\n".join(copied), encoding="utf-8")


_SLOT_SPECIFIC_GOALPOST_RE = re.compile(
    r"^(?P<prefix>specificgoalpost|specificnetsupportpost)_\d+_\d+(?P<textures>_textures)?\.rx3$",
    re.IGNORECASE,
)


def slot_specific_goalpost_name(filename: str, stadium_id: str) -> str | None:
    """The slot-specific name a GoalpostModel/GoalpostColor pack file should be
    installed under, or None if filename isn't a recognized specificgoalpost_* /
    specificnetsupportpost_* asset (in which case it's copied under its own name).

    goalnet.lua's GetRMGoalPost()/GetRMGoalPostTex()/GetRMSupportPost() each check
    specific*_0_{stadiumID}[_textures].rx3 before the shared specific*_0_0 and
    specific*_{teamID}_0 fallbacks -- the same fallback chain GetRMNetColour() uses,
    which apply_specific_net_color() already exploits for nets. stadiumID is the
    176/261 injection slot, which alternates per stadium load, so installing under it
    gives the engine a path it hasn't already cached this session. Packs ship one
    fixed filename per pack (e.g. specificnetsupportpost_0_0_textures.rx3 for EVERY
    color, specificgoalpost_0_0.rx3 for several models), so installed as-is two
    stadiums with different picks resolve to the very same path and the engine keeps
    serving whichever it loaded first. The pack's own <team>_<stadium> ids are dropped:
    the pick is assigned to a stadium, not to a team (a pack named
    specificgoalpost_18_0.rx3 would otherwise only ever show when team 18 is home)."""
    match = _SLOT_SPECIFIC_GOALPOST_RE.match(filename)
    if match is None:
        return None
    return f"{match['prefix'].lower()}_0_{stadium_id}{match['textures'] or ''}.rx3"


def copy_goalpost_sources(
    src_dirs: list[Path],
    dst_dir: Path,
    manifest_path: Path,
    fsw_goalnet_dir: Path | None = None,
    stadium_id: str | None = None,
    extra_files: Collection[tuple[Path, str]] = (),
) -> list[str]:
    """Like copy_goalpost, but merges files from several independent source
    directories (e.g. a GoalpostModel pack and a separate GoalpostColor/
    texture pack, each selected on its own -- see
    StadiumRuntime.resolve_goalpost_sources) into dst_dir under ONE shared
    manifest, so clear_goalpost can evict every copied file together
    regardless of which source directory it came from. A src_dir that
    doesn't exist is silently skipped (same tolerance copy_goalpost already
    has for a single missing source).

    With stadium_id set, recognized specificgoalpost_*/specificnetsupportpost_*
    files are installed under their slot-specific name instead (see
    slot_specific_goalpost_name); the manifest lists the names actually written.
    Leave it None for a stadium's own legacy GoalpostGBD, whose filenames are
    deliberate overrides of the vanilla names and must keep them.

    extra_files are (source file, destination name) pairs copied after the
    source directories under that exact name and tracked in the same manifest --
    the net mesh's specificgoalnet_0_{slot}.rx3 (see net_mesh), so the same
    clear_goalpost evicts it. Returns the destination names written (relative
    to dst_dir), in copy order."""
    clear_goalpost(dst_dir, manifest_path, fsw_goalnet_dir)
    copied: list[str] = []
    for src_dir in src_dirs:
        if not src_dir.is_dir():
            continue
        for item in sorted(src_dir.rglob("*")):
            if not item.is_file() or item.suffix.lower() == ".png":
                continue
            rel = item.relative_to(src_dir)
            if stadium_id is not None:
                slot_name = slot_specific_goalpost_name(item.name, stadium_id)
                if slot_name is not None:
                    rel = rel.with_name(slot_name)
            _copy_file_if_needed(item, dst_dir / rel)
            rel_str = str(rel)
            if rel_str not in copied:
                copied.append(rel_str)
    for src_file, dest_name in extra_files:
        if not src_file.is_file():
            continue
        _copy_file_if_needed(src_file, dst_dir / dest_name)
        if dest_name not in copied:
            copied.append(dest_name)
    if copied:
        manifest_path.parent.mkdir(parents=True, exist_ok=True)
        manifest_path.write_text("\n".join(copied), encoding="utf-8")
    return copied


_GOALNET_DEFAULT_NAMES = (
    "goalnet_0.rx3", "goalnet_1.rx3",
    "goalpost_0.rx3", "goalpost_0_textures.rx3",
    "goalpost_1.rx3", "goalpost_1_textures.rx3",
)


def restore_goalnet_defaults(dst_dir: Path, fsw_goalnet_dir: Path) -> None:
    """Restore the vanilla goalnet/goalpost model files from the FSW backup (extracted
    from data_graphic2.big by Setup) so the live goalnet folder is never left without a
    valid loose file after a custom GoalpostGBD stadium is cleared. Without this, the
    engine has to fall back to reading these assets from the packed .big archive, and
    that specific loose-file-goes-missing transition is where a previously loaded
    goalpost model can be left visually stuck instead of reloading.
    """
    if not fsw_goalnet_dir.is_dir():
        return
    for name in _GOALNET_DEFAULT_NAMES:
        src = fsw_goalnet_dir / name
        if src.is_file():
            _copy_file_if_needed(src, dst_dir / name)


def clear_goalpost(dst_dir: Path, manifest_path: Path, fsw_goalnet_dir: Path | None = None) -> None:
    if manifest_path.exists():
        for line in manifest_path.read_text(encoding="utf-8").splitlines():
            target = dst_dir / line.strip()
            if target.is_file():
                target.unlink()
        manifest_path.unlink(missing_ok=True)
    if fsw_goalnet_dir is not None:
        restore_goalnet_defaults(dst_dir, fsw_goalnet_dir)


_BCGAMEPLAY_NAMES = ("bcgameplay_176.dat", "bcgameplay_261.dat")


def copy_bcgameplay(src_dir: Path, dst_dir: Path, restore_dir: Path) -> None:
    """Copy GameplayCamGBD files to bcdata/camera. If absent, restore originals from restore_dir or delete."""
    for name in _BCGAMEPLAY_NAMES:
        src = src_dir / name
        dst = dst_dir / name
        if src.is_file():
            _copy_file_if_needed(src, dst)
        else:
            fsw_src = restore_dir / name
            if fsw_src.is_file():
                _copy_file_if_needed(fsw_src, dst)
            elif dst.is_file():
                dst.unlink()


def clear_bcgameplay(dst_dir: Path, restore_dir: Path) -> None:
    """Restore original bcgameplay files from restore_dir, or delete them if no originals exist."""
    for name in _BCGAMEPLAY_NAMES:
        dst = dst_dir / name
        fsw_src = restore_dir / name
        if fsw_src.is_file():
            _copy_file_if_needed(fsw_src, dst)
        elif dst.is_file():
            dst.unlink()


def _stadium_inj_file_pairs(sceneassets_dir: Path, fsw_stadium_dir: Path, inj_id: str) -> list[tuple[Path, Path]]:
    sid = inj_id
    pairs = [
        (fsw_stadium_dir / "stadium" / f"stadium_{sid}.rx3", sceneassets_dir / "stadium" / f"stadium_{sid}.rx3"),
        (fsw_stadium_dir / "stadium" / f"stadium_{sid}_1_textures.rx3", sceneassets_dir / "stadium" / f"stadium_{sid}_1_textures.rx3"),
        (fsw_stadium_dir / "stadium" / f"stadium_{sid}_3_textures.rx3", sceneassets_dir / "stadium" / f"stadium_{sid}_3_textures.rx3"),
        (fsw_stadium_dir / "crowdplacement" / f"crowd_{sid}_1.dat", sceneassets_dir / "crowdplacement" / f"crowd_{sid}_1.dat"),
        (fsw_stadium_dir / "crowdplacement" / f"crowd_{sid}_3.dat", sceneassets_dir / "crowdplacement" / f"crowd_{sid}_3.dat"),
        (fsw_stadium_dir / "crowdchair" / f"specificchair_0_{sid}.rx3", sceneassets_dir / "crowdchair" / f"specificchair_0_{sid}.rx3"),
    ]
    for suffix in range(4):
        for day_night in ("1", "3"):
            pairs.append((
                fsw_stadium_dir / "fx" / f"glares_{sid}_{day_night}_{suffix}.rx3",
                sceneassets_dir / "fx" / f"glares_{sid}_{day_night}_{suffix}.rx3",
            ))
            pairs.append((
                fsw_stadium_dir / "fx" / f"glares_{sid}_{day_night}_{suffix}.lnx",
                sceneassets_dir / "fx" / f"glares_{sid}_{day_night}_{suffix}.lnx",
            ))
    return pairs


def restore_stadium_inj_files(sceneassets_dir: Path, fsw_stadium_dir: Path, inj_id: str) -> None:
    """Reset a stadium injection slot back to the vanilla default, restoring each file
    from the FSW/Stadium backup extracted by Setup — or deleting it if no backup exists.

    Used to free up the "other" (currently unused) injection slot before writing a new
    custom stadium into the active one. Leaving that slot as a complete vanilla stadium
    — rather than emptying it outright — means a later BH regen or the game itself always
    finds valid content there instead of nothing, so that slot never gets stuck showing a
    broken/missing stadium until the next full Setup run.
    """
    for src, dst in _stadium_inj_file_pairs(sceneassets_dir, fsw_stadium_dir, inj_id):
        copy_or_clear(src, dst)


def sync_tree(src: str | Path, dst: str | Path, *, skip_suffixes: set[str] | None = None) -> int:
    src_path = Path(src)
    dst_path = Path(dst)
    suffixes = {suffix.lower() for suffix in (skip_suffixes or set())}
    if not src_path.exists():
        return 0
    if src_path.is_file():
        if src_path.suffix.lower() in suffixes:
            return 0
        return 1 if _copy_file_if_needed(src_path, dst_path) else 0
    dst_path.mkdir(parents=True, exist_ok=True)
    src_entries = {item.name: item for item in src_path.iterdir()}
    for existing in list(dst_path.iterdir()):
        if existing.name in src_entries:
            continue
        if existing.is_dir():
            shutil.rmtree(existing)
        else:
            existing.unlink(missing_ok=True)
    copied = 0
    for name, source_item in src_entries.items():
        target = dst_path / name
        if source_item.is_dir():
            copied += sync_tree(source_item, target, skip_suffixes=suffixes)
        else:
            if source_item.suffix.lower() in suffixes:
                continue
            copied += 1 if _copy_file_if_needed(source_item, target) else 0
    return copied


def copy_if_exists(src: str | Path, dst: str | Path) -> None:
    src_path = Path(src)
    if not src_path.exists():
        return
    _copy_file_if_needed(src_path, Path(dst))


def _is_cgfs_general_lua(text: str, template_text: str) -> bool:
    """True if `text` is CGFS's bundled general.lua, unmodified or with the
    kit-number toggle already applied by set_kit_number_scheme()."""
    normalized = text.replace("disableOriginalKitNumberIdentifier()", "useOriginalKitNumberIdentifier()")
    return normalized == template_text


def general_lua_is_foreign(general_lua_path: str | Path, template_path: str | Path) -> bool:
    """True if general_lua_path exists but isn't recognized as CGFS's bundled general.lua.

    Used to detect a total-conversion mod's own general.lua (e.g. FIFA Infinity)
    before offering to toggle the kit-number scheme on it.
    """
    path = Path(general_lua_path)
    template = Path(template_path)
    if not path.exists() or not template.exists():
        return False
    return not _is_cgfs_general_lua(path.read_text(encoding="utf-8"), template.read_text(encoding="utf-8"))


def set_kit_number_scheme(
    general_lua_path: str | Path,
    custom: bool,
    template_path: str | Path | None = None,
) -> bool:
    """Toggle which kit-number texture naming scheme general.lua asks the engine to use.

    Community kitnumbers_X_Y.rx3 font packs are built against one of two
    conventions; whichever one general.lua doesn't select shows a
    checkerboard/missing-texture placeholder for every font using it.

    If template_path is given, the file is only edited when its contents match
    the CGFS-bundled template (see _is_cgfs_general_lua) — a total-conversion
    mod's own general.lua (e.g. FIFA Infinity) is left untouched so this never
    silently overwrites a working mod's Lua config.

    Returns True if the file was updated, False if left untouched (missing,
    already in the desired state, or not recognized as CGFS's own file).
    """
    path = Path(general_lua_path)
    if not path.exists():
        return False
    text = path.read_text(encoding="utf-8")

    if template_path is not None:
        template = Path(template_path)
        if not template.exists():
            return False
        if not _is_cgfs_general_lua(text, template.read_text(encoding="utf-8")):
            return False

    target_call = "disableOriginalKitNumberIdentifier()" if custom else "useOriginalKitNumberIdentifier()"
    other_call = "useOriginalKitNumberIdentifier()" if custom else "disableOriginalKitNumberIdentifier()"
    if other_call in text:
        path.write_text(text.replace(other_call, target_call, 1), encoding="utf-8")
        return True
    return False


def copy_or_clear(src: str | Path, dst: str | Path) -> None:
    """Copy src to dst if it exists; otherwise delete any stale dst left by a previous stadium."""
    src_path = Path(src)
    dst_path = Path(dst)
    if src_path.exists():
        _copy_file_if_needed(src_path, dst_path)
    else:
        dst_path.unlink(missing_ok=True)


def copy_first_or_clear(sources: list[Path], dst: str | Path) -> Path | None:
    """Copy the first existing file in sources to dst; if none exists, delete any stale dst
    left by a previous stadium (same clean-up guarantee as copy_or_clear). Returns the source
    that was copied, or None when dst was cleared."""
    dst_path = Path(dst)
    for src in sources:
        src_path = Path(src)
        if src_path.is_file():
            _copy_file_if_needed(src_path, dst_path)
            return src_path
    dst_path.unlink(missing_ok=True)
    return None


_BCSTADIUMCAMS_NAMES = ("bcstadiumcams_176.dat", "bcstadiumcams_261.dat")


def clear_entrance_cams(dst_dir: Path) -> None:
    """Delete both slots' entrance/exterior camera files, so neither a previous custom
    stadium's own EntranceScene nor an [stadiumentrancecam] pack leaks into a match played
    on a vanilla/unassigned stadium."""
    for name in _BCSTADIUMCAMS_NAMES:
        (dst_dir / name).unlink(missing_ok=True)


def copy_tvlogo(src: str | Path, dst: str | Path) -> str:
    src_path = Path(src)
    if not src_path.exists():
        return "default"
    dst_path = Path(dst)
    dst_path.mkdir(parents=True, exist_ok=True)
    if src_path.is_file():
        shutil.copyfile(src_path, dst_path / src_path.name)
        return "default"
    files = sorted(item for item in src_path.iterdir() if item.is_file())
    if not files:
        return "default"
    first_name = files[0].stem
    if "overlay_9105" in first_name:
        _copy_file_if_needed(files[0], dst_path / files[0].name)
        return "default"
    chosen = random.choice(files)
    tvlogo_type = chosen.name.split("_", 1)[0]
    _copy_file_if_needed(chosen, dst_path / "overlay_9105.big")
    return tvlogo_type


def copy_glares(src: str | Path, day_or_night: str, index: str, inj_id: str, exedir: str | Path) -> None:
    src_path = Path(src)
    if not src_path.exists():
        return
    dst = Path(exedir) / "data" / "sceneassets" / "fx" / f"glares_{inj_id}_{day_or_night}_{index}.lnx"
    dst.parent.mkdir(parents=True, exist_ok=True)
    lines = src_path.read_text(encoding="utf-8-sig", errors="ignore").splitlines()
    rewritten: list[str] = []
    for line in lines:
        if 'name="glares' in line:
            parts = line.split("_")
            if len(parts) > 1:
                old_id = parts[1]
                line = line.replace(f"glares_{old_id}", f"glares_{inj_id}", 1)
        rewritten.append(line)
    dst.write_text("\r\n".join(rewritten) + "\r\n", encoding="utf-8")


def extra_setup(source_dir: str | Path, dest_dir: str | Path, source_index: str, asset_prefix: str, dest_index: str) -> list[str]:
    """Copy files from source_dir matching "{asset_prefix}_{source_index}_" into dest_dir,
    renaming "_{source_index}" to "_{dest_index}" in the destination filename. Returns the
    list of destination filenames actually written, so callers can log/verify a match was
    found rather than silently no-op'ing when source_index doesn't correspond to any file."""
    src_root = Path(source_dir)
    dest_root = Path(dest_dir)
    dest_root.mkdir(parents=True, exist_ok=True)
    if not src_root.exists():
        return []
    token = f"_{source_index}"
    replacement = f"_{dest_index}"
    check = f"{asset_prefix}_{source_index}_"
    copied: list[str] = []
    for item in src_root.rglob("*"):
        if not item.is_file():
            continue
        if check.lower() not in item.name.lower():
            continue
        target_name = item.name.replace(token, replacement)
        _copy_file_if_needed(item, dest_root / target_name)
        copied.append(target_name)
    return copied


def apply_specific_net_color(source_dir: str | Path, dest_dir: str | Path, source_index: str, stadium_id: str) -> list[str]:
    """Copy the netcolor_{source_index}_* variant into dest_dir as specificnetcolor_0_{stadium_id}_*.

    goalnet.lua's GetRMNetColour() checks this slot-specific path before falling back to the
    shared netcolor_0_* file that extra_setup() always overwrites. Since stadium_id (the 176/261
    injection slot) alternates every stadium load, this gives the engine a path it has not
    already cached this session — the plain netcolor_0_* overwrite alone only ever takes effect
    on the very first load after a game restart, because the engine never re-reads a path it has
    already resolved once.
    """
    src_root = Path(source_dir)
    dest_root = Path(dest_dir)
    dest_root.mkdir(parents=True, exist_ok=True)
    if not src_root.exists():
        return []
    check = f"netcolor_{source_index}_"
    copied: list[str] = []
    for item in src_root.rglob("*"):
        if not item.is_file():
            continue
        if check.lower() not in item.name.lower():
            continue
        suffix = item.name[len(check):]
        target_name = f"specificnetcolor_0_{stadium_id}_{suffix}"
        _copy_file_if_needed(item, dest_root / target_name)
        copied.append(target_name)
    return copied


def checkver(_fifa_exe: str) -> str:
    if not _fifa_exe or GetFileVersionInfo is None:
        return "unknown"
    try:
        info = GetFileVersionInfo(_fifa_exe, "\\")
        ms = info["FileVersionMS"]
        ls = info["FileVersionLS"]
        return ".".join(str(part) for part in (HIWORD(ms), LOWORD(ms), HIWORD(ls), LOWORD(ls)))
    except Exception:
        return "unknown"


def inc_count(_count1: int, current: str) -> str:
    return "1" if current == "0" else "0"


def set_inj_id(counter: str) -> tuple[str, str]:
    return ("176", "4") if counter == "0" else ("261", "9")


# Every one of these is a rendered/converted-on-demand cache under
# <base_dir>/runtime -- safe to delete outright: the code that fills the first
# three (StadiumRuntime.render_goalpost_texture_preview, KitMixRuntime.
# render_preview/convert_image_to_kitui) always re-renders unconditionally,
# and the last two only reuse a file that is still there -- kit_art_cache
# (kit_classic_art.IconFactory, the kit drawings of every Kits subtab) by a
# name made of the kit files' paths and mtimes, match_asset_previews
# (AssetRuntime.render_rx3_textures) behind a manifest that also checks every
# PNG -- so a missing one is simply rendered again. Both keep piling up files
# for kits/packs that changed or went away. Never includes server16.log,
# server16.previous.log, or settings.json, which also live under runtime/.
GENERATED_CACHE_SUBDIRS = (
    "goalpost_texture_previews", "kitmix_previews", "kitmix_imports", "kit_art_cache", "match_asset_previews",
)


def _generated_cache_targets(runtime_dir: Path) -> list[Path]:
    targets = [runtime_dir / name for name in GENERATED_CACHE_SUBDIRS]
    targets.extend(p for p in runtime_dir.glob("server16_stad_*") if p.is_dir())
    return targets


def clear_generated_cache(base_dir: str | Path) -> tuple[int, int]:
    """Deletes every generated-cache folder under <base_dir>/runtime
    (GENERATED_CACHE_SUBDIRS), plus any orphaned server16_stad_* archive-
    extraction temp folders -- stadium_runtime.py's own stadium-load path
    always removes its temp dir when it finishes (successfully or not), so
    one surviving here only ever means a prior run was killed mid-extraction
    before that cleanup could run. Returns (bytes_freed, folders_removed);
    a missing runtime/ folder or no matching subfolders is (0, 0), not an
    error."""
    runtime_dir = Path(base_dir) / "runtime"
    if not runtime_dir.is_dir():
        return 0, 0

    bytes_freed = 0
    folders_removed = 0
    for target in _generated_cache_targets(runtime_dir):
        if not target.is_dir():
            continue
        for path in target.rglob("*"):
            if path.is_file():
                try:
                    bytes_freed += path.stat().st_size
                except OSError:
                    pass
        shutil.rmtree(target, ignore_errors=True)
        if not target.exists():
            folders_removed += 1
    return bytes_freed, folders_removed


def clear_previous_session_cache(base_dir: str | Path, session_started_at: float) -> tuple[int, int]:
    """Startup variant of clear_generated_cache (Settings: "clean the previous
    session's cache on startup"), run on a background thread while the app is
    already up. Only deletes files last modified before `session_started_at`
    (time.time() at launch), so anything this session has rendered meanwhile
    stays; a file another process holds open (a second Server 16) is skipped;
    folders left empty are removed. Returns (bytes_freed, files_removed)."""
    runtime_dir = Path(base_dir) / "runtime"
    if not runtime_dir.is_dir():
        return 0, 0

    bytes_freed = 0
    files_removed = 0
    for target in _generated_cache_targets(runtime_dir):
        if not target.is_dir():
            continue
        # Deepest first, so a folder is only tried once its contents are done.
        for path in sorted(target.rglob("*"), key=lambda p: len(p.parts), reverse=True):
            try:
                if path.is_dir():
                    path.rmdir()   # only succeeds when it ended up empty
                    continue
                stat = path.stat()
                if stat.st_mtime < session_started_at:
                    path.unlink()
                    bytes_freed += stat.st_size
                    files_removed += 1
            except OSError:
                pass
        try:
            target.rmdir()
        except OSError:
            pass
    return bytes_freed, files_removed
