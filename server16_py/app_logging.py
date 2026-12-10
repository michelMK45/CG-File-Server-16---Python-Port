from __future__ import annotations

import threading
import traceback
from datetime import datetime

# Bounds (ported in spirit from the FIFA Friends fork's session_logs): real
# sessions stay far below them (largest forum log ~325 KB), they only stop a
# runaway spam loop from growing server16.log or the Log tab without limit.
LOG_FILE_MAX_BYTES = 16 * 1024 * 1024
LOG_FILE_KEEP_BYTES = 8 * 1024 * 1024
LOG_WIDGET_MAX_LINES = 5000
LOG_WIDGET_TRIM_SLACK = 500


class LogMixin:
    """File and widget logging system — part of Server16App via multiple inheritance."""

    def _install_exception_hook(self) -> None:
        def report(exc_type, exc_value, exc_tb):
            self.log("Unhandled exception", exc_value, exc_info=(exc_type, exc_value, exc_tb))

        self.report_callback_exception = report

    def _build_runtime_log_header(self) -> str:
        mapped_executable = self.settings.fifa_exe or "default"
        settings_path = self.settings.path
        return "\n".join(
            (
                f"Mapped executable: {mapped_executable}",
                f"Settings file: {settings_path}",
            )
        ) + "\n"

    def _prepare_runtime_log(self) -> None:
        header = self._build_runtime_log_header()
        try:
            if self.log_path.exists():
                previous_content = self.log_path.read_text(encoding="utf-8", errors="replace")
                if previous_content and previous_content != header:
                    self.log_backup_path.write_text(previous_content, encoding="utf-8")
            self.log_path.write_text(header, encoding="utf-8")
        except Exception:
            pass
        self._runtime_log_header = header

    def log(self, message: str, error: Exception | None = None, exc_info=None) -> None:
        timestamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        line = f"[{timestamp}] {message}"
        if error is not None:
            line = f"{line}: {error}"
        if exc_info is not None:
            line = f"{line}\n{''.join(traceback.format_exception(*exc_info)).strip()}"
        elif error is not None:
            line = f"{line}\n{traceback.format_exc().strip()}" if traceback.format_exc().strip() != "NoneType: None" else line
        size = 0
        try:
            with self.log_path.open("a", encoding="utf-8") as handle:
                handle.write(line + "\n")
                size = handle.tell()
        except Exception:
            pass
        if size > LOG_FILE_MAX_BYTES:
            self._trim_runtime_log(size)
        if self.log_widget is not None:
            if self._log_filter_pointer_trace and message.startswith("Pointer trace"):
                return
            if self._log_filter_discord_rpc and (message.startswith("DiscordRPC") or message.startswith("Discord ")):
                return
            self.log_widget.configure(state="normal")
            self.log_widget.insert("end", line + "\n")
            self._trim_log_widget()
            if self._log_autofollow:
                self.log_widget.see("end")
            self.log_widget.configure(state="disabled")

    def _trim_log_widget(self) -> None:
        """Keep the Log tab under LOG_WIDGET_MAX_LINES (the file keeps everything).
        Trimmed in batches of LOG_WIDGET_TRIM_SLACK lines, not one per message."""
        lines = int(self.log_widget.index("end-1c").split(".")[0])
        if lines > LOG_WIDGET_MAX_LINES + LOG_WIDGET_TRIM_SLACK:
            self.log_widget.delete("1.0", f"{lines - LOG_WIDGET_MAX_LINES + 1}.0")

    def _trim_runtime_log(self, size: int) -> None:
        """server16.log passed LOG_FILE_MAX_BYTES: keep the session header and
        the last LOG_FILE_KEEP_BYTES (from a line start), with a marker line."""
        try:
            with self.log_path.open("rb") as handle:
                handle.seek(max(0, size - LOG_FILE_KEEP_BYTES))
                tail = handle.read()
            newline = tail.find(b"\n")
            if 0 <= newline < len(tail) - 1:
                tail = tail[newline + 1:]
            header = getattr(self, "_runtime_log_header", "")
            removed_mb = (size - len(tail)) / (1024 * 1024)
            timestamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            with self.log_path.open("w", encoding="utf-8") as handle:
                handle.write(header)
                handle.write(f"[{timestamp}] Log trimmed: oldest {removed_mb:.1f} MB of this session removed "
                             f"(limit {LOG_FILE_MAX_BYTES // (1024 * 1024)} MB)\n")
            with self.log_path.open("ab") as handle:
                handle.write(tail)
        except Exception:
            pass

    def log_from_any_thread(self, message: str, error: Exception | None = None) -> None:
        """log() for code that may run on a worker thread (e.g. file_tools during the
        stadium copy): off the Tk thread the line goes through _worker_queue."""
        if threading.current_thread() is threading.main_thread():
            self.log(message, error)
        else:
            self._worker_queue.put(("log", message, error))

    def _log_widget_is_near_bottom(self) -> bool:
        if self.log_widget is None:
            return True
        _first, last = self.log_widget.yview()
        return last >= 0.995

    def _refresh_log_autofollow_state(self, _event=None) -> None:
        pass

    def _on_filter_pointer_trace_toggled(self) -> None:
        if self._log_filter_pointer_trace_var is None:
            return
        self._log_filter_pointer_trace = self._log_filter_pointer_trace_var.get()

    def _on_filter_discord_rpc_toggled(self) -> None:
        if self._log_filter_discord_rpc_var is None:
            return
        self._log_filter_discord_rpc = self._log_filter_discord_rpc_var.get()

    def _on_autofollow_toggled(self) -> None:
        if self._log_autofollow_var is None:
            return
        self._log_autofollow = self._log_autofollow_var.get()
        if self._log_autofollow and self.log_widget is not None:
            self.log_widget.see("end")
        self._update_log_follow_ui()

    def _jump_logs_to_latest(self) -> None:
        if self.log_widget is None:
            return
        self._log_autofollow = True
        self.log_widget.see("end")
        self._update_log_follow_ui()

    def _update_log_follow_ui(self) -> None:
        if self._log_autofollow_var is not None:
            self._log_autofollow_var.set(self._log_autofollow)
        if self.log_follow_button is not None:
            self.log_follow_button.configure(state="disabled" if self._log_autofollow else "normal")
