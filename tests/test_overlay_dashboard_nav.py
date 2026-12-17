"""F12 Dashboard 2D focus model (overlay_dashboard_nav.DashboardNav).

Layout it mirrors (menu.rml #dash-tab):
    modules list | cards: row 0 = card 0 (wide)   | plugins list
       ...       |        row 1 = card 1 | card 2 | ...
                 |        row 2 = card 3 | card 4 | activity list
                 | settings: row 0 open-on-dash   | ...
                 |           row 1 opacity        |
"""
from __future__ import annotations

import unittest

from server16_py.overlay_dashboard_nav import CARDS, FEED, MODULES, PLUGINS, SETTINGS, DashboardNav


def nav(cards=5, plugins=12, feed=6, settings=0, modules=0) -> DashboardNav:
    n = DashboardNav()
    n.set_counts(cards, plugins, feed, settings, modules)
    return n


class CardGridTests(unittest.TestCase):
    def test_starts_on_the_stadium_card(self) -> None:
        self.assertEqual(nav().focus, (CARDS, 0))
        self.assertEqual(nav().focus_code, 0)

    def test_down_and_up_walk_the_card_rows(self) -> None:
        n = nav()
        n.move(0, 1)
        self.assertEqual(n.focus, (CARDS, 1))
        n.move(0, 1)
        self.assertEqual(n.focus, (CARDS, 3))
        n.move(0, 1)   # no row 3 with 5 cards
        self.assertEqual(n.focus, (CARDS, 3))
        n.move(0, -1)
        n.move(0, -1)
        self.assertEqual(n.focus, (CARDS, 0))

    def test_left_and_right_inside_a_row(self) -> None:
        n = nav()
        n.move(0, 1)
        n.move(1, 0)
        self.assertEqual(n.focus, (CARDS, 2))
        n.move(-1, 0)
        self.assertEqual(n.focus, (CARDS, 1))

    def test_column_is_kept_through_the_wide_card(self) -> None:
        n = nav()
        n.focus_on(CARDS, 2)
        n.move(0, -1)
        self.assertEqual(n.focus, (CARDS, 0))
        n.move(0, 1)
        self.assertEqual(n.focus, (CARDS, 2))

    def test_missing_right_card_falls_back_to_the_left_one(self) -> None:
        n = nav(cards=4)               # row 2 = card 3 only
        n.focus_on(CARDS, 2)
        n.move(0, 1)
        self.assertEqual(n.focus, (CARDS, 3))

    def test_left_of_the_grid_falls_off(self) -> None:
        n = nav()
        n.move(0, 1)
        self.assertEqual(n.move(-1, 0), -1)
        self.assertEqual(n.focus, (CARDS, 1))
        n.focus_on(CARDS, 0)
        self.assertEqual(n.move(-1, 0), -1)


class ColumnHopTests(unittest.TestCase):
    def test_right_of_the_grid_enters_the_plugins_list(self) -> None:
        n = nav()
        self.assertEqual(n.move(1, 0), 0)
        self.assertEqual(n.focus, (PLUGINS, 0))
        n.focus_on(CARDS, 2)
        n.move(1, 0)
        self.assertEqual(n.focus, (PLUGINS, 0))

    def test_left_from_a_list_returns_to_the_last_card(self) -> None:
        n = nav()
        n.focus_on(CARDS, 4)
        n.move(1, 0)
        n.move(0, 3)
        n.move(-1, 0)
        self.assertEqual(n.focus, (CARDS, 4))

    def test_right_of_the_lists_falls_off(self) -> None:
        n = nav()
        n.focus_on(PLUGINS, 3)
        self.assertEqual(n.move(1, 0), 1)
        n.focus_on(FEED, 0)
        self.assertEqual(n.move(1, 0), 1)

    def test_plugins_list_runs_into_the_activity_list(self) -> None:
        n = nav(plugins=3, feed=4)
        n.focus_on(PLUGINS, 2)
        n.move(0, 1)
        self.assertEqual(n.focus, (FEED, 0))
        n.move(0, -1)
        self.assertEqual(n.focus, (PLUGINS, 2))

    def test_list_ends_stop(self) -> None:
        n = nav(plugins=3, feed=4)
        n.focus_on(PLUGINS, 0)
        n.move(0, -1)
        self.assertEqual(n.focus, (PLUGINS, 0))
        n.focus_on(FEED, 3)
        n.move(0, 1)
        self.assertEqual(n.focus, (FEED, 3))

    def test_empty_plugins_go_straight_to_activity(self) -> None:
        n = nav(plugins=0, feed=2)
        n.move(1, 0)
        self.assertEqual(n.focus, (FEED, 0))
        n.move(0, -1)
        self.assertEqual(n.focus, (FEED, 0))

    def test_no_lists_right_falls_off(self) -> None:
        n = nav(plugins=0, feed=0)
        self.assertEqual(n.move(1, 0), 1)
        self.assertEqual(n.focus, (CARDS, 0))


class ScrollTests(unittest.TestCase):
    def test_scroll_pages_inside_a_list_only(self) -> None:
        n = nav(plugins=12, feed=6)
        n.focus_on(PLUGINS, 0)
        n.scroll(5)
        self.assertEqual(n.focus, (PLUGINS, 5))
        n.scroll(50)
        self.assertEqual(n.focus, (PLUGINS, 11))
        n.scroll(-50)
        self.assertEqual(n.focus, (PLUGINS, 0))

    def test_scroll_on_cards_moves_one_row(self) -> None:
        n = nav()
        n.scroll(3)
        self.assertEqual(n.focus, (CARDS, 1))
        n.scroll(-2)
        self.assertEqual(n.focus, (CARDS, 0))

    def test_home_and_end(self) -> None:
        n = nav(feed=6)
        n.focus_on(FEED, 2)
        n.to_end()
        self.assertEqual(n.focus, (FEED, 5))
        n.to_start()
        self.assertEqual(n.focus, (FEED, 0))


class CountTests(unittest.TestCase):
    def test_shrinking_list_clamps_the_focus(self) -> None:
        n = nav(plugins=12)
        n.focus_on(PLUGINS, 11)
        n.set_counts(5, 4, 6)
        self.assertEqual(n.focus, (PLUGINS, 3))

    def test_emptied_zone_moves_the_focus_to_one_with_rows(self) -> None:
        n = nav(feed=3)
        n.focus_on(FEED, 2)
        n.set_counts(5, 4, 0)
        self.assertEqual(n.focus, (CARDS, 0))

    def test_nothing_to_focus(self) -> None:
        n = nav(cards=0, plugins=0, feed=0)
        self.assertEqual(n.focus_code, -1)
        self.assertEqual(n.move(0, 1), 0)

    def test_focus_code_encodes_zone_and_row(self) -> None:
        n = nav()
        n.focus_on(PLUGINS, 7)
        self.assertEqual(n.focus_code, 1007)
        n.focus_on(FEED, 4)
        self.assertEqual(n.focus_code, 2004)

    def test_focus_on_ignores_rows_that_do_not_exist(self) -> None:
        n = nav(plugins=3)
        n.focus_on(PLUGINS, 9)
        self.assertEqual(n.focus, (CARDS, 0))
        n.focus_on(7, 0)
        self.assertEqual(n.focus, (CARDS, 0))

    def test_selected_card(self) -> None:
        n = nav()
        self.assertEqual(n.card, 0)
        n.focus_on(PLUGINS, 1)
        self.assertIsNone(n.card)


class SettingsAndModulesTests(unittest.TestCase):
    def full(self) -> DashboardNav:
        return nav(cards=5, plugins=4, feed=3, settings=2, modules=20)

    def test_down_past_the_last_card_row_enters_settings(self) -> None:
        n = self.full()
        n.focus_on(CARDS, 4)
        n.move(0, 1)
        self.assertEqual(n.focus, (SETTINGS, 0))
        n.move(0, 1)
        self.assertEqual(n.focus, (SETTINGS, 1))
        n.move(0, 1)
        self.assertEqual(n.focus, (SETTINGS, 1))

    def test_up_from_settings_returns_to_the_card_column(self) -> None:
        n = self.full()
        n.focus_on(CARDS, 4)
        n.move(0, 1)
        n.move(0, -1)
        self.assertEqual(n.focus, (CARDS, 4))

    def test_left_of_the_cards_enters_modules_and_back(self) -> None:
        n = self.full()
        n.focus_on(CARDS, 3)
        self.assertEqual(n.move(-1, 0), 0)
        self.assertEqual(n.focus, (MODULES, 0))
        n.scroll(5)
        n.move(1, 0)
        self.assertEqual(n.focus, (CARDS, 3))
        n.move(-1, 0)
        self.assertEqual(n.focus, (MODULES, 5))   # the list remembers its row

    def test_modules_left_edge_falls_off(self) -> None:
        n = self.full()
        n.focus_on(MODULES, 2)
        self.assertEqual(n.move(-1, 0), -1)
        self.assertEqual(n.focus, (MODULES, 2))

    def test_settings_sideways(self) -> None:
        n = self.full()
        n.focus_on(SETTINGS, 0)
        n.move(1, 0)
        self.assertEqual(n.focus, (PLUGINS, 0))
        n.move(-1, 0)
        self.assertEqual(n.focus, (SETTINGS, 0))   # lists return to the centre zone they came from
        n.move(-1, 0)
        self.assertEqual(n.focus, (MODULES, 0))
        n.move(1, 0)
        self.assertEqual(n.focus, (SETTINGS, 0))

    def test_modules_scroll_like_a_list(self) -> None:
        n = self.full()
        n.focus_on(MODULES, 0)
        n.scroll(50)
        self.assertEqual(n.focus, (MODULES, 19))
        n.to_start()
        self.assertEqual(n.focus, (MODULES, 0))

    def test_focus_codes_of_the_new_zones(self) -> None:
        n = self.full()
        n.focus_on(SETTINGS, 1)
        self.assertEqual(n.focus_code, 3001)
        n.focus_on(MODULES, 12)
        self.assertEqual(n.focus_code, 4012)

    def test_without_cards_the_centre_is_settings(self) -> None:
        n = nav(cards=0, plugins=0, feed=0, settings=2, modules=3)
        self.assertEqual(n.focus, (SETTINGS, 0))
        n.move(0, -1)
        self.assertEqual(n.focus, (SETTINGS, 0))


if __name__ == "__main__":
    unittest.main()
