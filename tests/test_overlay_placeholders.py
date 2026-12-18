from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from server16_py.app_overlay import OverlayMixin
from server16_py.app_ui import UIMixin
from server16_py.file_tools import asset_placeholder_path


class AssetPlaceholderPathTests(unittest.TestCase):
    def test_resolves_the_bundled_placeholder_in_resources_not_the_toast_icon_set(self) -> None:
        for kind in ("scoreboard", "tv", "movie"):
            with self.subTest(kind=kind):
                path = asset_placeholder_path(kind)
                self.assertIsNotNone(path)
                self.assertEqual(path.name, f"{kind}-placeholder.png")
                self.assertEqual(path.parent.name, "resources")

    def test_unknown_kind_resolves_to_none(self) -> None:
        self.assertIsNone(asset_placeholder_path("nonexistent"))


class FakeOverlayApp(OverlayMixin):
    """Real OverlayMixin preview resolvers on a minimal host -- only what
    _resolve_scoreboard_or_tvlogo_preview/_resolve_movies_menu_preview touch."""

    def __init__(self, performance_mode: bool = False) -> None:
        self.overlay_performance_mode_var = SimpleNamespace(get=lambda: performance_mode)
        self.movie_preview_runtime = SimpleNamespace(stop=lambda: None, is_muted=False)
        self._d3d_injector = None
        self.Movies = None
        self.log = lambda *_a, **_k: None


class OverlayPlaceholderTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        (self.root / "PackWithoutThumb").mkdir()
        thumb_dir = self.root / "PackWithThumb" / "render" / "thumbnail"
        thumb_dir.mkdir(parents=True)
        self.thumb = thumb_dir / "scoreboard.png"
        self.thumb.write_bytes(b"png")

    def test_scoreboard_without_its_own_thumbnail_shows_the_scoreboard_placeholder(self) -> None:
        result = FakeOverlayApp()._resolve_scoreboard_or_tvlogo_preview("scoreboard", "scoreboard", self.root, "PackWithoutThumb")
        self.assertEqual(Path(result), asset_placeholder_path("scoreboard"))

    def test_tvlogo_without_its_own_thumbnail_shows_the_tv_placeholder(self) -> None:
        result = FakeOverlayApp()._resolve_scoreboard_or_tvlogo_preview("tvlogo", "tv", self.root, "PackWithoutThumb")
        self.assertEqual(Path(result), asset_placeholder_path("tv"))

    def test_the_pack_s_own_thumbnail_still_wins_over_the_placeholder(self) -> None:
        result = FakeOverlayApp()._resolve_scoreboard_or_tvlogo_preview("scoreboard", "scoreboard", self.root, "PackWithThumb")
        self.assertEqual(Path(result), self.thumb)

    def test_performance_mode_skips_the_thumbnail_and_shows_the_placeholder(self) -> None:
        result = FakeOverlayApp(performance_mode=True)._resolve_scoreboard_or_tvlogo_preview("scoreboard", "scoreboard", self.root, "PackWithThumb")
        self.assertEqual(Path(result), asset_placeholder_path("scoreboard"))

    def test_movies_with_nothing_playable_shows_the_movie_placeholder(self) -> None:
        result = FakeOverlayApp()._resolve_movies_menu_preview("SomeMovie")
        self.assertEqual(Path(result), asset_placeholder_path("movie"))


class FakeTvLogoApp(OverlayMixin, UIMixin):
    """The real TV logo resolvers (UIMixin._resolve_tvlogo_pack_preview and
    OverlayMixin._resolve_tvlogo_menu_preview) on a minimal host."""

    def __init__(self, root: Path, performance_mode: bool = False) -> None:
        self.overlay_performance_mode_var = SimpleNamespace(get=lambda: performance_mode)
        self.base_dir = root / "app"
        self.exedir = root / "fifa"
        self.TVLogo = self.exedir / "TVLogoGBD"
        self.ScoreBoard = self.exedir / "ScoreBoardGBD"
        self.logged: list = []
        self.log = lambda *a, **_k: self.logged.append(a)


class TvLogoPreviewTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        self.app = FakeTvLogoApp(self.root)

    def _thumb(self, folder: Path) -> Path:
        thumb = folder / "render" / "thumbnail" / "Preview.jpg"
        thumb.parent.mkdir(parents=True)
        thumb.write_bytes(b"jpg")
        return thumb

    def test_pack_name_resolves_under_tvlogogbd(self) -> None:
        thumb = self._thumb(self.app.TVLogo / "BT SPORTS")
        self.assertEqual(self.app._resolve_tvlogo_pack_preview("BT SPORTS"), thumb)

    def test_default_is_the_vanilla_fsw_folder(self) -> None:
        thumb = self._thumb(self.app.exedir / "FSW" / "TVLogo")
        self.assertEqual(self.app._resolve_tvlogo_pack_preview("default"), thumb)

    def test_a_pack_really_named_default_wins(self) -> None:
        self._thumb(self.app.exedir / "FSW" / "TVLogo")
        pack_thumb = self._thumb(self.app.TVLogo / "default")
        self.assertEqual(self.app._resolve_tvlogo_pack_preview("default"), pack_thumb)

    def test_blank_names_have_no_preview(self) -> None:
        for name in ("", "-", "None"):
            self.assertIsNone(self.app._resolve_tvlogo_pack_preview(name))

    def test_overlay_tab_shows_the_pack_preview_or_the_tv_placeholder(self) -> None:
        thumb = self._thumb(self.app.TVLogo / "BT SPORTS")
        self.assertEqual(Path(self.app._resolve_tvlogo_menu_preview("BT SPORTS")), thumb)
        self.assertEqual(Path(self.app._resolve_tvlogo_menu_preview("Nope")), asset_placeholder_path("tv"))

    def test_overlay_tab_performance_mode_shows_the_placeholder(self) -> None:
        self._thumb(self.app.TVLogo / "BT SPORTS")
        app = FakeTvLogoApp(self.root, performance_mode=True)
        self.assertEqual(Path(app._resolve_tvlogo_menu_preview("BT SPORTS")), asset_placeholder_path("tv"))

    def test_installed_preview_falls_back_to_the_pack_thumbnail(self) -> None:
        pack = self.app.TVLogo / "BT SPORTS"
        thumb = self._thumb(pack)
        (pack / "BTHD_1.big").write_bytes(b"not a big")
        self.assertIsNone(self.app._resolve_installed_tvlogo_preview())
        self.app._tvlogo_installed_source = pack / "BTHD_1.big"
        self.assertEqual(self.app._resolve_installed_tvlogo_preview(), thumb)


class ScoreboardPreviewTests(unittest.TestCase):
    """The real scoreboard resolvers (UIMixin._resolve_scoreboard_pack_preview,
    _resolve_installed_scoreboard_preview, OverlayMixin._resolve_scoreboard_menu_preview)."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        self.app = FakeTvLogoApp(self.root)

    def _bar_pack(self, folder: Path) -> Path:
        from tests.test_scoreboard_preview import _bar, _overlay
        big = folder / "game" / "overlays" / "overlay_9002.big"
        big.parent.mkdir(parents=True)
        big.write_bytes(_overlay(_bar()))
        return folder

    def test_pack_name_renders_the_score_bar_into_the_runtime_cache(self) -> None:
        self._bar_pack(self.app.ScoreBoard / "UEFA")
        path = self.app._resolve_scoreboard_pack_preview("UEFA")
        self.assertEqual(path.parent, self.app.base_dir / "runtime" / "scoreboard_previews")
        self.assertTrue(path.is_file())

    def test_default_is_the_vanilla_fsw_folder(self) -> None:
        self._bar_pack(self.app.exedir / "FSW" / "ScoreBoard")
        self.assertIsNotNone(self.app._resolve_scoreboard_pack_preview("default"))

    def test_blank_names_and_archives_have_no_preview(self) -> None:
        self.app.ScoreBoard.mkdir(parents=True)
        (self.app.ScoreBoard / "Pack.rar").write_bytes(b"Rar!")
        for name in ("", "-", "None", "Pack.rar", "Missing"):
            self.assertIsNone(self.app._resolve_scoreboard_pack_preview(name))

    def test_overlay_tab_shows_the_bar_or_the_scoreboard_placeholder(self) -> None:
        self._bar_pack(self.app.ScoreBoard / "UEFA")
        self.assertTrue(self.app._resolve_scoreboard_menu_preview("UEFA").endswith(".png"))
        self.assertNotEqual(Path(self.app._resolve_scoreboard_menu_preview("UEFA")),
                            asset_placeholder_path("scoreboard"))
        self.assertEqual(Path(self.app._resolve_scoreboard_menu_preview("Nope")),
                         asset_placeholder_path("scoreboard"))

    def test_overlay_tab_performance_mode_shows_the_placeholder(self) -> None:
        self._bar_pack(self.app.ScoreBoard / "UEFA")
        app = FakeTvLogoApp(self.root, performance_mode=True)
        self.assertEqual(Path(app._resolve_scoreboard_menu_preview("UEFA")),
                         asset_placeholder_path("scoreboard"))

    def test_installed_preview_follows_the_installed_folder(self) -> None:
        pack = self._bar_pack(self.app.ScoreBoard / "UEFA")
        self.assertIsNone(self.app._resolve_installed_scoreboard_preview())
        self.app._scoreboard_installed_source = pack
        self.assertTrue(self.app._resolve_installed_scoreboard_preview().is_file())


if __name__ == "__main__":
    unittest.main()
