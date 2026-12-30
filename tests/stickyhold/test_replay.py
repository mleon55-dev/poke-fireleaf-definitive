#!/usr/bin/env python3
"""run.py --replay with logs missing: it must name each one, carry on with every
check that does not need it, and exit nonzero without a traceback.

Works on a temporary copy of the archived logs; the originals are only read.
Takes an older archive of single-turn cases, one that also has the two-turn
cases, one that has the foe-* cases as well, or one that has the roleplay and
trace cases too, and removes some of each group it holds.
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

TWO_TURN_NOTE = "two-turn-cases.txt"
TWO_TURN_CASES = [f"{move}-ko-{what}" for move in ("thief", "covet")
                  for what in ("grudge", "nogrudge", "swap", "noswap")]
FOE_NOTE = "foe-doubles-cases.txt"
FOE_CASES = [f"foe-{move}-ko-{what}" for move in ("thief", "covet")
             for what in ("grudge", "nogrudge", "swap", "noswap")]
GAIN_NOTE = "gained-ability-cases.txt"
GAIN_CASES = [f"{move}-ko-{route}{control}" for move in ("thief", "covet")
              for route in ("roleplay", "trace") for control in ("", "-plain")]
LABELS = ("stock-firered_rev1", "stock-leafgreen_rev1", "prefix-firered", "prefix-leafgreen",
          "fixed-firered", "fixed-leafgreen")
# (logs, cases, pre-fix negatives, mutations) in a complete archive
OLDER, TWO_TURN, FOE = (128, 128, 18, 44), (176, 176, 30, 90), (224, 224, 42, 146)
GAIN = (272, 272, 50, 208)

# name: (logs removed, then what is lost: cases passed, pre-fix negatives,
#        mutations rejected; text that must be printed)
SCENARIOS = {
    "nothing missing": ([], 0, 0, 0, []),
    "retail 1.1 used as a comparison": (
        ["stock-firered_rev1-thief-ko"], 3, 0, 0,
        ["skipped comparison of pre-fix thief-ko with stock 1.1",
         "skipped comparison of fixed thief-ko with stock 1.1",
         "skipped comparison in mutation 'remove foeFaints'"]),
    "pre-fix": (["prefix-leafgreen-covet-ko"], 1, 1, 0,
                ["skipped pre-fix covet-ko judged as fixed"]),
    "fixed, used by mutations": (
        ["fixed-firered-thief-ko"], 1, 0, 8,
        ["skipped mutation 'remove foeFaints'", "skipped mutation 'retail foe faint count'"]),
    "retail 1.0": (["stock-leafgreen-enemy-thief-ko"], 1, 0, 0,
                   ["skipped stock 1.0 enemy-thief-ko"]),
    "one of each": (
        ["stock-firered_rev1-thief-ko", "prefix-leafgreen-covet-ko", "fixed-leafgreen-thief-ko-dbond",
         "stock-firered-thief-ko-plain"], 6, 1, 9,
        ["skipped mutation 'remove Destiny Bond message'"]),
}
# Added for a current archive. A two-turn log that is gone must still be asked for.
TWO_TURN_SCENARIOS = {
    "two-turn retail comparison": (
        ["stock-firered_rev1-thief-ko-grudge"], 3, 0, 0,
        ["skipped comparison of fixed thief-ko-grudge with stock 1.1",
         "skipped comparison in mutation 'Thief not drained'"]),
    "two-turn pre-fix": (["prefix-leafgreen-covet-ko-grudge"], 1, 1, 0,
                         ["skipped pre-fix covet-ko-grudge judged as fixed"]),
    "two-turn fixed, mutations": (
        ["fixed-leafgreen-thief-ko-swap"], 1, 0, 5, ["skipped mutation 'remove Skill Swap message'"]),
    "every two-turn log": ([f"{label}-{name}" for label in LABELS for name in TWO_TURN_CASES], 48, 12, 46, []),
}
# Added for an archive with the foe-* cases.
FOE_SCENARIOS = {
    "foe retail comparison": (
        ["stock-firered_rev1-foe-thief-ko-grudge"], 3, 0, 0,
        ["skipped comparison of fixed foe-thief-ko-grudge with stock 1.1",
         "skipped comparison in mutation 'foe: teammate hit instead'"]),
    "foe pre-fix": (["prefix-leafgreen-foe-covet-ko-grudge"], 1, 1, 0,
                    ["skipped pre-fix foe-covet-ko-grudge judged as fixed"]),
    "foe fixed, mutations": (
        ["fixed-leafgreen-foe-thief-ko-swap"], 1, 0, 5, ["skipped mutation 'foe: remove Skill Swap message'"]),
    "every foe log": ([f"{label}-{name}" for label in LABELS for name in FOE_CASES], 48, 12, 56, []),
}
# Added for an archive with the roleplay and trace cases.
GAIN_SCENARIOS = {
    "gain retail comparison": (
        ["stock-firered_rev1-thief-ko-roleplay"], 3, 0, 0,
        ["skipped comparison of fixed thief-ko-roleplay with stock 1.1",
         "skipped comparison in mutation 'gain: remove the Role Play record'"]),
    "gain pre-fix": (["prefix-leafgreen-covet-ko-trace"], 1, 1, 0,
                     ["skipped pre-fix covet-ko-trace judged as fixed"]),
    "gain fixed, mutations": (
        ["fixed-leafgreen-covet-ko-trace"], 1, 0, 7, ["skipped mutation 'gain: remove Trace message'"]),
    "every gain log": ([f"{label}-{name}" for label in LABELS for name in GAIN_CASES], 48, 8, 62, []),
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
    # Link-branch logs are not replayed, so they do not count.
    logs = sorted(log for log in (args.work / "runs").glob("*/run.log") if "-link-" not in log.parent.name)
    every = (TWO_TURN_NOTE, FOE_NOTE, GAIN_NOTE)
    notes = [args.work / name for name in every if (args.work / name).is_file()]
    two_turn, foe, gain = ((args.work / name) in notes for name in every)
    count, total_cases, total_negatives, total_mutations = (
        GAIN if gain else FOE if foe else TWO_TURN if two_turn else OLDER)
    if len(logs) != count:
        sys.exit(f"{args.work / 'runs'} holds {len(logs)} logs, wanted {count}")
    scenarios = dict(SCENARIOS, **(TWO_TURN_SCENARIOS if two_turn else {}), **(FOE_SCENARIOS if foe else {}),
                     **(GAIN_SCENARIOS if gain else {}))
    scenarios["whole archive"] = (None, total_cases, total_negatives, total_mutations, [])
    before, failed = digest(args.work / "runs"), 0
    for name, (removed, lost_cases, lost_negatives, lost_mutations, texts) in scenarios.items():
        cases, mutations = total_cases - lost_cases, total_mutations - lost_mutations
        negatives = total_negatives - lost_negatives
        with tempfile.TemporaryDirectory(prefix="stickyhold-replay-") as folder:
            runs = Path(folder).resolve() / "runs"
            runs.mkdir()
            for note in notes:
                shutil.copy(note, folder)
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
        score = (f"{cases}/{total_cases}", f"{negatives}/{total_negatives}", f"{mutations}/{total_mutations}")
        summary = (f"cases passed {score[0]}; pre-fix judged as fixed {score[1]} affected cases fail; "
                   f"mutations rejected {score[2]}")
        if summary not in lines:
            problems.append(f"summary is not '{summary}'")
        texts = texts + [f"missing log: {path}" for path in gone]
        problems += [f"not printed: {text}" for text in texts if not any(text in line for line in lines)]
        other = [line for line in lines if line.startswith("FAIL:") and not line.startswith("FAIL: missing log: ")]
        if other:
            problems.append(f"failures besides missing logs: {other[:3]}")
        failed += bool(problems)
        print(f"{'PASS' if not problems else 'FAIL'} {name:<32} exit {done.returncode}, {len(gone)} removed; "
              f"{score[0]} cases, {score[1]} negatives, {score[2]} mutations"
              + ("" if not problems else ": " + "; ".join(problems)))
        if args.show and len(gone) <= 4:
            for line in lines:
                if line.startswith(("missing log:", "FAIL:", "replay ")) or " skipped " in line:
                    print("     ", line)
    if digest(args.work / "runs") != before:
        failed += 1
        print("FAIL an original log changed")
    print(f"{len(scenarios) - failed}/{len(scenarios)} scenarios passed; original logs sha256 {before[:16]}")
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
