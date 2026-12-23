from __future__ import annotations

import random
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from server16_py import away_crowd, chants_runtime

HOME = "Home,0.12,0.15,0.10,0.05,0.15,0.13,0.0,8.0,0.35"
AWAY = "Away,0.12,0.15,0.10,0.05,0.15,0.13,0.0,8.0,0.35"
TRACK_SECONDS = 20.0


class World:
    """Fake clock, players and match. The real chants loop runs on it; every
    sleep advances the clock and lets the scenario act and look around."""

    def __init__(self) -> None:
        self.now = 1000.0
        self.players: list[FakePlayer] = []
        self.unplayable: set[str] = set()
        self.running = True
        self.score = [0, 0]
        self.events: list[tuple[float, object]] = []
        self.samples: list[dict[str, float]] = []
        self.duplicates = 0  # moments with one file on two players
        self.end = 0.0
        self.stop = threading.Event()

    def time(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.now += seconds
        while self.events and self.events[0][0] <= self.now:
            self.events.pop(0)[1]()
        playing = [p for p in self.players if p.mode() == "playing"]
        self.samples.append({str(p.path): p.volume for p in playing})
        self.duplicates += len({p.path for p in playing}) < len(playing)
        if self.now >= self.end:
            self.stop.set()

    def open_players(self) -> list["FakePlayer"]:
        return [p for p in self.players if p.mode() != "closed"]


class FakePlayer:
    def __init__(self, world: World) -> None:
        self.world, self.path, self.volume = world, None, 0.0
        self.state, self.position, self.since = "closed", 0.0, 0.0
        world.players.append(self)

    def open(self, path: Path) -> None:
        if path.name in self.world.unplayable:
            raise RuntimeError("MCI command failed")
        self.path, self.state = path, "stopped"

    def play(self) -> None:
        self.state, self.since, self.position = "playing", self.world.now, 0.0

    def mode(self) -> str:
        if self.state == "playing" and self.position + self.world.now - self.since >= TRACK_SECONDS:
            self.state = "stopped"
        return self.state

    def is_playing(self) -> bool:
        return self.mode() == "playing"

    def is_paused(self) -> bool:
        return self.mode() == "paused"

    def pause(self) -> None:
        if self.is_playing():
            self.position += self.world.now - self.since
            self.state = "paused"

    def resume(self) -> None:
        self.state, self.since = "playing", self.world.now

    def stop(self) -> None:
        if self.state != "closed":
            self.state = "stopped"

    def close(self) -> None:
        self.state = "closed"

    def set_volume(self, volume: float) -> None:
        self.volume = volume

    def length_ms(self) -> int:
        return int(TRACK_SECONDS * 1000)


class SimultaneousChantsTests(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        for team in ("Home", "Away"):
            for sub in ("Support", "Complaint"):
                folder = self.root / "FSW" / "Chants" / team / sub
                folder.mkdir(parents=True)
                for name in ("a", "b", "c"):
                    (folder / f"{team}_{sub}_{name}.mp3").touch()
            (self.root / "FSW" / "Chants" / team / "ClubSong.mp3").touch()
        self.world = World()
        self.modules = {"Chants", "AwayChants", "SimultaneousChants"}
        self.chants = {"1": HOME, "2": AWAY}
        self.logs: list[str] = []

    def run_match(self, seconds: float, events=(), seed: int = 1) -> SimpleNamespace:
        world = self.world
        world.end = world.now + seconds
        world.events = sorted(((world.now + at, act) for at, act in events), key=lambda e: e[0])
        offsets = SimpleNamespace(
            GAMESTATSBASE="stats", GAMEHOMEGOALSCORE="home", GAMEAWAYGOALSCORE="away", GAMERANTIME="clock"
        )
        values = {"home": lambda: world.score[0], "away": lambda: world.score[1], "clock": lambda: 100}
        memory = SimpleNamespace(
            attack=lambda _name: True, is_open=lambda: True, close=lambda: None,
            get_int=lambda _base, field: values[field](),
        )
        app = SimpleNamespace(
            MP="fifa", HID="1", AID="2", exedir=self.root, offsets=offsets, matchstarted=False,
            settings_ini=SimpleNamespace(
                key_exists=lambda key, _s: key in self.chants, read=lambda key, _s: self.chants.get(key, "")
            ),
            _chants_stop=world.stop, _chants_reset_requested=False, _chants_player=None, _chants_paused=False,
            _chants_target_volume=0.0, _chants_last_track=None, _chants_last_goal_time=0.0,
            _chants_resume_after=0.0, _last_chants_score_snapshot=None, _chants_rng=random.Random(seed),
            _chant_track_index=0, chants_thread_started=True,
            module_enabled=lambda name: name in self.modules,
            _is_game_running_with=lambda _memory: world.running,
            _set_display_async=lambda *_args: None,
            log=lambda message, *_a, **_k: self.logs.append(message),
        )
        clock = SimpleNamespace(time=world.time, sleep=world.sleep)
        runtime = chants_runtime.ChantsRuntime(app)
        self.app = app
        with mock.patch.object(chants_runtime, "time", clock), \
                mock.patch.object(away_crowd, "time", clock), \
                mock.patch.object(chants_runtime, "Memory", lambda: memory), \
                mock.patch.object(chants_runtime, "MciAudioPlayer", lambda: FakePlayer(world)), \
                mock.patch.object(runtime, "_track_live_match"), \
                mock.patch.object(runtime, "_log_clock_diagnostic"):
            runtime.chants_runtime_loop()
        self.assertFalse([line for line in self.logs if line == "Chants monitor error"])
        return app

    @staticmethod
    def of(sample: dict[str, float], team: str) -> list[float]:
        return [volume for path, volume in sample.items() if f"{team}_" in Path(path).name]

    def both(self) -> list[tuple[float, float]]:
        pairs = [(self.of(s, "Home"), self.of(s, "Away")) for s in self.world.samples]
        return [(h[0], a[0]) for h, a in pairs if h and a]

    def test_both_crowds_overlap_and_the_away_one_is_quieter(self) -> None:
        self.run_match(300)
        settled = [(h, a) for h, a in self.both() if h == 0.12 and a > 0]
        self.assertGreater(len(settled), 100)
        self.assertAlmostEqual(max(a for _h, a in settled), 0.084)

    def test_the_home_crowd_starts_first(self) -> None:
        self.run_match(60)
        self.assertIn("Home_", self.world.players[0].path.name)

    def test_a_loud_away_team_stays_below_a_quiet_home_team(self) -> None:
        self.chants = {"1": HOME.replace("0.12", "0.05"), "2": AWAY.replace("0.12", "0.90")}
        self.run_match(300)
        self.assertAlmostEqual(max(a for _h, a in self.both()), 0.035)

    def test_away_volume_follows_the_score_from_its_own_side(self) -> None:
        self.world.score = [1, 0]
        self.run_match(120)
        self.assertAlmostEqual(max(a for _h, a in self.both()), 0.07)  # losing by one: 0.10 * 0.70

    def test_with_the_switch_off_the_old_system_never_overlaps(self) -> None:
        self.modules.discard("SimultaneousChants")
        self.run_match(900)
        self.assertTrue(any(self.of(s, "Away") for s in self.world.samples))
        self.assertEqual(self.both(), [])

    def test_with_away_chants_off_only_the_home_crowd_plays(self) -> None:
        self.modules.discard("AwayChants")
        self.run_match(120)
        self.assertFalse(any(self.of(s, "Away") for s in self.world.samples))

    def test_turning_the_switch_off_mid_match_stops_the_overlap(self) -> None:
        self.run_match(600, [(60, lambda: self.modules.discard("SimultaneousChants")),
                             (62, self.world.samples.clear)])
        self.assertEqual(self.both(), [])
        self.assertTrue(any(self.of(s, "Home") for s in self.world.samples))

    def test_a_goal_silences_both_for_the_club_song_then_both_return(self) -> None:
        self.run_match(150, [(30, lambda: self.world.score.__setitem__(0, 1))])
        song = [s for s in self.world.samples if any("ClubSong" in p for p in s)]
        self.assertTrue(song)
        self.assertTrue(all(len(s) == 1 for s in song))
        last = max(i for i, s in enumerate(self.world.samples) if s in song)
        self.assertTrue(any(self.of(s, "Home") and self.of(s, "Away") for s in self.world.samples[last:]))

    def test_pause_and_resume_apply_to_both(self) -> None:
        paused: list[list[str]] = []
        self.run_match(60, [
            (12, lambda: setattr(self.world, "running", False)),
            (18, lambda: paused.append([p.mode() for p in self.world.open_players()])),
            (20, lambda: setattr(self.world, "running", True)),
            (23, lambda: paused.append([p.mode() for p in self.world.open_players()])),
        ])
        self.assertEqual(paused, [["paused", "paused"], ["playing", "playing"]])

    def test_leaving_the_match_while_paused_leaves_no_player_open(self) -> None:
        left: list[int] = []
        self.run_match(40, [
            (12, lambda: setattr(self.world, "running", False)),
            (20, lambda: setattr(self.app, "_chants_reset_requested", True)),
            (30, lambda: left.append(len(self.world.open_players()))),
        ])
        self.assertEqual(left, [0])

    def test_closing_the_monitor_closes_the_away_player(self) -> None:
        self.run_match(15)
        self.assertFalse([p for p in self.world.open_players() if "Away_" in p.path.name])

    def test_an_unplayable_away_file_does_not_disturb_the_home_crowd(self) -> None:
        self.world.unplayable = {f"Away_Support_{n}.mp3" for n in "abc"}
        self.run_match(120)
        home = sum(bool(self.of(s, "Home")) for s in self.world.samples)
        self.assertGreater(home, 100)
        failures = [line for line in self.logs if line.startswith("Away crowd failed")]
        self.assertTrue(1 <= len(failures) <= 30, len(failures))

    def test_teams_sharing_a_folder_never_play_the_same_track_twice(self) -> None:
        self.chants["2"] = HOME
        self.run_match(900)
        self.assertTrue(any(len(s) == 2 for s in self.world.samples))
        self.assertEqual(self.world.duplicates, 0)

    def test_the_away_crowd_sings_when_the_home_team_has_no_chants(self) -> None:
        del self.chants["1"]
        self.run_match(120)
        volumes = [v for s in self.world.samples for v in self.of(s, "Away")]
        self.assertAlmostEqual(max(volumes), 0.084)


if __name__ == "__main__":
    unittest.main()
