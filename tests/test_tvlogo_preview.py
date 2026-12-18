from __future__ import annotations

import io
import os
import shutil
import struct
import tempfile
import unittest
import zlib
from pathlib import Path

from PIL import Image

from server16_py import tvlogo_preview as tvp
from server16_py.file_tools import copy_tvlogo, copy_tvlogo_choice


def _dds(image: Image.Image) -> bytes:
    buf = io.BytesIO()
    image.save(buf, "DDS")
    return buf.getvalue()


def _logo(size=(256, 128), box=(40, 40, 200, 80), color=(255, 255, 255, 255)) -> Image.Image:
    image = Image.new("RGBA", size, (0, 0, 0, 0))
    image.paste(Image.new("RGBA", (box[2] - box[0], box[3] - box[1]), color), box[:2])
    return image


def _big(entries: list[tuple[str, bytes]], magic: bytes = b"BIG4") -> bytes:
    """A BIG4/BIGF archive in the TV logo packs' layout (index big-endian)."""
    index_len = 16 + sum(8 + len(name) + 1 for name, _ in entries)
    offset = (index_len + 15) // 16 * 16
    index = bytearray()
    body = bytearray()
    for name, data in entries:
        index += struct.pack(">II", offset + len(body), len(data)) + name.encode() + b"\0"
        body += data
        body += b"\0" * (-len(body) % 16)
    head = magic + struct.pack("<I", offset + len(body)) + struct.pack(">II", len(entries), index_len)
    return bytes(head + index).ljust(offset, b"\0") + bytes(body)


def _chunkzip(payload: bytes) -> bytes:
    """Whole-file chunkzip, one raw-deflate chunk (big4_extractor.unchunk's layout)."""
    comp = zlib.compressobj(9, zlib.DEFLATED, -15)
    data = comp.compress(payload) + comp.flush()
    align = 16
    header = b"chunkzip" + struct.pack(">5I", 1, len(payload), 0x10000, 1, align)
    p = (28 + 8 + align - 1) // align * align
    out = bytearray(header.ljust(p - 8, b"\0"))
    out += struct.pack(">II", len(data), 1)
    out += data
    return bytes(out)


def _pack_entries(logo: Image.Image) -> list[tuple[str, bytes]]:
    return [("0", b"Apt Data:1:7:8\x1a"), ("3", b"\x20\x01" * 8), ("sg1", b""),
            ("2", _dds(logo)), ("sg2", b""), ("1", b"Apt1\0\0\0\0")]


class _TempDirTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp())
        self.cache = self.tmp / "cache"

    def tearDown(self) -> None:
        shutil.rmtree(self.tmp, ignore_errors=True)

    def write(self, rel: str, data: bytes) -> Path:
        path = self.tmp / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        return path


class ReadBigEntryTests(_TempDirTest):
    def test_reads_entry_2_from_big4_and_bigf(self) -> None:
        dds = _dds(_logo())
        for magic in (b"BIG4", b"BIGF"):
            big = self.write(f"{magic.decode()}.big", _big(_pack_entries(_logo()), magic))
            self.assertEqual(tvp.read_big_entry(big, "2"), dds, magic)

    def test_empty_alias_entries_are_skipped(self) -> None:
        big = self.write("a.big", _big(_pack_entries(_logo())))
        self.assertIsNone(tvp.read_big_entry(big, "sg1"))   # size 0
        self.assertIsNone(tvp.read_big_entry(big, "9"))

    def test_whole_file_chunkzip_archive(self) -> None:
        # The vanilla FSW/TVLogo/overlay_9105.big comes out of data_front_end.big compressed.
        big = self.write("overlay_9105.big", _chunkzip(_big(_pack_entries(_logo()), b"BIGF")))
        self.assertEqual(tvp.read_big_entry(big, "2"), _dds(_logo()))

    def test_not_an_archive_or_truncated(self) -> None:
        self.assertIsNone(tvp.read_big_entry(self.write("x.big", b"RIFF" + b"\0" * 40), "2"))
        data = _big(_pack_entries(_logo()))
        self.assertIsNone(tvp.read_big_entry(self.write("t.big", data[:200]), "2"))
        self.assertIsNone(tvp.read_big_entry(self.tmp / "missing.big", "2"))


class DecodeTests(_TempDirTest):
    def test_logo_is_cropped_and_scaled_to_the_preview_size(self) -> None:
        big = self.write("a.big", _big(_pack_entries(_logo())))
        image = tvp.decode_tvlogo_image(big)
        # 160x40 box + 4 px pad each side = 168x48, scaled x3 (MAX_UPSCALE) -> 504x144.
        self.assertEqual(image.size, (504, 144))
        self.assertEqual(image.mode, "RGBA")
        self.assertEqual(image.getpixel((0, 0))[3], 0)            # the pad stays transparent
        self.assertEqual(image.getpixel((252, 72)), (255, 255, 255, 255))

    def test_faded_layer_is_lifted_to_full_opacity(self) -> None:
        big = self.write("a.big", _big(_pack_entries(_logo(color=(255, 255, 255, 154)))))
        image = tvp.decode_tvlogo_image(big)
        self.assertEqual(image.getchannel("A").getextrema()[1], 255)

    def test_screen_layer_keeps_the_biggest_cluster(self) -> None:
        # 1920x1080 layer: the channel logo at the top right, a small badge far below.
        layer = Image.new("RGBA", (1920, 1080), (0, 0, 0, 0))
        layer.paste(Image.new("RGBA", (300, 80), (255, 255, 255, 255)), (1500, 60))
        layer.paste(Image.new("RGBA", (60, 60), (255, 255, 255, 255)), (1700, 900))
        big = self.write("a.big", _big(_pack_entries(layer)))
        image = tvp.decode_tvlogo_image(big)
        # 308x88 (300x80 + pad), longest side to 512.
        self.assertEqual(image.size, (512, round(88 * 512 / 308)))

    def test_fully_transparent_or_missing_logo(self) -> None:
        empty = self.write("e.big", _big(_pack_entries(Image.new("RGBA", (64, 64), (0, 0, 0, 0)))))
        self.assertIsNone(tvp.decode_tvlogo_image(empty))
        junk = self.write("j.big", _big([("2", b"not an image")]))
        self.assertIsNone(tvp.decode_tvlogo_image(junk))


class ResolveTests(_TempDirTest):
    def test_first_big_of_the_pack_is_rendered_and_cached(self) -> None:
        pack = self.tmp / "TVLogoGBD" / "BT SPORTS"
        self.write("TVLogoGBD/BT SPORTS/btHD_2.big", _big(_pack_entries(_logo(box=(0, 0, 100, 100)))))
        self.write("TVLogoGBD/BT SPORTS/BTHD_1.big", _big(_pack_entries(_logo())))
        first = tvp.resolve_tvlogo_preview_path(pack, self.cache)
        self.assertEqual(first.parent, self.cache)
        self.assertEqual(Image.open(first).size, (504, 144))     # BTHD_1, case-insensitive order
        mtime = first.stat().st_mtime_ns
        again = tvp.resolve_tvlogo_preview_path(pack, self.cache)
        self.assertEqual((again, again.stat().st_mtime_ns), (first, mtime))

    def test_changed_big_gets_a_new_png(self) -> None:
        big = self.write("p/a.big", _big(_pack_entries(_logo())))
        first = tvp.render_tvlogo_preview(big, self.cache)
        big.write_bytes(_big(_pack_entries(_logo(box=(0, 0, 50, 50)))))
        os.utime(big, ns=(big.stat().st_atime_ns, big.stat().st_mtime_ns + 10_000_000))
        second = tvp.render_tvlogo_preview(big, self.cache)
        self.assertNotEqual(first, second)

    def test_big_in_a_subfolder_is_used(self) -> None:
        self.write("pack/game/overlays/overlay_9105.big", _big(_pack_entries(_logo())))
        self.assertIsNotNone(tvp.resolve_tvlogo_preview_path(self.tmp / "pack", self.cache))

    def test_falls_back_to_the_render_thumbnail(self) -> None:
        self.write("pack/broken.big", b"BIG4junk")
        thumb = self.write("pack/render/thumbnail/Preview.jpg", b"jpg")
        self.assertEqual(tvp.resolve_tvlogo_preview_path(self.tmp / "pack", self.cache), thumb)

    def test_big_logo_wins_over_the_render_thumbnail(self) -> None:
        self.write("pack/a.big", _big(_pack_entries(_logo())))
        self.write("pack/render/thumbnail/Preview.jpg", b"jpg")
        self.assertEqual(tvp.resolve_tvlogo_preview_path(self.tmp / "pack", self.cache).parent, self.cache)

    def test_missing_or_empty_folder(self) -> None:
        self.assertIsNone(tvp.resolve_tvlogo_preview_path(self.tmp / "nope", self.cache))
        (self.tmp / "empty" / "game").mkdir(parents=True)
        self.assertIsNone(tvp.resolve_tvlogo_preview_path(self.tmp / "empty", self.cache))


class CopyTvlogoChoiceTests(_TempDirTest):
    def test_reports_the_file_it_installed(self) -> None:
        src = self.write("TVLogoGBD/BT/BTHD_1.big", b"one").parent
        self.write("TVLogoGBD/BT/BTHD_2.big", b"two")
        dst = self.tmp / "overlays"
        kind, chosen = copy_tvlogo_choice(src, dst)
        self.assertEqual(kind, "BTHD")
        self.assertIn(chosen.name, {"BTHD_1.big", "BTHD_2.big"})
        self.assertEqual((dst / "overlay_9105.big").read_bytes(), chosen.read_bytes())

    def test_default_folder_and_nothing_to_copy(self) -> None:
        src = self.write("FSW/TVLogo/overlay_9105.big", b"vanilla").parent
        self.assertEqual(copy_tvlogo_choice(src, self.tmp / "o"), ("default", src / "overlay_9105.big"))
        (self.tmp / "emptypack").mkdir()
        self.assertEqual(copy_tvlogo_choice(self.tmp / "emptypack", self.tmp / "o"), ("default", None))
        self.assertEqual(copy_tvlogo_choice(self.tmp / "missing", self.tmp / "o"), ("default", None))
        self.assertEqual(copy_tvlogo(src, self.tmp / "o"), "default")


class ComposedLogoTests(_TempDirTest):
    """Entry "2" unusable: the archive's movie (apt_render) is drawn instead."""

    def _entries(self) -> dict[str, bytes]:
        from tests.test_apt_render import AptBuilder, geometry, rect, two_tone
        builder = AptBuilder(1920, 1080)
        builder.image()                      # character 1 -> entry "2", the (empty) logo slot
        image = builder.image()              # character 2 -> entry "3", the texture really drawn
        shape = builder.shape()
        builder.place(0, shape, 1, matrix=(1, 0, 0, 1, 1600, 40))
        texture = two_tone(16, 8)
        return {"0": builder.build(), "2": _dds(Image.new("RGBA", (256, 128), (0, 0, 0, 0))),
                str(image + 1): _dds(texture),
                str(shape + 1): geometry((0xFFFFFFFF, image, (16 / 200, 0, 0, 8 / 60, 0, 0), rect(200, 60)))}

    def test_transparent_entry_2_falls_back_to_the_movie(self) -> None:
        big = self.write("pack/logo.big", _big(sorted(self._entries().items())))
        image = tvp.decode_tvlogo_image(big)
        self.assertIsNotNone(image)
        self.assertAlmostEqual(image.width / image.height, 208 / 68, places=1)

    def test_tiny_composition_is_rejected(self) -> None:
        entries = self._entries()
        entries["4"] = entries["4"][:16] + b"\0" * (len(entries["4"]) - 16)   # geometry with no fills
        big = self.write("pack/logo.big", _big(sorted(entries.items())))
        self.assertIsNone(tvp.decode_tvlogo_image(big))


if __name__ == "__main__":
    unittest.main()
