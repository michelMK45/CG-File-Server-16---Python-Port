"""Third-party FIFA 16 mods next to fifa16.exe that CGFS16 can work with ("extender" mods).

**dinput8 "Line 9" (L9)**: a dinput8.dll proxy that code-patches fifa16.exe at startup from
``dinput8_L9.ini``. Two of its sections replace CGFS16's own substitution hook
(``substitution_runtime.py``) when it is installed and the user has not chosen legacy mode:

- ``[Wechsel]`` (L9-39) ``Anzahl``: substitutions per team and match, set while FIFA builds the
  match (both teams, every mode). ``Erzwingen`` is left as the user's file has it.
- ``[Ersatzbank]`` (L9-38) ``Bank``: substitutes on the bench, 7 (original) .. 12. More than 7 needs
  SubsOn's ``data\\ant.cbac``; without it L9 keeps 7. ``MinSpieler`` is never touched.

L9 reads the ini ONCE, when FIFA starts, and writes what it applied to ``dinput8_L9.log`` (German),
so CGFS16 only edits the ini while FIFA is closed and reads the log back to show what was applied.
CGFS16 never writes FIFA memory for this.

L9 lives either as ``dinput8.dll`` in the game folder, or as a renamed ``plugins\\*.asi`` loaded by
the winmm.dll Plugin Loader (its DllMain does all the work; ini and log sit next to the dll file).
The second form is how it runs next to **Expanded World Career** (``fifa16_fixes``), whose own
``dinput8.dll`` already ports most of L9 but has no per-match substitution count: there only L9's
``[Wechsel]`` stays on, and the bench belongs to ``fifa16_fixes.ini`` ``[bench] enable/size``
(its fix 52, a port of L9-38), so L9's ``[Ersatzbank]`` is switched off when CGFS16 saves.

The ini is hand-commented, has repeated keys (``A=1`` / ``A=4``...) and inline ``;`` comments, so it
is edited as text, line by line (configparser / SessionIniFile would reorder or reject it).

**SERVER16_Subs** (``plugins\\SERVER16_Subs.asi``, ours, source in ``subs_plugin/``): the same
substitution patch as L9's ``[Wechsel]`` (byte-identical), alone, with an English ini/log
(``[Substitutions] Enabled/Count/Force``). When it is installed it owns the substitutions: CGFS16
writes ``Count`` there and switches L9's ``[Wechsel]`` off, so only one of them patches the game. The
bench stays with World Career (``fifa16_fixes.ini``) or L9 (``[Ersatzbank]``), whichever is there.

**Gameplay Extender** (``Gameplay_Extender.dll``, loaded by ``XInput9_1_0.dll``): only detected and
reported; CGFS16 does not configure it.
"""
from __future__ import annotations

import os
import re
from dataclasses import dataclass
from pathlib import Path

L9_DLL_NAME = "dinput8.dll"
L9_INI_NAME = "dinput8_L9.ini"
L9_LOG_NAME = "dinput8_L9.log"
L9_BACKUP_SUFFIX = ".cgfs16.bak"
GAMEPLAY_EXTENDER_DLL_NAME = "Gameplay_Extender.dll"
GAMEPLAY_EXTENDER_LOG_NAME = "Gameplay_Extender.log"
PLUGINS_DIR_NAME = "plugins"

# Expanded World Career Mode's dinput8.dll ("fifa16_fixes", MSVC, English log).
WC_INI_NAME = "fifa16_fixes.ini"
WC_LOG_NAME = "fifa16_fixes.log"
WC_BENCH_SECTION = "bench"

# Our own plugin (server16_py/subs_plugin/SERVER16_Subs.cpp), loaded by the winmm.dll Plugin Loader.
SUBS_PLUGIN_NAME = "SERVER16_Subs.asi"
SUBS_PLUGIN_INI_NAME = "SERVER16_Subs.ini"
SUBS_PLUGIN_LOG_NAME = "SERVER16_Subs.log"
SUBS_PLUGIN_SECTION = "Substitutions"
SUBS_PLUGIN_DEFAULT_COUNT = 5
# Must stay equal to kDefaultIni in SERVER16_Subs.cpp (tests/test_l9_extender.py checks it).
SUBS_PLUGIN_DEFAULT_INI = (
    "; SERVER16_Subs.asi - substitutions per team and match for FIFA 16 (CG File Server 16).\r\n"
    "; Works in every mode: kick-off, career, tournaments. Read once when FIFA starts:\r\n"
    "; restart FIFA after a change. What was applied: plugins\\SERVER16_Subs.log\r\n"
    "; Same patch as dinput8 L9's [Wechsel] (L9-39): do not switch both on.\r\n"
    "; Credits: NonoLoko made the substitutions unlock work - this plugin only packages it.\r\n"
    "\r\n"
    "[Substitutions]\r\n"
    "; 1 = on, 0 = off (FIFA's own rules)\r\n"
    "Enabled=1\r\n"
    "; substitutions per team and match, 1 to 12\r\n"
    "Count=5\r\n"
    "; 1 = in every match; 0 = only when the game gives 3 or fewer (keeps a higher competition rule)\r\n"
    "Force=1\r\n"
)

SUBS_SECTION = "Wechsel"
BENCH_SECTION = "Ersatzbank"

# Ranges documented in L9's own ini header (L9.118+).
L9_SUBS_MIN = 1
L9_SUBS_MAX = 12
L9_BENCH_MIN = 7      # 7 = FIFA's original bench
L9_BENCH_MAX = 12
L9_BENCH_COMFORT_MAX = 10   # the mod's readme: with 12, some substitutes sit "in the air"

# The L9 dll embeds its ini name; another dinput8.dll proxy (or Windows' own copy) does not.
_L9_DLL_MARKER = L9_INI_NAME.encode("ascii")

_LOG_VERSION_RE = re.compile(r"dinput8\s+(L9\.\d+)")
_LOG_SUBS_RE = re.compile(r"Stand: L9-39 Wechsel .*?gesetzt: (\d+) je Team")
_LOG_BENCH_RE = re.compile(r"Stand: L9-38 Ersatzbank (\d+) gesetzt")
_LOG_BENCH_NOT_SET_RE = re.compile(r"\[L9-38\] Bank (\d+) NICHT gesetzt")
_LOG_CBAC_RE = re.compile(r"\[L9-38\] ant\.cbac:.*sub_home_11_Config/sub_away_11_Config (\w+)")
_GE_VERSION_RE = re.compile(r"GAMEPLAY EXTENDER\s+([0-9][0-9.]*)")

_WC_DLL_MARKER = WC_INI_NAME.encode("ascii")
_WC_VERSION_RE = re.compile(r"fifa16_fixes\s+(v[0-9][0-9.]*)\s+loaded")
# fifa16_fixes fix 52 log lines (v11.57).
_WC_BENCH_APPLIED_RE = re.compile(r"bench \(fix 52\): (\d+) substitutes on the bench")
_WC_BENCH_STOCK_RE = re.compile(r"bench \(fix 52\): (?:size = 7 = stock|off \()")
_WC_BENCH_FAILED_RE = re.compile(
    r"bench \(fix 52\): .*(?:NOTHING applied|NOT installed|not supported|rolling back)")
_WC_CBAC_RE = re.compile(r"bench \(fix 52\): ant\.cbac .*?(\d+) bench seats per side")

_SUBS_PLUGIN_VERSION_RE = re.compile(r"SERVER16_Subs v([0-9][0-9.]*) loaded")
_SUBS_PLUGIN_APPLIED_RE = re.compile(r"applied: exe\+[0-9A-Fa-f]+ -> (\d+) substitutions per team")
_SUBS_PLUGIN_FAILED_RE = re.compile(r"NOT applied: |ini error: ")

_SECTION_RE = re.compile(r"^\s*\[([^\]]+)\]")


@dataclass(frozen=True)
class ExtenderStatus:
    """What is installed next to fifa16.exe. Versions come from each mod's last log (None until
    the game has been started once with it). ``l9_path``: the L9 dll (``dinput8.dll`` or a
    ``plugins\\*.asi``); its ini and log live in the same folder (``l9_dir``)."""

    l9_installed: bool
    l9_version: str | None
    gameplay_extender_installed: bool
    gameplay_extender_version: str | None
    l9_path: Path | None = None
    world_career_installed: bool = False
    world_career_version: str | None = None
    subs_plugin_path: Path | None = None
    subs_plugin_version: str | None = None

    @property
    def l9_dir(self) -> Path | None:
        return self.l9_path.parent if self.l9_path is not None else None

    @property
    def subs_plugin_installed(self) -> bool:
        return self.subs_plugin_path is not None


@dataclass(frozen=True)
class L9Values:
    """The two values CGFS16 edits, as the ini has them now (None = key/section missing)."""

    subs_active: bool
    subs_count: int | None
    bench_active: bool
    bench_count: int | None


@dataclass(frozen=True)
class L9Applied:
    """What L9 reported applying at the last FIFA start (``dinput8_L9.log``).

    ``cbac_ok``: True when SubsOn's 12-place ant.cbac was found, False when L9 said the places are
    missing, None when the log does not say. ``stale``: the ini was saved after that start, so the
    log does not reflect it yet (applies at the next start)."""

    subs: int | None
    bench: int | None
    bench_requested_not_set: int | None
    cbac_ok: bool | None
    stale: bool


@dataclass(frozen=True)
class WcBenchApplied:
    """What fifa16_fixes reported for its bench (fix 52) at the last FIFA start.

    ``bench``: substitutes it ended with (7 when off, stock or failed; None when the log does not
    say). ``failed``: it tried and applied nothing. ``cbac_seats``: bench places per side it found
    in ``data\\ant.cbac``. ``stale``: fifa16_fixes.ini was saved after that start."""

    bench: int | None
    failed: bool
    cbac_seats: int | None
    stale: bool


@dataclass(frozen=True)
class SubsPluginValues:
    """``[Substitutions]`` of SERVER16_Subs.ini as it is now (``count`` None = missing/not a number)."""

    enabled: bool
    count: int | None


@dataclass(frozen=True)
class SubsPluginApplied:
    """What SERVER16_Subs.asi reported at the last FIFA start (SERVER16_Subs.log).

    ``subs``: count it patched in (None = it did not, or the log does not say). ``failed``: it
    logged ``NOT applied`` or an ini error. ``stale``: the ini was saved after that start."""

    subs: int | None
    failed: bool
    stale: bool


def _file_has(path: Path, marker: bytes) -> bool:
    try:
        return marker in path.read_bytes()
    except OSError:
        return False


def _is_l9_dll(path: Path) -> bool:
    return _file_has(path, _L9_DLL_MARKER)


def find_l9(game_dir: Path) -> Path | None:
    """The L9 dll: ``dinput8.dll`` in the game folder, else an enabled ``plugins\\*.asi`` with
    ``plugins\\dinput8_L9.ini`` beside it (a ``.asi.disabled`` is OFF in the Plugins tab)."""
    game_dir = Path(game_dir)
    if (game_dir / L9_INI_NAME).is_file() and _is_l9_dll(game_dir / L9_DLL_NAME):
        return game_dir / L9_DLL_NAME
    plugins = game_dir / PLUGINS_DIR_NAME
    if not (plugins / L9_INI_NAME).is_file():
        return None
    try:
        candidates = sorted(p for p in plugins.iterdir() if p.suffix.lower() == ".asi" and p.is_file())
    except OSError:
        return None
    return next((p for p in candidates if _is_l9_dll(p)), None)


def _read_text(path: Path) -> str | None:
    try:
        return path.read_bytes().decode("utf-8", errors="replace")
    except OSError:
        return None


def detect(game_dir: Path | None) -> ExtenderStatus:
    if game_dir is None:
        return ExtenderStatus(False, None, False, None)
    game_dir = Path(game_dir)
    l9_path = find_l9(game_dir)
    l9_version = None
    if l9_path is not None:
        log = _read_text(l9_path.parent / L9_LOG_NAME)
        match = _LOG_VERSION_RE.search(log or "")
        l9_version = match.group(1) if match else None
    ge_installed = (game_dir / GAMEPLAY_EXTENDER_DLL_NAME).is_file()
    ge_version = None
    if ge_installed:
        match = _GE_VERSION_RE.search(_read_text(game_dir / GAMEPLAY_EXTENDER_LOG_NAME) or "")
        ge_version = match.group(1) if match else None
    wc_installed = (game_dir / WC_INI_NAME).is_file() and _file_has(game_dir / L9_DLL_NAME, _WC_DLL_MARKER)
    wc_version = None
    if wc_installed:
        match = _WC_VERSION_RE.search(_read_text(game_dir / WC_LOG_NAME) or "")
        wc_version = match.group(1) if match else None
    subs_plugin = game_dir / PLUGINS_DIR_NAME / SUBS_PLUGIN_NAME
    subs_plugin_path = subs_plugin if subs_plugin.is_file() else None   # .asi.disabled = OFF
    subs_plugin_version = None
    if subs_plugin_path is not None:
        match = _SUBS_PLUGIN_VERSION_RE.search(_read_text(subs_plugin.parent / SUBS_PLUGIN_LOG_NAME) or "")
        subs_plugin_version = match.group(1) if match else None
    return ExtenderStatus(l9_path is not None, l9_version, ge_installed, ge_version,
                          l9_path=l9_path, world_career_installed=wc_installed,
                          world_career_version=wc_version, subs_plugin_path=subs_plugin_path,
                          subs_plugin_version=subs_plugin_version)


def _strip_comment(value: str) -> str:
    for marker in (";", "#"):
        index = value.find(marker)
        if index != -1:
            value = value[:index]
    return value.strip()


def _section_values(text: str, section: str) -> dict[str, str]:
    """Keys of one section (case-insensitive names, last occurrence wins, comments stripped)."""
    values: dict[str, str] = {}
    current = None
    for line in text.splitlines():
        header = _SECTION_RE.match(line)
        if header:
            current = header.group(1).strip().lower()
            continue
        if current != section.lower() or "=" not in line or line.lstrip().startswith((";", "#")):
            continue
        key, _, value = line.partition("=")
        values[key.strip().lower()] = _strip_comment(value)
    return values


def _as_int(value: str | None) -> int | None:
    try:
        return int(value) if value is not None else None
    except ValueError:
        return None


def read_values(ini_path: Path) -> L9Values | None:
    text = _read_text(Path(ini_path))
    if text is None:
        return None
    subs = _section_values(text, SUBS_SECTION)
    bench = _section_values(text, BENCH_SECTION)
    return L9Values(
        subs_active=_as_int(subs.get("aktiv")) == 1,
        subs_count=_as_int(subs.get("anzahl")),
        bench_active=_as_int(bench.get("aktiv")) == 1,
        bench_count=_as_int(bench.get("bank")),
    )


def validate(subs: int, bench: int) -> str | None:
    """Error code for the UI, or None. Codes: subs_range, bench_range, subs_over_bench."""
    if not L9_SUBS_MIN <= subs <= L9_SUBS_MAX:
        return "subs_range"
    if not L9_BENCH_MIN <= bench <= L9_BENCH_MAX:
        return "bench_range"
    if subs > bench:
        return "subs_over_bench"
    return None


def _set_section_keys(lines: list[str], section: str, updates: dict[str, str], newline: str,
                      assign: str = "=") -> list[str]:
    """Set ``key=value`` for each update inside ``[section]``: the value of an existing key is
    replaced in place (spacing around ``=`` and inline comment kept), a missing key is inserted
    right after the header, a missing section is appended at the end of the file. ``assign`` is
    the separator for inserted keys (L9 writes ``Aktiv=1``, fifa16_fixes ``enable = 1``)."""
    start = end = None
    for index, line in enumerate(lines):
        header = _SECTION_RE.match(line)
        if header is None:
            continue
        if start is not None:
            end = index
            break
        if header.group(1).strip().lower() == section.lower():
            start = index
    if start is None:
        result = list(lines)
        if result and not result[-1].endswith(("\n", "\r")):
            result[-1] += newline
        if result and result[-1].strip():
            result.append(newline)   # blank line before the new section
        result.append(f"[{section}]{newline}")
        result.extend(f"{key}{assign}{value}{newline}" for key, value in updates.items())
        return result
    if end is None:
        end = len(lines)
    pending = dict(updates)
    result = list(lines)
    for index in range(start + 1, end):
        line = result[index]
        if "=" not in line or line.lstrip().startswith((";", "#")):
            continue
        key, sep, rest = line.partition("=")
        name = key.strip()
        match_key = next((k for k in pending if k.lower() == name.lower()), None)
        if match_key is None:
            continue
        body = rest.rstrip("\r\n")
        line_end = rest[len(body):]
        lead = body[:len(body) - len(body.lstrip())]
        comment_at = min((i for i in (body.find(";"), body.find("#")) if i != -1), default=-1)
        comment = ""
        if comment_at != -1:
            raw_value = body[:comment_at]
            spacing = raw_value[len(raw_value.rstrip()):] or " "
            comment = spacing + body[comment_at:]
        result[index] = f"{key}{sep}{lead}{pending.pop(match_key)}{comment}{line_end}"
    if pending:
        insert = [f"{key}{assign}{value}{newline}" for key, value in pending.items()]
        result[start + 1:start + 1] = insert
    return result


def write_values(ini_path: Path, subs: int, bench: int, l9_bench: bool = True, l9_subs: bool = True) -> None:
    """Save the substitution count and bench size into L9's ini (``Aktiv=1`` for both sections).

    ``l9_bench=False`` (World Career owns the bench): ``[Ersatzbank]`` gets ``Aktiv=0`` and its
    ``Bank`` is left alone; ``bench`` then only validates ``subs <= bench``.
    ``l9_subs=False`` (SERVER16_Subs owns the substitutions): ``[Wechsel]`` gets ``Aktiv=0`` and its
    ``Anzahl`` is left alone.

    Validates first (ValueError with the ``validate`` code). Keeps every other byte of the file:
    encoding, line endings, comments, other sections. A copy of the previous file goes to
    ``dinput8_L9.ini.cgfs16.bak`` and the new file replaces the old one atomically."""
    error = validate(subs, bench)
    if error is not None:
        raise ValueError(error)
    bench_keys = {"Aktiv": "1", "Bank": str(bench)} if l9_bench else {"Aktiv": "0"}
    subs_keys = {"Aktiv": "1", "Anzahl": str(subs)} if l9_subs else {"Aktiv": "0"}
    _edit_ini_file(Path(ini_path), [(SUBS_SECTION, subs_keys), (BENCH_SECTION, bench_keys)])


def read_subs_plugin_values(ini_path: Path) -> SubsPluginValues | None:
    """SERVER16_Subs.ini values; None when the file does not exist yet (the plugin creates it with
    ``Enabled=1``/``Count=5`` at the first FIFA start)."""
    text = _read_text(Path(ini_path))
    if text is None:
        return None
    values = _section_values(text, SUBS_PLUGIN_SECTION)
    enabled = _as_int(values.get("enabled"))
    return SubsPluginValues(enabled=enabled is None or enabled == 1, count=_as_int(values.get("count")))


def write_subs_plugin(ini_path: Path, subs: int) -> None:
    """``[Substitutions] Enabled=1`` and ``Count=subs`` in SERVER16_Subs.ini (1..12). A missing ini
    is created with the plugin's own default text; ``Force`` is never touched."""
    if not L9_SUBS_MIN <= subs <= L9_SUBS_MAX:
        raise ValueError("subs_range")
    ini_path = Path(ini_path)
    if not ini_path.exists():
        ini_path.write_bytes(SUBS_PLUGIN_DEFAULT_INI.encode("ascii"))
    _edit_ini_file(ini_path, [(SUBS_PLUGIN_SECTION, {"Enabled": "1", "Count": str(subs)})])


def read_subs_plugin_applied(plugins_dir: Path) -> SubsPluginApplied | None:
    """Parse SERVER16_Subs.log (rewritten at every FIFA start); None when there is no log yet."""
    plugins_dir = Path(plugins_dir)
    log_path = plugins_dir / SUBS_PLUGIN_LOG_NAME
    text = _read_text(log_path)
    if text is None:
        return None
    subs = None
    failed = False
    for line in text.splitlines():
        if (match := _SUBS_PLUGIN_APPLIED_RE.search(line)) is not None:
            subs = int(match.group(1))
        elif _SUBS_PLUGIN_FAILED_RE.search(line) is not None:
            failed = True
    stale = False
    try:
        stale = (plugins_dir / SUBS_PLUGIN_INI_NAME).stat().st_mtime > log_path.stat().st_mtime
    except OSError:
        pass
    return SubsPluginApplied(subs=subs, failed=failed, stale=stale)


def read_wc_bench(ini_path: Path) -> int | None:
    """Bench size fifa16_fixes will use at the next start: ``[bench] size`` when ``enable = 1``,
    else FIFA's 7. None when the ini can't be read."""
    text = _read_text(Path(ini_path))
    if text is None:
        return None
    values = _section_values(text, WC_BENCH_SECTION)
    size = _as_int(values.get("size"))
    if _as_int(values.get("enable")) != 1 or size is None:
        return L9_BENCH_MIN
    return size


def write_wc_bench(ini_path: Path, bench: int) -> None:
    """Set ``[bench] enable = 1`` and ``size = bench`` in fifa16_fixes.ini (7..12, its own range).
    ``min_players``/``log`` are never touched. Same byte-preserving write as ``write_values``."""
    if not L9_BENCH_MIN <= bench <= L9_BENCH_MAX:
        raise ValueError("bench_range")
    _edit_ini_file(Path(ini_path), [(WC_BENCH_SECTION, {"enable": "1", "size": str(bench)})], assign=" = ")


def _edit_ini_file(ini_path: Path, edits: list[tuple[str, dict[str, str]]], assign: str = "=") -> None:
    raw = ini_path.read_bytes()
    bom = raw.startswith(b"\xef\xbb\xbf")
    try:
        text = raw[3 if bom else 0:].decode("utf-8")
        encoding = "utf-8"
    except UnicodeDecodeError:
        text = raw.decode("cp1252", errors="replace")
        encoding = "cp1252"
    newline = "\r\n" if "\r\n" in text else "\n"
    lines = text.splitlines(keepends=True)
    for section, updates in edits:
        lines = _set_section_keys(lines, section, updates, newline, assign)
    data = "".join(lines).encode(encoding, errors="replace")
    if bom:
        data = b"\xef\xbb\xbf" + data
    if data == raw:
        return
    backup = ini_path.with_name(ini_path.name + L9_BACKUP_SUFFIX)
    backup.write_bytes(raw)
    temp = ini_path.with_name(ini_path.name + ".cgfs16.tmp")
    temp.write_bytes(data)
    os.replace(temp, ini_path)


def read_applied(l9_dir: Path) -> L9Applied | None:
    """Parse the last ``dinput8_L9.log`` in L9's folder (``ExtenderStatus.l9_dir``); None when
    there is no log yet."""
    game_dir = Path(l9_dir)
    log_path = game_dir / L9_LOG_NAME
    text = _read_text(log_path)
    if text is None:
        return None
    subs = bench = not_set = None
    cbac_ok = None
    for line in text.splitlines():
        if (match := _LOG_SUBS_RE.search(line)) is not None:
            subs = int(match.group(1))
        elif (match := _LOG_BENCH_RE.search(line)) is not None:
            bench = int(match.group(1))
        elif (match := _LOG_BENCH_NOT_SET_RE.search(line)) is not None:
            not_set = int(match.group(1))
        elif (match := _LOG_CBAC_RE.search(line)) is not None:
            cbac_ok = match.group(1).lower() == "vorhanden"
    stale = False
    try:
        stale = (game_dir / L9_INI_NAME).stat().st_mtime > log_path.stat().st_mtime
    except OSError:
        pass
    return L9Applied(subs=subs, bench=bench, bench_requested_not_set=not_set, cbac_ok=cbac_ok, stale=stale)


def read_wc_applied(game_dir: Path) -> WcBenchApplied | None:
    """Parse fifa16_fixes.log (it holds the last FIFA start only); None when there is no log."""
    game_dir = Path(game_dir)
    log_path = game_dir / WC_LOG_NAME
    text = _read_text(log_path)
    if text is None:
        return None
    bench = seats = None
    failed = False
    for line in text.splitlines():
        if (match := _WC_BENCH_APPLIED_RE.search(line)) is not None:
            bench, failed = int(match.group(1)), False
        elif (match := _WC_CBAC_RE.search(line)) is not None:
            seats = int(match.group(1))
        elif _WC_BENCH_FAILED_RE.search(line) is not None:
            bench, failed = L9_BENCH_MIN, True
        elif _WC_BENCH_STOCK_RE.search(line) is not None:
            bench, failed = L9_BENCH_MIN, False
    stale = False
    try:
        stale = (game_dir / WC_INI_NAME).stat().st_mtime > log_path.stat().st_mtime
    except OSError:
        pass
    return WcBenchApplied(bench=bench, failed=failed, cbac_seats=seats, stale=stale)
