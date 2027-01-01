#!/usr/bin/env python3
"""Offline selection controls for the Icefall Cave and Day Care follow-up suites.

A selection with no case/ROM pair left after role filtering must be rejected,
and a valid partial selection must list exactly its pairs. A repeated ROM must be
refused before anything is listed or judged. Needs no ROM, archived log or
emulator: the repeated-ROM controls judge a whiteout log built in a temporary
folder. The controls on badly formed logs run in each suite's --replay.
"""
import contextlib
import importlib.util
import io
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
SUITES = {"icefall": HERE / "followup.py", "daycarefence": HERE.parent / "daycarefence" / "followup.py"}
FIXTURES = ["fix-trapped", "fix-front", "fix-east", "fix-recap"]  # Day Care cases that run on retail only
REFUSED = "no applicable case/ROM pair"


def run(suite, mode, roms, cases, workdir=HERE / "no-such-folder"):
    """(exit code, stdout rows split into words, stderr) of one suite run from the command line."""
    done = subprocess.run([sys.executable, "-B", str(SUITES[suite]), mode, "--workdir", str(workdir),
                           "--roms", *roms, "--cases", *cases], capture_output=True, text=True)
    return done.returncode, [tuple(line.split()) for line in done.stdout.splitlines()], done.stderr


def load_icefall():
    sys.path.insert(0, str(HERE))
    spec = importlib.util.spec_from_file_location("icefall_followup", SUITES["icefall"])
    icefall = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(icefall)
    return icefall


def icefall_retail_only(rom):
    """Every Icefall case runs on both roles, so narrow one to get an empty selection."""
    icefall = load_icefall()
    cases = {"poison-whiteout": {**icefall.CASES["poison-whiteout"], "roles": ["retail"]}}
    errors = io.StringIO()
    with contextlib.redirect_stderr(errors):
        try:
            icefall.main("control", "ice", cases, argv=["--list", "--workdir", ".", "--roms", rom])
        except SystemExit as stop:
            return stop.code, errors.getvalue()
    return 0, errors.getvalue()


def whiteout_log():
    """A whiteout log that passes, built from what the case requires."""
    rows = ["started=1", "T|op001|newgame|frame=0"]
    for kind, name, fields in load_icefall().CASES["poison-whiteout"]["phases"][0].expected():
        rows.append("|".join([kind, name, *(f"{key}={value}" for key, value in fields.items())]))
    return "\n".join(rows + ["completed=1", "done=1"]) + "\n"


def repeated_roms(check):
    """A repeated ROM must not turn one whiteout log into two verdicts."""
    case = "poison-whiteout"
    for game in ("firered", "leafgreen"):
        retail, definitive = f"poke{game}_rev1", f"pokefireleafdefinitive_{game}"
        with tempfile.TemporaryDirectory() as folder:
            log = Path(folder) / f"{retail}-{case}" / "first" / "run.log"
            log.parent.mkdir(parents=True)
            log.write_text(whiteout_log())
            code, rows, _ = run("icefall", "--replay", [retail], [case], folder)
            check(f"{game} one request judges the whiteout log once and passes",
                  code == 0 and [row[:3] for row in rows if row[:1] == (case,)] == [(case, retail, "PASS")])
            requests = [
                ("icefall", "--replay", [retail, retail], [case]),
                ("icefall", "--replay", [retail, definitive, retail], [case]),
                ("icefall", "--list", [retail, retail], [case]),
                ("daycarefence", "--list", [retail, retail], ["fix-front"]),
            ]
            for suite, mode, roms, cases in requests:
                code, rows, errors = run(suite, mode, roms, cases, folder)
                check(f"{game} {suite} {mode} of {len(roms)} ROMs with {retail} repeated is refused",
                      code == 2 and f"repeated ROM request: {retail}\n" in errors and not rows)


def main():
    failed = total = 0

    def check(label, ok):
        nonlocal failed, total
        total += 1
        failed += not ok
        print(f"control {label}: {'ok' if ok else 'WRONG'}")

    for game in ("firered", "leafgreen"):
        retail, definitive = f"poke{game}_rev1", f"pokefireleafdefinitive_{game}"
        for mode in ("--list", "--replay"):
            code, _, errors = run("daycarefence", mode, [definitive], FIXTURES)
            check(f"{game} daycarefence {mode} of fixtures on Definitive is refused", code == 2 and REFUSED in errors)
        code, errors = icefall_retail_only(definitive)
        check(f"{game} icefall retail-only case on Definitive is refused", code == 2 and REFUSED in errors)

        partial = [
            ("daycarefence", [retail, definitive], ["fix-front"], [("fix-front", retail)]),
            ("daycarefence", [retail, definitive], FIXTURES, [(case, retail) for case in FIXTURES]),
            ("daycarefence", [definitive], ["fix-front", "fly"], [("fly", definitive)]),
            ("icefall", [retail, definitive], ["poison-whiteout"],
             [("poison-whiteout", retail), ("poison-whiteout", definitive)]),
        ]
        for suite, roms, cases, pairs in partial:
            code, listed, _ = run(suite, "--list", roms, cases)
            check(f"{game} {suite} {' '.join(cases)} on {len(roms)} ROM(s) lists {len(pairs)} pair(s)",
                  code == 0 and sorted(listed) == sorted(pairs))

    print(f"selection controls: {total - failed}/{total} as required")
    selection_failed, selection_total = failed, total
    repeated_roms(check)
    added, wrong = total - selection_total, failed - selection_failed
    print(f"repeated-ROM controls: {added - wrong}/{added} as required")
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
