from __future__ import annotations

import tempfile
import unittest
import unittest.mock
from pathlib import Path

from server16_py.asset_runtime import AssetRuntime
from server16_py.ini_file import SessionIniFile


class FakeMovieApp:
    """Enough of Server16App for AssetRuntime.apply_movie_runtime to run against a
    real on-disk install (MoviesGBD packs, FSW/Nav defaults, data/movies) and the
    real SessionIniFile."""

    def __init__(self, base: Path) -> None:
        self.exedir = base
        self.Movies = base / "MoviesGBD"
        self.Movdata = base / "data" / "movies" / "bootflowoutro.vp8"
        self.MOVBUMP = base / "data" / "ui" / "TV" / "bumper.big"
        (base / "FSW").mkdir(parents=True)
        self.settings_ini = SessionIniFile(base / "FSW" / "settings.ini")
        self.HID = "241"
        self.AID = "243"
        self.derby = "241vs243"
        self.TOURNAME = ""
        self.TOURROUNDID = ""
        self.curstad = "Camp Nou"
        self.stadmovie = False
        self._stadium_task_running = False
        self._movie_apply_after_stadium = False
        self.display: dict[str, str] = {}
        self.logs: list[str] = []

    def module_enabled(self, name: str) -> bool:
        return name == "Movies"

    def _set_display(self, key: str, value: str) -> None:
        self.display[key] = value

    def display_value(self, key: str, fallback: str = "", **kwargs) -> str:
        return f"{key}:{kwargs['name']}" if "name" in kwargs else key

    def tr(self, key: str) -> str:
        return key

    def log(self, *parts) -> None:
        self.logs.append(" ".join(str(p) for p in parts))


class MovieRuntimeTests(unittest.TestCase):
    """A stadium pack's own movie (StadiumMovie.vp8 + StadiumBumper.big) wins over a
    separately assigned movie, and the notification must name the one that plays.

    Forum/maintainer report 2026-12-06: the stadium's movie played, but the toast said
    the separate movie had loaded. The stadium copy runs on a worker thread, so the
    movie step (same KickOffHub apply) ran first, with app.stadmovie still holding the
    previous stadium's value, copied the separate movie and toasted it; the stadium
    job then overwrote the file with its own movie."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.app = FakeMovieApp(Path(self._tmp.name))
        self.write(self.app.Movies / "UCLIntro" / "bootflowoutro.vp8", b"ucl-movie")
        self.write(self.app.Movies / "UCLIntro" / "bumper.big", b"ucl-bumper")
        self.write(self.app.exedir / "FSW" / "Nav" / "bootflowoutro.vp8", b"default-movie")
        self.write(self.app.exedir / "FSW" / "Nav" / "bumper.big", b"default-bumper")
        self.runtime = AssetRuntime(self.app)
        self.runtime._show_asset_toast = unittest.mock.Mock()
        self.runtime._show_warning_toast = unittest.mock.Mock()
        self.runtime.update_audio_overview = unittest.mock.Mock()

    def write(self, path: Path, data: bytes) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)

    def assign_separate_movie(self) -> None:
        self.app.settings_ini.write("241", "UCLIntro", "TeamMovies")
        self.app.settings_ini.save()

    def stadium_movie_installed(self) -> None:
        """What run_stadium_copy_job leaves behind for a pack with its own movie."""
        self.write(self.app.Movdata, b"stadium-movie")
        self.write(self.app.MOVBUMP, b"stadium-bumper")
        self.app.stadmovie = True

    def toasts(self) -> list[tuple]:
        return [c.args for c in self.runtime._show_asset_toast.call_args_list]

    def test_separate_movie_alone_is_installed_and_named(self) -> None:
        self.assign_separate_movie()
        self.runtime.apply_movie_runtime()
        self.assertEqual(self.app.Movdata.read_bytes(), b"ucl-movie")
        self.assertEqual(self.toasts(), [("notify.movie_loaded", "UCLIntro")])

    def test_stadium_movie_beats_the_separate_movie_and_is_the_one_named(self) -> None:
        self.assign_separate_movie()
        self.stadium_movie_installed()
        self.runtime.apply_movie_runtime()
        self.assertEqual(self.app.Movdata.read_bytes(), b"stadium-movie")
        self.assertEqual(self.app.MOVBUMP.read_bytes(), b"stadium-bumper")
        self.assertEqual(self.toasts(), [("notify.movie_loaded", "stadium_movie_current:Camp Nou")])
        self.assertEqual(self.app.display["movie"], "stadium_movie_title")

    def test_stadium_movie_without_a_separate_movie_is_named_too(self) -> None:
        self.stadium_movie_installed()
        self.runtime.apply_movie_runtime()
        self.assertEqual(self.app.Movdata.read_bytes(), b"stadium-movie")
        self.assertEqual(self.toasts(), [("notify.movie_loaded", "stadium_movie_current:Camp Nou")])

    def test_waits_for_a_running_stadium_copy_before_choosing(self) -> None:
        self.assign_separate_movie()
        self.app.stadmovie = False  # previous stadium had no movie: stale for this match
        self.app._stadium_task_running = True
        self.runtime.apply_movie_runtime()
        self.runtime._show_asset_toast.assert_not_called()
        self.assertFalse(self.app.Movdata.exists())
        self.assertTrue(self.app._movie_apply_after_stadium)

        # The worker copied a stadium pack with its own movie; finish_stadium_apply resumes.
        self.app._stadium_task_running = False
        self.stadium_movie_installed()
        self.runtime.resume_deferred_movie()
        self.assertFalse(self.app._movie_apply_after_stadium)
        self.assertEqual(self.app.Movdata.read_bytes(), b"stadium-movie")
        self.assertEqual(self.toasts(), [("notify.movie_loaded", "stadium_movie_current:Camp Nou")])

    def test_deferred_separate_movie_applies_when_the_new_stadium_has_none(self) -> None:
        self.assign_separate_movie()
        self.app.stadmovie = True  # previous stadium had a movie: stale for this match
        self.app._stadium_task_running = True
        self.runtime.apply_movie_runtime()
        self.app._stadium_task_running = False
        self.app.stadmovie = False
        self.runtime.resume_deferred_movie()
        self.assertEqual(self.app.Movdata.read_bytes(), b"ucl-movie")
        self.assertEqual(self.toasts(), [("notify.movie_loaded", "UCLIntro")])

    def test_waits_while_the_manual_stadium_picker_is_open(self) -> None:
        # Picker open: no stadium chosen yet, app.stadmovie is the previous stadium's.
        self.assign_separate_movie()
        self.stadium_movie_installed()  # previous stadium had its own movie: stale
        awaiting = [True]
        self.app.stadium_picker_awaiting_selection = lambda: awaiting[0]
        self.runtime.apply_movie_runtime()
        self.runtime._show_asset_toast.assert_not_called()
        self.assertEqual(self.app.Movdata.read_bytes(), b"stadium-movie")  # untouched

        # The player picks a stadium without a movie; _resolve_stadium_picker reruns
        # apply_all_runtime, the copy ends with stadmovie False, then this step runs.
        awaiting[0] = False
        self.app.stadmovie = False
        self.runtime.apply_movie_runtime()
        self.assertEqual(self.app.Movdata.read_bytes(), b"ucl-movie")
        self.assertEqual(self.toasts(), [("notify.movie_loaded", "UCLIntro")])

    def test_resume_without_a_deferred_apply_does_nothing(self) -> None:
        self.assign_separate_movie()
        self.runtime.resume_deferred_movie()
        self.assertFalse(self.app.Movdata.exists())
        self.runtime._show_asset_toast.assert_not_called()

    def test_nothing_assigned_and_no_stadium_movie_restores_the_default(self) -> None:
        self.runtime.apply_movie_runtime()
        self.assertEqual(self.app.Movdata.read_bytes(), b"default-movie")
        self.runtime._show_asset_toast.assert_not_called()


if __name__ == "__main__":
    unittest.main()
