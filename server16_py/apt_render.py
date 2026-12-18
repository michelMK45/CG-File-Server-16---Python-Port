"""
A minimal still renderer for FIFA 16 overlay .big archives (EA "Apt" movies).

Used as the fallback preview of scoreboard and TV logo packs whose artwork is
not one plain texture (scoreboard_preview, tvlogo_preview): it draws the
movie's FIRST FRAME -- shapes with their textures, placed and nested as the
movie says -- and nothing else. No ActionScript runs, so panels the game hides
or moves at runtime show in their initial state, and text fields (team names,
score, clock) are not drawn. Layouts reverse-engineered from the scoreboard /
TV logo packs in a test install (2026-12-17):

Archive (BIG4/BIGF, see read_big_entries): entry "0" is the Apt movie, "1" its
constants, entry str(n + 1) the data of character n: a DDS for an Image, a
geometry block for a Shape. A shape's fill names its texture by Image id t
(entry str(t + 1)); t == 0 is an untextured fill.

Apt movie (64-bit: every field 8 bytes, little-endian, offsets absolute in the
entry): starts "Apt Data:"; each character is u64 type + u64 signature
0x09876543. Movie (type 9): +32 frame count, +40 frames, +56 character count,
+64 character table (u64 pointers, index = character id), +72 u32 width,
u32 height (1920x1080). Sprite (type 5): +32 frame count, +40 frames. A frame
is u64 item count + u64 pointer to an array of u64 item pointers. PlaceObject
item (type 3): +8 u32 flags, +12 i32 depth, +16 i32 character, +20 six floats
(a, b, c, d, tx, ty: x' = a*x + c*y + tx, y' = b*x + d*y + ty), +44 u32 colour
multiply (ARGB), +48 u32 colour add (RGB). Flags as SWF PlaceObject2: 0x02 has
character, 0x04 has matrix, 0x08 has colour transform, 0x40 clip layer (a
mask, not drawn here).

Geometry block: u32 total size, then fill records. Each record holds, relative
to its u32 triangle count n (followed by u32 0x40 or 0x48): -0x28 u32 colour
(ARGB), -0x24 u32 texture id, -0x18 six floats mapping shape coordinates to
texture pixels (same layout as the placement matrix), then +8 3n vertices of
32 bytes (two floats x, y, then padding). Records are found by scanning for
that signature (a header-walk would need more of the format than is known).
"""
from __future__ import annotations

import io
import math
import struct
import zlib
from pathlib import Path

from PIL import Image, ImageDraw

from .big4_extractor import unchunk

BIG_MAGICS = (b"BIG4", b"BIGF")
APT_MAGIC = b"Apt Data:"
SIGNATURE = 0x09876543
TYPE_SHAPE, TYPE_SPRITE, TYPE_MOVIE = 1, 5, 9
ITEM_PLACE = 3
FLAG_CHARACTER, FLAG_MATRIX, FLAG_CXFORM, FLAG_CLIP = 0x02, 0x04, 0x08, 0x40
_MAX_BIG_BYTES = 32 << 20
_MAX_DEPTH = 24             # sprite nesting; real movies go 5-6 deep
_MAX_PLACEMENTS = 4000
_MAX_TRIANGLES = 20000      # per fill record
_MAX_CANVAS = 4096
_COORD_LIMIT = 100000.0

Matrix = tuple[float, float, float, float, float, float]
IDENTITY: Matrix = (1.0, 0.0, 0.0, 1.0, 0.0, 0.0)
# colour transform: multiply r, g, b, a (0..1) then add r, g, b (0..255)
ColorXform = tuple[float, float, float, float, int, int, int]
NO_CXFORM: ColorXform = (1.0, 1.0, 1.0, 1.0, 0, 0, 0)


class AptError(ValueError):
    """The movie is not in the layout described in the module docstring."""


# ----------------------------------------------------------------------------- archive

def read_big_entries(big_path: str | Path) -> list[tuple[str, bytes]]:
    """(name, payload) for every entry of a BIG4/BIGF archive (the whole file
    chunkzip-unpacked first if needed, each payload too); [] when the file is
    not such an archive or is damaged. Reads the file whole (an overlay .big
    is a few hundred KB)."""
    try:
        with open(big_path, "rb") as f:
            data = f.read(_MAX_BIG_BYTES + 1)
        if len(data) > _MAX_BIG_BYTES:
            return []
        data = unchunk(data)
        if len(data) < 16 or data[:4] not in BIG_MAGICS:
            return []
        count = struct.unpack(">I", data[8:12])[0]
        pos = 16
        entries: list[tuple[str, bytes]] = []
        for _ in range(count):
            if pos + 8 > len(data):
                break
            offset, size = struct.unpack(">II", data[pos:pos + 8])
            end = data.find(b"\0", pos + 8)
            if end < 0:
                break
            name = data[pos + 8:end].decode("ascii", errors="replace")
            pos = end + 1
            payload = data[offset:offset + size]
            if size > 0 and len(payload) == size:
                entries.append((name, unchunk(payload)))
        return entries
    except (OSError, ValueError, struct.error, zlib.error):
        return []


# ----------------------------------------------------------------------------- matrices

def _mul(m: Matrix, n: Matrix) -> Matrix:
    """m after n (n is applied first)."""
    a, b, c, d, tx, ty = m
    a2, b2, c2, d2, tx2, ty2 = n
    return (a * a2 + c * b2, b * a2 + d * b2, a * c2 + c * d2, b * c2 + d * d2,
            a * tx2 + c * ty2 + tx, b * tx2 + d * ty2 + ty)


def _apply(m: Matrix, x: float, y: float) -> tuple[float, float]:
    a, b, c, d, tx, ty = m
    return a * x + c * y + tx, b * x + d * y + ty


def _invert(m: Matrix) -> Matrix | None:
    a, b, c, d, tx, ty = m
    det = a * d - b * c
    if abs(det) < 1e-12:
        return None
    return (d / det, -b / det, -c / det, a / det, (c * ty - d * tx) / det, (b * tx - a * ty) / det)


def _cx_mul(parent: ColorXform, child: ColorXform) -> ColorXform:
    pr, pg, pb, pa, ar, ag, ab = parent
    cr, cg, cb, ca, cr_add, cg_add, cb_add = child
    return (pr * cr, pg * cg, pb * cb, pa * ca,
            round(cr_add * pr + ar), round(cg_add * pg + ag), round(cb_add * pb + ab))


# ----------------------------------------------------------------------------- geometry

class Fill:
    __slots__ = ("color", "texture", "matrix", "triangles")

    def __init__(self, color: int, texture: int, matrix: Matrix, triangles: list) -> None:
        self.color = color
        self.texture = texture
        self.matrix = matrix
        self.triangles = triangles


def is_geometry(data: bytes) -> bool:
    return (len(data) >= 0x40 and data[:4] not in (b"DDS ", b"Apt ", b"Apt1")
            and struct.unpack_from("<I", data, 0)[0] == len(data))


def parse_geometry(data: bytes) -> list[Fill]:
    """Every fill record of a geometry block (module docstring); [] if none."""
    fills: list[Fill] = []
    pos = 0x28
    end = len(data)
    while pos + 8 <= end:
        count, vertex_offset = struct.unpack_from("<II", data, pos)
        if 0 < count <= _MAX_TRIANGLES and vertex_offset in (0x40, 0x48):
            start = pos + 8
            stop = start + count * 3 * 32
            if stop <= end:
                points = [struct.unpack_from("<2f", data, start + 32 * i) for i in range(count * 3)]
                if all(math.isfinite(v) and abs(v) < _COORD_LIMIT for p in points for v in p):
                    color, texture = struct.unpack_from("<II", data, pos - 0x28)
                    matrix = struct.unpack_from("<6f", data, pos - 0x18)
                    if all(math.isfinite(v) for v in matrix):
                        triangles = [points[i:i + 3] for i in range(0, len(points), 3)]
                        fills.append(Fill(color, texture, matrix, triangles))
                        pos = stop
                        continue
        pos += 4
    return fills


# ----------------------------------------------------------------------------- movie

class AptMovie:
    def __init__(self, data: bytes) -> None:
        if not data.startswith(APT_MAGIC):
            raise AptError("not an Apt movie")
        self.data = data
        self.movie = self._find_movie()
        count = self._q(self.movie + 56)
        table = self._q(self.movie + 64)
        if count <= 0 or count > 100000 or table + 8 * count > len(data):
            raise AptError("bad character table")
        self.characters = [self._q(table + 8 * i) for i in range(count)]
        self.width, self.height = struct.unpack_from("<II", data, self.movie + 72)
        if not (0 < self.width <= _MAX_CANVAS and 0 < self.height <= _MAX_CANVAS):
            raise AptError("bad movie size")

    def _q(self, offset: int) -> int:
        if offset < 0 or offset + 8 > len(self.data):
            raise AptError("offset out of range")
        return struct.unpack_from("<Q", self.data, offset)[0]

    def _find_movie(self) -> int:
        for offset in range(0, len(self.data) - 16, 8):
            if (struct.unpack_from("<Q", self.data, offset)[0] == TYPE_MOVIE
                    and struct.unpack_from("<Q", self.data, offset + 8)[0] == SIGNATURE):
                return offset
        raise AptError("no movie character")

    def character_type(self, char_id: int) -> int | None:
        if not 0 <= char_id < len(self.characters):
            return None
        ptr = self.characters[char_id]
        if not ptr or self._q(ptr + 8) != SIGNATURE:
            return None
        return self._q(ptr)

    def first_frame_shapes(self) -> list[tuple[int, Matrix, ColorXform]]:
        """(shape character id, matrix to movie space, colour transform) for
        every shape the first frame shows, back to front."""
        out: list[tuple[int, Matrix, ColorXform]] = []
        self._walk(self.movie, IDENTITY, NO_CXFORM, out, 0, set())
        return out

    def _walk(self, ptr: int, matrix: Matrix, cxform: ColorXform, out: list, level: int, stack: set) -> None:
        if level > _MAX_DEPTH or ptr in stack or len(out) > _MAX_PLACEMENTS:
            return
        if self._q(ptr + 32) == 0:
            return
        frames = self._q(ptr + 40)
        if not frames:
            return
        count, items = self._q(frames), self._q(frames + 8)
        if count > _MAX_PLACEMENTS:
            return
        placed = []
        for i in range(count):
            item = self._q(items + 8 * i)
            if not item or self._q(item) != ITEM_PLACE:
                continue
            flags, depth, char_id = struct.unpack_from("<Iii", self.data, item + 8)
            if not flags & FLAG_CHARACTER or flags & FLAG_CLIP:
                continue
            local = struct.unpack_from("<6f", self.data, item + 20) if flags & FLAG_MATRIX else IDENTITY
            if not all(math.isfinite(v) for v in local):
                continue
            child_cx = cxform
            if flags & FLAG_CXFORM:
                mult, add = struct.unpack_from("<II", self.data, item + 44)
                child_cx = _cx_mul(cxform, (((mult >> 16) & 255) / 255, ((mult >> 8) & 255) / 255,
                                            (mult & 255) / 255, ((mult >> 24) & 255) / 255,
                                            (add >> 16) & 255, (add >> 8) & 255, add & 255))
            placed.append((depth, i, char_id, local, child_cx))
        stack = stack | {ptr}
        for _depth, _i, char_id, local, child_cx in sorted(placed, key=lambda p: (p[0], p[1])):
            if child_cx[3] <= 0.01:
                continue
            kind = self.character_type(char_id)
            world = _mul(matrix, local)
            if kind == TYPE_SPRITE:
                self._walk(self.characters[char_id], world, child_cx, out, level + 1, stack)
            elif kind == TYPE_SHAPE:
                out.append((char_id, world, child_cx))


# ----------------------------------------------------------------------------- render

def _tint(layer: Image.Image, color: int, cxform: ColorXform) -> Image.Image:
    a = ((color >> 24) & 255) / 255
    r, g, b = ((color >> 16) & 255) / 255, ((color >> 8) & 255) / 255, (color & 255) / 255
    mr, mg, mb, ma, ar, ag, ab = cxform
    factors = (r * mr, g * mg, b * mb, a * ma)
    adds = (ar, ag, ab, 0)
    if factors == (1.0, 1.0, 1.0, 1.0) and adds == (0, 0, 0, 0):
        return layer
    bands = [band.point([max(0, min(255, round(v * k + o))) for v in range(256)])
             for band, k, o in zip(layer.split(), factors, adds)]
    return Image.merge("RGBA", bands)


def render_entries(entries: dict[str, bytes]) -> Image.Image | None:
    """The first frame of the archive's movie (entry "0") on a transparent
    canvas the movie's size; None when there is no movie or nothing visible.
    Raises nothing for malformed data -- it just draws less."""
    try:
        movie = AptMovie(entries.get("0", b""))
        shapes = movie.first_frame_shapes()
    except (AptError, struct.error):
        return None
    textures: dict[str, Image.Image] = {}
    geometry: dict[str, list[Fill]] = {}
    canvas = Image.new("RGBA", (movie.width, movie.height), (0, 0, 0, 0))
    drawn = False
    for char_id, matrix, cxform in shapes:
        key = str(char_id + 1)
        if key not in geometry:
            data = entries.get(key, b"")
            geometry[key] = parse_geometry(data) if is_geometry(data) else []
        for fill in geometry[key]:
            if _draw_fill(canvas, fill, matrix, cxform, entries, textures):
                drawn = True
    if not drawn or canvas.getchannel("A").getbbox() is None:
        return None
    return canvas


def _texture(entries: dict[str, bytes], cache: dict, texture_id: int) -> Image.Image | None:
    key = str(texture_id + 1)
    if key not in cache:
        image = None
        data = entries.get(key, b"")
        if data[:4] == b"DDS ":
            try:
                image = Image.open(io.BytesIO(data))
                image.load()
                image = image.convert("RGBA")
            except Exception:  # noqa: BLE001 -- an undecodable texture draws nothing
                image = None
        cache[key] = image
    return cache[key]


def _draw_fill(canvas: Image.Image, fill: Fill, matrix: Matrix, cxform: ColorXform,
               entries: dict[str, bytes], textures: dict) -> bool:
    points = [[_apply(matrix, x, y) for x, y in tri] for tri in fill.triangles]
    xs = [p[0] for tri in points for p in tri]
    ys = [p[1] for tri in points for p in tri]
    left, top = max(0, math.floor(min(xs))), max(0, math.floor(min(ys)))
    right, bottom = min(canvas.width, math.ceil(max(xs))), min(canvas.height, math.ceil(max(ys)))
    if right <= left or bottom <= top:
        return False            # off screen (pieces parked outside for an animation)
    size = (right - left, bottom - top)
    mask = Image.new("L", size, 0)
    pen = ImageDraw.Draw(mask)
    for tri in points:
        pen.polygon([(x - left, y - top) for x, y in tri], fill=255)
    if mask.getbbox() is None:
        return False
    if fill.texture:
        texture = _texture(entries, textures, fill.texture)
        if texture is None:
            return False
        inverse = _invert(matrix)
        if inverse is None:
            return False
        # local canvas pixel -> movie space -> shape space -> texture pixel
        to_texture = _mul(fill.matrix, _mul(inverse, (1.0, 0.0, 0.0, 1.0, float(left), float(top))))
        a, b, c, d, tx, ty = to_texture
        layer = texture.transform(size, Image.AFFINE, (a, c, tx, b, d, ty), resample=Image.BILINEAR)
    else:
        layer = Image.new("RGBA", size, (255, 255, 255, 255))
    layer = _tint(layer, fill.color, cxform)
    clear = Image.new("RGBA", size, (0, 0, 0, 0))
    canvas.alpha_composite(Image.composite(layer, clear, mask), dest=(left, top))
    return True


def render_big(big_path: str | Path) -> Image.Image | None:
    """render_entries for an archive on disk."""
    entries = read_big_entries(big_path)
    return render_entries(dict(entries)) if entries else None
