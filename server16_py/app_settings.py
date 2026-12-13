from __future__ import annotations

import subprocess
import sys
import threading
from pathlib import Path
from tkinter import filedialog, messagebox

import psutil

from .dialogs import FifaLocationWarningDialog, ImportModeDialog, SectionPickerDialog
from .fifa_db import FifaDatabase
from .ini_file import SessionIniFile, export_sections, import_sections
from .module_catalog import INI_MODULE_NAMES
from .settings_editor import SettingsAreaEditor, asset_tab_groups, audio_specs, stadium_tab_groups


class SettingsMixin:
    """FIFA path setup, module management, and settings UI — part of Server16App via multiple inheritance."""

    def _set_progress(self, value: float, text: str) -> None:
        if self.progress_value is not None:
            self.progress_value.set(max(0, min(100, value)))
        if self.progress_text_label is not None:
            self.progress_text_label.configure(text=text)
        self._set_display("status", text)
        if self._stadium_task_running:
            self._update_stadium_loading_modal(value, text)
        self.update_idletasks()

    def _set_process_status(self, text: str, color: str | None = None) -> None:
        if self.status_pill is not None:
            self.status_pill.configure(text=text, fg=color or self.accent)

    def _sync_page_banner(self, page_name: str) -> None:
        self._set_display("page", page_name or "-")
        if self.page_banner is not None:
            self.page_banner.configure(text=page_name or "-")

    def _should_auto_apply_runtime(self, page_name: str) -> bool:
        return page_name == "game/screens/playNow/KickOffHub"

    def _schedule_worker_poll(self) -> None:
        if self._closing or self._worker_poll_job is not None:
            return
        self._worker_poll_job = self.after(50, self._poll_worker_queue)

    def _poll_worker_queue(self) -> None:
        self._worker_poll_job = None
        while not self._worker_queue.empty():
            event = self._worker_queue.get()
            kind = event[0]
            if kind == "progress":
                _, value, text = event
                self._set_progress(value, text)
            elif kind == "done":
                _, payload = event
                self._finish_stadium_apply(payload)
            elif kind == "log":
                # A log line from a worker thread (app.log touches the Tk log widget).
                _, message, error = event
                self.log(message, error)
            elif kind == "toast":
                # Optional 6th element: toast style (1 = warning), default 0.
                _, title, body, duration_ms, icon, *rest = event
                slot = self._show_toast_notification(title, body, style=rest[0] if rest else 0, icon=icon)
                if slot != -1:
                    self.after(duration_ms, lambda s=slot: self._hide_toast_notification(s))
            elif kind == "error":
                _, message = event
                short_message = str(message).splitlines()[0] if message else self.status_text("stadium_error")
                self._set_progress(100, short_message)
                self._stadium_task_running = False
                self._stadium_task_signature = None
                self._stadium_task_request_key = None
                self._set_process_status(self.status_text("stadium_error"), self.error)
                self._hide_stadium_loading_modal(delay_ms=5000)
                self.log(message)
                # The stadium did not load: its movie does not count; run the movie step it held back.
                self.stadmovie = False
                try:
                    self.assets_runtime.resume_deferred_movie()
                except Exception as exc:
                    self.log("Movie runtime (stadium error) error", exc)
            elif kind == "kit_cycled":
                _, side, team_id, kittype_code, direction, tourn_id, result, images = event
                self._kit_cycle_task_running = False
                self._show_kit_hotkey_notification(side, team_id, kittype_code, direction, tourn_id, result, images)
            elif kind == "team_combo_cycled":
                _, side, team_id, direction, detail, images = event
                self._kit_cycle_task_running = False
                self._show_team_combination_notification(side, team_id, direction, detail, images)
            elif kind == "ingame_menu_scan":
                _, pid, records, found, mb, secs, error = event
                self.ingame_menu.on_scan_done(pid, records, found, mb, secs, error)
            elif kind == "ingame_menu_images":
                _, made, available, error = event
                self.ingame_menu.on_images_done(made, available, error)
            elif kind == "ingame_menu_kit_images":
                _, made, error, failures = event
                self.ingame_menu.kits.on_pictures_done(made, error, failures)
            elif kind == "call":
                # A worker asking for a small Tk-thread callback (e.g. refresh a status row).
                event[1]()
            elif kind == "kit_cycle_error":
                _, side, team_id, message = event
                self._kit_cycle_task_running = False
                self.log(f"Kit hotkey: failed to cycle kit for team {team_id} ({side}): {message}")
        ingame_menu = getattr(self, "ingame_menu", None)
        if (self._stadium_task_running or self._kit_cycle_task_running or not self._worker_queue.empty()
                or (ingame_menu is not None and (ingame_menu.busy or ingame_menu.images_busy
                                                 or getattr(getattr(ingame_menu, "kits", None), "pictures_busy", False)))):
            self._schedule_worker_poll()

    def setuppaths(self, load_team_database: bool = True) -> None:
        self.fifaEXE = self.settings.fifa_exe
        self.MP = Path(self.fifaEXE).stem if self.fifaEXE != "default" else ""
        self.exedir = Path(self.fifaEXE).parent if self.fifaEXE != "default" else self.base_dir
        self.TVLogo = self.exedir / "TVLogoGBD"
        self.TVdata = self.exedir / "data" / "ui" / "game" / "overlays"
        self.Scoredata = self.exedir / "data" / "ui"
        self.MOVBUMP = self.exedir / "data" / "ui" / "TV" / "bumper.big"
        self.ScoreBoard = self.exedir / "ScoreBoardGBD"
        self.Movies = self.exedir / "MoviesGBD"
        self.Movdata = self.exedir / "data" / "movies" / "bootflowoutro.vp8"
        self.targetpath = self.exedir / "StadiumGBD"
        self.Psource = self._first_existing(self.exedir / "FSW" / "Police", self.exedir / "FSW" / "Images" / "Police")
        self.Nsource = self._first_existing(self.exedir / "FSW" / "Nets", self.exedir / "FSW" / "Images" / "Nets")
        self.PitchMowsource = self._first_existing(self.exedir / "FSW" / "PitchMowPattern", self.exedir / "FSW" / "Images" / "PitchMowPattern")
        self.Pdest = self.exedir / "data" / "sceneassets" / "slc"
        self.Ndest = self.exedir / "data" / "sceneassets" / "goalnet"
        self.PitchMowdest = self.exedir / "data" / "sceneassets" / "pitch"
        self.settings_ini = SessionIniFile(self.exedir / "FSW" / "settings.ini")
        if not self.settings_ini.path.exists() and self.fifaEXE != "default":
            import shutil as _shutil
            src_ini = self.resource_dir / "install_data" / "FSW" / "settings.ini"
            if src_ini.exists():
                self.settings_ini.path.parent.mkdir(parents=True, exist_ok=True)
                _shutil.copy2(str(src_ini), str(self.settings_ini.path))
        self._load_module_states()
        self._update_audio_overview()
        # The dashboard/Settings widgets are built before the first setuppaths() (app.py), when
        # fifaEXE is still unknown: detect the extender mods (dinput8 L9) now that it is resolved.
        self._refresh_extender_state()
        if self.fifaEXE != "default":
            self.assets_runtime.cleanup_startup_adboard_files()
        if load_team_database:
            self._load_team_database()

    def _first_existing(self, *paths: Path) -> Path:
        for path in paths:
            if path.exists():
                return path
        return paths[0]

    def _check_fifa_location(self) -> bool:
        """Called both from app.py's __init__ (once, right after setuppaths() first resolves
        self.fifaEXE/self.exedir from settings.json) and from select_fifa_exe() (right after a
        user manually links a FIFA exe from a different folder) -- either path can leave this
        program running out of a different folder than fifa16.exe. That silently breaks Launch
        FIFA (subprocess.Popen([self.fifaEXE], ...) below) and every FSW/data file path this
        app writes to -- all derived from self.exedir (setuppaths' own Path(self.fifaEXE).parent),
        never from self.base_dir once a FIFA exe is linked. Deliberately skipped when
        settings.json has no FIFA exe linked yet (self.fifaEXE == "default"): a brand-new
        install starts out with nothing to compare against, and setuppaths() itself falls back
        to self.base_dir in that case, so there's no mismatch to report.

        Returns False when the user chose to close the app (or dismissed the warning) instead
        of continuing. Callers must stop whatever they were doing and return immediately in
        that case, without touching any widget on_close() may have already torn down --
        __init__ additionally relies on main() skipping mainloop() entirely afterward (checked
        there via self._closing, which on_close() sets)."""
        if self.fifaEXE == "default":
            return True
        try:
            fifa_dir = self.exedir.resolve()
            app_dir = self.base_dir.resolve()
        except Exception:
            return True
        if fifa_dir == app_dir:
            return True
        self.log(
            f"CGFS16 is not in the same folder as the linked FIFA 16 executable "
            f"(app: {app_dir}, FIFA: {fifa_dir}) -- Launch FIFA and file operations may not work correctly"
        )
        # The launch splash is topmost and would sit on top of this modal.
        self._dismiss_launch_splash()
        dialog = FifaLocationWarningDialog(self, fifa_dir, app_dir)
        self.wait_window(dialog)
        if dialog.result:
            self.log("User chose to continue despite the FIFA location mismatch (unstable mode)")
            return True
        self.log("Closing application: user chose to close after the FIFA location mismatch warning")
        self.on_close()
        return False

    def _load_module_states(self) -> None:
        for late_module in ("TeamEntrance", "TournamentEntrance", "EntranceCam", "Goalposts", "NetMesh", "StadiumName"):
            if self.settings_ini.read(late_module, "Modules") not in {"0", "1"}:
                # Existing installations predate these modules (StadiumName: the switch only
                # started controlling anything after the stadium-name patch was built, so an
                # old settings.ini may lack it). Enable them by default (an existing
                # [stadiumentrancecam] / [stadiumgoalpost] assignment, or the custom stadium
                # name, must keep working after an upgrade) without creating settings.ini
                # before FIFA has been linked. An explicit 0/1 is never touched.
                if self.fifaEXE != "default" or self.settings_ini.path.exists():
                    self.settings_ini.write(late_module, "1", "Modules")
                    self.settings_ini.save()
        self.module_states = {name: self.settings_ini.read(name, "Modules") == "1" for name in INI_MODULE_NAMES}
        previous_rpc_state = self._discord_rpc_enabled
        discord_ini_value = self.settings_ini.read("DiscordRPC", "Modules")
        if discord_ini_value in {"0", "1"}:
            self._discord_rpc_enabled = discord_ini_value == "1"
        else:
            # Avoid creating FSW/settings.ini on first app start when FIFA is not linked yet.
            if self.fifaEXE != "default" or self.settings_ini.path.exists():
                self.settings_ini.write("DiscordRPC", "1" if self._discord_rpc_enabled else "0", "Modules")
                self.settings_ini.save()
        self.module_states["DiscordRPC"] = self._discord_rpc_enabled
        loaded = ", ".join(
            f"{name}={'1' if enabled else '0'}"
            for name, enabled in self.module_states.items()
        )
        self.log(f"Modules loaded from {self.exedir / 'FSW' / 'settings.ini'}: {loaded}")

        if self._discord_rpc_enabled:
            if not self.discord_rpc.is_connected():
                self.discord_rpc.connect()
        elif previous_rpc_state or self.discord_rpc.is_connected():
            self.discord_rpc.disconnect()

        discord_var = self.module_vars.get("DiscordRPC")
        if discord_var is not None:
            discord_var.set(self._discord_rpc_enabled)

    def module_enabled(self, name: str) -> bool:
        if name == "DiscordRPC":
            return self._discord_rpc_enabled
        if not hasattr(self, "settings_ini") or self.settings_ini is None:
            return self.module_states.get(name, False)
        enabled = self.settings_ini.read(name, "Modules") == "1"
        self.module_states[name] = enabled
        return enabled

    def _open_settings_editor(self, editor_key: str, title: str, specs, initial_section: str | None = None) -> None:
        self.prepare_floating_window()
        existing = self._settings_editors.get(editor_key)
        if existing is not None and existing.winfo_exists():
            existing.deiconify()
            existing.lift()
            existing.focus_force()
            existing._refresh_active_frame()
            return
        editor = SettingsAreaEditor(self, self.tr(title), specs, initial_section=initial_section)
        self._settings_editors[editor_key] = editor
        editor.bind("<Destroy>", lambda _event, key=editor_key: self._settings_editors.pop(key, None))

    def open_stadium_settings_editor(self) -> None:
        self._open_settings_editor("stadium", "dialog.editor.section.stadium_settings", stadium_tab_groups())

    def open_assets_settings_editor(self) -> None:
        self._open_settings_editor("assets", "dialog.editor.section.asset_settings", asset_tab_groups())

    def open_audio_settings_editor(self) -> None:
        self._open_settings_editor("audio", "dialog.editor.section.chants_settings", audio_specs())

    def open_export_settings_dialog(self) -> None:
        self.prepare_floating_window()
        self.settings_ini.reload()
        sections = self.settings_ini.sections()
        if not sections:
            messagebox.showinfo(self.tr("message.settings_io"), self.tr("message.settings_io.no_sections"))
            return
        section_counts = {section: len(self.settings_ini.items(section)) for section in sections}
        dialog = SectionPickerDialog(
            self,
            "dialog.settings_io.export_title",
            "dialog.settings_io.export_subtitle",
            sections,
            section_counts,
            "button.export",
        )
        self.wait_window(dialog)
        if not dialog.result:
            return
        selected_sections = dialog.result
        dest = filedialog.asksaveasfilename(
            title=self.tr("filedialog.export_settings"),
            defaultextension=".ini",
            filetypes=[("INI files", "*.ini"), ("All files", "*.*")],
        )
        if not dest:
            return
        try:
            count = export_sections(self.settings_ini, selected_sections, Path(dest))
        except Exception as exc:
            self.log("Failed to export settings sections", exc)
            messagebox.showerror(self.tr("message.settings_io"), self.tr("message.settings_io.export_failed", error=exc))
            return
        self.log(f"Exported settings sections {selected_sections} ({count} keys) to {dest}")
        messagebox.showinfo(
            self.tr("message.settings_io"),
            self.tr("message.settings_io.export_done", count=count, sections=len(selected_sections), path=dest),
        )

    def open_import_settings_dialog(self) -> None:
        self.prepare_floating_window()
        source = filedialog.askopenfilename(
            title=self.tr("filedialog.import_settings"),
            filetypes=[("INI files", "*.ini"), ("All files", "*.*")],
        )
        if not source:
            return
        try:
            imported = SessionIniFile(Path(source))
        except Exception as exc:
            self.log("Failed to read settings file for import", exc)
            messagebox.showerror(self.tr("message.settings_io"), self.tr("message.settings_io.invalid_file", error=exc))
            return
        sections = imported.sections()
        if not sections:
            messagebox.showwarning(self.tr("message.settings_io"), self.tr("message.settings_io.no_sections_found"))
            return
        section_counts = {section: len(imported.items(section)) for section in sections}
        dialog = SectionPickerDialog(
            self,
            "dialog.settings_io.import_title",
            "dialog.settings_io.import_subtitle",
            sections,
            section_counts,
            "button.import",
        )
        self.wait_window(dialog)
        if not dialog.result:
            return
        selected_sections = dialog.result

        mode_dialog = ImportModeDialog(self, len(selected_sections))
        self.wait_window(mode_dialog)
        if not mode_dialog.result:
            self.log("Settings import cancelled by user before choosing replace/merge mode")
            return
        mode = mode_dialog.result

        self.settings_ini.reload()
        written, other = import_sections(self.settings_ini, imported, selected_sections, mode)
        self.settings_ini.save()
        self._load_module_states()
        try:
            self.refresh_modules()
            self.apply_all_runtime()
        except Exception as exc:
            self.log("Failed to apply runtime after settings import", exc)

        if mode == "replace":
            self.log(f"Imported settings sections {selected_sections} from {source} (replaced, {written} key(s) written, {other} old key(s) removed)")
            messagebox.showinfo(
                self.tr("message.settings_io"),
                self.tr("message.settings_io.import_done_replace", written=written, removed=other, sections=len(selected_sections)),
            )
        else:
            self.log(f"Imported settings sections {selected_sections} from {source} (merged, {written} new key(s) added, {other} existing key(s) kept)")
            messagebox.showinfo(
                self.tr("message.settings_io"),
                self.tr("message.settings_io.import_done_merge", added=written, skipped=other, sections=len(selected_sections)),
            )

    def select_fifa_exe(self) -> None:
        filename = filedialog.askopenfilename(filetypes=[("Executable", "*.exe")], title=self.tr("filedialog.select_fifa_exe"))
        if not filename:
            return
        window = self._window()
        window.configure(cursor="watch")
        window.update_idletasks()
        try:
            self._set_process_status(self.status_text("loading_fifa_data"), self.accent)
            self._set_progress(8, self.progress_text("saving_executable"))
            self.settings.fifa_exe = filename
            self._set_progress(24, self.progress_text("configuring_paths"))
            self.setuppaths(load_team_database=False)
            if not self._check_fifa_location():
                return
            self._load_team_database(lambda value, text: self._set_progress(value, text))
            self._set_progress(82, self.progress_text("applying_bootstrap"))
            self.apply_bootstrap_files()
            if getattr(self, "_setup_status_vars", None):
                self.refresh_setup_tab()
            self._set_progress(94, self.progress_text("refreshing_modules"))
            self.refresh_modules()
            self._set_progress(100, self.progress_text("fifa_data_ready"))
            self._set_process_status(self.status_text("fifa_ready"), self.success)
            self.log(f"Selected FIFA executable: {filename}")
        except Exception as exc:
            self._set_process_status(self.status_text("fifa_load_error"), self.error)
            self.log("Failed while loading FIFA data after selecting executable", exc, exc_info=sys.exc_info())
            messagebox.showerror(self.tr("message.fifa16"), self.tr("message.error.load_fifa_data"))
        finally:
            # The FIFA-location check above can close the whole app (on_close() destroys
            # this window) before this block runs -- guard the reconfigure so that doesn't
            # surface as a stray "application has been destroyed" error on the way out.
            try:
                window.configure(cursor="")
                window.update_idletasks()
            except Exception:
                pass

    def _auto_detect_fifa_exe(self) -> Path | None:
        for name in ("fifa16.exe", "FIFA16.exe", "FIFA 16.exe", "fifa 16.exe"):
            candidate = self.base_dir / name
            if candidate.exists():
                return candidate
        if self.settings.fifa_exe and self.settings.fifa_exe != "default":
            candidate = Path(self.settings.fifa_exe)
            if candidate.exists():
                return candidate
        return None

    def _load_team_database(self, progress_callback=None) -> None:
        if not self.fifaEXE or self.fifaEXE == "default":
            self._team_db_load_token += 1
            self.team_db = None
            self.discord_rpc.set_team_name_resolver(None)
            if progress_callback is not None:
                progress_callback(0, self.tr("progress.team_db_idle"))
            else:
                self._set_progress(0, self.tr("progress.team_db_idle"))
            return

        def _report_progress(value: float, text: str) -> None:
            if progress_callback is not None:
                progress_callback(value, text)
            else:
                self._set_progress(value, text)

        self._team_db_load_token += 1
        load_token = self._team_db_load_token
        fifa_root = Path(self.fifaEXE).parent
        self.team_db = None
        self.discord_rpc.set_team_name_resolver(None)
        self._set_process_status(self.tr("progress.loading_team_db"), self.gold)
        _report_progress(10, self.progress_text("connecting_database"))

        def _apply_success(db: FifaDatabase, team_count: int) -> None:
            if load_token != self._team_db_load_token or self._closing:
                return
            self.team_db = db
            self.discord_rpc.set_team_name_resolver(self.team_db.get_team_name)
            self.log(f" Team database loaded for {fifa_root.name} ({team_count} teams)")
            _report_progress(100, f"{self.progress_text('database_ready')} ({team_count} teams)")
            if not self.memory.is_open():
                self._set_process_status(self.status_text("waiting_fifa"), self.accent)

        def _apply_failure(reason: str) -> None:
            if load_token != self._team_db_load_token or self._closing:
                return
            self.team_db = None
            self.log(f"️  Could not connect to team database: {reason}")
            _report_progress(0, self.progress_text("database_unavailable"))
            if not self.memory.is_open():
                self._set_process_status(self.status_text("waiting_fifa"), self.accent)

        def _apply_error(message: str) -> None:
            if load_token != self._team_db_load_token or self._closing:
                return
            self.team_db = None
            self.log(f"❌ Error loading team database: {message}")
            _report_progress(0, self.progress_text("database_failed"))
            if not self.memory.is_open():
                self._set_process_status(self.status_text("waiting_fifa"), self.accent)

        def _worker() -> None:
            try:
                db = FifaDatabase(fifa_root)
                self.after(0, lambda: _report_progress(40, self.progress_text("connecting_database")))
                if not db.connect():
                    reason = db.last_error or "unknown reason"
                    self.after(0, lambda: _apply_failure(reason))
                    return
                self.after(0, lambda: _report_progress(80, self.progress_text("loading_teams")))
                team_count = db.load_all_teams()
                self.after(0, lambda: _apply_success(db, team_count))
            except Exception as exc:
                # `exc` is unbound when the except block ends, so bind the message now: a lambda
                # reading `exc` later (on the Tk thread) raised NameError and hid the real error.
                message = str(exc)
                self.after(0, lambda: _apply_error(message))

        threading.Thread(target=_worker, daemon=True).start()

    def _resolve_team_name(self, team_id: str) -> str | None:
        if not team_id or team_id in {"-", "0"} or self.team_db is None:
            return None
        try:
            return self.team_db.get_team_name(team_id)
        except Exception:
            return None

    def _resolve_stadium_name(self, stadium_id: str) -> str | None:
        if not stadium_id or stadium_id in {"-", "0"} or self.team_db is None:
            return None
        try:
            return self.team_db.get_stadium_name(stadium_id)
        except Exception:
            return None

    def _has_active_custom_stadium_assignment(self) -> bool:
        if not hasattr(self, "settings_ini") or self.settings_ini is None:
            return False
        try:
            if self.TOURROUNDID and self.settings_ini.key_exists(self.TOURROUNDID, "comp"):
                return True
            if self.TOURNAME and self.settings_ini.key_exists(self.TOURNAME, "comp"):
                return True
            if self.HID and self.settings_ini.key_exists(self.HID, "stadium"):
                return True
        except Exception:
            return False
        return False

    def _is_target_process_running(self) -> bool:
        if not self.MP:
            return False
        try:
            return any(Path((p.info.get("name") or "")).stem.lower() == self.MP.lower() for p in psutil.process_iter(["name"]))
        except Exception:
            return False

    def launch_fifa(self) -> None:
        if self.fifaEXE == "default":
            messagebox.showwarning(self.tr("message.fifa16"), self.tr("message.warning.select_fifa_first"))
            return
        self.setuppaths()
        self.apply_bootstrap_files()
        if getattr(self, "_setup_status_vars", None):
            self.refresh_setup_tab()
        self.refresh_modules()
        if self._is_target_process_running():
            self.log(f"FIFA process already running: {self.fifaEXE}")
            return
        if getattr(self, "_fifa_launch_pending", False):   # a second click while the menu check runs
            return
        from .ingame_menu_install import status as ingame_menu_status
        from .safe_loading import load_manifest as safe_loading_manifest

        try:
            menu_installed = ingame_menu_status(self.exedir).installed is not None
        except Exception:  # noqa: BLE001
            menu_installed = False
        try:
            safe_installed = bool(safe_loading_manifest(self.exedir))
        except Exception:  # noqa: BLE001
            safe_installed = False
        if not menu_installed and not safe_installed:
            self._start_fifa_process()
            return
        # A FIFA theme switched since the last start drops the in-game menu's R3 entry and Safe Loading (both
        # hook the KickOffHub): put them back (FIFA closed, ~0.1 s; a repair writes a few files) before FIFA
        # reads them.
        self._fifa_launch_pending = True

        def work() -> None:
            self._repair_kickoffhub_hooks_blocking("before launching FIFA")
            self.after(0, self._start_fifa_process)

        threading.Thread(target=work, daemon=True).start()

    def _start_fifa_process(self) -> None:
        self._fifa_launch_pending = False
        if self._is_target_process_running():
            self.log(f"FIFA process already running: {self.fifaEXE}")
            return
        try:
            subprocess.Popen([self.fifaEXE], shell=False)
        except OSError as exc:
            self.log(f"Could not launch FIFA executable {self.fifaEXE}: {exc}")
            return
        self.log(f"Launched FIFA executable: {self.fifaEXE}")

    def _autorun_launch_fifa(self) -> None:
        """[Modules] Autorun: launch FIFA once, shortly after CGFS16 starts -- the same as pressing
        Launch FIFA. Stays silent where the button would complain: launch_fifa() pops a warning
        dialog when no FIFA exe is linked, which would greet a first-time user on every start."""
        if self._closing or not self.module_enabled("Autorun"):
            return
        if self.fifaEXE == "default" or not Path(self.fifaEXE).is_file():
            self.log("Autorun: not launching FIFA, no valid FIFA executable is linked")
            return
        if self._is_target_process_running():
            self.log("Autorun: FIFA is already running")
            return
        self.log("Autorun: launching FIFA")
        try:
            self.launch_fifa()
        except Exception as exc:
            self.log("Autorun: failed to launch FIFA", exc, exc_info=sys.exc_info())
