#!/usr/bin/env python3
"""Trainer AI and the player's Ability after a foe's Intimidate.

Intimidate is checked with battler 0 as its argument, so stock records it as the
player side's Ability when a foe activates it. The AI then no longer avoids a
move the player's Pokemon absorbs. Build both first (make compare_firered_rev1;
make fireleafdefinitive). Each run starts a new game with no save file, so no
existing save is read or written. The fixtures, the state written and the
controlled RNG are described in intimidate_ai_test.lua.

Every foe that scores has the move under test and Dream Eater, which is always
-8 against an awake target (92). A move the AI knows is absorbed is -12 (88),
and one it knows Levitate or Wonder Guard stops is -10 (90), so the choice
between the two changes without a tie. The type-effectiveness command does not
apply Levitate or Wonder Guard, so those rules rest on the Ability too.

--retail is the control and is judged against the old behavior. --fixed is judged
against the new behavior. --prefix is a Definitive build from before the fix: it
is judged against the new behavior and must FAIL exactly where retail differs,
with the retail values. A case with other values prints WRONG.

A session's log must hold exactly one "started|1", first, exactly one "done|1",
last, and no logged error. Each row it names must be one of the session's, named
once; every decide must be inside a row and before "done"; a battler has at most
one "chosen" in a row; and decide, chosen and mon records must have all their
fields, as numbers, with a battler as the target.
Otherwise it is invalid and the exit code is nonzero, whatever its rows show.
Every decision's target is judged too.

--replay judges the logs already in a --workdir the same way, for all three
builds of one --game, without starting or writing anything. controls.py damages
copies of such logs and requires each to fail.

mGBA is copied into the work folder and run from there.
"""
import argparse
import bisect
import hashlib
import json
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

SITES = "BattleAI_SetupAIData BattleAI_ChooseMoveOrAction Cmd_get_ability Cmd_if_random_less_than".split()
SYMBOLS = SITES + """CB2_Overworld BattleMainCB2 gMain gPlayerParty gBattleMons gBattleResources gBattlerTarget
gActiveBattler gChosenMoveByBattler gDisplayedStringBattle gBattlerControllerFuncs HandleInputChooseMove
gRngValue gTrainers gTrainerBattleOpponent_A Random ZeroPlayerPartyMons ScriptGiveMon SetMonMoveSlot FlagSet
StartTrainerBattle""".split()
INVERSE = pow(1103515245, -1, 1 << 32)  # undoes ISO_RANDOMIZE1's multiplier
SCRATCH = 0x0203FC00  # mailbox, stub and trainer party, up to the end of EWRAM

BLASTOISE, RATTATA, WEEZING, GYARADOS, VAPOREON, JOLTEON, FLAREON, PORYGON = 9, 19, 110, 130, 134, 135, 136, 137
SHEDINJA = 303
SURF, FLAMETHROWER, THUNDERBOLT, EARTHQUAKE, DREAM_EATER, SPLASH = 57, 53, 85, 89, 138, 150
VOLT_ABSORB, WATER_ABSORB, FLASH_FIRE, INTIMIDATE, LEVITATE = 10, 11, 18, 22, 26
WONDER_GUARD = 25
POISON, BUG, GHOST, FIRE, ELECTRIC = 3, 6, 7, 10, 13
ATTACK_NORMAL, ATTACK_LOWERED = 6, 5
NUMERIC = {kind: fields.split() for kind, fields in (  # the records whose fields are all numbers
    ("decide", "battler score0 score1 score2 score3 target player-history foe-history"),
    ("chosen", "battler move"), ("mon", "battler species ability attack"))}
LABELS = ("retail", "prefix", "fixed")
NAME = {SURF: "Surf", FLAMETHROWER: "Flamethrower", THUNDERBOLT: "Thunderbolt", EARTHQUAKE: "Earthquake",
        DREAM_EATER: "DreamEater", SPLASH: "Splash"}

USED = [100, 92]     # the absorbed move is not penalized and chosen
AVOIDED = [88, 92]   # -12: Dream Eater is chosen
STOPPED = [90, 92]   # -10: Dream Eater is chosen


def expect(moves, scores, history):
    """One AI battler at one decision: its two scores, its choice and the history."""
    return dict(moves=moves, scores=scores, chosen=moves[scores.index(max(scores))], history=history)


def blocked(move, ability, scores=AVOIDED):
    """A move into an Ability that stops it: retail uses it, Definitive does not."""
    moves = [move, DREAM_EATER]
    return dict(retail={1: expect(moves, USED, INTIMIDATE)}, fixed={1: expect(moves, scores, 0)},
                ability={0: ability})


def same(move, scores, history, ability):
    """A control that every build must score alike."""
    values = {1: expect([move, DREAM_EATER], scores, history)}
    return dict(retail=values, fixed=values, ability={0: ability})


def row(name, spec, **extra):
    return dict(name=name, **spec, **extra)


def written(move, species, ability, types):
    """The AI's moves and the player's Pokemon, written after Intimidate."""
    return {"mons": {1: {"moves": [move, DREAM_EATER]},
                     0: {"species": species, "ability": ability, "types": types}}}


def foe(species, moves, level=30):
    return (species, level, moves)


SURFER = [foe(GYARADOS, [SURF, DREAM_EATER])]
TARGET_ON_FIELD = [(VAPOREON, 50, [SPLASH])]

SESSIONS = {
    # Singles. Gyarados has only Intimidate; each target has only one Ability.
    "singles": dict(trainer=89, players=TARGET_ON_FIELD, foes=SURFER, lowered=[0], rows=[
        row("water-absorb", blocked(SURF, WATER_ABSORB)),  # nothing written
        row("water-absorb-unforced", blocked(SURF, WATER_ABSORB), unforced=True),
        row("volt-absorb", blocked(THUNDERBOLT, VOLT_ABSORB),
            **written(THUNDERBOLT, JOLTEON, VOLT_ABSORB, [ELECTRIC, ELECTRIC])),
        row("flash-fire", blocked(FLAMETHROWER, FLASH_FIRE),
            **written(FLAMETHROWER, FLAREON, FLASH_FIRE, [FIRE, FIRE])),
        row("levitate", blocked(EARTHQUAKE, LEVITATE, STOPPED),
            **written(EARTHQUAKE, WEEZING, LEVITATE, [POISON, POISON])),
        row("wonder-guard", blocked(SURF, WONDER_GUARD, STOPPED),
            **written(SURF, SHEDINJA, WONDER_GUARD, [BUG, GHOST])),
    ]),
    # The foe's Intimidate user comes in after its lead faints.
    "switchin": dict(trainer=89, players=[(VAPOREON, 50, [SURF])], switchin=True,
                     foes=[foe(RATTATA, [SPLASH], 3), foe(GYARADOS, [SURF, DREAM_EATER])], rows=[
        row("switchin-before", dict(retail={1: dict(moves=[SPLASH], scores=[100], chosen=SPLASH, history=0)},
                                    fixed={1: dict(moves=[SPLASH], scores=[100], chosen=SPLASH, history=0)},
                                    ability={0: WATER_ABSORB}, attack=ATTACK_NORMAL)),
        row("switchin-after", blocked(SURF, WATER_ABSORB)),
    ]),
    # The player's Intimidate is the player side's Ability and stays recorded.
    "player-intimidate": dict(trainer=89, players=[(GYARADOS, 50, [SPLASH])], foes=[foe(BLASTOISE, [SURF, DREAM_EATER])],
                              lowered=[1], rows=[row("player-intimidate", same(SURF, USED, INTIMIDATE, INTIMIDATE))]),
    # A foe's Trace copies the player's Ability, so recording it was already right.
    "trace": dict(trainer=89, players=TARGET_ON_FIELD, foes=[foe(PORYGON, [SURF, DREAM_EATER])], lowered=[], rows=[
        row("foe-trace", same(SURF, AVOIDED, WATER_ABSORB, WATER_ABSORB))]),
    # Doubles: Gyarados (battler 1) and Blastoise (battler 3), which has no
    # Intimidate, both score against one player battler.
    "doubles": dict(trainer=484, double=True, lowered=[0, 2],
                    players=[(VAPOREON, 50, [SPLASH]), (JOLTEON, 50, [SPLASH])],
                    foes=[foe(GYARADOS, [SURF, DREAM_EATER]), foe(BLASTOISE, [SURF, DREAM_EATER])], rows=[
        row("doubles-left-water-absorb", dict(
            retail={b: expect([SURF, DREAM_EATER], USED, INTIMIDATE) for b in (1, 3)},
            fixed={b: expect([SURF, DREAM_EATER], AVOIDED, 0) for b in (1, 3)},
            ability={0: WATER_ABSORB, 2: VOLT_ABSORB}), target=0),
        row("doubles-right-volt-absorb", dict(
            retail={b: expect([THUNDERBOLT, DREAM_EATER], USED, INTIMIDATE) for b in (1, 3)},
            fixed={b: expect([THUNDERBOLT, DREAM_EATER], AVOIDED, 0) for b in (1, 3)},
            ability={0: WATER_ABSORB, 2: VOLT_ABSORB}), target=2,
            mons={b: {"moves": [THUNDERBOLT, DREAM_EATER]} for b in (1, 3)}),
    ]),
}


def cases():
    return [(session, spec["name"]) for session, data in SESSIONS.items() for spec in data["rows"]]


def lua(value):
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return str(value)
    if isinstance(value, str):
        return json.dumps(value)  # a Lua string literal for the ASCII used here
    if isinstance(value, dict):
        return "{" + ",".join(f"[{lua(k)}]={lua(v)}" for k, v in value.items()) + "}"
    return "{" + ",".join(lua(v) for v in value) + "}"


def symbols(args, rom):
    text = subprocess.run([tool(args, "nm"), "-n", "-S", f"{rom}.elf"], check=True,
                          capture_output=True, text=True).stdout
    found, functions, ewram_end = {}, [], 0
    for parts in (line.split() for line in text.splitlines()):
        if len(parts) < 3:
            continue
        address, kind, name = int(parts[0], 16), parts[-2], parts[-1]
        found.setdefault(name, []).append(address)
        if kind in "tT" and address >= 0x08000000:
            functions.append(address)
        if 0x02000000 <= address < 0x02040000:
            ewram_end = max(ewram_end, address + (int(parts[1], 16) if len(parts) == 4 else 0))
    if ewram_end > SCRATCH:
        sys.exit(f"{rom}.elf uses EWRAM up to {ewram_end:#010x}, into the test scratch range")
    missing = set(SYMBOLS + ["HandleInputChooseAction"]) - set(found)
    if missing:
        sys.exit(f"{rom}.elf is missing symbols: {sorted(missing)}")
    if found["gMain"] != [0x030030F0]:
        sys.exit(f"{rom}.elf: gMain moved, and tests/roamer/stub.s has its address")
    # Several controllers define the input handlers; the player's sit together.
    anchor = min(found["HandleInputChooseAction"])
    table = {name: found[name][0] for name in SYMBOLS if len(found[name]) == 1}
    table["HandleInputChooseAction"] = anchor
    table["HandleInputChooseMove"] = min(found["HandleInputChooseMove"], key=lambda a: abs(a - anchor))
    duplicated = [name for name in SYMBOLS if name not in table]
    if duplicated:
        sys.exit(f"{rom}.elf has more than one of: {duplicated}")
    ranges = {name: [table[name], functions[bisect.bisect(functions, table[name])]] for name in SITES}
    return table, ranges


def records(log):
    """The log's lines, or None without a log."""
    return log.read_text(errors="replace").splitlines() if log.exists() else None


def log_problems(lines):
    """What makes a session's log invalid, however its rows read."""
    if lines is None:
        return ["no log"]
    problems = []
    kinds = [line.split("|")[0] for line in lines]
    for kind, place, index in (("started", "first", 0), ("done", "last", len(lines) - 1)):
        found = [i for i, other in enumerate(kinds) if other == kind]
        if len(found) != 1:
            problems.append(f"{len(found)} {kind} markers, wanted 1")
            continue
        if lines[found[0]] != f"{kind}|1":
            problems.append(f"{lines[found[0]]!r} is not {kind}|1")
        if found[0] != index:
            problems.append(f"{kind} marker is record {found[0] + 1} of {len(lines)}, wanted {place}")
    return problems + [f"logged {line!r}" for line, kind in zip(lines, kinds) if kind == "error"]


def malformed(kind, fields):
    """Why a numeric record cannot be read, or None."""
    names = NUMERIC[kind]
    if len(fields) != len(names):
        return f"{kind} has {len(fields)} fields, wanted {len(names)}"
    for name, value in zip(names, fields):
        if not re.fullmatch("[0-9]{1,9}", value):
            return f"{kind} {name} {value!r} is not a number"
    if kind == "decide" and int(fields[names.index("target")]) > 3:
        return f"decide target {fields[names.index('target')]!r} is not a battler"
    return None


def parse(lines, names):
    """Rows by name, each with its records, and the records that make the log
    invalid. Those are never read into a row."""
    rows, current, row, done, problems = {}, None, None, False, []
    chose = set()  # the battlers with a "chosen" since the last "row"
    for number, line in enumerate(lines or [], 1):
        kind, *fields = line.split("|")
        why = malformed(kind, fields) if kind in NUMERIC else None
        if kind == "row":
            row = fields[0] if len(fields) == 1 and fields[0] in names else None
            done, chose = False, set()
            if row is None:
                why = "not a row of this session"
            elif row in rows:
                why = "duplicate row"
                    # A repeat adds to the first one's records, so neither's targets are lost.
            current = None if row is None else rows.setdefault(
                row, dict(decide={}, targets=[], chosen={}, mons={}, msgs=[]))
        elif kind == "done":
            done = True
        elif kind == "decide" and (current is None or done):
            why = "decide outside an active row"
        elif kind == "chosen" and current is not None and not why:
            if int(fields[0]) in chose:
                why = "duplicate chosen"
            chose.add(int(fields[0]))
        if why:
            place = f"row {row}" if row and not done else "no active row"
            problems.append(f"record {number} ({place}): {why}: {line!r}")
        if current is None or why:
            continue
        if kind == "decide":
            battler, *scores, target, player, foes = (int(v) for v in fields)
            current["decide"].setdefault(battler, dict(scores=scores, target=target, history=player, foes=foes))
            current["targets"].append((battler, target))
        elif kind == "chosen":
            current["chosen"].setdefault(int(fields[0]), int(fields[1]))  # a repeated row's first stays
        elif kind == "mon":
            battler, species, ability, attack = (int(v) for v in fields)
            current["mons"].setdefault(battler, dict(species=species, ability=ability, attack=attack))
        elif kind == "msg":
            current["msgs"].append("|".join(fields))
    return rows, problems


def judge(data, spec, which, seen):
    """One row against the "retail" or "fixed" expectation: problems."""
    # Every logged decision, not only each battler's first. A singles row has no
    # "target": the only one is the player's Pokemon, battler 0.
    target = spec.get("target", 0)
    problems = [f"b{battler} target {got}, wanted {target}" for battler, got in seen["targets"] if got != target]
    for battler, want in spec[which].items():
        decision = seen["decide"].get(battler)
        if not decision:
            return problems + [f"battler {battler} made no decision"]
        count = len(want["moves"])
        if decision["scores"][:count] != want["scores"] or any(decision["scores"][count:]) and count == 2:
            problems.append(f"b{battler} scores {decision['scores']}, wanted {want['scores']}")
        if seen["chosen"].get(battler) != want["chosen"]:
            problems.append(f"b{battler} chose {NAME.get(seen['chosen'].get(battler))}, wanted {NAME[want['chosen']]}")
        if decision["history"] != want["history"]:
            problems.append(f"b{battler} player-side history {decision['history']}, wanted {want['history']}")
        if decision["foes"] != 0:
            problems.append(f"b{battler} foe-side history {decision['foes']}, wanted 0")
    for battler, ability in spec["ability"].items():
        if seen["mons"].get(battler, {}).get("ability") != ability:
            problems.append(f"battler {battler} Ability {seen['mons'].get(battler)}, wanted {ability}")
    # Intimidate must really have activated on the side it should.
    lowered = data.get("lowered", [0])
    for battler in ([0, 2] if data.get("double") else [0, 1]):
        stage = spec.get("attack", ATTACK_LOWERED if battler in lowered else ATTACK_NORMAL)
        if data.get("switchin") and battler != 0:
            continue
        if seen["mons"].get(battler, {}).get("attack") != stage:
            problems.append(f"battler {battler} Attack stage {seen['mons'].get(battler)}, wanted {stage}")
    return problems


def describe(spec, seen):
    parts = []
    for battler in sorted(spec["fixed"]):
        decision = seen["decide"].get(battler)
        if decision:
            moves = spec["fixed"][battler]["moves"]
            shown = " ".join(f"{NAME[m]}={decision['scores'][i]}" for i, m in enumerate(moves))
            parts.append(f"b{battler}[{shown} chose={NAME.get(seen['chosen'].get(battler), '?')} "
                         f"target={decision['target']} history={decision['history']}]")
    return " ".join(parts)


def validate(data, label, log):
    """One session's log, live or archived: what makes the log itself invalid, and
    (name, detail, problems, result, whether expected) for each of its rows."""
    lines = records(log)
    (rows, broken), verdicts = parse(lines, [spec["name"] for spec in data["rows"]]), []
    for spec in data["rows"]:
        name, record = spec["name"], rows.get(spec["name"])
        if record is None:
            problems, detail, result = ["not run"], "", "WRONG"
        else:
            problems = judge(data, spec, "retail" if label == "retail" else "fixed", record)
            detail = describe(spec, record)
            result = "FAIL" if problems else "PASS"
            if label == "prefix":
                old = judge(data, spec, "retail", record)
                if old:
                    problems, result = old, "WRONG"
        wanted = "FAIL" if label == "prefix" and spec["retail"] != spec["fixed"] else "PASS"
        verdicts.append((name, detail, problems, result, result == wanted))
    return log_problems(lines) + broken, verdicts


def report(game, session, label, log):
    """Validate and print one session: (verdicts, unexpected ones, invalid logs)."""
    invalid, verdicts = validate(SESSIONS[session], label, log)
    if invalid:
        print(f"{label}-{game} {session}: invalid log: {'; '.join(invalid)} (see {log})")
    for name, detail, problems, result, _ in verdicts:
        why = f" ({'; '.join(problems)})" if problems else ""
        print(f"{name} {label}-{game} {detail}{why} {result}", flush=True)
    return len(verdicts), sum(not verdict[-1] for verdict in verdicts), bool(invalid)


def finish(counts):
    total, unexpected, invalid = (sum(column) for column in zip(*counts))
    print(f"{total - unexpected}/{total} verdicts as expected")
    if invalid:
        print(f"{invalid} invalid logs")
    sys.exit(1 if unexpected or invalid else 0)


def run(args, work, mgba, label, rom, session, stub, syms):
    sym, ranges = syms
    folder = work / f"{label}-{session}"
    shutil.rmtree(folder, ignore_errors=True)
    folder.mkdir()
    path = Path(shutil.copy(f"{rom}.gba", folder))
    log, script = folder / "run.log", folder / "autorun.lua"
    data = SESSIONS[session]
    rows = [{k: v for k, v in spec.items() if k in ("name", "mons", "target", "unforced")} for spec in data["rows"]]
    member = lambda m: dict(species=m[0], level=m[1], moves=m[2])
    cfg = dict(rows=rows, trainer=data["trainer"], players=[member(m) for m in data["players"]],
               foes=[member(m) for m in data["foes"]],
               double=data.get("double", False), switchin=data.get("switchin", False),
               sym=sym, sites=ranges, stub=list(stub), inverse=INVERSE, log=str(log), dir=folder.as_posix())
    script.write_text(f"local CFG = {lua(cfg)}\n" + (HERE / "intimidate_ai_test.lua").read_text())
    (mgba.parent / "qt.ini").write_text(autorun_entry(script))
    command = [str(mgba)]
    for option in ("videoSync=0", "audioSync=0", "mute=1", "fpsTarget=900"):
        command += ["-C", option]
    process = subprocess.Popen(command + [str(path)])
    try:
        deadline, start_by = time.time() + args.timeout, time.time() + 60
        while (time.time() < deadline and process.poll() is None
               and not any(line.startswith("done|") for line in records(log) or [])):
            if time.time() > start_by and not log.exists():
                break  # the autorun script did not load
            time.sleep(0.5)
    finally:
        if process.poll() is None:
            process.kill()  # only the mGBA process started here
            process.wait()
    return log


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--mgba", default=r"C:\mGBA-0.11.0\mGBA.exe")
    parser.add_argument("--msys", default=r"C:\msys64")
    parser.add_argument("--workdir", default=str(REPO / "build" / "intimidateai-test"),
                        help="must be outside %%TEMP%%, or mGBA stops on a warning dialog")
    parser.add_argument("--retail", default=str(REPO / "pokefirered_rev1"), help="path without extension")
    parser.add_argument("--prefix", help="Definitive before the fix, path without extension")
    parser.add_argument("--fixed", default=str(REPO / "pokefireleafdefinitive_firered"),
                        help="path without extension, or none to run only the builds from before the fix")
    parser.add_argument("--game", default="fr", help="verdict label suffix: fr or lg")
    parser.add_argument("--sessions", nargs="+", default=list(SESSIONS), choices=list(SESSIONS))
    parser.add_argument("--timeout", type=int, default=600, help="seconds per mGBA run")
    parser.add_argument("--replay", type=Path, metavar="WORKDIR",
                        help="judge the logs in a finished --workdir for --game; needs retail, prefix and fixed")
    args = parser.parse_args()

    if args.replay:
        finish([report(args.game, session, label, args.replay / f"{label}-{args.game}-{session}" / "run.log")
                for session in args.sessions for label in LABELS])

    work = Path(args.workdir).resolve()
    work.mkdir(parents=True, exist_ok=True)
    mgba = work / "mgba" / Path(args.mgba).name
    if not mgba.exists():
        shutil.copytree(Path(args.mgba).parent, mgba.parent, dirs_exist_ok=True)
    roms = {"retail": args.retail, **({"prefix": args.prefix} if args.prefix else {})}
    if args.fixed != "none":
        roms["fixed"] = args.fixed
    roms = {label: str(Path(rom).resolve()) for label, rom in roms.items()}
    for label, rom in roms.items():
        print(f"{label}: {rom}.gba SHA-1 {hashlib.sha1(Path(f'{rom}.gba').read_bytes()).hexdigest()}")
    stub = build_stub(args, work)
    tables = {label: symbols(args, rom) for label, rom in roms.items()}
    counts = []
    for session in args.sessions:
        for label, rom in roms.items():
            log = run(args, work, mgba, f"{label}-{args.game}", rom, session, stub, tables[label])
            counts.append(report(args.game, session, label, log))
    finish(counts)


if __name__ == "__main__":
    main()
