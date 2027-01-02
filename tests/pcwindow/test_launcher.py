#!/usr/bin/env python3
"""run.py's launcher under failure, with mocks: no ROM, toolchain or mGBA.

A fake emulator process and clock replace subprocess.Popen and time. Each case
checks what the launcher reports, that it kills only a still-running process,
and that the emulator's qt.ini is byte for byte as it was (or still absent).

    python -B tests/pcwindow/test_launcher.py
"""
import argparse
import contextlib
import io
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import run

ROM = "pokefirered_rev1"
SETTINGS = b"[General]\r\nsentinel=\xff\x00 kept as bytes\r\n"


class Clock:
    def __init__(self):
        self.now, self.on_sleep = 1000.0, None

    def time(self):
        return self.now

    def sleep(self, seconds):
        self.now += seconds
        if self.on_sleep:
            self.on_sleep()


class Process:
    def __init__(self, exit_code=None):
        self.code, self.killed, self.waited = exit_code, 0, 0

    def poll(self):
        return self.code

    def kill(self):
        self.killed, self.code = self.killed + 1, -9

    def wait(self):
        self.waited += 1


class Launcher(unittest.TestCase):
    def setUp(self):
        root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, root, ignore_errors=True)
        self.work, self.romdir, emulator = root / "work", root / "roms", root / "mgba"
        for folder in (self.work, self.romdir, emulator):
            folder.mkdir()
        (self.romdir / f"{ROM}.gba").write_bytes(b"not a rom")
        self.settings = emulator / "qt.ini"
        self.args = argparse.Namespace(mgba=str(emulator / "mGBA.exe"), msys="unused", romdir=self.romdir,
                                       cycles=1, control_cycles=1, timeout=900, stall=120, probe=False,
                                       nop_assert=False)
        self.log = self.work / ROM / "run.log"
        self.clock, self.process, self.started, self.installed = Clock(), Process(), [], None
        patches = [mock.patch.object(run, "time", self.clock),
                   mock.patch.object(run.subprocess, "Popen", self.popen),
                   mock.patch.object(run, "symbols", lambda *_: {"gMain": 1}),
                   mock.patch.object(run, "fixtures", lambda *_: (run.Site(0x08000000, 4), {}))]
        for patch in patches:
            patch.start()
            self.addCleanup(patch.stop)
        self.at_start = lambda: None

    def popen(self, command):
        self.started.append(command)
        self.installed = self.settings.read_bytes()
        self.at_start()
        return self.process

    def launch(self):
        with contextlib.redirect_stdout(io.StringIO()):
            return run.run(self.args, self.work, ROM, b"\0")[0]

    def assert_restored(self, before):
        if before is None:
            self.assertFalse(self.settings.exists(), "qt.ini was left behind")
        else:
            self.assertEqual(self.settings.read_bytes(), before)

    def both_settings_states(self):
        for before in (SETTINGS, None):
            with self.subTest(settings="present" if before else "absent"):
                self.settings.unlink(missing_ok=True)
                if before:
                    self.settings.write_bytes(before)
                self.process, self.started = Process(), []
                yield before

    def test_emulator_does_not_start(self):
        for error in (FileNotFoundError, PermissionError, OSError):
            for before in self.both_settings_states():
                with mock.patch.object(run.subprocess, "Popen", mock.Mock(side_effect=error("no start"))):
                    self.assertRaises(error, self.launch)
                self.assert_restored(before)

    def test_autorun_is_installed_only_for_the_run(self):
        self.settings.write_bytes(SETTINGS)
        self.process = Process(exit_code=0)
        self.launch()
        self.assertIn(b"[autorunSettings]", self.installed)
        self.assert_restored(SETTINGS)

    def test_exit_before_any_log(self):
        for before in self.both_settings_states():
            self.process = Process(exit_code=0)
            problems = self.launch()
            self.assertTrue(any("done=1 is missing" in p for p in problems), problems)
            self.assertEqual(self.process.killed, 0)
            self.assert_restored(before)

    def test_crash_with_a_partial_log(self):
        self.process = Process(exit_code=3)
        self.at_start = lambda: self.log.write_text("started=1\nb_cycles=4")
        problems = self.launch()
        self.assertTrue(any("done=1 is missing" in p for p in problems), problems)
        self.assert_restored(None)

    def test_script_error(self):
        self.at_start = lambda: self.log.write_text("error=boom\ndone=1\n")
        problems = self.launch()
        self.assertTrue(any("error='boom'" in p for p in problems), problems)

    def test_stall_kills_the_process(self):
        for before in self.both_settings_states():
            self.at_start = lambda: self.log.write_text("started=1\n")
            start = self.clock.now
            problems = self.launch()
            self.assertEqual((self.process.killed, self.process.waited), (1, 1))
            self.assertTrue(self.args.stall < self.clock.now - start < self.args.stall + 5)
            self.assertTrue(problems)
            self.assert_restored(before)

    def test_deadline_kills_a_process_that_keeps_logging(self):
        self.settings.write_bytes(SETTINGS)

        def grow():
            with self.log.open("a") as log:
                log.write("tick\n")

        self.at_start = grow
        self.clock.on_sleep = grow
        start = self.clock.now
        problems = self.launch()
        self.assertEqual(self.process.killed, 1)
        self.assertTrue(self.args.timeout <= self.clock.now - start < self.args.timeout + 5)
        self.assertTrue(problems)
        self.assert_restored(SETTINGS)

    def test_interrupt_kills_the_process_and_restores(self):
        for before in self.both_settings_states():
            self.clock.on_sleep = mock.Mock(side_effect=KeyboardInterrupt)
            self.assertRaises(KeyboardInterrupt, self.launch)
            self.assertEqual((self.process.killed, self.process.waited), (1, 1))
            self.assert_restored(before)

    def test_an_earlier_log_is_not_read_as_this_run(self):
        self.log.parent.mkdir()
        self.log.write_text("b_cycles=1\ndone=1\n")
        self.process = Process(exit_code=0)
        with mock.patch.object(run, "judge", lambda rom, result, faults, *_: list(faults)):
            problems = self.launch()
        self.assertTrue(any("done=1 is missing" in p for p in problems), problems)

    def test_an_earlier_log_that_cannot_be_removed_stops_the_run(self):
        self.log.parent.mkdir()
        self.log.write_text("done=1\n")
        self.settings.write_bytes(SETTINGS)
        with mock.patch.object(run.shutil, "rmtree", lambda *a, **k: None):
            self.assertRaises(FileExistsError, self.launch)
        self.assertEqual(self.started, [])
        self.assert_restored(SETTINGS)

    def test_missing_rom_leaves_settings_alone(self):
        (self.romdir / f"{ROM}.gba").unlink()
        self.settings.write_bytes(SETTINGS)
        self.assertRaises(FileNotFoundError, self.launch)
        self.assertEqual(self.started, [])
        self.assert_restored(SETTINGS)

    def test_unreadable_settings_start_nothing(self):
        self.settings.mkdir()
        self.assertRaises(OSError, self.launch)
        self.assertEqual(self.started, [])
        self.assertTrue(self.settings.is_dir())

    def suite_exit(self, problems):
        argv = ["run.py", "--workdir", str(self.work), "--romdir", str(self.romdir)]
        output = io.StringIO()
        with mock.patch.object(run.sys, "argv", argv), \
                mock.patch.object(run, "build_stub", lambda *_: b"\0"), \
                mock.patch.object(run, "run", lambda args, work, rom, stub: (problems.get(rom, []), {})), \
                contextlib.redirect_stdout(output), self.assertRaises(SystemExit) as stop:
            run.main()
        return stop.exception.code, output.getvalue().splitlines()

    def test_suite_exit_status_and_verdict_lines(self):
        code, lines = self.suite_exit({})
        verdicts = [line for line in lines if line.endswith((" PASS", " FAIL"))]
        self.assertEqual((code, len(verdicts)), (0, 16))
        code, lines = self.suite_exit({ROM: ["log: error='boom' was logged"]})
        self.assertEqual(code, "1 case(s) failed")
        self.assertEqual([line for line in lines if line.endswith(" FAIL")],
                         [f"{ROM} {case} FAIL" for case in run.CASES])


if __name__ == "__main__":
    unittest.main(verbosity=2)
