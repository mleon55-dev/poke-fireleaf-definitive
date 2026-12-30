#!/usr/bin/env python3
"""run.py --replay with logs missing: it must name each one, carry on with every
check that does not need it, and exit nonzero without a traceback.

Works on a temporary copy of the archived logs; the originals are only read.
"""
import argparse
import hashlib
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
WORK = HERE.parents[1] / "build" / "stickyhold-test"

# name: (logs removed, cases passed, pre-fix negatives, mutations rejected, text that must be printed)
SCENARIOS = {
    "nothing missing": ([], 128, 18, 44, []),
    "retail 1.1 used as a comparison": (
        ["stock-firered_rev1-thief-ko"], 125, 18, 44,
        ["skipped comparison of pre-fix thief-ko with stock 1.1",
         "skipped comparison of fixed thief-ko with stock 1.1",
         "skipped comparison in mutation 'remove foeFaints'"]),
    "pre-fix": (["prefix-leafgreen-covet-ko"], 127, 17, 44,
                ["skipped pre-fix covet-ko judged as fixed"]),
    "fixed, used by mutations": (
        ["fixed-firered-thief-ko"], 127, 18, 36,
        ["skipped mutation 'remove foeFaints'", "skipped mutation 'retail foe faint count'"]),
    "retail 1.0": (["stock-leafgreen-enemy-thief-ko"], 127, 18, 44,
                   ["skipped stock 1.0 enemy-thief-ko"]),
    "one of each": (
        ["stock-firered_rev1-thief-ko", "prefix-leafgreen-covet-ko", "fixed-leafgreen-thief-ko-dbond",
         "stock-firered-thief-ko-plain"], 122, 17, 35,
        ["skipped mutation 'remove Destiny Bond message'"]),
    "whole archive": (None, 0, 0, 0, []),
}


def digest(runs):
    total = hashlib.sha256()
    for log in sorted(runs.glob("*/run.log")):
        total.update(log.parent.name.encode() + log.read_bytes())
    return total.hexdigest()


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--work", type=Path, default=WORK, help="the archive to copy")
    parser.add_argument("--show", action="store_true", help="print each replay's diagnostics")
    args = parser.parse_args()
    logs = sorted((args.work / "runs").glob("*/run.log"))
    if len(logs) != 128:
        sys.exit(f"{args.work / 'runs'} holds {len(logs)} logs, wanted 128")
    before, failed = digest(args.work / "runs"), 0
    for name, (removed, cases, negatives, mutations, texts) in SCENARIOS.items():
        with tempfile.TemporaryDirectory(prefix="stickyhold-replay-") as folder:
            runs = Path(folder).resolve() / "runs"
            runs.mkdir()
            for log in logs:
                (runs / log.parent.name).mkdir()
                shutil.copy(log, runs / log.parent.name / "run.log")
            gone = [runs / label / "run.log" for label in (removed if removed is not None
                                                          else [log.parent.name for log in logs])]
            for path in gone:
                path.unlink()
            done = subprocess.run([sys.executable, str(HERE / "run.py"), "--replay", "--work", folder],
                                  capture_output=True, text=True)
        output = done.stdout + done.stderr
        lines = output.splitlines()
        problems = []
        if done.returncode != (1 if gone else 0):
            problems.append(f"exit status {done.returncode}")
        if "Traceback" in output or done.stderr:
            problems.append(f"traceback or stderr output: {done.stderr[-300:]}")
        summary = (f"cases passed {cases}/128; pre-fix judged as fixed {negatives}/18 affected cases fail; "
                   f"mutations rejected {mutations}/44")
        if summary not in lines:
            problems.append(f"summary is not '{summary}'")
        texts = texts + [f"missing log: {path}" for path in gone]
        problems += [f"not printed: {text}" for text in texts if not any(text in line for line in lines)]
        other = [line for line in lines if line.startswith("FAIL:") and not line.startswith("FAIL: missing log: ")]
        if other:
            problems.append(f"failures besides missing logs: {other[:3]}")
        failed += bool(problems)
        print(f"{'PASS' if not problems else 'FAIL'} {name:<32} exit {done.returncode}, {len(gone)} removed; "
              f"{cases}/128 cases, {negatives}/18 negatives, {mutations}/44 mutations"
              + ("" if not problems else ": " + "; ".join(problems)))
        if args.show and len(gone) <= 4:
            for line in lines:
                if line.startswith(("missing log:", "FAIL:", "replay ")) or " skipped " in line:
                    print("     ", line)
    if digest(args.work / "runs") != before:
        failed += 1
        print("FAIL an original log changed")
    print(f"{len(SCENARIOS) - failed}/{len(SCENARIOS)} scenarios passed; original logs sha256 {before[:16]}")
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
