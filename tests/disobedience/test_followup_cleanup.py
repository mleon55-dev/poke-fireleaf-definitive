#!/usr/bin/env python3
"""followup.py ends the mGBA process it started and puts its private qt.ini back,
however a run ends, including when the process cannot be started.

No emulator, ROM or build tool is used: Popen is replaced by a stand-in.

    python tests/disobedience/test_followup_cleanup.py
"""
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import followup as f


class Process:
    def __init__(self, exited=False):
        self.exited, self.killed, self.waited = exited, False, False

    def poll(self):
        return 0 if self.exited or self.killed else None

    def kill(self):
        self.killed = True

    def wait(self):
        self.waited = True


# Not valid UTF-8 and with CRLF endings, so only a byte copy restores it.
SETTINGS = b"[General]\r\nlanguage=\xff\r\n"


class Cleanup(unittest.TestCase):
    def start(self, process, timeout=0, sleep=None, finished=False, settings=SETTINGS, launch_error=None):
        """Run one case against the stand-in, then check qt.ini is as it was."""
        with tempfile.TemporaryDirectory() as folder:
            work = Path(folder)
            (work / "roms").mkdir()
            (work / "mgba").mkdir()
            (work / "roms" / "rom.gba").write_bytes(b"rom")
            ini = work / "mgba" / "qt.ini"
            if settings is not None:
                ini.write_bytes(settings)
            args = SimpleNamespace(roms=work / "roms", mgba=work / "mgba" / "mGBA.exe", timeout=timeout)
            sym = {name: 0x08000000 for name in f.SYMBOLS + f.SCRIPTS + ["HandleInputChooseAction"]}
            functions = [(0x08000000, "first"), (0x08000100, "last")]

            def popen(command):
                self.assertIn(b"autorun", ini.read_bytes().lower())  # the run's own settings
                if launch_error:
                    raise launch_error
                if finished:
                    (work / "runs" / "stock-stomp" / "run.log").write_text("started|x\nfinished|1\n")
                return process

            try:
                with mock.patch.object(f.subprocess, "Popen", popen), \
                        mock.patch.object(f.time, "sleep", sleep or (lambda _: None)):
                    f.run(args, work, "stock", "rom", f.CASES["stomp"], b"\0", (sym, functions, 0))
            finally:
                self.assertEqual(ini.read_bytes() if ini.exists() else None, settings)

    def test_finished_run_is_ended(self):
        process = Process()
        self.start(process, timeout=60, finished=True)
        self.assertTrue(process.killed and process.waited)

    def test_timed_out_run_is_ended(self):
        process = Process()
        self.start(process)
        self.assertTrue(process.killed and process.waited)

    def test_interrupted_run_is_ended(self):
        process = Process()

        def interrupt(_):
            raise KeyboardInterrupt

        with self.assertRaises(KeyboardInterrupt):
            self.start(process, timeout=60, sleep=interrupt)
        self.assertTrue(process.killed and process.waited)

    def test_stalled_run_is_ended(self):
        process = Process()
        with mock.patch.object(f, "STALL", 0):
            self.start(process, timeout=60)
        self.assertTrue(process.killed and process.waited)

    def test_exited_process_is_left_alone(self):
        process = Process(exited=True)
        self.start(process, timeout=60)
        self.assertFalse(process.killed)

    def test_finished_run_restores_settings(self):
        for settings in (SETTINGS, None):
            with self.subTest(settings=settings):
                self.start(Process(), timeout=60, finished=True, settings=settings)

    def test_interrupted_run_removes_new_settings(self):
        def interrupt(_):
            raise KeyboardInterrupt

        with self.assertRaises(KeyboardInterrupt):
            self.start(Process(), timeout=60, sleep=interrupt, settings=None)

    def launch_fails(self, settings):
        """No process exists to end; the launch error itself must come through."""
        error = OSError("stand-in launch failure")
        with self.assertRaises(OSError) as caught:
            self.start(None, settings=settings, launch_error=error)
        self.assertIs(caught.exception, error)

    def test_failed_launch_restores_existing_settings(self):
        self.launch_fails(SETTINGS)

    def test_failed_launch_removes_new_settings(self):
        self.launch_fails(None)


if __name__ == "__main__":
    unittest.main()
