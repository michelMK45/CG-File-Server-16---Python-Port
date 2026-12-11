"""Pure-Python reader for FIFA 16 PC .rx3 files (geometry + textures), no numpy.

Layout (little-endian "RX3l", version 4), worked out from the files of a FIFA 16
install and cross-checked on goalposts and every stadium of the test install:

    header      "RX3l", u32 version, u32 file size, u32 section count
    table       per section: u32 type hash, u32 offset, u32 size, u32 0

Most sections start with their own u32 size (not the primitive one). Types used here:

    0xC28193F0  vertex format: 16-byte header, then an ASCII declaration such as
                "p0:00:00:0001:3f32 n0:0C:00:0001:3s10n t0:10:00:0001:2f16"
                (semantic+index : byte offset hex : stream : ? : type)
    0x00587AA1  vertex buffer: u32 size, u32 count, u32 stride, u32 flags, data
    0x005878F4  index buffer:  u32 size, u32 count, u32 index size (2|4), 0, data
    0xD48D7880  primitive type: 4 = triangle list (stadiums, goalposts, balls),
                6 = triangle strip with degenerate joins (props, pedestals:
                indices 0,1,2,3,3,4,4,5...)
    0x075BD958  material: u32 size, u32 n, 8 pad, shader name, then n times
                (binding name, u32 texture index) -- the index points into THIS
                file's name table for textures (0x7A0B60DA names), not into the
                _textures.rx3 order, so textures are resolved by name
    0x0DC3FFD4  scene layer name (Pitch, MainStadium, Sky, AdBoard, ...)
    0x7E2480EC  scene layer k: 16-byte header, 4x4 matrix, then 40-byte nodes
                (bbox min/max as 2 x vec4, u32 a, u32 b); node 0 is the root
                (a = child count, b = -1), the rest are (mesh index, material index)
    0x4C9B9EB2  name table: u32 size, u32 count, 8 pad, then per entry
                (u32 section type, u32 length, length bytes of NUL-padded name)
    0x7A0B60DA  texture: u32 size, u8 type (1 = 2D, 3 = cube), u8 format
                (0 DXT1, 1 DXT3, 2 DXT5, 3 ARGB8888, 7 BC5), u8 flags, u8 pad,
                u16 width, u16 height, u16 faces, u16 mips; then per face and mip
                (u32 pitch, u32 lines, u32 size, u32 pad, size bytes)

Goalposts carry no materials or scene layers: every mesh uses the *_cm texture.
Vanilla files extracted from the .big archives are "chunkzip"-compressed.
"""
from __future__ import annotations

import struct
import zlib
from dataclasses import dataclass, field
from pathlib import Path

SEC_VERTEX_FORMAT = 0xC28193F0
SEC_VERTEX_BUFFER = 0x00587AA1
SEC_INDEX_BUFFER = 0x005878F4
SEC_PRIMITIVE = 0xD48D7880
SEC_MATERIAL = 0x075BD958
SEC_LAYER_NAME = 0x0DC3FFD4
SEC_LAYER = 0x7E2480EC
SEC_NAMES = 0x4C9B9EB2
SEC_TEXTURE = 0x7A0B60DA
PRIM_TRIANGLE_LIST = 4
PRIM_TRIANGLE_STRIP = 6     # props/pedestals; strips are joined by repeated indices
SEC_BONES = 0xDF9AEC1E      # skinned meshes: 16-byte header, then n x 4x4 f32 inverse bind matrices

TEX_DXT1, TEX_DXT3, TEX_DXT5, TEX_ARGB8888, TEX_BC5 = 0, 1, 2, 3, 7
TEX_FORMAT_NAMES = {TEX_DXT1: "DXT1", TEX_DXT3: "DXT3", TEX_DXT5: "DXT5", TEX_ARGB8888: "ARGB8888", TEX_BC5: "BC5"}


class Rx3Error(ValueError):
    pass


def decompress_chunkzip(data: bytes) -> bytes:
    """EA "chunkzip" container (same code as server16_py.net_mesh.decompress_chunkzip).
    Big-endian header: "chunkzip", version, total size, chunk size, chunk count,
    alignment; then per chunk (compressed size, type) aligned so the payload starts
    on an `alignment` boundary; type 1 is raw deflate, anything else is stored."""
    if not data.startswith(b"chunkzip"):
        return data
    _version, total, _chunk_size, count, align = struct.unpack_from(">IIIII", data, 8)
    align = max(1, align)
    offset = 0x20
    out = bytearray()
    for _ in range(count):
        offset = -(-(offset + 8) // align) * align - 8
        size, kind = struct.unpack_from(">II", data, offset)
        offset += 8
        payload = data[offset:offset + size]
        offset += size
        out += zlib.decompress(payload, -15) if kind == 1 else payload
    if len(out) != total:
        raise Rx3Error(f"chunkzip: expected {total} bytes, got {len(out)}")
    return bytes(out)


@dataclass(frozen=True)
class VertexAttribute:
    semantic: str   # "p0", "n0", "t0", "t1", "c0", "g0", "b0", "i0", "w0"
    offset: int
    type: str       # "3f32", "4f16", "2f16", "3s10n", "4u8", "4u8n"


@dataclass
class Mesh:
    index: int
    name: str
    attributes: list[VertexAttribute]
    vertex_count: int
    stride: int
    vertex_offset: int   # absolute offset of the vertex data in Rx3File.data
    vertex_size: int
    index_count: int
    index_size: int      # 2 or 4
    index_offset: int    # absolute offset of the index data in Rx3File.data
    primitive: int       # PRIM_TRIANGLE_LIST (4) or PRIM_TRIANGLE_STRIP (6)

    def attribute(self, semantic: str) -> VertexAttribute | None:
        return next((a for a in self.attributes if a.semantic == semantic), None)

    @property
    def triangle_count(self) -> int:
        return max(0, self.index_count - 2) if self.primitive == PRIM_TRIANGLE_STRIP else self.index_count // 3


@dataclass
class Material:
    index: int
    shader: str
    bindings: dict[str, str] = field(default_factory=dict)   # binding name -> texture name


@dataclass
class Layer:
    name: str
    items: list[tuple[int, int]] = field(default_factory=list)   # (mesh index, material index | -1)
    bbox: tuple[tuple[float, float, float], tuple[float, float, float]] | None = None
    item_boxes: list = field(default_factory=list)   # bbox of each item, same order as items


@dataclass
class Texture:
    index: int
    name: str
    kind: int       # 1 = 2D, 3 = cube
    format: int
    width: int
    height: int
    faces: int
    mips: list[tuple[int, int, int, int]]   # (width, height, absolute data offset, size), face 0 only

    @property
    def format_name(self) -> str:
        return TEX_FORMAT_NAMES.get(self.format, f"fmt{self.format}")


class Rx3File:
    """One parsed .rx3. `data` holds the whole (decompressed) file; meshes and
    textures only keep offsets into it, so a 100+ MB stadium costs no copies."""

    def __init__(self, data: bytes, path: Path | None = None) -> None:
        self.path = path
        self.data = decompress_chunkzip(data)
        d = self.data
        if len(d) < 16:
            raise Rx3Error("file too small for an RX3 header")
        magic, version, _size, count = struct.unpack_from("<4sIII", d, 0)
        if magic == b"RX3b":
            raise Rx3Error("big-endian (console) RX3 files are not supported")
        if magic != b"RX3l":
            raise Rx3Error(f"not an RX3 file (header {magic!r})")
        self.version = version
        self.sections: list[tuple[int, int, int]] = []
        for i in range(count):
            kind, offset, size, _ = struct.unpack_from("<IIII", d, 16 + 16 * i)
            self.sections.append((kind, offset, size))
        self.names = self._read_names()
        self.meshes = self._read_meshes()
        self.texture_names = self.names.get(SEC_TEXTURE, [])
        self.materials = self._read_materials()
        self.layers = self._read_layers()
        self.textures = self._read_textures()

    @classmethod
    def load(cls, path: str | Path) -> "Rx3File":
        path = Path(path)
        return cls(path.read_bytes(), path)

    # -- helpers -------------------------------------------------------------
    def _of(self, kind: int) -> list[tuple[int, int, int]]:
        return [s for s in self.sections if s[0] == kind]

    def _cstr(self, offset: int, limit: int) -> tuple[str, int]:
        end = self.data.index(b"\0", offset, limit)
        return self.data[offset:end].decode("latin1"), end + 1

    def _read_names(self) -> dict[int, list[str]]:
        out: dict[int, list[str]] = {}
        for _kind, offset, size in self._of(SEC_NAMES):
            count = struct.unpack_from("<I", self.data, offset + 4)[0]
            pos = offset + 16
            for _ in range(count):
                kind, length = struct.unpack_from("<II", self.data, pos)
                raw = self.data[pos + 8:pos + 8 + length]
                out.setdefault(kind, []).append(raw.split(b"\0", 1)[0].decode("latin1"))
                pos += 8 + length
        return out

    def _read_meshes(self) -> list[Mesh]:
        d = self.data
        formats = self._of(SEC_VERTEX_FORMAT)
        vbs = self._of(SEC_VERTEX_BUFFER)
        ibs = self._of(SEC_INDEX_BUFFER)
        prims = self._of(SEC_PRIMITIVE)
        names = self.names.get(SEC_PRIMITIVE, [])
        if not (len(formats) == len(vbs) == len(ibs)):
            raise Rx3Error(f"mismatched mesh sections: {len(formats)} formats, {len(vbs)} vertex buffers, {len(ibs)} index buffers")
        meshes = []
        for i, (fmt, vb, ib) in enumerate(zip(formats, vbs, ibs)):
            decl, _ = self._cstr(fmt[1] + 16, fmt[1] + fmt[2])
            attrs = []
            for token in decl.split():
                parts = token.split(":")
                if len(parts) >= 5:
                    attrs.append(VertexAttribute(parts[0], int(parts[1], 16), parts[4]))
            _vsize, vcount, stride, _flags = struct.unpack_from("<IIII", d, vb[1])
            _isize, icount, isz, _ = struct.unpack_from("<IIII", d, ib[1])
            prim = struct.unpack_from("<I", d, prims[i][1])[0] if i < len(prims) else 4
            meshes.append(Mesh(
                index=i, name=names[i] if i < len(names) else f"mesh_{i}", attributes=attrs,
                vertex_count=vcount, stride=stride, vertex_offset=vb[1] + 16, vertex_size=vcount * stride,
                index_count=icount, index_size=isz, index_offset=ib[1] + 16, primitive=prim,
            ))
        return meshes

    def _read_materials(self) -> list[Material]:
        d = self.data
        out = []
        for i, (_kind, offset, size) in enumerate(self._of(SEC_MATERIAL)):
            end = offset + size
            count = struct.unpack_from("<I", d, offset + 4)[0]
            shader, pos = self._cstr(offset + 16, end)
            mat = Material(i, shader)
            for _ in range(count):
                binding, pos = self._cstr(pos, end)
                tex = struct.unpack_from("<I", d, pos)[0]
                pos += 4
                if tex < len(self.texture_names):
                    mat.bindings[binding] = self.texture_names[tex]
            out.append(mat)
        return out

    def _read_layers(self) -> list[Layer]:
        d = self.data
        names = []
        for _kind, offset, size in self._of(SEC_LAYER_NAME):
            name, _ = self._cstr(offset + 16, offset + size)
            names.append(name)
        layers = []
        for k, (_kind, offset, size) in enumerate(self._of(SEC_LAYER)):
            layer = Layer(names[k] if k < len(names) else f"layer_{k}")
            nodes = (size - 80) // 40
            for n in range(nodes):
                base = offset + 80 + n * 40
                mn = struct.unpack_from("<3f", d, base)
                mx = struct.unpack_from("<3f", d, base + 16)
                a, b = struct.unpack_from("<ii", d, base + 32)
                if n == 0:
                    layer.bbox = (mn, mx)
                elif 0 <= a < len(self.meshes):
                    layer.items.append((a, b))
                    layer.item_boxes.append((mn, mx))
            layers.append(layer)
        return layers

    def _read_textures(self) -> list[Texture]:
        d = self.data
        names = self.names.get(SEC_TEXTURE, [])
        out = []
        for i, (_kind, offset, size) in enumerate(self._of(SEC_TEXTURE)):
            kind, fmt, _flags, _pad, width, height, faces, mips = struct.unpack_from("<BBBBHHHH", d, offset + 4)
            pos = offset + 16
            levels = []
            for _face in range(max(1, faces)):
                for m in range(mips):
                    _pitch, _lines, lsize, _ = struct.unpack_from("<IIII", d, pos)
                    if _face == 0:
                        levels.append((max(1, width >> m), max(1, height >> m), pos + 16, lsize))
                    pos += 16 + lsize
            out.append(Texture(i, names[i] if i < len(names) else f"texture_{i}", kind, fmt, width, height, faces, levels))
        return out

    # -- queries ---------------------------------------------------------------
    def pitch_box(self):
        """Bounds of the playing surface: the Pitch layer's meshes whose material
        is exactly "pitch" (the one with the lines). Packs often add a wider
        "pitchnoline" surround to that layer, which would push a camera framed
        on the whole layer back into the stands or the roof."""
        layer = next((l for l in self.layers if l.name.lower() == "pitch" and l.bbox), None)
        if layer is None:
            return None
        boxes = [box for (m, mi), box in zip(layer.items, layer.item_boxes)
                 if 0 <= mi < len(self.materials) and self.materials[mi].shader.lower() == "pitch"]
        if not boxes:
            return layer.bbox
        return (tuple(min(b[0][i] for b in boxes) for i in range(3)),
                tuple(max(b[1][i] for b in boxes) for i in range(3)))

    def texture_by_name(self) -> dict[str, Texture]:
        return {t.name: t for t in self.textures}

    def draw_list(self) -> list[tuple[str, list[tuple[int, int]]]]:
        """(layer name, [(mesh, material)]) covering every mesh exactly once at least:
        meshes no scene layer references end up in an "(other)" group."""
        groups = [(layer.name, list(layer.items)) for layer in self.layers if layer.items]
        used = {m for _name, items in groups for m, _ in items}
        rest = [(m.index, m.index if m.index < len(self.materials) and not self.layers else -1)
                for m in self.meshes if m.index not in used]
        if rest:
            groups.append(("(other)" if groups else "meshes", rest))
        return groups

    # -- skinning (goalposts) -------------------------------------------------
    def bone_matrices(self, mesh_index: int = 0) -> list[tuple[float, ...]]:
        """Inverse bind matrices of a skinned mesh (one SEC_BONES section per
        mesh, in mesh order): row-major, row vectors, translation in row 4 --
        v_bone = v_model . M. Applied to the stored vertices they give
        bone-local coordinates near the origin, so the stored vertices ARE the
        bind pose and the game poses the bones at run time."""
        secs = self._of(SEC_BONES)
        if not secs:
            return []
        _kind, off, size = secs[min(mesh_index, len(secs) - 1)]
        count = struct.unpack_from("<I", self.data, off + 4)[0]
        count = min(count, (size - 16) // 64)
        return [struct.unpack_from("<16f", self.data, off + 16 + b * 64) for b in range(count)]

    @staticmethod
    def bone_position(m: tuple[float, ...]) -> tuple[float, float, float]:
        """Bind-pose origin of a bone from its inverse bind matrix (rotation
        part orthonormal): p = -t . R^T."""
        t = m[12:15]
        rows = (m[0:3], m[4:7], m[8:11])
        return tuple(-sum(t[i] * rows[j][i] for i in range(3)) for j in range(3))

    def _vertex_bones(self, mesh: Mesh):
        """yield (vertex, [(bone, weight 0..1)]) for a skinned mesh"""
        ai, aw = mesh.attribute("i0"), mesh.attribute("w0")
        if ai is None or ai.type != "4u8":
            return
        d = self.data
        for v in range(mesh.vertex_count):
            base = mesh.vertex_offset + v * mesh.stride
            idx = d[base + ai.offset: base + ai.offset + 4]
            if aw is not None and aw.type == "4u8n":
                w = d[base + aw.offset: base + aw.offset + 4]
                total = sum(w) or 1
                yield v, [(idx[k], w[k] / total) for k in range(4) if w[k]]
            else:
                yield v, [(idx[0], 1.0)]

    def goalpost_support_pose(self) -> dict[int, bytes]:
        """Vertex buffers of a goalpost with the net supports moved to the back.

        goalpost_*.rx3 stores its 4 skinned parts in bind pose, where the
        goalpost_netsupport poles stand ON the goal line next to the posts.
        In the game goalnet.lua binds the parts and the engine poses the bones
        at run time from the net (depth/shape), putting the poles behind the
        goal. Approximation for the preview: move each support bone, along the
        depth axis (x) only, to the back corner of the ground frame on its
        side (the bind origin of the nearest goalpost_slide bone, ~2 m back).
        Returns {mesh index: posed vertex bytes}; {} when the file has no such
        parts (nothing to pose)."""
        mats = self.bone_matrices(0)
        if not mats:
            return {}
        used: dict[str, set[int]] = {}
        for mesh in self.meshes:
            part = "netsupport" if "netsupport" in mesh.name.lower() else "slide" if "slide" in mesh.name.lower() else None
            if part:
                used.setdefault(part, set()).update(b for _v, bw in self._vertex_bones(mesh) for b, _w in bw)
        supports = sorted(b for b in used.get("netsupport", ()) if b < len(mats))
        slides = [b for b in used.get("slide", ()) if b < len(mats)]
        if not supports or not slides:
            return {}
        delta = {}
        for b in supports:
            sx, _sy, sz = self.bone_position(mats[b])
            target = min(slides, key=lambda t: abs(self.bone_position(mats[t])[2] - sz))
            delta[b] = self.bone_position(mats[target])[0] - sx
        out = {}
        for mesh in self.meshes:
            if "netsupport" not in mesh.name.lower():
                continue
            pos = mesh.attribute("p0")
            if pos is None or pos.type != "3f32":
                continue
            buf = bytearray(self.data[mesh.vertex_offset: mesh.vertex_offset + mesh.vertex_size])
            for v, bw in self._vertex_bones(mesh):
                dx = sum(w * delta.get(b, 0.0) for b, w in bw)
                if dx:
                    o = v * mesh.stride + pos.offset
                    x = struct.unpack_from("<f", buf, o)[0]
                    struct.pack_into("<f", buf, o, x + dx)
            out[mesh.index] = bytes(buf)
        return out

    def bounds(self) -> tuple[tuple[float, float, float], tuple[float, float, float]]:
        """Axis-aligned bounds from the vertex positions (3f32, or 4f16 as in
        props/pedestals; a stride walk, so it is the slow path used once per file)."""
        lo = [float("inf")] * 3
        hi = [float("-inf")] * 3
        d = self.data
        for mesh in self.meshes:
            pos = mesh.attribute("p0")
            fmt = {"3f32": "<3f", "4f16": "<3e", "3f16": "<3e"}.get(pos.type) if pos else None
            if fmt is None:
                continue
            step = max(1, mesh.vertex_count // 2000)   # sampling is enough for framing
            for v in range(0, mesh.vertex_count, step):
                x, y, z = struct.unpack_from(fmt, d, mesh.vertex_offset + v * mesh.stride + pos.offset)
                if x != x or abs(x) > 1e7:   # NaN / garbage guard
                    continue
                lo = [min(lo[0], x), min(lo[1], y), min(lo[2], z)]
                hi = [max(hi[0], x), max(hi[1], y), max(hi[2], z)]
        if lo[0] == float("inf"):
            return (-100.0, -100.0, -100.0), (100.0, 100.0, 100.0)
        return (lo[0], lo[1], lo[2]), (hi[0], hi[1], hi[2])


# stadium texture variants: _1_ is installed from a pack's texture_day.rx3,
# _3_ from texture_night.rx3 (stadium_runtime)
VARIANT_LABELS = {"1": "day (1)", "3": "night (3)"}


def texture_candidates(geometry: Path) -> list[tuple[str, Path]]:
    """Companion _textures.rx3 files of a geometry .rx3, as (label, path):

        goalpost_0.rx3                  -> goalpost_0_textures.rx3
        stadium_261.rx3                 -> stadium_261_{1,3}_textures.rx3
        specificstadium_157_0_46_0.rx3  -> specificstadium_157_{1,3}_46_0_textures.rx3
        model.rx3 (Server 16 pack)      -> texture_day.rx3, texture_night.rx3
        specificgoalpost_0_0.rx3        -> specificnetsupportpost_0_0_textures.rx3
    """
    folder, stem = geometry.parent, geometry.stem
    found: list[tuple[str, Path]] = []

    def add(label: str, name: str) -> None:
        p = folder / f"{name}.rx3"
        if p.is_file() and all(p != q for _l, q in found):
            found.append((label, p))

    if stem.lower() == "model":
        # a Server 16 stadium pack (StadiumGBD/<name>/): stadium_runtime installs
        # model.rx3 as stadium_{slot}.rx3, texture_day.rx3 as stadium_{slot}_1_textures.rx3
        # and texture_night.rx3 as stadium_{slot}_3_textures.rx3
        add("day", "texture_day")
        add("night", "texture_night")
        return found
    add("textures", f"{stem}_textures")
    for variant in ("1", "3", "0", "2"):
        add(VARIANT_LABELS.get(variant, f"variant {variant}"), f"{stem}_{variant}_textures")
    tokens = stem.split("_")
    for i, tok in enumerate(tokens[1:], start=1):
        if tok == "0" and i >= 2:
            for variant in ("1", "3", "2"):
                add(VARIANT_LABELS.get(variant, f"variant {variant}"), "_".join(tokens[:i] + [variant] + tokens[i + 1:]) + "_textures")
            break
    if "goalpost" in stem.lower():
        # goalpost packs (StadiumGBD/<name>/GoalpostGBD/, FSW goalpost colours) ship
        # the goalpost textures as specificnetsupportpost_*_textures.rx3
        add("textures", stem.lower().replace("goalpost", "netsupportpost") + "_textures")
        for p in sorted(folder.glob("*netsupportpost*_textures.rx3")):
            add("textures", p.stem)
    if not found and stem.startswith("specific"):
        # specificgoalpost_0_176 (a slot-specific model) usually ships without
        # its own textures: fall back to the generic goalpost_0's ones
        generic = stem[len("specific"):].split("_")
        for k in range(len(generic), 1, -1):
            for label, path in texture_candidates(folder / ("_".join(generic[:k]) + ".rx3")):
                add(f"{label} (generic)", path.stem)
            if found:
                break
    return found


def is_goalpost_model(geometry: Path) -> bool:
    n = geometry.name.lower()
    return "goalpost" in n and not n.endswith("_textures.rx3")


def goalpost_texture_files(geometry: Path, roots: list[Path] = ()) -> tuple[Path | None, Path | None]:
    """(posts, support) textures of a goalpost model, the way goalnet.lua binds
    them: goalpost_static / _slide / _post use "goalpost_textures"
    (GetRMGoalPostTex: specificgoalpost_*_textures.rx3, else the game's
    goalpost_{goalType}_textures.rx3) and goalpost_netsupport uses
    "goalpostsupport_textures" (GetRMSupportPost: specificnetsupportpost_*_textures.rx3,
    else the same goalpost_{goalType}_textures.rx3).

    Stadium packs ship only the support textures (GoalpostGBD/), so the posts
    come from the FIFA install the pack sits in: data/sceneassets/goalnet/ is
    searched upwards from the model and from `roots` (e.g. the pack's archive)."""
    folder, stem = geometry.parent, geometry.stem
    low = stem.lower()

    def first(*paths: Path) -> Path | None:
        return next((p for p in paths if p.is_file()), None)

    support = first(folder / (low.replace("goalpost", "netsupportpost") + "_textures.rx3"),
                    *sorted(folder.glob("*netsupportpost*_textures.rx3")))
    goal_type = stem.split("_")[1] if low.startswith("goalpost_") and stem.split("_")[1:2] and stem.split("_")[1].isdigit() else "0"
    vanilla_name = f"goalpost_{goal_type}_textures.rx3"
    posts = first(folder / f"{stem}_textures.rx3", folder / vanilla_name)
    if posts is None:
        for start in [geometry, *roots]:
            for parent in list(Path(start).parents)[:8]:
                hit = first(parent / "data" / "sceneassets" / "goalnet" / vanilla_name,
                            parent / "sceneassets" / "goalnet" / vanilla_name)
                if hit:
                    posts = hit
                    break
            if posts:
                break
    return posts or support, support or posts


def geometry_for_textures(textures: Path) -> Path | None:
    """Inverse of texture_candidates, for a _textures.rx3 dropped on the viewer."""
    stem = textures.stem
    if stem.lower() in ("texture_day", "texture_night"):
        p = textures.parent / "model.rx3"
        return p if p.is_file() else None
    if "netsupportpost" in stem.lower():
        p = textures.parent / (stem[: -len("_textures")].lower().replace("netsupportpost", "goalpost") + ".rx3")
        if p.is_file():
            return p
        return next(iter(sorted(textures.parent.glob("*goalpost*.rx3"))), None)
    if not stem.endswith("_textures"):
        return None
    base = stem[: -len("_textures")]
    tokens = base.split("_")
    options = [base]
    if len(tokens) >= 2 and tokens[-1].isdigit():
        options.append("_".join(tokens[:-1]))                          # stadium_261_1 -> stadium_261
    for i, tok in enumerate(tokens[2:], start=2):
        if tok.isdigit():
            options.append("_".join(tokens[:i] + ["0"] + tokens[i + 1:]))  # specific..._1_46_0 -> _0_46_0
            break
    for name in options:
        p = textures.parent / f"{name}.rx3"
        if p.is_file():
            return p
    return None


def summary(rx3: Rx3File) -> str:
    lines = [f"{rx3.path.name if rx3.path else '<memory>'}: RX3 v{rx3.version}, {len(rx3.sections)} sections, "
             f"{len(rx3.meshes)} meshes, {len(rx3.materials)} materials, {len(rx3.layers)} layers, {len(rx3.textures)} textures"]
    tris = sum(m.triangle_count for m in rx3.meshes)
    verts = sum(m.vertex_count for m in rx3.meshes)
    if rx3.meshes:
        lines.append(f"  {verts:,} vertices, {tris:,} triangles")
        decls = {}
        for m in rx3.meshes:
            key = " ".join(f"{a.semantic}:{a.type}" for a in m.attributes)
            decls[key] = decls.get(key, 0) + 1
        for key, n in decls.items():
            lines.append(f"  {n:4d} x [{key}]")
    for name, items in rx3.draw_list():
        lines.append(f"  layer {name}: {len(items)} meshes")
    if rx3.textures:
        fm: dict[str, int] = {}
        for t in rx3.textures:
            fm[t.format_name] = fm.get(t.format_name, 0) + 1
        lines.append("  textures: " + ", ".join(f"{k} x{v}" for k, v in fm.items()))
    return "\n".join(lines)


if __name__ == "__main__":
    import sys
    for arg in sys.argv[1:]:
        print(summary(Rx3File.load(arg)))
