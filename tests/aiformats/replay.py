#!/usr/bin/env python3
"""Offline controls for the doubles / special trainer format AI regression.

Starts no emulator and builds nothing. Every requested ROM and session must be
there: ROM metadata, ROM and matching ELF, and a log with its markers, route and
rows. For each --workdir written by run.py, or each part of a --manifest:

1. judge the original logs again; every verdict must be PASS;
2. edit one thing in one row's records (flags, actor, target, score, inputs,
   or a missing record) and judge the row again; every edit must be FAIL;
3. edit the entry evidence of each session in the same way;
4. judge each log with the other build's expectations; every row where the two
   builds' expected observations differ must be FAIL;
5. remove, repeat or move each mon and history record of each row's decisions;
   every edit must be FAIL for exactly that reason. Counted apart from steps 2
   to 4, mon and history each on its own.

Edits are made to the parsed records in memory. The logs are not changed.

A partial archive is replayed by naming what it holds with --roms and
--sessions. A --manifest lists such parts under --archive and must cover every
ROM and session exactly once.
"""
import argparse
import collections
import importlib.util
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location("aiformats_run", HERE / "run.py")
R = importlib.util.module_from_spec(spec)
spec.loader.exec_module(R)
C, L = R.C, R.L
sys.path.insert(0, str(HERE))
from record_edits import history_edits, mon_edits, reasons_of  # noqa: E402
ZEROS = ",".join("0" * 8)


def copy(records):
    return [list(fields) for fields in records]


def change(records, kind, edit, match=lambda fields: True):
    """Apply edit to the first matching record. None if there is none."""
    result = copy(records)
    for fields in result:
        if fields[0] == kind and match(fields):
            edit(fields)
            return result
    return None


def drop(records, kind, match=lambda fields: True):
    result = [list(f) for f in records if not (f[0] == kind and match(f))]
    return result if len(result) != len(records) else None


def bump(index, amount=1, modulus=None):
    def edit(fields):
        value = int(fields[index]) + amount
        fields[index] = str(value % modulus if modulus else value)
    return edit


def flip(index, bits):
    def edit(fields):
        fields[index] = str(int(fields[index]) ^ bits)
    return edit


def row_edits(name, row):
    """{edit name: function(records) -> edited records, or None if not applicable}"""
    session = C.SESSIONS[name]
    deciders = R.ai_battlers(session)
    execute, family = bool(row.get("execute")), row["family"]
    candidate = str(row["candidate"])

    # Field 0 of a record is its kind, so the lua log's field n is at n here.
    def is_score(f):
        return f[4] == "score"

    def is_read(f):  # the command whose operand picks the battler the rule reads
        return (family == "foresight" and f[4] in ("get_type", "stat_more")) or \
               (family == "facade" and f[4] == "if_not_status")

    def history_record(f):
        return int(f[1]) == deciders[-1] and f[2] == "0"

    def other_history(f):
        f[3] = ZEROS if any(int(v) for v in f[3].split(",")) else "1," + ",".join("0" * 7)

    def other_choice(f):
        f[2] = str(C.SPLASH if f[2] == candidate else row["candidate"])

    def weather_read(records):
        if "weather" not in row or execute:
            return None
        mine = lambda f: f[2] == candidate
        edited = change(records, "saw", flip(3, 1), mine)
        return edited or copy(records) + [["saw", str(deciders[0]), candidate, "0"]]

    def duplicate_decide(records):
        found = [f for f in records if f[0] == "decide"]
        return copy(records) + [list(found[0])] if found else None

    def decide_score(records):
        if execute:
            return None
        slot = R.ai_moves(session, row).index(row["candidate"])
        return change(records, "decide", bump(3 + slot))

    def missing(kind, match=lambda f: True):
        return lambda records: drop(records, kind, match)

    edits = {
        "wrong-ai-flags": lambda r: change(r, "flags", flip(3, 1)),
        "wrong-type-flags": lambda r: change(r, "flags", flip(2, C.TYPE_BATTLE_TOWER)),
        "wrong-trainer": lambda r: change(r, "flags", bump(4)),
        "wrong-table-flags": lambda r: change(r, "flags", flip(5, 1)),
        "wrong-actor-decision": lambda r: change(r, "decide", flip(1, 2)),
        # Only score and rule-read commands are evidence; the others say nothing
        # about which battler ran them.
        "wrong-actor-command": lambda r: change(r, "cmd", flip(1, 2), lambda f: is_score(f) or is_read(f)),
        "wrong-target-decision": lambda r: change(r, "decide", flip(7, 2)),
        "wrong-target-command": lambda r: change(r, "cmd", flip(2, 2)),
        "wrong-final-score": decide_score,
        "wrong-score-delta": lambda r: None if execute else change(r, "cmd", bump(6, 1, 256), is_score),
        "wrong-chosen-move": lambda r: change(r, "chosen", other_choice),
        "wrong-read-battler": lambda r: change(r, "cmd", flip(6, 1), is_read),
        "wrong-read-value": lambda r: change(r, "cmd", bump(11), is_read),
        "wrong-weather-read": weather_read,
        "wrong-battler-status": lambda r: change(r, "mon", flip(13, 1), lambda f: int(f[1]) == deciders[0]),
        "wrong-history": lambda r: change(r, "history", other_history, history_record),
        "wrong-lookup-output": lambda r: change(r, "lookup", bump(5)),
        "duplicate-decision": duplicate_decide,
        "missing-flags": missing("flags"),
        "missing-decision": missing("decide"),
        "missing-battler-state": missing("mon"),
        "missing-history": missing("history"),
        "missing-chosen-move": missing("chosen"),
        "missing-score-commands": lambda r: None if execute else drop(r, "cmd", is_score),
        "missing-read-commands": missing("cmd", is_read),
        "missing-weather-read": lambda r: drop(r, "saw", lambda f: f[2] == candidate)
        if "weather" in row and not execute else None,
        "missing-lookup": missing("lookup"),
        "missing-after": missing("after"),
        "missing-party": lambda r: drop(r, "party") if row.get("turn") else None,
    }
    return edits


def before_rows(records, added):
    """records with one more session record ahead of the first row."""
    index = next((i for i, f in enumerate(records) if f[0] == "row"), len(records))
    return records[:index] + [added] + records[index:]


def entry_edits(name):
    """Edits of a whole log that the route and marker checks must refuse."""
    session = C.SESSIONS[name]

    def route(what):
        return lambda f: f[1] == what

    edits = {
        "did-not-finish": lambda h: drop(h, "done"),
        "script-error": lambda h: h[:-1] + [["error", "injected"]] + h[-1:],
    }
    if session["entry"] == "tower":
        edits.update({
            "missing-challenge": lambda h: drop(h, "route", route("challenge")),
            "wrong-challenge": lambda h: change(h, "route", flip(2, 1), route("challenge")),
            "missing-dobattle": lambda h: drop(h, "route", route("dobattle")),
            "missing-floor-trigger": lambda h: drop(h, "route", route("trigger")),
            "wrong-floor-map": lambda h: change(h, "route", bump(3), route("floor")),
            "script-battle-start": lambda h: before_rows(h, ["route", "trainerbattle"]),
        })
    else:
        edits["missing-battle-start"] = lambda h: drop(h, "route", route("trainerbattle"))
    if not session.get("turns"):
        edits["wrong-savestate-flags"] = lambda h: change(h, "route", flip(2, C.TYPE_BATTLE_TOWER),
                                                          route("savestate"))
    return edits


def observable(kind, name, row):
    """expected() without what only one build's judge asks about."""
    want = R.expected(kind, name, row)
    want["history"] = {key: moves for key, (moves, _) in want["history"].items()}
    want["weather"] = {b: rule and rule[1] for b, rule in want["weather"].items()}
    return want


def replay(work, roms, sessions, totals, misses):
    labels, rejected = R.load_roms(work, roms)
    misses.extend(f"rejected: {reason}" for reason in rejected.values())
    lines = []
    verdicts = R.report(work, roms, sessions, labels, out=lines.append, rejected=rejected)
    for (label, case), passed in verdicts.items():
        totals["original", label, "-", "-"][0 if passed else 1] += 1
    # Each failed verdict's own line: ROM, session/row, then record and line. A
    # rejected ROM is reported once, above.
    misses.extend(f"original {line}" for line in lines
                  if " FAIL " in line and line.split()[0] not in rejected)

    for name in sessions:
        for label in labels:
            log = work / f"{label}-{name}" / "run.log"
            if not log.is_file():
                continue  # its verdicts are already failed, with the path
            try:
                edit_log(label, name, L.read(log), labels[label], verdicts, totals, misses)
            except Exception as error:  # keep judging the other sessions
                misses.append(f"{label} {name}: controls could not run on {log}: {error!r}")


def edit_log(label, name, everything, labels, verdicts, totals, misses):
    """Edit one thing at a time in a log that passed and require a FAIL."""
    records = dict(L.split(everything)[1])
    kind = R.ROMS[label][1]
    other = "fixed" if kind == "stock" else "stock"

    for edit_name, edit in (entry_edits(name).items() if verdicts.get((label, f"{name}/entry")) else ()):
        edited = edit(everything)
        if edited is None or edited == everything:
            misses.append(f"{label} {name} entry edit {edit_name} did not apply")
            continue
        problems, _ = R.judge_entry(name, edited)
        totals["edit", label, "entry", name][0 if problems else 1] += 1
        totals["kind", label, edit_name, "entry"][0 if problems else 1] += 1
        if not problems:
            misses.append(f"{label} {name} entry edit {edit_name} passed")

    for row in C.SESSIONS[name]["rows"]:
        original = records.get(row["name"])
        if original is None or not verdicts.get((label, f"{name}/{row['name']}")):
            continue  # already reported as a failed original
        for edit_name, edit in row_edits(name, row).items():
            edited = edit(original)
            if edited is None or edited == original:
                continue
            problems, _ = R.judge(kind, name, row, edited, labels)
            # A record the judge cannot read is not a caught edit.
            caught = bool(problems) and not problems[0].startswith("unreadable")
            totals["edit", label, row["family"], name][0 if caught else 1] += 1
            totals["kind", label, edit_name, row["family"]][0 if caught else 1] += 1
            if not caught:
                misses.append(f"{label} {name}/{row['name']} edit {edit_name}: {problems or 'passed'}")

        marked = [["row", row["name"]]] + copy(original)
        field = range(4 if C.SESSIONS[name]["doubles"] else 2)
        deciders = R.ai_battlers(C.SESSIONS[name])
        for noun, edits in (("mon", mon_edits(marked, row["name"], deciders, field)),
                            ("history", history_edits(marked, row["name"], deciders))):
            for tag, edit_name, edited, reasons in edits:
                problems = [] if edited is None else R.judge(kind, name, row, edited[1:], labels)[0]
                caught = reasons_of(problems) == sorted(reasons)
                totals[noun, label, row["family"], name][0 if caught else 1] += 1
                totals[f"{noun}-kind", label, edit_name, "all"][0 if caught else 1] += 1
                if not caught:
                    misses.append(f"{label} {name}/{row['name']} {noun} {tag} {edit_name}: {problems or 'passed'}")

        if observable(kind, name, row) == observable(other, name, row):
            totals["same", label, row["family"], name][0] += 1
            continue
        problems, _ = R.judge(other, name, row, original, labels)
        totals["cross", label, row["family"], name][0 if problems else 1] += 1
        if not problems:
            misses.append(f"{label} {name}/{row['name']} passed with {other} expectations")


def requested_parts(args, parser):
    """[(workdir, roms, sessions)] and why the request itself is refused."""
    if args.manifest:
        if args.workdir or args.roms is not None or args.sessions is not None:
            parser.error("--manifest names its own folders, ROMs and sessions")
        if not args.archive:
            parser.error("--manifest needs --archive")
        try:
            listed = json.loads(Path(args.manifest).read_text())
            parts = [(Path(args.archive).resolve() / p["workdir"], list(p["roms"]), list(p["sessions"]))
                     for p in listed]
        except (OSError, ValueError, KeyError, TypeError) as error:
            return [], [f"unreadable manifest {args.manifest}: {error!r}"]
        problems = [f"{work}: {p}" for work, roms, sessions in parts for p in R.selection_problems(roms, sessions)]
        covered = collections.Counter((rom, name) for _, roms, sessions in parts
                                      for rom in roms for name in sessions)
        problems += [f"manifest names {rom} {name} {n} times" for (rom, name), n in covered.items() if n > 1]
        problems += [f"manifest does not name {rom} {name}"
                     for rom in R.ROMS for name in C.SESSIONS if (rom, name) not in covered]
        return parts, problems
    if not args.workdir:
        parser.error("give --workdir or --manifest")
    roms = list(R.ROMS) if args.roms is None else args.roms
    sessions = list(C.SESSIONS) if args.sessions is None else args.sessions
    works = [Path(work).resolve() for work in args.workdir]
    problems = R.selection_problems(roms, sessions)
    problems += [f"duplicate workdir request: {w}" for w, n in collections.Counter(works).items() if n > 1]
    return [(work, roms, sessions) for work in works], problems


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--workdir", nargs="+", help="folders written by run.py")
    parser.add_argument("--roms", nargs="*", help="default: all four")
    parser.add_argument("--sessions", nargs="*", help="default: all")
    parser.add_argument("--manifest", help="JSON list of {workdir, roms, sessions} parts")
    parser.add_argument("--archive", help="folder the manifest's workdirs are under")
    args = parser.parse_args()

    parts, refused = requested_parts(args, parser)
    if refused:
        for reason in refused:
            print("REFUSED", reason)
        print(f"replay FAIL refused={len(refused)}")
        sys.exit(1)

    totals, misses = collections.defaultdict(lambda: [0, 0]), []
    for work, roms, sessions in parts:
        replay(work, roms, sessions, totals, misses)

    for (group, label, family, name), (good, bad) in sorted(totals.items()):
        if group == "original":
            print(f"original {label}: {good}/{good + bad} PASS")
        elif group == "edit":
            print(f"edited {label} family={family} session={name}: {good}/{good + bad} FAIL as required")
        elif group == "kind":
            print(f"edit-kind {label} {family} ({name}): {good}/{good + bad} FAIL as required")
        elif group == "cross":
            print(f"other-build {label} family={family} session={name}: {good}/{good + bad} FAIL as required")
        elif group in ("mon", "history"):
            print(f"{group}-record {label} family={family} session={name}: {good}/{good + bad} FAIL as required")
        elif group in ("mon-kind", "history-kind"):
            print(f"{group.split('-')[0]}-record-kind {label} {family}: {good}/{good + bad} FAIL as required")
        else:
            print(f"other-build {label} family={family} session={name}: {good} rows expect the same, not compared")

    def total(group, label=None):
        found = [v for k, v in totals.items() if k[0] == group and label in (None, k[1])]
        return sum(v[0] for v in found), sum(v[0] + v[1] for v in found)

    for label in sorted({k[1] for k in totals}):
        for group in ("edit", "cross", "mon", "history"):
            print("total %s %s: %d/%d FAIL as required" % (group, label, *total(group, label)))
    print("total verdicts: %d/%d PASS" % total("original"))
    print("total edit: %d/%d FAIL as required" % total("edit"))
    print("total cross: %d/%d FAIL as required" % total("cross"))
    print("total mon: %d/%d FAIL as required" % total("mon"))
    print("total history: %d/%d FAIL as required" % total("history"))
    if not total("original")[1]:
        misses.append("no verdict was judged")
    for miss in misses:
        print("MISS", miss)
    print("replay", "FAIL" if misses else "PASS", f"misses={len(misses)}")
    sys.exit(1 if misses else 0)


if __name__ == "__main__":
    main()
