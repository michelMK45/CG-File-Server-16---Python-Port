"""The "3D" buttons next to 3D assets: open rx3_viewer.py on the asset, as its own process.

The viewer is a pygame/OpenGL window, so it never runs inside the Tk process
(SDL and Tk would fight over the message loop, and pygame.quit() would also shut
down the SDL joystick subsystem the gamepad bridge uses). The server re-runs
itself with VIEWER_FLAG: main.py hands everything after it to
rx3_viewer.main() before the single-instance lock and the splash, so a preview
never trips "already running" and never shows the startup splash.

In the onefile build the child is `sys.executable` with the parent's
environment: PyInstaller (6.x) then reuses the parent's unpacked folder instead
of unpacking the ~200 MB exe again, and PYINSTALLER_SUPPRESS_SPLASH_SCREEN keeps
the boot splash image away. Previews still open when the server exits are
closed with it (atexit), since they live off the parent's unpacked folder.

What each asset previews (resolved here so the dialogs stay thin):
  stadium        the StadiumGBD pack (folder, .zip or .rar) the server would install;
                 G in the viewer switches to the pack's own goalpost
  goalpost       FSW/Goalpost/GoalpostModel/<model>/*.rx3 (or the game's goalpost_0
                 when "None") with FSW/Goalpost/GoalpostColor/<color>/*.rx3 on the net
                 supports, as goalnet.lua binds them
  ball           the first geometry .rx3 of FSW/balls/<pack>/

Stadium previews: a stadium's 3D view passes --preview-out (its preview image),
so U in the viewer saves the current view as that stadium's preview, and
PreviewBatch runs `--batch-previews` (every pack's TV view, off-screen) for the
STADIUM BAY "Generate previews" button.
"""
from __future__ import annotations

import atexit
import json
import os
import queue
import shutil
import subprocess
import sys
import threading
from dataclasses import dataclass
from pathlib import Path

from .rx3_pitch import Picks
from .file_tools import (
    match_asset_rx3_files,
    resolve_goalpost_texture_rx3_path,
    resolve_stadium_preview_path,
    stadium_preview_dir,
)

VIEWER_FLAG = "--rx3-viewer"
VIEWER_LOG = "rx3_viewer.log"
BATCH_LOG = "rx3_previews.log"
BATCH_NAMES = "rx3_previews_names.txt"
TEMP_DIR = "rx3_viewer_tmp"
BATCH_TEMP_PREFIX = "rx3batch_"
_processes: list[subprocess.Popen] = []


@dataclass(frozen=True)
class PreviewTarget:
    """What to open: a model .rx3, a stadium pack folder or a pack archive."""
    model: Path
    title: str
    support_textures: Path | None = None
    preview_out: Path | None = None   # stadiums: the preview image U in the viewer writes
    picks: Picks | None = None        # stadiums: the dialog's pitch / net / goal choices; None = settings.ini
    game_dir: Path | None = None      # stadiums: the FIFA folder the grass and goals come from


# --------------------------------------------------------------------------- targets

def _geometry_files(folder: Path) -> list[Path]:
    return [p for p in sorted(Path(folder).glob("*.rx3"), key=lambda q: q.name.lower())
            if not p.name.lower().endswith("_textures.rx3")]


def stadium_target(app, stadium_name: str, picks: Picks | None = None) -> PreviewTarget | None:
    """The pack the stadium runtime would install for `stadium_name` (same lookup:
    folder, then .zip/.rar, Unicode-normalised), or None for "None"/unknown.
    `picks`: the choices on screen, saved or not; without them the viewer reads the
    stadium's saved goal and net from settings.ini."""
    name = (stadium_name or "").strip()
    if not name or name == "None":
        return None
    try:
        _label, path, _kind = app.stadium_runtime._resolve_stadium_source(name)
    except Exception:
        return None
    return PreviewTarget(Path(path), name, preview_out=stadium_preview_target(Path(path).parent, name),
                         picks=picks, game_dir=getattr(app, "exedir", None))


def stadium_preview_target(stadium_gbd: Path, name: str) -> Path:
    """The image the stadium previews show for `name`: the existing one (any
    accepted extension) or a new <name>.jpg in render/thumbnail/stadium."""
    return resolve_stadium_preview_path(stadium_gbd, name) or stadium_preview_dir(stadium_gbd) / f"{name}.jpg"


def goalpost_target(exedir: Path, model_name: str, color_name: str = "") -> PreviewTarget | None:
    """GoalpostModel pack (or the game's goalpost_0 when no model is chosen) with
    the GoalpostColor pack's textures on the net supports. None when neither the
    pack nor the game file exists."""
    exedir = Path(exedir)
    model_name = (model_name or "").strip()
    color_name = (color_name or "").strip()
    model = None
    if model_name and model_name != "None":
        files = _geometry_files(exedir / "FSW" / "Goalpost" / "GoalpostModel" / model_name)
        model = files[0] if files else None
        title = model_name
    else:
        vanilla = exedir / "data" / "sceneassets" / "goalnet" / "goalpost_0.rx3"
        model = vanilla if vanilla.is_file() else None
        title = "goalpost_0"
    if model is None:
        return None
    support = resolve_goalpost_texture_rx3_path(exedir / "FSW" / "Goalpost" / "GoalpostColor", color_name)
    if support is not None:
        title = f"{title} + {color_name}"
    return PreviewTarget(model, title, support)


def ball_target(pack_dir: Path) -> PreviewTarget | None:
    """First geometry .rx3 of a FSW/balls/<pack>/ (its _textures.rx3 sits next to it)."""
    pack_dir = Path(pack_dir)
    files = [p for p in match_asset_rx3_files(pack_dir) if not p.name.lower().endswith("_textures.rx3")]
    return PreviewTarget(files[0], pack_dir.name) if files else None


# --------------------------------------------------------------------------- launching

def _self_command() -> list[str]:
    """This program with VIEWER_FLAG: the exe itself when frozen, main.py from source."""
    if getattr(sys, "frozen", False):
        return [sys.executable, VIEWER_FLAG]
    return [sys.executable, str(Path(__file__).resolve().parent.parent / "main.py"), VIEWER_FLAG]


def _child_env() -> dict[str, str]:
    env = dict(os.environ)
    env["PYINSTALLER_SUPPRESS_SPLASH_SCREEN"] = "1"
    env.setdefault("PYGAME_HIDE_SUPPORT_PROMPT", "1")
    env["PYTHONIOENCODING"] = "utf-8"   # pack names in the batch's JSON lines
    return env


def viewer_command(target: PreviewTarget, runtime_dir: Path, language: str = "") -> list[str]:
    """Command line of the viewer process for `target`; `language`: its menu's."""
    cmd = _self_command()
    cmd += [str(target.model), "--title", target.title,
            "--temp-dir", str(Path(runtime_dir) / TEMP_DIR),
            "--screenshot-dir", str(Path(runtime_dir) / "rx3_screenshots")]
    if target.support_textures is not None:
        cmd += ["--support-textures", str(target.support_textures)]
    if target.preview_out is not None:
        cmd += ["--preview-out", str(target.preview_out)]
    if target.game_dir is not None:
        cmd += ["--game-dir", str(target.game_dir)]
    if target.picks is not None:
        # --option=value: a pack name may start with a dash
        picks = target.picks
        cmd += [f"--pitch-pattern={picks.pitch}", f"--net-color={picks.net_color}", f"--goal-model={picks.goal_model}",
                f"--goal-color={picks.goal_color}", f"--net-mesh={picks.net_mesh}"]
    if language:
        cmd += ["--lang", language]
    return cmd


def batch_command(stadium_gbd: Path, runtime_dir: Path, overwrite: bool = False,
                  names_file: Path | None = None) -> list[str]:
    """Command line of the stadium-preview batch (see rx3_viewer.batch_previews)."""
    cmd = _self_command() + ["--batch-previews", str(stadium_gbd), "--temp-dir", str(Path(runtime_dir) / TEMP_DIR)]
    if names_file is not None:
        cmd += ["--names-file", str(names_file)]
    if overwrite:
        cmd.append("--overwrite")
    return cmd


def launch(app, target: PreviewTarget | None) -> bool:
    """Opens the preview window for `target`; False (and a log line) when there is
    nothing to show or the process could not start. Never blocks the UI."""
    log = getattr(app, "log", None)
    if target is None:
        return False
    runtime_dir = Path(app.base_dir) / "runtime"
    runtime_dir.mkdir(parents=True, exist_ok=True)
    cmd = viewer_command(target, runtime_dir, getattr(getattr(app, "localization", None), "language", ""))
    env = _child_env()
    try:
        with open(runtime_dir / VIEWER_LOG, "w", encoding="utf-8", errors="replace") as out:
            proc = subprocess.Popen(
                cmd, cwd=str(app.base_dir), env=env, stdout=out, stderr=subprocess.STDOUT,
                stdin=subprocess.DEVNULL, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
    except OSError as exc:
        if log:
            log(f"3D preview: could not start the viewer for {target.model} ({exc})")
        return False
    _processes.append(proc)
    if log:
        log(f"3D preview: {target.title} ({target.model})")
    return True


class PreviewBatch:
    """The --batch-previews process. Its JSON lines are read on a worker thread
    into a queue; the Tk side drains it with poll() from an `after` loop (never
    touching Tk from the thread). cancel() stops it and removes its temp folders."""

    def __init__(self, app, stadium_gbd: Path, overwrite: bool = False, names: list[str] | None = None) -> None:
        """`names`: only these stadium packs (None = every pack in StadiumGBD)."""
        self.app = app
        self.runtime_dir = Path(app.base_dir) / "runtime"
        self.runtime_dir.mkdir(parents=True, exist_ok=True)
        self.events: queue.Queue = queue.Queue()
        self.finished = False
        self.preview_dir = stadium_preview_dir(stadium_gbd)
        clean_batch_temp(self.runtime_dir)   # leftovers of a run that was killed
        names_file = None
        if names is not None:
            names_file = self.runtime_dir / BATCH_NAMES
            names_file.write_text("".join(f"{n}\n" for n in names), encoding="utf-8")
        self._log = open(self.runtime_dir / BATCH_LOG, "w", encoding="utf-8", errors="replace")
        try:
            self.proc = subprocess.Popen(
                batch_command(stadium_gbd, self.runtime_dir, overwrite, names_file), cwd=str(app.base_dir), env=_child_env(),
                stdout=subprocess.PIPE, stderr=self._log, stdin=subprocess.DEVNULL,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
        except OSError:
            self._log.close()
            raise
        _processes.append(self.proc)
        threading.Thread(target=self._read, name="rx3-preview-batch", daemon=True).start()

    def _read(self) -> None:
        for raw in self.proc.stdout:
            line = raw.decode("utf-8", errors="replace").strip()
            if not line:
                continue
            try:
                self._log.write(line + "\n")
                self._log.flush()
            except (OSError, ValueError):
                pass
            try:
                event = json.loads(line)
            except ValueError:
                continue
            if isinstance(event, dict):
                self.events.put(event)
        code = self.proc.wait()
        self.events.put({"t": "exit", "code": code})

    def poll(self) -> list[dict]:
        """Events received since the last call; the last one is {"t": "exit"} once the process ended."""
        out = []
        while True:
            try:
                event = self.events.get_nowait()
            except queue.Empty:
                break
            out.append(event)
            if event.get("t") == "exit":
                self._finish()
        return out

    def cancel(self) -> None:
        if self.proc.poll() is None:
            try:
                self.proc.terminate()
                self.proc.wait(timeout=5)
            except (OSError, subprocess.TimeoutExpired):
                pass
        self._finish()

    def _finish(self) -> None:
        if self.finished:
            return
        self.finished = True
        clean_batch_temp(self.runtime_dir)
        # a render stopped mid-save leaves "<name>.jpg.tmp" (save_preview_image writes then renames)
        for leftover in self.preview_dir.glob("*.tmp"):
            if Path(leftover.stem).suffix.lower() in (".jpg", ".jpeg", ".jepg", ".png"):
                try:
                    leftover.unlink()
                except OSError:
                    pass
        try:
            self._log.close()
        except OSError:
            pass


def clean_batch_temp(runtime_dir: Path) -> None:
    """Removes the batch's temp folders (a cancelled render leaves its pack's
    extraction behind). Open 3D previews use other folders and are left alone."""
    root = Path(runtime_dir) / TEMP_DIR
    if root.is_dir():
        for folder in root.glob(BATCH_TEMP_PREFIX + "*"):
            shutil.rmtree(folder, ignore_errors=True)


@atexit.register
def close_previews() -> None:
    """Closes previews still open when the server exits (they run off its unpacked folder)."""
    for proc in _processes:
        if proc.poll() is None:
            try:
                proc.terminate()
            except OSError:
                pass
    _processes.clear()
