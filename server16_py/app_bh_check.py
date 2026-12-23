"""BH index check glue (bh_index.py) — part of Server16App via multiple inheritance.

Runs the full read-only check at startup, after Regen BH and on Setup's Refresh (worker thread,
~2 s on a full FIP install), a per-slot check after each stadium copy (worker
thread, ~15 ms), and feeds the Setup tab's "BH index" row.
"""

from __future__ import annotations

import queue
import threading

from .bh_index import BhIndex, BhReport, slot_predicate


class BhCheckMixin:
    _bh_index: BhIndex | None = None
    _bh_report: BhReport | None = None
    _bh_slot_shadowed: dict[str, list[tuple[str, str]]] | None = None
    _bh_check_running = False
    _bh_check_again: str | None = None   # asked for while one was running

    def _bh_index_for_game(self) -> BhIndex | None:
        """BhIndex of the linked FIFA folder (recreated if the folder changes)."""
        if not hasattr(self, "fifaEXE") or self.fifaEXE == "default" or not self.exedir.is_dir():
            return None
        index = self._bh_index
        if index is None or index.game_dir != self.exedir:
            index = self._bh_index = BhIndex(self.exedir)
            self._bh_report = None
            self._bh_slot_shadowed = {}
        return index

    def _start_bh_check(self, reason: str) -> None:
        """Tk thread: full check on a worker; result logged and shown in Setup."""
        index = self._bh_index_for_game()
        if index is None:
            return
        if self._bh_check_running:
            self._bh_check_again = reason   # the running one may have read the files before they changed
            return
        self._bh_check_running = True
        self._refresh_bh_row()
        outcome: queue.Queue = queue.Queue()

        def work() -> None:
            try:
                outcome.put(index.scan())
            except Exception as exc:  # noqa: BLE001 - reported below
                outcome.put(exc)

        def report() -> None:
            if getattr(self, "_closing", False):
                return
            try:
                result = outcome.get_nowait()
            except queue.Empty:
                self.after(250, report)
                return
            self._bh_check_running = False
            if isinstance(result, Exception):
                self.log(f"BH check ({reason}) failed", result)
            else:
                self._bh_report = result
                # A full scan supersedes the per-slot findings.
                self._bh_slot_shadowed = {}
                self.log(f"{result.summary()}  [{reason}]")
                if result.needs_regen:
                    self.log("BH check: FIFA ignores the loose files above until Regen BH (Setup) is run "
                             "while they are present")
            self._refresh_bh_row()
            again, self._bh_check_again = self._bh_check_again, None
            if again:
                self._start_bh_check(again)

        threading.Thread(target=work, name="BhCheck", daemon=True).start()
        self.after(250, report)

    def check_bh_after_slot_install(self, injid: str) -> None:
        """Worker thread (stadium copy job): are this slot's freshly copied files in use?"""
        index = self._bh_index_for_game()
        if index is None:
            return
        try:
            shadowed = index.shadowed_among(slot_predicate(str(injid)))
        except Exception as exc:  # noqa: BLE001 - diagnostics only
            self.log_from_any_thread(f"BH check for slot {injid} failed", exc)
            return
        slots = dict(self._bh_slot_shadowed or {})
        slots[str(injid)] = shadowed
        self._bh_slot_shadowed = slots
        if shadowed:
            names = ", ".join(name for _archive, name in shadowed[:8])
            more = f" (+{len(shadowed) - 8} more)" if len(shadowed) > 8 else ""
            self.log_from_any_thread(
                f"BH check: {len(shadowed)} file(s) just installed for slot {injid} are ignored by FIFA, "
                f"which reads the BIG copy instead: {names}{more}. Run Regen BH (Setup) while they are present.")
        self._worker_queue.put(("call", self._refresh_bh_row))

    def _bh_shadowed_now(self) -> list[tuple[str, str]]:
        found = set(self._bh_report.shadowed) if self._bh_report else set()
        for entries in (self._bh_slot_shadowed or {}).values():
            found.update(entries)
        return sorted(found)

    def _refresh_bh_row(self) -> None:
        setter = getattr(self, "_set_setup_status", None)
        if setter is not None:
            self._refresh_bh_status(setter)

    def _refresh_bh_status(self, set_status) -> None:
        if self._bh_index_for_game() is None:
            set_status("bh_index", None, self.tr("setup.status.not_applicable"))
        elif self._bh_check_running:
            set_status("bh_index", None, self.tr("setup.status.bh_checking"))
        elif self._bh_report is None:
            set_status("bh_index", None, self.tr("setup.status.bh_unchecked"))
        elif self._bh_report.stale:
            set_status("bh_index", False, self.tr("setup.status.bh_stale", count=len(self._bh_report.stale)))
        elif self._bh_shadowed_now():
            set_status("bh_index", False, self.tr("setup.status.bh_shadowed", count=len(self._bh_shadowed_now())))
        else:
            set_status("bh_index", True, self.tr("setup.status.bh_ok"))
