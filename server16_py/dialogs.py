from __future__ import annotations

import threading
import tkinter as tk
import webbrowser
from pathlib import Path
from tkinter import messagebox, ttk

from PIL import Image, ImageTk

from .asset_grid_items import goalpost_model_items, goalpost_texture_items, make_picker_button, make_preview3d_button, net_mesh_items, png_items
from .input_bindings import PAD_ALL_BUTTONS
from .net_mesh import resolve_net_mesh_preview_path
from .file_tools import (
    STADIUM_PREVIEW_SUFFIXES,
    discover_stadium_names,
    resolve_asset_thumbnail_path,
    resolve_goalpost_model_preview_path,
    resolve_goalpost_texture_rx3_path,
    resolve_stadium_preview_path,
    stadium_preview_dir,
    stadium_preview_fallback_path,
)
from . import plugin_ini, rx3_preview
from .stadium_catalog import build_catalog, country_chips, filter_catalog
from .stadium_runtime import StadiumRuntime
from .video_preview import MoviePreviewPanel


SCOREBOARD_SCOPE_OPTIONS = (
    ("0", "dialog.scope.every_tournament"),
    ("1", "dialog.scope.specific_round"),
    ("2", "dialog.scope.team_scoreboard"),
    ("3", "dialog.scope.friendly_default"),
    ("4", "dialog.scope.derby_matchers"),
)

MOVIE_SCOPE_OPTIONS = (
    ("0", "dialog.scope.every_tournament"),
    ("1", "dialog.scope.specific_round"),
    ("2", "dialog.scope.derby_matchers"),
    ("3", "dialog.scope.team_movies"),
)

STADIUM_SCOPE_OPTIONS = (
    ("0", "dialog.scope.home_team"),
    ("1", "dialog.scope.specific_round"),
    ("2", "dialog.scope.multiple_home_team"),
    ("3", "dialog.scope.multiple_specific_round"),
    ("4", "dialog.scope.multiple_full_tournament"),
)


class BaseDialog(tk.Toplevel):
    def __init__(self, master: tk.Misc, title: str) -> None:
        owner = master._window() if hasattr(master, "_window") else master
        super().__init__(owner)
        self.app = master
        self.title(self.tr(title))
        self.resizable(True, True)
        self.transient(owner)
        self.grab_set()
        self.result = None
        self._apply_theme(master)
        self.deiconify()
        self.lift()
        try:
            self.focus_force()
        except Exception:
            pass

    def tr(self, key: str, **kwargs) -> str:
        app = getattr(self, "app", None)
        if app is not None and hasattr(app, "tr"):
            return app.tr(key, **kwargs)
        return key.format(**kwargs) if kwargs else key

    def _set_geometry(self, width: int, height: int, min_width: int, min_height: int) -> None:
        """Applies the app's current UI zoom (app_ui.py's zoom buttons) to a
        literal pixel window size, so a zoomed-in dialog doesn't clip its own
        (now bigger) fonts the same way the main window used to."""
        settings = getattr(getattr(self, "app", None), "settings", None)
        zoom = getattr(settings, "ui_zoom", 1.0) if settings is not None else 1.0
        self.geometry(f"{round(width * zoom)}x{round(height * zoom)}")
        self.minsize(round(min_width * zoom), round(min_height * zoom))

    def close_ok(self, value) -> None:
        self.result = value
        self.destroy()

    def _apply_theme(self, master: tk.Misc) -> None:
        self.bg = getattr(master, "bg", "#0b1220")
        self.panel = getattr(master, "panel", "#111a2b")
        self.panel_alt = getattr(master, "panel_alt", "#172338")
        self.card = getattr(master, "card", "#0f1727")
        self.card_soft = getattr(master, "card_soft", "#152033")
        self.fg = getattr(master, "fg", "#e6edf3")
        self.muted = getattr(master, "muted", "#93a1b2")
        self.accent = getattr(master, "accent", "#4cc2ff")
        self.gold = getattr(master, "gold", "#f6c177")
        self.configure(bg=self.bg)

    def _card(self, parent: tk.Misc, title: str, subtitle: str = "") -> tk.Frame:
        card = tk.Frame(parent, bg=self.card, highlightthickness=1, highlightbackground="#243654")
        header = tk.Frame(card, bg=self.card)
        header.pack(fill="x", padx=14, pady=(12, 8))
        tk.Label(header, text=title, bg=self.card, fg=self.fg, font=("Bahnschrift", 13, "bold")).pack(anchor="w")
        if subtitle:
            tk.Label(header, text=subtitle, bg=self.card, fg=self.muted, font=("Bahnschrift", 9)).pack(anchor="w", pady=(2, 0))
        return card

    def _dark_listbox(self, parent: tk.Misc, **kwargs) -> tk.Listbox:
        return tk.Listbox(
            parent,
            bg=self.panel,
            fg=self.fg,
            selectbackground="#19324d",
            selectforeground=self.fg,
            relief="flat",
            highlightthickness=1,
            highlightbackground="#243654",
            activestyle="none",
            **kwargs,
        )

    def _dark_label(self, parent: tk.Misc, text: str, muted: bool = False, **kwargs) -> tk.Label:
        return tk.Label(
            parent,
            text=text,
            bg=kwargs.pop("bg", self.card),
            fg=self.muted if muted else self.fg,
            **kwargs,
        )


class ScoreboardDialog(BaseDialog):
    def __init__(self, master: tk.Misc, exedir: Path, default_scope: str = "0") -> None:
        super().__init__(master, "dialog.assignment.title.scoreboard")
        self._set_geometry(1100, 720, 900, 620)
        self.scope_labels = {key: self.tr(label_key) for key, label_key in SCOREBOARD_SCOPE_OPTIONS}
        self.scope_ids = {v: k for k, v in self.scope_labels.items()}
        self.scope = tk.StringVar(value=self.scope_labels.get(default_scope, self.scope_labels["0"]))
        self.tvlogo = tk.StringVar(value="default")
        self.scoreboard = tk.StringVar(value="default")
        self._preview_images: dict[str, ImageTk.PhotoImage] = {}
        self._preview_labels: dict[str, tk.Label] = {}
        self._tvlogo_source = exedir / "TVLogoGBD"
        self._scoreboard_source = exedir / "ScoreBoardGBD"

        self.grid_columnconfigure(0, weight=3)
        self.grid_columnconfigure(1, weight=3)
        self.grid_columnconfigure(2, weight=4)
        self.grid_rowconfigure(1, weight=1)

        topbar = tk.Frame(self, bg=self.bg)
        topbar.grid(row=0, column=0, columnspan=3, sticky="ew", padx=14, pady=(14, 10))
        topbar.grid_columnconfigure(0, weight=1)
        self._dark_label(topbar, self.tr("dialog.scoreboard_dialog.title"), bg=self.bg, font=("Bahnschrift", 18, "bold")).grid(row=0, column=0, sticky="w")
        self._dark_label(topbar, self.tr("dialog.scoreboard_dialog.subtitle"), bg=self.bg, muted=True, font=("Bahnschrift", 10)).grid(row=1, column=0, sticky="w", pady=(2, 0))

        tvlogo_card = self._card(self, self.tr("dialog.scoreboard_dialog.tvlogo_card"), self.tr("dialog.scoreboard_dialog.tvlogo_card_subtitle"))
        tvlogo_card.grid(row=1, column=0, sticky="nsew", padx=(14, 6), pady=(0, 14))
        tvlogo_card.pack_propagate(False)
        tvlogo_body = tk.Frame(tvlogo_card, bg=self.card)
        tvlogo_body.pack(fill="both", expand=True, padx=14, pady=(0, 14))
        tvlogo_body.grid_columnconfigure(0, weight=1)
        tvlogo_body.grid_rowconfigure(3, weight=1)
        self._dark_label(tvlogo_body, self.tr("dialog.stadium.assignment_mode"), muted=True, font=("Bahnschrift", 10), anchor="w").grid(row=0, column=0, sticky="w")
        ttk.Combobox(tvlogo_body, state="readonly", textvariable=self.scope,
            values=tuple(self.scope_labels[k] for k, _ in SCOREBOARD_SCOPE_OPTIONS),
            style="Server16.TCombobox",
        ).grid(row=1, column=0, sticky="ew", pady=(6, 12))
        self._dark_label(tvlogo_body, self.tr("dialog.scoreboard_dialog.tvlogo_card"), muted=True, font=("Bahnschrift", 10), anchor="w").grid(row=2, column=0, sticky="w")
        tvlogo_wrap = tk.Frame(tvlogo_body, bg=self.card)
        tvlogo_wrap.grid(row=3, column=0, sticky="nsew")
        tvlogo_wrap.grid_columnconfigure(0, weight=1)
        tvlogo_wrap.grid_rowconfigure(0, weight=1)
        self._tvlogo_list = self._dark_listbox(tvlogo_wrap, exportselection=False, height=18, font=("Consolas", 10))
        tvlogo_scroll = ttk.Scrollbar(tvlogo_wrap, orient="vertical", command=self._tvlogo_list.yview, style="Server16.Vertical.TScrollbar")
        self._tvlogo_list.configure(yscrollcommand=tvlogo_scroll.set)
        self._tvlogo_list.grid(row=0, column=0, sticky="nsew")
        tvlogo_scroll.grid(row=0, column=1, sticky="ns", padx=(6, 0))
        self._populate_listbox(self._tvlogo_list, self._tvlogo_source, self.tvlogo)
        self._tvlogo_list.bind("<<ListboxSelect>>", lambda _e: self._on_tvlogo_select())

        sb_card = self._card(self, self.tr("dialog.scoreboard_dialog.scoreboard_card"), self.tr("dialog.scoreboard_dialog.scoreboard_card_subtitle"))
        sb_card.grid(row=1, column=1, sticky="nsew", padx=(6, 6), pady=(0, 14))
        sb_card.pack_propagate(False)
        sb_body = tk.Frame(sb_card, bg=self.card)
        sb_body.pack(fill="both", expand=True, padx=14, pady=(0, 14))
        sb_body.grid_columnconfigure(0, weight=1)
        sb_body.grid_rowconfigure(1, weight=1)
        self._dark_label(sb_body, self.tr("dialog.scoreboard_dialog.scoreboard_card"), muted=True, font=("Bahnschrift", 10), anchor="w").grid(row=0, column=0, sticky="w")
        sb_wrap = tk.Frame(sb_body, bg=self.card)
        sb_wrap.grid(row=1, column=0, sticky="nsew")
        sb_wrap.grid_columnconfigure(0, weight=1)
        sb_wrap.grid_rowconfigure(0, weight=1)
        self._sb_list = self._dark_listbox(sb_wrap, exportselection=False, height=18, font=("Consolas", 10))
        sb_scroll = ttk.Scrollbar(sb_wrap, orient="vertical", command=self._sb_list.yview, style="Server16.Vertical.TScrollbar")
        self._sb_list.configure(yscrollcommand=sb_scroll.set)
        self._sb_list.grid(row=0, column=0, sticky="nsew")
        sb_scroll.grid(row=0, column=1, sticky="ns", padx=(6, 0))
        self._populate_listbox(self._sb_list, self._scoreboard_source, self.scoreboard)
        self._sb_list.bind("<<ListboxSelect>>", lambda _e: self._on_sb_select())

        right_card = self._card(self, self.tr("dialog.scoreboard_dialog.preview_card"), self.tr("dialog.scoreboard_dialog.preview_card_subtitle"))
        right_card.grid(row=1, column=2, sticky="nsew", padx=(6, 14), pady=(0, 14))
        right_card.pack_propagate(False)
        right_body = tk.Frame(right_card, bg=self.card)
        right_body.pack(fill="both", expand=True, padx=14, pady=(0, 14))
        right_body.grid_columnconfigure(0, weight=1)

        sel_frame = tk.Frame(right_body, bg=self.card_soft, highlightthickness=1, highlightbackground="#243654")
        sel_frame.grid(row=0, column=0, sticky="ew", pady=(0, 12))
        sel_frame.grid_columnconfigure(0, weight=1)
        self._dark_label(sel_frame, self.tr("dialog.scoreboard_dialog.current_selection"), bg=self.card_soft, muted=True, font=("Bahnschrift", 10)).grid(row=0, column=0, sticky="w", padx=12, pady=(10, 2))
        self._sel_tvlogo_lbl = self._dark_label(sel_frame, self.tr("dialog.scoreboard_dialog.tvlogo_line", name="default"), bg=self.card_soft, font=("Consolas", 10, "bold"), anchor="w")
        self._sel_tvlogo_lbl.grid(row=1, column=0, sticky="ew", padx=12, pady=(0, 2))
        self._sel_sb_lbl = self._dark_label(sel_frame, self.tr("dialog.scoreboard_dialog.scoreboard_line", name="default"), bg=self.card_soft, font=("Consolas", 10, "bold"), anchor="w")
        self._sel_sb_lbl.grid(row=2, column=0, sticky="ew", padx=12, pady=(0, 10))

        self._build_preview_sb(right_body, 1, self.tr("dialog.editor.preview.tvlogo"), "tvlogo", image_size=(340, 180))
        self._build_preview_sb(right_body, 2, self.tr("dialog.editor.preview.scoreboard"), "scoreboard", image_size=(340, 180))
        # Both lists open on "default" (_populate_listbox): show their previews
        # right away (the vanilla TV logo; the vanilla scoreboard has no bar
        # texture, so "no preview") instead of waiting for a click.
        self._update_preview_for("tvlogo", self._tvlogo_source / self.tvlogo.get())
        self._update_preview_for("scoreboard", self._scoreboard_source / self.scoreboard.get())

        action_bar = tk.Frame(self, bg=self.bg)
        action_bar.grid(row=2, column=0, columnspan=3, sticky="ew", padx=14, pady=(0, 14))
        action_bar.grid_columnconfigure(0, weight=1)
        ttk.Button(action_bar, text=self.tr("button.select_and_assign"),
            command=lambda: self.close_ok({
                "selectedround": self.scope_ids.get(self.scope.get(), "0"),
                "Selectedtvlogo": self.tvlogo.get(),
                "Selectedscoreboard": self.scoreboard.get(),
            }),
        ).grid(row=0, column=0, sticky="ew")

    def _populate_listbox(self, listbox: tk.Listbox, base: Path, target: tk.StringVar) -> None:
        listbox.insert("end", "default")
        if base.exists():
            for p in sorted(base.iterdir()):
                if p.is_dir():
                    listbox.insert("end", p.name)
                elif p.suffix.lower() in {".zip", ".rar"}:
                    listbox.insert("end", p.name)
        listbox.selection_set(0)
        target.set("default")

    def _on_tvlogo_select(self) -> None:
        sel = self._tvlogo_list.curselection()
        if sel:
            val = self._tvlogo_list.get(sel[0])
            self.tvlogo.set(val)
            self._sel_tvlogo_lbl.configure(text=self.tr("dialog.scoreboard_dialog.tvlogo_line", name=val))
            self._update_preview_for("tvlogo", self._tvlogo_source / val)

    def _on_sb_select(self) -> None:
        sel = self._sb_list.curselection()
        if sel:
            val = self._sb_list.get(sel[0])
            self.scoreboard.set(val)
            self._sel_sb_lbl.configure(text=self.tr("dialog.scoreboard_dialog.scoreboard_line", name=val))
            self._update_preview_for("scoreboard", self._scoreboard_source / val)

    def _update_preview_for(self, key: str, folder: Path) -> None:
        # The app's resolvers (cached PNGs under runtime/): TV logos decode the
        # logo from the pack's own .big (entry "2"), scoreboards the score bar
        # from overlay_N002.big (after the pack's own thumbnail); "default" is
        # the vanilla FSW folder there. Without them (a bare master), the
        # thumbnail lookup. self.app, not self.master: BaseDialog parents the
        # Toplevel to the app's window (master._window()), which has none.
        resolver_name = {"tvlogo": "_resolve_tvlogo_pack_preview",
                         "scoreboard": "_resolve_scoreboard_pack_preview"}.get(key, "")
        resolve = getattr(self.app, resolver_name, None) if resolver_name else None
        if callable(resolve):
            image_path = resolve(folder.name)
        else:
            image_path = resolve_asset_thumbnail_path(folder, key)
        self._update_preview_sb(key, image_path, self.tr("dialog.scoreboard_dialog.no_preview_for", name=folder.name))

    def _build_preview_sb(self, parent: tk.Misc, row: int, title: str, key: str, image_size: tuple[int, int] = (340, 180)) -> None:
        # tk.Label's -width/-height are character/line counts while showing
        # text (the "No preview" placeholder) but stop reserving enough room
        # once an image is configured on the same label, clipping it -- same
        # bug already fixed for the stadium preview in settings_editor.py's
        # _build_stadium_preview_box. Fix: give the wrapping frame a fixed
        # pixel height and grid_propagate(False) it, then let the preview
        # label fill that cell via sticky="nsew" instead of its own width/height.
        box_height = image_size[1] + 46
        frame = tk.Frame(parent, bg=self.card_soft, highlightthickness=1, highlightbackground="#243654", height=box_height)
        frame.grid(row=row, column=0, sticky="ew", pady=(0, 10))
        frame.grid_propagate(False)
        frame.grid_columnconfigure(0, weight=1)
        frame.grid_rowconfigure(1, weight=1)
        self._dark_label(frame, title, bg=self.card_soft, muted=True, font=("Bahnschrift", 10)).grid(row=0, column=0, sticky="w", padx=10, pady=(8, 4))
        preview = tk.Label(frame, text=self.tr("placeholder.no_preview"), bg=self.panel, fg=self.muted,
            anchor="center", justify="center", relief="flat")
        preview.grid(row=1, column=0, sticky="nsew", padx=10, pady=(0, 10))
        preview.image_size = image_size
        self._preview_labels[key] = preview

    def _update_preview_sb(self, key: str, image_path: "Path | None", fallback_text: str) -> None:
        label = self._preview_labels.get(key)
        if not label:
            return
        self._preview_images.pop(key, None)
        if image_path is None or not image_path.exists():
            label.configure(image="", text=fallback_text, compound="center")
            return
        try:
            image = Image.open(image_path).convert("RGBA")
            image.thumbnail(getattr(label, "image_size", (340, 180)))
            photo = ImageTk.PhotoImage(image)
        except Exception:
            label.configure(image="", text=fallback_text, compound="center")
            return
        self._preview_images[key] = photo
        label.configure(image=photo, text="", compound="center")


class MovieDialog(BaseDialog):
    def __init__(self, master: tk.Misc, exedir: Path, default_scope: str = "0") -> None:
        super().__init__(master, "dialog.assignment.title.movie")
        self._set_geometry(640, 620, 560, 520)
        self.scope_labels = {key: self.tr(label_key) for key, label_key in MOVIE_SCOPE_OPTIONS}
        self.scope_ids = {self.tr(label_key): key for key, label_key in MOVIE_SCOPE_OPTIONS}
        self.scope = tk.StringVar(value=self.scope_labels.get(default_scope, self.scope_labels["0"]))
        self.movie = tk.StringVar()
        self.movie_dir = exedir / "MoviesGBD"

        self.grid_columnconfigure(0, weight=1)
        self.grid_columnconfigure(1, weight=1)
        self.grid_rowconfigure(1, weight=1)

        ttk.Combobox(
            self,
            state="readonly",
            textvariable=self.scope,
            values=tuple(self.tr(label_key) for _, label_key in MOVIE_SCOPE_OPTIONS),
            style="Server16.TCombobox",
        ).grid(row=0, column=0, columnspan=2, sticky="ew", padx=12, pady=12)

        listbox = self._dark_listbox(self, exportselection=False, width=36, height=16, font=("Consolas", 10))
        listbox.grid(row=1, column=0, sticky="nsew", padx=(12, 6), pady=(0, 8))
        listbox.insert("end", "None")
        if self.movie_dir.exists():
            for directory in sorted(p for p in self.movie_dir.iterdir() if p.is_dir()):
                listbox.insert("end", directory.name)
        listbox.selection_set(0)
        self.movie.set("None")

        preview_wrap = tk.Frame(self, bg=self.card, highlightthickness=1, highlightbackground="#243654")
        preview_wrap.grid(row=1, column=1, sticky="nsew", padx=(6, 12), pady=(0, 8))
        self._dark_label(
            preview_wrap, self.tr("dialog.movie_preview.title"), bg=self.card, font=("Bahnschrift", 11, "bold")
        ).pack(anchor="w", padx=12, pady=(12, 6))
        self.preview_panel = MoviePreviewPanel(preview_wrap, self.app)
        self.preview_panel.pack(padx=12, pady=(0, 12))

        def _on_select(_event=None) -> None:
            selection = listbox.curselection()
            if not selection:
                return
            value = listbox.get(selection[0])
            self.movie.set(value)
            self._update_movie_preview(value)

        listbox.bind("<<ListboxSelect>>", _on_select)

        ttk.Button(
            self,
            text=self.tr("button.select_and_assign"),
            command=lambda: self.close_ok(
                {"selectedround": self.scope_ids.get(self.scope.get(), "0"), "Selectedmovie": self.movie.get()}
            ),
        ).grid(row=2, column=0, columnspan=2, sticky="ew", padx=12, pady=12)

    def _update_movie_preview(self, value: str) -> None:
        path = None
        if value and value != "None":
            candidate = self.movie_dir / value / "bootflowoutro.vp8"
            if candidate.exists():
                path = candidate
        self.preview_panel.set_movie(path)


class StadiumDialog(BaseDialog):
    POLICE_VALUES = tuple(str(i) for i in range(1, 11))

    def __init__(self, master: tk.Misc, exedir: Path, default_scope: str = "0") -> None:
        super().__init__(master, "dialog.assignment.title.stadium")
        self._set_geometry(1180, 760, 1060, 700)
        pitch_values = self._file_stems(self._first_existing(exedir / "FSW" / "Images" / "PitchMowPattern", exedir / "FSW" / "PitchMowPattern"))
        net_values = self._file_stems(self._first_existing(exedir / "FSW" / "Images" / "Nets", exedir / "FSW" / "Nets"))
        self.scope_labels = {key: self.tr(label_key) for key, label_key in STADIUM_SCOPE_OPTIONS}
        self.scope_ids = {self.tr(label_key): key for key, label_key in STADIUM_SCOPE_OPTIONS}
        self.scope = tk.StringVar(value=self.scope_labels.get(default_scope, self.tr(STADIUM_SCOPE_OPTIONS[0][1])))
        self.search_var = tk.StringVar()
        self.country_group_var = tk.StringVar()
        self.selectedpitch = tk.StringVar(value=pitch_values[0] if pitch_values else "0")
        self.selectednet = tk.StringVar(value=net_values[0] if net_values else "0")
        # Numeric ID, same convention as the settings.ini editor's Police combo
        # (settings_editor.py's SettingsSectionFrame._build_stadium_editor) --
        # previously this held the translated pattern name (e.g. "German"),
        # which looked inconsistent next to that editor showing plain "4".
        self.selectedpolice = tk.StringVar(value="1")
        # Model (shape, e.g. specificgoalpost_18_0.rx3) and texture/color
        # (e.g. specificnetsupportpost_0_0_textures.rx3) are independent,
        # separately selectable packs -- see StadiumRuntime.resolve_goalpost_sources.
        self.selectedgoalpost = tk.StringVar(value="None")
        self.selectedgoalposttexture = tk.StringVar(value="None")
        # [stadiumentrancecam]: a shared FSW/Camera/EntranceScene/<name>/ pack of
        # bcstadiumcams_176/261.dat -- see StadiumRuntime.resolve_entrance_cam_sources.
        self.selectedentrancecam = tk.StringVar(value="None")
        # [stadiumnetmesh]: a FSW/NetMesh/<name>/ goal net pattern pack -- see net_mesh.
        self.selectednetmesh = tk.StringVar(value="None")
        self.selectedstadium = tk.StringVar()
        # Which (comp, section) assignment targets this dialog session has
        # already pre-loaded the existing selection for (see
        # _reload_existing_selection_for_scope) -- seeded once per target so
        # switching scope back and forth doesn't clobber a selection the
        # user is actively editing, while still fixing the underlying bug
        # this exists for: reopening "Assign Stadium" to add one more
        # stadium to an already-multi-assigned team used to start from an
        # empty list, so Save silently replaced the whole existing
        # multi-stadium assignment with just whatever was freshly clicked.
        self._preloaded_targets: set[tuple[str, str]] = set()
        self._preview_images: dict[str, ImageTk.PhotoImage] = {}
        self._preview_labels: dict[str, tk.Label] = {}
        self._preview_frames: dict[str, tk.Frame] = {}
        self.stadium_source = exedir / "StadiumGBD"
        self.pitch_source = self._first_existing(exedir / "FSW" / "Images" / "PitchMowPattern", exedir / "FSW" / "PitchMowPattern")
        self.net_source = self._first_existing(exedir / "FSW" / "Images" / "Nets", exedir / "FSW" / "Nets")
        self.police_source = self._first_existing(exedir / "FSW" / "Images" / "Police", exedir / "FSW" / "Police")
        self._exedir = exedir
        self.goalpost_model_source = exedir / "FSW" / "Goalpost" / "GoalpostModel"
        self.goalpost_texture_source = exedir / "FSW" / "Goalpost" / "GoalpostColor"
        self.entrance_cam_source = exedir / "FSW" / "Camera" / "EntranceScene"
        self.net_mesh_source = exedir / "FSW" / "NetMesh"
        # Shared with the F12 Stadiums list (stadium_catalog): full country
        # names with legacy pack spellings merged, fuzzy search over stadium,
        # country and club. "None" stays first, outside the catalog.
        self._country_group_labels = {"All Countries": self.tr("dialog.stadium.all_countries")}
        self._catalog = build_catalog(
            discover_stadium_names(self.stadium_source), {}, self._dialog_team_names(), self.tr,
        )
        self._all_stadiums = ["None"] + [entry.name for entry in self._catalog]
        self._country_group_values = self._build_country_group_values(self._all_stadiums)
        self.country_group_var.set(self._country_group_values[0] if self._country_group_values else self.tr("dialog.stadium.all_countries"))
        self.grid_columnconfigure(0, weight=5)
        self.grid_columnconfigure(1, weight=4)
        self.grid_rowconfigure(1, weight=1)

        topbar = tk.Frame(self, bg=self.bg)
        topbar.grid(row=0, column=0, columnspan=2, sticky="ew", padx=14, pady=(14, 10))
        topbar.grid_columnconfigure(0, weight=1)
        self._dark_label(topbar, self.tr("dialog.stadium.top_title"), bg=self.bg, font=("Bahnschrift", 18, "bold")).grid(row=0, column=0, sticky="w")
        self._dark_label(
            topbar,
            self.tr("dialog.stadium.top_subtitle"),
            bg=self.bg,
            muted=True,
            font=("Bahnschrift", 10),
        ).grid(row=1, column=0, sticky="w", pady=(2, 0))

        left_card = self._card(self, self.tr("dialog.stadium.scope_card"), self.tr("dialog.stadium.scope_card_subtitle"))
        left_card.grid(row=1, column=0, sticky="nsew", padx=(14, 8), pady=(0, 14))
        left_card.pack_propagate(False)

        right_card = self._card(self, self.tr("dialog.stadium.visual_card"), self.tr("dialog.stadium.visual_card_subtitle"))
        right_card.grid(row=1, column=1, sticky="nsew", padx=(8, 14), pady=(0, 14))
        right_card.pack_propagate(False)

        left_body = tk.Frame(left_card, bg=self.card)
        left_body.pack(fill="both", expand=True, padx=14, pady=(0, 14))
        left_body.grid_columnconfigure(0, weight=1)
        left_body.grid_rowconfigure(3, weight=1)

        self._dark_label(left_body, self.tr("dialog.stadium.assignment_mode"), muted=True, font=("Bahnschrift", 10), anchor="w").grid(row=0, column=0, sticky="w")
        scope_combo = ttk.Combobox(
            left_body,
            state="readonly",
            textvariable=self.scope,
            values=tuple(self.tr(label_key) for _, label_key in STADIUM_SCOPE_OPTIONS),
            style="Server16.TCombobox",
        )
        scope_combo.grid(row=1, column=0, sticky="ew", pady=(6, 12))

        self.selection_hint = self._dark_label(left_body, self.tr("dialog.stadium.single_selection"), muted=True, font=("Bahnschrift", 10), anchor="w")
        self.selection_hint.grid(row=2, column=0, sticky="w", pady=(0, 8))

        self._dark_label(left_body, self.tr("dialog.stadium.search"), muted=True, font=("Bahnschrift", 10), anchor="w").grid(row=3, column=0, sticky="w")
        search_entry = ttk.Entry(left_body, textvariable=self.search_var, style="Server16.TEntry")
        search_entry.grid(row=4, column=0, sticky="ew", pady=(6, 10))
        search_entry.bind("<KeyRelease>", self._on_search_changed)
        search_entry.bind("<Return>", self._on_search_changed)

        self._dark_label(left_body, self.tr("dialog.stadium.country_group"), muted=True, font=("Bahnschrift", 10), anchor="w").grid(row=5, column=0, sticky="w")
        self.country_group_combo = ttk.Combobox(
            left_body,
            state="readonly",
            textvariable=self.country_group_var,
            values=self._country_group_values,
            style="Server16.TCombobox",
        )
        self.country_group_combo.grid(row=6, column=0, sticky="ew", pady=(6, 10))
        self.country_group_combo.bind("<<ComboboxSelected>>", self._on_country_group_changed)

        stadium_list_wrap = tk.Frame(left_body, bg=self.card)
        stadium_list_wrap.grid(row=3, column=0, sticky="nsew")
        stadium_list_wrap.grid_columnconfigure(0, weight=1)
        stadium_list_wrap.grid_rowconfigure(0, weight=1)

        self.stadiums = self._dark_listbox(stadium_list_wrap, exportselection=False, height=22, selectmode="browse", font=("Consolas", 10))
        for stadium_name in self._all_stadiums:
            self.stadiums.insert("end", stadium_name)
        stadium_scroll = ttk.Scrollbar(
            stadium_list_wrap,
            orient="vertical",
            command=self.stadiums.yview,
            style="Server16.Vertical.TScrollbar",
        )
        self.stadiums.configure(yscrollcommand=stadium_scroll.set)
        self.stadiums.grid(row=0, column=0, sticky="nsew")
        stadium_scroll.grid(row=0, column=1, sticky="ns", padx=(8, 0))
        self.stadiums.selection_set(0)
        self.selectedstadium.set("None")
        self.stadiums.bind("<<ListboxSelect>>", lambda _event: self._refresh_selection())
        self.scope.trace_add("write", lambda *_args: self._update_mode())

        right_wrap = tk.Frame(right_card, bg=self.card)
        right_wrap.pack(fill="both", expand=True, padx=14, pady=(0, 14))
        right_wrap.grid_columnconfigure(0, weight=1)
        right_wrap.grid_rowconfigure(0, weight=1)

        right_canvas = tk.Canvas(right_wrap, bg=self.card, highlightthickness=0, bd=0)
        right_scroll = ttk.Scrollbar(
            right_wrap,
            orient="vertical",
            command=right_canvas.yview,
            style="Server16.Vertical.TScrollbar",
        )
        right_body = tk.Frame(right_canvas, bg=self.card)
        right_body.grid_columnconfigure(0, weight=1)
        right_body.grid_rowconfigure(1, weight=1)
        right_body.grid_rowconfigure(2, weight=1)
        right_body.grid_rowconfigure(3, weight=1)
        right_body.bind(
            "<Configure>",
            lambda _event: right_canvas.configure(scrollregion=right_canvas.bbox("all")),
        )
        right_window = right_canvas.create_window((0, 0), window=right_body, anchor="nw")
        right_canvas.configure(yscrollcommand=right_scroll.set)
        right_canvas.grid(row=0, column=0, sticky="nsew")
        right_scroll.grid(row=0, column=1, sticky="ns", padx=(8, 0))
        right_canvas.bind(
            "<Configure>",
            lambda event: right_canvas.itemconfigure(right_window, width=event.width),
        )
        self._right_canvas = right_canvas
        self._right_body = right_body

        selected_card = tk.Frame(right_body, bg=self.card_soft, highlightthickness=1, highlightbackground="#243654")
        selected_card.grid(row=0, column=0, sticky="ew", pady=(0, 14))
        selected_card.grid_columnconfigure(0, weight=1)
        self._dark_label(selected_card, self.tr("dialog.stadium.current_selection"), bg=self.card_soft, muted=True, font=("Bahnschrift", 10)).grid(row=0, column=0, sticky="w", padx=12, pady=(10, 2))
        self.selection_value = self._dark_label(selected_card, "None", bg=self.card_soft, font=("Consolas", 11, "bold"), anchor="w", justify="left", wraplength=420)
        self.selection_value.grid(row=1, column=0, sticky="ew", padx=12, pady=(0, 10))
        # 3D preview of the (first) selected stadium pack, in its own window.
        make_preview3d_button(selected_card, self.app, self._preview_stadium_3d).grid(row=0, column=1, rowspan=2, padx=(0, 12))

        stadium_preview_row = tk.Frame(right_body, bg=self.card)
        stadium_preview_row.grid(row=1, column=0, sticky="nsew", pady=(0, 12))
        stadium_preview_row.grid_columnconfigure(0, weight=1)
        self._preview_frames["stadium"] = stadium_preview_row
        self._build_preview(stadium_preview_row, 0, self.tr("dialog.stadium.preview.stadium"), "stadium", image_size=(360, 220))

        preview_top = tk.Frame(right_body, bg=self.card)
        preview_top.grid(row=2, column=0, sticky="nsew")
        preview_top.grid_columnconfigure(0, weight=1)
        preview_top.grid_columnconfigure(1, weight=1)
        pitch_wrap = tk.Frame(preview_top, bg=self.card)
        pitch_wrap.grid(row=0, column=0, sticky="nsew", padx=(0, 6))
        pitch_wrap.grid_columnconfigure(0, weight=1)
        self._combo(pitch_wrap, 0, self.tr("dialog.stadium.pitch_pattern"), pitch_values, self.selectedpitch, self._on_pitch_changed, picker=lambda: self._pick_asset("pitch"))
        self._build_preview(pitch_wrap, 0, self.tr("dialog.stadium.preview.pitch"), "pitch", image_size=(155, 135), row=2)

        net_wrap = tk.Frame(preview_top, bg=self.card)
        net_wrap.grid(row=0, column=1, sticky="nsew", padx=(6, 0))
        net_wrap.grid_columnconfigure(0, weight=1)
        self._combo(net_wrap, 0, self.tr("dialog.stadium.net_pattern"), net_values, self.selectednet, self._on_net_changed, picker=lambda: self._pick_asset("net"))
        self._build_preview(net_wrap, 0, self.tr("dialog.stadium.preview.net"), "net", image_size=(155, 135), row=2)

        preview_bottom = tk.Frame(right_body, bg=self.card)
        preview_bottom.grid(row=3, column=0, sticky="nsew", pady=(12, 0))
        preview_bottom.grid_columnconfigure(0, weight=1)
        self._combo(
            preview_bottom,
            0,
            self.tr("dialog.stadium.police_pattern"),
            list(self.POLICE_VALUES),
            self.selectedpolice,
            self._on_police_changed,
            picker=lambda: self._pick_asset("police"),
        )
        self._build_preview(preview_bottom, 0, self.tr("dialog.stadium.preview.police"), "police", image_size=(360, 220), row=2)

        # Optional overrides, separate from GoalpostGBD/the police/pitch/net
        # triple above: [stadiumgoalpost] (model) and [stadiumgoalposttexture]
        # (net/post color), each keyed by stadium name (see
        # StadiumRuntime.resolve_goalpost_sources). "None" means no override
        # for that category -- vanilla for it, or (if BOTH stay "None") the
        # stadium keeps using its own bundled GoalpostGBD folder as a whole.
        # Side-by-side (like pitch_wrap/net_wrap above), not stacked, so both
        # previews sit at the same height.
        goalpost_row = tk.Frame(preview_bottom, bg=self.card)
        goalpost_row.grid(row=3, column=0, sticky="nsew", pady=(12, 0))
        goalpost_row.grid_columnconfigure(0, weight=1)
        goalpost_row.grid_columnconfigure(1, weight=1)

        goalpost_model_wrap = tk.Frame(goalpost_row, bg=self.card)
        goalpost_model_wrap.grid(row=0, column=0, sticky="nsew", padx=(0, 6))
        goalpost_model_wrap.grid_columnconfigure(0, weight=1)
        self._combo(
            goalpost_model_wrap,
            0,
            self.tr("dialog.stadium.goalpost_model"),
            self._folder_names(self.goalpost_model_source),
            self.selectedgoalpost,
            self._on_goalpost_model_changed,
            picker=lambda: self._pick_asset("goalpost"),
            preview3d=self._preview_goalpost_3d,
        )
        self._build_preview(goalpost_model_wrap, 0, self.tr("dialog.stadium.preview.goalpost_model"), "goalpost_model", image_size=(155, 135), row=2)

        goalpost_texture_wrap = tk.Frame(goalpost_row, bg=self.card)
        goalpost_texture_wrap.grid(row=0, column=1, sticky="nsew", padx=(6, 0))
        goalpost_texture_wrap.grid_columnconfigure(0, weight=1)
        self._combo(
            goalpost_texture_wrap,
            0,
            self.tr("dialog.stadium.goalpost_texture"),
            self._folder_names(self.goalpost_texture_source),
            self.selectedgoalposttexture,
            self._on_goalpost_texture_changed,
            picker=lambda: self._pick_asset("goalposttexture"),
            preview3d=self._preview_goalpost_3d,
        )
        self._build_preview(goalpost_texture_wrap, 0, self.tr("dialog.stadium.preview.goalpost_texture"), "goalpost_texture", image_size=(155, 135), row=2)

        # [stadiumnetmesh]: the goal net's hole pattern (see net_mesh), previewed by the
        # pack's own pattern image. Same two-column grid as goalpost_row.
        net_mesh_row = tk.Frame(preview_bottom, bg=self.card)
        net_mesh_row.grid(row=4, column=0, sticky="nsew", pady=(12, 0))
        net_mesh_row.grid_columnconfigure(0, weight=1)
        net_mesh_row.grid_columnconfigure(1, weight=1)
        net_mesh_wrap = tk.Frame(net_mesh_row, bg=self.card)
        net_mesh_wrap.grid(row=0, column=0, sticky="nsew", padx=(0, 6))
        net_mesh_wrap.grid_columnconfigure(0, weight=1)
        self._combo(
            net_mesh_wrap,
            0,
            self.tr("dialog.stadium.net_mesh"),
            self._folder_names(self.net_mesh_source),
            self.selectednetmesh,
            self._on_net_mesh_changed,
            picker=lambda: self._pick_asset("netmesh"),
        )
        self._build_preview(net_mesh_wrap, 0, self.tr("dialog.stadium.preview.net_mesh"), "net_mesh", image_size=(155, 135), row=2)

        # Same two-column grid as goalpost_row so the combo and preview line up with theirs.
        # The preview is the pack's optional static preview.<ext> (same convention as
        # GoalpostModel); the right-hand column holds the priority note (pack vs. the
        # stadium's own camera).
        entrance_cam_row = tk.Frame(preview_bottom, bg=self.card)
        entrance_cam_row.grid(row=5, column=0, sticky="nsew", pady=(12, 0))
        entrance_cam_row.grid_columnconfigure(0, weight=1)
        entrance_cam_row.grid_columnconfigure(1, weight=1)
        entrance_cam_wrap = tk.Frame(entrance_cam_row, bg=self.card)
        entrance_cam_wrap.grid(row=0, column=0, sticky="nsew", padx=(0, 6))
        entrance_cam_wrap.grid_columnconfigure(0, weight=1)
        self._combo(
            entrance_cam_wrap,
            0,
            self.tr("dialog.stadium.entrance_cam"),
            self._folder_names(self.entrance_cam_source),
            self.selectedentrancecam,
            self._on_entrance_cam_changed,
            picker=lambda: self._pick_asset("entrancecam"),
        )
        self._build_preview(entrance_cam_wrap, 0, self.tr("dialog.stadium.preview.entrance_cam"), "entrance_cam", image_size=(155, 135), row=2)
        self._dark_label(
            entrance_cam_row,
            self.tr("dialog.stadium.entrance_cam_hint"),
            muted=True,
            font=("Bahnschrift", 9),
            anchor="nw",
            justify="left",
            wraplength=200,
        ).grid(row=0, column=1, sticky="nw", padx=(6, 0))

        # <MouseWheel> only fires on the exact widget under the cursor, not
        # its ancestors -- binding just right_canvas/right_body (as before)
        # left the wheel dead over almost the whole panel, since that's
        # covered by descendant labels/combos/frames. Bind every descendant
        # too, now that the full subtree exists (Listbox instances are
        # skipped so the left-panel stadium list, if ever nested in here,
        # keeps its own native per-widget wheel scrolling instead of being
        # hijacked into scrolling this canvas).
        self._bind_mousewheel_recursive(self._right_canvas, scroll_callback=lambda steps: self._right_canvas.yview_scroll(steps, "units"))

        action_bar = tk.Frame(self, bg=self.bg)
        action_bar.grid(row=2, column=0, columnspan=2, sticky="ew", padx=14, pady=(0, 14))
        action_bar.grid_columnconfigure(0, weight=1)
        ttk.Button(action_bar, text=self.tr("button.select_and_assign"), command=self._submit).grid(row=0, column=0, sticky="ew")
        self._ui_ready = True
        self._update_mode()
        self._update_stadium_preview()
        self._on_pitch_changed()
        self._on_net_changed()
        self._on_police_changed()
        self._on_goalpost_model_changed()
        self._on_goalpost_texture_changed()
        self._on_net_mesh_changed()
        self._on_entrance_cam_changed()

    def _combo(self, parent: tk.Misc, row: int, label: str, values: list[str], variable: tk.StringVar, callback=None, picker=None, preview3d=None) -> None:
        """`picker`, when given, puts the small grid-picker button right of the
        combo (see _pick_asset); `preview3d` adds the "3D" button after it."""
        self._dark_label(parent, label, muted=True, font=("Bahnschrift", 10), anchor="w").grid(row=row, column=0, sticky="w", pady=(0 if row == 0 else 12, 0))
        # With a picker the combo shares its grid cell with the button through a
        # wrapper frame, so the parent's single-column layout stays as it was.
        host = parent
        if picker is not None or preview3d is not None:
            host = tk.Frame(parent, bg=self.card)
            host.grid(row=row + 1, column=0, sticky="ew", pady=(6, 0))
            host.grid_columnconfigure(0, weight=1)
        combo = ttk.Combobox(
            host,
            state="readonly",
            textvariable=variable,
            values=values or ["0"],
            style="Server16.TCombobox",
        )
        if host is parent:
            combo.grid(row=row + 1, column=0, sticky="ew", pady=(6, 0))
        else:
            combo.grid(row=0, column=0, sticky="ew")
            if picker is not None:
                make_picker_button(host, self.app, picker).grid(row=0, column=1, padx=(6, 0))
            if preview3d is not None:
                make_preview3d_button(host, self.app, preview3d).grid(row=0, column=2, padx=(6, 0))
        if callback is not None:
            combo.bind("<<ComboboxSelected>>", callback)

    def _asset_picker_setup(self, field: str):
        """(variable, label translation key, grid items, refresh callback) for one
        of the visual-asset combos -- the same option lists and preview
        locations those combos and their preview boxes already use. The refresh
        callback is what <<ComboboxSelected>> would have run: setting a
        StringVar programmatically doesn't fire that event, so a pick made in
        the grid has to invoke it by hand to update the preview box."""
        if field == "police":
            items = png_items(self.POLICE_VALUES, self.police_source)
            return self.selectedpolice, "dialog.stadium.police_pattern", items, self._on_police_changed
        if field == "pitch":
            items = png_items(self._file_stems(self.pitch_source), self.pitch_source)
            return self.selectedpitch, "dialog.stadium.pitch_pattern", items, self._on_pitch_changed
        if field == "net":
            items = png_items(self._file_stems(self.net_source), self.net_source)
            return self.selectednet, "dialog.stadium.net_pattern", items, self._on_net_changed
        if field == "goalpost":
            items = goalpost_model_items(self.goalpost_model_source, self._folder_names(self.goalpost_model_source))
            return self.selectedgoalpost, "dialog.stadium.goalpost_model", items, self._on_goalpost_model_changed
        if field == "goalposttexture":
            items = goalpost_texture_items(
                self.goalpost_texture_source, self._folder_names(self.goalpost_texture_source), self.app.stadium_runtime,
            )
            return self.selectedgoalposttexture, "dialog.stadium.goalpost_texture", items, self._on_goalpost_texture_changed
        if field == "netmesh":
            items = net_mesh_items(self.net_mesh_source, self._folder_names(self.net_mesh_source))
            return self.selectednetmesh, "dialog.stadium.net_mesh", items, self._on_net_mesh_changed
        if field == "entrancecam":
            # Same preview.<ext>-inside-the-pack convention as GoalpostModel.
            items = goalpost_model_items(self.entrance_cam_source, self._folder_names(self.entrance_cam_source))
            return self.selectedentrancecam, "dialog.stadium.entrance_cam", items, self._on_entrance_cam_changed
        raise ValueError(f"no asset picker for stadium field {field!r}")

    def _pick_asset(self, field: str) -> None:
        """Opens the preview grid for one of this dialog's visual-asset combos
        and applies the choice (cancelling leaves the field untouched)."""
        # Imported here, not at module level: asset_grid_picker_dialog subclasses
        # BaseDialog from this module, so a top-level import would be circular.
        from .asset_grid_picker_dialog import AssetGridPickerDialog

        variable, label_key, items, on_changed = self._asset_picker_setup(field)
        picker = AssetGridPickerDialog(self.app, self.tr(label_key), items, current=variable.get().strip())
        self.wait_window(picker)
        if not self.winfo_exists():
            return  # this dialog was closed while the picker was open
        # This dialog is modal too (BaseDialog grabs input), and Tk does not hand
        # the grab back when the picker that took it over is destroyed -- retake
        # it, or the main window becomes clickable again beneath this open dialog.
        try:
            self.grab_set()
        except tk.TclError:
            pass
        if picker.result is not None:
            variable.set(picker.result)
            if on_changed is not None:
                on_changed()

    def _bind_mousewheel_target(self, *widgets: tk.Misc, scroll_callback) -> None:
        def on_mousewheel(event):
            if event.delta == 0:
                return "break"
            scroll_callback(int(-1 * (event.delta / 120)))
            return "break"

        for widget in widgets:
            widget.bind("<MouseWheel>", on_mousewheel)

    def _bind_mousewheel_recursive(self, widget: tk.Misc, scroll_callback) -> None:
        """Like _bind_mousewheel_target, but walks the whole already-built
        subtree instead of a fixed widget list -- <MouseWheel> only ever
        fires on the exact widget directly under the cursor, so binding just
        a scrollable canvas/body leaves the wheel dead over any of its many
        descendant labels/combos/frames, which is most of the visible area.
        Skips tk.Listbox so a listbox with its own many rows (e.g. this
        dialog's own stadium picker) keeps its native per-widget wheel
        scrolling instead of being hijacked into scrolling this canvas.
        Call once, after the full subtree already exists -- widgets added
        later won't be covered."""
        if isinstance(widget, tk.Listbox):
            return
        self._bind_mousewheel_target(widget, scroll_callback=scroll_callback)
        for child in widget.winfo_children():
            self._bind_mousewheel_recursive(child, scroll_callback)

    def _file_stems(self, folder: Path) -> list[str]:
        if not folder.exists():
            return ["0"]
        return [item.stem for item in sorted(folder.iterdir()) if item.is_file()]

    def _folder_names(self, folder: Path) -> list[str]:
        names = ["None"]
        if folder.exists():
            names.extend(sorted(item.name for item in folder.iterdir() if item.is_dir()))
        return names

    def _dialog_team_names(self) -> dict[str, str]:
        team_db = getattr(getattr(self, "app", None), "team_db", None)
        teams = getattr(team_db, "team_cache", None)
        return dict(teams) if isinstance(teams, dict) else {}

    def _build_country_group_values(self, stadium_names: list[str]) -> list[str]:
        wanted = set(stadium_names)
        # No flags in a ttk.Combobox: resources_dir only feeds CountryChip.flag.
        chips = country_chips([e for e in self._catalog if e.name in wanted], self.tr, Path("."))
        values = [f"{self.tr('dialog.stadium.all_countries')} ({chips[0].count})"]
        self._country_group_labels = {"All Countries": values[0]}
        for chip in chips[1:]:
            label = f"{chip.label} ({chip.count})"
            self._country_group_labels[chip.group] = label
            values.append(label)
        return values

    def _selected_country_group(self) -> str:
        current = self.country_group_var.get().strip()
        if not current:
            self.country_group_var.set(self._country_group_labels["All Countries"])
            return "All Countries"
        for code, label in self._country_group_labels.items():
            if current == label:
                return code
        if current == "All Countries":
            return "All Countries"
        self.country_group_var.set(self._country_group_labels["All Countries"])
        return "All Countries"

    def _on_search_changed(self, _event=None) -> str | None:
        self._refresh_stadium_list()
        return None

    def _on_country_group_changed(self, _event=None) -> str | None:
        if self.search_var.get():
            self.search_var.set("")
        self._refresh_stadium_list()
        return None

    def _refresh_stadium_list(self) -> None:
        if not self._ui_ready or not hasattr(self, "stadiums"):
            return
        previous_selection = self._selected_stadium_names()
        selected_name = previous_selection[0] if previous_selection else self.selectedstadium.get() or "None"
        query = self.search_var.get().strip()
        selected_group = self._selected_country_group()
        group = None if selected_group == "All Countries" else selected_group
        filtered = ["None"] if group is None and not query else []
        filtered.extend(entry.name for entry in filter_catalog(self._catalog, query, group))
        if not filtered:
            filtered = ["None"]
        self.stadiums.delete(0, "end")
        for name in filtered:
            self.stadiums.insert("end", name)
        target_name = selected_name if selected_name in filtered else filtered[0]
        index = filtered.index(target_name)
        self.stadiums.selection_set(index)
        self.stadiums.activate(index)
        self.stadiums.see(index)
        self.selectedstadium.set(target_name)
        self._update_selection_summary()
        self._update_stadium_preview()

    def _selected_stadium_names(self) -> list[str]:
        if not hasattr(self, "stadiums"):
            return []
        selected = [self.stadiums.get(i) for i in self.stadiums.curselection()]
        if selected:
            return selected
        try:
            active_name = self.stadiums.get("active")
        except Exception:
            active_name = ""
        fallback = self.selectedstadium.get().strip()
        if active_name:
            return [active_name]
        if fallback:
            return [fallback]
        return []

    def _first_existing(self, *paths: Path) -> Path:
        for path in paths:
            if path.exists():
                return path
        return paths[0]

    def _update_mode(self) -> None:
        scope_id = self.scope_ids.get(self.scope.get(), "0")
        mode = "extended" if scope_id in {"2", "3", "4"} else "browse"
        self.stadiums.configure(selectmode=mode)
        self.selection_hint.configure(text=self.tr("dialog.stadium.multiple_selection") if mode == "extended" else self.tr("dialog.stadium.single_selection"))
        self._reload_existing_selection_for_scope(scope_id)
        self._update_selection_summary()

    def _resolve_existing_assignment_target(self, scope_id: str) -> tuple[str, str] | tuple[None, None]:
        """Same scope -> (comp id, ini section) mapping assign_stadium() uses
        to decide where to write (assignment_runtime.py) -- scopes 0/2 both
        target the Home Team's [stadium] key, 1/3 both target the Round's
        [comp] key, so "Home Team" and "Multiple Home Team" (etc.) are really
        two different UIs over the SAME underlying entry, not separate data."""
        app = self.app
        mapping = {
            "0": (getattr(app, "HID", "") or "", "stadium"),
            "1": (getattr(app, "TOURROUNDID", "") or "", "comp"),
            "2": (getattr(app, "HID", "") or "", "stadium"),
            "3": (getattr(app, "TOURROUNDID", "") or "", "comp"),
            "4": (getattr(app, "TOURNAME", "") or "", "comp"),
        }
        comp, section = mapping.get(scope_id, ("", ""))
        return (comp, section) if comp else (None, None)

    def _reload_existing_selection_for_scope(self, scope_id: str) -> None:
        comp, section = self._resolve_existing_assignment_target(scope_id)
        if not comp or not section:
            return
        target = (comp, section)
        if target in self._preloaded_targets:
            return  # already seeded this dialog session -- don't stomp an in-progress edit
        self._preloaded_targets.add(target)
        if not self.app.settings_ini.key_exists(comp, section):
            return
        raw_value = self.app.settings_ini.read(comp, section)
        stadiums, police, pitch, net = StadiumRuntime._parse_assignment(raw_value)
        if not stadiums:
            return
        self.stadiums.selection_clear(0, "end")
        names_in_list = [self.stadiums.get(i) for i in range(self.stadiums.size())]
        first_index = None
        for name in stadiums:
            if name in names_in_list:
                index = names_in_list.index(name)
                self.stadiums.selection_set(index)
                if first_index is None:
                    first_index = index
        if first_index is not None:
            self.stadiums.activate(first_index)
            self.stadiums.see(first_index)
        self.selectedstadium.set(stadiums[0])
        if police:
            self.selectedpolice.set(police)
        if pitch:
            self.selectedpitch.set(pitch)
        if net:
            self.selectednet.set(net)
        # [stadiumgoalpost]/[stadiumgoalposttexture] are separate sections
        # keyed by stadium name (see StadiumRuntime.resolve_goalpost_sources),
        # not part of this comma-joined value -- same "first assigned
        # stadium's own values" accepted limitation _parse_assignment's own
        # docstring already notes for police/pitch/net above.
        if self.app.settings_ini.key_exists(stadiums[0], "stadiumgoalpost"):
            existing_goalpost = self.app.settings_ini.read(stadiums[0], "stadiumgoalpost").strip()
            self.selectedgoalpost.set(existing_goalpost or "None")
        if self.app.settings_ini.key_exists(stadiums[0], "stadiumgoalposttexture"):
            existing_texture = self.app.settings_ini.read(stadiums[0], "stadiumgoalposttexture").strip()
            self.selectedgoalposttexture.set(existing_texture or "None")
        if self.app.settings_ini.key_exists(stadiums[0], "stadiumentrancecam"):
            existing_entrance_cam = self.app.settings_ini.read(stadiums[0], "stadiumentrancecam").strip()
            self.selectedentrancecam.set(existing_entrance_cam or "None")
        if self.app.settings_ini.key_exists(stadiums[0], "stadiumnetmesh"):
            existing_net_mesh = self.app.settings_ini.read(stadiums[0], "stadiumnetmesh").strip()
            self.selectednetmesh.set(existing_net_mesh or "None")
        # .set() alone doesn't fire <<ComboboxSelected>> -- refresh the
        # override previews explicitly, same as pitch/net/police already
        # need to right after this same preload elsewhere in this class.
        if getattr(self, "_ui_ready", False):
            self._on_goalpost_model_changed()
            self._on_goalpost_texture_changed()
            self._on_net_mesh_changed()
            self._on_entrance_cam_changed()
        self._update_stadium_preview()

    def _refresh_selection(self) -> None:
        selected = [self.stadiums.get(i) for i in self.stadiums.curselection()]
        scope_id = self.scope_ids.get(self.scope.get(), "0")
        if selected and scope_id not in {"2", "3", "4"}:
            self.selectedstadium.set(selected[0])
        self._update_selection_summary()
        self._update_stadium_preview()

    def _update_selection_summary(self) -> None:
        selected = [self.stadiums.get(i) for i in self.stadiums.curselection()]
        if not selected:
            text = "None"
        elif len(selected) == 1:
            text = selected[0]
        else:
            text = ", ".join(selected[:6])
            if len(selected) > 6:
                text += f" ... (+{len(selected) - 6})"
        self.selection_value.configure(text=text)

    def _open_preview_3d(self, target) -> None:
        """Opens the 3D preview window (its own process, see rx3_preview), or
        says there is nothing to show for the current selection."""
        if not rx3_preview.launch(self.app, target):
            messagebox.showinfo(self.tr("message.preview_3d"), self.tr("message.preview_3d.nothing"), parent=self)

    def _preview_stadium_3d(self) -> None:
        selected = [self.stadiums.get(i) for i in self.stadiums.curselection()]
        name = next((n for n in selected if n and n != "None"), "")
        # The grass, net and goals chosen in this dialog, assigned already or not.
        picks = rx3_preview.Picks(self.selectedpitch.get().strip(), self.selectednet.get().strip(), self.selectedgoalpost.get().strip(),
                                  self.selectedgoalposttexture.get().strip(), self.selectednetmesh.get().strip())
        self._open_preview_3d(rx3_preview.stadium_target(self.app, name, picks))

    def _preview_goalpost_3d(self) -> None:
        # Model and color are previewed together, as they are installed together.
        self._open_preview_3d(rx3_preview.goalpost_target(self._exedir, self.selectedgoalpost.get(), self.selectedgoalposttexture.get()))

    def _resolve_stadium_preview_path(self, stadium_name: str) -> Path | None:
        return resolve_stadium_preview_path(self.stadium_source, stadium_name)

    def _build_preview(
        self,
        parent: tk.Misc,
        column: int,
        title: str,
        key: str,
        image_size: tuple[int, int] = (280, 220),
        row: int = 0,
    ) -> None:
        # A tk.Label's -width/-height are character/line counts while it's
        # showing the "No preview" placeholder text, but once an image is
        # configured onto the same label those same numbers stop reserving
        # enough room and the image renders clipped -- confirmed live, this
        # was cropping every preview in this dialog down to ~60px tall.
        # Sidestep it: give the wrapping frame a fixed pixel size (image_size
        # plus room for the title + padding) and grid_propagate(False) it, so
        # the frame's size is guaranteed independent of whether the label is
        # currently showing placeholder text or the real thumbnail.
        box_width = image_size[0] + 24
        box_height = image_size[1] + 60
        frame = tk.Frame(
            parent,
            bg=self.card_soft,
            highlightthickness=1,
            highlightbackground="#243654",
            width=box_width,
            height=box_height,
        )
        frame.grid(row=row, column=column, padx=(0 if column == 0 else 6, 0), sticky="nsew")
        frame.grid_propagate(False)
        frame.grid_columnconfigure(0, weight=1)
        frame.grid_rowconfigure(1, weight=1)
        self._dark_label(frame, title, bg=self.card_soft, muted=True, font=("Bahnschrift", 10)).grid(row=0, column=0, sticky="w", padx=10, pady=(10, 6))
        preview = tk.Label(
            frame,
            text=self.tr("placeholder.no_preview"),
            bg=self.panel,
            fg=self.muted,
            anchor="center",
            justify="center",
            relief="flat",
        )
        preview.grid(row=1, column=0, sticky="nsew", padx=10, pady=(0, 10))
        preview.image_size = image_size
        self._preview_labels[key] = preview

    def _update_preview(self, key: str, image_path: Path | None, fallback_text: str) -> None:
        label = self._preview_labels[key]
        self._preview_images.pop(key, None)
        if image_path is None or not image_path.exists():
            label.configure(image="", text=fallback_text, compound="center")
            return
        try:
            image = Image.open(image_path).convert("RGBA")
            image.thumbnail(getattr(label, "image_size", (280, 220)))
            photo = ImageTk.PhotoImage(image)
        except Exception:
            label.configure(image="", text=fallback_text, compound="center")
            return
        self._preview_images[key] = photo
        label.configure(image=photo, text="", compound="center")

    def _update_stadium_preview(self) -> None:
        selected = [self.stadiums.get(i) for i in self.stadiums.curselection()]
        stadium_name = next((name for name in selected if name and name != "None"), "")
        image_path = self._resolve_stadium_preview_path(stadium_name)
        if image_path is None and stadium_name:
            image_path = stadium_preview_fallback_path()
        preview_frame = self._preview_frames.get("stadium")
        if preview_frame is not None:
            if image_path is None:
                preview_frame.grid_remove()
            else:
                preview_frame.grid()
        fallback = stadium_name if stadium_name else self.tr("placeholder.no_stadium_preview")
        self._update_preview("stadium", image_path, fallback)

    def _on_pitch_changed(self, _event=None) -> None:
        image_path = self.pitch_source / f"{self.selectedpitch.get()}.png"
        self._update_preview("pitch", image_path, self.tr("dialog.stadium.pitch_value", value=self.selectedpitch.get() or "-"))

    def _on_net_changed(self, _event=None) -> None:
        image_path = self.net_source / f"{self.selectednet.get()}.png"
        self._update_preview("net", image_path, self.tr("dialog.stadium.net_value", value=self.selectednet.get() or "-"))

    def _on_police_changed(self, _event=None) -> None:
        police_id = self.selectedpolice.get().strip() or "1"
        image_path = self.police_source / f"{police_id}.png"
        self._update_preview("police", image_path, police_id)

    def _on_goalpost_model_changed(self, _event=None) -> None:
        # Static image, unlike the texture side below -- see the "preview"
        # convention documented on resolve_goalpost_model_preview_path.
        name = self.selectedgoalpost.get().strip()
        image_path = resolve_goalpost_model_preview_path(self.goalpost_model_source, name) if name and name != "None" else None
        self._update_preview("goalpost_model", image_path, self.tr("placeholder.no_preview"))

    def _on_entrance_cam_changed(self, _event=None) -> None:
        # Same static preview.<ext>-inside-the-pack convention as the goalpost model.
        name = self.selectedentrancecam.get().strip()
        image_path = resolve_goalpost_model_preview_path(self.entrance_cam_source, name) if name and name != "None" else None
        self._update_preview("entrance_cam", image_path, self.tr("placeholder.no_preview"))

    def _on_net_mesh_changed(self, _event=None) -> None:
        image_path = resolve_net_mesh_preview_path(self.net_mesh_source, self.selectednetmesh.get().strip())
        self._update_preview("net_mesh", image_path, self.tr("placeholder.no_preview"))

    def _on_goalpost_texture_changed(self, _event=None) -> None:
        # Unlike every other preview in this dialog (all plain image files),
        # a GoalpostColor pack has no preview image convention -- the
        # preview is rendered from the pack's own .rx3 texture via the
        # 32-bit FifaLibrary bridge (StadiumRuntime.
        # render_goalpost_texture_preview), so this has to run off the UI
        # thread and guard against a newer selection superseding a still-
        # running render, same pattern app_ui.py's Kit Mixer preview uses.
        name = self.selectedgoalposttexture.get().strip()
        self._goalpost_texture_preview_generation = getattr(self, "_goalpost_texture_preview_generation", 0) + 1
        generation = self._goalpost_texture_preview_generation
        if not name or name == "None":
            self._update_preview("goalpost_texture", None, self.tr("placeholder.no_preview"))
            return
        source_rx3 = resolve_goalpost_texture_rx3_path(self.goalpost_texture_source, name)
        if source_rx3 is None:
            self._update_preview("goalpost_texture", None, self.tr("placeholder.no_preview"))
            return
        self._update_preview("goalpost_texture", None, self.tr("dialog.kitmix.loading"))

        def worker() -> None:
            try:
                png_path = self.app.stadium_runtime.render_goalpost_texture_preview(source_rx3, cache_key=name)
                error = None
            except Exception as exc:  # noqa: BLE001 - surfaced as a preview placeholder
                png_path, error = None, exc
            self.after(0, lambda: self._apply_goalpost_texture_preview_result(generation, png_path, error))

        threading.Thread(target=worker, daemon=True).start()

    def _apply_goalpost_texture_preview_result(self, generation: int, png_path, error) -> None:
        if getattr(self, "_goalpost_texture_preview_generation", 0) != generation:
            return  # a newer selection superseded this one while the worker ran
        if error is not None or png_path is None:
            self._update_preview("goalpost_texture", None, self.tr("dialog.kitmix.preview_error"))
            return
        self._update_preview("goalpost_texture", png_path, self.tr("dialog.kitmix.preview_error"))

    def _submit(self) -> None:
        selected = [self.stadiums.get(i) for i in self.stadiums.curselection()]
        police_id = self.selectedpolice.get().strip() or "1"
        payload = {
            "selectedround": self.scope_ids.get(self.scope.get(), "0"),
            "Selectedstadium": selected[0] if selected else "",
            "multistadium": selected,
            "selectedpitch": self.selectedpitch.get(),
            "selectednet": self.selectednet.get(),
            "selectedpolice": police_id,
            "selectedgoalpost": self.selectedgoalpost.get(),
            "selectedgoalposttexture": self.selectedgoalposttexture.get(),
            "selectedentrancecam": self.selectedentrancecam.get(),
            "selectednetmesh": self.selectednetmesh.get(),
        }
        self.close_ok(payload)


class ExcludeDialog(BaseDialog):
    def __init__(self, master: tk.Misc) -> None:
        super().__init__(master, "dialog.assignment.title.exclude")
        ttk.Button(self, text=self.tr("button.comp_id"), command=lambda: self.close_ok("COMP ID")).pack(fill="x", padx=12, pady=8)
        ttk.Button(self, text=self.tr("button.comp_round_id"), command=lambda: self.close_ok("COMP ROUND ID")).pack(fill="x", padx=12, pady=(0, 12))


class SectionPickerDialog(BaseDialog):
    """Checkbox list of settings.ini sections ('blocks'), shared by the export and import
    settings flows. `confirm_key` closes the dialog with the list of checked section names."""

    def __init__(
        self,
        master: tk.Misc,
        title_key: str,
        subtitle_key: str,
        sections: list[str],
        section_counts: dict[str, int],
        confirm_key: str,
    ) -> None:
        super().__init__(master, title_key)
        self._set_geometry(460, 560, 400, 420)
        self.section_vars: dict[str, tk.BooleanVar] = {}
        self._suspend_sync = False

        self._dark_label(
            self,
            self.tr(subtitle_key),
            bg=self.bg,
            muted=True,
            font=("Bahnschrift", 10),
            wraplength=420,
            justify="left",
            anchor="w",
        ).pack(fill="x", padx=16, pady=(16, 8))

        self.all_var = tk.BooleanVar(value=True)
        self._themed_checkbutton(
            self,
            text=self.tr("dialog.settings_io.all"),
            variable=self.all_var,
            bg=self.bg,
            command=self._toggle_all,
        ).pack(anchor="w", padx=16, pady=(0, 6))

        tk.Frame(self, bg="#22314b", height=1).pack(fill="x", padx=16, pady=(0, 8))

        list_card = tk.Frame(self, bg=self.card, highlightthickness=1, highlightbackground="#243654")
        list_card.pack(fill="both", expand=True, padx=16, pady=(0, 12))

        canvas = tk.Canvas(list_card, bg=self.card, highlightthickness=0, bd=0)
        scroll = ttk.Scrollbar(list_card, orient="vertical", command=canvas.yview, style="Server16.Vertical.TScrollbar")
        body = tk.Frame(canvas, bg=self.card)
        body.bind("<Configure>", lambda _e: canvas.configure(scrollregion=canvas.bbox("all")))
        window = canvas.create_window((0, 0), window=body, anchor="nw")
        canvas.configure(yscrollcommand=scroll.set)
        canvas.pack(side="left", fill="both", expand=True, padx=(8, 0), pady=8)
        scroll.pack(side="right", fill="y", padx=(0, 8), pady=8)
        canvas.bind("<Configure>", lambda e: canvas.itemconfigure(window, width=e.width))

        for section in sections:
            var = tk.BooleanVar(value=True)
            self.section_vars[section] = var
            var.trace_add("write", self._sync_all_checkbox)
            row = tk.Frame(body, bg=self.card)
            row.pack(fill="x", padx=8, pady=3)
            self._themed_checkbutton(row, text=f"[{section}]", variable=var, bg=self.card).pack(side="left")
            count = section_counts.get(section, 0)
            self._dark_label(
                row,
                self.tr("dialog.editor.entries_count", count=count),
                bg=self.card,
                muted=True,
                font=("Bahnschrift", 9),
            ).pack(side="right")

        # A plain widget-level bind("<MouseWheel>") only fires when the cursor is
        # directly over that widget — since the checkbox rows fill nearly all of
        # `body`'s visible area, binding just canvas/body left almost nowhere for
        # the event to land on. Bind every descendant instead so the wheel works
        # no matter which row/checkbox/label is under the cursor.
        self._bind_mousewheel_recursive(canvas, canvas)
        self._bind_mousewheel_recursive(body, canvas)

        action_bar = tk.Frame(self, bg=self.bg)
        action_bar.pack(fill="x", padx=16, pady=(0, 16))
        ttk.Button(action_bar, text=self.tr(confirm_key), command=self._confirm).pack(fill="x")

    def _themed_checkbutton(self, parent: tk.Misc, text: str, variable: tk.BooleanVar, bg: str, command=None) -> tk.Checkbutton:
        return tk.Checkbutton(
            parent,
            text=text,
            variable=variable,
            command=command,
            bg=bg,
            activebackground=bg,
            fg=self.fg,
            selectcolor=self.panel,
            activeforeground=self.fg,
            relief="flat",
            bd=0,
            cursor="hand2",
            highlightthickness=0,
            font=("Bahnschrift", 10),
        )

    def _bind_mousewheel_recursive(self, widget: tk.Misc, canvas: tk.Canvas) -> None:
        def on_mousewheel(event):
            if event.delta == 0:
                return "break"
            canvas.yview_scroll(int(-1 * (event.delta / 120)), "units")
            return "break"

        widget.bind("<MouseWheel>", on_mousewheel)
        for child in widget.winfo_children():
            self._bind_mousewheel_recursive(child, canvas)

    def _toggle_all(self) -> None:
        value = self.all_var.get()
        self._suspend_sync = True
        try:
            for var in self.section_vars.values():
                var.set(value)
        finally:
            self._suspend_sync = False

    def _sync_all_checkbox(self, *_args) -> None:
        if self._suspend_sync or not self.section_vars:
            return
        self.all_var.set(all(var.get() for var in self.section_vars.values()))

    def _confirm(self) -> None:
        selected = [section for section, var in self.section_vars.items() if var.get()]
        if not selected:
            messagebox.showwarning(self.tr("message.settings_io"), self.tr("message.settings_io.select_one"))
            return
        self.close_ok(selected)


class ImportModeDialog(BaseDialog):
    """Shown right after SectionPickerDialog in the settings-import flow, once the user has
    picked which sections to import. Asks whether each selected section should be replaced
    wholesale (old keys the import doesn't mention are removed) or merged (only keys currently
    missing are added; existing values are never touched). `close_ok` receives "replace" or
    "merge"."""

    def __init__(self, master: tk.Misc, section_count: int) -> None:
        super().__init__(master, "dialog.settings_io.mode_title")
        self._set_geometry(420, 300, 380, 280)

        self._dark_label(
            self,
            self.tr("dialog.settings_io.mode_subtitle", count=section_count),
            bg=self.bg,
            muted=True,
            font=("Bahnschrift", 10),
            wraplength=380,
            justify="left",
            anchor="w",
        ).pack(fill="x", padx=16, pady=(16, 12))

        def _option(button_key: str, desc_key: str, mode: str) -> None:
            frame = tk.Frame(self, bg=self.card, highlightthickness=1, highlightbackground="#243654")
            frame.pack(fill="x", padx=16, pady=(0, 10))
            ttk.Button(frame, text=self.tr(button_key), command=lambda: self.close_ok(mode)).pack(fill="x", padx=10, pady=(10, 4))
            self._dark_label(
                frame,
                self.tr(desc_key),
                bg=self.card,
                muted=True,
                font=("Bahnschrift", 9),
                wraplength=350,
                justify="left",
                anchor="w",
            ).pack(fill="x", padx=10, pady=(0, 10))

        _option("dialog.settings_io.mode_replace", "dialog.settings_io.mode_replace_desc", "replace")
        _option("dialog.settings_io.mode_merge", "dialog.settings_io.mode_merge_desc", "merge")


class StadiumPreviewBatchDialog(BaseDialog):
    """STADIUM BAY "Generate previews": renders a preview image for the ticked
    StadiumGBD packs from their 3D models (rx3_preview.PreviewBatch, its own
    process). Not modal, so the server stays usable during a long run.

    The list ticks the stadiums without a preview by default; the search box
    filters it and "Select all" ticks/unticks what is shown. A ticked stadium
    that already has a preview (often the pack author's) is only re-rendered
    with "replace existing" on. `on_finished` runs on the Tk thread after a run."""

    POLL_MS = 150
    CHECKED, UNCHECKED = "\u2611", "\u2610"

    def __init__(self, master: tk.Misc, stadium_gbd: Path, on_finished=None) -> None:
        super().__init__(master, "dialog.stadium_previews.title")
        self.grab_release()   # long job: keep the main window usable
        self.stadium_gbd = Path(stadium_gbd)
        self.on_finished = on_finished
        self.batch = None
        self.overwrite_var = tk.BooleanVar(value=False)
        self.search_var = tk.StringVar()
        self.select_all_var = tk.BooleanVar(value=False)
        self.status_var = tk.StringVar(value="")
        self.count_var = tk.StringVar(value="")
        self.progress_var = tk.DoubleVar(value=0)
        self._counts = {"ok": 0, "skip": 0, "error": 0}
        self._failures: list[str] = []
        self._bad_format: list[str] = []
        self.names: list[str] = discover_stadium_names(self.stadium_gbd)
        self.has_preview: set[str] = set()
        self._refresh_has_preview()
        self.checked: set[str] = {n for n in self.names if n not in self.has_preview}

        body = tk.Frame(self, bg=self.bg, padx=20, pady=16)
        body.pack(fill="both", expand=True)
        body.grid_columnconfigure(0, weight=1)
        body.grid_rowconfigure(3, weight=1)
        tk.Label(
            body, text=self.tr("dialog.stadium_previews.intro"), bg=self.bg, fg=self.fg,
            justify="left", wraplength=520, font=("Bahnschrift", 10),
        ).grid(row=0, column=0, sticky="w")

        search_row = tk.Frame(body, bg=self.bg)
        search_row.grid(row=1, column=0, sticky="ew", pady=(12, 6))
        search_row.grid_columnconfigure(1, weight=1)
        tk.Label(search_row, text=self.tr("dialog.stadium_previews.search"), bg=self.bg, fg=self.muted,
                 font=("Bahnschrift", 9, "bold")).grid(row=0, column=0, sticky="w", padx=(0, 8))
        self.search_entry = tk.Entry(
            search_row, textvariable=self.search_var, bg=self.panel_alt, fg=self.fg,
            insertbackground=self.fg, relief="flat", font=("Consolas", 10),
        )
        self.search_entry.grid(row=0, column=1, sticky="ew", ipady=3)
        self.search_var.trace_add("write", lambda *_a: self._fill_tree())

        select_row = tk.Frame(body, bg=self.bg)
        select_row.grid(row=2, column=0, sticky="ew", pady=(0, 4))
        self.select_all_check = tk.Checkbutton(
            select_row, text=self.tr("dialog.stadium_previews.select_all"), variable=self.select_all_var,
            command=self._on_select_all, bg=self.bg, fg=self.fg, selectcolor=self.panel,
            activebackground=self.bg, activeforeground=self.fg, anchor="w",
        )
        self.select_all_check.pack(side="left")
        tk.Label(select_row, textvariable=self.count_var, bg=self.bg, fg=self.muted,
                 font=("Bahnschrift", 9)).pack(side="right")

        tree_frame = tk.Frame(body, bg=self.card)
        tree_frame.grid(row=3, column=0, sticky="nsew")
        self.tree = ttk.Treeview(tree_frame, show="tree", columns=("preview",), selectmode="browse",
                                 style="Server16.Treeview", height=14)
        self.tree.column("#0", stretch=True, width=400)
        self.tree.column("preview", stretch=False, width=110, anchor="e")
        self.tree.tag_configure("unchecked", foreground=self.muted)
        scroll = ttk.Scrollbar(tree_frame, orient="vertical", command=self.tree.yview, style="Server16.Vertical.TScrollbar")
        self.tree.configure(yscrollcommand=scroll.set)
        scroll.pack(side="right", fill="y")
        self.tree.pack(side="left", fill="both", expand=True)
        self.tree.bind("<Button-1>", self._on_tree_click)
        self.tree.bind("<space>", self._on_tree_space)

        self.overwrite_check = tk.Checkbutton(
            body, text=self.tr("dialog.stadium_previews.overwrite"), variable=self.overwrite_var,
            bg=self.bg, fg=self.fg, selectcolor=self.panel, activebackground=self.bg, activeforeground=self.fg,
            justify="left", wraplength=500, anchor="w",
        )
        self.overwrite_check.grid(row=4, column=0, sticky="w", pady=(10, 6))
        # same accent bar as the main window's (style configured in app_ui)
        self.progress_bar = ttk.Progressbar(
            body, maximum=100, variable=self.progress_var, length=520, style="Accent.Horizontal.TProgressbar",
        )
        self.progress_bar.grid(row=5, column=0, sticky="ew", pady=(6, 4))
        tk.Label(
            body, textvariable=self.status_var, bg=self.bg, fg=self.muted, justify="left",
            wraplength=520, anchor="w", font=("Bahnschrift", 9),
        ).grid(row=6, column=0, sticky="ew")

        buttons = tk.Frame(body, bg=self.bg)
        buttons.grid(row=7, column=0, sticky="ew", pady=(14, 0))
        self.close_button = ttk.Button(buttons, text=self.tr("dialog.stadium_previews.close"), command=self._close)
        self.close_button.pack(side="right")
        self.stop_button = ttk.Button(buttons, text=self.tr("dialog.stadium_previews.stop"), command=self._stop, state="disabled")
        self.stop_button.pack(side="right", padx=(0, 8))
        self.start_button = ttk.Button(buttons, text=self.tr("dialog.stadium_previews.start"), command=self._start)
        self.start_button.pack(side="right", padx=(0, 8))
        self.protocol("WM_DELETE_WINDOW", self._close)
        self._fill_tree()
        self._set_geometry(580, 700, 480, 520)
        self.search_entry.focus_set()

    # ------------------------------------------------------------------ list

    def _refresh_has_preview(self) -> None:
        """Stadiums with a preview image (one listing of the preview folder, not
        one stat per stadium and extension)."""
        folder = stadium_preview_dir(self.stadium_gbd)
        stems = set()
        if folder.is_dir():
            stems = {p.stem.casefold() for p in folder.iterdir()
                     if p.is_file() and p.suffix.lower() in STADIUM_PREVIEW_SUFFIXES}
        self.has_preview = {n for n in self.names if n.casefold() in stems}

    def _visible_names(self) -> list[str]:
        query = self.search_var.get().strip().casefold()
        return [n for n in self.names if not query or query in n.casefold()]

    def _fill_tree(self) -> None:
        self.tree.delete(*self.tree.get_children())
        self._visible = self._visible_names()
        for index in range(len(self._visible)):
            self.tree.insert("", "end", iid=f"s{index}", text="", values=("",))
        self._redraw_rows()

    def _redraw_rows(self) -> None:
        has = self.tr("dialog.stadium_previews.has_preview")
        for index, name in enumerate(self._visible):
            checked = name in self.checked
            self.tree.item(
                f"s{index}", text=f"{self.CHECKED if checked else self.UNCHECKED}  {name}",
                values=(has if name in self.has_preview else "",), tags=() if checked else ("unchecked",),
            )
        self._update_counts()

    def _update_counts(self) -> None:
        visible = getattr(self, "_visible", [])
        self.select_all_var.set(bool(visible) and all(n in self.checked for n in visible))
        self.count_var.set(self.tr("dialog.stadium_previews.count", checked=len(self.checked), total=len(self.names)))

    def _toggle(self, item: str) -> None:
        if self.batch is not None or not item.startswith("s"):
            return
        name = self._visible[int(item[1:])]
        if name in self.checked:
            self.checked.discard(name)
        else:
            self.checked.add(name)
        self._redraw_rows()

    def _on_tree_click(self, event):
        item = self.tree.identify_row(event.y)
        if item:
            self.tree.selection_set(item)
            self._toggle(item)
        return "break"

    def _on_tree_space(self, _event):
        for item in self.tree.selection():
            self._toggle(item)
        return "break"

    def _on_select_all(self) -> None:
        if self.batch is not None:
            self._update_counts()
            return
        if self.select_all_var.get():
            self.checked.update(self._visible)
        else:
            self.checked.difference_update(self._visible)
        self._redraw_rows()

    # ------------------------------------------------------------------ run

    def _log(self, message: str) -> None:
        log = getattr(self.app, "log", None)
        if log:
            log(message)

    def _start(self) -> None:
        from . import rx3_preview
        if not self.stadium_gbd.is_dir():
            self.status_var.set(self.tr("dialog.stadium_previews.no_folder", path=self.stadium_gbd))
            return
        names = [n for n in self.names if n in self.checked]
        if not names:
            self.status_var.set(self.tr("dialog.stadium_previews.none_selected"))
            return
        self._counts = {"ok": 0, "skip": 0, "error": 0}
        self._failures = []
        self._bad_format = []
        self.progress_var.set(0)
        try:
            self.batch = rx3_preview.PreviewBatch(self.app, self.stadium_gbd, overwrite=self.overwrite_var.get(), names=names)
        except OSError as exc:
            self._log(f"Stadium previews: could not start the renderer ({exc})")
            self.status_var.set(self.tr("dialog.stadium_previews.failed_start"))
            return
        self._log(f"Stadium previews: started for {len(names)} stadium(s) (replace existing: {self.overwrite_var.get()})")
        self.status_var.set(self.tr("dialog.stadium_previews.starting"))
        self._set_running(True)
        self.after(self.POLL_MS, self._poll)

    def _set_running(self, running: bool) -> None:
        state = "disabled" if running else "normal"
        self.start_button.configure(state=state)
        self.overwrite_check.configure(state=state)
        self.select_all_check.configure(state=state)
        self.stop_button.configure(state="normal" if running else "disabled")

    def _poll(self) -> None:
        batch = self.batch
        if batch is None:
            return
        for event in batch.poll():
            self._handle(event)
        if self.batch is not None and self.winfo_exists():
            self.after(self.POLL_MS, self._poll)

    def _handle(self, event: dict) -> None:
        kind = event.get("t")
        if kind == "start":
            self.status_var.set(self.tr("dialog.stadium_previews.progress", done=0, total=event.get("total", 0), name=""))
        elif kind == "progress":
            total = max(1, int(event.get("total") or 1))
            done = int(event.get("i") or 0)
            status = event.get("status", "")
            self._counts[status] = self._counts.get(status, 0) + 1
            if status == "error":
                # "format": not a Server 16 pack (no model.rx3 + texture_day.rx3), said apart
                bucket = self._bad_format if event.get("reason") == "format" else self._failures
                bucket.append(str(event.get("name", "")))
                self._log(f"Stadium previews: {event.get('name')}: {event.get('error')}")
            self.progress_var.set(done * 100.0 / total)
            self.status_var.set(self.tr("dialog.stadium_previews.progress", done=done, total=total, name=event.get("name", "")))
        elif kind == "exit":
            self._finished(stopped=False, code=event.get("code"))

    def _summary(self) -> str:
        return self.tr(
            "dialog.stadium_previews.summary",
            made=self._counts.get("ok", 0), skipped=self._counts.get("skip", 0), failed=self._counts.get("error", 0),
        )

    def _finished(self, stopped: bool, code=None) -> None:
        self.batch = None
        text = self._summary()
        if stopped:
            text = self.tr("dialog.stadium_previews.stopped") + " " + text
        elif code not in (0, None):
            text = self.tr("dialog.stadium_previews.failed_start")
        if self._bad_format and not stopped:
            text += "\n" + self.tr("dialog.stadium_previews.bad_format", names=", ".join(self._bad_format[:5]))
        if self._failures and not stopped:
            text += "\n" + self.tr("dialog.stadium_previews.failed_list", names=", ".join(self._failures[:5]))
        self.status_var.set(text)
        self._log(f"Stadium previews: {'stopped' if stopped else 'finished'} (exit {code}); {self._counts}")
        if self.winfo_exists():
            self._set_running(False)
            self._refresh_has_preview()
            self._redraw_rows()
        if self.on_finished is not None:
            try:
                self.on_finished()
            except Exception:
                pass

    def _stop(self) -> None:
        batch = self.batch
        if batch is not None:
            batch.cancel()
            for event in batch.poll():   # what arrived before the stop
                if event.get("t") != "exit":
                    self._handle(event)
            self._finished(stopped=True)

    def _close(self) -> None:
        self._stop()
        self.destroy()


class ImgbbApiKeyDialog(BaseDialog):
    """Asks for the ImgBB API key used to upload stadium previews for Discord
    Rich Presence. `result` is the stripped key on Save, None on cancel."""

    _API_URL = "https://api.imgbb.com/"

    def __init__(self, master: tk.Misc, current_key: str = "") -> None:
        super().__init__(master, "dialog.imgbb_key.title")
        self.resizable(False, False)
        self.key_var = tk.StringVar(value=current_key)

        body = tk.Frame(self, bg=self.bg, padx=20, pady=16)
        body.pack(fill="both", expand=True)
        tk.Label(
            body, text=self.tr("dialog.imgbb_key.prompt"), bg=self.bg, fg=self.fg,
            justify="left", wraplength=420, font=("Bahnschrift", 10),
        ).pack(anchor="w")
        entry = tk.Entry(
            body, textvariable=self.key_var, width=48, bg=self.panel, fg=self.fg,
            insertbackground=self.fg, relief="flat", highlightthickness=1,
            highlightbackground="#243654", highlightcolor=self.accent,
        )
        entry.pack(fill="x", pady=(10, 10), ipady=4)
        ttk.Button(
            body, text=self.tr("dialog.imgbb_key.get_key"),
            command=lambda: webbrowser.open(self._API_URL),
        ).pack(anchor="w")

        buttons = tk.Frame(body, bg=self.bg)
        buttons.pack(fill="x", pady=(16, 0))
        ttk.Button(buttons, text=self.tr("button.cancel"), command=lambda: self.close_ok(None)).pack(side="right")
        ttk.Button(
            buttons, text=self.tr("dialog.imgbb_key.save"),
            command=lambda: self.close_ok(self.key_var.get().strip()),
        ).pack(side="right", padx=(0, 8))

        entry.bind("<Return>", lambda _e: self.close_ok(self.key_var.get().strip()))
        entry.bind("<Escape>", lambda _e: self.close_ok(None))
        entry.focus_set()
        self.update_idletasks()
        self.geometry(f"{self.winfo_reqwidth()}x{self.winfo_reqheight()}")


class BindingCaptureDialog(BaseDialog):
    """Settings > Controls: waits for the new key (KeyCaptureDialog) or
    gamepad combination (PadCaptureDialog) of one binding. `result` is None
    on cancel (Esc, Cancel, closing the window), 0 for Clear, otherwise the
    new value. `validate(value)` returns the text to show when the value
    can't be used — the dialog then keeps listening — or None to accept it.

    Both read the device on an after() poll instead of Tk key events: Tk on
    Windows takes F10/Alt for menu traversal and reports Left/Right Shift
    and Ctrl as one key. Keystrokes are swallowed (<Key> -> "break") and
    the buttons take no focus, so the key being bound (Space, Enter...)
    can't press one of them."""

    POLL_MS = 15

    def __init__(self, master: tk.Misc, prompt_key: str, action_label: str, current: str, validate) -> None:
        super().__init__(master, "dialog.binding_capture.title")
        self.resizable(False, False)
        self._validate = validate
        self._poll_job = None

        body = tk.Frame(self, bg=self.bg, padx=20, pady=16)
        body.pack(fill="both", expand=True)
        tk.Label(
            body, text=self.tr(prompt_key, action=action_label), bg=self.bg, fg=self.fg,
            justify="left", wraplength=400, font=("Bahnschrift", 11, "bold"),
        ).pack(anchor="w")
        tk.Label(
            body, text=self.tr("dialog.binding_capture.current", binding=current), bg=self.bg, fg=self.muted,
            font=("Bahnschrift", 9),
        ).pack(anchor="w", pady=(4, 0))
        self.live_label = tk.Label(body, text="", bg=self.bg, fg=self.accent, font=("Bahnschrift", 14, "bold"))
        self.live_label.pack(anchor="w", pady=(10, 0))
        self.message_label = tk.Label(
            body, text="", bg=self.bg, fg=self.gold, justify="left", wraplength=400, font=("Bahnschrift", 9),
        )
        self.message_label.pack(anchor="w", pady=(4, 0))

        buttons = tk.Frame(body, bg=self.bg)
        buttons.pack(fill="x", pady=(14, 0))
        ttk.Button(buttons, text=self.tr("button.cancel"), command=self.destroy, takefocus=False).pack(side="right")
        ttk.Button(
            buttons, text=self.tr("button.binding_capture.clear"), command=lambda: self._offer(0), takefocus=False,
        ).pack(side="right", padx=(0, 8))
        tk.Label(
            buttons, text=self.tr("dialog.binding_capture.esc_cancels"), bg=self.bg, fg=self.muted,
            font=("Bahnschrift", 9),
        ).pack(side="left")

        self.bind("<Escape>", lambda _e: self.destroy())
        self.bind("<Key>", lambda _e: "break")
        self.update_idletasks()
        self.geometry(f"{max(self.winfo_reqwidth(), 440)}x{self.winfo_reqheight()}")
        self._poll_job = self.after(self.POLL_MS, self._poll)

    def _poll(self) -> None:
        raise NotImplementedError

    def _offer(self, value: int) -> bool:
        """Closes with `value` unless validate() refuses it."""
        problem = self._validate(value)
        if problem:
            self.message_label.configure(text=problem)
            return False
        self.close_ok(value)
        return True

    def destroy(self) -> None:
        if self._poll_job is not None:
            try:
                self.after_cancel(self._poll_job)
            except Exception:
                pass
            self._poll_job = None
        super().destroy()


class KeyCaptureDialog(BindingCaptureDialog):
    """The next key that goes down among `candidates` (GetAsyncKeyState via
    `get_key_state`). Keys already held when the dialog opens — the Enter or
    Space that opened it — only count once released and pressed again."""

    def __init__(self, master: tk.Misc, action_label: str, current: str, validate, get_key_state, candidates) -> None:
        self._get_key_state = get_key_state
        self._candidates = tuple(candidates)
        self._held = {vk for vk in self._candidates if self._key_down(vk)}
        super().__init__(master, "dialog.binding_capture.key_prompt", action_label, current, validate)

    def _key_down(self, vk: int) -> bool:
        try:
            return bool(int(self._get_key_state(vk)) & 0x8000)
        except Exception:
            return False

    def _poll(self) -> None:
        self._poll_job = None
        for vk in self._candidates:
            if not self._key_down(vk):
                self._held.discard(vk)
                continue
            if vk in self._held:
                continue
            self._held.add(vk)
            if self._offer(vk):
                return
        self._poll_job = self.after(self.POLL_MS, self._poll)


class PadCaptureDialog(BindingCaptureDialog):
    """A gamepad button or combination: everything held together, taken
    once all of it is released (so LB+RB+Start can be pressed one button at
    a time). `read_buttons()` returns the XInput wButtons of the pad the
    overlay reads, or None when no pad is connected; `describe(buttons)`
    names a combination for the live preview."""

    NO_PAD_POLL_MS = 500

    def __init__(self, master: tk.Misc, action_label: str, current: str, validate, read_buttons, describe) -> None:
        self._read_buttons = read_buttons
        self._describe = describe
        self._combo = 0
        # Whatever is held when the dialog opens has to be let go first.
        self._wait_release = True
        self._no_pad_shown = False
        super().__init__(master, "dialog.binding_capture.pad_prompt", action_label, current, validate)

    def _poll(self) -> None:
        self._poll_job = None
        buttons = self._read_buttons()
        if buttons is None:
            # XInputGetState on an empty player is slow — don't ask 60x a second.
            self._combo = 0
            self.live_label.configure(text="")
            self.message_label.configure(text=self.tr("dialog.binding_capture.no_gamepad"))
            self._no_pad_shown = True
            self._poll_job = self.after(self.NO_PAD_POLL_MS, self._poll)
            return
        if self._no_pad_shown:
            self._no_pad_shown = False
            self.message_label.configure(text="")
        buttons &= PAD_ALL_BUTTONS
        if self._wait_release:
            self._wait_release = bool(buttons)
        elif buttons:
            self._combo |= buttons
            self.live_label.configure(text=self._describe(self._combo))
        elif self._combo:
            combo, self._combo = self._combo, 0
            if self._offer(combo):
                return
        self._poll_job = self.after(self.POLL_MS, self._poll)


class AboutDialog(BaseDialog):
    _GITHUB = "https://github.com/michelMK45/CG-File-Server-16---Python-Port"
    _FORUM = "https://soccergaming.com/forums/threads/cg-file-server-16-python-port.6475909/"
    _TRELLO = "https://trello.com/b/Y5Akq5is/cg-file-server-16-python-port"
    _GITHUB_LEGACY = "https://github.com/igor1043/CG-File-Server-16---Python-Port"
    _DONATE = "https://paypal.me/michellmk"
    _VIGEMBUS_REPO = "https://github.com/nefarius/ViGEmBus"
    _HIDHIDE_REPO = "https://github.com/nefarius/HidHide"
    _WIKI = "https://github.com/michelMK45/CG-File-Server-16---Python-Port/wiki"

    def __init__(self, master: tk.Misc, version: str) -> None:
        super().__init__(master, "dialog.about.title")
        self.resizable(False, False)
        self._build(version)
        # Sized from actual packed content rather than a hardcoded WxH —
        # credits/library rows wrap and grow over time, and a fixed guess
        # silently clips whatever doesn't fit instead of adapting.
        self.update_idletasks()
        self.geometry(f"{self.winfo_reqwidth()}x{self.winfo_reqheight()}")

    def _build(self, version: str) -> None:
        header = tk.Frame(self, bg=self.panel, pady=18)
        header.pack(fill="x")
        tk.Label(header, text="CG SERVER 16", bg=self.panel, fg=self.gold,
                 font=("Bahnschrift", 17, "bold")).pack()
        tk.Label(header, text="Python Port", bg=self.panel, fg=self.muted,
                 font=("Bahnschrift", 10)).pack()
        tk.Label(header, text=f"v{version}", bg=self.panel, fg=self.accent,
                 font=("Bahnschrift", 9)).pack(pady=(4, 0))

        tk.Frame(self, bg="#22314b", height=1).pack(fill="x")

        body = tk.Frame(self, bg=self.bg, padx=22, pady=16)
        body.pack(fill="both", expand=True)

        tk.Label(body, text=self.tr("dialog.about.links"), bg=self.bg, fg=self.muted,
                 font=("Bahnschrift", 8, "bold")).pack(anchor="w")

        links_row = tk.Frame(body, bg=self.bg)
        links_row.pack(anchor="w", pady=(7, 16))
        for key, url in (
            ("dialog.about.github", self._GITHUB),
            ("dialog.about.forum", self._FORUM),
            ("dialog.about.wiki", self._WIKI),
            ("dialog.about.trello", self._TRELLO),
            ("dialog.about.github.legacy", self._GITHUB_LEGACY),
            ("dialog.about.donate", self._DONATE),
        ):
            lbl = tk.Label(links_row, text=self.tr(key), bg=self.bg, fg=self.accent,
                           font=("Bahnschrift", 10, "underline"), cursor="hand2")
            lbl.pack(side="left", padx=(0, 16))
            lbl.bind("<Button-1>", lambda _, u=url: webbrowser.open(u))

        tk.Frame(body, bg="#22314b", height=1).pack(fill="x", pady=(0, 14))

        def credit_row(parent: tk.Misc, label_key: str, names: str) -> None:
            row = tk.Frame(parent, bg=self.bg)
            row.pack(fill="x", pady=(9, 0))
            tk.Label(row, text=self.tr(label_key), bg=self.bg, fg=self.muted,
                     font=("Bahnschrift", 8)).pack(anchor="w")
            tk.Label(row, text=names, bg=self.bg, fg=self.fg, font=("Bahnschrift", 10, "bold"),
                     wraplength=360, justify="left", anchor="w").pack(anchor="w", fill="x")

        def library_link_row(parent: tk.Misc, label_key: str, name: str, url: str) -> None:
            row = tk.Frame(parent, bg=self.bg)
            row.pack(fill="x", pady=(9, 0))
            tk.Label(row, text=self.tr(label_key), bg=self.bg, fg=self.muted,
                     font=("Bahnschrift", 8)).pack(anchor="w")
            lbl = tk.Label(row, text=name, bg=self.bg, fg=self.accent,
                           font=("Bahnschrift", 10, "bold", "underline"), cursor="hand2", anchor="w")
            lbl.pack(anchor="w", fill="x")
            lbl.bind("<Button-1>", lambda _e, u=url: webbrowser.open(u))

        tk.Label(body, text=self.tr("dialog.about.credits"), bg=self.bg, fg=self.muted,
                 font=("Bahnschrift", 8, "bold")).pack(anchor="w")

        credit_row(body, "dialog.about.developer", "igorVin")
        credit_row(body, "dialog.about.developer_continuing", "MichelMK")
        credit_row(body, "dialog.about.collaborators", "NonoLoko, hoondori34, dinei")
        credit_row(body, "dialog.about.special_thanks", "Robson Mambrini, RHZhang, Guiiro, thelonelyman, FIFA 16 COMUNITY")

        tk.Frame(body, bg="#22314b", height=1).pack(fill="x", pady=(14, 0))
        tk.Label(body, text=self.tr("dialog.about.libraries"), bg=self.bg, fg=self.muted,
                 font=("Bahnschrift", 8, "bold")).pack(anchor="w", pady=(14, 0))

        credit_row(body, "dialog.about.libraries_fifalib", "FifaLibrary16 (Rinaldo)")
        credit_row(body, "dialog.about.libraries_rmlui", "RmlUi (MIT License)")
        credit_row(body, "dialog.about.libraries_freetype", "FreeType (FreeType License)")
        library_link_row(body, "dialog.about.libraries_vigembus", "ViGEmBus (Nefarius)", self._VIGEMBUS_REPO)
        library_link_row(body, "dialog.about.libraries_hidhide", "HidHide (Nefarius)", self._HIDHIDE_REPO)

        tk.Frame(self, bg="#22314b", height=1).pack(fill="x")
        foot = tk.Frame(self, bg=self.panel, pady=10)
        foot.pack(fill="x")
        ttk.Button(foot, text=self.tr("dialog.about.close"),
                   command=self.destroy).pack(side="right", padx=14)


class UpdateAvailableDialog(BaseDialog):
    """Offers the download sites for a new version. `result` is the chosen URL, or None
    when the user cancels or closes the window."""

    SOCCERGAMING_URL = "https://soccergaming.com/mods/en/fifa-16/cgfs-16-python"

    def __init__(self, master: tk.Misc, latest: str, current: str, github_url: str) -> None:
        super().__init__(master, "message.update_check_title")
        self.resizable(False, False)

        body = tk.Frame(self, bg=self.bg, padx=22, pady=18)
        body.pack(fill="both", expand=True)
        tk.Label(
            body,
            text=self.tr("message.update_available", latest=latest, current=current),
            bg=self.bg,
            fg=self.fg,
            font=("Bahnschrift", 11),
            justify="left",
            anchor="w",
            wraplength=420,
        ).pack(anchor="w", fill="x")

        foot = tk.Frame(self, bg=self.panel, padx=14, pady=10)
        foot.pack(fill="x")
        self.github_button = ttk.Button(foot, text="GitHub", command=lambda: self.close_ok(github_url))
        self.github_button.pack(side="left")
        self.soccergaming_button = ttk.Button(
            foot, text="SoccerGaming", command=lambda: self.close_ok(self.SOCCERGAMING_URL)
        )
        self.soccergaming_button.pack(side="left", padx=(8, 24))
        ttk.Button(foot, text=self.tr("button.cancel"), command=self.destroy).pack(side="right")
        self.bind("<Escape>", lambda _e: self.destroy())


class FifaLocationWarningDialog(BaseDialog):
    """Shown by app_settings.py's _check_fifa_location -- both at startup (app.py's __init__,
    right after setuppaths()) and right after a user manually links a FIFA exe via
    select_fifa_exe() -- whenever this program ends up running from a different folder than
    the linked fifa16.exe. Launch FIFA and every file operation that assumes co-location
    (exedir is always derived from the linked FIFA exe's own parent, never from where this
    program itself lives) will misbehave. `close_ok(True)` means "continue anyway";
    `close_ok(False)`, wired to the window's own X button too, means "close the application"
    -- deliberately the same, cautious default, since dismissing an unresolved warning should
    never be read as consent to proceed."""

    def __init__(self, master: tk.Misc, fifa_dir: Path, app_dir: Path) -> None:
        super().__init__(master, "dialog.fifa_location.title")
        self._set_geometry(520, 300, 460, 260)
        self.resizable(False, False)
        self.protocol("WM_DELETE_WINDOW", lambda: self.close_ok(False))

        body = tk.Frame(self, bg=self.bg, padx=18, pady=16)
        body.pack(fill="both", expand=True)

        tk.Label(
            body,
            text=self.tr("dialog.fifa_location.heading"),
            bg=self.bg,
            fg=self.gold,
            font=("Bahnschrift", 12, "bold"),
            wraplength=460,
            justify="left",
            anchor="w",
        ).pack(fill="x")

        self._dark_label(
            body,
            self.tr("dialog.fifa_location.body"),
            bg=self.bg,
            font=("Bahnschrift", 10),
            wraplength=460,
            justify="left",
            anchor="w",
        ).pack(fill="x", pady=(10, 10))

        paths = tk.Frame(body, bg=self.card, highlightthickness=1, highlightbackground="#243654")
        paths.pack(fill="x", pady=(0, 14))
        self._dark_label(
            paths,
            self.tr("dialog.fifa_location.app_path", path=str(app_dir)),
            bg=self.card,
            muted=True,
            font=("Consolas", 9),
            wraplength=430,
            justify="left",
            anchor="w",
        ).pack(fill="x", padx=10, pady=(8, 2))
        self._dark_label(
            paths,
            self.tr("dialog.fifa_location.fifa_path", path=str(fifa_dir)),
            bg=self.card,
            muted=True,
            font=("Consolas", 9),
            wraplength=430,
            justify="left",
            anchor="w",
        ).pack(fill="x", padx=10, pady=(0, 8))

        actions = tk.Frame(body, bg=self.bg)
        actions.pack(fill="x", side="bottom")
        ttk.Button(actions, text=self.tr("dialog.fifa_location.close"), command=lambda: self.close_ok(False)).pack(side="left", fill="x", expand=True, padx=(0, 6))
        ttk.Button(actions, text=self.tr("dialog.fifa_location.continue"), command=lambda: self.close_ok(True)).pack(side="right", fill="x", expand=True, padx=(6, 0))

class PluginIniDialog(BaseDialog):
    """⚙ editor of one loader plugin's ini (Plugins tab, app_plugins.py).

    Two views over one ``plugin_ini.IniDocument``: a form (one entry per ``key = value`` line,
    grouped by section, comments as help) and the raw Text, for what the form can't do (re-enable a
    commented-out line, add keys). Switching tabs always rebuilds one view from the other, so there
    is a single copy of the truth. Saving rewrites only what changed (see plugin_ini.save) and
    refuses to silently overwrite a file another tool saved meanwhile."""

    _MODES = ("form", "text")
    # Above this many keys the dialog opens on the Text tab: building one entry per key blocks the
    # Tk thread (which also runs poll_process) for seconds on inis with ~1000+ keys.
    LARGE_FORM_FIELDS = 300

    class _InvalidValue(ValueError):
        def __init__(self, key: str) -> None:
            super().__init__(key)
            self.key = key

    def __init__(self, master: tk.Misc, plugin_name: str, ini_path: Path) -> None:
        super().__init__(master, "dialog.plugins.ini.title")
        self.title(self.tr("dialog.plugins.ini.title", plugin=plugin_name, file=ini_path.name))
        self._set_geometry(900, 680, 640, 460)
        self.plugin_name = plugin_name
        self.ini_path = Path(ini_path)
        self.doc, self.raw = plugin_ini.load(self.ini_path)
        self.entries: dict[int, tk.StringVar] = {}
        self._form_values: dict[int, str] = {}   # what each entry held when last applied/built
        self._form_keys: dict[int, str] = {}
        self._form_built = False                 # the form shows the current self.doc
        self._rendered_text: str | None = None   # what _fill_text put in the Text widget
        self._active = "form"

        self.notebook = ttk.Notebook(self, style="Server16.TNotebook")
        self.notebook.pack(fill="both", expand=True, padx=12, pady=(12, 6))
        self.form_tab = tk.Frame(self.notebook, bg=self.bg)
        self.text_tab = tk.Frame(self.notebook, bg=self.bg)
        self.notebook.add(self.form_tab, text=self.tr("dialog.plugins.ini.tab_form"))
        self.notebook.add(self.text_tab, text=self.tr("dialog.plugins.ini.tab_text"))

        self._form_canvas = tk.Canvas(self.form_tab, bg=self.bg, highlightthickness=0, bd=0)
        form_scroll = ttk.Scrollbar(self.form_tab, orient="vertical", command=self._form_canvas.yview,
                                    style="Server16.Vertical.TScrollbar")
        self._form_canvas.configure(yscrollcommand=form_scroll.set)
        form_scroll.pack(side="right", fill="y")
        self._form_canvas.pack(side="left", fill="both", expand=True)
        self._form_body = tk.Frame(self._form_canvas, bg=self.bg)
        form_window = self._form_canvas.create_window((0, 0), window=self._form_body, anchor="nw")
        self._form_body.bind(
            "<Configure>", lambda _e: self._form_canvas.configure(scrollregion=self._form_canvas.bbox("all")))
        self._form_canvas.bind("<Configure>", lambda e: self._form_canvas.itemconfig(form_window, width=e.width))

        text_scroll = ttk.Scrollbar(self.text_tab, orient="vertical", style="Server16.Vertical.TScrollbar")
        self.text = tk.Text(
            self.text_tab, undo=True, wrap="none", font=("Consolas", 10), bg=self.panel, fg=self.fg,
            insertbackground=self.fg, relief="flat", yscrollcommand=text_scroll.set,
        )
        text_scroll.configure(command=self.text.yview)
        text_scroll.pack(side="right", fill="y")
        self.text.pack(side="left", fill="both", expand=True)
        self.text.tag_configure("section", foreground=self.accent)
        self.text.tag_configure("comment", foreground=self.muted)
        self.text.bind("<<Modified>>", self._on_text_modified)

        actions = tk.Frame(self, bg=self.bg)
        actions.pack(fill="x", padx=12, pady=(0, 12))
        tk.Label(
            actions, text=self.tr("dialog.plugins.ini.restart_note"), bg=self.bg, fg=self.muted,
            font=("Bahnschrift", 9), anchor="w",
        ).pack(side="left")
        ttk.Button(actions, text=self.tr("dialog.plugins.ini.save"), command=self.save).pack(side="right")
        ttk.Button(actions, text=self.tr("dialog.plugins.ini.cancel"), command=self.cancel).pack(
            side="right", padx=(0, 6))

        self.notebook.bind("<<NotebookTabChanged>>", self._on_tab_changed)
        self.bind("<MouseWheel>", self._on_mousewheel)
        self.protocol("WM_DELETE_WINDOW", self.cancel)
        if len(self.doc.fields()) > self.LARGE_FORM_FIELDS:
            self._active = "text"
            self.notebook.select(self.text_tab)
            self._fill_text()
        else:
            self._build_form()

    # ---- views -----------------------------------------------------------------------------
    def _build_form(self) -> None:
        for child in self._form_body.winfo_children():
            child.destroy()
        self.entries = {}
        self._form_values = {}
        self._form_keys = {}
        self._form_built = True
        fields = self.doc.fields()
        if not fields:
            tk.Label(self._form_body, text=self.tr("dialog.plugins.ini.no_fields"), bg=self.bg,
                     fg=self.muted, font=("Bahnschrift", 10)).pack(anchor="w", padx=6, pady=6)
            return
        # Items in file order (plugin_ini.layout): a comment sits where the file has it, above the
        # keys it describes. Notes keep their line breaks/indentation, so they use a fixed font.
        sectionless_fields = any(field.section == "" for field in fields)
        group: tk.Misc | None = None
        current_section = None
        row = 0
        for item in self.doc.layout():
            if group is None or item.section != current_section:
                current_section = item.section
                if item.section == "" and not sectionless_fields:
                    group = self._form_body   # file description above the first section
                    bg = self.bg
                else:
                    title = item.section or self.tr("dialog.plugins.ini.no_section")
                    group = tk.LabelFrame(self._form_body, text=title, bg=self.card, fg=self.fg,
                                          font=("Bahnschrift", 10, "bold"), bd=1, relief="solid")
                    group.pack(fill="x", padx=6, pady=(0, 8))
                    group.grid_columnconfigure(1, weight=1)
                    bg = self.card
                row = 0
            if isinstance(item, plugin_ini.IniGap):
                tk.Frame(group, bg=bg, height=8).grid(row=row, column=0, columnspan=3)
            elif isinstance(item, plugin_ini.IniNote):
                note = tk.Label(group, text=item.text, bg=bg, fg=self.muted, font=("Consolas", 9),
                                anchor="w", justify="left", wraplength=800)
                if group is self._form_body:
                    note.pack(anchor="w", padx=8, pady=(0, 8))
                else:
                    note.grid(row=row, column=0, columnspan=3, sticky="w", padx=8, pady=(4, 0))
            else:
                self._add_form_field(group, row, item)
            row += 1
        self._form_canvas.yview_moveto(0)

    def _add_form_field(self, group: tk.Misc, row: int, field: plugin_ini.IniField) -> None:
        tk.Label(group, text=field.key, bg=self.card, fg=self.fg, font=("Bahnschrift", 10),
                 anchor="w").grid(row=row, column=0, sticky="w", padx=(8, 10), pady=(4, 0))
        var = tk.StringVar(value=field.value)
        tk.Entry(group, textvariable=var, bg=self.panel, fg=self.fg, insertbackground=self.fg,
                 relief="flat", font=("Consolas", 10)).grid(row=row, column=1, sticky="ew",
                                                           padx=(0, 8), pady=(4, 0))
        if field.comment:   # the line's own inline comment, beside its value as in the file
            tk.Label(group, text=field.comment, bg=self.card, fg=self.muted, font=("Bahnschrift", 9),
                     anchor="w", justify="left", wraplength=300).grid(
                row=row, column=2, sticky="w", padx=(0, 8), pady=(4, 0))
        self.entries[field.line_index] = var
        self._form_values[field.line_index] = field.value
        self._form_keys[field.line_index] = field.key

    def _fill_text(self) -> None:
        self.text.delete("1.0", "end")
        self._rendered_text = self.doc.text.replace("\r\n", "\n").replace("\r", "\n")
        self.text.insert("1.0", self._rendered_text)
        self.text.edit_reset()
        self._colour_text()

    def _colour_text(self) -> None:
        self.text.tag_remove("section", "1.0", "end")
        self.text.tag_remove("comment", "1.0", "end")
        last_line = int(self.text.index("end-1c").split(".")[0])
        for number in range(1, last_line + 1):
            line = self.text.get(f"{number}.0", f"{number}.end").lstrip()
            if line.startswith((";", "#", "//")):
                self.text.tag_add("comment", f"{number}.0", f"{number}.end")
            elif line.startswith("["):
                self.text.tag_add("section", f"{number}.0", f"{number}.end")

    def _on_text_modified(self, _event=None) -> None:
        if self.text.edit_modified():
            self._colour_text()
            self.text.edit_modified(False)

    def _apply_form(self) -> None:
        """Write the entries the user changed since the last apply into the document. Raises
        ``_InvalidValue`` (key name) for a value plugin_ini refuses; the others still apply."""
        invalid = None
        for line_index, var in self.entries.items():
            value = var.get()
            if value == self._form_values.get(line_index):
                continue
            try:
                self.doc.set_value(line_index, value)
            except ValueError:
                invalid = invalid or self._form_keys.get(line_index, "?")
                continue
            self._form_values[line_index] = value
        if invalid is not None:
            raise self._InvalidValue(invalid)

    def _apply_text(self) -> None:
        current = self.text.get("1.0", "end-1c")
        if current == self._rendered_text:
            return   # untouched: keep the document (and its exact line endings) as it is
        self.doc = plugin_ini.IniDocument.from_text(current, like=self.doc)
        self._rendered_text = current
        self._form_built = False

    def _sync_active(self) -> None:
        if self._active == "form":
            self._apply_form()
        else:
            self._apply_text()

    def _show_text(self) -> None:
        if self._active != "text":
            self._apply_form()
            self._active = "text"
        self._fill_text()

    def _show_form(self) -> None:
        if self._active != "form":
            self._apply_text()
            self._active = "form"
        if not self._form_built:
            self._build_form()

    def _on_tab_changed(self, _event=None) -> None:
        try:
            selected = self.notebook.index(self.notebook.select())
        except tk.TclError:
            return
        wanted = self._MODES[selected]
        if wanted == self._active:
            return
        if wanted == "text":
            try:
                self._show_text()
            except self._InvalidValue as exc:
                self.notebook.select(self.form_tab)
                self._show_error("dialog.plugins.ini.error_value", name=exc.key)
        else:
            self._show_form()

    def _show_error(self, message_key: str, **kwargs) -> None:
        messagebox.showerror(self.title(), self.tr(message_key, **kwargs), parent=self)

    def _on_mousewheel(self, event) -> None:
        if self._active == "form" and event.widget is not self.text:
            self._form_canvas.yview_scroll(int(-1 * (event.delta / 120)), "units")

    def _reload(self) -> None:
        self.doc, self.raw = plugin_ini.load(self.ini_path)
        self._form_built = False
        if self._active == "form":
            self._build_form()
        else:
            self._fill_text()

    # ---- actions ---------------------------------------------------------------------------
    def _has_changes(self) -> bool:
        self._sync_active()
        return self.doc.to_bytes() != self.raw

    def _confirm(self, message_key: str) -> bool:
        return messagebox.askyesno(self.title(), self.tr(message_key), parent=self)

    def _ask_changed_on_disk(self) -> str:
        answer = messagebox.askyesnocancel(
            self.title(), self.tr("dialog.plugins.ini.changed_on_disk", file=self.ini_path.name), parent=self)
        if answer is None:
            return "cancel"
        return "reload" if answer else "overwrite"

    def _log(self, message: str) -> None:
        log = getattr(self.app, "log", None)
        if callable(log):
            log(message)

    def save(self) -> bool:
        """Write the active view to the ini and close; False (dialog stays open) when the user
        chose to reload or cancel after an on-disk change, a value can't be stored as typed, or
        the write failed."""
        try:
            self._sync_active()
        except self._InvalidValue as exc:
            self._show_error("dialog.plugins.ini.error_value", name=exc.key)
            return False
        try:
            try:
                written = plugin_ini.save(self.ini_path, self.doc, self.raw)
            except plugin_ini.IniChangedOnDisk:
                choice = self._ask_changed_on_disk()
                if choice == "reload":
                    self._reload()
                    return False
                if choice != "overwrite":
                    return False
                written = plugin_ini.save(self.ini_path, self.doc, self.ini_path.read_bytes())
        except OSError as exc:
            self._log(f"Plugins: could not save {self.ini_path}: {exc}")
            messagebox.showerror(self.title(), self.tr("dialog.plugins.ini.error_save", error=exc), parent=self)
            return False
        if written:
            self._log(f"Plugins: saved {self.ini_path}")
        self.close_ok(True)
        return True

    def cancel(self) -> None:
        try:
            changed = self._has_changes()
        except self._InvalidValue:
            changed = True
        if changed and not self._confirm("dialog.plugins.ini.discard"):
            return
        self.destroy()
