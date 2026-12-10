from __future__ import annotations

import struct
import tempfile
import unittest
import zlib
from pathlib import Path
from types import SimpleNamespace

from server16_py import stadium_runtime
from server16_py.big4_extractor import extract_game_files, unchunk
from server16_py.file_tools import SLOT_CAM_NAMES


def chunkzip(payload: bytes, align: int = 16) -> bytes:
    """A one-chunk raw-deflate chunkzip entry, as FIFA 16 stores small files in its BIGs."""
    comp = zlib.compressobj(9, zlib.DEFLATED, -15)
    body = comp.compress(payload) + comp.flush()
    head = b"chunkzip" + struct.pack(">5I", 2, len(payload), 0x10000, 1, align)
    p = (len(head) + 8 + align - 1) // align * align
    out = bytearray(head)
    out += b"\0" * (p - 8 - len(out))
    out += struct.pack(">II", len(body), 1)
    out += body
    return bytes(out)


def build_big4(path: Path, entries: list[tuple[str, bytes]]) -> None:
    index = b"".join(struct.pack(">II", 0, 0) + n.encode() + b"\0" for n, _ in entries)
    start = 16 + len(index)
    head_index = bytearray()
    blobs = bytearray()
    for name, data in entries:
        head_index += struct.pack(">II", start + len(blobs), len(data)) + name.encode() + b"\0"
        blobs += data
    path.write_bytes(b"BIG4" + struct.pack(">I", 0) + struct.pack(">II", len(entries), start) + head_index + blobs)


class UnchunkTests(unittest.TestCase):
    def test_round_trip(self) -> None:
        payload = bytes(range(256)) * 5
        self.assertEqual(unchunk(chunkzip(payload)), payload)

    def test_plain_data_is_returned_as_is(self) -> None:
        self.assertEqual(unchunk(b"\x18\0\0\0plain"), b"\x18\0\0\0plain")

    def test_wrong_size_raises(self) -> None:
        bad = bytearray(chunkzip(b"abc" * 50))
        struct.pack_into(">I", bad, 12, 999)
        with self.assertRaises(ValueError):
            unchunk(bytes(bad))


class ExtractGameFilesTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.exedir = Path(self._tmp.name)
        self.dest = self.exedir / "FSW" / "bcdata" / "camera"

    def test_writes_decompressed_entries_and_skips_present_ones(self) -> None:
        build_big4(self.exedir / "data_front_end.big", [
            ("data/bcdata/camera/bcstadiumcams_176.dat", chunkzip(b"vanilla 176" * 20)),
            ("data/bcdata/camera/bcgameplay_176.dat", b"plain gameplay"),
            ("data/bcdata/camera/bcstadiumcams_999.dat", b"other"),
        ])
        written = extract_game_files(self.exedir, [
            "data/bcdata/camera/bcstadiumcams_176.dat",
            "data/bcdata/camera/bcgameplay_176.dat",
            "data/bcdata/camera/bcgameplay_261.dat",
        ], self.dest)
        self.assertEqual(sorted(written), ["bcgameplay_176.dat", "bcstadiumcams_176.dat"])
        self.assertEqual((self.dest / "bcstadiumcams_176.dat").read_bytes(), b"vanilla 176" * 20)
        self.assertEqual((self.dest / "bcgameplay_176.dat").read_bytes(), b"plain gameplay")
        self.assertFalse((self.dest / "bcgameplay_261.dat").exists())
        self.assertEqual(sorted(p.name for p in self.dest.iterdir()), ["bcgameplay_176.dat", "bcstadiumcams_176.dat"])
        (self.dest / "bcgameplay_176.dat").write_bytes(b"kept")
        extract_game_files(self.exedir, ["data/bcdata/camera/bcgameplay_176.dat"], self.dest)
        self.assertEqual((self.dest / "bcgameplay_176.dat").read_bytes(), b"kept")

    def test_searches_the_other_bigs_too(self) -> None:
        build_big4(self.exedir / "data_front_end.big", [("data/other.dat", b"x")])
        build_big4(self.exedir / "data_patch.big", [("data/bcdata/camera/bcgameplay_261.dat", b"patched")])
        written = extract_game_files(self.exedir, ["data/bcdata/camera/bcgameplay_261.dat"], self.dest)
        self.assertEqual(written, ["bcgameplay_261.dat"])
        self.assertEqual((self.dest / "bcgameplay_261.dat").read_bytes(), b"patched")


class EnsureVanillaSlotCamsTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.exedir = Path(self._tmp.name)
        self.lines: list[str] = []
        self.app = SimpleNamespace(exedir=self.exedir, log=self.lines.append)
        stadium_runtime._SLOT_CAMS_CHECKED.discard(str(self.exedir).lower())
        self.addCleanup(stadium_runtime._SLOT_CAMS_CHECKED.discard, str(self.exedir).lower())

    def test_extracts_all_four_originals_once_per_session(self) -> None:
        build_big4(self.exedir / "data_front_end.big", [
            (f"data/bcdata/camera/{name}", chunkzip(name.encode() * 8)) for name in SLOT_CAM_NAMES
        ])
        restore_dir = stadium_runtime.ensure_vanilla_slot_cams(self.app)
        self.assertEqual(restore_dir, self.exedir / "FSW" / "bcdata" / "camera")
        for name in SLOT_CAM_NAMES:
            self.assertEqual((restore_dir / name).read_bytes(), name.encode() * 8)
        self.assertEqual(len(self.lines), 1)
        self.assertIn("game originals saved", self.lines[0])
        (self.exedir / "data_front_end.big").unlink()
        stadium_runtime.ensure_vanilla_slot_cams(self.app)
        self.assertEqual(len(self.lines), 1)

    def test_missing_originals_are_logged_and_left_to_the_delete_path(self) -> None:
        restore_dir = stadium_runtime.ensure_vanilla_slot_cams(self.app)
        self.assertFalse(restore_dir.exists())
        self.assertEqual(len(self.lines), 1)
        self.assertIn("no game original", self.lines[0])


if __name__ == "__main__":
    unittest.main()
