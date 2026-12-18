from __future__ import annotations

import ctypes
import unittest

from server16_py import d3d_injector
from server16_py.d3d_injector import (
    D3DOverlayInjector,
    DashboardState,
    DashCard,
    DashModule,
    DashFeedLine,
    DashNote,
    DashPad,
    DashPlugin,
    DashStatusRow,
)

# OverlayShared size before the dashboard block was appended (2026-12-16).
_SIZE_BEFORE_DASHBOARD = 433788


def _injector() -> D3DOverlayInjector:
    inj = D3DOverlayInjector.__new__(D3DOverlayInjector)
    inj._ready = True
    inj._shared = d3d_injector._OverlayShared()
    return inj


def _state(**overrides) -> DashboardState:
    values = dict(
        attached=True,
        section_titles=("Match", "State", "Active assets", "Plugins in use", "Activity", "Gamepads"),
        header_status="FIFA 16 connected",
        header_status_tone=d3d_injector.DASH_TONE_OK,
        header_detail="v1.9.0",
        match_title="LaLiga",
        home_name="Real Betis",
        away_name="Sevilla FC",
        footer_left="Round 1188",
        footer_right="",
        status=(
            DashStatusRow("Page", "KickOffHub"),
            DashStatusRow("Safe Loading", "Copying 64%", d3d_injector.DASH_TONE_WARN, 6400),
        ),
        cards=(
            DashCard("Stadium", "Team", "Benito Villamarin", "", "stadium", d3d_injector.DASH_BADGE_TEAM, 2),
            DashCard("Scoreboard", "Tournament", "LaLiga", "", "scoreboard", d3d_injector.DASH_BADGE_TOURNAMENT, 1),
        ),
        stadium_preview_path=r"C:\previews\betis.png",
        plugins_note="winmm.dll loader",
        plugins=(DashPlugin("SERVER16_Ropes", "has ini", "Loaded", d3d_injector.DASH_TONE_OK),),
        plugin_total=1,
        plugins_empty="",
        feed=(DashFeedLine("21:04", "Stadium copied", 0),),
        pad_notes=(DashNote("HidHide", d3d_injector.DASH_TONE_OK), DashNote("ViGEmBus", d3d_injector.DASH_TONE_OK)),
        pads=(DashPad("P1", "Xbox One Controller", "Auto", "Active", d3d_injector.DASH_TONE_OK),),
    )
    values.update(overrides)
    return DashboardState(**values)


class LayoutTests(unittest.TestCase):
    def test_block_is_appended_without_moving_earlier_fields(self) -> None:
        shared = d3d_injector._OverlayShared
        self.assertEqual(shared.stadium_browser.offset, 417660)
        self.assertEqual(shared.dashboard.offset, _SIZE_BEFORE_DASHBOARD)
        self.assertEqual(ctypes.sizeof(shared), 471408)

    def test_row_structs_match_the_cpp_sizes(self) -> None:
        self.assertEqual(ctypes.sizeof(d3d_injector._DashStatusRowShared), 200)
        self.assertEqual(ctypes.sizeof(d3d_injector._DashCardShared), 584)
        self.assertEqual(ctypes.sizeof(d3d_injector._DashPluginShared), 324)
        self.assertEqual(ctypes.sizeof(d3d_injector._DashFeedLineShared), 276)
        self.assertEqual(ctypes.sizeof(d3d_injector._DashPadShared), 404)
        self.assertEqual(ctypes.sizeof(d3d_injector._DashNoteShared), 68)
        self.assertEqual(ctypes.sizeof(d3d_injector._DashModuleShared), 132)

    def test_block_layout_matches_the_design(self) -> None:
        block = d3d_injector._DashboardShared
        self.assertEqual(ctypes.sizeof(block), 37620)
        expected = {
            "seq": 0, "active": 4, "section_titles": 8, "header_status": 392, "header_status_tone": 520,
            "header_detail": 524, "match_title": 652, "home_name": 908, "away_name": 972,
            "match_footer_left": 1036, "match_footer_right": 1164, "status_count": 1292, "status": 1296,
            "card_count": 2496, "cards": 2500, "stadium_preview_path": 6588,
            "plugins_note": 7612, "plugin_count": 7740, "plugin_total": 7744, "plugins": 7748,
            "plugins_empty": 18116, "feed_count": 18372, "feed": 18376, "pad_notes": 25000, "pads": 25136,
            "focus": 26752,
            # appended 2026-12-17 (Modules panel, Overlay settings strip)
            "modules_title": 26756, "settings_title": 26820, "opt_open_label": 26884,
            "opt_opacity_label": 27012, "opt_open_on": 27140, "module_count": 27144,
            "modules": 27148, "panel_opacity": 30316,
            # appended 2026-12-17 (per-card thumbnails: the TV logo card)
            "card_thumbs": 30320,
            # appended 2026-12-18 ("Pause movie preview" settings row)
            "opt_pause_label": 37488, "opt_pause_on": 37616,
        }
        for name, offset in expected.items():
            self.assertEqual(getattr(block, name).offset, offset, name)


class SetterTests(unittest.TestCase):
    def test_state_is_written_with_an_even_seq_and_active_set(self) -> None:
        inj = _injector()
        inj.set_dashboard(_state())
        block = inj._shared.dashboard
        self.assertEqual(block.seq, 2)
        self.assertEqual(block.active, 1)
        self.assertEqual(block.section_titles[5].value, "Gamepads")
        self.assertEqual(block.header_status, "FIFA 16 connected")
        self.assertEqual(block.header_status_tone, d3d_injector.DASH_TONE_OK)
        self.assertEqual((block.home_name, block.away_name), ("Real Betis", "Sevilla FC"))
        self.assertEqual(block.status_count, 2)
        self.assertEqual(block.status[1].value, "Copying 64%")
        self.assertEqual(block.status[1].progress_x100, 6400)
        self.assertEqual(block.status[0].progress_x100, -1)
        self.assertEqual(block.card_count, 2)
        self.assertEqual(block.cards[0].value, "Benito Villamarin")
        self.assertEqual(block.cards[0].badge_kind, d3d_injector.DASH_BADGE_TEAM)
        self.assertEqual(block.cards[1].target_tab, 1)
        self.assertEqual(block.stadium_preview_path, r"C:\previews\betis.png")
        self.assertEqual((block.plugin_count, block.plugin_total), (1, 1))
        self.assertEqual(block.plugins[0].state, "Loaded")
        self.assertEqual(block.feed_count, 1)
        self.assertEqual(block.feed[0].time, "21:04")
        self.assertEqual(block.pad_notes[1].text, "ViGEmBus")
        self.assertEqual(block.pads[0].name, "Xbox One Controller")

    def test_unchanged_state_is_not_rewritten(self) -> None:
        inj = _injector()
        inj.set_dashboard(_state())
        inj.set_dashboard(_state())
        self.assertEqual(inj._shared.dashboard.seq, 2)

    def test_changed_state_advances_seq_by_two(self) -> None:
        inj = _injector()
        inj.set_dashboard(_state())
        inj.set_dashboard(_state(home_name="Real Madrid"))
        self.assertEqual(inj._shared.dashboard.seq, 4)
        self.assertEqual(inj._shared.dashboard.home_name, "Real Madrid")

    def test_seq_is_odd_while_fields_are_written(self) -> None:
        inj = _injector()
        seen: list[int] = []
        real_fit = d3d_injector._dash_text

        def spy(value, limit):
            seen.append(inj._shared.dashboard.seq)
            return real_fit(value, limit)

        d3d_injector._dash_text = spy
        try:
            inj.set_dashboard(_state())
        finally:
            d3d_injector._dash_text = real_fit
        self.assertTrue(seen)
        self.assertTrue(all(seq % 2 == 1 for seq in seen))

    def test_shorter_lists_clear_stale_rows(self) -> None:
        inj = _injector()
        inj.set_dashboard(_state())
        inj.set_dashboard(_state(status=(DashStatusRow("Page", "InGame"),), cards=(), plugins=(), feed=(), pads=()))
        block = inj._shared.dashboard
        self.assertEqual(block.status_count, 1)
        self.assertEqual(block.status[1].value, "")
        self.assertEqual(block.status[1].progress_x100, -1)
        self.assertEqual(block.card_count, 0)
        self.assertEqual(block.cards[0].value, "")
        self.assertEqual(block.cards[0].target_tab, -1)
        self.assertEqual(block.plugin_count, 0)
        self.assertEqual(block.plugins[0].name, "")
        self.assertEqual(block.feed_count, 0)
        self.assertEqual(block.pads[0].name, "")

    def test_lists_longer_than_the_block_are_cut(self) -> None:
        inj = _injector()
        total = d3d_injector._DASH_PLUGINS + 5
        plugins = tuple(DashPlugin(f"P{i}", "", "", 0) for i in range(total))
        inj.set_dashboard(_state(plugins=plugins, plugin_total=total))
        block = inj._shared.dashboard
        self.assertEqual(block.plugin_count, d3d_injector._DASH_PLUGINS)
        self.assertEqual(block.plugin_total, total)
        self.assertEqual(block.plugins[d3d_injector._DASH_PLUGINS - 1].name, f"P{d3d_injector._DASH_PLUGINS - 1}")

    def test_long_text_ends_with_an_ellipsis(self) -> None:
        inj = _injector()
        inj.set_dashboard(_state(home_name="X" * 100))
        name = inj._shared.dashboard.home_name
        self.assertEqual(len(name), d3d_injector._DASH_LABEL - 1)
        self.assertTrue(name.endswith("…"))

    def test_too_long_path_is_dropped_not_cut(self) -> None:
        inj = _injector()
        inj.set_dashboard(_state(stadium_preview_path="C:\\" + "a" * 600 + ".png"))
        self.assertEqual(inj._shared.dashboard.stadium_preview_path, "")

    def test_none_clears_active_with_a_new_even_seq(self) -> None:
        inj = _injector()
        inj.set_dashboard(_state())
        inj.set_dashboard(None)
        block = inj._shared.dashboard
        self.assertEqual(block.active, 0)
        self.assertEqual(block.seq, 4)
        inj.set_dashboard(None)
        self.assertEqual(block.seq, 4)

    def test_not_ready_writes_nothing(self) -> None:
        inj = _injector()
        inj._ready = False
        inj.set_dashboard(_state())
        self.assertEqual(inj._shared.dashboard.seq, 0)



class CardThumbTests(unittest.TestCase):
    def test_card_thumb_is_written_per_card(self) -> None:
        inj = _injector()
        cards = (
            DashCard("Stadium", "", "Benito Villamarin"),
            DashCard("TV logo", "", "BT SPORTS", thumb=r"C:\runtime\tvlogo_previews\bt.png"),
        )
        inj.set_dashboard(_state(cards=cards))
        block = inj._shared.dashboard
        self.assertEqual(block.card_thumbs[0].value, "")
        self.assertEqual(block.card_thumbs[1].value, r"C:\runtime\tvlogo_previews\bt.png")

    def test_card_thumb_is_cleared_with_the_card(self) -> None:
        inj = _injector()
        inj.set_dashboard(_state(cards=(DashCard("TV logo", "", "BT", thumb=r"C:\a.png"),)))
        inj.set_dashboard(_state(cards=()))
        self.assertEqual(inj._shared.dashboard.card_thumbs[0].value, "")

    def test_too_long_thumb_path_is_dropped(self) -> None:
        inj = _injector()
        inj.set_dashboard(_state(cards=(DashCard("TV logo", "", "BT", thumb="C:\\" + "a" * 600 + ".png"),)))
        self.assertEqual(inj._shared.dashboard.card_thumbs[0].value, "")


class FocusTests(unittest.TestCase):
    def test_focus_is_written_outside_the_seqlock(self) -> None:
        inj = _injector()
        inj.set_dashboard(_state())
        inj.set_dashboard_focus(1003)
        block = inj._shared.dashboard
        self.assertEqual(block.focus, 1003)
        self.assertEqual(block.seq, 2)   # moving the highlight never bumps the content seq

    def test_content_rewrite_keeps_the_focus(self) -> None:
        inj = _injector()
        inj.set_dashboard_focus(2)
        inj.set_dashboard(_state(header_status="other"))
        self.assertEqual(inj._shared.dashboard.focus, 2)

    def test_not_ready_writes_nothing(self) -> None:
        inj = _injector()
        inj._ready = False
        inj.set_dashboard_focus(5)
        self.assertEqual(inj._shared.dashboard.focus, 0)


class ModulesAndSettingsTests(unittest.TestCase):
    def test_modules_and_settings_are_written(self) -> None:
        inj = _injector()
        inj.set_dashboard(_state(
            modules_title="Modules", settings_title="Overlay",
            opt_open_label="Always open on Dashboard", opt_open_on=True,
            opt_opacity_label="Panel opacity",
            modules=(DashModule("Stadium", "Stadium", True), DashModule("Ball", "", False)),
        ))
        block = inj._shared.dashboard
        self.assertEqual(block.modules_title, "Modules")
        self.assertEqual(block.settings_title, "Overlay")
        self.assertEqual(block.opt_open_label, "Always open on Dashboard")
        self.assertEqual(block.opt_open_on, 1)
        self.assertEqual(block.opt_opacity_label, "Panel opacity")
        self.assertEqual(block.module_count, 2)
        self.assertEqual((block.modules[0].label, block.modules[0].group, block.modules[0].on), ("Stadium", "Stadium", 1))
        self.assertEqual((block.modules[1].label, block.modules[1].group, block.modules[1].on), ("Ball", "", 0))

    def test_a_shorter_module_list_clears_the_old_rows(self) -> None:
        inj = _injector()
        inj.set_dashboard(_state(modules=(DashModule("A", "", True), DashModule("B", "", True))))
        inj.set_dashboard(_state(modules=(DashModule("A", "", False),)))
        block = inj._shared.dashboard
        self.assertEqual(block.module_count, 1)
        self.assertEqual((block.modules[1].label, block.modules[1].on), ("", 0))

    def test_module_list_is_cut_to_the_block(self) -> None:
        inj = _injector()
        mods = tuple(DashModule(f"m{i}", "", True) for i in range(d3d_injector._DASH_MODULES + 3))
        inj.set_dashboard(_state(modules=mods))
        self.assertEqual(inj._shared.dashboard.module_count, d3d_injector._DASH_MODULES)


class PanelOpacityTests(unittest.TestCase):
    def test_opacity_is_written_outside_the_seqlock_and_clamped(self) -> None:
        inj = _injector()
        inj.set_dashboard(_state())
        inj.set_panel_opacity(70)
        block = inj._shared.dashboard
        self.assertEqual(block.panel_opacity, 70)
        self.assertEqual(block.seq, 2)
        inj.set_panel_opacity(5)
        self.assertEqual(block.panel_opacity, d3d_injector.PANEL_OPACITY_MIN)
        inj.set_panel_opacity(300)
        self.assertEqual(block.panel_opacity, 100)

    def test_not_ready_writes_nothing(self) -> None:
        inj = _injector()
        inj._ready = False
        inj.set_panel_opacity(70)
        self.assertEqual(inj._shared.dashboard.panel_opacity, 0)


if __name__ == "__main__":
    unittest.main()
