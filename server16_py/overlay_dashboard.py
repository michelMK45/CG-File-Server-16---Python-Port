"""F12 Dashboard tab: what it shows, built without Tk or FIFA.

Three pieces (design: docs/overlay-dashboard.md):

- `DashboardCollector(app).collect()` reads the app into a plain `DashboardSources`
  snapshot. Every source is read defensively (one failing never blanks the rest), and the
  slow ones (plugin folder scan + FIFA module list, driver checks) are cached for
  `SLOW_SOURCES_S`; the stadium preview is resolved once per stadium name, the TV logo
  card's thumbnail once per installed .big (tvlogo_preview), the scoreboard card's once
  per installed pack folder (scoreboard_preview), the movie card's once per size/mtime of
  the installed bootflowoutro.vp8 (movie_still); the kits card's picture comes from
  match_kits_preview (drawn on a worker, "" until ready).
- `build_dashboard_state(sources, tr, tab_names)` turns that snapshot into the localized
  `d3d_injector.DashboardState` the overlay draws. Pure: same input, equal output, so
  `D3DOverlayInjector.set_dashboard()` skips unchanged states.
- `DashboardFeed` keeps the last toasts (newest first) for the "Activity" section; the
  app feeds it from its single toast funnel (`_show_toast_notification`).
"""
from __future__ import annotations

import datetime as dt
import os
import time
from collections import deque
from dataclasses import dataclass
from typing import Callable

from . import __version__
from .d3d_injector import (
    DASH_BADGE_NONE,
    DASH_BADGE_ROUND,
    DASH_BADGE_TEAM,
    DASH_BADGE_TOURNAMENT,
    DASH_TONE_MUTED,
    DASH_TONE_NORMAL,
    DASH_TONE_OK,
    DASH_TONE_WARN,
    DashboardState,
    DashCard,
    DashFeedLine,
    DashModule,
    DashNote,
    DashPad,
    DashPlugin,
    DashStatusRow,
)
from .module_catalog import MODULE_CATEGORIES, MODULE_SLUGS, module_category_key, module_label_key

SLOW_SOURCES_S = 3.0
PAD_SLOTS = 4            # gamepad_bridge_runtime.SLOT_COUNT
FEED_SIZE = 24           # d3d_injector._DASH_FEED
_PLACEHOLDERS = {"", "-", "none"}
_SECTIONS = ("match", "state", "assets", "plugins", "activity", "gamepads")

Translate = Callable[..., str]


@dataclass(frozen=True)
class SafeLoadingInfo:
    kind: str | None      # SafeLoadingRuntime: "busy" | "preparing" | "ready" | "standby" | None
    label: str            # its own localized text ("Loading 64%"), "" when it has none
    pct: int | None       # stadium copy progress while busy, None otherwise


@dataclass(frozen=True)
class PadInfo:
    enabled: bool
    status: str           # SlotState.status: "active" | "busy" | "disconnected"
    device: str           # display name ("Pro Controller #2"), "" = no pad of its model connected
    profile: str
    hidden: bool          # hidden from fifa16.exe by HidHide


@dataclass(frozen=True)
class FeedEvent:
    time: str
    text: str
    warning: bool


@dataclass(frozen=True)
class DashboardSources:
    attached: bool = False
    version: str = ""
    tournament: str = ""
    round_id: str = ""
    page: str = ""
    stadium: str = ""
    stadium_id: str = ""
    stadium_type: str = ""
    scoreboard: str = ""
    scoreboard_type: str = ""
    tvlogo: str = ""
    tvlogo_type: str = ""
    movie: str = ""
    movie_type: str = ""
    substitutions: str = ""
    home_name: str = ""
    away_name: str = ""
    stadium_preview: str = ""
    tvlogo_preview: str = ""           # PNG of the installed TV logo .big, "" = none
    scoreboard_preview: str = ""       # score bar of the installed scoreboard pack, "" = none
    movie_preview: str = ""            # still frame of the installed movie, "" = none
    kits_preview: str = ""             # home + away kits of the match (match_kits_preview), "" = none
    safe_loading: SafeLoadingInfo | None = None
    plugins: object | None = None      # app_plugins.PluginsView (duck-typed)
    feed: tuple = ()                   # FeedEvent, newest first
    pads: tuple = ()                   # PadInfo, one per bridge slot
    hidhide_installed: bool | None = None
    vigembus_installed: bool | None = None
    modules: tuple = ()                # (ini name, enabled), dashboard_module_names() order
    open_on_dashboard: bool = False    # settings.json OVERLAY_OPEN_ON_DASHBOARD
    pause_movie_preview: bool = False  # settings.json OVERLAY_PAUSE_MOVIE_PREVIEW


# ----------------------------------------------------------------------------- feed

class DashboardFeed:
    """Last `maxlen` notifications, newest first."""

    def __init__(self, maxlen: int = FEED_SIZE) -> None:
        self._events: deque[FeedEvent] = deque(maxlen=maxlen)

    def add(self, title: str, body: str = "", warning: bool = False, now: dt.datetime | None = None) -> None:
        title = (title or "").strip()
        if not title:
            return
        body = (body or "").strip()
        when = (now or dt.datetime.now()).strftime("%H:%M")
        self._events.appendleft(FeedEvent(when, f"{title} — {body}" if body else title, bool(warning)))

    def events(self) -> tuple[FeedEvent, ...]:
        return tuple(self._events)


# ----------------------------------------------------------------------------- builder

def _value(text) -> str:
    text = str(text or "").strip()
    return "" if text.lower() in _PLACEHOLDERS else text


def _badge(assignment_type: str, tr: Translate) -> tuple[str, int]:
    kind = (assignment_type or "").strip()
    lowered = kind.lower()
    if not kind:
        return "", DASH_BADGE_NONE
    if "team" in lowered:
        return tr("overlay.dash.badge.team"), DASH_BADGE_TEAM
    if "tournament" in lowered:
        return tr("overlay.dash.badge.tournament"), DASH_BADGE_TOURNAMENT
    if "round" in lowered:
        return tr("overlay.dash.badge.round"), DASH_BADGE_ROUND
    return kind, DASH_BADGE_NONE


def _tab(tab_names, name: str) -> int:
    names = list(tab_names or [])
    return names.index(name) if name in names else -1


def _card(tr: Translate, key: str, value: str, assignment_type: str, icon: str, target: int,
          thumb: str = "") -> DashCard:
    shown = _value(value)
    if not shown or shown.lower() == "default":
        return DashCard(tr(f"overlay.dash.card.{key}"), "", tr("overlay.dash.card.default"), "", icon,
                        DASH_BADGE_NONE, target, thumb)
    badge, kind = _badge(assignment_type, tr)
    return DashCard(tr(f"overlay.dash.card.{key}"), badge, shown, "", icon, kind, target, thumb)


def _kits_card(src: DashboardSources, tr: Translate, target: int) -> DashCard:
    """The kits the match will use: "Home vs Away" and both kits drawn
    (match_kits_preview); "no match" until FIFA has both teams."""
    home, away = _value(src.home_name), _value(src.away_name)
    if home and away:
        value = tr("overlay.dash.card.kits_match", home=home, away=away)
    else:
        value = tr("overlay.dash.card.kits_none")
    return DashCard(tr("overlay.dash.card.kits"), "", value, "", "kit", DASH_BADGE_NONE, target,
                    src.kits_preview)


def _safe_loading_row(info: SafeLoadingInfo | None, tr: Translate) -> DashStatusRow:
    label = tr("overlay.dash.status.safe_loading")
    kind = info.kind if info is not None else None
    if kind == "busy":
        progress = -1 if info.pct is None else max(0, min(int(info.pct), 100)) * 100
        return DashStatusRow(label, info.label or tr("overlay.dash.safe.busy"), DASH_TONE_WARN, progress)
    if kind in ("preparing", "standby"):
        return DashStatusRow(label, info.label or tr("overlay.dash.safe.busy"), DASH_TONE_WARN, -1)
    if kind == "ready":
        return DashStatusRow(label, tr("overlay.dash.safe.ready"), DASH_TONE_OK, 10000)
    return DashStatusRow(label, tr("overlay.dash.safe.off"), DASH_TONE_MUTED, -1)


def _plugin_rows(view, tr: Translate) -> tuple[tuple[DashPlugin, ...], int, str, str]:
    """(rows, total, loader note, empty message)."""
    if view is None or getattr(view, "state", "") != "ok":
        return (), 0, "", tr("overlay.dash.plugins.no_game_dir")
    rows: list[DashPlugin] = []
    second = getattr(view, "second_loader", None)
    if second is not None:
        rows.append(DashPlugin(getattr(second, "name", str(second)), tr("overlay.dash.plugin.second_loader"),
                               tr("overlay.dash.plugin.conflict"), DASH_TONE_WARN))
    plugins = sorted(getattr(view, "rows", []) or [], key=lambda row: not row.enabled)
    for row in plugins:
        if row.conflict:
            state, tone = "conflict", DASH_TONE_WARN
        elif row.loaded is True:
            state, tone = "loaded", DASH_TONE_OK
        elif row.loaded is False:
            state, tone = "failed", DASH_TONE_WARN
        elif row.enabled:
            state, tone = "on", DASH_TONE_NORMAL
        else:
            state, tone = "off", DASH_TONE_MUTED
        rows.append(DashPlugin(row.name, row.file_name, tr(f"overlay.dash.plugin.{state}"), tone))
    note = tr(f"overlay.dash.loader.{getattr(view, 'loader_kind', 'missing') or 'missing'}")
    empty = "" if rows else tr("overlay.dash.plugins.none")
    return tuple(rows), len(rows), note, empty


def _pad(index: int, pad: PadInfo, tr: Translate) -> DashPad:
    slot = f"P{index + 1}"
    if not pad.enabled:
        return DashPad(slot, tr("overlay.dash.pad.off"), "", "", DASH_TONE_MUTED)
    info = []
    if pad.profile and pad.profile != "auto":
        info.append(pad.profile)
    if pad.hidden:
        info.append(tr("overlay.dash.pad.hidden"))
    name = pad.device or tr("overlay.dash.pad.no_device")
    if pad.status == "active":
        state, tone = "active", DASH_TONE_OK
    elif pad.status == "busy":
        state, tone = "busy", DASH_TONE_WARN
    else:
        state, tone = "disconnected", DASH_TONE_MUTED
    return DashPad(slot, name, " · ".join(info), tr(f"overlay.dash.pad.{state}"), tone)


def _note(installed: bool | None, key: str, tr: Translate) -> DashNote | None:
    if installed is None:
        return None
    if installed:
        return DashNote(tr(f"overlay.dash.note.{key}_on"), DASH_TONE_OK)
    return DashNote(tr(f"overlay.dash.note.{key}_off"), DASH_TONE_MUTED)


def dashboard_module_names() -> tuple[str, ...]:
    """Modules panel rows, in the Tk Modules card's order (module_catalog);
    a row index from the DLL (EVK_DASH_ROW, zone MODULES) maps through this."""
    return tuple(name for _category, names in MODULE_CATEGORIES for name in names)


_MODULE_GROUP = {name: category for category, names in MODULE_CATEGORIES for name in names}


def _module_rows(modules, tr: Translate) -> tuple[DashModule, ...]:
    rows = []
    previous = None
    for name, on in modules:
        category = _MODULE_GROUP.get(name)
        group = tr(module_category_key(category)) if category and category != previous else ""
        previous = category
        label = tr(module_label_key(name)) if name in MODULE_SLUGS else str(name)
        rows.append(DashModule(label, group, bool(on)))
    return tuple(rows)


def build_dashboard_state(src: DashboardSources, tr: Translate, tab_names) -> DashboardState:
    round_id = _value(src.round_id)
    status = [DashStatusRow(tr("overlay.dash.status.page"), _value(src.page) or "-")]
    if _value(src.stadium_id):
        status.append(DashStatusRow(tr("overlay.dash.status.stadium_id"), _value(src.stadium_id)))
    status.append(_safe_loading_row(src.safe_loading, tr))
    if _value(src.substitutions):
        status.append(DashStatusRow(tr("overlay.dash.status.substitutions"), _value(src.substitutions)))

    cards = (
        _card(tr, "stadium", src.stadium, src.stadium_type, "stadium", _tab(tab_names, "stadiums")),
        _card(tr, "scoreboard", src.scoreboard, src.scoreboard_type, "scoreboard", _tab(tab_names, "scoreboards"),
              src.scoreboard_preview),
        _card(tr, "tvlogo", src.tvlogo, src.tvlogo_type, "tv", _tab(tab_names, "tvlogos"), src.tvlogo_preview),
        _card(tr, "movie", src.movie, src.movie_type, "movie", _tab(tab_names, "movies"), src.movie_preview),
        _kits_card(src, tr, _tab(tab_names, "kits")),
    )
    plugins, total, note, empty = _plugin_rows(src.plugins, tr)
    notes = tuple(n for n in (_note(src.hidhide_installed, "hidhide", tr),
                              _note(src.vigembus_installed, "vigem", tr)) if n is not None)
    return DashboardState(
        attached=bool(src.attached),
        section_titles=tuple(tr(f"overlay.dash.section.{name}") for name in _SECTIONS),
        header_status=tr("overlay.dash.header.attached" if src.attached else "overlay.dash.header.waiting"),
        header_status_tone=DASH_TONE_OK if src.attached else DASH_TONE_MUTED,
        header_detail=f"CGFS16 v{src.version}" if src.version else "",
        match_title=_value(src.tournament),
        home_name=_value(src.home_name),
        away_name=_value(src.away_name),
        footer_left=tr("overlay.dash.round", round=round_id) if round_id else "",
        footer_right="",
        status=tuple(status),
        cards=cards,
        stadium_preview_path=src.stadium_preview,
        plugins_note=note,
        plugins=plugins,
        plugin_total=total,
        plugins_empty=empty,
        feed=tuple(DashFeedLine(e.time, e.text, DASH_TONE_WARN if e.warning else DASH_TONE_NORMAL)
                   for e in src.feed),
        pad_notes=notes,
        pads=tuple(_pad(i, pad, tr) for i, pad in enumerate(src.pads[:PAD_SLOTS])),
        modules_title=tr("overlay.dash.section.modules"),
        settings_title=tr("overlay.dash.section.overlay"),
        opt_open_label=tr("overlay.dash.opt.open_on_dashboard"),
        opt_opacity_label=tr("overlay.dash.opt.opacity"),
        opt_open_on=bool(src.open_on_dashboard),
        modules=_module_rows(src.modules, tr),
        opt_pause_label=tr("overlay.dash.opt.pause_movie_preview"),
        opt_pause_on=bool(src.pause_movie_preview),
    )


# ----------------------------------------------------------------------------- collector

def _try(read: Callable[[], object], default=None):
    try:
        return read()
    except Exception:  # noqa: BLE001 -- one bad source must not blank the dashboard
        return default


class DashboardCollector:
    """Reads the app into a DashboardSources snapshot (Tk thread only)."""

    def __init__(self, app, clock: Callable[[], float] = time.monotonic) -> None:
        self.app = app
        self._clock = clock
        self._slow_at: float | None = None
        self._slow: tuple = (None, None, None)          # plugins view, hidhide, vigembus
        self._preview: tuple[str, str] | None = None    # (stadium name, preview path)
        self._tvlogo: tuple[str, str] | None = None     # (installed .big, preview path)
        self._scoreboard: tuple[str, str] | None = None # (installed folder, preview path)
        self._movie: tuple[str, str] | None = None      # (installed movie path|size|mtime, still path)

    def _text(self, key: str) -> str:
        return str(_try(lambda: self.app._overlay_label_text(key, "-"), "-") or "-")

    def _slow_sources(self) -> tuple:
        now = self._clock()
        if self._slow_at is None or now - self._slow_at >= SLOW_SOURCES_S:
            app = self.app
            hidhide = getattr(app, "hidhide", None)
            bridge = getattr(app, "gamepad_bridge", None)
            self._slow = (
                _try(app._plugins_view_model),
                _try(lambda: bool(hidhide.is_hidhide_installed())) if hidhide is not None else None,
                _try(lambda: bool(bridge.is_vigembus_installed())) if bridge is not None else None,
            )
            self._slow_at = now
        return self._slow

    def _stadium_preview(self, stadium: str) -> str:
        if self._preview is None or self._preview[0] != stadium:
            path = _try(lambda: self.app._resolve_stadium_preview_path(stadium))
            self._preview = (stadium, str(path) if path else "")
        return self._preview[1]

    def _tvlogo_preview(self) -> str:
        # Keyed by the installed source file: a new match's copy_tvlogo_choice
        # (random among a pack's .big files) changes it.
        source = str(getattr(self.app, "_tvlogo_installed_source", None) or "")
        if not source:
            return ""
        if self._tvlogo is None or self._tvlogo[0] != source:
            path = _try(self.app._resolve_installed_tvlogo_preview)
            self._tvlogo = (source, str(path) if path else "")
        return self._tvlogo[1]

    def _scoreboard_preview(self) -> str:
        # Keyed by the installed folder (pack or its tvlogo-type variant).
        source = str(getattr(self.app, "_scoreboard_installed_source", None) or "")
        if not source:
            return ""
        if self._scoreboard is None or self._scoreboard[0] != source:
            path = _try(self.app._resolve_installed_scoreboard_preview)
            self._scoreboard = (source, str(path) if path else "")
        return self._scoreboard[1]

    def _movie_preview(self) -> str:
        # The installed movie always sits at the same path (app.Movdata), so the
        # key is its size + mtime: every copy over it changes them. One stat per
        # collect; a copy caught half-way is re-read once it completes.
        movie = getattr(self.app, "Movdata", None)
        if movie is None:
            return ""
        try:
            stat = os.stat(movie)
        except (OSError, TypeError, ValueError):
            self._movie = None
            return ""
        key = f"{movie}|{stat.st_size}|{stat.st_mtime_ns}"
        if self._movie is None or self._movie[0] != key:
            path = _try(self.app._resolve_installed_movie_preview)
            self._movie = (key, str(path) if path else "")
        return self._movie[1]

    def _safe_loading(self) -> SafeLoadingInfo | None:
        runtime = getattr(self.app, "safe_loading", None)
        status = _try(lambda: runtime.overlay_status()) if runtime is not None else None
        if not status or status[0] is None:
            return None
        kind, label, pct = status
        return SafeLoadingInfo(kind, label or "", pct)

    def _pads(self) -> tuple[PadInfo, ...]:
        bridge = getattr(self.app, "gamepad_bridge", None)
        if bridge is None:
            return ()
        pads = []
        for index in range(PAD_SLOTS):
            snap = _try(lambda: bridge.get_slot_snapshot(index)) or {}
            device = _try(lambda: bridge.slot_device(index)) if snap.get("enabled") else None
            name = _try(device.display_name, "") if device is not None else ""
            pads.append(PadInfo(bool(snap.get("enabled")), str(snap.get("status") or "disconnected"),
                                name or "", str(snap.get("profile") or ""), bool(snap.get("hide_from_fifa"))))
        return tuple(pads)

    def _modules(self) -> tuple:
        # module_states is what the Tk Modules card keeps current (load,
        # toggles, refresh) — no settings.ini read per tick.
        states = getattr(self.app, "module_states", None) or {}
        return tuple((name, bool(states.get(name, False))) for name in dashboard_module_names())

    def collect(self) -> DashboardSources:
        app = self.app
        memory = getattr(app, "memory", None)
        attached = bool(memory is not None and _try(memory.is_open, False))
        plugins, hidhide, vigembus = self._slow_sources()
        stadium = self._text("stadium")
        feed = getattr(app, "dashboard_feed", None)
        return DashboardSources(
            attached=attached,
            version=__version__,
            tournament=self._text("tour"),
            round_id=self._text("round"),
            page=str(getattr(app, "lastpagename", "") or ""),
            stadium=stadium,
            stadium_id=self._text("stadid"),
            stadium_type=str(getattr(app, "_stadium_assignment_type", "") or ""),
            scoreboard=self._text("scoreboard"),
            scoreboard_type=str(getattr(app, "_scoreboard_assignment_type", "") or ""),
            tvlogo=self._text("tvlogo"),
            tvlogo_type=str(getattr(app, "_tvlogo_assignment_type", "") or ""),
            movie=self._text("movie"),
            movie_type=str(getattr(app, "_movie_assignment_type", "") or ""),
            substitutions=self._text("substitution_status"),
            home_name=self._text("home_name"),
            away_name=self._text("away_name"),
            stadium_preview=self._stadium_preview(stadium),
            tvlogo_preview=self._tvlogo_preview(),
            scoreboard_preview=self._scoreboard_preview(),
            movie_preview=self._movie_preview(),
            kits_preview=str(_try(lambda: app._resolve_match_kits_preview(), "") or ""),
            safe_loading=self._safe_loading(),
            plugins=plugins,
            feed=feed.events() if feed is not None else (),
            pads=self._pads(),
            hidhide_installed=hidhide,
            vigembus_installed=vigembus,
            modules=self._modules(),
            open_on_dashboard=bool(_try(lambda: app.settings.overlay_open_on_dashboard, False)),
            pause_movie_preview=bool(_try(lambda: app.settings.overlay_pause_movie_preview, False)),
        )
