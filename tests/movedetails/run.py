#!/usr/bin/env python3
"""Move details: what the screens show against what the battle code does.

Build stock and both Definitive versions first. To prove the test catches the
bugs, keep a build from before the fix in build/prefix/ (.gba and .elf). Each
ROM starts a new game with no save file, so no existing save is read or
written. See move_details_test.lua.

Screens: the summary's move details, the move relearner and the TM Case, all
driven by button presses and judged on the text handed to the text printer.
LISTED moves have no accuracy check in their battle scripts; CONTROLS keep other
displays honest. Each must be observed exactly once on each screen that can show
it, under its own move ID and description. Only two LISTED moves are TMs.

Fixtures: the summary gets four moves at a time written into a party Pokemon.
The relearner lists real level-up learnsets, except that Skill Swap is in none,
so one learnset entry is overwritten in the emulator's copy of the ROM. The TM
Case shows TMs added to the bag.

Every ROM is judged against the fixed values. Stock must fail all LISTED rows,
plus Vital Throw and Spit Up where shown; pre-fix must fail the LISTED rows
only; each failure must be the old number, never a missing row.

Battle: the rules behind Vital Throw and Spit Up, in a wild battle. At accuracy
-6 against evasion +6, Vital Throw must hit every time and Pound must miss
sometimes. Spit Up must fail with no Stockpile and deal damage in proportion
1:2:3.

A log passes only with one "finished" marker followed by one "done" marker, no
"error" record and no repeated battle record. replay.py applies the same verdict
to the logs of an earlier run.

--mgba must point into a private portable mGBA 0.11 folder: its qt.ini is
overwritten for the run.
"""
import argparse
import csv
import hashlib
import re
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
AddTextPrinterParameterized3 AddTextPrinterParameterized4 sMonSummaryScreen sMoveSelectionCursorPos
sMoveRelearner gMoveDescriptionPointers gLevelUpLearnsets InitTMCase AddBagItem sTMCaseStaticResources
gBagPockets sTMHMMoves gItems""".split()

# Moves whose accuracy field must read "---"; none has a fixed power either.
LISTED = """ASSIST BLOCK CAMOUFLAGE CHARGE CONVERSION_2 FOLLOW_ME GRUDGE HELPING_HAND IMPRISON INGRAIN
MAGIC_COAT MEAN_LOOK MEMENTO MIMIC MUD_SPORT NIGHTMARE PAIN_SPLIT RECYCLE REFRESH ROLE_PLAY
SKILL_SWAP SLACK_OFF SNATCH SOFT_BOILED SPIDER_WEB TAIL_GLOW WATER_SPORT WISH YAWN""".split()
# Correct (power, accuracy) for moves that must not change with this patch.
CONTROLS = {"VITAL_THROW": ("70", "---"), "SPIT_UP": ("---", "100"), "SWIFT": ("60", "---"),
            "POUND": ("40", "100"), "TACKLE": ("35", "95"), "SUBMISSION": ("80", "80"),
            "SEISMIC_TOSS": ("---", "100"), "SLUDGE": ("65", "100"), "GROWL": ("---", "100"),
            "LEER": ("---", "100"), "AMNESIA": ("---", "---")}
CORRECT = {**{move: ("---", "---") for move in LISTED}, **CONTROLS}
# The TM Case can only show TMs: (TM number, correct power and accuracy).
TMS = {"SKILL_SWAP": (48, ("---", "---")), "SNATCH": (49, ("---", "---")),
       "EARTHQUAKE": (26, ("100", "100")), "BLIZZARD": (14, ("120", "70")),
       "AERIAL_ACE": (40, ("60", "---")), "TORMENT": (41, ("---", "100")),
       "CALM_MIND": (4, ("---", "---"))}
SCREENS = {"summary": CORRECT, "relearner": CORRECT,
           "tmcase": {move: wanted for move, (_, wanted) in TMS.items()}}
# What a ROM without the fix shows for the rows it gets wrong.
OLD = {move: ("---", "100") for move in LISTED}
OLD_STOCK = {**OLD, "VITAL_THROW": ("70", "100"), "SPIT_UP": ("100", "100")}
ITEM_TM01 = 289
# Which rows each kind of build gets wrong; the key ends the ROM's label.
OLD_ROWS = {"stock": OLD_STOCK, "prefix": OLD, "fixed": {}}

# The summary takes these four at a time.
SUMMARY = list(CORRECT)
# (species, moves to judge on that species' relearner list)
RELEARNER = [
    ("LATIAS", "HELPING_HAND REFRESH WATER_SPORT WISH"),
    ("MACHOP", "SEISMIC_TOSS SUBMISSION VITAL_THROW LEER"),
    ("VOLTORB", "CHARGE SWIFT TACKLE"),
    ("MISDREAVUS", "GRUDGE MEAN_LOOK PAIN_SPLIT GROWL"),
    ("GULPIN", "POUND SPIT_UP YAWN SLUDGE AMNESIA"),
    ("MR_MIME", "RECYCLE ROLE_PLAY"),
    ("SUDOWOODO", "BLOCK MIMIC"),
    ("CLEFAIRY", "FOLLOW_ME"),
    ("VULPIX", "IMPRISON"),
    ("GEODUDE", "MUD_SPORT"),
    ("GRIMER", "MEMENTO"),
    ("GASTLY", "NIGHTMARE"),
    ("CHANSEY", "SOFT_BOILED"),
    ("TANGELA", "INGRAIN"),
    ("STARYU", "CAMOUFLAGE"),
    ("PORYGON", "CONVERSION_2"),
    ("SPINARAK", "SPIDER_WEB"),
    ("SKITTY", "ASSIST"),
    ("SPOINK", "MAGIC_COAT"),
    ("SLAKOTH", "SLACK_OFF"),
    ("SHUPPET", "SNATCH SKILL_SWAP"),
    ("VOLBEAT", "TAIL_GLOW"),
]
# (species, move) written into that learnset, as no species learns it by level.
PATCHED = ("SHUPPET", "SKILL_SWAP")


def constants(header, prefix):
    text = (REPO / "include" / "constants" / header).read_text()
    return {name: int(value) for name, value in re.findall(rf"#define {prefix}_(\w+)\s+(\d+)\s", text)}


MOVE_IDS = constants("moves.h", "MOVE")
SPECIES_IDS = constants("species.h", "SPECIES")


def fixtures():
    """The CFG tables that tell the Lua script which screens to open."""
    pages = [SUMMARY[i:i + 4] for i in range(0, len(SUMMARY), 4)]
    summary = ",".join("{" + ",".join(str(MOVE_IDS[m]) for m in page) + "}" for page in pages)
    relearner = ",".join(
        f"{{{SPECIES_IDS[species]},{MOVE_IDS[PATCHED[1]] if species == PATCHED[0] else 'nil'}}}"
        for species, _ in RELEARNER)
    tms = ",".join(str(ITEM_TM01 + number - 1) for number, _ in TMS.values())
    return f"summary={{{summary}}}, relearner={{{relearner}}}, tms={{{tms}}}"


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
    return table


def run(args, work, label, rom, stub, table):
    folder = work / f"run-{label}"
    shutil.rmtree(folder, ignore_errors=True)
    folder.mkdir(parents=True)
    path = Path(shutil.copy(rom, folder))
    log, script = folder / "run.log", folder / "autorun.lua"
    cfg = (f"local CFG = {{log=[[{log}]], dir=[[{folder.as_posix()}]], stub={{{','.join(map(str, stub))}}}, "
           f"sym={{{','.join(f'[\"{k}\"]={v}' for k, v in table.items())}}}, {fixtures()}}}\n")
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


def observations(records):
    """(screen, move) -> list of (power, accuracy) seen where the fixtures put it, plus problems."""
    seen, problems, slots = {}, [], {}
    ids = {value: name for name, value in MOVE_IDS.items()}
    for page in range(1, (len(SUMMARY) + 3) // 4 + 1):
        for row, move in enumerate(SUMMARY[4 * page - 4:4 * page], 1):
            slots["summary", page, row] = move
    wanted = {visit: set(moves.split()) for visit, (_, moves) in enumerate(RELEARNER, 1)}
    positions = set()
    for kind, *fields in records:
        if kind == "missing":
            problems.append(f"{fields[0]} visit {fields[1]} row {fields[2]}: a field was not printed")
        if kind != "row":
            continue
        screen, visit, row, move_id, printed, listed, power, accuracy = fields
        visit, row, move = int(visit), int(row), ids.get(int(move_id), move_id)
        where = f"{screen} visit {visit} row {row}"
        if (screen, visit, row) in positions:
            problems.append(f"{where}: logged twice")
        positions.add((screen, visit, row))
        if printed != listed:
            problems.append(f"{where}: mislabeled, {move} selected but another description printed")
            continue
        if screen == "summary":
            if slots.get((screen, visit, row)) != move:
                problems.append(f"{where}: mislabeled, {move} where {slots.get((screen, visit, row))} belongs")
                continue
        elif screen == "tmcase":
            if not 1 <= row <= len(TMS):
                problems.append(f"{where}: {move} is outside TM rows 1..{len(TMS)}")
                continue
            if move not in TMS or visit != 1:
                problems.append(f"{where}: mislabeled, {move} is not a TM the test added")
                continue
        elif move not in wanted.get(visit, ()):
            continue  # another move in that species' learnset
        seen.setdefault((screen, move), []).append((power, accuracy))
    return seen, problems


def marker_problems(records):
    """The script logs "finished" after its last step, then "done" once."""
    markers = [(line, record) for line, record in enumerate(records, 1) if record[0] in ("finished", "done")]
    if [record for _, record in markers] == [["finished"], ["done"]]:
        return []
    found = ", ".join(f"{'|'.join(record)} on line {line}" for line, record in markers) or "neither"
    return [f"completion markers must be one finished then one done; found {found}"]


def judge(label, records, rows):
    """Judge one ROM against the fixed values. Returns {(screen, move): observed} failures."""
    seen, problems = observations(records)
    failed, hits, spitup = {}, {}, {}
    for problem in problems:
        failed["row", problem] = None
        print(f"{label:<10} {problem}")
    for line, (kind, *fields) in enumerate(records, 1):
        record = "|".join((kind, *fields))
        if kind == "hits":
            if fields[0] in hits:
                failed["record", f"line {line}: second hits record for {fields[0]}: {record}"] = None
            hits[fields[0]] = (int(fields[1]), int(fields[2]))
        elif kind == "spitup":
            count = int(fields[0])
            if count in spitup:
                failed["record", f"line {line}: second spitup record for Stockpile {count}: {record}"] = None
            spitup[count] = int(fields[1])
        elif kind == "error":
            failed["script", f"line {line}: {record}"] = None
    for problem in marker_problems(records):
        failed["marker", problem] = None
    for kind, detail in failed:
        if kind != "row":  # rows were printed above
            print(f"{label:<10} {kind}: {detail}")
    patched = [fields for kind, *fields in records if kind == "patched"]
    if patched != [[str(SPECIES_IDS[PATCHED[0]]), str(MOVE_IDS[PATCHED[1]])]]:
        failed["script", "learnset patch"] = None
        print(f"{label:<10} learnset patch not logged once: {patched}")

    for screen, correct in SCREENS.items():
        counts = dict.fromkeys(("observed", "pass", "fail"), 0)
        listed = [move for move in correct if move in LISTED]
        for move, wanted in correct.items():
            got = seen.get((screen, move), [])
            ok = got == [wanted]
            observed = got[0] if len(got) == 1 else None
            if not ok:
                failed[screen, move] = observed
            rows.append((label, screen, move, "listed" if move in LISTED else "control",
                         observed[0] if observed else "", observed[1] if observed else "",
                         len(got), "PASS" if ok else "FAIL"))
            if move in LISTED:
                counts["observed"] += len(got)
                counts["pass" if ok else "fail"] += 1
            else:
                detail = f"power={observed[0]} accuracy={observed[1]}" if observed else f"observed {len(got)} times"
                print(f"{label:<10} {screen:<9} {move:<12} {detail:<28} {'PASS' if ok else 'FAIL'}")
        print(f"{label:<10} {screen:<9} {len(listed)} listed moves: {counts['observed']} observations, "
              f"{counts['pass']} pass, {counts['fail']} fail", flush=True)

    def battle(move, ok, detail):
        if not ok:
            failed["battle", move] = None
        print(f"{label:<10} battle    {move:<12} {detail:<44} {'PASS' if ok else 'FAIL'}", flush=True)

    vital, pound = hits.get("vitalthrow", (None, 0)), hits.get("pound", (None, 0))
    battle("VITAL_THROW", vital[0] == vital[1] and vital[1] > 0, f"hit {vital[0]}/{vital[1]} at -6/+6")
    battle("POUND", pound[0] is not None and 0 < pound[0] < pound[1], f"hit {pound[0]}/{pound[1]} at -6/+6")
    damage = [spitup.get(n) for n in range(4)]
    ok = damage[0] == 0 and bool(damage[1]) and damage[2] == 2 * damage[1] and damage[3] == 3 * damage[1]
    battle("SPIT_UP", ok, f"damage at 0/1/2/3 Stockpile: {damage}")
    return failed


def verdict(label, records, rows):
    """The decision for one ROM's log, live or replayed.

    Returns (failures, expected failures, keys on which the two differ).
    """
    failed = judge(label, records, rows)
    old = OLD_ROWS[label.rsplit("-", 1)[1]]
    wanted = {(screen, move): value for screen, correct in SCREENS.items()
              for move, value in old.items() if move in correct}
    odd = sorted(k for k in failed.keys() | wanted.keys() if failed.get(k, 0) != wanted.get(k, 0))
    print(f"{label}: {len(failed)} failure(s), {len(wanted)} expected", flush=True)
    return failed, wanted, odd


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--mgba", default=str(REPO / "build" / "mgba" / "mGBA.exe"))
    parser.add_argument("--msys", default=r"C:\msys64")
    parser.add_argument("--workdir", default=str(REPO / "build" / "movedetails-test"),
                        help="must be outside %%TEMP%%, or mGBA stops on a warning dialog")
    parser.add_argument("--timeout", type=int, default=900, help="seconds per mGBA run")
    args = parser.parse_args()

    work = Path(args.workdir)
    work.mkdir(parents=True, exist_ok=True)
    roms = {}
    for version in ("firered", "leafgreen"):
        short = version[:2]
        roms[f"{short}-stock"] = REPO / f"poke{version}_rev1.gba"
        roms[f"{short}-prefix"] = REPO / "build" / "prefix" / f"pokefireleafdefinitive_{version}.gba"
        roms[f"{short}-fixed"] = REPO / f"pokefireleafdefinitive_{version}.gba"
    stub = build_stub(args, work)
    wrong, rows = [], []
    for label, rom in roms.items():
        print(f"{label}: sha1 {hashlib.sha1(rom.read_bytes()).hexdigest()} {rom}")
        table = symbols(args, rom)
        records, log = run(args, work, label, rom, stub, table)
        _, _, odd = verdict(label, records, rows)
        if odd:
            wrong.append(f"{label}: unexpected results for {odd} (see {log})")
    with open(work / "results.csv", "w", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(("rom", "screen", "move", "kind", "power", "accuracy", "times_observed", "result"))
        writer.writerows(rows)
    print("\n".join(wrong) if wrong else "OK: the old values fail before the fix, and everything passes after it")
    sys.exit(bool(wrong))


if __name__ == "__main__":
    main()
