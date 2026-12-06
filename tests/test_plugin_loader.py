"""FIFA Plugin Loader plugins: scan, ON/OFF, loader detection, loaded state (plugin_loader.py)."""
from __future__ import annotations

from pathlib import Path

import pytest

from server16_py.plugin_loader import (
    LOADER_THREAD_URL,
    PluginEntry,
    asi_loader_installed,
    is_loader_installed,
    loaded_states,
    other_asi_loader,
    plugins_dir,
    scan,
    second_loader_conflict,
    set_enabled,
)


def _touch(path: Path, data: bytes = b"MZ") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return path


def _by_name(game: Path) -> dict[str, PluginEntry]:
    return {entry.name: entry for entry in scan(game)}


def test_thread_url_is_the_forum_thread():
    assert LOADER_THREAD_URL == "https://soccergaming.com/forums/threads/fifa-16-plugin-loader.6475276/"


def test_scan_lists_on_off_sorted_and_skips_dirs(tmp_path):
    plugins = plugins_dir(tmp_path)
    _touch(plugins / "zeta.asi")
    _touch(plugins / "Adboards.asi")
    _touch(plugins / "borderless.ASI.Disabled")
    _touch(plugins / "notes.txt")
    _touch(plugins / "loader.ini")
    (plugins / "folder.asi").mkdir()
    assert [(e.name, e.enabled) for e in scan(tmp_path)] == [
        ("Adboards", True),
        ("borderless", False),
        ("zeta", True),
    ]


def test_scan_missing_plugins_folder_is_empty(tmp_path):
    assert scan(tmp_path) == []


def test_ini_lookup_plugins_first_then_game_root_case_insensitive(tmp_path):
    plugins = plugins_dir(tmp_path)
    _touch(plugins / "Adboards.asi")
    _touch(plugins / "ADBOARDS.ini", b"")
    _touch(tmp_path / "Adboards.ini", b"")
    _touch(plugins / "Ext.asi.disabled")
    _touch(tmp_path / "ext.ini", b"")
    _touch(plugins / "None.asi")
    entries = _by_name(tmp_path)
    assert entries["Adboards"].ini_path == plugins / "ADBOARDS.ini"
    assert entries["Ext"].ini_path == tmp_path / "ext.ini"
    assert entries["None"].ini_path is None


def test_conflict_when_both_forms_exist(tmp_path):
    plugins = plugins_dir(tmp_path)
    _touch(plugins / "X.asi")
    _touch(plugins / "X.asi.disabled")
    entries = scan(tmp_path)
    assert len(entries) == 1
    entry = entries[0]
    assert (entry.name, entry.enabled, entry.conflict, entry.path) == ("X", True, True, plugins / "X.asi")
    with pytest.raises(FileExistsError):
        set_enabled(entry, False)
    assert (plugins / "X.asi").exists() and (plugins / "X.asi.disabled").exists()


def test_set_enabled_renames_both_ways(tmp_path):
    plugins = plugins_dir(tmp_path)
    _touch(plugins / "Adboards.asi")
    entry = _by_name(tmp_path)["Adboards"]
    assert set_enabled(entry, True) == plugins / "Adboards.asi"

    new_path = set_enabled(entry, False)
    assert new_path == plugins / "Adboards.asi.disabled"
    assert new_path.exists() and not (plugins / "Adboards.asi").exists()

    entry = _by_name(tmp_path)["Adboards"]
    assert entry.enabled is False
    assert set_enabled(entry, True) == plugins / "Adboards.asi"
    assert (plugins / "Adboards.asi").exists()


def test_set_enabled_keeps_mixed_case_extension_stem(tmp_path):
    plugins = plugins_dir(tmp_path)
    _touch(plugins / "Foo.ASI")
    entry = _by_name(tmp_path)["Foo"]
    off = set_enabled(entry, False)
    assert off.name.lower() == "foo.asi.disabled"
    entry = _by_name(tmp_path)["Foo"]
    on = set_enabled(entry, True)
    assert on.name.lower() == "foo.asi" and on.exists()


def test_is_loader_installed(tmp_path):
    assert is_loader_installed(tmp_path) is False
    _touch(tmp_path / "winmm.dll", b"MZ some other winmm proxy")
    assert is_loader_installed(tmp_path) is False
    _touch(tmp_path / "winmm.dll", b"MZ\x00\x00" + "FIFA Plugin Loader".encode("utf-16-le") + b"\x00\x00")
    assert is_loader_installed(tmp_path) is True


# What a minimal chained ASI loader looks like to the scan: FIFA Friends' 5 KB dinput8.dll has
# "plugins\\" and imports FindFirstFileA / LoadLibraryA ("*.asi" is built on the stack, not a string).
CHAIN_LOADER_BYTES = b"MZ..dinput8_chain.lo\x00plugin\x00plugins\\\x00..FindFirstFileA\x00FindNextFileA\x00LoadLibraryA\x00"


def test_other_asi_loader_finds_a_chained_dinput8(tmp_path):
    assert other_asi_loader(tmp_path) is None
    _touch(tmp_path / "dinput8.dll", CHAIN_LOADER_BYTES)
    found = other_asi_loader(tmp_path)
    assert found is not None and found.name.lower() == "dinput8.dll"
    assert asi_loader_installed(tmp_path) is True
    assert is_loader_installed(tmp_path) is False  # still not *the* FIFA Plugin Loader


def test_other_asi_loader_finds_wide_plugins_string(tmp_path):
    _touch(tmp_path / "version.dll", b"MZ" + "\\plugins\\".encode("utf-16-le") + b"FindFirstFileW\x00LoadLibraryW\x00")
    assert other_asi_loader(tmp_path) == tmp_path / "version.dll"


def test_patchers_are_not_asi_loaders(tmp_path):
    # CompData Patcher winmm.dll, Expanded World Career / FIFA Friends dinput8 patchers: no "plugins".
    _touch(tmp_path / "winmm.dll", b"MZ FIFA 16 CompData Patcher v1.0 LoadLibraryA FindFirstFileA")
    _touch(tmp_path / "dinput8.dll", b"MZ dinput8_patch.ini FindFirstFileW LoadLibraryW")
    # "plugins" alone (no directory scan) is not enough either.
    _touch(tmp_path / "xinput9_1_0.dll", b"MZ plugins LoadLibraryA")
    assert other_asi_loader(tmp_path) is None
    assert asi_loader_installed(tmp_path) is False


def test_other_asi_loader_only_looks_at_proxy_names(tmp_path):
    _touch(tmp_path / "CardsDLLzf.dll", CHAIN_LOADER_BYTES)  # a FIFA dll, not loaded as a proxy
    _touch(tmp_path / "dinput8.dll.bak", CHAIN_LOADER_BYTES)
    (tmp_path / "dsound.dll").mkdir()
    assert other_asi_loader(tmp_path) is None


def test_other_asi_loader_skips_the_plugin_loader(tmp_path):
    _touch(tmp_path / "winmm.dll", b"MZ" + "FIFA Plugin Loader".encode("utf-16-le") + b"plugins\\ FindFirstFileW LoadLibraryW")
    assert other_asi_loader(tmp_path) is None
    assert asi_loader_installed(tmp_path) is True


def test_second_loader_conflict_needs_both_dlls(tmp_path):
    assert second_loader_conflict(tmp_path) is None
    d3d11 = _touch(tmp_path / "D3D11.dll")  # case-insensitive on Windows
    assert second_loader_conflict(tmp_path) is None  # no Plugin Loader -> nothing to clash with
    _touch(tmp_path / "winmm.dll", b"MZ some other winmm proxy")
    assert second_loader_conflict(tmp_path) is None
    _touch(tmp_path / "winmm.dll", b"MZ" + "FIFA Plugin Loader".encode("utf-16-le"))
    found = second_loader_conflict(tmp_path)
    assert found is not None and found.name.lower() == "d3d11.dll"
    d3d11.rename(tmp_path / "d3d11.dll.disabled")
    assert second_loader_conflict(tmp_path) is None


def test_second_loader_conflict_ignores_a_d3d11_folder(tmp_path):
    _touch(tmp_path / "winmm.dll", b"MZ" + "FIFA Plugin Loader".encode("utf-16-le"))
    (tmp_path / "d3d11.dll").mkdir()
    assert second_loader_conflict(tmp_path) is None


def test_empty_module_list_means_unknown(tmp_path):
    _touch(plugins_dir(tmp_path) / "A.asi")
    assert loaded_states(scan(tmp_path), [], set()) == {"A": None}


def test_loaded_states(tmp_path):
    plugins = plugins_dir(tmp_path)
    for name in ("A.asi", "B.asi", "C.asi.disabled", "D.asi", "E.asi.disabled"):
        _touch(plugins / name)
    entries = scan(tmp_path)
    modules = [
        str(plugins / "a.ASI").upper(),
        str(plugins / "E.asi"),
        r"C:\other\B.asi",
    ]
    assert loaded_states(entries, modules, {"D"}) == {
        "A": True,
        "B": False,
        "C": None,
        "D": None,
        "E": True,
    }
