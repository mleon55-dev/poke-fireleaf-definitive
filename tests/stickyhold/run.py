#!/usr/bin/env python3
"""Sticky Hold knockout by Thief or Covet: stock FireRed/LeafGreen against FireLeaf Definitive.

Build first (make compare_firered compare_firered_rev1 compare_leafgreen
compare_leafgreen_rev1 fireleafdefinitive_firered fireleafdefinitive_leafgreen).
Each case starts a new game with no save file, so no existing save is read or
written. The fixture is described in sticky_hold_test.lua.

Retail skips the faint step when Sticky Hold blocks the theft: the holder stays
on screen at 0 HP and no "fainted" message prints. Stock is the control and must
show that. Definitive must faint the holder in these local battles, and otherwise
match stock. Link battles keep the retail path; no case here is a link battle.

The "link-*" cases test that branch only: BATTLE_TYPE_LINK is set while the
link check is evaluated and restored as soon as it returns, and a Definitive
build must then match stock exactly. Every Definitive case that reaches the
Sticky Hold script also records which way the check went.

Every verdict needs its records to be present and requires exact faint counts,
friendship and HP, and exact differences from stock.

The two-turn cases add Grudge and a mid-battle Ability change. They also need
Meowth's moves and PP, both battlers' Abilities and items before and after the
first turn, and the saved PP at the end. "-nogrudge" and "-noswap" are their
controls.

The "foe-*" cases are one turn of a double battle in which a foe steals from the
player's holder. They record the foe's target, move and move slot and its PP
before and after, and the holder's Grudge flag or the Skill Swap, with the same
kind of controls. They have no link-* form.

The "*-roleplay" and "*-trace" cases have the foe's holder gain Sticky Hold in
battle. They record who was about to copy from whom (holder and donor Abilities,
and the holder's item), the states around the copy and at the theft, and the hit
itself. "-plain" is each one's control: the holder gains Pickup instead.

The "enemy-*-roleplay" and "enemy-*-trace" cases are the player's side of the
same: the player's holder copies from the foe's Meowth, which then steals from
it. They also record the game flag the fixture sets and the secret base opponent
it puts in and takes out around the theft. --player-gain runs or replays only
these, so they can have a --work folder of their own; there the retail logs held
to the fixed expectations are the negative control, and pre-fix logs are judged
only if present.

The "*-trace-switch" and "*-trace-replace" cases bring the Trace holder in after
play has started, by the trainer AI's own switch or as the replacement for a
fainted lead. They also need a record of each switch or replacement and the
holder's picture as it arrives, and the log must show the holder coming in, the
Trace copy and the theft hit in that order. --replay --switchin-only judges just these, for
an archive that holds no other group; there is no pre-fix build for them, so the
negative control is that retail's logs fail the fixed expectations.

--roms names a folder holding the built .gba and .elf files, which are only
read; the default is the repository.

The "pair-*" cases are that gain in a double battle, with the holder on the
player's side ("-own") or the foe's ("-foe"). Besides the above they record every
battler's picture and item, and the logs name donor, recipient, attacker and
target by battler. They have no link-* form. An archive of these cases alone is
replayed without asking for any other.

The "bench-*" cases are double battles whose holder's side has a reserve: the
reserve replaces the knocked-out holder, or a Trace user comes in for a fainted
lead. Their verdicts, edited-log controls and replay are in replacement.py.
--replay --replacement-only judges just these.

To run the build from before the fix, keep its .gba and .elf in a folder; the
default is build/stickyhold-test/prefix/. It must behave as stock does.

--work chooses where stub, runs/ and prefix/ live, so a new run can leave older
logs alone. --replay judges the logs already under <work>/runs/ without
building or starting anything. An archive that has any two-turn, foe-*, roleplay
or trace case, or the note left when one is run, needs all of that group. One
with foe-* cases needs the two-turn ones too, and one with roleplay or trace
cases needs both; an older archive is judged on the cases it was made with. It also requires the pre-fix logs to fail the
fixed expectations in the affected cases, and each in-memory edit of a fixed log
to be rejected for its own reason.
"""
import argparse
import bisect
import hashlib
import shutil
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
sys.path.insert(0, str(HERE.parent / "roamer"))
from run import autorun_entry, build_stub, tool  # noqa: E402
sys.path.insert(0, str(HERE))
import replacement  # noqa: E402

SITES = ["Cmd_critcalc", "Cmd_adjustnormaldamage", "Cmd_accuracycheck",
         "BattleAI_SetupAIData", "BattleAI_ChooseMoveOrAction", "FindMonWithFlagsAndSuperEffective",
         "AbilityBattleEffects"]
SYMBOLS = SITES + """CB2_Overworld BattleMainCB2 CB2_UpdatePartyMenu gMain gPlayerParty gBattleMons
gBattlerControllerFuncs HandleInputChooseMove HandleInputChooseTarget gDisplayedStringBattle gRngValue
gMultiUsePlayerCursor gTrainers gTrainerBattleOpponent_A HandleFaintedMonActions SetMoveEffect
gBattleCommunication gSprites gMultiuseSpriteTemplate gBattlerSpriteIds gBattleOutcome gBattleResults
gSpeciesInfo gSaveBlock2Ptr Cmd_openpartyscreen Random ZeroPlayerPartyMons ScriptGiveMon SetMonMoveSlot FlagSet
gStatuses3 gBattlerAttacker gBattlerTarget gCurrentMove gCurrMovePos
gBattlerPartyIndexes gHealthboxSpriteIds gPartyMenu gEnemyParty gBattlerFainted gAbsentBattlerFlags
StartTrainerBattle GetMonData3 Cmd_jumpifword Cmd_tryfaintmon gBattleTypeFlags gBattlescriptCurrInstr
BattleScript_StickyHoldActivates BattleScript_MoveEnd Cmd_trycopyability
gActiveBattler BattleScriptPushCursorAndCallback BattleScript_TraceActivates
Cmd_switchindataupdate Cmd_switchineffects BattleScript_DoSwitchOut BattleScript_PursuitDmgOnSwitchOut
BattleScript_FaintedMonSendOutNew BattleScript_FaintedMonEnd""".split()
BATTLE_TYPE_DOUBLE, BATTLE_TYPE_LINK, BATTLE_TYPE_TRAINER = 1 << 0, 1 << 1, 1 << 3
INVERSE = pow(1103515245, -1, 1 << 32)  # undoes ISO_RANDOMIZE1's multiplier

SURVIVE = {"thief-survive", "covet-survive", "thief-survive-plain", "trick-sticky", "knockoff-sticky"}
CASES = ["thief-ko", "covet-ko", "thief-survive", "covet-survive", "thief-ko-plain", "covet-ko-plain",
         "thief-survive-plain", "thief-ko-noitem", "thief-ko-fullhands", "thief-ko-last", "covet-ko-last",
         "thief-ko-animsoff", "thief-ko-double", "thief-ko-double-plain", "thief-ko-dbond",
         "thief-ko-dbond-plain", "enemy-thief-ko", "enemy-thief-ko-plain", "trick-sticky",
         "knockoff-sticky"]
# Meowth takes one turn before the move under test.
TWO_TURN_CASES = [f"{move}-ko-{what}" for move in ("thief", "covet")
                  for what in ("grudge", "nogrudge", "swap", "noswap")]
TWO_TURN_NOTE = "two-turn-cases.txt"
# Double battles: a foe steals from the player's holder.
FOE_CASES = [f"foe-{move}-ko-{what}" for move in ("thief", "covet")
             for what in ("grudge", "nogrudge", "swap", "noswap")]
FOE_NOTE = "foe-doubles-cases.txt"
# The foe's holder gains its Ability in battle, by Role Play or by Trace.
GAIN_CASES = [f"{move}-ko-{route}{control}" for move in ("thief", "covet")
              for route in ("roleplay", "trace") for control in ("", "-plain")]
GAIN_NOTE = "gained-ability-cases.txt"
# The player's holder gains its Ability from the foe's Meowth, which then steals.
PLAYER_GAIN_CASES = [f"enemy-{name}" for name in GAIN_CASES]
PLAYER_GAIN_NOTE = "player-gained-ability-cases.txt"
FLAG_SYS_POKEMON_GET, TRAINER_BEN, SECRET_BASE = 0x828, 89, 0x400  # set by the fixture
# The Trace holder comes in after play has started.
SWITCHIN_CASES = [f"{move}-ko-trace-{how}{control}" for move in ("thief", "covet")
                  for how in ("switch", "replace") for control in ("", "-plain")]
SWITCHIN_NOTE = "trace-switchin-cases.txt"
ELECTRODE = 101  # the lead that the AI switches out
# The same gain in a double battle: "own" is the player's holder, "foe" the trainer's.
PAIR_CASES = [f"pair-{move}-ko-{route}-{side}{control}" for move in ("thief", "covet")
              for route in ("roleplay", "trace") for side in ("own", "foe") for control in ("", "-plain")]
PAIR_NOTE = "gained-ability-doubles-cases.txt"
# (holder, attacker, donor, holder's partner) by battler; 0 and 2 are the player's.
# Thief and Covet mirror each other, so every battler takes each of the first three.
PAIR_SLOTS = {("own", "thief"): (2, 1, 3, 0), ("own", "covet"): (0, 3, 1, 2),
              ("foe", "thief"): (1, 0, 2, 3), ("foe", "covet"): (3, 2, 0, 1)}
NUGGET, PEARL, STICKY_HOLD = 110, 106, 60
STENCH, PICKUP, STATUS3_GRUDGE = 1, 53, 1 << 14
TRACE, PORYGON = 36, 137
KEEN_EYE, STARDUST = 51, 108
ABILITY_NAMES = {STICKY_HOLD: "STICKY HOLD", PICKUP: "PICKUP"}
SPLASH, BODY_SLAM, SKILL_SWAP = 150, 34, 285
MOVE_IDS = {"thief": 168, "covet": 343}
MAX_PP = {168: 10, 343: 40, SPLASH: 40, BODY_SLAM: 15, SKILL_SWAP: 10}
RATTATA, PIDGEY, MEOWTH, GRIMER, SNORLAX = 19, 16, 52, 88, 143
FOE, HOLDER = 1, 2  # battlers in the foe-* cases
REV0_CASES = ["thief-ko", "covet-ko", "enemy-thief-ko", "thief-ko-plain"]  # archived for retail 1.0
END_KEYS = {f"party{slot}_{field}" for slot in (0, 1) for field in ("item", "exp", "friendship", "hp")} | {
    "outcome", "playerFaints", "foeFaints"}
FULL_HP = 106  # the level 50 Meowth


def sticky_case(name):
    """Cases where Sticky Hold blocks the theft."""
    return not name.endswith(("-plain", "-noswap")) and name != "thief-ko-noitem"


def affected(name):
    """Cases where retail loses the faint step."""
    return sticky_case(name) and name not in SURVIVE


def end_keys(name):
    if name not in TWO_TURN_CASES:
        return END_KEYS
    return END_KEYS | {f"party0_pp{slot}" for slot in (1, 2, 3)}


LINK_CASES = [f"link-{name}" for name in CASES + TWO_TURN_CASES + GAIN_CASES + PLAYER_GAIN_CASES
              + SWITCHIN_CASES if affected(name)]


def symbols(args, rom):
    text = subprocess.run([tool(args, "nm"), "-n", str(rom.with_suffix(".elf"))], check=True,
                          capture_output=True, text=True).stdout
    found, functions = {}, []
    for parts in (line.split() for line in text.splitlines()):
        if len(parts) == 3:
            found.setdefault(parts[2], []).append(int(parts[0], 16))
            if parts[1] in "tT" and parts[0].startswith("08"):
                functions.append(int(parts[0], 16))
    missing = set(SYMBOLS + ["HandleInputChooseAction"]) - set(found)
    if missing:
        sys.exit(f"{rom.name}: missing symbols {sorted(missing)}")
    table = {name: found[name][0] for name in SYMBOLS if len(found[name]) == 1}
    # Several controllers define the input handlers; the player's sit together.
    anchor = max(found["HandleInputChooseTarget"])
    for name in ("HandleInputChooseTarget", "HandleInputChooseMove", "HandleInputChooseAction"):
        table[name] = min(found[name], key=lambda a: abs(a - anchor))
    duplicated = [name for name in SYMBOLS if name not in table]
    if duplicated:
        sys.exit(f"{rom.name}: more than one of {duplicated}")
    if table["gMain"] != 0x030030F0:
        sys.exit(f"{rom.name}: gMain moved; update tests/roamer/stub.s")
    sites = {name: (table[name], functions[bisect.bisect(functions, table[name])]) for name in SITES}
    return table, sites


def parse(log):
    return parse_text(log.read_text(errors="replace") if log.exists() else "")


def parse_text(text):
    result = {"msgs": [], "state": {}, "sprites": {}, "pp": {}, "foepp": {}, "end": {}, "guard": [],
              "faintstep": [], "flagset": [], "secretbase": [], "restored": [], "switchin": [], "order": []}
    for line in text.splitlines():
        kind, *fields = line.split("|")
        # The order of the records the switch-in and pair-* cases rest on, repeats
        # included. Only the first switchin counts: the foe's next Pokemon makes
        # another one later.
        if kind in ("copy", "hit") or (kind == "switchin" and kind not in result["order"]):
            result["order"].append(kind)
        if kind == "msg":
            result["msgs"].append(fields[0])
        elif kind == "state":
            result["state"][fields[0]] = [tuple(int(v) for v in f.split(",")) for f in fields[1:]]
        elif kind == "sprites":
            drawn = [tuple(int(v) for v in s.split(":")) for s in fields[2].split()]
            result["sprites"][fields[0]] = (int(fields[1]), drawn, [int(v) for v in fields[3].split(",")])
        elif kind in ("pp", "foepp"):
            result[kind][fields[0]] = [tuple(int(v) for v in f.split(",")) for f in fields[1:]]
        elif kind == "hit":
            result[kind] = [int(v) for v in fields]
        elif kind == "copy":
            result[kind] = [fields[0]] + [int(v) for v in fields[1:]]
        elif kind == "switchin":
            result[kind].append([fields[0]] + [int(v) for v in fields[1:]])
        elif kind == "after":
            result["after"] = [int(v) for v in fields]
        elif kind in ("guard", "faintstep", "flagset", "secretbase", "restored"):
            result[kind].append([int(v) for v in fields])
        elif kind == "end":
            key, value = fields[0].split("=")
            result["end"][key] = int(value)
        else:
            result[kind] = "|".join(fields)
    return result


def count(seen, text):
    return sum(text in message for message in seen["msgs"])


def faint_counts(name, lost_faint):
    """(playerFaints, foeFaints) once the battle is over. A lost faint step takes
    one from the holder's side, and Destiny Bond's from the attacker's."""
    player = int(name.startswith("enemy") or "dbond" in name)
    # A replacement case has a lead, the holder and one more.
    foe = 1 if name.endswith("-last") else 3 if "double" in name or "-trace-replace" in name else 2
    if lost_faint:
        if name.startswith("enemy"):
            player -= 1
        else:
            foe -= 1
        if "dbond" in name:
            player -= 1
    return player, foe


def missing_records(kind, name, seen):
    """Records the verdict rests on that the log does not hold."""
    lost_faint = affected(name) and kind != "fixed"
    tags = ["before"]
    if name != "thief-ko-noitem":
        tags.append("sticky" if sticky_case(name) else "stole")
    if name not in SURVIVE:
        tags.append("exp")
        if not lost_faint:
            tags.append("fainted")
    if not name.endswith("-last"):
        tags.append("next")
    if name in ("thief-ko", "covet-ko"):
        tags.append("reshow")
    missing = [f"state|{tag}" for tag in tags + ["after"] if tag not in seen["state"]]
    if name.startswith("enemy"):
        tags.append("replace")
    missing += [f"sprites|{tag}" for tag in tags if tag not in seen["sprites"]]
    if name in GAIN_CASES:
        around = "entry" if "-trace" in name else "setup"
        missing += [f"state|{tag}" for tag in (around, "hit") if tag not in seen["state"]]
        missing += [] if "trainer" in seen["sprites"] else ["sprites|trainer"]
        missing += [record for record in ("copy", "hit") if record not in seen]
    if name in PLAYER_GAIN_CASES:
        around = ("entry", "hit") if "-trace" in name else ("hit",)
        missing += [f"state|{tag}" for tag in around if tag not in seen["state"]]
        missing += [] if "trainer" in seen["sprites"] else ["sprites|trainer"]
        missing += [record for record in ("copy", "hit") if record not in seen]
        missing += [record for record in ("flagset", "secretbase", "restored") if not seen[record]]
    if name in SWITCHIN_CASES:
        missing += [f"state|{tag}" for tag in ("setup", "entry", "hit") if tag not in seen["state"]]
        missing += [f"sprites|{tag}" for tag in ("entry", "trainer") if tag not in seen["sprites"]]
        missing += [record for record in ("copy", "hit") if record not in seen]
        missing += [] if seen["switchin"] else ["switchin"]
    if name in TWO_TURN_CASES:
        missing += [] if "setup" in seen["state"] else ["state|setup"]
        missing += [f"pp|{tag}" for tag in ("before", "setup", "after") if tag not in seen["pp"]]
        if name.endswith("grudge"):
            missing += [] if "grudge" in seen else ["grudge"]
    missing += [record for record in ("started", "after", "done") if record not in seen]
    if name in SURVIVE:
        missing += [] if "done-turn" in seen else ["done-turn"]
    else:
        missing += [f"end|{key}" for key in sorted(end_keys(name) - set(seen["end"]))]
    return missing


def judge_two_turn(kind, name, seen):
    """PP, Abilities, items and messages across the first turn and the knockout."""
    move = MOVE_IDS[name.split("-")[0]]
    grudge, swap, noswap = (name.endswith(f"-{what}") for what in ("grudge", "swap", "noswap"))
    drained = grudge and kind == "fixed"
    swaps = name.endswith(("-swap", "-noswap"))
    third = SKILL_SWAP if swaps else BODY_SLAM
    setup_slot, finisher = (2 if swap else 1), (0 if swaps else 2)
    problems = []

    def require(what, got, wanted):
        if got != wanted:
            problems.append(f"{what} {got}, wanted {wanted}")

    # (move, PP) in each of Meowth's slots, and then in the saved party.
    moves = [move, SPLASH, third]
    before = [MAX_PP[m] for m in moves]
    setup = list(before)
    setup[setup_slot] -= 1
    after = list(setup)
    after[0] = 0 if drained else after[0] - 1
    for tag, wanted in (("before", before), ("setup", setup), ("after", after)):
        require(f"moves and PP, {tag}", seen["pp"][tag], list(zip(moves, wanted)) + [(0, 0)])
    saved = list(after)
    saved[finisher] -= 1  # one more attack finishes the battle
    require("saved move PP", [seen["end"][f"party0_pp{slot}"] for slot in (1, 2, 3)], saved)

    # (Ability, item) of Meowth and of the holder before and after the first turn.
    if swaps:
        start = [(STICKY_HOLD, 0), (STENCH, NUGGET)]
    else:
        start = [(PICKUP, 0), (STICKY_HOLD, NUGGET)]
    turned = [(STENCH, 0), (STICKY_HOLD, NUGGET)] if swap else start
    for tag, wanted in (("before", start), ("setup", turned)):
        got = [(row[2], row[1]) for row in seen["state"][tag][:2]]
        require(f"(Ability, item) of Meowth and holder, {tag}", got, wanted)
    require("holder Ability after the move", seen["state"]["after"][1][2], turned[1][0])
    require("saved item of Meowth", seen["end"]["party0_item"], NUGGET if noswap else 0)

    require("Skill Swap messages", count(seen, "swapped abilities"), int(swap))
    require("theft messages", count(seen, "stole"), int(noswap))
    require("Grudge set up", count(seen, "bear a GRUDGE"), int(grudge))
    text = f"MEOWTH's {name.split('-')[0].upper()} lost all its PP due to the GRUDGE!"
    require(f"'{text}' printed", sum(m == text for m in seen["msgs"]), int(drained))
    require("Grudge messages of any kind", count(seen, "due to the GRUDGE"), int(drained))
    if "grudge" in seen:
        require("holder's Grudge flag before the move", bool(int(seen["grudge"]) & STATUS3_GRUDGE), grudge)
    return problems


def judge_gain(kind, name, seen):
    """How the foe's holder came by its Ability, and what it held throughout.
    Battler 0 is Meowth, the donor and attacker; battler 1 is the holder."""
    route = "trace" if "-trace" in name else "roleplay"
    move = MOVE_IDS[name.split("-")[0]]
    sticky = sticky_case(name)
    gained = STICKY_HOLD if sticky else PICKUP
    original, species, holder_name = ((TRACE, PORYGON, "PORYGON") if route == "trace"
                                      else (STENCH, GRIMER, "GRIMER"))
    problems = []

    def require(what, got, wanted):
        if got != wanted:
            problems.append(f"{what} {got}, wanted {wanted}")

    states = seen["state"]
    # Role Play copies on the first turn; Trace has copied before the first menu.
    before, copied = (("entry", "before") if route == "trace" else ("before", "setup"))
    require("copy record (route, holder, donor, holder Ability, donor Ability, holder item)", seen["copy"],
            [route, 1, 0, original, gained, NUGGET])
    for tag, ability, when in ((before, original, "before the copy"), (copied, gained, "after the copy"),
                               ("hit", gained, "at the hit")):
        donor, holder = states[tag][0], states[tag][1]
        require(f"species (donor, holder) {when}", (donor[3], holder[3]), (MEOWTH, species))
        require(f"holder (Ability, item) {when}", (holder[2], holder[1]), (ability, NUGGET))
        require(f"donor (Ability, item) {when}", (donor[2], donor[1]), (gained, 0))
    full = states[before][1][0]
    require("holder alive before the copy", full > 0, True)
    require("holder HP after the copy and at the hit", (states[copied][1][0], states["hit"][1][0]), (full, full))
    require("holder HP once the move has resolved", states["after"][1][0], 0)
    require("holder Ability after the move", states["after"][1][2], gained)

    attacker, target, used, slot, _, flags = seen["hit"]
    require("hit (attacker, target, move, slot)", (attacker, target, used, slot), (0, 1, move, 0))
    require("battle flags at the hit (double, link, trainer)",
            tuple(bool(flags & bit) for bit in (BATTLE_TYPE_DOUBLE, BATTLE_TYPE_LINK, BATTLE_TYPE_TRAINER)),
            (False, False, True))

    verb = "TRACED" if route == "trace" else "copied"
    message = f"Foe {holder_name} {verb} MEOWTH's {ABILITY_NAMES[gained]}!"
    require(f"copy messages '{message}'", sum(m == message for m in seen["msgs"]), 1)
    require("copy messages of either kind", count(seen, " TRACED ") + count(seen, " copied "), 1)
    require("theft messages", count(seen, "stole"), int(not sticky))
    require("saved item of Meowth", seen["end"]["party0_item"], 0 if sticky else NUGGET)
    return problems


def judge_player_gain(kind, name, seen):
    """The same from the player's side. Battler 0 is the holder; battler 1 is the
    foe's Meowth, the donor and then the thief."""
    route = "trace" if "-trace" in name else "roleplay"
    move = MOVE_IDS[name.split("-")[1]]
    sticky = sticky_case(name)
    gained = STICKY_HOLD if sticky else PICKUP
    original, species, holder_name = ((TRACE, PORYGON, "PORYGON") if route == "trace"
                                      else (STENCH, GRIMER, "GRIMER"))
    problems = []

    def require(what, got, wanted):
        if got != wanted:
            problems.append(f"{what} {got}, wanted {wanted}")

    states = seen["state"]
    require("copy record (route, holder, donor, holder Ability, donor Ability, holder item)", seen["copy"],
            [route, 0, 1, original, gained, NUGGET])
    # Trace has copied before the first menu. Role Play and the theft share a turn.
    checks = ([("entry", original, "before the copy"), ("before", gained, "after the copy"),
               ("hit", gained, "at the hit")] if route == "trace"
              else [("before", original, "before the copy"), ("hit", gained, "at the hit")])
    for tag, ability, when in checks:
        holder, donor = states[tag][0], states[tag][1]
        require(f"species (holder, donor) {when}", (holder[3], donor[3]), (species, MEOWTH))
        require(f"holder (Ability, item) {when}", (holder[2], holder[1]), (ability, NUGGET))
        require(f"donor (Ability, item) {when}", (donor[2], donor[1]), (gained, 0))
    full = states[checks[0][0]][0][0]
    if route == "trace":
        require("holder alive before the copy", full > 0, True)
    else:
        require("holder HP before the copy", full, 1)
    require("holder HP at the hit", states["hit"][0][0], full)
    require("holder HP once the move has resolved", states["after"][0][0], 0)
    require("holder Ability after the move", states["after"][0][2], gained)

    def kinds(flags):
        return tuple(bool(flags & bit) for bit in (BATTLE_TYPE_DOUBLE, BATTLE_TYPE_LINK, BATTLE_TYPE_TRAINER))

    attacker, target, used, slot, _, flags = seen["hit"]
    require("hit (attacker, target, move, slot)", (attacker, target, used, slot), (1, 0, move, 0))
    require("battle flags at the hit (double, link, trainer)", kinds(flags), (False, False, True))

    # What the fixture sets so that a foe may steal in an ordinary battle.
    require("game flags set", seen["flagset"], [[FLAG_SYS_POKEMON_GET]])
    require("secret base changes (opponent, now)", [row[:2] for row in seen["secretbase"]],
            [[TRAINER_BEN, SECRET_BASE]])
    require("battle flags at the secret base change (double, link, trainer)",
            [kinds(row[2]) for row in seen["secretbase"]], [(False, False, True)])
    require("opponent restored", seen["restored"], [[TRAINER_BEN]])

    verb = "TRACED" if route == "trace" else "copied"
    message = f"{holder_name} {verb} Foe MEOWTH's {ABILITY_NAMES[gained]}!"
    require(f"copy messages '{message}'", sum(m == message for m in seen["msgs"]), 1)
    require("copy messages of either kind", count(seen, " TRACED ") + count(seen, " copied "), 1)
    require("theft messages", count(seen, "stole"), int(not sticky))
    require("saved item of the holder", seen["end"]["party0_item"], NUGGET if sticky else 0)
    require("saved item of the reserve", seen["end"]["party1_item"], 0)
    return problems


def judge_switchin(name, seen):
    """A Trace Porygon that comes in after play has started. Battler 0 is Meowth,
    the donor and attacker; battler 1 is the slot the holder arrives in."""
    voluntary = "-trace-switch" in name
    move = MOVE_IDS[name.split("-")[0]]
    sticky = sticky_case(name)
    gained = STICKY_HOLD if sticky else PICKUP
    lead = ELECTRODE if voluntary else RATTATA
    problems = []

    def require(what, got, wanted):
        if got != wanted:
            problems.append(f"{what} {got}, wanted {wanted}")

    # (how, battler, who left, was it standing, who arrived). The holder arrives,
    # and after its knockout the foe's remaining Pokemon does.
    records = [(how, battler, out, out_hp > 0, into) for how, battler, out, out_hp, into, _ in seen["switchin"]]
    require("switch-in records", records,
            [("switch" if voluntary else "replace", 1, lead, voluntary, PORYGON),
             ("replace", 1, PORYGON, False, lead)])
    require("holder Ability as it arrived", seen["switchin"][0][5], TRACE)
    # The holder comes in, then Trace copies, then the theft lands.
    require("event order", " > ".join(seen["order"]), "switchin > copy > hit")

    states = seen["state"]
    require("species in the holder's slot at the start", states["before"][1][3], lead)
    opening = states["setup"][1]
    require("species in the holder's slot after the first turn", opening[3], lead if voluntary else PORYGON)
    if voluntary:
        require("lead hit and still standing", 0 < opening[0] < states["before"][1][0], True)

    require("copy record (route, holder, donor, holder Ability, donor Ability, holder item)", seen["copy"],
            ["trace", 1, 0, TRACE, gained, NUGGET])
    for tag, ability, when in (("entry", TRACE, "at entry"), ("hit", gained, "at the hit")):
        donor, holder = states[tag][0], states[tag][1]
        require(f"species (donor, holder) {when}", (donor[3], holder[3]), (MEOWTH, PORYGON))
        require(f"holder (Ability, item) {when}", (holder[2], holder[1]), (ability, NUGGET))
        require(f"donor (Ability, item) {when}", (donor[2], donor[1]), (gained, 0))
    full = states["entry"][1][0]
    require("holder alive at entry", full > 0, True)
    require("holder HP at the hit", states["hit"][1][0], full)
    require("holder HP once the move has resolved", states["after"][1][0], 0)
    require("holder Ability after the move", states["after"][1][2], gained)
    require("holder drawn at entry", seen["sprites"]["entry"][0], 1)

    attacker, target, used, slot, _, flags = seen["hit"]
    require("hit (attacker, target, move, slot)", (attacker, target, used, slot), (0, 1, move, 0))
    require("battle flags at the hit (double, link, trainer)",
            tuple(bool(flags & bit) for bit in (BATTLE_TYPE_DOUBLE, BATTLE_TYPE_LINK, BATTLE_TYPE_TRAINER)),
            (False, False, True))

    message = f"Foe PORYGON TRACED MEOWTH's {ABILITY_NAMES[gained]}!"
    require(f"copy messages '{message}'", sum(m == message for m in seen["msgs"]), 1)
    require("copy messages of either kind", count(seen, " TRACED ") + count(seen, " copied "), 1)
    require("'sent out PORYGON!' messages", count(seen, "sent out PORYGON!"), 1)
    require("'withdrew ELECTRODE!' messages", count(seen, "withdrew ELECTRODE!"), int(voluntary))
    require("withdrawal messages of any kind", count(seen, "withdrew "), int(voluntary))
    require("theft messages", count(seen, "stole"), int(not sticky))
    require("saved item of Meowth", seen["end"]["party0_item"], 0 if sticky else NUGGET)
    return problems


def missing_foe_records(kind, name, seen):
    """The same for a foe-* case."""
    lost_faint = affected(name) and kind != "fixed"
    tags = ["before", "sticky" if sticky_case(name) else "stole", "exp", "next"]
    if not lost_faint:
        tags.append("fainted")
    missing = [f"state|{tag}" for tag in tags + ["hit", "after"] if tag not in seen["state"]]
    missing += [f"sprites|{tag}" for tag in tags + ["trainer"] if tag not in seen["sprites"]]
    missing += [f"foepp|{tag}" for tag in ("before", "hit", "after") if tag not in seen["foepp"]]
    missing += [record for record in ("hit", "started", "after", "done") if record not in seen]
    missing += [f"end|{key}" for key in sorted(end_keys(name) - set(seen["end"]))]
    return missing


def judge_foe(kind, name, seen):
    """A double battle in which the foe on battler 1 knocks out the player's
    Grimer on battler 2 with Thief or Covet."""
    if "error" in seen:
        return [f"the script stopped: {seen['error']}"], ""
    missing = missing_foe_records(kind, name, seen)
    if missing:
        return [f"missing records: {', '.join(missing)}"], ""
    fixed = kind == "fixed"
    move_name, what = name.split("-")[1], name.split("-")[-1]
    move = MOVE_IDS[move_name]
    grudge, nogrudge, swap, noswap = (what == w for w in ("grudge", "nogrudge", "swap", "noswap"))
    sticky, lost_faint = sticky_case(name), affected(name) and not fixed
    drained = grudge and fixed
    problems = []

    def require(what, got, wanted):
        if got != wanted:
            problems.append(f"{what} {got}, wanted {wanted}")

    states, pp = seen["state"], seen["foepp"]
    before, at_hit, after = states["before"], states["hit"], states["after"]

    # Who hit whom, with what, from which slot, and in what kind of battle.
    attacker, target, used, slot, statuses, flags = seen["hit"]
    require("hit (attacker, target, move, slot)", (attacker, target, used, slot), (FOE, HOLDER, move, 1))
    require("battle flags at the hit (double, link, trainer)",
            tuple(bool(flags & bit) for bit in (BATTLE_TYPE_DOUBLE, BATTLE_TYPE_LINK, BATTLE_TYPE_TRAINER)),
            (True, False, True))
    require("Grudge at the hit", bool(statuses & STATUS3_GRUDGE), grudge)
    mate = SNORLAX if grudge or nogrudge else MEOWTH
    require("species by battler", [row[3] for row in at_hit], [mate, RATTATA, GRIMER, PIDGEY])

    # The foe's PP, slot by slot. Only the slot that scored the knockout moves.
    start = [(SPLASH, MAX_PP[SPLASH]), (move, MAX_PP[move]), (0, 0), (0, 0)]
    spent = list(start)
    spent[1] = (move, 0 if drained else MAX_PP[move] - 1)
    for tag, wanted in (("before", start), ("hit", start), ("after", spent)):
        require(f"foe moves and PP, {tag}", pp[tag], wanted)

    # (Ability, item) of the holder, and of the teammate where the case sets it.
    held = (STENCH, NUGGET) if swap or noswap else (STICKY_HOLD, NUGGET)
    hit_held = (STICKY_HOLD, NUGGET) if swap else held
    require("holder (Ability, item) before", (before[HOLDER][2], before[HOLDER][1]), held)
    require("holder (Ability, item) at the hit", (at_hit[HOLDER][2], at_hit[HOLDER][1]), hit_held)
    if swap or noswap:
        require("teammate (Ability, item) before", (before[0][2], before[0][1]), (STICKY_HOLD, 0))
        require("teammate (Ability, item) at the hit", (at_hit[0][2], at_hit[0][1]),
                (STENCH, 0) if swap else (STICKY_HOLD, 0))
    require("holder Ability after the move", after[HOLDER][2], hit_held[0])
    require("foe's item at the hit", at_hit[FOE][1], 0)
    items = (after[FOE][1], after[HOLDER][1])
    require("items (thief, holder)", items, (NUGGET, 0) if noswap else (0, NUGGET))

    # The knockout itself: only the holder loses HP.
    require("holder HP before and at the hit", (before[HOLDER][0], at_hit[HOLDER][0]), (1, 1))
    require("holder HP after the move", after[HOLDER][0], 0)
    others = [before[b][0] for b in (0, FOE, 3)]
    require("other battlers' HP after the move", [after[b][0] for b in (0, FOE, 3)], others)

    require("Sticky Hold messages", count(seen, "STICKY HOLD made"), int(sticky))
    require("theft messages", count(seen, "stole"), int(noswap))
    require("Skill Swap messages", count(seen, "swapped abilities"), int(swap))
    require("Grudge set up", count(seen, "bear a GRUDGE"), int(grudge))
    text = f"Foe RATTATA's {move_name.upper()} lost all its PP due to the GRUDGE!"
    require(f"'{text}' printed", sum(m == text for m in seen["msgs"]), int(drained))
    require("Grudge messages of any kind", count(seen, "due to the GRUDGE"), int(drained))
    fainted = sum(m.strip() == "GRIMER fainted!" for m in seen["msgs"])
    require("holder faint messages", fainted, int(not lost_faint))

    end = seen["end"]
    require("battle outcome", end["outcome"], 1)
    require("faint counts (player, foe)", (end["playerFaints"], end["foeFaints"]), (int(not lost_faint), 2))
    require("friendship (teammate, holder)", (end["party0_friendship"], end["party1_friendship"]),
            (70, 70 if lost_faint else 69))
    require("saved HP of the holder", end["party1_hp"], 0)
    require("saved HP of the teammate", end["party0_hp"], before[0][0])
    require("saved items (teammate, holder)", (end["party0_item"], end["party1_item"]),
            (0, 0 if noswap else NUGGET))

    # The holder's picture. No party screen rebuilds the battle screen here.
    detail = []
    for tag in ("exp", "next", "trainer"):
        if tag not in seen["sprites"]:
            continue
        still = seen["sprites"][tag][0]
        detail.append(f"{tag}:holder_drawn={still}")
        if bool(still) != lost_faint:
            problems.append(f"holder picture {'still drawn' if still else 'gone'} at {tag}")
    _, drawn, owned = seen["sprites"]["next"]
    strays = [s for s in drawn if s[0] != owned[s[1]] or states["next"][s[1]][0] == 0]
    detail.append(f"strays={len(strays)}")
    if [s[1] for s in strays] != ([HOLDER] if lost_faint else []):
        problems.append(f"pictures on screen that no living battler owns: {strays}, owned {owned}")

    detail.insert(0, f"hit={attacker}>{target} slot={slot} items={items} "
                     f"ability={before[HOLDER][2]}>{at_hit[HOLDER][2]} "
                     f"pp={pp['hit'][1][1]}>{pp['after'][1][1]} "
                     f"sticky={count(seen, 'STICKY HOLD made')} fainted={fainted}")
    return problems, " ".join(detail)


def pair_case(name):
    """A pair-* name as (move, route, side, battlers)."""
    _, move, _, route, side = name.split("-")[:5]
    return move, route, side, PAIR_SLOTS[side, move]


def missing_pair_records(kind, name, seen):
    """The same for a pair-* case."""
    _, route, side, _ = pair_case(name)
    lost_faint = affected(name) and kind != "fixed"
    tags = ["before", "sticky" if sticky_case(name) else "stole", "exp", "next", "trainer"]
    if not lost_faint:
        tags.append("fainted")
    states = tags + ["hit", "after"]
    states += ["entry"] if route == "trace" else ["setup"] if side == "foe" else []
    missing = [f"state|{tag}" for tag in states if tag not in seen["state"]]
    missing += [f"sprites|{tag}" for tag in tags if tag not in seen["sprites"]]
    missing += [record for record in ("copy", "hit", "started", "after", "done") if record not in seen]
    missing += [f"end|{key}" for key in sorted(END_KEYS - set(seen["end"]))]
    return missing


def judge_pair(kind, name, seen):
    """A double battle in which the holder copies the donor's Ability and the
    attacker on the other side then knocks it out with Thief or Covet."""
    if "error" in seen:
        return [f"the script stopped: {seen['error']}"], ""
    missing = missing_pair_records(kind, name, seen)
    if missing:
        return [f"missing records: {', '.join(missing)}"], ""
    move_name, route, side, (holder, attacker, donor, partner) = pair_case(name)
    own = side == "own"
    sticky, lost_faint = sticky_case(name), affected(name) and kind != "fixed"
    move = MOVE_IDS[move_name]
    gained = STICKY_HOLD if sticky else PICKUP
    original, species, holder_name = ((TRACE, PORYGON, "PORYGON") if route == "trace"
                                      else (STENCH, GRIMER, "GRIMER"))
    problems = []

    def require(what, got, wanted):
        if got != wanted:
            problems.append(f"{what} {got}, wanted {wanted}")

    def by_battler(of_holder, of_attacker, of_donor, of_partner):
        row = [None] * 4
        row[holder], row[attacker], row[donor], row[partner] = of_holder, of_attacker, of_donor, of_partner
        return row

    states = seen["state"]

    def column(tag, field):
        return [row[field] for row in states[tag]]

    # Who copied from whom. The donor is the game's own record of it.
    require("copy record (route, holder, donor, holder Ability, donor Ability, holder item)", seen["copy"],
            [route, holder, donor, original, gained, NUGGET])
    order = seen["order"]
    require("number of copy records", order.count("copy"), 1)
    if order.index("copy") > order.index("hit"):
        problems.append("copy record follows the theft hit")
    require("species by battler at the hit", column("hit", 3), by_battler(species, PIDGEY, MEOWTH, RATTATA))
    before_copy = "entry" if route == "trace" else "before"
    copied = "before" if route == "trace" else "hit" if own else "setup"
    third = states["before"][partner][2]  # Run Away or Guts, by personality
    for tag, ability, when in ((before_copy, original, "before the copy"), (copied, gained, "after the copy"),
                               ("hit", gained, "at the hit"), ("after", gained, "after the move")):
        require(f"Abilities {when}", column(tag, 2), by_battler(ability, KEEN_EYE, gained, third))

    hitter, target, used, slot, _, flags = seen["hit"]
    require("hit (attacker, target, move, slot)", (hitter, target, used, slot), (attacker, holder, move, int(own)))
    require("battle flags at the hit (double, link, trainer)",
            tuple(bool(flags & bit) for bit in (BATTLE_TYPE_DOUBLE, BATTLE_TYPE_LINK, BATTLE_TYPE_TRAINER)),
            (True, False, True))

    # HP and items, battler by battler. Only the holder loses HP.
    full = column("before", 0)
    if own:
        require("holder HP before the move", full[holder], 1)
    require("every battler alive before the move", all(full), True)
    require("HP at the hit", column("hit", 0), full)
    left = by_battler(0, full[attacker], full[donor], full[partner])
    require("HP after the move", column("after", 0), left)
    require("HP after the move, after record", seen["after"], left)
    held = by_battler(NUGGET, 0, PEARL, STARDUST)
    moved = by_battler(NUGGET, 0, PEARL, STARDUST) if sticky else by_battler(0, NUGGET, PEARL, STARDUST)
    for tag, wanted, when in (("before", held, "before the move"), ("hit", held, "at the hit"),
                              ("after", moved, "after the move")):
        require(f"items {when}", column(tag, 1), wanted)
    # Nothing may change anyone's HP between the theft and the next turn, so who is
    # alive then comes from the HP verified after the theft, not from that record.
    require("HP at the next turn", column("next", 0), left)
    # Giving Exp. Points clears a fainted battler's item, in retail and Definitive
    # alike, so later records show the items of the living only.
    for tag, hp, when in (("next", left, "at the next turn"),
                          ("trainer", column("trainer", 0), "on the trainer's screen")):
        require(f"items {when}", column(tag, 1), [moved[b] if hp[b] else 0 for b in range(4)])

    prefix = {battler: "" if battler in (0, 2) else "Foe " for battler in range(4)}
    verb = "TRACED" if route == "trace" else "copied"
    message = f"{prefix[holder]}{holder_name} {verb} {prefix[donor]}MEOWTH's {ABILITY_NAMES[gained]}!"
    require(f"copy messages '{message}'", sum(m == message for m in seen["msgs"]), 1)
    require("copy messages of either kind", count(seen, " TRACED ") + count(seen, " copied "), 1)
    require("Sticky Hold messages", count(seen, "STICKY HOLD made"), int(sticky))
    theft = f"{prefix[attacker]}PIDGEY stole {prefix[holder]}{holder_name}'s NUGGET!"
    require(f"theft messages '{theft}'", sum(m == theft for m in seen["msgs"]), int(not sticky))
    require("theft messages of any kind", count(seen, "stole"), int(not sticky))
    fainted = sum(m.strip() == f"{prefix[holder]}{holder_name} fainted!" for m in seen["msgs"])
    require("holder faint messages", fainted, int(not lost_faint))

    # The knockout goes on the holder's side's counter.
    end = seen["end"]
    require("battle outcome", end["outcome"], 1)
    wanted = (int(not lost_faint), 2) if own else (0, 2 - int(lost_faint))
    require("faint counts (player, foe)", (end["playerFaints"], end["foeFaints"]), wanted)
    saved = {}  # the player's two Pokemon by party slot: (item, HP, friendship)
    if own:
        saved[holder // 2] = (moved[holder], 0, 70 if lost_faint else 69)
        saved[partner // 2] = (STARDUST, full[partner], 70)
    else:
        saved[attacker // 2] = (moved[attacker], full[attacker], 70)
        saved[donor // 2] = (PEARL, full[donor], 70)
    for index, field in enumerate(("item", "hp", "friendship")):
        require(f"saved {field} by party slot", (end[f"party0_{field}"], end[f"party1_{field}"]),
                (saved[0][index], saved[1][index]))

    # Every battler's picture, identified by the sprite it had before the move.
    _, drawn, owned = seen["sprites"]["before"]
    pictures = {b: (i, b, s) for i, b, s, _, _ in drawn if i == owned[b]}
    require("species drawn before the move", [pictures.get(b, (0, 0, 0))[2] for b in range(4)],
            by_battler(species, PIDGEY, MEOWTH, RATTATA))
    require("pictures drawn before the move", len(drawn), 4)
    detail = []
    for tag in ("exp", "next", "trainer"):
        still, drawn, _ = seen["sprites"][tag]
        listed = [picture[:3] for picture in drawn]
        shown = [b for b in range(4) if pictures.get(b) in listed]
        hp = left if tag == "next" else column(tag, 0)
        wanted = [b for b in range(4) if hp[b] > 0 or (lost_faint and b == holder)]
        detail.append(f"{tag}:drawn={shown}")
        require(f"battlers drawn at {tag}", shown, wanted)
        if bool(still) != lost_faint:
            problems.append(f"holder picture {'still drawn' if still else 'gone'} at {tag}")
        if tag != "trainer":  # the trainer's own picture uses the same template
            require(f"other pictures at {tag}", [p for p in listed if p not in pictures.values()], [])

    detail.insert(0, f"holder={holder} donor={donor} hit={hitter}>{target} "
                     f"ability={states[before_copy][holder][2]}>{states['hit'][holder][2]} "
                     f"items={column('after', 1)} faints=({end['playerFaints']}, {end['foeFaints']})")
    return problems, " ".join(detail)


def judge(kind, name, seen):
    if name in PAIR_CASES:
        return judge_pair(kind, name, seen)
    if name in FOE_CASES:
        return judge_foe(kind, name, seen)
    fixed = kind == "fixed"
    holder = 0 if name.startswith("enemy") else 1
    thief = 1 - holder
    sticky = sticky_case(name)
    survive = name in SURVIVE
    lost_faint = affected(name) and not fixed
    if "error" in seen:
        return [f"the script stopped: {seen['error']}"], ""
    missing = missing_records(kind, name, seen)
    if missing:
        return [f"missing records: {', '.join(missing)}"], ""
    problems = []

    def require(what, got, wanted):
        if got != wanted:
            problems.append(f"{what} {got}, wanted {wanted}")

    require("Sticky Hold messages", count(seen, "STICKY HOLD made"), int(sticky))
    after = seen["state"]["after"]
    if (after[holder][0] > 0) != survive:
        problems.append(f"holder HP {after[holder][0]} after the move")
    if sticky:
        require("holder Ability", after[holder][2], STICKY_HOLD)

    # Who has the item once the move has resolved.
    # A holder that comes in later is not in its slot at the first menu.
    start = seen["state"]["entry" if name in SWITCHIN_CASES else "before"]
    items = (after[thief][1], after[holder][1])
    if name == "thief-ko-noitem":
        wanted = (0, 0)
    elif sticky:
        wanted = (start[thief][1], start[holder][1])
    else:
        wanted = (NUGGET, 0)
    require("items (thief, holder)", items, wanted)

    fainted = count(seen, "PORYGON fainted" if "-trace" in name else "GRIMER fainted")
    require("holder faint messages", fainted, int(not survive and not lost_faint))

    # What a knockout does besides the picture.
    if not survive:
        end = seen["end"]
        enemy, dbond = name.startswith("enemy"), "dbond" in name
        require("battle outcome", end["outcome"], 1)
        require("faint counts (player, foe)", (end["playerFaints"], end["foeFaints"]),
                faint_counts(name, lost_faint))
        # The level 5 Meowth of the Role Play cases costs less than the level 50 one.
        lower = dbond or (name in PLAYER_GAIN_CASES and "-roleplay" in name)
        friendship = 70 if lost_faint else 69 if lower else 65 if enemy else 70
        require("party0_friendship", end["party0_friendship"], friendship)
        require("party1_friendship", end["party1_friendship"], 70)
        require("party0_hp", end["party0_hp"], 0 if enemy or (dbond and not lost_faint) else FULL_HP)
    if "dbond" in name:
        took = int(not lost_faint)
        attacker_hp = FULL_HP if lost_faint else 0
        require("Destiny Bond set up", count(seen, "trying to take its foe with it"), 1)
        require("Destiny Bond message printed", count(seen, "GRIMER took MEOWTH with it"), took)
        require("attacker faint messages", sum(m.strip() == "MEOWTH fainted!" for m in seen["msgs"]), took)
        require("attacker HP after the move", seen["after"][thief], attacker_hp)
        require("attacker HP in the after state", after[thief][0], attacker_hp)

    # Sprites. After a knockout the holder's picture must be gone by the time
    # Exp. Points print and at the next turn.
    detail = []
    for tag in ("replace", "exp", "next", "reshow", "trainer"):
        if tag not in seen["sprites"]:
            continue
        still, drawn, owned = seen["sprites"][tag]
        detail.append(f"{tag}:holder_drawn={still}")
        # A rebuilt battle screen (the party screen) draws no fainted battler.
        rebuilt = (tag == "reshow" or (holder == 0 and tag != "replace")
                   or (tag == "trainer" and name in ("thief-ko", "covet-ko")))  # after the party screen
        if not survive and bool(still) != (lost_faint and not rebuilt):
            problems.append(f"holder picture {'still drawn' if still else 'gone'} at {tag}")
    if "next" in seen["sprites"]:
        state = seen["state"]["next"]
        _, drawn, owned = seen["sprites"]["next"]
        strays = [s for s in drawn if s[0] != owned[s[1]] or state[s[1]][0] == 0] if len(owned) > 1 else []
        detail.append(f"strays={len(strays)}")
        if bool(strays) != (lost_faint and holder == 1):
            problems.append(f"pictures on screen that no living battler owns: {strays}, owned {owned}")

    detail.insert(0, f"hp_after={seen['after'][holder]} items={items} "
                     f"sticky={count(seen, 'STICKY HOLD made')} fainted={fainted}")
    if name in GAIN_CASES:
        problems += judge_gain(kind, name, seen)
        states = seen["state"]
        early = states["entry" if "-trace" in name else "before"][1]
        detail.insert(1, f"ability={early[2]}>{states['hit'][1][2]} item={early[1]}>{states['hit'][1][1]} "
                         f"donor={states['hit'][0][2]}")
    if name in PLAYER_GAIN_CASES:
        problems += judge_player_gain(kind, name, seen)
        states = seen["state"]
        early = states["entry" if "-trace" in name else "before"][0]
        detail.insert(1, f"ability={early[2]}>{states['hit'][0][2]} item={early[1]}>{states['hit'][0][1]} "
                         f"donor={states['hit'][1][2]}")
    if name in SWITCHIN_CASES:
        problems += judge_switchin(name, seen)
        entry, hit = seen["state"]["entry"][1], seen["state"]["hit"][1]
        first = seen["switchin"][0]
        detail.insert(1, f"{first[0]}={first[2]}>{first[4]} ability={entry[2]}>{hit[2]} item={entry[1]}>{hit[1]} "
                         f"donor={seen['state']['hit'][0][2]}")
    if name in TWO_TURN_CASES:
        problems += judge_two_turn(kind, name, seen)
        states = seen["state"]
        detail.insert(1, f"ability={states['before'][1][2]}>{states['setup'][1][2]} "
                         f"pp={seen['pp']['setup'][0][1]}>{seen['pp']['after'][0][1]}>{seen['end']['party0_pp1']}")
    return problems, " ".join(detail)


def knockout_changes(name):
    """How the end values of a fixed affected case must differ from stock."""
    if name in PAIR_CASES:
        _, _, side, battlers = pair_case(name)
        if side == "foe":
            return {"foeFaints": 1}
        return {"playerFaints": 1, f"party{battlers[0] // 2}_friendship": -1}
    if name in FOE_CASES:
        return {"playerFaints": 1, "party1_friendship": -1}
    if "dbond" in name:
        # Meowth faints too, so Pidgey takes the second knockout and its Exp.
        return {"foeFaints": 1, "playerFaints": 1, "party0_hp": -FULL_HP, "party0_friendship": -1,
                "party0_exp": -252, "party1_exp": 60}
    if name.startswith("enemy"):
        lower = name in PLAYER_GAIN_CASES and "-roleplay" in name
        return {"playerFaints": 1, "party0_friendship": -1 if lower else -5}
    if name.endswith("-grudge"):
        # The move keeps one PP short of full in retail and has none here.
        return {"foeFaints": 1, "party0_pp1": 1 - MAX_PP[MOVE_IDS[name.split("-")[0]]]}
    return {"foeFaints": 1}


def sentences(seen):
    """Battle messages alone. The move menu writes its names, PP and type into the
    same buffer, and which of those a frame catches varies with the build."""
    return [m for m in seen["msgs"] if m.rstrip().endswith(("!", "?", "."))]


def compare(kind, name, seen, stock):
    """A Definitive build against the matching stock game."""
    changed = kind == "fixed" and affected(name)
    keys = set() if name in SURVIVE else end_keys(name)
    if "after" not in stock or set(stock["end"]) != keys:
        return ["the stock control lacks records"]
    problems = []
    after, end = list(stock["after"]), dict(stock["end"])
    if changed:
        for key, change in knockout_changes(name).items():
            end[key] += change
        if "dbond" in name:
            after[0] = 0
    if seen.get("after") != after:
        problems.append(f"HP after the move {seen.get('after')}, wanted {after} from stock")
    differs = sorted(k for k in set(seen["end"]) | set(end) if seen["end"].get(k) != end.get(k))
    if differs:
        problems.append("end values against stock: "
                        + ", ".join(f"{k} {seen['end'].get(k)}, wanted {end.get(k)}" for k in differs))
    said = sentences if name in FOE_CASES + PLAYER_GAIN_CASES + PAIR_CASES else lambda log: log["msgs"]
    if not changed and said(seen) != said(stock):
        problems.append("messages differ from stock")
    if name in FOE_CASES + GAIN_CASES + PLAYER_GAIN_CASES + SWITCHIN_CASES + PAIR_CASES:
        # The same attacker hit the same holder from the same slot in both games.
        if seen.get("hit") != stock.get("hit"):
            problems.append(f"hit {seen.get('hit')}, wanted {stock.get('hit')} from stock")
    if name in GAIN_CASES + PLAYER_GAIN_CASES + SWITCHIN_CASES + PAIR_CASES and seen.get("copy") != stock.get("copy"):
        problems.append(f"copy {seen.get('copy')}, wanted {stock.get('copy')} from stock")
    if name in SWITCHIN_CASES and seen["switchin"] != stock["switchin"]:
        problems.append(f"switch-in records {seen['switchin']}, wanted {stock['switchin']} from stock")
    if name in FOE_CASES:
        for tag in ("before", "hit"):
            if seen["foepp"].get(tag) != stock["foepp"].get(tag):
                problems.append(f"foe PP at {tag} differs from stock")
    return problems


def verdict(kind, name, text, stock=None):
    seen = parse_text(text)
    problems, _ = judge(kind, name, seen)
    if stock is not None:
        problems += compare(kind, name, seen, parse_text(stock))
    return problems


def drop(start):
    """An edit that removes the records beginning with start."""
    def edit(text):
        lines = text.splitlines()
        kept = [line for line in lines if not line.startswith(start)]
        assert len(kept) < len(lines), f"no record begins with {start}"
        return "\n".join(kept)
    return edit


def number(start, column, part, old, new):
    """An edit of one value: the part-th comma-separated number in the column-th
    field of the one record that begins with start."""
    def edit(text):
        lines = text.splitlines()
        found = [i for i, line in enumerate(lines) if line.startswith(start)]
        assert len(found) == 1, f"{len(found)} records begin with {start}"
        fields = lines[found[0]].split("|")
        parts = fields[column].split(",")
        assert parts[part] == str(old), f"{start}: {parts[part]} there, not {old}"
        parts[part] = str(new)
        fields[column] = ",".join(parts)
        lines[found[0]] = "|".join(fields)
        return "\n".join(lines)
    return edit


def change(old, new):
    """An edit that rewrites the one record that begins with old."""
    def edit(text):
        lines = text.splitlines()
        found = [i for i, line in enumerate(lines) if line.startswith(old)]
        assert len(found) == 1, f"{len(found)} records begin with {old}"
        lines[found[0]] = new + lines[found[0]][len(old):]
        return "\n".join(lines)
    return edit


# (what is done to a fixed log, case, edit, the reason it must be rejected for)
MUTATIONS = [
    ("remove foeFaints", "thief-ko", drop("end|foeFaints="), "missing records: end|foeFaints"),
    ("remove playerFaints", "thief-ko-dbond", drop("end|playerFaints="), "missing records: end|playerFaints"),
    ("remove friendship", "enemy-thief-ko", drop("end|party0_friendship="),
     "missing records: end|party0_friendship"),
    ("remove attacker's end HP", "thief-ko-dbond", drop("end|party0_hp="), "missing records: end|party0_hp"),
    ("remove after record", "thief-ko", drop("after|"), "missing records: after"),
    ("remove after state", "thief-ko", drop("state|after|"), "missing records: state|after"),
    ("remove Exp. sprites", "thief-ko", drop("sprites|exp|"), "missing records: sprites|exp"),
    ("remove next-turn sprites", "thief-ko", drop("sprites|next|"), "missing records: sprites|next"),
    ("remove party-screen sprites", "thief-ko", drop("sprites|reshow|"), "missing records: sprites|reshow"),
    ("remove replacement sprites", "enemy-thief-ko", drop("sprites|replace|"),
     "missing records: sprites|replace"),
    ("remove survivor's turn end", "thief-survive", drop("done-turn|"), "missing records: done-turn"),
    ("remove holder faint message", "thief-ko", drop("msg|Foe GRIMER fainted"), "holder faint messages 0, wanted 1"),
    ("retail foe faint count", "thief-ko", change("end|foeFaints=2", "end|foeFaints=1"),
     "faint counts (player, foe) (0, 1), wanted (0, 2)"),
    ("retail player faint count", "enemy-thief-ko", change("end|playerFaints=1", "end|playerFaints=0"),
     "faint counts (player, foe) (0, 2), wanted (1, 2)"),
    ("retail attacker faint count", "thief-ko-dbond", change("end|playerFaints=1", "end|playerFaints=0"),
     "faint counts (player, foe) (0, 2), wanted (1, 2)"),
    ("retail holder faint count", "thief-ko-dbond", change("end|foeFaints=2", "end|foeFaints=1"),
     "faint counts (player, foe) (1, 1), wanted (1, 2)"),
    ("retail friendship", "enemy-thief-ko", change("end|party0_friendship=65", "end|party0_friendship=70"),
     "party0_friendship 70, wanted 65"),
    ("remove Destiny Bond message", "thief-ko-dbond", drop("msg|Foe GRIMER took MEOWTH"),
     "Destiny Bond message printed 0, wanted 1"),
    ("remove Meowth's faint message", "thief-ko-dbond", drop("msg|MEOWTH fainted!"),
     "attacker faint messages 0, wanted 1"),
    ("restore HP, after record", "thief-ko-dbond", change("after|0|", "after|106|"),
     "attacker HP after the move 106, wanted 0"),
    ("restore HP, after state", "thief-ko-dbond", change("state|after|0,", "state|after|106,"),
     "attacker HP in the after state 106, wanted 0"),
    ("restore HP, end value", "thief-ko-dbond", change("end|party0_hp=0", "end|party0_hp=106"),
     "party0_hp 106, wanted 0"),
]


# The same for the two-turn cases. In a state record field 2 is Meowth and 3 the
# holder, each "hp,item,ability,species". In a pp record field 2 is the first move.
TWO_TURN_MUTATIONS = [
    ("remove PP after the move", "thief-ko-grudge", drop("pp|after|"), "missing records: pp|after"),
    ("remove PP after first turn", "covet-ko-nogrudge", drop("pp|setup|"), "missing records: pp|setup"),
    ("remove saved PP", "thief-ko-grudge", drop("end|party0_pp1="), "missing records: end|party0_pp1"),
    ("remove Grudge flag", "covet-ko-grudge", drop("grudge|"), "missing records: grudge"),
    ("remove state after change", "thief-ko-swap", drop("state|setup|"), "missing records: state|setup"),
    ("remove theft sprites", "covet-ko-noswap", drop("sprites|stole|"), "missing records: sprites|stole"),
    ("Thief not drained", "thief-ko-grudge", number("pp|after|", 2, 1, 0, 9), "moves and PP, after"),
    ("Covet not drained", "covet-ko-grudge", number("pp|after|", 2, 1, 0, 39), "moves and PP, after"),
    ("drain without Grudge", "thief-ko-nogrudge", number("pp|after|", 2, 1, 9, 0), "moves and PP, after"),
    ("short PP at the start", "thief-ko-grudge", number("pp|before|", 2, 1, 10, 1), "moves and PP, before"),
    ("wrong saved PP, Grudge", "covet-ko-grudge", change("end|party0_pp1=0", "end|party0_pp1=39"),
     "saved move PP"),
    ("wrong saved PP, control", "covet-ko-nogrudge", change("end|party0_pp1=39", "end|party0_pp1=0"),
     "saved move PP"),
    ("remove Grudge drain message", "thief-ko-grudge", drop("msg|MEOWTH's THIEF lost all"),
     "printed 0, wanted 1"),
    ("Grudge flag clear", "thief-ko-grudge", change("grudge|16384", "grudge|0"), "Grudge flag before the move"),
    ("Sticky Hold from the start", "thief-ko-swap", number("state|before|", 3, 2, 1, 60),
     "(Ability, item) of Meowth and holder, before"),
    ("Ability not gained", "covet-ko-swap", number("state|setup|", 3, 2, 60, 1),
     "(Ability, item) of Meowth and holder, setup"),
    ("control gains the Ability", "thief-ko-noswap", number("state|setup|", 3, 2, 1, 60),
     "(Ability, item) of Meowth and holder, setup"),
    ("Ability lost by the knockout", "thief-ko-swap", number("state|after|", 3, 2, 60, 1),
     "holder Ability after the move"),
    ("holder without item", "thief-ko-swap", number("state|setup|", 3, 1, 110, 0),
     "(Ability, item) of Meowth and holder, setup"),
    ("item stolen through Sticky Hold", "covet-ko-swap", number("state|after|", 2, 1, 0, 110),
     "items (thief, holder)"),
    ("control steals nothing", "thief-ko-noswap", number("state|after|", 2, 1, 110, 0),
     "items (thief, holder)"),
    ("control does not keep item", "covet-ko-noswap", change("end|party0_item=110", "end|party0_item=0"),
     "saved item of Meowth"),
    ("remove Skill Swap message", "thief-ko-swap", drop("msg|MEOWTH swapped abilities"),
     "Skill Swap messages 0, wanted 1"),
]


# The same for the foe-* cases. In a state record field 2 is battler 0, 3 the
# foe and 4 the holder; in a foepp record field 3 is the theft move; a hit record
# is hit|attacker|target|move|slot|statuses|flags.
FOE_MUTATIONS = [
    ("remove the hit record", "foe-thief-ko-grudge", drop("hit|"), "missing records: hit"),
    ("remove state at the hit", "foe-covet-ko-swap", drop("state|hit|"), "missing records: state|hit"),
    ("remove foe PP at the hit", "foe-thief-ko-nogrudge", drop("foepp|hit|"), "missing records: foepp|hit"),
    ("remove foe PP after", "foe-covet-ko-grudge", drop("foepp|after|"), "missing records: foepp|after"),
    ("remove holder's saved item", "foe-thief-ko-noswap", drop("end|party1_item="),
     "missing records: end|party1_item"),
    ("remove knockout count", "foe-covet-ko-nogrudge", drop("end|playerFaints="),
     "missing records: end|playerFaints"),
    ("remove next-turn picture", "foe-thief-ko-swap", drop("sprites|next|"), "missing records: sprites|next"),
    ("teammate hit instead", "foe-thief-ko-grudge", number("hit|", 2, 0, 2, 0), "hit (attacker, target"),
    ("other move slot", "foe-covet-ko-grudge", number("hit|", 4, 0, 1, 0), "hit (attacker, target"),
    ("Grudge off at the hit", "foe-thief-ko-grudge", number("hit|", 5, 0, 16384, 0), "Grudge at the hit"),
    ("Thief not drained", "foe-thief-ko-grudge", number("foepp|after|", 3, 1, 0, 9), "foe moves and PP, after"),
    ("Covet not drained", "foe-covet-ko-grudge", number("foepp|after|", 3, 1, 0, 39), "foe moves and PP, after"),
    ("drain without Grudge", "foe-thief-ko-nogrudge", number("foepp|after|", 3, 1, 9, 0),
     "foe moves and PP, after"),
    ("other slot drained", "foe-covet-ko-grudge", number("foepp|after|", 2, 1, 40, 0),
     "foe moves and PP, after"),
    ("remove drain message", "foe-thief-ko-grudge", drop("msg|Foe RATTATA's THIEF lost all"),
     "printed 0, wanted 1"),
    ("Sticky Hold from the start", "foe-thief-ko-swap", number("state|before|", 4, 2, 1, 60),
     "holder (Ability, item) before"),
    ("Ability not gained", "foe-covet-ko-swap", number("state|hit|", 4, 2, 60, 1),
     "holder (Ability, item) at the hit"),
    ("control gains the Ability", "foe-thief-ko-noswap", number("state|hit|", 4, 2, 1, 60),
     "holder (Ability, item) at the hit"),
    ("holder without item", "foe-thief-ko-swap", number("state|hit|", 4, 1, 110, 0),
     "holder (Ability, item) at the hit"),
    ("item stolen through Sticky Hold", "foe-covet-ko-swap", number("state|after|", 3, 1, 0, 110),
     "items (thief, holder)"),
    ("control steals nothing", "foe-covet-ko-noswap", number("state|after|", 3, 1, 110, 0),
     "items (thief, holder)"),
    ("holder survives", "foe-thief-ko-nogrudge", number("state|after|", 4, 0, 0, 1), "holder HP after the move"),
    ("remove Skill Swap message", "foe-thief-ko-swap", drop("msg|MEOWTH swapped abilities"),
     "Skill Swap messages 0, wanted 1"),
    ("remove holder faint message", "foe-covet-ko-swap", drop("msg|GRIMER fainted"),
     "holder faint messages 0, wanted 1"),
    ("retail player faint count", "foe-thief-ko-grudge",
     change("end|playerFaints=1", "end|playerFaints=0"), "faint counts (player, foe) (0, 2), wanted (1, 2)"),
    ("retail holder friendship", "foe-covet-ko-grudge",
     change("end|party1_friendship=69", "end|party1_friendship=70"), "friendship (teammate, holder)"),
    ("picture left on screen", "foe-thief-ko-swap", number("sprites|next|", 2, 0, 0, 1),
     "holder picture still drawn at next"),
    ("remove trainer-screen picture", "foe-thief-ko-grudge", drop("sprites|trainer|"),
     "missing records: sprites|trainer"),
]
# Keep the names apart from the two-turn ones, which skip messages go by.
FOE_MUTATIONS = [(f"foe: {what}", *rest) for what, *rest in FOE_MUTATIONS]


# The same for the roleplay and trace cases. In a state record field 2 is the
# donor and 3 the holder; a copy record is
# copy|route|holder|donor|holderAbility|donorAbility|holderItem.
GAIN_MUTATIONS = [
    ("remove the Role Play record", "thief-ko-roleplay", drop("copy|"), "missing records: copy"),
    ("remove the Trace record", "thief-ko-trace", drop("copy|"), "missing records: copy"),
    ("remove state after Role Play", "covet-ko-roleplay", drop("state|setup|"), "missing records: state|setup"),
    ("remove state at Trace entry", "covet-ko-trace", drop("state|entry|"), "missing records: state|entry"),
    ("remove state at the hit", "thief-ko-roleplay", drop("state|hit|"), "missing records: state|hit"),
    ("remove the hit record", "thief-ko-trace", drop("hit|"), "missing records: hit"),
    ("remove item before the move", "covet-ko-roleplay", drop("state|before|"), "missing records: state|before"),
    ("remove knockout count", "covet-ko-trace", drop("end|foeFaints="), "missing records: end|foeFaints"),
    ("remove Meowth's saved item", "thief-ko-trace-plain", drop("end|party0_item="),
     "missing records: end|party0_item"),
    ("remove Exp. sprites", "covet-ko-roleplay", drop("sprites|exp|"), "missing records: sprites|exp"),
    ("remove next-turn picture", "covet-ko-trace", drop("sprites|next|"), "missing records: sprites|next"),
    ("remove trainer-screen picture", "thief-ko-trace", drop("sprites|trainer|"),
     "missing records: sprites|trainer"),
    ("remove Grimer's faint message", "thief-ko-roleplay", drop("msg|Foe GRIMER fainted"),
     "holder faint messages 0, wanted 1"),
    ("remove Porygon's faint message", "thief-ko-trace", drop("msg|Foe PORYGON fainted"),
     "holder faint messages 0, wanted 1"),
    ("remove Role Play message", "covet-ko-roleplay", drop("msg|Foe GRIMER copied"), "copy messages"),
    ("remove Trace message", "covet-ko-trace", drop("msg|Foe PORYGON TRACED"), "copy messages"),
    ("Sticky Hold before Role Play", "thief-ko-roleplay", number("state|before|", 3, 2, 1, 60),
     "holder (Ability, item) before the copy"),
    ("already traced at entry", "thief-ko-trace", number("state|entry|", 3, 2, 36, 60),
     "holder (Ability, item) before the copy"),
    ("Role Play gains nothing", "covet-ko-roleplay", number("state|hit|", 3, 2, 60, 1),
     "holder (Ability, item) at the hit"),
    ("Trace gains nothing", "covet-ko-trace", number("state|hit|", 3, 2, 60, 36),
     "holder (Ability, item) at the hit"),
    ("Role Play control gains it", "thief-ko-roleplay-plain", number("state|hit|", 3, 2, 53, 60),
     "holder (Ability, item) at the hit"),
    ("Trace control gains it", "covet-ko-trace-plain", number("state|before|", 3, 2, 53, 60),
     "holder (Ability, item) after the copy"),
    ("holder without item", "thief-ko-trace", number("state|hit|", 3, 1, 110, 0),
     "holder (Ability, item) at the hit"),
    ("other donor Ability", "thief-ko-roleplay", change("copy|roleplay|1|0|1|60|", "copy|roleplay|1|0|1|53|"),
     "copy record"),
    ("item stolen through Sticky Hold", "covet-ko-roleplay", number("state|after|", 3, 1, 110, 0),
     "items (thief, holder)"),
    ("control steals nothing", "thief-ko-trace-plain", number("state|after|", 2, 1, 110, 0),
     "items (thief, holder)"),
    ("holder survives", "covet-ko-trace", number("state|after|", 3, 0, 0, 1), "holder HP 1 after the move"),
    ("retail count after Role Play", "thief-ko-roleplay", change("end|foeFaints=2", "end|foeFaints=1"),
     "faint counts (player, foe) (0, 1), wanted (0, 2)"),
    ("retail count after Trace", "thief-ko-trace", change("end|foeFaints=2", "end|foeFaints=1"),
     "faint counts (player, foe) (0, 1), wanted (0, 2)"),
    ("Grimer left on trainer screen", "thief-ko-roleplay", number("sprites|trainer|", 2, 0, 0, 1),
     "holder picture still drawn at trainer"),
    ("Porygon left at the next turn", "covet-ko-trace", number("sprites|next|", 2, 0, 0, 1),
     "holder picture still drawn at next"),
]
GAIN_MUTATIONS = [(f"gain: {what}", *rest) for what, *rest in GAIN_MUTATIONS]


# The same for the player-side cases. In a state record field 2 is the holder and
# 3 the donor.
PLAYER_GAIN_MUTATIONS = [
    ("remove the Role Play record", "enemy-thief-ko-roleplay", drop("copy|"), "missing records: copy"),
    ("remove the Trace record", "enemy-covet-ko-trace", drop("copy|"), "missing records: copy"),
    ("remove Role Play message", "enemy-covet-ko-roleplay", drop("msg|GRIMER copied"), "copy messages"),
    ("remove Trace message", "enemy-thief-ko-trace", drop("msg|PORYGON TRACED"), "copy messages"),
    ("remove state at Trace entry", "enemy-covet-ko-trace", drop("state|entry|"), "missing records: state|entry"),
    ("remove state at the hit", "enemy-thief-ko-roleplay", drop("state|hit|"), "missing records: state|hit"),
    ("remove the hit record", "enemy-thief-ko-trace", drop("hit|"), "missing records: hit"),
    ("remove Grimer's faint message", "enemy-thief-ko-roleplay", drop("msg|GRIMER fainted"),
     "holder faint messages 0, wanted 1"),
    ("remove Porygon's faint message", "enemy-covet-ko-trace", drop("msg|PORYGON fainted"),
     "holder faint messages 0, wanted 1"),
    ("remove knockout count", "enemy-covet-ko-roleplay", drop("end|playerFaints="),
     "missing records: end|playerFaints"),
    ("remove friendship", "enemy-thief-ko-trace", drop("end|party0_friendship="),
     "missing records: end|party0_friendship"),
    ("remove replacement picture", "enemy-covet-ko-roleplay", drop("sprites|replace|"),
     "missing records: sprites|replace"),
    ("remove fixture flag", "enemy-thief-ko-roleplay", drop("flagset|"), "missing records: flagset"),
    ("remove secret base record", "enemy-covet-ko-trace", drop("secretbase|"), "missing records: secretbase"),
    ("remove restore record", "enemy-thief-ko-trace", drop("restored|"), "missing records: restored"),
    ("no secret base", "enemy-covet-ko-roleplay", change("secretbase|89|1024|", "secretbase|89|89|"),
     "secret base changes"),
    ("opponent left changed", "enemy-thief-ko-roleplay", change("restored|89", "restored|1024"),
     "opponent restored"),
    ("Sticky Hold before Role Play", "enemy-thief-ko-roleplay", number("state|before|", 2, 2, 1, 60),
     "holder (Ability, item) before the copy"),
    ("already traced at entry", "enemy-thief-ko-trace", number("state|entry|", 2, 2, 36, 60),
     "holder (Ability, item) before the copy"),
    ("Role Play gains nothing", "enemy-covet-ko-roleplay", number("state|hit|", 2, 2, 60, 1),
     "holder (Ability, item) at the hit"),
    ("Trace gains nothing", "enemy-covet-ko-trace", number("state|hit|", 2, 2, 60, 36),
     "holder (Ability, item) at the hit"),
    ("Role Play control gains it", "enemy-thief-ko-roleplay-plain", number("state|hit|", 2, 2, 53, 60),
     "holder (Ability, item) at the hit"),
    ("Trace control gains it", "enemy-covet-ko-trace-plain", number("state|before|", 2, 2, 53, 60),
     "holder (Ability, item) after the copy"),
    ("other donor Ability", "enemy-thief-ko-roleplay",
     change("copy|roleplay|0|1|1|60|", "copy|roleplay|0|1|1|53|"), "copy record"),
    ("holder without item", "enemy-thief-ko-trace", number("state|hit|", 2, 1, 110, 0),
     "holder (Ability, item) at the hit"),
    ("other move slot", "enemy-covet-ko-trace", number("hit|", 4, 0, 0, 1), "hit (attacker, target"),
    ("item stolen through Sticky Hold", "enemy-covet-ko-roleplay", number("state|after|", 2, 1, 110, 0),
     "items (thief, holder)"),
    ("control steals nothing", "enemy-thief-ko-trace-plain", number("state|after|", 3, 1, 110, 0),
     "items (thief, holder)"),
    ("saved item lost", "enemy-thief-ko-trace", change("end|party0_item=110", "end|party0_item=0"),
     "saved item of the holder"),
    ("holder survives", "enemy-covet-ko-trace", number("state|after|", 2, 0, 0, 1), "holder HP 1 after the move"),
    ("retail count after Role Play", "enemy-thief-ko-roleplay",
     change("end|playerFaints=1", "end|playerFaints=0"), "faint counts (player, foe) (0, 2), wanted (1, 2)"),
    ("retail count after Trace", "enemy-covet-ko-trace",
     change("end|playerFaints=1", "end|playerFaints=0"), "faint counts (player, foe) (0, 2), wanted (1, 2)"),
    ("retail friendship after Role Play", "enemy-covet-ko-roleplay",
     change("end|party0_friendship=69", "end|party0_friendship=70"), "party0_friendship 70, wanted 69"),
    ("retail friendship after Trace", "enemy-thief-ko-trace",
     change("end|party0_friendship=65", "end|party0_friendship=70"), "party0_friendship 70, wanted 65"),
    ("picture left at replacement", "enemy-thief-ko-roleplay", number("sprites|replace|", 2, 0, 0, 1),
     "holder picture still drawn at replace"),
]
PLAYER_GAIN_MUTATIONS = [(f"player gain: {what}", *rest) for what, *rest in PLAYER_GAIN_MUTATIONS]


def without(part):
    """An edit that removes the records containing part."""
    def edit(text):
        lines = text.splitlines()
        kept = [line for line in lines if part not in line]
        assert len(kept) < len(lines), f"no record contains {part}"
        return "\n".join(kept)
    return edit


def move(record, anchor, after=False):
    """An edit that moves the one record beginning with record to just before,
    or after, the first record beginning with anchor."""
    def edit(text):
        lines = text.splitlines()
        found = [i for i, line in enumerate(lines) if line.startswith(record)]
        assert len(found) == 1, f"{len(found)} records begin with {record}"
        moved = lines.pop(found[0])
        at = next((i for i, line in enumerate(lines) if line.startswith(anchor)), None)
        assert at is not None, f"no record begins with {anchor}"
        lines.insert(at + after, moved)
        return "\n".join(lines)
    return edit


# The same for the switch-in cases. A switchin record is
# switchin|how|battler|outSpecies|outHp|inSpecies|inAbility.
SWITCHIN_MUTATIONS = [
    ("remove the voluntary switch record", "thief-ko-trace-switch", drop("switchin|switch|"), "switch-in records"),
    ("remove every replacement record", "thief-ko-trace-replace", drop("switchin|"), "missing records: switchin"),
    ("remove the copy record", "covet-ko-trace-switch", drop("copy|"), "missing records: copy"),
    ("remove the copy record, replacement", "covet-ko-trace-replace", drop("copy|"), "missing records: copy"),
    ("remove state at entry", "thief-ko-trace-switch", drop("state|entry|"), "missing records: state|entry"),
    ("remove picture at entry", "covet-ko-trace-replace", drop("sprites|entry|"), "missing records: sprites|entry"),
    ("remove state at the hit", "covet-ko-trace-switch", drop("state|hit|"), "missing records: state|hit"),
    ("remove the hit record", "thief-ko-trace-replace", drop("hit|"), "missing records: hit"),
    ("remove Trace message", "covet-ko-trace-switch", without("PORYGON TRACED"), "copy messages"),
    ("remove send-out message", "thief-ko-trace-replace", without("sent out PORYGON!"),
     "'sent out PORYGON!' messages 0, wanted 1"),
    ("remove withdrawal message", "thief-ko-trace-switch", without("withdrew ELECTRODE!"),
     "'withdrew ELECTRODE!' messages 0, wanted 1"),
    ("switch recorded as replacement", "covet-ko-trace-switch",
     change("switchin|switch|", "switchin|replace|"), "switch-in records"),
    ("holder was the lead", "thief-ko-trace-switch",
     change("switchin|switch|1|101|", "switchin|switch|1|137|"), "switch-in records"),
    ("replaced a standing lead", "covet-ko-trace-replace",
     change("switchin|replace|1|19|0|", "switchin|replace|1|19|5|"), "switch-in records"),
    ("already traced at entry", "thief-ko-trace-switch", number("state|entry|", 3, 2, 36, 60),
     "holder (Ability, item) at entry"),
    ("Trace gains nothing", "covet-ko-trace-replace", number("state|hit|", 3, 2, 60, 36),
     "holder (Ability, item) at the hit"),
    ("control gains Sticky Hold", "thief-ko-trace-switch-plain", number("state|hit|", 3, 2, 53, 60),
     "holder (Ability, item) at the hit"),
    ("item stolen through Sticky Hold", "covet-ko-trace-switch", number("state|after|", 3, 1, 110, 0),
     "items (thief, holder)"),
    ("control steals nothing", "covet-ko-trace-replace-plain", number("state|after|", 2, 1, 110, 0),
     "items (thief, holder)"),
    ("holder survives", "thief-ko-trace-replace", number("state|after|", 3, 0, 0, 1), "holder HP 1 after the move"),
    ("retail count, switch", "thief-ko-trace-switch", change("end|foeFaints=2", "end|foeFaints=1"),
     "faint counts (player, foe) (0, 1), wanted (0, 2)"),
    ("retail count, replacement", "covet-ko-trace-replace", change("end|foeFaints=3", "end|foeFaints=2"),
     "faint counts (player, foe) (0, 2), wanted (0, 3)"),
    ("holder left at the next turn", "thief-ko-trace-switch", number("sprites|next|", 2, 0, 0, 1),
     "holder picture still drawn at next"),
    ("holder left on trainer screen", "covet-ko-trace-replace", number("sprites|trainer|", 2, 0, 0, 1),
     "holder picture still drawn at trainer"),
    # Every record is present and unchanged; only the order is wrong. These must
    # be rejected for that alone.
    ("copy before the switch", "thief-ko-trace-switch", move("copy|trace|", "switchin|"), "event order"),
    ("copy after the hit, switch", "covet-ko-trace-switch", move("copy|trace|", "hit|", after=True),
     "event order"),
    ("copy before the replacement", "covet-ko-trace-replace", move("copy|trace|", "switchin|"), "event order"),
    ("copy after the hit, replacement", "thief-ko-trace-replace", move("copy|trace|", "hit|", after=True),
     "event order"),
]
SWITCHIN_MUTATIONS = [(f"switch-in: {what}", *rest) for what, *rest in SWITCHIN_MUTATIONS]


def replay_switchin(work):
    """Judge the switch-in logs from retail 1.1 and Definitive. Reads only."""
    runs = work / "runs"
    paths = {(label, game, name): runs / f"{label}-{game}{suffix}-{name}" / "run.log"
             for label, suffix in (("stock", "_rev1"), ("fixed", ""))
             for game in ("firered", "leafgreen") for name in SWITCHIN_CASES}

    def digest():
        total = hashlib.sha256()
        for path in sorted(paths.values()):
            if path.is_file():
                total.update(path.parent.name.encode() + path.read_bytes())
        return total.hexdigest()

    before, failures = digest(), []
    logs = {key: path.read_text(errors="replace") for key, path in paths.items() if path.is_file()}
    for key, path in paths.items():
        if key not in logs:
            print(f"missing log: {path}")
            failures.append(f"missing log: {path}")
    passed = negatives = caught = 0
    for game in ("firered", "leafgreen"):
        for label, what in (("stock", "stock 1.1"), ("fixed", "fixed")):
            good = 0
            for name in SWITCHIN_CASES:
                control = logs.get(("stock", game, name)) if label == "fixed" else None
                if (label, game, name) not in logs or (label == "fixed" and control is None):
                    continue  # already reported missing
                problems = verdict(label, name, logs[label, game, name], control)
                good += not problems
                if problems:
                    failures.append(f"{label}-{game} {name}: {'; '.join(problems)}")
            passed += good
            print(f"{game:<10} {what:<10} {good}/{len(SWITCHIN_CASES)} switch-in cases passed")
        for name in filter(affected, SWITCHIN_CASES):
            if ("stock", game, name) not in logs:
                continue
            if verdict("fixed", name, logs["stock", game, name]):
                negatives += 1
            else:
                failures.append(f"{game} {name}: retail passed the fixed expectations")
        for what, name, mutate, reason in SWITCHIN_MUTATIONS:
            original, control = logs.get(("fixed", game, name)), logs.get(("stock", game, name))
            if original is None or control is None:
                print(f"{game:<10} skipped mutation '{what}': log missing")
                continue
            try:
                clean = verdict("fixed", name, original, control)
                problems = verdict("fixed", name, mutate(original), control)
            except AssertionError as error:  # the log lacks the record to be edited
                failures.append(f"{game} {name}, {what}: {error}")
                continue
            hit = [p for p in problems if reason in p]
            stray = reason == "event order" and len(hit) != len(problems)
            if clean or not hit or stray:
                failures.append(f"{game} {name}, {what}: wanted '{reason}', unedited {clean}, edited {problems}")
                continue
            caught += 1
            print(f"{game:<10} {what:<45} {name:<28} rejected: {hit[0]}")
    unchanged = digest() == before
    print(f"switch-in: {len(logs)} archived logs; {'unchanged' if unchanged else 'CHANGED'} (sha256 {before[:16]})")
    print(f"switch-in: cases passed {passed}/{len(paths)}; retail judged as fixed "
          f"{negatives}/{2 * sum(map(affected, SWITCHIN_CASES))} affected cases fail; "
          f"mutations rejected {caught}/{2 * len(SWITCHIN_MUTATIONS)}")
    if not unchanged:
        failures.append("an archived log changed during the replay")
    return failures


def chain(*edits):
    def edit(text):
        for each in edits:
            text = each(text)
        return text
    return edit


def redraw(tag, battler, listed):
    """Takes a battler's picture out of a sprites record, or (listed) puts back
    the one it had before the move."""
    def edit(text):
        lines = text.splitlines()

        def record(which):
            found = [i for i, line in enumerate(lines) if line.startswith(f"sprites|{which}|")]
            assert len(found) == 1, f"{len(found)} records begin with sprites|{which}|"
            return found[0], lines[found[0]].split("|")

        at, fields = record(tag)
        pictures = fields[3].split()
        theirs = [p for p in pictures if p.split(":")[1] == str(battler)]
        if listed:
            assert not theirs, f"sprites|{tag} already draws battler {battler}"
            pictures += [p for p in record("before")[1][3].split() if p.split(":")[1] == str(battler)]
        else:
            assert theirs, f"sprites|{tag} draws no battler {battler}"
            pictures = [p for p in pictures if p not in theirs]
        fields[3] = " ".join(pictures)
        lines[at] = "|".join(fields)
        return "\n".join(lines)
    return edit


def copy_late(text):
    """Moves the copy record to just after the theft hit."""
    lines = text.splitlines()
    copy, = [line for line in lines if line.startswith("copy|")]
    lines.remove(copy)
    at, = [i for i, line in enumerate(lines) if line.startswith("hit|")]
    lines.insert(at + 1, copy)
    return "\n".join(lines)


def copy_twice(text):
    lines = text.splitlines()
    at, = [i for i, line in enumerate(lines) if line.startswith("copy|")]
    lines.insert(at, lines[at])
    return "\n".join(lines)


def fallen(battler):
    """A living battler made to look fainted at the next turn throughout: no HP,
    no item and no picture, so only the HP from before can show it is wrong."""
    def edit(text):
        lines = redraw("next", battler, False)(text).splitlines()
        at, = [i for i, line in enumerate(lines) if line.startswith("state|next|")]
        fields = lines[at].split("|")
        hp, item, *rest = fields[2 + battler].split(",")
        assert int(hp) and int(item), f"battler {battler} has no HP or item to lose"
        fields[2 + battler] = ",".join(["0", "0", *rest])
        lines[at] = "|".join(fields)
        return "\n".join(lines)
    return edit


# The same for the pair-* cases. A state record has battler N in field 2 + N; a
# copy record is copy|route|holder|donor|... and a hit record hit|attacker|target.
# Battlers (holder, attacker, donor, partner) are those in PAIR_SLOTS.
PAIR_MUTATIONS = [
    ("remove the Role Play record", "pair-thief-ko-roleplay-own", drop("copy|"), "missing records: copy"),
    ("remove the Trace record", "pair-covet-ko-trace-foe", drop("copy|"), "missing records: copy"),
    ("remove state at Trace entry", "pair-thief-ko-trace-own", drop("state|entry|"), "missing records: state|entry"),
    ("remove state at the hit", "pair-covet-ko-roleplay-foe", drop("state|hit|"), "missing records: state|hit"),
    ("remove the hit record", "pair-thief-ko-trace-foe", drop("hit|"), "missing records: hit"),
    ("wrong donor, Role Play", "pair-thief-ko-roleplay-own", number("copy|", 3, 0, 3, 1), "copy record"),
    ("wrong donor, Trace", "pair-covet-ko-trace-foe", number("copy|", 3, 0, 0, 2), "copy record"),
    ("other donor's Ability gained", "pair-thief-ko-trace-own", number("state|hit|", 4, 2, 60, 51),
     "Abilities at the hit"),
    ("other donor named", "pair-covet-ko-trace-own",
     change("msg|PORYGON TRACED Foe MEOWTH's STICKY HOLD!", "msg|PORYGON TRACED Foe PIDGEY's KEEN EYE!"),
     "copy messages"),
    ("wrong theft target", "pair-thief-ko-roleplay-foe", number("hit|", 2, 0, 1, 3), "hit (attacker, target"),
    ("partner targeted", "pair-covet-ko-trace-own", number("hit|", 2, 0, 0, 2), "hit (attacker, target"),
    ("wrong attacker", "pair-thief-ko-trace-own", number("hit|", 1, 0, 1, 3), "hit (attacker, target"),
    ("partner's item taken", "pair-covet-ko-roleplay-own", number("state|after|", 4, 1, 108, 0),
     "items after the move"),
    ("donor's item taken", "pair-thief-ko-trace-foe", number("state|after|", 4, 1, 106, 0), "items after the move"),
    ("item stolen through Sticky Hold", "pair-covet-ko-roleplay-foe", number("state|after|", 5, 1, 110, 0),
     "items after the move"),
    ("control steals nothing", "pair-thief-ko-roleplay-own-plain", number("state|after|", 3, 1, 110, 0),
     "items after the move"),
    ("control gains Sticky Hold", "pair-covet-ko-trace-foe-plain", number("state|hit|", 5, 2, 53, 60),
     "Abilities at the hit"),
    ("holder survives", "pair-thief-ko-roleplay-own", number("state|after|", 4, 0, 0, 1), "HP after the move"),
    ("living partner's item gone later", "pair-thief-ko-roleplay-foe", number("state|next|", 5, 1, 108, 0),
     "items at the next turn"),
    ("retail count, own side", "pair-covet-ko-trace-own", change("end|playerFaints=1", "end|playerFaints=0"),
     "faint counts (player, foe) (0, 2), wanted (1, 2)"),
    ("retail count, foe side", "pair-thief-ko-trace-foe", change("end|foeFaints=2", "end|foeFaints=1"),
     "faint counts (player, foe) (0, 1), wanted (0, 2)"),
    ("counted on the other side", "pair-thief-ko-roleplay-own",
     chain(change("end|playerFaints=1", "end|playerFaints=0"), change("end|foeFaints=2", "end|foeFaints=3")),
     "faint counts (player, foe) (0, 3), wanted (1, 2)"),
    ("remove Exp. sprites", "pair-covet-ko-roleplay-own", drop("sprites|exp|"), "missing records: sprites|exp"),
    ("remove next-turn sprites", "pair-thief-ko-trace-foe", drop("sprites|next|"), "missing records: sprites|next"),
    ("remove trainer-screen sprites", "pair-covet-ko-trace-own", drop("sprites|trainer|"),
     "missing records: sprites|trainer"),
    ("remove first sprites", "pair-thief-ko-roleplay-foe", drop("sprites|before|"),
     "missing records: sprites|before"),
    ("partner's picture gone", "pair-thief-ko-roleplay-foe", redraw("next", 3, False), "battlers drawn at next"),
    ("donor's picture gone", "pair-covet-ko-roleplay-foe", redraw("trainer", 0, False), "battlers drawn at trainer"),
    ("holder's picture left", "pair-covet-ko-trace-foe", redraw("next", 3, True), "battlers drawn at next"),
    ("holder marked as drawn", "pair-thief-ko-trace-own", number("sprites|next|", 2, 0, 0, 1),
     "holder picture still drawn at next"),
    ("remove faint message", "pair-thief-ko-trace-own", drop("msg|PORYGON fainted"),
     "holder faint messages 0, wanted 1"),
    ("remove theft message", "pair-covet-ko-trace-foe-plain", drop("msg|PIDGEY stole"), "theft messages"),
    ("remove saved item", "pair-covet-ko-roleplay-own-plain", drop("end|party0_item="),
     "missing records: end|party0_item"),
]
# Copy order and next-turn HP, for both routes with the holder on either side.
for move, route, side in (("thief", "roleplay", "own"), ("covet", "roleplay", "foe"),
                          ("covet", "trace", "own"), ("thief", "trace", "foe")):
    name, where = f"pair-{move}-ko-{route}-{side}", f"{route}, {side}"
    PAIR_MUTATIONS += [
        (f"copy after hit, {where}", name, copy_late, "copy record follows the theft hit"),
        (f"copy twice, {where}", name, copy_twice, "number of copy records 2, wanted 1"),
        (f"partner gone, {where}", name, fallen(PAIR_SLOTS[side, move][3]), "HP at the next turn"),
    ]
PAIR_MUTATIONS = [(f"pair: {what}", *rest) for what, *rest in PAIR_MUTATIONS]


def replay(work, player_only=False):
    """Judge the archived logs. Reads only; no ROM, ELF or emulator is used.

    A missing log fails the replay and skips only what needs it: the case's own
    verdict, a comparison with it, or an edit of it.
    """
    runs = work / "runs"

    def digest():
        total = hashlib.sha256()
        for log in sorted(runs.glob("*/run.log")):
            total.update(log.parent.name.encode() + log.read_bytes())
        return total.hexdigest()

    def logged(names):
        return any((runs / f"{label}-{game}{suffix}-{name}" / "run.log").is_file()
                   for label, suffix in (("stock", "_rev1"), ("prefix", ""), ("fixed", ""))
                   for game in ("firered", "leafgreen") for name in names)

    def archived(note, names):
        return (work / note).is_file() or logged(names)

    player = player_only or archived(PLAYER_GAIN_NOTE, PLAYER_GAIN_CASES)
    gain = player or archived(GAIN_NOTE, GAIN_CASES)
    foe = gain or archived(FOE_NOTE, FOE_CASES)
    two_turn = foe or archived(TWO_TURN_NOTE, TWO_TURN_CASES)
    pair = not player_only and archived(PAIR_NOTE, PAIR_CASES)
    bench = not player_only and archived(replacement.NOTE, replacement.CASES)
    # An archive made for the bench-* cases only.
    others = CASES + TWO_TURN_CASES + FOE_CASES + GAIN_CASES + PLAYER_GAIN_CASES + PAIR_CASES + SWITCHIN_CASES
    if bench and not logged(others):
        return report(replacement.replay(work))
    switchin = not player_only and archived(SWITCHIN_NOTE, SWITCHIN_CASES)
    # An archive made for the pair-* cases only.
    alone = pair and not two_turn and not switchin and not logged(CASES)
    local = (([] if alone else CASES) + (TWO_TURN_CASES if two_turn else []) + (FOE_CASES if foe else [])
             + (GAIN_CASES if gain else []) + (PLAYER_GAIN_CASES if player else [])
             + (PAIR_CASES if pair else []))
    mutations = (([] if alone else MUTATIONS) + (TWO_TURN_MUTATIONS if two_turn else [])
                 + (FOE_MUTATIONS if foe else []) + (GAIN_MUTATIONS if gain else [])
                 + (PLAYER_GAIN_MUTATIONS if player else []) + (PAIR_MUTATIONS if pair else []))
    rev0, prefixed = [] if alone else REV0_CASES, True
    if player_only:
        local, mutations, rev0 = PLAYER_GAIN_CASES, PLAYER_GAIN_MUTATIONS, []
        # Only these cases' own logs count: older pre-fix runs say nothing about them.
        prefixed = any((runs / f"prefix-{game}-{name}" / "run.log").is_file()
                       for game in ("firered", "leafgreen") for name in PLAYER_GAIN_CASES)
        two_turn = foe = gain = True  # not judged, and nothing to say about them
    if alone:
        print(f"doubles-gain archive: only the {len(PAIR_CASES)} pair-* cases are judged")
    else:
        if not two_turn:
            print(f"older archive: the {len(TWO_TURN_CASES)} two-turn cases are not judged")
        if not foe:
            print(f"older archive: the {len(FOE_CASES)} foe-* cases are not judged")
        if not gain:
            print(f"older archive: the {len(GAIN_CASES)} roleplay and trace cases are not judged")
        if not player:
            print(f"older archive: the {len(PLAYER_GAIN_CASES)} player-side cases are not judged")
        if not player_only and not pair:
            print(f"older archive: the {len(PAIR_CASES)} pair-* cases are not judged")
    if not prefixed:
        print("no pre-fix logs: the pre-fix build is not judged")
    before, failures, replayed = digest(), [], 0
    cases_passed = cases_total = negative_failed = negative_total = caught_total = 0
    retail_failed = retail_total = 0
    for game in ("firered", "leafgreen"):
        builds = (("stock 1.1", "stock", f"stock-{game}_rev1", local),
                  ("pre-fix", "prefix", f"prefix-{game}", local),
                  ("fixed", "fixed", f"fixed-{game}", local),
                  ("stock 1.0", "stock", f"stock-{game}", rev0))
        if not prefixed:
            builds = tuple(build for build in builds if build[1] != "prefix")
        paths = {(build, name): runs / f"{label}-{name}" / "run.log"
                 for build, _, label, cases in builds for name in cases}
        logs = {key: path.read_text(errors="replace") for key, path in paths.items() if path.is_file()}
        for key, path in paths.items():
            if key not in logs:
                print(f"missing log: {path}")
                failures.append(f"missing log: {path}")

        def skipped(what, key):
            print(f"{game:<10} skipped {what}: needs {paths[key]}")

        for build, kind, label, cases in builds:
            if not cases:
                continue
            passed = 0
            for name in cases:
                cases_total += 1
                if (build, name) not in logs:
                    skipped(f"{build} {name}", (build, name))
                    continue
                control, complete = None, True
                if kind != "stock":
                    control = logs.get(("stock 1.1", name))
                    if control is None:
                        complete = False
                        skipped(f"comparison of {build} {name} with stock 1.1", ("stock 1.1", name))
                problems = verdict(kind, name, logs[build, name], control)
                replayed += 1
                passed += complete and not problems
                if problems:
                    failures.append(f"{label} {name}: {'; '.join(problems)}")
            cases_passed += passed
            print(f"{game:<10} {build:<10} {passed}/{len(cases)} passed")

        if prefixed:
            # The pre-fix logs held to the fixed expectations.
            checkable = []
            for name in local:
                if ("pre-fix", name) not in logs:
                    skipped(f"pre-fix {name} judged as fixed", ("pre-fix", name))
                    continue
                if ("stock 1.1", name) not in logs:
                    skipped(f"comparison of pre-fix {name}, judged as fixed, with stock 1.1", ("stock 1.1", name))
                checkable.append(name)
            rejected = [name for name in checkable
                        if verdict("fixed", name, logs["pre-fix", name], logs.get(("stock 1.1", name)))]
            wanted = [name for name in checkable if affected(name)]
            negative_total += sum(map(affected, local))
            negative_failed += len([name for name in rejected if affected(name)])
            print(f"{game:<10} pre-fix judged as fixed: {len(rejected)} fail ({', '.join(rejected)})")
            if rejected != wanted:
                failures.append(f"{game}: pre-fix judged as fixed failed {rejected}, wanted {wanted}")

        if player_only:
            # Retail itself must show the fault these cases are about.
            retail_total += sum(map(affected, local))
            for name in filter(affected, local):
                if ("stock 1.1", name) not in logs:
                    skipped(f"retail {name} judged as fixed", ("stock 1.1", name))
            checkable = [name for name in local if ("stock 1.1", name) in logs]
            wanted = [name for name in checkable if affected(name)]
            failing = [name for name in checkable
                       if any(p.startswith("holder faint messages 0")
                              for p in verdict("fixed", name, logs["stock 1.1", name]))]
            retail_failed += len([name for name in failing if name in wanted])
            print(f"{game:<10} retail judged as fixed: {len(failing)} lack the faint ({', '.join(failing)})")
            if failing != wanted:
                failures.append(f"{game}: retail judged as fixed lacked the faint in {failing}, wanted {wanted}")

        caught = 0
        for what, name, mutate, reason in mutations:
            if ("fixed", name) not in logs:
                skipped(f"mutation '{what}'", ("fixed", name))
                continue
            original, control = logs["fixed", name], logs.get(("stock 1.1", name))
            if control is None:
                skipped(f"comparison in mutation '{what}'", ("stock 1.1", name))
            try:
                clean = verdict("fixed", name, original, control)
                problems = verdict("fixed", name, mutate(original), control)
            except AssertionError as error:  # the log lacks the record to be edited
                failures.append(f"{game} {name}, {what}: {error}")
                continue
            hit = [p for p in problems if reason in p]
            if clean or not hit:
                failures.append(f"{game} {name}, {what}: wanted '{reason}', unedited {clean}, edited {problems}")
                continue
            caught += 1
            print(f"{game:<10} {what:<30} {name:<16} rejected: {hit[0]}")
        caught_total += caught
        print(f"{game:<10} mutations rejected for the intended reason: {caught}/{len(mutations)}")

    unchanged = digest() == before
    print(f"{replayed} archived cases replayed; logs {'unchanged' if unchanged else 'CHANGED'} (sha256 {before[:16]})")
    if player_only:
        print(f"retail judged as fixed {retail_failed}/{retail_total} affected cases lack the faint")
    print(f"cases passed {cases_passed}/{cases_total}; pre-fix judged as fixed {negative_failed}/{negative_total} "
          f"affected cases fail; mutations rejected {caught_total}/{2 * len(mutations)}")
    if not unchanged:
        failures.append("an archived log changed during the replay")
    if switchin:
        failures += replay_switchin(work)
    if bench:
        failures += replacement.replay(work)
    return report(failures)


def report(failures):
    for failure in failures:
        print("FAIL:", failure)
    print("replay " + ("FAILED" if failures else "passed"))
    return 1 if failures else 0


def guard_problems(build, linked, name, seen, table):
    """Which way the new script's link check went. Only a Definitive build has
    one, and only a case that reaches the Sticky Hold script evaluates it."""
    if build != "fixed" or not sticky_case(name):
        return ["a link check was recorded where none is expected"] if seen["guard"] else []
    if len(seen["guard"]) != 1:
        return [f"link check evaluated {len(seen['guard'])} times, wanted 1"]
    during, next_instruction, after, before = seen["guard"][0]
    script = table["BattleScript_StickyHoldActivates"]
    wanted = table["BattleScript_MoveEnd"] if linked else script + 23  # tryfaintmon
    problems = []
    if bool(during & BATTLE_TYPE_LINK) != linked:
        problems.append(f"BATTLE_TYPE_LINK {'clear' if linked else 'set'} at the link check")
    if next_instruction != wanted:
        problems.append(f"link check went to {next_instruction:#010x}, wanted {wanted:#010x}")
    if after != before or before & BATTLE_TYPE_LINK:
        problems.append(f"battle flags {before:#x} before the check, {after:#x} after it")
    if len(seen["faintstep"]) != (0 if linked else 1):
        problems.append(f"faint step reached {len(seen['faintstep'])} times")
    return problems


def run(args, work, label, rom, name, stub, syms):
    sym, sites = syms
    folder = work / "runs" / f"{label}-{name}"
    shutil.rmtree(folder, ignore_errors=True)
    folder.mkdir(parents=True)
    path = Path(shutil.copyfile(rom, folder / rom.name))  # a read-only source stays removable
    log, script = folder / "run.log", folder / "autorun.lua"
    cfg = (f"local CFG = {{scenario='{name}', log=[[{log}]], dir=[[{folder.as_posix()}]], "
           f"stub={{{','.join(map(str, stub))}}}, sym={{{','.join(f'{k}={v}' for k, v in sym.items())}}}, "
           f"inverse={INVERSE}, sites={{{','.join(f'{k}={{{a},{b}}}' for k, (a, b) in sites.items())}}}}}\n")
    script.write_text(cfg + (HERE / "sticky_hold_test.lua").read_text())
    (Path(args.mgba).parent / "qt.ini").write_text(autorun_entry(script))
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
    seen = parse(log)
    if "error" in seen or "done" not in seen:
        reason = seen.get("error") or ("script ran but did not finish" if "started" in seen else "script never ran")
        raise RuntimeError(f"{reason} (see {log})")
    return seen


def main():
    work = REPO / "build" / "stickyhold-test"
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--work", type=Path, default=work, help="holds stub files, runs/ and prefix/")
    parser.add_argument("--mgba", default=str(work / "mgba" / "mGBA.exe"),
                        help="a private portable install; its qt.ini is overwritten")
    parser.add_argument("--msys", default=r"C:\msys64")
    parser.add_argument("--game", choices=("firered", "leafgreen"), default="firered")
    parser.add_argument("--revision", choices=("0", "1"), default="1", help="stock revision to compare with")
    parser.add_argument("--builds", nargs="+", default=["stock", "prefix", "fixed"],
                        choices=["stock", "prefix", "fixed"])
    every = (CASES + TWO_TURN_CASES + FOE_CASES + GAIN_CASES + PLAYER_GAIN_CASES + SWITCHIN_CASES + PAIR_CASES
             + replacement.CASES)
    parser.add_argument("--scenarios", nargs="+", choices=every + LINK_CASES,
                        help="default: the 76 local cases, or 8 with --player-gain")
    parser.add_argument("--player-gain", action="store_true",
                        help="run or replay only the enemy-*-roleplay and enemy-*-trace cases")
    parser.add_argument("--link-guard", action="store_true", help="also run the link-* branch cases")
    parser.add_argument("--timeout", type=int, default=300, help="seconds per mGBA run")
    parser.add_argument("--replay", action="store_true",
                        help="judge every archived log for both games; only --work, --player-gain and "
                             "--switchin-only also apply")
    parser.add_argument("--switchin-only", action="store_true",
                        help="with --replay: judge only the *-trace-switch and *-trace-replace logs")
    parser.add_argument("--replacement-only", action="store_true",
                        help="with --replay: judge only the bench-* logs")
    parser.add_argument("--roms", type=Path, default=REPO,
                        help="folder holding the built .gba and .elf files; they are only read")
    args = parser.parse_args()
    work = args.work.resolve()
    if args.switchin_only and not args.replay:
        parser.error("--switchin-only goes with --replay; to run these cases, name them in --scenarios")
    if args.replacement_only and (not args.replay or args.switchin_only or args.player_gain):
        parser.error("--replacement-only goes with --replay alone")
    if args.replay:
        if args.replacement_only:
            sys.exit(report(replacement.replay(work)))
        if args.switchin_only and args.player_gain:
            parser.error("--switchin-only and --player-gain name different groups")
        sys.exit(report(replay_switchin(work)) if args.switchin_only else replay(work, args.player_gain))
    args.scenarios = args.scenarios or (PLAYER_GAIN_CASES if args.player_gain else every)

    suffix = "_rev1" if args.revision == "1" else ""
    definitive = f"pokefireleafdefinitive_{args.game}.gba"
    built = args.roms.resolve()
    roms = {"stock": built / f"poke{args.game}{suffix}.gba", "prefix": work / "prefix" / definitive,
            "fixed": built / definitive}
    roms = {label: roms[label] for label in roms if label in args.builds}  # stock first
    missing = [str(rom) for rom in roms.values() if not rom.exists()]
    if missing:
        sys.exit(f"missing ROMs: {missing}")
    if args.link_guard:
        linked_cases = [name for name in LINK_CASES
                        if not args.player_gain or name.removeprefix("link-") in PLAYER_GAIN_CASES]
        args.scenarios = args.scenarios + [name for name in linked_cases if name not in args.scenarios]
    work.mkdir(parents=True, exist_ok=True)
    if set(args.scenarios) & set(TWO_TURN_CASES):
        (work / TWO_TURN_NOTE).write_text("This archive has two-turn cases; --replay needs all of them.\n")
    if set(args.scenarios) & set(FOE_CASES):
        (work / FOE_NOTE).write_text("This archive has foe-* cases; --replay needs all of them.\n")
    if set(args.scenarios) & set(GAIN_CASES):
        (work / GAIN_NOTE).write_text("This archive has roleplay and trace cases; --replay needs all of them.\n")
    if set(args.scenarios) & set(PLAYER_GAIN_CASES):
        (work / PLAYER_GAIN_NOTE).write_text("This archive has player-side cases; --replay needs all of them.\n")
    if set(args.scenarios) & set(SWITCHIN_CASES):
        (work / SWITCHIN_NOTE).write_text("This archive has switch-in cases; --replay needs all of them.\n")
    if set(args.scenarios) & set(PAIR_CASES):
        (work / PAIR_NOTE).write_text("This archive has pair-* cases; --replay needs all of them.\n")
    if set(args.scenarios) & set(replacement.CASES):
        (work / replacement.NOTE).write_text("This archive has bench-* cases; --replay needs all of them.\n")
    stub = build_stub(args, work)
    tables = {label: symbols(args, rom) for label, rom in roms.items()}
    failed = {label: 0 for label in roms}
    for name in args.scenarios:
        linked, case = name.startswith("link-"), name.removeprefix("link-")
        stock = None
        for label, rom in roms.items():
            key = f"{label}-{args.game}{suffix if label == 'stock' else ''}"
            try:
                seen = run(args, work, key, rom, name, stub, tables[label])
                # A linked Definitive case is held to everything retail does.
                kind = "linked" if linked and label == "fixed" else label
                if case in replacement.CASES:
                    log = (work / "runs" / f"{key}-{name}" / "run.log").read_text(errors="replace")
                    seen_bench = replacement.parse(log)
                    problems, detail = replacement.assess(kind, case, seen_bench,
                                                          None if label == "stock" else stock)
                    if label == "stock":
                        stock = seen_bench
                    elif not stock and "stock" in roms:
                        problems.append("no stock control to compare with")
                    failed[label] += bool(problems)
                    print(f"{name:<34} {key:<22} {detail}  "
                          + ("FAIL: " + "; ".join(problems) if problems else "PASS"), flush=True)
                    continue
                problems, detail = judge(kind, case, seen)
                problems += guard_problems(label, linked, case, seen, tables[label][0])
                if case not in SURVIVE and "trainer" not in seen["sprites"]:  # archived logs predate it
                    problems.append("the defeated trainer's screen was not recorded")
                if label == "stock":
                    stock = seen
                elif stock:
                    problems += compare(kind, case, seen, stock)
                elif "stock" in roms:
                    problems.append("no stock control to compare with")
                if seen["guard"]:
                    went = "move end" if seen["guard"][0][1] == tables[label][0]["BattleScript_MoveEnd"] else "faint step"
                    detail += f" guard={went}"
            except (OSError, RuntimeError, ValueError, KeyError, IndexError) as error:
                problems, detail = [repr(error)], ""
            failed[label] += bool(problems)
            verdict = "FAIL: " + "; ".join(problems) if problems else "PASS"
            print(f"{name:<22} {key:<22} {detail}  {verdict}", flush=True)
    for label, errors in failed.items():
        print(f"{label} ({roms[label].name}): {len(args.scenarios) - errors}/{len(args.scenarios)} passed")
    sys.exit(1 if any(failed.values()) else 0)


if __name__ == "__main__":
    main()
