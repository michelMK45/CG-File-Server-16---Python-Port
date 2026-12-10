"""Read-only check of FIFA 16's .bh indexes: is a loose file really in use?

Each <archive>.big has a <archive>.bh ("ViV4"): header (magic, LE total size,
BE entry count, BE total size), then one 20-byte entry per BIG entry in the
same order (BE offset, BE size, BE uncompressed size, BE 64-bit hash) and a
20-byte trailer. The hash is djb2 over the lower-cased '/' path (verified
against every entry of the FIP test install, 2026-12-10). FIFA looks a path up
in the .bh first: a nonzero hash means "read it from the BIG"; Regen BH
(FifaLibrary16) zeroes the hash of every BIG entry that exists as a loose file
*at that moment*, which is what lets FIFA read our loose copy instead.

So a loose file that exists now but whose BIG entry still has its hash is
silently ignored ("shadowed"), e.g. per-slot camera files that Server 16
deletes between matches and were absent when the user ran Regen BH. Idea from
the FIFA Friends fork's loose_ui BH work (upstream item 9); this module never
writes a .bh.
"""

from __future__ import annotations

import struct
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path

BH_MAGIC = b"ViV4"
BIG_MAGICS = (b"BIG4", b"BIGF")
_MAX_DIRECTORY = 256 * 1024 * 1024
_MASK64 = (1 << 64) - 1


def bh_hash(name: str) -> int:
    value = 5381
    for byte in name.replace("\\", "/").lower().encode("ascii", errors="replace"):
        value = (value * 33 + byte) & _MASK64
    return value


def read_big_names(big: Path) -> list[str]:
    """Entry names of a BIG archive, in directory order ('/' separators)."""
    with Path(big).open("rb") as handle:
        header = handle.read(16)
        if len(header) != 16 or header[:4] not in BIG_MAGICS:
            raise ValueError(f"not a BIG archive: {big}")
        count, directory_end = struct.unpack_from(">II", header, 8)
        if count > 2_000_000 or not 16 <= directory_end <= _MAX_DIRECTORY:
            raise ValueError(f"unsupported BIG directory: {big}")
        table = handle.read(directory_end - 16)
    names, at = [], 0
    for _ in range(count):
        end = table.index(b"\0", at + 8)
        names.append(table[at + 8:end].decode("ascii", errors="replace").replace("\\", "/"))
        at = end + 1
    return names


def read_bh_hashes(bh: Path, count: int) -> list[int]:
    """The 64-bit hash of each of the count entries; ValueError if the .bh does not belong to a
    BIG with count entries (stale: FIFA ignores it until Regen BH)."""
    data = Path(bh).read_bytes()
    if len(data) < 16 or data[:4] != BH_MAGIC:
        raise ValueError("not a ViV4 index")
    (bh_count,) = struct.unpack_from(">I", data, 8)
    if bh_count != count or len(data) < 16 + 20 * count:
        raise ValueError(f"{bh_count} entries for a BIG with {count}")
    return [struct.unpack_from(">Q", data, 16 + i * 20 + 12)[0] for i in range(count)]


@dataclass
class ArchiveIndex:
    name: str
    entries: list[str]
    hashes: list[int]


@dataclass
class BhReport:
    archives: int = 0
    entries: int = 0
    stale: list[str] = field(default_factory=list)          # "<archive>: reason"
    shadowed: list[tuple[str, str]] = field(default_factory=list)   # (archive, entry): loose file ignored
    released_missing: list[tuple[str, str]] = field(default_factory=list)  # hash zeroed, no loose file
    seconds: float = 0.0

    @property
    def needs_regen(self) -> bool:
        return bool(self.stale or self.shadowed)

    def summary(self) -> str:
        text = (f"BH check: {self.archives} archive(s), {self.entries} entries, "
                f"{len(self.shadowed)} loose file(s) not in use, {len(self.stale)} stale index(es), "
                f"{len(self.released_missing)} released entr(ies) with no loose file, {self.seconds:.1f} s")
        details = [f"  not in use (FIFA reads the {archive} copy): {name}" for archive, name in self.shadowed[:20]]
        if len(self.shadowed) > 20:
            details.append(f"  ... {len(self.shadowed) - 20} more")
        details += [f"  stale: {line}" for line in self.stale]
        return "\n".join([text, *details])


class BhIndex:
    """Every BIG directory + .bh hashes of a game folder, loaded once and
    reloaded when any .big/.bh changes (size or mtime)."""

    def __init__(self, game_dir: Path) -> None:
        self.game_dir = Path(game_dir)
        self.archives: list[ArchiveIndex] = []
        self.stale: list[str] = []
        self._by_name: dict[str, tuple[ArchiveIndex, int]] = {}
        self._signature: tuple = ()
        self._lock = threading.Lock()

    def _current_signature(self) -> tuple:
        rows = []
        for path in sorted(self.game_dir.glob("*.big")) + sorted(self.game_dir.glob("*.bh")):
            try:
                info = path.stat()
                rows.append((path.name.casefold(), info.st_size, info.st_mtime_ns))
            except OSError:
                continue
        return tuple(rows)

    def refresh(self) -> None:
        with self._lock:
            signature = self._current_signature()
            if signature == self._signature:
                return
            archives, stale, by_name = [], [], {}
            for big in sorted(self.game_dir.glob("*.big")):
                bh = big.with_suffix(".bh")
                try:
                    names = read_big_names(big)
                except (OSError, ValueError) as exc:
                    stale.append(f"{big.name}: unreadable BIG ({exc})")
                    continue
                if not bh.is_file():
                    stale.append(f"{bh.name}: missing")
                    continue
                try:
                    hashes = read_bh_hashes(bh, len(names))
                except (OSError, ValueError) as exc:
                    stale.append(f"{bh.name}: {exc}")
                    continue
                wrong = sum(1 for name, value in zip(names, hashes) if value and value != bh_hash(name))
                if wrong:
                    stale.append(f"{bh.name}: {wrong} entr(ies) do not match {big.name}")
                    continue
                archive = ArchiveIndex(big.name, names, hashes)
                archives.append(archive)
                for position, name in enumerate(names):
                    by_name.setdefault(name.casefold(), (archive, position))
            self.archives, self.stale, self._by_name = archives, stale, by_name
            self._signature = signature

    def lookup(self, relative: str) -> tuple[str, bool] | None:
        """(archive, released) for a game-relative path inside a BIG, None if in no BIG."""
        found = self._by_name.get(relative.replace("\\", "/").casefold())
        if found is None:
            return None
        archive, position = found
        return archive.name, archive.hashes[position] == 0

    def scan(self) -> BhReport:
        """Full check: every BIG entry against the loose file of the same path."""
        started = time.monotonic()
        self.refresh()
        report = BhReport(archives=len(self.archives), stale=list(self.stale))
        for archive in self.archives:
            report.entries += len(archive.entries)
            for name, value in zip(archive.entries, archive.hashes):
                exists = (self.game_dir / name).is_file()
                if value and exists:
                    report.shadowed.append((archive.name, name))
                elif not value and not exists:
                    report.released_missing.append((archive.name, name))
        report.seconds = time.monotonic() - started
        return report

    def shadowed_among(self, predicate) -> list[tuple[str, str]]:
        """(archive, entry) for BIG entries matching predicate(name) whose loose file
        exists but is not in use. Cheap: only the matching entries are stat'ed."""
        self.refresh()
        result = []
        for archive in self.archives:
            for name, value in zip(archive.entries, archive.hashes):
                if value and predicate(name) and (self.game_dir / name).is_file():
                    result.append((archive.name, name))
        return result


def slot_predicate(injid: str):
    """BIG entries Server 16 rewrites per match for engine slot injid (176/261):
    stadium meshes/textures, glares, crowd, cameras... any data/ name carrying
    _<injid> in its file name, outside the UI art folders."""
    token = f"_{injid}"

    def matches(name: str) -> bool:
        lowered = name.casefold()
        return (lowered.startswith(("data/sceneassets/", "data/bcdata/"))
                and token in lowered.rsplit("/", 1)[-1])
    return matches
