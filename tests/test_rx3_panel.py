"""The 3D viewer's menu: which buttons it offers, that all of them can be reached, and its texts."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from server16_py import rx3_panel
from server16_py.rx3_panel import CLICKABLE, FLY_SPEEDS, LIGHT_MAX, Panel, PanelState, build_rows

LOCALES = Path(rx3_panel.__file__).parent / "locales"


def _catalog(language: str) -> dict:
    return json.loads((LOCALES / f"{language}.json").read_text(encoding="utf-8"))


def _tr(language: str = "en"):
    catalog = _catalog(language)
    return lambda text_id, /, **kw: catalog[text_id].format(**kw)   # KeyError on a missing text


def _stadium(**kw) -> PanelState:
    state = PanelState(title="SPA - Some Stadium", loaded=True, stadium=True, view="broadcast", models=["stadium", "GoalpostGBD/goalpost_0.rx3"],
                       variants=["day", "night"], pitch_on=True, goals_on=True, sky_on=False, patterns=[0, 1, 2],
                       layers=[(f"Layer{i}", i, True) for i in range(20)], can_save_preview=True, details=["model.rx3"],
                       error="broken", message="saved", open_sections={"layers", "advanced", "controls"})
    for key, value in kw.items():
        setattr(state, key, value)
    return state


def _items(rows) -> dict:
    return {item.id: item for row in rows for item in row if item.kind in CLICKABLE}


@pytest.mark.parametrize("language", ["en", "es", "pt", "zh"])
def test_every_text_is_translated_and_ids_are_unique(language):
    rows = build_rows(_stadium(supports_behind=True), _tr(language))
    ids = [item.id for row in rows for item in row if item.kind in CLICKABLE]
    assert len(ids) == len(set(ids)) and all(ids)
    build_rows(PanelState(loaded=True, supports_behind=False), _tr(language))
    english = {k for k in _catalog("en") if k.startswith("viewer3d.")}
    assert english and english == {k for k in _catalog(language) if k.startswith("viewer3d.")}


def test_a_ball_gets_no_stadium_controls():
    items = _items(build_rows(PanelState(loaded=True, models=["ball.rx3"], variants=["textures"]), _tr()))
    assert not [i for i in items if i.startswith(("toggle:pitch", "toggle:goals", "toggle:sky", "pattern", "light", "variant", "model", "save_preview"))]
    assert {"view:iso", "speed:+", "shot", "open"} <= set(items) and "view:goal" not in items


def test_nothing_loaded_still_offers_open_and_shows_the_error():
    rows = build_rows(PanelState(error="bad file"), _tr())
    assert "open" in _items(rows) and "shot" not in _items(rows)
    assert any(item.kind == "error" and item.text == "bad file" for row in rows for item in row)


def test_steppers_stop_at_their_limits():
    items = _items(build_rows(_stadium(speed=FLY_SPEEDS[0], light=LIGHT_MAX), _tr()))
    assert not items["speed:-"].enabled and items["speed:+"].enabled
    assert items["light:-"].enabled and not items["light:+"].enabled
    assert not _items(build_rows(_stadium(speed=FLY_SPEEDS[-1]), _tr()))["speed:+"].enabled


@pytest.mark.parametrize("size", [(1440, 860), (800, 300)])
def test_every_button_can_be_reached_and_clicked(size):
    panel = Panel()
    rows = build_rows(_stadium(), _tr())
    reached = set()
    panel.layout(rows, size)
    while True:
        for item, rect in panel.placed:
            if item.kind in CLICKABLE and panel.hit(rect.center) is item:
                reached.add(item.id)
        if not panel.scroll_by(-1):
            break
        panel.layout(rows, size)
    assert reached == set(_items(rows))
    assert not panel.contains((rx3_panel.WIDTH + 5, 10))


def test_disabled_buttons_do_not_click():
    panel = Panel()
    panel.layout(build_rows(_stadium(speed=FLY_SPEEDS[0]), _tr()), (1440, 2000))
    rect = next(rect for item, rect in panel.placed if item.id == "speed:-")
    assert panel.hit(rect.center) is None
