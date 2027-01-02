#!/usr/bin/env python3
"""Negative controls for run.py --replay's marker, error, row, record and target
checks.

Starts no emulator and builds nothing. For each game, the run.log files of a
finished run are copied to a temporary folder, one log is damaged and run.py is
run on the copy as a user would. A control passes when the exit code, the invalid
log lines and the verdicts that differ from the unchanged copy's are exactly
those the damage calls for. The archive is only read.

    python controls.py --archive <queue>/archive/ai-intimidate/run-003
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
SINGLES = ["water-absorb", "water-absorb-unforced", "volt-absorb", "flash-fire", "levitate", "wonder-guard"]
DOUBLES = {"doubles-left-water-absorb": 0, "doubles-right-volt-absorb": 2}  # row: its target
TARGET = 6  # field of decide|battler|score0..3|target|history|history
VERDICT = re.compile(r"^(\S+) ((?:retail|prefix|fixed)-(?:fr|lg)) .*?(?: \((.*)\))? (PASS|FAIL|WRONG)$")


def find(lines, start):
    return next(i for i, line in enumerate(lines) if line == start or line.startswith(start + "|"))


def delete(start):
    return lambda lines: [line for i, line in enumerate(lines) if i != find(lines, start)]


def replace(start, new):
    return lambda lines: [new if i == find(lines, start) else line for i, line in enumerate(lines)]


def duplicate(start):
    def edit(lines):
        index = find(lines, start)
        return lines[:index + 1] + lines[index:]
    return edit


def insert_before(start, new):
    def edit(lines):
        index = find(lines, start)
        return lines[:index] + [new] + lines[index:]
    return edit


def move(start, before):
    """Move the first line starting with start to just before the first one starting with before."""
    def edit(lines):
        line = lines[find(lines, start)]
        return insert_before(before, line)(delete(start)(lines))
    return edit


def retarget(row, battler, target, extra=False):
    """Change only the target of a row's decision, or add a second one that differs."""
    def edit(lines):
        index = find(lines, f"row|{row}")
        index += find(lines[index:], f"decide|{battler}")
        fields = lines[index].split("|")
        assert fields[TARGET] != str(target), f"{row} b{battler} already targets {target}"
        fields[TARGET] = str(target)
        changed = "|".join(fields)
        return lines[:index + 1] + [changed] + lines[index + 1:] if extra else lines[:index] + [changed] + lines[index + 1:]
    return edit


def markers():
    """(name, edit, patterns the one invalid-log line's problems must match in full)."""
    return [
        ("missing-started", delete("started"), ["0 started markers, wanted 1"]),
        ("missing-done", delete("done"), ["0 done markers, wanted 1"]),
        ("false-started", replace("started", "started|0"), [r"'started\|0' is not started\|1"]),
        ("false-done", replace("done", "done|0"), [r"'done\|0' is not done\|1"]),
        ("duplicate-started", duplicate("started"), ["2 started markers, wanted 1"]),
        ("duplicate-done", duplicate("done"), ["2 done markers, wanted 1"]),
        ("misplaced-started", move("started", "decide"), [r"started marker is record \d+ of \d+, wanted first"]),
        ("misplaced-done", move("done", "chosen"), [r"done marker is record \d+ of \d+, wanted last"]),
        ("record-after-done", lambda lines: lines + ["msg|late"],
         [r"done marker is record \d+ of \d+, wanted last"]),
        ("blank-after-done", lambda lines: lines + [""], [r"done marker is record \d+ of \d+, wanted last"]),
        ("logged-error", insert_before("done", "error|injected"), [r"logged 'error\|injected'"]),
    ]


def block(lines, row):
    """Where a row's records start and end."""
    start = find(lines, f"row|{row}")
    end = next(i for i in range(start + 1, len(lines)) if lines[i].startswith(("row|", "done|")))
    return start, end


def repeat_row(row, battler=None, target=None):
    """Repeat a row's records. With a target, the first copy's decision has it and
    the second, unchanged and valid, follows."""
    def edit(lines):
        start, end = block(lines, row)
        first = lines[start:end] if target is None else retarget(row, battler, target)(lines)[start:end]
        return lines[:start] + first + lines[start:]
    return edit


def extra_chosen(row, battler, move, after=False):
    """Add a second "chosen" for a battler of a row, before or after the real one."""
    def edit(lines):
        index = block(lines, row)[0]
        index += find(lines[index:], f"chosen|{battler}") + after
        return lines[:index] + [f"chosen|{battler}|{move}"] + lines[index:]
    return edit


def target_field(row, value):
    """Replace the target of a singles row's decision; None removes the field."""
    def edit(lines):
        index = block(lines, row)[0]
        index += find(lines[index:], "decide|1")
        fields = lines[index].split("|")
        fields[TARGET:TARGET + 1] = [] if value is None else [value]
        return lines[:index] + ["|".join(fields)] + lines[index + 1:]
    return edit


def problem(place, why, start):
    """The pattern of one record's diagnostic."""
    return rf"record \d+ \({re.escape(place)}\): {re.escape(why)}: '{re.escape(start)}[^']*'"


def replay(folder, game):
    """Exit code, {(row, rom): (reason, result)}, invalid-log lines, the last lines
    and anything on stderr, such as a traceback."""
    done = subprocess.run([sys.executable, "-B", str(HERE / "run.py"), "--replay", str(folder), "--game", game],
                          capture_output=True, text=True)
    lines = done.stdout.splitlines()
    found = [m for m in map(VERDICT.match, lines) if m]
    verdicts = {(m[1], m[2]): (m[3] or "", m[4]) for m in found}
    assert len(found) == len(verdicts), "a row was reported twice"
    invalid = [line for line in lines if ": invalid log: " in line]
    summary = [line for line in lines if line.endswith(("verdicts as expected", "invalid logs"))]
    return done.returncode, verdicts, invalid, summary, done.stderr.strip()


def controls(game, folder):
    """Yield (name, problems found by the control) for one game's copied logs."""
    code, clean, invalid, summary, stderr = replay(folder, game)
    prefix_fails = sum(rom == f"prefix-{game}" and result == "FAIL" for (_, rom), (_, result) in clean.items())
    got = (code, invalid, summary, len(clean), prefix_fails, stderr)
    wrong = [] if got == (0, [], ["36/36 verdicts as expected"], 36, 9, "") \
        else [f"exit {code}, {summary}, {len(clean)} rows, {prefix_fails} pre-fix failures, {invalid}, {stderr}"]
    yield "unchanged", wrong

    def check(label, session, edit, reasons=(), changed=None):
        """reasons: the invalid-log problems. changed: {row: (reason, result)}."""
        changed = changed or {}
        log = folder / f"{label}-{game}-{session}" / "run.log"
        original = log.read_bytes()
        try:
            if edit is None:
                log.unlink()
            else:
                lines = original.decode().splitlines()
                edited = edit(list(lines))
                assert edited != lines, f"the edit of {log} changed nothing"
                log.write_bytes(("\n".join(edited) + "\n").encode())
            code, verdicts, invalid, summary, stderr = replay(folder, game)
        finally:
            log.write_bytes(original)
        wrong = [f"stderr: {stderr.splitlines()[-1]}"] if stderr else []
        if code != 1:
            wrong.append(f"exit {code}, wanted 1")
        if reasons:
            head = re.escape(f"{label}-{game} {session}: invalid log: ")
            pattern = head + "; ".join(reasons) + re.escape(f" (see {log})")
            if len(invalid) != 1 or not re.fullmatch(pattern, invalid[0]):
                wrong.append(f"invalid logs {invalid}, wanted {pattern}")
        elif invalid:
            wrong.append(f"unwanted invalid logs {invalid}")
        differ = {key: value for key, value in verdicts.items() if value != clean.get(key)}
        want = {(row, f"{label}-{game}"): value for row, value in changed.items()}
        if differ != want or verdicts.keys() != clean.keys():
            wrong.append(f"changed verdicts {differ}, wanted {want}")
        tail = [f"{36 - len(changed)}/36 verdicts as expected"] + (["1 invalid logs"] if reasons else [])
        if summary != tail:
            wrong.append(f"summary {summary}, wanted {tail}")
        return wrong

    for name, edit, reasons in markers():
        yield name, check("fixed", "singles", edit, reasons)
    # A log whose rows are expected to fail, and a battle the AI plays twice over.
    yield "prefix-false-done", check("prefix", "doubles", replace("done", "done|0"), [r"'done\|0' is not done\|1"])
    yield "retail-logged-error", check("retail", "switchin", insert_before("done", "error|injected"),
                                       [r"logged 'error\|injected'"])
    not_run = {row: ("not run", "WRONG") for row in SINGLES}
    yield "missing-log", check("fixed", "singles", None, ["no log"], not_run)
    yield "empty-log", check("fixed", "singles", lambda lines: [],
                             ["0 started markers, wanted 1", "0 done markers, wanted 1"], not_run)

    # Wrong targets, with the scores and chosen moves left as logged. A pre-fix
    # row must turn WRONG: its expected FAIL would otherwise hide the target.
    for label in LABELS:
        result = "WRONG" if label == "prefix" else "FAIL"
        yield f"{label}-singles-target", check(label, "singles", retarget("water-absorb", 1, 2),
                                               changed={"water-absorb": ("b1 target 2, wanted 0", result)})
        for row, target in DOUBLES.items():
            for battler in (1, 3):
                other = 2 - target
                yield f"{label}-{row}-b{battler}-target", check(
                    label, "doubles", retarget(row, battler, other),
                    changed={row: (f"b{battler} target {other}, wanted {target}", result)})
    yield "second-decision-target", check(
        "fixed", "doubles", retarget("doubles-right-volt-absorb", 3, 0, extra=True),
        changed={"doubles-right-volt-absorb": ("b3 target 0, wanted 2", "FAIL")})

    # Decisions outside an active row. Each has a wrong target.
    stray = "decide|1|88|92|0|0|2|0|0"
    outside = problem("no active row", "decide outside an active row", stray)
    yield "decide-before-first-row", check("fixed", "singles", insert_before("row", stray), [outside])
    yield "decide-after-done", check("fixed", "singles", lambda lines: lines + [stray],
                                     [r"done marker is record \d+ of \d+, wanted last", outside])
    yield "decide-under-unknown-row", check(
        "fixed", "singles", lambda lines: lines[:-1] + ["row|bogus", stray] + lines[-1:],
        [problem("no active row", "not a row of this session", "row|bogus"), outside])

    def duplicated(row):
        return problem(f"row {row}", "duplicate row", f"row|{row}")

    yield "identical-duplicate-row", check("fixed", "singles", repeat_row("water-absorb"), [duplicated("water-absorb")])
    for label in LABELS:
        result = "WRONG" if label == "prefix" else "FAIL"
        yield f"{label}-duplicate-hides-target", check(
            label, "singles", repeat_row("water-absorb", 1, 2), [duplicated("water-absorb")],
            {"water-absorb": ("b1 target 2, wanted 0", result)})
    yield "doubles-duplicate-hides-target", check(
        "fixed", "doubles", repeat_row("doubles-left-water-absorb", 3, 2), [duplicated("doubles-left-water-absorb")],
        {"doubles-left-water-absorb": ("b3 target 2, wanted 0", "FAIL")})

    # A second chosen move. The first stays, so a wrong one before the real one
    # shows in the verdict; a pre-fix row's expected FAIL would otherwise hide it.
    surf, dream_eater = 57, 138  # what retail and Definitive choose in water-absorb
    wrong_surf = "b1 chose Surf, wanted DreamEater"

    def chosen_twice(row, battler):
        return problem(f"row {row}", "duplicate chosen", f"chosen|{battler}|")

    twice = [chosen_twice("water-absorb", 1)]
    for label, move, reason, result in [
            ("retail", dream_eater, "b1 chose DreamEater, wanted Surf", "FAIL"),
            ("prefix", dream_eater, "b1 chose DreamEater, wanted Surf", "WRONG"),
            ("fixed", surf, wrong_surf, "FAIL")]:
        yield f"{label}-chosen-hides-move", check(label, "singles", extra_chosen("water-absorb", 1, move), twice,
                                                  {"water-absorb": (reason, result)})
    yield "later-wrong-chosen", check("fixed", "singles", extra_chosen("water-absorb", 1, surf, after=True), twice)
    yield "identical-chosen", check("fixed", "singles", extra_chosen("water-absorb", 1, dream_eater), twice)
    yield "doubles-chosen-hides-move", check(
        "fixed", "doubles", extra_chosen("doubles-left-water-absorb", 3, surf),
        [chosen_twice("doubles-left-water-absorb", 3)],
        {"doubles-left-water-absorb": ("b3 chose Surf, wanted DreamEater", "FAIL")})

    def wrong_first_copy(lines):
        start, end = block(lines, "water-absorb")
        first = replace("chosen|1", f"chosen|1|{surf}")(lines[start:end])
        return lines[:start] + first + lines[start:]

    yield "duplicate-row-hides-chosen", check("fixed", "singles", wrong_first_copy, [duplicated("water-absorb")],
                                              {"water-absorb": (wrong_surf, "FAIL")})

    # Malformed records are not read, so the row loses that record and nothing else.
    lost = {"water-absorb": ("battler 1 made no decision", "FAIL")}
    for name, value, why in [
            ("missing", None, "decide has 7 fields, wanted 8"),
            ("empty", "", "decide target '' is not a number"),
            ("nonnumeric", "x", "decide target 'x' is not a number"),
            ("negative", "-1", "decide target '-1' is not a number"),
            ("hex", "0x0", "decide target '0x0' is not a number"),
            ("no-battler", "9", "decide target '9' is not a battler")]:
        yield f"{name}-target", check("fixed", "singles", target_field("water-absorb", value),
                                      [problem("row water-absorb", why, "decide|1|")], lost)
    for label, result in (("retail", "FAIL"), ("prefix", "WRONG")):
        yield f"{label}-nonnumeric-target", check(
            label, "singles", target_field("water-absorb", "x"),
            [problem("row water-absorb", "decide target 'x' is not a number", "decide|1|")],
            {"water-absorb": ("battler 1 made no decision", result)})
    yield "nonnumeric-chosen", check(
        "fixed", "singles", replace("chosen|1", "chosen|1|x"),
        [problem("row water-absorb", "chosen move 'x' is not a number", "chosen|1|x")],
        {"water-absorb": ("b1 chose None, wanted DreamEater", "FAIL")})


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--archive", type=Path, required=True, help="holds work-fr and work-lg")
    args = parser.parse_args()

    failed = total = 0
    with tempfile.TemporaryDirectory() as scratch:
        for game in GAMES:
            source, folder = args.archive / f"work-{game}", Path(scratch) / f"work-{game}"
            for log in source.glob("*/run.log"):
                (folder / log.parent.name).mkdir(parents=True)
                shutil.copyfile(log, folder / log.parent.name / "run.log")
            for name, wrong in controls(game, folder):
                total += 1
                failed += bool(wrong)
                print(f"{game} {name} {'FAIL ' + '; '.join(wrong) if wrong else 'PASS'}", flush=True)
    print(f"{total - failed}/{total} controls passed")
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
