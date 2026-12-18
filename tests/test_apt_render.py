from __future__ import annotations

import struct
import unittest

from PIL import Image

from server16_py import apt_render
from tests.test_tvlogo_preview import _big, _dds

SIG = 0x09876543


class AptBuilder:
    """A synthetic 64-bit Apt movie in the layout apt_render documents: a
    movie (character 0) whose single frame places sprites/shapes."""

    def __init__(self, width: int = 640, height: int = 360) -> None:
        self.data = bytearray(b"Apt Data:1:7:8\x1a".ljust(0x40, b"\0"))
        self.width, self.height = width, height
        self.chars: list[int] = [0]          # pointers; 0 = the movie, patched in build()
        self.frames: dict[int, list[bytes]] = {0: []}

    def _alloc(self, blob: bytes) -> int:
        self.data += b"\0" * (-len(self.data) % 8)
        offset = len(self.data)
        self.data += blob
        return offset

    def image(self) -> int:
        char_id = len(self.chars)
        self.chars.append(self._alloc(struct.pack("<QQQQQ", 7, SIG, 0, 0, char_id)))
        return char_id

    def shape(self) -> int:
        char_id = len(self.chars)
        self.chars.append(self._alloc(struct.pack("<QQ4fQ", 1, SIG, 0, 0, 0, 0, char_id)))
        return char_id

    def sprite(self) -> int:
        char_id = len(self.chars)
        self.chars.append(-1)                # placeholder, written in build()
        self.frames[char_id] = []
        return char_id

    def place(self, parent: int, char_id: int, depth: int, matrix=(1, 0, 0, 1, 0, 0),
              flags: int = 0x06, mult: int = 0xFFFFFFFF, add: int = 0) -> None:
        item = struct.pack("<QIii6fII", 3, flags, depth, char_id, *matrix, mult, add).ljust(72, b"\0")
        self.frames[parent].append(item)

    def _frame(self, items: list[bytes]) -> int:
        pointers = [self._alloc(item) for item in items]
        array = self._alloc(b"".join(struct.pack("<Q", p) for p in pointers) or b"\0" * 8)
        return self._alloc(struct.pack("<QQ", len(items), array))

    def build(self) -> bytes:
        for char_id, items in self.frames.items():
            if char_id == 0:
                continue
            frame = self._frame(items)
            self.chars[char_id] = self._alloc(struct.pack("<QQQQQQ", 5, SIG, 0, 0, 1, frame))
        movie_frame = self._frame(self.frames[0])
        table = self._alloc(b"\0" * (8 * len(self.chars)))
        movie = self._alloc(struct.pack("<QQQQQQQQQII", 9, SIG, 0, 0, 1, movie_frame, 0,
                                        len(self.chars), table, self.width, self.height))
        self.chars[0] = movie
        for i, pointer in enumerate(self.chars):
            struct.pack_into("<Q", self.data, table + 8 * i, pointer)
        return bytes(self.data)


def geometry(*fills) -> bytes:
    """A geometry block; each fill = (color ARGB, texture id, matrix, [(x, y) * 3n])."""
    body = bytearray(16)
    for color, texture, matrix, points in fills:
        record = bytearray(0x28)
        struct.pack_into("<II", record, 0, color, texture)
        struct.pack_into("<6f", record, 0x10, *matrix)
        record += struct.pack("<II", len(points) // 3, 0x40)
        for x, y in points:
            record += struct.pack("<2f", x, y) + b"\0" * 24
        body += record
    struct.pack_into("<I", body, 0, len(body))
    return bytes(body)


def rect(width: float, height: float) -> list[tuple[float, float]]:
    return [(0, 0), (width, 0), (width, height), (0, 0), (width, height), (0, height)]


def two_tone(width: int = 8, height: int = 8) -> Image.Image:
    image = Image.new("RGBA", (width, height), (220, 20, 20, 255))
    image.paste(Image.new("RGBA", (width // 2, height), (20, 20, 220, 255)), (width // 2, 0))
    return image


def bar_movie(width: float = 400, height: float = 40, at=(100, 50), texture: Image.Image | None = None,
              extra=None) -> dict[str, bytes]:
    """Entries of an archive whose movie draws one textured `width` x `height`
    bar at `at` (through a sprite); `extra(builder, sprite)` adds placements."""
    builder = AptBuilder()
    image = builder.image()
    shape = builder.shape()
    sprite = builder.sprite()
    builder.place(sprite, shape, 1)
    builder.place(0, sprite, 1, matrix=(1, 0, 0, 1, *at), flags=0x26)
    if extra is not None:
        extra(builder, sprite)
    texture = texture or two_tone()
    tex_matrix = (texture.width / width, 0, 0, texture.height / height, 0, 0)
    entries = {"0": builder.build(), str(image + 1): _dds(texture),
               str(shape + 1): geometry((0xFFFFFFFF, image, tex_matrix, rect(width, height)))}
    return entries


class GeometryTests(unittest.TestCase):
    def test_parses_fills(self) -> None:
        block = geometry((0xFFFFFFFF, 3, (0.5, 0, 0, 0.25, 1, 2), rect(10, 4)),
                         (0xFF00FF00, 0, (1, 0, 0, 1, 0, 0), rect(5, 5)))
        self.assertTrue(apt_render.is_geometry(block))
        fills = apt_render.parse_geometry(block)
        self.assertEqual([(f.color, f.texture, len(f.triangles)) for f in fills],
                         [(0xFFFFFFFF, 3, 2), (0xFF00FF00, 0, 2)])
        self.assertEqual(fills[0].matrix, (0.5, 0, 0, 0.25, 1, 2))

    def test_textures_and_movies_are_not_geometry(self) -> None:
        self.assertFalse(apt_render.is_geometry(_dds(two_tone())))
        self.assertFalse(apt_render.is_geometry(b"Apt Data:1:7:8" + b"\0" * 80))


class RenderTests(unittest.TestCase):
    def test_draws_the_bar_where_the_movie_places_it(self) -> None:
        canvas = apt_render.render_entries(bar_movie())
        self.assertEqual(canvas.size, (640, 360))
        self.assertEqual(canvas.getchannel("A").getbbox(), (100, 50, 500, 90))
        self.assertEqual(canvas.getpixel((150, 70))[:3], (220, 20, 20))   # left half of the texture
        self.assertEqual(canvas.getpixel((450, 70))[:3], (20, 20, 220))   # right half

    def test_clip_layers_and_invisible_pieces_are_skipped(self) -> None:
        def extra(builder, sprite):
            mask = builder.shape()
            builder.place(sprite, mask, 2, matrix=(1, 0, 0, 1, 0, 200), flags=0x46)
            hidden = builder.shape()
            builder.place(sprite, hidden, 3, matrix=(1, 0, 0, 1, 0, 100), flags=0x0E, mult=0x00FFFFFF)
        entries = bar_movie(extra=extra)
        for char_id in (4, 5):   # the mask and hidden shapes get the bar's geometry
            entries[str(char_id + 1)] = entries["3"]
        canvas = apt_render.render_entries(entries)
        self.assertEqual(canvas.getchannel("A").getbbox(), (100, 50, 500, 90))

    def test_colour_transform_tints(self) -> None:
        builder = AptBuilder()
        shape = builder.shape()
        builder.place(0, shape, 1, matrix=(1, 0, 0, 1, 10, 10), flags=0x0E, mult=0xFF000000, add=0x00FF00)
        entries = {"0": builder.build(),
                   str(shape + 1): geometry((0xFFFFFFFF, 0, (1, 0, 0, 1, 0, 0), rect(20, 20)))}
        canvas = apt_render.render_entries(entries)
        self.assertEqual(canvas.getpixel((15, 15)), (0, 255, 0, 255))

    def test_pieces_off_screen_are_dropped(self) -> None:
        canvas = apt_render.render_entries(bar_movie(at=(5000, 50)))
        self.assertIsNone(canvas)

    def test_a_sprite_placing_itself_terminates(self) -> None:
        builder = AptBuilder()
        sprite = builder.sprite()
        builder.place(sprite, sprite, 1)
        builder.place(0, sprite, 1)
        self.assertIsNone(apt_render.render_entries({"0": builder.build()}))

    def test_malformed_movies_draw_nothing(self) -> None:
        good = bar_movie()["0"]
        for bad in (b"", b"junk", b"Apt Data:1:7:8" + b"\0" * 64, good[:len(good) // 2]):
            self.assertIsNone(apt_render.render_entries({"0": bad}))

    def test_render_big_reads_the_archive(self) -> None:
        import tempfile
        from pathlib import Path
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "overlay_9002.big"
            path.write_bytes(_big(sorted(bar_movie().items())))
            canvas = apt_render.render_big(path)
        self.assertEqual(canvas.getchannel("A").getbbox(), (100, 50, 500, 90))


if __name__ == "__main__":
    unittest.main()
