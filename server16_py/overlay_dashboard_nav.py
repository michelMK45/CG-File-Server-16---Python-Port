"""F12 Dashboard tab: where the keyboard/gamepad highlight is, in 2D.

Pure (no Tk, no FIFA, no shared memory) so every move is unit-testable. It mirrors the
layout of menu.rml's #dash-tab (the match / state cards have nothing to select):

    modules list | cards                            | plugins list   (scrolls)
    (scrolls)    |   row 0: card 0 (stadium, wide)  |   ...
                 |   row 1: card 1 | card 2         | activity list  (scrolls)
                 |   row 2: card 3 | card 4         |   ...
                 |   row 3: card 5 | card 6         |
                 | settings                         |
                 |   row 0: always open on Dashboard|
                 |   row 1: pause movie preview     |
                 |   row 2: panel opacity (slider)  |

The centre column is cards + settings: down past the last card row enters the settings,
up from the first setting goes back to the cards. Leaving a side list returns to the
centre zone it was entered from. `move(dx, dy)` returns -1 / +1 when the move falls off
the left / right edge (nothing changes then; the app turns a fresh keyboard press into
a tab switch), else 0. Left/Right on the opacity row is the app's (it changes the value)
— this model only knows rows. `focus_code` is what the DLL reads
(DashboardShared.focus): zone * 1000 + row, -1 = none.
"""
from __future__ import annotations

CARDS = 0
PLUGINS = 1
FEED = 2
SETTINGS = 3
MODULES = 4
_ZONES = (CARDS, SETTINGS, PLUGINS, FEED, MODULES)   # also the "first zone with rows" order
_LISTS = (PLUGINS, FEED, MODULES)                    # scrolled lists (PgUp/PgDn/Home/End)
_CENTRE = (CARDS, SETTINGS)

_CARD_ROWS = ((0,), (1, 2), (3, 4), (5, 6))   # d3d_injector._DASH_CARDS = 7

SETTING_OPEN_ON_DASHBOARD = 0
SETTING_PAUSE_MOVIE = 1      # = menu.rml #dt-opt1, cgfs16_rmlui_menu.cpp DASH_OPT_PAUSE_MOVIE
SETTING_OPACITY = 2
SETTINGS_ROWS = 3


class DashboardNav:
    def __init__(self) -> None:
        self._counts = {zone: 0 for zone in _ZONES}
        self._index = {zone: 0 for zone in _ZONES}   # last row per zone (a zone remembers)
        self._zone = CARDS
        self._centre = CARDS                          # centre zone a side list returns to
        self._card_col = 0                            # column kept through the wide card 0

    # ------------------------------------------------------------------ state
    @property
    def focus(self) -> tuple[int, int]:
        return self._zone, self._index[self._zone]

    @property
    def focus_code(self) -> int:
        if self._counts[self._zone] <= 0:
            return -1
        return self._zone * 1000 + self._index[self._zone]

    @property
    def card(self) -> int | None:
        """The focused card slot, None when the focus is elsewhere."""
        return self._index[CARDS] if self._zone == CARDS and self._counts[CARDS] > 0 else None

    def set_counts(self, cards: int, plugins: int, feed: int, settings: int = 0, modules: int = 0) -> None:
        """Rows each zone has now; clamps every remembered row and, if the
        focused zone emptied, moves to the first zone that has rows."""
        self._counts = {
            CARDS: max(0, int(cards)), PLUGINS: max(0, int(plugins)), FEED: max(0, int(feed)),
            SETTINGS: max(0, int(settings)), MODULES: max(0, int(modules)),
        }
        for zone in _ZONES:
            self._index[zone] = max(0, min(self._index[zone], self._counts[zone] - 1))
        if self._counts[self._zone] <= 0:
            for zone in _ZONES:
                if self._counts[zone] > 0:
                    self._enter(zone)
                    break

    def focus_on(self, zone: int, index: int) -> None:
        """Mouse: a click on a card / row. Rows that don't exist are ignored."""
        if zone not in self._counts or not 0 <= index < self._counts[zone]:
            return
        self._enter(zone)
        self._index[zone] = index
        if zone == CARDS:
            row, col = self._card_pos(index)
            if row > 0:
                self._card_col = col

    # ------------------------------------------------------------------ moves
    def move(self, dx: int, dy: int) -> int:
        if self._counts[self._zone] <= 0:
            return 0
        if dx:
            return self._move_x(1 if dx > 0 else -1)
        if dy:
            self._move_y(1 if dy > 0 else -1)
        return 0

    def scroll(self, delta: int) -> None:
        """Page / wheel / right stick: `delta` rows inside a list (clamped, no
        hop to the next zone); on the cards / settings it is one row."""
        if not delta or self._counts[self._zone] <= 0:
            return
        if self._zone in _CENTRE:
            self._move_y(1 if delta > 0 else -1)
            return
        last = self._counts[self._zone] - 1
        self._index[self._zone] = max(0, min(self._index[self._zone] + int(delta), last))

    def to_start(self) -> None:
        if self._zone in _LISTS and self._counts[self._zone] > 0:
            self._index[self._zone] = 0

    def to_end(self) -> None:
        if self._zone in _LISTS and self._counts[self._zone] > 0:
            self._index[self._zone] = self._counts[self._zone] - 1

    # ------------------------------------------------------------------ helpers
    def _enter(self, zone: int) -> None:
        self._zone = zone
        if zone in _CENTRE:
            self._centre = zone

    def _card_rows(self) -> list[tuple[int, ...]]:
        count = self._counts[CARDS]
        rows = [tuple(i for i in row if i < count) for row in _CARD_ROWS]
        return [row for row in rows if row]

    def _card_pos(self, index: int) -> tuple[int, int]:
        for r, row in enumerate(self._card_rows()):
            if index in row:
                return r, row.index(index)
        return 0, 0

    def _first_of(self, zones) -> int | None:
        for zone in zones:
            if self._counts[zone] > 0:
                return zone
        return None

    def _centre_zone(self) -> int | None:
        if self._counts[self._centre] > 0:
            return self._centre
        return self._first_of(_CENTRE)

    def _hop(self, target: int | None, edge: int) -> int:
        if target is None:
            return edge
        self._enter(target)
        return 0

    def _move_x(self, step: int) -> int:
        zone = self._zone
        if zone == CARDS:
            rows = self._card_rows()
            r, c = self._card_pos(self._index[CARDS])
            row = rows[r]
            if 0 <= c + step < len(row):
                self._index[CARDS] = row[c + step]
                self._card_col = c + step
                return 0
        if zone in _CENTRE:
            if step < 0:
                return self._hop(self._first_of((MODULES,)), -1)
            return self._hop(self._first_of((PLUGINS, FEED)), 1)
        if zone == MODULES:
            if step < 0:
                return -1
            target = self._centre_zone()
            return self._hop(target if target is not None else self._first_of((PLUGINS, FEED)), 1)
        # plugins / activity: left goes back to the centre, right is the edge.
        if step > 0:
            return 1
        target = self._centre_zone()
        return self._hop(target if target is not None else self._first_of((MODULES,)), -1)

    def _move_y(self, step: int) -> None:
        zone = self._zone
        if zone == CARDS:
            rows = self._card_rows()
            r, _c = self._card_pos(self._index[CARDS])
            target = r + step
            if 0 <= target < len(rows):
                row = rows[target]
                self._index[CARDS] = row[min(self._card_col, len(row) - 1)]
            elif step > 0 and self._counts[SETTINGS] > 0:
                self._enter(SETTINGS)
                self._index[SETTINGS] = 0
            return
        index = self._index[zone] + step
        if 0 <= index < self._counts[zone]:
            self._index[zone] = index
        elif zone == SETTINGS and step < 0 and self._counts[CARDS] > 0:
            self._enter(CARDS)
        elif zone == PLUGINS and step > 0 and self._counts[FEED] > 0:
            self._zone = FEED
            self._index[FEED] = 0
        elif zone == FEED and step < 0 and self._counts[PLUGINS] > 0:
            self._zone = PLUGINS
            self._index[PLUGINS] = self._counts[PLUGINS] - 1
