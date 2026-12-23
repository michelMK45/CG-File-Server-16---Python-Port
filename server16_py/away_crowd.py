from __future__ import annotations

import sys
import time
from typing import TYPE_CHECKING, Callable

if TYPE_CHECKING:
    from pathlib import Path

    from .chants_runtime import ChantsRuntime, MciAudioPlayer


def crowd_mood(score_diff: int) -> tuple[str, int]:
    """(chants subfolder, [chantsid] volume field) for a crowd whose team is
    `score_diff` goals ahead."""
    if score_diff < -2:
        return "Complaint", 5
    if score_diff > 0:
        return "Support", 2
    return "Support", {0: 1, -1: 3, -2: 4}[score_diff]


class AwayCrowd:
    """The away supporters singing at the same time as the home ones.

    Second player of the SimultaneousChants module; with that switch off the
    away crowd only fills the home crowd's gaps instead
    (ChantsRuntime._play_away_chant). It has no thread of its own: MCI devices
    must be used from the thread that opened them, and the chants loop already
    knows about kick-off, pauses and goals, so that loop drives every method
    here.
    """

    # Share of the home crowd's volume the away crowd may reach at most.
    VOLUME_RATIO = 0.70
    RETRY_SECONDS = 5.0

    def __init__(self, runtime: "ChantsRuntime", player_factory: "Callable[[], MciAudioPlayer]") -> None:
        self._runtime = runtime
        self._player_factory = player_factory
        self._player: "MciAudioPlayer | None" = None
        self._track: "Path | None" = None
        self._volume = 0.0
        # None = just (re)started: the home crowd gets to go first.
        self._next_after: float | None = None

    @property
    def track(self) -> "Path | None":
        """The file currently open, None when the crowd is quiet."""
        return self._track if self._player is not None else None

    def is_playing(self) -> bool:
        return self._player is not None and self._player.is_playing()

    def is_paused(self) -> bool:
        return self._player is not None and self._player.is_paused()

    def fade_out(self) -> "tuple[MciAudioPlayer, float, float]":
        return self._player, self._volume, 0.0

    def fade_in(self) -> "tuple[MciAudioPlayer, float, float]":
        return self._player, 0.0, self._volume

    def pause(self) -> None:
        if self._player is not None:
            self._player.pause()

    def resume(self) -> None:
        if self._player is not None:
            self._player.resume()

    def stop(self) -> None:
        """Silence the crowd and start over: used on goals, on leaving the
        match and when the module is switched off."""
        self._close()
        self._next_after = None

    def _close(self) -> None:
        player, self._player = self._player, None
        if player is not None:
            player.stop()
            player.close()

    def tick(self, home_chants: str, away_chants: str, score_home: int, score_away: int) -> None:
        """One pass of the chants loop while the match runs."""
        runtime = self._runtime
        app = runtime.app
        rng = app._chants_rng
        parts = runtime._parse_chants_config(away_chants)
        if len(parts) < 6:
            return
        now = time.time()
        if self._player is not None:
            if self._player.mode() not in {"stopped", "closed"}:
                return
            self._close()
            self._next_after = now + (rng.uniform(1.5, 4.0) if rng.random() < 0.7 else 0.0)
        if self._next_after is None:
            self._next_after = now + rng.uniform(1.5, 4.0)
        if now < self._next_after:
            return

        silence_prob = runtime._safe_float(parts[7], 0.15) if len(parts) > 7 else 0.15
        silence_max = runtime._safe_float(parts[8], 8.0) if len(parts) > 8 else 8.0
        if rng.random() < silence_prob:
            self._next_after = now + rng.uniform(min(3.0, silence_max), silence_max)
            return

        subdir, volume_index = crowd_mood(score_away - score_home)
        folder = parts[0].replace("/", "\\").strip("\\")
        home_track = runtime.home_track()
        track = runtime._pick_random_track(
            app.exedir / "FSW" / "Chants" / folder / subdir, last_track=self._track, exclude=home_track
        )
        if track is None or track == home_track:
            self._next_after = now + self.RETRY_SECONDS
            return
        self._track = track
        self._volume = self.VOLUME_RATIO * min(
            runtime._safe_float(parts[volume_index], 0.05),
            runtime.home_crowd_volume(home_chants, score_home - score_away),
        )
        try:
            self._player = self._player_factory()
            self._player.open(track)
            self._player.set_volume(0)
            self._player.play()
            runtime.fade_players([self.fade_in()], 300)
        except Exception as exc:
            self._close()
            self._next_after = time.time() + self.RETRY_SECONDS
            app.log(f"Away crowd failed: {track.name}", exc, exc_info=sys.exc_info())
            return
        app.log(f"Away crowd started: {track.name} volume={self._volume:.3f}")
        app._set_display_async("audio_last_action", f"Away crowd {subdir}: {track.stem}")
