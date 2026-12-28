#!/usr/bin/env python3
"""Facade trainer AI scoring: stock FireRed 1.1 against EarthBrown.

Build both first (make compare_firered_rev1; make fireleafdefinitive). Each ROM starts a
new game with no save file, so no existing save is read or written, and fights
one trainer battle in which every turn is one case. See facade_test.lua.

Facade does double damage when its user is poisoned, badly poisoned, burned or
paralyzed. Stock's trainer AI adds its point when the target has one of those
statuses instead, and must be seen doing so. EarthBrown must add it for the
user's status.

Every status pair runs three ways:
  viability  AI flags CHECK_VIABILITY only, moves Mega Kick then Facade, ties go
             to Mega Kick: the trainer picks Facade only if its point decides
  full       the ordinary trainer flags (CHECK_BAD_MOVE, TRY_TO_FAINT,
             CHECK_VIABILITY), moves Facade then Mega Kick, ties go to Facade
  exec       as viability, but ties go to Facade, so the move always runs and
             its damage multiplier can be read

To run the build from before the fix, keep its .gba and .elf in a folder and
pass its path without extension with --prefix. It must behave as stock does. The
default is used when the files exist:
    build/facade-test/prefix/pokefireleafdefinitive_firered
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
SITES = """BattleAI_SetupAIData BattleAI_ChooseMoveOrAction AtkCanceller_UnableToUseMove Cmd_critcalc
Cmd_adjustnormaldamage Cmd_accuracycheck""".split()
SYMBOLS = SITES + """CB2_Overworld BattleMainCB2 gMain gPlayerParty gBattleMons gBattleResources gBattleScripting
gBattlerControllerFuncs HandleInputChooseMove HandleInputChooseTarget gRngValue gBattlerByTurnOrder
gCurrentTurnActionNumber gChosenMoveByBattler gBattlerAttacker gTrainers gTrainerBattleOpponent_A
HandleAction_UseMove HandleAction_ActionFinished Cmd_damagecalc Random ZeroPlayerPartyMons ScriptGiveMon
SetMonMoveSlot FlagSet StartTrainerBattle""".split()

INVERSE = pow(1103515245, -1, 1 << 32)  # undoes ISO_RANDOMIZE1's multiplier
FACADE, MEGA_KICK = 263, 25
STATUS = {"healthy": 0, "sleep": 3, "poison": 0x08, "burn": 0x10, "freeze": 0x20, "paralysis": 0x40,
          "toxic": 0x80}
BOOSTS = {"poison", "burn", "paralysis", "toxic"}  # the statuses in Facade's battle script

# (user, target)
PAIRS = [
    ("healthy", "healthy"),
    ("healthy", "poison"), ("healthy", "burn"), ("healthy", "paralysis"), ("healthy", "toxic"),
    ("poison", "healthy"), ("burn", "healthy"), ("paralysis", "healthy"), ("toxic", "healthy"),
    ("poison", "sleep"), ("burn", "freeze"), ("paralysis", "sleep"),
    ("sleep", "healthy"), ("freeze", "healthy"), ("sleep", "burn"), ("freeze", "paralysis"),
]
# mode: (AI flags, moves, tie-break index)
MODES = {
    "viability": (2, (MEGA_KICK, FACADE), 0),
    "full": (7, (FACADE, MEGA_KICK), 0),
    "exec": (2, (MEGA_KICK, FACADE), 1),
}
CASES = [(user, target, mode) for mode in MODES for user, target in PAIRS]


def expected(kind, user, target, mode):
    """(Facade score, Mega Kick score, chosen move) for one build."""
    point = (user if kind == "fixed" else target) in BOOSTS
    # With TRY_TO_FAINT, Facade loses a point for being weaker than Mega Kick.
    facade = 100 + point - (mode == "full")
    if mode == "viability":
        chosen = FACADE if facade > 100 else MEGA_KICK
    elif mode == "full":
        chosen = FACADE if facade >= 100 else MEGA_KICK
    else:
        chosen = FACADE
    return facade, 100, chosen


def symbols(args, rom):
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
    table = {name: found[name][0] for name in SYMBOLS if len(found[name]) == 1}
    # Several controllers define the input handlers; the player's three sit together.
    anchor = max(found["HandleInputChooseTarget"])
    for name in ("HandleInputChooseTarget", "HandleInputChooseMove", "HandleInputChooseAction"):
        table[name] = min(found[name], key=lambda a: abs(a - anchor))
    duplicated = [name for name in SYMBOLS if name not in table]
    if duplicated:
        sys.exit(f"{rom}.elf has more than one of: {duplicated}")
    starts = [address for address, _ in functions]
    ranges = {name: (table[name], starts[bisect.bisect(starts, table[name])]) for name in SITES}
    return table, ranges


def parse(log):
    result = {"score": {}, "chosen": {}, "exec": {}, "hp": {}}
    if not log.exists():
        return result
    for line in log.read_text(errors="replace").splitlines():
        kind, *fields = line.split("|")
        if kind in result:
            result[kind].setdefault(int(fields[0]), []).append([int(v) for v in fields[1:]])
        else:
            result[kind] = "|".join(fields)
    return result


def judge(kind, number, seen):
    user, target, mode = CASES[number - 1]
    flags, moves, _ = MODES[mode]
    facade, strength, chosen = expected(kind, user, target, mode)
    for key in ("score", "chosen"):
        if len(seen[key].get(number, [])) != 1:
            return ["no single decision recorded"], ""
    seen_flags, first, second, *scores = seen["score"][number][0]
    by_move = dict(zip((first, second), scores))
    got = seen["chosen"][number][0][0]
    problems = []
    if seen_flags != flags or (first, second) != moves or scores[2:] != [0, 0]:
        problems.append(f"setup: flags {seen_flags}, moves {(first, second)}, scores {scores}")
    if by_move.get(FACADE) != facade:
        problems.append(f"Facade score {by_move.get(FACADE)}, wanted {facade}")
    if by_move.get(MEGA_KICK) != strength:
        problems.append(f"Mega Kick score {by_move.get(MEGA_KICK)}, wanted {strength}")
    if got != chosen:
        problems.append(f"chose move {got}, wanted {chosen}")

    multiplier = "-"
    hits = seen["exec"].get(number, [])
    blocked = user in ("sleep", "freeze")
    if blocked and hits:
        problems.append("the move ran while asleep or frozen")
    elif not blocked:
        if len(hits) != 1:
            problems.append(f"{len(hits)} damage calculations")
        else:
            multiplier, status = hits[0]
            wanted = 2 if got == FACADE and user in BOOSTS else 1
            if status != STATUS[user]:
                problems.append(f"user status {status:#x} at damage calculation")
            if multiplier != wanted:
                problems.append(f"damage multiplier {multiplier}, wanted {wanted}")
    lost = seen["hp"].get(number, [[None]])[0][0]
    name = "Facade" if got == FACADE else "Mega Kick"
    detail = (f"Facade={by_move.get(FACADE)} MegaKick={by_move.get(MEGA_KICK)} chose={name:<9} "
              f"multiplier={multiplier} hp_lost={lost}")
    return problems, detail


def run(args, work, label, rom, stub, syms):
    table, ranges = syms
    folder = work / f"run-{label}"
    shutil.rmtree(folder, ignore_errors=True)
    folder.mkdir()
    path = Path(shutil.copy(REPO / f"{rom}.gba", folder))
    log, script = folder / "run.log", work / "autorun.lua"
    cases = ",".join("{user=%d,target=%d,flags=%d,moves={%d,%d},tie=%d}"
                     % (STATUS[u], STATUS[t], MODES[m][0], *MODES[m][1], MODES[m][2]) for u, t, m in CASES)
    cfg = (f"local CFG = {{log=[[{log}]], dir=[[{folder.as_posix()}]], inverse={INVERSE}, "
           f"stub={{{','.join(map(str, stub))}}}, "
           f"sym={{{','.join(f'{k}={v}' for k, v in table.items())}}}, "
           f"sites={{{','.join('%s={%d,%d}' % (k, *v) for k, v in ranges.items())}}}, "
           f"cases={{{cases}}}}}\n")
    script.write_text(cfg + (HERE / "facade_test.lua").read_text())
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
    return parse(log), log


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--mgba", default=r"C:\mGBA-0.11.0\mGBA.exe")
    parser.add_argument("--msys", default=r"C:\msys64")
    parser.add_argument("--workdir", default=str(REPO / "build" / "facade-test"),
                        help="must be outside %%TEMP%%, or mGBA stops on a warning dialog")
    parser.add_argument("--stock", default="pokefirered_rev1")
    parser.add_argument("--fixed", default="pokefireleafdefinitive_firered")
    parser.add_argument("--prefix", help="pre-fix EarthBrown, path without extension")
    parser.add_argument("--timeout", type=int, default=600, help="seconds per mGBA run")
    args = parser.parse_args()

    work = Path(args.workdir)
    work.mkdir(parents=True, exist_ok=True)
    prefix = args.prefix
    default = "build/facade-test/prefix/pokefireleafdefinitive_firered"
    if not prefix and (REPO / f"{default}.gba").exists():
        prefix = default
    roms = {"stock": args.stock, **({"prefix": prefix} if prefix else {}), "fixed": args.fixed}
    if not prefix:
        print("no pre-fix ROM: running stock and fixed EarthBrown only")
    stub = build_stub(args, work)
    failures = {}
    for label, rom in roms.items():
        seen, log = run(args, work, label, rom, stub, symbols(args, rom))
        failed = 0
        if "error" in seen or "finished" not in seen:
            print(f"{label}: {seen.get('error', 'script did not finish')} (see {log})")
            failed += 1
        for number, (user, target, mode) in enumerate(CASES, 1):
            problems, detail = judge(label, number, seen)
            failed += bool(problems)
            verdict = "FAIL: " + "; ".join(problems) if problems else "PASS"
            print(f"{label:<6} {mode:<9} user={user:<9} target={target:<9} {detail}  {verdict}", flush=True)
        failures[label] = failed
    for label, failed in failures.items():
        print(f"{label} ({roms[label]}): {len(CASES)} cases, {failed} failure(s)")
    sys.exit(1 if any(failures.values()) else 0)


if __name__ == "__main__":
    main()
