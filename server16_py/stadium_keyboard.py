"""On-screen keyboard for the F12 Stadiums search (gamepad typing).

Key ids are the index into KEYS; menu.rml has one element per id (key0 ..
key41) and the overlay's shared memory carries the focused id. The search is
accent-insensitive, so plain lowercase letters, digits, "-" and "'" are all
it needs.
"""
from __future__ import annotations

SPACE, BACK, CLEAR, DONE = "SPACE", "BACK", "CLEAR", "DONE"
MAX_QUERY_LEN = 40

KEYS: tuple[str, ...] = (
    *"1234567890",
    *"qwertyuiop",
    *"asdfghjkl-",
    *"zxcvbnm'",
    SPACE, BACK, CLEAR, DONE,
)

ROWS: tuple[tuple[int, ...], ...] = (
    tuple(range(0, 10)),
    tuple(range(10, 20)),
    tuple(range(20, 30)),
    tuple(range(30, 38)),
    tuple(range(38, 42)),
)

# Horizontal centre of every key, in key widths: rows 2 and 3 are staggered
# like a real keyboard; the bottom row's wide keys sit under the letters.
_ROW_OFFSET = (0.0, 0.0, 0.5, 1.0)
_BOTTOM_X = (2.0, 5.0, 7.0, 8.5)


def _x(key: int) -> float:
    for row_index, row in enumerate(ROWS):
        if key in row:
            if row_index == len(ROWS) - 1:
                return _BOTTOM_X[row.index(key)]
            return row.index(key) + _ROW_OFFSET[row_index]
    return 0.0


def _row_of(key: int) -> int:
    for row_index, row in enumerate(ROWS):
        if key in row:
            return row_index
    return 0


def move(focus: int, direction: str) -> int:
    focus = max(0, min(int(focus), len(KEYS) - 1))
    row_index = _row_of(focus)
    row = ROWS[row_index]
    if direction in ("left", "right"):
        step = -1 if direction == "left" else 1
        return row[(row.index(focus) + step) % len(row)]
    target = row_index + (-1 if direction == "up" else 1)
    if direction not in ("up", "down") or not 0 <= target < len(ROWS):
        return focus
    x = _x(focus)
    return min(ROWS[target], key=lambda key: (abs(_x(key) - x), key))


def apply_key(text: str, key: str, max_len: int = MAX_QUERY_LEN) -> tuple[str, bool]:
    """(new text, done) after pressing `key`."""
    if key == DONE:
        return text, True
    if key == BACK:
        return text[:-1], False
    if key == CLEAR:
        return "", False
    char = " " if key == SPACE else key
    if len(text) >= max_len:
        return text, False
    return text + char, False


_VK_SPACE = 0x20
_VK_OEM_MINUS = 0xBD
_VK_OEM_7 = 0xDE


def char_for_vk(vk: int) -> str | None:
    """Character a physical key types into the search, None if it types nothing."""
    if 0x41 <= vk <= 0x5A:
        return chr(vk).lower()
    if 0x30 <= vk <= 0x39:
        return chr(vk)
    return {_VK_SPACE: " ", _VK_OEM_MINUS: "-", _VK_OEM_7: "'"}.get(vk)
