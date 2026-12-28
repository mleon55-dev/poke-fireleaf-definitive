#!/usr/bin/env python3
"""Multi-strike contact status: stock FireRed 1.1 against EarthBrown.

Build both first (make compare_firered_rev1; make fireleafdefinitive). Each case starts a
new game with no save file, so no existing save is read or written, then uses one
move in a scripted wild battle through the ordinary menus and runs away.

Status is read as the player's move finishes (HandleAction_ActionFinished).

Stock is the control and is expected to show the bug: after a contact Ability
statuses the attacker on a multi-hit move, the defender can receive the same
status. EarthBrown must leave the defender alone, with the same hits, damage and
game-logic Random() calls. The "link-*" cases flag the battle as a link battle
during the move and must match stock exactly.

To run the build from before the fix, keep its .gba and .elf in a folder and
pass its path without extension. It is judged as EarthBrown, so it should fail:
    --roms pokefirered_rev1 build/multistrike-test/prefix/pokefireleafdefinitive_firered pokefireleafdefinitive_firered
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

# Functions whose chance rolls the script decides.
SITES = """Cmd_critcalc Cmd_adjustnormaldamage Cmd_accuracycheck Cmd_setmultihitcounter AbilityBattleEffects
Cmd_seteffectwithchance""".split()
SYMBOLS = SITES + """CB2_Overworld BattleMainCB2 gMain gPlayerParty gEnemyParty gBattleMons gBattleTypeFlags
gBattlerControllerFuncs HandleInputChooseMove gDisplayedStringBattle gRngValue gBattlerByTurnOrder
gCurrentTurnActionNumber gBattleOutcome gBattleCommunication gMultiHitCounter gBattleControllerExecFlags
HandleAction_UseMove HandleAction_ActionFinished Cmd_moveend PrepareBufferDataTransfer Random VBlankIntr
VBlankCB_Battle ZeroPlayerPartyMons ScriptGiveMon SetMonMoveSlot FlagSet CreateScriptedWildMon
StartScriptedWildBattle""".split()

INVERSE = pow(1103515245, -1, 1 << 32)  # undoes ISO_RANDOMIZE1's multiplier
RAN = 4  # B_OUTCOME_RAN

# name: (hits, stock (attacker, defender) status, fixed EarthBrown ditto, Ability)
# None for the fixed column means EarthBrown must match stock in every respect.
CASES = {
    "double": (2, ("par", "par"), ("par", "-"), "STATIC"),
    "fury": (5, ("par", "par"), ("par", "-"), "STATIC"),
    "triple": (3, ("par", "par"), ("par", "-"), "STATIC"),
    "spore-sleep": (1, ("slp", "slp"), ("slp", "-"), "EFFECT SPORE"),
    "double-first": (2, ("par", "-"), None, "STATIC"),
    "single": (1, ("par", "-"), None, "STATIC"),
    "no-static": (2, ("-", "-"), None, None),
    "synchronize": (2, ("par", "par"), None, "SYNCHRONIZE"),
    "twineedle": (2, ("-", "psn"), None, None),
    "link-double": (2, ("par", "par"), None, "STATIC"),
    "link-fury": (5, ("par", "par"), None, "STATIC"),
    "link-spore-sleep": (1, ("slp", "slp"), None, "EFFECT SPORE"),
    "link-single": (1, ("par", "-"), None, "STATIC"),
    "link-twineedle": (2, ("-", "psn"), None, None),
}


def status_name(value):
    if value & 7:
        return "slp"
    return {0: "-", 0x08: "psn", 0x10: "brn", 0x40: "par"}.get(value, f"0x{value:X}")


def symbols(args, rom):
    """Addresses the script needs, and every ROM function for naming callers."""
    text = subprocess.run([tool(args, "nm"), "-n", str(REPO / f"{rom}.elf")], check=True,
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


def function_range(functions, address):
    starts = [a for a, _ in functions]
    return address, starts[bisect.bisect(starts, address)]


def parse(log, functions=()):
    result = {"msgs": [], "rand": [], "hits": [], "final": [], "menus": []}
    if not log.exists():
        return result
    for line in log.read_text(errors="replace").splitlines():
        kind, *fields = line.split("|")
        if kind == "rand":
            if functions:
                address = int(fields[1], 16)
                name = functions[bisect.bisect(functions, (address, chr(0x10FFFF))) - 1][1]
                result["rand"].append((int(fields[0]), name, fields[2]))
        elif kind == "msg":
            result["msgs"].append((int(fields[0]), fields[1]))
        elif kind == "hit":
            result["hits"].append(int(fields[0]))
        elif kind == "final":
            result["final"].append(tuple(int(v) for v in fields))
        elif kind in ("menu", "after"):
            values = [int(v) for v in fields]
            if kind == "menu":
                result["menus"].append(values)
            else:
                result["after"] = values
        else:
            result[kind] = "|".join(fields)
    return result


def move_messages(seen):
    return [text for phase, text in seen["msgs"] if phase == 1 and text]


def move_randoms(seen):
    return [name for phase, name, _ in seen["rand"] if phase == 1]


def judge(kind, scenario, seen):
    hits, stock, fixed, ability = CASES[scenario]
    wanted = fixed if kind == "fireleafdefinitive" and fixed else stock
    problems = []
    if "after" not in seen:
        return ["the move never finished"], ""
    attacker, defender, _, hp = seen["after"]
    got = status_name(attacker), status_name(defender)
    if got != wanted:
        problems.append(f"attacker/defender status {got}, wanted {wanted}")
    if len(seen["hits"]) != hits:
        problems.append(f"{len(seen['hits'])} hits, wanted {hits}")
    messages = move_messages(seen)
    counted = [int(m[1]) for m in (re.match(r"Hit (\d)", t) for t in messages) if m]
    single = scenario.endswith("single")
    if counted != ([] if single else [hits]):
        problems.append(f"hit-count message {counted}, wanted {[] if single else [hits]}")
    # Ability names are upper case in battle messages.
    said = [t for t in messages if any(a in t for a in ("STATIC", "EFFECT SPORE", "SYNCHRONIZE"))]
    if ability and not any(ability in t for t in said):
        problems.append(f"no {ability} message")
    if not ability and said:
        problems.append(f"unexpected Ability message: {said}")
    rolls = [name for _, name, forced in seen["rand"] if name == "AbilityBattleEffects" and forced != "-"]
    finals = seen["final"]
    if len(finals) != 1:
        problems.append(f"{len(finals)} final effect commands, wanted 1")
    if len(seen["menus"]) != 2 or seen.get("end") != str(RAN):
        problems.append(f"battle did not continue: {len(seen['menus'])} menus, outcome {seen.get('end')}")
    elif seen["menus"][1][2] != hp and got[1] != "psn":  # poison hurts at the end of the turn
        problems.append("defender HP changed after the move")
    start = seen["menus"][0][2] if seen["menus"] else 0
    if not 0 < hp < start:
        problems.append(f"defender HP {start} -> {hp}")
    detail = (f"hits={len(seen['hits'])} attacker={got[0]} defender={got[1]} hp={start}->{hp} "
              f"effect_byte={finals[0][0] if finals else '?'} ability_rolls={len(rolls)} "
              f"random_calls={len(move_randoms(seen))}")
    return problems, detail


def compare(scenario, seen, stock):
    """EarthBrown against stock in the same scenario."""
    if stock is None or "after" not in stock or "after" not in seen:
        return ["no stock result to compare with"]
    problems = []
    fixed = CASES[scenario][2]
    if seen["hits"] != stock["hits"]:
        problems.append(f"HP at each hit differs: {seen['hits']} vs {stock['hits']}")
    if seen["after"][2:] != stock["after"][2:]:
        problems.append(f"HP after the move differs: {seen['after'][2:]} vs {stock['after'][2:]}")
    ours, theirs = move_randoms(seen), move_randoms(stock)
    mine, retail = move_messages(seen), move_messages(stock)
    if fixed:
        # Stock shows the extra status on the defender: one message more, and for
        # sleep one more Random() for its turn count.
        expected = list(theirs)
        if stock["after"][1] & 7 and expected[-1:] == ["SetMoveEffect"]:
            expected.pop()
        if ours != expected:
            problems.append(f"Random() callers differ: {ours} vs {theirs}")
        if not any(retail[:i] + retail[i + 1:] == mine for i in range(len(retail))):
            problems.append(f"messages are not stock minus its one extra status message: {mine} vs {retail}")
    else:
        if seen["after"] != stock["after"]:
            problems.append(f"state after the move differs: {seen['after']} vs {stock['after']}")
        if ours != theirs:
            problems.append(f"Random() callers differ: {ours} vs {theirs}")
        if mine != retail:
            problems.append(f"messages differ: {mine} vs {retail}")
        if [f[0] for f in seen["final"]] != [f[0] for f in stock["final"]]:
            problems.append(f"effect byte differs: {seen['final']} vs {stock['final']}")
    if scenario.startswith("link"):
        # Every effect command ran flagged, and the whole battle's logic matches.
        if not all(f[1] for f in seen["final"]):
            problems.append("the link flag was not set at the final effect command")
        if [r[:2] for r in seen["rand"]] != [r[:2] for r in stock["rand"]]:
            problems.append("Random() callers over the whole battle differ from stock")
    return problems


def run(args, work, rom, scenario, stub, syms):
    sym, functions = syms
    kind = "fireleafdefinitive" if Path(rom).name == "pokefireleafdefinitive_firered" else "stock"
    folder = work / f"{rom.replace('/', '_').replace(chr(92), '_')}-{scenario}"
    shutil.rmtree(folder, ignore_errors=True)
    folder.mkdir()
    path = Path(shutil.copy(REPO / f"{rom}.gba", folder))
    log, script = folder / "run.log", work / "autorun.lua"
    table = ",".join(f"{k}={v}" for k, v in sym.items())
    pair = lambda name: "{%d,%d}" % function_range(functions, sym[name])
    cfg = (f"local CFG = {{scenario='{scenario}', log=[[{log}]], dir=[[{folder.as_posix()}]], "
           f"stub={{{','.join(map(str, stub))}}}, sym={{{table}}}, inverse={INVERSE}, "
           f"vblank={{{pair('VBlankIntr')},{pair('VBlankCB_Battle')}}}, "
           f"sites={{{','.join(f'{name}={pair(name)}' for name in SITES)}}}}}\n")
    script.write_text(cfg + (HERE / "multistrike_test.lua").read_text())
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
            while time.time() < deadline and process.poll() is None and "done" not in parse(log):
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
    seen = parse(log, functions)
    if "error" in seen or "done" not in seen:
        reason = seen.get("error") or ("script ran but did not finish" if "started" in seen else "script never ran")
        return kind, [f"{reason} (see {log})"], "", None
    problems, detail = judge(kind, scenario, seen)
    return kind, problems, detail, seen


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--mgba", default=r"C:\mGBA-0.11.0\mGBA.exe")
    parser.add_argument("--msys", default=r"C:\msys64")
    parser.add_argument("--workdir", default=str(REPO / "build" / "multistrike-test"),
                        help="must be outside %%TEMP%%, or mGBA stops on a warning dialog")
    parser.add_argument("--roms", nargs="+", default=["pokefirered_rev1", "pokefireleafdefinitive_firered"],
                        help="stock must come first: the others are compared with it")
    parser.add_argument("--scenarios", nargs="+", default=list(CASES), choices=list(CASES))
    parser.add_argument("--timeout", type=int, default=240, help="seconds per mGBA run")
    args = parser.parse_args()

    work = Path(args.workdir)
    work.mkdir(parents=True, exist_ok=True)
    stub = build_stub(args, work)
    tables = {rom: symbols(args, rom) for rom in args.roms}
    stock, failed = {}, {rom: 0 for rom in args.roms}
    for scenario in args.scenarios:
        for rom in args.roms:
            try:
                kind, problems, detail, seen = run(args, work, rom, scenario, stub, tables[rom])
                if kind == "stock":
                    stock[scenario] = seen
                elif seen:
                    problems = problems + compare(scenario, seen, stock.get(scenario))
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
