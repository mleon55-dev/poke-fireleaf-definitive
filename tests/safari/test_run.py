#!/usr/bin/env python3
"""run_rom() cleanup after mGBA launch, kill and wait outcomes. Never launches mGBA."""
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import run

# CRLF, a lone LF and a non-UTF-8 byte: only a byte-for-byte restore keeps these.
ORIGINAL = b"[General]\r\nkey=\xff\nlast=1"
ROM = "pokefirered"


class SettingsCleanup(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        root = Path(folder.name)
        constants = root / "include" / "constants"
        constants.mkdir(parents=True)
        (constants / "battle_string_ids.h").write_text("#define STRINGID_PKMNWATCHINGCAREFULLY 285\n")
        (root / f"{ROM}.gba").write_bytes(b"not a rom")
        (root / "mgba").mkdir()
        self.settings = root / "mgba" / "qt.ini"
        self.work = root / "work"
        self.args = SimpleNamespace(mgba=str(root / "mgba" / "mGBA.exe"), msys="unused", timeout=0)
        symbols = dict.fromkeys(run.SYMBOLS, 0)
        for patch in (mock.patch.object(run, "REPO", root),
                      mock.patch.object(run, "symbols", return_value=(symbols, [])),
                      mock.patch.object(run, "build_stub", return_value=b"")):
            patch.start()
            self.addCleanup(patch.stop)

    def run_rom(self, launch):
        with mock.patch.object(run.subprocess, "Popen", side_effect=launch) as popen:
            try:
                return run.run_rom(self.args, self.work, ROM, ["control_run"])
            finally:
                popen.assert_called_once()

    def fail_launch(self):
        written = []

        def launch(command):
            written.append(self.settings.read_bytes())
            raise OSError("simulated launch failure")

        with self.assertRaisesRegex(OSError, "^simulated launch failure$"):
            self.run_rom(launch)
        self.assertIn(b"[autorunSettings]", written[0])  # there was something to clean up

    def test_launch_failure_restores_existing_settings(self):
        self.settings.write_bytes(ORIGINAL)
        self.fail_launch()
        self.assertEqual(self.settings.read_bytes(), ORIGINAL)

    def test_launch_failure_removes_temporary_settings(self):
        self.fail_launch()
        self.assertFalse(self.settings.exists())

    def test_running_process_is_killed_and_settings_restored(self):
        self.settings.write_bytes(ORIGINAL)
        process = mock.Mock(**{"poll.return_value": None})
        self.assertEqual(self.run_rom(lambda command: process), [])
        process.kill.assert_called_once_with()
        process.wait.assert_called_once_with()
        self.assertEqual(self.settings.read_bytes(), ORIGINAL)

    def fail_cleanup(self, method, original):
        if original is not None:
            self.settings.write_bytes(original)
        error = OSError(f"simulated {method} failure")
        process = mock.Mock(**{"poll.return_value": None, f"{method}.side_effect": error})
        written = []

        def launch(command):
            written.append(self.settings.read_bytes())
            return process

        with self.assertRaisesRegex(OSError, f"^simulated {method} failure$") as raised:
            self.run_rom(launch)
        self.assertIs(raised.exception, error)
        getattr(process, method).assert_called_once_with()
        self.assertIn(b"[autorunSettings]", written[0])
        if original is None:
            self.assertFalse(self.settings.exists())
        else:
            self.assertEqual(self.settings.read_bytes(), original)

    def test_kill_failure_restores_existing_settings(self):
        self.fail_cleanup("kill", ORIGINAL)

    def test_kill_failure_removes_temporary_settings(self):
        self.fail_cleanup("kill", None)

    def test_wait_failure_restores_existing_settings(self):
        self.fail_cleanup("wait", ORIGINAL)

    def test_wait_failure_removes_temporary_settings(self):
        self.fail_cleanup("wait", None)


if __name__ == "__main__":
    unittest.main()
