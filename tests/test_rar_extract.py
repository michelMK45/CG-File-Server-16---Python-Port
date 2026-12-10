"""rar_extract: RAR4/RAR5 header listing, staged extraction, size+CRC checks.

The archives are built here, stored (uncompressed), so the tests need no RAR
tool; the end-to-end cases run only where UnRAR / 7-Zip / bsdtar exist."""

from __future__ import annotations

import struct
import subprocess
import tempfile
import unittest
import zipfile
import zlib
from pathlib import Path
from unittest import mock

from server16_py import rar_extract
from server16_py.file_tools import extract_archive
from server16_py.rar_extract import RarMember, extract_rar, find_rar_tools, list_rar_members, verify_stage


def _crc(data: bytes) -> int:
    return zlib.crc32(data) & 0xFFFFFFFF


# ----------------------------------------------------------------- RAR4 builder


def _rar4_unicode(name: str) -> tuple[bytes, bytes]:
    """Plain part + FHD_UNICODE encoding using mode 2 (full 16-bit) only."""
    plain = name.encode("ascii", errors="replace")
    encoded = bytearray([0])  # high byte
    chars = [ord(c) for c in name]
    for i in range(0, len(chars), 4):
        group = chars[i:i + 4]
        flags = 0
        for j in range(4):
            flags = (flags << 2) | (2 if j < len(group) else 0)
        encoded.append(flags)
        for c in group:
            encoded += struct.pack("<H", c)
    return plain, bytes(encoded)


def _rar4_block(kind: int, flags: int, body: bytes) -> bytes:
    header = struct.pack("<BHH", kind, flags, 7 + len(body)) + body
    return struct.pack("<H", zlib.crc32(header) & 0xFFFF) + header


def build_rar4(entries: list[tuple[str, bytes | None]]) -> bytes:
    out = bytearray(rar_extract.RAR4_SIGNATURE)
    out += _rar4_block(0x73, 0, b"\0" * 6)
    for name, data in entries:
        flags = 0x8000
        if data is None:
            flags |= 0x00E0
            payload = b""
            attributes = 0x10
        else:
            payload = data
            attributes = 0x20
        if name.isascii():
            raw = name.encode("ascii")
        else:
            plain, encoded = _rar4_unicode(name)
            raw = plain + b"\0" + encoded
            flags |= 0x0200
        body = struct.pack("<IIBIIBBHI", len(payload), len(payload), 2, _crc(payload), 0x5A000000,
                           29, 0x30, len(raw), attributes) + raw
        out += _rar4_block(0x74, flags, body) + payload
    out += _rar4_block(0x7B, 0x4000, b"")
    return bytes(out)


# ----------------------------------------------------------------- RAR5 builder


def _vint(value: int) -> bytes:
    out = bytearray()
    while True:
        byte = value & 0x7F
        value >>= 7
        if value:
            out.append(byte | 0x80)
        else:
            out.append(byte)
            return bytes(out)


def _rar5_header(body: bytes) -> bytes:
    sized = _vint(len(body)) + body
    return struct.pack("<I", _crc(sized)) + sized


def build_rar5(entries: list[tuple[str, bytes | None]]) -> bytes:
    out = bytearray(rar_extract.RAR5_SIGNATURE)
    out += _rar5_header(_vint(1) + _vint(0) + _vint(0))
    for name, data in entries:
        raw = name.encode("utf-8")
        payload = b"" if data is None else data
        file_flags = 0x0001 if data is None else 0x0004
        fields = _vint(file_flags) + _vint(len(payload)) + _vint(0x10 if data is None else 0x20)
        if data is not None:
            fields += struct.pack("<I", _crc(payload))
        fields += _vint(0) + _vint(0) + _vint(len(raw)) + raw
        out += _rar5_header(_vint(2) + _vint(0x0002) + _vint(len(payload)) + fields) + payload
    out += _rar5_header(_vint(5) + _vint(0) + _vint(0))
    return bytes(out)


ENTRIES = [
    ("Estadio Ñandú", None),
    ("Estadio Ñandú/model.rx3", bytes(range(256)) * 40),
    ("Estadio Ñandú/sub/texture_day.rx3", b"day texture " * 500),
    ("Estadio Ñandú/empty.txt", b""),
]


class _TempDir(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def write(self, name: str, data: bytes) -> Path:
        path = self.root / name
        path.write_bytes(data)
        return path


class ListMembersTests(_TempDir):
    def check(self, archive: Path) -> None:
        members = list_rar_members(archive)
        self.assertEqual([m.name.replace("\\", "/") for m in members], [name for name, _ in ENTRIES])
        for member, (_name, data) in zip(members, ENTRIES):
            self.assertEqual(member.is_dir, data is None)
            self.assertFalse(member.is_link)
            if data is not None:
                self.assertEqual(member.size, len(data))
                self.assertEqual(member.crc, _crc(data))

    def test_rar4_names_sizes_crc_and_unicode_names(self) -> None:
        self.check(self.write("v4.rar", build_rar4(ENTRIES)))

    def test_rar5_names_sizes_crc(self) -> None:
        self.check(self.write("v5.rar", build_rar5(ENTRIES)))

    def test_rar3_unicode_run_modes(self) -> None:
        # Mode 3 copies bytes from the plain name: 0x02 -> 4 as-is, then
        # 0x80 with correction 1 -> 2 more, each byte + 1.
        plain = b"ABCDEF"
        encoded = bytes([0x00, 0b11_11_00_00, 0x02, 0x80, 0x01])
        self.assertEqual(rar_extract._rar3_unicode_name(plain, encoded), "ABCDFG")

    def test_rar5_multivolume_and_encrypted_headers_are_not_listed(self) -> None:
        sig = rar_extract.RAR5_SIGNATURE
        volume = sig + _rar5_header(_vint(1) + _vint(0) + _vint(0x0001))
        encrypted = sig + _rar5_header(_vint(4) + _vint(0) + _vint(0))
        for data in (volume, encrypted):
            with self.assertRaises(rar_extract.RarFormatError):
                list_rar_members(self.write("x.rar", data))

    def test_rar4_encrypted_headers_are_not_listed(self) -> None:
        data = rar_extract.RAR4_SIGNATURE + _rar4_block(0x73, 0x0080, b"\0" * 6)
        with self.assertRaises(rar_extract.RarFormatError):
            list_rar_members(self.write("x.rar", data))

    def test_garbage_is_not_a_rar(self) -> None:
        with self.assertRaises(rar_extract.RarFormatError):
            list_rar_members(self.write("x.rar", b"PK\x03\x04 not a rar"))

    def test_damaged_header_raises_format_error(self) -> None:
        data = build_rar5(ENTRIES)
        with self.assertRaises(rar_extract.RarFormatError):
            list_rar_members(self.write("x.rar", data[:40]))


class VerifyStageTests(_TempDir):
    def stage_with(self, files: dict[str, bytes]) -> Path:
        stage = self.root / "stage"
        for name, data in files.items():
            path = stage / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
        stage.mkdir(exist_ok=True)
        return stage

    def members(self) -> list[RarMember]:
        return [RarMember("a/x.bin", 5, _crc(b"12345")), RarMember("a", None, None, is_dir=True)]

    def test_matching_output_is_verified(self) -> None:
        stage = self.stage_with({"a/x.bin": b"12345"})
        self.assertIn("size+CRC verified", verify_stage(stage, self.members()))

    def test_truncated_member_is_rejected(self) -> None:
        stage = self.stage_with({"a/x.bin": b"123"})
        with self.assertRaisesRegex(RuntimeError, "incomplete"):
            verify_stage(stage, self.members())

    def test_corrupt_member_is_rejected(self) -> None:
        stage = self.stage_with({"a/x.bin": b"12346"})
        with self.assertRaisesRegex(RuntimeError, "CRC"):
            verify_stage(stage, self.members())

    def test_missing_member_is_rejected(self) -> None:
        stage = self.stage_with({"a/other.bin": b"zz"})
        with self.assertRaisesRegex(RuntimeError, "missing"):
            verify_stage(stage, self.members())

    def test_member_spelled_differently_is_matched_by_content(self) -> None:
        stage = self.stage_with({"a/x_renamed.bin": b"12345"})
        self.assertIn("verified", verify_stage(stage, self.members()))

    def test_unknown_headers_accept_non_empty_output_unverified(self) -> None:
        stage = self.stage_with({"x.bin": b"1"})
        self.assertIn("not verified", verify_stage(stage, None))

    def test_empty_output_is_rejected(self) -> None:
        with self.assertRaisesRegex(RuntimeError, "no files"):
            verify_stage(self.stage_with({}), [])

    def test_junction_in_output_is_rejected(self) -> None:
        stage = self.stage_with({"x.bin": b"1"})
        target = self.root / "outside"
        target.mkdir()
        made = subprocess.run(["cmd", "/c", "mklink", "/J", str(stage / "link"), str(target)],
                              capture_output=True)
        if made.returncode != 0:
            self.skipTest("cannot create a junction here")
        with self.assertRaisesRegex(RuntimeError, "link"):
            verify_stage(stage, None)


def _fake_tool(outputs: list[dict[str, bytes] | None]):
    """subprocess.run stand-in: each call writes the next output into the stage
    (the last argument of a bsdtar command is the stage), None = exit code 2."""
    calls = iter(outputs)

    def run(command, **_kwargs):
        output = next(calls)
        if output is None:
            return subprocess.CompletedProcess(command, 2, "", "simulated failure")
        stage = Path(command[-1])
        for name, data in output.items():
            path = stage / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
        return subprocess.CompletedProcess(command, 0, "", "")
    return run


class ExtractRarTests(_TempDir):
    def setUp(self) -> None:
        super().setUp()
        self.archive = self.write("pack.rar", build_rar5([("p/model.rx3", b"MODEL" * 100)]))
        self.dest = self.root / "dest"
        self.dest.mkdir()
        self.good = {"p/model.rx3": b"MODEL" * 100}
        self.tools = [("tar", "first.exe"), ("tar", "second.exe")]

    def leftovers(self) -> list[str]:
        return sorted(p.name for p in self.root.iterdir() if p.name.startswith("rar_stage_"))

    def test_bad_output_from_one_tool_falls_through_to_the_next(self) -> None:
        truncated = {"p/model.rx3": b"MODEL"}
        with mock.patch.object(rar_extract.subprocess, "run", _fake_tool([truncated, self.good])):
            summary = extract_rar(self.archive, self.dest, tools=self.tools)
        self.assertIn("size+CRC verified", summary)
        self.assertEqual((self.dest / "p/model.rx3").read_bytes(), self.good["p/model.rx3"])
        self.assertEqual(self.leftovers(), [])

    def test_every_tool_failing_raises_with_each_reason_and_leaves_dest_empty(self) -> None:
        with mock.patch.object(rar_extract.subprocess, "run", _fake_tool([None, {"p/model.rx3": b"x"}])):
            with self.assertRaisesRegex(RuntimeError, r"simulated failure.*incomplete"):
                extract_rar(self.archive, self.dest, tools=self.tools)
        self.assertEqual(list(self.dest.iterdir()), [])
        self.assertEqual(self.leftovers(), [])

    def test_no_tool_found_says_what_to_install(self) -> None:
        with self.assertRaisesRegex(RuntimeError, "WinRAR or 7-Zip"):
            extract_rar(self.archive, self.dest, tools=[])

    def test_unsafe_member_path_is_refused_before_extraction(self) -> None:
        archive = self.write("evil.rar", build_rar5([("../outside.txt", b"x")]))
        with mock.patch.object(rar_extract.subprocess, "run") as run:
            with self.assertRaisesRegex(RuntimeError, "unsafe path"):
                extract_rar(archive, self.dest, tools=self.tools)
        run.assert_not_called()

    def test_progress_reports_start_and_end(self) -> None:
        seen = []
        with mock.patch.object(rar_extract.subprocess, "run", _fake_tool([self.good])):
            extract_rar(self.archive, self.dest, lambda *a: seen.append(a), tools=self.tools[:1])
        self.assertEqual(seen[0][:2], (0, 1))
        self.assertEqual(seen[-1][:2], (1, 1))


class RealToolTests(_TempDir):
    """Each RAR tool installed here must extract both formats built above."""

    def test_installed_tools_extract_rar4_and_rar5(self) -> None:
        tools = find_rar_tools()
        if not tools:
            self.skipTest("no RAR tool installed")
        for label, data in (("v4", build_rar4(ENTRIES)), ("v5", build_rar5(ENTRIES))):
            archive = self.write(f"{label}.rar", data)
            for tool in tools:
                with self.subTest(format=label, tool=tool[0]):
                    dest = self.root / f"{label}_{tool[0]}"
                    summary = extract_rar(archive, dest, tools=[tool])
                    self.assertIn("verified", summary)
                    self.assertNotIn("not verified", summary)
                    for name, content in ENTRIES:
                        if content is not None:
                            self.assertEqual((dest / name).read_bytes(), content)


class ExtractArchiveTests(_TempDir):
    def test_zip_summary(self) -> None:
        archive = self.root / "pack.zip"
        with zipfile.ZipFile(archive, "w") as zf:
            zf.writestr("p/", "")
            zf.writestr("p/a.txt", "a")
        self.assertEqual(extract_archive(archive, self.root / "out"), "zip, 1 file(s), CRC verified")

    def test_rar_goes_through_rar_extract(self) -> None:
        archive = self.write("pack.rar", b"")
        with mock.patch("server16_py.file_tools.extract_rar", return_value="UnRAR, ok") as extract:
            self.assertEqual(extract_archive(archive, self.root / "out"), "UnRAR, ok")
        extract.assert_called_once()


if __name__ == "__main__":
    unittest.main()
