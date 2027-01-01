#!/usr/bin/env python3
"""Disobedience side effects: stock FireRed 1.1 against EarthBrown.

Build both first (make compare_firered_rev1; make fireleafdefinitive). Each case starts a
new game with no save file, so no existing save is read or written, selects the
first move through the ordinary battle menu in a scripted wild battle, then runs
away. The fixture and roll setup are described in disobedience_test.lua.

State is read as the player's move finishes (HandleAction_ActionFinished).

A log counts as evidence only if it is complete and well formed: "started|1"
first, "end|4" and "done|1" last, exactly one "after" record between them, no
logged error and no malformed record. A log that fails this fails its own
verdict and every comparison that needs it; other cases are still judged.
replay_archive.py judges saved logs through the same verdict().

Stock is the control and is expected to show the bug: when a disobedient Pokemon
uses a random move instead, the move actually used can pick up what the selected
move's script had already set: its side effect, damage multiplier, power, type, or
ability to hit airborne and underwater targets. In each such case EarthBrown must
behave as stock does when the selected move set none of them (the "ref-*" case).
Every other case, including the "link-*" ones, must match stock exactly.

To run the build from before the fix, keep its .gba and .elf in a folder and
pass its path without extension with --prefix. It must show the bug as stock
does. The default is used when the files exist:
    build/disobedience-test/prefix/pokefireleafdefinitive_firered
"""
import argparse
import bisect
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
SITES = """IsMonDisobedient Cmd_critcalc Cmd_adjustnormaldamage Cmd_adjustnormaldamage2 Cmd_accuracycheck
Cmd_seteffectwithchance""".split()
SYMBOLS = SITES + """CB2_Overworld BattleMainCB2 gMain gPlayerParty gEnemyParty gBattleMons gBattleTypeFlags
gBattlerControllerFuncs HandleInputChooseMove gDisplayedStringBattle gRngValue gBattlerByTurnOrder
gCurrentTurnActionNumber gBattleOutcome gBattleCommunication gCurrentMove gChosenMove gCalledMove
HandleAction_UseMove HandleAction_ActionFinished Cmd_jumptocalledmove PrepareBufferDataTransfer Random
VBlankIntr VBlankCB_Battle ZeroPlayerPartyMons ScriptGiveMon SetMonData SetMonMoveSlot FlagSet
CreateScriptedWildMon StartScriptedWildBattle gBattleScripting gBattleStruct gDynamicBasePower gHitMarker""".split()

INVERSE = pow(1103515245, -1, 1 << 32)  # undoes ISO_RANDOMIZE1's multiplier
RAN = 4  # B_OUTCOME_RAN
NEUTRAL = 6  # DEFAULT_STAT_STAGE

TACKLE, DOUBLE_EDGE, POISON_STING, EMBER, SUPERPOWER, OVERHEAT = 33, 38, 40, 52, 276, 315
GUST, SURF, SPLASH, FLAIL, FACADE, ERUPTION, WEATHER_BALL = 16, 57, 150, 175, 263, 284, 311
MOVES = {TACKLE: "TACKLE", DOUBLE_EDGE: "DOUBLE-EDGE", POISON_STING: "POISON STING", EMBER: "EMBER",
         SUPERPOWER: "SUPERPOWER", OVERHEAT: "OVERHEAT", GUST: "GUST", SURF: "SURF", SPLASH: "SPLASH",
         FLAIL: "FLAIL", FACADE: "FACADE", ERUPTION: "ERUPTION", WEATHER_BALL: "WEATHER BALL"}

AFTER = """move chosen status0 status1 hp0 hp1 atk0 def0 spatk0 atk1 def1 spatk1 pp_chosen pp_other""".split()
CLEAR = (0, 1, 0, 0, 0)  # nothing pending: effect, multiplier, power, type, markers

# Fields of each record disobedience_test.lua writes. An "error" message is free text.
FIELDS = {"started": 1, "menu": 4, "msg": 2, "rand": 3, "gate": 3, "jump": 6, "hit": 5,
          "effect": 2, "after": len(AFTER), "end": 1, "done": 1}
NUMBER = re.compile(r"-?[0-9]+")
ADDRESS = re.compile(r"[0-9a-f]{8}")

# What the player's Pokemon did, and every change its turn should leave on either
# side. "0" is the attacker, "1" the foe; "recoil" and "hurt" are attacker HP loss.
# name: (selected move, move that ran or None, changes, stray changes on stock)
CASES = {
    "ref-tackle": (SPLASH, TACKLE, {}, None),
    "ref-tackle-psn": (SPLASH, TACKLE, {}, None),
    "ref-tackle-air": (SPLASH, TACKLE, {}, None),
    "ref-tackle-dive": (SPLASH, TACKLE, {}, None),
    "ref-tackle-rain": (SPLASH, TACKLE, {}, None),
    "ref-eruption": (SPLASH, ERUPTION, {}, None),
    "overheat-tackle": (OVERHEAT, TACKLE, {}, {"spatk0": -2}),
    "superpower-tackle": (SUPERPOWER, TACKLE, {}, {"atk0": -1, "def0": -1}),
    "doubleedge-tackle": (DOUBLE_EDGE, TACKLE, {}, {"recoil": True}),
    "poisonsting-tackle": (POISON_STING, TACKLE, {}, {"status1": "psn"}),
    "flail-tackle": (FLAIL, TACKLE, {}, None),
    "flail-eruption": (FLAIL, ERUPTION, {}, None),
    "facade-tackle": (FACADE, TACKLE, {}, None),
    "gust-tackle": (GUST, TACKLE, {}, None),
    "surf-tackle": (SURF, TACKLE, {}, None),
    "weatherball-tackle": (WEATHER_BALL, TACKLE, {}, None),
    "obey-overheat": (OVERHEAT, OVERHEAT, {"spatk0": -2}, None),
    "obey-poisonsting": (POISON_STING, POISON_STING, {"status1": "psn"}, None),
    "obey-gust": (GUST, GUST, {}, None),
    "replace-superpower": (OVERHEAT, SUPERPOWER, {"atk0": -1, "def0": -1}, None),
    "replace-ember": (POISON_STING, EMBER, {"status1": "brn"}, None),
    "replace-flail": (SPLASH, FLAIL, {}, None),
    "replace-facade": (SPLASH, FACADE, {}, None),
    "replace-gust": (SPLASH, GUST, {}, None),
    "replace-weatherball": (SPLASH, WEATHER_BALL, {}, None),
    "loaf": (OVERHEAT, None, {}, None),
    "self-hit": (OVERHEAT, None, {"hurt": True}, None),
    "nap": (OVERHEAT, None, {"status0": "slp"}, None),
    "link-overheat": (OVERHEAT, OVERHEAT, {"spatk0": -2}, None),
    "link-poisonsting": (POISON_STING, POISON_STING, {"status1": "psn"}, None),
    "link-gust": (GUST, GUST, {}, None),
}
# Cases where the selected move leaves something behind.
# name: (the case with nothing left behind, stock's damage compared with it)
LEAKS = {
    "overheat-tackle": ("ref-tackle", "same"),
    "superpower-tackle": ("ref-tackle", "same"),
    "doubleedge-tackle": ("ref-tackle", "same"),
    "poisonsting-tackle": ("ref-tackle", "same"),
    "flail-tackle": ("ref-tackle", "less"),
    "flail-eruption": ("ref-eruption", "less"),
    "facade-tackle": ("ref-tackle-psn", "more"),
    "gust-tackle": ("ref-tackle-air", "more"),
    "surf-tackle": ("ref-tackle-dive", "more"),
    "weatherball-tackle": ("ref-tackle-rain", "different"),
}
# The foe is out of reach, so a move without the marker misses it.
MISSES = {"ref-tackle-air", "ref-tackle-dive"}
MESSAGES = {"loaf": "loafing around", "self-hit": "hurt itself", "nap": "began to nap"}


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
    result = {"msgs": [], "rand": [], "gate": [], "jump": [], "hit": [], "effect": [], "menus": []}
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
        elif kind in ("gate", "jump", "hit", "effect"):
            result[kind].append(tuple(int(v) for v in fields))
        elif kind == "menu":
            result["menus"].append([int(v) for v in fields])
        elif kind == "after":
            result["after"] = dict(zip(AFTER, map(int, fields)))
        else:
            result[kind] = "|".join(fields)
    return result


def defects(log, label):
    """Why the log of the run named label cannot be used as evidence. The live
    runner and the saved-log judge both apply this, before parse()."""
    try:
        lines = log.read_text(errors="replace").splitlines()
    except FileNotFoundError:
        return [f"{label}: missing log: the script never ran"]
    except OSError as error:
        return [f"{label}: cannot read the log: {error.strerror}"]
    if not lines:
        return [f"{label}: empty log: the script never ran"]
    problems, found = [], {"started": [], "after": [], "end": [], "done": []}
    for number, line in enumerate(lines, 1):
        kind, *values = line.split("|")
        where = f"{label} line {number}"
        if kind == "error":
            problems.append(f"{where}: logged error: {'|'.join(values)}")
            continue
        if kind not in FIELDS:
            problems.append(f"{where}: unknown record {kind!r}")
            continue
        if kind in found:
            found[kind].append((number, values))
        if len(values) != FIELDS[kind]:
            problems.append(f"{where}: {kind} record has {len(values)} fields, wanted {FIELDS[kind]}")
            continue
        if kind == "msg":
            numbers = values[:1]
        elif kind == "rand":  # phase, caller address, forced value or "-"
            numbers = [values[0]] + ([] if values[2] == "-" else [values[2]])
            if not ADDRESS.fullmatch(values[1]):
                problems.append(f"{where}: rand caller {values[1]!r} is not an address")
        else:
            numbers = values
        if not all(map(NUMBER.fullmatch, numbers)):
            problems.append(f"{where}: {kind} record has a field that is not a number: {line!r}")
    for kind, records in found.items():
        if len(records) != 1:
            at = f" (lines {', '.join(str(n) for n, _ in records)})" if records else ""
            problems.append(f"{label}: {len(records)} {kind} records, wanted 1{at}")
    for kind, wanted in (("started", "1"), ("end", str(RAN)), ("done", "1")):
        for number, values in found[kind] if len(found[kind]) == 1 else []:
            if values != [wanted]:
                problems.append(f"{label} line {number}: {'|'.join([kind, *values])}, wanted {kind}|{wanted}")
    if any(len(records) != 1 for records in found.values()):
        return problems
    order = [records[0][0] for records in found.values()]  # started, after, end, done
    started, _, end, done = order
    if order != sorted(order):
        problems.append(f"{label}: started, after, end and done are out of order (lines {order})")
        return problems
    if started != 1:
        problems.append(f"{label} line {started}: started is not the first record")
    if done != len(lines):
        problems.append(f"{label} line {done}: done is not the last record (line {len(lines)})")
    if end != done - 1:
        problems.append(f"{label} line {end}: end is not immediately before done (line {done})")
    return problems


def move_messages(seen):
    return [text for phase, text in seen["msgs"] if phase == 1 and text]


def move_randoms(seen):
    return [name for phase, name, _ in seen["rand"] if phase == 1]


def changes(seen):
    """Everything the player's turn changed, apart from the damage it dealt."""
    after, (status0, status1, hp0, _) = seen["after"], seen["menus"][0]
    found = {key: after[key] - NEUTRAL for key in ("atk0", "def0", "spatk0", "atk1", "def1", "spatk1")
             if after[key] != NEUTRAL}
    for key, before in (("status0", status0), ("status1", status1)):
        if after[key] != before:
            found[key] = status_name(after[key])
    return found, hp0 - after["hp0"]


def judge(kind, scenario, seen):
    selected, ran, wanted, stray = CASES[scenario]
    problems = []
    if "after" not in seen or not seen["menus"]:
        return ["the move never finished"], ""
    after = seen["after"]
    wanted = dict(wanted)
    if stray and kind != "fixed":
        wanted.update(stray)
    got, lost = changes(seen)
    for key, happened in (("recoil", lost > 0), ("hurt", lost > 0)):
        if wanted.pop(key, False):
            got[key] = happened
            wanted[key] = True
    if "recoil" not in got and "hurt" not in got and lost:
        got["hp0"] = -lost
    if got != wanted:
        problems.append(f"changes {got}, wanted {wanted}")

    # Which action ran: the move globals, the message, PP and the foe's HP.
    text = " / ".join(move_messages(seen))
    used = re.findall(r"RATTATA used ([A-Z \-]+)!", text)
    if used != ([MOVES[ran]] if ran else []):
        problems.append(f"moves announced {used}, wanted {ran and MOVES[ran]}")
    dealt = seen["menus"][0][3] - after["hp1"]
    reference = LEAKS[scenario][0] if scenario in LEAKS and kind == "fixed" else scenario
    lands = bool(ran) and reference not in MISSES
    if (dealt > 0) != lands:
        problems.append(f"foe lost {dealt} HP")
    if ran and after["move"] != ran:
        problems.append(f"current move {after['move']}, wanted {ran}")
    if MESSAGES.get(scenario, "") not in text:
        problems.append(f"no '{MESSAGES[scenario]}' message: {text}")

    # The obedience path taken.
    disobeyed = selected != ran
    if ("ignored" in text) != (disobeyed and ran is not None):
        problems.append(f"ignored-orders message unexpected or missing: {text}")
    replaced = disobeyed and ran is not None
    # What the selected move set is still pending at the jump, except when fixed.
    if [j[-1] for j in seen["jump"]] != ([ran] if replaced else []):
        problems.append(f"called-move jumps {seen['jump']}")
    for jump in seen["jump"]:
        left = jump[:-1] != CLEAR
        if left != (kind != "fixed" and selected != SPLASH):
            problems.append(f"pending at the jump: {jump[:-1]}")
    rolls = [name for name in move_randoms(seen) if name == "IsMonDisobedient"]
    link = scenario.startswith("link")
    if link:
        if rolls or [g[0] for g in seen["gate"]] != [2]:
            problems.append(f"link gate: {seen['gate']}, {len(rolls)} obedience rolls")
    elif not rolls or len(seen["gate"]) != 1 or seen["gate"][0][0]:
        problems.append(f"obedience check: {seen['gate']}, {len(rolls)} rolls")

    if len(seen["menus"]) != 2 or seen.get("end") != str(RAN):
        problems.append(f"battle did not continue: {len(seen['menus'])} menus, outcome {seen.get('end')}")

    pending = "/".join(map(str, seen["jump"][0][:-1])) if seen["jump"] else "-"
    ran_name = MOVES[ran] if ran else "none"
    detail = (f"ran={ran_name} at_jump={pending} changes={got or '{}'} "
              f"foe_hp_lost={dealt} random_calls={len(move_randoms(seen))}")
    return problems, detail


def dealt(seen):
    return seen["menus"][0][3] - seen["after"]["hp1"]


def compare(kind, scenario, seen, stock):
    """EarthBrown against stock: stock's results by scenario name."""
    other = stock.get(scenario)
    reference = stock.get(LEAKS[scenario][0]) if scenario in LEAKS else other
    for result in (seen, other, reference):
        if result is None or "after" not in result:
            return ["no stock result to compare with"]
    problems = []
    if scenario in LEAKS:
        # Stock really does differ from a run with nothing left behind.
        relation = LEAKS[scenario][1]
        more, less = dealt(other) - dealt(reference), dealt(reference) - dealt(other)
        shows = {"same": more == 0 and changes(other) != changes(reference),
                 "more": more > 0, "less": less > 0, "different": more != 0}[relation]
        if not shows:
            problems.append(f"stock does not show the leak: {dealt(other)} HP against {dealt(reference)}")
    fixes = kind == "fixed" and scenario in LEAKS
    target = reference if fixes else other
    # The selected move's own PP is the only expected difference from the reference.
    skip = ("pp_chosen",) if fixes else ()
    if {k: v for k, v in seen["after"].items() if k not in skip} != \
            {k: v for k, v in target["after"].items() if k not in skip}:
        problems.append(f"state after the move differs: {seen['after']} vs {target['after']}")
    if seen["menus"] != target["menus"]:
        problems.append(f"state at the menus differs: {seen['menus']} vs {target['menus']}")
    if [r[:2] for r in seen["rand"]] != [r[:2] for r in target["rand"]]:
        problems.append(f"Random() callers differ: {move_randoms(seen)} vs {move_randoms(target)}")
    if move_messages(seen) != move_messages(target):
        problems.append(f"messages differ: {move_messages(seen)} vs {move_messages(target)}")
    for key in ("gate", "jump", "hit", "effect"):
        got, wanted = seen[key], target[key]
        if fixes and key == "gate":
            got, wanted = [g[0] for g in got], [g[0] for g in wanted]  # another move was selected
        elif kind == "fixed" and key == "jump":
            got, wanted = [j[-1] for j in got], [j[-1] for j in wanted]  # judge checks the rest
        if got != wanted:
            problems.append(f"{key} records differ: {got} vs {wanted}")
    return problems


def verdict(kind, scenario, log, functions, stock, game=None):
    """(problems, detail, records or None) for one run's log. stock maps each case
    to its stock run's records. A log that cannot be used gives no records; it
    fails its own run and every comparison that needs it."""
    def named(build, case):
        return "-".join(part for part in (build, game, case) if part)

    label, detail, seen = named(kind, scenario), "", None
    problems = defects(log, label)
    if not problems:
        try:
            seen = parse(log, functions)
            problems, detail = judge(kind, scenario, seen)
        except (KeyError, IndexError, ValueError, TypeError, OSError) as error:
            problems, seen = [f"{label}: the judge could not read the records: {error!r}"], None
    if kind != "stock":
        needed = [scenario] + ([LEAKS[scenario][0]] if scenario in LEAKS else [])
        unusable = [case for case in needed if stock.get(case) is None]
        if unusable:
            problems += [f"comparison with {named('stock', case)} could not run: that log is unusable"
                         for case in unusable]
        elif seen is not None:
            try:
                problems += compare(kind, scenario, seen, stock)
            except (KeyError, IndexError, ValueError, TypeError) as error:
                problems.append(f"{label}: the comparison could not read the records: {error!r}")
    return problems, detail, seen


def run(args, work, label, rom, scenario, stub, syms):
    """Run one case in mGBA and return its log's path."""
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
    script.write_text(cfg + (HERE / "disobedience_test.lua").read_text())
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
            while time.time() < deadline and process.poll() is None:
                if log.exists() and re.search(r"^done\|.*\n", log.read_text(errors="replace"), re.M):
                    break  # defects() decides whether the run is good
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
    return log


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--mgba", default=r"C:\mGBA-0.11.0\mGBA.exe")
    parser.add_argument("--msys", default=r"C:\msys64")
    parser.add_argument("--workdir", default=str(REPO / "build" / "disobedience-test"),
                        help="must be outside %%TEMP%%, or mGBA stops on a warning dialog")
    parser.add_argument("--stock", default="pokefirered_rev1")
    parser.add_argument("--fixed", default="pokefireleafdefinitive_firered")
    parser.add_argument("--prefix", help="pre-fix EarthBrown, path without extension")
    parser.add_argument("--scenarios", nargs="+", default=list(CASES), choices=list(CASES))
    parser.add_argument("--timeout", type=int, default=240, help="seconds per mGBA run")
    args = parser.parse_args()

    work = Path(args.workdir)
    work.mkdir(parents=True, exist_ok=True)
    prefix = args.prefix
    default = "build/disobedience-test/prefix/pokefireleafdefinitive_firered"
    if not prefix and (REPO / f"{default}.gba").exists():
        prefix = default
    # Stock comes first: the others are compared with it.
    roms = {"stock": args.stock, **({"prefix": prefix} if prefix else {}), "fixed": args.fixed}
    if not prefix:
        print("no pre-fix ROM: running stock and fixed EarthBrown only")
    stub = build_stub(args, work)
    tables = {label: symbols(args, rom) for label, rom in roms.items()}
    # A leak case also needs its reference, run first.
    references = [LEAKS[s][0] for s in args.scenarios if s in LEAKS]
    scenarios = [s for s in CASES if s in args.scenarios or s in references]
    stock, failed = {}, {label: 0 for label in roms}
    for scenario in scenarios:
        for label, rom in roms.items():
            try:
                log = run(args, work, label, rom, scenario, stub, tables[label])
            except (OSError, ValueError, KeyError, IndexError) as error:
                problems, detail = [repr(error)], ""
            else:
                problems, detail, seen = verdict(label, scenario, log, tables[label][1], stock)
                if label == "stock":
                    stock[scenario] = seen
                if seen is None:
                    problems.append(f"see {log}")
            failed[label] += bool(problems)
            outcome = "FAIL: " + "; ".join(problems) if problems else "PASS"
            print(f"{scenario:<19} {label:<6} {detail}  {outcome}", flush=True)
    for label, count in failed.items():
        print(f"{label} ({roms[label]}): {len(scenarios) - count}/{len(scenarios)} passed")
    sys.exit(1 if any(failed.values()) else 0)


if __name__ == "__main__":
    main()
