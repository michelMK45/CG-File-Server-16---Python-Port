"""The parts of a stadium preview that are not in the stadium's own file: the grass,
the goals and their net. Which files they come from, and the net's shape (no
OpenGL here: rx3_viewer uploads and draws them).

The game builds the pitch from data/sceneassets/pitch (grass.lua): grass colour,
mow pattern (a normal map), wear and the line markings. The goals are a separate
model placed on each goal line (goalnet.lua). data/ holds whatever Server 16 last
installed there (the mow pattern and net colour always land on index 0), so the
untouched originals in FSW/ are read first.
"""
from __future__ import annotations

import re
import struct
from dataclasses import dataclass, replace
from pathlib import Path

from .file_tools import resolve_goalpost_texture_rx3_path
from .net_mesh import resolve_net_mesh_images, resolve_net_mesh_rx3
from .rx3_model import goalpost_texture_files

GOAL_LINE_X = 5250.0     # centimetres from the centre spot; every pack's pitch mesh has vertices there
_PATTERN_RE = re.compile(r"pitchmowpattern_(\d+)_textures\.rx3$", re.IGNORECASE)


@dataclass(frozen=True)
class Picks:
    """What is assigned to the stadium. Pack names; "" or "None" = nothing assigned."""
    pitch: str = "0"
    net_color: str = "0"
    goal_model: str = ""
    goal_color: str = ""
    net_mesh: str = ""


@dataclass(frozen=True)
class GoalFiles:
    model: Path
    posts: Path | None = None
    support: Path | None = None
    net_mesh: Path | None = None    # a goalnet .rx3 or a pattern image
    net_color: Path | None = None
    game_net_mesh: Path | None = None   # drawn when net_mesh cannot be read (some packs ship big-endian ones)


def _name(value: str | None) -> str:
    value = (value or "").strip()
    return "" if value == "None" else value


def _first(*paths: Path | None) -> Path | None:
    return next((p for p in paths if p is not None and p.is_file()), None)


def find_game_dir(*starts: Path | None) -> Path | None:
    """The FIFA folder one of `starts` lives in."""
    for start in starts:
        if start is None:
            continue
        start = Path(start).absolute()
        for folder in (start, *start.parents):
            if (folder / "data" / "sceneassets").is_dir():
                return folder
    return None


def saved_picks(game_dir: Path | None, stadium: str) -> Picks:
    """Goal model / colour / net mesh saved for `stadium` in FSW/settings.ini, unless
    that module is off. Pitch pattern and net colour are saved per team, not per
    stadium, so they stay at 0."""
    ini_path = Path(game_dir) / "FSW" / "settings.ini" if game_dir else None
    if ini_path is None or not stadium or not ini_path.is_file():
        return Picks()
    from .ini_file import SessionIniFile
    ini = SessionIniFile(ini_path)
    picks = Picks()
    if ini.read("Goalposts", "Modules") == "1":
        picks = replace(picks, goal_model=_name(ini.read(stadium, "stadiumgoalpost")),
                        goal_color=_name(ini.read(stadium, "stadiumgoalposttexture")))
    if ini.read("NetMesh", "Modules") == "1":
        picks = replace(picks, net_mesh=_name(ini.read(stadium, "stadiumnetmesh")))
    return picks


# --------------------------------------------------------------------------- pitch

def pitch_patterns(game_dir: Path | None) -> list[int]:
    if game_dir is None:
        return []
    for folder in (Path(game_dir) / "FSW" / "PitchMowPattern", Path(game_dir) / "data" / "sceneassets" / "pitch"):
        if folder.is_dir():
            found = sorted({int(m.group(1)) for p in folder.iterdir() if (m := _PATTERN_RE.match(p.name))})
            if found:
                return found
    return []


def pitch_files(game_dir: Path | None, pattern: int | str) -> dict[str, Path]:
    """{"color" | "mow" | "common" | "wear": file}; what is missing is left out.
    "common" holds the lines and a noise map. FIFA picks the wear level during the
    match; 1 (light) is used here."""
    if game_dir is None:
        return {}
    pitch = Path(game_dir) / "data" / "sceneassets" / "pitch"
    mow = f"pitchmowpattern_{pattern}_textures.rx3"
    files = {
        "color": _first(pitch / "specificpitchcolor_0_0_textures.rx3", pitch / "pitchcolor_0_textures.rx3"),
        "common": _first(pitch / "specificpitchct_0_0.rx3", pitch / "pitch_common_textures.rx3"),
        "mow": _first(Path(game_dir) / "FSW" / "PitchMowPattern" / mow, pitch / mow),
        "wear": _first(pitch / "pitchwearpattern_1_textures.rx3"),
    }
    return {role: path for role, path in files.items() if path is not None}


# --------------------------------------------------------------------------- goals

def _geometry(folder: Path) -> Path | None:
    if not folder.is_dir():
        return None
    return next((p for p in sorted(folder.glob("*.rx3"), key=lambda q: q.name.lower())
                 if not p.name.lower().endswith("_textures.rx3")), None)


def _net_mesh_file(pack: Path) -> Path | None:
    return resolve_net_mesh_rx3(pack) or resolve_net_mesh_images(pack)[0]


def goal_files(game_dir: Path | None, picks: Picks, pack_models: list[Path] = ()) -> GoalFiles | None:
    """The goal the stadium gets in game (StadiumRuntime.resolve_goalpost_sources):
    either override set -> only the overrides, over the game's own goal; none -> the
    pack's GoalpostGBD (`pack_models`), else the game's. None without any model."""
    fsw = Path(game_dir) / "FSW" if game_dir else None
    goalnet = Path(game_dir) / "data" / "sceneassets" / "goalnet" if game_dir else None

    def vanilla(name: str) -> Path | None:
        return _first(fsw / "GoalNet" / name, goalnet / name) if game_dir else None

    model_name, color_name = _name(picks.goal_model), _name(picks.goal_color)
    model = support = own_net = None
    if fsw is not None and (model_name or color_name):
        model = _geometry(fsw / "Goalpost" / "GoalpostModel" / model_name) if model_name else None
        support = resolve_goalpost_texture_rx3_path(fsw / "Goalpost" / "GoalpostColor", color_name)
    if model is None and support is None:
        # goalnet.lua looks for specificgoalpost_* before goalpost_*
        own = sorted((Path(p) for p in pack_models if "goalpost" in Path(p).name.lower()),
                     key=lambda p: (not p.name.lower().startswith("specific"), p.name.lower()))
        model = own[0] if own else None
        if model is not None:
            support = goalpost_texture_files(model)[1]
            own_net = next(iter(sorted(model.parent.glob("*goalnet*.rx3"))), None)
    model = model or vanilla("goalpost_0.rx3")
    if model is None:
        return None
    game_posts = vanilla("goalpost_0_textures.rx3")
    posts = _first(model.with_name(f"{model.stem}_textures.rx3")) or game_posts
    net_name = _name(picks.net_mesh)
    net_mesh = _net_mesh_file(fsw / "NetMesh" / net_name) if fsw is not None and net_name else None
    color = f"netcolor_{_name(picks.net_color) or '0'}_textures.rx3"
    return GoalFiles(model, posts or support, support or posts, net_mesh or own_net or vanilla("goalnet_0.rx3"),
                     _first(fsw / "Nets" / color, goalnet / color) if game_dir else None, vanilla("goalnet_0.rx3"))


def goal_frame(rx3) -> tuple[float, float, float]:
    """(depth, crossbar height, half width) of a goalpost model in cm, from its
    vertices; a regulation goal 2 m deep when the parts are not the usual ones."""
    depth, height, half = 0.0, 0.0, 0.0
    for mesh in rx3.meshes:
        pos = mesh.attribute("p0")
        part = mesh.name.lower()
        if pos is None or pos.type != "3f32" or "netsupport" in part:
            continue
        for v in range(mesh.vertex_count):
            x, y, z = struct.unpack_from("<3f", rx3.data, mesh.vertex_offset + v * mesh.stride + pos.offset)
            if "slide" in part:
                depth = max(depth, -x)
            elif "post" in part.replace("goalpost", ""):
                height, half = max(height, y), max(half, abs(z))
    return (depth if 80 <= depth <= 400 else 200.0,
            height if 200 <= height <= 300 else 244.0,
            half if 300 <= half <= 450 else 372.0)


NET_VERTEX = struct.Struct("<3f2f2f")   # position, mesh UV, colour UV
_NET_TILE = 28.0                        # cm of net covered by one repeat of the mesh texture (2 x 2 holes)


def net_vertices(depth: float, height: float, half_width: float, steps: int = 12) -> bytes:
    """An approximate box net as a triangle list: roof and back with a little sag,
    and both sides. FIFA simulates the real one, so there is no model to load.
    Colour texture: v 0 at the crossbar, 0.5 on the ground behind (its dirty band)."""
    back, front = -depth * 0.97, -4.0
    top, half = height - 8.0, half_width - 5.0
    out = bytearray()

    def point(run: float, z: float):
        """`run` 0..1 along crossbar -> back edge -> ground, at depth z."""
        t_roof = (front - back) / ((front - back) + top)
        middle = 1.0 - (z / half) ** 2
        if run <= t_roof:
            t = run / t_roof
            x, y = front + (back - front) * t, top - 14.0 * middle * 4 * t * (1 - t) - 8.0 * t
        else:
            t = (run - t_roof) / (1 - t_roof)
            x, y = back - 12.0 * middle * 4 * t * (1 - t), (top - 8.0) * (1 - t)
        length = run * ((front - back) + top)
        return (x, y, z, z / _NET_TILE, length / _NET_TILE, 0.5 + z / (2 * half), run * 0.5)

    def quad(a, b, c, d) -> None:
        for vertex in (a, b, c, a, c, d):
            out.extend(NET_VERTEX.pack(*vertex))

    for i in range(steps):
        for j in range(steps):
            r0, r1 = i / steps, (i + 1) / steps
            z0, z1 = -half + 2 * half * j / steps, -half + 2 * half * (j + 1) / steps
            quad(point(r0, z0), point(r0, z1), point(r1, z1), point(r1, z0))
    for z in (-half, half):
        def side(x: float, y: float):
            return (x, y, z, x / _NET_TILE, y / _NET_TILE, -x / (2 * half), 0.5 * (1 - y / top))
        quad(side(front, 0.0), side(front, top), side(back, top - 8.0), side(back, 0.0))
    return bytes(out)
