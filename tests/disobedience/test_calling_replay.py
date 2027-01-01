#!/usr/bin/env python3
"""Judge saved calling-move logs, then edited copies that must be rejected.

    python tests/disobedience/test_calling_replay.py --workdir RUN/work --roms RUN/work/roms --out NEW

No emulator is started and the saved runs are only read. Every saved log of the
requested games must pass first. Each control then edits one log in a copy under
--out, judges that case with calling.py's verdict(), and must be rejected for the
control's own reason, not merely rejected.

Called-move evidence, every case whose replacement resolves to another move:
  no-called-move     the called move's records and message are gone
  wrong-called-move  its records name another move
  no-command         the calling command was never entered
  wrong-target       its hits land on another battler (doubles)
Two-turn sequences:
  no-second-turn     the striking turn is gone
  cut-second-turn    the log ends inside the striking turn, with its end markers
  no-second-hit      the striking turn does no damage
  still-charging     the striking turn ends with the user still charging
  no-charge-message  the charging turn never said so
  no-next-strike     the obeyed selection charges and never strikes
Both striking turns, the replacement's (turn 2) and the obeyed selection's (turn 4):
  early-damage-*     the damage record is moved ahead of the move's execution record
  slam-damage-*      the damage record names Slam
Where the selected move armed state:
  stale-state        Definitive's jump record gets that state back
  stock-as-fixed     stock's whole log stands in for Definitive's
"""
import argparse
import sys
from pathlib import Path

import calling as c

f = c.f


def fields(line):
    return line.split("|")


def join(rows):
    return ["|".join(row) for row in rows]


def action_spans(case, lines):
    """(first, last) line index of each of the attacker's actions."""
    spans, start = [], None
    for index, line in enumerate(lines):
        parts = fields(line)
        if parts[0] == "use" and parts[2] == str(case["attacker"]):
            start = index
        elif parts[0] == "done" and start is not None:
            spans.append((start, index))
            start = None
    return spans


def in_action(case, lines, number, drop=None, change=None):
    first, last = action_spans(case, lines)[number]
    out = []
    for index, line in enumerate(lines):
        if first <= index <= last:
            parts = fields(line)
            if drop and drop(parts):
                continue
            if change:
                line = "|".join(change(parts))
        out.append(line)
    return out


def move_fields(parts):
    return parts[0] in ("canc", "acc", "dmg")


def no_called_move(case, lines):
    called = str(c.MOVE[case["resolved"]])
    name = f.MOVE_NAME[c.MOVE[case["resolved"]]]
    return [line for line in lines
            if not (move_fields(fields(line)) and fields(line)[4] == called)
            and not (fields(line)[0] == "msg" and (f"used {name}!" in line or f"into {name}!" in line))]


def wrong_called_move(case, lines):
    called = str(c.MOVE[case["resolved"]])
    other = str(c.MOVE["SLAM"])
    return join([parts[:4] + [other] + parts[5:] if move_fields(parts) and parts[4] == called else parts
                 for parts in map(fields, lines)])


def no_command(case, lines):
    return [line for line in lines if fields(line)[0] != "call"]


def wrong_target(case, lines):
    return in_action(case, lines, 0,
                     change=lambda p: p[:3] + [str(4 - int(p[3]))] + p[4:] if p[0] == "dmg" else p)


def no_second_turn(case, lines):
    first, last = action_spans(case, lines)[1]
    return lines[:first] + lines[last + 1:]


def cut_second_turn(case, lines):
    first, last = action_spans(case, lines)[1]
    return lines[:(first + last) // 2] + ["end|0", "finished|1"]


def no_second_hit(case, lines):
    return in_action(case, lines, 1, drop=lambda p: p[0] == "dmg")


def still_charging(case, lines):
    def charging(parts):
        if parts[0] != "done":
            return parts
        status2 = parts[7].split(",")
        status2[case["attacker"]] = str(int(status2[case["attacker"]]) | f.MULTIPLETURNS)
        return parts[:7] + [",".join(status2)] + parts[8:]

    return in_action(case, lines, 1, change=charging)


def no_charge_message(case, lines):
    message = c.TWO_TURN[case["resolved"]][0]
    return in_action(case, lines, 0, drop=lambda p: p[0] == "msg" and message in p[3])


def no_next_strike(case, lines):
    first, last = action_spans(case, lines)[3]
    return lines[:first] + lines[last + 1:]


def early_damage(number):
    """Move one action's damage record to just ahead of its execution record."""
    def edit(case, lines):
        first, last = action_spans(case, lines)[number]
        rows = [(index, fields(lines[index])) for index in range(first, last + 1)]
        called = str(c.MOVE[case["resolved"]])
        ran = next(index for index, parts in rows if parts[0] == "canc" and parts[4] == called)
        hit = next(index for index, parts in rows if parts[0] == "dmg")
        return lines[:ran] + [lines[hit]] + lines[ran:hit] + lines[hit + 1:]

    return edit


def slam_damage(number):
    """Name Slam in one action's damage record."""
    def edit(case, lines):
        slam = str(c.MOVE["SLAM"])
        return in_action(case, lines, number, change=lambda p: p[:4] + [slam] + p[5:] if p[0] == "dmg" else p)

    return edit


def stale_state(case, lines):
    effect, mult, markers = c.ARMED[case["selectedName"]]
    return in_action(case, lines, 0, change=lambda p: p[:3] + [str(v) for v in (effect, mult, 0, 0, markers)]
                     + p[8:] if p[0] == "jump" else p)


def two_turn(case):
    return case["replacementName"] == "METRONOME" and case["resolved"] in c.TWO_TURN


def calls_a_move(case):
    return case["role"] == "replace" and case["resolved"] is not None


def armed(case):
    return case["ref"] is not None and case["selectedName"] in c.ARMED


# name: (edit, which cases, which builds, the reason the copy must be rejected for)
CONTROLS = {
    "no-called-move": (no_called_move, calls_a_move, ("stock", "fixed"), "moves run ["),
    "wrong-called-move": (wrong_called_move, calls_a_move, ("stock", "fixed"), "moves run ["),
    "no-command": (no_command, lambda case: case["role"] == "replace" and case["replacementName"] != "SLEEP_TALK",
                   ("stock", "fixed"), "calling commands []"),
    "wrong-target": (wrong_target, lambda case: case["double"] and bool(case["hits"]) and not two_turn(case),
                     ("stock", "fixed"), "hits (target, multiplier)"),
    "no-second-turn": (no_second_turn, two_turn, ("stock", "fixed"), "attacker actions, wanted 4"),
    "cut-second-turn": (cut_second_turn, two_turn, ("stock", "fixed"), "attacker actions, wanted 4"),
    "no-second-hit": (no_second_hit, two_turn, ("stock", "fixed"), "replacement: second turn hits []"),
    "still-charging": (still_charging, two_turn, ("stock", "fixed"), "replacement: the attacker is still charging"),
    "no-charge-message": (no_charge_message, two_turn, ("stock", "fixed"), "no charging message"),
    "no-next-strike": (no_next_strike, two_turn, ("stock", "fixed"), "attacker actions, wanted 4"),
    "early-damage-turn2": (early_damage(1), two_turn, ("stock", "fixed"),
                           "action 2 (turn 2): damage does not follow its execution record"),
    "early-damage-turn4": (early_damage(3), two_turn, ("stock", "fixed"),
                           "action 4 (turn 4): damage does not follow its execution record"),
    "slam-damage-turn2": (slam_damage(1), two_turn, ("stock", "fixed"),
                          "replacement: second turn damage from [SLAM]"),
    "slam-damage-turn4": (slam_damage(3), two_turn, ("stock", "fixed"),
                          "next selection: second turn damage from [SLAM]"),
    "stale-state": (stale_state, armed, ("fixed",), "jumps ["),
    "stock-as-fixed": (None, armed, ("fixed",), "jumps ["),
}


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--workdir", type=Path, required=True)
    parser.add_argument("--roms", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True, help="a folder that does not exist yet")
    parser.add_argument("--msys", default=r"C:\msys64")
    parser.add_argument("--games", nargs="+", default=list(f.GAMES), choices=list(f.GAMES))
    args = parser.parse_args()
    args.out.mkdir(parents=True)
    work, roms = args.workdir.resolve(), args.roms.resolve()
    failures, totals = [], {name: [0, 0] for name in CONTROLS}
    baseline = [0, 0]
    for game in args.games:
        tables = {kind: f.symbols(args, roms / f"{rom}.elf") for kind, rom in zip(("stock", "fixed"), f.GAMES[game])}
        paths = {(kind, name): work / "runs" / f"{kind}-{game}-{name}" / "run.log"
                 for kind in ("stock", "fixed") for name in c.CASES}
        logs = {key: f.parse(path, tables[key[0]][1]) for key, path in paths.items()}
        for (kind, name) in paths:
            problems, _ = c.verdict(name, game, kind, logs)
            baseline[0] += not problems
            baseline[1] += 1
            if problems:
                failures.append(f"unedited {kind}-{game}-{name}: {problems[0]}")
        for control, (edit, applies, kinds, reason) in CONTROLS.items():
            for name, case in c.CASES.items():
                if not applies(case):
                    continue
                for kind in kinds:
                    label = f"{kind}-{game}-{name}"
                    copy = args.out / control / label / "run.log"
                    copy.parent.mkdir(parents=True)
                    if edit is None:
                        lines = paths["stock", name].read_text().splitlines()
                        lines[0] = f"started|{label}"
                        original = None
                    else:
                        original = paths[kind, name].read_text().splitlines()
                        lines = edit(case, original)
                    copy.write_text("\n".join(lines) + "\n")
                    problems, _ = c.verdict(name, game, kind, {**logs, (kind, name): f.parse(copy, tables[kind][1])})
                    rejected = lines != original and any(reason in problem for problem in problems)
                    totals[control][0] += rejected
                    totals[control][1] += 1
                    if not rejected:
                        failures.append(f"{control} {label}: {problems[:3] or 'passed'}")
    print(f"unedited logs passed {baseline[0]}/{baseline[1]}")
    for control, (rejected, total) in totals.items():
        print(f"{control:<20} rejected {rejected}/{total}")
    print(f"edited logs rejected {sum(t[0] for t in totals.values())}/{sum(t[1] for t in totals.values())}")
    for failure in failures:
        print("FAIL " + failure)
    sys.exit(1 if failures else 0)


if __name__ == "__main__":
    main()
