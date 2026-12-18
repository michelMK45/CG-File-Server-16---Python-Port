from __future__ import annotations

import io
import os
import shutil
import tempfile
import unittest
from pathlib import Path

from PIL import Image, ImageDraw

from server16_py import movie_still as ms


def _ebml(element_id: int, body: bytes) -> bytes:
    """One EBML element with an 8-byte size field."""
    id_bytes = element_id.to_bytes((element_id.bit_length() + 7) // 8, "big")
    return id_bytes + bytes([0x01]) + len(body).to_bytes(7, "big") + body


def _vp8_keyframe(image: Image.Image) -> bytes:
    """The VP8 key frame Pillow's lossy WebP encoder writes for `image`."""
    out = io.BytesIO()
    image.save(out, format="WEBP", quality=80, method=0)
    data = out.getvalue()
    pos = 12
    while pos + 8 <= len(data):
        chunk, size = data[pos:pos + 4], int.from_bytes(data[pos + 4:pos + 8], "little")
        if chunk == b"VP8 ":
            return data[pos + 8:pos + 8 + size]
        pos += 8 + size + (size & 1)
    raise AssertionError("no VP8 chunk")


def _picture(color=(200, 40, 40), detail=True, size=(64, 36)) -> Image.Image:
    image = Image.new("RGB", size, color)
    if detail:
        pen = ImageDraw.Draw(image)
        for x in range(0, size[0], 8):
            pen.rectangle([x, 0, x + 3, size[1]], fill=(255, 255, 255))
    return image


def _webm(frames: list[bytes], video_track: int = 1, audio_first: bool = True,
          keyflags: int = 0x80) -> bytes:
    """A minimal WebM: optional audio track 2 listed first, the video track,
    one cluster with a SimpleBlock per frame (plus an audio block)."""
    entries = b""
    if audio_first:
        entries += _ebml(0xAE, _ebml(0xD7, b"\x02") + _ebml(0x83, b"\x02"))
    entries += _ebml(0xAE, _ebml(0xD7, bytes([video_track])) + _ebml(0x83, b"\x01"))
    blocks = _ebml(0xA3, bytes([0x82, 0, 0, 0x80]) + b"audio-data" * 3)
    for frame in frames:
        blocks += _ebml(0xA3, bytes([0x80 | video_track, 0, 0, keyflags]) + frame)
    header = _ebml(0x1A45DFA3, _ebml(0x4282, b"webm"))
    return header + _ebml(0x18538067, _ebml(0x1654AE6B, entries) + _ebml(0x1F43B675, blocks))


class _Tmp(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)

    def movie(self, data: bytes, name: str = "bootflowoutro.vp8") -> Path:
        path = self.tmp / name
        path.write_bytes(data)
        return path


class KeyframeTests(_Tmp):
    def test_reads_the_video_tracks_keyframes(self) -> None:
        frame = _vp8_keyframe(_picture())
        frames = ms.iter_vp8_keyframes(_webm([frame, frame]))
        self.assertEqual(frames, [frame, frame])
        image = ms.decode_vp8_keyframe(frames[0])
        self.assertEqual(image.size, (64, 36))

    def test_other_tracks_and_interframes_are_ignored(self) -> None:
        frame = _vp8_keyframe(_picture())
        interframe = bytes([frame[0] | 1]) + frame[1:]
        self.assertEqual(ms.iter_vp8_keyframes(_webm([interframe, frame])), [frame])
        self.assertEqual(ms.iter_vp8_keyframes(_webm([frame], video_track=3)), [frame])

    def test_garbage_and_truncated_files(self) -> None:
        frame = _vp8_keyframe(_picture())
        data = _webm([frame, frame])
        self.assertEqual(ms.iter_vp8_keyframes(b""), [])
        self.assertEqual(ms.iter_vp8_keyframes(b"\x00\x00junk"), [])
        self.assertEqual(ms.iter_vp8_keyframes(data[:len(data) - len(frame) // 2]), [frame])
        self.assertIsNone(ms.decode_vp8_keyframe(b"\x10\x02\x00\x9d\x01\x2a" + b"\0" * 20))


class StillTests(_Tmp):
    def test_skips_a_flat_fade_in(self) -> None:
        black = _vp8_keyframe(_picture((0, 0, 0), detail=False))
        busy = _vp8_keyframe(_picture((20, 20, 220)))
        image = ms.decode_movie_still(self.movie(_webm([black, busy])))
        self.assertGreater(image.getpixel((4, 30))[2], 150)      # the blue/white frame, not black

    def test_all_flat_keeps_the_most_detailed(self) -> None:
        dark = _vp8_keyframe(_picture((0, 0, 0), detail=False))
        grey = _vp8_keyframe(_picture((90, 90, 90), detail=False))
        image = ms.decode_movie_still(self.movie(_webm([dark, grey])))
        self.assertIsNotNone(image)

    def test_large_frames_are_scaled_down(self) -> None:
        frame = _vp8_keyframe(_picture(size=(1280, 720)))
        image = ms.decode_movie_still(self.movie(_webm([frame])))
        self.assertEqual(image.size, (ms.STILL_SIZE, 270))

    def test_missing_or_not_a_movie(self) -> None:
        self.assertIsNone(ms.decode_movie_still(self.tmp / "nope.vp8"))
        self.assertIsNone(ms.decode_movie_still(self.movie(b"not a webm")))


class CacheTests(_Tmp):
    def test_renders_once_and_follows_the_file(self) -> None:
        movie = self.movie(_webm([_vp8_keyframe(_picture())]))
        cache = self.tmp / "cache"
        first = ms.render_movie_still(movie, cache)
        self.assertTrue(first.is_file())
        self.assertEqual(ms.render_movie_still(movie, cache), first)
        movie.write_bytes(_webm([_vp8_keyframe(_picture((10, 200, 10)))]) + b"\0")
        os.utime(movie, ns=(1, 1))
        second = ms.render_movie_still(movie, cache)
        self.assertNotEqual(second, first)

    def test_marker_for_a_file_without_frames(self) -> None:
        movie = self.movie(b"not a webm")
        cache = self.tmp / "cache"
        self.assertIsNone(ms.render_movie_still(movie, cache))
        self.assertEqual([p.suffix for p in cache.iterdir()], [".none"])
        self.assertIsNone(ms.render_movie_still(movie, cache))
        self.assertIsNone(ms.render_movie_still(self.tmp / "missing.vp8", cache))


if __name__ == "__main__":
    unittest.main()
