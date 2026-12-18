"""
TV logo pack previews, read straight from the pack's own .big.

A TVLogoGBD pack (and the vanilla default in FSW/TVLogo) is a folder holding one
or more overlay .big archives; copy_tvlogo() installs one of them as
data/ui/game/overlays/overlay_9105.big. Each archive is a BIG4 or BIGF with
the same index layout (big-endian: magic, total size, entry count, header
size, then u32 offset + u32 size + NUL-terminated name per entry). Its entries
are named "0", "1", "2", "3", "5", "6", "sg1", "sg2": "0"/"1" are Apt
movie data, "3"/"6" small descriptors, and "2" is the logo itself as a plain
DXT5 DDS (256x128 in most packs, a full 1920x1080 layer in a few, logo in a
corner). "5", when present, is a second 128x128 DDS (not the logo).

The vanilla FSW/TVLogo/overlay_9105.big is the same archive chunkzip-compressed
as a whole (read_big_entry unpacks it).

render_tvlogo_preview() decodes entry "2" with Pillow, crops it to the
non-transparent area (on a full-screen layer, to its biggest cluster of
visible pixels: a league badge in the other corner would otherwise shrink the
logo to a speck), lifts a faded layer (max alpha < 255) to full opacity,
and scales it so its longest side is PREVIEW_SIZE, keeping transparency: every
place that shows it (Tk preview labels, the F12 hero, the dashboard card) sits
on a dark background. PNGs are cached under the caller's cache_dir, keyed by
the source .big's path, size and mtime, so a rendered pack costs a stat on the
next lookup.

When entry "2" is missing, undecodable or fully transparent, the archive's
Apt movie is drawn instead (apt_render: first frame, shapes and textures, no
ActionScript) and goes through the same crop/scale; it must show at least
MIN_COMPOSED_PIXELS visible pixels. No pack in the test install needs it
(2026-12-18) -- it covers logos built from shapes like the scoreboards that do.

resolve_tvlogo_preview_path() is the single entry point: the .big-rendered
logo first, then the pack's own render/thumbnail picture (the older
convention, see file_tools.resolve_asset_thumbnail_path) when no .big in the
folder has a usable entry "2" or movie.
"""
from __future__ import annotations

import hashlib
import io
import os
import struct
import zlib
from collections import deque
from pathlib import Path

from PIL import Image

from .big4_extractor import unchunk
from . import apt_render
from .file_tools import resolve_asset_thumbnail_path

BIG_MAGICS = (b"BIG4", b"BIGF")
LOGO_ENTRY = "2"
PREVIEW_SIZE = 512          # longest side of the cached PNG
MAX_UPSCALE = 3.0           # a 256-wide logo becomes 512, a tiny one stays crisp-ish
ALPHA_FLOOR = 8             # alpha at or below this is treated as empty when cropping
CROP_PAD = 4                # transparent margin kept around the cropped logo (source px)
CACHE_VERSION = "1"         # bump to invalidate every cached PNG after a render change
_MAX_INDEX_BYTES = 1 << 20  # a TV logo .big has ~8 entries; never read a huge index
_MAX_WHOLE_BYTES = 64 << 20 # cap for a whole-file chunkzip archive
# Full-screen layers (1920x1080) often carry more than the logo -- a league
# badge in the opposite corner, a "LIVE" tag far below. On a layer at least
# SCREEN_LAYER_MIN wide or tall the preview keeps only the biggest cluster of
# visible pixels: the mask is pooled into CLUSTER_CELL px cells and cells up
# to CLUSTER_GAP cells apart join the same cluster.
SCREEN_LAYER_MIN = 1024
CLUSTER_CELL = 8
CLUSTER_GAP = 3
MIN_COMPOSED_PIXELS = 400   # a composed (apt_render) logo needs at least this many visible pixels


def _find_entry(index: bytes, entry_name: str) -> tuple[int, int] | None:
    """(offset, size) of entry_name in a BIG4/BIGF header, None if absent."""
    if len(index) < 16 or index[:4] not in BIG_MAGICS:
        return None
    count = struct.unpack(">I", index[8:12])[0]
    pos = 16
    for _ in range(count):
        if pos + 8 > len(index):
            return None
        offset, size = struct.unpack(">II", index[pos:pos + 8])
        end = index.find(b"\0", pos + 8)
        if end < 0:
            return None
        name = index[pos + 8:end].decode("ascii", errors="replace")
        pos = end + 1
        if name == entry_name and size > 0:
            return offset, size
    return None


def read_big_entry(big_path: str | Path, entry_name: str) -> bytes | None:
    """The bytes of `entry_name` in a BIG4/BIGF archive (chunkzip unpacked),
    or None when the file is not such an archive, has no such entry, or is
    truncated. Reads only the index and that one entry -- except for an
    archive that is chunkzip-compressed as a whole (the vanilla
    FSW/TVLogo/overlay_9105.big extracted from data_front_end.big), which is
    small and read whole."""
    try:
        with open(big_path, "rb") as f:
            head = f.read(16)
            if head[:8] in (b"chunkzip", b"chunklzx"):
                f.seek(0)
                data = f.read(_MAX_WHOLE_BYTES + 1)
                if len(data) > _MAX_WHOLE_BYTES:
                    return None
                data = unchunk(data)
                found = _find_entry(data, entry_name)
                if found is None:
                    return None
                offset, size = found
                payload = data[offset:offset + size]
                return unchunk(payload) if len(payload) == size else None
            if len(head) < 16 or head[:4] not in BIG_MAGICS:
                return None
            header_size = struct.unpack(">I", head[12:16])[0]
            if header_size <= 16 or header_size > _MAX_INDEX_BYTES:
                return None
            found = _find_entry(head + f.read(header_size - 16), entry_name)
            if found is None:
                return None
            offset, size = found
            f.seek(offset)
            payload = f.read(size)
            return unchunk(payload) if len(payload) == size else None
    except (OSError, ValueError, struct.error, zlib.error):
        return None


def find_tvlogo_bigs(folder: str | Path) -> list[Path]:
    """The pack's .big files, the folder's own first (sorted, case-insensitive:
    copy_tvlogo picks one at random, the preview always shows the first),
    then any in subfolders (a few packs ship game/overlays/overlay_9105.big)."""
    folder = Path(folder)
    if not folder.is_dir():
        return []
    top = sorted((p for p in folder.iterdir() if p.is_file() and p.suffix.lower() == ".big"),
                 key=lambda p: p.name.lower())
    if top:
        return top
    return sorted((p for p in folder.rglob("*.big") if p.is_file()),
                  key=lambda p: str(p.relative_to(folder)).lower())


def _main_cluster_bbox(mask: Image.Image) -> tuple[int, int, int, int] | None:
    """Pixel bbox of the biggest cluster of set pixels in an "L" 0/255 mask
    (see SCREEN_LAYER_MIN); None when the mask is empty."""
    cell = CLUSTER_CELL
    gw, gh = -(-mask.width // cell), -(-mask.height // cell)
    padded = Image.new("L", (gw * cell, gh * cell), 0)
    padded.paste(mask, (0, 0))
    pooled = padded.reduce(cell)
    weights = list(pooled.getdata())
    seen = bytearray(gw * gh)
    best = None  # (weight, x0, y0, x1, y1) in cells, inclusive
    for start, value in enumerate(weights):
        if not value or seen[start]:
            continue
        seen[start] = 1
        queue = deque([start])
        weight = 0
        x0 = y0 = 1 << 30
        x1 = y1 = -1
        while queue:
            i = queue.popleft()
            cx, cy = i % gw, i // gw
            weight += weights[i]
            x0, y0, x1, y1 = min(x0, cx), min(y0, cy), max(x1, cx), max(y1, cy)
            for ny in range(max(0, cy - CLUSTER_GAP), min(gh, cy + CLUSTER_GAP + 1)):
                row = ny * gw
                for nx in range(max(0, cx - CLUSTER_GAP), min(gw, cx + CLUSTER_GAP + 1)):
                    j = row + nx
                    if weights[j] and not seen[j]:
                        seen[j] = 1
                        queue.append(j)
        if best is None or weight > best[0]:
            best = (weight, x0, y0, x1, y1)
    if best is None:
        return None
    _w, x0, y0, x1, y1 = best
    region = (x0 * cell, y0 * cell, min(mask.width, (x1 + 1) * cell), min(mask.height, (y1 + 1) * cell))
    inner = mask.crop(region).getbbox()
    if inner is None:
        return None
    return region[0] + inner[0], region[1] + inner[1], region[0] + inner[2], region[1] + inner[3]


def _logo_entry_image(big_path: str | Path) -> Image.Image | None:
    data = read_big_entry(big_path, LOGO_ENTRY)
    if not data:
        return None
    try:
        image = Image.open(io.BytesIO(data))
        image.load()
        return image.convert("RGBA")
    except Exception:  # noqa: BLE001 -- any undecodable entry just means "no preview"
        return None


def _visible_bbox(image: Image.Image) -> tuple[int, int, int, int] | None:
    mask = image.getchannel("A").point(lambda a: 255 if a > ALPHA_FLOOR else 0)
    if max(image.width, image.height) >= SCREEN_LAYER_MIN:
        return _main_cluster_bbox(mask)
    return mask.getbbox()


def _composed_logo(big_path: str | Path) -> tuple[Image.Image, tuple[int, int, int, int]] | None:
    image = apt_render.render_big(big_path)
    if image is None:
        return None
    bbox = _visible_bbox(image)
    if bbox is None:
        return None
    visible = image.crop(bbox).getchannel("A").point(lambda a: 255 if a > ALPHA_FLOOR else 0)
    if visible.histogram()[255] < MIN_COMPOSED_PIXELS:
        return None
    return image, bbox


def decode_tvlogo_image(big_path: str | Path) -> Image.Image | None:
    """Entry "2" of a TV logo .big -- else the archive's composed first frame
    (apt_render) -- cropped and scaled (see module docstring), as RGBA; None
    when neither shows anything."""
    image = _logo_entry_image(big_path)
    bbox = _visible_bbox(image) if image is not None else None
    if bbox is None:
        composed = _composed_logo(big_path)
        if composed is None:
            return None
        image, bbox = composed
    left, top, right, bottom = bbox
    image = image.crop((max(0, left - CROP_PAD), max(0, top - CROP_PAD),
                        min(image.width, right + CROP_PAD), min(image.height, bottom + CROP_PAD)))
    peak = image.getchannel("A").getextrema()[1]
    if 0 < peak < 255:
        scale = 255.0 / peak
        image.putalpha(image.getchannel("A").point(lambda a: min(255, round(a * scale))))
    longest = max(image.width, image.height)
    factor = min(PREVIEW_SIZE / longest, MAX_UPSCALE)
    if abs(factor - 1.0) > 0.01:
        size = (max(1, round(image.width * factor)), max(1, round(image.height * factor)))
        image = image.resize(size, Image.LANCZOS)
    return image


def _cache_name(big_path: Path) -> str | None:
    try:
        stat = big_path.stat()
    except OSError:
        return None
    try:
        key_path = str(big_path.resolve())
    except OSError:
        key_path = str(big_path)
    key = f"{CACHE_VERSION}|{key_path.lower()}|{stat.st_size}|{stat.st_mtime_ns}"
    return hashlib.sha1(key.encode("utf-8", errors="replace")).hexdigest()[:20] + ".png"


def render_tvlogo_preview(big_path: str | Path, cache_dir: str | Path) -> Path | None:
    """Cached PNG of `big_path`'s logo under cache_dir, rendered on a miss;
    None when the archive has no usable logo or the PNG cannot be written."""
    big_path = Path(big_path)
    name = _cache_name(big_path)
    if name is None:
        return None
    cache_dir = Path(cache_dir)
    dest = cache_dir / name
    if dest.is_file():
        return dest
    image = decode_tvlogo_image(big_path)
    if image is None:
        return None
    try:
        cache_dir.mkdir(parents=True, exist_ok=True)
        tmp = dest.with_name(dest.name + ".tmp")
        image.save(tmp, format="PNG")
        os.replace(tmp, dest)
    except OSError:
        return None
    return dest


def resolve_tvlogo_preview_path(folder: str | Path, cache_dir: str | Path) -> Path | None:
    """Preview image for a TV logo pack folder: the first .big whose entry "2"
    decodes, else the pack's render/thumbnail picture, else None."""
    for big in find_tvlogo_bigs(folder):
        path = render_tvlogo_preview(big, cache_dir)
        if path is not None:
            return path
    return resolve_asset_thumbnail_path(folder, "tvlogo")
