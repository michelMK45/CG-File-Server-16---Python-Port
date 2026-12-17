"""Dashboard "Overlay" settings that survive an app/game restart
(runtime/settings.json via SettingsStore)."""
from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from server16_py.d3d_injector import PANEL_OPACITY_DEFAULT, PANEL_OPACITY_MAX, PANEL_OPACITY_MIN
from server16_py.settings_store import SettingsStore


class OverlayPanelSettingsTests(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "settings.json"

    def test_defaults_keep_the_current_behaviour(self) -> None:
        store = SettingsStore(self.path)
        self.assertFalse(store.overlay_open_on_dashboard)
        self.assertEqual(store.overlay_panel_opacity, PANEL_OPACITY_DEFAULT)

    def test_values_persist_across_a_restart(self) -> None:
        store = SettingsStore(self.path)
        store.overlay_open_on_dashboard = True
        store.overlay_panel_opacity = 95
        again = SettingsStore(self.path)
        self.assertTrue(again.overlay_open_on_dashboard)
        self.assertEqual(again.overlay_panel_opacity, 95)

    def test_opacity_is_clamped_and_snapped_to_the_step(self) -> None:
        store = SettingsStore(self.path)
        store.overlay_panel_opacity = 3
        self.assertEqual(store.overlay_panel_opacity, PANEL_OPACITY_MIN)
        store.overlay_panel_opacity = 250
        self.assertEqual(store.overlay_panel_opacity, PANEL_OPACITY_MAX)
        store.overlay_panel_opacity = 72
        self.assertEqual(store.overlay_panel_opacity, 70)

    def test_a_hand_edited_bad_value_falls_back(self) -> None:
        self.path.write_text(json.dumps({"OVERLAY_PANEL_OPACITY": "x"}), encoding="utf-8")
        self.assertEqual(SettingsStore(self.path).overlay_panel_opacity, PANEL_OPACITY_DEFAULT)


if __name__ == "__main__":
    unittest.main()
