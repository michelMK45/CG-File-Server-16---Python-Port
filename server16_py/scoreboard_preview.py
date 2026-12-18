"""
Scoreboard pack previews: the in-match score bar, read from the pack's .big.

A ScoreBoardGBD pack mirrors data/ui: game/overlays/overlay_NNNN.big plus
game/globalcomponents/..., fonts, crests. FIFA draws each overlay from an Apt
movie (Flash-like: vector shapes, text fields, ActionScript). The preview
keeps to the bar's artwork, without team names, score or clock (text fields
filled at runtime):

* The score/clock bar shown during a match is overlay_N002.big (9002 in most
  packs, 6002 / 7002 in a few; a pack that ships both carries one per
  competition). overlay_N102 / N902 are other widgets. A few community
  packs ship it as overlay_xx02.big, to be renamed by the user.
* 1st choice -- its biggest texture (entry "21" in nearly every pack, "32" in
  some): the bar artwork laid out almost as the game shows it. "Biggest" means
  most visible pixels (alpha > ALPHA_FLOOR), not texture size; across every
  candidate overlay_N002 in the pack (variant subfolders included) the best
  one wins if it reaches MIN_VISIBLE_PIXELS. Every real bar in the test
  install has 14,000+.
* 2nd choice (fallback) -- the movie's first frame drawn by apt_render, for
  packs that build the bar out of vector shapes and tiny stretched swatches
  (3. Liga, DFB Pokal, DFL Supercup, Relegation: best texture ~3,800 pixels).
  Only a fallback: where a texture works it is as good or better -- the
  composition also draws panels the game hides at runtime (red card, "ET",
  added minutes), and packs that paste a pre-drawn bar into one piece's
  texture (FIFA 2026 World Cup, MLS, CONMEBOL) compose to almost nothing.
  The biggest cluster of visible pixels is kept (pieces parked far away for
  an animation drop out); a result under MIN_VISIBLE_PIXELS, nearly one
  flat colour (Ligue 1: a plain navy strip) or less than MIN_COMPOSED_ASPECT
  times as wide as tall (the vanilla FSW/ScoreBoard: a light-flare effect,
  ~2:1; the German bars are ~10:1) is rejected.

The result is cropped and scaled like the TV logo (tvlogo_preview), then
cached as a PNG keyed by the candidates' paths, sizes and mtimes; a pack with
no usable preview leaves a ".none" marker so the next lookup costs only stats.

resolve_scoreboard_preview_path() is the entry point. Unlike TV logos, the
pack's own render/thumbnail picture wins: when an author made one it shows
the finished scoreboard with text.
"""
from __future__ import annotations

import hashlib
import io
import os
import re
from pathlib import Path

from PIL import Image

from .apt_render import read_big_entries, render_big
from .file_tools import resolve_asset_thumbnail_path
from .tvlogo_preview import ALPHA_FLOOR, CROP_PAD, MAX_UPSCALE, PREVIEW_SIZE, _main_cluster_bbox

__all__ = ["find_scoreboard_bigs", "read_big_entries", "decode_scoreboard_image",
           "render_scoreboard_preview", "resolve_scoreboard_preview_path"]

MIN_VISIBLE_PIXELS = 8000      # see module docstring: 3.8k (shapes-only packs) vs 14k+ (bars)
MAX_FLAT_SHARE = 0.9           # a composed "bar" whose visible pixels are >90% one colour is rejected
MIN_COMPOSED_ASPECT = 3.0      # a composed score bar is wide; narrower results are effects, not bars
CACHE_VERSION = "2"            # bump to invalidate every cached PNG / .none marker after a render change
_MAX_CANDIDATES = 12           # a pack with variant subfolders has a handful at most
_SCORE_BAR_NAME = re.compile(r"^overlay_(?:\d002|xx02)\.big$", re.IGNORECASE)
_NONE_SUFFIX = ".none"


def find_scoreboard_bigs(folder: str | Path) -> list[Path]:
    """Every overlay_N002.big (or overlay_xx02.big) under the pack folder,
    sorted case-insensitively by relative path; [] for a missing folder or an
    archive (.zip/.rar packs are only extracted at install time)."""
    folder = Path(folder)
    if not folder.is_dir():
        return []
    found = [p for p in folder.rglob("*.big") if p.is_file() and _SCORE_BAR_NAME.match(p.name)]
    found.sort(key=lambda p: str(p.relative_to(folder)).lower())
    return found[:_MAX_CANDIDATES]


def _visible_mask(image: Image.Image) -> Image.Image:
    return image.getchannel("A").point(lambda a: 255 if a > ALPHA_FLOOR else 0)


def _best_texture(bigs: list[Path]) -> tuple[Image.Image, tuple[int, int, int, int]] | None:
    """The DDS texture with the most visible pixels across `bigs`, with its
    visible bbox; None when none reaches MIN_VISIBLE_PIXELS."""
    best: tuple[int, Image.Image, tuple[int, int, int, int]] | None = None
    for big in bigs:
        for _name, payload in read_big_entries(big):
            if payload[:4] != b"DDS ":
                continue
            try:
                image = Image.open(io.BytesIO(payload))
                image.load()
                image = image.convert("RGBA")
            except Exception:  # noqa: BLE001 -- an undecodable texture is just skipped
                continue
            mask = _visible_mask(image)
            visible = mask.histogram()[255]
            if best is not None and visible <= best[0]:
                continue
            bbox = mask.getbbox()
            if bbox is not None:
                best = (visible, image, bbox)
    if best is None or best[0] < MIN_VISIBLE_PIXELS:
        return None
    return best[1], best[2]


def _flat_share(image: Image.Image, mask: Image.Image) -> float:
    """Share of the visible pixels taken by the most common colour (RGB
    quantised to 16 levels per channel)."""
    rgb = image.convert("RGB").point(lambda v: v & 0xF0)
    counts: dict[tuple, int] = {}
    total = 0
    for pixel, visible in zip(rgb.getdata(), mask.getdata()):
        if visible:
            counts[pixel] = counts.get(pixel, 0) + 1
            total += 1
    return max(counts.values()) / total if total else 1.0


def _composed_bar(bigs: list[Path]) -> tuple[Image.Image, tuple[int, int, int, int]] | None:
    """The first frame of a candidate's movie (apt_render), its main cluster
    as bbox; None when no candidate composes to a usable bar. Real overlays
    first (9002 before 6002/7002), the overlay_xx02 template last."""
    order = sorted(bigs, key=lambda p: (p.name.lower().startswith("overlay_xx"),
                                        p.name.lower() != "overlay_9002.big", str(p).lower()))
    for big in order:
        image = render_big(big)
        if image is None:
            continue
        mask = _visible_mask(image)
        bbox = _main_cluster_bbox(mask)
        if bbox is None:
            continue
        if (bbox[2] - bbox[0]) < MIN_COMPOSED_ASPECT * (bbox[3] - bbox[1]):
            continue
        cropped_mask = mask.crop(bbox)
        if cropped_mask.histogram()[255] < MIN_VISIBLE_PIXELS:
            continue
        if _flat_share(image.crop(bbox), cropped_mask) > MAX_FLAT_SHARE:
            continue
        return image, bbox
    return None


def decode_scoreboard_image(folder: str | Path) -> Image.Image | None:
    """The pack's score bar (texture, else composed first frame -- module
    docstring), cropped and scaled, as RGBA; None when neither is usable."""
    bigs = find_scoreboard_bigs(folder)
    if not bigs:
        return None
    found = _best_texture(bigs) or _composed_bar(bigs)
    if found is None:
        return None
    image, (left, top, right, bottom) = found
    image = image.crop((max(0, left - CROP_PAD), max(0, top - CROP_PAD),
                        min(image.width, right + CROP_PAD), min(image.height, bottom + CROP_PAD)))
    longest = max(image.width, image.height)
    factor = min(PREVIEW_SIZE / longest, MAX_UPSCALE)
    if abs(factor - 1.0) > 0.01:
        size = (max(1, round(image.width * factor)), max(1, round(image.height * factor)))
        image = image.resize(size, Image.LANCZOS)
    return image


def _cache_stem(bigs: list[Path]) -> str | None:
    parts = [CACHE_VERSION]
    for big in bigs:
        try:
            stat = big.stat()
        except OSError:
            return None
        try:
            key_path = str(big.resolve())
        except OSError:
            key_path = str(big)
        parts.append(f"{key_path.lower()}|{stat.st_size}|{stat.st_mtime_ns}")
    return hashlib.sha1("\n".join(parts).encode("utf-8", errors="replace")).hexdigest()[:20]


def render_scoreboard_preview(folder: str | Path, cache_dir: str | Path) -> Path | None:
    """Cached PNG of the pack's score bar under cache_dir, rendered on a miss;
    None when the pack has none (remembered by a marker) or on a write error."""
    bigs = find_scoreboard_bigs(folder)
    if not bigs:
        return None
    stem = _cache_stem(bigs)
    if stem is None:
        return None
    cache_dir = Path(cache_dir)
    dest = cache_dir / f"{stem}.png"
    marker = cache_dir / f"{stem}{_NONE_SUFFIX}"
    if dest.is_file():
        return dest
    if marker.is_file():
        return None
    image = decode_scoreboard_image(folder)
    try:
        cache_dir.mkdir(parents=True, exist_ok=True)
        if image is None:
            marker.write_bytes(b"")
            return None
        tmp = dest.with_name(dest.name + ".tmp")
        image.save(tmp, format="PNG")
        os.replace(tmp, dest)
    except OSError:
        return None
    return dest


def resolve_scoreboard_preview_path(folder: str | Path, cache_dir: str | Path) -> Path | None:
    """Preview image for a scoreboard pack folder: its render/thumbnail
    picture, else the score bar from its overlay_N002.big, else None."""
    thumbnail = resolve_asset_thumbnail_path(folder, "scoreboard")
    if thumbnail is not None:
        return thumbnail
    return render_scoreboard_preview(folder, cache_dir)
