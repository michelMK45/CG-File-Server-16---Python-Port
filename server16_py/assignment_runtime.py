from __future__ import annotations

from tkinter import messagebox
from typing import TYPE_CHECKING

from .dialogs import ExcludeDialog, MovieDialog, ScoreboardDialog, StadiumDialog

if TYPE_CHECKING:
    from .app import Server16App


class AssignmentRuntime:
    def __init__(self, app: "Server16App") -> None:
        self.app = app

    def _ensure_fifa_selected(self) -> bool:
        app = self.app
        if app._has_selected_fifa_exe():
            return True
        messagebox.showwarning(app.tr("message.assignment"), app.tr("message.warning.select_fifa_first"))
        app.log("Assignment blocked: FIFA EXE not selected")
        return False

    def refresh_context_for_assignment(self) -> None:
        app = self.app
        page_name = app.labels["page"].cget("text")
        # The page banner doubles as the "no page" placeholder, shown in the UI language:
        # skip both the legacy English wording and the translated banners.
        placeholders = (
            app.tr("banner.process_not_running"),
            app.tr("banner.offsets_missing"),
        )
        if (page_name and "Process not running" not in page_name and "Offsets" not in page_name
                and page_name not in placeholders):
            app.refresh_live_context(page_name)

    def default_scope_for_scoreboard(self) -> str:
        app = self.app
        if app.TOURROUNDID:
            return "1"
        if app.TOURNAME:
            return "0"
        if app.HID:
            return "2"
        return "2"

    def default_scope_for_movie(self) -> str:
        app = self.app
        if app.TOURROUNDID:
            return "1"
        if app.TOURNAME:
            return "0"
        if app.HID and app.AID:
            return "2"
        if app.HID:
            return "3"
        return "3"

    def default_scope_for_stadium(self) -> str:
        app = self.app
        if app.TOURROUNDID:
            return "1"
        if app.TOURNAME:
            return "4"
        return "0"

    def resolve_assignment_target(self, scope: str, mapping: dict[str, tuple[str, str]]) -> tuple[str, str] | tuple[None, None]:
        app = self.app
        preferred = mapping.get(scope)
        if preferred:
            value, label = preferred
            if value:
                return value, label
        for value, label in mapping.values():
            if value:
                app.log(f"Assignment fallback to {label} because requested scope {scope} has no context")
                return value, label
        return None, None

    def assign_scoreboard(self) -> None:
        app = self.app
        self.refresh_context_for_assignment()
        app.prepare_floating_window()
        dialog = ScoreboardDialog(app, app.exedir, default_scope=self.default_scope_for_scoreboard())
        app.wait_window(dialog)
        if not dialog.result:
            return
        scope = dialog.result["selectedround"]
        tvlogo = dialog.result["Selectedtvlogo"]
        scoreboard = dialog.result["Selectedscoreboard"]
        if scope == "3":
            app.log("Scoreboard assignment using Friendly/Default key '0'")
            self.scoreboards("0", tvlogo, scoreboard)
            return
        comp, resolved = self.resolve_assignment_target(
            scope,
            {
                "0": (app.TOURNAME, "Tournament"),
                "1": (app.TOURROUNDID, "Round"),
                "2": (app.HID, "Home Team"),
                "4": (app.derby if app.HID and app.AID else "", "Derby"),
            },
        )
        if not comp:
            messagebox.showwarning(app.tr("message.assignment"), app.tr("message.warning.no_context"))
            app.log(f"Scoreboard assignment skipped: scope '{scope}' has no context")
            return
        app.log(f"Scoreboard assignment using {resolved}: {comp}")
        if resolved == "Home Team":
            self.teamscoreboards(comp, tvlogo, scoreboard)
        elif resolved == "Derby":
            self.derbyscoreboards(comp, tvlogo, scoreboard)
        else:
            self.scoreboards(comp, tvlogo, scoreboard)

    def assign_movie(self) -> None:
        app = self.app
        self.refresh_context_for_assignment()
        app.prepare_floating_window()
        dialog = MovieDialog(app, app.exedir, default_scope=self.default_scope_for_movie())
        app.wait_window(dialog)
        if not dialog.result:
            return
        scope = dialog.result["selectedround"]
        movie = dialog.result["Selectedmovie"]
        comp, resolved = self.resolve_assignment_target(
            scope,
            {
                "0": (app.TOURNAME, "Tournament"),
                "1": (app.TOURROUNDID, "Round"),
                "2": (app.derby if app.HID and app.AID else "", "Derby"),
                "3": (app.HID, "Home Team"),
            },
        )
        if not comp:
            messagebox.showwarning(app.tr("message.assignment"), app.tr("message.warning.no_context"))
            app.log("Movie assignment skipped: no usable context")
            return
        app.log(f"Movie assignment using {resolved}: {comp}")
        if resolved == "Home Team":
            self.moviesassign(comp, movie, "TeamMovies")
        elif resolved == "Derby":
            self.moviesassign(comp, movie, "DerbyMatch")
        else:
            self.moviesassign(comp, movie, "movies")

    def assign_stadium(self) -> None:
        app = self.app
        self.refresh_context_for_assignment()
        app.prepare_floating_window()
        dialog = StadiumDialog(app, app.exedir, default_scope=self.default_scope_for_stadium())
        app.wait_window(dialog)
        if not dialog.result:
            return
        scope = dialog.result["selectedround"]
        selected_stadium = dialog.result["Selectedstadium"]
        selected_police = dialog.result["selectedpolice"]
        selected_pitch = dialog.result["selectedpitch"]
        selected_net = dialog.result["selectednet"]
        selected_goalpost = dialog.result["selectedgoalpost"]
        selected_goalpost_texture = dialog.result["selectedgoalposttexture"]
        selected_entrance_cam = dialog.result.get("selectedentrancecam", "None")
        selected_net_mesh = dialog.result.get("selectednetmesh", "None")
        multi = dialog.result["multistadium"]
        if not selected_stadium or selected_stadium == "None":
            payload = "None"
        elif scope in {"2", "3", "4"}:
            payload = ",".join(multi + [selected_police, selected_pitch, selected_net])
        else:
            payload = ",".join([selected_stadium, selected_police, selected_pitch, selected_net])
        comp, resolved = self.resolve_assignment_target(
            scope,
            {
                "0": (app.HID, "Home Team"),
                "1": (app.TOURROUNDID, "Round"),
                "2": (app.HID, "Home Team"),
                "3": (app.TOURROUNDID, "Round"),
                "4": (app.TOURNAME, "Tournament"),
            },
        )
        if not comp:
            messagebox.showwarning(app.tr("message.assignment"), app.tr("message.warning.no_context"))
            app.log("Stadium assignment skipped: no usable context")
            return
        app.log(f"Stadium assignment using {resolved}: {comp}")
        if resolved == "Home Team":
            self.assignstadium_value(comp, payload, "stadium")
        else:
            self.assigncompstadium(comp, payload, "comp")
        # Goalpost overrides are written in a separate pass, AFTER the main
        # [stadium]/[comp] assignment above has already been written AND
        # saved (assignstadium_value/assigncompstadium -> assign_with_delete
        # always calls settings_ini.save() before returning) -- never
        # interleaved with it. delete_key() (used inside
        # _write_stadium_goalpost_overrides whenever a category is left
        # "None") unconditionally reloads from disk first, which would
        # silently discard the assignment write above if it hadn't been
        # saved yet. Sequencing two fully-completed save cycles back to back
        # instead of merging them avoids that regardless of call order.
        if payload != "None":
            names = multi if scope in {"2", "3", "4"} else [selected_stadium]
            self._write_stadium_goalpost_overrides(
                names,
                {
                    "stadiumgoalpost": selected_goalpost,
                    "stadiumgoalposttexture": selected_goalpost_texture,
                    "stadiumentrancecam": selected_entrance_cam,
                    "stadiumnetmesh": selected_net_mesh,
                },
            )

    def _write_stadium_goalpost_overrides(self, stadium_names: list[str], overrides: dict[str, str]) -> None:
        """Persists the Assign Stadium dialog's Goalpost Model/Texture and
        Entrance Camera picks into their own sections ([stadiumgoalpost],
        [stadiumgoalposttexture], [stadiumentrancecam] -- see `overrides`'
        keys), keyed by stadium name (see
        StadiumRuntime.resolve_goalpost_sources) -- separate sections from
        [stadium]/[comp] itself, same as settings_editor.py's
        SettingsSectionFrame._write_stadium_goalpost_overrides. This dialog
        only ever offers ONE shared pick per category per save (same as
        police/pitch/net above), so every currently-assigned name gets the
        same value for each category. "None" clears any existing override
        instead of writing a literal "None" value.

        All delete_key() calls run before ANY write() -- IniFile/
        SessionIniFile.delete_key() unconditionally reloads from disk first,
        which would silently discard a not-yet-saved write() made earlier in
        this same loop (e.g. one stadium's model write, wiped out by a later
        stadium's texture delete, or vice versa) -- confirmed live
        2026-09-11 as the cause of goalpost overrides silently not being
        saved at all. See settings_editor.py's identical fix for the fuller
        explanation."""
        app = self.app
        valid_names = [name for name in stadium_names if name and name != "None"]
        for name in valid_names:
            for section, value in overrides.items():
                if not value or value == "None":
                    # Saved one by one: each delete_key() reloads from disk, so an
                    # unsaved earlier delete would be undone by the next one.
                    app.settings_ini.delete_key(name, section)
                    app.settings_ini.save()
        for name in valid_names:
            for section, value in overrides.items():
                if value and value != "None":
                    app.settings_ini.write(name, value, section)
        app.settings_ini.save()

    def exclude_competition(self) -> None:
        app = self.app
        app.refresh_live_context(app.labels["page"].cget("text"))
        app.prepare_floating_window()
        dialog = ExcludeDialog(app)
        app.wait_window(dialog)
        if not dialog.result:
            return
        comp_id = app.TOURNAME if dialog.result == "COMP ID" else app.TOURROUNDID
        if not app.settings_ini.key_exists(comp_id, "exclude"):
            app.settings_ini.write(comp_id, "excluded from stadium server", "exclude")
            app.settings_ini.save()
            messagebox.showinfo(app.tr("message.exclude"), app.tr("message.exclude.added", comp_id=comp_id))
        elif messagebox.askyesno(app.tr("message.exclude"), app.tr("message.exclude.already", comp_id=comp_id)):
            app.settings_ini.delete_key(comp_id, "exclude")
            app.settings_ini.save()
            messagebox.showinfo(app.tr("message.exclude"), app.tr("message.exclude.removed", comp_id=comp_id))

    def scoreboards(self, comp: str, tvlogo: str, scoreboard: str) -> None:
        self.assign_with_delete(comp, "TVLogo", tvlogo, "default", f"Tournament {comp} has been assigned {tvlogo} TVLogo")
        self.assign_with_delete(comp, "Scoreboard", scoreboard, "default", f"Tournament {comp} has been assigned {scoreboard} Scoreboard")

    def teamscoreboards(self, comp: str, tvlogo: str, scoreboard: str) -> None:
        self.assign_with_delete(comp, "HomeTeamTvLogo", tvlogo, "default", f"Home Team {comp} has been assigned {tvlogo} TVLogo")
        self.assign_with_delete(comp, "HomeTeamScoreBoard", scoreboard, "default", f"Home Team {comp} has been assigned {scoreboard} Scoreboard")

    def derbyscoreboards(self, comp: str, tvlogo: str, scoreboard: str) -> None:
        self.assign_with_delete(comp, "DerbyTvLogo", tvlogo, "default", f"Derby {comp} has been assigned {tvlogo} TVLogo")
        self.assign_with_delete(comp, "DerbyScoreBoard", scoreboard, "default", f"Derby {comp} has been assigned {scoreboard} Scoreboard")

    def moviesassign(self, comp: str, movie: str, section: str) -> None:
        self.assign_with_delete(comp, section, movie, "None", f"{section} for {comp} set to {movie}")

    def assignstadium_value(self, comp: str, value: str, section: str) -> None:
        self.assign_with_delete(comp, section, value, "None", f"Team {comp} stadium set to {value}")

    def assigncompstadium(self, comp: str, value: str, section: str) -> None:
        self.assign_with_delete(comp, section, value, "None", f"Tournament {comp} stadium set to {value}")

    def assign_with_delete(self, comp: str, key: str, value: str, default_value: str, success_message: str) -> None:
        app = self.app
        if not comp:
            messagebox.showwarning(app.tr("message.assignment"), app.tr("message.warning.no_context"))
            app.log(f"Assignment skipped: missing context for key={key} value={value}")
            return
        changed = False
        if not app.settings_ini.key_exists(comp, key):
            if value != default_value:
                app.settings_ini.write(comp, value, key)
                app.settings_ini.save()
                messagebox.showinfo(app.tr("message.assignment"), success_message)
                changed = True
                app.log(f"Assignment created: [{key}] {comp}={value}")
            if changed:
                app.apply_all_runtime()
            return
        if value == default_value:
            if messagebox.askyesno(app.tr("message.assignment"), app.tr("message.prompt.reset_default", comp=comp, key=key)):
                app.settings_ini.delete_key(comp, key)
                app.settings_ini.save()
                changed = True
                app.log(f"Assignment reset: [{key}] {comp}")
            if changed:
                app.apply_all_runtime()
            return
        if messagebox.askyesno(app.tr("message.assignment"), app.tr("message.prompt.replace_assignment", comp=comp, key=key)):
            app.settings_ini.write(comp, value, key)
            app.settings_ini.save()
            messagebox.showinfo(app.tr("message.assignment"), success_message)
            changed = True
            app.log(f"Assignment updated: [{key}] {comp}={value}")
        if changed:
            app.apply_all_runtime()
