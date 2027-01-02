#!/usr/bin/env python3
"""Negative controls for tower.py --replay's check of the player slot an AI
battler read an Ability from.

Starts no emulator and builds nothing. For each game, the run.log files of a
finished run are copied to a temporary folder and tower.py is run on the copy as
a user would. Each control moves a row's "read" records for one AI battler to the
other player slot and changes nothing else, so the Ability value, scores and
decision target stay as logged. It passes when the exit code is 1 and the only
verdict that differs from the unchanged copy's is that row's, with the slot as
its only problem. "all" moves every read of the battler; "one" moves the last and
leaves valid reads beside it. The archive is only read.

With --previous, a copy of tower.py from before the check is run on the same
edited logs and must accept each one.

    python -B tower_controls.py --archive <queue>/archive/tower-intimidate/run-003
"""
import argparse
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
GAMES = ("fr", "lg")
LABELS = ("retail", "prefix", "fixed")
SINGLES = "surf-water-absorb"  # target slot 0
DOUBLES = {"left-water-absorb": 0, "right-volt-absorb": 2}  # row: its target slot
SLOT = 3  # field of read|attacker|move|slot read|Ability|record
VERDICT = re.compile(r"^(\S+/\S+-(?:fr|lg)) .*(?:PASS|FAIL|WRONG)$")
# Runs another file's source as if it were tower.py, so that its imports resolve.
AS_TOWER = ("import sys; from pathlib import Path; source, path = sys.argv[1:3]; sys.argv = [path] + sys.argv[3:]; "
            "exec(compile(Path(source).read_text(), source, 'exec'), {'__file__': path, '__name__': '__main__'})")


def replay(folder, game, previous=None):
    """(exit code, {case: verdict line}, invalid-log lines, summary lines, stderr)."""
    tower = str(HERE / "tower.py")
    start = [tower] if previous is None else ["-c", AS_TOWER, str(previous), tower]
    done = subprocess.run([sys.executable, "-B", *start, "--replay", "--game", game, "--workdir", str(folder)],
                          capture_output=True, text=True)
    lines = done.stdout.splitlines()
    found = [m for m in map(VERDICT.match, lines) if m]
    verdicts = {m[1]: m[0] for m in found}
    assert len(found) == len(verdicts), "a case was reported twice"
    invalid = [line for line in lines if ": invalid log: " in line]
    summary = [line for line in lines if line.endswith(("verdicts as expected", "invalid logs"))]
    return done.returncode, verdicts, invalid, summary, done.stderr.strip()


def differences(got, code, verdicts, summary):
    """How a replay differs from the wanted exit code, verdict lines and summary."""
    wrong = []
    if got[0] != code:
        wrong.append(f"exit {got[0]}, wanted {code}")
    if got[1] != verdicts:
        keys = sorted(k for k in got[1].keys() | verdicts.keys() if got[1].get(k) != verdicts.get(k))
        wrong.append("verdicts differ: " + "; ".join(f"got {got[1].get(k)!r}, wanted {verdicts.get(k)!r}"
                                                     for k in keys[:3]))
    if got[2]:
        wrong.append(f"invalid logs {got[2]}")
    if got[3] != [summary]:
        wrong.append(f"summary {got[3]}, wanted {[summary]}")
    if got[4]:
        wrong.append(f"stderr: {got[4].splitlines()[-1]}")
    return wrong


def move_reads(row, battler, slot, which):
    """Move a battler's reads in a row from slot to the other player slot."""
    def edit(lines):
        start = next(i for i, line in enumerate(lines) if line.rstrip("\r\n") == f"row|{row}")
        end = next(i for i in range(start + 1, len(lines)) if lines[i].startswith(("row|", "done|")))
        reads = [i for i in range(start, end) if lines[i].startswith(f"read|{battler}|")]
        assert len(reads) > 1, f"{row} b{battler}: one read would leave no valid one beside it"
        edited = list(lines)
        for i in reads if which == "all" else reads[-1:]:
            fields = edited[i].split("|")
            assert fields[SLOT] == str(slot), f"{row} b{battler} read slot {fields[SLOT]}, wanted {slot}"
            fields[SLOT] = str(2 - slot)
            edited[i] = "|".join(fields)
        return edited
    return edit


def repeat_reads(lines):
    """Every read twice: repeated valid reads are legitimate."""
    return [line for line in lines for _ in range(2 if line.startswith("read|") else 1)]


def controls(game, folder, previous):
    """Yield (name, problems found by the control) for one game's copied logs."""
    clean = replay(folder, game)
    results = [line.rsplit(" ", 1)[1] for line in clean[1].values()]
    wrong = differences(clean, 0, clean[1], "60/60 verdicts as expected")
    if (results.count("PASS"), results.count("FAIL")) != (53, 7):
        wrong.append(f"{results.count('PASS')} passes and {results.count('FAIL')} failures, wanted 53 and 7")
    if previous:
        wrong += [f"previous: {w}" for w in differences(replay(folder, game, previous), 0, clean[1],
                                                        "60/60 verdicts as expected")]
    yield "unchanged", wrong

    def check(label, session, edit, row=None, battler=None, slot=None):
        """Without a row the edit must change no verdict."""
        log = folder / f"{label}-{game}-{session}" / "run.log"
        original = log.read_bytes()
        want, code, summary = dict(clean[1]), 0, "60/60 verdicts as expected"
        if row:
            case = f"{session}/{row}/{label}-{game}"
            # The line's detail, which the edit must leave as it was: the read values, scores and targets.
            detail = want[case][len(case) + 1:].rsplit(" ", 1)[0]
            if ")] (" in detail:
                detail = detail.split(")] (")[0] + ")]"
            why = f"{session}/{row}: b{battler} read Ability from player slot {2 - slot}, wanted slot {slot}"
            want[case] = f"{case} {detail} ({why}) {'WRONG' if label == 'prefix' else 'FAIL'}"
            code, summary = 1, "59/60 verdicts as expected"
        try:
            lines = original.decode().splitlines(keepends=True)
            edited = edit(list(lines))
            assert edited != lines, f"the edit of {log} changed nothing"
            log.write_bytes("".join(edited).encode())
            wrong = differences(replay(folder, game), code, want, summary)
            if previous:
                wrong += [f"previous: {w}" for w in differences(replay(folder, game, previous), 0, clean[1],
                                                                "60/60 verdicts as expected")]
        finally:
            log.write_bytes(original)
        return wrong

    yield "repeated-reads", check("fixed", "double-5f", repeat_reads)
    for label in LABELS:
        for which in ("all", "one"):
            for row, slot in DOUBLES.items():
                for battler in (1, 3):
                    yield f"{label}-{row}-b{battler}-{which}-to-slot{2 - slot}", check(
                        label, "double-5f", move_reads(row, battler, slot, which), row, battler, slot)
        # Singles only has slot 0. Moving every read also hid no value from the
        # old check, which ignored slot 2, so only the one-read case is a control.
        yield f"{label}-{SINGLES}-b1-one-to-slot2", check(
            label, "single-5f", move_reads(SINGLES, 1, 0, "one"), SINGLES, 1, 0)
    yield "restored", differences(replay(folder, game), 0, clean[1], "60/60 verdicts as expected")


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--archive", type=Path, required=True, help="holds work-fr and work-lg")
    parser.add_argument("--previous", type=Path, help="tower.py from before the slot check")
    args = parser.parse_args()
    previous = args.previous and args.previous.resolve()

    failed = total = 0
    with tempfile.TemporaryDirectory() as scratch:
        for game in GAMES:
            source, folder = args.archive / f"work-{game}", Path(scratch) / f"work-{game}"
            for log in source.glob("*/run.log"):
                (folder / log.parent.name).mkdir(parents=True)
                shutil.copyfile(log, folder / log.parent.name / "run.log")
            for name, wrong in controls(game, folder, previous):
                total += 1
                failed += bool(wrong)
                print(f"{game} {name} {'FAIL ' + '; '.join(wrong) if wrong else 'PASS'}", flush=True)
    print(f"{total - failed}/{total} controls passed" + ("" if previous else " (previous validator not run)"))
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
