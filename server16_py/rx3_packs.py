"""Open what Server 16 users actually have: a loose .rx3, a stadium pack folder
(StadiumGBD/<name>/ with model.rx3 + texture_day.rx3 + texture_night.rx3, maybe a
GoalpostGBD/ subfolder), or that pack still inside its .zip / .rar.

Archives are not extracted whole (a pack can hold 1.5 GB of textures, a bumper
.big and a movie): only the models and their textures are pulled into a temp
folder, each member checked against the archive's size and CRC32, and the
folder is deleted when another file is opened or the viewer closes. RAR headers
and the extraction tools (WinRAR's UnRAR, 7-Zip, Windows' tar) come from Server
16's rar_extract module. The server passes its runtime/ folder as temp_root so
nothing is left in the user's %TEMP%.
"""
from __future__ import annotations

import shutil
import subprocess
import tempfile
import zipfile
import zlib
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath

ARCHIVE_SUFFIXES = (".zip", ".rar")
EXTRACT_TIMEOUT_S = 900


class PackError(RuntimeError):
    pass


class NoModelError(PackError):
    """The pack opened fine but holds no model .rx3 the viewer knows (e.g. a pack
    under FIFA's own file names instead of Server 16's model.rx3/texture_day.rx3)."""


@dataclass
class Pack:
    """What to show for one opened path: the models found (label, geometry
    path), and the temp folder to delete afterwards, if any."""
    source: Path
    models: list[tuple[str, Path]] = field(default_factory=list)
    temp_dir: Path | None = None
    note: str = ""

    def cleanup(self) -> None:
        if self.temp_dir is not None:
            shutil.rmtree(self.temp_dir, ignore_errors=True)
            self.temp_dir = None


def _model_label(path: Path, root: Path) -> str:
    if path.name.lower() == "model.rx3":
        return "stadium"
    return f"{path.parent.name}/{path.name}" if path.parent != root else path.name


def _is_model_name(name: str) -> bool:
    """Geometry files worth offering from a pack: model.rx3 and goalposts /
    stadium models, never *_textures.rx3, nets (texture-only) or glare sprites."""
    n = name.lower()
    if not n.endswith(".rx3") or n.endswith("_textures.rx3") or n.startswith(("texture_", "glare")):
        return False
    return n == "model.rx3" or "goalpost" in n or n.startswith(("stadium_", "specificstadium_"))


def _wanted_member(name: str) -> bool:
    """Members to pull out of an archive: the models plus every texture file."""
    n = PurePosixPath(name.replace("\\", "/")).name.lower()
    return _is_model_name(n) or "goalnet" in n and n.endswith(".rx3") or n in ("texture_day.rx3", "texture_night.rx3") or (
        n.endswith("_textures.rx3") and ("netsupportpost" in n or "goalpost" in n))


def find_models(folder: Path) -> list[tuple[str, Path]]:
    """Models in a pack folder, the stadium first (shallowest model.rx3)."""
    hits = [p for p in folder.rglob("*.rx3") if _is_model_name(p.name)]
    hits.sort(key=lambda p: (p.name.lower() != "model.rx3", len(p.relative_to(folder).parts), str(p).lower()))
    return [(_model_label(p, folder), p) for p in hits]


def preview_member(name: str) -> bool:
    """Members a stadium preview render needs: the stadium model and its day
    textures, and its own goalposts (no night set, crowd, movies...)."""
    n = PurePosixPath(name.replace("\\", "/")).name.lower()
    return n in ("model.rx3", "texture_day.rx3") or (n.endswith(".rx3") and ("goalpost" in n or "netsupportpost" in n or "goalnet" in n))


def open_path(path: Path, progress=None, temp_root: Path | None = None,
              wanted=None, prefix: str = "rx3viewer_") -> Pack:
    """`wanted(member name) -> bool` narrows what an archive extracts (default:
    models + their textures); `prefix` names the temp folder so a batch run's
    leftovers (after a cancel) can be told apart from an open viewer's."""
    path = Path(path)
    if path.is_dir():
        models = find_models(path)
        if not models:
            raise NoModelError(f"no model .rx3 in folder {path.name}")
        return Pack(path, models)
    suffix = path.suffix.lower()
    if suffix in ARCHIVE_SUFFIXES:
        if temp_root is not None:
            Path(temp_root).mkdir(parents=True, exist_ok=True)
        temp = Path(tempfile.mkdtemp(prefix=prefix, dir=temp_root))
        try:
            if suffix == ".zip":
                count = _extract_zip(path, temp, progress, wanted or _wanted_member)
            else:
                count = _extract_rar(path, temp, progress, wanted or _wanted_member)
            models = find_models(temp)
            if not models:
                raise NoModelError(f"no model .rx3 inside {path.name}")
        except BaseException:
            shutil.rmtree(temp, ignore_errors=True)
            raise
        return Pack(path, models, temp, f"{count} file(s) extracted from {path.name}")
    return Pack(path, [(path.name, path)])


# --------------------------------------------------------------------------- zip

def _extract_zip(archive: Path, dest: Path, progress, wanted) -> int:
    with zipfile.ZipFile(archive) as zf:
        members = [m for m in zf.infolist() if not m.is_dir() and wanted(m.filename)]
        for i, member in enumerate(members, start=1):
            if progress:
                progress(f"extracting {PurePosixPath(member.filename).name} ({i}/{len(members)})")
            target = _safe_target(dest, member.filename)
            target.parent.mkdir(parents=True, exist_ok=True)
            with zf.open(member) as src, open(target, "wb") as out:   # zipfile checks the CRC while reading
                shutil.copyfileobj(src, out, 1 << 20)
    return len(members)


def _safe_target(dest: Path, name: str) -> Path:
    parts = [p for p in PurePosixPath(name.replace("\\", "/")).parts if p not in ("", ".", "..") and ":" not in p]
    if not parts:
        raise PackError(f"bad member name {name!r}")
    return dest.joinpath(*parts)


# --------------------------------------------------------------------------- rar

def _rar_module():
    from . import rar_extract
    return rar_extract


def _crc32(path: Path) -> int:
    crc = 0
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            crc = zlib.crc32(chunk, crc)
    return crc & 0xFFFFFFFF


def _extract_rar(archive: Path, dest: Path, progress, wanted) -> int:
    rar = _rar_module()
    try:
        members = [m for m in rar.list_rar_members(archive) if not m.is_dir and not m.is_link and wanted(m.name)]
    except rar.RarFormatError as exc:
        raise PackError(f"{archive.name}: {exc}") from exc
    if not members:
        raise NoModelError(f"no model .rx3 inside {archive.name}")
    tools = rar.find_rar_tools()
    if not tools:
        raise PackError("no RAR extractor found (WinRAR, 7-Zip or Windows tar)")
    names = [m.name.replace("\\", "/") for m in members]
    errors = []
    for kind, exe in tools:
        if progress:
            progress(f"extracting {len(members)} file(s) from {archive.name} with {kind} ...")
        shutil.rmtree(dest, ignore_errors=True)
        dest.mkdir(parents=True, exist_ok=True)
        if kind == "UnRAR":
            cmd = [exe, "x", "-y", "-o+", "-idq", str(archive), *[n.replace("/", "\\") for n in names], str(dest) + "\\"]
        elif kind == "7-Zip":
            cmd = [exe, "x", "-y", f"-o{dest}", str(archive), *[n.replace("/", "\\") for n in names]]
        else:   # bsdtar
            cmd = [exe, "-xf", str(archive), "-C", str(dest), *names]
        try:
            proc = subprocess.run(cmd, capture_output=True, timeout=EXTRACT_TIMEOUT_S,
                                  creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        except (OSError, subprocess.TimeoutExpired) as exc:
            errors.append(f"{kind}: {exc}")
            continue
        bad = []
        for member, name in zip(members, names):
            target = dest.joinpath(*PurePosixPath(name).parts)
            if not target.is_file():
                bad.append(f"{name} missing")
            elif member.size is not None and target.stat().st_size != member.size:
                bad.append(f"{name} size")
            elif member.crc is not None and _crc32(target) != member.crc:
                bad.append(f"{name} CRC")
        if not bad:
            return len(members)
        errors.append(f"{kind} (exit {proc.returncode}): " + ", ".join(bad[:3]))
    raise PackError(f"could not extract {archive.name}: " + "; ".join(errors))
