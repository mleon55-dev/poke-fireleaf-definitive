#!/usr/bin/env python3
"""Ability Cure on trainer, doubles and forced-switch routes: retail 1.1 against
FireLeaf Definitive. run.py holds the wild-battle Limber and Trace cases.

Run one game pair at a time, retail first:
    battle.py --romdir <shared build> --mgba <private mGBA.exe> --workdir <new folder>
        --roms pokefirered_rev1 pokefireleafdefinitive_firered
Judge the kept logs again, then edit them and require each edit to be rejected:
    battle.py --replay <folder> --roms <the same pair>

Each case starts a new game with no save file. Setup writes party data, sets
confusion in one group of cases, and patches one trainer entry in the emulator's
copy of the ROM; no ROM file or existing save is changed.

Every case has an expected timeline for each side, worked out from the battle
scripts: menus, switch-ins (script, battler, species, status), cures (the script
the cure returns to and its command), Yes/No answers, Spikes damage and Trace.
Status at each menu must follow from that timeline for every battler and party
slot, so a partner keeping its status is checked along with the intended one.

Every advance of the RNG after the battle seed is recorded, as a game-logic
Random() call by caller or as a count of the VBlank calls, and a state change
seen any other way fails the case. Both ROMs get the same RNG state at every
menu ("forced|rng"), since they need not take the same number of frames.
Game-logic calls must match retail until the
first cure that retail does not make at the same point. RNG states must match
too, up to that cure, at each move or menu reached after the same number of
VBlank calls since the last menu; the result line counts those compared
("rng_states") and those reached after a different number ("drifted").
"intro_vblanks" is the difference in VBlank calls up to the first menu.

The status rolls in AtkCanceller_UnableToUseMove are checked one by one. A rand
record names no battler, so each roll belongs to the move record before it (the
turn is the number of menus by then), and its condition comes from the return
address in the ROM's ELF. In every log, each move makes exactly the rolls its
mover's condition calls for, before its other calls; the forced confusion and
thaw records must name that mover. Against retail, Definitive may only lack a
roll for a condition that a cure in its log removed from that battler before
that move, one roll per cure. Other callers must match retail in order up to
the first differing cure, and in total number after it.

A log is complete only if it ends with exactly one "done|1", directly after its
one "end" record.

"link-*" cases set BATTLE_TYPE_LINK in a local battle while Pokemon enter. They
check the guard only; no two-console battle is run.
"""
import argparse
import bisect
import importlib.util
import shutil
import struct
import subprocess
import sys
import tempfile
import time
from collections import Counter
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]

_spec = importlib.util.spec_from_file_location("abilitycure_run", HERE / "run.py")
base = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(base)

PIDGEY, RATTATA, PERSIAN, MANKEY, DROWZEE, LICKITUNG = 16, 19, 53, 56, 96, 108
GOLDEEN, PORYGON, SNORLAX, SLUGMA = 118, 137, 143, 218
SLP, PSN, BRN, FRZ, PAR, TOX = 3, 0x08, 0x10, 0x20, 0x40, 0x80
LIMBER, INSOMNIA, IMMUNITY, OWN_TEMPO, TRACE = 7, 15, 17, 20, 36
MAGMA_ARMOR, WATER_VEIL, KEEN_EYE, RUN_AWAY, GUTS, VITAL_SPIRIT = 40, 41, 51, 50, 62, 72
TACKLE, WHIRLWIND, ROAR, SPLASH, SPIKES, PASS, VITAL_THROW = 33, 18, 46, 150, 191, 226, 233
TRAINER_BEN, TRAINER_TWINS = 89, 484
GMAIN = 0x030030F0  # keep in step with ../roamer/stub.s
# The mailbox, call stub and trainer party in battle_test.lua sit above this; no
# linked EWRAM object may reach it.
SCRATCH, STUB_ROOM = 0x0203FC00, 0x100
TELEPORTED = 5  # B_OUTCOME_PLAYER_TELEPORTED

# (species, ability number) -> Ability
ABILITIES = {(PIDGEY, 0): KEEN_EYE, (PERSIAN, 0): LIMBER, (MANKEY, 0): VITAL_SPIRIT, (DROWZEE, 0): INSOMNIA,
             (LICKITUNG, 0): OWN_TEMPO, (GOLDEEN, 1): WATER_VEIL, (PORYGON, 0): TRACE, (SNORLAX, 0): IMMUNITY,
             (SLUGMA, 0): MAGMA_ARMOR}
# Rattata has two; the wild and trainer ones here never carry a curable status.
ABILITIES[(RATTATA, 0)] = RUN_AWAY

# What a curing Ability removes: status1 bits, or confusion.
CURES = {LIMBER: PAR, IMMUNITY: PSN | TOX, INSOMNIA: 7, VITAL_SPIRIT: 7, WATER_VEIL: BRN, MAGMA_ARMOR: FRZ}


def mon(species, level, moves=(SPLASH,), status=0, hp=None, num=0):
    member = {"species": species, "level": level, "moves": list(moves), "abilityNum": num}
    if status:
        member["status"] = status
    if hp is not None:
        member["hp"] = hp
    return member


# Level 100 so that a knockout gives no experience, level or new move. Vital
# Throw never misses and goes after every other move here, so a knockout is the
# turn's last action and retail's cure cannot happen before the next menu.
def koer(status=0):
    return mon(PIDGEY, 100, (SPLASH, VITAL_THROW, SPIKES, ROAR), status)


def par_persian(level=50):
    return mon(PERSIAN, level, status=PAR)


def move(slot, target=None):
    action = {"move": slot}
    if target is not None:
        action["target"] = target
    return action


def turn(zero=None, two=None, answers=(), picks=()):
    actions = {}
    if zero is not None:
        actions[0] = zero
    if two is not None:
        actions[2] = two
    if answers:
        actions["answers"] = list(answers)
    if picks:
        actions["picks"] = list(picks)
    return actions


SPLASH_TURN = turn(move(0))
BOTH_SPLASH = turn(move(0), move(0))


# Timeline entries.
def IN(script, battler, species, status=0, confused=False):
    return ("in", script, battler, species, status, confused)


def CURE(script, command, battler):
    return ("cure", script, command, battler)


def PROMPT(answer):
    return ("prompt", answer)


M, SPK, TRC = ("menu",), ("spikes",), ("trace",)


def end_cure(battler):
    """Retail's check as the next move ends."""
    return CURE("MoveEnd", "moveend", battler)


def entry_cure(script, battler):
    """Definitive's check among the switch-in effects."""
    return CURE(script, "switchineffects", battler)


def main_loop_cure(battler):
    """Definitive's check at battle start, or after a Trace copy."""
    return CURE("FaintedMonEnd", "end2", battler)


def case(party, foes, turns, stock, fixed=None, trainer=None, double=False, aim=None, where="menu",
         sites=None):
    if trainer is None:  # all four slots, or the wild foe rerolls until it lands on a move
        foes[0]["moves"] = (foes[0]["moves"] * 4)[:4]
    return {"party": party, "foes": foes, "turns": turns, "stock": stock, "fixed": fixed or stock,
            "trainer": trainer, "double": double, "aim": aim, "where": where, "link": False,
            "sites": sites or set()}


def trainer_case(*args, **kwargs):
    return case(*args, trainer=TRAINER_BEN, **kwargs)


def double_case(*args, **kwargs):
    kwargs.setdefault("aim", 0)  # or the AI's target, and its rolls, follow the frame count
    return case(*args, trainer=TRAINER_TWINS, double=True, **kwargs)


SEND, CHOOSE, SWITCH = "FaintedMonSendOutNew", "FaintedMonTryChoose", "DoSwitchOut"
PASSED, FORCED = "EffectBatonPass", "TrainerBattleForceOut"
FOE_1HP = mon(RATTATA, 20, hp=1)

CASES = {}

# Trainer battle start: the foe's Limber lead is paralyzed, the player's lead has no curing Ability.
CASES["tr-lead"] = trainer_case(
    [koer(PAR)], [par_persian(20)], [SPLASH_TURN],
    [M, end_cure(1), M], [main_loop_cure(1), M, M])

# Shift style: the foe's replacement, with the switch prompt answered No and Yes.
CASES["tr-prompt-no"] = trainer_case(
    [koer(), par_persian()], [FOE_1HP, par_persian(20)],
    [turn(move(1), answers=["no"]), SPLASH_TURN],
    [M, PROMPT("no"), IN(SEND, 1, PERSIAN, PAR), M, end_cure(1), M],
    [M, PROMPT("no"), IN(SEND, 1, PERSIAN, PAR), entry_cure(SEND, 1), M, M])
CASES["tr-prompt-yes"] = trainer_case(
    [koer(), par_persian()], [FOE_1HP, par_persian(20)],
    [turn(move(1), answers=["yes"], picks=[1]), SPLASH_TURN],
    [M, PROMPT("yes"), IN(CHOOSE, 0, PERSIAN, PAR), IN(SEND, 1, PERSIAN, PAR), M, end_cure(0), end_cure(1), M],
    [M, PROMPT("yes"), IN(CHOOSE, 0, PERSIAN, PAR), entry_cure(CHOOSE, 0), IN(SEND, 1, PERSIAN, PAR),
     entry_cure(SEND, 1), M, M])
# The player's incoming Limber is burned, so only the foe's may be cured.
CASES["tr-prompt-yes-brn"] = trainer_case(
    [koer(), mon(PERSIAN, 50, status=BRN)], [FOE_1HP, par_persian(20)],
    [turn(move(1), answers=["yes"], picks=[1]), SPLASH_TURN],
    [M, PROMPT("yes"), IN(CHOOSE, 0, PERSIAN, BRN), IN(SEND, 1, PERSIAN, PAR), M, end_cure(1), M],
    [M, PROMPT("yes"), IN(CHOOSE, 0, PERSIAN, BRN), IN(SEND, 1, PERSIAN, PAR), entry_cure(SEND, 1), M, M])

# The player's own faint in a trainer battle goes straight to the party screen.
CASES["tr-own-faint"] = trainer_case(
    [mon(RATTATA, 100, hp=1), par_persian()], [mon(PIDGEY, 20, (VITAL_THROW,) * 4)],
    [turn(move(0), picks=[1]), SPLASH_TURN],
    [M, IN(SEND, 0, PERSIAN, PAR), M, end_cure(0), M],
    [M, IN(SEND, 0, PERSIAN, PAR), entry_cure(SEND, 0), M, M])

# Spikes, then the foe's replacement.
CASES["tr-spikes-faint"] = trainer_case(
    [koer(), par_persian()], [FOE_1HP, par_persian(20)],
    [turn(move(2)), turn(move(1), answers=["no"]), SPLASH_TURN],
    [M, M, PROMPT("no"), IN(SEND, 1, PERSIAN, PAR), SPK, M, end_cure(1), M],
    [M, M, PROMPT("no"), IN(SEND, 1, PERSIAN, PAR), SPK, entry_cure(SEND, 1), M, M])

# Forced switches in trainer battles.
CASES["tr-roar-foe"] = trainer_case(
    [koer()], [mon(RATTATA, 20), par_persian(20)], [turn(move(3)), SPLASH_TURN],
    [M, IN(FORCED, 1, PERSIAN, PAR), end_cure(1), M, M],
    [M, IN(FORCED, 1, PERSIAN, PAR), entry_cure(FORCED, 1), M, M])
CASES["tr-whirlwind-own"] = trainer_case(
    [mon(RATTATA, 50), par_persian()], [mon(PIDGEY, 60, (WHIRLWIND,) * 4)], [SPLASH_TURN],
    [M, IN(FORCED, 0, PERSIAN, PAR), end_cure(0), M],
    [M, IN(FORCED, 0, PERSIAN, PAR), entry_cure(FORCED, 0), M])

# Trace on the incoming foe copies Limber, after the switch-in commands.
CASES["tr-roar-trace"] = trainer_case(
    [mon(PERSIAN, 100, (SPLASH, SPLASH, SPLASH, ROAR))], [mon(RATTATA, 20), mon(PORYGON, 20, status=PAR)],
    [turn(move(3)), SPLASH_TURN],
    [M, IN(FORCED, 1, PORYGON, PAR), TRC, M, end_cure(1), M],
    [M, IN(FORCED, 1, PORYGON, PAR), TRC, main_loop_cure(1), M, M])
CASES["tr-trace-faint"] = trainer_case(
    [mon(PERSIAN, 100, (SPLASH, VITAL_THROW))], [FOE_1HP, mon(PORYGON, 20, status=PAR)],
    [turn(move(1)), SPLASH_TURN],
    [M, IN(SEND, 1, PORYGON, PAR), TRC, M, end_cure(1), M],
    [M, IN(SEND, 1, PORYGON, PAR), TRC, main_loop_cure(1), M, M])

# Spikes on the player's side, wild battles. A voluntary switch is cured in retail too.
CASES["spikes-switch"] = case(
    [koer(), par_persian()], [mon(PERSIAN, 20, (SPIKES,) * 4)],
    [SPLASH_TURN, turn({"switch": 1}), SPLASH_TURN],
    [M, M, IN(SWITCH, 0, PERSIAN, PAR), SPK, CURE(SWITCH, "moveend", 0), M, M],
    [M, M, IN(SWITCH, 0, PERSIAN, PAR), SPK, entry_cure(SWITCH, 0), M, M])
# Spikes knocks the incoming Pokemon out: no cure on either side.
CASES["spikes-ko"] = case(
    [koer(), mon(PERSIAN, 50, status=PAR, hp=1)], [mon(PERSIAN, 20, (SPIKES,) * 4)],
    [SPLASH_TURN, turn({"switch": 1}, answers=["yes"], picks=[1]), SPLASH_TURN],
    [M, M, IN(SWITCH, 0, PERSIAN, PAR), SPK, PROMPT("yes"), IN(SEND, 0, PIDGEY), M, M])

# Baton Pass. Status comes from the incoming Pokemon, confusion from the user.
PASSER = mon(PIDGEY, 100, (SPLASH, PASS))
CASES["pass-par"] = case(
    [PASSER, par_persian()], [mon(RATTATA, 20)],
    [turn({"pass": 1, "position": 1}), SPLASH_TURN],
    [M, IN(PASSED, 0, PERSIAN, PAR), end_cure(0), M, M],
    [M, IN(PASSED, 0, PERSIAN, PAR), entry_cure(PASSED, 0), M, M])
CASES["pass-confused-tempo"] = case(
    [PASSER, mon(LICKITUNG, 50)], [mon(RATTATA, 20)],
    [turn({"pass": 1, "position": 1, "confuse": True}), SPLASH_TURN],
    [M, IN(PASSED, 0, LICKITUNG, 0, True), end_cure(0), M, M],
    [M, IN(PASSED, 0, LICKITUNG, 0, True), entry_cure(PASSED, 0), M, M])
# Limber removes the incoming paralysis and leaves the passed confusion.
CASES["pass-confused-limber"] = case(
    [PASSER, par_persian()], [mon(RATTATA, 20)],
    [turn({"pass": 1, "position": 1, "confuse": True}), SPLASH_TURN],
    [M, IN(PASSED, 0, PERSIAN, PAR, True), end_cure(0), M, M],
    [M, IN(PASSED, 0, PERSIAN, PAR, True), entry_cure(PASSED, 0), M, M])

# A wild battle has no forced switch: Roar ends it.
CASES["roar-wild"] = case(
    [koer(), par_persian()], [mon(RATTATA, 20)], [turn(move(3))], [M], where="field")

# Doubles. Battlers 0 and 2 are the player's, 1 and 3 the foe's.
# These levels keep all speeds apart, paralyzed or not: a tie costs a Random() call,
# and which Pokemon are still paralyzed at turn order differs between the ROMs.
CASES["dbl-lead"] = double_case(
    [mon(PIDGEY, 30, status=PAR), par_persian(100)], [mon(PERSIAN, 20, status=BRN), par_persian(35)],
    [BOTH_SPLASH],
    [M, end_cure(2), end_cure(3), M], [main_loop_cure(2), main_loop_cure(3), M, M])
CASES["dbl-lead-mirror"] = double_case(
    [par_persian(100), mon(PIDGEY, 30, status=PAR)], [par_persian(35), mon(PERSIAN, 20, status=BRN)],
    [BOTH_SPLASH],
    [M, end_cure(0), end_cure(1), M], [main_loop_cure(0), main_loop_cure(1), M, M])
CASES["dbl-own-faint"] = double_case(
    [mon(RATTATA, 100, hp=1), mon(PIDGEY, 100, status=PAR), par_persian()],
    [mon(PIDGEY, 20, (VITAL_THROW,) * 4), mon(RATTATA, 20)],
    [turn(move(0), move(0), picks=[2]), BOTH_SPLASH],
    [M, IN(SEND, 0, PERSIAN, PAR), M, end_cure(0), M],
    [M, IN(SEND, 0, PERSIAN, PAR), entry_cure(SEND, 0), M, M], aim=0)
CASES["dbl-foe-faint"] = double_case(
    [koer(), mon(RATTATA, 100)], [mon(RATTATA, 50, hp=1), mon(PIDGEY, 50, status=PAR), par_persian()],
    [turn(move(1, 1), move(0)), BOTH_SPLASH],
    [M, IN(SEND, 1, PERSIAN, PAR), M, end_cure(1), M],
    [M, IN(SEND, 1, PERSIAN, PAR), entry_cure(SEND, 1), M, M])
CASES["dbl-switch"] = double_case(
    [koer(), mon(RATTATA, 100), par_persian()], [mon(RATTATA, 20), mon(PIDGEY, 20, status=PAR)],
    [turn({"switch": 2}, move(0))],
    [M, IN(SWITCH, 0, PERSIAN, PAR), CURE(SWITCH, "moveend", 0), M],
    [M, IN(SWITCH, 0, PERSIAN, PAR), entry_cure(SWITCH, 0), M])
CASES["dbl-roar"] = double_case(
    [koer(), mon(RATTATA, 100)], [mon(RATTATA, 20), mon(PIDGEY, 20, status=PAR), par_persian(20)],
    [turn(move(3, 1), move(0)), BOTH_SPLASH],
    [M, IN(FORCED, 1, PERSIAN, PAR), end_cure(1), M, M],
    [M, IN(FORCED, 1, PERSIAN, PAR), entry_cure(FORCED, 1), M, M])

# One Ability per case on the player's faint replacement in a wild battle.
ABILITY_CASES = {
    # name: (species, ability number, status, cured)
    "immunity-psn": (SNORLAX, 0, PSN, True), "immunity-tox": (SNORLAX, 0, TOX, True),
    "immunity-par": (SNORLAX, 0, PAR, False),
    "insomnia-slp": (DROWZEE, 0, SLP, True), "insomnia-brn": (DROWZEE, 0, BRN, False),
    "vitalspirit-slp": (MANKEY, 0, SLP, True),
    "waterveil-brn": (GOLDEEN, 1, BRN, True), "waterveil-psn": (GOLDEEN, 1, PSN, False),
    "magmaarmor-frz": (SLUGMA, 0, FRZ, True), "magmaarmor-par": (SLUGMA, 0, PAR, False),
    "owntempo-par": (LICKITUNG, 0, PAR, False),
    "nocure-par": (PIDGEY, 0, PAR, False), "nocure-slp": (PIDGEY, 0, SLP, False),
}
for _name, (_species, _num, _status, _cured) in ABILITY_CASES.items():
    _entry = [M, PROMPT("yes"), IN(SEND, 0, _species, _status)]
    CASES[f"ab-{_name}"] = case(
        [mon(RATTATA, 100, hp=1), mon(_species, 50, status=_status, num=_num)],
        [mon(PIDGEY, 20, (VITAL_THROW,) * 4)],
        [turn(move(0), answers=["yes"], picks=[1]), SPLASH_TURN],
        _entry + ([M, end_cure(0), M] if _cured else [M, M]),
        _entry + ([entry_cure(SEND, 0), M, M] if _cured else [M, M]))

# The link guard on the new routes. Definitive must keep the retail timeline.
LINK = {"tr-prompt-yes": {"lead", "switch-in"}, "spikes-switch": {"lead", "switch-in"},
        "pass-par": {"lead", "switch-in"}, "pass-confused-tempo": {"lead", "switch-in"},
        "tr-roar-foe": {"lead", "switch-in"}, "tr-whirlwind-own": {"lead", "switch-in"},
        "tr-roar-trace": {"lead", "switch-in", "trace"}, "dbl-lead": {"lead"},
        "dbl-foe-faint": {"lead", "switch-in"}}
for _name, _sites in LINK.items():
    CASES[f"link-{_name}"] = dict(CASES[_name], link=True, sites=_sites, fixed=CASES[_name]["stock"])

SYMBOLS = """gMain gPlayerParty gEnemyParty gBattleMons gBattleTypeFlags gBattlerControllerFuncs
HandleInputChooseMove gMultiUsePlayerCursor gPartyMenu gDisplayedStringBattle gRngValue gBattlerPartyIndexes
gBattlerByTurnOrder gCurrentTurnActionNumber gBattleOutcome gBattlerTarget gBattlerAttacker gBattlerFainted
gBattleScripting gBattleResources gBattlescriptCurrInstr gBattleControllerExecFlags gBattleCommunication
gTrainers gTrainerBattleOpponent_A gSaveBlock2Ptr CB2_Overworld BattleMainCB2 CB2_UpdatePartyMenu Random
HandleAction_UseMove Cmd_switchineffects Cmd_printstring TryDoEventsBeforeFirstTurn HandleFaintedMonActions
HandleTurnActionSelectionState PrepareBufferDataTransfer BattleIntroGetMonsData Alloc FlagSet
ZeroPlayerPartyMons ScriptGiveMon SetMonMoveSlot SetMonData StartTrainerBattle CreateScriptedWildMon
StartScriptedWildBattle BattleScript_AbilityCuredStatus VBlankIntr VBlankCB_Battle""".split()
# The player's controller is the last definition before HandleInputChooseMove.
PLAYER_SYMBOLS = ("HandleInputChooseAction", "HandleInputChooseTarget")
SITES = ("AtkCanceller_UnableToUseMove", "BattleAI_SetupAIData")
COMMANDS = {"Cmd_switchineffects": "switchineffects", "Cmd_moveend": "moveend", "Cmd_end2": "end2",
            "Cmd_yesnobox": "yesnobox"}
STATUS_ROLL = "AtkCanceller_UnableToUseMove"
# Its Random() calls in source order, each with what must follow the call in the
# disassembly: "% 5", "& 1", "% 4" (as a mask on the shifted result) and "& 1".
ROLLS = (("frozen", "#5", "__umodsi3"), ("confusion", "#1", "ands"), ("paralysis", "#192", "ands"),
         ("love", "#1", "ands"))
# The status1 bit each roll needs; confusion is a status2 bit.
ROLL_STATUS = {"frozen": FRZ, "paralysis": PAR}


def kind_of(rom):
    return "fixed" if Path(rom).name.startswith("pokefireleafdefinitive_") else "stock"


def roll_sites(args, stem, bounds):
    """Return address of each status roll -> the condition it is rolled for."""
    text = subprocess.run([base.tool(args, "objdump"), "-d", f"{stem}.elf", "--no-show-raw-insn",
                           f"--start-address={bounds[0]}", f"--stop-address={bounds[1]}"],
                          check=True, capture_output=True, text=True).stdout
    lines = text.splitlines()
    calls = [i for i, line in enumerate(lines) if "\tbl\t" in line and line.endswith("<Random>")]
    if len(calls) != len(ROLLS):
        sys.exit(f"{stem}.elf: expected {len(ROLLS)} status rolls, found {len(calls)}")
    sites = {}
    for index, (condition, operand, operation) in zip(calls, ROLLS):
        after = " ".join(lines[index + 1:index + 7])
        if operand not in after or operation not in after:
            sys.exit(f"{stem}.elf: the status roll for {condition} does not look as expected")
        sites[int(lines[index].split(":")[0], 16) + 4] = condition
    return sites


def load_rom(args, rom):
    """Addresses, function and script names, and command opcodes of one ROM."""
    stem = Path(args.romdir) / rom
    text = subprocess.run([base.tool(args, "nm"), "-n", f"{stem}.elf"], check=True, capture_output=True,
                          text=True).stdout
    found, functions, scripts = {}, [], []
    for parts in (line.split() for line in text.splitlines()):
        if len(parts) != 3 or not parts[0].startswith(("02", "03", "08")):
            continue
        address, name = int(parts[0], 16), parts[2]
        found.setdefault(name, []).append(address)
        if name.startswith("BattleScript_"):
            scripts.append((address, name[len("BattleScript_"):]))
        elif parts[1] in "tT" and parts[0].startswith("08"):
            functions.append((address, name))
    needed = SYMBOLS + list(PLAYER_SYMBOLS) + list(SITES) + list(COMMANDS) + ["gBattleScriptingCommandsTable"]
    missing = [name for name in needed if name not in found]
    if missing:
        sys.exit(f"{stem}.elf is missing symbols: {missing}")
    duplicated = [name for name in SYMBOLS if len(found[name]) > 1]
    if duplicated:
        sys.exit(f"{stem}.elf has more than one of: {duplicated}")
    sym = {name: found[name][0] for name in SYMBOLS}
    for name in PLAYER_SYMBOLS:
        sym[name] = max(a for a in found[name] if a < sym["HandleInputChooseMove"])
    if sym["gMain"] != GMAIN:
        sys.exit(f"{stem}.elf has gMain at 0x{sym['gMain']:08X}; the call stub expects 0x{GMAIN:08X}")
    sizes = subprocess.run([base.tool(args, "nm"), "-S", f"{stem}.elf"], check=True, capture_output=True,
                           text=True).stdout
    ewram = max(int(p[0], 16) + int(p[1], 16) for p in (line.split() for line in sizes.splitlines())
                if len(p) == 4 and p[0].startswith("02"))
    if ewram > SCRATCH:
        sys.exit(f"{stem}.elf uses EWRAM up to 0x{ewram:08X}, into the test scratch at 0x{SCRATCH:08X}")
    image = Path(f"{stem}.gba").read_bytes()
    table = found["gBattleScriptingCommandsTable"][0] - 0x08000000
    handlers = struct.unpack_from("<248I", image, table)  # 248 battle script commands
    opcodes = {COMMANDS[name]: handlers.index(found[name][0] | 1) for name in COMMANDS}
    functions.sort()
    scripts.sort()
    starts = [a for a, _ in functions]
    sites = {name: (found[name][0], starts[bisect.bisect(starts, found[name][0])]) for name in SITES}
    helpers, returns = base.call_sites(args, str(stem))
    return {"sym": sym, "functions": functions, "scripts": scripts, "opcodes": opcodes, "sites": sites,
            "vblank": base.vblank_ranges(functions, sym), "helpers": helpers, "returns": returns,
            "rolls": roll_sites(args, stem, sites[STATUS_ROLL]), "stem": stem}


def to_lua(value):
    if isinstance(value, bool):
        return "true" if value else "false"
    if value is None:
        return "nil"
    if isinstance(value, int):
        return str(value)
    if isinstance(value, str):
        return '"' + value.replace("\\", "\\\\").replace('"', '\\"') + '"'
    if isinstance(value, dict):
        return "{" + ",".join(f"[{to_lua(k)}]={to_lua(v)}" for k, v in value.items() if v is not None) + "}"
    return "{" + ",".join(to_lua(v) for v in value) + "}"


# ---------------------------------------------------------------------------
# Reading a log
# ---------------------------------------------------------------------------
def nearest(table, address):
    index = bisect.bisect(table, (address, chr(0x10FFFF))) - 1
    return table[index][1] if index >= 0 else "?"


def status_class(status):
    """Sleep and toxic counters tick; compare which status it is."""
    if status & 7:
        return SLP
    return status & 0xF8


def read_mons(text):
    mons = {}
    for item in text.split(";"):
        battler, species, status1, status2, ability, held, hp, index = (int(v) for v in item.split(","))
        mons[battler] = {"species": species, "status": status_class(status1), "confused": bool(status2 & 7),
                         "ability": ability, "item": held, "hp": hp, "index": index}
    return mons


def completion(text):
    """Why the log is not a finished run, or None."""
    lines = text.splitlines()
    done = [i for i, line in enumerate(lines) if line.split("|")[0] == "done"]
    if [lines[i] for i in done] != ["done|1"] or done[0] != len(lines) - 1:
        return 'the log does not end with exactly one "done|1"'
    ends = [i for i, line in enumerate(lines) if line.split("|")[0] == "end"]
    if ends != [len(lines) - 2]:
        return 'the log does not have exactly one "end" record, directly before "done|1"'
    return None


def parse(text, rom):
    """Timeline, samples and raw records of one log."""
    log = {"timeline": [], "samples": [], "randoms": [], "cursor": [], "forced": [], "end": None,
           "error": None, "incomplete": completion(text), "lead": None, "unaccounted": 0, "stray": []}
    menus, move, roll = 0, None, None  # the move and status roll that later records belong to
    commands = {v: k for k, v in rom["opcodes"].items()}
    entering, vblanks, reseeded = None, 0, 0
    for line in text.splitlines():
        kind, *fields = line.split("|")
        if kind != "forced":
            roll = None
        if kind == "error":
            log["error"] = "|".join(fields)
        elif kind == "rand":
            address = int(fields[0], 16)
            caller = nearest(rom["functions"], address)
            log["randoms"].append(caller)
            if caller == STATUS_ROLL:
                roll = {"condition": rom["rolls"].get(address, f"0x{address:08X}"), "forced": [],
                        "late": move is not None and move["others"] > 0}
                if move is None:
                    log["stray"].append(f"a {roll['condition']} roll outside a move, after menu {menus}")
                else:
                    move["rolls"].append(roll)
            elif move is not None:
                move["others"] += 1
        elif kind == "tick":
            vblanks = int(fields[0])
        elif kind == "unaccounted":
            log["unaccounted"] += 1
        elif kind == "forced":
            log["forced"].append((fields[0], int(fields[1])))
            if fields[0] == "rng":
                reseeded = vblanks
            if fields[0] in ("confusion", "frozen"):
                if roll:
                    roll["forced"].append((fields[0], int(fields[1])))
                else:
                    log["stray"].append(f"a forced {fields[0]} record that follows no status roll")
            else:
                roll = None
        elif kind == "cursor":
            log["cursor"].append((int(fields[0], 16), int(fields[1]), int(fields[2], 16), int(fields[3], 16)))
        elif kind == "lead":
            log["lead"] = read_mons(fields[0])
        elif kind == "msg":
            if "hurt by SPIKES" in fields[1]:
                log["timeline"].append(SPK)
            if "TRACED" in fields[1]:
                log["timeline"].append(TRC)
        elif kind == "prompt":
            log["timeline"].append(PROMPT(fields[0]))
        elif kind == "switchin":
            script = nearest(rom["scripts"], int(fields[0], 16))
            battler, species, ability, status1, status2 = (int(v) for v in fields[2:7])
            key = (script, battler, species)
            if key != entering:  # the command runs again after Spikes, Abilities and items
                entering = key
                log["timeline"].append(IN(script, battler, species, status_class(status1), bool(status2 & 7)))
        elif kind == "cure":
            script = nearest(rom["scripts"], int(fields[0], 16))
            command = commands.get(int(fields[1]), f"opcode {fields[1]}")
            battler, species, ability, status1, status2, index = (int(v) for v in fields[2:8])
            log["timeline"].append(("cure", script, command, battler, species, ability, status_class(status1),
                                    bool(status2 & 7), index))
        elif kind in ("move", "menu"):
            sample = {"kind": kind, "rng": fields[-1], "randoms": len(log["randoms"]), "vblanks": vblanks,
                      "frames": 0 if kind == "menu" else vblanks - reseeded}
            if kind == "move":
                sample["mover"], sample["mons"] = int(fields[0]), read_mons(fields[1])
                sample.update(turn=menus, rolls=[], others=0)
                move = sample
            else:
                entering = None
                menus, move = menus + 1, None
                sample["mons"] = read_mons(fields[0])
                sample["party"] = [tuple(int(v) for v in item.split(":")) for item in fields[1].split(",")]
                log["timeline"].append(M)
            sample["at"] = len(log["timeline"])
            log["samples"].append(sample)
        elif kind == "end":
            log["end"] = {"where": fields[0], "outcome": int(fields[1])}
    return log


# ---------------------------------------------------------------------------
# Judging
# ---------------------------------------------------------------------------
def expected_state(spec, timeline):
    """Follow an expected timeline from the fixture: the state at each menu, and
    the entries with each cure's species, Ability and remaining status filled in."""
    double = spec["double"]
    parties = [spec["party"], spec["foes"]]
    status = [[m.get("status", 0) for m in party] for party in parties]
    active = {}
    for battler in range(4 if double else 2):
        side, index = battler & 1, battler >> 1
        member = parties[side][index]
        active[battler] = {"species": member["species"], "index": index, "confused": False,
                           "ability": ABILITIES[member["species"], member["abilityNum"]]}
    filled, menus = [], []
    for entry in timeline:
        if entry[0] == "in":
            _, _, battler, species, entry_status, confused = entry
            side = battler & 1
            wanted = [i for i, m in enumerate(parties[side])
                      if m["species"] == species and m.get("status", 0) == entry_status
                      and i not in [active[b]["index"] for b in active if b & 1 == side]]
            index = wanted[0]
            member = parties[side][index]
            active[battler] = {"species": species, "index": index, "confused": confused,
                               "ability": ABILITIES[species, member["abilityNum"]]}
            filled.append(entry)
        elif entry[0] == "cure":
            _, script, command, battler = entry
            mine = active[battler]
            side = battler & 1
            if mine["ability"] == OWN_TEMPO:
                mine["confused"] = False
            else:
                status[side][mine["index"]] &= ~CURES[mine["ability"]]
            filled.append(("cure", script, command, battler, mine["species"], mine["ability"],
                           status_class(status[side][mine["index"]]), mine["confused"], mine["index"]))
        else:
            if entry == TRC:
                # The Porygon that just entered copies the Limber across from it.
                for mine in active.values():
                    if mine["ability"] == TRACE:
                        mine["ability"] = LIMBER
            filled.append(entry)
            if entry == M:
                menus.append(({b: dict(m, status=status_class(status[b & 1][m["index"]]))
                               for b, m in active.items()},
                              [[status_class(s) for s in side] for side in status]))
    return filled, menus


def describe(entry):
    return " ".join(str(v) for v in entry)


def expected_rolls(mon):
    """The status rolls a move makes, by the mover's state as it starts."""
    if not mon["hp"] or mon["status"] == SLP:
        return []
    if mon["status"] == FRZ:
        return ["frozen"]
    return (["confusion"] if mon["confused"] else []) + (["paralysis"] if mon["status"] == PAR else [])


def roll_checks(log):
    """Each status roll of one log, against its turn, mover and condition."""
    problems = list(log["stray"])
    for sample in (s for s in log["samples"] if s["kind"] == "move"):
        battler = sample["mover"]
        where = f"turn {sample['turn']} battler {battler}"
        mon = sample["mons"].get(battler)
        if not mon:
            problems.append(f"{where}: the move record lacks the mover")
            continue
        got, want = [r["condition"] for r in sample["rolls"]], expected_rolls(mon)
        if got != want:
            problems.append(f"{where}: status rolls {got}, wanted {want}")
        if any(r["late"] for r in sample["rolls"]):
            problems.append(f"{where}: a status roll after the move's other Random() calls")
        forced = [(what, battler) for what, on in (("confusion", mon["confused"]), ("frozen", mon["status"] == FRZ))
                  if on]
        if any(r["forced"] != forced for r in sample["rolls"]):
            problems.append(f"{where}: forced records {[r['forced'] for r in sample['rolls']]}, wanted {forced}")
    return problems


def judge(name, rom_kind, log):
    spec = CASES[name]
    problems = []
    if log["error"] or log["incomplete"]:
        return [log["error"] or log["incomplete"]]
    problems += roll_checks(log)
    if log["unaccounted"]:
        problems.append(f"the RNG advanced {log['unaccounted']} times without a recorded Random() call")
    wanted, menus = expected_state(spec, spec[rom_kind])
    got = log["timeline"]
    if got != wanted:
        index = next((i for i, pair in enumerate(zip(got, wanted)) if pair[0] != pair[1]),
                     min(len(got), len(wanted)))
        problems.append(
            f"timeline differs at entry {index}: got "
            f"{describe(got[index]) if index < len(got) else 'nothing'}, wanted "
            f"{describe(wanted[index]) if index < len(wanted) else 'nothing'} ({len(got)} vs {len(wanted)})")
    seen = [s for s in log["samples"] if s["kind"] == "menu"]
    if len(seen) != len(menus):
        problems.append(f"{len(seen)} menus, wanted {len(menus)}")
    for number, (sample, (active, status)) in enumerate(zip(seen, menus), 1):
        for battler, want in active.items():
            mine = sample["mons"].get(battler)
            if not mine:
                problems.append(f"menu{number}: no battler {battler}")
                continue
            # A fainted battler's slot is not compared.
            if mine["hp"] == 0:
                continue
            for field in ("species", "index", "status", "confused", "ability"):
                if mine[field] != want[field]:
                    problems.append(f"menu{number}: battler {battler} {field} {mine[field]}, wanted {want[field]}")
        for side, party in enumerate(status):
            for slot, value in enumerate(party):
                word, hp = sample["party"][side * 6 + slot]
                if hp and status_class(word) != value:
                    problems.append(f"menu{number}: {('player', 'foe')[side]} party {slot} status "
                                    f"{status_class(word)}, wanted {value}")
    if log["end"]["where"] != spec["where"]:
        problems.append(f"ended at {log['end']['where']}, wanted {spec['where']}")
    if spec["where"] == "field" and log["end"]["outcome"] != TELEPORTED:
        problems.append(f"battle outcome {log['end']['outcome']}, wanted {TELEPORTED}")
    frozen = any(m.get("status") == FRZ for m in spec["party"])
    if frozen and rom_kind == "stock" and not any(what == "frozen" for what, _ in log["forced"]):
        problems.append("the frozen Pokemon's thaw roll was never reached")
    confusing = any(a.get("confuse") for actions in spec["turns"] for a in actions.values()
                    if isinstance(a, dict))
    if confusing and ("confusion", 0) not in log["forced"]:
        problems.append("the confused user's roll was never reached")
    if spec["aim"] is not None and ("aim", spec["aim"]) not in log["forced"]:
        problems.append("the foe's target was never set")
    return problems


def cursor_checks(name, rom_kind, rom, log):
    """Flagged helper calls must leave the script cursor as they found it."""
    spec = CASES[name]
    if not spec["link"] or rom_kind != "fixed":
        return []
    if not rom["returns"]:
        return ["no cure helpers found"]
    problems, reached = [], set()
    for site, flag, before, after in log["cursor"]:
        if flag:
            reached.add(rom["returns"].get(site, "unknown"))
            if after != base.MARKER:
                problems.append(f"cursor written in a link battle: 0x{before:08X} -> 0x{after:08X}")
    if spec["sites"] - reached:
        problems.append(f"flagged helper call never seen at: {sorted(spec['sites'] - reached)}")
    return sorted(set(problems))


def roll_table(log):
    """(turn, battler, condition) -> [count, move record] of the status rolls."""
    table = {}
    for sample in (s for s in log["samples"] if s["kind"] == "move"):
        for roll in sample["rolls"]:
            table.setdefault((sample["turn"], sample["mover"], roll["condition"]), [0, sample])[0] += 1
    return table


def removes(cure, condition):
    """Whether a cure's Ability removes what the status roll is for."""
    ability = cure[5]
    if condition == "confusion":
        return ability == OWN_TEMPO
    return bool(CURES.get(ability, 0) & ROLL_STATUS.get(condition, 0))


def compare_rolls(log, stock):
    """Definitive's status rolls against retail's, by turn, battler and condition."""
    mine, theirs = roll_table(log), roll_table(stock)
    moves = {(s["turn"], s["mover"]): s for s in log["samples"] if s["kind"] == "move"}
    problems, used = [], set()
    for key in sorted(set(mine) | set(theirs)):
        turn_number, battler, condition = key
        where = f"turn {turn_number} battler {battler} {condition}"
        count, other = theirs.get(key, (0, None))
        difference = mine.get(key, (0, None))[0] - count
        if difference > 0:
            problems.append(f"status roll retail does not make: {where}")
        if difference >= 0:
            continue
        sample = moves.get((turn_number, battler))
        mon = sample and sample["mons"].get(battler)
        cure = None
        # The same Pokemon on both ROMs, no longer in that condition on Definitive,
        # and a cure of it recorded before the move.
        if (difference == -1 and mon and condition not in expected_rolls(mon)
                and all(mon[k] == other["mons"][battler][k] for k in ("species", "index"))):
            cure = next((i for i, e in enumerate(log["timeline"][:sample["at"]])
                         if e[0] == "cure" and (e[3], e[4], e[8]) == (battler, mon["species"], mon["index"])
                         and removes(e, condition) and (i, condition) not in used), None)
        if cure is None:
            problems.append(f"status roll skipped with no recorded cure: {where}")
        else:
            used.add((cure, condition))
    return problems


def compare(name, log, stock):
    """Random() calls against retail in the same case."""
    spec = CASES[name]
    if stock is None:
        return ["no retail result to compare with"], ""
    samples, theirs = log["samples"], stock["samples"]
    mine_rand, their_rand = log["randoms"], stock["randoms"]
    if not samples or not theirs:
        return ["no move or menu to compare"], ""
    offset = samples[0]["vblanks"] - theirs[0]["vblanks"]
    same = spec["fixed"] == spec["stock"]
    if same:
        before, split = samples, None
    else:
        split = next((i for i, pair in enumerate(zip(spec["fixed"], spec["stock"])) if pair[0] != pair[1]),
                     min(len(spec["fixed"]), len(spec["stock"])))
        before = [s for s in samples if s["at"] <= split]
    problems = []
    # Holds even where a cure before the first menu makes the intros differ.
    if samples[0]["rng"] != theirs[0]["rng"]:
        problems.append("the first menus do not have the same RNG state")
    if same and len(samples) != len(theirs):
        problems.append("moves and menus differ in number from retail")
    compared = drifted = 0
    for index, (sample, other) in enumerate(zip(before, theirs)):
        where = f"{sample['kind']} {index}"
        if (sample["kind"], sample.get("mover")) != (other["kind"], other.get("mover")):
            problems.append(f"turn order differs from retail at {where}")
        elif mine_rand[:sample["randoms"]] != their_rand[:other["randoms"]]:
            problems.append(f"Random() calls differ from retail at {where}")
        elif sample["frames"] != other["frames"]:
            drifted += 1
            continue
        elif sample["rng"] != other["rng"]:
            problems.append(f"RNG state differs from retail at {where} with the same calls")
        else:
            compared += 1
            continue
        break
    note = f" intro_vblanks={offset:+d} rng_states={compared} drifted={drifted}"
    problems += compare_rolls(log, stock)
    if same:
        if mine_rand != their_rand and not problems:
            problems.append("Random() calls differ from retail")
        return problems, note
    extra, missing = Counter(mine_rand) - Counter(their_rand), Counter(their_rand) - Counter(mine_rand)
    for label, change in (("extra", extra), ("missing", missing)):
        other = {k: v for k, v in change.items() if k != STATUS_ROLL}  # compare_rolls has those
        if other:
            problems.append(f"{label} Random() calls not explained by a status roll: {other}")
    return problems, note + f" status_rolls=+{extra[STATUS_ROLL]}/-{missing[STATUS_ROLL]}"


def summary(log):
    cures = [f"{e[1]}/{e[2]}:b{e[3]}" for e in log["timeline"] if e[0] == "cure"]
    order = "".join(str(s["mover"]) for s in log["samples"] if s["kind"] == "move")
    return f"cures={','.join(cures) or '-'} moves={order or '-'}"


def verdict(name, rom_name, rom, text, stock):
    log = parse(text, rom)
    rom_kind = kind_of(rom_name)
    problems = judge(name, rom_kind, log) + cursor_checks(name, rom_kind, rom, log)
    note = ""
    if rom_kind == "fixed" and not (log["error"] or log["incomplete"]):
        more, note = compare(name, log, stock)
        problems += more
    return problems, summary(log) + note, log


# ---------------------------------------------------------------------------
# Offline edits: each must be rejected
# ---------------------------------------------------------------------------
def indexes(lines, kind):
    return [i for i, line in enumerate(lines) if line.split("|")[0] == kind]


def switch_groups(lines):
    """Line numbers of each switch-in's records."""
    groups, last = [], None
    for i, line in enumerate(lines):
        fields = line.split("|")
        if fields[0] == "switchin":
            key = (fields[1], fields[3], fields[4])
            if key != last:
                groups.append([])
                last = key
            groups[-1].append(i)
        elif fields[0] == "menu":
            last = None
    return groups


def with_field(line, number, value):
    fields = line.split("|")
    fields[number] = str(value)
    return "|".join(fields)


def moved(lines, source, before):
    """The lines in "source" taken out and put back before line "before"."""
    taken = [lines[i] for i in source]
    out = []
    for i, line in enumerate(lines):
        if i == before:
            out += taken
        if i not in source:
            out.append(line)
    if before >= len(lines):
        out += taken
    return out


def edits(name, lines):
    """(label, edited lines) for every edit that applies to this log."""
    spec = CASES[name]
    swap = 2 if spec["double"] else 1
    menus, groups = indexes(lines, "menu"), switch_groups(lines)
    for i in indexes(lines, "cure"):
        yield f"cure {i} removed", lines[:i] + lines[i + 1:]
        battler = int(lines[i].split("|")[3])
        yield f"cure {i} given to battler {battler ^ swap}", \
            lines[:i] + [with_field(lines[i], 3, battler ^ swap)] + lines[i + 1:]
        yield f"cure {i} given to the other side", \
            lines[:i] + [with_field(lines[i], 3, battler ^ 1)] + lines[i + 1:]
        earlier = [g for g in groups if g[0] < i]
        if earlier:
            yield f"cure {i} before its switch-in", moved(lines, [i], earlier[-1][0])
        later = [m for m in menus if m > i]
        if later:
            yield f"cure {i} after the next menu", moved(lines, [i], later[0] + 1)
    for group in groups:
        first = group[0]
        yield f"switch-in {first} removed", [l for i, l in enumerate(lines) if i not in group]
        battler = int(lines[first].split("|")[3])
        yield f"switch-in {first} given to battler {battler ^ swap}", \
            [with_field(l, 3, battler ^ swap) if i in group else l for i, l in enumerate(lines)]
        later = [m for m in menus if m > group[-1]]
        if later:
            yield f"switch-in {first} after the next menu", moved(lines, group, later[0] + 1)
    for i in indexes(lines, "prompt"):
        answer = lines[i].split("|")[1]
        yield f"prompt {i} removed", lines[:i] + lines[i + 1:]
        yield f"prompt {i} answered otherwise", \
            lines[:i] + [with_field(lines[i], 1, "no" if answer == "yes" else "yes")] + lines[i + 1:]
    # Every battler's status at the last menu, and a cure that never happened.
    if menus:
        last = menus[-1]
        items = lines[last].split("|")[1].split(";")
        for number, item in enumerate(items):
            values = item.split(",")
            if values[6] == "0":
                continue
            values[2] = str(0 if int(values[2]) else PAR)
            changed = ";".join(items[:number] + [",".join(values)] + items[number + 1:])
            yield f"last menu: battler {values[0]} status changed", \
                lines[:last] + [with_field(lines[last], 1, changed)] + lines[last + 1:]
        opcode = 0
        yield "a cure added before the last menu", \
            lines[:last] + [f"cure|08000000|{opcode}|0|0|0|0|0|0|00000000"] + lines[last:]
    if menus:
        yield "retail-only: a Random() call added", \
            lines[:menus[0]] + ["rand|08000000"] + lines[menus[0]:]
        yield "retail-only: RNG state at the first menu changed", \
            lines[:menus[0]] + [lines[menus[0]].rsplit("|", 1)[0] + "|00000000"] + lines[menus[0] + 1:]
        yield "an unrecorded RNG advance", lines[:menus[0]] + ["unaccounted|0|0"] + lines[menus[0]:]
    for i in indexes(lines, "cursor"):
        fields = lines[i].split("|")
        if fields[2] == "1":
            yield "flagged call wrote the cursor", lines[:i] + [with_field(lines[i], 4, "08000000")] + lines[i + 1:]
            break


def more_edits(name, lines, rom):
    """(label, edited lines) against the completion and status roll checks."""
    end, done = len(lines) - 2, len(lines) - 1
    menus = indexes(lines, "menu")
    yield "done|0", lines[:done] + ["done|0"]
    yield "done removed", lines[:done]
    yield "done duplicated", lines + ["done|1"]
    yield "done early as well", lines[:end] + ["done|1"] + lines[end:]
    yield "done only before the end record", lines[:end] + ["done|1", lines[end]]
    yield "a record after done", lines + ["msg|0|after"]
    yield "end removed", lines[:end] + lines[done:]
    yield "end duplicated", lines[:done] + lines[end:]
    yield "a record between end and done", lines[:done] + ["msg|0|between", lines[done]]
    address = {condition: f"rand|{site:08x}" for site, condition in rom["rolls"].items()}
    if menus:
        for condition, record in address.items():
            yield f"a {condition} roll after the last menu", lines[:menus[-1] + 1] + [record] + lines[menus[-1] + 1:]
        yield "a paralysis roll before the end record", lines[:end] + [address["paralysis"]] + lines[end:]
        yield "a paralysis roll after done", lines + [address["paralysis"]]

    # Each move's records, and each status roll with the forced records after it.
    turn_number, moves, rolls = 0, [], []
    for i, line in enumerate(lines):
        fields = line.split("|")
        if fields[0] == "menu":
            turn_number += 1
        elif fields[0] == "move":
            moves.append((i, turn_number, int(fields[1])))
        elif fields[0] == "rand" and int(fields[1], 16) in rom["rolls"]:
            block = [i]
            while lines[block[-1] + 1].split("|")[0:2] in (["forced", "confusion"], ["forced", "frozen"]):
                block.append(block[-1] + 1)
            rolls.append((block, moves[-1], rom["rolls"][int(fields[1], 16)]))
    for block, (at, turn_of, battler), condition in rolls:
        i = block[0]
        without = [line for n, line in enumerate(lines) if n not in block]
        yield f"roll {i} removed", without
        yield f"roll {i} duplicated", lines[:i] + [lines[n] for n in block] + lines[i:]
        for other in ("frozen", "confusion", "paralysis", "love"):
            if other != condition:
                yield f"roll {i} made for {other}", lines[:i] + [address[other]] + lines[i + 1:]
        for where, wanted in (("another battler", lambda t, b: t == turn_of and b != battler),
                              ("another turn", lambda t, b: t != turn_of and b == battler)):
            target = next((m for m, t, b in moves if wanted(t, b)), None)
            if target is not None:
                yield f"roll {i} moved to {where}", moved(lines, block, target + 1)
        after = next((n for n in range(block[-1] + 1, len(lines))
                      if lines[n].split("|")[0] in ("rand", "move", "menu", "end")), None)
        if after is not None and lines[after].startswith("rand|"):
            yield f"roll {i} after the move's next call", moved(lines, block, after + 1)
        for n in block[1:]:
            yield f"forced record {n} given to another battler", \
                lines[:n] + [with_field(lines[n], 2, int(lines[n].split("|")[2]) ^ 1)] + lines[n + 1:]
        if len(block) > 1:
            yield f"forced records of roll {i} removed", lines[:i + 1] + lines[block[-1] + 1:]
        # Roll and condition both gone from a move, with no cure to explain it:
        # the log agrees with itself, so only the comparison with retail can tell.
        items = lines[at].split("|")[2].split(";")
        values = items[[int(item.split(",")[0]) for item in items].index(battler)].split(",")
        values[2], values[3] = "0", "0"
        items = [",".join(values) if int(item.split(",")[0]) == battler else item for item in items]
        cleared = lines[:at] + [with_field(lines[at], 2, ";".join(items))] + lines[at + 1:]
        yield f"retail-only: roll {i} and its condition removed", \
            [line for n, line in enumerate(cleared) if n not in block]


def replay(args, roms):
    work = Path(args.replay)
    failed, accepted = Counter(), []
    edited, added = Counter(), Counter()  # cure and cursor edits; completion and status roll edits
    stock_rom, fixed_rom = args.roms
    for name in args.cases:
        stock = None
        for rom_name in args.roms:
            path = work / f"{rom_name}-{name}" / "run.log"
            if not path.exists():
                failed[rom_name] += 1
                print(f"{name:<22} {rom_name}  FAIL: no log at {path}")
                continue
            text = path.read_text(errors="replace")
            problems, detail, log = verdict(name, rom_name, roms[rom_name], text, stock)
            if rom_name == stock_rom:
                stock = log if not (log["error"] or log["incomplete"]) else None
            if problems:
                failed[rom_name] += 1
                print(f"{name:<22} {rom_name}  {detail}  FAIL: {'; '.join(problems)}")
                continue
            lines = text.splitlines()
            counts = []
            for tally, changes in ((edited, edits(name, lines)), (added, more_edits(name, lines, roms[rom_name]))):
                count = 0
                for label, changed in changes:
                    # Cursor records and comparisons with retail are the Definitive side's.
                    if label.startswith(("flagged call", "retail-only")) and rom_name != fixed_rom:
                        continue
                    if changed == lines:
                        continue
                    count += 1
                    again, _, _ = verdict(name, rom_name, roms[rom_name], "\n".join(changed), stock)
                    if not again:
                        accepted.append(f"{name} {rom_name}: {label}")
                tally[rom_name] += count
                counts.append(count)
            print(f"{name:<22} {rom_name}  {detail}  PASS, {counts[0]} + {counts[1]} edits tried")
    for rom_name in args.roms:
        print(f"{rom_name}: {len(args.cases) - failed[rom_name]}/{len(args.cases)} passed, "
              f"{edited[rom_name]} cure and cursor edits, {added[rom_name]} completion and status roll edits tried")
    for item in accepted:
        print(f"ACCEPTED AN EDIT: {item}")
    print(f"edits accepted: {len(accepted)}")
    return not failed and not accepted


# ---------------------------------------------------------------------------
# Running
# ---------------------------------------------------------------------------
def run(args, work, rom_name, rom, name, stub):
    spec = CASES[name]
    folder = work / f"{rom_name}-{name}"
    folder.mkdir()
    path = Path(shutil.copy(f"{rom['stem']}.gba", folder))
    log, script = folder / "run.log", folder / "autorun.lua"
    fields = {key: spec[key] for key in ("trainer", "double", "aim", "link", "party", "foes", "turns")}
    fields["set"] = False
    cfg = {"log": str(log), "dir": folder.as_posix(), "stub": list(stub), "inverse": pow(1103515245, -1, 2 ** 32),
           "yesnobox": rom["opcodes"]["yesnobox"], "sym": rom["sym"], "sites": rom["sites"],
           "vblank": rom["vblank"], "helpers": list(rom["helpers"]), "returns": list(rom["returns"]),
           "case": fields}
    script.write_text(f"local CFG = {to_lua(cfg)}\n" + (HERE / "battle_test.lua").read_text())
    settings = Path(args.mgba).parent / "qt.ini"
    saved = settings.read_bytes() if settings.exists() else None
    try:
        settings.write_text(base.autorun_entry(script))
        command = [args.mgba]
        for option in ("videoSync=0", "audioSync=0", "mute=1", "fpsTarget=600"):
            command += ["-C", option]
        process = subprocess.Popen(command + [str(path)])
        try:
            deadline = time.time() + args.timeout
            started = time.time() + 45  # no log by then: the script did not load
            while time.time() < deadline and process.poll() is None:
                if not log.exists() and time.time() > started:
                    break
                if log.exists() and "\ndone|" in log.read_text(errors="replace"):
                    break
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
    return log.read_text(errors="replace") if log.exists() else ""


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--mgba", default=r"C:\mGBA-0.11.0\mGBA.exe",
                        help="use a private copy: its qt.ini is rewritten for each run")
    parser.add_argument("--msys", default=r"C:\msys64")
    parser.add_argument("--romdir", default=str(REPO), help="folder holding the .gba and .elf pairs; only read")
    parser.add_argument("--workdir", help="a new folder for this run, outside %%TEMP%%")
    parser.add_argument("--replay", help="judge the logs in this folder and try the edits; no mGBA")
    parser.add_argument("--roms", nargs=2, default=["pokefirered_rev1", "pokefireleafdefinitive_firered"],
                        help="retail first, then Definitive of the same game")
    parser.add_argument("--cases", nargs="+", default=list(CASES), choices=list(CASES))
    parser.add_argument("--timeout", type=int, default=240, help="seconds per mGBA run")
    args = parser.parse_args()
    if [kind_of(rom) for rom in args.roms] != ["stock", "fixed"]:
        parser.error("--roms takes a retail ROM and then a Definitive ROM")
    if bool(args.workdir) == bool(args.replay):
        parser.error("give --workdir to run, or --replay to judge a finished run")
    roms = {name: load_rom(args, name) for name in args.roms}
    if args.replay:
        sys.exit(0 if replay(args, roms) else 1)

    work = Path(args.workdir).resolve()
    if work.exists() and any(work.iterdir()):
        parser.error(f"{work} is not empty")
    work.mkdir(parents=True, exist_ok=True)
    stub = base.build_stub(args, work)
    if len(stub) > STUB_ROOM:
        sys.exit(f"the call stub is {len(stub)} bytes, more than {STUB_ROOM}")
    failed = Counter()
    for name in args.cases:
        stock = None
        for rom_name in args.roms:
            started = time.time()
            try:
                text = run(args, work, rom_name, roms[rom_name], name, stub)
                problems, detail, log = verdict(name, rom_name, roms[rom_name], text, stock)
                if kind_of(rom_name) == "stock":
                    stock = log if not (log["error"] or log["incomplete"]) else None
            except (OSError, ValueError, KeyError, IndexError) as error:
                problems, detail = [repr(error)], ""
            failed[rom_name] += bool(problems)
            result = "FAIL: " + "; ".join(problems) if problems else "PASS"
            print(f"{name:<22} {rom_name}  {detail}  {result}  ({time.time() - started:.0f}s)", flush=True)
    for rom_name in args.roms:
        print(f"{rom_name}: {len(args.cases) - failed[rom_name]}/{len(args.cases)} passed")
    sys.exit(1 if any(failed.values()) else 0)


if __name__ == "__main__":
    main()
