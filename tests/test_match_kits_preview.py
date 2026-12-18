from __future__ import annotations

import shutil
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

from PIL import Image

from server16_py import match_kits_preview as mkp


class ComposeTests(unittest.TestCase):
    def test_side_by_side_bottom_aligned_with_a_gap(self) -> None:
        left = Image.new("RGBA", (100, 120), (255, 0, 0, 255))
        right = Image.new("RGBA", (100, 100), (0, 0, 255, 255))
        canvas = mkp.compose_side_by_side(left, right)
        self.assertEqual(canvas.size, (212, 120))
        self.assertEqual(canvas.getpixel((50, 60))[:3], (255, 0, 0))
        self.assertEqual(canvas.getpixel((106, 60))[3], 0)          # the gap
        self.assertEqual(canvas.getpixel((160, 10))[3], 0)          # right one sits on the bottom
        self.assertEqual(canvas.getpixel((160, 110))[:3], (0, 0, 255))


class _Side:
    def __init__(self, team: int, side: int) -> None:
        self.team, self.side = team, side

    def layer_sources(self):
        name = Path(f"kit_{self.team}_{self.side}_0.rx3")
        return {"shirt": name, "shorts": name, "socks": name}


class _Art:
    def __init__(self, folder: Path) -> None:
        self.folder = folder
        self.calls = []

    def render_path(self, shirt, shorts, socks, size):
        self.calls.append((shirt, size))
        path = self.folder / f"{Path(shirt).stem}.png"
        if not path.exists():
            Image.new("RGBA", (40, 50), (len(self.calls) * 40, 0, 0, 255)).save(path)
        return path


class _Runtime:
    def __init__(self, folder: Path) -> None:
        self.art = _Art(folder)
        self.art_lock = threading.Lock()


def _open_sides(_runtime, home, away):
    return _Side(home, 0), _Side(away, 1)


class RenderTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        patcher = mock.patch.object(mkp, "open_sides", _open_sides)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.runtime = _Runtime(self.tmp)
        self.cache = self.tmp / "previews"

    def test_draws_home_then_away_and_reuses_the_picture(self) -> None:
        first = mkp.render_match_kits(self.runtime, 243, 241, self.cache)
        self.assertEqual([Path(c[0]).name for c in self.runtime.art.calls],
                         ["kit_243_0_0.rx3", "kit_241_1_0.rx3"])
        self.assertEqual(self.runtime.art.calls[0][1], mkp.DRAWING_SIZE)
        self.assertEqual(Image.open(first).size, (85, 50))
        self.assertEqual(mkp.render_match_kits(self.runtime, 243, 241, self.cache), first)
        other = mkp.render_match_kits(self.runtime, 1, 10, self.cache)
        self.assertNotEqual(other, first)
        self.assertFalse(first.exists())                            # older pictures removed

    def test_no_drawing_no_picture(self) -> None:
        self.runtime.art.render_path = lambda *a, **k: None
        self.assertIsNone(mkp.render_match_kits(self.runtime, 1, 2, self.cache))


class PreviewTests(unittest.TestCase):
    def setUp(self) -> None:
        self.now = 0.0
        self.jobs = []
        self.logs = []
        self.rendered = []
        self.result = Path("C:/k/match.png")

        def fake_render(runtime, home, away, cache_dir):
            self.rendered.append((home, away))
            if isinstance(self.result, Exception):
                raise self.result
            return self.result

        patcher = mock.patch.object(mkp, "render_match_kits", fake_render)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.preview = mkp.MatchKitsPreview(lambda: object(), Path("C:/k"), log=lambda *a: self.logs.append(a),
                                            clock=lambda: self.now, start_thread=self.jobs.append)

    def run_jobs(self) -> None:
        while self.jobs:
            self.jobs.pop(0)()

    def test_never_blocks_and_returns_the_picture_when_ready(self) -> None:
        self.assertEqual(self.preview.current(243, 241), "")
        self.assertEqual(self.rendered, [])                          # only queued
        self.run_jobs()
        self.assertEqual(self.preview.current(243, 241), str(self.result))
        self.assertEqual(self.jobs, [])                              # fresh: no new worker

    def test_a_new_match_hides_the_old_picture(self) -> None:
        self.preview.current(243, 241)
        self.run_jobs()
        self.assertEqual(self.preview.current(1, 10), "")
        self.run_jobs()
        self.assertEqual(self.rendered, [(243, 241), (1, 10)])

    def test_rechecks_after_the_refresh_time_keeping_the_picture(self) -> None:
        self.preview.current(243, 241)
        self.run_jobs()
        self.now += mkp.REFRESH_S
        self.assertEqual(self.preview.current(243, 241), str(self.result))
        self.assertEqual(len(self.jobs), 1)
        self.assertEqual(self.preview.current(243, 241), str(self.result))
        self.assertEqual(len(self.jobs), 1)                          # one worker at a time

    def test_no_match(self) -> None:
        self.assertEqual(self.preview.current(0, 241), "")
        self.assertEqual(self.jobs, [])

    def test_failure_is_logged_once_on_the_callers_thread(self) -> None:
        self.result = RuntimeError("bad lua")
        self.preview.current(5, 6)
        self.run_jobs()
        self.assertEqual(self.logs, [])                              # not from the worker
        self.assertEqual(self.preview.current(5, 6), "")
        self.assertEqual(len(self.logs), 1)
        self.now += mkp.REFRESH_S
        self.preview.current(5, 6)
        self.run_jobs()
        self.preview.current(5, 6)
        self.assertEqual(len(self.logs), 1)


if __name__ == "__main__":
    unittest.main()
