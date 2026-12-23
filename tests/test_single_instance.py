"""single_instance: one Server 16 per install folder."""

from __future__ import annotations

import ctypes
import os
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from server16_py import single_instance
from server16_py.single_instance import acquire, claim_or_hand_over, instance_key, running_pid

REPO = Path(__file__).resolve().parent.parent


class SingleInstanceTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.folder = Path(self._tmp.name) / "Server16"
        self.folder.mkdir()
        self.locks = []

    def tearDown(self) -> None:
        for lock in self.locks:
            lock.release()
        self._tmp.cleanup()

    def take(self, folder=None, wait_s=0.0):
        lock = acquire(folder or self.folder, wait_s=wait_s)
        if lock is not None:
            self.locks.append(lock)
        return lock

    def test_second_claim_for_the_same_folder_fails_until_released(self) -> None:
        first = self.take()
        self.assertIsNotNone(first)
        self.assertIsNone(self.take())
        first.release()
        self.assertIsNotNone(self.take())

    def test_held_name_is_the_live_lock_of_this_process(self) -> None:
        lock = self.take()
        name = single_instance.held_name()
        self.assertEqual(name, f"Local\\CGFS16_Server16_{instance_key(self.folder)}")
        kernel = ctypes.WinDLL("kernel32")
        kernel.OpenMutexW.restype = ctypes.c_void_p
        handle = kernel.OpenMutexW(0x00100000, False, name)   # SYNCHRONIZE, as SERVER16_Menu.asi does
        self.assertTrue(handle)
        kernel.CloseHandle(ctypes.c_void_p(handle))
        lock.release()
        self.assertEqual(single_instance.held_name(), "")
        self.assertFalse(kernel.OpenMutexW(0x00100000, False, name))

    def test_other_folders_are_independent(self) -> None:
        other = Path(self._tmp.name) / "OtherCopy"
        other.mkdir()
        self.assertIsNotNone(self.take())
        self.assertIsNotNone(self.take(other))

    def test_key_ignores_case_and_spelling_of_the_path(self) -> None:
        upper = Path(str(self.folder).upper())
        self.assertEqual(instance_key(self.folder), instance_key(upper))
        self.assertEqual(instance_key(self.folder), instance_key(self.folder / "sub" / ".."))

    def test_holder_publishes_its_pid(self) -> None:
        self.take()
        self.assertEqual(running_pid(self.folder), os.getpid())

    def test_waits_for_a_copy_that_is_closing(self) -> None:
        first = self.take()
        threading.Timer(0.4, first.release).start()
        started = time.monotonic()
        self.assertIsNotNone(self.take(wait_s=3.0))
        self.assertLess(time.monotonic() - started, 2.5)

    def test_another_process_is_refused_while_held(self) -> None:
        self.take()
        script = ("import sys; from pathlib import Path; "
                  "from server16_py.single_instance import acquire; "
                  "print('held' if acquire(Path(sys.argv[1]), wait_s=0) is None else 'free')")
        result = subprocess.run([sys.executable, "-c", script, str(self.folder)],
                                cwd=REPO, capture_output=True, text=True, timeout=60)
        self.assertEqual(result.stdout.strip(), "held", result.stderr)

    def test_hand_over_brings_the_running_window_forward_without_a_message(self) -> None:
        self.take()
        with mock.patch.object(single_instance, "bring_to_front", return_value=True) as front, \
                mock.patch("ctypes.windll.user32.MessageBoxW") as box:
            self.assertIsNone(claim_or_hand_over(self.folder))
        front.assert_called_once_with(os.getpid())
        box.assert_not_called()

    def test_hand_over_without_a_window_waits_then_explains(self) -> None:
        self.take()
        with mock.patch.object(single_instance, "bring_to_front", return_value=False), \
                mock.patch.object(single_instance, "acquire", wraps=lambda d, wait_s=4.0: None), \
                mock.patch("ctypes.windll.user32.MessageBoxW") as box:
            self.assertIsNone(claim_or_hand_over(self.folder))
        _hwnd, text, title, _flags = box.call_args.args
        self.assertIn(str(self.folder), text)
        self.assertTrue(title)

    def test_free_folder_is_claimed(self) -> None:
        lock = claim_or_hand_over(self.folder)
        self.assertIsNotNone(lock)
        self.locks.append(lock)
        self.assertIsNone(self.take())

    def test_bring_to_front_without_pid_is_a_no_op(self) -> None:
        self.assertFalse(single_instance.bring_to_front(0))


if __name__ == "__main__":
    unittest.main()
