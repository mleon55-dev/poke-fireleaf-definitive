#!/usr/bin/env python3
"""Replay the archived traces of run.py through its current verdicts.

Reads build/safari-test/<rom>/trace.log only: no build, no mGBA, nothing written.
Also edits each result record's `act` field in memory (wrong, missing, then
duplicated) and requires the matching action diagnostic, and nothing else.
"""
import argparse
import hashlib
import re
import sys
from collections import Counter
from pathlib import Path

import run


def hashes(folder):
    return {p: hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted(folder.rglob("*")) if p.is_file()}


def action_diagnostics(name, lines):
    """Yield (kind, ok, diagnostic) for each `act` edit of every turn."""
    steps = run.CASES[name][1]
    records = [i for i, line in enumerate(lines) if " after " in line]
    for turn, (step, index) in enumerate(zip(steps, records), 1):
        act = step[0]
        wrong = "run" if act != "run" else "ball"
        edits = [("wrong", [wrong], f"turn {turn} act={wrong}, wanted {act}"),
                 ("missing", [], f"turn {turn} act=None, wanted {act}")]
        # Identical values, then conflicting ones in both orders.
        for values in ([act, act], [wrong, act], [act, wrong]):
            shown = " ".join(f"act={value}" for value in values)
            edits.append(("duplicate", values, f"{name} turn {turn}: 2 act fields ({shown}), wanted one act={act}"))
        for kind, values, expected in edits:
            edited = list(lines)
            edited[index], count = re.subn(r" act=\S+", "".join(f" act={value}" for value in values), lines[index])
            problems = run.check_case(name, edited)
            yield kind, count == 1 and problems == [expected], "; ".join(problems) or "passed"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workdir", type=Path, default=run.REPO / "build" / "safari-test")
    args = parser.parse_args()

    before = hashes(args.workdir)
    failed, traces, samples = 0, {}, {}
    for rom in run.ROMS:
        lines = (args.workdir / rom / "trace.log").read_text(errors="replace").splitlines()
        if "done" not in lines or any(line.startswith("error") for line in lines):
            failed += 1
            print(f"{rom}: archived run did not finish cleanly")
        passed = 0
        edits, caught = Counter(), Counter()
        for name in run.CASES:
            mine = [line for line in lines if line.startswith(name + " ")]
            traces.setdefault(name, {})[rom] = mine
            problems = run.check_case(name, mine) if f"{name} end" in mine else ["did not finish"]
            if problems:
                failed += 1
                print(f"{rom} {name} FAIL: {'; '.join(problems)}")
                continue
            passed += 1
            for kind, ok, diagnostic in action_diagnostics(name, mine):
                edits[kind] += 1
                caught[kind] += ok
                if not ok:
                    failed += 1
                    print(f"{rom} {name} edit not caught as expected: {diagnostic}")
                if name == "bait_then_rock" and "turn 2" in diagnostic:
                    samples.setdefault(diagnostic, []).append(rom)
        counts = ", ".join(f"{kind} {caught[kind]}/{edits[kind]}" for kind in edits)
        print(f"{rom:<34} {passed}/{len(run.CASES)} pass; act edits rejected as expected: {counts}")

    for diagnostic, roms in samples.items():
        print(f"sample (bait_then_rock, {len(roms)} ROMs): {diagnostic}")
    differing = [name for name, by_rom in traces.items() if len({tuple(t) for t in by_rom.values()}) > 1]
    print(f"trace comparison across {len(run.ROMS)} ROMs: "
          + (f"DIFFER in {differing}" if differing else "identical for every case"))
    unchanged = hashes(args.workdir) == before
    print(f"{len(before)} archive files: " + ("SHA-256 unchanged" if unchanged else "CHANGED"))
    failed += len(differing) + (not unchanged)
    sys.exit(f"{failed} failure(s)" if failed else 0)


if __name__ == "__main__":
    main()
