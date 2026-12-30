#!/usr/bin/env python3
"""Move details: what the screens show against what the battle code does.

Build stock and both Definitive versions first. To prove the test catches the
bugs, keep a build from before the fix in build/prefix/ (.gba and .elf). Each
ROM starts a new game with no save file, so no existing save is read or
written. See move_details_test.lua.

Screens: the summary's move details (Vital Throw, Spit Up, Tackle, Swift) and
the move relearner (Machamp and Gulpin). Every ROM is judged against the same
correct values, so stock and pre-fix must fail exactly the two wrong fields.

Battle: the rules behind those values, in a wild battle. At accuracy -6 against
evasion +6, Vital Throw must hit every time and Pound must miss sometimes. Spit
Up must fail with no Stockpile and deal damage in proportion 1:2:3.

--mgba must point into a private portable mGBA 0.11 folder: its qt.ini is
overwritten for the run.
"""
import argparse
import shutil
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
sys.path.insert(0, str(HERE.parent / "roamer"))
from run import autorun_entry, build_stub, tool  # noqa: E402

SYMBOLS = """gMain CB2_Overworld CB2_ReturnToField BattleMainCB2 gPlayerParty gBattleMons gBattlerControllerFuncs
gMoveSelectionCursor gSpecialVar_0x8004 ZeroPlayerPartyMons ScriptGiveMon SetMonMoveSlot
CreateScriptedWildMon StartScriptedWildBattle ShowPokemonSummaryScreen CB2_MoveRelearner_Init
AddTextPrinterParameterized3 AddTextPrinterParameterized4""".split()

# Correct (power, accuracy) for each move checked, on each screen.
CORRECT = {
    "summary": {"VitalThrow": ("70", "---"), "SpitUp": ("---", "100"),
                "Tackle": ("35", "95"), "Swift": ("60", "---")},
    # Submission and Sludge are ordinary moves; the others have no fixed number.
    "relearner": {"VitalThrow": ("70", "---"), "SpitUp": ("---", "100"), "Submission": ("80", "80"),
                  "SeismicToss": ("---", "100"), "Sludge": ("65", "100"), "Amnesia": ("---", "---")},
}
BUGS = {(screen, move) for screen in CORRECT for move in ("VitalThrow", "SpitUp")}


def symbols(args, rom):
    text = subprocess.run([tool(args, "nm"), str(rom.with_suffix(".elf"))], check=True,
                          capture_output=True, text=True).stdout
    found = {}
    for parts in (line.split() for line in text.splitlines()):
        if len(parts) == 3:
            found.setdefault(parts[2], []).append(int(parts[0], 16))
    missing = set(SYMBOLS + ["HandleInputChooseAction", "HandleInputChooseMove"]) - set(found)
    if missing:
        sys.exit(f"{rom}.elf is missing symbols: {sorted(missing)}")
    table = {name: found[name][0] for name in SYMBOLS}
    # Several controllers define the input handlers; the player's come first in memory.
    for name in ("HandleInputChooseAction", "HandleInputChooseMove"):
        table[name] = min(found[name])
    names = {address: name.removeprefix("gMoveDescription_")
             for name, addresses in found.items() if name.startswith("gMoveDescription_")
             for address in addresses}
    return table, names


def run(args, work, label, rom, stub, table):
    folder = work / f"run-{label}"
    shutil.rmtree(folder, ignore_errors=True)
    folder.mkdir(parents=True)
    path = Path(shutil.copy(rom, folder))
    log, script = folder / "run.log", folder / "autorun.lua"
    cfg = (f"local CFG = {{log=[[{log}]], dir=[[{folder.as_posix()}]], stub={{{','.join(map(str, stub))}}}, "
           f"sym={{{','.join(f'[\"{k}\"]={v}' for k, v in table.items())}}}}}\n")
    script.write_text(cfg + (HERE / "move_details_test.lua").read_text())
    (Path(args.mgba).parent / "qt.ini").write_text(autorun_entry(script))
    command = [args.mgba]
    for option in ("videoSync=0", "audioSync=0", "mute=1", "fpsTarget=600"):
        command += ["-C", option]
    process = subprocess.Popen(command + [str(path)])

    def lines():
        return log.read_text(errors="replace").splitlines() if log.exists() else []
    try:
        deadline = time.time() + args.timeout
        while time.time() < deadline and process.poll() is None and "done" not in lines():
            time.sleep(0.5)
    finally:
        if process.poll() is None:
            process.kill()  # only the mGBA process started here
            process.wait()
    return [line.split("|") for line in lines()], log


def judge(label, records, names):
    """Print each case; return the set of failed (screen, move) or battle keys."""
    shown, hits, spitup, failed = {}, {}, {}, set()
    for kind, *fields in records:
        if kind == "shown":
            screen, address, power, accuracy = fields
            shown[screen, names.get(int(address), address)] = (power, accuracy)
        elif kind == "hits":
            hits[fields[0]] = (int(fields[1]), int(fields[2]))
        elif kind == "spitup":
            spitup[int(fields[0])] = int(fields[1])
        elif kind == "error":
            failed.add(("script", "|".join(fields)))
            print(f"{label:<10} script error: {'|'.join(fields)}")
    if ["finished"] not in records:
        failed.add(("script", "did not finish"))

    def check(key, ok, detail):
        if not ok:
            failed.add(key)
        print(f"{label:<10} {key[0]:<9} {key[1]:<11} {detail:<44} {'PASS' if ok else 'FAIL'}", flush=True)

    for screen, cases in CORRECT.items():
        for move, (power, accuracy) in cases.items():
            got = shown.get((screen, move))
            detail = f"power={got[0]} accuracy={got[1]}" if got else "not shown"
            if got != (power, accuracy):
                detail += f" (wanted {power}/{accuracy})"
            check((screen, move), got == (power, accuracy), detail)
    vital, pound = hits.get("vitalthrow", (None, 0)), hits.get("pound", (None, 0))
    check(("battle", "VitalThrow"), vital[0] == vital[1] and vital[1] > 0, f"hit {vital[0]}/{vital[1]} at -6/+6")
    check(("battle", "Pound"), pound[0] is not None and 0 < pound[0] < pound[1],
          f"hit {pound[0]}/{pound[1]} at -6/+6")
    damage = [spitup.get(n) for n in range(4)]
    ok = damage[0] == 0 and bool(damage[1]) and damage[2] == 2 * damage[1] and damage[3] == 3 * damage[1]
    check(("battle", "SpitUp"), ok, f"damage at 0/1/2/3 Stockpile: {damage}")
    return failed


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--mgba", default=str(REPO / "build" / "mgba" / "mGBA.exe"))
    parser.add_argument("--msys", default=r"C:\msys64")
    parser.add_argument("--workdir", default=str(REPO / "build" / "movedetails-test"),
                        help="must be outside %%TEMP%%, or mGBA stops on a warning dialog")
    parser.add_argument("--timeout", type=int, default=600, help="seconds per mGBA run")
    args = parser.parse_args()

    work = Path(args.workdir)
    work.mkdir(parents=True, exist_ok=True)
    roms = {}
    for version in ("firered", "leafgreen"):
        short = version[:2]
        roms[f"{short}-stock"] = (REPO / f"poke{version}_rev1.gba", "before")
        roms[f"{short}-prefix"] = (REPO / "build" / "prefix" / f"pokefireleafdefinitive_{version}.gba", "before")
        roms[f"{short}-fixed"] = (REPO / f"pokefireleafdefinitive_{version}.gba", "fixed")
    stub = build_stub(args, work)
    wrong = []
    for label, (rom, kind) in roms.items():
        table, names = symbols(args, rom)
        records, log = run(args, work, label, rom, stub, table)
        failed = judge(label, records, names)
        wanted = BUGS if kind == "before" else set()
        if failed != wanted:
            wrong.append(f"{label}: failed {sorted(failed)}, wanted {sorted(wanted)} (see {log})")
        print(f"{label}: {len(failed)} failure(s), {len(wanted)} expected")
    print("\n".join(wrong) if wrong else "OK: both bugs fail before the fix, and everything passes after it")
    sys.exit(bool(wrong))


if __name__ == "__main__":
    main()
