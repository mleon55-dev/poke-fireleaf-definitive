#!/usr/bin/env python3
"""Replay archived run.py logs and screenshots through the current verdict.

Reads only: no build, no mGBA, nothing written. Also judges the pre-fix logs as
if they were fixed, and damaged copies of a fixed log, which must all fail.

    replay.py [runs folder]
"""
import copy
import importlib.util
import sys
from pathlib import Path

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location("softboiled_run", HERE / "run.py")
test = importlib.util.module_from_spec(spec)
spec.loader.exec_module(test)

GAMES = ("firered", "leafgreen")
TRIGGERS = [name for name, (_, triggers) in test.CASES.items() if triggers]
# build: (label, ROM name, scenarios)
BUILDS = {
    "Retail 1.1": ("stock", "poke{}_rev1", list(test.CASES)),
    "Pre-fix Definitive": ("prefix", "pokefireleafdefinitive_{}", list(test.CASES)),
    "Fixed Definitive": ("fixed", "pokefireleafdefinitive_{}", list(test.CASES)),
    "Retail 1.0": ("stock", "poke{}", ["plain", "brick-break"]),
    "Switch release": ("stock", "poke{}_switch", ["plain", "brick-break"]),
}


def load(runs, label, rom, scenario):
    folder = runs / f"{label}-{rom}-{scenario}"
    seen = test.parse(folder / "run.log")
    if "error" in seen or "done" not in seen:
        raise SystemExit(f"missing or unfinished archive: {folder}")
    return {"label": label, "folder": folder, "seen": seen}


def replay(runs):
    passed = total = 0
    for build, (label, pattern, scenarios) in BUILDS.items():
        for game in GAMES:
            good = 0
            for scenario in scenarios:
                result = load(runs, label, pattern.format(game), scenario)
                problems, detail = test.judge(label, scenario, result["seen"])
                if label == "fixed":
                    for other in ("Retail 1.1", "Pre-fix Definitive"):
                        control = load(runs, BUILDS[other][0], BUILDS[other][1].format(game), scenario)
                        more, note = test.compare(scenario, result, control)
                        problems += more
                        detail += f" [{note}]" if note else ""
                good += not problems
                verdict = "FAIL: " + "; ".join(problems) if problems else "PASS"
                print(f"{game:<9} {label:<6} {scenario:<16} {detail}  {verdict}")
            print(f"== {build}, {game}: {good}/{len(scenarios)}")
            passed, total = passed + good, total + len(scenarios)
    print(f"== replay: {passed}/{total} passed")
    return passed == total == 68


def prefix_as_fixed(runs):
    ok = True
    for game in GAMES:
        failed = []
        for scenario in test.CASES:
            seen = load(runs, "prefix", f"pokefireleafdefinitive_{game}", scenario)["seen"]
            problems, _ = test.judge("fixed", scenario, seen)
            if problems:
                failed.append(scenario)
                print(f"{game:<9} prefix as fixed  {scenario:<16} {'; '.join(problems)}")
                ok &= len(problems) == 1 and "see-through egg frames" in problems[0]
        print(f"== prefix as fixed, {game}: {len(failed)}/{len(TRIGGERS)} trigger cases fail")
        ok &= failed == TRIGGERS
    return ok


def fading(record):
    return any(egg.split(":")[0] == str(test.FADE_STEP) for egg in record[5].split(","))


def remove_fade(seen):
    seen["f"] = [r for r in seen["f"] if not fading(r)]


def remove_middle(seen):
    at = [i for i, r in enumerate(seen["f"]) if fading(r)]
    del seen["f"][at[len(at) // 2]]


def zero_blend(seen):
    for record in seen["f"]:
        if fading(record):
            record[2] = record[3] = "0"


def negative_controls(runs):
    ok = True
    for game in GAMES:
        original = load(runs, "fixed", f"pokefireleafdefinitive_{game}", "brick-break")["seen"]
        for mutate in (remove_fade, remove_middle, zero_blend):
            seen = copy.deepcopy(original)
            mutate(seen)
            problems, detail = test.judge("fixed", "brick-break", seen)
            print(f"{game:<9} {mutate.__name__:<14} {detail}  FAIL: {'; '.join(problems)}")
            ok &= len(problems) == 1 and problems[0].startswith("shell fade")
        ok &= not test.judge("fixed", "brick-break", original)[0]
    print(f"== negative controls {'each fail only the fade check' if ok else 'WRONG'}")
    return ok


def main():
    runs = Path(sys.argv[1]) if len(sys.argv) > 1 else test.REPO / "build" / "softboiled-test" / "runs"
    results = [replay(runs), prefix_as_fixed(runs), negative_controls(runs)]
    sys.exit(0 if all(results) else 1)


if __name__ == "__main__":
    main()
