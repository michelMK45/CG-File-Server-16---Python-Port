from __future__ import annotations

import json
from pathlib import Path

from .d3d_injector import (
    PANEL_OPACITY_DEFAULT,
    PANEL_OPACITY_MAX,
    PANEL_OPACITY_MIN,
    PANEL_OPACITY_STEP,
)
from .input_bindings import InputBindings
from .substitution_runtime import SUBSTITUTION_MAX, SUBSTITUTION_MIN

# UI zoom range for app_ui.py's zoom buttons/popup, applied on top of the
# fixed 96-DPI tk-scaling base (see app.py's __init__ comment on
# _base_tk_scaling — that base never moves with the real monitor DPI).
# UI_ZOOM_DEFAULT is what "100%" in the zoom popup actually renders at: the
# app's original 1024x680/point-size design was judged too small on its own
# (users found the 96-DPI baseline cramped even before any monitor-DPI
# concerns), so the *default* is deliberately set above the legacy 1:1 value
# rather than leaving 100% == the old tiny baseline. MIN/MAX keep the same
# 0.8x-1.6x range *relative to this new default*, not to the old baseline.
UI_ZOOM_DEFAULT = 1.15
UI_ZOOM_MIN = round(UI_ZOOM_DEFAULT * 0.8, 4)
UI_ZOOM_MAX = round(UI_ZOOM_DEFAULT * 1.6, 4)


def snap_panel_opacity(value: int) -> int:
    value = max(PANEL_OPACITY_MIN, min(value, PANEL_OPACITY_MAX))
    return PANEL_OPACITY_MIN + round((value - PANEL_OPACITY_MIN) / PANEL_OPACITY_STEP) * PANEL_OPACITY_STEP


def _deep_merge(base: dict, override: dict) -> dict:
    """Recursively merge *override* into a copy of *base*.

    Nested dicts are merged key-by-key so that keys present only in *base*
    are preserved even when *override* contains a partial version of the
    same nested dict.  Non-dict values in *override* always win.
    """
    result = dict(base)
    for key, value in override.items():
        if key in result and isinstance(result[key], dict) and isinstance(value, dict):
            result[key] = _deep_merge(result[key], value)
        else:
            result[key] = value
    return result


class SettingsStore:
    DEFAULTS = {
        "FIFAEXE": "default",
        "CAMERAPACKAGE": "",
        # Backward-compatible: keep this key available even if current UI
        # does not expose it yet.
        "SHOW_STADIUM_LOADING_NOTIFICATION": True,
        "SHOW_OVERLAY": True,
        # In-game CGFS16 menu look: "native" (FIFA's own UI) or "rich" (drawn over the R3 screen by
        # SERVER16_Menu.asi). Goes to the plugin as menu.txt's STYLE line, read when FIFA starts.
        "INGAME_MENU_STYLE": "native",
        # F12 Dashboard "Overlay" settings (overlay-dashboard.md): open the menu
        # on the Dashboard every time, and the panel background opacity (%).
        "OVERLAY_OPEN_ON_DASHBOARD": False,
        "OVERLAY_PAUSE_MOVIE_PREVIEW": False,
        "OVERLAY_PANEL_OPACITY": PANEL_OPACITY_DEFAULT,
        # Settings > Overlay, "Inject overlay into FIFA": off = cgfs16_overlay.dll is never
        # loaded into fifa16.exe (no F12 menu, toasts, kit carousel, stadium notice or in-game
        # stadium picker; the Overlay card greys those switches out). For machines where FIFA closes a few
        # seconds after injection (docs/overlay-d3d.md "Open: FIFA closes").
        "D3D_OVERLAY_INJECTION": True,
        "KIT_HOTKEYS_ENABLED": True,
        # Settings tab > Controls: keys and gamepad buttons for the overlay
        # shortcuts and the kit hotkeys (input_bindings.py; read back through
        # InputBindings.from_dict, which repairs a hand-edited block).
        "INPUT_BINDINGS": InputBindings.defaults().to_dict(),
        "KEEP_OPEN_ON_GAME_CLOSE": True,
        # Settings tab, next to Clean Cache: on every launch, delete in the
        # background the generated caches left by earlier sessions
        # (file_tools.clear_previous_session_cache).
        "AUTO_CLEAN_CACHE_ON_STARTUP": False,
        "OVERLAY_PERFORMANCE_MODE": False,
        # Default True preserves today's behavior (random pick) for existing
        # installs; unchecking it makes apply_stadium_runtime() open the
        # in-game stadium picker instead whenever a team/round/tournament
        # has more than one valid stadium assigned.
        "RANDOM_STADIUM_SELECTION": True,
        "MOVIE_PREVIEW_MUTED": False,
        "LANGUAGE": "en",
        "UI_ZOOM": UI_ZOOM_DEFAULT,
        "CUSTOM_KIT_NUMBERS": False,
        # FIFA's own vanilla default (3), not the last CE-tested value (5) — a fresh install
        # should show a familiar baseline rather than an arbitrary number.
        "SUBSTITUTION_COUNT": 3,
        "AUTO_APPLY_SUBSTITUTION_COUNT": False,
        # Settings > App, "Use legacy features": True = CGFS16's own implementations even when an
        # extender mod next to fifa16.exe could do the job (today: substitutions through
        # substitution_runtime's code hook instead of dinput8 L9's ini, see l9_extender.py).
        # False only switches when that mod is actually installed.
        "LEGACY_FEATURES": False,
        # Discord Rich Presence defaults.  Users can override any key in their
        # runtime/settings.json; missing keys fall back to these values so the
        # feature works out-of-the-box in the compiled EXE without needing to
        # manually edit the generated settings file.
        "discord_rpc": {
            "enabled": True,
            "client_id": "1495719449700077630",
            "update_interval_ms": 1000,
            "stadium_preview_provider": "imgbb",
            "stadium_preview_imgbb_api_key": "af421c8d5d14de2bbefc9697cbe5cae9",
            "stadium_preview_mode": "url"
        },
        # App-level, FIFA-independent gamepad-to-virtual-Xbox360 bridge (see
        # gamepad_bridge_runtime.py). Deliberately NOT in FSW/settings.ini's
        # [Modules] grid -- this is general Windows input remapping, not a
        # FIFA asset-injection feature, so it belongs with the rest of this
        # app-level state instead. "slots" is always exactly 4 entries,
        # index == physical slot 1-4 shown in the Gamepads tab; a slot with
        # no device_guid is simply unconfigured.
        "gamepad_bridge": {
            "slots": [
                {"enabled": False, "device_guid": "", "profile": "auto", "hide_from_fifa": False},
                {"enabled": False, "device_guid": "", "profile": "auto", "hide_from_fifa": False},
                {"enabled": False, "device_guid": "", "profile": "auto", "hide_from_fifa": False},
                {"enabled": False, "device_guid": "", "profile": "auto", "hide_from_fifa": False},
            ],
        },
    }

    def __init__(self, path: Path) -> None:
        self.path = path
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.data = dict(self.DEFAULTS)
        self.load()

    def load(self) -> None:
        if not self.path.exists():
            self.save()
            return
        try:
            loaded = json.loads(self.path.read_text(encoding="utf-8"))
            if not isinstance(loaded, dict):
                raise ValueError("Settings file must contain a JSON object")
            # Deep-merge so nested dicts (e.g. discord_rpc) get their missing
            # keys filled in from DEFAULTS rather than the whole block being
            # replaced by whatever partial dict the user file contains.
            self.data = _deep_merge(self.DEFAULTS, loaded)
        except Exception:
            self.data = dict(self.DEFAULTS)

    def save(self) -> None:
        self.path.write_text(json.dumps(self.data, indent=2), encoding="utf-8")

    @property
    def fifa_exe(self) -> str:
        return self.data.get("FIFAEXE", "default")

    @fifa_exe.setter
    def fifa_exe(self, value: str) -> None:
        self.data["FIFAEXE"] = value
        self.save()

    @property
    def camera_package(self) -> str:
        return self.data.get("CAMERAPACKAGE", "")

    @camera_package.setter
    def camera_package(self, value: str) -> None:
        self.data["CAMERAPACKAGE"] = value
        self.save()

    @property
    def show_stadium_loading_notification(self) -> bool:
        return bool(self.data.get("SHOW_STADIUM_LOADING_NOTIFICATION", True))

    @show_stadium_loading_notification.setter
    def show_stadium_loading_notification(self, value: bool) -> None:
        self.data["SHOW_STADIUM_LOADING_NOTIFICATION"] = bool(value)
        self.save()

    @property
    def show_overlay(self) -> bool:
        return bool(self.data.get("SHOW_OVERLAY", True))

    @show_overlay.setter
    def show_overlay(self, value: bool) -> None:
        self.data["SHOW_OVERLAY"] = bool(value)
        self.save()

    @property
    def overlay_open_on_dashboard(self) -> bool:
        return bool(self.data.get("OVERLAY_OPEN_ON_DASHBOARD", False))

    @overlay_open_on_dashboard.setter
    def overlay_open_on_dashboard(self, value: bool) -> None:
        self.data["OVERLAY_OPEN_ON_DASHBOARD"] = bool(value)
        self.save()

    @property
    def overlay_pause_movie_preview(self) -> bool:
        """F12 Dashboard: the movie card shows its still instead of playing."""
        return bool(self.data.get("OVERLAY_PAUSE_MOVIE_PREVIEW", False))

    @overlay_pause_movie_preview.setter
    def overlay_pause_movie_preview(self, value: bool) -> None:
        self.data["OVERLAY_PAUSE_MOVIE_PREVIEW"] = bool(value)
        self.save()

    @property
    def overlay_panel_opacity(self) -> int:
        try:
            value = int(self.data.get("OVERLAY_PANEL_OPACITY", PANEL_OPACITY_DEFAULT))
        except (TypeError, ValueError):
            return PANEL_OPACITY_DEFAULT
        return snap_panel_opacity(value)

    @overlay_panel_opacity.setter
    def overlay_panel_opacity(self, value: int) -> None:
        self.data["OVERLAY_PANEL_OPACITY"] = snap_panel_opacity(int(value))
        self.save()

    @property
    def overlay_injection(self) -> bool:
        return bool(self.data.get("D3D_OVERLAY_INJECTION", True))

    @overlay_injection.setter
    def overlay_injection(self, value: bool) -> None:
        self.data["D3D_OVERLAY_INJECTION"] = bool(value)
        self.save()

    @property
    def kit_hotkeys_enabled(self) -> bool:
        return bool(self.data.get("KIT_HOTKEYS_ENABLED", True))

    @kit_hotkeys_enabled.setter
    def kit_hotkeys_enabled(self, value: bool) -> None:
        self.data["KIT_HOTKEYS_ENABLED"] = bool(value)
        self.save()

    @property
    def input_bindings(self) -> InputBindings:
        return InputBindings.from_dict(self.data.get("INPUT_BINDINGS"))

    @input_bindings.setter
    def input_bindings(self, value: InputBindings) -> None:
        self.data["INPUT_BINDINGS"] = value.to_dict()
        self.save()

    @property
    def keep_open_on_game_close(self) -> bool:
        return bool(self.data.get("KEEP_OPEN_ON_GAME_CLOSE", True))

    @keep_open_on_game_close.setter
    def keep_open_on_game_close(self, value: bool) -> None:
        self.data["KEEP_OPEN_ON_GAME_CLOSE"] = bool(value)
        self.save()

    @property
    def auto_clean_cache_on_startup(self) -> bool:
        return bool(self.data.get("AUTO_CLEAN_CACHE_ON_STARTUP", False))

    @auto_clean_cache_on_startup.setter
    def auto_clean_cache_on_startup(self, value: bool) -> None:
        self.data["AUTO_CLEAN_CACHE_ON_STARTUP"] = bool(value)
        self.save()

    @property
    def overlay_performance_mode(self) -> bool:
        return bool(self.data.get("OVERLAY_PERFORMANCE_MODE", False))

    @overlay_performance_mode.setter
    def overlay_performance_mode(self, value: bool) -> None:
        self.data["OVERLAY_PERFORMANCE_MODE"] = bool(value)
        self.save()

    @property
    def random_stadium_selection(self) -> bool:
        return bool(self.data.get("RANDOM_STADIUM_SELECTION", True))

    @random_stadium_selection.setter
    def random_stadium_selection(self, value: bool) -> None:
        self.data["RANDOM_STADIUM_SELECTION"] = bool(value)
        self.save()

    @property
    def movie_preview_muted(self) -> bool:
        return bool(self.data.get("MOVIE_PREVIEW_MUTED", False))

    @movie_preview_muted.setter
    def movie_preview_muted(self, value: bool) -> None:
        self.data["MOVIE_PREVIEW_MUTED"] = bool(value)
        self.save()

    @property
    def custom_kit_numbers(self) -> bool:
        return bool(self.data.get("CUSTOM_KIT_NUMBERS", False))

    @custom_kit_numbers.setter
    def custom_kit_numbers(self, value: bool) -> None:
        self.data["CUSTOM_KIT_NUMBERS"] = bool(value)
        self.save()

    @property
    def substitution_count(self) -> int:
        value = int(self.data.get("SUBSTITUTION_COUNT", 3))
        return max(SUBSTITUTION_MIN, min(SUBSTITUTION_MAX, value))

    @substitution_count.setter
    def substitution_count(self, value: int) -> None:
        self.data["SUBSTITUTION_COUNT"] = max(SUBSTITUTION_MIN, min(SUBSTITUTION_MAX, int(value)))
        self.save()

    @property
    def auto_apply_substitution_count(self) -> bool:
        return bool(self.data.get("AUTO_APPLY_SUBSTITUTION_COUNT", False))

    @auto_apply_substitution_count.setter
    def auto_apply_substitution_count(self, value: bool) -> None:
        self.data["AUTO_APPLY_SUBSTITUTION_COUNT"] = bool(value)
        self.save()

    @property
    def legacy_features(self) -> bool:
        return bool(self.data.get("LEGACY_FEATURES", False))

    @legacy_features.setter
    def legacy_features(self, value: bool) -> None:
        self.data["LEGACY_FEATURES"] = bool(value)
        self.save()

    @property
    def ui_zoom(self) -> float:
        value = float(self.data.get("UI_ZOOM", UI_ZOOM_DEFAULT))
        return max(UI_ZOOM_MIN, min(UI_ZOOM_MAX, value))

    @ui_zoom.setter
    def ui_zoom(self, value: float) -> None:
        self.data["UI_ZOOM"] = max(UI_ZOOM_MIN, min(UI_ZOOM_MAX, float(value)))
        self.save()

    @property
    def language(self) -> str:
        value = str(self.data.get("LANGUAGE", "en")).strip().lower()
        return value if value in {"en", "pt", "es", "zh"} else "en"

    @language.setter
    def language(self, value: str) -> None:
        normalized = str(value or "en").strip().lower()
        self.data["LANGUAGE"] = normalized if normalized in {"en", "pt", "es", "zh"} else "en"
        self.save()
