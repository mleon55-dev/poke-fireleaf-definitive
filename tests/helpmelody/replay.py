#!/usr/bin/env python3
"""Judge the archived run logs again with run.py's expectations.

This only reads logs: nothing is built, mGBA is not started and nothing is
written. It replays the archived verdicts, then breaks readings in memory to
check that each mistake is caught with its own diagnostic.

  python -I tests/helpmelody/replay.py [--archive build/helpmelody-test]
"""
import argparse
import hashlib
import importlib.util
import sys
from pathlib import Path

sys.dont_write_bytecode = True  # leave no __pycache__ beside the tests
HERE = Path(__file__).resolve().parent
# Loaded by path: the roamer test that run.py imports from is also named "run".
_spec = importlib.util.spec_from_file_location("helpmelody_run", HERE / "run.py")
runner = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(runner)

GAMES = ("FireRed", "LeafGreen")
MATRIX = [name for name in runner.SCENARIOS if not name.endswith("-held")]
LONG_NOTE = [f"{scene}-{plan}" for scene in ("jigglypuff", "flute_field", "snorlax")
             for plan in ("none", "tail", "held")]
SPOT = [f"{scene}-once" for scene in ("jigglypuff", "flute_field", "snorlax")]
# title, build label, folder per game, scenarios that have a verdict
GROUPS = (
    ("Retail 1.1", "stock", ("stock", "leafgreen/stock"), MATRIX),
    ("Pre-fix Definitive", "prefix", ("prefix", "leafgreen/prefix"), MATRIX),
    ("Fixed Definitive", "fixed", ("fixed", "leafgreen/fixed"), MATRIX),
    ("Fixed long-note follow-up", "fixed", ("held-firered/fixed", "held-leafgreen/fixed"), LONG_NOTE),
    ("Retail 1.0 spot checks", "stock", ("rev-pokefirered/stock", "rev-pokeleafgreen/stock"), SPOT),
)
VERDICTS = 240
# mGBA cannot get these through setup, so they are not part of the total.
SWITCH = ("rev-pokefirered_switch/stock", "rev-pokeleafgreen_switch/stock")

# title, scenario, readings to change (None removes one) or the scenario whose
# readings stand in for it, expected diagnostics
CONTROLS = (
    ("once readings as long", "flute_field-long", "flute_field-once",
     ["help_frames=86 wanted at least 900"]),
    ("missing Help duration", "flute_field-long", {"help_frames": None},
     ["missing reading help_frames"]),
    ("malformed Help duration", "flute_field-long", {"help_frames": "9x6"},
     ["malformed reading help_frames='9x6'"]),
    ("Help one frame short", "flute_field-long", {"help_frames": "899"},
     ["help_frames=899 wanted at least 900"]),
    ("wrong clock reading", "jigglypuff-once", {"melody_max_clock": "300"},
     ["melody_max_clock=300, 386 without Help"]),
    ("missing clock reading", "jigglypuff-once", {"melody_max_clock": None},
     ["missing reading melody_max_clock"]),
    ("missing Help exit clock", "flute_field-once", {"melody_clock_at_exit": None},
     ["missing reading melody_clock_at_exit"]),
    ("malformed clock reading", "jigglypuff-once", {"melody_max_clock": "3x"},
     ["malformed reading melody_max_clock='3x'"]),
    ("clock advanced during Help", "flute_field-once", {"melody_clock_at_exit": "40"},
     ["melody clock at Help exit is 40, wanted 33 (33 at entry)"]),
    ("one entry where two are due", "jigglypuff-twice", {"help_entries": "1"},
     ["help_entries=1 wanted 2"]),
    ("Help in a no-Help control", "jigglypuff-none", {"help_entries": "1"},
     ["help_entries=1 wanted 0"]),
    ("menu sound on SE2", "jigglypuff-nav", {"blip_frames_se2": "10"},
     ["menu sound on SE2 for 10 frames"]),
    ("Snorlax without a battle", "snorlax-once", {"event": "released"},
     ["event=released wanted battle"]),
    ("item fanfare resumes", "other_fanfare-once",
     {"melody_audible_after_help": "40", "melody_resume_after_close": "1", "melody_max_clock": "182"},
     ["melody_audible_after_help=40 wanted 0", "melody_resume_after_close=1 wanted never"]),
)


def baseline(scenario):
    scene, _, intro = runner.SCENARIOS[scenario]
    return f"{scene}-nowarmup" if intro else f"{scene}-none"


def readings(folder, scenario):
    """The run and, for an event scene, the same ROM's run without Help."""
    result = runner.load(folder / scenario / "run.log")
    if runner.SCENARIOS[scenario][0] == "ordinary":
        return result, None
    return result, runner.load(folder / baseline(scenario) / "run.log")


def digests(archive):
    return {path: hashlib.sha256(path.read_bytes()).hexdigest() for path in sorted(archive.rglob("*.log"))}


def replay(archive):
    total, failed = 0, 0
    print(f"{'group':28}" + "".join(f"{game:>12}" for game in GAMES))
    for title, label, folders, scenarios in GROUPS:
        cells, notes = [], []
        for game, name in zip(GAMES, folders):
            passed = 0
            # Baselines without a verdict of their own must still hold up.
            extra = sorted({baseline(s) for s in scenarios if runner.SCENARIOS[s][0] != "ordinary"} - set(scenarios))
            for scenario in list(scenarios) + extra:
                problems = runner.judge(label, scenario, *readings(archive / name, scenario))
                if scenario in scenarios:
                    total += 1
                    passed += not problems
                if problems:
                    failed += 1
                    notes.append(f"  FAIL {game} {scenario}: {'; '.join(problems)}")
            cells.append(f"{passed}/{len(scenarios)}")
        print(f"{title:28}" + "".join(f"{cell:>12}" for cell in cells))
        for note in notes:
            print(note)
    print(f"{total} verdicts, {failed} failure(s)")
    if total != VERDICTS:
        print(f"FAIL: expected {VERDICTS} verdicts")
        failed += 1
    return failed


def switch_setup(archive):
    failed = 0
    print("\nSwitch setup failures, outside the total:")
    for name in SWITCH:
        for scenario in SPOT:
            result = runner.load(archive / name / scenario / "run.log")
            reason = result.get("failed")
            if not reason or reason in ("did not finish", "script never ran"):
                print(f"  UNEXPECTED {name}/{scenario}: {reason or 'finished'}")
                failed += 1
            else:
                print(f"  {name}/{scenario}: {reason.split('.lua:', 1)[-1]}")
    return failed


def negative_controls(archive):
    fixed = next(folders for title, _, folders, _ in GROUPS if title == "Fixed Definitive")
    failed = 0
    print("\nNegative controls on fixed Definitive (in memory):")
    for title, scenario, changes, expected in CONTROLS:
        for game, name in zip(GAMES, fixed):
            result, reference = readings(archive / name, scenario)
            if isinstance(changes, str):
                broken = readings(archive / name, changes)[0]
            else:
                broken = dict(result)
                for key, value in changes.items():
                    if value is None:
                        broken.pop(key, None)
                    else:
                        broken[key] = value
            before = runner.judge("fixed", scenario, result, reference)
            after = runner.judge("fixed", scenario, broken, reference)
            caught = not before and all(text in after for text in expected)
            failed += not caught
            print(f"  {'caught' if caught else 'NOT CAUGHT'}  {game} {scenario}, {title}: "
                  f"{'; '.join(after) or 'passed'}")
    return failed


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--archive", default=str(runner.REPO / "build" / "helpmelody-test"))
    archive = Path(parser.parse_args().archive).resolve()

    original = digests(archive)
    failed = replay(archive) + switch_setup(archive) + negative_controls(archive)
    changed = digests(archive) != original
    print(f"\n{len(original)} archived logs, {'CHANGED' if changed else 'unchanged'} by this replay")
    sys.exit("replay failed" if failed or changed else 0)


if __name__ == "__main__":
    main()
