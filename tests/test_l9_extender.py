from __future__ import annotations

import os
import shutil
from pathlib import Path

import pytest

from server16_py import l9_extender as l9

INI = (
    "; header comment [Wechsel] in a comment must not count\n"
    "[Saisonziele]\n"
    "Aktiv=1\n"
    "A=1     ; Denmark\n"
    "A=4     ; Belgium\n"
    "\n"
    "; ====\n"
    "; [Ersatzbank] - L9-38 docs, Bank = 7..12\n"
    "; ====\n"
    "\n"
    "[Ersatzbank]\n"
    "Aktiv=0\n"
    "Bank=12   ; keep this comment\n"
    "MinSpieler=18\n"
    "\n"
    "[Wechsel]\n"
    "Aktiv=1\n"
    "Anzahl=5\n"
    "Erzwingen=1\n"
    "\n"
    "[Einlaufhilfe]\n"
    "Aktiv=1\n"
)

LOG_OK = (
    "[19:38:04.426] ==== FIFA 16 dinput8 L9.120 (Stand 2026-10-25) ====\n"
    "[19:38:04.895] [L9] Stand: L9-39 Wechsel @ exe+4B89094 gesetzt: 5 je Team und Spiel, in jedem Spiel\n"
    "[19:38:05.212] [L9-38] ant.cbac: 141909975 Byte (wie SubsOn v3), sub_home_11_Config/sub_away_11_Config vorhanden\n"
    "[19:38:05.213] [L9] Stand: L9-38 Ersatzbank 12 gesetzt: Bankgrenze exe+44B434A 7 -> 12\n"
)

LOG_NO_CBAC = (
    "[16:12:50.000] ==== FIFA 16 dinput8 L9.120 (Stand 2026-10-25) ====\n"
    "[16:12:50.843] [L9] Stand: L9-39 Wechsel @ exe+4B89094 gesetzt: 4 je Team und Spiel\n"
    "[16:12:51.144] [L9-38] ant.cbac: 139792915 Byte, sub_home_11_Config/sub_away_11_Config FEHLEN\n"
    "[16:12:51.144] [L9-38] Bank 12 NICHT gesetzt - Bankplaetze in data\\ant.cbac fehlen (Bank bleibt 7)\n"
)


def _game(tmp_path: Path, ini: str = INI, crlf: bool = False) -> Path:
    text = ini.replace("\n", "\r\n") if crlf else ini
    (tmp_path / l9.L9_INI_NAME).write_bytes(text.encode("utf-8"))
    (tmp_path / l9.L9_DLL_NAME).write_bytes(b"MZ....dinput8_L9.ini....")
    return tmp_path


def test_detect_requires_l9_dll_and_ini(tmp_path):
    assert l9.detect(tmp_path).l9_installed is False
    (tmp_path / l9.L9_INI_NAME).write_text(INI)
    (tmp_path / l9.L9_DLL_NAME).write_bytes(b"MZ windows dinput8")   # not the L9 proxy
    assert l9.detect(tmp_path).l9_installed is False
    _game(tmp_path)
    status = l9.detect(tmp_path)
    assert status.l9_installed is True and status.l9_version is None
    (tmp_path / l9.L9_LOG_NAME).write_text(LOG_OK)
    assert l9.detect(tmp_path).l9_version == "L9.120"
    assert l9.detect(None).l9_installed is False


def test_detect_gameplay_extender(tmp_path):
    assert l9.detect(tmp_path).gameplay_extender_installed is False
    (tmp_path / l9.GAMEPLAY_EXTENDER_DLL_NAME).write_bytes(b"MZ")
    (tmp_path / l9.GAMEPLAY_EXTENDER_LOG_NAME).write_text(
        "19:38:04 GAMEPLAY EXTENDER 0.3.5 (v17 wide players) STANDALONE PLUGIN starting\n")
    status = l9.detect(tmp_path)
    assert status.gameplay_extender_installed and status.gameplay_extender_version == "0.3.5"


def test_read_values(tmp_path):
    values = l9.read_values(_game(tmp_path) / l9.L9_INI_NAME)
    assert values == l9.L9Values(subs_active=True, subs_count=5, bench_active=False, bench_count=12)
    assert l9.read_values(tmp_path / "missing.ini") is None


@pytest.mark.parametrize("crlf", [False, True])
def test_write_values_changes_only_target_keys(tmp_path, crlf):
    ini_path = _game(tmp_path, crlf=crlf) / l9.L9_INI_NAME
    original = ini_path.read_bytes()
    l9.write_values(ini_path, 3, 9)
    newline = "\r\n" if crlf else "\n"
    expected = (INI.replace("[Ersatzbank]\nAktiv=0\nBank=12   ;", "[Ersatzbank]\nAktiv=1\nBank=9   ;")
                .replace("Anzahl=5", "Anzahl=3").replace("\n", newline))
    assert ini_path.read_bytes().decode("utf-8") == expected
    assert (tmp_path / (l9.L9_INI_NAME + l9.L9_BACKUP_SUFFIX)).read_bytes() == original
    assert not (tmp_path / (l9.L9_INI_NAME + ".cgfs16.tmp")).exists()
    assert l9.read_values(ini_path) == l9.L9Values(True, 3, True, 9)


def test_write_values_adds_missing_keys_and_sections(tmp_path):
    ini_path = _game(tmp_path, ini="[Wechsel]\nErzwingen=0\n[Other]\nX=1") / l9.L9_INI_NAME
    l9.write_values(ini_path, 4, 8)
    text = ini_path.read_text(encoding="utf-8")
    assert text == "[Wechsel]\nAktiv=1\nAnzahl=4\nErzwingen=0\n[Other]\nX=1\n\n[Ersatzbank]\nAktiv=1\nBank=8\n"


def test_write_values_keeps_utf8_bom_and_non_ascii(tmp_path):
    ini_path = tmp_path / l9.L9_INI_NAME
    ini_path.write_bytes(b"\xef\xbb\xbf" + "; Primera Divisi\u00f3n\n[Wechsel]\nAnzahl=5\n".encode("utf-8"))
    l9.write_values(ini_path, 6, 10)
    raw = ini_path.read_bytes()
    assert raw.startswith(b"\xef\xbb\xbf")
    assert "Divisi\u00f3n" in raw[3:].decode("utf-8")
    assert l9.read_values(ini_path).subs_count == 6


def test_write_values_no_change_writes_nothing(tmp_path):
    ini_path = _game(tmp_path, ini="[Wechsel]\nAktiv=1\nAnzahl=5\n[Ersatzbank]\nAktiv=1\nBank=10\n") / l9.L9_INI_NAME
    l9.write_values(ini_path, 5, 10)
    assert not (tmp_path / (l9.L9_INI_NAME + l9.L9_BACKUP_SUFFIX)).exists()


@pytest.mark.parametrize(
    ("subs", "bench", "code"),
    [(0, 7, "subs_range"), (13, 12, "subs_range"), (3, 6, "bench_range"), (3, 13, "bench_range"),
     (8, 7, "subs_over_bench"), (7, 7, None), (12, 12, None)],
)
def test_validate(subs, bench, code, tmp_path):
    assert l9.validate(subs, bench) == code
    if code is not None:
        ini_path = _game(tmp_path) / l9.L9_INI_NAME
        before = ini_path.read_bytes()
        with pytest.raises(ValueError, match=code):
            l9.write_values(ini_path, subs, bench)
        assert ini_path.read_bytes() == before


def test_read_applied(tmp_path):
    _game(tmp_path)
    assert l9.read_applied(tmp_path) is None
    log = tmp_path / l9.L9_LOG_NAME
    log.write_text(LOG_OK)
    ini_time = os.stat(tmp_path / l9.L9_INI_NAME).st_mtime
    os.utime(log, (ini_time + 10, ini_time + 10))
    assert l9.read_applied(tmp_path) == l9.L9Applied(subs=5, bench=12, bench_requested_not_set=None,
                                                     cbac_ok=True, stale=False)
    log.write_text(LOG_NO_CBAC)
    os.utime(log, (ini_time - 10, ini_time - 10))
    assert l9.read_applied(tmp_path) == l9.L9Applied(subs=4, bench=None, bench_requested_not_set=12,
                                                     cbac_ok=False, stale=True)


REAL_INSTALL = Path(r"E:\Fifa\FIFA 16 test\fip")


@pytest.mark.skipif(not (REAL_INSTALL / l9.L9_INI_NAME).is_file(), reason="maintainer's FIP install only")
def test_round_trip_on_real_l9_ini(tmp_path):
    shutil.copy(REAL_INSTALL / l9.L9_INI_NAME, tmp_path / l9.L9_INI_NAME)
    ini_path = tmp_path / l9.L9_INI_NAME
    before = ini_path.read_bytes()
    values = l9.read_values(ini_path)
    assert values is not None and values.subs_count is not None and values.bench_count is not None
    l9.write_values(ini_path, 4, 9)
    after = ini_path.read_bytes()
    changed = [(a, b) for a, b in zip(before.splitlines(), after.splitlines()) if a != b]
    assert len(before.splitlines()) == len(after.splitlines())
    assert all(b.startswith((b"Anzahl=", b"Bank=", b"Aktiv=")) for _a, b in changed)
    assert l9.read_values(ini_path) == l9.L9Values(True, 4, True, 9)


# --- L9 as a plugin next to Expanded World Career's dinput8.dll (fifa16_fixes) -------------------

WC_INI = (
    "; fifa16_fixes settings\n"
    "[wide]\n"
    "enable = 1\n"
    "size = 99    ; another section's size, must not change\n"
    "\n"
    "[bench]\n"
    "; Matchday bench up to 12 substitutes (requires data\\ant.cbac with 12 seats).\n"
    "enable = 0\n"
    "size = 12\n"
    "min_players = 18\n"
    "log = 10\n"
    "\n"
    "[nt_squad]\n"
    "size = 26\n"
)

WC_LOG_OK = (
    "12:00:23.315 fifa16_fixes v11.57 loaded, exe base 0000000140000000\n"
    "12:00:23.651 bench (fix 52): ant.cbac E:\\fip\\data\\ant.cbac: 12 bench seats per side\n"
    "12:00:23.652 bench (fix 52): 12 substitutes on the bench after 110 ms - queues 193->257 (99 sites) ok\n"
    "12:00:23.652 bench (fix 52): a team needs 18 players to play (stock: 11 + bench = 23)\n"
)


def _world_career(game_dir: Path, ini: str = WC_INI, crlf: bool = True) -> Path:
    text = ini.replace("\n", "\r\n") if crlf else ini
    (game_dir / l9.WC_INI_NAME).write_bytes(text.encode("utf-8"))
    (game_dir / l9.L9_DLL_NAME).write_bytes(b"MZ....fifa16_fixes.ini....")
    return game_dir / l9.WC_INI_NAME


def _l9_plugin(game_dir: Path, name: str = "L9_Wechsel.asi") -> Path:
    plugins = game_dir / l9.PLUGINS_DIR_NAME
    plugins.mkdir(exist_ok=True)
    (plugins / l9.L9_INI_NAME).write_text(INI, encoding="utf-8")
    (plugins / name).write_bytes(b"MZ....dinput8_L9.ini....")
    return plugins


def test_detect_l9_loaded_as_plugin_next_to_world_career(tmp_path):
    _world_career(tmp_path)
    # A stale ini of the old L9 install in the game folder must not count (dinput8.dll is fifa16_fixes).
    (tmp_path / l9.L9_INI_NAME).write_text(INI, encoding="utf-8")
    assert l9.detect(tmp_path).l9_installed is False
    plugins = _l9_plugin(tmp_path)
    (plugins / "Other.asi").write_bytes(b"MZ nothing to see")
    (plugins / l9.L9_LOG_NAME).write_text(LOG_OK)
    (tmp_path / l9.WC_LOG_NAME).write_text(WC_LOG_OK)
    status = l9.detect(tmp_path)
    assert status.l9_installed and status.l9_path == plugins / "L9_Wechsel.asi"
    assert status.l9_dir == plugins and status.l9_version == "L9.120"
    assert status.world_career_installed and status.world_career_version == "v11.57"


def test_detect_l9_plugin_needs_enabled_asi_and_its_ini(tmp_path):
    plugins = _l9_plugin(tmp_path, name="L9_Wechsel.asi.disabled")   # switched OFF in the Plugins tab
    assert l9.detect(tmp_path).l9_installed is False
    (plugins / "L9_Wechsel.asi.disabled").rename(plugins / "L9_Wechsel.asi")
    assert l9.detect(tmp_path).l9_installed is True
    (plugins / l9.L9_INI_NAME).unlink()
    assert l9.detect(tmp_path).l9_installed is False


def test_detect_prefers_l9_as_dinput8(tmp_path):
    _game(tmp_path)
    _l9_plugin(tmp_path)
    status = l9.detect(tmp_path)
    assert status.l9_dir == tmp_path and status.l9_path == tmp_path / l9.L9_DLL_NAME
    assert status.world_career_installed is False


def test_world_career_needs_its_dll(tmp_path):
    (tmp_path / l9.WC_INI_NAME).write_text(WC_INI)
    (tmp_path / l9.L9_DLL_NAME).write_bytes(b"MZ some other proxy")
    assert l9.detect(tmp_path).world_career_installed is False


def test_read_wc_bench(tmp_path):
    ini = _world_career(tmp_path)
    assert l9.read_wc_bench(ini) == 7                       # enable = 0 -> FIFA's 7
    ini.write_text(WC_INI.replace("enable = 0", "enable = 1  ; on"))
    assert l9.read_wc_bench(ini) == 12
    assert l9.read_wc_bench(tmp_path / "missing.ini") is None


@pytest.mark.parametrize("crlf", [False, True])
def test_write_wc_bench_changes_only_bench_keys(tmp_path, crlf):
    ini = _world_career(tmp_path, crlf=crlf)
    before = ini.read_bytes()
    l9.write_wc_bench(ini, 9)
    expected = WC_INI.replace("enable = 0", "enable = 1").replace("size = 12", "size = 9")
    assert ini.read_bytes() == (expected.replace("\n", "\r\n") if crlf else expected).encode("utf-8")
    assert (tmp_path / (l9.WC_INI_NAME + l9.L9_BACKUP_SUFFIX)).read_bytes() == before
    assert l9.read_wc_bench(ini) == 9
    with pytest.raises(ValueError):
        l9.write_wc_bench(ini, 13)


def test_write_wc_bench_adds_missing_section(tmp_path):
    ini = _world_career(tmp_path, ini="[wide]\nenable = 1\n", crlf=False)
    l9.write_wc_bench(ini, 10)
    assert ini.read_text() == "[wide]\nenable = 1\n\n[bench]\nenable = 1\nsize = 10\n"


def test_write_values_can_leave_the_bench_to_world_career(tmp_path):
    ini_path = _game(tmp_path, INI.replace("[Ersatzbank]\nAktiv=0", "[Ersatzbank]\nAktiv=1")) / l9.L9_INI_NAME
    l9.write_values(ini_path, 5, 12, l9_bench=False)
    text = ini_path.read_text()
    assert "[Ersatzbank]\nAktiv=0\nBank=12   ; keep this comment\n" in text      # Bank untouched
    assert l9.read_values(ini_path) == l9.L9Values(True, 5, False, 12)


def test_read_wc_applied(tmp_path):
    ini = _world_career(tmp_path)
    assert l9.read_wc_applied(tmp_path) is None
    log = tmp_path / l9.WC_LOG_NAME
    log.write_text(WC_LOG_OK)
    ini_time = os.stat(ini).st_mtime
    os.utime(log, (ini_time + 10, ini_time + 10))
    assert l9.read_wc_applied(tmp_path) == l9.WcBenchApplied(bench=12, failed=False, cbac_seats=12, stale=False)
    log.write_text("bench (fix 52): off ([bench] enable = 0) - 7 substitutes\n")
    os.utime(log, (ini_time - 10, ini_time - 10))
    assert l9.read_wc_applied(tmp_path) == l9.WcBenchApplied(bench=7, failed=False, cbac_seats=None, stale=True)
    log.write_text("bench (fix 52): ant.cbac X: 7 bench seats per side\n"
                   "bench (fix 52): site +0x1234 (queue) never showed its original bytes - NOTHING applied, bench stays 7\n")
    os.utime(log, (ini_time - 10, ini_time - 10))
    assert l9.read_wc_applied(tmp_path) == l9.WcBenchApplied(bench=7, failed=True, cbac_seats=7, stale=True)


@pytest.mark.skipif(not (REAL_INSTALL / l9.WC_INI_NAME).is_file(), reason="maintainer's FIP install only")
def test_round_trip_on_real_world_career_ini(tmp_path):
    shutil.copy(REAL_INSTALL / l9.WC_INI_NAME, tmp_path / l9.WC_INI_NAME)
    ini_path = tmp_path / l9.WC_INI_NAME
    before = ini_path.read_bytes()
    l9.write_wc_bench(ini_path, 9)
    after = ini_path.read_bytes()
    changed = [(a, b) for a, b in zip(before.splitlines(), after.splitlines()) if a != b]
    assert len(before.splitlines()) == len(after.splitlines())
    assert all(b in (b"size = 9", b"enable = 1") for _a, b in changed)
    assert l9.read_wc_bench(ini_path) == 9


# --- SERVER16_Subs.asi (our plugin) --------------------------------------------------------------

SUBS_LOG_OK = (
    "[      0.001] SERVER16_Subs v1.0 loaded (built Dec  4 2026 12:00:00)\n"
    "[      0.001] ini: [Substitutions] Enabled=1 Count=5 Force=1\n"
    "[      0.002] waiting for the game to unpack exe+4B89094\n"
    "[      2.410] game unpacked after 2408 ms\n"
    "[      2.411] applied: exe+4B89094 -> 5 substitutions per team and match, in every match"
    " (kick-off default was 3), code at 0000000149560000\n"
    "[     61.000] match build, team 1: game gives 3 substitutions -> 5 (block field +80 = 7)\n"
)


def _subs_plugin(game_dir: Path, enabled: bool = True) -> Path:
    plugins = game_dir / l9.PLUGINS_DIR_NAME
    plugins.mkdir(exist_ok=True)
    name = l9.SUBS_PLUGIN_NAME + ("" if enabled else ".disabled")
    (plugins / name).write_bytes(b"MZ....SERVER16_Subs....")
    return plugins


def test_detect_subs_plugin(tmp_path):
    assert l9.detect(tmp_path).subs_plugin_installed is False
    _subs_plugin(tmp_path, enabled=False)
    assert l9.detect(tmp_path).subs_plugin_installed is False      # OFF in the Plugins tab
    plugins = _subs_plugin(tmp_path)
    status = l9.detect(tmp_path)
    assert status.subs_plugin_path == plugins / l9.SUBS_PLUGIN_NAME
    assert status.subs_plugin_version is None
    (plugins / l9.SUBS_PLUGIN_LOG_NAME).write_text(SUBS_LOG_OK)
    assert l9.detect(tmp_path).subs_plugin_version == "1.0"
    assert l9.detect(tmp_path).l9_installed is False


def test_default_ini_matches_the_plugin_source():
    import re
    source = (Path(l9.__file__).parent / "subs_plugin" / "SERVER16_Subs.cpp").read_text(encoding="utf-8")
    block = source.split("const char kDefaultIni[] =", 1)[1].split(";\n", 1)[0]
    pieces = re.findall(r'"((?:[^"\\]|\\.)*)"', block)
    text = "".join(pieces).encode("ascii").decode("unicode_escape")
    assert text == l9.SUBS_PLUGIN_DEFAULT_INI


def test_write_subs_plugin_creates_the_default_ini(tmp_path):
    ini = tmp_path / l9.SUBS_PLUGIN_INI_NAME
    assert l9.read_subs_plugin_values(ini) is None
    l9.write_subs_plugin(ini, 7)
    data = ini.read_bytes()
    assert data == l9.SUBS_PLUGIN_DEFAULT_INI.replace("Count=5", "Count=7").encode("ascii")
    assert l9.read_subs_plugin_values(ini) == l9.SubsPluginValues(enabled=True, count=7)


def test_write_subs_plugin_changes_only_enabled_and_count(tmp_path):
    ini = tmp_path / l9.SUBS_PLUGIN_INI_NAME
    original = l9.SUBS_PLUGIN_DEFAULT_INI.replace("Enabled=1", "Enabled=0").replace("Force=1", "Force=0")
    ini.write_bytes(original.encode("ascii"))
    assert l9.read_subs_plugin_values(ini) == l9.SubsPluginValues(enabled=False, count=5)
    l9.write_subs_plugin(ini, 4)
    expected = original.replace("Enabled=0", "Enabled=1").replace("Count=5", "Count=4")
    assert ini.read_bytes() == expected.encode("ascii")                 # Force=0 and comments kept
    with pytest.raises(ValueError):
        l9.write_subs_plugin(ini, 13)


def test_write_values_can_leave_the_substitutions_to_the_plugin(tmp_path):
    ini_path = _game(tmp_path) / l9.L9_INI_NAME
    l9.write_values(ini_path, 4, 9, l9_subs=False)
    values = l9.read_values(ini_path)
    assert values.subs_active is False and values.subs_count == 5        # Anzahl untouched
    assert values.bench_active is True and values.bench_count == 9


def test_read_subs_plugin_applied(tmp_path):
    plugins = _subs_plugin(tmp_path)
    assert l9.read_subs_plugin_applied(plugins) is None
    ini = plugins / l9.SUBS_PLUGIN_INI_NAME
    ini.write_text(l9.SUBS_PLUGIN_DEFAULT_INI)
    log = plugins / l9.SUBS_PLUGIN_LOG_NAME
    log.write_text(SUBS_LOG_OK)
    ini_time = os.stat(ini).st_mtime
    os.utime(log, (ini_time + 10, ini_time + 10))
    assert l9.read_subs_plugin_applied(plugins) == l9.SubsPluginApplied(subs=5, failed=False, stale=False)
    log.write_text("[0.002] waiting for the game to unpack exe+4B89094\n"
                   "[0.010] NOT applied: exe+4B89094 is already patched by another mod (dinput8 L9 with [Wechsel] Aktiv=1?)\n")
    os.utime(log, (ini_time - 10, ini_time - 10))
    assert l9.read_subs_plugin_applied(plugins) == l9.SubsPluginApplied(subs=None, failed=True, stale=True)
