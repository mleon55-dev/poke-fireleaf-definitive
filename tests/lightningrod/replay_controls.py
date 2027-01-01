#!/usr/bin/env python3
"""Negative controls for replaying the Lightning Rod archive.

    replay_controls.py --archive .../archive/fl3 --out NEW_FOLDER [--checksums LIST]

Copies the logs and records of the queue folders into --out, damages one copy at
a time and runs the replay on it as its own process. What each printed is kept in
--out/output. Every control must exit
nonzero for the stated reason, without a traceback, and still print a verdict for
each expected case. The valid replays must exit 0. The archive is only read and
no emulator is started. The run.py controls read the .elf files named in that
run's plan.

A checksum failure would hide what is wrong with an edited log, so the controls
for the parser, the inventory and the judges replay their copies without the
checksum list. The identity controls replay with it, against copies of logs
moved between games or builds and against damaged records or lists. Each swap is
also replayed without the list, to show that the judges alone accept it.
"""
import argparse
import hashlib
import json
import re
import shutil
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
VERDICT = re.compile(r"^(?P<case>[a-z0-9-]+)\s+(?P<build>stock|fixed)\s.*\s(?P<result>PASS|FAIL)(?:: .*)?$")
MIRRORS = {"firered": ("run-003", "firered-mirrors"), "leafgreen": ("run-008", "leafgreen-mirrors")}
PARTIAL = {"firered": [("run-003", "firered-cases", 12), ("run-007", "firered-cases", 2)],
           "leafgreen": [("run-008", "leafgreen-mirrors", 30), ("run-008", "leafgreen-paths", 30)]}
PATHS = {"firered": ("run-003", "firered-paths"), "leafgreen": ("run-008", "leafgreen-paths")}
FINAL_RUNS = ("run-002", "run-003", "run-007", "run-008")
CHECKSUMS = HERE / "fl3-archive.sha256"
UNLISTED = "is not the recorded checksum list"
CASE = "tackle-right"  # no other case is compared with it


def copy_run(archive, out, run, folder=None):
    """The records of a run, or of one of its folders. ROMs and screenshots stay behind."""
    target = out / run
    target.mkdir(parents=True, exist_ok=True)
    for name in ("plan.json", "result.json"):
        shutil.copyfile(archive / run / name, target / name)
    folders = [archive / run / folder] if folder else [p for p in (archive / run).iterdir() if p.is_dir()]
    for source in folders:
        if not (source / "cases.json").is_file() and source.name != "work":
            continue
        (target / source.name).mkdir()
        for path in list(source.glob("*.json")) + list(source.glob("*/run.log")):
            if path.parent.name in ("mgba", "replay"):
                continue
            (target / source.name / path.relative_to(source).parent).mkdir(exist_ok=True)
            shutil.copyfile(path, target / source.name / path.relative_to(source))
    return target


def lines_of(path):
    return path.read_text(errors="replace").splitlines()


def change_log(work, label, case, change):
    path = work / f"{label}-{case}" / "run.log"
    path.write_text("\n".join(change(lines_of(path))) + "\n")


def change_json(path, change):
    data = json.loads(path.read_text())
    result = change(data)
    path.write_text(json.dumps(data if result is None else result))


def first(lines, prefix):
    return next(i for i, line in enumerate(lines) if line.startswith(prefix))


def replaced(prefix, new):
    """Replace the first record with that prefix by new(line); None drops it."""
    def change(lines):
        at = first(lines, prefix)
        line = new(lines[at])
        return lines[:at] + ([] if line is None else line.split("\n")) + lines[at + 1:]
    return change


def before_done(record):
    return replaced("done|", lambda line: f"{record}\n{line}")


def set_plan(work, option, values):
    def change(plan):
        step = next(s for s in plan["steps"] if s["name"] == work.name and "--replay" not in s["cmd"])
        command = step["cmd"]
        start = command.index("--batch" if "--batch" in command else "--cases")
        command[start:] = [option, *values]
    change_json(work.parent / "plan.json", change)


def marker_damage():
    """(name, change to the lines of a log, diagnostics) for the start and completion records."""
    early = "completion record before any case evidence"
    after = "record after the completion record"
    first_line = "the start record is not the first record"
    return [
        ("started-0", replaced("started|", lambda l: "started|0"), ["start record 'started|0', wanted 'started|1'"]),
        ("missing-started", replaced("started|", lambda l: None), ["no started record"]),
        ("duplicate-started", replaced("started|", lambda l: f"{l}\n{l}"), ["second started record"]),
        ("record-before-started", lambda ls: ["msg|0|early"] + ls, [first_line]),
        ("early-done", lambda ls: [ls[0], "done|1"] + ls[1:-1], [early, after]),
        ("done-before-last-record", lambda ls: ls[:-2] + [ls[-1], ls[-2]], [after]),
        ("swapped-markers", lambda ls: [ls[-1]] + ls[1:-1] + [ls[0]], [early, after, first_line]),
        ("trailing-records", lambda ls: ls + ["msg|3|after completion"], [after]),
        ("markers-only", lambda ls: [ls[0], ls[-1]], [early]),
    ]


def run(script, *arguments, code=None):
    command = [sys.executable, "-B", str(HERE / script)] if code is None else [sys.executable, "-B", "-c", code]
    done = subprocess.run(command + [str(a) for a in arguments], capture_output=True, text=True, errors="replace")
    return done.returncode, done.stdout + done.stderr


def verdicts(output):
    return [(m["case"], m["build"], m["result"], m.string) for m in map(VERDICT.match, output.splitlines()) if m]


class Controls:
    def __init__(self, logs):
        self.made = self.bad = 0
        self.logs = logs
        logs.mkdir()

    def check(self, name, code, output, exit_code, wanted=(), count=None, failing=None, context=""):
        """One control: its exit status, diagnostics and the verdicts it still printed."""
        problems = []
        if code != exit_code:
            problems.append(f"exit {code}, wanted {exit_code}")
        if "Traceback" in output:
            problems.append("a traceback was printed")
        problems += [f"missing diagnostic {text!r}" for text in wanted if text not in output]
        found = verdicts(output)
        if count is not None and len(found) != count:
            problems.append(f"{len(found)} verdicts printed, wanted {count}")
        failed = [(case, build) for case, build, result, _ in found if result == "FAIL"]
        if failing is not None and sorted(failed) != sorted(failing):
            problems.append(f"failing verdicts {failed}, wanted {failing}")
        problems += [f"a failure does not name {context!r}: {line}" for *_, result, line in found
                     if result == "FAIL" and context not in line]
        self.made += 1
        self.bad += bool(problems)
        (self.logs / (re.sub(r"[^A-Za-z0-9.-]+", "_", name) + ".txt")).write_text(output, errors="replace")
        print(f"control {name:<44} exit={code} verdicts={len(found)} failed={len(failed)}  "
              f"{'OK' if not problems else 'BAD: ' + '; '.join(problems)}")


def folder_controls(controls, archive, out, game):
    """followup.py --replay on one work folder."""
    run_name, folder = MIRRORS[game]
    context = f"{game} {run_name}/{folder}"
    stock, fixed = (CASE, "stock"), (CASE, "fixed")

    def menu_x(line):
        fields = line.split("|")
        fields[1] += "x"
        return "|".join(fields)

    def names(change):
        return lambda work: change_json(work / "cases.json", change)

    def log(change, label="fixed", case=CASE):
        return lambda work: change_log(work, label, case, change)

    def shortened_both(work):
        change_json(work / "cases.json", lambda listed: [n for n in listed if n != CASE])
        for label in ("stock", "fixed"):
            (work / f"{label}-{CASE}" / "run.log").unlink()

    def extra_log(work):
        (work / "stock-no-such-case").mkdir()
        (work / "stock-no-such-case" / "run.log").write_text("done|1\n")

    one = [fixed]
    cases = [
        ("empty-cases-json", names(lambda n: []), ["cases.json: the inventory is empty"], []),
        ("shortened-cases-json", names(lambda n: [c for c in n if c != CASE]),
         [f"cases.json: missing case {CASE}"], []),
        ("shortened-cases-json-and-logs", shortened_both,
         [f"cases.json: missing case {CASE}", "missing log"], [stock, fixed]),
        ("duplicate-cases-json", names(lambda n: n + [CASE]), [f"cases.json: duplicate case {CASE}"], []),
        ("unknown-in-cases-json", names(lambda n: n + ["no-such-case"]),
         ["cases.json: unknown case no-such-case"], []),
        ("unknown-case-log", extra_log, ["log of an unexpected case no-such-case, build stock"], []),
        ("missing-stock-log", lambda w: (w / f"stock-{CASE}" / "run.log").unlink(),
         ["missing log", "no stock result to compare with"], [stock, fixed]),
        ("missing-fixed-log", lambda w: (w / f"fixed-{CASE}" / "run.log").unlink(), ["missing log"], one),
        ("no-completion", log(replaced("done|", lambda l: None)),
         ["no completion record: script ran but did not finish"], one),
        ("completion-0", log(replaced("done|", lambda l: "done|0")),
         ["completion record 'done|0', wanted 'done|1'"], one),
        ("malformed-completion", log(replaced("done|", lambda l: "done|1|again")),
         ["completion record 'done|1|again', wanted 'done|1'"], one),
        ("duplicate-completion", log(lambda ls: ls + ["done|1"]), ["second completion record 'done|1'"], one),
        ("conflicting-completion", log(lambda ls: ls + ["done|0"]), ["second completion record 'done|0'"], one),
        ("logged-error-then-done", log(before_done("error|forced failure")), ["logged error: forced failure"], one),
        ("bad-number", log(replaced("menu|", menu_x)), ["menu record field 1 is not a number"], one),
        ("truncated-record", log(replaced("slots|menu|", lambda l: "|".join(l.split("|")[:6]))),
         ["slots record has 5 fields, wanted 17"], one),
        ("truncated-file", log(lambda ls: ls[:first(ls, "pp|")] + [ls[first(ls, "pp|")][:9]]),
         ["pp record has", "no completion record"], one),
        ("duplicate-single-record", log(replaced("before|", lambda l: f"{l}\n{l}")), ["second before record"], one),
        ("duplicate-menu-record", log(replaced("items|", lambda l: f"{l}\n{l}")),
         ["second items record for the menu"], one),
        ("missing-required-record", log(replaced("slots|decision|", lambda l: None)),
         ["no slots|decision record"], one),
        ("missing-menu-record", log(replaced("ids|", lambda l: None)), ["no ids record"], one),
        ("unknown-record", log(before_done("mneu|1|2")), ["unknown record 'mneu|1|2'"], one),
        # A damaged control case: the cases compared with it fail too, by name.
        ("damaged-reference", log(replaced("done|", lambda l: "done|0"), "stock", "plus-right-cleared"),
         ["no stock cleared control to compare with"],
         [("plus-right-cleared", "stock"), ("plus-right", "stock"), ("plus-right", "fixed")]),
    ]
    cases += [(name, log(change), wanted, one) for name, change, wanted in marker_damage()]
    plans = [
        ("empty-recorded-plan", "--cases", [], ["recorded plan: the inventory is empty"], 0),
        ("duplicate-recorded-plan", "--cases", [CASE, CASE], [f"recorded plan: duplicate case {CASE}"], 2),
        ("unknown-in-recorded-plan", "--cases", [CASE, "no-such-case"],
         ["recorded plan: unknown case no-such-case"], 2),
    ]
    base = copy_run(archive, out / game / "base", run_name, folder) / folder
    controls.check(f"{game} valid-batch", *run("followup.py", "--replay", "--workdir", base, "--out",
                   out / game / "base-out"), 0, ["unchanged logs: 30/30 passed"], 30, [])
    for name, damage, wanted, failing in cases:
        work = copy_run(archive, out / game / name, run_name, folder) / folder
        damage(work)
        code, output = run("followup.py", "--replay", "--workdir", work, "--out", out / game / f"{name}-out")
        controls.check(f"{game} {name}", code, output, 1, wanted + [context], 30, failing, context)
    for name, option, values, wanted, count in plans:
        work = copy_run(archive, out / game / name, run_name, folder) / folder
        set_plan(work, option, values)
        code, output = run("followup.py", "--replay", "--workdir", work, "--out", out / game / f"{name}-out")
        controls.check(f"{game} {name}", code, output, 1, wanted + [context], count, None, context)

    code, output = run("followup.py", "--replay", "--workdir", base, "--batch", "paths",
                       "--out", out / game / "other-selection-out")
    controls.check(f"{game} selection-differs-from-plan", code, output, 1,
                   ["the selection differs from the one in the recorded plan"], 30)

    for run_name, folder, count in PARTIAL[game]:
        name = f"partial-{run_name}-{folder}"
        work = copy_run(archive, out / game / name, run_name, folder) / folder
        code, output = run("followup.py", "--replay", "--workdir", work, "--out", out / game / f"{name}-out")
        controls.check(f"{game} valid-partial {run_name}/{folder}", code, output, 0,
                       [f"unchanged logs: {count}/{count} passed"], count, [])

    # Without a plan the selection comes from the command line, with its controls.
    run_name, folder = MIRRORS[game]
    loose = out / game / "no-plan" / "folder" / folder
    shutil.copytree(copy_run(archive, out / game / "no-plan" / "copy", run_name, folder) / folder, loose)
    expected = ["plus-right-cleared", CASE, "plus-right"]
    (loose / "cases.json").write_text(json.dumps(expected))
    for path in loose.glob("*/run.log"):
        if path.parent.name.split("-", 1)[1] not in expected:
            path.unlink()
    code, output = run("followup.py", "--replay", "--workdir", loose, "--cases", "plus-right", CASE,
                       "--out", out / game / "no-plan-out")
    controls.check(f"{game} valid-partial-without-plan", code, output, 0, ["unchanged logs: 6/6 passed"], 6, [])
    code, output = run("followup.py", "--replay", "--workdir", loose, "--out", out / game / "no-selection-out")
    controls.check(f"{game} no-plan-and-no-selection", code, output, 1,
                   ["name the selection with --batch or --cases"], 0)


def identity_controls(controls, archive, out, game, checksums):
    """followup.py --replay --checksums on one work folder of the archive."""
    run_name, folder = PATHS[game]
    other = "leafgreen" if game == "firered" else "firered"
    relative = f"{run_name}/{folder}"
    context = f"{game} {relative}"
    every = [(p.parent.name.split("-", 1)[1], p.parent.name.split("-", 1)[0])
             for p in (archive / run_name / folder).glob("*/run.log")]
    stock_cases, fixed_cases = ([pair for pair in every if pair[1] == label] for label in ("stock", "fixed"))
    entry = f"{relative}/fixed-revive-left/run.log"

    def fresh(name):
        return copy_run(archive, out / game / name, run_name, folder) / folder

    def replay(work, name, listed=checksums):
        options = [] if listed is None else ["--checksums", listed]
        return run("followup.py", "--replay", "--workdir", work, *options, "--out", out / game / f"{name}-out")

    def mismatch(target):
        return f"archive identity: {relative}/{target}/run.log does not match the checksum list"

    controls.check(f"{game} verified-partial", *replay(fresh("v"), "v"), 0,
                   [f"evidence {context}: checked against the list", "unchanged logs: 30/30 passed"], 30, [])

    # name: [(source folder in the archive, target case folder)]
    theirs, ours = archive / PATHS[other][0] / PATHS[other][1], archive / run_name / folder
    swaps = {
        "game-revive-left-fixed": [(theirs / "fixed-revive-left", "fixed-revive-left")],
        "game-revive-left-stock": [(theirs / "stock-revive-left", "stock-revive-left")],
        "game-every-log": [(theirs / f"{label}-{case}", f"{label}-{case}") for case, label in every],
        "build-stock-as-fixed-revive": [(ours / "stock-revive-cleared-left", "fixed-revive-cleared-left")],
        "build-fixed-as-stock-revive": [(ours / "fixed-revive-cleared-left", "stock-revive-cleared-left")],
        "build-stock-as-fixed-foe": [(ours / "stock-foe-direct-left", "fixed-foe-direct-left")],
    }
    for name, moves in swaps.items():
        work = fresh(name)
        for source, target in moves:
            shutil.copyfile(source / "run.log", work / target / "run.log")
        failing = [(t.split("-", 1)[1], t.split("-", 1)[0]) for _, t in moves]
        controls.check(f"{game} identity-{name}", *replay(work, name), 1,
                       [mismatch(t) for _, t in moves] + ["; it is the recorded "], 30, failing, context)
        controls.check(f"{game} unverified-{name}", *replay(work, f"{name}-u", None), 0,
                       ["unchanged logs: 30/30 passed", "not verified as archived evidence"], 30, [])

    def append(path):
        path.write_bytes(path.read_bytes() + b"\n")

    def wrong_rom(work):
        (work / "roms").mkdir(exist_ok=True)
        (work / "roms" / f"poke{game}_rev1.gba").write_bytes(b"not the ROM")

    # name, damage to the folder, diagnostic, failing verdicts
    damage = [
        ("edited-log", lambda w: change_log(w, "fixed", "revive-left", before_done("msg|3|added")),
         mismatch("fixed-revive-left"), [("revive-left", "fixed")]),
        ("changed-plan", lambda w: append(w.parent / "plan.json"),
         f"{run_name}/plan.json does not match", every),
        ("changed-preflight", lambda w: append(w / "preflight.json"),
         f"{relative}/preflight.json does not match", every),
        ("changed-symbols", lambda w: append(w / "symbols-fixed.json"),
         f"{relative}/symbols-fixed.json does not match", fixed_cases),
        ("changed-cases-json", lambda w: append(w / "cases.json"), f"{relative}/cases.json does not match", []),
        ("wrong-rom-file", wrong_rom, f"{relative}/roms/poke{game}_rev1.gba does not match", stock_cases),
    ]
    for name, change, wanted, failing in damage:
        work = fresh(name)
        change(work)
        controls.check(f"{game} identity-{name}", *replay(work, name), 1, [wanted, context], 30, failing, context)

    lines = checksums.read_text().splitlines()
    at = next(i for i, line in enumerate(lines) if line.endswith("  " + entry))

    def list_copy(name, changed):
        path = out / game / f"{name}.sha256"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(("\n".join(changed) + "\n").encode())
        return path

    def relisted(path, name):
        return [f"{hashlib.sha256(path.read_bytes()).hexdigest()}  {name}" if line.endswith("  " + name) else line
                for line in lines]

    one = [("revive-left", "fixed")]
    zero = "0" * 64
    for name, changed, wanted in [
            ("missing-entry", lines[:at] + lines[at + 1:], f"no checksum entry for {entry}"),
            ("duplicate-entry", lines + [lines[at]], f"duplicate checksum entries for {entry}"),
            ("ambiguous-entry", lines + [f"{zero}  {entry}"], f"ambiguous checksum entries for {entry}"),
            ("mismatched-entry", lines[:at] + [f"{zero}  {entry}"] + lines[at + 1:], mismatch("fixed-revive-left"))]:
        controls.check(f"{game} list-{name}", *replay(fresh(name), name, list_copy(name, changed)), 1,
                       [wanted, UNLISTED], 30, one, context)
    controls.check(f"{game} list-absent", *replay(fresh("absent"), "absent", out / game / "no-such.sha256"), 1,
                   ["cannot read the checksum list", f"no checksum entry for {entry}"], 30, every, context)

    # A list made again from the damaged copy agrees with it, and is still refused.
    work = fresh("regenerated")
    target = work / "fixed-revive-cleared-left" / "run.log"
    shutil.copyfile(ours / "stock-revive-cleared-left" / "run.log", target)
    changed = relisted(target, f"{relative}/fixed-revive-cleared-left/run.log")
    controls.check(f"{game} list-regenerated", *replay(work, "regenerated", list_copy("regenerated", changed)), 1,
                   [UNLISTED], 30, [])

    # The plan must name this game's pair, whatever the list says about the plan.
    work = fresh("pair")

    def other_rom(plan):
        command = next(s for s in plan["steps"] if s["name"] == folder and "--replay" not in s["cmd"])["cmd"]
        at_rom = command.index("--fixed") + 1
        command[at_rom] = command[at_rom].replace(f"definitive_{game}", f"definitive_{other}")

    change_json(work.parent / "plan.json", other_rom)
    changed = relisted(work.parent / "plan.json", f"{run_name}/plan.json")
    controls.check(f"{game} identity-other-rom-in-plan", *replay(work, "pair", list_copy("pair", changed)), 1,
                   [f"ran pokefireleafdefinitive_{other} as the fixed build, not pokefireleafdefinitive_{game}",
                    UNLISTED], 30, fixed_cases, context)


def archive_controls(controls, archive, out, checksums):
    """followup.py --archive, which counts the whole matrix."""
    copy = out / "archive" / "fl3"
    for run_name in FINAL_RUNS:
        copy_run(archive, copy, run_name)

    def replay(name, code=None, verified=False):
        options = ["--checksums", checksums] if verified else ["--unverified"]
        return run("followup.py", "--archive", copy, *options, "--out", out / "archive" / f"{name}-out", code=code)

    def total(game, stock=94, fixed=94):
        return f"{game:<9} {'total':<9} stock {stock}/94  fixed {fixed}/94"

    controls.check("valid-archive", *replay("valid", verified=True), 0,
                   [total("firered"), total("leafgreen"), "archive replay passed"], 376, [])

    # (game, other game, run, folder, plan option, plan values, failure to add or drop)
    games = [("firered", "leafgreen", "run-007", "firered-cases", "--cases", [CASE], "run-002",
              "firered-abilities"),
             ("leafgreen", "firered", "run-008", "leafgreen-paths", "--batch", ["mirrors"], "run-008",
              "leafgreen-paths")]
    for game, other, run_name, folder, option, values, result_run, result_step in games:
        log = copy / MIRRORS[game][0] / MIRRORS[game][1] / f"fixed-{CASE}" / "run.log"
        saved = log.read_bytes()
        log.unlink()
        controls.check(f"{game} archive-missing-log", *replay(f"{game}-missing-log"), 1,
                       [f"{game} {'/'.join(MIRRORS[game])}", "missing log", total(game, 94, 93), total(other),
                        "archive replay FAILED"], 376, [(CASE, "fixed")], f"{game} ")
        log.write_bytes(saved)

        plan = copy / run_name / "plan.json"
        saved = plan.read_bytes()
        set_plan(copy / run_name / folder, option, values)
        controls.check(f"{game} archive-plan-selection", *replay(f"{game}-plan"), 1,
                       [f"{game} {run_name}/{folder}: the recorded plan chose other cases than FINAL lists",
                        total(other), "archive replay FAILED"], 376, [])
        plan.write_bytes(saved)

        result = copy / result_run / "result.json"
        saved = result.read_bytes()

        def other_failures(data, step_name=result_step):
            step = next(s for s in data["steps"] if s["name"] == step_name)
            step["problems"] = [] if step["problems"] else ["unexpected failure: stock/revive-left (FAIL)"]

        change_json(result, other_failures)
        controls.check(f"{game} archive-replaced-results", *replay(f"{game}-results"), 1,
                       [f"{game} {result_run}/{result_step}: recorded failures", "are not the replaced cases",
                        "archive replay FAILED"], 376, [])
        result.write_bytes(saved)

        gone = copy / MIRRORS[game][0] / MIRRORS[game][1]
        gone.rename(gone.with_name("aside"))
        controls.check(f"{game} archive-missing-folder", *replay(f"{game}-folder"), 1,
                       [f"{game} {'/'.join(MIRRORS[game])}: missing work folder", f"case {CASE} build fixed",
                        total(other), "archive replay FAILED"], 346 if game == "leafgreen" else 348, [])
        gone.with_name("aside").rename(gone)

        # The list of folders must count every case exactly once.
        for name, edit, times in (("counted-twice", f"f.FINAL['{game}'].append(f.FINAL['{game}'][-1])", 2),
                                  ("not-counted", f"f.FINAL['{game}'].pop()", 0)):
            code = ("import importlib.util, sys\n"
                    f"spec = importlib.util.spec_from_file_location('followup', {str(HERE / 'followup.py')!r})\n"
                    "f = importlib.util.module_from_spec(spec)\n"
                    "spec.loader.exec_module(f)\n"
                    f"{edit}\n"
                    "sys.argv = ['followup.py'] + sys.argv[1:]\n"
                    "f.main()\n")
            status, output = replay(f"{game}-{name}", code)
            controls.check(f"{game} archive-{name}", status, output, 1,
                           [f"coverage FAIL: {game} case", f"is counted {times} times", total(other),
                            "archive replay FAILED"])
    for game, other in (("firered", "leafgreen"), ("leafgreen", "firered")):
        ours = copy / PATHS[game][0] / PATHS[game][1]
        theirs = archive / PATHS[other][0] / PATHS[other][1]
        both = ["stock-revive-left", "fixed-revive-left"]
        cleared = ["stock-revive-cleared-left", "fixed-revive-cleared-left"]
        # The other game's logs for both builds, then this game's two builds exchanged.
        for name, targets, sources, case in (
                ("other-game", both, [theirs / t / "run.log" for t in both], "revive-left"),
                ("builds", cleared, [ours / t / "run.log" for t in reversed(cleared)], "revive-cleared-left")):
            paths = [ours / t / "run.log" for t in targets]
            saved = [p.read_bytes() for p in paths]
            moved = [p.read_bytes() for p in sources]
            for path, data in zip(paths, moved):
                path.write_bytes(data)
            named = [f"{'/'.join(PATHS[game])}/{t}/run.log does not match the checksum list" for t in targets]
            controls.check(f"{game} archive-identity-{name}", *replay(f"{game}-id-{name}", verified=True), 1,
                           named + [total(game, 93, 93), total(other), "archive replay FAILED"], 376,
                           [(case, "stock"), (case, "fixed")], f"{game} ")
            controls.check(f"{game} archive-unverified-{name}", *replay(f"{game}-un-{name}"), 0,
                           [total(game), total(other), "archive replay passed, UNVERIFIED"], 376, [])
            for path, data in zip(paths, saved):
                path.write_bytes(data)
    controls.check("valid-archive-after-restoring", *replay("restored", verified=True), 0,
                   ["archive replay passed"], 376, [])


def run_py_controls(controls, archive, out, checksums):
    """run.py --replay on the run.py-only run."""
    plan = json.loads((archive / "run-009" / "plan.json").read_text())
    command = next(s for s in plan["steps"] if s["name"] == "run-py")["cmd"]
    roms = [x for option in ("--stock", "--fixed") for x in (option, command[command.index(option) + 1])]
    context = "firered run-009/work"

    def copy(name):
        return copy_run(archive, out / "run-py" / name, "run-009", "work") / "work"

    def replay(work, *options, pair=roms):
        return run("run.py", "--replay", "--workdir", work, *pair, *options)

    controls.check("run.py valid-partial", *replay(copy("valid")), 0,
                   [f"total {context} stock: 13/13 passed", f"total {context} fixed: 13/13 passed"], 26, [])
    case, both = "vacant-left", [("vacant-left", "stock"), ("vacant-left", "fixed")]
    damage = [
        # vacant-left differs from stock by design and is compared with cleared-left, so only stock fails.
        ("missing-stock-log", lambda w: (w / f"stock-{case}" / "run.log").unlink(), "missing log", both[:1]),
        ("missing-fixed-log", lambda w: (w / f"fixed-{case}" / "run.log").unlink(), "missing log", both[1:]),
        ("completion-0", lambda w: change_log(w, "fixed", case, replaced("done|", lambda l: "done|0")),
         "completion record 'done|0'", both[1:]),
        ("logged-error-then-done", lambda w: change_log(w, "fixed", case, before_done("error|forced failure")),
         "logged error: forced failure", both[1:]),
        ("bad-number", lambda w: change_log(w, "fixed", case, replaced("before|", lambda l: l + "x")),
         "before record field 4 is not a number", both[1:]),
        ("truncated-record", lambda w: change_log(w, "fixed", case, replaced("menu|", lambda l: l[:7])),
         "menu record has", both[1:]),
    ]
    damage += [(name, lambda w, change=change: change_log(w, "fixed", case, change), wanted[0], both[1:])
               for name, change, wanted in marker_damage()]
    for name, change, wanted, failing in damage:
        work = copy(name)
        change(work)
        controls.check(f"run.py {name}", *replay(work), 1, [wanted, context], 26, failing, context)

    # The same logs as archived evidence.
    verified = ("--checksums", checksums)
    controls.check("run.py verified-partial", *replay(copy("verified"), *verified), 0,
                   [f"total {context} stock: 13/13 passed", f"total {context} fixed: 13/13 passed"], 26, [])
    leafgreen = archive / PATHS["leafgreen"][0] / "leafgreen-existing"
    swaps = [
        ("game-stock-vacant", lambda w: leafgreen / "stock-vacant-left", "stock-vacant-left"),
        ("build-stock-as-fixed", lambda w: w / "stock-link-pressure", "fixed-link-pressure"),
        ("build-fixed-as-stock", lambda w: w / "fixed-link-pressure", "stock-link-pressure"),
    ]
    for name, source, target in swaps:
        work = copy(name)
        shutil.copyfile(source(work) / "run.log", work / target / "run.log")
        label, case_name = target.split("-", 1)
        controls.check(f"run.py identity-{name}", *replay(work, *verified), 1,
                       [f"run-009/work/{target}/run.log does not match the checksum list", context], 26,
                       [(case_name, label)], context)
        controls.check(f"run.py unverified-{name}", *replay(work), 0,
                       [f"total {context} stock: 13/13 passed", f"total {context} fixed: 13/13 passed"], 26, [])
    every = [(p.name.split("-", 1)[1], p.name.split("-", 1)[0])
             for p in (archive / "run-009" / "work").iterdir() if (p / "run.log").is_file()]

    # The other game's ROM pair, and a case folder whose ROM copy has no entry.
    plan8 = json.loads((archive / "run-008" / "plan.json").read_text())
    command8 = next(s for s in plan8["steps"] if s["name"] == "leafgreen-existing")["cmd"]
    theirs = [x for option in ("--stock", "--fixed") for x in (option, command8[command8.index(option) + 1])]
    controls.check("run.py identity-other-game-roms", *replay(copy("roms"), *verified, pair=theirs), 1,
                   ["ran pokefirered_rev1 as the stock build, not pokeleafgreen_rev1"], 26, every,
                   "leafgreen run-009/work")
    entry = "run-009/work/fixed-vacant-left/pokefireleafdefinitive_firered.gba"
    lines = checksums.read_text().splitlines()
    listed = out / "run-py" / "missing-entry.sha256"
    listed.write_bytes(("\n".join(x for x in lines if not x.endswith("  " + entry)) + "\n").encode())
    controls.check("run.py list-missing-entry", *replay(copy("entry"), "--checksums", listed), 1,
                   [f"no checksum entry for {entry}", UNLISTED, context], 26, both[1:], context)

    # run.py's own path on LeafGreen logs, which have no recorded run.py plan.
    def loose(name):
        work = out / "run-py" / "leafgreen" / name / "work"
        for folder in (f"{label}-{c}" for label in ("stock", "fixed") for c in ("cleared-left", case)):
            (work / folder).mkdir(parents=True)
            shutil.copyfile(leafgreen / folder / "run.log", work / folder / "run.log")
        return work

    def replay_loose(work):
        return run("run.py", "--replay", "--workdir", work, "--scenarios", case, *theirs)

    controls.check("run.py leafgreen valid", *replay_loose(loose("valid")), 0, ["passed"], 4, [])
    for name, change, wanted in marker_damage():
        work = loose(name)
        change_log(work, "fixed", case, change)
        controls.check(f"run.py leafgreen {name}", *replay_loose(work), 1, wanted, 4, both[1:],
                       f"leafgreen {name}/work")


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--archive", required=True, help="the queue's archive/fl3 folder")
    parser.add_argument("--out", required=True, help="a new or empty scratch folder")
    parser.add_argument("--checksums", default=str(CHECKSUMS), help="the recorded SHA-256 list of the archive")
    args = parser.parse_args()
    archive, out = Path(args.archive).resolve(), Path(args.out).resolve()
    checksums = Path(args.checksums).resolve()
    if out == archive or archive in out.parents or (out.exists() and any(out.iterdir())):
        sys.exit(f"--out must be a new or empty folder outside {archive}")
    out.mkdir(parents=True, exist_ok=True)
    controls = Controls(out / "output")
    for game in MIRRORS:
        folder_controls(controls, archive, out, game)
        identity_controls(controls, archive, out, game, checksums)
    archive_controls(controls, archive, out, checksums)
    run_py_controls(controls, archive, out, checksums)
    print(f"controls: {controls.made - controls.bad}/{controls.made} behaved as required")
    sys.exit(1 if controls.bad else 0)


if __name__ == "__main__":
    main()
