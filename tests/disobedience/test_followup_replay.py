#!/usr/bin/env python3
"""Replay the saved follow-up logs, then edited copies that must be rejected.

Run after followup.py. No emulator is started. The unchanged logs must pass
for all four ROMs. Each edited copy is written under <workdir>/replay/ and
must be rejected:

  stale-state    FireLeaf Definitive's jump record gets the selected move's state back
  stock-as-fixed stock's whole log stands in for Definitive's
  swapped-move   the replacement is renamed in the branch, jump, move and message records
  no-second-turn a two-turn replacement loses its second turn
  no-called-move a calling replacement loses the records of the move it called
  truncated      the log stops before its last record

Each must be rejected for the reason in REASONS, not merely rejected.

Then followup.py --replay itself is run on copies of a few cases with one log of
one case damaged (DAMAGE): the wrong case, build or game named, completion
markers missing, repeated, wrong or out of order, a logged error, unreadable or
short records and a missing log. For each damaged log (Definitive, its stock
run and its stock reference run) the replay must exit nonzero without a
traceback, fail that run for that reason, fail every comparison that needs it
and still pass all the other runs. Repeated --cases and --games requests and a
log folder outside the inventory must be rejected too.
"""
import argparse
import json
import re
import shutil
import subprocess
import sys
from pathlib import Path

import followup as f


def fields(line):
    return line.split("|")


def stale_state(case, lines):
    effect, mult, markers = f.ARMED[case["selectedName"]]
    out = []
    for line in lines:
        parts = fields(line)
        if parts[0] == "jump":
            parts[3:8] = [str(v) for v in (effect, mult, 0, 0, markers)]
        out.append("|".join(parts))
    return out


def swapped_move(case, lines):
    old = case["replacement"]
    new = f.MOVE["TACKLE"] if old != f.MOVE["TACKLE"] else f.MOVE["SLAM"]
    position = {"branch": 5, "jump": 8, "canc": 4, "acc": 4, "dmg": 4}
    out = []
    for line in lines:
        parts = fields(line)
        at = position.get(parts[0])
        if at is not None and parts[at] == str(old):
            parts[at] = str(new)
        line = "|".join(parts)
        if parts[0] == "msg":
            line = line.replace(f"used {f.MOVE_NAME[old]}!", f"used {f.MOVE_NAME[new]}!")
        out.append(line)
    return out


def no_second_turn(case, lines):
    out, seen, skipping = [], 0, False
    for line in lines:
        parts = fields(line)
        if parts[0] == "use" and parts[2] == str(case["attacker"]):
            seen += 1
            skipping = seen == 2
        if not skipping:
            out.append(line)
        if skipping and parts[0] == "done":
            skipping = False
    return out


def no_called_move(case, lines):
    called = str(case["called"])
    return [line for line in lines
            if not (fields(line)[0] in ("canc", "acc", "dmg") and fields(line)[4] == called)
            and not (fields(line)[0] == "msg" and f"used {f.MOVE_NAME[case['called']]}!" in line)]


def truncated(case, lines):
    return lines[:-1]


# What each edited copy must be rejected for.
REASONS = {
    "stale-state": "jumps [",
    "stock-as-fixed": "jumps [",
    "swapped-move": "moves run [",
    "no-second-turn": "attacker actions, wanted 4",
    "no-called-move": "moves run [",
    "truncated": "0 finished records, wanted 1",
}


def edit_field(lines, kind, index, value):
    """The first record of this kind with one field replaced."""
    at = next(i for i, line in enumerate(lines) if fields(line)[0] == kind)
    parts = fields(lines[at])
    parts[index] = value
    return lines[:at] + ["|".join(parts)] + lines[at + 1:]


def cut_record(lines, kind, keep):
    """The first record of this kind cut down to its first fields."""
    at = next(i for i, line in enumerate(lines) if fields(line)[0] == kind)
    return lines[:at] + ["|".join(fields(lines[at])[:keep])] + lines[at + 1:]


def without(lines, kind):
    return [line for line in lines if fields(line)[0] != kind]


def repeated(lines, kind):
    return [copy for line in lines for copy in ([line, line] if fields(line)[0] == kind else [line])]


def before_end(lines, record):
    at = next(i for i, line in enumerate(lines) if fields(line)[0] == "end")
    return lines[:at] + [record] + lines[at:]


# name: (edit of the log's lines, what the verdict must say). {kind} and {game}
# stand for the damaged log's own.
DAMAGE = {
    "wrong-case": (lambda s, k, g: edit_field(s, "started", 1, f"{k}-{g}-twister"), "wanted started|"),
    "wrong-build": (lambda s, k, g: edit_field(s, "started", 1, fields(s[0])[1].replace(
        k, "fixed" if k == "stock" else "stock")), "wanted started|"),
    "wrong-game": (lambda s, k, g: edit_field(s, "started", 1, fields(s[0])[1].replace(
        g, "leafgreen" if g == "firered" else "firered")), "wanted started|"),
    "no-started": (lambda s, k, g: without(s, "started"), "0 started records"),
    "two-started": (lambda s, k, g: repeated(s, "started"), "2 started records"),
    "no-end": (lambda s, k, g: without(s, "end"), "0 end records"),
    "two-end": (lambda s, k, g: repeated(s, "end"), "2 end records"),
    "bad-end": (lambda s, k, g: edit_field(s, "end", 1, "x"), "end|x, wanted end|0"),
    "no-finished": (lambda s, k, g: without(s, "finished"), "0 finished records"),
    "two-finished": (lambda s, k, g: repeated(s, "finished"), "2 finished records"),
    "finished-zero": (lambda s, k, g: edit_field(s, "finished", 1, "0"), "finished|0, wanted finished|1"),
    "out-of-order": (lambda s, k, g: before_end(without(s, "finished"), "finished|1"), "out of order"),
    "logged-error": (lambda s, k, g: before_end(s, "error|made-up failure"), "logged error: made-up failure"),
    "nonnumeric-gate": (lambda s, k, g: edit_field(s, "gate", 4, "x"),
                        "gate record field effect is 'x', wanted a number"),
    "short-gate": (lambda s, k, g: cut_record(s, "gate", 8), "gate record has 7 fields, wanted 10"),
    "short-list": (lambda s, k, g: edit_field(s, "use", 3, "500,500,500"),
                   "use record field hp is '500,500,500', wanted 4 numbers"),
    "unknown-record": (lambda s, k, g: before_end(s, "dm"), "unknown record 'dm'"),
    "missing-log": (None, "missing or empty log"),
}
# Which runs each damaged log must fail: the run itself and what compares with it.
SMALL = ("stomp", "twister")  # each brings its ref- case: eight runs a game
AFFECTED = {
    ("fixed", "stomp"): [("fixed", "stomp")],
    ("stock", "stomp"): [("stock", "stomp"), ("fixed", "stomp")],
    ("stock", "ref-stomp"): [("stock", "ref-stomp"), ("fixed", "ref-stomp"), ("fixed", "stomp")],
}


def replay(args, folder, games, cases):
    command = [sys.executable, "-B", str(f.HERE / "followup.py"), "--replay", "--workdir", str(folder),
               "--roms", str(args.roms.resolve()), "--msys", args.msys, "--games", *games, "--cases", *cases]
    done = subprocess.run(command, capture_output=True, text=True)
    return done.returncode, done.stdout + done.stderr


def small_copy(work, root, game):
    """A work folder holding only the logs of SMALL and their references."""
    names = [n for case in SMALL for n in ("ref-" + case, case)]
    for kind in ("stock", "fixed"):
        for name in names:
            run = f"{kind}-{game}-{name}"
            (root / "runs" / run).mkdir(parents=True)
            shutil.copyfile(work / "runs" / run / "run.log", root / "runs" / run / "run.log")
    return [(kind, name) for kind in ("stock", "fixed") for name in names]


def damaged_replays(args, work, root, game, total, problems):
    """followup.py --replay on a damaged copy: it must say why and judge the rest."""
    def expect(control, condition, what):
        total.setdefault(control, [0, 0])
        total[control][0] += bool(condition)
        total[control][1] += 1
        if not condition:
            problems.append(f"{control} {game}: {what}")

    folder = root / f"intact-{game}"
    small_copy(work, folder, game)
    code, output = replay(args, folder, [game], SMALL)
    expect("intact-copy", code == 0 and output.count(" PASS") == 8, f"exit {code}: {output[-500:]}")
    for control, (edit, reason) in DAMAGE.items():
        for (kind, name), affected in AFFECTED.items():
            folder = root / f"{control}-{game}-{kind}-{name}"
            runs = small_copy(work, folder, game)
            damaged = f"{kind}-{game}-{name}"
            log = folder / "runs" / damaged / "run.log"
            if edit:
                log.write_text("\n".join(edit(log.read_text().splitlines(), kind, game)) + "\n")
            else:
                log.unlink()
            code, output = replay(args, folder, [game], SMALL)
            saved = folder / f"verdicts-{game}.json"
            if not saved.exists() or "Traceback" in output:
                expect(control, False, f"{damaged}: exit {code}: {output[-500:]}")
                continue
            verdicts = json.loads(saved.read_text())
            failing = {key for key, v in verdicts.items() if v["problems"]}
            wanted = {f"{k} {n}" for k, n in affected}
            own = " ".join(verdicts[f"{kind} {name}"]["problems"])
            blocked = all(f"comparison with {damaged} could not run" in " ".join(verdicts[f"{k} {n}"]["problems"])
                          for k, n in affected[1:])
            expect(control, code == 1 and len(verdicts) == len(runs) and failing == wanted
                   and damaged in own and reason in own and blocked
                   and len(re.findall(r"^VERDICT ", output, re.M)) == len(runs),
                   f"{damaged}: exit {code}, failing {sorted(failing)}, wanted {sorted(wanted)}: {own[:300]}")

    folder = root / f"requests-{game}"
    small_copy(work, folder, game)
    for games, cases in (([game], ["stomp", "stomp"]), ([game, game], ["stomp"])):
        code, output = replay(args, folder, games, cases)
        expect("duplicate-request", code and "asks twice for" in output and "Traceback" not in output
               and "VERDICT" not in output, f"exit {code}: {output[-300:]}")
    (folder / "runs" / f"fixed-{game}-nonesuch").mkdir()
    code, output = replay(args, folder, [game], SMALL)
    expect("unknown-folder", code == 1 and f"UNEXPECTED fixed-{game}-nonesuch" in output
           and output.count(" PASS") == 8, f"exit {code}: {output[-300:]}")


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--workdir", type=Path, default=f.WORK)
    parser.add_argument("--roms", type=Path, default=f.WORK / "roms")
    parser.add_argument("--msys", default=r"C:\msys64")
    parser.add_argument("--games", nargs="+", default=list(f.GAMES), choices=list(f.GAMES))
    parser.add_argument("--cases", nargs="+", default=list(f.CASES), choices=list(f.CASES), metavar="CASE",
                        help="only these; list each case's ref- case too")
    args = parser.parse_args()
    if len(set(args.games)) != len(args.games) or len(set(args.cases)) != len(args.cases):
        parser.error("--games and --cases must not ask twice for the same thing")
    work = args.workdir.resolve()
    edited_root = work / "replay"
    shutil.rmtree(edited_root, ignore_errors=True)
    names, problems = args.cases, []
    total = {}

    for game in args.games:
        tables = {kind: f.symbols(args, args.roms.resolve() / f"{rom}.elf")
                  for kind, rom in zip(("stock", "fixed"), f.GAMES[game])}
        verdicts = f.evaluate(work, game, names, tables, quiet=True)
        bad = [f"{game} {kind} {name}: {v[0][:3]}" for (kind, name), v in verdicts.items() if v[0]]
        problems += bad
        print(f"{game} unchanged: {len(verdicts) - len(bad)}/{len(verdicts)} accepted")

        def log_of(kind, name):
            return work / "runs" / f"{kind}-{game}-{name}" / "run.log"

        def parsed(kind, name):
            return f.parse(log_of(kind, name), tables[kind][1])

        def rejected(control, name, kind, lines):
            """Whether judging the edited log, as the live run would, finds the wanted problem."""
            folder = edited_root / control / f"{kind}-{game}-{name}"
            folder.mkdir(parents=True)
            (folder / "run.log").write_text("\n".join(lines) + "\n")
            case = f.CASES[name]
            logs = {("stock", n): parsed("stock", n) for n in (name, case["ref"] or name)}
            logs[kind, name] = f.parse(folder / "run.log", tables[kind][1])
            found, _ = f.verdict(name, game, kind, logs)
            right = any(REASONS[control] in problem for problem in found)
            total.setdefault(control, [0, 0])
            total[control][0] += right
            total[control][1] += 1
            if not right:
                problems.append(f"{control} {game} {kind} {name}: "
                                + (f"rejected for another reason: {found[:2]}" if found else "accepted"))

        for name in names:
            case = f.CASES[name]
            if not log_of("fixed", name).exists() or not log_of("stock", name).exists():
                problems.append(f"{game} {name}: a log is missing")
                continue
            logs = {kind: log_of(kind, name).read_text(errors="replace").splitlines()
                    for kind in ("stock", "fixed")}
            for kind in ("stock", "fixed"):
                rejected("truncated", name, kind, truncated(case, logs[kind]))
                if case["role"] == "replace":
                    rejected("swapped-move", name, kind, swapped_move(case, logs[kind]))
                if case["replacement"] in f.TWO_TURN and case["role"] == "replace":
                    rejected("no-second-turn", name, kind, no_second_turn(case, logs[kind]))
                if case["called"]:
                    rejected("no-called-move", name, kind, no_called_move(case, logs[kind]))
            if case["ref"]:
                rejected("stale-state", name, "fixed", stale_state(case, logs["fixed"]))
                # Renamed to pass as Definitive's, so only what stock did can reject it.
                rejected("stock-as-fixed", name, "fixed",
                         [line.replace("started|stock-", "started|fixed-", 1) for line in logs["stock"]])

    print("edited logs")
    for control, (count, of_total) in sorted(total.items()):
        print(f"  {control}: {count}/{of_total} rejected for the intended reason")
    print(f"  total: {sum(c for c, _ in total.values())}/{sum(t for _, t in total.values())}")

    damage = {}
    for game in args.games:
        damaged_replays(args, work, edited_root / "damaged", game, damage, problems)
    print("damaged logs and requests, through followup.py --replay")
    for control, (count, of_total) in sorted(damage.items()):
        print(f"  {control}: {count}/{of_total} as intended")
    print(f"  total: {sum(c for c, _ in damage.values())}/{sum(t for _, t in damage.values())}")
    for problem in problems:
        print("PROBLEM", problem)
    print("OK" if not problems else f"{len(problems)} problems")
    sys.exit(1 if problems else 0)


if __name__ == "__main__":
    main()
