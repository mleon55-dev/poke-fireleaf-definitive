#!/usr/bin/env python3
"""Stat refresh after a level up in doubles: stock retail 1.1 against Definitive.

Build both first (make compare_firered_rev1; make fireleafdefinitive_firered, or the
LeafGreen pair). Each case starts a new game with no save file, so no existing
save is read or written, and plays a battle from the ordinary battle menus. The
fixture and turns are described in spdef_test.lua.

Retail refreshes the player's right battler (2) after a level up but copies
Speed a second time where Special Defense belongs. Stock is expected to keep the
old value in the three right-hand level-up cases and to use it against a later
special attack: the value held at the start ("level-right"), the value loaded by
the switch ("switch-right") or the value Transform copied ("transform-right").
Definitive must use the leveler's own new value. Every other case, including the
left battler, the singles, no-level and "link-right" (which gives no Exp. Points)
controls, must match stock.

To run the build from before the fix, keep its .gba and .elf in a folder and
pass its path without extension with --prefix. It must behave as stock does. The
default is used when the files exist:
    build/spdef-test/prefix/pokefireleafdefinitive_firered

A log is judged only if "started|1" is its first line, "done|1" its last, each
appears once, it holds no "error" record, every record has its field count and
numbers in range, and no party or battler snapshot is recorded twice. The last
attack must come after the Exp. Points, level up and preceding menu records
("link-right": after the link flag and preceding menu records) and before the
menu that follows it. The snapshots must be the case's own, in order, and each
record must be what the one before it gives after the damage, Exp. Points, level
up, switch, Transform or stat change in between. Every record of every snapshot
lies between what the log holds just before that snapshot and just after it
(log_order); in "link-right" no link flag falls inside one. Definitive is
compared only with a stock log that passed.

The stats a case starts with and gains are the fixture's own (PINNED and LEVELED
below), and Exp. Points and level ups must come in the game's order, so a bad
value cannot be hidden by editing both builds' logs alike.

The edge cases (switch-in with Transform, other starting levels and Skill Swap)
are in edge.py, which derives their whole logs. Name them with --scenarios; the
default is the twelve cases above.

--replay judges the logs already in --workdir without starting mGBA. replay.py
does that and then requires damaged copies of the same logs to fail.
"""
import argparse
import bisect
import importlib.util
import re
import shutil
import subprocess
import sys
import time
from collections import Counter
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
sys.path.insert(0, str(HERE))
import edge  # noqa: E402
# Loaded under its own name: this file is "run" too when replay.py imports it.
_spec = importlib.util.spec_from_file_location("roamer_run", HERE.parent / "roamer" / "run.py")
_roamer = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_roamer)
autorun_entry, build_stub, tool = _roamer.autorun_entry, _roamer.build_stub, _roamer.tool

# Functions whose chance rolls the script decides.
SITES = """BattleAI_SetupAIData Cmd_critcalc Cmd_adjustnormaldamage Cmd_accuracycheck
Cmd_seteffectwithchance""".split()
SYMBOLS = SITES + """CB2_Overworld BattleMainCB2 gMain gPlayerParty gBattleMons gBattleTypeFlags
gBattlerPartyIndexes gBattlerControllerFuncs HandleInputChooseMove HandleInputChooseTarget
HandleInputChooseAction gRngValue gBattlerByTurnOrder gCurrentTurnActionNumber gCurrentMove gBattlerTarget
gMultiUsePlayerCursor gTrainers gTrainerBattleOpponent_A HandleAction_UseMove HandleAction_ActionFinished
Cmd_damagecalc Cmd_drawlvlupbox Cmd_getexp HandleTurnActionSelectionState PrepareBufferDataTransfer Random
VBlankIntr VBlankCB_Battle ZeroPlayerPartyMons ScriptGiveMon SetMonMoveSlot FlagSet
StartTrainerBattle CreateMonWithIVsPersonality CalculatePlayerPartyCount SetMonData CalculateMonStats gActiveBattler BtlController_EmitExpUpdate AdjustFriendship HandleAction_Switch
Cmd_switchineffects Cmd_transformdataexecution BtlController_EmitResetActionMoveSelection gPartyMenu
gTasks CB2_UpdatePartyMenu Task_HandleChooseMonInput Task_HandleSelectionMenuInput""".split()

INVERSE = pow(1103515245, -1, 1 << 32)  # undoes ISO_RANDOMIZE1's multiplier
STATS = ("level", "hp", "maxHP", "atk", "def", "speed", "spatk", "spdef")
STAGE_NAMES = ("hp", "atk", "def", "speed", "spatk", "spdef", "acc", "evasion")
BUBBLE_BEAM, BUBBLE_BEAM_POWER = 61, 65
# Chansey's 255 base Exp. at level 70, with the 1.5 trainer bonus. Doubles split it.
EXP_DOUBLES, EXP_SINGLES = 1912, 3825
LINK_FLAG = 2
WATER_GUN, WATER_GUN_POWER = 55, 40
HYPNO, CHANSEY = 97, 113
# (attacker, level, Sp. Atk) of the foe's Jolteon. patchTrainer in spdef_test.lua
# sets its level; the fixed seed and zero IVs give the same Sp. Atk on every ROM.
FOE, FOE_SINGLES, FOE_TRANSFORM = (3, 18, 44), (1, 18, 48), (3, 14, 35)
# Three Pokemon took part in the switch cases: the switched-out one still counts.
EXP_THREE = 1275
# Right-hand level ups, where stock keeps the old Special Defense.
CHANGED = ("level-right", "switch-right", "transform-right")
# The fixture's EWRAM: mailbox, stub and the two member trainer party.
MAILBOX, STUB, PARTY, FIXTURE_END = 0x0203FC00, 0x0203FD00, 0x0203FE00, 0x0203FE20

# name: (leveler's battler, starting level, final level)
CASES = {
    "level-left": (0, 10, 14),
    "level-right": (2, 10, 14),
    "nolevel-left": (0, 30, 30),
    "nolevel-right": (2, 30, 30),
    "singles-level": (0, 10, 16),
    "link-right": (2, 10, 10),
    "switch-left": (0, 10, 13),
    "switch-right": (2, 10, 13),
    "switch-right-nolevel": (2, 30, 30),
    "transform-left": (0, 10, 14),
    "transform-right": (2, 10, 14),
    "transform-right-nolevel": (2, 30, 30),
}


# The fixture's own stats, as CalculateMonStats gives them for the seeded party:
# level, max HP, Attack, Defense, Speed, Sp. Atk and Sp. Def, by party slot at the
# start. The seed fixes the IVs, so a change to the setup has to update these.
_LEADS = {0: (70, 215, 198, 120, 100, 98, 145), 1: (10, 38, 23, 19, 19, 18, 28)}
_LEFT = {0: (10, 38, 21, 19, 21, 20, 31), 1: (70, 206, 174, 130, 103, 112, 149)}
_SWITCH = {0: (70, 215, 198, 120, 100, 98, 145), 1: (50, 228, 137, 70, 42, 69, 116)}
PINNED = {
    "level-left": _LEFT,
    "level-right": _LEADS,
    "link-right": _LEADS,
    "nolevel-left": {0: (30, 94, 53, 48, 53, 50, 83), 1: (70, 217, 221, 135, 95, 96, 133)},
    "nolevel-right": {0: _LEADS[0], 1: (30, 96, 59, 47, 49, 47, 74)},
    "singles-level": {0: _LEFT[0]},
    "switch-left": {0: (50, 226, 123, 72, 48, 72, 130), 1: (70, 217, 221, 117, 92, 95, 126),
                    2: (10, 39, 18, 22, 18, 22, 28)},
    "switch-right": _SWITCH | {2: (10, 39, 18, 22, 18, 22, 28)},
    "switch-right-nolevel": _SWITCH | {2: (30, 97, 47, 55, 45, 56, 74)},
    "transform-left": {0: (10, 30, 16, 15, 17, 15, 17), 1: (70, 221, 199, 124, 93, 105, 144)},
    "transform-right": {0: _LEADS[0], 1: (10, 31, 17, 14, 16, 14, 14)},
    "transform-right-nolevel": {0: _LEADS[0], 1: (30, 73, 42, 34, 38, 34, 34)},
}
# The leveler's max HP, Attack, Defense, Speed, Sp. Atk and Sp. Def at each new level.
_SOLO = {11: (41, 22, 20, 22, 21, 33), 12: (43, 24, 22, 24, 23, 36), 13: (46, 26, 23, 25, 24, 38),
         14: (49, 27, 25, 27, 26, 41), 15: (52, 29, 26, 29, 27, 44), 16: (55, 31, 28, 30, 29, 46)}
_SWITCHED = {11: (42, 19, 23, 19, 23, 30), 12: (44, 21, 25, 21, 25, 32), 13: (47, 23, 26, 22, 27, 34)}
LEVELED = {
    "level-left": _SOLO,
    "level-right": {11: (41, 25, 20, 21, 19, 30), 12: (44, 26, 21, 22, 21, 32),
                    13: (47, 28, 23, 24, 22, 35), 14: (50, 30, 24, 25, 24, 37)},
    "singles-level": _SOLO,
    "switch-left": _SWITCHED,
    "switch-right": _SWITCHED,
    "transform-left": {11: (32, 17, 16, 18, 16, 18), 12: (35, 18, 17, 19, 17, 20),
                       13: (37, 19, 18, 20, 18, 21), 14: (39, 20, 19, 22, 19, 22)},
    "transform-right": {11: (33, 18, 15, 17, 15, 15), 12: (35, 19, 16, 18, 16, 16),
                        13: (37, 22, 17, 19, 17, 17), 14: (39, 23, 18, 20, 18, 18)},
}
PINNED_STATS = STATS[2:]  # maxHP onwards, in the order above
# What Transform copies: the level 70 Chansey, derived from the trainer data.
COPIED = edge.trainer_mons(((CHANSEY, 70, 0),))[0]


def pinned_problems(scenario, seen):
    """Stats against the fixture's own numbers, not against another record or log."""
    slot = leveler_slot(scenario)
    problems = []

    def check(where, record, names, wanted):
        problems.extend(f"{where}: pinned {n} is {want}, the log has {record[n]}"
                        for n, want in zip(names, wanted) if record[n] != want)

    for member, wanted in PINNED[scenario].items():
        check(f"menu1 party {member}", seen["party"]["menu1"][member], ("level", *PINNED_STATS), wanted)
    for tag, records in seen["party"].items():
        if tag.startswith("lvl"):
            check(f"{tag} leveler", records[slot], PINNED_STATS, LEVELED[scenario][int(tag[3:])])
    if scenario.startswith("transform"):
        at = CASES[scenario][0]
        names = ("atk", "def", "speed", "spatk", "spdef")
        check("transformed battler", seen["battler"]["transformed"][at], names, [COPIED[n] for n in names])
    return problems


def order_problems(scenario, seen):
    """The Exp. Points, level up and level up box, level by level."""
    _, start, end = CASES[scenario]
    wanted = [] if scenario == "link-right" else ["award", "award1"]
    for number, level in enumerate(range(start + 1, end + 1), 2):
        wanted += ["levelup", f"lvl{level}", "award", f"award{number}"]
    got = [value if event == "tag" else event for event, value in seen["events"]
           if event in ("award", "levelup") or event == "tag" and value.startswith(("award", "lvl"))]
    if got == wanted:
        return []
    return [f"the experience award and level up order is {', '.join(got)}, wanted {', '.join(wanted)}"]


def log_order(scenario):
    """The events and snapshots of a case's log in order, each as (record kind, or
    None for a snapshot, and its name). "link-right" also logs link flags, which
    are not listed."""
    _, start, end = CASES[scenario]
    awards = []
    if scenario != "link-right":
        for number, level in enumerate(range(start, end + 1), 1):
            if number > 1:
                awards += [("levelup", f"the level up to {level}"), (None, f"lvl{level}")]
            awards += [("award", f"experience award {number}"), (None, f"award{number}")]

    def menu(number):
        return None, f"menu{number}"

    def attack(number):
        return "hit", f"attack {number}"

    if scenario == "singles-level":
        body = [menu(1), *awards, menu(2), attack(1), menu(3)]
    else:
        if scenario.startswith("switch"):
            opening = [("picked", "the party menu pick"), ("switch", "the switch"), (None, "switched"), attack(1)]
        elif scenario.startswith("transform"):
            opening = [("transform", "Transform"), (None, "transformed")]
            # The level 30 Ditto outspeeds the level 14 Jolteon; the level 10 one does not.
            opening.insert(2 if scenario == "transform-right-nolevel" else 0, attack(1))
        else:
            opening = [attack(1)]
        body = [menu(1), *opening, menu(2), attack(2), *awards, menu(3), attack(3), menu(4)]
    return [("started", "the start"), *body, ("done", "the end")]


def boundary_problems(scenario, seen):
    """Every record of every snapshot, not only its first, comes after what the log
    holds just before that snapshot and before what it holds just after."""
    order = log_order(scenario)
    wanted = Counter(kind for kind, _ in order if kind)
    if any(len(seen["at"].get(kind, [])) != count for kind, count in wanted.items()):
        return []  # a missing or extra event record is reported by itself
    spots, used = [], Counter()  # (is a snapshot, name, first line, last line)
    for kind, name in order:
        if kind:
            line = seen["at"][kind][used[kind]]
            used[kind] += 1
            spots.append((False, name, line, line))
        else:
            spots.append((True, name, seen["first"][name], seen["last"][name]))
    problems = []
    for (held, name, _, last), (next_held, following, first, _) in zip(spots, spots[1:]):
        if (held or next_held) and last > first:
            problems.append(f"a record of {name} comes after {following}" if held
                            else f"a record of {following} comes before {name}")
    flags = seen["at"].get("linkflag", [])
    problems += [f"a link flag falls between the records of {name}" for held, name, first, last in spots
                 if held and any(first < n < last for n in flags)]
    return problems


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


EVENTS = ("picked", "switch", "transform", "award", "levelup", "hit")


# What spdef_test.lua can log: battler and party slot numbers, stat stages, and
# otherwise the width it reads. Damage is a difference of two 16-bit HP values.
BATTLER, MEMBER, STAGE = (0, 3), (0, 5), (0, 12)
BYTE, HALF, WORD = (0, 0xFF), (0, 0xFFFF), (0, 0xFFFFFFFF)
# The numeric fields of each record; party and battler have a tag in front of them.
RANGES = {
    "party": (MEMBER, BYTE, WORD) + (HALF,) * 7,
    "battler": (BATTLER, MEMBER, BYTE) + (HALF,) * 7 + (STAGE,) * 8,
    "hit": (BATTLER, BATTLER, HALF, BYTE, HALF, HALF, STAGE, (-0xFFFF, 0xFFFF)),
    "picked": (BATTLER, MEMBER),
    "switch": (BATTLER, MEMBER, MEMBER, HALF, HALF, BYTE),
    "transform": (BATTLER, BATTLER, MEMBER, HALF, HALF, HALF),
    "award": (BATTLER, MEMBER, HALF, BYTE),
    "levelup": (BATTLER, MEMBER),
    "linkflag": ((0, LINK_FLAG),),
}
NUMBER = re.compile(r"-?[0-9]+")
# What a log that parses can still raise: a record that is missing or holds an impossible value.
UNUSABLE = (KeyError, IndexError, ValueError, ZeroDivisionError)


def bad_field(value, low, high):
    """What is wrong with a numeric field, or None. int() only sees a short number."""
    if not NUMBER.fullmatch(value):
        reason = "nonnumeric"
    elif len(value) > max(len(str(low)), len(str(high))) or not low <= int(value) <= high:
        reason = "out of range"
    else:
        return None
    shown = repr(value) if len(value) <= 20 else f"{value[:20]!r}... ({len(value)} characters)"
    return f"{reason} field {shown}"


# The edge cases log two more record kinds: identity and Ability, one per tag.
EDGE_RANGES = RANGES | {
    "ident": (MEMBER, HALF, WORD),
    "form": (BATTLER, HALF, BYTE, BYTE, BYTE, WORD),
}
TAGGED = ("party", "battler", "ident", "form")


def check_log(text, ranges=RANGES):
    """Completion markers and record format. Returns what is wrong, script errors first."""
    lines = text.splitlines()
    errors, problems, first_at = [], [], {}
    markers = {"started": [], "done": []}
    for number, line in enumerate(lines, 1):
        kind, *fields = line.split("|")
        where = f"line {number} {line[:80]!r}"
        if kind in markers:
            markers[kind].append(number)
            if fields != ["1"]:
                problems.append(f"malformed {kind} marker at {where}")
            continue
        if kind == "error":
            errors.append(f"script error at {where}")
            continue
        if kind not in ranges:
            problems.append(f"unknown record at {where}")
            continue
        tagged = kind in TAGGED
        values = fields[tagged:]
        if len(values) != len(ranges[kind]):
            problems.append(f"{kind} record has {len(fields)} fields, wanted {len(ranges[kind]) + tagged} at {where}")
            continue
        wrong = next(filter(None, (bad_field(v, *limits) for v, limits in zip(values, ranges[kind]))), None)
        if wrong:
            problems.append(f"{wrong} in {kind} record at {where}")
        elif tagged:
            key = (kind, fields[0], int(values[0]))
            if key in first_at:
                problems.append(f"duplicate {kind} record for {key[1]} slot {key[2]} at {where}, "
                                f"first at line {first_at[key]}")
            first_at.setdefault(key, number)
    for kind, found in markers.items():
        position, wanted = ("first", 1) if kind == "started" else ("last", len(lines))
        if not found:
            problems.append(f"no {kind}|1 marker")
        elif len(found) > 1:
            problems.append(f"duplicate {kind} marker at lines {found}")
        elif found[0] != wanted:
            problems.append(f"{kind} marker at line {found[0]} is not the {position} line")
    return errors + problems


def parse_text(text):
    # "first" and "last" are the lines holding each record kind, or each snapshot tag;
    # "at" holds the line of every record that is not part of a snapshot.
    result = {"party": {}, "battler": {}, "hits": [], "linkflag": [], "events": [], "first": {}, "last": {},
              "at": {}}
    for number, line in enumerate(text.splitlines()):
        kind, *fields = line.split("|")
        name = fields[0] if kind in ("party", "battler") else kind
        result["first"].setdefault(name, number)
        result["last"][name] = number
        if kind in ("party", "battler") and ("tag", fields[0]) not in result["events"]:
            result["events"].append(("tag", fields[0]))
        if kind in EVENTS:
            result["events"].append((kind, tuple(int(v) for v in fields)))
        if kind not in ("party", "battler"):
            result["at"].setdefault(kind, []).append(number)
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


def read_log(log):
    return log.read_text(errors="replace") if log.exists() else None


def finished(log):
    return re.search(r"^done\|", read_log(log) or "", re.M) is not None


def game_of(folder, *names):
    """The game, from the ROM copy in a case folder, else from the names given."""
    for name in [rom.name for rom in folder.glob("*.gba")] + list(names):
        for key, game in (("leafgreen", "LeafGreen"), ("firered", "FireRed")):
            if key in name.lower():
                return game
    return "unknown game"


def damage(level, spatk, spdef, stage, power=BUBBLE_BEAM_POWER):
    """CalculateBaseDamage for a Water move: full roll, neutral, no STAB."""
    value = power * spatk * (2 * level // 5 + 2)
    return value // (spdef * (2 + stage - 6) // 2) // 50 + 2


def leveler_slot(scenario):
    return 2 if scenario.startswith("switch") else CASES[scenario][0] // 2


def brief(record):
    return " ".join(f"{name}={record[name]}" for name in STATS)


def last_attack_order(scenario, seen):
    """The last attack is the one that shows the refreshed value, so the log must
    hold what led to the refresh before that attack, and what it did after it."""
    _, start, end = CASES[scenario]
    needed = []
    if scenario == "link-right":
        needed.append("linkflag")
    else:
        needed += ["award", "award1"]
        needed += [tag for tag in seen["last"] if tag.startswith("award") and tag not in needed]
        if end > start:
            needed += ["levelup", *(f"lvl{n}" for n in range(start + 1, end + 1))]
    singles = scenario == "singles-level"
    needed.append("menu2" if singles else "menu3")
    after = "menu3" if singles else "menu4"
    attack = seen["last"]["hit"]
    late = [name for name in needed if seen["last"].get(name, attack) >= attack]
    problems = [f"the last attack does not follow: {', '.join(late)}"] if late else []
    if seen["first"].get(after, attack) <= attack:
        problems.append(f"the last attack does not precede: {after}")
    return problems


def snapshot_tags(scenario):
    """The snapshots spdef_test.lua takes in a case, in order."""
    return [name for kind, name in log_order(scenario) if kind is None]


def judge_snapshots(kind, scenario, seen):
    """Every record of every snapshot, and the Exp. Points and attack records between them."""
    at, start, end = CASES[scenario]
    slot = leveler_slot(scenario)
    singles, link = scenario == "singles-level", scenario == "link-right"
    switching, transforming = scenario.startswith("switch"), scenario.startswith("transform")
    stale = scenario in CHANGED and kind != "fixed"
    positions = (0,) if singles else (0, 2)
    members = (0,) if singles else (0, 1, 2) if switching else (0, 1)
    share = EXP_SINGLES if singles else EXP_THREE if switching else EXP_DOUBLES
    problems = []

    tags, wanted = [value for event, value in seen["events"] if event == "tag"], snapshot_tags(scenario)
    if tags != wanted:
        return [f"snapshots are {', '.join(tag[:12] for tag in tags)}, wanted {', '.join(wanted)}"]

    # Hypno and Ditto are both "medium fast": level n takes n cubed Exp. Points.
    awards = [] if link else [(at, slot, share if n == 1 else start ** 3 + share - (start + n - 1) ** 3, n)
                              for n in range(1, end - start + 2)]
    logged = [fields for event, fields in seen["events"] if event == "award"]
    if logged != awards:
        problems.append(f"experience award records are {logged}, wanted {awards}")
    levelups = [fields for event, fields in seen["events"] if event == "levelup"]
    if levelups != [(at, slot)] * (end - start):
        problems.append(f"level up records are {levelups}, wanted {end - start} of {(at, slot)}")
    foe = FOE_SINGLES if singles else FOE_TRANSFORM if transforming else FOE
    attackers = [(hit[0], hit[3], hit[4]) for hit in seen["hits"]]
    if set(attackers) != {foe}:
        problems.append(f"attacker, level and Sp. Atk are {attackers}, wanted {foe}")

    def copy(sides):
        return {side: {key: dict(record) for key, record in sides[side].items()} for side in sides}

    def snapshot(tag):
        return copy({side: seen[side].get(tag, {}) for side in ("party", "battler")})

    state = snapshot("menu1")
    if sorted(state["party"]) != list(members) or sorted(state["battler"]) != list(positions):
        return problems + [f"menu1 records party slots {sorted(state['party'])} "
                           f"and battlers {sorted(state['battler'])}"]
    for member, record in state["party"].items():
        if record["hp"] != record["maxHP"]:
            problems.append(f"menu1 party {member}: hp is {record['hp']} of {record['maxHP']}")
    if (state["party"][slot]["level"], state["party"][slot]["exp"]) != (start, start ** 3):
        problems.append(f"menu1 party {slot}: level {state['party'][slot]['level']} "
                        f"with {state['party'][slot]['exp']} Exp.")
    for battler, record in state["battler"].items():
        party = state["party"][battler // 2]
        if (record["index"] != battler // 2 or any(record[n] != party[n] for n in STATS)
                or record["stages"] != dict.fromkeys(STAGE_NAMES, 6)):
            problems.append(f"menu1 battler {battler} differs from its party record, or has changed stages")

    stages = dict.fromkeys(STAGE_NAMES, 6)
    if not (switching or transforming):  # Memento in singles, else Amnesia
        stages |= {"atk": 4, "spatk": 4} if singles else {"spdef": 8}
    after_awards = "menu2" if singles else "menu3"
    damage, copied, wrong = 0, None, []
    for event, value in seen["events"]:
        if event == "hit":
            damage += value[-1]
        elif event == "transform":
            copied = value[4]
        if event != "tag" or value == "menu1":
            continue
        actual, want = snapshot(value), copy(state)
        party, battler = want["party"][slot], want["battler"][at]
        party["hp"] -= damage
        battler["hp"] -= damage
        if value == wanted[1]:
            battler["stages"] = stages
        if damage and not battler["hp"]:  # fainting clears the stages ("link-right" gains no HP)
            battler["stages"] = dict.fromkeys(STAGE_NAMES, 6)
        damage = 0
        if value == "switched":
            want["battler"][at] = {"index": slot, **{n: party[n] for n in STATS},
                                   "stages": dict.fromkeys(STAGE_NAMES, 6)}
        elif value == "transformed":
            # Only the copied Special Defense is logged apart; the rest is held to from here on.
            battler.update({n: actual["battler"][at][n] for n in ("atk", "def", "speed", "spatk")})
            battler["spdef"] = copied
        elif value == "award1":
            for member in members:
                if member < slot:
                    want["party"][member]["exp"] += share
        elif value.startswith("lvl"):
            new, level = actual["party"][slot], int(value[3:])
            party["hp"] += new["maxHP"] - party["maxHP"]
            party.update({n: new[n] for n in STATS[2:]}, level=level, exp=level ** 3)
            battler.update({n: party[n] for n in STATS if n != "spdef"})
            if not stale:
                battler["spdef"] = party["spdef"]
        elif value == after_awards and not link:
            party["exp"] = start ** 3 + share
            for member in members:
                if member > slot:
                    want["party"][member]["exp"] += share
        for side in ("party", "battler"):
            for key in sorted(want[side].keys() | actual[side].keys()):
                mine, theirs = actual[side].get(key), want[side].get(key)
                if mine is None or theirs is None:
                    wrong.append(f"{value} {side} {key}: record {'missing' if mine is None else 'unexpected'}")
                    continue
                wrong += [f"{value} {side} {key}: {n} is {mine[n]}, wanted {theirs[n]}"
                          for n in theirs if mine[n] != theirs[n]]
        state = actual
    if len(wrong) > 6:
        wrong[6:] = [f"and {len(wrong) - 6} more snapshot fields"]
    return (problems + order_problems(scenario, seen) + boundary_problems(scenario, seen)
            + pinned_problems(scenario, seen) + wrong)


def judge(kind, scenario, seen):
    if scenario.startswith(("switch", "transform")):
        return judge_transition(kind, scenario, seen)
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
    problems += last_attack_order(scenario, seen) or judge_snapshots(kind, scenario, seen)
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


def judge_transition(kind, scenario, seen):
    """The switch and Transform cases."""
    at, start, end = CASES[scenario]
    switching = scenario.startswith("switch")
    name = "switch" if switching else "transform"
    slot, other = leveler_slot(scenario), 2 - at
    people = (0, 1, 2) if switching else (0, 1)
    share = EXP_THREE if switching else EXP_DOUBLES
    levels_up = end > start
    stale = scenario in CHANGED and kind != "fixed"
    events = seen["events"]
    if "menu4" not in seen["battler"]:
        return ["battle did not reach menu4"], []

    def found(wanted):
        return [(i, fields) for i, (k, fields) in enumerate(events) if k == wanted]

    moves, awards, levelups = found(name), found("award"), found("levelup")
    if len(moves) != 1:
        return [f"{len(moves)} {name} records, wanted 1"], []
    if not awards:
        return ["no experience award record"], []
    problems = []
    moved_at, move = moves[0]
    if moved_at > awards[0][0]:
        problems.append(f"the {name} record does not precede the experience award")

    for battler in (0, 2):
        record = seen["battler"]["menu1"][battler]
        if record["index"] != battler // 2:
            problems.append(f"menu1: battler {battler} holds party slot {record['index']}")
        wrong = [n for n in STATS if record[n] != seen["party"]["menu1"][battler // 2][n]]
        if wrong:
            problems.append(f"menu1: battler {battler} differs from its party record: {wrong}")

    old = seen["party"]["menu1"][slot]["spdef"]
    if switching:
        battler, left, entered, species, loaded, level = move
        if (battler, left, entered, species, level) != (at, at // 2, slot, HYPNO, start):
            problems.append(f"switch record is battler {battler}, slot {left} to {entered}, species {species}, "
                            f"level {level}")
        if loaded != old:
            problems.append(f"the switch loaded Special Defense {loaded}, party has {old}")
        held = old  # what the battle holds going into the level up
        picks = [fields for _, fields in found("picked")]
        if picks != [(at, slot)]:
            problems.append(f"the party menu picks are {picks}, wanted {[(at, slot)]}")
    else:
        battler, target, index, species, copied, targets = move
        if (battler, target, index, species) != (at, 1, slot, CHANSEY):
            problems.append(f"transform record is battler {battler}, target {target}, slot {index}, species {species}")
        if copied != targets:
            problems.append(f"Transform copied Special Defense {copied}, the target has {targets}")
        if copied == old:
            problems.append(f"the copied Special Defense {copied} is the leveler's own")
        held = copied

    wanted_award = (at, slot, share, 1)
    if awards[0][1] != wanted_award:
        problems.append(f"first award record is {awards[0][1]}, wanted {wanted_award}")
    if [f for _, f in levelups] != [(at, slot)] * (end - start):
        problems.append(f"level up records are {[f for _, f in levelups]}, wanted {end - start} of {(at, slot)}")
    if any(i < awards[0][0] for i, _ in levelups):
        problems.append("a level up record precedes the experience award")

    before, after = seen["battler"]["menu2"], seen["battler"]["menu3"]
    party_before, party_after = seen["party"]["menu2"], seen["party"]["menu3"]
    if before[at]["index"] != slot or after[at]["index"] != slot or after[other]["index"] != 1 - at // 2:
        problems.append(f"menus 2 and 3 hold party slots {before[at]['index']}, {after[at]['index']}, "
                        f"{after[other]['index']}")
    if (party_before[slot]["level"], party_after[slot]["level"]) != (start, end):
        problems.append(f"leveler went {party_before[slot]['level']} to {party_after[slot]['level']}")
    for member in people:
        gained = party_after[member]["exp"] - party_before[member]["exp"]
        if gained != share:
            problems.append(f"party slot {member} gained {gained} Exp., wanted {share}")
        kept = [n for n in STATS if n != "hp" and party_before[member][n] != party_after[member][n]]
        if member != slot and kept:
            problems.append(f"party slot {member} changed: {kept}")
    new = party_after[slot]["spdef"]
    if levels_up != (new > old):
        problems.append(f"party Special Defense went {old} to {new}")

    # Just before the award the battle must still hold what the switch or the
    # copy gave it.
    moved = seen["battler"].get("switched" if switching else "transformed", {}).get(at)
    first = seen["battler"].get("award1", {}).get(at)
    if moved is None or first is None:
        return problems + [f"no battle record at the {name} or at the award"], []
    if first["index"] != slot or seen["party"]["award1"][slot]["spdef"] != old:
        problems.append(f"award1: party slot {first['index']}, party Special Defense "
                        f"{seen['party']['award1'][slot]['spdef']}")
    changed = [n for n in STATS[3:] if first[n] != moved[n]]
    if changed or first["spdef"] != held:
        problems.append(f"award1: battle stats changed before the award: {changed}, Sp. Def {first['spdef']}")

    tags = [f"lvl{n}" for n in range(start + 1, end + 1)]
    missing = [t for t in tags if t not in seen["battler"]]
    if missing:
        problems.append(f"no record of the level up box: {missing}")
    extra = [t for t in seen["battler"] if t.startswith("lvl") and t not in tags]
    if extra:
        problems.append(f"unexpected level up box: {extra}")
    for tag in [t for t in tags if t not in missing] + ["menu3", "menu4"]:
        battler, record = seen["battler"][tag][at], seen["party"][tag][slot]
        behind = [n for n in STATS if battler[n] != record[n]]
        if not levels_up:
            # No level, so nothing may be refreshed: a Transform copy stays whole.
            changed = [n for n in STATS[3:] if battler[n] != moved[n]]
            if changed or battler["spdef"] != held:
                problems.append(f"{tag}: battle stats refreshed without a level: {changed}")
            continue
        wanted = held if stale else record["spdef"]
        if battler["spdef"] != wanted:
            problems.append(f"{tag}: battle Special Defense is {battler['spdef']}, wanted {wanted}")
        expect = ["spdef"] if stale and record["spdef"] != held else []
        if behind != expect:
            problems.append(f"{tag}: battle stats behind the party record: {behind}, wanted {expect}")
        if slot and battler["spdef"] == seen["party"][tag][0]["spdef"]:
            problems.append(f"{tag}: battle Special Defense is the lead's, {battler['spdef']}")

    kept = [n for n in STATS if before[other][n] != after[other][n]]
    if kept:
        problems.append(f"the other battler's stats changed: {kept}")
    if after[at]["stages"] != dict.fromkeys(STAGE_NAMES, 6):
        problems.append(f"leveler's stages are {after[at]['stages']}")

    hits = seen["hits"]
    if len(hits) != 3:
        return problems + [f"{len(hits)} special attacks, wanted 3"], []
    problems += last_attack_order(scenario, seen) or judge_snapshots(kind, scenario, seen)
    first_hit = found("hit")[0][0]
    if switching:
        if first_hit < moved_at:
            problems.append("the first attack came before the switch finished")
        reads = [old, old, held if stale or not levels_up else new]
    else:
        reads = [old if first_hit < moved_at else held, held, held if stale or not levels_up else new]
    for number, (hit, spdef) in enumerate(zip(hits, reads), 1):
        attacker, target, attack, level, spatk, read, stage, taken = hit
        if (attacker, target, attack) != (3, at, WATER_GUN):
            problems.append(f"attack {number} was move {attack} from {attacker} at {target}")
        if (read, stage) != (spdef, 6):
            problems.append(f"attack {number} read Sp. Def {read} at stage {stage}, wanted {spdef} at 6")
        expected = min(seen["party"][f"menu{number}"][slot]["hp"],
                       damage(level, spatk, read, stage, WATER_GUN_POWER))
        if taken != expected:
            problems.append(f"attack {number} did {taken}, formula gives {expected}")
    if levels_up:
        level, spatk = hits[-1][3], hits[-1][4]
        if damage(level, spatk, held, 6, WATER_GUN_POWER) == damage(level, spatk, new, 6, WATER_GUN_POWER):
            problems.append("the old and new Special Defense give the same damage")
    gain = party_after[slot]["maxHP"] - party_before[slot]["maxHP"]
    if after[at]["hp"] != before[at]["hp"] - hits[1][-1] + gain:
        problems.append(f"HP {before[at]['hp']} - {hits[1][-1]} + {gain} is not {after[at]['hp']}")

    made = (f"switch: party slot {move[1]} to {move[2]}" if switching
            else f"Transform: target battler {move[1]}, copied Sp. Def {move[4]}")
    lines = [f"    battler {at}, party slot {slot}, level {start} to {end}; {made}",
             f"    Sp. Def before: party {old}, battle {first['spdef']}; recalculated party {new}; "
             f"refreshed battle {after[at]['spdef']}",
             "    Water Gun hits (Sp. Def read, damage): " + ", ".join(f"({h[5]}, {h[7]})" for h in hits)]
    return problems, lines


def after_level(tag):
    return tag.startswith("lvl") or tag in ("menu3", "menu4") or (tag.startswith("award") and tag != "award1")


def compare(kind, scenario, seen, stock):
    """Definitive against stock: everything but the fixed stat and its damage."""
    if stock is None or "menu3" not in stock["battler"]:
        return ["no stock result to compare with"]
    changed = kind == "fixed" and scenario in CHANGED
    at, slot_changed = CASES[scenario][0], leveler_slot(scenario)
    problems = []
    others = [e for e in stock["events"] if e[0] != "hit"]
    if [e for e in seen["events"] if e[0] != "hit"] != others:
        problems.append("the order of records differs from stock")
    if seen["party"].keys() != stock["party"].keys():
        return [f"records differ from stock: {sorted(seen['party'])} vs {sorted(stock['party'])}"]
    for tag in seen["party"]:
        # HP after the last attack differs by exactly the damage saved.
        saved = stock["hits"][-1][-1] - seen["hits"][-1][-1] if changed and tag == "menu4" else 0
        for slot, record in seen["party"][tag].items():
            other = dict(stock["party"][tag][slot])
            other["hp"] += saved if slot == slot_changed else 0
            if record != other:
                problems.append(f"{tag} party slot {slot} differs from stock: {record} vs {other}")
        for battler, record in seen["battler"][tag].items():
            other = dict(stock["battler"][tag][battler])
            if changed and battler == at and after_level(tag):
                other["spdef"] = record["spdef"]
                other["hp"] += saved
            if record != other:
                problems.append(f"{tag} battler {battler} differs from stock: {record} vs {other}")
    hits, others = seen["hits"], stock["hits"]
    if changed:
        hits, others = hits[:-1], others[:-1]
        # Stock's held value is the lower one, except where Transform copied a higher one.
        mine, theirs = seen["hits"][-1][-1], stock["hits"][-1][-1]
        if scenario == "transform-right":
            if not mine > theirs:
                problems.append("the last attack did no more damage than on stock")
        elif not mine < theirs:
            problems.append("the last attack did no less damage than on stock")
    if hits != others:
        problems.append(f"attacks differ from stock: {hits} vs {others}")
    return problems


def check_scratch(args, label, rom, stub):
    """The fixture's EWRAM must lie above everything the matching ELF places there."""
    out = subprocess.run([tool(args, "objdump"), "-h", str(REPO / f"{rom}.elf")], check=True,
                         capture_output=True, text=True).stdout
    used = [(int(vma, 16) + int(size, 16), name) for name, size, vma in
            re.findall(r"^\s*\d+\s+(\S+)\s+([0-9a-f]{8})\s+([0-9a-f]{8})", out, re.M)
            if 0x02000000 <= int(vma, 16) < 0x02040000 and int(size, 16)]
    if not used:
        sys.exit(f"{rom}.elf: no EWRAM section found")
    top, section = max(used)
    if not (top <= MAILBOX and MAILBOX + 48 <= STUB and STUB + len(stub) <= PARTY):
        sys.exit(f"{rom}.elf: fixture range collides (EWRAM ends at {top:#010x}, stub {len(stub)} bytes)")
    print(f"scratch {label}: EWRAM sections end at {top:#010x} ({section}); "
          f"fixture {MAILBOX:#010x}-{FIXTURE_END:#010x} is free")


def assess(label, scenario, text, stock, source):
    """The verdict on one log. Live runs, --replay and replay.py all use it.

    stock is what this returned as "seen" for the stock log of the same case.
    Returns (problems, detail lines, seen); seen is None unless the log passed, so
    that only a stock log with a good verdict is compared with.
    """
    seen, detail = None, []
    if text is None:
        problems = [f"no log at {source}"]
    else:
        problems = check_log(text, EDGE_RANGES if scenario in edge.CASES else RANGES)
        if problems:
            if len(problems) > 5:
                problems[5:] = [f"and {len(problems) - 5} more"]
            problems[-1] += f" (see {source})"
        elif scenario in edge.CASES:
            # The whole log is derived from the fixture: no stock log is needed.
            problems, detail = edge.judge(label, scenario, text)
            return problems, detail, None
        else:
            try:
                seen = parse_text(text)
                problems, detail = judge(label, scenario, seen)
            except UNUSABLE as error:
                seen, problems = None, [f"record missing or unusable: {error!r} (see {source})"]
    if label != "stock" and scenario not in edge.CASES:
        if stock is None:
            problems.append("stock comparison not run: there is no usable stock log for this case")
        elif seen and detail:
            try:
                problems = problems + compare(label, scenario, seen, stock)
            except UNUSABLE as error:
                problems.append(f"stock comparison not run: record missing or unusable: {error!r}")
    return problems, detail, None if problems else seen


def run(args, work, label, rom, scenario, stub, syms, stock):
    folder = work / f"{label}-{scenario}"
    if args.replay:
        log = folder / "run.log"
        return assess(label, scenario, read_log(log), stock, log)
    sym, functions = syms
    shutil.rmtree(folder, ignore_errors=True)
    folder.mkdir()
    path = Path(shutil.copy(REPO / f"{rom}.gba", folder))
    log, script = folder / "run.log", work / "autorun.lua"
    table = ",".join(f"{k}={v}" for k, v in sym.items())
    pair = lambda name: "{%d,%d}" % function_range(functions, sym[name])
    fixture = f"edge={edge.lua(scenario)}, " if scenario in edge.CASES else ""
    cfg = (f"local CFG = {{scenario='{scenario}', {fixture}log=[[{log}]], dir=[[{folder.as_posix()}]], "
           f"stub={{{','.join(map(str, stub))}}}, sym={{{table}}}, inverse={INVERSE}, "
           f"vblank={{{pair('VBlankIntr')},{pair('VBlankCB_Battle')}}}, "
           f"getexp={pair('Cmd_getexp')}, transform={pair('Cmd_transformdataexecution')}, "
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
            size, grew = 0, time.time()
            while time.time() < deadline and process.poll() is None and not finished(log):
                time.sleep(0.5)
                now = log.stat().st_size if log.exists() else 0
                if now != size:
                    size, grew = now, time.time()
                elif time.time() - grew >= args.stall:
                    print(f"{log}: no new log line for {args.stall} s; stopping mGBA", flush=True)
                    break
        finally:
            if process.poll() is None:
                process.kill()  # only the mGBA process started here
                process.wait()
    finally:
        if saved is None:
            settings.unlink(missing_ok=True)
        else:
            settings.write_bytes(saved)
    return assess(label, scenario, read_log(log), stock, log)


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--mgba", default=r"C:\mGBA-0.11.0\mGBA.exe")
    parser.add_argument("--msys", default=r"C:\msys64")
    parser.add_argument("--workdir", default=str(REPO / "build" / "spdef-test"),
                        help="must be outside %%TEMP%%, or mGBA stops on a warning dialog")
    parser.add_argument("--stock", default="pokefirered_rev1")
    parser.add_argument("--fixed", default="pokefireleafdefinitive_firered")
    parser.add_argument("--prefix", help="pre-fix Definitive, path without extension")
    parser.add_argument("--scenarios", nargs="+", default=list(CASES), choices=[*CASES, *edge.CASES])
    parser.add_argument("--timeout", type=int, default=300, help="seconds per mGBA run")
    parser.add_argument("--stall", type=int, default=120, help="stop mGBA after this many seconds with no new log line")
    parser.add_argument("--replay", action="store_true", help="judge the logs in --workdir; no mGBA")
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
        print("no pre-fix ROM: running stock and fixed Definitive only")
    stub, tables = None, dict.fromkeys(roms)
    if not args.replay:
        stub = build_stub(args, work)
        for label, rom in roms.items():
            check_scratch(args, label, rom, stub)
        tables = {label: symbols(args, rom) for label, rom in roms.items()}
    stock, failed = {}, {label: 0 for label in roms}
    for scenario in args.scenarios:
        for label, rom in roms.items():
            try:
                problems, detail, seen = run(args, work, label, rom, scenario, stub, tables[label],
                                             stock.get(scenario))
                if label == "stock":
                    stock[scenario] = seen
            except (OSError, ValueError, KeyError, IndexError) as error:
                problems, detail = [repr(error)], []
            failed[label] += bool(problems)
            verdict = "FAIL: " + "; ".join(problems) if problems else "PASS"
            game = game_of(work / f"{label}-{scenario}", work.name if args.replay else Path(rom).name)
            print(f"{game} {scenario:<14} {label:<6} {verdict}", flush=True)
            print("\n".join(detail), flush=True)
    for label, count in failed.items():
        print(f"{label} ({roms[label]}): {len(args.scenarios) - count}/{len(args.scenarios)} passed")
    sys.exit(1 if any(failed.values()) else 0)


if __name__ == "__main__":
    main()
