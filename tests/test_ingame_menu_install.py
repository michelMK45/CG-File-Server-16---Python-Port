from __future__ import annotations

import json
import struct
import tempfile
import unittest
import unittest.mock
from pathlib import Path

from server16_py import ingame_hubpatch, ingame_menu_install, ingame_modinstall

KICKOFF = "data/ui/game/screens/playnow/kickoffhub.big"
NAV = "data/ui/nav/kickoffhubflow.nav"
FLOW = "data/ui/nav/cgfs16menuflow.nav"
VANILLA_KICKOFF_SHA1 = "e1d6cb580f9f4d82cae36a6819cc83d4f4284021"   # FIFA 16's own kickoffhub.big
REAL_PACKAGE_DIR = ingame_menu_install.package_dir
REAL_PATCHES = ingame_hubpatch.PATCHES


def big4(files: list[tuple[str, bytes]]) -> bytes:
    """A small uncompressed BIG4 archive (entry offsets from the start of the file)."""
    names = b"".join(struct.pack(">II", 0, 0) + n.encode() + b"\0" for n, _ in files)
    pos = 16 + len(names)
    table, body = b"", b""
    for name, blob in files:
        table += struct.pack(">II", pos, len(blob)) + name.encode() + b"\0"
        body += blob
        pos += len(blob)
    return b"BIG4" + struct.pack("<I", pos) + struct.pack(">II", len(files), len(table)) + table + body


def bh(count: int) -> bytes:
    return b"ViV4" + bytes(4) + struct.pack(">I", count) + bytes(4) + b"".join(
        bytes(12) + bytes([i + 1]) * 8 for i in range(count))


def fake_patch(text: str) -> str:
    return text if "CGFS16-INGAME" in text else text + "/* CGFS16-INGAME BEGIN */,{}/* CGFS16-INGAME END */\n"


def fake_unpatch(text: str) -> str:
    return text.replace("/* CGFS16-INGAME BEGIN */,{}/* CGFS16-INGAME END */\n", "")


class InGameMenuInstallTests(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        self.game = self.base / "game"
        self.game.mkdir()
        (self.game / "fifa16.exe").write_bytes(b"")
        self.kickoff = b"FIFA's own kickoffhub"
        entries = [(KICKOFF, self.kickoff), (NAV, b'{"states":[]}\n')]
        (self.game / "data_front_end.big").write_bytes(big4(entries))
        (self.game / "data_front_end.bh").write_bytes(bh(len(entries)))
        self.package = self.base / "mod"
        ingame_modinstall.write_package(
            str(self.package), {"version": "fase4-pestanas", "installed": "2026-11-11 12:53", "screen": "menu"},
            {FLOW: b"our flow", "data/ui/cgfs16/menudata.big": b"host"},
            {KICKOFF: {ingame_modinstall.sha1(self.kickoff): b"hooked kickoffhub"}})
        self._patch(ingame_menu_install, "package_dir", lambda: self.package)
        self._patch(ingame_modinstall, "game_running", lambda: False)
        self.bundled = self.base / "SERVER16_Menu.asi"
        self.bundled.write_bytes(b"MZ menu v2")
        self._patch(ingame_menu_install, "bundled_plugin", lambda: self.bundled)
        self._patch(ingame_menu_install.plugin_loader, "asi_loader_installed", lambda game_dir: True)
        self.plugin = self.game / "plugins" / "SERVER16_Menu.asi"
        self._patch(ingame_hubpatch, "PATCHES", {NAV: (fake_patch, fake_unpatch)})
        self._patch(ingame_hubpatch, "check_patched", lambda rel, text: None)
        self.logs: list[str] = []

    def _patch(self, target, name, value) -> None:
        patcher = unittest.mock.patch.object(target, name, value)
        patcher.start()
        self.addCleanup(patcher.stop)

    def snapshot(self) -> dict[str, bytes]:
        return {p.relative_to(self.game).as_posix(): p.read_bytes() for p in self.game.rglob("*") if p.is_file()}

    def test_bundled_package_is_complete(self) -> None:
        folder = REAL_PACKAGE_DIR()
        self.assertIsNotNone(folder, "resources/ingame/mod missing: cgfs-ingame `ingame.py release`")
        info, files = ingame_modinstall.load_package(str(folder))
        self.assertEqual(info["screen"], "menu")
        for rel in ("data/ui/game/screens/cgfs16/cgfs16menu.big", "data/ui/cgfs16/menudata.big",
                    "data/ui/cgfs16/img/logo.dds", FLOW):
            self.assertIn(rel, files)
        self.assertTrue(callable(files[KICKOFF]))
        index = json.loads((folder / ingame_modinstall.PACKAGE_INFO).read_text(encoding="utf-8"))
        self.assertIn(VANILLA_KICKOFF_SHA1, index["variants"][KICKOFF])
        hook = index["hooks"][KICKOFF]   # any other KickOffHub (a FIFA theme's) is hooked at install time
        self.assertEqual((hook["class"], hook["export"]),
                         ("game.screens.playNow.KickOffHub", "__Packages.game.screens.cgfs16.KickOffHubEntry"))
        self.assertTrue((folder / hook["asm"]).is_file())
        self.assertEqual(set(REAL_PATCHES), {   # R3 on the match hub; no hub tile any more
            NAV, "data/ui/nav/careermode/playmatchflow.nav", "data/ui/nav/fut/quicksettingsflow.nav"})
        self.assertNotIn("data/ui/cgfs16/data.big", files)   # the native menu's
        self.assertNotIn("data/ui/imgassets/tiles/mainhub/cgfs16menu.dds", files)
        self.assertEqual(set(ingame_hubpatch.RETIRED), {"data/ui/layout/mainhubcfg.xml", "data/ui/nav/mainfeflow.nav"})

    def test_install_status_uninstall(self) -> None:
        before = self.snapshot()
        self.assertEqual(ingame_menu_install.status(self.game).installed, None)
        st = ingame_menu_install.install(self.game, self.logs.append)
        self.assertTrue(st.up_to_date and not st.without_r3)
        self.assertEqual((self.game / KICKOFF).read_bytes(), b"hooked kickoffhub")
        self.assertEqual((self.game / FLOW).read_bytes(), b"our flow")
        self.assertIn("CGFS16-INGAME", (self.game / NAV).read_text())
        game = ingame_modinstall.GameFiles(str(self.game))
        self.assertTrue(game.hash_zeroed(KICKOFF) and game.hash_zeroed(NAV))   # FIFA reads the loose files
        man = ingame_modinstall.load_manifest(game)
        self.assertEqual(man["source"], "CG Server 16")
        ingame_menu_install.install(self.game, self.logs.append)   # again: an update over itself
        (self.game / "data/ui/cgfs16/img").mkdir(parents=True)
        (self.game / "data/ui/cgfs16/img/preview.dds").write_bytes(b"made by the app")
        self.assertTrue(ingame_menu_install.uninstall(self.game, self.logs.append))
        self.assertEqual(self.snapshot(), before | {"_bh_original/data_front_end.bh": before["data_front_end.bh"]})
        self.assertFalse(ingame_menu_install.uninstall(self.game, self.logs.append))

    def test_older_build_shows_an_update(self) -> None:
        ingame_menu_install.install(self.game, self.logs.append)
        path = Path(ingame_modinstall.manifest_path(ingame_modinstall.GameFiles(str(self.game))))
        man = json.loads(path.read_text(encoding="utf-8"))
        man["installed"] = "2026-11-10 21:48"
        path.write_text(json.dumps(man), encoding="utf-8")
        st = ingame_menu_install.status(self.game)
        self.assertEqual((st.installed, st.bundled, st.up_to_date), ("2026-11-10 21:48", "2026-11-11 12:53", False))

    def test_repair_updates_an_older_build_and_never_a_newer_one(self) -> None:
        """The app's start check also updates: a new exe left the old screen in the game (prueba 36, 2026-12-22)."""
        ingame_menu_install.install(self.game, self.logs.append)
        path = Path(ingame_modinstall.manifest_path(ingame_modinstall.GameFiles(str(self.game))))
        bundled = ingame_menu_install.bundled_build()
        for build, updates in (("2026-11-10 21:48", True), ("2026-12-31 10:00", False)):
            man = json.loads(path.read_text(encoding="utf-8"))
            man["installed"] = build
            path.write_text(json.dumps(man), encoding="utf-8")
            self.assertEqual(ingame_menu_install.repair(self.game, self.logs.append), updates)
            self.assertEqual(ingame_menu_install.status(self.game).installed, bundled if updates else build)

    def test_the_plugin_goes_with_the_menu(self) -> None:
        st = ingame_menu_install.install(self.game, self.logs.append)
        self.assertEqual((self.plugin.read_bytes(), st.plugin), (b"MZ menu v2", "ok"))
        self.assertFalse(ingame_menu_install.repair(self.game, self.logs.append))
        for old in (b"MZ menu v1", None):   # an older copy, or none (somebody deleted it)
            self.plugin.unlink()
            if old:
                self.plugin.write_bytes(old)
            self.assertEqual(ingame_menu_install.status(self.game).plugin, "outdated" if old else "missing")
            self.assertTrue(ingame_menu_install.repair(self.game, self.logs.append))
            self.assertEqual(self.plugin.read_bytes(), b"MZ menu v2")
        self.assertEqual(list(self.plugin.parent.iterdir()), [self.plugin])
        self.plugin.with_name("SERVER16_Menu.log").write_text("log")
        other = self.plugin.with_name("SERVER16_Ropes.asi")
        other.write_bytes(b"MZ")
        ingame_menu_install.uninstall(self.game, self.logs.append)
        self.assertEqual(list(other.parent.iterdir()), [other])

    def test_repair_leaves_the_plugin_of_a_game_without_the_menu_or_with_a_newer_one(self) -> None:
        self.assertFalse(ingame_menu_install.repair(self.game, self.logs.append))
        self.assertFalse(self.plugin.exists())
        ingame_menu_install.install(self.game, self.logs.append)
        path = Path(ingame_modinstall.manifest_path(ingame_modinstall.GameFiles(str(self.game))))
        man = json.loads(path.read_text(encoding="utf-8"))
        man["installed"] = "2026-12-31 10:00"
        path.write_text(json.dumps(man), encoding="utf-8")
        self.plugin.write_bytes(b"MZ menu v3")
        self.assertFalse(ingame_menu_install.repair(self.game, self.logs.append))
        self.assertEqual(self.plugin.read_bytes(), b"MZ menu v3")

    def test_repairing_the_plugin_needs_fifa_closed(self) -> None:
        ingame_menu_install.install(self.game, self.logs.append)
        self.plugin.write_bytes(b"MZ menu v1")
        with unittest.mock.patch.object(ingame_modinstall, "game_running", lambda: True):
            with self.assertRaises(ingame_menu_install.FifaRunning):
                ingame_menu_install.repair(self.game, self.logs.append)

    def test_a_switched_off_plugin_is_updated_and_stays_off(self) -> None:
        off = self.plugin.with_name("SERVER16_Menu.asi.disabled")
        off.parent.mkdir()
        off.write_bytes(b"MZ menu v1")
        st = ingame_menu_install.install(self.game, self.logs.append)
        self.assertEqual((off.read_bytes(), self.plugin.exists(), st.plugin), (b"MZ menu v2", False, "disabled"))
        self.assertTrue(any("switched off" in line for line in self.logs))
        ingame_menu_install.uninstall(self.game, self.logs.append)
        self.assertFalse(off.exists())

    def test_a_game_without_a_plugin_loader_is_told(self) -> None:
        with unittest.mock.patch.object(ingame_menu_install.plugin_loader, "asi_loader_installed", lambda d: False):
            st = ingame_menu_install.install(self.game, self.logs.append)
        self.assertEqual(st.plugin, "no_loader")
        self.assertTrue(self.plugin.exists() and any("no plugin loader" in line for line in self.logs))

    def test_the_old_menus_data_movie_goes_on_update(self) -> None:
        old = "data/ui/cgfs16/data.big"
        ingame_modinstall.write_package(str(self.package), {"version": "v", "installed": "2026-12-22 16:31",
                                                            "screen": "menu"}, {FLOW: b"our flow", old: b"data"},
                                        {KICKOFF: {ingame_modinstall.sha1(self.kickoff): b"hooked kickoffhub"}})
        ingame_menu_install.install(self.game, self.logs.append)
        self.assertTrue((self.game / old).exists())
        new = self.base / "mod2"
        ingame_modinstall.write_package(str(new), {"version": "v", "installed": "2026-12-22 20:00", "screen": "menu"},
                                        {FLOW: b"our flow"},
                                        {KICKOFF: {ingame_modinstall.sha1(self.kickoff): b"hooked kickoffhub"}})
        with unittest.mock.patch.object(ingame_menu_install, "package_dir", lambda: new):
            self.assertTrue(ingame_menu_install.repair(self.game, self.logs.append))
        self.assertFalse((self.game / old).exists())

    def test_unknown_kickoffhub_installs_without_r3(self) -> None:
        (self.game / KICKOFF).parent.mkdir(parents=True)
        (self.game / KICKOFF).write_bytes(b"another mod's kickoffhub")
        st = ingame_menu_install.install(self.game, self.logs.append)
        self.assertTrue(st.without_r3)
        self.assertEqual((self.game / KICKOFF).read_bytes(), b"another mod's kickoffhub")
        self.assertTrue((self.game / FLOW).exists())

    def _package_with_hook(self) -> None:
        """The package as `ingame.py release` writes it now: copies for known originals plus the hook's assembly
        text, with ingame_kickhook.hook_movie faked (the real one needs a real movie: cgfs-ingame tests it)."""
        ingame_modinstall.write_package(
            str(self.package), {"version": "fase4-pestanas", "installed": "2026-11-12 18:00", "screen": "menu"},
            {FLOW: b"our flow", "data/ui/cgfs16/menudata.big": b"host"},
            {KICKOFF: {ingame_modinstall.sha1(self.kickoff): b"hooked kickoffhub"}},
            {KICKOFF: {"asm": "HOOK", "class": "game.screens.playNow.KickOffHub", "export": "E"}})

        def fake_hook(big: bytes, asm: str, cls: str, export: str) -> bytes:
            if big.startswith(b"hooked"):
                raise ValueError("E: the movie already has our hook")
            return b"hooked " + asm.encode() + b" " + big

        from server16_py import ingame_kickhook
        self._patch(ingame_kickhook, "hook_movie", fake_hook)

    def test_a_theme_switch_is_repaired(self) -> None:
        """A FIFA theme replaces the KickOffHub and the nav flow after the install (R3 gone): drift sees it,
        repair hooks the theme's KickOffHub, and uninstall leaves the theme's file (not FIFA's old one)."""
        self._package_with_hook()
        ingame_menu_install.install(self.game, self.logs.append)
        self.assertEqual(ingame_menu_install.drift(self.game), [])
        self.assertFalse(ingame_menu_install.repair(self.game, self.logs.append))   # nothing to do
        (self.game / KICKOFF).write_bytes(b"a theme's kickoffhub")
        (self.game / NAV).write_bytes(b'{"states":["theme"]}\n')
        self.assertEqual(ingame_menu_install.drift(self.game), [f"{KICKOFF}: replaced", f"{NAV}: without our block"])
        self.assertTrue(ingame_menu_install.repair(self.game, self.logs.append))
        self.assertEqual((self.game / KICKOFF).read_bytes(), b"hooked HOOK a theme's kickoffhub")
        self.assertIn("CGFS16-INGAME", (self.game / NAV).read_text())
        self.assertEqual(ingame_menu_install.drift(self.game), [])
        self.assertTrue(ingame_menu_install.uninstall(self.game, self.logs.append))
        self.assertEqual((self.game / KICKOFF).read_bytes(), b"a theme's kickoffhub")
        self.assertEqual((self.game / NAV).read_bytes(), b'{"states":["theme"]}\n')

    def test_drift_is_empty_when_not_installed_or_not_a_game(self) -> None:
        self.assertEqual(ingame_menu_install.drift(self.game), [])
        self.assertEqual(ingame_menu_install.drift(self.base / "nowhere"), [])
        self.assertFalse(ingame_menu_install.repair(self.game, self.logs.append))
        self.assertFalse((self.game / FLOW).exists())

    def test_bundled_kickhook_loads_and_refuses_what_is_not_a_movie(self) -> None:
        from server16_py import ingame_kickhook
        with self.assertRaises(ValueError):
            ingame_kickhook.hook_movie(b"not a big file", "", "game.screens.playNow.KickOffHub", "E")

    def test_refused_while_fifa_runs(self) -> None:
        self._patch(ingame_modinstall, "game_running", lambda: True)
        with self.assertRaises(ingame_menu_install.FifaRunning):
            ingame_menu_install.install(self.game, self.logs.append)
        with self.assertRaises(ingame_menu_install.FifaRunning):
            ingame_menu_install.uninstall(self.game, self.logs.append)
        self.assertFalse((self.game / FLOW).exists())


if __name__ == "__main__":
    unittest.main()
