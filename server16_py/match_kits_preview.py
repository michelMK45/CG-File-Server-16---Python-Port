"""
F12 Dashboard "Kits" card: one picture of the kits the match will use, home
kit on the left, away kit on the right.

Each side is drawn exactly as the F12 Team Kits editor shows it when it opens
(kit_classic_editor.open_sides): the team's usual kit for that side (home = kit
0, away = kit 1 -- the kit actually picked in FIFA's kit menu can't be read)
with the Team combination saved for that side, painted from the kit files on
disk, so Custom kit sets copied over them show too. The drawings are
KitClassicRuntime.art renders (the Kits tab's, cached by file mtime in
runtime/kit_art_cache), taken under its art_lock.

Rendering reads team luas and .rx3 textures, so it runs on a worker thread;
`MatchKitsPreview.current(home, away)` never blocks: it returns the last
finished picture for that pair ("" until there is one) and starts a worker
when the pair changes or REFRESH_S has passed (a combination saved from the
Kits tab or the overlay editor shows up within that time). The worker touches
no Tk and nothing of the app but kit_classic; a failure is kept and logged by
the next current() call, on the caller's (Tk) thread -- app.log writes to a
Tk widget.
"""
from __future__ import annotations

import hashlib
import threading
import time
from pathlib import Path
from typing import Callable, Optional

from PIL import Image

from .kit_classic_editor import open_sides

DRAWING_SIZE = 200        # kit_classic_art nominal size; >= FULL_TEXTURE_SIZE uses full-resolution textures
GAP_FRACTION = 0.12       # space between the two kits, of one drawing's width
REFRESH_S = 5.0


def compose_side_by_side(left: Image.Image, right: Image.Image) -> Image.Image:
    """Both drawings on one transparent canvas, bottoms aligned, with a gap."""
    left, right = left.convert("RGBA"), right.convert("RGBA")
    gap = round(max(left.width, right.width) * GAP_FRACTION)
    height = max(left.height, right.height)
    canvas = Image.new("RGBA", (left.width + gap + right.width, height), (0, 0, 0, 0))
    canvas.alpha_composite(left, (0, height - left.height))
    canvas.alpha_composite(right, (left.width + gap, height - right.height))
    return canvas


def render_match_kits(runtime, home: int, away: int, cache_dir: Path) -> Optional[Path]:
    """PNG of both sides' kits (module docstring) under cache_dir, or None when
    a drawing can't be made. Reuses the PNG when both drawings are unchanged;
    removes older match pictures."""
    sides = open_sides(runtime, home, away)
    drawings = []
    for side in sides:
        sources = side.layer_sources()
        with runtime.art_lock:
            path = runtime.art.render_path(sources["shirt"], sources["shorts"], sources["socks"], size=DRAWING_SIZE)
        if path is None:
            return None
        drawings.append(Path(path))
    key = hashlib.sha1("\n".join(str(p) for p in drawings).encode("utf-8", "replace")).hexdigest()[:20]
    cache_dir = Path(cache_dir)
    dest = cache_dir / f"match_{key}.png"
    if not dest.is_file():
        with Image.open(drawings[0]) as left, Image.open(drawings[1]) as right:
            picture = compose_side_by_side(left, right)
        cache_dir.mkdir(parents=True, exist_ok=True)
        tmp = dest.with_name(dest.name + ".tmp")
        picture.save(tmp, format="PNG")
        tmp.replace(dest)
    for old in cache_dir.glob("match_*.png"):
        if old != dest:
            try:
                old.unlink()
            except OSError:
                pass
    return dest


class MatchKitsPreview:
    def __init__(self, runtime_getter: Callable[[], object], cache_dir: Path,
                 log: Callable[..., None] = lambda *_a, **_k: None,
                 clock: Callable[[], float] = time.monotonic,
                 start_thread: Optional[Callable[[Callable[[], None]], None]] = None) -> None:
        self._runtime_getter = runtime_getter
        self._cache_dir = Path(cache_dir)
        self._log = log
        self._clock = clock
        self._start_thread = start_thread or (lambda target: threading.Thread(
            target=target, daemon=True, name="MatchKitsPreview").start())
        self._lock = threading.Lock()
        self._result: tuple[Optional[tuple[int, int]], str] = (None, "")
        self._asked: Optional[tuple[int, int]] = None
        self._asked_at: Optional[float] = None
        self._busy = False
        self._failed_logged: Optional[tuple[int, int]] = None
        self._error: Optional[tuple[str, Exception]] = None

    def current(self, home: int, away: int) -> str:
        """The picture for this pair ("" while none is ready); starts a worker
        if needed (module docstring). home/away <= 0: no match, ""."""
        if home <= 0 or away <= 0:
            return ""
        pair = (home, away)
        now = self._clock()
        with self._lock:
            error, self._error = self._error, None
        if error is not None:
            self._log(*error)
        with self._lock:
            result_pair, result = self._result
            stale = (self._asked != pair or self._asked_at is None or now - self._asked_at >= REFRESH_S)
            start = stale and not self._busy
            if start:
                self._busy = True
                self._asked, self._asked_at = pair, now
        if start:
            self._start_thread(lambda: self._work(pair))
        return result if result_pair == pair else ""

    def _work(self, pair: tuple[int, int]) -> None:
        path: Optional[Path] = None
        try:
            runtime = self._runtime_getter()
            if runtime is not None:
                path = render_match_kits(runtime, pair[0], pair[1], self._cache_dir)
        except Exception as exc:  # noqa: BLE001 -- a bad lua / kit file must never stop the dashboard
            if self._failed_logged != pair:
                self._failed_logged = pair
                with self._lock:
                    self._error = (f"Dashboard kits picture failed for teams {pair[0]} / {pair[1]}", exc)
        with self._lock:
            self._busy = False
            if path is not None:
                self._result = (pair, str(path))
            elif self._result[0] != pair:
                self._result = (pair, "")
