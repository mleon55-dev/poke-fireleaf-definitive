#!/usr/bin/env python3
"""Icefall Cave cracked ice test: stock FireRed 1.1 (control) and EarthBrown.

Build both first (make compare_firered_rev1; make fireleafdefinitive). Each scenario
starts a new game with no save file in its own folder, warps to Icefall Cave 1F
and drives the ice with held buttons. Wild encounters are started by the game's
own check, with only its Random() rolls chosen (see icefall_test.lua). The
save-reload scenarios continue their own saves in a second mGBA process.

A scenario passes when the ice, flags, player position and map are what an
uninterrupted crossing gives, and the player can still move and fall.

To run an older EarthBrown build, keep its .gba, .elf and .map in a folder and
pass its path without extension, e.g. --roms build/icefall-test/prefix/pokefireleafdefinitive_firered

mGBA's autorun entry lives in qt.ini next to the executable. To run while
another mGBA test is running, point --mgba at a private portable copy.
"""
import argparse
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
sys.path.insert(0, str(HERE.parent / "roamer"))
from run import autorun_entry, build_stub, read_log, tool  # noqa: E402

SYMBOLS = """CB2_Overworld BattleMainCB2 gMain gTasks gSaveBlock1Ptr gObjectEvents gPlayerAvatar VMap
sLockFieldControls gPaletteFade gRngValue gBattlerControllerFuncs gBattleOutcome Random
DoStandardWildBattle StartRoamerBattle HandleInputChooseAction Task_RunPerStepCallback
Task_StartMenuHandleInput ZeroPlayerPartyMons ScriptGiveMon ScriptSetMonMoveSlot FlagSet VarSet
AddBagItem SetWarpDestination DoWarp
sWildEncounterData DoWildEncounterRateDiceRoll""".split()

SCENARIOS = """control walk-encounter run-encounter bike-encounter win-encounter held-through-battle
after-ice-encounter before-ice-encounter turn-encounter break-armed-walk break-armed-run
break-armed-bike break-held-bike two-walk two-run two-bike menu-after-step repel-wore-off
exit-reentry save-reload save-reload-off""".split()


def code_range(rom, obj):
    """Address range of an object file's code, from the link map."""
    text = (REPO / f"{rom}.map").read_text()
    match = re.search(rf"^ \.text +0x([0-9a-f]+) +0x([0-9a-f]+) src/{obj}\.o$", text, re.M)
    if not match:
        sys.exit(f"{rom}.map has no .text for {obj}.o")
    start = int(match[1], 16)
    return start, start + int(match[2], 16)


def symbols(args, rom):
    text = subprocess.run([tool(args, "nm"), str(REPO / f"{rom}.elf")], check=True,
                          capture_output=True, text=True).stdout
    start, end = code_range(rom, "battle_controller_player")
    found = {}
    for parts in (line.split() for line in text.splitlines()):
        if len(parts) != 3 or parts[2] not in SYMBOLS:
            continue
        address, name = int(parts[0], 16), parts[2]
        # Each battle controller has its own static of this name; take the player's.
        if name == "HandleInputChooseAction" and not start <= address < end:
            continue
        if name in found:
            sys.exit(f"{rom}.elf has two symbols named {name}")
        found[name] = address
    missing = set(SYMBOLS) - set(found)
    if missing:
        sys.exit(f"{rom}.elf is missing symbols: {sorted(missing)}")
    return found


def emulate(args, folder, rom_path, script, log, config):
    script.write_text(config + (HERE / "icefall_test.lua").read_text())
    settings = Path(args.mgba).parent / "qt.ini"
    saved = settings.read_bytes() if settings.exists() else None
    try:
        settings.write_text(autorun_entry(script))
        command = [args.mgba]
        for option in ("videoSync=0", "audioSync=0", "mute=1", "fpsTarget=600"):
            command += ["-C", option]
        process = subprocess.Popen(command + [str(rom_path)])
        try:
            deadline = time.time() + args.timeout
            while time.time() < deadline and process.poll() is None and "done" not in read_log(log):
                time.sleep(0.5)
            time.sleep(1)  # let the save file reach disk
        finally:
            if process.poll() is None:
                process.kill()  # only the mGBA process started here
                process.wait()
    finally:
        if saved is None:
            settings.unlink(missing_ok=True)
        else:
            settings.write_bytes(saved)
    result = read_log(log)
    if "error" in result or "completed" not in result:
        reason = result.get("error") or ("script ran but did not finish" if result else "script never ran")
        return result, f"{reason} (see {log})"
    return result, None


def run(args, work, rom, scenario, stub):
    folder = work / f"{rom.replace('/', '_').replace(chr(92), '_')}-{scenario}"
    shutil.rmtree(folder, ignore_errors=True)
    folder.mkdir()
    path = Path(shutil.copy(REPO / f"{rom}.gba", folder))
    table = ",".join(f"{k}={v}" for k, v in symbols(args, rom).items())
    wild_start, wild_end = code_range(rom, "wild_encounter")
    results = {}
    for phase in ("first", "reload") if scenario.startswith("save-reload") else ("first",):
        log = folder / f"{phase}.log"
        config = (f"local CFG = {{scenario='{scenario}', phase='{phase}', log=[[{log}]], "
                  f"dir=[[{folder.as_posix()}]], wild_start={wild_start}, wild_end={wild_end}, "
                  f"stub={{{','.join(map(str, stub))}}}, sym={{{table}}}}}\n")
        result, problem = emulate(args, folder, path, work / "autorun.lua", log, config)
        if problem:
            return f"{phase}: {problem}", results
        results.update({f"{phase}.{k}": v for k, v in result.items()})
    return None, results


def summary(results):
    parts = []
    for key, value in results.items():
        name = key.split(".", 1)[1]
        if name.startswith("battle") and name != "battles" or name in ("returned", "reloaded", "fallen"):
            parts.append(f"{key}[{value}]")
    return " ".join(parts)


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--mgba", default=r"C:\mGBA-0.11.0\mGBA.exe")
    parser.add_argument("--msys", default=r"C:\msys64")
    parser.add_argument("--workdir", default=str(REPO / "build" / "icefall-test"),
                        help="must be outside %%TEMP%%, or mGBA stops on a warning dialog")
    parser.add_argument("--roms", nargs="+", default=["pokefirered_rev1", "pokefireleafdefinitive_firered"])
    parser.add_argument("--scenarios", nargs="+", default=SCENARIOS, choices=SCENARIOS)
    parser.add_argument("--timeout", type=int, default=300, help="seconds per mGBA run")
    parser.add_argument("--verbose", action="store_true", help="print the state at each battle and check")
    args = parser.parse_args()
    args.mgba = str(Path(args.mgba).resolve())

    work = Path(args.workdir).resolve()
    work.mkdir(parents=True, exist_ok=True)
    stub = build_stub(args, work)
    failed = 0
    for rom in args.roms:
        for scenario in args.scenarios:
            problem, results = run(args, work, rom, scenario, stub)
            failed += bool(problem)
            detail = f"  {summary(results)}" if args.verbose else ""
            print(f"{rom}  {scenario}  {'FAIL: ' + problem if problem else 'PASS'}{detail}", flush=True)
    sys.exit(f"{failed} case(s) failed" if failed else 0)


if __name__ == "__main__":
    main()
