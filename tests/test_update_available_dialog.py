"""UpdateAvailableDialog: choosing where to download a new version from."""
from __future__ import annotations

import tkinter as tk
import unittest
from types import SimpleNamespace
from unittest import mock

from server16_py import app_ui
from server16_py.dialogs import UpdateAvailableDialog
from server16_py.update_checker import UpdateCheckResult

GITHUB_URL = "https://github.com/owner/repo/releases/tag/v2"


def _tk_available() -> bool:
    try:
        root = tk.Tk()
        root.destroy()
        return True
    except tk.TclError:
        return False


@unittest.skipUnless(_tk_available(), "requires a Tk display")
class UpdateAvailableDialogTests(unittest.TestCase):
    def setUp(self) -> None:
        self.root = tk.Tk()
        self.root.withdraw()
        self.root.tr = lambda key, **kwargs: key
        self.addCleanup(self.root.destroy)
        self.dialog = UpdateAvailableDialog(self.root, "2", "1", GITHUB_URL)

    def test_github_returns_release_url(self) -> None:
        self.dialog.github_button.invoke()
        self.assertEqual(self.dialog.result, GITHUB_URL)

    def test_soccergaming_returns_mod_page(self) -> None:
        self.dialog.soccergaming_button.invoke()
        self.assertEqual(self.dialog.result, "https://soccergaming.com/mods/en/fifa-16/cgfs-16-python")

    def test_closing_returns_nothing(self) -> None:
        self.dialog.destroy()
        self.assertIsNone(self.dialog.result)


class UpdateResultHandlingTests(unittest.TestCase):
    def _handle(self, chosen: str | None, silent: bool = False):
        result = mock.Mock(
            spec=UpdateCheckResult, ok=True, update_available=True,
            latest_version="2", current_version="1", release_url=GITHUB_URL,
        )
        app = mock.MagicMock()
        mixin = next(
            c for c in vars(app_ui).values()
            if isinstance(c, type) and "_handle_check_updates_result" in vars(c)
        )
        with mock.patch.object(
            app_ui, "UpdateAvailableDialog", return_value=SimpleNamespace(result=chosen)
        ) as dialog, mock.patch.object(app_ui.webbrowser, "open") as browser:
            mixin._handle_check_updates_result(app, result, silent)
        return dialog, browser

    def test_opens_chosen_url(self) -> None:
        dialog, browser = self._handle("https://chosen")
        self.assertEqual(dialog.call_args.args[1:], ("2", "1", GITHUB_URL))
        browser.assert_called_once_with("https://chosen")

    def test_cancel_opens_nothing(self) -> None:
        self._handle(None)[1].assert_not_called()

    def test_background_check_shows_no_dialog(self) -> None:
        dialog, browser = self._handle(None, silent=True)
        dialog.assert_not_called()
        browser.assert_not_called()


if __name__ == "__main__":
    unittest.main()
