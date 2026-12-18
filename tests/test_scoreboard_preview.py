from __future__ import annotations

import os
import shutil
import unittest
from pathlib import Path

from PIL import Image

from server16_py import scoreboard_preview as sbp
from tests.test_apt_render import bar_movie, two_tone
from tests.test_tvlogo_preview import _big, _chunkzip, _dds, _logo, _TempDirTest


def _bar(width=480, height=48) -> Image.Image:
    """A score-bar texture: a solid strip in a transparent 512x128 atlas
    (480*48 = 23,040 visible pixels, like the real packs' entry "21")."""
    return _logo(size=(512, 128), box=(8, 40, 8 + width, 40 + height), color=(20, 40, 200, 255))


def _swatch() -> Image.Image:
    """A small colour swatch (64*32 = 2,048 visible pixels): what the
    shapes-only packs (Ligue 1, German cups, vanilla) carry."""
    return _logo(size=(128, 64), box=(10, 10, 74, 42), color=(200, 0, 0, 255))


def _overlay(*textures: Image.Image) -> bytes:
    entries = [("0", b"Apt Data:1:7:8\x1a"), ("6", b"\x20\x01" * 8), ("sg1", b"")]
    entries += [(str(20 + i), _dds(t)) for i, t in enumerate(textures)]
    return _big(entries + [("sg2", b""), ("1", b"Apt1\0\0\0\0")])


class FindScoreboardBigsTests(_TempDirTest):
    def test_only_score_bar_overlays_are_candidates(self) -> None:
        for name in ("overlay_9002.big", "overlay_6002.big", "overlay_xx02.big",
                     "overlay_9102.big", "overlay_9902.big", "overlay_9001.big", "overlay_9024.big"):
            self.write(f"Pack/game/overlays/{name}", b"x")
        found = [p.name for p in sbp.find_scoreboard_bigs(self.tmp / "Pack")]
        self.assertEqual(found, ["overlay_6002.big", "overlay_9002.big", "overlay_xx02.big"])

    def test_missing_folder_or_archive_has_none(self) -> None:
        archive = self.write("Pack.rar", b"Rar!")
        self.assertEqual(sbp.find_scoreboard_bigs(archive), [])
        self.assertEqual(sbp.find_scoreboard_bigs(self.tmp / "nope"), [])


class DecodeScoreboardTests(_TempDirTest):
    def test_picks_the_texture_with_most_visible_pixels_and_crops_it(self) -> None:
        self.write("Pack/game/overlays/overlay_9002.big", _overlay(_swatch(), _bar(), _swatch()))
        image = sbp.decode_scoreboard_image(self.tmp / "Pack")
        self.assertIsNotNone(image)
        # 480x48 bar + CROP_PAD on each side, then scaled to PREVIEW_SIZE wide.
        self.assertEqual(image.size, (512, round(56 * 512 / 488)))
        self.assertEqual(image.mode, "RGBA")

    def test_best_texture_wins_across_several_overlays(self) -> None:
        self.write("Pack/game/overlays/overlay_6002.big", _overlay(_bar(200, 48)))
        self.write("Pack/game/overlays/overlay_9002.big", _overlay(_bar(480, 48)))
        image = sbp.decode_scoreboard_image(self.tmp / "Pack")
        self.assertAlmostEqual(image.width / image.height, 488 / 56, places=1)

    def test_shapes_only_pack_has_no_preview(self) -> None:
        self.write("Pack/game/overlays/overlay_9002.big", _overlay(_swatch(), _swatch()))
        self.assertIsNone(sbp.decode_scoreboard_image(self.tmp / "Pack"))

    def test_whole_file_chunkzip_is_read(self) -> None:
        self.write("Pack/game/overlays/overlay_9002.big", _chunkzip(_overlay(_bar())))
        self.assertIsNotNone(sbp.decode_scoreboard_image(self.tmp / "Pack"))

    def test_damaged_archive_is_skipped(self) -> None:
        self.write("Pack/game/overlays/overlay_9002.big", b"BIG4" + b"\xff" * 12)
        self.assertIsNone(sbp.decode_scoreboard_image(self.tmp / "Pack"))
        self.assertEqual(sbp.read_big_entries(self.tmp / "Pack/game/overlays/overlay_9002.big"), [])


class ComposedFallbackTests(_TempDirTest):
    """Packs whose bar is built from shapes (German cups): the movie's first
    frame (apt_render) when no texture reaches MIN_VISIBLE_PIXELS."""

    def _pack(self, entries: dict[str, bytes]) -> Path:
        entries = dict(entries)
        entries.setdefault("99", _dds(_swatch()))          # the small swatch textures of such packs
        self.write("Pack/game/overlays/overlay_9002.big", _big(sorted(entries.items())))
        return self.tmp / "Pack"

    def test_shapes_only_pack_composes_its_bar(self) -> None:
        image = sbp.decode_scoreboard_image(self._pack(bar_movie(400, 40)))
        self.assertIsNotNone(image)
        self.assertAlmostEqual(image.width / image.height, 408 / 48, places=1)

    def test_a_usable_texture_wins_over_the_composition(self) -> None:
        entries = bar_movie(400, 40)
        entries["98"] = _dds(_bar(480, 48))
        image = sbp.decode_scoreboard_image(self._pack(entries))
        self.assertAlmostEqual(image.width / image.height, 488 / 56, places=1)

    def test_flat_or_narrow_or_small_compositions_are_rejected(self) -> None:
        flat = Image.new("RGBA", (8, 8), (10, 20, 90, 255))
        for entries in (bar_movie(400, 40, texture=flat),    # one flat colour (Ligue 1)
                        bar_movie(160, 80),                  # 2:1, an effect not a bar (vanilla)
                        bar_movie(150, 30)):                 # 4,500 visible pixels
            shutil.rmtree(self.tmp / "Pack", ignore_errors=True)
            self.assertIsNone(sbp.decode_scoreboard_image(self._pack(entries)))


class RenderAndResolveTests(_TempDirTest):
    def test_render_is_cached_and_follows_mtime(self) -> None:
        big = self.write("Pack/game/overlays/overlay_9002.big", _overlay(_bar()))
        first = sbp.render_scoreboard_preview(self.tmp / "Pack", self.cache)
        self.assertTrue(first.is_file())
        self.assertEqual(sbp.render_scoreboard_preview(self.tmp / "Pack", self.cache), first)
        stat = big.stat()
        os.utime(big, ns=(stat.st_atime_ns, stat.st_mtime_ns + 5_000_000_000))
        second = sbp.render_scoreboard_preview(self.tmp / "Pack", self.cache)
        self.assertNotEqual(second, first)

    def test_no_preview_is_remembered_by_a_marker(self) -> None:
        self.write("Pack/game/overlays/overlay_9002.big", _overlay(_swatch()))
        self.assertIsNone(sbp.render_scoreboard_preview(self.tmp / "Pack", self.cache))
        markers = list(self.cache.glob("*.none"))
        self.assertEqual(len(markers), 1)
        calls = []
        original = sbp.decode_scoreboard_image
        sbp.decode_scoreboard_image = lambda folder: calls.append(folder)
        try:
            self.assertIsNone(sbp.render_scoreboard_preview(self.tmp / "Pack", self.cache))
        finally:
            sbp.decode_scoreboard_image = original
        self.assertEqual(calls, [])

    def test_pack_thumbnail_wins_over_the_texture(self) -> None:
        self.write("Pack/game/overlays/overlay_9002.big", _overlay(_bar()))
        thumb = self.tmp / "Pack/render/thumbnail/scoreboard.png"
        thumb.parent.mkdir(parents=True)
        Image.new("RGB", (32, 16)).save(thumb)
        self.assertEqual(sbp.resolve_scoreboard_preview_path(self.tmp / "Pack", self.cache), thumb)

    def test_resolve_falls_back_to_the_texture_then_none(self) -> None:
        self.write("Pack/game/overlays/overlay_9002.big", _overlay(_bar()))
        path = sbp.resolve_scoreboard_preview_path(self.tmp / "Pack", self.cache)
        self.assertEqual(path.parent, self.cache)
        (self.tmp / "Empty").mkdir()
        self.assertIsNone(sbp.resolve_scoreboard_preview_path(self.tmp / "Empty", self.cache))


if __name__ == "__main__":
    unittest.main()
