#!/usr/bin/env python3
"""Status-curing Ability on entry: retail 1.1 against FireLeaf Definitive.

Build both first, or point --romdir at a folder holding each .gba and .elf; it
is only read. Run one game pair at a time, retail first:
    --roms pokefirered_rev1 pokefireleafdefinitive_firered
    --roms pokeleafgreen_rev1 pokefireleafdefinitive_leafgreen
Each case starts a new game with no save file, so no existing save is read or
written, then fights one scripted wild battle through the ordinary menus.
battle.py covers trainer, doubles and forced-switch routes.

A log is judged only if it holds no "error" record and ends with exactly one
"done|1", directly after its one "end" record. --replay FOLDER judges the saved
run folders in FOLDER the same way, without mGBA; it only reads them. Give the
--romdir that made the logs. controls.py damages copies of saved logs to check
that they are refused.

The check is made at the first moment the incoming Pokemon is active: the first
time after it enters that a move starts or the player is asked to act. That is
before any move can cure it through the ordinary end-of-move check.

Definitive must be cured there. Retail is the control and is expected to show the
delay. The "control-*" cases have an Ability that does not cure the status, and
the "link-*" cases flag the battle as a link battle while Pokemon enter; both must
match retail move for move, including the RNG state.

The "link-*" cases also check that Definitive's cure helpers leave
gBattlescriptCurrInstr alone while the battle is flagged. Retail has no helpers,
so there is nothing to check on it.
"""
import argparse
import bisect
import importlib.util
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

_spec = importlib.util.spec_from_file_location("evolearn_run", HERE.parent / "evolearn" / "run.py")
_evolearn = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_evolearn)
read_png = _evolearn.read_png

SYMBOLS = """CB2_Overworld BattleMainCB2 CB2_UpdatePartyMenu gMain gPlayerParty gEnemyParty gBattleMons
gBattleTypeFlags gBattlerControllerFuncs HandleInputChooseMove gDisplayedStringBattle gRngValue
gBattlerByTurnOrder gCurrentTurnActionNumber gPartyMenu gBattleOutcome HandleAction_UseMove
TryDoEventsBeforeFirstTurn HandleTurnActionSelectionState Cmd_switchineffects HandleFaintedMonActions
PrepareBufferDataTransfer gBattleControllerExecFlags gBattlescriptCurrInstr Random VBlankIntr VBlankCB_Battle ZeroPlayerPartyMons ScriptGiveMon SetMonMoveSlot SetMonData
FlagSet Alloc CreateScriptedWildMon StartScriptedWildBattle""".split()

PERSIAN, PORYGON = 53, 137
PAR, BRN = 0x40, 0x10
LIMBER, TRACE, RUN_AWAY, GUTS = 7, 36, 50, 62
CHERI = 133
MARKER = 0x0BADC0DE  # keep in step with ability_cure_test.lua
HELPERS = ("TryCureStatusOnEntry", "TryCureStatusInScript")
RAN = "4"  # B_OUTCOME_RAN

# The healthbox PAR icon: its colour, and where it is for battlers 0 and 1.
PAR_COLOUR = (189, 189, 24)
ICON_BOXES = ((142, 97, 162, 105), (20, 30, 52, 38))


def icon_checks(folder, records):
    """At every action menu the PAR icon must agree with the status in memory."""
    problems = []
    for index, record in enumerate((r for r in records if r["kind"] == "menu"), 1):
        shot = next(folder.glob(f"*-menu{index}.png"), None)
        if shot is None:
            problems.append(f"menu{index}: no screenshot")
            continue
        rows = read_png(shot)
        for battler, (left, top, right, bottom) in enumerate(ICON_BOXES):
            shown = sum(rows[y][x] == PAR_COLOUR for y in range(top, bottom) for x in range(left, right)) > 40
            paralyzed = bool(record["mons"][battler]["status"] & PAR)
            if shown != paralyzed:
                problems.append(f"menu{index}: battler {battler} PAR icon shown={shown}, paralyzed={paralyzed}")
    return problems

# scenario: (battler that enters, species,
#            stock (status, ability, item) when active, fixed EarthBrown ditto)
# A control has one entry for both: EarthBrown must match stock.
CASES = {
    "lead": (0, PERSIAN, (PAR, LIMBER, 0), (0, LIMBER, 0)),
    "faint": (0, PERSIAN, (PAR, LIMBER, 0), (0, LIMBER, 0)),
    "switch": (0, PERSIAN, (0, LIMBER, 0), (0, LIMBER, 0)),
    "trace-lead": (0, PORYGON, (PAR, LIMBER, 0), (0, LIMBER, 0)),
    "trace-faint": (0, PORYGON, (PAR, LIMBER, 0), (0, LIMBER, 0)),
    "trace-switch": (0, PORYGON, (PAR, LIMBER, 0), (0, LIMBER, 0)),
    "foe-lead": (1, PERSIAN, (PAR, LIMBER, 0), (0, LIMBER, 0)),
    # Stock's berry check runs after a replacement and eats the Cheri Berry.
    "faint-berry": (0, PERSIAN, (0, LIMBER, 0), (0, LIMBER, CHERI)),
    "control-faint": (0, PERSIAN, (BRN, LIMBER, 0), None),
    "control-trace": (0, PORYGON, (PAR, (RUN_AWAY, GUTS), 0), None),
    "link-lead": (0, PERSIAN, (PAR, LIMBER, 0), None),
    "link-faint": (0, PERSIAN, (PAR, LIMBER, 0), None),
    "link-switch": (0, PERSIAN, (0, LIMBER, 0), None),
    "link-trace-lead": (0, PORYGON, (PAR, LIMBER, 0), None),
    "link-trace-faint": (0, PORYGON, (PAR, LIMBER, 0), None),
    "link-trace-switch": (0, PORYGON, (PAR, LIMBER, 0), None),
}
# Cases where stock's own checks cure on entry, so it must print the message too.
STOCK_CURES_ON_ENTRY = {"switch", "link-switch"}
# Cases that enter at battle start, so they run one turn instead of two.
ONE_TURN = {"lead", "trace-lead", "foe-lead", "link-lead", "link-trace-lead"}
# The helper call sites each link case must reach with the battle flagged. Every
# battle start passes "lead"; "switch-in" is Cmd_switchineffects.
LINK_SITES = {
    "link-lead": {"lead"},
    "link-faint": {"lead", "switch-in"},
    "link-switch": {"lead", "switch-in"},
    "link-trace-lead": {"lead"},
    "link-trace-faint": {"lead", "switch-in", "trace"},
    "link-trace-switch": {"lead", "switch-in", "trace"},
}


def is_definitive(rom):
    return Path(rom).name.startswith("pokefireleafdefinitive_")


def symbols(args, rom):
    """Addresses the script needs, and every ROM function for naming callers."""
    text = subprocess.run([tool(args, "nm"), "-n", str(Path(args.romdir) / f"{rom}.elf")], check=True,
                          capture_output=True, text=True).stdout
    found, functions = {}, []
    for parts in (line.split() for line in text.splitlines()):
        if len(parts) == 3:
            found.setdefault(parts[2], []).append(int(parts[0], 16))
            if parts[1] in "tT" and parts[0].startswith("08"):
                functions.append((int(parts[0], 16), parts[2]))
    missing = set(SYMBOLS + ["HandleInputChooseAction"]) - set(found)
    if missing:
        sys.exit(f"{rom}.elf is missing symbols: {sorted(missing)}")
    duplicated = [name for name in SYMBOLS if len(found[name]) > 1]
    if duplicated:
        sys.exit(f"{rom}.elf has more than one of: {duplicated}")
    table = {name: found[name][0] for name in SYMBOLS}
    # Four controllers define it; the player's sits just before HandleInputChooseMove.
    table["HandleInputChooseAction"] = max(a for a in found["HandleInputChooseAction"]
                                           if a < table["HandleInputChooseMove"])
    return table, functions


def caller(functions, address):
    return functions[bisect.bisect(functions, (address, chr(0x10FFFF))) - 1][1]


def vblank_ranges(functions, table):
    starts = [a for a, _ in functions]
    return [(table[name], starts[bisect.bisect(starts, table[name])]) for name in ("VBlankIntr", "VBlankCB_Battle")]


def call_sites(args, rom):
    """EarthBrown cure helpers, and {return address: site name} for calls to them."""
    text = subprocess.run([tool(args, "objdump"), "-d", str(Path(args.romdir) / f"{rom}.elf")], check=True,
                          capture_output=True, text=True).stdout
    helpers, sites, function = {}, {}, ""
    for line in text.splitlines():
        label = re.match(r"([0-9a-f]+) <(\w+)>:$", line)
        if label:
            function = label[2]
            if function in HELPERS:
                helpers[function] = int(label[1], 16)
            continue
        call = re.match(r"\s*([0-9a-f]+):.*\sbl\s+[0-9a-f]+ <(\w+)>$", line)
        if call and call[2] in HELPERS and function not in HELPERS:
            site = {"TryDoEventsBeforeFirstTurn": "lead", "Cmd_switchineffects": "switch-in"}.get(function, "trace")
            sites[int(call[1], 16) + 4] = site
    return list(helpers.values()), sites


def cursor_checks(rom, scenario, sites, calls):
    """Flagged helper calls must leave the script cursor as they found it."""
    if scenario not in LINK_SITES:
        return [], ""
    if not sites:
        # Only a build from before the fix may lack the helpers.
        missing = ["no cure helpers found"] if is_definitive(rom) else []
        return missing, " cursor=no-helpers"
    problems, reached = [], set()
    for site, flag, before, after in calls:
        if flag:
            reached.add(sites[site])
            if after != MARKER:
                problems.append(f"{sites[site]} call wrote the cursor in a link battle: "
                                f"0x{before:08X} -> 0x{after:08X}")
    unmet = LINK_SITES[scenario] - reached
    if unmet:
        problems.append(f"flagged helper call never seen at: {sorted(unmet)}")
    return sorted(set(problems)), f" cursor_calls={sum(c[1] for c in calls)}:{','.join(sorted(reached))}"


def battlers(fields):
    return {int(fields[i]): {"species": int(fields[i + 1]), "status": int(fields[i + 2]),
                             "ability": int(fields[i + 3]), "item": int(fields[i + 4])}
            for i in (0, 5)}


def parse(log, functions=()):
    records, result, randoms = [], {}, []
    if not log.exists():
        return records, result
    for line in log.read_text(errors="replace").splitlines():
        kind, *fields = line.split("|")
        if kind == "rand":
            if functions:
                randoms.append(caller(functions, int(fields[0], 16)))
        elif kind == "cursor":
            result.setdefault("cursor", []).append(
                (int(fields[0], 16), int(fields[1]), int(fields[2], 16), int(fields[3], 16)))
        elif kind == "msg":
            records.append({"kind": kind, "frame": int(fields[0]), "text": fields[1]})
        elif kind in ("move", "menu"):
            record = {"kind": kind, "rng": fields[-1]}
            if kind == "move":
                record["mover"] = int(fields[0])
                fields = fields[1:]
            record["mons"] = battlers(fields)
            record["logic"] = tuple(randoms)
            records.append(record)
        elif kind == "end":
            result["outcome"] = fields[0]
            result["party"] = [int(v) for v in fields[1:]]
        else:
            result[kind] = "|".join(fields)
    return records, result


def turns(records):
    """Who moved, and which game-logic Random() calls had been made, at each move and menu."""
    return [(r["kind"], r.get("mover"), r["logic"]) for r in records if r["kind"] != "msg"]


def describe(record, battler):
    where = "the action menu" if record["kind"] == "menu" else f"battler {record['mover']}'s move"
    return where, record["mons"][battler]


def judge(kind, scenario, records, result):
    battler, species, stock, fixed = CASES[scenario]
    status, ability, item = fixed if kind == "fireleafdefinitive" and fixed else stock
    problems = []
    sampled = [i for i, r in enumerate(records)
               if r["kind"] != "msg" and r["mons"][battler]["species"] == species]
    if not sampled:
        return [f"species {species} never became active"], "", None
    first = sampled[0]
    where, mon = describe(records[first], battler)
    abilities = ability if isinstance(ability, tuple) else (ability,)
    if mon["status"] != status:
        problems.append(f"status 0x{mon['status']:02X} when active, wanted 0x{status:02X}")
    if mon["ability"] not in abilities:
        problems.append(f"ability {mon['ability']} when active, wanted {abilities}")
    if mon["item"] != item:
        problems.append(f"held item {mon['item']} when active, wanted {item}")

    before = [r["text"] for r in records[:first] if r["kind"] == "msg"]
    said_cured = any("cured its" in text for text in before)
    cures_now = bool(kind == "fireleafdefinitive" and fixed) or scenario in STOCK_CURES_ON_ENTRY
    if said_cured != cures_now:
        problems.append(f"cure message before the Pokemon was active: {said_cured}, wanted {cures_now}")
    if scenario.startswith(("trace", "link-trace", "control-trace")) and not any("TRACED" in t for t in before):
        problems.append("no Trace message before the Pokemon was active")

    # When the status did clear, as a move count after entry.
    cured_at = "never"
    moves = 0
    for r in records[first:]:
        if r["kind"] == "msg":
            continue
        if r["mons"][battler]["species"] == species and r["mons"][battler]["status"] == 0:
            cured_at = "entry" if moves == 0 and r is records[first] else f"after {moves} move(s)"
            break
        moves += r["kind"] == "move"

    menus = sum(r["kind"] == "menu" for r in records)
    wanted_menus = 2 if scenario in ONE_TURN else 3
    if menus != wanted_menus or result.get("outcome") != RAN:
        problems.append(f"battle did not continue: {menus} menus (wanted {wanted_menus}), "
                        f"outcome {result.get('outcome')}")
    order = "".join(str(r["mover"]) for r in records if r["kind"] == "move")
    detail = (f"active at {where}: status=0x{mon['status']:02X} ability={mon['ability']} item={mon['item']} "
              f"random_calls={len(records[first]['logic'])} cured={cured_at} moves={order or '-'}")
    states = [r["rng"] for r in records if r["kind"] != "msg"]
    return problems, detail, {"first_logic": records[first]["logic"], "turns": turns(records),
                              "states": states, "order": order}


def compare(scenario, kind, seen, stock):
    """Against stock in the same scenario."""
    if seen is None or stock is None:
        return ["no stock result to compare with"]
    problems = []
    # The entry cure itself uses no random numbers.
    if seen["first_logic"] != stock["first_logic"]:
        problems.append(f"Random() calls before active differ: {seen['first_logic']} vs {stock['first_logic']}")
    if CASES[scenario][3] is None or scenario in STOCK_CURES_ON_ENTRY:
        if seen["turns"] != stock["turns"]:
            problems.append(f"turn order or Random() calls differ from stock: {seen['order']} vs {stock['order']}")
    # Nothing is cured early here, so the frame count and RNG state match too.
    if CASES[scenario][3] is None and seen["states"] != stock["states"]:
        problems.append(f"RNG state differs from stock: {seen['states']} vs {stock['states']}")
    # The paralyzed lead is four times slower, so stock lets the foe move first.
    elif kind == "fireleafdefinitive" and scenario == "lead":
        if (stock["order"][:1], seen["order"][:1]) != ("1", "0"):
            problems.append(f"first mover: retail {stock['order'][:1]}, Definitive {seen['order'][:1]}, "
                            "wanted 1 and 0")
    return problems


def completion(text, scenario):
    """Why the log is not a finished run of this scenario, or None."""
    records = [line.split("|") for line in text.splitlines()]
    errors = ["|".join(record[1:]) for record in records if record[0] == "error"]
    if errors:
        return f"logged error: {errors[0]}"
    done = [i for i, record in enumerate(records) if record[0] == "done"]
    if not done:
        return 'no "done|1" record: the script did not finish'
    if len(done) > 1:
        return f'{len(done)} "done" records, wanted one "done|1"'
    if records[done[0]] != ["done", "1"]:
        return f'completion record is "{"|".join(records[done[0]])}", wanted "done|1"'
    if done[0] != len(records) - 1:
        return '"done|1" is not the last record'
    ends = [i for i, record in enumerate(records) if record[0] == "end"]
    if ends != [len(records) - 2]:
        return 'wanted exactly one "end" record, directly before "done|1"'
    # end|outcome|status of each party Pokemon. The cases that enter at battle start have one.
    end = records[-2]
    if len(end) != (3 if scenario in ONE_TURN else 4) or not all(re.fullmatch("[0-9]+", f) for f in end[1:]):
        return f'malformed "end" record: "{"|".join(end)}"'
    return None


def finished(log):
    """Whether a whole "done" line has been written yet. completion() judges it."""
    return log.exists() and re.search(r"^done\|.*\n", log.read_text(errors="replace"), re.M) is not None


def run_folder(work, rom, scenario):
    return work / f"{rom.replace('/', '_').replace(chr(92), '_')}-{scenario}"


def judge_folder(folder, rom, scenario, syms):
    """Verdict on one run's log and screenshots, live or saved."""
    _, functions, (_, sites) = syms
    kind = "fireleafdefinitive" if is_definitive(rom) else "stock"
    log = folder / "run.log"
    text = log.read_text(errors="replace") if log.exists() else ""
    problem = completion(text, scenario) if text else "no log: the script never ran"
    if problem:
        return kind, [f"{problem} (see {log})"], "", None
    try:
        records, result = parse(log, functions)
        problems, detail, seen = judge(kind, scenario, records, result)
        cursor_problems, cursor_detail = cursor_checks(rom, scenario, sites, result.get("cursor", []))
        problems = cursor_problems + icon_checks(folder, records) + problems
    except (ValueError, KeyError, IndexError) as error:
        return kind, [f"malformed record: {error!r} (see {log})"], "", None
    return kind, problems, detail + cursor_detail, seen


def run(args, work, rom, scenario, stub, syms):
    sym, functions, (helpers, sites) = syms
    folder = run_folder(work, rom, scenario)
    shutil.rmtree(folder, ignore_errors=True)
    folder.mkdir()
    path = Path(shutil.copy(Path(args.romdir) / f"{rom}.gba", folder))
    log, script = folder / "run.log", work / "autorun.lua"
    table = ",".join(f"{k}={v}" for k, v in sym.items())
    cfg = (f"local CFG = {{scenario='{scenario}', log=[[{log}]], dir=[[{folder.as_posix()}]], "
           f"stub={{{','.join(map(str, stub))}}}, sym={{{table}}}, "
           f"vblank={{{','.join('{%d,%d}' % r for r in vblank_ranges(functions, sym))}}}, "
           f"helpers={{{','.join(map(str, helpers))}}}, returns={{{','.join(map(str, sites))}}}}}\n")
    script.write_text(cfg + (HERE / "ability_cure_test.lua").read_text())
    settings = Path(args.mgba).parent / "qt.ini"
    saved = settings.read_bytes() if settings.exists() else None
    try:
        settings.write_text(autorun_entry(script))
        command = [args.mgba]
        for option in ("videoSync=0", "audioSync=0", "mute=1", "fpsTarget=600"):
            command += ["-C", option]
        process = subprocess.Popen(command + [str(path)])
        try:
            deadline = time.time() + args.timeout
            while time.time() < deadline and process.poll() is None and not finished(log):
                time.sleep(0.5)
        finally:
            if process.poll() is None:
                process.kill()  # only the mGBA process started here
                process.wait()
    finally:
        if saved is None:
            settings.unlink(missing_ok=True)
        else:
            settings.write_bytes(saved)
    return judge_folder(folder, rom, scenario, syms)


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--mgba", default=r"C:\mGBA-0.11.0\mGBA.exe")
    parser.add_argument("--msys", default=r"C:\msys64")
    parser.add_argument("--romdir", default=str(REPO), help="folder holding the .gba and .elf pairs; only read")
    parser.add_argument("--workdir", default=str(REPO / "build" / "abilitycure-test"),
                        help="must be outside %%TEMP%%, or mGBA stops on a warning dialog")
    parser.add_argument("--roms", nargs="+", default=["pokefirered_rev1", "pokefireleafdefinitive_firered"],
                        help="stock must come first: the others are compared with it")
    parser.add_argument("--scenarios", nargs="+", default=list(CASES), choices=list(CASES))
    parser.add_argument("--timeout", type=int, default=240, help="seconds per mGBA run")
    parser.add_argument("--replay", help="judge the saved run folders in this folder; no mGBA, nothing written")
    args = parser.parse_args()

    work = Path(args.replay or args.workdir)
    if not args.replay:
        work.mkdir(parents=True, exist_ok=True)
        stub = build_stub(args, work)
    tables = {rom: (*symbols(args, rom), call_sites(args, rom)) for rom in args.roms}
    stock, failed = {}, {rom: 0 for rom in args.roms}
    for scenario in args.scenarios:
        for rom in args.roms:
            try:
                if args.replay:
                    folder = run_folder(work, rom, scenario)
                    kind, problems, detail, seen = judge_folder(folder, rom, scenario, tables[rom])
                else:
                    kind, problems, detail, seen = run(args, work, rom, scenario, stub, tables[rom])
                if kind == "stock":
                    stock[scenario] = seen
                elif seen:
                    problems = problems + compare(scenario, kind, seen, stock.get(scenario))
            except (OSError, ValueError, KeyError, IndexError) as error:
                problems, detail = [repr(error)], ""
            failed[rom] += bool(problems)
            verdict = "FAIL: " + "; ".join(problems) if problems else "PASS"
            print(f"{scenario:<17} {rom}  {detail}  {verdict}", flush=True)
    for rom, count in failed.items():
        print(f"{rom}: {len(args.scenarios) - count}/{len(args.scenarios)} passed")
    sys.exit(1 if any(failed.values()) else 0)


if __name__ == "__main__":
    main()
