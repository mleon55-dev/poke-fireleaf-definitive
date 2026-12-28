#!/usr/bin/env python3
"""Foresight's trainer AI score: stock FireRed 1.1, pre-fix and fixed EarthBrown.

Build stock and EarthBrown first (make compare_firered_rev1; make fireleafdefinitive).
Each run starts a new game with no save file and fights a trainer battle. The
fixture, injected state and roll setup are described in foresight_ai_test.lua.

AI_CV_Foresight should read the target: Foresight lets Normal and Fighting moves
hit a Ghost, and makes accuracy ignore the target's evasion. Retail reads the
AI's own types and evasion. Stock and the pre-fix build are expected to show that.

Score of Foresight, from 100: -2 unless the read battler is a Ghost or has
evasion above stage 8 (+2). Then +2 if the roll (two rolls for a Ghost) is 80 or
more, else no change. AI_CBM_Foresight takes 10 from an identified target.

To run the build from before the fix, keep its .gba and .elf in a folder and pass
its path without extension with --prefix. Used by default when the files exist:
    build/foresight-test/prefix/pokefireleafdefinitive_firered

mGBA runs from private copies of its folder under the work directory, so that
other test runners changing the shared qt.ini do not affect this one.
"""
import argparse
import bisect
import concurrent.futures
import queue
import shutil
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
sys.path.insert(0, str(HERE.parent / "roamer"))
from run import autorun_entry, build_stub, tool  # noqa: E402

SITES = """BattleAI_SetupAIData BattleAI_ChooseMoveOrAction Cmd_if_random_less_than Cmd_accuracycheck
Cmd_critcalc Cmd_adjustnormaldamage""".split()
SYMBOLS = SITES + """CB2_Overworld BattleMainCB2 gMain gPlayerParty gBattleMons gBattleResources gActiveBattler
gBattlerControllerFuncs HandleInputChooseMove gDisplayedStringBattle gRngValue gBattlerTarget gBattlerAttacker
gCurrentMove gTrainers gTrainerBattleOpponent_A sAIScriptPtr Cmd_get_type Cmd_if_stat_level_more_than
Cmd_attackcanceler Random ZeroPlayerPartyMons ScriptGiveMon SetMonMoveSlot FlagSet StartTrainerBattle""".split()

INVERSE = pow(1103515245, -1, 1 << 32)  # undoes ISO_RANDOMIZE1's multiplier
TACKLE, SPLASH, FORESIGHT = 33, 150, 193
MOVES = (TACKLE, FORESIGHT, SPLASH)
NORMAL, GHOST = 0, 7
IDENTIFIED = 1 << 29
AI_FLAGS = 7
HIGH, LOW = 200, 0  # Foresight's rolls: add 2, or leave the score

G1 = {"t1": GHOST}
G2 = {"t2": GHOST}


def evasion(stage):
    return {"evasion": stage}


# Injected cases, one turn each. name: (state by battler, Foresight's score on
# stock and pre-fix, on fixed). Battler 0 is the player, 1 the AI.
SINGLES = {
    "plain": ({}, 98, 98),
    "target-ghost1": ({0: G1}, 98, 102),
    "target-ghost2": ({0: G2}, 98, 102),
    "target-evasion9": ({0: evasion(9)}, 98, 102),
    "target-evasion8": ({0: evasion(8)}, 98, 98),
    "user-ghost1": ({1: G1}, 102, 98),
    "user-ghost2": ({1: G2}, 102, 98),
    "user-evasion9": ({1: evasion(9)}, 102, 98),
    "user-evasion8": ({1: evasion(8)}, 98, 98),
    "both-ghost": ({0: G1, 1: G1}, 102, 102),
    "ghost-low-roll": ({0: G1}, 98, 100),
    "evasion-low-roll": ({0: evasion(9)}, 98, 100),
    # The bad move check, which already reads the target, is unchanged.
    "identified": ({0: {"identified": True}}, 88, 88),
    "identified-ghost": ({0: {"t1": GHOST, "identified": True}}, 88, 92),
}

# Doubles, one turn. Battlers 0 and 2 are the player's, 1 and 3 the AI's.
# name: (state by battler, target both AI battlers pick, stock scores of battlers
# 1 and 3, fixed scores)
DOUBLES = {
    "double-aim0-ghost0": ({0: G1}, 0, (98, 98), (102, 102)),
    "double-aim2-ghost0": ({0: G1}, 2, (98, 98), (98, 98)),
    "double-aim2-ghost2": ({2: G1}, 2, (98, 98), (102, 102)),
    "double-aim0-ghost2": ({2: G1}, 0, (98, 98), (98, 98)),
    "double-aim2-evasion2": ({2: evasion(9)}, 2, (98, 98), (102, 102)),
    "double-aim0-evasion2": ({2: evasion(9)}, 0, (98, 98), (98, 98)),
    "double-user1-ghost": ({1: G1}, 0, (102, 98), (98, 98)),
    "double-user3-ghost": ({3: G1}, 2, (98, 102), (98, 98)),
}

# Nothing injected. name: (AI species, player species, player's move slot each
# turn, stock expectations, fixed expectations). Each expectation is (Tackle,
# Foresight, move run) for every turn.
NATURAL = {
    # Haunter is a Ghost. Once identified, Tackle can hit it.
    "natural-haunter": ("raticate", "haunter", [0, 0],
                        [(90, 98, SPLASH), (90, 98, SPLASH)],
                        [(90, 102, FORESIGHT), (100, 92, TACKLE)]),
    # The player uses Double Team three times: stage 9 from the fourth turn.
    "natural-evasion": ("raticate", "snorlax", [1, 1, 1, 0, 0],
                        [(100, 98, TACKLE)] * 5,
                        [(100, 98, TACKLE)] * 3 + [(100, 102, FORESIGHT), (100, 92, TACKLE)]),
    # A Ghost AI against a Normal player: only retail wants Foresight.
    "natural-user-ghost": ("gastly", "snorlax", [0],
                           [(100, 102, FORESIGHT)],
                           [(100, 98, TACKLE)]),
}
CASES = list(SINGLES) + list(DOUBLES) + list(NATURAL)


def symbols(args, path):
    text = subprocess.run([tool(args, "nm"), "-n", str(path)], check=True, capture_output=True, text=True).stdout
    found, functions = {}, []
    for parts in (line.split() for line in text.splitlines()):
        if len(parts) == 3:
            found.setdefault(parts[2], set()).add(int(parts[0], 16))
            if parts[1] in "tT" and parts[0].startswith("08"):
                functions.append(int(parts[0], 16))
    # Several controllers define the input handlers: take the player's pair.
    anchor = max(found["HandleInputChooseTarget"])
    for name in ("HandleInputChooseMove", "HandleInputChooseAction"):
        found[name] = {min(found[name], key=lambda a: abs(a - anchor))}
    names = SYMBOLS + ["HandleInputChooseAction"]
    bad = [name for name in names if len(found.get(name, ())) != 1]
    if bad:
        sys.exit(f"{path} is missing or repeats symbols: {bad}")
    table = {name: min(found[name]) for name in names}
    ranges = {name: (table[name], functions[bisect.bisect(functions, table[name])]) for name in SITES}
    return table, ranges


def lua(value):
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, dict):
        return "{" + ",".join(f"[ {lua(k)} ]={lua(v)}" for k, v in value.items()) + "}"  # "[[" opens a string
    if isinstance(value, (list, tuple)):
        return "{" + ",".join(map(lua, value)) + "}"
    if isinstance(value, str):
        return f"[==[{value}]==]"
    return str(value)


def config(scenario):
    cfg = {"scenario": scenario, "doubles": False, "foe": "raticate", "player": "snorlax",
           "moves": [0], "aim": 0, "roll": LOW if scenario.endswith("low-roll") else HIGH}
    if scenario in SINGLES:
        cfg["inject"] = SINGLES[scenario][0]
    elif scenario in DOUBLES:
        cfg.update(inject=DOUBLES[scenario][0], aim=DOUBLES[scenario][1], doubles=True)
    else:
        cfg["foe"], cfg["player"], cfg["moves"] = NATURAL[scenario][:3]
    return cfg


def parse(log):
    result = {"flags": [], "read": [], "roll": [], "state": [], "score": [], "cancel": [], "msg": [], "menu": []}
    if not log.exists():
        return result
    for line in log.read_text(errors="replace").splitlines():
        kind, *fields = line.split("|")
        if kind in result:
            result[kind].append([int(v) if v.lstrip("-").isdigit() else v for v in fields])
        else:
            result[kind] = "|".join(fields)
    return result


def numbers(text):
    return tuple(int(v) for v in text.split(","))


def check_decision(kind, seen, turn, battler, target, tackle, foresight, move):
    """One AI battler's decision on one turn, and the move it then ran."""
    key = [turn, battler]
    problems = []
    state = [row for row in seen["state"] if row[:2] == key]
    score = [row for row in seen["score"] if row[:2] == key]
    if len(state) != 1 or len(score) != 1:
        return [f"turn {turn} battler {battler}: {len(score)} decisions recorded"], ""
    at, user, foe = state[0][2], numbers(state[0][3]), numbers(state[0][4])
    scores = score[0][2:5]
    if at != target:
        problems.append(f"target {at}, wanted {target}")
    if scores != [tackle, foresight, SPLASH_SCORE]:
        problems.append(f"turn {turn} scores {scores}, wanted {[tackle, foresight, SPLASH_SCORE]}")
    if [row[2] for row in seen["flags"] if row[:2] == key] != [AI_FLAGS]:
        problems.append(f"aiFlags {seen['flags']}")

    # Which battler the rule read, from the operand of each command.
    reads = [row[2:6] for row in seen["read"] if row[:2] == key]
    read_at = at if kind == "fixed" else battler
    wanted_battlers = {row[2] for row in reads}
    if not reads or wanted_battlers != {read_at}:
        problems.append(f"turn {turn} rule read battler(s) {sorted(wanted_battlers)}, wanted {read_at}")
    operands = {(command, operand) for command, operand, *_ in reads}
    allowed = ({("get_type", 0), ("get_type", 2), ("if_stat_level_more_than", 0)} if kind == "fixed"
               else {("get_type", 1), ("get_type", 3), ("if_stat_level_more_than", 1)})
    if not operands <= allowed:
        problems.append(f"operands {sorted(operands)}")

    # The number of rolls shows the branch taken: Ghost 2 (1 if the first one
    # leaves the score), evasion 1, neither 0.
    values = user if kind != "fixed" else foe
    high = foresight - (100 - (10 if foe[3] & IDENTIFIED else 0)) == 2
    if GHOST in values[:2]:
        wanted_rolls = 2 if high else 1
    else:
        wanted_rolls = 1 if values[2] > 8 else 0
    rolls = sum(row == key for row in seen["roll"])
    if rolls != wanted_rolls:
        problems.append(f"turn {turn} {rolls} rolls, wanted {wanted_rolls}")

    ran = [row[2:4] for row in seen["cancel"] if row[:2] == key]
    if [r[0] for r in ran] != [move]:
        problems.append(f"turn {turn} battler {battler} ran {ran}, wanted move {move}")
    detail = (f"t{turn} b{battler}>b{at} user={user[:3]} target={foe[:3]} read=b{read_at} "
              f"tackle={scores[0]} foresight={scores[1]} splash={scores[2]} rolls={rolls} "
              f"ran={ran[0][0] if ran else '-'}")
    return problems, detail


SPLASH_SCORE = 100


def judge(kind, scenario, seen):
    cfg = config(scenario)
    problems, details = [], []

    def decision(*args):
        found, detail = check_decision(kind, seen, *args)
        problems.extend(found)
        details.append(detail)

    if scenario in SINGLES:
        state, stock, fixed = SINGLES[scenario]
        foresight = fixed if kind == "fixed" else stock
        # CheckBadMove's own reading of the target, the same on every build.
        foe = state.get(0, {})
        ghost = GHOST in (foe.get("t1"), foe.get("t2"))
        tackle = 90 if ghost and not foe.get("identified") else 100
        move = choose(tackle, foresight)
        decision(1, 1, 0, tackle, foresight, move)
        if not problems:
            problems += check_executed(seen, 1, move, 0, bool(foe.get("identified")))
    elif scenario in DOUBLES:
        state, aim, stock, fixed = DOUBLES[scenario]
        foe = state.get(aim, {})
        tackle = 90 if GHOST in (foe.get("t1"), foe.get("t2")) else 100
        for battler, foresight in zip((1, 3), fixed if kind == "fixed" else stock):
            decision(1, battler, aim, tackle, foresight, choose(tackle, foresight))
    else:
        turns = NATURAL[scenario][4 if kind == "fixed" else 3]
        for turn, (tackle, foresight, move) in enumerate(turns, 1):
            decision(turn, 1, 0, tackle, foresight, move)
        if len(seen["menu"]) != len(cfg["moves"]):
            problems.append(f"{len(seen['menu'])} turns finished")
        elif not problems:
            used = [move for _, _, move in turns]
            identified = [bool(row[1] & IDENTIFIED) for row in seen["menu"]]
            wanted = [FORESIGHT in used[:i + 1] for i in range(len(used))]
            if identified != wanted:
                problems.append(f"identified after each turn {identified}, wanted {wanted}")
            messages = sum("identified" in str(row[1]) for row in seen["msg"])
            if messages != used.count(FORESIGHT):
                problems.append(f"{messages} 'identified' messages")
            if scenario == "natural-haunter":
                # Tackle never hurts the AI's side, so any loss is the player's.
                hp = [row[3] for row in seen["menu"]]
                if (hp[0] != hp[1]) != (kind == "fixed"):
                    problems.append(f"player HP after each turn {hp}")
                details.append(f"player HP after turns: {hp}")
    return problems, "; ".join(filter(None, details))


def choose(tackle, foresight):
    """The first of the highest scores: the tie break is forced to 0."""
    scores = (tackle, foresight, SPLASH_SCORE)
    return MOVES[scores.index(max(scores))]


def check_executed(seen, turn, move, target, was_identified):
    """A chosen Foresight runs its normal script."""
    if len(seen["menu"]) != turn:
        return ["the turn never finished"]
    identified = bool(seen["menu"][-1][1 + target // 2] & IDENTIFIED)
    message = any("identified" in str(row[1]) for row in seen["msg"])
    used = move == FORESIGHT
    problems = []
    if identified != (used or was_identified):
        problems.append(f"target identified={identified} after move {move}")
    if message != (used and not was_identified):
        problems.append(f"'identified' message={message} after move {move}")
    return problems


def run(args, work, mgbas, label, scenario, stub, roms):
    path, (table, ranges) = roms[label]
    folder = work / f"{label}-{scenario}"
    shutil.rmtree(folder, ignore_errors=True)
    folder.mkdir()
    rom = Path(shutil.copy(path, folder))
    log, script = folder / "run.log", folder / "autorun.lua"
    cfg = config(scenario)
    cfg.update(log=str(log), dir=folder.as_posix(), stub=list(stub), inverse=INVERSE)
    text = ",".join(f"{k}={lua(v)}" for k, v in cfg.items())
    text += ",sym={" + ",".join(f"{k}={v}" for k, v in table.items()) + "}"
    text += ",sites={" + ",".join(f"{k}={{{a},{b}}}" for k, (a, b) in ranges.items()) + "}"
    script.write_text(f"local CFG = {{{text}}}\n" + (HERE / "foresight_ai_test.lua").read_text())
    mgba = mgbas.get()
    try:
        (mgba.parent / "qt.ini").write_text(autorun_entry(script))
        command = [str(mgba)]
        for option in ("videoSync=0", "audioSync=0", "mute=1", "fpsTarget=600"):
            command += ["-C", option]
        process = subprocess.Popen(command + [str(rom)])
        try:
            deadline = time.time() + args.timeout
            while time.time() < deadline and process.poll() is None and "done" not in parse(log):
                time.sleep(0.5)
        finally:
            if process.poll() is None:
                process.kill()  # only the mGBA process started here
                process.wait()
    finally:
        mgbas.put(mgba)
    seen = parse(log)
    if "error" in seen or "done" not in seen:
        reason = seen.get("error") or ("script ran but did not finish" if "started" in seen else "script never ran")
        return [f"{reason} (see {log})"], "", None
    problems, detail = judge(label, scenario, seen)
    return problems, detail, seen


def unrelated(seen):
    """What the fix must not change on the decision turn: the other moves' scores."""
    return [(row[1], row[2], row[4]) for row in seen["score"] if row[0] == 1]


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--mgba", default=r"C:\mGBA-0.11.0\mGBA.exe")
    parser.add_argument("--msys", default=r"C:\msys64")
    parser.add_argument("--workdir", default=str(REPO / "build" / "foresight-test"),
                        help="must be outside %%TEMP%%, or mGBA stops on a warning dialog")
    parser.add_argument("--stock", default="pokefirered_rev1")
    parser.add_argument("--fixed", default="pokefireleafdefinitive_firered")
    parser.add_argument("--prefix", help="pre-fix EarthBrown, path without extension")
    parser.add_argument("--scenarios", nargs="+", default=CASES, choices=CASES)
    parser.add_argument("--jobs", type=int, default=3, help="mGBA instances at once")
    parser.add_argument("--timeout", type=int, default=300, help="seconds per mGBA run")
    args = parser.parse_args()

    work = Path(args.workdir)
    work.mkdir(parents=True, exist_ok=True)
    prefix = args.prefix
    default = "build/foresight-test/prefix/pokefireleafdefinitive_firered"
    if not prefix and (REPO / f"{default}.gba").exists():
        prefix = default
    names = {"stock": args.stock, **({"prefix": prefix} if prefix else {}), "fixed": args.fixed}
    if not prefix:
        print("no pre-fix ROM: running stock and fixed EarthBrown only")
    stub = build_stub(args, work)
    # Snapshot each ROM and its symbols, so a rebuild cannot change a run midway.
    roms = {}
    for label, name in names.items():
        folder = work / "roms" / label
        folder.mkdir(parents=True, exist_ok=True)
        gba = Path(shutil.copy(REPO / f"{name}.gba", folder))
        elf = Path(shutil.copy(REPO / f"{name}.elf", folder))
        roms[label] = (gba, symbols(args, elf))
    mgbas = queue.Queue()
    source = Path(args.mgba).parent
    for i in range(args.jobs):
        copy = work / f"mgba-{i}"
        if not copy.exists():
            shutil.copytree(source, copy, ignore=shutil.ignore_patterns("qt.ini", "library.sqlite3"))
        if not (copy / "portable.ini").exists():
            sys.exit(f"{copy} is not portable: mGBA would use the user's settings")
        mgbas.put(copy / Path(args.mgba).name)

    failed, results = {label: 0 for label in roms}, {}
    with concurrent.futures.ThreadPoolExecutor(args.jobs) as pool:
        futures = {(scenario, label): pool.submit(run, args, work, mgbas, label, scenario, stub, roms)
                   for scenario in args.scenarios for label in roms}
        for (scenario, label), future in futures.items():
            try:
                problems, detail, seen = future.result()
            except (OSError, ValueError, KeyError, IndexError) as error:
                problems, detail, seen = [repr(error)], "", None
            results[scenario, label] = seen
            stock = results.get((scenario, "stock"))
            if label != "stock" and seen and stock and unrelated(seen) != unrelated(stock):
                problems.append(f"other moves' scores differ from stock: {unrelated(seen)} vs {unrelated(stock)}")
            failed[label] += bool(problems)
            verdict = "FAIL: " + "; ".join(problems) if problems else "PASS"
            print(f"{scenario:<21} {label:<6} {detail}  {verdict}", flush=True)
    for label, count in failed.items():
        print(f"{label} ({names[label]}): {len(args.scenarios) - count}/{len(args.scenarios)} passed")
    sys.exit(1 if any(failed.values()) else 0)


if __name__ == "__main__":
    main()
