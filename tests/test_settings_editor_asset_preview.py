from __future__ import annotations

import unittest
from pathlib import Path
from types import SimpleNamespace

from server16_py.settings_editor import SettingsSectionFrame


class _Editor:
    """Just what SettingsSectionFrame._refresh_asset_preview reads."""

    def __init__(self, key: str, value: str, app) -> None:
        self._asset_preview_key = key
        self._preview_labels = {key: object()}
        self.value_var = SimpleNamespace(get=lambda: value)
        self.app = app
        self.spec = SimpleNamespace(directory="ScoreBoardGBD")
        self.shown: list = []

    def tr(self, key: str, **_kw) -> str:
        return key

    def _set_preview_image(self, key, image_path, fallback) -> None:
        self.shown.append((key, image_path, fallback))


class AssetPreviewResolverTests(unittest.TestCase):
    def _app(self):
        calls: list[str] = []
        app = SimpleNamespace(
            exedir=Path("Z:/nowhere"),
            calls=calls,
            _resolve_tvlogo_pack_preview=lambda name: (calls.append(f"tv:{name}"), Path("tv.png"))[1],
            _resolve_scoreboard_pack_preview=lambda name: (calls.append(f"sb:{name}"), Path("sb.png"))[1],
        )
        return app

    def test_scoreboard_value_uses_the_scoreboard_resolver(self) -> None:
        app = self._app()
        editor = _Editor("scoreboard", "UEFA", app)
        SettingsSectionFrame._refresh_asset_preview(editor)
        self.assertEqual(app.calls, ["sb:UEFA"])
        self.assertEqual(editor.shown, [("scoreboard", Path("sb.png"), "UEFA")])

    def test_tvlogo_value_uses_the_tvlogo_resolver(self) -> None:
        app = self._app()
        editor = _Editor("tvlogo", "BT", app)
        SettingsSectionFrame._refresh_asset_preview(editor)
        self.assertEqual(app.calls, ["tv:BT"])

    def test_blank_value_resolves_nothing(self) -> None:
        app = self._app()
        editor = _Editor("scoreboard", "", app)
        SettingsSectionFrame._refresh_asset_preview(editor)
        self.assertEqual(app.calls, [])
        self.assertEqual(editor.shown, [("scoreboard", None, "placeholder.no_preview")])


if __name__ == "__main__":
    unittest.main()
