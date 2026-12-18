from __future__ import annotations

import os
import shutil
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from server16_py import app_overlay
from server16_py.app_overlay import OverlayMixin


class _Runtime:
    def __init__(self) -> None:
        self.calls: list = []
        self.is_muted = False

    def start_for_item(self, path) -> None:
        self.calls.append(("start", Path(path)))

    def stop(self) -> None:
        self.calls.append(("stop",))


class _App(OverlayMixin):
    def __init__(self, base: Path, performance: bool = False) -> None:
        self.base_dir = base
        self.Movdata = base / "data" / "movies" / "bootflowoutro.vp8"
        self.overlay_performance_mode_var = SimpleNamespace(get=lambda: performance)
        self.movie_preview_runtime = _Runtime()
        self._d3d_injector = None
        self.logs: list = []
        self.log = lambda *a, **_k: self.logs.append(a)


class DashboardMoviePlaybackTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        patcher = mock.patch.object(app_overlay, "movie_player_available", return_value=True)
        patcher.start()
        self.addCleanup(patcher.stop)

    def _install(self, app: _App, data: bytes, mtime_ns: int) -> None:
        app.Movdata.parent.mkdir(parents=True, exist_ok=True)
        app.Movdata.write_bytes(data)
        os.utime(app.Movdata, ns=(mtime_ns, mtime_ns))

    def test_plays_a_private_copy_and_follows_a_new_install(self) -> None:
        app = _App(self.tmp)
        self._install(app, b"movie one", 10**18)
        app._sync_dashboard_movie_playback()
        app._sync_dashboard_movie_playback()
        starts = [c[1] for c in app.movie_preview_runtime.calls if c[0] == "start"]
        first = starts[0]
        self.assertEqual(starts, [first, first])           # same copy (runtime no-ops a repeat)
        self.assertNotEqual(first, app.Movdata)            # never the installed file itself
        self.assertEqual(first.parent, self.tmp / "runtime" / "movie_previews")
        self.assertEqual(first.read_bytes(), b"movie one")

        self._install(app, b"movie two!", 2 * 10**18)     # match preparation copied another movie
        app._sync_dashboard_movie_playback()
        second = app.movie_preview_runtime.calls[-1][1]
        self.assertNotEqual(second, first)
        self.assertEqual(second.read_bytes(), b"movie two!")
        self.assertFalse(first.exists())                   # the old copy is cleaned up

    def test_nothing_installed_or_performance_mode_stops(self) -> None:
        app = _App(self.tmp)
        app._sync_dashboard_movie_playback()
        self.assertEqual(app.movie_preview_runtime.calls, [("stop",)])
        fast = _App(self.tmp, performance=True)
        self._install(fast, b"movie", 10**18)
        fast._sync_dashboard_movie_playback()
        self.assertEqual(fast.movie_preview_runtime.calls, [("stop",)])

    def test_pause_setting_keeps_the_still(self) -> None:
        app = _App(self.tmp)
        app.settings = SimpleNamespace(overlay_pause_movie_preview=True)
        self._install(app, b"movie", 10**18)
        app._sync_dashboard_movie_playback()
        self.assertEqual(app.movie_preview_runtime.calls, [("stop",)])
        app.settings.overlay_pause_movie_preview = False
        app._sync_dashboard_movie_playback()
        self.assertEqual(app.movie_preview_runtime.calls[-1][0], "start")

    def test_no_player_stops(self) -> None:
        app = _App(self.tmp)
        self._install(app, b"movie", 10**18)
        with mock.patch.object(app_overlay, "movie_player_available", return_value=False):
            app._sync_dashboard_movie_playback()
        self.assertEqual(app.movie_preview_runtime.calls, [("stop",)])


if __name__ == "__main__":
    unittest.main()
