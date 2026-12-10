from __future__ import annotations

import os
import tempfile
import unittest
import unittest.mock
from pathlib import Path

from server16_py.file_tools import (
    GENERATED_CACHE_SUBDIRS,
    clear_bcgameplay,
    clear_entrance_cams,
    clear_generated_cache,
    clear_previous_session_cache,
    copy_bcgameplay,
    copy_file_atomic,
    copy_first_or_clear,
    copy_goalpost_sources,
    install_tracked_files,
    install_tracked_selection,
    list_pack_files,
    match_asset_rx3_files,
    resolve_goalpost_model_preview_path,
    resolve_goalpost_texture_rx3_path,
    restore_slot_cam,
    restore_tracked_files,
    slot_specific_goalpost_name,
)


class CopyFileAtomicTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        root = Path(self._tmp.name)
        self.src = root / "src" / "wipe.rx3"
        self.dst = root / "dst" / "wipe.rx3"
        self.src.parent.mkdir()
        self.src.write_bytes(b"custom")

    def test_creates_the_destination_and_leaves_no_temp_file(self) -> None:
        self.assertTrue(copy_file_atomic(self.src, self.dst))
        self.assertEqual(self.dst.read_bytes(), b"custom")
        self.assertEqual([p.name for p in self.dst.parent.iterdir()], ["wipe.rx3"])

    def test_skips_a_destination_that_already_matches(self) -> None:
        copy_file_atomic(self.src, self.dst)
        self.assertFalse(copy_file_atomic(self.src, self.dst))

    def test_retries_a_destination_that_is_briefly_locked(self) -> None:
        real_replace = os.replace
        attempts = {"n": 0}

        def flaky(src, dst):
            attempts["n"] += 1
            if attempts["n"] < 3:
                raise PermissionError("locked")
            return real_replace(src, dst)

        with unittest.mock.patch("server16_py.file_tools.os.replace", flaky):
            self.assertTrue(copy_file_atomic(self.src, self.dst))
        self.assertEqual(attempts["n"], 3)
        self.assertEqual(self.dst.read_bytes(), b"custom")

    def test_a_permanently_locked_destination_keeps_its_old_content(self) -> None:
        self.dst.parent.mkdir()
        self.dst.write_bytes(b"vanilla")
        with unittest.mock.patch("server16_py.file_tools.os.replace", side_effect=PermissionError("locked")):
            with self.assertRaises(OSError):
                copy_file_atomic(self.src, self.dst, retries=2)
        self.assertEqual(self.dst.read_bytes(), b"vanilla")
        self.assertEqual([p.name for p in self.dst.parent.iterdir()], ["wipe.rx3"])


class TrackedInstallTests(unittest.TestCase):
    """Wipe packs overwrite game files in data/sceneassets/wipe3d: the originals
    must survive and come back once a later apply no longer wants the pack."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        root = Path(self._tmp.name)
        self.dst = root / "wipe3d"
        self.backup = root / "FSW" / ".wipe_backup"
        self.dst.mkdir()
        self.pack_a = root / "pack_a"
        self.pack_b = root / "pack_b"

    def write(self, path: Path, data: bytes) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)

    def test_overwrites_the_original_and_restores_it_later(self) -> None:
        self.write(self.dst / "specificwipe_0_996_0.rx3", b"vanilla")
        self.write(self.pack_a / "specificwipe_0_996_0.rx3", b"custom")
        install_tracked_files(self.pack_a, self.dst, self.backup)
        self.assertEqual((self.dst / "specificwipe_0_996_0.rx3").read_bytes(), b"custom")
        self.assertEqual(restore_tracked_files(self.dst, self.backup), (1, []))
        self.assertEqual((self.dst / "specificwipe_0_996_0.rx3").read_bytes(), b"vanilla")
        self.assertFalse(self.backup.exists())

    def test_a_file_the_game_never_had_is_deleted_on_restore(self) -> None:
        self.write(self.dst / "specificwipe_0_1_0.rx3", b"vanilla")
        self.write(self.pack_a / "specificwipe_1_6.rx3", b"custom")
        install_tracked_files(self.pack_a, self.dst, self.backup)
        restore_tracked_files(self.dst, self.backup)
        self.assertEqual(sorted(p.name for p in self.dst.iterdir()), ["specificwipe_0_1_0.rx3"])

    def test_reinstalling_never_backs_up_the_custom_file_as_the_original(self) -> None:
        self.write(self.dst / "w.rx3", b"vanilla")
        self.write(self.pack_a / "w.rx3", b"custom")
        install_tracked_files(self.pack_a, self.dst, self.backup)
        install_tracked_files(self.pack_a, self.dst, self.backup)
        restore_tracked_files(self.dst, self.backup)
        self.assertEqual((self.dst / "w.rx3").read_bytes(), b"vanilla")

    def test_switching_packs_restores_only_what_the_new_pack_does_not_cover(self) -> None:
        self.write(self.dst / "a.rx3", b"vanilla a")
        self.write(self.dst / "b.rx3", b"vanilla b")
        self.write(self.pack_a / "a.rx3", b"custom a")
        self.write(self.pack_a / "b.rx3", b"custom a-b")
        self.write(self.pack_b / "b.rx3", b"custom b")
        install_tracked_files(self.pack_a, self.dst, self.backup)
        install_tracked_files(self.pack_b, self.dst, self.backup)
        self.assertEqual((self.dst / "a.rx3").read_bytes(), b"vanilla a")
        self.assertEqual((self.dst / "b.rx3").read_bytes(), b"custom b")
        restore_tracked_files(self.dst, self.backup)
        self.assertEqual((self.dst / "b.rx3").read_bytes(), b"vanilla b")

    def test_a_pack_spelling_the_name_in_another_case_still_finds_its_entry(self) -> None:
        self.write(self.dst / "specificwipe_0_996_0.rx3", b"vanilla")
        self.write(self.pack_a / "SpecificWipe_0_996_0.rx3", b"custom")
        self.write(self.pack_b / "specificwipe_0_996_0.rx3", b"custom 2")
        install_tracked_files(self.pack_a, self.dst, self.backup)
        install_tracked_files(self.pack_b, self.dst, self.backup)
        restore_tracked_files(self.dst, self.backup)
        self.assertEqual((self.dst / "specificwipe_0_996_0.rx3").read_bytes(), b"vanilla")

    def test_png_thumbnails_are_not_installed(self) -> None:
        self.write(self.pack_a / "w.rx3", b"custom")
        self.write(self.pack_a / "wipe3d3.png", b"png")
        self.assertEqual(install_tracked_files(self.pack_a, self.dst, self.backup), ["w.rx3"])
        self.assertFalse((self.dst / "wipe3d3.png").exists())

    def test_a_locked_file_stays_tracked_and_is_restored_on_the_next_call(self) -> None:
        self.write(self.dst / "w.rx3", b"vanilla")
        self.write(self.pack_a / "w.rx3", b"custom")
        install_tracked_files(self.pack_a, self.dst, self.backup)
        with unittest.mock.patch("server16_py.file_tools.os.replace", side_effect=PermissionError("locked")):
            self.assertEqual(restore_tracked_files(self.dst, self.backup), (0, ["w.rx3"]))
        self.assertEqual((self.dst / "w.rx3").read_bytes(), b"custom")
        self.assertEqual(restore_tracked_files(self.dst, self.backup), (1, []))
        self.assertEqual((self.dst / "w.rx3").read_bytes(), b"vanilla")

    def test_the_manifest_is_written_once_before_any_overwrite(self) -> None:
        """A crest pack has hundreds of files: one manifest write per file slowed 1.8.0's match loading."""
        from server16_py import file_tools
        for n in range(30):
            self.write(self.dst / f"c{n}.dds", b"vanilla")
            self.write(self.pack_a / f"c{n}.dds", b"custom")
        real = file_tools._save_tracked_manifest
        saves = []

        def save(backup_dir, files):
            # by then every original is backed up and none is overwritten yet
            saves.append((len(files), [(self.dst / f"c{n}.dds").read_bytes() for n in range(30)]))
            real(backup_dir, files)

        with unittest.mock.patch.object(file_tools, "_save_tracked_manifest", side_effect=save):
            install_tracked_files(self.pack_a, self.dst, self.backup)
        self.assertEqual(saves, [(30, [b"vanilla"] * 30)])
        self.assertEqual((self.dst / "c7.dds").read_bytes(), b"custom")
        self.assertEqual(restore_tracked_files(self.dst, self.backup), (30, []))
        self.assertEqual((self.dst / "c7.dds").read_bytes(), b"vanilla")
        self.assertFalse(self.backup.exists())

    def test_an_unsaved_manifest_overwrites_nothing_new(self) -> None:
        from server16_py import file_tools
        self.write(self.dst / "w.rx3", b"vanilla")
        self.write(self.pack_a / "w.rx3", b"custom")
        with unittest.mock.patch.object(file_tools, "_save_tracked_manifest", side_effect=OSError("disk full")):
            with self.assertRaises(OSError):
                install_tracked_files(self.pack_a, self.dst, self.backup)
        self.assertEqual((self.dst / "w.rx3").read_bytes(), b"vanilla")

    def test_a_lost_backup_is_reported_and_dropped(self) -> None:
        self.write(self.dst / "w.rx3", b"vanilla")
        self.write(self.pack_a / "w.rx3", b"custom")
        install_tracked_files(self.pack_a, self.dst, self.backup)
        (self.backup / "files" / "w.rx3").unlink()
        self.assertEqual(restore_tracked_files(self.dst, self.backup), (0, ["w.rx3"]))
        self.assertEqual(restore_tracked_files(self.dst, self.backup), (0, []))

    def test_restore_with_nothing_tracked_is_a_no_op(self) -> None:
        self.write(self.dst / "w.rx3", b"vanilla")
        self.assertEqual(restore_tracked_files(self.dst, self.backup), (0, []))
        self.assertEqual((self.dst / "w.rx3").read_bytes(), b"vanilla")

    def test_rename_installs_under_the_new_name_and_backs_up_that_file(self) -> None:
        # The pack says _993_, the game asks for _208_: the file that gets overwritten is the
        # _208_ one, and restoring must bring that one back (and drop nothing else).
        self.write(self.dst / "specificwipe_0_208_0.rx3", b"vanilla 208")
        self.write(self.dst / "specificwipe_0_993_0.rx3", b"vanilla 993")
        self.write(self.pack_a / "specificwipe_0_993_0.rx3", b"custom")
        installed = install_tracked_files(
            self.pack_a, self.dst, self.backup, rename={"specificwipe_0_993_0.rx3": "specificwipe_0_208_0.rx3"}
        )
        self.assertEqual(installed, ["specificwipe_0_208_0.rx3"])
        self.assertEqual((self.dst / "specificwipe_0_208_0.rx3").read_bytes(), b"custom")
        self.assertEqual((self.dst / "specificwipe_0_993_0.rx3").read_bytes(), b"vanilla 993")
        restore_tracked_files(self.dst, self.backup)
        self.assertEqual((self.dst / "specificwipe_0_208_0.rx3").read_bytes(), b"vanilla 208")
        self.assertEqual((self.dst / "specificwipe_0_993_0.rx3").read_bytes(), b"vanilla 993")

    def test_changing_the_rename_between_installs_puts_the_old_target_back(self) -> None:
        self.write(self.dst / "w_208.rx3", b"vanilla 208")
        self.write(self.dst / "w_53.rx3", b"vanilla 53")
        self.write(self.pack_a / "w_967.rx3", b"custom")
        install_tracked_files(self.pack_a, self.dst, self.backup, rename={"w_967.rx3": "w_208.rx3"})
        install_tracked_files(self.pack_a, self.dst, self.backup, rename={"w_967.rx3": "w_53.rx3"})
        self.assertEqual((self.dst / "w_208.rx3").read_bytes(), b"vanilla 208")
        self.assertEqual((self.dst / "w_53.rx3").read_bytes(), b"custom")

    def test_rename_only_changes_the_base_name_of_nested_files(self) -> None:
        self.write(self.pack_a / "sub" / "a_1.rx3", b"custom")
        self.assertEqual(
            install_tracked_files(self.pack_a, self.dst, self.backup, rename={"sub/a_1.rx3": "sub/a_2.rx3"}),
            ["sub/a_2.rx3"],
        )
        self.assertTrue((self.dst / "sub" / "a_2.rx3").is_file())

    def test_list_pack_files_applies_the_install_filters(self) -> None:
        self.write(self.pack_a / "b.rx3", b"1")
        self.write(self.pack_a / "a.rx3", b"1")
        self.write(self.pack_a / "thumb.png", b"1")
        self.write(self.pack_a / "Thumbs.db", b"1")
        self.assertEqual(list_pack_files(self.pack_a), ["a.rx3", "b.rx3"])

    def test_selection_installs_files_from_several_places_and_empty_restores_all(self) -> None:
        self.write(self.dst / "n.rx3", b"vanilla")
        self.write(self.pack_a / "x.rx3", b"custom x")
        self.write(self.pack_b / "y.rx3", b"custom y")
        install_tracked_selection(
            {"n.rx3": self.pack_a / "x.rx3", "y.rx3": self.pack_b / "y.rx3"}, self.dst, self.backup
        )
        self.assertEqual((self.dst / "n.rx3").read_bytes(), b"custom x")
        self.assertEqual((self.dst / "y.rx3").read_bytes(), b"custom y")
        install_tracked_selection({}, self.dst, self.backup)
        self.assertEqual((self.dst / "n.rx3").read_bytes(), b"vanilla")
        self.assertFalse((self.dst / "y.rx3").exists())


class CopyFirstOrClearTests(unittest.TestCase):
    """Entrance camera install: [stadiumentrancecam] pack, else the stadium's own
    EntranceScene, else the slot is cleared so no previous stadium's camera sticks."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        root = Path(self._tmp.name)
        self.pack = root / "pack" / "bcstadiumcams_176.dat"
        self.own = root / "own" / "bcstadiumcams_176.dat"
        self.dst = root / "camera" / "bcstadiumcams_176.dat"

    def write(self, path: Path, data: bytes) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)

    def test_first_existing_source_wins(self) -> None:
        self.write(self.pack, b"pack")
        self.write(self.own, b"own")
        self.assertEqual(copy_first_or_clear([self.pack, self.own], self.dst), self.pack)
        self.assertEqual(self.dst.read_bytes(), b"pack")

    def test_falls_back_to_the_next_source_when_the_first_is_missing(self) -> None:
        self.write(self.own, b"own")
        self.assertEqual(copy_first_or_clear([self.pack, self.own], self.dst), self.own)
        self.assertEqual(self.dst.read_bytes(), b"own")

    def test_no_source_deletes_a_stale_destination(self) -> None:
        self.write(self.dst, b"previous stadium")
        self.assertIsNone(copy_first_or_clear([self.pack, self.own], self.dst))
        self.assertFalse(self.dst.exists())

    def test_no_source_and_no_destination_is_a_no_op(self) -> None:
        self.assertIsNone(copy_first_or_clear([self.pack], self.dst))
        self.assertFalse(self.dst.exists())

    def test_clear_entrance_cams_removes_both_slots_and_nothing_else(self) -> None:
        camera = self.dst.parent
        for name in ("bcstadiumcams_176.dat", "bcstadiumcams_261.dat", "bcgameplay_176.dat"):
            self.write(camera / name, b"x")
        clear_entrance_cams(camera)
        self.assertEqual(sorted(p.name for p in camera.iterdir()), ["bcgameplay_176.dat"])

    def test_clear_entrance_cams_restores_the_game_originals_when_known(self) -> None:
        camera = self.dst.parent
        originals = camera.parent / "originals"
        self.write(camera / "bcstadiumcams_176.dat", b"custom")
        self.write(originals / "bcstadiumcams_176.dat", b"vanilla 176")
        self.write(originals / "bcstadiumcams_261.dat", b"vanilla 261")
        clear_entrance_cams(camera, originals)
        self.assertEqual((camera / "bcstadiumcams_176.dat").read_bytes(), b"vanilla 176")
        self.assertEqual((camera / "bcstadiumcams_261.dat").read_bytes(), b"vanilla 261")


class SlotCameraRestoreTests(unittest.TestCase):
    """Per-slot camera files go back to the game's originals instead of being deleted, so
    they stay on disk and every Regen BH releases them (BH check finding, 2026-12-10)."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        root = Path(self._tmp.name)
        self.camera = root / "data" / "bcdata" / "camera"
        self.originals = root / "FSW" / "bcdata" / "camera"
        self.stadium = root / "stadium" / "GameplayCamGBD"

    def write(self, path: Path, data: bytes) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)

    def test_restore_slot_cam_copies_the_original(self) -> None:
        self.write(self.camera / "bcgameplay_176.dat", b"custom")
        self.write(self.originals / "bcgameplay_176.dat", b"vanilla")
        restore_slot_cam(self.camera / "bcgameplay_176.dat", self.originals)
        self.assertEqual((self.camera / "bcgameplay_176.dat").read_bytes(), b"vanilla")

    def test_restore_slot_cam_deletes_without_an_original(self) -> None:
        self.write(self.camera / "bcgameplay_176.dat", b"custom")
        restore_slot_cam(self.camera / "bcgameplay_176.dat", self.originals)
        self.assertFalse((self.camera / "bcgameplay_176.dat").exists())
        restore_slot_cam(self.camera / "bcgameplay_261.dat", None)
        self.assertFalse((self.camera / "bcgameplay_261.dat").exists())

    def test_copy_bcgameplay_restores_slots_the_stadium_does_not_ship(self) -> None:
        self.write(self.stadium / "bcgameplay_176.dat", b"stadium 176")
        self.write(self.camera / "bcgameplay_261.dat", b"previous stadium")
        self.write(self.originals / "bcgameplay_176.dat", b"vanilla 176")
        self.write(self.originals / "bcgameplay_261.dat", b"vanilla 261")
        copy_bcgameplay(self.stadium, self.camera, self.originals)
        self.assertEqual((self.camera / "bcgameplay_176.dat").read_bytes(), b"stadium 176")
        self.assertEqual((self.camera / "bcgameplay_261.dat").read_bytes(), b"vanilla 261")

    def test_clear_bcgameplay_restores_both_slots(self) -> None:
        self.write(self.camera / "bcgameplay_176.dat", b"custom")
        self.write(self.originals / "bcgameplay_176.dat", b"vanilla 176")
        self.write(self.originals / "bcgameplay_261.dat", b"vanilla 261")
        clear_bcgameplay(self.camera, self.originals)
        self.assertEqual((self.camera / "bcgameplay_176.dat").read_bytes(), b"vanilla 176")
        self.assertEqual((self.camera / "bcgameplay_261.dat").read_bytes(), b"vanilla 261")


class CopyGoalpostSourcesTests(unittest.TestCase):
    """copy_goalpost_sources merges files from several independent source
    directories (e.g. a GoalpostModel pack and a separate GoalpostColor
    pack, each selected on its own -- see
    StadiumRuntime.resolve_goalpost_sources) into one destination under a
    single shared manifest, so a later clear_goalpost can evict all of them
    together regardless of which source each file came from."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        self.dst = self.root / "goalnet"
        self.dst.mkdir(parents=True)
        self.manifest = self.root / ".goalpost_manifest"

    def _make_source(self, name: str, files: dict[str, bytes]) -> Path:
        src = self.root / name
        src.mkdir(parents=True)
        for rel_name, content in files.items():
            (src / rel_name).write_bytes(content)
        return src

    def test_merges_files_from_two_sources_into_one_shared_manifest(self) -> None:
        model = self._make_source("GoalpostModel", {"specificgoalpost_18_0.rx3": b"model"})
        texture = self._make_source("GoalpostColor", {"specificnetsupportpost_0_0_textures.rx3": b"texture"})
        copy_goalpost_sources([model, texture], self.dst, self.manifest)
        self.assertEqual((self.dst / "specificgoalpost_18_0.rx3").read_bytes(), b"model")
        self.assertEqual((self.dst / "specificnetsupportpost_0_0_textures.rx3").read_bytes(), b"texture")
        manifest_lines = set(self.manifest.read_text(encoding="utf-8").splitlines())
        self.assertEqual(manifest_lines, {"specificgoalpost_18_0.rx3", "specificnetsupportpost_0_0_textures.rx3"})

    def test_skips_png_preview_images_from_every_source(self) -> None:
        model = self._make_source("GoalpostModel", {"specificgoalpost_18_0.rx3": b"model", "preview.png": b"img"})
        copy_goalpost_sources([model], self.dst, self.manifest)
        self.assertTrue((self.dst / "specificgoalpost_18_0.rx3").exists())
        self.assertFalse((self.dst / "preview.png").exists())

    def test_a_missing_source_directory_is_silently_skipped(self) -> None:
        texture = self._make_source("GoalpostColor", {"specificnetsupportpost_0_0_textures.rx3": b"texture"})
        missing_model = self.root / "GoalpostModel" / "DoesNotExist"
        copy_goalpost_sources([missing_model, texture], self.dst, self.manifest)
        self.assertEqual((self.dst / "specificnetsupportpost_0_0_textures.rx3").read_bytes(), b"texture")

    def test_a_later_call_evicts_everything_the_previous_call_copied_from_both_sources(self) -> None:
        model = self._make_source("GoalpostModel", {"specificgoalpost_18_0.rx3": b"model"})
        texture = self._make_source("GoalpostColor", {"specificnetsupportpost_0_0_textures.rx3": b"texture"})
        copy_goalpost_sources([model, texture], self.dst, self.manifest)
        # Next stadium has no goalpost override at all -- resolve_goalpost_sources
        # would return the legacy GoalpostGBD source, which is empty/missing
        # here; the point is that BOTH previously-copied files must be gone.
        empty_legacy = self.root / "GoalpostGBD"
        copy_goalpost_sources([empty_legacy], self.dst, self.manifest)
        self.assertFalse((self.dst / "specificgoalpost_18_0.rx3").exists())
        self.assertFalse((self.dst / "specificnetsupportpost_0_0_textures.rx3").exists())
        self.assertFalse(self.manifest.exists())

    def test_a_filename_collision_across_sources_is_not_duplicated_in_the_manifest(self) -> None:
        first = self._make_source("First", {"shared.rx3": b"first"})
        second = self._make_source("Second", {"shared.rx3": b"second"})
        copy_goalpost_sources([first, second], self.dst, self.manifest)
        # Later source wins on disk; the manifest still only lists it once.
        self.assertEqual((self.dst / "shared.rx3").read_bytes(), b"second")
        self.assertEqual(self.manifest.read_text(encoding="utf-8").splitlines(), ["shared.rx3"])

    def test_no_sources_produce_any_files_leaves_no_manifest(self) -> None:
        copy_goalpost_sources([], self.dst, self.manifest)
        self.assertFalse(self.manifest.exists())

    def test_without_a_stadium_id_filenames_are_left_exactly_as_shipped(self) -> None:
        # The legacy per-stadium GoalpostGBD path: its filenames are deliberate
        # overrides of the vanilla names and must never be rewritten.
        legacy = self._make_source("GoalpostGBD", {"specificgoalpost_0_0.rx3": b"legacy", "goalpost_1.rx3": b"tri"})
        copied = copy_goalpost_sources([legacy], self.dst, self.manifest)
        self.assertEqual(sorted(copied), ["goalpost_1.rx3", "specificgoalpost_0_0.rx3"])
        self.assertEqual((self.dst / "specificgoalpost_0_0.rx3").read_bytes(), b"legacy")

    def test_with_a_stadium_id_pack_files_are_installed_under_the_slot_specific_names(self) -> None:
        model = self._make_source("GoalpostModel", {"specificgoalpost_18_0.rx3": b"model", "preview.png": b"img"})
        texture = self._make_source("GoalpostColor", {"specificnetsupportpost_0_0_textures.rx3": b"texture"})
        copied = copy_goalpost_sources([model, texture], self.dst, self.manifest, stadium_id="176")
        expected = {"specificgoalpost_0_176.rx3", "specificnetsupportpost_0_176_textures.rx3"}
        self.assertEqual(set(copied), expected)
        self.assertEqual((self.dst / "specificgoalpost_0_176.rx3").read_bytes(), b"model")
        self.assertEqual((self.dst / "specificnetsupportpost_0_176_textures.rx3").read_bytes(), b"texture")
        # Neither the pack's own name nor the shared *_0_0 fallback name may be left behind,
        # or the engine would have a second, cache-prone path to resolve.
        self.assertFalse((self.dst / "specificgoalpost_18_0.rx3").exists())
        self.assertFalse((self.dst / "specificnetsupportpost_0_0_textures.rx3").exists())
        self.assertEqual(set(self.manifest.read_text(encoding="utf-8").splitlines()), expected)

    def test_two_stadiums_whose_packs_share_a_filename_land_on_different_paths_per_slot(self) -> None:
        # The reported bug: two stadiums picking different goalposts whose packs both ship
        # specificgoalpost_0_0.rx3 / specificnetsupportpost_0_0_textures.rx3 resolved to the
        # very same path, so the engine kept serving the first one it loaded.
        model_a = self._make_source("ModelA", {"specificgoalpost_0_0.rx3": b"model-a"})
        model_b = self._make_source("ModelB", {"specificgoalpost_0_0.rx3": b"model-b"})
        red = self._make_source("Red", {"specificnetsupportpost_0_0_textures.rx3": b"red"})
        blue = self._make_source("Blue", {"specificnetsupportpost_0_0_textures.rx3": b"blue"})
        first = copy_goalpost_sources([model_a, red], self.dst, self.manifest, stadium_id="176")
        second = copy_goalpost_sources([model_b, blue], self.dst, self.manifest, stadium_id="261")
        self.assertTrue(set(first).isdisjoint(second))
        # The second load evicts the first slot's files (they're in the manifest under
        # their slot-specific names) and leaves only its own.
        self.assertFalse((self.dst / "specificgoalpost_0_176.rx3").exists())
        self.assertFalse((self.dst / "specificnetsupportpost_0_176_textures.rx3").exists())
        self.assertEqual((self.dst / "specificgoalpost_0_261.rx3").read_bytes(), b"model-b")
        self.assertEqual((self.dst / "specificnetsupportpost_0_261_textures.rx3").read_bytes(), b"blue")

    def test_reusing_a_slot_replaces_its_content_with_the_new_pick(self) -> None:
        red = self._make_source("Red", {"specificnetsupportpost_0_0_textures.rx3": b"red"})
        blue = self._make_source("Blue", {"specificnetsupportpost_0_0_textures.rx3": b"blue"})
        copy_goalpost_sources([red], self.dst, self.manifest, stadium_id="176")
        copy_goalpost_sources([blue], self.dst, self.manifest, stadium_id="176")
        self.assertEqual((self.dst / "specificnetsupportpost_0_176_textures.rx3").read_bytes(), b"blue")

    def test_unrecognized_pack_files_keep_their_name_and_subfolders_are_preserved(self) -> None:
        model = self._make_source("GoalpostModel", {"goalpost_1.rx3": b"tri", "notes.txt": b"n"})
        nested = model / "sub"
        nested.mkdir()
        (nested / "specificgoalpost_9_0_textures.rx3").write_bytes(b"post-tex")
        copied = copy_goalpost_sources([model], self.dst, self.manifest, stadium_id="261")
        self.assertEqual(
            set(copied),
            {"goalpost_1.rx3", "notes.txt", str(Path("sub") / "specificgoalpost_0_261_textures.rx3")},
        )
        self.assertEqual((self.dst / "sub" / "specificgoalpost_0_261_textures.rx3").read_bytes(), b"post-tex")


class SlotSpecificGoalpostNameTests(unittest.TestCase):
    """The rename table copy_goalpost_sources uses for GoalpostModel/GoalpostColor pack
    files -- mirrors the specific*_0_{stadiumID} candidates in goalnet.lua's
    GetRMGoalPost/GetRMGoalPostTex/GetRMSupportPost."""

    def test_model_files_map_to_specificgoalpost_0_slot_whatever_team_id_the_pack_used(self) -> None:
        for shipped in ("specificgoalpost_18_0.rx3", "specificgoalpost_0_0.rx3", "specificgoalpost_9_0.rx3", "specificgoalpost_10_0.rx3"):
            with self.subTest(shipped=shipped):
                self.assertEqual(slot_specific_goalpost_name(shipped, "176"), "specificgoalpost_0_176.rx3")
        self.assertEqual(slot_specific_goalpost_name("specificgoalpost_0_0.rx3", "261"), "specificgoalpost_0_261.rx3")

    def test_texture_files_keep_their_textures_suffix(self) -> None:
        self.assertEqual(
            slot_specific_goalpost_name("specificnetsupportpost_0_0_textures.rx3", "176"),
            "specificnetsupportpost_0_176_textures.rx3",
        )
        self.assertEqual(
            slot_specific_goalpost_name("specificgoalpost_0_0_textures.rx3", "261"),
            "specificgoalpost_0_261_textures.rx3",
        )

    def test_matching_is_case_insensitive_and_output_is_lowercase(self) -> None:
        self.assertEqual(slot_specific_goalpost_name("SpecificGoalPost_9_0.RX3", "176"), "specificgoalpost_0_176.rx3")

    def test_anything_else_is_not_renamed(self) -> None:
        for other in ("goalpost_1.rx3", "goalpost_0_textures.rx3", "specificgoalnet_0_0.rx3", "specificgoalpost_0_0.txt", "preview.rx3", "specificgoalpost_x_0.rx3"):
            with self.subTest(other=other):
                self.assertIsNone(slot_specific_goalpost_name(other, "176"))


class ResolveGoalpostModelPreviewPathTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.model_root = Path(self._tmp.name)

    def test_finds_preview_png_by_convention(self) -> None:
        pack = self.model_root / "1"
        pack.mkdir()
        (pack / "specificgoalpost_18_0.rx3").write_bytes(b"model")
        (pack / "preview.png").write_bytes(b"img")
        result = resolve_goalpost_model_preview_path(self.model_root, "1")
        self.assertEqual(result, pack / "preview.png")

    def test_no_fuzzy_fallback_to_some_other_image_in_the_folder(self) -> None:
        # Matches a real contributor-supplied pack before it's renamed to the
        # "preview" convention -- e.g. a raw screenshot filename like
        # "2026-09-11 09 51 30.png". Deliberately not picked up: see the
        # function's own docstring on why there's no fuzzy fallback here,
        # unlike resolve_stadium_preview_path's.
        pack = self.model_root / "1"
        pack.mkdir()
        (pack / "specificgoalpost_18_0.rx3").write_bytes(b"model")
        (pack / "2026-09-11 09 51 30.png").write_bytes(b"img")
        self.assertIsNone(resolve_goalpost_model_preview_path(self.model_root, "1"))

    def test_none_or_missing_name_returns_none(self) -> None:
        self.assertIsNone(resolve_goalpost_model_preview_path(self.model_root, "None"))
        self.assertIsNone(resolve_goalpost_model_preview_path(self.model_root, ""))
        self.assertIsNone(resolve_goalpost_model_preview_path(self.model_root, "DoesNotExist"))


class ResolveGoalpostTextureRx3PathTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.color_root = Path(self._tmp.name)

    def test_finds_the_rx3_regardless_of_its_exact_filename(self) -> None:
        pack = self.color_root / "Azul"
        pack.mkdir()
        (pack / "specificnetsupportpost_0_0_textures.rx3").write_bytes(b"texture")
        (pack / "goalpost_cm.png").write_bytes(b"img")
        result = resolve_goalpost_texture_rx3_path(self.color_root, "Azul")
        self.assertEqual(result, pack / "specificnetsupportpost_0_0_textures.rx3")

    def test_none_or_missing_name_returns_none(self) -> None:
        self.assertIsNone(resolve_goalpost_texture_rx3_path(self.color_root, "None"))
        self.assertIsNone(resolve_goalpost_texture_rx3_path(self.color_root, ""))
        self.assertIsNone(resolve_goalpost_texture_rx3_path(self.color_root, "DoesNotExist"))

    def test_a_pack_with_no_rx3_at_all_returns_none(self) -> None:
        pack = self.color_root / "Empty"
        pack.mkdir()
        (pack / "goalpost_cm.png").write_bytes(b"img")
        self.assertIsNone(resolve_goalpost_texture_rx3_path(self.color_root, "Empty"))


class MatchAssetRx3FilesTests(unittest.TestCase):
    """The .rx3 files the Match Assets preview shows for a ball/referee/wipe/
    adboard pack -- the same set install_tracked_files would copy into the game."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.pack = Path(self._tmp.name) / "Pack"
        self.pack.mkdir()

    def touch(self, rel: str) -> Path:
        path = self.pack / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"x")
        return path

    def test_lists_every_rx3_sorted_and_ignores_other_files(self) -> None:
        b = self.touch("specificwipe_0_996_1.rx3")
        a = self.touch("specificwipe_0_996_0.rx3")
        self.touch("preview.png")
        self.touch("notes.txt")
        self.assertEqual(match_asset_rx3_files(self.pack), [a, b])

    def test_finds_rx3_in_subfolders_and_whatever_the_extension_case(self) -> None:
        # install_tracked_files walks the pack with rglob, so a nested file is installed too.
        top = self.touch("a.rx3")
        nested = self.touch("sub/b.RX3")
        self.assertEqual(match_asset_rx3_files(self.pack), [top, nested])

    def test_a_directory_named_like_an_rx3_is_not_a_file(self) -> None:
        (self.pack / "folder.rx3").mkdir()
        self.assertEqual(match_asset_rx3_files(self.pack), [])

    def test_missing_folder_or_a_file_instead_of_a_folder_gives_nothing(self) -> None:
        self.assertEqual(match_asset_rx3_files(self.pack / "absent"), [])
        self.assertEqual(match_asset_rx3_files(self.touch("plain.rx3")), [])


class ClearGeneratedCacheTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.base_dir = Path(self._tmp.name)
        self.runtime_dir = self.base_dir / "runtime"
        self.runtime_dir.mkdir()

    def test_removes_known_cache_subdirs_and_reports_freed_bytes(self) -> None:
        names = ("goalpost_texture_previews", "kitmix_previews", "kitmix_imports", "kit_art_cache", "match_asset_previews")
        self.assertEqual(GENERATED_CACHE_SUBDIRS, names)
        for name in names:
            d = self.runtime_dir / name
            d.mkdir()
            (d / "a.png").write_bytes(b"x" * 10)

        bytes_freed, folders_removed = clear_generated_cache(self.base_dir)

        self.assertEqual(bytes_freed, 50)
        self.assertEqual(folders_removed, 5)
        for name in names:
            self.assertFalse((self.runtime_dir / name).exists())

    def test_removes_orphaned_stadium_extraction_temp_folders(self) -> None:
        leftover = self.runtime_dir / "server16_stad_ab12cd"
        leftover.mkdir()
        (leftover / "model.rx3").write_bytes(b"data")

        bytes_freed, folders_removed = clear_generated_cache(self.base_dir)

        self.assertEqual(bytes_freed, 4)
        self.assertEqual(folders_removed, 1)
        self.assertFalse(leftover.exists())

    def test_never_touches_log_or_settings_files(self) -> None:
        (self.runtime_dir / "server16.log").write_text("log")
        (self.runtime_dir / "settings.json").write_text("{}")

        clear_generated_cache(self.base_dir)

        self.assertTrue((self.runtime_dir / "server16.log").exists())
        self.assertTrue((self.runtime_dir / "settings.json").exists())

    def test_missing_runtime_dir_is_a_no_op(self) -> None:
        empty_base = self.base_dir / "no_runtime_here"
        self.assertEqual(clear_generated_cache(empty_base), (0, 0))

    def test_no_cache_subdirs_present_is_a_no_op(self) -> None:
        self.assertEqual(clear_generated_cache(self.base_dir), (0, 0))


class ClearPreviousSessionCacheTests(unittest.TestCase):
    SESSION_START = 1_800_000_000.0

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.base_dir = Path(self._tmp.name)
        self.runtime_dir = self.base_dir / "runtime"
        self.runtime_dir.mkdir()

    def file(self, relative: str, size: int, before_session: bool) -> Path:
        path = self.runtime_dir / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"x" * size)
        stamp = self.SESSION_START - 60 if before_session else self.SESSION_START + 60
        os.utime(path, (stamp, stamp))
        return path

    def test_only_files_from_before_this_session_go_and_empty_folders_with_them(self) -> None:
        old_art = self.file("kit_art_cache/kit_v3_46_aaaa.png", 10, before_session=True)
        new_art = self.file("kit_art_cache/kit_v3_46_bbbb.png", 20, before_session=False)
        old_pack = self.file("match_asset_previews/wipe/OldPack/specificwipe/0.png", 30, before_session=True)
        self.file("match_asset_previews/wipe/OldPack/specificwipe/manifest.json", 5, before_session=True)
        old_temp = self.file("server16_stad_ab12cd/model.rx3", 4, before_session=True)

        self.assertEqual(clear_previous_session_cache(self.base_dir, self.SESSION_START), (49, 4))

        self.assertFalse(old_art.exists())
        self.assertTrue(new_art.exists())
        self.assertFalse(old_pack.exists())
        self.assertFalse((self.runtime_dir / "match_asset_previews").exists())
        self.assertFalse(old_temp.parent.exists())

    def test_a_file_held_open_is_skipped(self) -> None:
        held = self.file("kitmix_previews/held.png", 7, before_session=True)
        self.file("kitmix_previews/free.png", 3, before_session=True)
        with open(held, "rb"):
            self.assertEqual(clear_previous_session_cache(self.base_dir, self.SESSION_START), (3, 1))
        self.assertTrue(held.exists())

    def test_never_touches_log_or_settings_files(self) -> None:
        log = self.file("server16.log", 3, before_session=True)
        settings = self.file("settings.json", 2, before_session=True)
        clear_previous_session_cache(self.base_dir, self.SESSION_START)
        self.assertTrue(log.exists() and settings.exists())

    def test_missing_runtime_dir_is_a_no_op(self) -> None:
        self.assertEqual(clear_previous_session_cache(self.base_dir / "absent", self.SESSION_START), (0, 0))


if __name__ == "__main__":
    unittest.main()
