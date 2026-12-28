#!/usr/bin/env python3
"""Stat refresh after a level up in doubles: stock FireRed 1.1 against EarthBrown.

Build both first (make compare_firered_rev1; make fireleafdefinitive). Each case starts a
new game with no save file, so no existing save is read or written, and plays a
battle from the ordinary battle menus. The fixture and turns are described in
spdef_test.lua.

Retail refreshes the player's right battler (2) after a level up but copies
Speed a second time where Special Defense belongs. Stock is expected to show the
stale value in "level-right" and to use it against a later special attack.
EarthBrown must use the new one. Every other case, including the left battler,
the singles and no-level controls and "link-right" (which gives no Exp. Points),
must match stock.

To run the build from before the fix, keep its .gba and .elf in a folder and
pass its path without extension with --prefix. It must behave as stock does. The
default is used when the files exist:
    build/spdef-test/prefix/pokefireleafdefinitive_firered
"""
import argparse
import bisect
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
SITES = """BattleAI_SetupAIData Cmd_critcalc Cmd_adjustnormaldamage Cmd_accuracycheck
Cmd_seteffectwithchance""".split()
SYMBOLS = SITES + """CB2_Overworld BattleMainCB2 gMain gPlayerParty gBattleMons gBattleTypeFlags
gBattlerPartyIndexes gBattlerControllerFuncs HandleInputChooseMove HandleInputChooseTarget
HandleInputChooseAction gRngValue gBattlerByTurnOrder gCurrentTurnActionNumber gCurrentMove gBattlerTarget
gMultiUsePlayerCursor gTrainers gTrainerBattleOpponent_A HandleAction_UseMove HandleAction_ActionFinished
Cmd_damagecalc Cmd_drawlvlupbox Cmd_getexp HandleTurnActionSelectionState PrepareBufferDataTransfer Random
VBlankIntr VBlankCB_Battle ZeroPlayerPartyMons ScriptGiveMon SetMonMoveSlot FlagSet
StartTrainerBattle""".split()

INVERSE = pow(1103515245, -1, 1 << 32)  # undoes ISO_RANDOMIZE1's multiplier
STATS = ("level", "hp", "maxHP", "atk", "def", "speed", "spatk", "spdef")
STAGE_NAMES = ("hp", "atk", "def", "speed", "spatk", "spdef", "acc", "evasion")
BUBBLE_BEAM, BUBBLE_BEAM_POWER = 61, 65
# Chansey's 255 base Exp. at level 70, with the 1.5 trainer bonus. Doubles split it.
EXP_DOUBLES, EXP_SINGLES = 1912, 3825
LINK_FLAG = 2

# name: (leveler's battler, starting level, final level)
CASES = {
    "level-left": (0, 10, 14),
    "level-right": (2, 10, 14),
    "nolevel-left": (0, 30, 30),
    "nolevel-right": (2, 30, 30),
    "singles-level": (0, 10, 16),
    "link-right": (2, 10, 10),
}


def symbols(args, rom):
    text = subprocess.run([tool(args, "nm"), "-n", str(REPO / f"{rom}.elf")], check=True,
                          capture_output=True, text=True).stdout
    found, functions = {}, []
    for parts in (line.split() for line in text.splitlines()):
        if len(parts) == 3:
            found.setdefault(parts[2], []).append(int(parts[0], 16))
            if parts[1] in "tT" and parts[0].startswith("08"):
                functions.append((int(parts[0], 16), parts[2]))
    missing = set(SYMBOLS) - set(found)
    if missing:
        sys.exit(f"{rom}.elf is missing symbols: {sorted(missing)}")
    table = {name: found[name][0] for name in SYMBOLS if len(found[name]) == 1}
    # Several controllers define the input handlers; the player's three sit together.
    anchor = max(found["HandleInputChooseTarget"])
    for name in ("HandleInputChooseTarget", "HandleInputChooseMove", "HandleInputChooseAction"):
        table[name] = min(found[name], key=lambda a: abs(a - anchor))
    duplicated = [name for name in SYMBOLS if name not in table]
    if duplicated:
        sys.exit(f"{rom}.elf has more than one of: {duplicated}")
    return table, functions


def function_range(functions, address):
    starts = [a for a, _ in functions]
    return address, starts[bisect.bisect(starts, address)]


def parse(log):
    result = {"party": {}, "battler": {}, "hits": [], "linkflag": []}
    if not log.exists():
        return result
    for line in log.read_text(errors="replace").splitlines():
        kind, *fields = line.split("|")
        if kind == "party":
            values = [int(v) for v in fields[2:]]
            record = dict(zip(("level", "exp", *STATS[1:]), values))
            result["party"].setdefault(fields[0], {})[int(fields[1])] = record
        elif kind == "battler":
            values = [int(v) for v in fields[2:]]
            record = dict(zip(("index", *STATS), values[:9]))
            record["stages"] = dict(zip(STAGE_NAMES, values[9:]))
            result["battler"].setdefault(fields[0], {})[int(fields[1])] = record
        elif kind == "hit":
            result["hits"].append([int(v) for v in fields])
        elif kind == "linkflag":
            result["linkflag"].append(int(fields[0]))
        else:
            result[kind] = "|".join(fields)
    return result


def damage(level, spatk, spdef, stage):
    """CalculateBaseDamage for BubbleBeam: full roll, neutral, no STAB."""
    value = BUBBLE_BEAM_POWER * spatk * (2 * level // 5 + 2)
    return value // (spdef * (2 + stage - 6) // 2) // 50 + 2


def brief(record):
    return " ".join(f"{name}={record[name]}" for name in STATS)


def judge(kind, scenario, seen):
    at, start, end = CASES[scenario]
    singles = scenario == "singles-level"
    link = scenario == "link-right"
    menus = 3 if singles else 4
    last = f"menu{menus}"
    if last not in seen["battler"]:
        return [f"battle did not reach {last}"], []
    problems = []
    slot = at // 2
    positions = (0,) if singles else (0, 2)
    # Retail leaves battler 2's Special Defense behind.
    stale = scenario == "level-right" and kind != "fixed"
    levels_up = end > start

    first, party_first = seen["battler"]["menu1"], seen["party"]["menu1"]
    # menu "before" opens the knockout turn, "after" follows it.
    before_tag, after_tag = ("menu1", "menu2") if singles else ("menu2", "menu3")
    before, after = seen["battler"][before_tag], seen["battler"][after_tag]
    party_before, party_after = seen["party"][before_tag], seen["party"][after_tag]

    for battler in positions:
        if first[battler]["index"] != battler // 2 or after[battler]["index"] != battler // 2:
            problems.append(f"battler {battler} holds party slot {after[battler]['index']}")
        record = party_first[battler // 2]
        wrong = [n for n in STATS if first[battler][n] != record[n]]
        if wrong:
            problems.append(f"battler {battler} differs from its party record at the start: {wrong}")

    if party_before[slot]["level"] != start or party_after[slot]["level"] != end:
        problems.append(f"leveler went {party_before[slot]['level']} to {party_after[slot]['level']}")
    gained = party_after[slot]["exp"] - party_before[slot]["exp"]
    wanted = 0 if link else EXP_SINGLES if singles else EXP_DOUBLES
    if gained != wanted:
        problems.append(f"leveler gained {gained} Exp., wanted {wanted}")
    if link:
        if not seen["linkflag"] or set(seen["linkflag"]) != {LINK_FLAG}:
            problems.append(f"the faint was not handled with the link flag set: {seen['linkflag']}")
    elif not singles:
        partner = party_after[1 - slot]["exp"] - party_before[1 - slot]["exp"]
        if partner != EXP_DOUBLES:
            problems.append(f"partner gained {partner} Exp., wanted {EXP_DOUBLES}")

    old, new = party_before[slot]["spdef"], party_after[slot]["spdef"]
    if levels_up != (new > old):
        problems.append(f"party Special Defense went {old} to {new}")
    used = old if stale else new

    # Every level up box, then every later menu, must show the same discrepancy
    # (stale builds, Special Defense only) or none.
    level_tags = [f"lvl{n}" for n in range(start + 1, end + 1)]
    missing = [t for t in level_tags if t not in seen["battler"]]
    if missing:
        problems.append(f"no record of the level up box: {missing}")
    for tag in [t for t in level_tags if t not in missing] + [f"menu{n}" for n in range(1, menus + 1)]:
        battler = seen["battler"][tag][at]
        record = seen["party"][tag][slot]
        behind = [n for n in STATS if battler[n] != record[n]]
        expect = ["spdef"] if stale and record["spdef"] != old else []
        if behind != expect:
            problems.append(f"{tag}: battle stats behind the party record: {behind}, wanted {expect}")
        if stale and battler["spdef"] != old:
            problems.append(f"{tag}: stale Special Defense is {battler['spdef']}, wanted {old}")

    # Stages survive the level up. Only Amnesia (+2 Sp. Def) or Memento set any.
    for battler in positions:
        if before[battler]["stages"] != after[battler]["stages"] and not singles:
            problems.append(f"battler {battler} stages changed: {before[battler]['stages']} to {after[battler]['stages']}")
    stages = after[at]["stages"]
    if singles:
        wanted_stages = dict.fromkeys(STAGE_NAMES, 6) | {"atk": 4, "spatk": 4}
    else:
        wanted_stages = dict.fromkeys(STAGE_NAMES, 6) | {"spdef": 8}
    if stages != wanted_stages:
        problems.append(f"leveler's stages are {stages}")

    if not singles:
        partner = 2 - at
        kept = [n for n in STATS if before[partner][n] != after[partner][n]]
        if kept:
            problems.append(f"partner's battle stats changed: {kept}")
        kept = [n for n in STATS if party_before[1 - slot][n] != party_after[1 - slot][n]]
        if kept:
            problems.append(f"partner's party stats changed: {kept}")

    # HP rises by the max HP gained, on top of the damage taken before the knockout.
    hits = seen["hits"]
    hit_count = 1 if singles else 3
    if len(hits) != hit_count:
        return problems + [f"{len(hits)} special attacks, wanted {hit_count}"], []
    knockout_hit = 0 if singles else hits[1][-1]
    gain = party_after[slot]["maxHP"] - party_before[slot]["maxHP"]
    if after[at]["hp"] != before[at]["hp"] - knockout_hit + gain:
        problems.append(f"HP {before[at]['hp']} - {knockout_hit} + {gain} is not {after[at]['hp']}")

    # Each attack reads the battle struct's value; the damage follows from it.
    wanted_spdef = [used] if singles else [old, old, used]
    # A level 30 Hypno outspeeds Jolteon, so its Amnesia applies from the first hit.
    wanted_stage = [6] if singles else [8 if start == 30 else 6, 8, 8]
    for number, (hit, spdef, stage) in enumerate(zip(hits, wanted_spdef, wanted_stage), 1):
        attacker, target, move, level, spatk, read, read_stage, taken = hit
        if (target, move) != (at, BUBBLE_BEAM):
            problems.append(f"attack {number} was move {move} at battler {target}")
        if (read, read_stage) != (spdef, stage):
            problems.append(f"attack {number} read Sp. Def {read} at stage {read_stage}, wanted {spdef} at {stage}")
        # HP loss stops at 0: "link-right" gains no HP, so its last hit is cut short.
        hp = seen["party"][f"menu{number + singles}"][slot]["hp"]
        expected = min(hp, damage(level, spatk, read, read_stage))
        if taken != expected:
            problems.append(f"attack {number} did {taken}, formula gives {expected}")
    if stale:
        level, spatk, stage, taken = hits[-1][3], hits[-1][4], hits[-1][6], hits[-1][7]
        if taken <= damage(level, spatk, new, stage):
            problems.append("the stale value made no difference to the damage")

    lines = []
    for battler in positions:
        role = "leveler" if battler == at else "partner"
        for label, tag in (("before", before_tag), ("after", after_tag)):
            lines.append(f"    battler {battler} {role} {label:<6} party  {brief(seen['party'][tag][battler // 2])}")
            lines.append(f"    battler {battler} {role} {label:<6} battle {brief(seen['battler'][tag][battler])}")
    lines.append("    BubbleBeam hits (Sp. Def read, stage, damage): "
                 + ", ".join(f"({h[5]}, {h[6] - 6:+d}, {h[7]})" for h in hits))
    return problems, lines


def compare(kind, scenario, seen, stock):
    """EarthBrown against stock: everything but the fixed stat and its damage."""
    if stock is None or "menu3" not in stock["battler"]:
        return ["no stock result to compare with"]
    changed = kind == "fixed" and scenario == "level-right"
    problems = []
    if seen["party"].keys() != stock["party"].keys():
        return [f"records differ from stock: {sorted(seen['party'])} vs {sorted(stock['party'])}"]
    for tag in seen["party"]:
        # HP after the last attack differs by exactly the damage saved.
        saved = stock["hits"][-1][-1] - seen["hits"][-1][-1] if changed and tag == "menu4" else 0
        for slot, record in seen["party"][tag].items():
            other = dict(stock["party"][tag][slot])
            other["hp"] += saved if slot == 1 else 0
            if record != other:
                problems.append(f"{tag} party slot {slot} differs from stock: {record} vs {other}")
        for battler, record in seen["battler"][tag].items():
            other = dict(stock["battler"][tag][battler])
            if changed and battler == 2:
                other["spdef"] = record["spdef"]
                other["hp"] += saved
            if record != other:
                problems.append(f"{tag} battler {battler} differs from stock: {record} vs {other}")
    hits, others = seen["hits"], stock["hits"]
    if changed:
        hits, others = hits[:-1], others[:-1]
        if not seen["hits"][-1][-1] < stock["hits"][-1][-1]:
            problems.append("the last attack did no less damage than on stock")
    if hits != others:
        problems.append(f"attacks differ from stock: {hits} vs {others}")
    return problems


def run(args, work, label, rom, scenario, stub, syms):
    sym, functions = syms
    folder = work / f"{label}-{scenario}"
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
    script.write_text(cfg + (HERE / "spdef_test.lua").read_text())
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
    seen = parse(log)
    if "error" in seen or "done" not in seen:
        reason = seen.get("error") or ("script ran but did not finish" if "started" in seen else "script never ran")
        return [f"{reason} (see {log})"], [], None
    problems, detail = judge(label, scenario, seen)
    return problems, detail, seen


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--mgba", default=r"C:\mGBA-0.11.0\mGBA.exe")
    parser.add_argument("--msys", default=r"C:\msys64")
    parser.add_argument("--workdir", default=str(REPO / "build" / "spdef-test"),
                        help="must be outside %%TEMP%%, or mGBA stops on a warning dialog")
    parser.add_argument("--stock", default="pokefirered_rev1")
    parser.add_argument("--fixed", default="pokefireleafdefinitive_firered")
    parser.add_argument("--prefix", help="pre-fix EarthBrown, path without extension")
    parser.add_argument("--scenarios", nargs="+", default=list(CASES), choices=list(CASES))
    parser.add_argument("--timeout", type=int, default=300, help="seconds per mGBA run")
    args = parser.parse_args()

    work = Path(args.workdir)
    work.mkdir(parents=True, exist_ok=True)
    prefix = args.prefix
    default = "build/spdef-test/prefix/pokefireleafdefinitive_firered"
    if not prefix and (REPO / f"{default}.gba").exists():
        prefix = default
    # Stock comes first: the others are compared with it.
    roms = {"stock": args.stock, **({"prefix": prefix} if prefix else {}), "fixed": args.fixed}
    if not prefix:
        print("no pre-fix ROM: running stock and fixed EarthBrown only")
    stub = build_stub(args, work)
    tables = {label: symbols(args, rom) for label, rom in roms.items()}
    stock, failed = {}, {label: 0 for label in roms}
    for scenario in args.scenarios:
        for label, rom in roms.items():
            try:
                problems, detail, seen = run(args, work, label, rom, scenario, stub, tables[label])
                if label == "stock":
                    stock[scenario] = seen
                elif seen and detail:
                    problems = problems + compare(label, scenario, seen, stock.get(scenario))
            except (OSError, ValueError, KeyError, IndexError) as error:
                problems, detail = [repr(error)], []
            failed[label] += bool(problems)
            verdict = "FAIL: " + "; ".join(problems) if problems else "PASS"
            print(f"{scenario:<14} {label:<6} {verdict}", flush=True)
            print("\n".join(detail), flush=True)
    for label, count in failed.items():
        print(f"{label} ({roms[label]}): {len(args.scenarios) - count}/{len(args.scenarios)} passed")
    sys.exit(1 if any(failed.values()) else 0)


if __name__ == "__main__":
    main()
