"""SERVER 16 Safe Loading, app side (safe_loading.py, safe_loading_runtime.py): the bundled package, the state
files, install/uninstall/repair on a fake FIFA folder with a real hub movie, the in-game menu coordination."""
from __future__ import annotations

import contextlib
import json
import struct
import tempfile
import time
import unittest
import unittest.mock
from pathlib import Path
from types import SimpleNamespace

from server16_py import ingame_menu_install, ingame_modinstall, safe_loading, safe_loading_runtime

REPO = Path(__file__).resolve().parents[1]
PACKAGE = REPO / "resources" / "ingame" / "safeloading" / "package.json"
VARIANTS = REPO / "resources" / "ingame" / "mod" / "variants"
HUB = "data/ui/game/screens/playnow/kickoffhub.big"
EXPORT = "__Packages.game.screens.server16.SafeLoading"
MENU_EXPORT = "__Packages.game.screens.cgfs16.KickOffHubEntry"


def big4(files: list[tuple[str, bytes]]) -> bytes:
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


def exports(movie: bytes) -> list[str]:
    from server16_py import ingame_kickhook

    core = ingame_kickhook._MODULES["hookcore"]   # the generated module keeps the Apt toolchain inside
    parts = dict(core.big_files(movie))
    return [e["name"] for e in core.apt.Movie(parts["0"], parts["1"]).root["exports"]]


class PackageTests(unittest.TestCase):
    def test_bundled_package(self) -> None:
        pkg = safe_loading.load_package(PACKAGE)
        self.assertIsNotNone(pkg, "resources/ingame/safeloading missing: cgfs-ingame `safeload.py release`")
        self.assertEqual((pkg.hub, pkg.cls, pkg.export), (HUB, "game.screens.playNow.KickOffHub", EXPORT))
        self.assertEqual(len(pkg.states), 4)
        self.assertNotIn("CGFS16Diag", pkg.asm)   # breadcrumbs broke Team Management (prueba 19l)
        self.assertNotIn("OnScreenExit", pkg.asm)  # wrapping it broke the screen clean-up (prueba 19j)
        info = json.loads(PACKAGE.read_text(encoding="utf-8"))
        self.assertNotIn("BTN_CAREER_PAM_LOCK_TO_PLAYER", info["buttons"])   # the user's choice (prueba 19n)

    def test_state_text_render_and_read_back(self) -> None:
        pkg = safe_loading.load_package(PACKAGE)
        text = safe_loading.state_text("busy", 1234, "CARGANDO ESTÁDIO 40%", 2)
        self.assertEqual(text, "SAFELOAD|1234|busy|CARGANDO ESTADIO 40%|2")
        movie = safe_loading.render(pkg.template, pkg.placeholder, text)
        self.assertEqual(safe_loading.read_state(movie), text)
        with self.assertRaises(ValueError):
            safe_loading.state_text("loading", 1)
        with self.assertRaises(ValueError):
            safe_loading.state_text("busy", safe_loading.BEAT_WRAP)
        self.assertEqual(safe_loading.ascii_label("a|b\nc"), "a/b c")
        self.assertLess(safe_loading.beat_now(), safe_loading.BEAT_WRAP)


class FakeGame(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.game = Path(tmp.name) / "game"
        self.game.mkdir()
        (self.game / "fifa16.exe").write_bytes(b"")
        self.pkg = safe_loading.load_package(PACKAGE)
        self.hub = sorted(VARIANTS.glob("*.big"))[0].read_bytes()       # a real KickOffHub (with R3)
        self.theme = sorted(VARIANTS.glob("*.big"))[1].read_bytes()     # another one (a FIFA theme's)
        self.logs: list[str] = []
        for target, name, value in ((ingame_modinstall, "game_running", lambda: False),
                                    (safe_loading, "load_package", lambda info_path=None: self.pkg)):
            patcher = unittest.mock.patch.object(target, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def loose_hub(self, data: bytes) -> Path:
        p = self.game / HUB
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(data)
        return p

    def snapshot(self) -> dict[str, bytes]:
        return {p.relative_to(self.game).as_posix(): p.read_bytes() for p in self.game.rglob("*") if p.is_file()}


class InstallTests(FakeGame):
    def test_install_on_a_loose_hub_and_uninstall(self) -> None:
        hub = self.loose_hub(self.hub)
        before = self.snapshot()
        st = safe_loading.install(self.game, self.logs.append)
        self.assertTrue(st.up_to_date)
        names = exports(hub.read_bytes())
        self.assertIn(EXPORT, names)
        self.assertIn(MENU_EXPORT, names)   # the menu's R3 hook stays
        for rel in self.pkg.states:
            self.assertEqual(safe_loading.read_state((self.game / rel).read_bytes()).split("|")[2], "ready")
        with self.assertRaises(ValueError):   # never twice on one movie
            from server16_py import ingame_kickhook
            ingame_kickhook.hook_movie(hub.read_bytes(), self.pkg.asm, self.pkg.cls, self.pkg.export)
        self.assertTrue(safe_loading.uninstall(self.game, self.logs.append))
        self.assertEqual(self.snapshot(), before)
        self.assertFalse(safe_loading.uninstall(self.game, self.logs.append))

    def test_install_on_a_packed_hub_zeroes_and_restores_its_hash(self) -> None:
        (self.game / "data_front_end.big").write_bytes(big4([(HUB, self.hub)]))
        (self.game / "data_front_end.bh").write_bytes(bh(1))
        before = self.snapshot()
        safe_loading.install(self.game, self.logs.append)
        game = ingame_modinstall.GameFiles(str(self.game))
        self.assertTrue((self.game / HUB).exists() and game.hash_zeroed(HUB))
        safe_loading.uninstall(self.game, self.logs.append)
        after = self.snapshot()
        after.pop("_bh_original/data_front_end.bh", None)   # the .bh safety copy, as the menu's installer leaves
        self.assertEqual(after, before)

    def test_reinstall_over_itself_and_newer_build(self) -> None:
        self.loose_hub(self.hub)
        safe_loading.install(self.game, self.logs.append)
        safe_loading.install(self.game, self.logs.append)   # an update: off, then on again
        self.assertEqual(exports((self.game / HUB).read_bytes()).count(EXPORT), 1)
        self.assertFalse(safe_loading.repair(self.game, self.logs.append))
        self.pkg.build = "2099-01-01 00:00"
        self.assertTrue(safe_loading.repair(self.game, self.logs.append, "app start"))
        self.assertEqual(safe_loading.load_manifest(self.game)["build"], "2099-01-01 00:00")

    def test_a_theme_replacing_the_hub_is_repaired(self) -> None:
        self.loose_hub(self.hub)
        safe_loading.install(self.game, self.logs.append)
        self.loose_hub(self.theme)   # a theme switch
        self.assertTrue(safe_loading.status(self.game).replaced)
        self.assertTrue(safe_loading.repair(self.game, self.logs.append))
        self.assertIn(EXPORT, exports((self.game / HUB).read_bytes()))
        safe_loading.uninstall(self.game, self.logs.append)
        self.assertEqual((self.game / HUB).read_bytes(), self.theme)   # the theme's own, not the old one

    def test_menu_manifest_sha_kept_in_step(self) -> None:
        self.loose_hub(self.hub)
        game = ingame_modinstall.GameFiles(str(self.game))
        sha = ingame_modinstall.sha1(self.hub)
        ingame_modinstall.save_manifest(game, {"created": {HUB: {"had_file": False, "sha1": sha}},
                                               "patched": {}, "hashes": []})
        safe_loading.install(self.game, self.logs.append)
        menu_sha = ingame_modinstall.load_manifest(game)["created"][HUB]["sha1"]
        self.assertEqual(menu_sha, ingame_modinstall.sha1((self.game / HUB).read_bytes()))
        safe_loading.uninstall(self.game, self.logs.append)
        self.assertEqual(ingame_modinstall.load_manifest(game)["created"][HUB]["sha1"], sha)

    def test_suspended_takes_it_off_and_puts_it_back(self) -> None:
        self.loose_hub(self.hub)
        with safe_loading.suspended(self.game, self.logs.append):
            self.assertEqual((self.game / HUB).read_bytes(), self.hub)   # not installed: nothing
        safe_loading.install(self.game, self.logs.append)
        with safe_loading.suspended(self.game, self.logs.append):
            self.assertEqual((self.game / HUB).read_bytes(), self.hub)
            self.loose_hub(self.theme)   # what the menu's installer leaves
        self.assertIn(EXPORT, exports((self.game / HUB).read_bytes()))
        safe_loading.uninstall(self.game, self.logs.append)
        self.assertEqual((self.game / HUB).read_bytes(), self.theme)

    def test_fifa_running_refuses(self) -> None:
        self.loose_hub(self.hub)
        with unittest.mock.patch.object(ingame_modinstall, "game_running", lambda: True):
            with self.assertRaises(safe_loading.FifaRunning):
                safe_loading.install(self.game, self.logs.append)

    def test_write_states_skips_a_file_fifa_holds(self) -> None:
        real = safe_loading.os.replace
        calls = []

        def replace(src, dst):
            calls.append(dst)
            if len(calls) == 2:
                raise PermissionError("in use")
            real(src, dst)

        with unittest.mock.patch.object(safe_loading.os, "replace", replace):
            self.assertEqual(safe_loading.write_states(self.game, self.pkg, "busy", "LOADING 5%", beat=77), 3)
        texts = [safe_loading.read_state(p.read_bytes()) for p in sorted((self.game / "data/ui/server16_safeloading")
                                                                           .glob("state*.big"))]
        self.assertEqual(texts, ["SAFELOAD|77|busy|LOADING 5%|1", "SAFELOAD|77|busy|LOADING 5%|3",
                                 "SAFELOAD|77|busy|LOADING 5%|4"])
        self.assertEqual(list((self.game / "data/ui/server16_safeloading").glob("*.tmp")), [])


class MenuInstallerCoordinationTests(unittest.TestCase):
    def test_menu_install_and_uninstall_run_inside_suspended(self) -> None:
        events = []

        @contextlib.contextmanager
        def suspended(exedir, log):
            events.append("off")
            yield
            events.append("on")

        with unittest.mock.patch.object(safe_loading, "suspended", suspended), \
                unittest.mock.patch.object(ingame_modinstall, "game_running", lambda: False), \
                unittest.mock.patch.object(ingame_menu_install, "package_dir", lambda: Path("pkg")), \
                unittest.mock.patch.object(ingame_menu_install, "_game", lambda exedir: None), \
                unittest.mock.patch.object(ingame_menu_install, "_package", lambda folder: ({}, {})), \
                unittest.mock.patch.object(ingame_menu_install, "status", lambda exedir: None), \
                unittest.mock.patch.object(ingame_modinstall, "install",
                                           lambda *a, **k: events.append("menu install") or
                                           {"created": {}, "patched": {}}), \
                unittest.mock.patch.object(ingame_modinstall, "uninstall",
                                           lambda *a, **k: events.append("menu uninstall") or False):
            ingame_menu_install.install("C:/FIFA", lambda m: None)
            ingame_menu_install.uninstall("C:/FIFA", lambda m: None)
        self.assertEqual(events, ["off", "menu install", "on", "off", "menu uninstall", "on"])


class RuntimeTests(unittest.TestCase):
    HUB = safe_loading_runtime.KICKOFF_HUB_PAGE

    def make(self, installed: bool = True, threaded: bool = False):
        app = SimpleNamespace(exedir="C:/FIFA", _stadium_task_running=False, _closing=False, logs=[],
                              jobs=[], progress_value=SimpleNamespace(get=lambda: 41.6), lastpagename="",
                              _kickoff_revisit=False, prep_applied=False)
        app._match_prep_applied = lambda: app.prep_applied
        app.after = lambda ms, fn: app.jobs.append((ms, fn)) or len(app.jobs)
        app.after_cancel = lambda job: None
        app.log = lambda message, *a, **k: app.logs.append(message)
        app.tr = lambda key: {"safeload.label": "LOADING STADIUM {pct}%",
                              "safeload.label_preparing": "PREPARING STADIUM"}[key]
        writes = []
        for name, value in (("load_package", lambda info_path=None: SimpleNamespace(states=[1, 2, 3, 4])),
                            ("load_manifest", lambda exedir: {"build": "x"} if installed else None),
                            ("write_states", lambda exedir, pkg, state, label="": writes.append((state, label))
                             or 4)):
            patcher = unittest.mock.patch.object(safe_loading, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        rt = safe_loading_runtime.SafeLoadingRuntime(app, threaded=threaded)
        self.addCleanup(rt.shutdown)
        return app, rt, writes

    def step(self, app, rt) -> None:
        """One Tk tick, then one writer beat (what the thread would do)."""
        rt._tick()
        self.assertEqual(app.jobs[-1][0], safe_loading_runtime.TICK_MS)
        rt._beat(rt._want)

    def test_busy_while_the_stadium_copies_then_ready_once(self) -> None:
        app, rt, writes = self.make()
        rt.start()
        self.step(app, rt)
        self.assertEqual(writes, [])                      # nothing to tell off the hub
        app._stadium_task_running = True
        self.step(app, rt)
        self.step(app, rt)
        self.assertEqual(writes, [("busy", "LOADING STADIUM 42%")] * 2)
        app._stadium_task_running = False
        self.step(app, rt)
        self.step(app, rt)
        self.assertEqual(writes[-1], ("ready", ""))
        self.assertEqual(len(writes), 3)                  # ready only once off the hub

    def test_overlay_status_follows_what_was_published(self) -> None:
        """F12 Dashboard row: the state last published, its label, and the copy % only while busy."""
        app, rt, writes = self.make()
        self.assertEqual(rt.overlay_status(), (None, "", None))      # nothing published yet
        app._stadium_task_running = True
        self.step(app, rt)
        self.assertEqual(rt.overlay_status(), ("busy", "LOADING STADIUM 42%", 42))
        app._stadium_task_running = False
        app.lastpagename = self.HUB
        app._kickoff_revisit = True
        self.step(app, rt)
        self.assertEqual(rt.overlay_status(), ("ready", "", None))

    def test_overlay_status_is_none_when_not_installed(self) -> None:
        app, rt, writes = self.make(installed=False)
        app._stadium_task_running = True
        self.step(app, rt)
        self.assertEqual(rt.overlay_status(), (None, "", None))

    def test_hub_arrival_is_busy_until_the_runtime_is_applied(self) -> None:
        """Prueba 19o: Play locked from the moment the hub appears, not only once the copy has started."""
        app, rt, writes = self.make()
        app.lastpagename = self.HUB
        self.step(app, rt)
        self.assertEqual(writes, [("busy", "PREPARING STADIUM")])
        app.prep_applied = True                           # apply_all_runtime ran and started the copy
        app._stadium_task_running = True
        self.step(app, rt)
        self.assertEqual(writes[-1], ("busy", "LOADING STADIUM 42%"))
        app._stadium_task_running = False
        self.step(app, rt)
        self.step(app, rt)
        self.assertEqual(writes[-2:], [("ready", "")] * 2)   # a heartbeat while on the hub: the hook waits for one
        app.lastpagename = "game/screens/playNow/SelectTeam"
        self.step(app, rt)
        self.assertEqual(len(writes), 4)                  # nothing once off the hub
        self.assertIn("Safe Loading: preparing (PREPARING STADIUM)", app.logs)

    def test_revisit_and_no_stadium_copy_are_ready(self) -> None:
        app, rt, writes = self.make()
        app.lastpagename = self.HUB
        app._kickoff_revisit = True
        self.step(app, rt)
        self.assertEqual(writes, [("ready", "")])
        app._kickoff_revisit = False
        app.prep_applied = True                           # applied, no copy (same stadium / module off)
        self.step(app, rt)
        self.assertEqual(writes[-1], ("ready", ""))

    def test_preparing_times_out(self) -> None:
        app, rt, writes = self.make()
        app.lastpagename = self.HUB
        with unittest.mock.patch.object(safe_loading_runtime.time, "monotonic", return_value=100.0):
            self.step(app, rt)
        with unittest.mock.patch.object(safe_loading_runtime.time, "monotonic",
                                        return_value=100.0 + safe_loading_runtime.PREPARE_TIMEOUT_S + 0.1):
            self.step(app, rt)
        self.assertEqual(writes, [("busy", "PREPARING STADIUM"), ("ready", "")])

    def test_not_installed_writes_nothing(self) -> None:
        app, rt, writes = self.make(installed=False)
        app.lastpagename = self.HUB
        app._stadium_task_running = True
        self.step(app, rt)
        app._stadium_task_running = False
        self.step(app, rt)
        self.assertEqual(writes, [])

    def test_closing_mid_copy_writes_ready(self) -> None:
        app, rt, writes = self.make()
        app._stadium_task_running = True
        self.step(app, rt)
        rt.shutdown()
        self.assertEqual(writes[-1], ("ready", ""))

    def test_writer_thread_keeps_beating_while_tk_is_busy(self) -> None:
        """The heartbeat must not depend on the Tk loop (the stadium "done" handler blocks it for seconds)."""
        app, rt, writes = self.make(threaded=True)
        app._stadium_task_running = True
        with unittest.mock.patch.object(safe_loading_runtime, "BEAT_S", 0.02):
            rt._tick()                                    # one Tk tick only, then Tk "blocks"
            deadline = time.monotonic() + 2.0
            while len(writes) < 4 and time.monotonic() < deadline:
                time.sleep(0.01)
            rt.shutdown()
        self.assertGreaterEqual(len(writes), 4)
        self.assertEqual(writes[0], ("busy", "LOADING STADIUM 42%"))
        self.assertEqual(writes[-1], ("ready", ""))
        self.assertFalse(rt._thread.is_alive())

    def test_standby_off_the_hub_while_fifa_is_attached(self) -> None:
        """2026-12-13: every hub visit must open on fresh "busy" beats, not on the last hub's "ready"."""
        app, rt, writes = self.make()
        app._attached_once = True
        app.lastpagename = "game/screens/playNow/SelectTeam"
        self.step(app, rt)
        self.assertEqual(writes, [("busy", "PREPARING STADIUM")])
        self.assertIn("Safe Loading: standby (PREPARING STADIUM)", app.logs)
        app.lastpagename = self.HUB
        app._kickoff_revisit = True                       # nothing to prepare: ready on the first tick
        self.step(app, rt)
        self.assertEqual(writes[-1], ("ready", ""))
        app.lastpagename = "TV/bumper"
        self.step(app, rt)
        self.step(app, rt)
        self.assertEqual(writes[-2:], [("busy", "PREPARING STADIUM")] * 2)   # beats on through the match
        app._attached_once = False                        # FIFA closed: one "ready", then nothing
        self.step(app, rt)
        self.step(app, rt)
        self.assertEqual(writes[-1], ("ready", ""))
        self.assertEqual(len(writes), 5)

    def test_hub_arrival_while_tk_is_stalled_stays_locked(self) -> None:
        """2026-12-13: the Tk thread did the hub arrival's work for 6 s before its next tick; the writer must keep
        beating "busy" all that time (the hook unlocks Play when no newer beat comes)."""
        app, rt, writes = self.make(threaded=True)
        app._attached_once = True
        app.lastpagename = "game/screens/playNow/SelectTeam"
        with unittest.mock.patch.object(safe_loading_runtime, "BEAT_S", 0.02):
            rt._tick()                                    # last tick before the hub
            app.lastpagename = self.HUB                   # FIFA on the hub, Tk busy: no tick
            deadline = time.monotonic() + 2.0
            while len(writes) < 4 and time.monotonic() < deadline:
                time.sleep(0.01)
            snapshot = list(writes)
            rt.shutdown()
        self.assertGreaterEqual(len(snapshot), 4)
        self.assertEqual(set(snapshot), {("busy", "PREPARING STADIUM")})

    def test_app_wires_the_runtime(self) -> None:
        import inspect

        from server16_py.app import Server16App

        init = inspect.getsource(Server16App.__init__)
        self.assertIn("self.safe_loading = SafeLoadingRuntime(self)", init)
        self.assertIn("self.safe_loading.shutdown()", inspect.getsource(Server16App.on_close))


if __name__ == "__main__":
    unittest.main()
