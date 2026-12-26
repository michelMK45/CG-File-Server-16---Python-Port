"""Which game files a stadium preview's grass, goals and net come from, and the net's shape."""
from __future__ import annotations

from pathlib import Path

import pytest

from server16_py import rx3_pitch
from server16_py.rx3_pitch import NET_VERTEX, Picks


def _touch(path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"x")
    return path


@pytest.fixture
def game(tmp_path: Path) -> Path:
    root = tmp_path / "FIFA 16"
    for name in ("goalpost_0.rx3", "goalpost_0_textures.rx3", "goalnet_0.rx3", "netcolor_0_textures.rx3"):
        _touch(root / "data" / "sceneassets" / "goalnet" / name)
    for name in ("pitchcolor_0_textures.rx3", "pitchmowpattern_0_textures.rx3"):
        _touch(root / "data" / "sceneassets" / "pitch" / name)
    return root


def test_find_game_dir(game: Path, tmp_path: Path):
    assert rx3_pitch.find_game_dir(None, tmp_path, game / "StadiumGBD" / "A.rar") == game
    assert rx3_pitch.find_game_dir(None) is None


def test_originals_in_fsw_win_over_what_is_installed(game: Path):
    assert rx3_pitch.pitch_files(game, 0)["mow"].parent.name == "pitch"
    mow = _touch(game / "FSW" / "PitchMowPattern" / "pitchmowpattern_0_textures.rx3")
    _touch(mow.with_name("pitchmowpattern_12_textures.rx3"))
    goal = _touch(game / "FSW" / "GoalNet" / "goalpost_0.rx3")
    files = rx3_pitch.pitch_files(game, 0)
    assert files["mow"] == mow and set(files) == {"mow", "color"}      # missing ones are left out
    assert rx3_pitch.pitch_patterns(game) == [0, 12]
    assert rx3_pitch.goal_files(game, Picks()).model == goal
    assert rx3_pitch.pitch_files(None, 0) == {} and rx3_pitch.pitch_patterns(None) == []


def test_goal_override_then_pack_then_game(game: Path, tmp_path: Path):
    model = _touch(game / "FSW" / "Goalpost" / "GoalpostModel" / "Box" / "specificgoalpost_9_0.rx3")
    color = _touch(game / "FSW" / "Goalpost" / "GoalpostColor" / "Red" / "specificnetsupportpost_0_0_textures.rx3")
    pack = [_touch(tmp_path / "x" / "GoalpostGBD" / n) for n in ("goalpost_0.rx3", "specificgoalpost_0_0.rx3")]
    models = [tmp_path / "x" / "model.rx3", *pack]
    vanilla = game / "data" / "sceneassets" / "goalnet" / "goalpost_0.rx3"
    posts = vanilla.with_name("goalpost_0_textures.rx3")

    files = rx3_pitch.goal_files(game, Picks(goal_model="Box", goal_color="Red"), models)
    assert (files.model, files.posts, files.support) == (model, posts, color)
    # one override is enough to leave the pack's own goalposts out
    assert rx3_pitch.goal_files(game, Picks(goal_color="Red"), models).model == vanilla
    assert rx3_pitch.goal_files(game, Picks(goal_model="None", goal_color="None"), models).model == pack[1]
    assert rx3_pitch.goal_files(game, Picks(), []).model == vanilla
    # a pack's own net mesh goes with its goalposts, unless a NetMesh pack is assigned
    own_net = _touch(pack[1].with_name("specificgoalnet_0_0.rx3"))
    image = _touch(game / "FSW" / "NetMesh" / "Hex 1" / "net.png")
    files = rx3_pitch.goal_files(game, Picks(), models)
    assert files.net_mesh == own_net and files.game_net_mesh.name == "goalnet_0.rx3"
    assert rx3_pitch.goal_files(game, Picks(net_mesh="Hex 1"), models).net_mesh == image
    assert rx3_pitch.goal_files(game, Picks(goal_color="Red"), models).net_mesh.name == "goalnet_0.rx3"


def test_a_pack_archive_gives_up_its_goal_files():
    from server16_py.rx3_packs import _wanted_member, preview_member
    for name in ("specificgoalpost_0_0.rx3", "specificnetsupportpost_0_0_textures.rx3", "specificgoalnet_0_0.rx3", "goalpost_0_textures.rx3"):
        assert _wanted_member(f"A/GoalpostGBD/{name}") and preview_member(f"A/GoalpostGBD/{name}")
    assert not preview_member("A/texture_night.rx3") and not preview_member("A/movie.big")


def test_missing_packs_fall_back_to_the_game(game: Path):
    files = rx3_pitch.goal_files(game, Picks(goal_model="Deleted", goal_color="Gone", net_mesh="Gone", net_color="99"))
    assert files.model.name == "goalpost_0.rx3" and files.net_mesh.name == "goalnet_0.rx3" and files.net_color is None
    assert rx3_pitch.goal_files(None, Picks(goal_model="Box")) is None


def test_net_mesh_pack_with_a_loose_image(game: Path):
    image = _touch(game / "FSW" / "NetMesh" / "Hex 1" / "net.png")
    assert rx3_pitch.goal_files(game, Picks(net_mesh="Hex 1")).net_mesh == image


def test_saved_picks_follow_the_modules(game: Path):
    ini = game / "FSW" / "settings.ini"
    ini.parent.mkdir(parents=True, exist_ok=True)
    text = "[Modules]\nGoalposts={}\nNetMesh=1\n[stadiumgoalpost]\nEstadio A=8\n[stadiumgoalposttexture]\nEstadio A=white\n[stadiumnetmesh]\nEstadio A=Hex 1\n"
    ini.write_text(text.format(1), encoding="utf-8")
    assert rx3_pitch.saved_picks(game, "Estadio A") == Picks(goal_model="8", goal_color="white", net_mesh="Hex 1")
    assert rx3_pitch.saved_picks(game, "Other") == Picks()
    ini.write_text(text.format(0), encoding="utf-8")
    assert rx3_pitch.saved_picks(game, "Estadio A") == Picks(net_mesh="Hex 1")
    assert rx3_pitch.saved_picks(None, "Estadio A") == Picks()


def test_net_hangs_between_the_posts_and_the_ground():
    points = [v[:3] for v in NET_VERTEX.iter_unpack(rx3_pitch.net_vertices(200.0, 256.0, 378.0))]
    assert len(points) % 3 == 0
    xs, ys, zs = zip(*points)
    assert -215 < min(xs) < -190 and max(xs) <= 0            # behind the goal line only
    assert abs(min(ys)) < 1e-6 and 240 < max(ys) <= 256
    assert min(zs) == -max(zs) and 365 < max(zs) < 378


def test_tv_camera_films_from_the_minus_z_side():
    """FIFA's TV camera is on the -z side (reported by the maintainer)."""
    from server16_py.rx3_viewer import Camera

    box = ((-5700.0, 0.0, -3700.0), (5700.0, 0.0, 3700.0))
    for name in ("broadcast", "thumbnail"):
        camera = Camera()
        camera.preset(name, (-20000.0, -100.0, -20000.0), (20000.0, 6000.0, 20000.0), box)
        assert camera.eye()[2] == pytest.approx(-3700.0)
        assert camera.target[2] > 0


def test_model_opened_from_the_window_drops_the_launched_stadiums_options(tmp_path):
    import argparse
    from server16_py.rx3_viewer import args_for_other_model

    launch = argparse.Namespace(title="Old", preview_out="old.jpg", support_textures="s", pitch_pattern="3",
                                net_color="1", goal_model="m", goal_color="c", net_mesh="n",
                                game_dir="G", lang="es", temp_dir=None)
    for path, title in ((tmp_path / "New F.C. Park.zip", "New F.C. Park"),
                        (tmp_path / "New F.C. Park" / "model.rx3", "New F.C. Park"),
                        (tmp_path / "goalpost_5.rx3", "goalpost_5"),
                        (tmp_path / "New F.C. Park", "New F.C. Park")):
        args = args_for_other_model(launch, path)
        assert args.title == title
        assert args.preview_out is None   # never save over the first stadium's image
        assert (args.pitch_pattern, args.net_color, args.goal_model, args.goal_color, args.net_mesh,
                args.support_textures) == (None,) * 6
        assert (args.game_dir, args.lang) == ("G", "es")
    assert launch.title == "Old" and launch.preview_out == "old.jpg"
