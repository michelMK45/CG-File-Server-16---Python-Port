"""The 3D viewer's on-screen menu: which controls it shows, where they go, how they look.

pygame surfaces only, no OpenGL (rx3_viewer uploads the drawn surface as one
texture over the scene) and no Tk (it cannot share a process with the SDL window).

    build_rows(state, tr)   what to show, as rows of Item; every clickable Item's
                            id is an action rx3_viewer.App.do() understands
    Panel.layout/hit/draw   the rows placed for a window size, scrolled with the
                            wheel when the window is shorter than the menu
"""
from __future__ import annotations

from dataclasses import dataclass, field

import pygame

FLY_SPEEDS = (0.25, 0.5, 1.0, 2.0, 4.0)
LIGHT_MIN, LIGHT_MAX = 0.2, 6.0

WIDTH = 324
MARGIN = 12
GAP = 6
ROW_H = 28

BG = (14, 16, 20, 242)
BTN = (38, 45, 58, 255)
BTN_HOVER = (56, 68, 90, 255)
BTN_ON = (34, 104, 178, 255)
BTN_ON_HOVER = (46, 124, 204, 255)
BTN_OFF = (26, 29, 36, 255)
WHITE, GREY, DIM = (236, 238, 242), (172, 178, 190), (104, 110, 122)
GOLD, GREEN, RED = (240, 210, 120), (120, 220, 130), (255, 128, 118)

CLICKABLE = ("button", "check", "section")


@dataclass(frozen=True)
class Item:
    id: str
    text: str
    kind: str = "button"      # button | check | section | label | value | title | note | ok | error
    on: bool = False
    enabled: bool = True
    tip: str = ""
    weight: float = 1.0       # share of the row's width


@dataclass
class PanelState:
    """What the menu needs to know about the viewer (filled by App.panel_state)."""
    title: str = "3D"
    error: str = ""
    message: str = ""                       # last screenshot / preview saved
    loaded: bool = False
    stadium: bool = False                   # has a pitch: stadium-only controls
    view: str = ""                          # last camera preset, "" once the user moved
    models: list[str] = field(default_factory=list)
    model_index: int = 0
    variants: list[str] = field(default_factory=list)
    variant_index: int = 0
    pitch_on: bool | None = None            # None: this model has no such thing
    goals_on: bool | None = None
    sky_on: bool | None = None
    patterns: list[int] = field(default_factory=list)
    pattern: int = 0
    light: float = 1.6
    speed: float = 1.0
    layers: list[tuple[str, int, bool]] = field(default_factory=list)
    lightmaps: bool = True
    wireframe: bool = False
    supports_behind: bool | None = None     # goalposts on their own
    can_save_preview: bool = False
    details: list[str] = field(default_factory=list)
    open_sections: set[str] = field(default_factory=set)


def _variant_text(label: str, tr) -> str:
    low = label.lower()
    if low.startswith("day"):
        return tr("viewer3d.day")
    if low.startswith("night"):
        return tr("viewer3d.night")
    return label


def _model_text(label: str, tr) -> str:
    return tr("viewer3d.stadium") if label == "stadium" else label.replace("\\", "/").rsplit("/", 1)[-1].removesuffix(".rx3")


def build_rows(s: PanelState, tr) -> list[list[Item]]:
    def button(action: str, key: str, *, hotkey: str = "", **kw) -> Item:
        tip = tr(f"viewer3d.tip.{key}")
        if hotkey:
            tip += "  " + tr("viewer3d.hotkey", key=hotkey)
        return Item(action, tr(f"viewer3d.{key}"), tip=tip, **kw)

    def stepper(name: str, value: str, hotkeys: str, less: bool, more: bool) -> list[Item]:
        tip = tr(f"viewer3d.tip.{name}") + "  " + tr("viewer3d.hotkey", key=hotkeys)
        return [Item("", tr(f"viewer3d.{name}"), "label", weight=2.6),
                Item(f"{name}:-", "\u2212", enabled=less, tip=tip, weight=0.7),
                Item("", value, "value", weight=1.0),
                Item(f"{name}:+", "+", enabled=more, tip=tip, weight=0.7)]

    def section(name: str) -> bool:
        shown = name in s.open_sections
        rows.append([Item(f"section:{name}", tr(f"viewer3d.section.{name}"), "section", on=shown)])
        return shown

    rows: list[list[Item]] = [[Item("", s.title, "title", weight=5), button("hide", "hide", hotkey="H", weight=2)]]
    if s.error:
        rows.append([Item("", s.error, "error")])
    if s.message:
        rows.append([Item("", s.message, "ok")])
    if s.loaded:
        if len(s.models) > 1:
            rows.append([Item("", tr("viewer3d.model"), "label", weight=1.2),
                         Item("model:next", f"{_model_text(s.models[s.model_index], tr)}  ({s.model_index + 1}/{len(s.models)})",
                              tip=tr("viewer3d.tip.model") + "  " + tr("viewer3d.hotkey", key="G"), weight=3)])
        rows.append([Item("", tr("viewer3d.camera"), "label")])
        if s.stadium:
            views = [("broadcast", "view.tv", "1"), ("side", "view.touchline", "3"), ("end", "view.behind_goal", "4"),
                     ("goal", "view.goal", "6"), ("top", "view.top", "2"), ("iso", "view.outside", "5")]
        else:
            views = [("iso", "view.angle", "5"), ("side", "view.side", "3"), ("end", "view.end", "4"), ("top", "view.top", "2")]
        for i in range(0, len(views), 3 if s.stadium else 2):
            rows.append([button(f"view:{v}", key, hotkey=k, on=s.view == v) for v, key, k in views[i:i + (3 if s.stadium else 2)]])
        rows.append(stepper("speed", f"x{s.speed:g}", "\u2212 +", s.speed > FLY_SPEEDS[0], s.speed < FLY_SPEEDS[-1]))
        shows = [(action, key, on) for action, key, on in (("toggle:pitch", "show.pitch", s.pitch_on), ("toggle:goals", "show.goals", s.goals_on),
                                                          ("toggle:sky", "show.sky", s.sky_on)) if on is not None]
        if shows:
            rows.append([Item("", tr("viewer3d.show"), "label")])
            rows.append([button(action, key, kind="check", on=on) for action, key, on in shows])
        if s.pitch_on is not None and s.patterns:
            rows.append(stepper("pattern", str(s.pattern), "N", True, True))
        if len(s.variants) > 1:
            rows.append([Item("", tr("viewer3d.time"), "label", weight=1.2)]
                        + [Item(f"variant:{i}", _variant_text(v, tr), on=i == s.variant_index, weight=1.2,
                                tip=tr("viewer3d.tip.time") + "  " + tr("viewer3d.hotkey", key="V")) for i, v in enumerate(s.variants[:3])])
        if s.supports_behind is not None:
            rows.append([button("toggle:supports", "supports", hotkey="B", kind="check", on=s.supports_behind)])
        if s.stadium:
            rows.append(stepper("light", f"{s.light:.1f}", "[ ]", s.light > LIGHT_MIN + 0.01, s.light < LIGHT_MAX - 0.01))
        rows.append([button("shot", "shot", hotkey="P")] + ([button("save_preview", "save_preview", hotkey="U", weight=1.5)] if s.can_save_preview else []))
    rows.append([button("open", "open", hotkey="O")])
    if s.loaded:
        if s.layers and section("layers"):
            rows += [[Item(f"layer:{i}", f"{name} ({count})", "check", on=on)] for i, (name, count, on) in enumerate(s.layers)]
        if section("advanced"):
            rows.append([button("toggle:lightmaps", "lightmaps", hotkey="L", kind="check", on=s.lightmaps),
                         button("toggle:wireframe", "wireframe", hotkey="T", kind="check", on=s.wireframe)])
            rows += [[Item("", line, "note")] for line in s.details]
    if section("controls"):
        rows += [[Item("", tr(f"viewer3d.controls.{k}"), "note")] for k in ("rotate", "move", "zoom", "fly", "frame", "drop", "close")]
    return rows


class Panel:
    """Places and draws build_rows() output on the left of the window."""

    def __init__(self, language: str = "en") -> None:
        pygame.font.init()
        # Segoe UI has no Chinese glyphs and pygame does no font fallback
        names = "microsoftyaheiui,microsoftyahei,simhei,simsun" if language == "zh" else "segoeui,tahoma,arial"
        self.font = pygame.font.SysFont(names, 16)
        self.bold = pygame.font.SysFont(names, 17, bold=True)
        self.small = pygame.font.SysFont(names, 14)
        self.placed: list[tuple[Item, pygame.Rect]] = []
        self.scroll = 0
        self.max_scroll = 0
        self.rect = pygame.Rect(0, 0, 0, 0)

    # -- layout ----------------------------------------------------------------
    def _wrap(self, text: str, font, width: int, limit: int = 6) -> list[str]:
        """Word wrap; a word longer than the line (paths, Chinese) breaks anywhere."""
        lines, line = [], ""
        for word in text.split(" "):
            trial = f"{line} {word}" if line else word
            if font.size(trial)[0] <= width:
                line = trial
                continue
            if line:
                lines.append(line)
            while font.size(word)[0] > width and len(word) > 1:
                cut = next((n for n in range(len(word) - 1, 0, -1) if font.size(word[:n])[0] <= width), 1)
                lines.append(word[:cut])
                word = word[cut:]
            line = word
        lines.append(line)
        return lines[:limit]

    def _row_height(self, row: list[Item]) -> int:
        item = row[0]
        if item.kind in ("note", "ok", "error"):
            return len(self._wrap(item.text, self.small, WIDTH - 2 * MARGIN)) * self.small.get_linesize() + 2
        if item.kind == "label" and len(row) == 1:
            return self.small.get_linesize()
        return ROW_H

    def layout(self, rows: list[list[Item]], size: tuple[int, int]) -> None:
        heights = [self._row_height(row) for row in rows]
        total = 2 * MARGIN + sum(heights) + GAP * max(0, len(rows) - 1)
        self.rect = pygame.Rect(0, 0, min(WIDTH, size[0]), min(total, size[1]))
        self.max_scroll = max(0, total - size[1])
        self.scroll = max(0, min(self.scroll, self.max_scroll))
        self.placed = []
        y = MARGIN - self.scroll
        for row, height in zip(rows, heights):
            usable = WIDTH - 2 * MARGIN - GAP * (len(row) - 1)
            total_weight = sum(item.weight for item in row)
            x = float(MARGIN)
            for item in row:
                w = usable * item.weight / total_weight
                self.placed.append((item, pygame.Rect(round(x), y, round(w), height)))
                x += w + GAP
            y += height + GAP

    def scroll_by(self, steps: float) -> bool:
        """Wheel over the menu; True when it moved (lay out again)."""
        new = max(0, min(self.max_scroll, self.scroll - int(steps * 48)))
        moved, self.scroll = new != self.scroll, new
        return moved

    def contains(self, pos) -> bool:
        return self.rect.collidepoint(pos)

    def hit(self, pos) -> Item | None:
        if not self.contains(pos):
            return None
        return next((item for item, rect in self.placed if item.kind in CLICKABLE and item.enabled and rect.collidepoint(pos)), None)

    # -- drawing ---------------------------------------------------------------
    def _text(self, surf, text: str, font, color, rect, align: str = "left") -> None:
        if font.size(text)[0] > rect.w:
            while text and font.size(text + "\u2026")[0] > rect.w:
                text = text[:-1]
            text += "\u2026"
        img = font.render(text, True, color)
        x = rect.x if align == "left" else rect.x + (rect.w - img.get_width()) // 2
        surf.blit(img, (x, rect.y + (rect.h - img.get_height()) // 2))

    def _draw_item(self, surf, item: Item, rect, hover: bool) -> None:
        if item.kind in ("note", "ok", "error"):
            color = {"note": GREY, "ok": GREEN, "error": RED}[item.kind]
            for i, line in enumerate(self._wrap(item.text, self.small, rect.w)):
                surf.blit(self.small.render(line, True, color), (rect.x, rect.y + i * self.small.get_linesize()))
        elif item.kind == "title":
            self._text(surf, item.text, self.bold, GOLD, rect)
        elif item.kind == "label":
            self._text(surf, item.text, self.small, GREY, rect)
        elif item.kind == "value":
            self._text(surf, item.text, self.font, WHITE, rect, "center")
        else:
            lit = item.on and item.kind == "button"
            fill = BTN_OFF if not item.enabled else (BTN_ON_HOVER if hover else BTN_ON) if lit else BTN_HOVER if hover else BTN
            pygame.draw.rect(surf, fill, rect, border_radius=5)
            color = WHITE if item.enabled else DIM
            inner = rect.inflate(-12, 0)
            if item.kind == "button":
                self._text(surf, item.text, self.font, color, inner, "center")
                return
            mark = pygame.Rect(inner.x, rect.centery - 7, 14, 14)
            if item.kind == "check":
                pygame.draw.rect(surf, BTN_ON if item.on else BTN_OFF, mark, border_radius=3)
                pygame.draw.rect(surf, GREY, mark, 1, border_radius=3)
                if item.on:
                    pygame.draw.lines(surf, WHITE, False, [(mark.x + 3, mark.y + 7), (mark.x + 6, mark.y + 10), (mark.x + 11, mark.y + 4)], 2)
            else:   # section: a triangle, down when open
                cx, cy = mark.center
                points = [(cx - 5, cy - 3), (cx + 5, cy - 3), (cx, cy + 4)] if item.on else [(cx - 3, cy - 5), (cx - 3, cy + 5), (cx + 4, cy)]
                pygame.draw.polygon(surf, GREY, points)
            self._text(surf, item.text, self.font, color, pygame.Rect(inner.x + 20, inner.y, inner.w - 20, inner.h))

    def draw(self, surf, hover: Item | None, mouse) -> None:
        pygame.draw.rect(surf, BG, self.rect)
        surf.set_clip(self.rect)
        for item, rect in self.placed:
            self._draw_item(surf, item, rect, hover is not None and item.id == hover.id)
        if self.max_scroll:
            height = self.rect.h * self.rect.h // (self.rect.h + self.max_scroll)
            top = (self.rect.h - height) * self.scroll // self.max_scroll
            pygame.draw.rect(surf, GREY, (self.rect.right - 5, top, 3, height), border_radius=2)
        surf.set_clip(None)
        if hover is not None and hover.tip:
            self._draw_tip(surf, hover, mouse)

    def _draw_tip(self, surf, item: Item, mouse) -> None:
        lines = self._wrap(item.tip, self.small, 300)
        w = max(self.small.size(line)[0] for line in lines) + 16
        h = len(lines) * self.small.get_linesize() + 10
        x = min(self.rect.right + 8, max(0, surf.get_width() - w))
        y = max(0, min(mouse[1] - h // 2, surf.get_height() - h))
        pygame.draw.rect(surf, (32, 38, 50, 245), (x, y, w, h), border_radius=5)
        pygame.draw.rect(surf, DIM, (x, y, w, h), 1, border_radius=5)
        for i, line in enumerate(lines):
            surf.blit(self.small.render(line, True, WHITE), (x + 8, y + 5 + i * self.small.get_linesize()))

    def draw_hint(self, surf, text: str) -> None:
        """The always-visible mouse/keyboard line, bottom right of the menu."""
        width = surf.get_width() - self.rect.w - 24
        if width < 200:
            return
        lines = self._wrap(text, self.small, width - 20, limit=2)
        w = max(self.small.size(line)[0] for line in lines) + 20
        h = len(lines) * self.small.get_linesize() + 8
        x, y = self.rect.w + 12 + (width - w) // 2, surf.get_height() - h - 10
        pygame.draw.rect(surf, (14, 16, 20, 190), (x, y, w, h), border_radius=6)
        for i, line in enumerate(lines):
            surf.blit(self.small.render(line, True, GREY), (x + 10, y + 4 + i * self.small.get_linesize()))
