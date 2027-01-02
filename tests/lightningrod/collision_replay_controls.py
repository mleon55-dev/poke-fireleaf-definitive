#!/usr/bin/env python3
"""Offline controls for the collision judge's snapshot, party index and HP checks.

    collision_replay_controls.py --run ARCHIVE/r6/run-001 --out NEW_FOLDER [--old-judge COPY/followup.py]

Edits copies of the run's 16 collision logs (both games, both builds, foe slots
1 and 3) into --out and judges each copy with the judge before and after those
checks. The old judge must accept every "required", "event" and "swap" edit, and
the new judge must reject each edit naming only the intended check. A "swap" edit
changes the places of two records of one snapshot, and the new judge must give the
snapshot number, line, wanted record and found record. Each unchanged log must
pass both. The run folder is only read and no emulator is started.

The old judge is followup.py with snapshot_order and negative_values turned off,
or with --old-judge a saved copy of followup.py from before them, which needs
its run.py beside it.
"""
import argparse
import collections
import importlib.util
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


sys.path.insert(0, str(HERE.parent / "roamer"))  # run.py imports from there; a saved copy cannot find it
new = load("new_followup", HERE / "followup.py")

SNAPSHOT, INDEX, HP = "menu snapshot", "negative party index", "negative HP"
# Records that change places in one snapshot, the earlier first: three adjacent
# pairs, then three that are apart.
SWAPS = (("items", "pp"), ("party|0", "party|1"), ("party|1", "party|2"),
         ("party|0", "party|2"), ("slots|menu", "flags"), ("index", "foes"))


def menu_starts(lines):
    return [number for number, line in enumerate(lines) if line.startswith("menu|")]


def move(lines, source, target):
    """lines with the record at source put before the record now at target."""
    out = list(lines)
    record = out.pop(source)
    out.insert(target - (source < target), record)
    return out


def rewrite(lines, menu, change):
    """change(fields) applied to every record of one menu, counted from 1."""
    out, count = [], 0
    for line in lines:
        fields = line.split("|")
        count += fields[0] == "menu"
        out.append("|".join(change(fields)) if count == menu else line)
    return out


def put(fields, position, value):
    return fields[:position] + [str(value)] + fields[position + 1:]


def record(lines, menu, kind):
    """The fields of one record of one menu, counted from 1."""
    start = menu_starts(lines)[menu - 1]
    return next(line for line in lines[start:] if line.startswith(kind + "|")).split("|")


def set_hp(lines, menu, battler, record, index, value):
    """One Pokemon's HP in its menu, battler and party records. record names the party record."""
    def change(fields):
        if fields[0] == "menu":
            return put(fields, 1 + battler, value)
        if fields[:2] == ["slots", "menu"]:
            return put(fields, 2 + 4 * battler, value)
        if record == "party" and fields[:2] == ["party", str(index)]:
            return put(fields, 5, value)
        if record == "foes" and fields[0] == "foes":
            return put(fields, 1 + index, value)
        return fields
    return rewrite(lines, menu, change)


def set_index(lines, menu, battler, value):
    return rewrite(lines, menu, lambda f: put(f, 1 + battler, value) if f[0] == "index" else f)


def is_evidence(line):
    """A record that collision_evidence orders."""
    return line.startswith(("pick|", "expmark|", "faintcheck|", f"act|2|{new.lr.THUNDERBOLT}|")) \
        or (line.startswith("msg|") and new.lr.MESSAGE in line)


def controls(name, lines):
    """(group, control name, edited log, intended reason, whether the old judge accepts it).

    Menu 3 is used for the indexes: collision_evidence and judge_collision do not
    read its party indexes, so only the checks on every menu see them.
    """
    slot = 1 if name.endswith("left") else 3
    other = 4 - slot
    starts = menu_starts(lines)
    last = len(starts)
    bolt = next(i for i, line in enumerate(lines) if line.startswith(f"act|2|{new.lr.THUNDERBOLT}|"))
    before = max(i for i in starts if i < bolt)
    foe = int(record(lines, 3, "index")[1 + other])
    foes = len(record(lines, 3, "foes")) - 1
    player = int(record(lines, last, "index")[1])
    living = int(record(lines, last, "index")[1 + other])

    # The three required edits.
    yield "required", "thunderbolt-in-snapshot", move(lines, bolt, before + 1), SNAPSHOT, True
    yield "required", "negative-foe-index", set_index(lines, 3, other, foe - foes), INDEX, True
    yield "required", "negative-player-hp", set_hp(lines, last, 0, "party", player, -1), HP, True

    # Other events among a snapshot's records. Only the first event after a menu
    # can be moved there without changing the order of the events.
    firsts = {}
    for start, end in zip(starts, starts[1:] + [len(lines)]):
        first = next((i for i in range(start, end) if is_evidence(lines[i])), None)
        if first is not None:
            firsts.setdefault(lines[first].split("|")[0], (first, start))
    for kind in ("pick", "expmark", "faintcheck"):
        if kind in firsts:  # the cleared control has no expmark first after a menu
            event, start = firsts[kind]
            yield "event", f"{kind}-in-snapshot", move(lines, event, start + 1), SNAPSHOT, True
    foes_record = next(i for i in range(before, bolt) if lines[i].startswith("foes|"))
    yield "event", "thunderbolt-before-foes", move(lines, bolt, foes_record), SNAPSHOT, True

    # The other records the HP and index checks name. The old judge rejects
    # these too, but for another reason.
    yield "other", "negative-foe-hp", set_hp(lines, last, other, "foes", living, -1), HP, False
    yield "other", "negative-player-index", set_index(lines, 3, 0, -3), INDEX, False

    # Every record stays in its snapshot, so only the order within it changes.
    for pair in SWAPS:
        a, b = (next(i for i in range(starts[2], len(lines)) if lines[i].startswith(kind + "|")) for kind in pair)
        edited = list(lines)
        edited[a], edited[b] = edited[b], edited[a]
        reason = f"{SNAPSHOT} 3 is broken: line {a + 1}, wanted the {pair[0]!r} record, found {lines[b][:40]!r}"
        yield "swap", "swap-" + "-".join(kind.replace("|", "") for kind in pair), edited, reason, True


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--run", required=True, help="the queue's archive/r6/run-001 folder")
    parser.add_argument("--out", required=True, help="a new or empty folder for the edited logs")
    parser.add_argument("--old-judge", help="a saved followup.py from before the two checks")
    args = parser.parse_args()
    run, out = Path(args.run).resolve(), Path(args.out).resolve()
    if out == run or run in out.parents:
        sys.exit(f"--out must be outside {run}, which is only read")
    if out.exists() and (not out.is_dir() or any(out.iterdir())):
        sys.exit(f"refusing populated output folder {out}")
    if args.old_judge:
        old = load("old_followup", Path(args.old_judge).resolve())
        print(f"old judge: {Path(args.old_judge).resolve()}")
    else:
        old = load("old_followup", HERE / "followup.py")
        old.snapshot_order, old.negative_values = lambda log: [], lambda menus: []
        print("old judge: followup.py with snapshot_order and negative_values turned off")

    failed, logs, unchanged = 0, 0, 0
    rows = collections.defaultdict(collections.Counter)
    for game in ("firered", "leafgreen"):
        work = run / f"{game}-collision"
        functions = new.load_symbols(work)
        for name in new.COLLISION_CASES:
            for label in new.LABELS:
                original = work / f"{label}-{name}" / "run.log"
                if not original.is_file():
                    print(f"FAIL: missing log {original}")
                    failed += 1
                    continue
                logs += 1
                found = [judge.evaluate(label, name, original, functions[label], {})[0] for judge in (old, new)]
                if any(found):
                    print(f"FAIL: unchanged {game} {label} {name}: old {found[0]}, new {found[1]}")
                    failed += 1
                    continue
                unchanged += 1
                lines = original.read_text(errors="replace").splitlines()
                folder = out / f"{game}-collision" / f"{label}-{name}"
                folder.mkdir(parents=True, exist_ok=True)
                for group, kind, edited, reason, accepted in controls(name, lines):
                    path = folder / f"{kind}.log"
                    path.write_text("\n".join(edited) + "\n")
                    was = old.evaluate(label, name, path, functions[label], {})[0]
                    now = new.evaluate(label, name, path, functions[label], {})[0]
                    rejected = bool(now) and all(reason in problem for problem in now)
                    good = edited != lines and rejected and (not was) == accepted \
                        and not any(reason in problem for problem in was)
                    failed += not good
                    row = rows[group, kind]
                    row["made"] += 1
                    row["accepted"] += not was
                    row["rejected"] += rejected
                    print(f"{'ok  ' if good else 'FAIL'} {game:<9} {name:<24} {label:<6} {kind:<24} "
                          f"old {'; '.join(was) or 'accepted'} | new {'; '.join(now) or 'accepted'}")

    print(f"unchanged collision logs: {unchanged}/16 pass both judges")
    print(f"{'group':<10}{'control':<25}{'made':>5}{'old accepted':>14}{'new, intended reason':>22}")
    totals = collections.defaultdict(collections.Counter)
    for (group, kind), row in sorted(rows.items(), key=lambda item: ["required", "event", "other", "swap"].index(item[0][0])):
        totals[group].update(row)
        print(f"{group:<10}{kind:<25}{row['made']:>5}{row['accepted']:>14}{row['rejected']:>22}")
    for group, row in totals.items():
        print(f"{group:<10}{'total':<25}{row['made']:>5}{row['accepted']:>14}{row['rejected']:>22}")
    if failed or logs != 16:
        print(f"FAILED: {failed} problems, {logs}/16 logs")
        sys.exit(1)
    print("all controls behaved as required")


if __name__ == "__main__":
    main()
