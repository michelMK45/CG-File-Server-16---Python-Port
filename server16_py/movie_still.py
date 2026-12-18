"""
Still image of a CGFS16 movie (bootflowoutro.vp8) for the F12 Dashboard card.

The .vp8 movies are WebM files (EBML, VP8 video + audio; see video_preview).
A VP8 *key frame* is a complete image, and a WebP "lossy" file is exactly one
VP8 key frame in a RIFF wrapper -- so Pillow's WebP decoder turns a key frame
into a picture without a video player (no ffpyplayer, no thread, no seek;
video_preview documents why seeking ffpyplayer is unsafe).

This module walks the WebM element tree (Segment > Tracks / Cluster >
SimpleBlock | BlockGroup > Block), takes the first video track's key frames
in order and keeps the first one that is not a flat fade-in (luma standard
deviation >= MIN_DETAIL; intros start black or white). If none of the first
MAX_KEYFRAMES qualifies, the most detailed one wins. Checked on every movie of
a test install (2026-12-18): 640x360 to 3840x2160, 4-40 key frames each,
picked in 40-300 ms.

render_movie_still() caches a PNG (at most STILL_SIZE on its longest side)
keyed by the file's path, size and mtime, or a ".none" marker when the file
has no decodable key frame.
"""
from __future__ import annotations

import hashlib
import io
import os
import shutil
import struct
from pathlib import Path

from PIL import Image, ImageStat

CACHE_VERSION = "1"
STILL_SIZE = 480             # longest side of the cached PNG (the card shows it at ~130 px)
MIN_DETAIL = 30.0            # luma stddev; fades/blank intro frames measured 0-25
MAX_KEYFRAMES = 12
_MAX_FILE_BYTES = 256 << 20
_NONE_SUFFIX = ".none"

_ID_SEGMENT = 0x18538067
_ID_CLUSTER = 0x1F43B675
_ID_TRACKS = 0x1654AE6B
_ID_TRACK_ENTRY = 0xAE
_ID_TRACK_NUMBER = 0xD7
_ID_TRACK_TYPE = 0x83
_ID_BLOCK_GROUP = 0xA0
_ID_BLOCK = 0xA1
_ID_SIMPLE_BLOCK = 0xA3
_CONTAINERS = (_ID_SEGMENT, _ID_CLUSTER, _ID_TRACKS, _ID_BLOCK_GROUP)
_TRACK_VIDEO = 1
_VP8_START_CODE = b"\x9d\x01\x2a"


def _vint(data: bytes, pos: int, keep_marker: bool = False) -> tuple[int, int, int]:
    """(value, next position, length) of the EBML variable-size integer at pos."""
    first = data[pos]
    length, mask = 1, 0x80
    while length <= 8 and not first & mask:
        length += 1
        mask >>= 1
    if length > 8 or pos + length > len(data):
        raise ValueError("bad EBML integer")
    value = first if keep_marker else first & (mask - 1)
    for i in range(1, length):
        value = (value << 8) | data[pos + i]
    return value, pos + length, length


def _uint(data: bytes) -> int:
    return int.from_bytes(data, "big") if data else 0


def iter_vp8_keyframes(data: bytes, limit: int = MAX_KEYFRAMES) -> list[bytes]:
    """The first `limit` VP8 key frames of the first video track; [] when the
    data is not such a WebM (or is cut short before any key frame)."""
    frames: list[bytes] = []
    video_track: list[int | None] = [None]

    def walk(pos: int, end: int, depth: int) -> None:
        while pos < end and len(frames) < limit and depth < 8:
            element, pos_size, _ = _vint(data, pos, keep_marker=True)
            size, body, size_len = _vint(data, pos_size)
            unknown = size == (1 << (7 * size_len)) - 1          # "unknown size" (live streams)
            truncated = not unknown and body + size > end
            if truncated and element not in _CONTAINERS:
                return          # a block cut short (file still being copied, damaged): unusable
            stop = end if unknown or truncated else body + size
            if element in _CONTAINERS:
                walk(body, stop, depth + 1)
            elif element == _ID_TRACK_ENTRY and video_track[0] is None:
                number = kind = None
                inner = body
                while inner < stop:
                    sub, inner_size, _ = _vint(data, inner, keep_marker=True)
                    sub_size, sub_body, _ = _vint(data, inner_size)
                    if sub == _ID_TRACK_NUMBER:
                        number = _uint(data[sub_body:sub_body + sub_size])
                    elif sub == _ID_TRACK_TYPE:
                        kind = _uint(data[sub_body:sub_body + sub_size])
                    inner = sub_body + sub_size
                if kind == _TRACK_VIDEO:
                    video_track[0] = number
            elif element in (_ID_SIMPLE_BLOCK, _ID_BLOCK) and video_track[0] is not None:
                track, header, _ = _vint(data, body)
                flags = data[header + 2] if header + 2 < stop else 0
                frame = data[header + 3:stop]
                # no lacing; VP8 frame tag bit 0 clear = key frame, then the start code
                if (track == video_track[0] and not flags & 0x06 and len(frame) > 10
                        and not frame[0] & 1 and frame[3:6] == _VP8_START_CODE):
                    frames.append(bytes(frame))
            if unknown:
                return
            pos = stop

    try:
        walk(0, len(data), 0)
    except (ValueError, IndexError):
        pass                    # damaged or truncated file: keep what was found
    return frames


def decode_vp8_keyframe(frame: bytes) -> Image.Image | None:
    """A VP8 key frame as an RGB image (through Pillow's WebP decoder); None
    when Pillow cannot decode it."""
    payload = frame + (b"\0" if len(frame) % 2 else b"")
    riff = (b"RIFF" + struct.pack("<I", 4 + 8 + len(payload)) + b"WEBP"
            + b"VP8 " + struct.pack("<I", len(frame)) + payload)
    try:
        image = Image.open(io.BytesIO(riff))
        image.load()
        return image.convert("RGB")
    except Exception:  # noqa: BLE001 -- an undecodable frame just means "try the next one"
        return None


def _detail(image: Image.Image) -> float:
    small = image.convert("L")
    small.thumbnail((160, 160))
    return ImageStat.Stat(small).stddev[0]


def decode_movie_still(movie_path: str | Path) -> Image.Image | None:
    """The movie's representative key frame (module docstring), scaled to at
    most STILL_SIZE; None when the file is missing, not WebM/VP8 or empty."""
    try:
        with open(movie_path, "rb") as f:
            data = f.read(_MAX_FILE_BYTES + 1)
    except OSError:
        return None
    if len(data) > _MAX_FILE_BYTES:
        return None
    best: tuple[float, Image.Image] | None = None
    for frame in iter_vp8_keyframes(data):
        image = decode_vp8_keyframe(frame)
        if image is None:
            continue
        detail = _detail(image)
        if detail >= MIN_DETAIL:
            best = (detail, image)
            break
        if best is None or detail > best[0]:
            best = (detail, image)
    if best is None:
        return None
    image = best[1]
    image.thumbnail((STILL_SIZE, STILL_SIZE), Image.LANCZOS)
    return image


def _cache_stem(movie_path: Path) -> str | None:
    try:
        stat = movie_path.stat()
    except OSError:
        return None
    try:
        key_path = str(movie_path.resolve())
    except OSError:
        key_path = str(movie_path)
    key = f"{CACHE_VERSION}\n{key_path.lower()}|{stat.st_size}|{stat.st_mtime_ns}"
    return hashlib.sha1(key.encode("utf-8", errors="replace")).hexdigest()[:20]


def snapshot_movie(movie_path: str | Path, cache_dir: str | Path) -> Path | None:
    """A private copy of the movie under cache_dir (same key as the still)
    for the Dashboard card to PLAY: the installed file is overwritten by
    apply_movie_runtime / the stadium job at match preparation, and a decoder
    holding it open could block that copy. Older copies are removed (one that
    is still open is left for the next call). None if the file is missing,
    larger than _MAX_FILE_BYTES or the copy fails."""
    movie_path = Path(movie_path)
    stem = _cache_stem(movie_path)
    if stem is None:
        return None
    cache_dir = Path(cache_dir)
    dest = cache_dir / f"{stem}.vp8"
    try:
        if not dest.is_file():
            if movie_path.stat().st_size > _MAX_FILE_BYTES:
                return None
            cache_dir.mkdir(parents=True, exist_ok=True)
            tmp = dest.with_name(dest.name + ".tmp")
            shutil.copyfile(movie_path, tmp)
            os.replace(tmp, dest)
    except OSError:
        return None
    for old in cache_dir.glob("*.vp8"):
        if old != dest:
            try:
                old.unlink()
            except OSError:
                pass
    return dest


def render_movie_still(movie_path: str | Path, cache_dir: str | Path) -> Path | None:
    """Cached PNG still of the movie under cache_dir, rendered on a miss; None
    when it has none (remembered by a marker), is missing, or on a write error."""
    movie_path = Path(movie_path)
    stem = _cache_stem(movie_path)
    if stem is None:
        return None
    cache_dir = Path(cache_dir)
    dest = cache_dir / f"{stem}.png"
    marker = cache_dir / f"{stem}{_NONE_SUFFIX}"
    if dest.is_file():
        return dest
    if marker.is_file():
        return None
    image = decode_movie_still(movie_path)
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
