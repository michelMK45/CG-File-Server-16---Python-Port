"""What the asset grid picker offers, and how a settings field gets its button.

Kept apart from asset_grid_picker_dialog.py on purpose: that module subclasses
`BaseDialog` from dialogs.py, and dialogs.py itself needs the item builders and
the picker button (for the Assign Stadium dialog), so everything the two
dialogs share lives here, free of any dependency on `BaseDialog`, to avoid an
import cycle.
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from tkinter import ttk
from typing import Callable, Iterable

import tkinter as tk

from .file_tools import match_asset_rx3_files, resolve_goalpost_model_preview_path, resolve_goalpost_texture_rx3_path
from .net_mesh import resolve_net_mesh_preview_path

# Glyph on the small button beside a combo that opens the grid picker.
PICKER_ICON = "▦"


@dataclass(frozen=True)
class AssetGridItem:
    """One selectable cell of AssetGridPickerDialog.

    value      -- what gets written back into the settings field on selection.
    label      -- caption under the thumbnail (usually the same as value).
    image_path -- static preview image, when the asset has one on disk.
    render     -- for assets whose preview only exists once generated (a
                  GoalpostColor pack is rendered from its .rx3 through the
                  32-bit FifaLibrary bridge). Called from a background thread,
                  one item at a time; returns the rendered image's path.
                  Ignored when image_path is set.

    An item with neither just shows the "No preview" placeholder -- e.g. the
    "None" entry of an optional override.
    """

    value: str
    label: str
    image_path: Path | None = None
    render: Callable[[], Path | None] | None = None


def png_items(values: Iterable[str], preview_dir: Path) -> list[AssetGridItem]:
    """One item per value, previewed by `<preview_dir>/<value>.png` -- the
    convention the Police / PitchMowPattern / Nets preview folders share."""
    return [AssetGridItem(value, value, Path(preview_dir) / f"{value}.png") for value in values]


def goalpost_model_items(model_dir: Path, names: Iterable[str]) -> list[AssetGridItem]:
    """Goalpost model packs: a static `preview.<ext>` inside each pack folder
    (see resolve_goalpost_model_preview_path). "None" and packs without one
    resolve to no image and show the placeholder."""
    return [AssetGridItem(name, name, resolve_goalpost_model_preview_path(model_dir, name)) for name in names]


def net_mesh_items(net_mesh_dir: Path, names: Iterable[str]) -> list[AssetGridItem]:
    """Net mesh packs: preview.<ext> or the pack's own pattern image (see
    resolve_net_mesh_preview_path). "None" and .rx3-only packs show the placeholder."""
    return [AssetGridItem(name, name, resolve_net_mesh_preview_path(net_mesh_dir, name)) for name in names]


def goalpost_texture_items(color_dir: Path, names: Iterable[str], stadium_runtime) -> list[AssetGridItem]:
    """Goalpost texture (GoalpostColor) packs have no preview image on disk:
    each is rendered from the pack's own .rx3 by
    `stadium_runtime.render_goalpost_texture_preview`. `reuse_cached=True`
    because the grid renders EVERY pack at once, so any pack whose PNG is still
    current skips the (seconds-long) 32-bit subprocess. "None" and packs with no
    .rx3 have nothing to render and show the placeholder."""
    return [_goalpost_texture_item(color_dir, name, stadium_runtime) for name in names]


def _goalpost_texture_item(color_dir: Path, name: str, stadium_runtime) -> AssetGridItem:
    # A function (not a lambda inside the comprehension above) so each item's
    # closure captures its own source_rx3/name rather than the loop's last one.
    source_rx3 = resolve_goalpost_texture_rx3_path(color_dir, name)  # None for "None" / no .rx3
    if source_rx3 is None:
        return AssetGridItem(name, name)
    return AssetGridItem(
        name, name, render=lambda: stadium_runtime.render_goalpost_texture_preview(source_rx3, cache_key=name, reuse_cached=True),
    )


def match_asset_items(kind: str, base_dir: Path, names: Iterable[str], assets_runtime) -> list[AssetGridItem]:
    """Match Asset packs (ball / referee / wipe / adboard). A pack has no
    preview image on disk, so its cell shows the FIRST texture of its first
    .rx3, rendered by `assets_runtime.render_match_asset_textures`. That render
    is cached per .rx3 and shared with the editor's own texture preview, so a
    pack looked at in either place is instant in the other. Packs without an
    .rx3 show the placeholder."""
    return [_match_asset_item(kind, Path(base_dir) / name, name, assets_runtime) for name in names]


def _match_asset_item(kind: str, pack_dir: Path, name: str, assets_runtime) -> AssetGridItem:
    rx3_files = match_asset_rx3_files(pack_dir)
    if not rx3_files:
        return AssetGridItem(name, name)
    first_rx3 = rx3_files[0]  # bound here, not read from a comprehension variable

    def render() -> Path | None:
        textures = assets_runtime.render_match_asset_textures(kind, pack_dir, first_rx3)
        return textures[0] if textures else None

    return AssetGridItem(name, name, render=render)


def make_preview3d_button(parent: tk.Misc, app, command: Callable[[], None]) -> ttk.Button:
    """The small "3D" button placed beside a 3D asset (stadium, goalpost, ball)
    that opens the rx3 preview window (see rx3_preview.launch); same compact
    style and tooltip mechanism as make_picker_button."""
    button = ttk.Button(parent, text="3D", width=3, style="Server16.Picker.TButton", command=command)
    add_tooltip = getattr(app, "_add_tooltip", None)
    if add_tooltip is not None:
        add_tooltip(button, "tooltip.preview_3d")
    return button


def make_picker_button(parent: tk.Misc, app, command: Callable[[], None]) -> ttk.Button:
    """The small `▦` button placed right of a combo to open the grid picker
    (compact `Server16.Picker.TButton` style from app_ui.py, with a hover
    tooltip when `app` provides `_add_tooltip`)."""
    button = ttk.Button(parent, text=PICKER_ICON, width=2, style="Server16.Picker.TButton", command=command)
    add_tooltip = getattr(app, "_add_tooltip", None)
    if add_tooltip is not None:
        add_tooltip(button, "tooltip.asset_grid_picker")
    return button
