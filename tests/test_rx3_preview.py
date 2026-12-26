"""rx3_preview: what each "3D" button opens, and how the viewer process is started."""
from __future__ import annotations

import sys
from pathlib import Path
from types import SimpleNamespace

from server16_py import rx3_preview
from server16_py.rx3_preview import PreviewTarget


def _touch(path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"x")
    return path


def test_goalpost_target_model_and_color(tmp_path: Path):
    model = _touch(tmp_path / "FSW" / "Goalpost" / "GoalpostModel" / "Box" / "specificgoalpost_0_0.rx3")
    _touch(model.parent / "preview.png")
    color = _touch(tmp_path / "FSW" / "Goalpost" / "GoalpostColor" / "Grey" / "specificnetsupportpost_0_0_textures.rx3")
    target = rx3_preview.goalpost_target(tmp_path, "Box", "Grey")
    assert target == PreviewTarget(model, "Box + Grey", color)
    assert rx3_preview.goalpost_target(tmp_path, "Box", "None") == PreviewTarget(model, "Box", None)


def test_goalpost_target_without_model_uses_the_game_goalpost(tmp_path: Path):
    assert rx3_preview.goalpost_target(tmp_path, "None", "") is None   # no game file either
    vanilla = _touch(tmp_path / "data" / "sceneassets" / "goalnet" / "goalpost_0.rx3")
    color = _touch(tmp_path / "FSW" / "Goalpost" / "GoalpostColor" / "Red" / "a_textures.rx3")
    assert rx3_preview.goalpost_target(tmp_path, "None", "Red") == PreviewTarget(vanilla, "goalpost_0 + Red", color)
    assert rx3_preview.goalpost_target(tmp_path, "Missing", "") is None


def test_ball_target_skips_texture_files(tmp_path: Path):
    pack = tmp_path / "FSW" / "balls" / "Final"
    _touch(pack / "specificball_0_993_0_textures.rx3")
    assert rx3_preview.ball_target(pack) is None
    ball = _touch(pack / "specificball_0_993_0.rx3")
    assert rx3_preview.ball_target(pack) == PreviewTarget(ball, "Final")


def test_stadium_target_uses_the_stadium_runtime_lookup(tmp_path: Path):
    pack = tmp_path / "SPA - Some Stadium.zip"
    calls = []

    def resolve(name):
        calls.append(name)
        if name == "SPA - Some Stadium":
            return pack.stem, pack, "archive"
        raise RuntimeError("not found")

    app = SimpleNamespace(stadium_runtime=SimpleNamespace(_resolve_stadium_source=resolve))
    preview_dir = tmp_path / "render" / "thumbnail" / "stadium"
    assert rx3_preview.stadium_target(app, " SPA - Some Stadium ") == PreviewTarget(
        pack, "SPA - Some Stadium", preview_out=preview_dir / "SPA - Some Stadium.jpg")
    author = _touch(preview_dir / "SPA - Some Stadium.png")   # an existing preview is the one U replaces
    assert rx3_preview.stadium_target(app, "SPA - Some Stadium").preview_out == author
    assert rx3_preview.stadium_target(app, "Other") is None
    assert rx3_preview.stadium_target(app, "None") is None
    assert calls == ["SPA - Some Stadium", "SPA - Some Stadium", "Other"]


def test_viewer_command_from_source_and_frozen(tmp_path: Path, monkeypatch):
    target = PreviewTarget(Path("C:/x/model.rx3"), "Pack", Path("C:/x/support_textures.rx3"))
    monkeypatch.delattr(sys, "frozen", raising=False)
    cmd = rx3_preview.viewer_command(target, tmp_path)
    assert cmd[0] == sys.executable and cmd[1].endswith("main.py") and cmd[2] == rx3_preview.VIEWER_FLAG
    assert cmd[3:] == [str(target.model), "--title", "Pack", "--temp-dir", str(tmp_path / "rx3_viewer_tmp"),
                       "--screenshot-dir", str(tmp_path / "rx3_screenshots"), "--support-textures", str(target.support_textures)]
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    assert rx3_preview.viewer_command(target, tmp_path)[:2] == [sys.executable, rx3_preview.VIEWER_FLAG]


def test_launch_starts_a_process_and_closes_it_at_exit(tmp_path: Path, monkeypatch):
    started = []

    class FakeProc:
        def __init__(self, cmd, **kwargs):
            started.append((cmd, kwargs))
            self.terminated = False

        def poll(self):
            return None

        def terminate(self):
            self.terminated = True

    monkeypatch.setattr(rx3_preview.subprocess, "Popen", FakeProc)
    logs = []
    app = SimpleNamespace(base_dir=tmp_path, log=logs.append)
    assert rx3_preview.launch(app, None) is False and not started
    assert rx3_preview.launch(app, PreviewTarget(tmp_path / "m.rx3", "M")) is True
    cmd, kwargs = started[0]
    assert rx3_preview.VIEWER_FLAG in cmd and kwargs["env"]["PYINSTALLER_SUPPRESS_SPLASH_SCREEN"] == "1"
    assert kwargs["cwd"] == str(tmp_path) and (tmp_path / "runtime" / rx3_preview.VIEWER_LOG).exists()
    proc = rx3_preview._processes[-1]
    rx3_preview.close_previews()
    assert proc.terminated and rx3_preview._processes == []
    assert logs and "3D preview" in logs[0]


def test_viewer_command_passes_the_preview_image(tmp_path: Path):
    target = PreviewTarget(Path("C:/gbd/A.zip"), "A", preview_out=Path("C:/gbd/render/thumbnail/stadium/A.jpg"))
    cmd = rx3_preview.viewer_command(target, tmp_path)
    assert cmd[cmd.index("--preview-out") + 1] == str(target.preview_out)


def test_batch_command(tmp_path: Path):
    cmd = rx3_preview.batch_command(Path("C:/gbd"), tmp_path)
    assert cmd[cmd.index("--batch-previews") + 1] == str(Path("C:/gbd")) and "--overwrite" not in cmd
    assert cmd[cmd.index("--temp-dir") + 1] == str(tmp_path / rx3_preview.TEMP_DIR)
    assert rx3_preview.batch_command(Path("C:/gbd"), tmp_path, overwrite=True)[-1] == "--overwrite"
    cmd = rx3_preview.batch_command(Path("C:/gbd"), tmp_path, names_file=tmp_path / "n.txt")
    assert cmd[cmd.index("--names-file") + 1] == str(tmp_path / "n.txt")


def _fake_batch_popen(lines, started):
    class FakeBatchProc:
        def __init__(self, cmd, **kwargs):
            started.append((cmd, kwargs))
            self.stdout = iter(line.encode("utf-8") + b"\n" for line in lines)
            self.returncode = None
            self.terminated = False

        def wait(self, timeout=None):
            self.returncode = 0
            return 0

        def poll(self):
            return self.returncode

        def terminate(self):
            self.terminated = True
            self.returncode = 1

    return FakeBatchProc


def test_preview_batch_reads_progress_and_cleans_up(tmp_path: Path, monkeypatch):
    import time
    started = []
    lines = ['{"t": "start", "total": 2}', "pygame noise", '{"t": "progress", "i": 1, "total": 2, "name": "Café", "status": "ok"}',
             '{"t": "progress", "i": 2, "total": 2, "name": "B", "status": "error", "error": "no model"}',
             '{"t": "done", "made": 1, "skipped": 0, "failed": 1}']
    monkeypatch.setattr(rx3_preview.subprocess, "Popen", _fake_batch_popen(lines, started))
    gbd = tmp_path / "StadiumGBD"
    leftover = _touch(tmp_path / "runtime" / rx3_preview.TEMP_DIR / "rx3batch_old" / "model.rx3")
    viewer_temp = _touch(tmp_path / "runtime" / rx3_preview.TEMP_DIR / "rx3viewer_open" / "model.rx3")
    half_saved = _touch(gbd / "render" / "thumbnail" / "stadium" / "B.jpg.tmp")
    unrelated = _touch(gbd / "render" / "thumbnail" / "stadium" / "notes.tmp")
    batch = rx3_preview.PreviewBatch(SimpleNamespace(base_dir=tmp_path), gbd, overwrite=True, names=["Café", "B"])
    names_file = tmp_path / "runtime" / rx3_preview.BATCH_NAMES
    assert names_file.read_text(encoding="utf-8") == "Café\nB\n"
    assert not leftover.exists() and viewer_temp.exists()          # old batch temp gone, open viewers untouched
    assert started[0][0][-1] == "--overwrite" and str(names_file) in started[0][0] and started[0][1]["env"]["PYTHONIOENCODING"] == "utf-8"
    events = []
    deadline = time.time() + 5
    while not (events and events[-1]["t"] == "exit") and time.time() < deadline:
        events += batch.poll()
        time.sleep(0.01)
    assert [e["t"] for e in events] == ["start", "progress", "progress", "done", "exit"]
    assert events[1]["name"] == "Café" and batch.finished
    assert not half_saved.exists() and unrelated.exists()
    log = (tmp_path / "runtime" / rx3_preview.BATCH_LOG).read_text(encoding="utf-8")
    assert "Café" in log and "pygame noise" in log


def test_preview_batch_cancel(tmp_path: Path, monkeypatch):
    started = []
    monkeypatch.setattr(rx3_preview.subprocess, "Popen", _fake_batch_popen([], started))
    batch = rx3_preview.PreviewBatch(SimpleNamespace(base_dir=tmp_path), tmp_path / "StadiumGBD")
    batch.proc.returncode = None
    batch.proc.wait = lambda timeout=None: 1
    batch.cancel()
    assert batch.proc.terminated and batch.finished


def test_batch_events_survive_a_cp1252_stdout(monkeypatch):
    """The frozen exe's piped stdout is cp1252 (PYTHONIOENCODING is ignored there):
    a Turkish dotless i in a pack name used to end the whole batch."""
    import io
    import json
    from server16_py import rx3_viewer
    raw = io.BytesIO()
    stdout = io.TextIOWrapper(raw, encoding="cp1252")
    monkeypatch.setattr(sys, "stdout", stdout)
    rx3_viewer._emit(t="progress", name="TUR - Kad\u0131k\u00f6y \u0421\u0442\u0430\u0434\u0438\u043e\u043d", status="ok")
    line = raw.getvalue().decode("ascii").strip()
    assert json.loads(line)["name"] == "TUR - Kad\u0131k\u00f6y \u0421\u0442\u0430\u0434\u0438\u043e\u043d"


def test_viewer_console_is_utf8_even_on_a_cp1252_pipe(monkeypatch):
    import io
    from server16_py import rx3_viewer
    raw = io.BytesIO()
    monkeypatch.setattr(sys, "stdout", io.TextIOWrapper(raw, encoding="cp1252"))
    monkeypatch.setattr(sys, "stderr", io.TextIOWrapper(io.BytesIO(), encoding="cp1252"))
    rx3_viewer._utf8_console()
    print("preview saved: Kad\u0131k\u00f6y.jpg")
    sys.stdout.flush()
    assert "Kad\u0131k\u00f6y" in raw.getvalue().decode("utf-8")


def test_viewer_command_passes_the_picks_and_the_language(tmp_path: Path):
    app = SimpleNamespace(stadium_runtime=SimpleNamespace(_resolve_stadium_source=lambda name: (name, tmp_path / "A.zip", "archive")), exedir=tmp_path)
    picks = rx3_preview.Picks("3", "5", "-Box", "Red", "None")
    cmd = rx3_preview.viewer_command(rx3_preview.stadium_target(app, "A", picks), tmp_path, "es")
    assert cmd[cmd.index("--game-dir") + 1] == str(tmp_path) and cmd[cmd.index("--lang") + 1] == "es"
    assert {"--pitch-pattern=3", "--net-color=5", "--goal-model=-Box", "--goal-color=Red", "--net-mesh=None"} <= set(cmd)
    # nothing chosen on screen: left to the viewer, which reads settings.ini
    cmd = rx3_preview.viewer_command(rx3_preview.stadium_target(app, "A"), tmp_path)
    assert "--game-dir" in cmd and not [a for a in cmd if a.startswith(("--goal-", "--net-", "--pitch-", "--lang"))]
