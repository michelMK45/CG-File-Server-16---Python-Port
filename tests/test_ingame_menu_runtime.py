from __future__ import annotations

import os
import queue
import tempfile
import unittest
import unittest.mock
from pathlib import Path

from PIL import Image

from server16_py import ingame_datafile, ingame_images, ingame_menu_runtime, ingame_menu_texts
from server16_py.ingame_menu_runtime import DEFAULT_LABEL, NO_MATCH, NOT_YET, InGameMenuRuntime
from server16_py.ini_file import SessionIniFile


class FakeApp:
    """Enough of Server16App for InGameMenuRuntime: a game folder with the menu installed (or not), the
    packs' folders and the real SessionIniFile."""

    def __init__(self, base: Path, installed: bool = True) -> None:
        self.exedir = base
        self.ScoreBoard = base / "ScoreBoardGBD"
        self.TVLogo = base / "TVLogoGBD"
        for folder, packs in ((self.ScoreBoard, ("LaLiga", "Bundesliga", "UCL")), (self.TVLogo, ("ESPN", "DAZN"))):
            for pack in packs:
                (folder / pack).mkdir(parents=True)
        (self.TVLogo / "bad=name").mkdir()  # "=" cannot travel in the data text ("|" is not a valid folder name)
        (base / "FSW").mkdir()
        (base / "locale.ini").write_text("[LOCALE]\nUSE_LANGUAGE_SELECT = 0\nDEFAULT_LANGUAGE = spa,es\n",
                                         encoding="latin-1")   # FIP's: the game in Spanish
        self.targetpath = base / "StadiumGBD"
        for name in ("ARG - Bombonera", "ARG - Monumental", "ESP - Camp Nou", "Wembley"):
            (self.targetpath / name).mkdir(parents=True)
        thumbs = self.targetpath / "render" / "thumbnail" / "stadium"
        thumbs.mkdir(parents=True)
        Image.new("RGB", (640, 360), (10, 120, 30)).save(thumbs / "ESP - Camp Nou.jpg")
        for sub_dir in ("Images/PitchMowPattern", "Images/Nets"):
            folder = base / "FSW" / sub_dir
            folder.mkdir(parents=True)
            for stem in ("0", "1", "10"):
                Image.new("RGBA", (64, 128), (200, 200, 200, 255)).save(folder / f"{stem}.png")
        police = base / "FSW" / "Images" / "Police"
        police.mkdir(parents=True)
        Image.new("RGBA", (100, 100), (0, 0, 200, 255)).save(police / "4.png")
        for sub_dir, packs in (("Goalpost/GoalpostModel", ("1", "2")), ("Goalpost/GoalpostColor", ("Grey", "Black")),
                               ("NetMesh", ("Hex 1",)), ("Camera/EntranceScene", ("Aerial", "Classic"))):
            for pack in packs:
                (base / "FSW" / sub_dir / pack).mkdir(parents=True)
        Image.new("RGB", (200, 100)).save(base / "FSW" / "Goalpost" / "GoalpostModel" / "2" / "preview.png")
        Image.new("RGB", (200, 100)).save(base / "FSW" / "Camera" / "EntranceScene" / "Aerial" / "preview.png")
        Image.new("RGBA", (64, 64)).save(base / "FSW" / "NetMesh" / "Hex 1" / "net.png")
        (base / "FSW" / "Goalpost" / "GoalpostColor" / "Grey" / "post_textures.rx3").write_bytes(b"rx3")
        rendered = base / "rendered_grey.png"
        Image.new("RGB", (220, 220), (128, 128, 128)).save(rendered)
        self.stadium_runtime = type("FakeStadiumRuntime", (), {
            "render_goalpost_texture_preview": lambda _self, rx3, cache_key, reuse_cached=False:
                rendered if cache_key == "Grey" else None})()
        self.Movies = base / "MoviesGBD"
        for pack in ("LaLiga", "UCL", "Copa"):
            (self.Movies / pack).mkdir(parents=True)
        (self.Movies / "UCL" / "bootflowoutro.vp8").write_bytes(b"vp8 movie bytes")
        self.HID = ""
        self.AID = ""
        self.runtime_applied = 0
        self.settings_ini = SessionIniFile(base / "FSW" / "settings.ini")
        if installed:
            menu = base / ingame_menu_runtime.MENU_MOVIE
            menu.parent.mkdir(parents=True)
            menu.write_bytes(b"BIG4")
        self._worker_queue: queue.Queue = queue.Queue()
        self.logs: list[str] = []
        self.polls = 0

    def log(self, *parts, **_kwargs) -> None:
        self.logs.append(" ".join(str(p) for p in parts))

    def _schedule_worker_poll(self) -> None:
        self.polls += 1

    def tr(self, key: str, **_fields) -> str:
        return {"overlay.stadiums.all": "Todos", "overlay.stadiums.other": "Otros",
                "country.ARG": "Argentina", "country.ESP": "España"}.get(key, key)

    def _resolve_team_name(self, hid: str) -> str:
        return {"241": "FC Barcelona"}.get(hid, "")

    def _resolve_stadium_preview_path(self, name: str):
        p = self.targetpath / "render" / "thumbnail" / "stadium" / f"{name}.jpg"
        return p if p.exists() else None

    def apply_all_runtime(self) -> None:
        self.runtime_applied += 1


def read_data(app: FakeApp, lang: str | None = "spa") -> dict[str, str]:
    """The key=value lines of the menu.txt the runtime wrote (as SERVER16_Menu.asi hands it to the menu, chunk by
    chunk), its keys in `lang` as the menu shows them with FIFA in that language (None: as written)."""
    data = (app.exedir / ingame_menu_runtime.MENU_DATA).read_text(encoding="utf-8")
    text = ingame_datafile.unpack(ingame_datafile.split_menu_file(data)[0])
    lines = dict(line.split("=", 1) for line in text.split("\n"))
    if lang is None:
        return lines
    return {k: ingame_menu_texts.render(v, lang) for k, v in lines.items()}


def read_catalog(app: FakeApp) -> list[list[str]]:
    """The stadium catalog after the data in menu.txt (what SERVER16_Menu.asi answers GROUPS / STADIUMS from)."""
    data = (app.exedir / ingame_menu_runtime.MENU_DATA).read_text(encoding="utf-8")
    return [line.split("\t") for line in ingame_datafile.split_menu_file(data)[1].split("\n") if line]


def record_text(record) -> str:
    """A menu save as the menu sends it (CGFS16Call SAVE) and the plugin writes it to menu_out."""
    seq, fields = record
    return f"CGFS16OUT|v1|{seq}|" + "".join(f"{k}={i}:{t}|" for k, (i, t) in fields) + "END"


class SavesMixin:
    """menu_out files as SERVER16_Menu.asi writes them; needs self.app and self.rt."""
    _files = 0

    def drop(self, record, text: str | None = None) -> Path:
        """The plugin writes a save: menu_out/NNNNNNNN.txt."""
        folder = self.app.exedir / ingame_menu_runtime.SAVES_DIR
        folder.mkdir(parents=True, exist_ok=True)
        self._files += 1
        path = folder / f"{self._files:08d}.txt"
        path.write_bytes((text if text is not None else record_text(record)).encode("utf-8"))
        return path

    def save(self, pid: int, *records) -> int:
        """The menu saved (one file per record) and the app's next poll tick sees them, FIFA `pid` attached."""
        self.rt.attached(pid)
        for record in records:
            self.drop(record)
        return self.rt.poll_saves()


class InGameMenuRuntimeTests(SavesMixin, unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.app = FakeApp(Path(self._tmp.name))
        self.rt = InGameMenuRuntime(self.app)
        self.rt._images_started = True  # no preview thread in the tests (tested directly, it would race the cleanup)

    def test_menu_txt_says_the_style(self) -> None:
        self.rt.write_data("test", force=True)
        self.assertEqual(read_data(self.app, lang=None)["STYLE"], "native")
        self.app.settings = type("FakeSettings", (), {"data": {"INGAME_MENU_STYLE": "rich"}})()
        self.rt.write_data("test", force=True)
        self.assertEqual(read_data(self.app, lang=None)["STYLE"], "rich")
        self.app.settings.data["INGAME_MENU_STYLE"] = "bogus"
        self.assertEqual(self.rt.menu_style(), "native")

    def test_menu_on_screen_follows_the_page(self) -> None:
        self.assertFalse(self.rt.menu_on_screen)
        self.rt.on_page(None, ingame_menu_runtime.MENU_PAGE, 1)
        self.assertTrue(self.rt.menu_on_screen)
        self.rt.on_page(ingame_menu_runtime.MENU_PAGE, "game/screens/other/Page", 1)
        self.assertFalse(self.rt.menu_on_screen)

    def test_not_installed_does_nothing(self) -> None:
        with tempfile.TemporaryDirectory() as other:
            app = FakeApp(Path(other), installed=False)
            rt = InGameMenuRuntime(app)
            self.assertFalse(rt.write_data("test"))
            rt.on_page("game/screens/cgfs16/CGFS16Menu", "game/screens/fluxHub/FluxHub", 123)
            self.assertEqual(rt.poll_saves(), 0)
            self.assertFalse((Path(other) / ingame_menu_runtime.MENU_DATA).exists())
            self.assertEqual(app.polls, 0)

    def test_data_carries_the_packs_and_the_default_assignment(self) -> None:
        self.app.settings_ini.write("0", "UCL", "Scoreboard")
        self.app.settings_ini.save()
        self.assertTrue(self.rt.write_data("test"))
        d = read_data(self.app)
        self.assertEqual(d["SCOREBOARD"].split("|"), [DEFAULT_LABEL, "Bundesliga", "LaLiga", "UCL"])
        self.assertEqual(d["SCOREBOARD_SEL"], "3")
        self.assertEqual(d["TVLOGO"].split("|"), [DEFAULT_LABEL, "DAZN", "ESPN"])  # "bad=name" left out
        self.assertEqual(d["TVLOGO_SEL"], "0")
        self.assertEqual(d["STADIUM"], NO_MATCH)        # no match context: the Estadio tab says where to open it
        self.assertEqual(d["MOVIES"], NO_MATCH)
        self.assertEqual(d["KITS"], NO_MATCH)          # Equipaciones too (ingame_kits)
        self.assertEqual(d["ACK"], "0")
        self.assertFalse(self.rt.write_data("again"))            # nothing changed
        self.assertTrue(self.rt.write_data("again", force=True))

    def test_a_save_file_is_applied_and_deleted(self) -> None:
        record = (1, (("SCOREBOARD", (1, "Bundesliga")), ("TVLOGO", (2, "ESPN")), ("STADIUM", (0, NOT_YET))))
        self.rt.on_page("game/screens/fluxHub/FluxHub", ingame_menu_runtime.MENU_PAGE, 77)
        self.rt.on_page(ingame_menu_runtime.MENU_PAGE, "game/screens/fluxHub/FluxHub", 77)
        self.assertEqual(self.app.polls, 0)                       # no memory scan, no worker
        path = self.drop(record)
        self.assertEqual(self.rt.poll_saves(), 1)
        self.assertFalse(path.exists())
        self.assertEqual(self.rt.poll_saves(), 0)
        self.assertEqual(self.app.settings_ini.read("0", "Scoreboard"), "Bundesliga")
        self.assertEqual(self.app.settings_ini.read("0", "TVLogo"), "ESPN")
        self.assertEqual(self.rt.last_seq, 1)
        d = read_data(self.app)                                   # written again for the menu, with the ack
        self.assertEqual((d["ACK"], d["SCOREBOARD_SEL"], d["TVLOGO_SEL"]), ("1", "1", "2"))

    def test_same_or_older_save_is_not_applied_again(self) -> None:
        self.rt.attached(5)
        self.rt.last_seq = 3
        self.assertEqual(self.save(5, (3, (("TVLOGO", (1, "DAZN")),))), 0)
        self.assertEqual(self.app.settings_ini.read("0", "TVLogo"), "")
        self.assertIn("already applied", self.app.logs[-1])
        self.assertEqual(list((self.app.exedir / ingame_menu_runtime.SAVES_DIR).iterdir()), [])

    def test_saves_are_applied_in_file_order(self) -> None:
        self.assertEqual(self.save(5, (1, (("TVLOGO", (1, "DAZN")),)), (2, (("TVLOGO", (2, "ESPN")),))), 2)
        self.assertEqual(self.app.settings_ini.read("0", "TVLogo"), "ESPN")
        self.assertEqual(self.rt.last_seq, 2)

    def test_a_save_made_while_the_app_was_closed_is_dropped(self) -> None:
        self.rt.attached(5)
        old = self.drop((1, (("TVLOGO", (1, "DAZN")),)))
        before = self.rt._started - 3600
        os.utime(old, (before, before))
        self.assertEqual(self.rt.poll_saves(), 0)
        self.assertFalse(old.exists())
        self.assertEqual(self.app.settings_ini.read("0", "TVLogo"), "")
        self.assertIn("while the app was closed", self.app.logs[-1])

    def test_an_unreadable_save_is_logged_and_the_next_one_applied(self) -> None:
        self.rt.attached(5)
        bad = self.drop(None, text="CGFS16OUT|v1|1|TVLOGO=1:DA")   # cut short
        self.drop((1, (("TVLOGO", (2, "ESPN")),)))
        self.assertEqual(self.rt.poll_saves(), 1)
        self.assertFalse(bad.exists())
        self.assertTrue(any("could not be read" in line for line in self.app.logs))
        self.assertEqual(self.app.settings_ini.read("0", "TVLogo"), "ESPN")

    def test_saves_wait_until_fifa_is_attached(self) -> None:
        path = self.drop((1, (("TVLOGO", (1, "DAZN")),)))
        self.assertEqual(self.rt.poll_saves(), 0)                 # no FIFA: left for later
        self.assertTrue(path.exists())
        self.rt.attached(5)
        self.assertEqual(self.rt.poll_saves(), 1)

    def test_a_save_that_cannot_be_deleted_is_handled_once(self) -> None:
        """An antivirus or indexer lock on menu_out/NNNNNNNN.txt: applied once, one log line, then left alone
        (not read and logged again every 500 ms)."""
        self.rt.attached(5)
        self.drop((1, (("TVLOGO", (1, "DAZN")),)))
        with unittest.mock.patch.object(Path, "unlink", side_effect=PermissionError("locked")):
            self.assertEqual(self.rt.poll_saves(), 1)
            logged = len(self.app.logs)
            for _ in range(5):
                self.assertEqual(self.rt.poll_saves(), 0)
        self.assertEqual(len(self.app.logs), logged)
        self.assertEqual(sum("could not delete" in line for line in self.app.logs), 1)
        self.assertEqual(self.app.settings_ini.read("0", "TVLogo"), "DAZN")

    def test_no_saves_folder_is_fine(self) -> None:
        self.rt.attached(5)
        self.assertEqual(self.rt.poll_saves(), 0)

    def test_default_resets_and_texts_win_over_moved_indices(self) -> None:
        ini = self.app.settings_ini
        ini.write("0", "LaLiga", "Scoreboard")
        ini.write("0", "DAZN", "TVLogo")
        ini.save()
        # the scoreboard back to default (index 0), the TV logo by text (its index is stale)
        self.rt.apply({"SCOREBOARD": (0, DEFAULT_LABEL), "TVLOGO": (1, "ESPN"), "KITS": (0, NOT_YET)})
        reloaded = SessionIniFile(self.app.exedir / "FSW" / "settings.ini")
        self.assertFalse(reloaded.key_exists("0", "Scoreboard"))
        self.assertEqual(reloaded.read("0", "TVLogo"), "ESPN")
        self.rt.apply({"TVLOGO": (9, "Gone")})                    # not a pack any more: ignored
        self.assertEqual(SessionIniFile(self.app.exedir / "FSW" / "settings.ini").read("0", "TVLogo"), "ESPN")

    def test_new_fifa_session_resets_the_sequence(self) -> None:
        self.rt.attached(10)
        self.rt.last_seq = 4
        self.rt.attached(10)
        self.assertEqual(self.rt.last_seq, 4)
        self.rt.attached(11)
        self.assertEqual(self.rt.last_seq, 0)

    def test_scoreboard_and_tvlogo_scopes_like_the_overlay(self) -> None:
        ini = self.app.settings_ini
        ini.write("241", "UCL", "HomeTeamScoreBoard")
        ini.write("241vs73", "DAZN", "DerbyTvLogo")
        ini.write("0", "LaLiga", "Scoreboard")
        ini.write("12", "Bundesliga", "Scoreboard")
        ini.save()
        self.app.HID, self.app.AID, self.app.TOURNAME = "241", "73", "12"
        self.rt.context_changed()
        d = read_data(self.app)
        self.assertEqual((d["ROWS_SCOREBOARD"], d["PARENT_SCOREBOARD"]), ("SCOREBOARDSCOPE|SCOREBOARD", "SCOREBOARDSCOPE"))
        self.assertEqual(d["SCOREBOARDSCOPE"].split("|"), ["Equipo local (FC Barcelona)", "Derbi (FC Barcelona - 73)",
                                                            "Por defecto / Amistoso", "Torneo (12)"])
        self.assertEqual(d["SCOREBOARDSCOPE_SEL"], "3")                  # default_scope_for_scoreboard: tournament
        names = d["SCOREBOARD"].split("|")
        self.assertEqual([names[int(d[f"SCOREBOARD_SEL@{g}"])] for g in range(4)],
                         ["UCL", DEFAULT_LABEL, "LaLiga", "Bundesliga"])
        tv = d["TVLOGO"].split("|")
        self.assertEqual(tv[int(d["TVLOGO_SEL@1"])], "DAZN")
        self.assertEqual(d["TVLOGOSCOPE_SEL"], "3")
        # saved per scope: the derby's scoreboard, the home team's TV logo back to default
        self.rt.attached(5)
        record = (1, (("SCOREBOARDSCOPE", (1, "Derbi (FC Barcelona - 73)")), ("SCOREBOARD", (3, "UCL")),
                      ("TVLOGOSCOPE", (1, "Derbi (FC Barcelona - 73)")), ("TVLOGO", (0, DEFAULT_LABEL))))
        self.save(5, record)
        saved = SessionIniFile(self.app.exedir / "FSW" / "settings.ini")
        self.assertEqual(saved.read("241vs73", "DerbyScoreBoard"), "UCL")
        self.assertFalse(saved.key_exists("241vs73", "DerbyTvLogo"))
        self.assertEqual(saved.read("0", "Scoreboard"), "LaLiga")       # the others as they were
        self.assertEqual(self.app.runtime_applied, 1)

    def test_scoreboard_one_scope_without_a_match(self) -> None:
        self.rt.write_data("test")                                       # opened from the hub tile: no match
        d = read_data(self.app)
        self.assertNotIn("ROWS_SCOREBOARD", d)
        self.assertEqual(d["TITLE_SCOREBOARD"], "Marcador · Por defecto / Amistoso")
        self.assertEqual(d["TITLE_TVLOGO"], "Logo TV · Por defecto / Amistoso")
        self.app.HID = "241"                                             # a friendly: home team is the default
        self.rt.write_data("test")
        d = read_data(self.app)
        self.assertEqual(d["SCOREBOARDSCOPE"].split("|"), ["Equipo local (FC Barcelona)", "Por defecto / Amistoso"])
        self.assertEqual(d["SCOREBOARDSCOPE_SEL"], "0")

    def test_scoreboard_and_tvlogo_previews(self) -> None:
        thumbs = self.app.ScoreBoard / "UCL" / "render" / "thumbnail"
        thumbs.mkdir(parents=True)
        Image.new("RGB", (600, 120), (0, 0, 90)).save(thumbs / "Preview.jpg")   # any picture there, as the F12
        self.rt._images_started = False
        self.rt.start_images()
        event = self.app._worker_queue.get(timeout=30)
        self.rt.on_images_done(*event[1:])
        dds = ingame_images.asset_image_file(self.app.exedir, "scoreboard", "UCL")
        self.assertEqual(len(dds.read_bytes()), 128 + 320 * 180 * 4)
        self.rt.write_data("test", force=True)
        d = read_data(self.app)
        self.assertEqual(d["IMG_SCOREBOARD"].split("|"), ["", ingame_images.SCOREBOARD_PLACEHOLDER_REL,
                                                          ingame_images.SCOREBOARD_PLACEHOLDER_REL,
                                                          ingame_images.asset_image_rel("scoreboard", "UCL")])
        self.assertEqual(d["IMG_TVLOGO"].split("|"), ["", ingame_images.TVLOGO_PLACEHOLDER_REL,
                                                      ingame_images.TVLOGO_PLACEHOLDER_REL])

    def test_country_flags_for_the_rich_picker(self) -> None:
        """FLAGS names only the catalog's countries, once their picture is in the game folder; Other has none."""
        self.app.HID = "241"
        self.rt.write_data("test", force=True)
        self.assertNotIn("FLAGS", read_data(self.app))
        self.rt._images_started = False
        self.rt.start_images()
        event = self.app._worker_queue.get(timeout=30)
        self.rt.on_images_done(*event[1:])
        self.assertEqual(sorted(read_data(self.app)["FLAGS"].split("|")), ["ARG:ar", "ESP:es"])
        dds = self.app.exedir / "data" / "ui" / ingame_images.flag_image_rel("es")
        self.assertEqual(ingame_images.flag_image_rel("es"), "cgfs16/img/flag/es.dds")
        data = dds.read_bytes()
        height, width = (int.from_bytes(data[at:at + 4], "little") for at in (12, 16))
        self.assertEqual(len(data), 128 + width * height * 4)
        source = self.app.exedir / "es.png"
        Image.new("RGB", (40, 27)).save(source)
        os.utime(source, (1, 1))
        self.assertEqual(ingame_images.ensure_flag_images(self.app.exedir, [("es", source)]), (0, 1))   # up to date
        self.assertEqual(ingame_images.ensure_flag_images(self.app.exedir, [("xx", source.with_name("no.png"))]), (0, 0))

    def test_previews_made_like_the_apps_for_packs_without_a_thumbnail(self) -> None:
        """Most scoreboard / TV logo packs have no render/thumbnail picture: the menu gets the preview the app and
        the F12 show (scoreboard_preview / tvlogo_preview decode it from the pack's .big), and each movie a still
        (movie_still) under its video."""
        from unittest import mock
        made = self.app.exedir / "made.png"
        Image.new("RGB", (400, 100), (200, 0, 0)).save(made)
        calls = []

        def board(folder, cache_dir):
            calls.append(("sb", Path(folder).name, Path(cache_dir).name))
            return made if Path(folder).name == "LaLiga" else None

        def logo(folder, cache_dir):
            calls.append(("tv", Path(folder).name, Path(cache_dir).name))
            return made if Path(folder).name == "ESPN" else None

        def still(movie, cache_dir):
            calls.append(("mov", Path(movie).parent.name, Path(cache_dir).name))
            return made

        self.app.HID = "241"
        with mock.patch("server16_py.scoreboard_preview.resolve_scoreboard_preview_path", board), \
                mock.patch("server16_py.tvlogo_preview.resolve_tvlogo_preview_path", logo), \
                mock.patch("server16_py.movie_still.render_movie_still", still):
            self.rt._images_started = False
            self.rt.start_images()
            event = self.app._worker_queue.get(timeout=30)
        self.rt.on_images_done(*event[1:])
        self.assertIn(("sb", "LaLiga", "scoreboard_previews"), calls)       # the app's own caches
        self.assertIn(("tv", "ESPN", "tvlogo_previews"), calls)
        self.assertIn(("mov", "UCL", "movie_previews"), calls)
        self.rt.write_data("test", force=True)
        d = read_data(self.app)
        self.assertEqual(d["IMG_SCOREBOARD"].split("|")[2], ingame_images.asset_image_rel("scoreboard", "LaLiga"))
        self.assertEqual(d["IMG_TVLOGO"].split("|")[2], ingame_images.asset_image_rel("tvlogo", "ESPN"))
        self.assertEqual(d["IMG_MOVIES"].split("|")[-1], ingame_images.asset_image_rel("movie", "UCL"))
        self.assertTrue(d["VID_MOVIES"].split("|")[-1])                     # the video still plays over it

    def test_a_big_stadium_list_goes_in_chunks_the_plugin_can_answer(self) -> None:
        """FIFA Infinity 9 (2026-11-14): 949 stadiums made one 86 KB data string and FIFA crashed opening the
        menu. Now no chunk of menu.txt is over ingame_datafile.MENU_CHUNK_BYTES (one CGFS16Call answer) and the
        lists read back whole, with no limit on the number of chunks."""
        for i in range(1600):
            (self.app.targetpath / f"ESP - Estadio de prueba número {i:04d} (Liga)").mkdir()
        self.app.settings_ini.write("241", "ESP - Camp Nou,4,0,0", "stadium")
        self.app.settings_ini.save()
        self.app.HID = "241"
        self.rt.context_changed()
        data = (self.app.exedir / ingame_menu_runtime.MENU_DATA).read_text(encoding="utf-8")
        chunks = ingame_datafile.split_menu_file(data)[0]
        self.assertGreater(len(data.encode("utf-8")), 65536)
        self.assertLessEqual(max(len(c.encode("utf-8")) for c in chunks), ingame_datafile.MENU_CHUNK_BYTES)
        d = read_data(self.app)
        self.assertNotIn("STADIUM", d)                                   # the stadiums are in the catalog now
        self.assertEqual(d["STADIUM_LIST"], "ESP - Camp Nou")
        self.assertEqual(sum(1 for row in read_catalog(self.app) if row[0] == "S"), 1604)

    def test_menu_txt_that_cannot_be_written_is_retried(self) -> None:
        with unittest.mock.patch.object(ingame_menu_runtime.os, "replace", side_effect=PermissionError("in use")):
            self.assertFalse(self.rt.write_data("test"))
        self.assertTrue(any("menu.txt not written" in line for line in self.app.logs))
        self.assertTrue(self.rt.write_data("test"))                # same content, written now
        self.assertFalse(list((self.app.exedir / ingame_menu_runtime.MENU_DATA).parent.glob("*.tmp")))

    def test_stadium_list_per_scope(self) -> None:
        ini = self.app.settings_ini
        ini.write("241", "ESP - Camp Nou,4,0,0", "stadium")             # home team: one stadium
        ini.write("12", "Wembley,ARG - Bombonera,1,2,3", "comp")         # tournament: legacy shared-triple
        ini.save()
        self.app.HID, self.app.TOURNAME = "241", "12"
        self.rt.context_changed()
        d = read_data(self.app)
        self.assertEqual(d["ROWS_STADIUM"], "STADIUMSCOPE|STADIUM|STADIUMPOLICE|STADIUMPITCH|STADIUMNET|STADIUMGOALPOST|STADIUMGOALPOSTTEX|STADIUMNETMESH|STADIUMENTRANCECAM")
        self.assertEqual((d["PARENT_STADIUM"], d["LIST_STADIUM"]), ("STADIUMSCOPE", "STADIUM"))   # a list tab
        self.assertEqual(d["STADIUMSCOPE"].split("|"), ["Equipo local (FC Barcelona)", "Torneo (12)"])
        self.assertEqual(d["STADIUMSCOPE_SEL"], "1")                     # the app's default scope: tournament
        self.assertNotIn("STADIUM", d)
        self.assertEqual(d["STADIUM_LIST@0"], "ESP - Camp Nou")                 # names, never positions
        self.assertEqual(d["STADIUM_LIST@1"], "Wembley|ARG - Bombonera")
        self.assertEqual(d["TITLE_STADIUMADD"], "+ Agregar estadio")
        self.assertNotIn("STADIUMMATCH_SEL@1", d)                        # nothing chosen: "Selector/Al azar"
        self.app.settings_ini.write("comp_12", "ARG - Bombonera", "ForcedStadium")
        self.app.settings_ini.save()
        self.rt.write_data("test", force=True)
        self.assertEqual(read_data(self.app)["STADIUMMATCH_SEL@1"], "2")
        self.app._kickoff_generation = 1                                 # another match: the forced one stays
        self.rt.write_data("test", force=True)
        self.assertEqual(read_data(self.app)["STADIUMMATCH_SEL@1"], "2")

    def test_one_scope_has_no_scope_row(self) -> None:
        self.app.HID = "241"                                             # a friendly: only the home team
        self.rt.context_changed()
        d = read_data(self.app)
        self.assertEqual(d["ROWS_STADIUM"], "STADIUM|STADIUMPOLICE|STADIUMPITCH|STADIUMNET|STADIUMGOALPOST|STADIUMGOALPOSTTEX|STADIUMNETMESH|STADIUMENTRANCECAM")
        for key in ("PARENT_STADIUM", "STADIUMSCOPE", "TITLE_STADIUMSCOPE", "STADIUM_LIST@0"):
            self.assertNotIn(key, d)                                     # FIFA greys out a one-value row
        self.assertEqual((d["TITLE_STADIUM"], d["STADIUM_LIST"]), ("Estadio · Equipo local (FC Barcelona)", ""))
        self.rt.attached(5)
        self.save(5, (1, (("SV1_STADIUM", (0, "Wembley")),)))           # the menu sends 0: the name counts
        self.assertEqual(SessionIniFile(self.app.exedir / "FSW" / "settings.ini").read("241", "stadium"),
                         "Wembley,4,0,0")
        self.assertEqual(self.app.runtime_applied, 1)
        d = read_data(self.app)
        self.assertEqual(d["STADIUM_LIST"], "Wembley")                  # the list the menu shows next time
        self.assertNotIn("IMG_STADIUMLIST@0", d)
        self.assertIn("STADIUMPOLICE_SEL@Wembley", d)                   # one scope: "@<name>", not "@0.<name>"

    def test_stadium_options_rows_and_current_values(self) -> None:
        ini = self.app.settings_ini
        ini.write("241", "ESP - Camp Nou,7,10,1", "stadium")
        ini.write("12", "Wembley,2,0,0", "comp")
        ini.write("ESP - Camp Nou", "2", "stadiumgoalpost")
        ini.save()
        self.app.HID, self.app.TOURNAME = "241", "12"
        self.rt.context_changed()
        d = read_data(self.app)
        self.assertEqual(d["STADIUMPOLICE"], "1|2|3|4|5|6|7|8|9|10")
        self.assertEqual(d["STADIUMPOLICE_DEF"], "3")                      # police 4, as the F12 wizard
        self.assertEqual(d["STADIUMPITCH"], "0|1|10")
        self.assertEqual(d["STADIUMGOALPOST"].split("|"), ["Ninguno (el del estadio)", "1", "2"])
        self.assertEqual(d["PARENT_STADIUMNET"], "STADIUM")
        camp, wembley = "ESP - Camp Nou", "Wembley"
        self.assertEqual(d[f"STADIUMPOLICE_SEL@0.{camp}"], "6")             # police 7 in the home team's entry
        self.assertEqual(d[f"STADIUMPITCH_SEL@0.{camp}"], "2")              # pitch "10"
        self.assertEqual(d[f"STADIUMPOLICE_SEL@1.{wembley}"], "1")          # police 2 in the tournament's entry
        self.assertNotIn(f"STADIUMPOLICE_SEL@1.{camp}", d)                  # not in that scope: the default
        self.assertEqual(d[f"STADIUMGOALPOST_SEL@0.{camp}"], "2")           # packs: by stadium, every scope
        self.assertEqual(d[f"STADIUMGOALPOST_SEL@1.{camp}"], "2")

    def test_the_catalog_for_the_picker(self) -> None:
        """menu.txt ends with the catalog SERVER16_Menu.asi pages through: groups ('*' first, labels as the F12's
        chips) and every stadium with its group, first letter and search text; assigned ones no longer in
        StadiumGBD are not listed; a stadium name with accents keys its option values by name."""
        (self.app.targetpath / "ESP - Estadio de la Cerámica").mkdir()
        ini = self.app.settings_ini
        ini.write("241", "ESP - Estadio de la Cerámica,7,0,0,ESP - Gone,4,0,0", "stadium")
        ini.save()
        self.app.HID = "241"
        self.rt.context_changed()
        catalog = read_catalog(self.app)
        groups = [row for row in catalog if row[0] == "G"]
        self.assertEqual(groups[0], ["G", "*", "Todos", "5"])
        self.assertEqual({(g[1], g[2], g[3]) for g in groups[1:]},
                         {("ARG", "Argentina", "2"), ("ESP", "España", "2"), ("", "Otros", "1")})
        stadiums = {row[1]: row for row in catalog if row[0] == "S"}
        self.assertEqual(sorted(stadiums), ["ARG - Bombonera", "ARG - Monumental", "ESP - Camp Nou",
                                            "ESP - Estadio de la Cerámica", "Wembley"])
        ceramica = stadiums["ESP - Estadio de la Cerámica"]
        self.assertEqual(ceramica[2:5], ["Estadio de la Cerámica", "ESP", "E"])
        self.assertIn("ceramica", ceramica[5])                                # search text: accents folded
        self.assertEqual(len(ceramica), 7)
        d = read_data(self.app)
        self.assertEqual(d["STADIUM_LIST"], "ESP - Estadio de la Cerámica")   # "ESP - Gone": not on disk
        self.assertEqual(d["STADIUMPOLICE_SEL@ESP - Estadio de la Cerámica"], "6")
        self.assertEqual((d["TITLE_STADIUMGROUP"], d["TITLE_STADIUMSEARCH"], d["TITLE_STADIUMPAGE"],
                          d["STADIUMSEARCH_EMPTY"]), ("País", "Buscar", "Página", "(pulsa A)"))
        self.assertFalse([k for k in d if "STADIUMLETTER" in k])           # no Letra row since prueba 23
        for key in ("DESC_STADIUMGROUP", "DESC_STADIUMSEARCH", "DESC_STADIUMPAGE",
                    "DESC_STADIUMPICK", "STADIUMPICK_NONE"):
            self.assertTrue(d[key])

    def test_the_catalog_again_once_the_team_db_loaded(self) -> None:
        """The team DB loads in a worker after the app starts: a catalog written before it has no clubs, and the
        first write after it must rebuild it, so Buscar finds a stadium by its club (final review #1)."""
        from types import SimpleNamespace
        (self.app.targetpath / "ESP - Santiago Bernabeu").mkdir()
        self.app.HID = "241"
        self.rt.context_changed()
        bernabeu = lambda: next(r for r in read_catalog(self.app) if r[0] == "S" and r[1] == "ESP - Santiago Bernabeu")  # noqa: E731
        self.assertNotIn("real madrid", bernabeu()[5])
        self.app.settings_ini.write("243", "ESP - Santiago Bernabeu,7,0,0", "stadium")
        self.app.settings_ini.save()
        self.app.team_db = SimpleNamespace(team_cache={"243": "Real Madrid"})
        self.rt.write_data("teams loaded")
        self.assertIn("real madrid", bernabeu()[5])

    def test_stadium_options_saved_like_the_wizard(self) -> None:
        ini = self.app.settings_ini
        ini.write("241", "ESP - Camp Nou,7,10,1", "stadium")
        ini.write("ESP - Camp Nou", "1", "stadiumgoalpost")
        ini.save()
        self.app.HID = "241"
        self.rt.write_data("test")
        self.rt.attached(5)
        fields = (("SV1_STADIUM", (2, "ESP - Camp Nou")), ("SV1_STADIUMPOLICE", (8, "9")), ("SV1_STADIUMPITCH", (0, "0")),
                  ("SV1_STADIUMNET", (1, "1")), ("SV1_STADIUMGOALPOST", (0, "Ninguno (el del estadio)")),
                  ("SV1_STADIUMGOALPOSTTEX", (2, "Black")), ("SV1_STADIUMNETMESH", (0, "Ninguno (el del estadio)")),
                  ("SV1_STADIUMENTRANCECAM", (1, "Aerial")))
        self.save(5, (1, fields))
        saved = SessionIniFile(self.app.exedir / "FSW" / "settings.ini")
        self.assertEqual(saved.read("241", "stadium"), "ESP - Camp Nou,9,0,1")      # same stadium, new triple
        self.assertFalse(saved.key_exists("ESP - Camp Nou", "stadiumgoalpost"))    # "Ninguno": no override
        self.assertEqual(saved.read("ESP - Camp Nou", "stadiumgoalposttexture"), "Black")
        self.assertEqual(saved.read("ESP - Camp Nou", "stadiumentrancecam"), "Aerial")
        self.assertFalse(saved.items("ForcedStadium"))                              # saving fixes nothing
        self.assertEqual(self.app.runtime_applied, 1)
        # only a pack changes: the packs are written, the entry stays, the runtime is applied again
        fields2 = fields[:6] + (("SV1_STADIUMENTRANCECAM", (2, "Classic")),)
        self.save(5, (2, fields2))
        saved = SessionIniFile(self.app.exedir / "FSW" / "settings.ini")
        self.assertEqual(saved.read("ESP - Camp Nou", "stadiumentrancecam"), "Classic")
        self.assertEqual(saved.read("241", "stadium"), "ESP - Camp Nou,9,0,1")
        self.assertEqual(self.app.runtime_applied, 2)

    def test_option_pictures_become_dds(self) -> None:
        self.app.HID = "241"
        self.rt._images_started = False
        self.rt.start_images()
        event = self.app._worker_queue.get(timeout=20)
        self.assertEqual(event[0], "ingame_menu_images")
        self.rt.on_images_done(*event[1:])
        net = ingame_images.asset_image_file(self.app.exedir, "net", "10")
        self.assertEqual(len(net.read_bytes()), 128 + 320 * 180 * 4)
        self.rt.write_data("test", force=True)
        d = read_data(self.app)
        self.assertEqual(d["IMG_STADIUMNET"].split("|")[2], ingame_images.asset_image_rel("net", "10"))
        # every option has its picture where the F12 wizard has one
        self.assertEqual(d["IMG_STADIUMPOLICE"].split("|")[3], ingame_images.asset_image_rel("police", "4"))
        self.assertEqual(d["IMG_STADIUMGOALPOST"].split("|"), ["", "", ingame_images.asset_image_rel("goalpost", "2")])
        self.assertEqual(d["IMG_STADIUMENTRANCECAM"].split("|")[1], ingame_images.asset_image_rel("entrancecam", "Aerial"))
        self.assertEqual(d["IMG_STADIUMNETMESH"].split("|")[1], ingame_images.asset_image_rel("netmesh", "Hex 1"))
        tex = d["IMG_STADIUMGOALPOSTTEX"].split("|")   # None, Black (no .rx3), Grey (rendered)
        self.assertEqual(tex, ["", "", ingame_images.asset_image_rel("goalposttex", "Grey")])

    def tmp_placeholder(self) -> str:
        path = Path(self._tmp.name) / "stadium-placeholder.png"
        Image.new("RGB", (400, 225), (40, 40, 40)).save(path)
        return str(path)

    def test_movie_scopes_values_and_videos(self) -> None:
        ini = self.app.settings_ini
        ini.write("241vs73", "Copa", "DerbyMatch")
        ini.write("12", "UCL", "movies")
        ini.save()
        self.app.HID, self.app.AID, self.app.TOURNAME = "241", "73", "12"
        movies = [("UCL", self.app.Movies / "UCL" / "bootflowoutro.vp8")]
        self.assertEqual(ingame_images.ensure_movie_videos(self.app.exedir, movies), (1, 1))
        linked = ingame_images.movie_video_file(self.app.exedir, "UCL")
        self.assertEqual(linked.read_bytes(), b"vp8 movie bytes")
        self.assertEqual(ingame_images.ensure_movie_videos(self.app.exedir, movies), (0, 1))   # kept
        self.rt.context_changed()
        d = read_data(self.app)
        self.assertEqual(d["ROWS_MOVIES"], "MOVIESCOPE|MOVIES")
        self.assertEqual(d["MOVIESCOPE"].split("|"),
                         ["Equipo local (FC Barcelona)", "Derbi (FC Barcelona - 73)", "Torneo (12)"])
        self.assertEqual(d["MOVIESCOPE_SEL"], "2")                  # default_scope_for_movie: the tournament
        names = d["MOVIES"].split("|")
        self.assertEqual(names, [DEFAULT_LABEL, "Copa", "LaLiga", "UCL"])
        self.assertEqual([names[int(d[f"MOVIES_SEL@{g}"])] for g in range(3)], [DEFAULT_LABEL, "Copa", "UCL"])
        self.assertEqual(d["VID_MOVIES"].split("|"), ["", "", "", ingame_images.movie_video_play_path("UCL")])
        self.assertTrue(ingame_images.movie_video_play_path("UCL").startswith("data\\ui\\cgfs16\\mov\\"))

    def test_movie_saved_per_scope(self) -> None:
        self.app.HID, self.app.AID = "241", "73"
        self.rt.write_data("test")
        self.rt.attached(5)
        record = (1, (("MOVIESCOPE", (1, "Derbi (FC Barcelona - 73)")), ("MOVIES", (2, "LaLiga"))))
        self.save(5, record)
        saved = SessionIniFile(self.app.exedir / "FSW" / "settings.ini")
        self.assertEqual(saved.read("241vs73", "DerbyMatch"), "LaLiga")
        self.assertEqual(self.app.runtime_applied, 1)
        self.save(5, (2, (("MOVIESCOPE", (1, "Derbi (FC Barcelona - 73)")),
                                      ("MOVIES", (0, DEFAULT_LABEL)))))
        self.assertFalse(SessionIniFile(self.app.exedir / "FSW" / "settings.ini").key_exists("241vs73", "DerbyMatch"))
        self.assertEqual(self.app.runtime_applied, 2)

    def test_install_changed_writes_the_data_again(self) -> None:
        started = []
        self.rt.start_images = lambda: started.append(self.rt._images_started)
        self.rt.write_data("test")
        target = self.app.exedir / ingame_menu_runtime.MENU_DATA
        target.unlink()
        self.rt.write_data("test")
        self.assertFalse(target.exists())          # same data: not written again
        self.rt.install_changed()                  # Setup installed / updated the menu
        self.assertTrue(target.exists())
        self.assertEqual(started[-1], False)       # the previews are made again too

    def test_app_start_writes_the_style_before_fifa_starts(self) -> None:
        # SERVER16_Menu.asi reads STYLE once, when FIFA starts: the file must be current before FIFA, not only
        # after the app first sees a page or a match (prueba 24: the plugin read the old STYLE=native)
        self.rt.start_images = lambda: None
        self.app.settings = type("FakeSettings", (), {"data": {"INGAME_MENU_STYLE": "native"}})()
        self.rt.write_data("test")
        self.app.settings.data["INGAME_MENU_STYLE"] = "rich"   # changed while the app was closed
        fresh = InGameMenuRuntime(self.app)
        fresh.start_images = lambda: None
        fresh.app_started()
        self.assertEqual(read_data(self.app, lang=None)["STYLE"], "rich")

    def test_the_data_names_the_apps_lock_only_while_it_holds_one(self) -> None:
        # SERVER16_Menu.asi shows a notice instead of the menu when that lock is gone
        self.rt.write_data("test", force=True)
        self.assertNotIn("APP", read_data(self.app, lang=None))
        with unittest.mock.patch.object(ingame_menu_runtime.single_instance, "held_name", lambda: "Local\\S16_x"):
            self.rt.write_data("test", force=True)
        self.assertEqual(read_data(self.app, lang=None)["APP"], "Local\\S16_x")

    def test_app_start_writes_nothing_without_the_menu(self) -> None:
        app = FakeApp(Path(self._tmp.name) / "bare", installed=False)
        rt = InGameMenuRuntime(app)
        rt.app_started()
        self.assertFalse((app.exedir / ingame_menu_runtime.MENU_DATA).exists())

    def test_one_movie_scope_has_no_scope_row(self) -> None:
        self.app.HID = "241"
        self.rt.context_changed()
        d = read_data(self.app)
        self.assertNotIn("ROWS_MOVIES", d)
        self.assertEqual(d["TITLE_MOVIES"], "Vídeos · Equipo local (FC Barcelona)")
        self.rt.attached(5)
        self.save(5, (1, (("MOVIES", (3, "UCL")),)))
        self.assertEqual(SessionIniFile(self.app.exedir / "FSW" / "settings.ini").read("241", "TeamMovies"), "UCL")

    def test_stadium_previews_become_dds_and_go_in_the_data(self) -> None:
        self.app.HID = "241"
        made, available = ingame_images.ensure_stadium_images(
            self.app.exedir, self.rt.stadium_names(), self.app._resolve_stadium_preview_path)
        self.assertEqual((made, available), (1, 1))
        dds = ingame_images.stadium_image_file(self.app.exedir, "ESP - Camp Nou")
        self.assertEqual(dds.read_bytes()[:4], b"DDS ")
        self.assertEqual(len(dds.read_bytes()), 128 + 320 * 180 * 4)
        self.app.settings_ini.write("241", "ARG - Bombonera,4,0,0,ESP - Camp Nou,4,0,0", "stadium")
        self.app.settings_ini.save()
        self.rt.write_data("test", force=True)
        images = read_data(self.app)["IMG_STADIUMLIST"].split("|")      # the assigned ones, in their order
        self.assertEqual(images, ["", ingame_images.stadium_image_rel("ESP - Camp Nou")])
        previews = {row[1]: row[6] for row in read_catalog(self.app) if row[0] == "S"}
        self.assertEqual(previews["ESP - Camp Nou"], ingame_images.stadium_image_rel("ESP - Camp Nou"))
        self.assertEqual(previews["Wembley"], "")
        # the placeholder (made by the images worker): stadiums without a preview get it
        ingame_images.ensure_placeholder(self.app.exedir, Path(self.tmp_placeholder()))
        self.rt.write_data("test", force=True)
        images = read_data(self.app)["IMG_STADIUMLIST"].split("|")
        self.assertEqual(images, [ingame_images.PLACEHOLDER_REL, ingame_images.stadium_image_rel("ESP - Camp Nou")])
        previews = {row[1]: row[6] for row in read_catalog(self.app) if row[0] == "S"}
        self.assertEqual(previews["Wembley"], ingame_images.PLACEHOLDER_REL)
        self.assertEqual(ingame_images.ensure_stadium_images(
            self.app.exedir, self.rt.stadium_names(), self.app._resolve_stadium_preview_path), (0, 1))  # cached

    def test_saves_append_or_update_in_place_and_the_match_choice(self) -> None:
        ini = self.app.settings_ini
        ini.write("241", "ESP - Camp Nou,1,2,3", "stadium")
        ini.save()
        self.app.HID, self.app._kickoff_generation = "241", 4
        self.rt.write_data("test")
        self.rt.attached(5)
        record = (1, (("SV1_STADIUM", (1, "ARG - Monumental")),                 # + Agregar: appended
                      ("SV2_STADIUM", (2, "ESP - Camp Nou")), ("SV2_STADIUMPOLICE", (6, "7")),   # edited: in place
                      ("M_STADIUMMATCH", (2, "ARG - Monumental"))))
        self.save(5, record)
        value = SessionIniFile(self.app.exedir / "FSW" / "settings.ini").read("241", "stadium")
        self.assertEqual(value, "ESP - Camp Nou,7,2,3,ARG - Monumental,4,0,0")
        self.assertEqual(SessionIniFile(self.app.exedir / "FSW" / "settings.ini").read("stadium_241", "ForcedStadium"),
                         "ARG - Monumental")                             # saved: kept across matches and restarts
        self.assertEqual(self.app.runtime_applied, 1)
        d = read_data(self.app)
        self.assertEqual((d["STADIUM_LIST"], d["STADIUMMATCH_SEL"]), ("ESP - Camp Nou|ARG - Monumental", "2"))
        # only the match row changes: still applied again (another stadium)
        self.save(5, (2, (("M_STADIUMMATCH", (0, "Selector/Al azar")),)))
        saved = SessionIniFile(self.app.exedir / "FSW" / "settings.ini")
        self.assertFalse(saved.key_exists("stadium_241", "ForcedStadium"))
        self.assertEqual(saved.read("241", "stadium"), "ESP - Camp Nou,7,2,3,ARG - Monumental,4,0,0")   # untouched
        self.assertEqual(self.app.runtime_applied, 2)
        self.save(5, (3, (("M_STADIUMMATCH", (1, "Wembley")),)))   # not assigned
        self.assertFalse(SessionIniFile(self.app.exedir / "FSW" / "settings.ini").items("ForcedStadium"))

    def test_quitar_removes_the_entry_and_its_match_choice(self) -> None:
        ini = self.app.settings_ini
        ini.write("241", "ESP - Camp Nou,1,2,3,Wembley,4,0,0", "stadium")
        ini.write("ESP - Camp Nou", "2", "stadiumgoalpost")
        ini.save()
        ini.write("stadium_241", "ESP - Camp Nou", "ForcedStadium")
        ini.save()
        self.app.HID = "241"
        self.rt.write_data("test")
        self.rt.attached(5)
        record = (1, (("SV1_STADIUM", (2, "ESP - Camp Nou")), ("SV1_STADIUMDEL", (0, ""))))
        self.save(5, record)
        saved = SessionIniFile(self.app.exedir / "FSW" / "settings.ini")
        self.assertEqual(saved.read("241", "stadium"), "Wembley,4,0,0")
        self.assertEqual(saved.read("ESP - Camp Nou", "stadiumgoalpost"), "2")      # its packs stay
        self.assertFalse(saved.key_exists("stadium_241", "ForcedStadium"))           # nor is it forced any more
        self.assertEqual(self.app.runtime_applied, 1)
        self.save(5, (2, (("SV1_STADIUM", (3, "Wembley")), ("SV1_STADIUMDEL", (0, "")))))
        self.assertFalse(SessionIniFile(self.app.exedir / "FSW" / "settings.ini").key_exists("241", "stadium"))
        self.assertEqual(read_data(self.app)["STADIUM_LIST"], "")
        self.assertEqual(self.app.runtime_applied, 2)

    def test_match_choice_per_scope_and_stadium_runtime_uses_it(self) -> None:
        from server16_py.stadium_runtime import StadiumRuntime
        ini = self.app.settings_ini
        ini.write("12", "Wembley,2,0,0,ARG - Bombonera,1,0,0", "comp")
        ini.save()
        self.app.HID, self.app.TOURNAME = "241", "12"
        self.rt.write_data("test")
        self.rt.attached(5)
        self.save(5, (1, (("M1_STADIUMMATCH", (2, "ARG - Bombonera")),)))
        self.assertEqual(SessionIniFile(self.app.exedir / "FSW" / "settings.ini").read("comp_12", "ForcedStadium"),
                         "ARG - Bombonera")
        runtime = StadiumRuntime(self.app)
        self.assertEqual(runtime._ingame_menu_choice("comp", "12", ["Wembley", "ARG - Bombonera"]), "ARG - Bombonera")
        self.assertIsNone(runtime._ingame_menu_choice("stadium", "241", ["Wembley"]))      # another assignment
        self.assertIsNone(runtime._ingame_menu_choice("comp", "12", ["Wembley"]))          # no longer one of them
        self.app._kickoff_generation = 1                                                    # next match: still forced
        self.assertEqual(runtime._ingame_menu_choice("comp", "12", ["Wembley", "ARG - Bombonera"]), "ARG - Bombonera")
        self.app.settings_ini = SessionIniFile(self.app.exedir / "FSW" / "settings.ini")   # a restart: read from disk
        self.assertEqual(StadiumRuntime(self.app)._ingame_menu_choice("comp", "12", ["Wembley", "ARG - Bombonera"]),
                         "ARG - Bombonera")

    def test_stadium_of_another_match_is_ignored(self) -> None:
        self.app.HID = "241"
        self.rt.write_data("test")
        self.app.HID = "73"   # a new match meanwhile
        self.assertFalse(self.rt.apply({"SV1_STADIUMSCOPE": (0, "Equipo local (FC Barcelona)"),
                                        "SV1_STADIUM": (2, "ESP - Camp Nou")}))
        self.assertFalse(self.app.settings_ini.key_exists("241", "stadium"))
        self.assertEqual(self.app.runtime_applied, 0)

    def test_a_save_that_fails_to_apply_is_logged_and_deleted(self) -> None:
        self.rt.attached(5)
        path = self.drop((1, (("TVLOGO", (1, "DAZN")),)))
        with unittest.mock.patch.object(self.rt, "apply", side_effect=RuntimeError("boom")):
            self.assertEqual(self.rt.poll_saves(), 0)
        self.assertFalse(path.exists())
        self.assertTrue(any("applying the menu's save failed" in line for line in self.app.logs))


if __name__ == "__main__":
    unittest.main()


class InGameMenuLanguageTests(SavesMixin, unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.app = FakeApp(Path(self._tmp.name))
        self.rt = InGameMenuRuntime(self.app)
        self.rt._images_started = True

    def test_every_language_has_every_text_with_the_same_fields(self) -> None:
        import string
        from server16_py import ingame_menu_texts as texts
        self.assertEqual(set(texts.TEXTS), set(texts.LANGUAGES))
        fields = lambda s: {f for _l, f, _s, _c in string.Formatter().parse(s) if f}  # noqa: E731
        for lang, table in texts.TEXTS.items():
            self.assertEqual(set(table), set(texts.TEXTS["eng"]), lang)
            for key, value in table.items():
                self.assertEqual(fields(value), fields(texts.TEXTS["eng"][key]), (lang, key))
                self.assertFalse(any(c in value for c in "|=\n"), (lang, key))   # the data text cannot carry them

    def test_kits_tab_texts(self) -> None:
        from server16_py import ingame_menu_texts as texts
        self.assertEqual(texts.render(texts.token("kits_home", team="FC Barcelona"), "eng"), "Home · FC Barcelona")
        self.assertEqual(texts.render(texts.token("kits_away", team="Real Madrid"), "spa"), "Visitante · Real Madrid")
        self.assertEqual(texts.TEXTS["eng"]["kits_original"], "Original kits")
        self.assertEqual(texts.TEXTS["spa"]["kits_original"], "Equipaciones originales")
        self.assertEqual(texts.TEXTS["spa"]["kits_unsupported"], "Necesita el player.lua de Rev Mod V1.3.5.")
        self.assertEqual(texts.TEXTS["eng"]["kits_desc"],
                         "Kit combinations saved in the app (Kits > Team). The change applies when the match loads.")
        self.assertIn("kits_none", texts.TEXTS["chi"])

    def test_language_codes(self) -> None:
        from server16_py import ingame_menu_texts as texts
        for code, lang in (("spa,es", "spa"), ("spa,mx", "spa"), ("es_ES", "spa"), ("en-US", "eng"),
                           ("por,br", "por"), ("cze", "cze"), ("nb_NO", "nor"), ("xx", None), ("", None)):
            self.assertEqual(texts.normalize(code), lang, code)
        self.assertEqual(texts.from_locale_ini(self.app.exedir), "spa")
        self.assertEqual(texts.detect(Path(self._tmp.name) / "nowhere", "pt"), texts.from_registry() or "por")

    def test_the_data_carries_keys_the_menu_puts_in_fifas_language(self) -> None:
        self.app.HID, self.app.TOURNAME = "241", "12"
        self.rt.write_data("test")
        raw = read_data(self.app, None)
        self.assertEqual(raw["STADIUMSCOPE"].split("|")[0], "{{home~team:FC Barcelona}}")
        self.assertEqual(raw["LANG"], "spa")                             # the app's guess (locale.ini), informative
        d = read_data(self.app, "eng")                                    # FIFA in English
        self.assertEqual(d["SCOREBOARD"].split("|")[0], "Default (FIFA 16)")
        self.assertEqual(d["STADIUMSCOPE"].split("|"), ["Home team (FC Barcelona)", "Tournament (12)"])
        self.assertEqual((d["TAB_STADIUM"], d["TITLE_STADIUMADD"], d["STADIUMMATCH_FIRST"]),
                         ("Stadium", "+ Add stadium", "Picker/Random"))
        self.assertTrue(d["INFO"].startswith("App data (CG Server 16, 20"))
        self.assertEqual(read_data(self.app, "ger")["TAB_SCOREBOARD"], "Anzeigetafel")

    def test_a_save_is_read_in_the_language_of_its_record(self) -> None:
        self.app.HID, self.app.TOURNAME = "241", "12"
        self.rt.write_data("test")
        self.rt.attached(5)
        record = (1, (("LANG", (0, "eng")), ("SCOREBOARDSCOPE", (1, "Default / Friendly")),
                      ("SCOREBOARD", (3, "UCL")), ("TVLOGOSCOPE", (1, "Default / Friendly")),
                      ("TVLOGO", (0, "Default (FIFA 16)"))))
        self.save(5, record)
        saved = SessionIniFile(self.app.exedir / "FSW" / "settings.ini")
        self.assertEqual(saved.read("0", "Scoreboard"), "UCL")
        self.assertEqual(self.rt.record_lang, "eng")
        self.assertTrue(any("FIFA is in 'eng'" in line for line in self.app.logs))
        # FIFA switched to German in the game: the next save is read in German
        self.save(5, (2, (("LANG", (0, "ger")), ("SCOREBOARDSCOPE", (1, "Standard / Freundschaftsspiel")),
                                      ("SCOREBOARD", (2, "LaLiga")))))
        self.assertEqual(SessionIniFile(self.app.exedir / "FSW" / "settings.ini").read("0", "Scoreboard"), "LaLiga")
        # a scope label in another language than the record's is not this scope: ignored
        self.save(5, (3, (("LANG", (0, "ger")), ("SCOREBOARDSCOPE", (1, "Default / Friendly")),
                                      ("SCOREBOARD", (1, "Bundesliga")))))
        self.assertEqual(SessionIniFile(self.app.exedir / "FSW" / "settings.ini").read("0", "Scoreboard"), "LaLiga")

    def test_rna_ini_language(self) -> None:
        from server16_py import ingame_menu_texts as texts
        (self.app.exedir / "rna.ini").write_text("[LOCALE]\nUSE_LANGUAGE_SELECT = 1\nDEFAULT_LANGUAGE = it,IT\n",
                                                encoding="latin-1")
        self.assertEqual(texts.from_locale_ini(self.app.exedir), "ita")   # RNA's first
        self.assertEqual(self.rt.language(), "ita")
