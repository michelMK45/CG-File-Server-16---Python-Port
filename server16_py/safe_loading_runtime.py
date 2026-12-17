"""SERVER 16 Safe Loading at run time: tells the hook in FIFA's pre-match hub when Play must stay locked.

What the app asks for (decided on the Tk thread every TICK_MS, `_desired`):
- "busy" + "LOADING STADIUM 40%" while the stadium copy runs (app._stadium_task_running,
  stadium_runtime.start_stadium_task -> the worker's "done"/"error"), wherever FIFA is;
- "busy" + "PREPARING STADIUM" on the first KickOffHub visit of a match until the runtime has been applied
  (app._match_prep_applied(): the copy starts synchronously inside apply_all_runtime), at most
  PREPARE_TIMEOUT_S, so a context that never resolves cannot keep Play locked;
- "ready" on KickOffHub otherwise: the hook locks Play from the moment the hub appears (prueba 19o) until it
  sees a heartbeat newer than the first state it read, so the app keeps beating while the user is there;
- "busy" + "PREPARING STADIUM" ("standby") anywhere else while FIFA is attached, so every hub visit opens on fresh
  "busy" beats: the Tk thread does the hub arrival's work (context, apply_all_runtime, in-game menu data, the
  worker queue) before its next tick, and on 2026-12-13 that took 6 s with the files still holding the last hub's
  "ready": no newer beat within the hook's PENDING_POLLS, the hook took the app for gone and unlocked Play while
  the stadium copied. The hook reads nothing off the hub, so these beats only matter on arrival; the Tk tick turns
  them into "ready" within TICK_MS when it is free;
- nothing once FIFA is gone (one "ready" after a "busy", so no "busy" is left behind).

A writer thread (`_run`) writes what was asked for every BEAT_S with a new heartbeat, also while the Tk thread is
busy: the stadium "done" handler copies net colour, goalposts and cameras on the Tk thread for a couple of seconds,
and a Tk-driven heartbeat went quiet long enough for the hook to call it stale and unlock Play mid-load (2026-12-06).
The thread never touches Tk (no app.log): its failures are logged by the next Tk tick. Only the stadium counts (the
user's choice): it is the one asynchronous job, and the one that gives the vanilla stadium when Play is pressed too
soon. The hook unlocks by itself when the heartbeat stops (the app died) and after ~2 minutes locked; with no state
files it never locks.
"""
from __future__ import annotations

import threading
import time

from . import safe_loading

KICKOFF_HUB_PAGE = "game/screens/playNow/KickOffHub"   # app_game.KICKOFF_HUB_PAGE (not imported: no cycle)
TICK_MS = 250             # the Tk side: what to ask for (cheap: a few attribute reads)
BEAT_S = 0.5              # the writer thread: a new heartbeat this often while there is something to tell
PREPARE_TIMEOUT_S = 12.0  # first hub visit, runtime not applied yet: "busy" at most this long


class SafeLoadingRuntime:
    def __init__(self, app, threaded: bool = True) -> None:
        self.app = app
        self._threaded = threaded      # tests drive _beat() by hand
        self._job = None
        self._pkg: safe_loading.Package | None = None
        self._installed = False        # checked on each hub arrival and copy (install_changed() forgets it)
        self._checked = False
        self._hub_since: float | None = None
        self._was_running = False
        self._logged: str | None = None
        self._kind: str | None = None  # what _desired asked for, for the log: preparing/busy/ready/standby
        # Shared with the writer thread (under _cond):
        self._cond = threading.Condition()
        self._want: tuple[str, str] | None = None
        self._stopping = False
        self._thread: threading.Thread | None = None
        # Writer thread only (read by the Tk tick for the log):
        self._written: str | None = None
        self._error: str | None = None
        self._count = 0

    # ----------------------------------------------------------------- Tk side

    def start(self) -> None:
        if self._job is None:
            self._job = self.app.after(TICK_MS, self._tick)

    def install_changed(self) -> None:
        """Setup installed/removed it: look again."""
        self._checked = False

    def _ready_to_write(self) -> bool:
        if not self._checked:
            self._checked = True
            exedir = getattr(self.app, "exedir", None)
            self._pkg = self._pkg or safe_loading.load_package()
            self._installed = bool(exedir and self._pkg and safe_loading.load_manifest(exedir))
        return self._installed

    def _pct(self) -> int:
        try:
            pct = int(round(float(self.app.progress_value.get())))
        except Exception:  # noqa: BLE001 -- no progress bar (yet)
            pct = 0
        return max(0, min(99, pct))

    def label(self) -> str:
        return self.app.tr("safeload.label").format(pct=self._pct())

    def overlay_status(self) -> tuple[str | None, str, int | None]:
        """For the F12 Dashboard (overlay_dashboard.py): the state last published
        (busy/preparing/ready/standby, None = nothing published: no FIFA, not
        installed), its label, and the copy % while busy. Tk thread only."""
        want = self._want
        if want is None:
            return None, "", None
        kind = self._kind
        return kind, want[1], self._pct() if kind == "busy" else None

    def _preparing(self, now: float) -> bool:
        """First hub visit of this match and the runtime (with the stadium copy) not applied yet."""
        app = self.app
        if getattr(app, "_kickoff_revisit", False) or self._hub_since is None:
            return False
        try:
            applied = bool(app._match_prep_applied())
        except Exception:  # noqa: BLE001 -- never lock on a state we cannot read
            applied = True
        return not applied and now - self._hub_since < PREPARE_TIMEOUT_S

    def _desired(self) -> tuple[str, str] | None:
        app = self.app
        now = time.monotonic()
        running = bool(getattr(app, "_stadium_task_running", False))
        on_hub = getattr(app, "lastpagename", "") == KICKOFF_HUB_PAGE
        if on_hub and self._hub_since is None:
            self._hub_since = now
            self._checked = False      # a new hub visit: is it installed (now)?
        elif not on_hub:
            self._hub_since = None
        if running and not self._was_running:
            self._checked = False      # a new copy
        self._was_running = running
        if running:
            self._kind = "busy"
            return ("busy", self.label())
        if on_hub:
            if self._preparing(now):
                self._kind = "preparing"
                return ("busy", self.app.tr("safeload.label_preparing"))
            self._kind = "ready"
            return ("ready", "")
        if getattr(app, "_attached_once", False):
            # FIFA is there: the next hub visit opens locked, whatever the Tk thread is doing then (docstring)
            self._kind = "standby"
            return ("busy", self.app.tr("safeload.label_preparing"))
        self._kind = None
        return None

    def _tick(self) -> None:
        self._job = None
        if getattr(self.app, "_closing", False):
            return
        try:
            want = self._desired()
            if want is not None and not self._ready_to_write():
                want = None
            self._publish(want)
            self._log_progress(want)
        except Exception as exc:  # noqa: BLE001 -- never break the app's Tk loop
            self.app.log(f"Safe Loading: state update failed: {exc}")
        self._job = self.app.after(TICK_MS, self._tick)

    def _publish(self, want: tuple[str, str] | None) -> None:
        with self._cond:
            changed = want != self._want
            self._want = want
            if changed:
                self._cond.notify()    # write a new state now, not at the next beat
        if want is not None and self._threaded and (self._thread is None or not self._thread.is_alive()):
            self._thread = threading.Thread(target=self._run, name="SafeLoadingWriter", daemon=True)
            self._thread.start()

    def _log_progress(self, want: tuple[str, str] | None) -> None:
        error, self._error = self._error, None
        if error:
            self.app.log(f"Safe Loading: state write failed: {error}")
        kind = None if want is None else self._kind
        if kind != self._logged:
            self._logged = kind
            if kind is not None:
                self.app.log(f"Safe Loading: {kind}" + (f" ({want[1]})" if want and want[1] else ""))

    # ------------------------------------------------------------ writer thread

    def _run(self) -> None:
        while True:
            with self._cond:
                if self._stopping:
                    return
                want = self._want
            self._beat(want)
            with self._cond:
                if self._stopping:
                    return
                self._cond.wait(BEAT_S)

    def _beat(self, want: tuple[str, str] | None) -> None:
        """One heartbeat: the state asked for, or "ready" once after a "busy" when nothing is asked for."""
        if want is None:
            if self._written != "busy":
                return
            want = ("ready", "")
        exedir = getattr(self.app, "exedir", None)
        if self._pkg is None or not exedir:
            return
        try:
            self._count = safe_loading.write_states(exedir, self._pkg, want[0], want[1])
            self._written = want[0]
        except Exception as exc:  # noqa: BLE001 -- logged by the Tk tick
            self._error = str(exc)

    def shutdown(self) -> None:
        """App closing: stop the writer and never leave "busy" behind (the hook would unlock by itself anyway)."""
        if self._job is not None:
            try:
                self.app.after_cancel(self._job)
            except Exception:  # noqa: BLE001
                pass
            self._job = None
        with self._cond:
            self._stopping = True
            self._want = None
            self._cond.notify()
        thread = self._thread
        if thread is not None and thread.is_alive():
            thread.join(timeout=2.0)
        if self._written == "busy":
            self._beat(None)
