#!/usr/bin/env python3
"""Disobedience follow-up: stock FireRed/LeafGreen 1.1 against FireLeaf Definitive.

Covers what tests/disobedience/run.py leaves out: Stomp, Revenge, SmellingSalt,
Twister, Thunder, Sky Uppercut and Whirlpool as the selected move, the asleep
branch with Snore and Sleep Talk, trainer singles and doubles, and two-turn,
multi-hit and calling replacements. The fixture, roll setup and record format
are described in followup_test.lua.

Build the four ROMs first (compare_firered_rev1, compare_leafgreen_rev1,
fireleafdefinitive_firered, fireleafdefinitive_leafgreen) and copy each .gba and
.elf into --roms. Use a private portable mGBA copy (--mgba).

    python tests/disobedience/followup.py                 run and judge
    python tests/disobedience/followup.py --replay        judge the saved logs again

With the shared queue, "--prepare SHARED" first copies its ROMs into --roms and a
private portable mGBA into --mgba's folder, after checking that the shared build
passed and that this worktree's sources are the revision it was built from.

Stock is the control. Where the selected move arms something before the
obedience check, stock must show it on the replacement and FireLeaf Definitive
must behave as stock does when the selected move armed nothing (the "ref-"
case). Every other case must match stock exactly.

A log counts as evidence only if it is complete and well formed: one "started"
record naming its build, game and case as the first record; one "finished|1" as
the last; one "end|0" immediately before it, after the battle evidence; no logged
error and no malformed record. A log that fails this fails its own verdict and
every comparison that needs it; other cases are still judged.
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

WORK = REPO / "build" / "disobedience-followup"
GAMES = {
    "firered": ("pokefirered_rev1", "pokefireleafdefinitive_firered"),
    "leafgreen": ("pokeleafgreen_rev1", "pokefireleafdefinitive_leafgreen"),
}


def constants(path, prefix):
    text = (REPO / path).read_text(encoding="utf-8", errors="replace")
    return {name: int(value) for name, value in
            re.findall(rf"^#define {prefix}(\w+)\s+(\d+)\b", text, re.M)}


MOVE = constants("include/constants/moves.h", "MOVE_")
SPECIES = constants("include/constants/species.h", "SPECIES_")
EFFECT = constants("include/constants/battle.h", "MOVE_EFFECT_")
MOVE_NAME = {value: name.replace("_", " ") for name, value in MOVE.items()}
MOVE_NAME[MOVE["SMELLING_SALT"]] = "SMELLINGSALT"
MOVE_NAME[MOVE["SOLAR_BEAM"]] = "SOLARBEAM"
TARGETS_SELECTED = {
    name for name, body in re.findall(
        r"\[MOVE_(\w+)\]\s*=\s*\{(.*?)\n    \}",
        (REPO / "src/data/battle_moves.h").read_text(encoding="utf-8"), re.S)
    if re.search(r"\.target\s*=\s*MOVE_TARGET_SELECTED\b", body)}

CERTAIN = 0x80
SLEEP_TURNS, PARALYSIS, WRAPPED, MULTIPLETURNS = 3, 0x40, 0xE000, 0x1000
ON_AIR, UNDERGROUND, UNDERWATER = 1 << 6, 1 << 7, 1 << 18
TYPE_DOUBLE, TYPE_LINK, TYPE_TRAINER, TYPE_POKEDUDE = 1, 2, 8, 1 << 16
CLEAR = (0, 1, 0, 0, 0)  # effect, multiplier, power, type, markers
IGNORE_AIR, IGNORE_WATER = 1, 4

# What each selected move has armed by the obedience check, given its target.
ARMED = {
    "STOMP": (EFFECT["FLINCH"], 2, 0),
    "REVENGE": (0, 2, 0),
    "SMELLING_SALT": (EFFECT["REMOVE_PARALYSIS"] | CERTAIN, 2, 0),
    "TWISTER": (EFFECT["FLINCH"], 2, IGNORE_AIR),
    "THUNDER": (EFFECT["PARALYSIS"], 1, IGNORE_AIR),
    "SKY_UPPERCUT": (0, 1, IGNORE_AIR),
    "WHIRLPOOL": (EFFECT["WRAP"], 2, IGNORE_WATER),
}

# Foe on the targeted side: (species, move, status, what its condition is).
FOES = {
    "minimized": ("STARYU", "MINIMIZE", 0, None),
    "swift": ("STARYU", "SWIFT", 0, None),
    "paralyzed": ("STARYU", "HARDEN", PARALYSIS, None),
    "flying": ("PIDGEOT", "FLY", 0, "air"),
    "diving": ("STARYU", "DIVE", 0, "water"),
    "plain": ("STARYU", "HARDEN", 0, None),
}

# Selected move: species, level, a selected move that arms nothing (for "ref-"),
# the ordinary replacement and the foe that lets the selected move arm its state.
# Every move is one the species learns by level, TM/HM or tutor.
USERS = {
    "STOMP": ("PONYTA", 30, "GROWL", "QUICK_ATTACK", "minimized"),
    "REVENGE": ("MACHOP", 30, "LEER", "KARATE_CHOP", "swift"),
    "SMELLING_SALT": ("MAKUHITA", 32, "FOCUS_ENERGY", "TACKLE", "paralyzed"),
    "TWISTER": ("DRATINI", 30, "LEER", "SLAM", "flying"),
    "THUNDER": ("PIKACHU", 30, "GROWL", "SLAM", "flying"),
    "SKY_UPPERCUT": ("BRELOOM", 36, "LEECH_SEED", "TACKLE", "flying"),
    "WHIRLPOOL": ("WAILMER", 30, "GROWL", "WATER_GUN", "diving"),
}

PARTNER = {"species": SPECIES["MAGIKARP"], "level": 40, "moves": [MOVE["SPLASH"]], "traded": False}

def build_case(name, species, level, selected, replacement, foe, *, double=False, attacker=0,
               retarget=1, called=None, flag=None, obey=(255, 0, 1), role="replace", ref=None,
               chosen_target=1):
    """One case. "role" is replace, asleep or obey."""
    foe_species, foe_move, foe_status, out_of_reach = FOES[foe]
    foes = [{"species": SPECIES[foe_species], "level": 40, "move": MOVE[foe_move]}]
    if double:
        other_species, other_move, _, _ = FOES["plain"]
        foes.append({"species": SPECIES[other_species], "level": 40, "move": MOVE[other_move]})
    member = {"species": SPECIES[species], "level": level,
              "moves": [MOVE[selected], MOVE[replacement]], "traded": True}
    party = [member]
    if double:
        party = [PARTNER, member] if attacker == 2 else [member, PARTNER]
    targets = {}
    if double:
        if selected in TARGETS_SELECTED:
            targets[1] = chosen_target
        if replacement in TARGETS_SELECTED:
            targets[2] = 3
    return {
        "name": name, "double": double, "attacker": attacker, "species": species,
        "party": party, "foes": foes, "foe": foe, "foeStatus": foe_status or None,
        "attackerStatus": SLEEP_TURNS if foe == "plain" and selected in ("SNORE", "SLEEP_TALK") else None,
        "selected": MOVE[selected], "replacement": MOVE[replacement], "targets": targets,
        "obey": list(obey), "retarget": retarget, "metronome": MOVE[called] if called else 0,
        "called": MOVE[called] if called else 0, "flag": flag, "role": role, "ref": ref,
        "outOfReach": out_of_reach, "selectedName": selected, "replacementName": replacement,
    }


def all_cases():
    cases = {}

    def add(case):
        assert case["name"] not in cases, case["name"]
        cases[case["name"]] = case

    def leak(name, selected, replacement=None, user=None, **kwargs):
        """A replacement after an armed selected move, and after one that arms nothing."""
        species, level, neutral, usual, foe = user or USERS[selected]
        replacement = replacement or usual
        add(build_case("ref-" + name, species, level, neutral, replacement, foe, **kwargs))
        add(build_case(name, species, level, selected, replacement, foe, ref="ref-" + name, **kwargs))

    for selected in USERS:
        leak(selected.lower().replace("_", "-"), selected)

    # Doubles: "at" sends the replacement to the foe the selected move looked at,
    # "other" to the other foe, which is grounded and has no status.
    for selected, where in (("STOMP", "other"), ("REVENGE", "other"), ("SMELLING_SALT", "other"),
                            ("TWISTER", "at"), ("TWISTER", "other"), ("THUNDER", "at"), ("THUNDER", "other"),
                            ("SKY_UPPERCUT", "at"), ("WHIRLPOOL", "at"), ("WHIRLPOOL", "other")):
        leak(f"double-{selected.lower().replace('_', '-')}-{where}", selected,
             double=True, retarget=1 if where == "at" else 3)
    leak("double-right-twister-at", "TWISTER", double=True, attacker=2, retarget=1)

    # Two-turn replacements.
    leak("revenge-dig", "REVENGE", "DIG")
    # Sand-Attack, not Focus Energy: the second turn keeps the selected move's target.
    leak("smelling-salt-dig", "SMELLING_SALT", "DIG",
         user=("MAKUHITA", 32, "SAND_ATTACK", "TACKLE", "paralyzed"))
    leak("double-revenge-dig", "REVENGE", "DIG", double=True, retarget=3)

    # A selected self-targeting move must not leave the user as the second turn's target:
    # GetMoveTarget stores the replacement's target in gBattleStruct->moveTarget.
    add(build_case("self-target-solarbeam", "PONYTA", 38, "AGILITY", "SOLAR_BEAM", "plain"))
    add(build_case("self-target-dig", "MACHOP", 30, "FOCUS_ENERGY", "DIG", "plain"))

    # Multi-hit replacements.
    chan = ("HITMONCHAN", 32, "AGILITY", "COMET_PUNCH", "flying")
    leak("sky-uppercut-cometpunch", "SKY_UPPERCUT", user=chan)
    leak("double-sky-uppercut-cometpunch", "SKY_UPPERCUT", user=chan, double=True, retarget=1)
    leak("revenge-triplekick", "REVENGE", user=("HITMONTOP", 30, "FOCUS_ENERGY", "TRIPLE_KICK", "swift"))
    leak("smelling-salt-armthrust", "SMELLING_SALT", "ARM_THRUST")

    # Calling replacements: Metronome, with its roll set to the named move.
    fairy = ("CLEFAIRY", 30, "GROWL", "METRONOME", "flying")
    leak("thunder-metronome", "THUNDER", user=fairy, called="SLAM")
    leak("revenge-metronome", "REVENGE", "METRONOME", called="KARATE_CHOP")
    for where, target in (("at", 1), ("other", 3)):
        leak(f"double-thunder-metronome-{where}", "THUNDER", user=fairy, called="SLAM",
             double=True, retarget=target)

    # Ignoring orders while asleep, and the same moves when obeyed.
    for double in (False, True):
        for move in ("SNORE", "SLEEP_TALK"):
            name = ("double-" if double else "") + "asleep-" + move.lower().replace("_", "")
            add(build_case(name, "SNORLAX", 40, move, "BODY_SLAM", "plain", double=double,
                           obey=(255,), role="asleep"))
    for move in ("SNORE", "SLEEP_TALK"):
        add(build_case("obey-asleep-" + move.lower().replace("_", ""), "SNORLAX", 40, move,
                       "BODY_SLAM", "plain", obey=(0,), role="obey"))

    # Link and tutorial flags set for the obedience check only, disobeying rolls armed.
    for flag in ("link", "dude"):
        add(build_case(f"{flag}-twister", "DRATINI", 30, "TWISTER", "SLAM", "flying", flag=flag, role="obey"))
    add(build_case("link-double-twister", "DRATINI", 30, "TWISTER", "SLAM", "flying", double=True,
                   flag="link", role="obey"))
    add(build_case("dude-asleep-sleeptalk", "SNORLAX", 40, "SLEEP_TALK", "BODY_SLAM", "plain",
                   flag="dude", role="obey"))
    return cases


CASES = all_cases()
TWO_TURN = {MOVE["DIG"], MOVE["SOLAR_BEAM"]}
MULTI_HIT = {MOVE["COMET_PUNCH"], MOVE["ARM_THRUST"], MOVE["TRIPLE_KICK"]}

SITES = """IsMonDisobedient GetMoveTarget Cmd_metronome Cmd_trychoosesleeptalkmove Cmd_setmultihitcounter
Cmd_critcalc Cmd_adjustnormaldamage Cmd_adjustnormaldamage2 Cmd_accuracycheck Cmd_seteffectwithchance
SetMoveEffect AtkCanceller_UnableToUseMove AbilityBattleEffects""".split()
SCRIPTS = """BattleScript_IgnoresWhileAsleep BattleScript_IgnoresAndUsesRandomMove
BattleScript_IgnoresAndHitsItself BattleScript_IgnoresAndFallsAsleep BattleScript_MoveUsedLoafingAround""".split()
SYMBOLS = SITES + """CB2_Overworld BattleMainCB2 gMain gPlayerParty gBattleMons gBattleTypeFlags gStatuses3
gBattlerControllerFuncs HandleInputChooseMove HandleInputChooseTarget gMultiUsePlayerCursor
gDisplayedStringBattle gRngValue gBattlerByTurnOrder gCurrentTurnActionNumber gBattlerAttacker gBattlerTarget
gBattleOutcome gBattleCommunication gCurrentMove gCalledMove gBattlescriptCurrInstr gBattleResults
gBattleMoveDamage HandleAction_UseMove HandleAction_ActionFinished Cmd_jumptocalledmove Cmd_attackcanceler
Random VBlankIntr VBlankCB_Battle ZeroPlayerPartyMons ScriptGiveMon SetMonData SetMonMoveSlot FlagSet
StartTrainerBattle gTrainers gTrainerBattleOpponent_A gBattleScripting gBattleStruct gDynamicBasePower
gHitMarker gEnemyParty""".split()

INVERSE = pow(1103515245, -1, 1 << 32)  # undoes ISO_RANDOMIZE1's multiplier
EWRAM, EWRAM_FIXTURE, GMAIN = (0x02000000, 0x02040000), 0x0203FC00, 0x030030F0


def nm(args, elf):
    text = subprocess.run([tool(args, "nm"), "-n", "-S", str(elf)], check=True,
                          capture_output=True, text=True).stdout
    for parts in (line.split() for line in text.splitlines()):
        if len(parts) == 4:
            yield int(parts[0], 16), int(parts[1], 16), parts[2], parts[3]
        elif len(parts) == 3:
            yield int(parts[0], 16), 0, parts[1], parts[2]


def symbols(args, elf):
    """Addresses the script needs, ROM functions for naming callers, and the EWRAM end."""
    found, functions, ewram_end = {}, [], EWRAM[0]
    for address, size, kind, name in nm(args, elf):
        found.setdefault(name, []).append(address)
        if kind in "tT" and address >= 0x08000000 and not name.startswith(("$", ".")):
            functions.append((address, name))
        # Linker symbols that only mark the end of the region have no size.
        if EWRAM[0] <= address < EWRAM[1] and size:
            ewram_end = max(ewram_end, address + size)
    needed = set(SYMBOLS + SCRIPTS + ["HandleInputChooseAction"])
    missing = needed - set(found)
    if missing:
        sys.exit(f"{elf.name} is missing symbols: {sorted(missing)}")
    duplicated = [name for name in SYMBOLS + SCRIPTS if len(set(found[name])) > 1]
    if duplicated:
        sys.exit(f"{elf.name} has more than one of: {duplicated}")
    table = {name: found[name][0] for name in SYMBOLS + SCRIPTS}
    # Several controllers define it; the player's sits just before HandleInputChooseMove.
    table["HandleInputChooseAction"] = max(a for a in found["HandleInputChooseAction"]
                                           if a < table["HandleInputChooseMove"])
    if ewram_end > EWRAM_FIXTURE:
        sys.exit(f"{elf.name}: EWRAM symbols reach 0x{ewram_end:08X}, into the fixture at 0x{EWRAM_FIXTURE:08X}")
    if table["gMain"] != GMAIN:
        sys.exit(f"{elf.name}: gMain is 0x{table['gMain']:08X}; the stub expects 0x{GMAIN:08X}")
    return table, sorted(functions), ewram_end


def function_range(functions, address):
    starts = [a for a, _ in functions]
    return address, starts[bisect.bisect(starts, address)]


# ---------------------------------------------------------------------------
# Records
# ---------------------------------------------------------------------------
FIELDS = {
    "use": "turn actor hp status1 status2 status3",
    "done": "turn actor move target hp status1 status2 status3 pp",
    "gate": "turn actor move effect mult power type markers status1 flags",
    "branch": "turn actor result script called target",
    "jump": "turn actor effect mult power type markers called",
    "canc": "turn actor target move effect mult markers",
    "acc": "turn actor target move effect mult markers",
    "dmg": "turn actor target move mult markers effect hp damage",
    "msg": "turn actor text",
    "rand": "turn actor caller forced",
    "menu": "turn actor selection",
}
LISTS = {"hp", "status1", "status2", "status3", "pp"}
SCALARS = {("gate", "status1"), ("dmg", "hp")}  # single numbers that share a list's name
LIST_LENGTH = 4  # one entry per battler, in singles too
PLAIN = {"started", "setup", "end", "finished", "error"}  # one value each
NUMBER = re.compile(r"-?[0-9]+")
ADDRESS = re.compile(r"[0-9a-f]{8}")


def read_record(line, functions, starts):
    """One log line as a record. ValueError says which part of it is malformed."""
    kind, *values = line.split("|")
    if kind in PLAIN:
        if kind != "error" and len(values) != 1:  # an error message is free text
            raise ValueError(f"{kind} record has {len(values)} fields, wanted 1")
        return {"kind": kind, "value": "|".join(values)}
    if kind not in FIELDS:
        raise ValueError(f"unknown record {kind!r}")
    names = FIELDS[kind].split()
    if len(values) != len(names):
        raise ValueError(f"{kind} record has {len(values)} fields, wanted {len(names)}")
    record = {"kind": kind}
    for name, value in zip(names, values):
        def bad(wanted):
            return ValueError(f"{kind} record field {name} is {value!r}, wanted {wanted}")

        if name in LISTS and (kind, name) not in SCALARS:
            items = value.split(",")
            if len(items) != LIST_LENGTH or not all(map(NUMBER.fullmatch, items)):
                raise bad(f"{LIST_LENGTH} numbers")
            record[name] = [int(v) for v in items]
        elif name == "text":
            record[name] = value
        elif name == "script":
            if value not in ("-", "other", *SCRIPTS):
                raise bad("a battle script name")
            record[name] = value
        elif name == "forced":
            if value != "-" and not NUMBER.fullmatch(value):
                raise bad("a number or -")
            record[name] = value
        elif name == "caller":
            if not ADDRESS.fullmatch(value):
                raise bad("an address")
            record[name] = functions[bisect.bisect(starts, int(value, 16)) - 1][1]
        else:
            if not NUMBER.fullmatch(value):
                raise bad("a number")
            record[name] = int(value)
    return record


def parse(log, functions):
    """The log as one record per line; rand callers become function names. A line
    that cannot be read becomes a "malformed" record for defects() to report."""
    if not log.exists():
        return []
    try:
        lines = log.read_text(errors="replace").splitlines()
    except OSError as error:
        return [{"kind": "malformed", "value": f"cannot read the log: {error.strerror}"}]
    starts = [a for a, _ in functions]
    records = []
    for line in lines:
        try:
            records.append(read_record(line, functions, starts))
        except ValueError as error:
            records.append({"kind": "malformed", "value": str(error)})
    return records


def defects(records, label):
    """Why the log of the run named label (build-game-case) cannot be used as
    evidence. The live runner and the saved-log judge both apply this."""
    if not records:
        return [f"{label}: missing or empty log"]
    problems = []
    for line, record in enumerate(records, 1):
        if record["kind"] == "malformed":
            problems.append(f"{label} line {line}: {record['value']}")
        elif record["kind"] == "error":
            problems.append(f"{label} line {line}: logged error: {record['value']}")
    order = []
    # The script ends at the third menu, with the battle still undecided (outcome 0).
    for kind, wanted in (("started", label), ("end", "0"), ("finished", "1")):
        found = [(line, r["value"]) for line, r in enumerate(records, 1) if r["kind"] == kind]
        if len(found) != 1:
            where = f" (lines {', '.join(str(line) for line, _ in found)})" if found else ""
            problems.append(f"{label}: {len(found)} {kind} records, wanted 1{where}")
            continue
        line, value = found[0]
        order.append(line)
        if value != wanted:
            problems.append(f"{label} line {line}: {kind}|{value}, wanted {kind}|{wanted}")
    if len(order) != 3:
        return problems
    if order != sorted(order):
        problems.append(f"{label}: started, end and finished are out of order (lines {order})")
        return problems
    started, end, finished = order
    if started != 1:
        problems.append(f"{label} line {started}: started is not the first record")
    if finished != len(records):
        problems.append(f"{label} line {finished}: finished is not the last record (line {len(records)})")
    if end != finished - 1:
        problems.append(f"{label} line {end}: end is not immediately before finished (line {finished})")
    return problems


def of(records, kind, **wanted):
    return [r for r in records if r["kind"] == kind and all(r.get(k) == v for k, v in wanted.items())]


def actions(records, attacker):
    """The disobedient Pokemon's actions: (use record, records, done record)."""
    found, current = [], None
    for record in records:
        if record["kind"] == "use" and record["actor"] == attacker:
            current = [record]
        elif current is not None:
            current.append(record)
            if record["kind"] == "done":
                found.append((current[0], current, record))
                current = None
    return found


def lost(use, done, battlers):
    return {b: use["hp"][b] - done["hp"][b] for b in range(battlers) if use["hp"][b] != done["hp"][b]}


def gained(use, done, battlers):
    """Lasting changes an action left on the foes."""
    changes = {}
    for b in range(1, battlers, 2):
        if done["status1"][b] & PARALYSIS != use["status1"][b] & PARALYSIS:
            changes[b] = "paralyzed" if done["status1"][b] & PARALYSIS else "cured"
        if done["status2"][b] & WRAPPED and not use["status2"][b] & WRAPPED:
            changes[b] = "wrapped"
    return changes


# ---------------------------------------------------------------------------
# Verdicts
# ---------------------------------------------------------------------------
def expectation(case, kind):
    """What the first action must do: the hits, their multiplier and lasting changes."""
    armed = ARMED.get(case["selectedName"], (0, 1, 0))
    move = case["called"] or case["replacement"]
    target = case["retarget"] if case["double"] else 1
    stale = kind == "stock" and armed != (0, 1, 0)
    reach = not (target == 1 and case["outOfReach"])
    if stale:
        marker = {"air": IGNORE_AIR, "water": IGNORE_WATER}.get(case["outOfReach"], 0)
        reach = reach or bool(armed[2] & marker)
    hits = 0 if not reach or move in TWO_TURN else 3 if move in MULTI_HIT else 1
    # A multi-hit loop clears the multiplier and effect byte before its first hit.
    mult = armed[1] if stale and move not in MULTI_HIT else 1
    changes = {}
    if stale and hits and move not in MULTI_HIT:
        effect = armed[0] & ~CERTAIN
        if effect == EFFECT["PARALYSIS"]:
            changes[target] = "paralyzed"
        elif effect == EFFECT["WRAP"]:
            changes[target] = "wrapped"
        elif effect == EFFECT["REMOVE_PARALYSIS"] and target == 1:
            changes[target] = "cured"
    if case["replacement"] == MOVE["BODY_SLAM"] and case["role"] == "obey" and case["flag"] != "link" \
            and case["selected"] == MOVE["SLEEP_TALK"]:
        changes[1] = "paralyzed"  # the called Body Slam, with its chance roll forced
    return armed, target, hits, mult, changes


def judge(case, kind, records):
    """Problems with what one run did. kind is "stock" or "fixed", and the log
    must already have passed defects()."""
    problems = []

    def check(condition, text):
        if not condition:
            problems.append(text)

    attacker, battlers = case["attacker"], 4 if case["double"] else 2
    menus = of(records, "menu", actor=attacker)
    check([m["selection"] for m in menus] == [1, 2, 3], f"attacker menus {[m['selection'] for m in menus]}")
    own = actions(records, attacker)
    two_turn = case["replacement"] in TWO_TURN
    wanted_actions = 4 if two_turn else 2
    if len(own) != wanted_actions:
        problems.append(f"{len(own)} attacker actions, wanted {wanted_actions}")
        return problems
    armed, target, hits, mult, changes = expectation(case, kind)
    use, window, done = own[0]
    role = case["role"]
    selected, replacement, called = case["selected"], case["replacement"], case["called"]

    # The obedience check: what was armed, the branch and the rolls.
    gates = of(window, "gate")
    if len(gates) != 1:
        problems.append(f"{len(gates)} obedience checks in the first action")
        return problems
    gate = gates[0]
    check(gate["move"] == selected, f"selected {gate['move']}, wanted {selected}")
    check((gate["effect"], gate["mult"], gate["markers"]) == armed,
          f"armed {(gate['effect'], gate['mult'], gate['markers'])}, wanted {armed}")
    types = TYPE_TRAINER | (TYPE_DOUBLE if case["double"] else 0) \
        | {"link": TYPE_LINK, "dude": TYPE_POKEDUDE, None: 0}[case["flag"]]
    check(gate["flags"] & (TYPE_TRAINER | TYPE_DOUBLE | TYPE_LINK | TYPE_POKEDUDE) == types,
          f"battle type 0x{gate['flags']:X}")
    branch = [(r["result"], r["script"], r["called"]) for r in of(window, "branch")]
    wanted_branch = {"replace": (2, "BattleScript_IgnoresAndUsesRandomMove", replacement),
                     "asleep": (1, "BattleScript_IgnoresWhileAsleep", 0), "obey": (0, "-", 0)}[role]
    check(branch == [wanted_branch], f"branch {branch}, wanted {wanted_branch}")
    rolls = len(of(window, "rand", caller="IsMonDisobedient"))
    wanted_rolls = 0 if case["flag"] else len(case["obey"])
    check(rolls == wanted_rolls, f"{rolls} obedience rolls, wanted {wanted_rolls}")

    # The jump to the replacement or called move, and what was still pending there.
    jumps = [(r["called"], (r["effect"], r["mult"], r["power"], r["type"], r["markers"]))
             for r in of(window, "jump")]
    wanted_jumps = []
    if role == "replace":
        pending = (armed[0], armed[1], 0, 0, armed[2]) if kind == "stock" else CLEAR
        wanted_jumps = [(replacement, pending)]
    elif role == "obey" and selected == MOVE["SLEEP_TALK"]:
        wanted_jumps = [(replacement, CLEAR)]
    check(jumps == wanted_jumps, f"jumps {jumps}, wanted {wanted_jumps}")

    # The moves that ran.
    moves = [r["move"] for r in of(window, "canc")]
    wanted_moves = [selected]
    if role == "replace":
        wanted_moves += [replacement] + ([called] if called else [])
    elif role == "obey" and selected == MOVE["SLEEP_TALK"]:
        wanted_moves += [replacement]
    # An obeyed Twister in doubles runs its script once per foe but is announced once.
    passes = wanted_moves * 2 if role == "obey" and case["double"] and selected == MOVE["TWISTER"] \
        else wanted_moves
    check(moves == passes, f"moves run {moves}, wanted {passes}")
    texts = " / ".join(r["text"] for r in of(window, "msg"))
    used = re.findall(rf"{case['species']} used ([A-Z \-]+)!", texts)
    wanted_used = {"replace": wanted_moves[1:], "asleep": [], "obey": wanted_moves}[role]
    if two_turn:  # the charging turn has its own message and no "used"
        wanted_used = []
        charge = {MOVE["DIG"]: "dug a hole!", MOVE["SOLAR_BEAM"]: "took in sunlight!"}[replacement]
        check(f"{case['species']} {charge}" in texts, f"no charging message: {texts}")
    check(used == [MOVE_NAME[m] for m in wanted_used], f"announced {used}")
    check(("ignored orders!" in texts) == (role == "replace"), f"ignored-orders message: {texts}")
    check(("ignored orders while asleep" in texts) == (role == "asleep"), f"asleep message: {texts}")

    # Hits, targets, other battlers and lasting changes.
    dmg = of(window, "dmg")
    if role == "asleep":
        hits, changes = 0, {}
        check(done["status1"][attacker] == SLEEP_TURNS - 1, f"attacker status {done['status1'][attacker]}")
    if role == "obey":
        if selected == MOVE["SLEEP_TALK"] or selected == MOVE["SNORE"]:
            target, hits, mult = 1, 1, 1
        else:  # the obeyed Twister
            mult = 2
            hits = 2 if case["double"] else 1
    if role == "obey" and case["double"]:
        got = [(r["target"], r["mult"]) for r in dmg]
        check(got == [(1, 2), (3, 1)], f"hits {got}")
        check(set(lost(use, done, battlers)) == {1, 3}, f"HP lost {lost(use, done, battlers)}")
    else:
        got = [(r["target"], r["mult"]) for r in dmg]
        check(got == [(target, mult)] * hits, f"hits (target, multiplier) {got}, wanted {[(target, mult)] * hits}")
        check(set(lost(use, done, battlers)) == ({target} if hits else set()),
              f"HP lost {lost(use, done, battlers)}")
        check(gained(use, done, battlers) == changes, f"changes {gained(use, done, battlers)}, wanted {changes}")
    if len(dmg) == 3:
        before = [r["hp"] for r in dmg]
        check(before == sorted(set(before), reverse=True) and before[-1] > done["hp"][target],
              f"hit sequence {before} then {done['hp'][target]}")
        check("Hit 3 time" in texts, f"no hit count message: {texts}")

    # A two-turn replacement's second turn.
    if two_turn:
        use2, window2, done2 = own[1]
        second = target  # the foe chosen for the replacement, not for the selected move
        dig = replacement == MOVE["DIG"]
        check(done["status2"][attacker] & MULTIPLETURNS
              and bool(done["status3"][attacker] & UNDERGROUND) == dig,
              "the first turn did not leave the attacker charging")
        check(use2["turn"] == use["turn"] + 1 and not of(window2, "gate"), "no locked second turn")
        check([r["move"] for r in of(window2, "canc")] == [replacement], "second turn move")
        got = [(r["target"], r["mult"], r["markers"]) for r in of(window2, "dmg")]
        check(got == [(second, 1, 0)], f"second turn hits {got}")
        check(set(lost(use2, done2, battlers)) == {second}, f"second turn HP lost {lost(use2, done2, battlers)}")
        check(done2["target"] == second, f"second turn target {done2['target']}, wanted {second}")
        check(not done2["status2"][attacker] & MULTIPLETURNS and not done2["status3"][attacker] & UNDERGROUND,
              "the attacker is still charging")
        check(f"{case['species']} used {MOVE_NAME[replacement]}!" in " ".join(r["text"] for r in of(window2, "msg")),
              "no second turn message")

    # Continuation: the next selection behaves as an ordinary obeyed move.
    use3, window3, done3 = own[2 if two_turn else 1]
    gates3 = of(window3, "gate")
    if case["attackerStatus"]:
        check(not gates3 and not of(window3, "dmg"), "a sleeping Pokemon acted on the next turn")
        check(done3["status1"][attacker] == SLEEP_TURNS - 2, f"status on the next turn {done3['status1'][attacker]}")
    else:
        check([g["move"] for g in gates3] == [replacement], "next selection was not the second move")
        check([r["result"] for r in of(window3, "branch")] == [0], "next selection was not obeyed")
        hit_window, hit_use, hit_done = window3, use3, done3
        if two_turn:
            check(not of(window3, "dmg"), "a hit on the next charging turn")
            hit_use, hit_window, hit_done = own[3]
        # A called move takes the forced target; the second move is aimed at the other foe.
        aimed = (case["retarget"] if called else 3) if case["double"] else 1
        dmg3 = of(hit_window, "dmg")
        if aimed == 1 and case["outOfReach"] == "air" and changes.get(aimed) == "paralyzed":
            # Stock only: the leaked paralysis makes the flying foe act after the user,
            # so it is still in the air when the next move reaches it.
            seen = of(hit_window, "acc")
            check(seen and all(r["mult"] == 1 and r["markers"] == 0 for r in seen), "next turn kept old state")
            check(not dmg3 and not lost(hit_use, hit_done, battlers)
                  and any("attack missed" in r["text"] for r in of(hit_window, "msg")),
                  "next turn did not miss the airborne foe")
        else:
            check(dmg3 and all(r["mult"] == 1 and r["markers"] == 0 for r in dmg3), "next turn kept old state")
            if not called and case["double"]:
                check(all(r["target"] == aimed for r in dmg3), "next turn hit the wrong foe")
            check(lost(hit_use, hit_done, battlers), "next turn did no damage")
    return problems


def menu_text(record):
    """Menu or name-box text caught in the message buffer between actions. Which string a
    frame catches depends on where the frame boundary falls while the menu is drawn, so
    builds can differ; battle messages all carry punctuation."""
    return record["kind"] == "msg" and record["actor"] == -1 and not re.search(r"[!?.]", record["text"])


def trace(records, attacker, *, whole):
    """What happened, without addresses. Unless "whole", only the attacker's actions."""
    if whole:
        return [r for r in records if r["kind"] not in ("started", "setup", "rand") and not menu_text(r)] \
            + [(r["actor"], r["caller"], r["forced"]) for r in of(records, "rand")]
    out = []
    for index, (use, window, done) in enumerate(actions(records, attacker)):
        foes = range(1, len(use["hp"]), 2)
        out.append(("action", index, use["turn"], lost(use, done, len(use["hp"])),
                    [(done["hp"][b], done["status1"][b], done["status2"][b], done["status3"][b]) for b in foes],
                    done["status1"][attacker], done["status2"][attacker], done["status3"][attacker],
                    done["move"], done["target"]))
        canc = [(r["target"], r["move"]) for r in of(window, "canc")]
        if index == 0:
            canc = canc[1:]  # the first is the selected move
        out.append(("canc", canc))
        out.append(("dmg", [(r["target"], r["move"], r["mult"], r["markers"], r["hp"], r["damage"])
                            for r in of(window, "dmg")]))
        out.append(("jump", [r["called"] for r in of(window, "jump")]))
        out.append(("msg", [r["text"] for r in of(window, "msg") if r["text"]]))
        out.append(("rand", [(r["caller"], r["forced"]) for r in of(window, "rand")]))
    return out


def first_loss(case, records):
    own = actions(records, case["attacker"])
    return sum(lost(own[0][0], own[0][2], 4 if case["double"] else 2).values()) if own else 0


def compare(case, stock, fixed, stock_ref):
    """FireLeaf Definitive against stock."""
    problems = []
    leaks = case["ref"] is not None
    if leaks:
        target, wanted = stock_ref, "stock with nothing armed"
        mine, theirs = trace(fixed, case["attacker"], whole=False), trace(target, case["attacker"], whole=False)
    else:
        wanted = "stock"
        mine, theirs = trace(fixed, case["attacker"], whole=True), trace(stock, case["attacker"], whole=True)
    if not mine or not theirs:
        return ["nothing to compare"]
    if mine != theirs:
        difference = next((pair for pair in zip(mine, theirs) if pair[0] != pair[1]), (len(mine), len(theirs)))
        problems.append(f"differs from {wanted}: {difference[0]} vs {difference[1]}")
    if leaks:
        _, _, stock_hits, stock_mult, _ = expectation(case, "stock")
        _, _, ref_hits, _, _ = expectation(case, "fixed")
        if stock_mult == 2 and stock_hits and ref_hits and not first_loss(case, stock) > first_loss(case, stock_ref):
            problems.append("stock damage is not above the run with nothing armed")
    return problems


def summary(case, records):
    """One line of what was selected, armed, run and hit."""
    own = actions(records, case["attacker"])
    if not own or not of(own[0][1], "gate"):
        return "no action"
    use, window, done = own[0]
    gate = of(window, "gate")[0]
    ran = [MOVE_NAME[r["move"]] for r in of(window, "canc")][1:] or \
          ([] if case["role"] == "asleep" else [MOVE_NAME[gate["move"]]])
    hits = " ".join(f"b{r['target']}x{r['mult']}" for r in of(window, "dmg")) or "-"
    text = (f"sel={MOVE_NAME[gate['move']]} armed={gate['effect']}/{gate['mult']}/{gate['markers']} "
            f"ran={'>'.join(ran) or 'none'} hits={hits} lost={lost(use, done, 4 if case['double'] else 2)}")
    if case["replacement"] in TWO_TURN and len(own) > 1:
        use2, window2, done2 = own[1]
        text += " turn2=" + " ".join(f"b{r['target']}x{r['mult']}" for r in of(window2, "dmg")) \
            + f" lost={lost(use2, done2, 4 if case['double'] else 2)}"
    return text


# ---------------------------------------------------------------------------
# Running
# ---------------------------------------------------------------------------
def lua(value):
    if value is None:
        return "nil"
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int):
        return str(value)
    if isinstance(value, str):
        return f"[[{value}]]"
    if isinstance(value, (list, tuple)):
        return "{" + ",".join(lua(v) for v in value) + "}"
    return "{" + ",".join(f"[{lua(k)}]={lua(v)}" if isinstance(k, int) else f"{k}={lua(v)}"
                          for k, v in value.items()) + "}"


LUA_PARTS = ("followup_test.lua",)  # one Lua chunk; calling.py appends its own part
STALL = 120  # seconds without a new log line before a run counts as hung
STALL_LIMIT = 3  # hung runs in a row before the rest are left unrun


def run(args, work, label, rom, case, stub, syms):
    """Run one case. Returns "stalled", "silent" (stalled with no log at all) or None."""
    sym, functions, _ = syms
    folder = work / "runs" / f"{label}-{case['name']}"
    shutil.rmtree(folder, ignore_errors=True)
    folder.mkdir(parents=True)
    path = Path(shutil.copy(args.roms / f"{rom}.gba", folder / f"{rom}.gba"))
    log, script = folder / "run.log", work / "autorun.lua"
    pair = lambda name: list(function_range(functions, sym[name]))
    fields = {k: case[k] for k in ("double", "attacker", "party", "foes", "foeStatus", "attackerStatus",
                                   "targets", "obey", "retarget", "metronome", "flag")}
    cfg = {"name": f"{label}-{case['name']}", "case": fields, "log": log.as_posix(), "dir": folder.as_posix(),
           "state": (work / "states" / f"{label}.ss").as_posix(), "stub": list(stub),
           "sym": sym, "scripts": {name: sym[name] for name in SCRIPTS}, "inverse": INVERSE,
           "vblank": [pair("VBlankIntr"), pair("VBlankCB_Battle")],
           "sites": {name: pair(name) for name in SITES}}
    script.write_text(f"local CFG = {lua(cfg)}\n" + "".join((HERE / part).read_text() for part in LUA_PARTS))
    command = [str(args.mgba)]
    for option in ("videoSync=0", "audioSync=0", "mute=1", "fpsTarget=1200"):
        command += ["-C", option]
    # The autorun entry replaces the private copy's settings only while it runs.
    settings = args.mgba.parent / "qt.ini"
    saved = settings.read_bytes() if settings.exists() else None
    process, hung = None, None
    try:
        settings.write_text(autorun_entry(script))
        process = subprocess.Popen(command + [str(path)])
        deadline = time.time() + args.timeout
        size, changed = 0, time.time()
        while time.time() < deadline and process.poll() is None:
            text = log.read_text(errors="replace") if log.exists() else ""
            if re.search(r"^finished\|.*\n", text, re.M):
                break  # defects() decides whether the run is good
            if len(text) != size:
                size, changed = len(text), time.time()
            elif time.time() - changed >= STALL:
                hung = "stalled" if size else "silent"
                break
            time.sleep(0.5)
    finally:
        try:
            if process is not None and process.poll() is None:
                process.kill()  # only the mGBA process started here
                process.wait()
        finally:
            if saved is None:
                settings.unlink(missing_ok=True)
            else:
                settings.write_bytes(saved)
    path.unlink()  # the archived copy in --roms is the same file
    return hung


def sha1(path):
    return hashlib.sha1(path.read_bytes()).hexdigest()


def verdict(name, game, kind, logs):
    """Problems and the summary line for one build's run of one case. logs maps
    (kind, case) to records. An unusable log fails its own run and every
    comparison that needs it."""
    case = CASES[name]
    label = f"{kind}-{game}-{name}"
    problems, detail = defects(logs[kind, name], label), ""
    usable = not problems
    blocked = []
    if kind == "fixed":
        for other in dict.fromkeys([name, case["ref"] or name]):
            stock = f"stock-{game}-{other}"
            bad = defects(logs["stock", other], stock)
            if bad:
                blocked.append(f"comparison with {stock} could not run: that log is unusable ({bad[0]})")
    if usable:
        try:
            problems += judge(case, kind, logs[kind, name])
            detail = summary(case, logs[kind, name])
            if kind == "fixed" and not blocked:
                problems += compare(case, logs["stock", name], logs["fixed", name],
                                    logs["stock", case["ref"] or name])
        except (KeyError, IndexError, ValueError, TypeError) as error:
            problems.append(f"{label}: the judge could not read the records: {error!r}")
    return problems + blocked, detail


def evaluate(work, game, names, tables, quiet=False):
    """Judge and compare the saved logs of one game. Returns verdicts by (label, case)."""
    logs, verdicts = {}, {}
    for kind in ("stock", "fixed"):
        for name in names:
            logs[kind, name] = parse(work / "runs" / f"{kind}-{game}-{name}" / "run.log", tables[kind][1])
    for name in names:
        for kind in ("stock", "fixed"):
            problems, detail = verdicts[kind, name] = verdict(name, game, kind, logs)
            if not quiet:
                print(f"{game:<9} {kind:<5} {name:<38} {detail}" + ("  " + "; ".join(problems[:4]) if problems else ""))
                print(f"VERDICT {kind}-{game} {name} {'FAIL' if problems else 'PASS'}", flush=True)
    return verdicts


SHARED_REVISION = "e292a98189f3f8da873d5d014653374d1073476a"


def prepare(shared, roms, mgba, mgba_source):
    """Copy the shared ROM/ELF pairs and a private portable mGBA."""
    result = json.loads((shared / "result.json").read_text(encoding="utf-8"))
    if not result.get("passed"):
        sys.exit(f"the shared build did not pass: {shared}")
    if subprocess.run(["git", "-C", str(REPO), "diff", "--quiet", SHARED_REVISION, "--", ".",
                       ":!tests", ":!docs"]).returncode:
        sys.exit(f"this worktree's sources differ from {SHARED_REVISION}")
    roms.mkdir(parents=True, exist_ok=True)
    for name in (rom for pair in GAMES.values() for rom in pair):
        for suffix in (".gba", ".elf"):
            source = shared / "roms" / (name + suffix)
            copy = Path(shutil.copy2(source, roms / source.name))
            if sha1(copy) != sha1(source):
                sys.exit(f"copy of {source.name} differs")
    mgba.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(mgba_source / "mGBA.exe", mgba)
    (mgba.parent / "portable.ini").write_bytes(b"")
    print(f"prepared {roms} and {mgba}")


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--mgba", type=Path, default=WORK / "mgba" / "mGBA.exe")
    parser.add_argument("--msys", default=r"C:\msys64")
    parser.add_argument("--roms", type=Path, default=WORK / "roms")
    parser.add_argument("--workdir", type=Path, default=WORK,
                        help="must be outside %%TEMP%%, or mGBA stops on a warning dialog")
    parser.add_argument("--games", nargs="+", default=list(GAMES), choices=list(GAMES))
    parser.add_argument("--cases", nargs="+", default=list(CASES), choices=list(CASES), metavar="CASE")
    parser.add_argument("--replay", action="store_true", help="judge saved logs; do not start mGBA")
    parser.add_argument("--stop-on-error", action="store_true", help="stop at the first run that breaks")
    parser.add_argument("--timeout", type=int, default=240, help="seconds per mGBA run")
    parser.add_argument("--prepare", type=Path, metavar="SHARED", help="copy ROMs and mGBA, then stop")
    parser.add_argument("--mgba-source", type=Path, default=Path(r"C:\mGBA-0.11.0"))
    args = parser.parse_args()
    for option in ("games", "cases"):
        values = getattr(args, option)
        repeated = sorted({v for v in values if values.count(v) > 1})
        if repeated:
            parser.error(f"--{option} asks twice for {', '.join(repeated)}")
    work = args.workdir.resolve()
    args.roms, args.mgba = args.roms.resolve(), args.mgba.resolve()
    if args.prepare:
        prepare(args.prepare.resolve(), args.roms, args.mgba, args.mgba_source)
        return
    if not args.replay and not (args.mgba.parent / "portable.ini").exists():
        sys.exit(f"{args.mgba.parent} is not a portable mGBA folder")
    work.mkdir(parents=True, exist_ok=True)

    # A case that compares with a reference needs that reference.
    wanted = set(args.cases) | {CASES[n]["ref"] for n in args.cases if CASES[n]["ref"]}
    names = [n for n in CASES if n in wanted]
    failed, results = 0, {}
    stub, stalls = None, 0
    if args.replay:
        if not (work / "runs").is_dir():
            sys.exit(f"no saved runs in {work}")
        # A partial replay may leave other cases' logs in place; anything else is a mistake.
        known = {f"{kind}-{game}-{name}" for kind in ("stock", "fixed") for game in GAMES for name in CASES}
        for folder in sorted((work / "runs").iterdir()):
            if folder.name not in known:
                failed += 1
                print(f"UNEXPECTED {folder.name} in {work / 'runs'} is not a build-game-case run")
    else:
        (work / "states").mkdir(exist_ok=True)
        stub = build_stub(args, work)
    for game in args.games:
        roms = dict(zip(("stock", "fixed"), GAMES[game]))
        try:
            tables = {kind: symbols(args, args.roms / f"{rom}.elf") for kind, rom in roms.items()}
            for kind, rom in roms.items():
                print(f"{game} {kind}: {rom}.gba sha1 {sha1(args.roms / f'{rom}.gba')} "
                      f"({(args.roms / f'{rom}.gba').stat().st_size} bytes), elf sha1 {sha1(args.roms / f'{rom}.elf')}, "
                      f"EWRAM symbols end 0x{tables[kind][2]:08X}, fixture 0x0203FC00-0x0203FF3F")
        except (OSError, subprocess.CalledProcessError) as error:
            sys.exit(f"{game}: cannot read the ROM and ELF files in {args.roms}: {error}")
        if not args.replay:
            for kind in roms:  # a state belongs to the ROM that made it
                (work / "states" / f"{kind}-{game}.ss").unlink(missing_ok=True)
            for name in names:
                for kind, rom in roms.items():
                    if stalls >= STALL_LIMIT:
                        continue  # not run; judged as an incomplete log
                    try:
                        hung = run(args, work, f"{kind}-{game}", rom, CASES[name], stub, tables[kind])
                    except OSError as error:
                        sys.exit(f"{kind}-{game}-{name} could not run: {error}")
                    log = work / "runs" / f"{kind}-{game}-{name}" / "run.log"
                    records = parse(log, tables[kind][1])
                    state = "ERROR" if defects(records, f"{kind}-{game}-{name}") else "ran"
                    if hung:
                        state = "STALLED"
                        # No log at all means the script did not load; no later run can work.
                        stalls = STALL_LIMIT if hung == "silent" else stalls + 1
                    else:
                        stalls = 0
                    print(f"  {state} {game} {kind} {name}", flush=True)
                    if stalls >= STALL_LIMIT:
                        print("stopping: the emulator keeps stalling; the remaining cases are not run", flush=True)
                    if state != "ran" and args.stop_on_error:
                        sys.exit(f"see {log}")
        verdicts = evaluate(work, game, names, tables)
        for kind in roms:
            bad = sum(bool(verdicts[kind, n][0]) for n in names)
            failed += bad
            results[f"{game} {kind}"] = f"{len(names) - bad}/{len(names)}"
            print(f"{game} {kind} ({roms[kind]}): {len(names) - bad}/{len(names)} passed")
        (work / f"verdicts-{game}.json").write_text(json.dumps(
            {f"{kind} {n}": {"problems": v[0], "detail": v[1]} for (kind, n), v in verdicts.items()}, indent=1))
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
