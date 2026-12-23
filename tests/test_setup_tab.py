from __future__ import annotations

import json
import tempfile
import tkinter as tk
import unittest
import unittest.mock
from pathlib import Path
from tkinter import ttk
from types import SimpleNamespace

from server16_py import ingame_menu_install
from server16_py.app_ui import UIMixin
from server16_py.app_bh_check import BhCheckMixin


def _tk_available() -> bool:
    try:
        root = tk.Tk()
        root.destroy()
        return True
    except tk.TclError:
        return False


_TK_AVAILABLE = _tk_available()
LOCALES = Path(__file__).resolve().parent.parent / "server16_py" / "locales"


class FakeSetupApp(UIMixin, BhCheckMixin):
    """The real Setup tab builder + refresh on a minimal host."""

    def __init__(self, root: tk.Tk, exedir: Path) -> None:
        self.root = root
        for name, value in dict(
            bg="#000000", panel="#333333", panel_alt="#444444", card="#111111", card_soft="#222222",
            fg="#ffffff", muted="#888888", accent="#00ff00", gold="#ffff00", success="#00ff00", error="#ff0000",
        ).items():
            setattr(self, name, value)
        self.settings = SimpleNamespace(custom_kit_numbers=False)
        self._setup_status_vars: dict = {}
        self._setup_install_vars: dict = {}
        self.exedir = exedir
        self.fifaEXE = str(exedir / "fifa16.exe")
        self.resource_dir = exedir / "resources"  # no bin/SERVER16_Ropes.asi: "not bundled"
        fsw = exedir / "FSW"
        self.Psource, self.Nsource, self.PitchMowsource = fsw / "Police", fsw / "Nets", fsw / "PitchMowPattern"
        self.Pdest = self.Ndest = self.PitchMowdest = exedir / "data"
        self.TVdata = self.Scoredata = exedir / "data"
        self.targetpath = self.TVLogo = self.ScoreBoard = self.Movies = exedir / "GBD"

    def tr(self, key: str, **_kwargs) -> str:
        return key

    def _card(self, parent, _title_key, _subtitle_key=""):
        return tk.Frame(parent)

    def _on_setup_mousewheel(self, _event=None) -> None:
        pass

    def _lua_assets_missing_files(self):
        return None

    def _update_setup_notice(self) -> None:
        pass


@unittest.skipUnless(_TK_AVAILABLE, "requires a Tk display")
class SetupGeneralTabTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.exedir = Path(self._tmp.name)
        (self.exedir / "FSW").mkdir()
        self.root = tk.Tk()
        self.root.withdraw()
        self.addCleanup(self.root.destroy)
        self.app = FakeSetupApp(self.root, self.exedir)
        self.app._build_setup_general_tab(tk.Frame(self.root))

    def labels(self) -> list[str]:
        found: list[str] = []

        def walk(widget: tk.Misc) -> None:
            if isinstance(widget, tk.Label):
                found.append(str(widget.cget("text")))
            for child in widget.winfo_children():
                walk(child)

        walk(self.root)
        return found

    def test_extras_are_split_into_assets_and_rev_mod_sections_all_unchecked(self) -> None:
        labels = self.labels()
        assets = labels.index("setup.section.extra_assets")
        revmod = labels.index("setup.section.extra_revmod")
        for item in ("setup.item.fsw_goalpost", "setup.item.fsw_camera", "setup.item.fsw_netmesh"):
            self.assertTrue(assets < labels.index(item) < revmod, item)
        for item in ("setup.item.revmod_lua", "setup.item.custom_kit_numbers"):
            self.assertGreater(labels.index(item), revmod, item)
        for key in ("fsw_goalpost", "fsw_camera", "fsw_netmesh", "revmod_lua"):
            self.assertFalse(self.app._setup_install_vars[key].get(), key)

    def test_every_checkbox_is_in_the_left_column_and_status_info_on_the_right(self) -> None:
        columns = self.app._setup_canvas_body.winfo_children()
        left, right = sorted(columns, key=lambda f: int(f.grid_info()["column"]))

        def checkbuttons(frame: tk.Misc) -> list[tk.Checkbutton]:
            out = [frame] if isinstance(frame, tk.Checkbutton) else []
            for child in frame.winfo_children():
                out += checkbuttons(child)
            return out

        self.assertEqual(len(checkbuttons(left)), len(self.app._setup_install_vars))
        self.assertEqual(checkbuttons(right), [])

        def section_titles(frame: tk.Misc) -> list[str]:
            return [str(w.cget("text")) for w in frame.winfo_children()
                    if isinstance(w, tk.Label) and str(w.cget("text")).startswith("setup.section.")]

        self.assertEqual(section_titles(left), [
            "setup.section.prerequisites", "setup.section.fsw_sources", "setup.section.server_plugins",
            "setup.section.safe_loading", "setup.section.extra_assets",
            "setup.section.extra_revmod",
        ])
        self.assertEqual(section_titles(right), ["setup.section.user_folders", "setup.section.dest_folders"])
        self.assertIn("dest_lua", self.app._setup_status_vars)

    def test_the_server_plugins_share_one_section(self) -> None:
        labels = self.labels()
        start, end = labels.index("setup.section.server_plugins"), labels.index("setup.section.safe_loading")
        for item in ("setup.item.ingame_menu", "setup.item.ropes_plugin", "setup.item.subs_plugin", "setup.hint.server_plugins"):
            self.assertTrue(start < labels.index(item) < end, item)

    def test_the_refresh_button_scans_the_bh_index_again(self) -> None:
        def buttons(widget: tk.Misc) -> list[ttk.Button]:
            out = [widget] if isinstance(widget, ttk.Button) else []
            for child in widget.winfo_children():
                out += buttons(child)
            return out

        reasons: list[str] = []
        self.app._start_bh_check = reasons.append
        self.app.refresh_setup_tab()             # what other code calls: no scan
        self.assertEqual(reasons, [])
        (self.exedir / "FSW" / "settings.ini").write_text("[Modules]\n", encoding="utf-8")
        next(b for b in buttons(self.root) if b.cget("text") == "button.refresh").invoke()
        self.assertEqual(len(reasons), 1)
        self.assertFalse(self.app._setup_install_vars["settings_ini"].get())   # and the rows are read again

    def test_settings_ini_is_unchecked_when_the_file_exists(self) -> None:
        (self.exedir / "FSW" / "settings.ini").write_text("[Modules]\n", encoding="utf-8")
        self.app.refresh_setup_tab()
        self.assertFalse(self.app._setup_install_vars["settings_ini"].get())

    def test_settings_ini_is_checked_only_while_the_file_is_missing(self) -> None:
        var = self.app._setup_install_vars["settings_ini"]
        self.app.refresh_setup_tab()
        self.assertTrue(var.get())
        (self.exedir / "FSW" / "settings.ini").write_text("[Modules]\n", encoding="utf-8")
        self.app.refresh_setup_tab()
        self.assertFalse(var.get())

    def test_a_manual_choice_survives_a_plain_refresh(self) -> None:
        (self.exedir / "FSW" / "settings.ini").write_text("[Modules]\n", encoding="utf-8")
        self.app.refresh_setup_tab()
        var = self.app._setup_install_vars["settings_ini"]
        var.set(True)
        self.app.refresh_setup_tab()
        self.assertTrue(var.get())


    def test_ingame_menu_row_is_checked_and_shows_its_install_state(self) -> None:
        self.assertTrue(self.app._setup_install_vars["ingame_menu"].get())
        (self.exedir / "fifa16.exe").write_bytes(b"")
        self.app.refresh_setup_tab()
        _dot, status = self.app._setup_status_vars["ingame_menu"]
        self.assertEqual(status.cget("text"), "setup.status.ingame_not_installed")   # the package is in resources
        self.assertEqual(str(self.app._uninstall_ingame_menu_btn.cget("state")), "disabled")
        manifest = self.exedir / "_cgfs16_ingame" / "manifest.json"
        manifest.parent.mkdir()
        manifest.write_text(json.dumps({"created": {"x": {}}, "patched": {}, "hashes": [], "installed": "old"}),
                            encoding="utf-8")
        self.app.refresh_setup_tab()
        self.assertEqual(status.cget("text"), "setup.status.ingame_plugin_no_loader")
        with unittest.mock.patch.object(ingame_menu_install.plugin_loader, "asi_loader_installed", lambda d: True):
            self.app.refresh_setup_tab()
        self.assertEqual(status.cget("text"), "setup.status.ingame_update")
        self.assertEqual(str(self.app._uninstall_ingame_menu_btn.cget("state")), "normal")
        for plugin, key in (("no_loader", "ingame_plugin_no_loader"), ("disabled", "ingame_plugin_disabled"),
                            ("missing", "ingame_update"), ("outdated", "ingame_update"), ("ok", "ingame_installed")):
            st = ingame_menu_install.MenuStatus("b", "b", plugin=plugin)
            with unittest.mock.patch.object(ingame_menu_install, "status", lambda exedir: st):
                self.app.refresh_setup_tab()
            self.assertEqual(status.cget("text"), f"setup.status.{key}")

    def test_safe_loading_row_is_optional_and_shows_its_install_state(self) -> None:
        self.assertFalse(self.app._setup_install_vars["safe_loading"].get())
        (self.exedir / "fifa16.exe").write_bytes(b"")
        self.app.refresh_setup_tab()
        _dot, status = self.app._setup_status_vars["safe_loading"]
        self.assertEqual(status.cget("text"), "setup.status.safeload_not_installed")   # the package is in resources
        self.assertEqual(str(self.app._uninstall_safe_loading_btn.cget("state")), "disabled")
        manifest = self.exedir / "_server16_safeloading" / "manifest.json"
        manifest.parent.mkdir()
        manifest.write_text(json.dumps({"build": "old", "hub_after": "nope"}), encoding="utf-8")
        self.app.refresh_setup_tab()
        self.assertEqual(status.cget("text"), "setup.status.safeload_replaced")   # no hub movie: not ours
        self.assertEqual(str(self.app._uninstall_safe_loading_btn.cget("state")), "normal")

    def test_ropes_plugin_row_is_optional_and_shows_its_install_state(self) -> None:
        self.assertFalse(self.app._setup_install_vars["ropes_plugin"].get())
        _dot, status = self.app._setup_status_vars["ropes_plugin"]
        self.app.refresh_setup_tab()
        self.assertEqual(status.cget("text"), "setup.status.plugin_no_loader")
        (self.exedir / "winmm.dll").write_bytes(b"MZ" + "FIFA Plugin Loader".encode("utf-16-le"))
        self.app.refresh_setup_tab()
        self.assertEqual(status.cget("text"), "setup.status.plugin_not_bundled")
        bundled = self.app.resource_dir / "bin" / "SERVER16_Ropes.asi"
        bundled.parent.mkdir(parents=True)
        bundled.write_bytes(b"MZ v2")
        self.app.refresh_setup_tab()
        self.assertEqual(status.cget("text"), "setup.status.plugin_missing")
        (self.exedir / "plugins").mkdir()
        (self.exedir / "plugins" / "SERVER16_Ropes.asi").write_bytes(b"MZ v1")
        self.app.refresh_setup_tab()
        self.assertEqual(status.cget("text"), "setup.status.plugin_outdated")
        (self.exedir / "plugins" / "SERVER16_Ropes.asi").write_bytes(b"MZ v2")
        self.app.refresh_setup_tab()
        self.assertEqual(status.cget("text"), "setup.status.plugin_installed")


    def test_subs_plugin_is_optional_installs_and_shows_its_state(self) -> None:
        self.assertFalse(self.app._setup_install_vars["subs_plugin"].get())
        logs: list[str] = []
        self.app.log = logs.append
        _dot, status = self.app._setup_status_vars["subs_plugin"]
        (self.exedir / "winmm.dll").write_bytes(b"MZ" + "FIFA Plugin Loader".encode("utf-16-le"))
        self.assertFalse(self.app._install_subs_plugin_blocking())   # not in this build
        self.app.refresh_setup_tab()
        self.assertEqual(status.cget("text"), "setup.status.plugin_not_bundled")
        bundled = self.app.resource_dir / "bin" / "SERVER16_Subs.asi"
        bundled.parent.mkdir(parents=True)
        bundled.write_bytes(b"MZ v2")
        installed = self.exedir / "plugins" / "SERVER16_Subs.asi"
        self.assertTrue(self.app._install_subs_plugin_blocking())
        self.assertEqual(installed.read_bytes(), b"MZ v2")
        self.app.refresh_setup_tab()
        self.assertEqual(status.cget("text"), "setup.status.plugin_installed")
        # an older copy switched off in the Plugins tab is updated and stays off; its ini is not touched
        off = installed.rename(installed.with_name("SERVER16_Subs.asi.disabled"))
        off.write_bytes(b"MZ v1")
        ini = installed.with_name("SERVER16_Subs.ini")
        ini.write_text("[Substitutions]\nCount=7\n", encoding="utf-8")
        self.assertTrue(self.app._install_subs_plugin_blocking())
        self.assertEqual((off.read_bytes(), installed.exists()), (b"MZ v2", False))
        self.assertIn("Count=7", ini.read_text(encoding="utf-8"))
        self.app.refresh_setup_tab()
        self.assertEqual(status.cget("text"), "setup.status.plugin_disabled")

    def test_a_plugin_fifa_has_loaded_is_reported_by_name(self) -> None:
        bundled = self.app.resource_dir / "bin" / "SERVER16_Subs.asi"
        bundled.parent.mkdir(parents=True)
        bundled.write_bytes(b"MZ")
        self.app.log = lambda _line: None
        posted: list[tuple] = []
        self.app.after = lambda _ms, func, *args: posted.append((func, args))
        with unittest.mock.patch("server16_py.plugin_loader.shutil.copyfile", side_effect=PermissionError):
            self.assertFalse(self.app._install_subs_plugin_blocking())
        self.assertEqual(posted, [(self.app._server_plugin_fifa_running, ("SERVER16_Subs.asi",))])


class SetupLocaleTests(unittest.TestCase):
    def test_new_setup_strings_exist_in_every_language(self) -> None:
        for lang in ("en", "es", "pt"):
            catalog = json.loads((LOCALES / f"{lang}.json").read_text(encoding="utf-8"))
            for key in ("setup.section.extra_assets", "setup.section.extra_revmod", "setup.item.fsw_netmesh",
                        "setup.section.server_plugins", "setup.hint.server_plugins", "setup.item.ingame_menu", "button.uninstall_ingame_menu",
                        "setup.status.ingame_installed", "setup.status.ingame_update",
                        "setup.status.ingame_not_installed", "setup.status.ingame_no_package",
                        "setup.status.ingame_no_r3", "setup.status.ingame_plugin_no_loader",
                        "setup.status.ingame_plugin_disabled", "progress.setup.ingame_menu",
                        "message.ingame_menu.fifa_running", "message.ingame_menu.confirm_uninstall",
                        "setup.item.ropes_plugin", "setup.hint.ropes_plugin",
                        "setup.item.subs_plugin", "setup.hint.subs_plugin",
                        "setup.status.plugin_installed", "setup.status.plugin_outdated",
                        "setup.status.plugin_disabled", "setup.status.plugin_missing",
                        "setup.status.plugin_no_loader", "setup.status.plugin_not_bundled",
                        "message.server_plugin.fifa_running",
                        "dialog.editor.net_ropes_warning.missing", "dialog.editor.net_ropes_warning.disabled",
                        "dialog.editor.net_ropes_warning.outdated", "dialog.editor.net_ropes_warning.no_loader",
                        "dialog.editor.field.net_ropes", "dialog.editor.net_ropes_hint",
                        "dialog.editor.net_ropes.0", "dialog.editor.net_ropes.1",
                        "dialog.editor.net_ropes.2", "dialog.editor.net_ropes.3"):
                self.assertTrue(catalog.get(key), f"{lang}: {key}")


if __name__ == "__main__":
    unittest.main()
