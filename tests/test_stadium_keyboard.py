from __future__ import annotations

import unittest

from server16_py.stadium_keyboard import KEYS, ROWS, apply_key, char_for_vk, move


class LayoutTests(unittest.TestCase):
    def test_key_order(self) -> None:
        self.assertEqual(len(KEYS), 42)
        self.assertEqual("".join(KEYS[0:10]), "1234567890")
        self.assertEqual("".join(KEYS[10:20]), "qwertyuiop")
        self.assertEqual("".join(KEYS[20:30]), "asdfghjkl-")
        self.assertEqual("".join(KEYS[30:38]), "zxcvbnm'")
        self.assertEqual(KEYS[38:42], ("SPACE", "BACK", "CLEAR", "DONE"))

    def test_rows_cover_every_key_once(self) -> None:
        flat = [key for row in ROWS for key in row]
        self.assertEqual(flat, list(range(42)))


class MoveTests(unittest.TestCase):
    def test_down_and_up_pick_the_nearest_key(self) -> None:
        self.assertEqual(move(0, "down"), 10)
        self.assertEqual(move(20, "up"), 10)   # x 0.5: tie between q (0) and w (1) -> lower id
        self.assertEqual(move(41, "up"), 37)   # DONE x 8.5 -> ' at x 8.0
        self.assertEqual(move(30, "down"), 38)  # z x 1.0 -> SPACE at 2.0

    def test_left_right_wrap_within_the_row(self) -> None:
        self.assertEqual(move(9, "right"), 0)
        self.assertEqual(move(0, "left"), 9)
        self.assertEqual(move(41, "right"), 38)

    def test_edges_stay_put(self) -> None:
        self.assertEqual(move(0, "up"), 0)
        self.assertEqual(move(41, "down"), 41)

    def test_out_of_range_focus_is_clamped(self) -> None:
        self.assertEqual(move(99, "left"), move(41, "left"))


class ApplyKeyTests(unittest.TestCase):
    def test_keys(self) -> None:
        self.assertEqual(apply_key("ab", "c"), ("abc", False))
        self.assertEqual(apply_key("ab", "SPACE"), ("ab ", False))
        self.assertEqual(apply_key("ab", "BACK"), ("a", False))
        self.assertEqual(apply_key("", "BACK"), ("", False))
        self.assertEqual(apply_key("ab", "CLEAR"), ("", False))
        self.assertEqual(apply_key("x", "DONE"), ("x", True))

    def test_length_cap(self) -> None:
        self.assertEqual(apply_key("a" * 40, "b"), ("a" * 40, False))
        self.assertEqual(apply_key("a" * 40, "SPACE"), ("a" * 40, False))


class VkTests(unittest.TestCase):
    def test_char_for_vk(self) -> None:
        self.assertEqual(char_for_vk(0x41), "a")
        self.assertEqual(char_for_vk(0x5A), "z")
        self.assertEqual(char_for_vk(0x30), "0")
        self.assertEqual(char_for_vk(0x20), " ")
        self.assertEqual(char_for_vk(0xBD), "-")
        self.assertEqual(char_for_vk(0xDE), "'")
        self.assertIsNone(char_for_vk(0x70))   # F1
        self.assertIsNone(char_for_vk(0x08))   # Backspace is handled as a key, not a char


if __name__ == "__main__":
    unittest.main()
