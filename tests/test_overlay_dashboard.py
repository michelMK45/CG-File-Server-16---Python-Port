from __future__ import annotations

import datetime as dt
import unittest
from pathlib import Path
from types import SimpleNamespace

from server16_py import d3d_injector as inj
from server16_py.overlay_dashboard import (
    DashboardCollector,
    DashboardFeed,
    DashboardSources,
    FeedEvent,
    PadInfo,
    SafeLoadingInfo,
    build_dashboard_state,
    dashboard_module_names,
)

TABS = ["dashboard", "scoreboards", "stadiums", "movies", "tvlogos", "kits"]


def tr(key: str, **kwargs) -> str:
    if not kwargs:
        return key
    return key + "|" + ",".join(f"{k}={v}" for k, v in sorted(kwargs.items()))


def _row(name, *, enabled=True, loaded=None, conflict=False):
    return SimpleNamespace(name=name, file_name=f"{name}.asi", enabled=enabled, conflict=conflict, loaded=loaded)


def _plugins(rows=(), *, state="ok", loader_kind="plugin_loader", second_loader=None):
    return SimpleNamespace(state=state, rows=list(rows), loader_kind=loader_kind, second_loader=second_loader)


def _sources(**overrides) -> DashboardSources:
    values = dict(
        attached=True, version="1.8.2",
        tournament="LaLiga", round_id="1188", page="KickOffHub",
        stadium="Benito Villamarin", stadium_id="261", stadium_type="Home Team",
        scoreboard="LaLiga 15-16", scoreboard_type="Tournament",
        tvlogo="default", tvlogo_type="", movie="Intro", movie_type="Round",
        substitutions="5 / 5",
        home_name="Real Betis", away_name="Sevilla FC",
        stadium_preview=r"C:\p\betis.png",
        safe_loading=SafeLoadingInfo("ready", "", None),
        plugins=_plugins([_row("SERVER16_Ropes", loaded=True)]),
        feed=(FeedEvent("21:04", "Stadium copied", False),),
        pads=(PadInfo(True, "active", "Xbox One Controller #1", "auto", True),),
        hidhide_installed=True, vigembus_installed=False,
    )
    values.update(overrides)
    return DashboardSources(**values)


def _status(state, label_key):
    return next(row for row in state.status if row.label == label_key)


class HeaderAndMatchTests(unittest.TestCase):
    def test_attached_header_and_match(self) -> None:
        state = build_dashboard_state(_sources(), tr, TABS)
        self.assertTrue(state.attached)
        self.assertEqual(len(state.section_titles), 6)
        self.assertEqual(state.section_titles[0], "overlay.dash.section.match")
        self.assertEqual(state.header_status, "overlay.dash.header.attached")
        self.assertEqual(state.header_status_tone, inj.DASH_TONE_OK)
        self.assertEqual(state.header_detail, "CGFS16 v1.8.2")
        self.assertEqual(state.match_title, "LaLiga")
        self.assertEqual((state.home_name, state.away_name), ("Real Betis", "Sevilla FC"))
        self.assertEqual(state.footer_left, "overlay.dash.round|round=1188")

    def test_detached_header_and_placeholders_dropped(self) -> None:
        state = build_dashboard_state(_sources(attached=False, tournament="-", round_id="-"), tr, TABS)
        self.assertFalse(state.attached)
        self.assertEqual(state.header_status, "overlay.dash.header.waiting")
        self.assertEqual(state.header_status_tone, inj.DASH_TONE_MUTED)
        self.assertEqual(state.match_title, "")
        self.assertEqual(state.footer_left, "")


class StatusTests(unittest.TestCase):
    def test_page_stadium_id_and_substitutions_rows(self) -> None:
        state = build_dashboard_state(_sources(), tr, TABS)
        self.assertEqual(_status(state, "overlay.dash.status.page").value, "KickOffHub")
        self.assertEqual(_status(state, "overlay.dash.status.stadium_id").value, "261")
        self.assertEqual(_status(state, "overlay.dash.status.substitutions").value, "5 / 5")

    def test_no_substitutions_row_without_a_value(self) -> None:
        state = build_dashboard_state(_sources(substitutions="-"), tr, TABS)
        labels = [row.label for row in state.status]
        self.assertNotIn("overlay.dash.status.substitutions", labels)

    def test_safe_loading_busy_shows_warning_and_bar(self) -> None:
        state = build_dashboard_state(_sources(safe_loading=SafeLoadingInfo("busy", "Loading 64%", 64)), tr, TABS)
        row = _status(state, "overlay.dash.status.safe_loading")
        self.assertEqual(row.value, "Loading 64%")
        self.assertEqual(row.tone, inj.DASH_TONE_WARN)
        self.assertEqual(row.progress_x100, 6400)

    def test_safe_loading_preparing_has_no_bar(self) -> None:
        state = build_dashboard_state(_sources(safe_loading=SafeLoadingInfo("preparing", "Preparing", None)), tr, TABS)
        row = _status(state, "overlay.dash.status.safe_loading")
        self.assertEqual((row.value, row.tone, row.progress_x100), ("Preparing", inj.DASH_TONE_WARN, -1))

    def test_safe_loading_ready_is_green_and_full(self) -> None:
        state = build_dashboard_state(_sources(), tr, TABS)
        row = _status(state, "overlay.dash.status.safe_loading")
        self.assertEqual((row.value, row.tone, row.progress_x100),
                         ("overlay.dash.safe.ready", inj.DASH_TONE_OK, 10000))

    def test_safe_loading_off_is_muted(self) -> None:
        state = build_dashboard_state(_sources(safe_loading=None), tr, TABS)
        row = _status(state, "overlay.dash.status.safe_loading")
        self.assertEqual((row.value, row.tone, row.progress_x100), ("overlay.dash.safe.off", inj.DASH_TONE_MUTED, -1))


class CardTests(unittest.TestCase):
    def test_cards_order_badges_and_targets(self) -> None:
        state = build_dashboard_state(_sources(), tr, TABS)
        labels = [card.label for card in state.cards]
        self.assertEqual(labels, [
            "overlay.dash.card.stadium", "overlay.dash.card.scoreboard", "overlay.dash.card.tvlogo",
            "overlay.dash.card.movie", "overlay.dash.card.kits",
        ])
        stadium, scoreboard, tvlogo, movie, kits = state.cards
        self.assertEqual((stadium.value, stadium.badge, stadium.badge_kind, stadium.target_tab),
                         ("Benito Villamarin", "overlay.dash.badge.team", inj.DASH_BADGE_TEAM, 2))
        self.assertEqual((scoreboard.badge_kind, scoreboard.target_tab), (inj.DASH_BADGE_TOURNAMENT, 1))
        self.assertEqual((movie.badge_kind, movie.target_tab), (inj.DASH_BADGE_ROUND, 3))
        self.assertEqual(tvlogo.target_tab, 4)
        self.assertEqual(kits.target_tab, 5)
        self.assertEqual((kits.value, kits.icon, kits.badge),
                         ("overlay.dash.card.kits_match|away=Sevilla FC,home=Real Betis", "kit", ""))
        self.assertEqual(state.stadium_preview_path, r"C:\p\betis.png")

    def test_default_asset_shows_default_text_without_badge(self) -> None:
        state = build_dashboard_state(_sources(), tr, TABS)
        tvlogo = state.cards[2]
        self.assertEqual((tvlogo.value, tvlogo.badge, tvlogo.badge_kind),
                         ("overlay.dash.card.default", "", inj.DASH_BADGE_NONE))

    def test_tvlogo_card_carries_the_installed_logo_thumb(self) -> None:
        state = build_dashboard_state(_sources(tvlogo="BT SPORTS", tvlogo_type="Tournament",
                                               tvlogo_preview=r"C:\c\bt.png"), tr, TABS)
        stadium, scoreboard, tvlogo, movie, kits = state.cards
        self.assertEqual((tvlogo.value, tvlogo.thumb), ("BT SPORTS", r"C:\c\bt.png"))
        self.assertEqual((stadium.thumb, scoreboard.thumb, movie.thumb, kits.thumb), ("", "", "", ""))

    def test_default_tvlogo_keeps_its_thumb(self) -> None:
        state = build_dashboard_state(_sources(tvlogo_preview=r"C:\c\vanilla.png"), tr, TABS)
        self.assertEqual((state.cards[2].value, state.cards[2].thumb),
                         ("overlay.dash.card.default", r"C:\c\vanilla.png"))

    def test_scoreboard_card_carries_the_installed_score_bar(self) -> None:
        state = build_dashboard_state(_sources(scoreboard_preview=r"C:\c\bar.png"), tr, TABS)
        stadium, scoreboard, tvlogo, movie, kits = state.cards
        self.assertEqual((scoreboard.value, scoreboard.thumb), ("LaLiga 15-16", r"C:\c\bar.png"))
        self.assertEqual(tvlogo.thumb, "")

    def test_kits_card_shows_the_match_kits(self) -> None:
        state = build_dashboard_state(_sources(kits_preview=r"C:\k\match.png"), tr, TABS)
        self.assertEqual(state.cards[4].thumb, r"C:\k\match.png")

    def test_kits_card_without_a_match(self) -> None:
        state = build_dashboard_state(_sources(home_name="", away_name="-"), tr, ["dashboard", "movies"])
        kits = state.cards[4]
        self.assertEqual((kits.value, kits.target_tab, kits.thumb), ("overlay.dash.card.kits_none", -1, ""))

    def test_movie_card_carries_the_installed_movie_still(self) -> None:
        state = build_dashboard_state(_sources(movie_preview=r"C:\m\still.png"), tr, TABS)
        self.assertEqual(state.cards[3].thumb, r"C:\m\still.png")
        self.assertEqual(state.cards[4].thumb, "")

    def test_unknown_assignment_type_is_shown_as_is(self) -> None:
        state = build_dashboard_state(_sources(scoreboard_type="Competition 7"), tr, TABS)
        self.assertEqual((state.cards[1].badge, state.cards[1].badge_kind), ("Competition 7", inj.DASH_BADGE_NONE))

    def test_tab_missing_from_the_list_is_not_clickable(self) -> None:
        state = build_dashboard_state(_sources(), tr, ["scoreboards", "movies"])
        self.assertEqual(state.cards[0].target_tab, -1)   # no "stadiums"
        self.assertEqual(state.cards[1].target_tab, 0)


class PluginTests(unittest.TestCase):
    def test_states_and_tones(self) -> None:
        view = _plugins([
            _row("Off", enabled=False),
            _row("Loaded", loaded=True),
            _row("Failed", loaded=False),
            _row("On"),
            _row("Twice", conflict=True),
        ])
        state = build_dashboard_state(_sources(plugins=view), tr, TABS)
        got = {p.name: (p.state, p.tone) for p in state.plugins}
        self.assertEqual(got["Loaded"], ("overlay.dash.plugin.loaded", inj.DASH_TONE_OK))
        self.assertEqual(got["Failed"], ("overlay.dash.plugin.failed", inj.DASH_TONE_WARN))
        self.assertEqual(got["On"], ("overlay.dash.plugin.on", inj.DASH_TONE_NORMAL))
        self.assertEqual(got["Off"], ("overlay.dash.plugin.off", inj.DASH_TONE_MUTED))
        self.assertEqual(got["Twice"], ("overlay.dash.plugin.conflict", inj.DASH_TONE_WARN))
        self.assertEqual(state.plugins[-1].name, "Off")   # enabled ones first
        self.assertEqual(state.plugin_total, 5)
        self.assertEqual(state.plugins_note, "overlay.dash.loader.plugin_loader")
        self.assertEqual(state.plugins_empty, "")

    def test_second_loader_is_listed_first_as_a_warning(self) -> None:
        view = _plugins([_row("SERVER16_Subs", loaded=True)], second_loader=Path(r"E:\FIFA\d3d11.dll"))
        state = build_dashboard_state(_sources(plugins=view), tr, TABS)
        first = state.plugins[0]
        self.assertEqual((first.name, first.state, first.tone),
                         ("d3d11.dll", "overlay.dash.plugin.conflict", inj.DASH_TONE_WARN))
        self.assertEqual(first.info, "overlay.dash.plugin.second_loader")
        self.assertEqual(state.plugin_total, 2)

    def test_no_game_dir_and_no_plugins_messages(self) -> None:
        state = build_dashboard_state(_sources(plugins=_plugins(state="no_game_dir")), tr, TABS)
        self.assertEqual((state.plugins, state.plugins_empty), ((), "overlay.dash.plugins.no_game_dir"))
        state = build_dashboard_state(_sources(plugins=None), tr, TABS)
        self.assertEqual(state.plugins_empty, "overlay.dash.plugins.no_game_dir")
        state = build_dashboard_state(_sources(plugins=_plugins([])), tr, TABS)
        self.assertEqual(state.plugins_empty, "overlay.dash.plugins.none")


class FeedAndPadTests(unittest.TestCase):
    def test_feed_lines_keep_order_and_mark_warnings(self) -> None:
        feed = (FeedEvent("21:05", "d3d11.dll found", True), FeedEvent("21:04", "Stadium copied", False))
        state = build_dashboard_state(_sources(feed=feed), tr, TABS)
        self.assertEqual([(f.time, f.text, f.tone) for f in state.feed],
                         [("21:05", "d3d11.dll found", inj.DASH_TONE_WARN), ("21:04", "Stadium copied", inj.DASH_TONE_NORMAL)])

    def test_pad_states(self) -> None:
        pads = (
            PadInfo(True, "active", "Xbox One Controller #1", "auto", True),
            PadInfo(True, "busy", "DualShock 4", "standard", False),
            PadInfo(True, "disconnected", "", "auto", False),
            PadInfo(False, "disconnected", "", "auto", False),
        )
        state = build_dashboard_state(_sources(pads=pads), tr, TABS)
        p1, p2, p3, p4 = state.pads
        self.assertEqual((p1.slot, p1.name, p1.state, p1.tone),
                         ("P1", "Xbox One Controller #1", "overlay.dash.pad.active", inj.DASH_TONE_OK))
        self.assertEqual(p1.info, "overlay.dash.pad.hidden")
        self.assertEqual((p2.state, p2.tone, p2.info), ("overlay.dash.pad.busy", inj.DASH_TONE_WARN, "standard"))
        self.assertEqual((p3.name, p3.state, p3.tone),
                         ("overlay.dash.pad.no_device", "overlay.dash.pad.disconnected", inj.DASH_TONE_MUTED))
        self.assertEqual((p4.name, p4.state, p4.tone), ("overlay.dash.pad.off", "", inj.DASH_TONE_MUTED))

    def test_pad_notes(self) -> None:
        state = build_dashboard_state(_sources(), tr, TABS)
        self.assertEqual([(n.text, n.tone) for n in state.pad_notes],
                         [("overlay.dash.note.hidhide_on", inj.DASH_TONE_OK),
                          ("overlay.dash.note.vigem_off", inj.DASH_TONE_MUTED)])
        state = build_dashboard_state(_sources(hidhide_installed=None, vigembus_installed=None), tr, TABS)
        self.assertEqual(state.pad_notes, ())

    def test_same_sources_give_equal_states(self) -> None:
        self.assertEqual(build_dashboard_state(_sources(), tr, TABS), build_dashboard_state(_sources(), tr, TABS))


class ModulesAndSettingsTests(unittest.TestCase):
    def test_module_rows_follow_the_catalog_with_one_heading_per_group(self) -> None:
        names = dashboard_module_names()
        self.assertEqual(names[:2], ("Stadium", "EntranceCam"))
        self.assertIn("DiscordRPC", names)
        states = tuple((name, name in {"Stadium", "Ball"}) for name in names)
        state = build_dashboard_state(_sources(modules=states), tr, TABS)
        self.assertEqual(len(state.modules), len(names))
        first = state.modules[0]
        self.assertEqual((first.label, first.group, first.on), ("module.stadium", "module.category.stadium", True))
        self.assertEqual(state.modules[1].group, "")                       # same group: no heading
        tvlogo = state.modules[names.index("TvLogo")]
        self.assertEqual((tvlogo.group, tvlogo.on), ("module.category.ui", False))
        self.assertTrue(state.modules[names.index("Ball")].on)

    def test_unknown_module_name_is_shown_raw(self) -> None:
        state = build_dashboard_state(_sources(modules=(("Mystery", True),)), tr, TABS)
        self.assertEqual(state.modules[0].label, "Mystery")

    def test_settings_texts_and_open_flag(self) -> None:
        state = build_dashboard_state(_sources(open_on_dashboard=True), tr, TABS)
        self.assertEqual(state.modules_title, "overlay.dash.section.modules")
        self.assertEqual(state.settings_title, "overlay.dash.section.overlay")
        self.assertEqual(state.opt_open_label, "overlay.dash.opt.open_on_dashboard")
        self.assertEqual(state.opt_opacity_label, "overlay.dash.opt.opacity")
        self.assertTrue(state.opt_open_on)


class DashboardFeedTests(unittest.TestCase):
    def test_newest_first_and_capped(self) -> None:
        feed = DashboardFeed(maxlen=3)
        base = dt.datetime(2026, 12, 16, 21, 0)
        for minute in range(5):
            feed.add(f"Event {minute}", now=base + dt.timedelta(minutes=minute))
        self.assertEqual([(e.time, e.text) for e in feed.events()],
                         [("21:04", "Event 4"), ("21:03", "Event 3"), ("21:02", "Event 2")])

    def test_body_and_warning(self) -> None:
        feed = DashboardFeed()
        feed.add("Stadium", "copied to slot 261", warning=True, now=dt.datetime(2026, 12, 16, 9, 7))
        self.assertEqual(feed.events(), (FeedEvent("09:07", "Stadium — copied to slot 261", True),))

    def test_blank_title_is_ignored(self) -> None:
        feed = DashboardFeed()
        feed.add("  ")
        self.assertEqual(feed.events(), ())


class LocaleKeyTests(unittest.TestCase):
    """Every key the builder can ask for exists in all four locales."""

    def test_all_branches_resolve_in_every_locale(self) -> None:
        import json
        locales = Path(__file__).resolve().parent.parent / "server16_py" / "locales"
        scenarios = [
            _sources(),
            _sources(attached=False, safe_loading=None, plugins=None, hidhide_installed=False, vigembus_installed=True),
            _sources(safe_loading=SafeLoadingInfo("busy", "", 10), plugins=_plugins(state="no_game_dir")),
            _sources(safe_loading=SafeLoadingInfo("standby", "", None), plugins=_plugins([])),
            _sources(scoreboard_type="Round", tvlogo="x", tvlogo_type="Away Team",
                     pads=(PadInfo(False, "disconnected", "", "auto", False),
                           PadInfo(True, "busy", "", "auto", True),
                           PadInfo(True, "disconnected", "", "auto", False))),
            _sources(plugins=_plugins([_row("a", enabled=False), _row("b", loaded=False), _row("c"),
                                       _row("d", conflict=True)], second_loader=Path("d3d11.dll"))),
            _sources(modules=tuple((name, True) for name in dashboard_module_names())),
        ] + [_sources(plugins=_plugins([_row("a")], loader_kind=kind))
             for kind in ("plugin_loader", "other", "loaded_live", "missing")]
        for lang in ("en", "es", "pt", "zh"):
            table = json.loads((locales / f"{lang}.json").read_text(encoding="utf-8"))

            def strict(key, **kwargs):
                self.assertIn(key, table, f"{lang}: {key}")
                return table[key].format(**kwargs)

            for src in scenarios:
                build_dashboard_state(src, strict, TABS)


class ToastFunnelTests(unittest.TestCase):
    """Every toast goes into the Activity feed, even when the overlay does not show it."""

    def _app(self, show: bool):
        shown = []
        app = SimpleNamespace(
            settings=SimpleNamespace(show_stadium_loading_notification=show),
            dashboard_feed=DashboardFeed(),
            _d3d_injector=SimpleNamespace(show_toast=lambda *a: shown.append(a) or 0),
            _ensure_d3d_overlay_injected=lambda log_errors=False: True,
        )
        return app, shown

    def test_toast_is_recorded_and_shown(self) -> None:
        from server16_py.app_ui import UIMixin
        app, shown = self._app(show=True)
        self.assertEqual(UIMixin._show_toast_notification(app, "Stadium", "copied", 1, "stadium"), 0)
        self.assertEqual(len(shown), 1)
        [event] = app.dashboard_feed.events()
        self.assertEqual((event.text, event.warning), ("Stadium — copied", True))

    def test_toast_is_recorded_when_notifications_are_off(self) -> None:
        from server16_py.app_ui import UIMixin
        app, shown = self._app(show=False)
        self.assertEqual(UIMixin._show_toast_notification(app, "Scoreboard applied"), -1)
        self.assertEqual(shown, [])
        self.assertEqual(app.dashboard_feed.events()[0].text, "Scoreboard applied")

    def test_app_without_a_feed_still_shows_the_toast(self) -> None:
        from server16_py.app_ui import UIMixin
        app, shown = self._app(show=True)
        del app.dashboard_feed
        self.assertEqual(UIMixin._show_toast_notification(app, "Hi"), 0)


class _Label:
    def __init__(self, text):
        self._text = text

    def cget(self, _key):
        return self._text


class _Bridge:
    def __init__(self):
        self.snapshots = {0: {"enabled": True, "status": "active", "profile": "auto", "hide_from_fifa": True}}

    def get_slot_snapshot(self, index):
        return self.snapshots.get(index, {"enabled": False, "status": "disconnected", "profile": "auto",
                                          "hide_from_fifa": False})

    def slot_device(self, index):
        return SimpleNamespace(display_name=lambda: "Xbox One Controller #1") if index == 0 else None

    def is_vigembus_installed(self):
        return True


class _App:
    def __init__(self):
        self.plugin_calls = 0
        self.memory = SimpleNamespace(is_open=lambda: True)
        self.lastpagename = "KickOffHub"
        self._stadium_assignment_type = "Home Team"
        self._scoreboard_assignment_type = "Tournament"
        self._tvlogo_assignment_type = ""
        self._movie_assignment_type = ""
        self.safe_loading = SimpleNamespace(overlay_status=lambda: ("busy", "Loading 40%", 40))
        self.gamepad_bridge = _Bridge()
        self.hidhide = SimpleNamespace(is_hidhide_installed=lambda: False)
        self.dashboard_feed = DashboardFeed()
        self.dashboard_feed.add("Hello", now=dt.datetime(2026, 12, 16, 20, 0))
        self.module_states = {"Stadium": True, "Ball": False, "DiscordRPC": True}
        self.settings = SimpleNamespace(overlay_open_on_dashboard=True)
        self.preview_calls: list[str] = []
        self._tvlogo_installed_source = None
        self.tvlogo_calls: list[str] = []
        self._scoreboard_installed_source = None
        self.scoreboard_calls: list[str] = []
        self.Movdata = None
        self.movie_calls = 0
        self.texts = {"tour": "LaLiga", "round": "1188", "stadium": "Villamarin", "stadid": "261",
                      "scoreboard": "LaLiga 15-16", "tvlogo": "default", "movie": "default",
                      "audio_current": "-", "substitution_status": "5 / 5",
                      "home_name": "Real Betis", "away_name": "Sevilla FC"}

    def _overlay_label_text(self, key, fallback="-"):
        return self.texts.get(key, fallback)

    def _resolve_stadium_preview_path(self, name):
        self.preview_calls.append(name)
        return Path(r"C:\p") / f"{name}.png" if name != "-" else None

    def _resolve_installed_tvlogo_preview(self):
        self.tvlogo_calls.append(str(self._tvlogo_installed_source))
        return Path(r"C:\t") / (Path(self._tvlogo_installed_source).stem + ".png")

    def _resolve_installed_scoreboard_preview(self):
        self.scoreboard_calls.append(str(self._scoreboard_installed_source))
        return Path(r"C:\s") / (Path(self._scoreboard_installed_source).name + ".png")

    def _resolve_installed_movie_preview(self):
        self.movie_calls += 1
        return Path(r"C:\m") / f"still{self.movie_calls}.png"

    def _plugins_view_model(self):
        self.plugin_calls += 1
        return _plugins([_row("SERVER16_Ropes", loaded=True)])


class CollectorTests(unittest.TestCase):
    def test_collects_from_the_app(self) -> None:
        app = _App()
        src = DashboardCollector(app, clock=lambda: 0.0).collect()
        self.assertTrue(src.attached)
        self.assertEqual((src.page, src.stadium, src.stadium_id, src.stadium_type), ("KickOffHub", "Villamarin", "261", "Home Team"))
        self.assertEqual((src.home_name, src.away_name), ("Real Betis", "Sevilla FC"))
        self.assertEqual(src.substitutions, "5 / 5")
        self.assertEqual(src.safe_loading, SafeLoadingInfo("busy", "Loading 40%", 40))
        self.assertEqual(src.stadium_preview, r"C:\p\Villamarin.png")
        self.assertEqual(src.plugins.rows[0].name, "SERVER16_Ropes")
        self.assertEqual(src.feed, (FeedEvent("20:00", "Hello", False),))
        self.assertEqual(src.pads[0], PadInfo(True, "active", "Xbox One Controller #1", "auto", True))
        self.assertEqual(src.pads[1].enabled, False)
        self.assertEqual(len(src.pads), 4)
        self.assertEqual((src.hidhide_installed, src.vigembus_installed), (False, True))
        modules = dict(src.modules)
        self.assertEqual(tuple(modules), dashboard_module_names())
        self.assertEqual((modules["Stadium"], modules["Ball"], modules["DiscordRPC"], modules["Wipe"]),
                         (True, False, True, False))
        self.assertTrue(src.open_on_dashboard)

    def test_plugins_and_drivers_are_cached_for_three_seconds(self) -> None:
        app = _App()
        now = [0.0]
        collector = DashboardCollector(app, clock=lambda: now[0])
        collector.collect()
        now[0] = 2.9
        collector.collect()
        self.assertEqual(app.plugin_calls, 1)
        now[0] = 3.1
        collector.collect()
        self.assertEqual(app.plugin_calls, 2)

    def test_stadium_preview_is_resolved_once_per_stadium(self) -> None:
        app = _App()
        collector = DashboardCollector(app, clock=lambda: 0.0)
        collector.collect()
        collector.collect()
        app.texts["stadium"] = "Sanchez Pizjuan"
        self.assertEqual(collector.collect().stadium_preview, r"C:\p\Sanchez Pizjuan.png")
        self.assertEqual(app.preview_calls, ["Villamarin", "Sanchez Pizjuan"])

    def test_tvlogo_preview_follows_the_installed_file(self) -> None:
        app = _App()
        collector = DashboardCollector(app, clock=lambda: 0.0)
        self.assertEqual(collector.collect().tvlogo_preview, "")   # nothing installed yet
        app._tvlogo_installed_source = Path(r"E:\g\TVLogoGBD\BT\BTHD_1.big")
        collector.collect()
        self.assertEqual(collector.collect().tvlogo_preview, r"C:\t\BTHD_1.png")
        app._tvlogo_installed_source = Path(r"E:\g\TVLogoGBD\BT\BTHD_2.big")
        self.assertEqual(collector.collect().tvlogo_preview, r"C:\t\BTHD_2.png")
        self.assertEqual(len(app.tvlogo_calls), 2)
        app._tvlogo_installed_source = None
        self.assertEqual(collector.collect().tvlogo_preview, "")

    def test_scoreboard_preview_follows_the_installed_folder(self) -> None:
        app = _App()
        collector = DashboardCollector(app, clock=lambda: 0.0)
        self.assertEqual(collector.collect().scoreboard_preview, "")   # default / nothing installed
        app._scoreboard_installed_source = Path(r"E:\g\ScoreBoardGBD\UEFA")
        collector.collect()
        self.assertEqual(collector.collect().scoreboard_preview, r"C:\s\UEFA.png")
        self.assertEqual(app.scoreboard_calls, [r"E:\g\ScoreBoardGBD\UEFA"])
        app._scoreboard_installed_source = Path(r"E:\g\ScoreBoardGBD\SKY")
        self.assertEqual(collector.collect().scoreboard_preview, r"C:\s\SKY.png")
        app._scoreboard_installed_source = None
        self.assertEqual(collector.collect().scoreboard_preview, "")

    def test_movie_preview_follows_the_installed_file(self) -> None:
        import os
        import tempfile
        app = _App()
        collector = DashboardCollector(app, clock=lambda: 0.0)
        self.assertEqual(collector.collect().movie_preview, "")      # no Movdata
        with tempfile.TemporaryDirectory() as tmp:
            app.Movdata = Path(tmp) / "bootflowoutro.vp8"
            self.assertEqual(collector.collect().movie_preview, "")  # not installed yet
            app.Movdata.write_bytes(b"one")
            self.assertEqual(collector.collect().movie_preview, r"C:\m\still1.png")
            self.assertEqual(collector.collect().movie_preview, r"C:\m\still1.png")
            self.assertEqual(app.movie_calls, 1)                    # same size + mtime: cached
            app.Movdata.write_bytes(b"other movie")                 # a new copy over the same path
            os.utime(app.Movdata, ns=(10**18, 10**18))
            self.assertEqual(collector.collect().movie_preview, r"C:\m\still2.png")

    def test_failing_tvlogo_preview_gives_no_thumb(self) -> None:
        app = _App()
        app._tvlogo_installed_source = Path(r"E:\x.big")

        def boom():
            raise RuntimeError("no")

        app._resolve_installed_tvlogo_preview = boom
        src = DashboardCollector(app, clock=lambda: 0.0).collect()
        self.assertEqual((src.tvlogo_preview, src.stadium), ("", "Villamarin"))

    def test_a_failing_source_does_not_break_the_rest(self) -> None:
        app = _App()

        def boom():
            raise RuntimeError("no")

        app._plugins_view_model = boom
        app.safe_loading = SimpleNamespace(overlay_status=boom)
        app.gamepad_bridge = None
        app.hidhide = None
        src = DashboardCollector(app, clock=lambda: 0.0).collect()
        self.assertIsNone(src.plugins)
        self.assertIsNone(src.safe_loading)
        self.assertEqual(src.pads, ())
        self.assertEqual((src.hidhide_installed, src.vigembus_installed), (None, None))
        self.assertEqual(src.stadium, "Villamarin")

    def test_not_attached_without_an_open_memory(self) -> None:
        app = _App()
        app.memory = None
        self.assertFalse(DashboardCollector(app, clock=lambda: 0.0).collect().attached)


if __name__ == "__main__":
    unittest.main()
