from __future__ import annotations

import ctypes
import unittest

from server16_py import d3d_injector
from server16_py.d3d_injector import D3DOverlayInjector, StadiumBrowserState
from server16_py.stadium_keyboard import KEYS

# OverlayShared size before the stadium browser block was appended (2026-12-08).
_SIZE_BEFORE_BROWSER = 417660


def _injector() -> D3DOverlayInjector:
    inj = D3DOverlayInjector.__new__(D3DOverlayInjector)
    inj._ready = True
    inj._shared = d3d_injector._OverlayShared()
    return inj


def _state(**overrides) -> StadiumBrowserState:
    values = dict(
        search_text="bombon", placeholder="Search", count_text="3 of 677 stadiums", search_focused=True,
        chips=[("All 677", ""), ("Argentina 20", r"C:\flags\ar.png")], selected_slot=1,
        can_left=False, can_right=True, keyboard_visible=True, keyboard_focus=12,
        key_labels=list(KEYS), strip_hints=("PgUp", "PgDn"),
        reset_hints=("Hold: reset filters", "Reset filters", "Del"), flag_dir=r"C:\res\rmlui\flags",
    )
    values.update(overrides)
    return StadiumBrowserState(**values)


class LayoutTests(unittest.TestCase):
    def test_block_is_appended_without_moving_earlier_fields(self) -> None:
        shared = d3d_injector._OverlayShared
        self.assertEqual(shared.kit_editor.offset, 402564)
        self.assertEqual(shared.kit_carousel_crest.offset, 416636)
        self.assertEqual(shared.stadium_browser.offset, _SIZE_BEFORE_BROWSER)
        # The dashboard block (2026-12-16) follows the browser block directly.
        self.assertEqual(shared.dashboard.offset, _SIZE_BEFORE_BROWSER + ctypes.sizeof(d3d_injector._StadiumBrowserShared))

    def test_block_layout_matches_the_cpp_struct(self) -> None:
        block = d3d_injector._StadiumBrowserShared
        # Field order and sizes as in cgfs16_overlay.cpp's StadiumBrowserShared.
        self.assertEqual(block.active.offset, 0)
        self.assertEqual(block.search_text.offset, 4)
        self.assertEqual(block.search_placeholder.offset, 4 + 96 * 2)
        self.assertEqual(block.count_text.offset, 4 + 96 * 2 + 64 * 2)
        self.assertEqual(block.strip_hint_left.offset, 10784)    # appended after key_labels
        self.assertEqual(block.reset_hint_gamepad.offset, 10848)  # appended after strip_hint_right
        self.assertEqual(block.row_flag.offset, 11008)            # appended after reset_key
        self.assertEqual(block.flag_dir.offset, 11008 + 256 * 8 * 2)
        self.assertEqual(
            ctypes.sizeof(block),
            4 + (96 + 64 + 64) * 2 + 5 * 4 + 8 * 48 * 2 + 8 * 512 * 2 + 2 * 4 + 42 * 16 * 2 + 2 * 16 * 2 + (32 + 32 + 16) * 2 + 256 * 8 * 2 + 512 * 2,
        )
        self.assertEqual(d3d_injector._MAX_COUNTRY_CHIPS, 8)
        self.assertEqual(d3d_injector._OSK_KEYS, len(KEYS))


class SetterTests(unittest.TestCase):
    def test_state_is_written_and_active_set(self) -> None:
        inj = _injector()
        inj.set_stadium_browser(_state())
        block = inj._shared.stadium_browser
        self.assertEqual(block.active, 1)
        self.assertEqual(block.search_text, "bombon")
        self.assertEqual(block.count_text, "3 of 677 stadiums")
        self.assertEqual(block.search_focused, 1)
        self.assertEqual(block.chip_count, 2)
        self.assertEqual(block.chip_label[1].value, "Argentina 20")
        self.assertEqual(block.chip_flag[1].value, r"C:\flags\ar.png")
        self.assertEqual(block.chip_selected_slot, 1)
        self.assertEqual((block.strip_can_left, block.strip_can_right), (0, 1))
        self.assertEqual((block.keyboard_visible, block.keyboard_focus_key), (1, 12))
        self.assertEqual(block.key_labels[41].value, "DONE")
        self.assertEqual((block.strip_hint_left, block.strip_hint_right), ("PgUp", "PgDn"))
        self.assertEqual((block.reset_hint_gamepad, block.reset_hint_keyboard, block.reset_key),
                         ("Hold: reset filters", "Reset filters", "Del"))
        self.assertEqual(block.flag_dir, r"C:\res\rmlui\flags")

    def test_long_values_are_truncated_and_extra_chips_dropped(self) -> None:
        inj = _injector()
        chips = [(f"Country {i} " + "x" * 80, "") for i in range(12)]
        inj.set_stadium_browser(_state(search_text="s" * 200, chips=chips))
        block = inj._shared.stadium_browser
        self.assertEqual(len(block.search_text), 95)
        self.assertEqual(block.chip_count, 8)
        self.assertEqual(len(block.chip_label[0].value), 47)

    def test_fewer_chips_clear_the_old_ones(self) -> None:
        inj = _injector()
        inj.set_stadium_browser(_state())
        inj.set_stadium_browser(_state(chips=[("All 1", "")], selected_slot=0))
        block = inj._shared.stadium_browser
        self.assertEqual(block.chip_count, 1)
        self.assertEqual(block.chip_label[1].value, "")
        self.assertEqual(block.chip_flag[1].value, "")

    def test_row_flags_follow_the_menu_window(self) -> None:
        inj = _injector()
        inj.set_menu_content(["a", "b", "c"], row_flags=["ar", "", "gb-eng"])
        block = inj._shared.stadium_browser
        self.assertEqual([block.row_flag[i].value for i in range(4)], ["ar", "", "gb-eng", ""])
        inj.set_menu_content(["a", "b"])                  # another tab / a country chosen
        self.assertEqual([block.row_flag[i].value for i in range(3)], ["", "", ""])

    def test_none_hides_the_block(self) -> None:
        inj = _injector()
        inj.set_stadium_browser(_state())
        inj.set_stadium_browser(None)
        self.assertEqual(inj._shared.stadium_browser.active, 0)

    def test_not_ready_does_nothing(self) -> None:
        inj = _injector()
        inj._ready = False
        inj.set_stadium_browser(_state())
        self.assertEqual(inj._shared.stadium_browser.active, 0)


if __name__ == "__main__":
    unittest.main()
