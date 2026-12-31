#!/usr/bin/env python3
"""run.py --replay with logs missing: it must name each one, carry on with every
check that does not need it, and exit nonzero without a traceback.

Works on a temporary copy of the archived logs; the originals are only read.
Takes an older archive of single-turn cases, one that also has the two-turn
cases, one that has the foe-* cases as well, one that has the roleplay and
trace cases too, or one that also has their player-side enemy-* forms, and
removes some of each group it holds.
 The doubles pair-* cases are
counted on top of any of those, or make up an archive alone.

--player-gain takes the standalone archive that run.py --player-gain writes: eight
retail 1.1 and eight Definitive logs per game. It removes each of them in turn,
then whole groups. It also adds pre-fix logs to the temporary copy, unrelated
ones and copies of the retail logs under the player-side pre-fix names, to check
when pre-fix runs are judged.

--replacement takes the archive of bench-* cases, 16 retail 1.1 and 16
Definitive logs per game, and removes single logs, one side and every log, or
spoils one record of one log, after which the replay must still judge the rest.

It then runs verdict tests of run.py's live dispatch with no emulator: main()
is called with its stub, symbol and run steps replaced, and archived logs stand
in for what each build would write. Retail logs stand in for the pre-fix build;
no pre-fix ROM has run these cases.

The pre-fix controls come last. They replay copies of the archive with retail
logs copied under pre-fix names, again only as stand-ins for the verdict, and
spoil, remove or replace one of them at a time.
"""
import argparse
import contextlib
import hashlib
import importlib.util
import io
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
PLAYER_GAIN_NOTE = "player-gained-ability-cases.txt"
PLAYER_GAIN_CASES = [f"enemy-{name}" for name in GAIN_CASES]
PAIR_NOTE = "gained-ability-doubles-cases.txt"
PAIR_CASES = [f"pair-{move}-ko-{route}-{side}{control}" for move in ("thief", "covet")
              for route in ("roleplay", "trace") for side in ("own", "foe") for control in ("", "-plain")]
LABELS = ("stock-firered_rev1", "stock-leafgreen_rev1", "prefix-firered", "prefix-leafgreen",
          "fixed-firered", "fixed-leafgreen")
# (logs, cases, pre-fix negatives, mutations) in a complete archive
OLDER, TWO_TURN, FOE = (128, 128, 18, 44), (176, 176, 30, 90), (224, 224, 42, 146)
GAIN = (272, 272, 50, 208)
PLAYER_GAIN = (320, 320, 58, 278)
PAIR = (96, 96, 16, 90)  # no retail 1.0 logs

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
# Added for an archive with the player-side cases.
PLAYER_GAIN_SCENARIOS = {
    "player gain retail comparison": (
        ["stock-firered_rev1-enemy-thief-ko-roleplay"], 3, 0, 0,
        ["skipped comparison of fixed enemy-thief-ko-roleplay with stock 1.1",
         "skipped comparison in mutation 'player gain: remove the Role Play record'"]),
    "player gain pre-fix": (["prefix-leafgreen-enemy-covet-ko-trace"], 1, 1, 0,
                            ["skipped pre-fix enemy-covet-ko-trace judged as fixed"]),
    "player gain fixed, mutations": (
        ["fixed-leafgreen-enemy-covet-ko-trace"], 1, 0, 8,
        ["skipped mutation 'player gain: remove the Trace record'"]),
    "every player gain log": (
        [f"{label}-{name}" for label in LABELS for name in PLAYER_GAIN_CASES], 48, 8, 70, []),
}
# Added for an archive with the pair-* cases.
PAIR_SCENARIOS = {
    "pair retail comparison": (
        ["stock-firered_rev1-pair-thief-ko-roleplay-own"], 3, 0, 0,
        ["skipped comparison of fixed pair-thief-ko-roleplay-own with stock 1.1",
         "skipped comparison in mutation 'pair: remove the Role Play record'"]),
    "pair pre-fix": (["prefix-leafgreen-pair-covet-ko-trace-foe"], 1, 1, 0,
                     ["skipped pre-fix pair-covet-ko-trace-foe judged as fixed"]),
    "pair fixed, mutations": (
        ["fixed-leafgreen-pair-covet-ko-trace-own"], 1, 0, 7,
        ["skipped mutation 'pair: remove trainer-screen sprites'"]),
    "every pair log": ([f"{label}-{name}" for label in LABELS for name in PAIR_CASES], 96, 16, 90, []),
}


def digest(runs):
    total = hashlib.sha256()
    for log in sorted(runs.glob("*/run.log")):
        total.update(log.parent.name.encode() + log.read_bytes())
    return total.hexdigest()


# How many in-memory edits run.py makes to each Definitive log; none where absent.
PLAYER_GAIN_EDITS = {
    "enemy-thief-ko-roleplay": 9, "enemy-thief-ko-trace": 8, "enemy-covet-ko-roleplay": 7,
    "enemy-covet-ko-trace": 8, "enemy-thief-ko-roleplay-plain": 1, "enemy-thief-ko-trace-plain": 1,
    "enemy-covet-ko-trace-plain": 1,
}
GAMES = ("firered", "leafgreen")


def player_scenarios():
    """name: (logs removed, pre-fix logs added as {label: retail log copied},
    (cases passed, cases, retail lacking the faint, pre-fix failing, pre-fix
    affected, mutations rejected), text that must be printed)"""
    stock = {(game, name): f"stock-{game}_rev1-{name}" for game in GAMES for name in PLAYER_GAIN_CASES}
    fixed = {(game, name): f"fixed-{game}-{name}" for game in GAMES for name in PLAYER_GAIN_CASES}
    prefix = {f"prefix-{game}-{name}": label for (game, name), label in stock.items()}
    scenarios = {"nothing missing": ([], {}, (32, 32, 8, 0, 0, 70), ["no pre-fix logs"])}
    for (game, name), label in stock.items():
        affected = not name.endswith("-plain")
        texts = [f"{game:<10} skipped comparison of fixed {name} with stock 1.1"]
        texts += [f"{game:<10} skipped retail {name} judged as fixed"] if affected else []
        texts += [f"{game:<10} skipped comparison in mutation"] if PLAYER_GAIN_EDITS.get(name) else []
        scenarios[f"no {label}"] = ([label], {}, (30, 32, 8 - affected, 0, 0, 70), texts)
    for (game, name), label in fixed.items():
        edits = PLAYER_GAIN_EDITS.get(name, 0)
        texts = [f"{game:<10} skipped mutation"] if edits else []
        scenarios[f"no {label}"] = ([label], {}, (31, 32, 8, 0, 0, 70 - edits), texts)
    scenarios["no retail logs"] = (list(stock.values()), {}, (0, 32, 0, 0, 0, 70), [])
    scenarios["no Definitive logs"] = (list(fixed.values()), {}, (16, 32, 8, 0, 0, 0), [])
    scenarios["whole archive"] = (list(stock.values()) + list(fixed.values()), {}, (0, 32, 0, 0, 0, 0), [])

    # Pre-fix logs of other cases, a link case among them, are not these cases' runs.
    for game in GAMES:
        source = stock[game, "enemy-thief-ko-roleplay"]
        unrelated = {f"prefix-{game}-{name}": source
                     for name in ("thief-ko", "thief-ko-trace", "link-enemy-thief-ko-roleplay")}
        scenarios[f"unrelated pre-fix, {game}"] = ([], unrelated, (32, 32, 8, 0, 0, 70), ["no pre-fix logs"])
    scenarios["every pre-fix log"] = ([], prefix, (48, 48, 8, 8, 8, 70), [])
    for game in GAMES:
        only = f"prefix-{game}-enemy-thief-ko-roleplay"
        texts = [f"{other:<10} skipped pre-fix {name} judged as fixed" for other, name in stock
                 if f"prefix-{other}-{name}" != only]
        scenarios[f"one pre-fix log, {game}"] = (
            [label for label in prefix if label != only], prefix, (33, 48, 8, 1, 8, 70), texts)
        gone = f"prefix-{game}-enemy-covet-ko-trace"
        scenarios[f"one pre-fix log short, {game}"] = (
            [gone], prefix, (47, 48, 8, 7, 8, 70),
            [f"{game:<10} skipped pre-fix enemy-covet-ko-trace judged as fixed"])
    return scenarios


def player_main(args):
    needed = [f"{label}-{name}" for label in ("stock-firered_rev1", "stock-leafgreen_rev1",
                                              "fixed-firered", "fixed-leafgreen")
              for name in PLAYER_GAIN_CASES]
    absent = [label for label in needed if not (args.work / "runs" / label / "run.log").is_file()]
    if absent:
        sys.exit(f"{args.work / 'runs'} lacks {len(absent)} of {len(needed)} logs: {', '.join(absent[:4])}")
    scenarios = player_scenarios()
    before, failed = digest(args.work / "runs"), 0
    for name, (removed, added, wanted, texts) in scenarios.items():
        passed, cases, retail, negatives, affected, mutations = wanted
        with tempfile.TemporaryDirectory(prefix="stickyhold-replay-") as folder:
            runs = Path(folder).resolve() / "runs"
            for label, source in [(label, label) for label in needed] + list(added.items()):
                (runs / label).mkdir(parents=True)
                shutil.copy(args.work / "runs" / source / "run.log", runs / label / "run.log")
            gone = [runs / label / "run.log" for label in removed]
            for path in gone:
                path.unlink()
            done = subprocess.run([sys.executable, "-I", "-B", str(HERE / "run.py"), "--replay", "--player-gain",
                                   "--work", folder], capture_output=True, text=True)
        output = done.stdout + done.stderr
        lines = output.splitlines()
        problems = []
        if done.returncode != (1 if gone else 0):
            problems.append(f"exit status {done.returncode}")
        if "Traceback" in output or done.stderr:
            problems.append(f"traceback or stderr output: {done.stderr[-300:]}")
        for summary in (f"retail judged as fixed {retail}/8 affected cases lack the faint",
                        f"cases passed {passed}/{cases}; pre-fix judged as fixed {negatives}/{affected} "
                        f"affected cases fail; mutations rejected {mutations}/70"):
            if summary not in lines:
                problems.append(f"summary is not '{summary}'")
        missing = sorted(line for line in lines if line.startswith("missing log:"))
        if missing != sorted(f"missing log: {path}" for path in gone):
            problems.append(f"{len(missing)} logs reported missing, wanted the {len(gone)} removed")
        problems += [f"not printed: {text}" for text in texts if not any(text in line for line in lines)]
        other = [line for line in lines if line.startswith("FAIL:") and not line.startswith("FAIL: missing log: ")]
        if other:
            problems.append(f"failures besides missing logs: {other[:3]}")
        failed += bool(problems)
        print(f"{'PASS' if not problems else 'FAIL'} {name:<60} exit {done.returncode}, {len(gone)} removed; "
              f"{passed}/{cases} cases, retail {retail}/8, pre-fix {negatives}/{affected}, {mutations}/70 mutations"
              + ("" if not problems else ": " + "; ".join(problems)))
        if args.show and 0 < len(gone) <= 2 or args.show and name.startswith("unrelated"):
            for line in lines:
                if line.startswith(("missing log:", "FAIL:", "replay ", "no pre-fix")) or " skipped " in line:
                    print("     ", line)
    if digest(args.work / "runs") != before:
        failed += 1
        print("FAIL an original log changed")
    print(f"{len(scenarios) - failed}/{len(scenarios)} scenarios passed; original logs sha256 {before[:16]}")
    sys.exit(1 if failed else 0)


def load_runner():
    """A private copy of run.py. "run" is already the roamer module it imports."""
    spec = importlib.util.spec_from_file_location("stickyhold_run", HERE / "run.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def live_dispatch(args, replacement, game, builds, stand_ins):
    """run.py's main() over the bench-* cases. builds is its --builds, or None for
    the default; stand_ins names the archived logs each build's run writes. The
    .gba files are empty placeholders that nothing reads."""
    runner = load_runner()
    logs = {"stock": f"stock-{game}_rev1", "fixed": f"fixed-{game}"}
    with tempfile.TemporaryDirectory(prefix="stickyhold-verdict-") as folder:
        work = Path(folder).resolve()
        built = work / "roms"
        definitive = f"pokefireleafdefinitive_{game}.gba"
        for rom in (built / f"poke{game}_rev1.gba", built / definitive, work / "prefix" / definitive):
            rom.parent.mkdir(exist_ok=True)
            rom.touch()

        def archived_run(run_args, run_work, key, rom, name, stub, syms):
            log = run_work / "runs" / f"{key}-{name}" / "run.log"
            log.parent.mkdir(parents=True)
            shutil.copy(args.work / "runs" / f"{logs[stand_ins[key.split('-')[0]]]}-{name}" / "run.log", log)
            return runner.parse(log)

        runner.run = archived_run
        runner.build_stub = lambda *unused: []
        runner.symbols = lambda *unused: ({}, {})
        argv = ["run.py", "--work", folder, "--roms", str(built), "--game", game,
                "--scenarios", *replacement.CASES] + (["--builds", *builds] if builds else [])
        output, kept, status = io.StringIO(), sys.argv, None
        sys.argv = argv
        try:
            with contextlib.redirect_stdout(output):
                runner.main()
        except SystemExit as done:
            status = done.code
        finally:
            sys.argv = kept
    return status, output.getvalue().splitlines()


def verdict_tests(args, replacement):
    """(passed, run)"""
    def results(lines, label):
        """name: the case's line for that build."""
        found = {}
        for line in lines:
            parts = line.split()
            if len(parts) > 1 and parts[0] in replacement.CASES and parts[1].startswith(f"{label}-"):
                found[parts[0]] = line
        return found

    print("verdict tests of run.py's live dispatch: archived logs stand in for the builds; "
          "no ROM runs, and no pre-fix ROM has run these cases")
    cases = [replacement.Case(name) for name in replacement.CASES]
    passed = total = 0
    for game in GAMES:
        # (title, --builds, logs standing in, build judged, what each Sticky Hold failure says)
        for title, builds, stand_ins, judged, reasons in (
                ("retail logs as prefix, default builds", None,
                 {"stock": "stock", "prefix": "stock", "fixed": "fixed"}, "prefix", []),
                ("retail logs as fixed", ["stock", "fixed"], {"stock": "stock", "fixed": "stock"}, "fixed",
                 ["holder faint messages 0, wanted 1"]),
                ("Definitive logs as prefix", ["stock", "prefix"], {"stock": "stock", "prefix": "fixed"},
                 "prefix", ["messages only Definitive printed", "end values"])):
            status, lines = live_dispatch(args, replacement, game, builds, stand_ins)
            problems = []
            if status != (1 if reasons else 0):
                problems.append(f"exit status {status}")
            for label in stand_ins:
                seen = results(lines, label)
                if len(seen) != len(cases):
                    problems.append(f"{len(seen)} {label} cases judged, wanted {len(cases)}")
                    continue
                for case in cases:
                    line, wanted = seen[case.name], reasons if label == judged and case.sticky else []
                    # A pre-fix run that shows Definitive's party data must be told so.
                    if label == judged == "prefix" and wanted and case.own:
                        wanted = wanted + ["own party at"]
                    if not wanted and not line.endswith("  PASS"):
                        problems.append(f"{label} {case.name} did not pass: {line.split('FAIL: ')[-1][:200]}")
                    elif wanted and not ("FAIL: " in line and all(reason in line for reason in wanted)):
                        problems.append(f"{label} {case.name} did not fail for {wanted}")
            failed = sum("FAIL: " in line for line in results(lines, judged).values())
            total += 1
            passed += not problems
            print(f"{'PASS' if not problems else 'FAIL'} verdict test, {game}, {title:<40} "
                  f"{judged}: {len(cases) - failed} pass, {failed} fail"
                  + ("" if not problems else ": " + "; ".join(problems[:4])))
    return passed, total


def prefix_controls(args, replacement):
    """(passed, run). Replays with stand-in pre-fix logs beside the archive."""
    def standing_in(game, names=replacement.CASES, source="stock"):
        """{pre-fix log: the archived log copied under its name}"""
        origin = f"stock-{game}_rev1" if source == "stock" else f"fixed-{game}"
        return {f"prefix-{game}-{name}": f"{origin}-{name}" for name in names}

    both = {**standing_in("firered"), **standing_in("leafgreen")}
    archive = [f"{label}-{name}" for label in ("stock-firered_rev1", "stock-leafgreen_rev1",
                                               "fixed-firered", "fixed-leafgreen") for name in replacement.CASES]
    cases = len(replacement.CASES)
    unchanged_totals = []
    for group, build in (("edited logs", replacement.mutations), ("record controls", replacement.record_controls)):
        made = 2 * sum(len(build(replacement.Case(name))) for name in replacement.CASES)
        unchanged_totals.append(f"{group} rejected {made}/{made}")

    # (title, --replacement-only, added logs, {log: edit}, {game: pre-fix cases
    # passed}, pre-fix logs reported missing, FAIL line wanted as (start, text))
    controls = []
    for only, mode in ((True, "--replacement-only"), (False, "plain --replay")):
        controls.append((f"complete stand-ins, {mode}", only, both, {}, {game: cases for game in GAMES}, [], None))
        for game in GAMES:
            # A link case is in no group, so plain --replay still sees a bench-only archive.
            other = f"prefix-{game}-{'thief-ko' if only else 'link-thief-ko'}"
            controls.append((f"{game} stand-ins only, {mode}", only, standing_in(game), {}, {game: cases}, [], None))
            controls.append((f"unrelated {game} pre-fix log, {mode}", only,
                             {other: f"stock-{game}_rev1-bench-thief-ko-holder-foe"}, {}, {}, [], None))
    name = "bench-thief-ko-holder-foe"
    # A stand-in already draws the old holder on the trainer's screen, so the
    # conflicting copy flips the record's flag instead.
    flipped = replacement.value("sprites|trainer|", 2, 0, lambda v: 1 - v)
    for game in GAMES:
        absent = f"prefix-{game}-{name}"
        short = {label: source for label, source in both.items() if label != absent}
        controls.append((f"{game} set short of one case", True, short, {},
                         {each: cases - (each == game) for each in GAMES}, [absent], None))
        lone = standing_in(game, [name])
        controls.append((f"{game} set of one case", False, lone, {}, {game: 1},
                         [f"prefix-{game}-{case}" for case in replacement.CASES if case != name], None))
        one_bad = {each: cases - (each == game) for each in GAMES}
        for what, edit, reason in (
                ("duplicate trainer record", replacement.beside("sprites|trainer|", flipped),
                 "2 sprites|trainer records"),
                ("done|0", replacement.value("done|", 1, 0, 0), "completion records ['done|0']"),
                ("malformed field|entered", replacement.value("field|entered|", 2, 1, "x"),
                 "malformed field|entered record"),
                ("logged error", replacement.append("error|edited in"), "the script stopped: edited in")):
            controls.append((f"{what}, {game}", True, both, {absent: edit}, one_bad, [],
                             (f"prefix-{game} {name}: ", reason)))
        controls.append((f"Definitive log as pre-fix, {game}", True,
                         {**both, **standing_in(game, [name], "fixed")}, {}, one_bad, [],
                         (f"prefix-{game} {name}: ", "holder faint messages 1, wanted 0")))

    print("pre-fix controls: retail logs copied under pre-fix names are stand-ins for the verdict; "
          "no pre-fix ROM has run these cases")
    passed = 0
    for title, only, added, spoil, wanted, missing, failure in controls:
        with tempfile.TemporaryDirectory(prefix="stickyhold-prefix-") as folder:
            runs = Path(folder).resolve() / "runs"
            shutil.copy(args.work / replacement.NOTE, folder)
            for label, source in [(label, label) for label in archive] + list(added.items()):
                (runs / label).mkdir(parents=True)
                shutil.copy(args.work / "runs" / source / "run.log", runs / label / "run.log")
            for label, edit in spoil.items():
                log = runs / label / "run.log"
                log.write_text(edit(log.read_text(errors="replace")) + "\n")
            command = [sys.executable, "-I", "-B", str(HERE / "run.py"), "--replay", "--work", folder]
            done = subprocess.run(command + (["--replacement-only"] if only else []),
                                  capture_output=True, text=True)
        lines = (done.stdout + done.stderr).splitlines()
        problems = []
        if done.returncode != (1 if missing or failure else 0):
            problems.append(f"exit status {done.returncode}")
        if done.stderr or any("Traceback" in line for line in lines):
            problems.append(f"traceback or stderr output: {done.stderr[-300:]}")
        for total in ([f"cases passed {2 * 2 * cases}/{2 * 2 * cases};"] + unchanged_totals):
            if not any(line.startswith("replacement: ") and total in line for line in lines):
                problems.append(f"the retail and Definitive total '{total}' changed")
        tallies = [f"{game:<10} {'pre-fix':<10} {good}/{cases} replacement cases passed"
                   for game, good in wanted.items()]
        if wanted:
            tallies.append("replacement: pre-fix cases passed "
                           + ", ".join(f"{game} {good}/{cases}" for game, good in wanted.items()))
        printed = [line for line in lines if " pre-fix " in line and "replacement" in line]
        if sorted(printed) != sorted(tallies):
            problems.append(f"pre-fix totals {printed}, wanted {tallies}")
        reported = sorted(line for line in lines if line.startswith("missing log:"))
        if reported != sorted(f"missing log: {runs / label / 'run.log'}" for label in missing):
            problems.append(f"{len(reported)} logs reported missing, wanted {len(missing)}")
        other = [line for line in lines if line.startswith("FAIL:") and not line.startswith("FAIL: missing log: ")]
        if failure:
            start, text = failure
            if len(other) != 1 or not other[0].startswith(f"FAIL: {start}") or text not in other[0]:
                problems.append(f"wanted one failure '{start}...{text}', got {[line[:200] for line in other]}")
        elif other:
            problems.append(f"failures besides missing logs: {other[:3]}")
        passed += not problems
        totals = ", ".join(f"{game} {good}/{cases}" for game, good in wanted.items()) or "not judged"
        print(f"{'PASS' if not problems else 'FAIL'} {title:<52} exit {done.returncode}; pre-fix {totals}"
              + ("" if not problems else ": " + "; ".join(problems)))
    return passed, len(controls)


def replacement_main(args):
    sys.path.insert(0, str(HERE))
    sys.dont_write_bytecode = True
    import replacement

    stock = [f"stock-{game}_rev1-{name}" for game in GAMES for name in replacement.CASES]
    fixed = [f"fixed-{game}-{name}" for game in GAMES for name in replacement.CASES]
    absent = [label for label in stock + fixed if not (args.work / "runs" / label / "run.log").is_file()]
    if absent:
        sys.exit(f"{args.work / 'runs'} lacks {len(absent)} of 64 logs: {', '.join(absent[:4])}")
    edits = {name: len(replacement.mutations(replacement.Case(name))) for name in replacement.CASES}
    controls = {name: len(replacement.record_controls(replacement.Case(name))) for name in replacement.CASES}
    total, records = 2 * sum(edits.values()), 2 * sum(controls.values())
    sticky = 2 * sum(replacement.Case(name).sticky for name in replacement.CASES)

    def lost(removed):
        """(cases, retail negatives, edited logs, record controls) a replay cannot
        pass without them."""
        cases = negatives = rejected = spoiled = 0
        for game in GAMES:
            for name in replacement.CASES:
                no_stock = f"stock-{game}_rev1-{name}" in removed
                no_fixed = f"fixed-{game}-{name}" in removed
                cases += no_stock + (no_stock or no_fixed)
                negatives += no_stock and replacement.Case(name).sticky
                rejected += edits[name] * (no_stock or no_fixed)
                spoiled += controls[name] * (no_stock or no_fixed)
        return cases, negatives, rejected, spoiled

    # name: (logs removed, --replacement-only)
    scenarios = {"nothing missing": ([], True), "nothing missing, plain --replay": ([], False)}
    for game in GAMES:
        for name in ("bench-thief-ko-holder-foe", "bench-covet-ko-trace-own-plain"):
            for label in (f"stock-{game}_rev1-{name}", f"fixed-{game}-{name}"):
                scenarios[f"no {label}"] = ([label], True)
    scenarios["no retail logs"] = (stock, True)
    scenarios["no Definitive logs"] = (fixed, True)
    scenarios["whole archive"] = (stock + fixed, True)
    scenarios["whole archive, plain --replay"] = (stock + fixed, False)

    # name: (logs removed, --replacement-only, {log: edit}, FAIL lines that must
    # appear as (start, text), cases lost, retail negatives lost)
    scenarios = {name: (removed, only, {}, [], None, None) for name, (removed, only) in scenarios.items()}
    name = "bench-thief-ko-holder-foe"
    bad_value = replacement.value("field|entered|", 2, 1, "x")
    stale = replacement.draw("trainer", replacement.Case(name).h)
    for game in GAMES:
        for what, edit, reason in (
                ("malformed field|entered", bad_value, "malformed field|entered record"),
                ("clean then stale trainer", replacement.beside("sprites|trainer|", stale),
                 "2 sprites|trainer records"),
                ("done|0", replacement.value("done|", 1, 0, 0), "completion records ['done|0']"),
                ("logged error", replacement.append("error|edited in"), "the script stopped: edited in")):
            scenarios[f"{what}, fixed {game}"] = (
                [], True, {f"fixed-{game}-{name}": edit}, [(f"fixed-{game} {name}: ", reason)], 1, 0)
        # A bad retail log fails itself, the comparison with it and the negative.
        scenarios[f"malformed field|entered, stock {game}"] = (
            [], True, {f"stock-{game}_rev1-{name}": bad_value},
            [(f"stock-{game} {name}: ", "malformed field|entered record"),
             (f"fixed-{game} {name}: ", "stock control: malformed field|entered record"),
             (f"{game} {name}: retail judged as fixed", "malformed field|entered record")], 2, 1)

    before, failed = digest(args.work / "runs"), 0
    for name, (removed, only, spoil, failures, cases_lost, negatives_lost) in scenarios.items():
        cases, negatives, rejected, spoiled = lost(set(removed))
        for label in spoil:  # its case's edits are skipped, as for a missing log
            game, case = label.split("-")[1].split("_")[0], label[label.index("bench-"):]
            rejected, spoiled = rejected + edits[case], spoiled + controls[case]
        if spoil:
            cases, negatives = cases_lost, negatives_lost
        with tempfile.TemporaryDirectory(prefix="stickyhold-replay-") as folder:
            runs = Path(folder).resolve() / "runs"
            shutil.copy(args.work / replacement.NOTE, folder)
            for label in stock + fixed:
                (runs / label).mkdir(parents=True)
                shutil.copy(args.work / "runs" / label / "run.log", runs / label / "run.log")
            gone = [runs / label / "run.log" for label in removed]
            for path in gone:
                path.unlink()
            for label, edit in spoil.items():
                log = runs / label / "run.log"
                log.write_text(edit(log.read_text(errors="replace")) + "\n")
            command = [sys.executable, "-I", "-B", str(HERE / "run.py"), "--replay", "--work", folder]
            done = subprocess.run(command + (["--replacement-only"] if only else []),
                                  capture_output=True, text=True)
        lines = (done.stdout + done.stderr).splitlines()
        problems = []
        if done.returncode != (1 if gone or spoil else 0):
            problems.append(f"exit status {done.returncode}")
        if done.stderr:
            problems.append(f"stderr output: {done.stderr[-300:]}")
        summary = (f"replacement: cases passed {64 - cases}/64; retail judged as fixed {sticky - negatives}/{sticky} "
                   f"Sticky Hold cases fail; edited logs rejected {total - rejected}/{total}")
        for wanted in (summary, f"replacement: record controls rejected {records - spoiled}/{records}"):
            if wanted not in lines:
                problems.append(f"summary is not '{wanted}'")
        missing = sorted(line for line in lines if line.startswith("missing log:"))
        if missing != sorted(f"missing log: {path}" for path in gone):
            problems.append(f"{len(missing)} logs reported missing, wanted the {len(gone)} removed")
        other = [line for line in lines if line.startswith("FAIL:") and not line.startswith("FAIL: missing log: ")]
        for start, text in failures:
            named = [line for line in other if line.startswith(f"FAIL: {start}") and text in line]
            if not named:
                problems.append(f"no failure '{start}...{text}'")
            other = [line for line in other if line not in named]
        if other:
            problems.append(f"failures besides missing logs: {other[:3]}")
        failed += bool(problems)
        print(f"{'PASS' if not problems else 'FAIL'} {name:<52} exit {done.returncode}, {len(gone)} removed, "
              f"{len(spoil)} spoiled; {64 - cases}/64 cases, {total - rejected}/{total} edits, "
              f"{records - spoiled}/{records} record controls"
              + ("" if not problems else ": " + "; ".join(problems)))
    print(f"{len(scenarios) - failed}/{len(scenarios)} scenarios passed")
    passed, run = verdict_tests(args, replacement)
    print(f"{passed}/{run} verdict tests passed")
    held, made = prefix_controls(args, replacement)
    print(f"{held}/{made} pre-fix controls passed")
    changed = digest(args.work / "runs") != before
    if changed:
        print("FAIL an original log changed")
    print(f"original logs {'CHANGED' if changed else 'unchanged'}, sha256 {before[:16]}")
    sys.exit(1 if failed or changed or passed != run or held != made else 0)


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--work", type=Path, help="the archive to copy")
    parser.add_argument("--player-gain", action="store_true", help="the archive is a standalone player-side one")
    parser.add_argument("--show", action="store_true", help="print each replay's diagnostics")
    parser.add_argument("--replacement", action="store_true", help="the archive is one of bench-* cases")
    args = parser.parse_args()
    args.work = args.work or (WORK.with_name("stickyhold-player-gain") if args.player_gain else WORK)
    if args.player_gain:
        player_main(args)
    if args.replacement:
        replacement_main(args)
    # Link-branch logs are not replayed, so they do not count. The switch-in
    # group is replayed on its own and is left out of the copies.
    logs = sorted(log for log in (args.work / "runs").glob("*/run.log")
                  if not any(part in log.parent.name
                             for part in ("-link-", "-ko-trace-switch", "-ko-trace-replace", "-bench-")))
    every = (TWO_TURN_NOTE, FOE_NOTE, GAIN_NOTE, PLAYER_GAIN_NOTE, PAIR_NOTE)
    notes = [args.work / name for name in every if (args.work / name).is_file()]
    two_turn, foe, gain, player, pair = ((args.work / name) in notes for name in every)
    older = any("-pair-" not in log.parent.name for log in logs)
    kinds = [PLAYER_GAIN if player else GAIN if gain else FOE if foe else TWO_TURN if two_turn else OLDER] if older else []
    kinds += [PAIR] if pair else []
    count, total_cases, total_negatives, total_mutations = (
        (sum(column) for column in zip(*kinds)) if kinds else OLDER)
    if len(logs) != count:
        sys.exit(f"{args.work / 'runs'} holds {len(logs)} logs, wanted {count}")
    scenarios = dict(SCENARIOS if older else {"nothing missing": SCENARIOS["nothing missing"]},
                     **(TWO_TURN_SCENARIOS if two_turn else {}), **(FOE_SCENARIOS if foe else {}),
                     **(GAIN_SCENARIOS if gain else {}), **(PLAYER_GAIN_SCENARIOS if player else {}),
                     **(PAIR_SCENARIOS if pair else {}))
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
