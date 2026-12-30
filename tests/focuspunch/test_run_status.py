#!/usr/bin/env python3
"""The suite must fail when a run errored or did not finish.

Replays the logs run.py left under build/focuspunch-test through its main(),
without mGBA, and writes nothing there. The negative controls change one log in
memory and leave every scenario record as it was. Run run.py first.
"""
import contextlib
import importlib.util
import io
import sys
import unittest
from pathlib import Path
from unittest import mock

# The runner imports tests/roamer/run.py as "run", so load it under another name.
spec = importlib.util.spec_from_file_location("focuspunch_run", Path(__file__).resolve().with_name("run.py"))
suite = importlib.util.module_from_spec(spec)
spec.loader.exec_module(suite)

WORK = suite.REPO / "build" / "focuspunch-test"
RUNS = [(version, label) for version in suite.VERSIONS for label in suite.BUILDS]


class MemoryLog:
    """What parse() needs from a log path, with the text held in memory."""

    def __init__(self, path, text):
        self.path, self.text = path, text

    def exists(self):
        return True

    def read_text(self, **_):
        return self.text

    def __str__(self):
        return str(self.path)


def archived(version, label):
    path = WORK / f"run-{version}-{label}" / "run.log"
    return MemoryLog(path, path.read_text(errors="replace"))


def replay(changed=None):
    """main() on all eight logs; "changed" replaces the log of one (version, label)."""
    changed = changed or {}

    def fake_run(args, work, version, label, rom, stub):
        key = version, label
        return suite.collect(version, label, changed.get(key) or archived(*key))

    out = io.StringIO()
    with mock.patch.object(suite, "run", fake_run), mock.patch.object(suite, "build_stub", lambda *_: []), \
            mock.patch.object(sys, "argv", ["run.py", "--workdir", str(WORK)]), \
            contextlib.redirect_stdout(out):
        try:
            suite.main()
        except SystemExit as stop:
            return stop.code, out.getvalue().splitlines()
    raise AssertionError("main() returned without an exit code")


def without_done(text):
    return "".join(line for line in text.splitlines(True) if not line.startswith("done|"))


def with_error(text):
    return text.replace("done|", "error|injected failure\ndone|")


class RunStatus(unittest.TestCase):
    def test_archived_logs_pass(self):
        code, lines = replay()
        for version, label in RUNS:
            passed = [l for l in lines if l.split()[:2] == [version, label] and l.endswith("PASS")]
            print(f"{version} {label}: {len(passed)}/{len(suite.CASES)}")
            self.assertEqual(len(passed), len(suite.CASES))
        self.assertEqual((code, lines[-1]), (0, "112/112 passed"))

    def control(self, change, reason):
        for version, label in RUNS:
            with self.subTest(version=version, build=label):
                original = archived(version, label)
                altered = MemoryLog(original.path, change(original.text))
                self.assertNotEqual(altered.text, original.text)
                self.assertEqual(suite.parse(altered)[0], suite.parse(original)[0])
                code, lines = replay({(version, label): altered})
                diagnostic = f"{version} {label}: {reason} (see {original.path})"
                print(f"{version} {label}: exit {code}, {reason}")
                self.assertEqual(code, 1)
                self.assertIn(f"FAIL: {diagnostic}", lines)
                self.assertIn("112/112 passed", lines)  # no scenario verdict changed
                self.assertEqual(lines[-2:], ["1 run(s) failed:", f"  {diagnostic}"])

    def test_missing_done_fails(self):
        self.control(without_done, "script did not finish (no done marker)")

    def test_error_with_done_fails(self):
        self.control(with_error, "script error: injected failure")


if __name__ == "__main__":
    unittest.main()
