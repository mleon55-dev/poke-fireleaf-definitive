#!/usr/bin/env python3
"""Multi-strike contact status: retail FireRed/LeafGreen 1.1 against FireLeaf Definitive.

Build first (make compare_firered_rev1 compare_leafgreen_rev1
fireleafdefinitive_firered fireleafdefinitive_leafgreen), or name a folder of
built .gba and .elf files with --rom-dir. The pairs are copied into the work
folder, beside a private portable mGBA. One mGBA process runs per ROM, in turn: it starts a new game with no save file, takes a savestate in
the overworld, and starts every case from it. multistrike_test.lua lists the
fixtures, their writes and the records.

Retail is the control and is expected to show the bug: after a contact Ability
statuses the attacker on a multi-hit move, the move's final effect roll can give
the same status to the defender. Definitive must leave the defender alone with
the same hits, HP and game-logic Random() calls. "flame-natural" holds a Fire
type, which cannot be burned, so only the leftover effect byte differs. The
"link-*" cases set BATTLE_TYPE_LINK during the move and must match retail; they
cover the guard only, and no linked battle is run.

--matrix followup adds knockouts on the last executed strike, Substitute and a
Multi Battle guard. Their per-strike expectations are in FOLLOWUP below. The
"multi-*" cases add BATTLE_TYPE_LINK and BATTLE_TYPE_MULTI to a trainer double
battle in the same way; no Multi Battle is run.

CASES below is the expectation, fixed before any run. A verdict needs every
record to be present and well formed, one "started|1" before the first case and
one "done|1" after the last.

--workdir must be new or empty. --preflight checks the ELFs and ROMs without
building or starting anything. --replay ARCHIVE judges an earlier run's logs.
It requires every case of --matrix on all four ROMs, in the manifest, in
expected.json and in the coordinator's run plan (plan.json beside the archive,
or --plan); a partial run is replayed only when --roms and --scenarios name it.

A replay is verified unless --unpinned is given: before anything is judged, the
plan, manifest, expectations, raw logs, function tables, the work folder's ROM
and ELF copies and the shared pairs (--rom-dir, or fireleaf-shared beside the
fl1 folder) must match fl1-archive.sha256, by run, game and build. That list is
itself pinned by CHECKSUMS_SHA256. The contact matrix is run-001 and the
follow-up matrix run-003. --unpinned replays fresh output and says so; it is not
a check of the archived evidence.

A replay then requires edited copies to be rejected: a status put on the
defender, attacker and defender swapped, the called-move record removed, the
after record removed and the done marker removed; altered archives (shortened
and repeated case lists, missing ROM logs, bad markers and malformed records);
records moved out of order (the defender's faint before the final effect
command, the replacement before the measured attack); and, when verified,
swapped, missing or altered evidence and replacement checksum lists.
--controls-out keeps the edited files.

To run a build from before the fix, keep its .gba and .elf in a folder and pass
its path without extension after the retail ROM. A file named
pokefireleafdefinitive_* is judged as Definitive, so it should fail.
"""
import argparse
import bisect
import collections
import hashlib
import json
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
sys.path.insert(0, str(HERE.parent / "roamer"))
from run import autorun_entry, build_stub, tool  # noqa: E402

# Functions whose chance rolls the script decides.
SITES = """Cmd_critcalc Cmd_adjustnormaldamage Cmd_accuracycheck Cmd_setmultihitcounter AbilityBattleEffects
Cmd_seteffectwithchance Cmd_metronome Cmd_trychoosesleeptalkmove BattleAI_SetupAIData""".split()
SYMBOLS = SITES + """CB2_Overworld BattleMainCB2 gMain gPlayerParty gEnemyParty gBattleMons gBattleTypeFlags
gBattlerControllerFuncs gDisplayedStringBattle gRngValue gBattlerByTurnOrder gCurrentTurnActionNumber
gBattleOutcome gBattleCommunication gMultiHitCounter gBattleControllerExecFlags gChosenMove gCurrentMove
gCurrMovePos gChosenMoveByBattler gBattlerAttacker gBattlerTarget gHitMarker gLastUsedAbility gPartyMenu
gMultiUsePlayerCursor gTrainers gTrainerBattleOpponent_A HandleAction_UseMove HandleAction_ActionFinished
gDisableStructs gBattlescriptCurrInstr gBattleMoveDamage Cmd_datahpupdate Cmd_tryfaintmon
Cmd_moveend SetMoveEffect PrepareBufferDataTransfer Random VBlankIntr VBlankCB_Battle ZeroPlayerPartyMons
ScriptGiveMon SetMonMoveSlot FlagSet CreateScriptedWildMon StartScriptedWildBattle StartTrainerBattle""".split()
MENUS = ["HandleInputChooseTarget", "HandleInputChooseMove", "HandleInputChooseAction"]

STUB_GMAIN = 0x030030F0  # gMain's address as written into stub.s
MAILBOX, STUB, PARTY = 0x0203FC00, 0x0203FD00, 0x0203FE00  # as in the Lua script
MAILBOX_SIZE, PARTY_SIZE = 12 * 4, 2 * 16
EWRAM, EWRAM_END = 0x02000000, 0x02040000
TRAINER_TWINS_ELI_ANNE, TRAINER_SIZE, DOUBLE_OFFSET = 484, 0x28, 0x18
INVERSE = pow(1103515245, -1, 1 << 32)  # undoes ISO_RANDOMIZE1's multiplier
RAN = 4  # B_OUTCOME_RAN
AFFECTS_USER = 0x40
DOUBLE, LINK, TRAINER, MULTI = 1 << 0, 1 << 1, 1 << 3, 1 << 6
WON = 1  # B_OUTCOME_WON

STATUS_VALUE = {"-": 0, "psn": 0x08, "brn": 0x10, "par": 0x40}
EFFECT_BYTE = {"-": 0, "slp": 1, "psn": 2, "brn": 3, "par": 5}  # MOVE_EFFECT_*
ABILITY_ID = {"STATIC": 9, "EFFECT SPORE": 27, "SYNCHRONIZE": 28, "POISON POINT": 38, "FLAME BODY": 49, "ROUGH SKIN": 24}
# Abilities a species has here; none of them blocks burn, poison, paralysis or sleep.
ATTACKER_ABILITIES = {19: {50, 62}, 197: {28}, 35: {56}}  # Rattata, Umbreon, Clefairy
NORMAL, DARK = 0, 17
ATTACKER_TYPES = {19: (NORMAL, NORMAL), 197: (DARK, DARK), 35: (NORMAL, NORMAL)}

RATTATA, PIKACHU, CLEFAIRY, SLOWBRO, SEADRA = 19, 25, 35, 80, 117
MAGMAR, SNORLAX, UMBREON, SHROOMISH = 126, 143, 197, 306
ELECTABUZZ, SHARPEDO = 125, 331
DOUBLE_KICK, TACKLE, TWINEEDLE, METRONOME = 24, 33, 41, 118
FURY_SWIPES, TRIPLE_KICK, SLEEP_TALK = 154, 167, 214


def case(hits, stock, fixed=None, ability="STATIC", species=(RATTATA, PIKACHU), move=DOUBLE_KICK,
         rolls=2, activations=1, byte=None, applied=None, attacker=0, defender=1, **extra):
    """One expectation.

    stock, fixed    status of battlers 0.. after the move; fixed None means as retail
    byte            (retail, Definitive) MOVE_EFFECT_BYTE at the final effect command
    applied         (retail, Definitive) calls that apply an effect to the defender's side
    activations     contact Ability status calls aimed at the attacker
    rolls           contact Ability chance rolls decided
    """
    def four(values):
        return tuple(values) + ("-",) * (4 - len(values))
    species = tuple(species) + (0,) * (4 - len(species))
    return dict(hits=hits, stock=four(stock), fixed=four(fixed if fixed else stock), ability=ability,
                species=species, chosen=extra.pop("chosen", move), move=move, rolls=rolls,
                activations=activations, byte=byte, applied=applied, attacker=attacker, defender=defender,
                before=four(extra.pop("before", ())), flags=extra.pop("flags", 0),
                link=extra.pop("link", False), **extra)


def leak(status):
    return dict(byte=(EFFECT_BYTE[status], 0), applied=(1, 0))


QUIET = dict(byte=(0, 0), applied=(0, 0))

CASES = {
    # Retained regressions.
    "double": case(2, ("par", "par"), ("par", "-"), **leak("par")),
    "fury": case(5, ("par", "par"), ("par", "-"), move=FURY_SWIPES, rolls=5, **leak("par")),
    "triple": case(3, ("par", "par"), ("par", "-"), move=TRIPLE_KICK, rolls=3, **leak("par")),
    "spore-sleep": case(1, ("slp", "slp"), ("slp", "-"), "EFFECT SPORE", (RATTATA, SHROOMISH), **leak("slp")),
    "double-first": case(2, ("par", "-"), **QUIET),
    "single": case(1, ("par", "-"), move=TACKLE, rolls=1, **QUIET),
    "no-static": case(2, ("-", "-"), activations=0, **QUIET),
    "synchronize": case(2, ("par", "par"), species=(UMBREON, PIKACHU)),
    "twineedle": case(2, ("-", "psn"), move=TWINEEDLE, rolls=0, activations=0, byte=(2, 2), applied=(1, 1)),

    # Flame Body, Poison Point and Effect Spore. A Fire type cannot be burned, so in
    # "flame-natural" nothing reaches the holder in either game; only the byte differs.
    "flame-natural": case(2, ("brn", "-"), ability="FLAME BODY", species=(RATTATA, MAGMAR), **leak("brn")),
    "flame-swap": case(2, ("brn", "brn"), ("brn", "-"), "FLAME BODY", **leak("brn")),
    "flame-none": case(2, ("-", "-"), ability="FLAME BODY", activations=0, **QUIET),
    "poison-final": case(2, ("psn", "psn"), ("psn", "-"), "POISON POINT", (RATTATA, SEADRA), **leak("psn")),
    "poison-none": case(2, ("-", "-"), ability="POISON POINT", species=(RATTATA, SEADRA), activations=0, **QUIET),
    "spore-poison": case(2, ("psn", "psn"), ("psn", "-"), "EFFECT SPORE", (RATTATA, SHROOMISH), rolls=3,
                         **leak("psn")),
    "spore-para": case(2, ("par", "par"), ("par", "-"), "EFFECT SPORE", (RATTATA, SHROOMISH), rolls=3,
                       **leak("par")),
    "spore-none": case(2, ("-", "-"), ability="EFFECT SPORE", species=(RATTATA, SHROOMISH), activations=0, **QUIET),

    # The foe attacks, and trainer double battles.
    "foe-attack": case(2, ("psn", "psn"), ("-", "psn"), "POISON POINT", (SEADRA, RATTATA),
                       attacker=1, defender=0, **leak("psn")),
    "trainer-double": case(2, ("-", "-", "psn", "psn"), ("-", "-", "psn", "-"), "POISON POINT",
                           (SNORLAX, SLOWBRO, RATTATA, SEADRA), attacker=2, defender=3,
                           flags=DOUBLE | TRAINER, **leak("psn")),
    "trainer-double-foe": case(2, ("-", "par", "par", "-"), ("-", "par", "-", "-"), "EFFECT SPORE",
                               (SNORLAX, RATTATA, SHROOMISH, SLOWBRO), rolls=3, attacker=1, defender=2,
                               flags=DOUBLE | TRAINER, **leak("par")),

    # Called moves.
    "metronome": case(2, ("par", "par"), ("par", "-"), "EFFECT SPORE", (CLEFAIRY, SHROOMISH), rolls=3,
                      chosen=METRONOME, called=0, **leak("par")),
    # The attacker is asleep, so Poison Point cannot status it; retail still poisons the holder.
    "sleeptalk": case(5, ("slp", "psn"), ("slp", "-"), "POISON POINT", (RATTATA, SEADRA), move=FURY_SWIPES,
                      rolls=5, chosen=SLEEP_TALK, called=1, before=("slp",), **leak("psn")),
}
for _name in ("double", "fury", "spore-sleep", "single", "twineedle", "poison-final"):
    _retail = dict(CASES[_name])
    _retail.update(link=True, fixed=_retail["stock"])
    for _key in ("byte", "applied"):
        _retail[_key] = (_retail[_key][0], _retail[_key][0])
    CASES["link-" + _name] = _retail


def traced(ending="run", atk_hp=None, def_hp="falls", sub=None, rolls=(0, 0, 0), guard=((0, 0), (0, 0)),
           bits=0, faint=None, contact_damage=0, said=(), counted=(2,)):
    """What the per-strike records of a follow-up case must show.

    atk_hp, def_hp, sub  HP before each strike, then at the final effect command
    def_hp               or "falls" (each strike takes HP) or "holds"
    sub                  or "holds" (takes every strike and survives); None: no Substitute
    rolls                Ability rolls decided before each of those points
    guard                (retail, Definitive) effect byte at each strike's immunity check
    bits                 DOUBLE, LINK and MULTI at move end and the final effect command
    faint                (battler role, final effect commands before it); role 0 target, 1 attacker
    said                 (text, number of messages holding it) during the move
    counted              the "Hit N time(s)!" numbers
    """
    return dict(ending=ending, atk_hp=atk_hp, def_hp=def_hp, sub=sub, rolls=rolls, guard=guard, bits=bits,
                faint=faint, contact_damage=contact_damage, said=said, counted=counted)


# The contact matrix ends here; each matrix is replayed as a whole unless a partial run is named.
MATRICES = {"contact": list(CASES)}

# A level 30 Rattata has 61 HP, a level 40 Pikachu 81. Rattata's Double Kick takes
# 13 from it and Fury Swipes 12 (retail records of "double" and "fury"), with the
# same forced rolls. Substitute takes maxHP / 4. Rough Skin takes maxHP / 16.
FOLLOWUP = {
    # Static has no check on its holder's HP, so the knockout strike can trigger it.
    # A fainted holder refuses a status, so retail shows only the pending byte and
    # the extra SetMoveEffect call.
    "ko-defender": case(2, ("par", "-"), byte=(5, 0), applied=(1, 0), trace=traced(
        "won", def_hp=(20, 7, 0), rolls=(0, 1, 2), guard=((0, 5), (0, 0)), faint=(0, 1),
        said=(("fainted", 1),))),
    # Rough Skin sets no effect byte, so these cover safe termination only.
    "roughskin-ko-early": case(3, ("-", "-"), ability="ROUGH SKIN", species=(RATTATA, SHARPEDO), move=FURY_SWIPES,
                               rolls=0, activations=0, **QUIET, trace=traced(
        "replace", atk_hp=(9, 6, 3, 0), rolls=(0, 0, 0, 0), guard=((0, 0, 0), (0, 0, 0)), faint=(1, 0),
        contact_damage=3, said=(("ROUGH SKIN", 3), ("fainted", 1)), counted=())),
    "roughskin-ko-last": case(2, ("-", "-"), ability="ROUGH SKIN", species=(RATTATA, SHARPEDO),
                              rolls=0, activations=0, **QUIET, trace=traced(
        "replace", atk_hp=(6, 3, 0), faint=(1, 0), contact_damage=3,
        said=(("ROUGH SKIN", 2), ("fainted", 1)))),
    "sub-holds": case(2, ("-", "-"), species=(RATTATA, ELECTABUZZ), rolls=0, activations=0, **QUIET, trace=traced(
        def_hp="holds", sub="holds", said=(("SUBSTITUTE took damage", 2), ("SUBSTITUTE faded", 0)))),
    # The same holder and move without a Substitute: the Ability does activate.
    "sub-holds-open": case(2, ("par", "par"), ("par", "-"), species=(RATTATA, ELECTABUZZ), **leak("par"),
                           trace=traced(rolls=(0, 1, 2), guard=((0, 5), (0, 0)),
                                        said=(("SUBSTITUTE", 0),))),
    # Strike 2 breaks the Substitute; strikes 3 to 5 reach the holder and roll Static.
    "sub-breaks": case(5, ("par", "par"), ("par", "-"), move=FURY_SWIPES, rolls=3, **leak("par"), trace=traced(
        def_hp=(61, 61, 61, 49, 37, 25), sub=(20, 8, 0, 0, 0, 0), rolls=(0, 0, 0, 1, 2, 3),
        guard=((0, 0, 0, 0, 5), (0, 0, 0, 0, 0)), said=(("SUBSTITUTE took damage", 2), ("SUBSTITUTE faded", 1)),
        counted=(5,))),
    # With the link flag the guard leaves the byte, so Definitive keeps retail's leak.
    "multi-double": case(2, ("-", "-", "psn", "psn"), ability="POISON POINT",
                         species=(SNORLAX, SLOWBRO, RATTATA, SEADRA), attacker=2, defender=3,
                         flags=DOUBLE | TRAINER, link=True, byte=(2, 2), applied=(1, 1), trace=traced(
        rolls=(0, 1, 2), guard=((0, 2), (0, 2)), bits=DOUBLE | LINK | MULTI)),
    "multi-double-foe": case(2, ("-", "par", "par", "-"), ability="EFFECT SPORE",
                             species=(SNORLAX, RATTATA, SHROOMISH, SLOWBRO), rolls=3, attacker=1, defender=2,
                             flags=DOUBLE | TRAINER, link=True, byte=(5, 5), applied=(1, 1), trace=traced(
        rolls=(0, 1, 3), guard=((0, 5), (0, 5)), bits=DOUBLE | LINK | MULTI)),
}
CASES.update(FOLLOWUP)
MATRICES["followup"] = list(FOLLOWUP)
DEFAULT_ROMS = ["pokefirered_rev1", "pokefireleafdefinitive_firered",
                "pokeleafgreen_rev1", "pokefireleafdefinitive_leafgreen"]

# The reviewed FL1 evidence. Paths in the list are relative to the queue's archive
# folder; they were checked against the hashes recorded when the runs were verified.
CHECKSUMS = HERE / "fl1-archive.sha256"
CHECKSUMS_SHA256 = "eb38d701834e4b71ccf38db4f1eee81a05b186ea8cf708e89f106f5ff22bd892"
PINNED_RUNS = {"contact": "run-001", "followup": "run-003"}  # run-002 is the kept failed run
PAIRS = "fireleaf-shared/e292a9818/roms"
IDENTITY = "archive identity: "

def status_name(value):
    if value & 7:
        return "slp"
    return {0: "-", 0x08: "psn", 0x10: "brn", 0x40: "par"}.get(value, f"0x{value:X}")


def digest(path, algorithm="sha1"):
    return hashlib.new(algorithm, Path(path).read_bytes()).hexdigest()


def definitive(rom):
    return Path(rom).name.startswith("pokefireleafdefinitive_")


def version_of(rom):
    return "leafgreen" if "leafgreen" in Path(rom).name else "firered"


def rom_path(args, rom):
    path = Path(rom)
    return path if path.is_absolute() else Path(args.rom_dir) / path


def nm(args, rom):
    return subprocess.run([tool(args, "nm"), "-n", f"{rom_path(args, rom)}.elf"], check=True,
                          capture_output=True, text=True).stdout


def symbols(args, rom):
    """Addresses the script needs, and every ROM function for naming callers."""
    found, functions = {}, []
    for parts in (line.split() for line in nm(args, rom).splitlines()):
        if len(parts) == 3:
            found.setdefault(parts[2], []).append(int(parts[0], 16))
            if parts[1] in "tT" and parts[0].startswith("08"):
                functions.append([int(parts[0], 16), parts[2]])
    missing = set(SYMBOLS + MENUS) - set(found)
    if missing:
        sys.exit(f"{rom}.elf is missing symbols: {sorted(missing)}")
    table = {name: found[name][0] for name in SYMBOLS if len(found[name]) == 1}
    # Several controllers define the input handlers; the player's three sit together.
    anchor = max(found["HandleInputChooseTarget"])
    for name in MENUS:
        table[name] = min(found[name], key=lambda a: abs(a - anchor))
    duplicated = [name for name in SYMBOLS if name not in table]
    if duplicated:
        sys.exit(f"{rom}.elf has more than one of: {duplicated}")
    return table, functions


def function_range(functions, address):
    starts = [a for a, _ in functions]
    return address, starts[bisect.bisect(starts, address)]


def sections(args, rom):
    """(name, address, size) of every section of the ELF."""
    text = subprocess.run([tool(args, "readelf"), "-SW", f"{rom_path(args, rom)}.elf"], check=True,
                          capture_output=True, text=True).stdout
    found = []
    for line in text.splitlines():
        if "]" not in line or not line.lstrip().startswith("["):
            continue
        fields = line.split("]", 1)[1].split()
        if len(fields) >= 5 and fields[1] in ("PROGBITS", "NOBITS"):
            found.append((fields[0], int(fields[2], 16), int(fields[4], 16)))
    return found


def preflight(args, rom, stub_size=0x100):
    """Check the injected ranges against this ELF, and the ROM the script patches."""
    table, _ = symbols(args, rom)
    if table["gMain"] != STUB_GMAIN:
        sys.exit(f"{rom}.elf: gMain is at {table['gMain']:#x}, not the address stub.s uses")
    in_ewram = [(n, a, s) for n, a, s in sections(args, rom) if EWRAM <= a < EWRAM_END and s]
    if not in_ewram:
        sys.exit(f"{rom}.elf: found no EWRAM sections")
    used = max(a + s for _, a, s in in_ewram)
    ranges = ((MAILBOX, MAILBOX + MAILBOX_SIZE), (STUB, STUB + stub_size), (PARTY, PARTY + PARTY_SIZE))
    if used > ranges[0][0] or ranges[1][1] > ranges[2][0] or ranges[2][1] > EWRAM_END:
        sys.exit(f"{rom}.elf: injected ranges overlap; EWRAM is used up to {used:#x}")
    for parts in (line.split() for line in nm(args, rom).splitlines()):
        if len(parts) == 3 and MAILBOX <= int(parts[0], 16) < EWRAM_END:
            sys.exit(f"{rom}.elf has a symbol in the injected range: {parts}")
    image = Path(f"{rom_path(args, rom)}.gba").read_bytes()
    entry = table["gTrainers"] - 0x08000000 + TRAINER_SIZE * TRAINER_TWINS_ELI_ANNE
    if image[entry + DOUBLE_OFFSET] != 1:
        sys.exit(f"{rom}.gba: trainer {TRAINER_TWINS_ELI_ANNE} is not a double battle")
    linked = max(a + s for _, a, s in sections(args, rom) if 0x08000000 <= a < 0x0A000000 and s)
    return {"ewram_used_end": used, "injected": ranges, "gMain": table["gMain"],
            "image_size": len(image), "linked_size": linked - 0x08000000,
            "gba_sha1": digest(f"{rom_path(args, rom)}.gba"), "elf_sha1": digest(f"{rom_path(args, rom)}.elf")}


INTEGER = r"-?[0-9]+"
# One pattern per field of each record the judge reads.
SHAPES = {
    "msg": (INTEGER, ".*"), "rand": (INTEGER, "[0-9a-f]{8}", INTEGER + "|-"), "before": (INTEGER,) * 25,
    "called": (INTEGER,) * 5, "hit": (INTEGER,) * 5, "effect": (INTEGER,) * 5, "final": (INTEGER,) * 5,
    "after": (INTEGER,) * 8, "menu": (INTEGER,) * 8, "end": (INTEGER,), "continued": ("1",),
    # follow-up cases only
    "state": ("strike|final",) + (INTEGER,) * 8, "damage": (INTEGER,) * 5, "guard": (INTEGER,) * 4,
    "faint": (INTEGER,) * 5, "replaced": (INTEGER,) * 2,
}
# Problems with these tags mean the records themselves cannot be relied on.
UNUSABLE = ("[incomplete]", "[malformed]", "[marker]")


def shape_fault(kind, fields):
    if len(fields) != len(SHAPES[kind]):
        return f"{len(fields)} fields, wanted {len(SHAPES[kind])}"
    for number, (value, pattern) in enumerate(zip(fields, SHAPES[kind]), 1):
        if not re.fullmatch(pattern, value):
            return f"field {number} is {value[:20]!r}"
    return None


def marker_faults(kind, seen, first_case, last_line):
    """The run needs one "kind|1": started before the first case, done as the last line."""
    if not seen:
        return [f"[incomplete] the run has no {kind} marker"]
    faults = [f"[marker] invalid {kind} marker {line!r} at line {number}"
              for number, line in seen if line != f"{kind}|1"]
    if len(seen) > 1:
        at = ", ".join(str(number) for number, _ in seen)
        faults.append(f"[marker] the {kind} marker appears {len(seen)} times (lines {at})")
    elif kind == "started" and first_case and seen[0][0] > first_case:
        faults.append(f"[marker] started at line {seen[0][0]} is after the first case")
    elif kind == "done" and seen[0][0] != last_line:
        faults.append(f"[marker] done at line {seen[0][0]} is not the last record")
    return faults


def parse(text):
    """Sections of a run log by scenario, and the faults of the run as a whole.

    A malformed record is kept with its case, so the other cases are still judged.
    """
    errors, current, found = [], None, {}
    markers = {"started": [], "done": []}
    first_case, lines = 0, text.splitlines()
    for number, line in enumerate(lines, 1):
        kind, *fields = line.split("|")
        if kind in markers:
            markers[kind].append((number, line))
        elif kind == "error":
            # An error inside one case fails that case; any other fails the run.
            if fields and fields[0] in found:
                found[fields[0]]["error"].append("|".join(fields[1:]))
            else:
                errors.append(f"[incomplete] run error: {'|'.join(fields)}")
        elif kind == "scenario":
            first_case = first_case or number
            current = {k: [] for k in (*SHAPES, "error", "malformed", "order")}
            if len(fields) != 1 or not fields[0]:
                errors.append(f"[malformed] scenario record at line {number}: {line[:40]!r}")
            elif fields[0] in found:
                errors.append(f"[inventory] {fields[0]} appears twice (line {number})")
            else:
                found[fields[0]] = current
        elif current is None:
            errors.append(f"[malformed] {kind[:20]!r} record before the first case at line {number}")
        elif kind not in SHAPES:
            current["malformed"].append(f"unknown record {kind[:20]!r} at line {number}")
        elif shape_fault(kind, fields):
            current["malformed"].append(f"{kind} record at line {number}: {shape_fault(kind, fields)}")
        else:
            current[kind].append(fields)
            current["order"].append((number, kind, fields))  # where it was, across record types
    for kind, seen in markers.items():
        errors += marker_faults(kind, seen, first_case, len(lines))
    return {"errors": errors}, found


def split_log(text):
    """The lines before the first scenario, and each scenario's lines."""
    head, blocks = [], {}
    target = head
    for line in text.splitlines():
        if line.startswith("scenario|"):
            target = blocks[line.split("|")[1]] = []
        if line.startswith("done|"):
            continue
        target.append(line)
    return head, blocks


def caller(functions, address):
    return functions[bisect.bisect(functions, [int(address, 16), chr(0x10FFFF)]) - 1][1]


def randoms(seen, functions, phase=None):
    return [(p, caller(functions, address)) for p, address, _ in seen["rand"] if phase in (None, p)]


def move_messages(seen):
    return [f[1] for f in seen["msg"] if f[0] == "1" and f[1]]


def numbers(fields):
    return [int(v) for v in fields]


def judge(kind, name, seen, functions):
    """One ROM's records for one case against the written expectation."""
    want = CASES[name]
    trace = want.get("trace")
    ending = trace["ending"] if trace else "run"
    if seen is None:
        return ["[incomplete] the case was not reached"], ""
    if seen["malformed"]:
        return [f"[malformed] {fault}" for fault in seen["malformed"]], ""
    problems = [f"[incomplete] script error: {e}" for e in seen["error"]]
    for record, count in (("before", 1), ("after", 1), ("menu", 1 if ending == "won" else 2), ("final", 1)):
        if len(seen[record]) != count:
            problems.append(f"[incomplete] {len(seen[record])} {record} records, wanted {count}")
    if want["flags"] & TRAINER:
        if len(seen["continued"]) != 1:
            problems.append("[incomplete] the battle did not continue to the next turn")
    elif [f[0] for f in seen["end"]] != [str(WON if ending == "won" else RAN)]:
        wanted_end = "win" if ending == "won" else "run away"
        problems.append(f"[incomplete] the player did not {wanted_end}: {seen['end']}")
    if problems:
        return problems, ""

    a, d = want["attacker"], want["defender"]
    before, after = numbers(seen["before"][0]), numbers(seen["after"][0])
    menus = [numbers(m) for m in seen["menu"]]
    attacker, chosen, flags = before[0], before[1], before[2]
    status0, hp0 = [status_name(v) for v in before[3:7]], before[7:11]
    species, abilities = before[11:15], before[15:19]
    types, moves = tuple(before[19:21]), before[21:25]
    status1, hp1 = [status_name(v) for v in after[0:4]], after[4:8]
    wanted = want["fixed"] if kind == "definitive" else want["stock"]

    def check(tag, what, got, expected):
        if got != expected:
            problems.append(f"[{tag}] {what} {got}, wanted {expected}")

    check("identity", "measured attacker", attacker, a)
    check("identity", "species by battler", tuple(species), want["species"])
    check("identity", "battle type double/trainer/link bits", flags & (DOUBLE | TRAINER | LINK), want["flags"])
    check("identity", "defender Ability", abilities[d], ABILITY_ID[want["ability"]])
    if abilities[a] not in ATTACKER_ABILITIES.get(species[a], ()) or types != ATTACKER_TYPES.get(species[a]):
        problems.append(f"[identity] attacker Ability {abilities[a]} and types {types}")
    check("moves", "chosen move", chosen, want["chosen"])
    check("before", "status before the move", tuple(status0), want["before"])
    check("attacker-status", "attacker status", status1[a], wanted[a])
    check("defender-status", "defender status", status1[d], wanted[d])
    others = [b for b in range(4) if b not in (a, d)]
    check("bystander-status", "partner status", [status1[b] for b in others], [wanted[b] for b in others])

    hits = seen["hit"]
    check("hits", "hits", len(hits), want["hits"])
    for hit in hits:
        h_attacker, h_target, h_chosen, h_current, _ = numbers(hit)
        check("identity", "attacker and target of a hit", (h_attacker, h_target), (a, d))
        check("moves", "chosen and resolved move of a hit", (h_chosen, h_current), (want["chosen"], want["move"]))
    final = numbers(seen["final"][0])
    byte, linked, _, f_attacker, f_target = final
    check("identity", "attacker and target at the final effect command", (f_attacker, f_target), (a, d))
    check("link", "link flag at the final effect command", linked, LINK if want["link"] else 0)

    index = 1 if kind == "definitive" else 0
    if want["byte"]:
        check("byte", "effect byte at the final effect command", byte, want["byte"][index])
    contact, applied = [], []
    for effect in seen["effect"]:
        e_attacker, e_target, e_byte, flagged, last = numbers(effect)
        check("identity", "attacker and target of an effect", (e_attacker, e_target), (a, d))
        if e_byte & AFFECTS_USER and flagged:
            contact.append((e_byte, last))
        elif not e_byte & AFFECTS_USER and e_byte:
            applied.append(e_byte)
    check("activation", "contact Ability status calls", len(contact), want["activations"])
    if contact and name != "sleeptalk":
        status = wanted[a]
        check("activation", "contact Ability status and Ability", contact,
              [(AFFECTS_USER | EFFECT_BYTE[status], ABILITY_ID[want["ability"]])] * len(contact))
    if name == "sleeptalk":
        check("activation", "contact Ability status and Ability", contact,
              [(AFFECTS_USER | EFFECT_BYTE["psn"], ABILITY_ID["POISON POINT"])])
    if want["applied"]:
        check("leftover", "effects applied to the defender's side", len(applied), want["applied"][index])

    forced = [caller(functions, address) for p, address, value in seen["rand"] if p == "1" and value != "-"]
    check("rolls", "contact Ability rolls", forced.count("AbilityBattleEffects"), want["rolls"])
    check("rolls", "Metronome rolls", forced.count("Cmd_metronome"), int(want["chosen"] == METRONOME))
    check("rolls", "Sleep Talk rolls", forced.count("Cmd_trychoosesleeptalkmove"), int(want["chosen"] == SLEEP_TALK))

    if "called" in want:
        records = [numbers(c) for c in seen["called"]]
        slot = want["called"]
        check("called-record", "called-move records (attacker, target, selected, resolved, slot)",
              records, [[a, d, want["chosen"], want["move"], slot]])
        if want["chosen"] == SLEEP_TALK:
            check("called-record", "move in the Sleep Talk slot", moves[slot], want["move"])
    else:
        check("called-record", "called-move records", seen["called"], [])

    messages = move_messages(seen)
    counted = [int(found.group(1)) for found in (re.match(r"Hit ([0-9]+) ", t) for t in messages) if found]
    check("message", "hit-count message", counted,
          list(trace["counted"]) if trace else [] if want["move"] == TACKLE else [want["hits"]])
    said = [t for t in messages if any(n in t for n in ABILITY_ID)]
    if want["ability"] == "ROUGH SKIN":
        pass  # it sets no status; judge_trace counts its messages
    elif name != "sleeptalk":
        if want["activations"] and not any(want["ability"] in t for t in said):
            problems.append(f"[message] no {want['ability']} message")
        if not want["activations"] and said:
            problems.append(f"[message] unexpected Ability message: {said}")
    elif kind == "definitive" and said:
        problems.append(f"[message] unexpected Ability message: {said}")

    hurt = (d, a) if trace and trace["contact_damage"] else (d,)
    check("hp", "HP of the other battlers over the move", [hp1[b] for b in range(4) if b not in hurt],
          [hp0[b] for b in range(4) if b not in hurt])
    if trace:
        problems += judge_trace(kind, want, seen, messages, hp0, hp1)
    elif not 0 < hp1[d] < hp0[d]:
        problems.append(f"[hp] defender HP {hp0[d]} -> {hp1[d]}")
    check("hp", "status at the measured turn's menu", [status_name(v) for v in menus[0][0:4]], list(want["before"]))
    if len(menus) == 2 and status1[d] not in ("psn", "brn"):  # both hurt at the end of the turn
        check("hp", "defender HP at the next menu", menus[1][4 + d], hp1[d])

    detail = (f"hits={len(hits)} a{a}={status0[a]}->{status1[a]} d{d}={status0[d]}->{status1[d]} "
              f"all={'/'.join(status1)} hp{d}={hp0[d]}->{hp1[d]} byte={byte} contact={len(contact)} "
              f"applied={len(applied)} random={len(randoms(seen, functions, '1'))}")
    return problems, detail


def judge_trace(kind, want, seen, messages, hp0, hp1):
    """The per-strike records of a follow-up case: HP, Substitute, guard, faint and replacement."""
    trace, a, d, hits = want["trace"], want["attacker"], want["defender"], want["hits"]
    index = 1 if kind == "definitive" else 0
    problems = []

    def check(tag, what, got, expected):
        if got != expected:
            problems.append(f"[{tag}] {what} {got}, wanted {expected}")

    points = [record[0] for record in seen["state"]]
    if points != ["strike"] * hits + ["final"]:
        return [f"[state] state points {points}, wanted {hits} strikes and the final effect command"]
    atk, dfn, substitute, bit, atk_status, def_status, rolls, flags = map(
        list, zip(*(numbers(record[1:]) for record in seen["state"])))

    check("state", "attacker HP", atk, list(trace["atk_hp"] or [hp0[a]] * (hits + 1)))
    if trace["def_hp"] == "holds":
        check("state", "holder HP behind the Substitute", dfn, [hp0[d]] * (hits + 1))
    elif trace["def_hp"] == "falls":
        if dfn[0] != hp0[d] or not all(x > y for x, y in zip(dfn, dfn[1:])) or dfn[-1] <= 0:
            problems.append(f"[state] holder HP {dfn} does not fall from {hp0[d]} on every strike")
    else:
        check("state", "holder HP", dfn, list(trace["def_hp"]))
    if trace["sub"] == "holds":
        # The holder was at full HP when it paid maxHP / 4.
        check("state", "Substitute HP before the first strike", substitute[0], (substitute[0] + hp0[d]) // 4)
        if not all(x > y for x, y in zip(substitute, substitute[1:])) or substitute[-1] <= 0:
            problems.append(f"[state] Substitute HP {substitute} does not fall on every strike and survive")
    else:
        check("state", "Substitute HP", substitute, list(trace["sub"] or [0] * (hits + 1)))
    check("state", "Substitute flag", bit, [int(hp > 0) for hp in substitute])
    check("state", "Ability rolls before each point", rolls, list(trace["rolls"]))
    # A contact status lands on the last strike; nothing reaches the holder before the final effect command.
    wanted = want["fixed"] if index else want["stock"]
    check("state", "attacker status by point", [status_name(v) for v in atk_status], ["-"] * hits + [wanted[a]])
    check("state", "holder status by point", [status_name(v) for v in def_status], ["-"] * (hits + 1))
    check("guard", "battle flags at the strikes", [f & (LINK | MULTI) for f in flags[:-1]], [0] * hits)
    check("guard", "battle flags at the final effect command", flags[-1], trace["bits"])

    applied = [numbers(record) for record in seen["damage"]]
    struck = [record for record in applied if record[0] == 0]
    check("damage", "HP and Substitute HP at each strike's damage",
          [(passive, hp, sub) for _, _, passive, hp, sub in struck],
          [(0, dfn[i], substitute[i]) for i in range(hits)])
    for i, (_, amount, *_) in enumerate(struck[:hits]):
        shielded = substitute[i] > 0
        after = (dfn[i], max(substitute[i] - amount, 0)) if shielded else (max(dfn[i] - amount, 0), 0)
        check("damage", f"holder and Substitute HP after strike {i + 1}", (dfn[i + 1], substitute[i + 1]), after)
    contact = [(amount, passive, hp) for role, amount, passive, hp, _ in applied if role == 1]
    check("damage", "contact damage to the attacker", contact,
          [(trace["contact_damage"], 1, atk[i]) for i in range(hits)] if trace["contact_damage"] else [])

    guard = [numbers(record) for record in seen["guard"]]
    during = [record for record in guard if not record[3]]
    check("guard", "effect byte at each strike's immunity check", [r[1] for r in during],
          list(trace["guard"][index]))
    check("guard", "battle flags at every immunity check", sorted({r[0] for r in guard}), [trace["bits"]])
    if not all(record[2] for record in during):
        problems.append("[guard] a strike's immunity check ran with no multi-hit counter")
    if [record[1] for record in guard if record[3]] != [0]:
        problems.append("[guard] wanted one immunity check after the final effect command, with no byte")

    faints = [numbers(record) for record in seen["faint"]]
    if trace["faint"] is None:
        check("faint", "faint records", faints, [])
    else:
        role, finals = trace["faint"]
        check("faint", "fainting battler, strikes before it and final effect commands before it",
              [(r[0], r[3], r[4]) for r in faints], [(role, hits, finals)])
        for record in faints[:1]:
            gone, left = (record[2], record[1]) if role == 0 else (record[1], record[2])
            if gone != 0 or left <= 0:
                problems.append(f"[faint] HP at the faint: attacker {record[1]}, holder {record[2]}")
    replaced = [numbers(record) for record in seen["replaced"]]
    # A faint is handled before the action finishes (HandleAction_TryFinish), so after
    # an attacker knockout the "after" record already describes the bench Pokemon. The
    # knocked out attacker's 0 HP is in the final state and faint records.
    left = atk[-1] if trace["ending"] != "replace" else replaced[0][1] if replaced else None
    check("hp", "attacker slot and holder HP after the move", (hp1[a], hp1[d]), (left, dfn[-1]))

    for text, count in trace["said"]:
        check("message", f"messages saying {text!r}", sum(text in m for m in messages), count)
    if trace["ending"] == "replace":
        if len(replaced) != 1 or replaced[0][0] != SNORLAX or replaced[0][1] <= 0:
            problems.append(f"[replaced] wanted the bench Snorlax at the next menu: {replaced}")
        elif replaced[0][1] != int(seen["menu"][1][4 + a]):
            problems.append(f"[replaced] the replacement has {replaced[0][1]} HP, "
                            f"the next menu shows {seen['menu'][1][4 + a]}")
    else:
        check("replaced", "replacement records", replaced, [])
    return problems + order_faults(want, seen)


def order_faults(want, seen):
    """The knockout cases, judged by where each record is in the raw log.

    A defender's faint follows the final effect command and ends the battle. An
    attacker knocked out by Rough Skin faints before the final effect command,
    and its replacement is recorded with the next action menu.
    """
    if not want["trace"]["faint"] or len(seen["faint"]) != 1:
        return []  # no knockout here, or judge_trace has reported the faint records
    role = want["trace"]["faint"][0]
    tag = "ko-order" if role == 0 else "replacement-order"
    records = seen["order"]
    problems = []

    def lines(kind):
        return [number for number, k, _ in records if k == kind]

    def require(chain):
        """Each (name, line) pair must come after the one before it."""
        for (first, at), (then, later) in zip(chain, chain[1:]):
            if at >= later:
                problems.append(f"[{tag}] {then} (line {later}) does not follow {first} (line {at})")

    faint, = lines("faint")
    counts = seen["faint"][0][3:5]
    for name, kind, recorded in (("strikes", "hit", counts[0]), ("final effect commands", "final", counts[1])):
        preceding = sum(number < faint for number in lines(kind))
        if preceding != int(recorded):
            problems.append(f"[{tag}] the faint record at line {faint} counts {recorded} {name}, "
                            f"but {preceding} {kind} records precede it")

    before, hits, final = lines("before"), lines("hit"), lines("final")
    after, menus, ends = lines("after"), lines("menu"), lines("end")
    if not (before and hits and final and after and ends):
        return problems + [f"[{tag}] records needed to order the knockout are missing"]
    attack = [("the measured attack", before[0]), ("the last strike", hits[-1])]
    if role == 0:
        require(attack + [("the final effect command", final[0]), ("the defender's faint", faint),
                          ("the after record", after[0]), ("the battle ending", ends[0])])
        return problems
    require(attack + [("the attacker's faint", faint), ("the final effect command", final[0]),
                      ("the after record", after[0])])
    hurt = [number for number, k, fields in records if k == "damage" and fields[0] == "1"]
    if hurt:
        require([("the last contact damage", hurt[-1]), ("the attacker's faint", faint)])
    replaced = lines("replaced")
    if len(replaced) == 1 and len(menus) == 2:
        require([("the measured attack", before[0]), ("the replacement", replaced[0])])
        require([("the attacker's faint", faint), ("the after record", after[0]), ("the next action menu", menus[1]),
                 ("the replacement", replaced[0]), ("the battle ending", ends[0])])
        kinds = [k for _, k, _ in records]
        at = kinds.index("replaced")
        if at == 0 or records[at - 1][:2] != (menus[1], "menu"):
            problems.append(f"[{tag}] the replacement (line {replaced[0]}) is not recorded with "
                            f"the next action menu (line {menus[1]})")
    return problems


def compare(name, seen, functions, stock, stock_functions):
    """Definitive against retail 1.1 in the same case."""
    if stock is None:
        return ["[compare] not run: the retail result for this case is missing or invalid"]
    if seen is None or seen["malformed"] or any(len(seen[k]) != 1 for k in ("before", "after", "final")):
        return []  # judge() has already said what is wrong with this log
    want, d = CASES[name], CASES[name]["defender"]
    problems = []

    def same(what, ours, theirs):
        if ours != theirs:
            problems.append(f"[compare] {what} differs from retail: {ours} vs {theirs}")

    same("state before the move", seen["before"], stock["before"])
    same("each hit", seen["hit"], stock["hit"])
    same("HP after the move", seen["after"][0][4:], stock["after"][0][4:])
    for record in ("state", "damage", "faint", "replaced"):
        same(f"{record} records", seen[record], stock[record])
    # The guard's effect byte is what differs; its flags, counter and order must not.
    same("immunity checks", [r[:1] + r[2:] for r in seen["guard"]], [r[:1] + r[2:] for r in stock["guard"]])
    ours, theirs = randoms(seen, functions, "1"), randoms(stock, stock_functions, "1")
    mine, retail = move_messages(seen), move_messages(stock)
    if want["fixed"] != want["stock"]:
        # Retail shows the extra status on the defender: one message more, and for
        # sleep one more Random() for its turn count.
        expected = list(theirs)
        if want["stock"][d] == "slp" and expected[-1:] == [("1", "SetMoveEffect")]:
            expected.pop()
        same("Random() callers during the move", ours, expected)
        if not any(retail[:i] + retail[i + 1:] == mine for i in range(len(retail))):
            problems.append(f"[compare] messages are not retail minus one: {mine} vs {retail}")
    else:
        same("status after the move", seen["after"], stock["after"])
        same("Random() callers during the move", ours, theirs)
        same("messages", mine, retail)
    if want["link"]:
        same("effect command records", seen["final"], stock["final"])
        same("Random() callers over the whole battle", randoms(seen, functions), randoms(stock, stock_functions))
    return problems


def verdicts(roms, logs, functions, scenarios, report=True):
    """Judge every ROM's log. Returns {rom: {scenario: problems}}."""
    parsed = {rom: parse(logs.get(rom, "")) for rom in roms}
    stock, results = {}, {}
    for rom in roms:
        run, found = parsed[rom]
        kind = "definitive" if definitive(rom) else "stock"
        broken = list(run["errors"])
        extra = sorted(set(found) - set(scenarios))
        if extra:
            broken.append(f"[inventory] the log has unexpected cases: {', '.join(extra)}")
        names = functions.get(rom, [])
        results[rom] = {}
        for name in scenarios:
            seen = found.get(name)
            problems, detail = judge(kind, name, seen, names)
            version = version_of(rom)
            if kind == "stock":
                usable = not any(p.startswith(UNUSABLE) for p in broken + problems)
                stock[version, name] = (seen, names) if usable else (None, None)
            else:
                problems += compare(name, seen, names, *stock.get((version, name), (None, None)))
            results[rom][name] = broken + problems
            if report:
                verdict = "FAIL: " + "; ".join(broken + problems) if broken or problems else "PASS"
                print(f"{name:<19} {Path(rom).name}  {detail}  {verdict}", flush=True)
    return results


def totals(results):
    failed = 0
    for rom, cases in results.items():
        passed = sum(not problems for problems in cases.values())
        failed += len(cases) - passed
        print(f"{Path(rom).name}: {passed}/{len(cases)} passed")
    return failed


def edit_lines(lines, kind, change):
    return [edited for line in lines
            for edited in ([change(line.split("|"))] if line.startswith(kind + "|") else [line]) if edited is not None]


def edit_nth(lines, kind, index, change):
    """Applies change to one record of a kind, counted from the start or, negative, the end."""
    at = [i for i, line in enumerate(lines) if line.startswith(kind + "|")]
    if not -len(at) <= index < len(at):
        return lines
    fields = lines[at[index]].split("|")
    return lines[:at[index]] + ["|".join(change(fields))] + lines[at[index] + 1:]


def put(field, value):
    def change(fields):
        fields[field] = str(value(fields[field]) if callable(value) else value)
        return fields
    return change


def followup_controls(want):
    """Edits that remove or contradict the knockout, Substitute or guard evidence."""
    trace = want["trace"]

    def without(kind):
        return lambda ls: edit_lines(ls, kind, lambda f: None)

    def nth(kind, index, field, value):
        return lambda ls: edit_nth(ls, kind, index, put(field, value))

    up = lambda value: int(value) + 1

    def unchanged(lines):
        """The second strike finds the Substitute with the HP the first one found."""
        before = next(line for line in lines if line.startswith("state|")).split("|")[4]
        return edit_nth(lines, "state", 1, put(4, before))
    listed = [("no-state-records", "state", without("state")), ("no-guard-records", "guard", without("guard")),
              ("guard-byte", "guard", nth("guard", -2, 2, up)),
              ("guard-flags", "guard", lambda ls: edit_lines(ls, "guard", lambda f: "|".join(put(1, up)(f)))),
              ("no-damage-records", "damage", without("damage"))]
    if want["byte"] and want["byte"][0] != want["byte"][1]:
        listed.append(("pending-byte-left", "byte", nth("final", 0, 1, want["byte"][0])))
    if trace["faint"]:
        listed += [("no-faint-record", "faint", without("faint")),
                   ("fainted-side-kept-hp", "state", nth("state", -1, 3 if trace["faint"][0] == 0 else 2, 1))]
    if trace["contact_damage"]:
        listed += [("no-contact-damage", "damage", lambda ls: [l for l in ls if not l.startswith("damage|1|")]),
                   ("extra-strike", "hits", lambda ls: ls + [l for l in ls if l.startswith("hit|")][-1:]),
                   ("no-replacement", "replaced", without("replaced"))]
    if trace["sub"]:
        listed += [("holder-hit-through-substitute", "state", nth("state", 1, 3, lambda v: int(v) - 1)),
                   ("substitute-hp-unchanged", "state", unchanged),
                   ("roll-while-substituted", "state", nth("state", 1, 8, up))]
    for text, count in trace["said"]:
        if count and text.startswith("SUBSTITUTE"):
            listed.append((f"no-{text.split()[1]}-message", "message",
                           lambda ls, text=text: [l for l in ls if text not in l]))
    return listed


def controls(name):
    """(label, intended tag, edit of one case's log lines) for a Definitive log."""
    want = CASES[name]
    a, d = want["attacker"], want["defender"]
    listed = []
    if want["fixed"][d] == "-":
        status = STATUS_VALUE.get(want["fixed"][a]) or STATUS_VALUE["par"]

        def on_defender(fields):
            fields[1 + d] = str(status)
            return "|".join(fields)
        listed.append(("status-on-defender", "defender-status", lambda ls: edit_lines(ls, "after", on_defender)))

    def swap(fields):
        fields[1], fields[2] = fields[2], fields[1]
        return "|".join(fields)

    def swap_final(fields):
        fields[4], fields[5] = fields[5], fields[4]
        return "|".join(fields)

    def swapped(lines):
        for kind in ("called", "hit", "effect"):
            lines = edit_lines(lines, kind, swap)
        return edit_lines(lines, "final", swap_final)
    listed.append(("swapped-battlers", "identity", swapped))
    if "called" in want:
        listed.append(("no-called-record", "called-record", lambda ls: edit_lines(ls, "called", lambda f: None)))
    listed.append(("no-after-record", "incomplete", lambda ls: edit_lines(ls, "after", lambda f: None)))
    if "trace" in want:
        listed += followup_controls(want)
    return listed


def run_controls(roms, logs, functions, scenarios, out, results=None):
    """Every edit of an accepted Definitive log must be rejected for its reason.

    With results from verdicts(), a case is edited only if it passed unchanged
    on both the Definitive ROM and its retail control.
    """
    accepted = rejected = 0
    failures = []
    stock = {}
    for rom in roms:
        _, found = parse(logs[rom])
        if not definitive(rom):
            for name in scenarios:
                stock[version_of(rom), name] = found.get(name), functions[rom]
            continue
        head, blocks = split_log(logs[rom])
        for name in scenarios:
            if results and (results[rom][name] or any(
                    results[other][name] for other in roms
                    if not definitive(other) and version_of(other) == version_of(rom))):
                print(f"control {Path(rom).name} {name}: skipped, the unchanged case does not pass")
                continue
            edits = controls(name) + [("no-done-marker", "incomplete", None)]
            for label, tag, edit in edits:
                lines = head + (edit(blocks[name]) if edit else blocks[name]) + (["done|1"] if edit else [])
                if edit and lines == head + blocks[name] + ["done|1"]:
                    failures.append(f"{Path(rom).name} {name} {label}: the edit changed nothing")
                    continue
                path = out / f"{Path(rom).name}-{name}-{label}.log"
                path.write_text("\n".join(lines) + "\n")
                run, edited = parse(path.read_text())
                problems, _ = judge("definitive", name, edited.get(name), functions[rom])
                problems = run["errors"] + problems
                problems += compare(name, edited.get(name), functions[rom],
                                    *stock.get((version_of(rom), name), (None, None)))
                accepted += 1
                intended = [p for p in problems if p.startswith(f"[{tag}]")]
                if intended:
                    rejected += 1
                    print(f"control {Path(rom).name} {name} {label}: rejected: {intended[0]}")
                else:
                    failures.append(f"{Path(rom).name} {name} {label}: wanted [{tag}], got {problems}")
    for failure in failures:
        print(f"CONTROL FAIL: {failure}")
    print(f"controls: {rejected}/{accepted} edited logs rejected for the intended reason")
    return len(failures) + (accepted == 0)


BUILD_INPUTS = ["src", "include", "data", "asm", "constants", "graphics", "sound", "Makefile", "*.mk", "ld_script*",
                "sym_*"]


STALL = 120  # seconds with no new log line before the emulator is ended


def git(*words):
    return subprocess.run(["git", "-C", str(REPO), *words], check=True, capture_output=True, text=True).stdout.strip()


def launch(args, work, rom, stub, table, functions):
    folder = work / f"run-{Path(rom).name}"
    folder.mkdir()
    path = Path(shutil.copy(f"{rom_path(args, rom)}.gba", folder))
    log, script = folder / "run.log", folder / "autorun.lua"
    pair = lambda name: "{%d,%d}" % function_range(functions, table[name])
    cfg = (f"local CFG = {{log=[[{log}]], dir=[[{folder.as_posix()}]], inverse={INVERSE}, "
           f"stub={{{','.join(map(str, stub))}}}, "
           f"sym={{{','.join(f'{k}={v}' for k, v in table.items())}}}, "
           f"vblank={{{pair('VBlankIntr')},{pair('VBlankCB_Battle')}}}, "
           f"sites={{{','.join(f'{name}={pair(name)}' for name in SITES)}}}, "
           f"moveend={pair('Cmd_moveend')}, "
           f"scenarios={{{','.join(repr(s) for s in args.scenarios)}}}}}\n")
    script.write_text(cfg + (HERE / "multistrike_test.lua").read_text())
    settings = Path(args.mgba).parent / "qt.ini"
    saved = settings.read_bytes() if settings.exists() else None
    try:
        settings.write_text(autorun_entry(script))
        command = [args.mgba]
        for option in ("videoSync=0", "audioSync=0", "mute=1", "fpsTarget=600"):
            command += ["-C", option]
        process = subprocess.Popen(command + [str(path)])
        print(f"mGBA pid {process.pid}: {Path(rom).name}", flush=True)
        try:
            deadline = time.time() + args.timeout
            grew, size = time.time(), -1
            while time.time() < deadline and process.poll() is None:
                text = log.read_text(errors="replace") if log.exists() else ""
                if "\ndone|" in text:
                    break
                if len(text) != size:
                    grew, size = time.time(), len(text)
                # A script that never loaded, or stopped writing, would hold the run.
                if time.time() - grew > (args.stall if text else args.startup):
                    print(f"{Path(rom).name}: the log stopped; ending this run", flush=True)
                    break
                time.sleep(1)
        finally:
            if process.poll() is None:
                process.kill()  # only the mGBA process started here
                process.wait()
            print(f"mGBA pid {process.pid} has exited", flush=True)
    finally:
        if saved is None:
            settings.unlink(missing_ok=True)
        else:
            settings.write_bytes(saved)
    path.unlink()  # the archive records its hash
    return log.read_text(errors="replace") if log.exists() else ""


def private_mgba(args, work):
    """A portable copy of mGBA, so its settings are this run's own."""
    target = work / "mgba"
    target.mkdir()
    shutil.copy(Path(args.mgba_install) / "mGBA.exe", target / "mGBA.exe")
    (target / "portable.ini").write_bytes(b"")
    return str(target / "mGBA.exe")


def copy_roms(args, work):
    """Copy the pairs into the work folder and use the copies from then on."""
    target = work / "roms"
    target.mkdir()
    copied = []
    for rom in args.roms:
        source, name = rom_path(args, rom), Path(rom).name
        if name in copied:
            sys.exit(f"two ROMs are named {name}")
        for suffix in (".gba", ".elf"):
            shutil.copy(f"{source}{suffix}", target / f"{name}{suffix}")
        copied.append(name)
    args.roms, args.rom_dir = copied, str(target)


def strict_json(text):
    def pairs(items):
        repeated = sorted(key for key, count in collections.Counter(k for k, _ in items).items() if count > 1)
        if repeated:
            raise ValueError(f"repeated keys: {', '.join(repeated)}")
        return dict(items)
    return json.loads(text, object_pairs_hook=pairs)


def inventory_faults(what, got, wanted):
    """A recorded list must name every wanted entry once and nothing else."""
    if not isinstance(got, list) or not all(isinstance(entry, str) for entry in got):
        return [f"[inventory] {what} is not a list of names"]
    faults = []
    for label, entries in (("repeats", sorted(e for e, n in collections.Counter(got).items() if n > 1)),
                           ("lacks", [e for e in wanted if e not in got]),
                           ("has unexpected", sorted(set(got) - set(wanted)))):
        if entries:
            shown = ", ".join(entries[:5]) + (f" and {len(entries) - 5} more" if len(entries) > 5 else "")
            faults.append(f"[inventory] {what} {label}: {shown}")
    return faults


def planned_verdicts(plan):
    """The "rom/case" keys of the plan's live multistrike steps."""
    keys = []
    for step in plan["steps"]:
        command = [str(part).replace("\\", "/") for part in step["cmd"]]
        if step.get("verdicts") and "--replay" not in command \
                and any(part.endswith("tests/multistrike/run.py") for part in command):
            for key, wanted in step["verdicts"]["expected"].items():
                if wanted != "PASS":
                    raise ValueError(f"{key} is planned as {wanted}")
                keys.append(key)
    return keys


def read_archive(archive, plan, roms):
    """The archived files replay() judges, as bytes; None for a missing one."""
    paths = {"manifest.json": archive / "manifest.json", "expected.json": archive / "expected.json",
             "plan.json": plan}
    for rom in roms:
        for name in ("run.log", "functions.json"):
            paths[f"run-{rom}/{name}"] = archive / f"run-{rom}" / name
    return {key: path.read_bytes() if path.is_file() else None for key, path in paths.items()}


def check_archive(files, roms, scenarios):
    """(problems, logs, functions) of an archive that should hold these ROMs and cases."""
    problems = []

    def load(key):
        if files.get(key) is None:
            problems.append(f"[archive] {key} is missing")
            return None
        try:
            return strict_json(files[key].decode("utf-8"))
        except ValueError as error:
            problems.append(f"[inventory] {key} cannot be used: {error}")
            return None

    manifest = load("manifest.json")
    manifest = manifest if isinstance(manifest, dict) else {}
    listed = manifest.get("roms") if isinstance(manifest.get("roms"), dict) else {}
    if manifest:
        problems += inventory_faults("manifest case list", manifest.get("scenarios"), scenarios)
        problems += inventory_faults("manifest ROM list", list(listed), roms)
        if not manifest.get("finished"):
            problems.append("[archive] the archived run did not finish")

    recorded = load("expected.json")
    if recorded is not None:
        recorded = recorded if isinstance(recorded, dict) else {}
        problems += inventory_faults("expected.json case list", list(recorded), scenarios)
        for name in scenarios:
            if name in recorded and recorded[name] != json.loads(json.dumps(CASES[name])):
                problems.append(f"[inventory] {name}: the recorded expectation differs from the tracked case")

    plan = load("plan.json")
    if plan is not None:
        try:
            keys = planned_verdicts(plan)
        except (KeyError, TypeError, AttributeError, ValueError) as error:
            problems.append(f"[inventory] the run plan cannot be used: {error!r}")
        else:
            problems += inventory_faults("run plan verdict list", keys,
                                         [f"{rom}/{name}" for rom in roms for name in scenarios])

    logs, functions = {}, {}
    for rom in roms:
        log, names = files.get(f"run-{rom}/run.log"), load(f"run-{rom}/functions.json")
        entry = listed.get(rom)
        if log is None:
            problems.append(f"[archive] {rom}: run.log is missing")
        elif not isinstance(entry, dict) or "log_sha256" not in entry:
            problems.append(f"[archive] {rom}: the manifest records no log hash")
        elif hashlib.sha256(log).hexdigest() != entry["log_sha256"]:
            problems.append(f"[archive] {rom}: run.log does not match the manifest")
        elif not (isinstance(names, list) and names and all(
                isinstance(n, list) and len(n) == 2 and isinstance(n[0], int) and isinstance(n[1], str)
                for n in names)):
            problems.append(f"[archive] {rom}: functions.json is not a function table")
        else:
            logs[rom], functions[rom] = log.decode("utf-8", errors="replace"), names
    return problems, logs, functions


def altered_archives(files, roms, scenarios):
    """(label, altered files, intended archive problem, intended failing verdicts)."""
    first = scenarios[0]

    def changed(key, value):
        return {**files, key: value}

    def rewritten(key, edit):
        value = json.loads(files[key])
        edit(value)
        return changed(key, json.dumps(value, indent=1).encode())

    def with_log(rom, lines):
        data = ("\n".join(lines) + "\n").encode()
        manifest = json.loads(files["manifest.json"])
        manifest["roms"][rom]["log_sha256"] = hashlib.sha256(data).hexdigest()
        return {**files, f"run-{rom}/run.log": data, "manifest.json": json.dumps(manifest, indent=1).encode()}

    def every(rom):
        return [(rom, name) for name in scenarios]

    yield ("cases-shortened", rewritten("manifest.json", lambda m: m["scenarios"].pop()),
           "manifest case list lacks", {})
    yield ("cases-repeated", rewritten("manifest.json", lambda m: m["scenarios"].append(first)),
           "manifest case list repeats", {})
    yield ("cases-unknown", rewritten("manifest.json", lambda m: m["scenarios"].append("no-such-case")),
           "manifest case list has unexpected", {})

    for version in ("firered", "leafgreen"):
        pair = [rom for rom in roms if version_of(rom) == version]
        retail = [rom for rom in pair if not definitive(rom)]
        fixed = [rom for rom in pair if definitive(rom)]
        if not retail or not fixed:
            continue
        retail, fixed = retail[0], fixed[0]
        key = f"{fixed}/{first}"

        plan = json.loads(files["plan.json"])
        for step in plan["steps"]:
            step.get("verdicts", {}).get("expected", {}).pop(key, None)
        yield (f"{version}-plan-shortened", changed("plan.json", json.dumps(plan).encode()),
               f"run plan verdict list lacks: {key}", {})
        text = files["plan.json"].decode()
        quoted = json.dumps(key)
        yield (f"{version}-plan-repeated",
               changed("plan.json", re.sub(re.escape(quoted) + r'(\s*:\s*)"PASS"',
                                           lambda m: f'{quoted}{m[1]}"PASS", {quoted}{m[1]}"PASS"', text,
                                           count=1).encode()),
               f"repeated keys: {key}", {})
        yield (f"{version}-rom-unlisted", rewritten("manifest.json", lambda m: m["roms"].pop(fixed)),
               "manifest ROM list lacks", {k: "[incomplete] the run has no done marker" for k in every(fixed)})
        yield (f"{version}-log-missing", changed(f"run-{fixed}/run.log", None), "run.log is missing",
               {k: "[incomplete] the run has no done marker" for k in every(fixed)})
        yield (f"{version}-log-unlisted-edit",
               changed(f"run-{fixed}/run.log", files[f"run-{fixed}/run.log"] + b"\n"),
               "does not match the manifest", {k: "[incomplete] the run has no done marker" for k in every(fixed)})

        head, blocks = split_log(files[f"run-{fixed}/run.log"].decode())
        body = [line for name in blocks for line in blocks[name]]
        yield (f"{version}-case-removed",
               with_log(fixed, head + [line for name in blocks if name != first for line in blocks[name]]
                        + ["done|1"]),
               None, {(fixed, first): "[incomplete] the case was not reached"})
        yield (f"{version}-case-repeated", with_log(fixed, head + body + blocks[first] + ["done|1"]),
               None, {k: "appears twice" for k in every(fixed)})

        for rom in (retail, fixed):
            lines = files[f"run-{rom}/run.log"].decode().splitlines()
            side = "retail" if rom == retail else "definitive"
            unpaired = "[compare] not run"

            def run_wide(reason):
                failing = {k: reason for k in every(rom)}
                if rom == retail:
                    failing.update({k: unpaired for k in every(fixed)})
                return failing

            def one_case(reason):
                failing = {(rom, first): reason}
                if rom == retail:
                    failing[fixed, first] = unpaired
                return failing

            without = [line for line in lines if line != "started|1"]
            yield (f"{version}-{side}-no-started", with_log(rom, without), None,
                   run_wide("[incomplete] the run has no started marker"))
            yield (f"{version}-{side}-late-started", with_log(rom, without[:1] + ["started|1"] + without[1:]),
                   None, run_wide("after the first case"))
            yield (f"{version}-{side}-done-0", with_log(rom, lines[:-1] + ["done|0"]), None,
                   run_wide("invalid done marker 'done|0'"))
            yield (f"{version}-{side}-two-done", with_log(rom, lines + ["done|1"]), None,
                   run_wide("the done marker appears 2 times"))
            yield (f"{version}-{side}-early-done", with_log(rom, lines[:-2] + ["done|1", lines[-2]]), None,
                   run_wide("is not the last record"))

            at = next(i for i, line in enumerate(lines) if line.startswith("hit|"))
            fields = lines[at].split("|")
            fields[-1] = "x" + fields[-1]
            yield (f"{version}-{side}-bad-hit", with_log(rom, lines[:at] + ["|".join(fields)] + lines[at + 1:]),
                   None, one_case(f"[malformed] hit record at line {at + 1}: field 5"))
            at = next(i for i, line in enumerate(lines) if line.startswith("after|"))
            cut = "|".join(lines[at].split("|")[:4])
            yield (f"{version}-{side}-truncated-after", with_log(rom, lines[:at] + [cut] + lines[at + 1:]),
                   None, one_case(f"[malformed] after record at line {at + 1}: 3 fields, wanted 8"))


def run_archive_controls(files, roms, scenarios, out):
    """The archive must pass unchanged, and each altered copy fail for its reason."""
    def judge_files(candidate):
        problems, logs, functions = check_archive(candidate, roms, scenarios)
        results = verdicts(roms, logs, functions, scenarios, report=False)
        return problems, {(rom, n): p for rom, cases in results.items() for n, p in cases.items() if p}

    problems, failing = judge_files(files)
    if problems or failing:
        print("archive controls: skipped, the unchanged archive does not pass")
        return 1
    total, failures = 0, []
    for label, candidate, wanted_problem, wanted in altered_archives(files, roms, scenarios):
        total += 1
        changes = [key for key in files if candidate[key] != files[key]]
        for key in changes:
            if candidate[key] is not None:
                (out / f"{label}--{key.replace('/', '--')}").write_bytes(candidate[key])
        problems, failing = judge_files(candidate)
        faults = []
        if not changes:
            faults.append("the edit changed nothing")
        if wanted_problem is None and problems:
            faults.append(f"unintended archive problems: {problems[:3]}")
        elif wanted_problem is not None and not any(wanted_problem in p for p in problems):
            faults.append(f"no archive problem saying {wanted_problem!r}: {problems[:3]}")
        if set(failing) != set(wanted):
            faults.append(f"failing verdicts differ: missing {sorted(set(wanted) - set(failing))[:3]}, "
                          f"extra {sorted(set(failing) - set(wanted))[:3]}")
        faults += [f"{key}: no {reason!r} in {failing[key][:3]}" for key, reason in wanted.items()
                   if key in failing and not any(reason in p for p in failing[key])][:3]
        if faults:
            failures.append(f"{label}: {'; '.join(faults)}")
        else:
            reason = wanted_problem or next(iter(wanted.values()))
            print(f"archive control {label}: rejected ({reason}; {len(failing)} verdicts fail)")
    for failure in failures:
        print(f"CONTROL FAIL: {failure}")
    print(f"archive controls: unchanged archive passes; {total - len(failures)}/{total} altered archives "
          "rejected for the intended reason")
    return len(failures) + (total == 0)


def sha256(data):
    return None if data is None else hashlib.sha256(data).hexdigest()


def evidence_name(run, key):
    """The checksum list's path of a read_archive() entry."""
    return f"fl1/{run}/{key}" if key == "plan.json" else f"fl1/{run}/work/{key}"


def evidence_digests(run, files, archive, pairs, roms):
    """{list path: SHA-256 of what is there, or None} of everything a verified replay relies on."""
    found = {evidence_name(run, key): sha256(data) for key, data in files.items()}
    for rom in roms:
        for extension in ("gba", "elf"):
            for name, path in ((f"fl1/{run}/work/roms/{rom}.{extension}", archive / "roms" / f"{rom}.{extension}"),
                               (f"{PAIRS}/{rom}.{extension}", pairs / f"{rom}.{extension}")):
                found[name] = sha256(path.read_bytes() if path.is_file() else None)
    return found


def load_checksums(path):
    """({list path: SHA-256}, problems). A list other than the pinned one records nothing."""
    try:
        data = Path(path).read_bytes()
    except OSError as error:
        return {}, [f"cannot read the checksum list {path}: {error.strerror}"]
    if sha256(data) != CHECKSUMS_SHA256:
        return {}, [f"{path} is not the recorded checksum list: SHA-256 {sha256(data)}, wanted {CHECKSUMS_SHA256}"]
    return {name: value for value, name in (line.split("  ", 1) for line in data.decode().splitlines())}, []


def identity_faults(recorded, found):
    """Why the files found are not the recorded evidence of this run, game and build."""
    faults = []
    for name, actual in found.items():
        wanted = recorded.get(name)
        if wanted is None:
            faults.append(f"{IDENTITY}no checksum entry for {name}")
        elif actual is None:
            faults.append(f"{IDENTITY}{name} is missing")
        elif actual != wanted:
            other = next((other for other, value in recorded.items() if value == actual), None)
            also = f"; it is the recorded {other}" if other else ""
            faults.append(f"{IDENTITY}{name} does not match the checksum list "
                          f"(SHA-256 {actual[:16]}, recorded {wanted[:16]}{also})")
    return faults


def identity_controls(run, recorded, files, found, archive, roms, out):
    """Swapped, missing and altered evidence and replaced lists must fail verification.

    Each control changes the bytes (or, for a ROM or ELF, the digest) that a
    verified replay would have read, and asks the replay's own checks.
    """
    total, failures = 0, []

    def expect(label, faults, changed, sources=()):
        """faults must name exactly the changed paths, and each source the files came from."""
        nonlocal total
        total += 1
        named = {name for name in found if any(f" {name} " in f + " " for f in faults)}
        wrong = [f"{name}: does not say it is the {source} evidence" for name, source in sources
                 if not any(f" {name} " in f and "it is the recorded " in f
                            and source in f.split("it is the recorded ", 1)[1] for f in faults)]
        if not changed:
            wrong.append("the control changed nothing")
        elif named != set(changed) or len(faults) != len(changed):
            wrong.append(f"wanted mismatches for {sorted(changed)[:3]}, got {faults[:3]}")
        if wrong:
            failures.append(f"{label}: {'; '.join(wrong[:3])}")
        else:
            print(f"identity control {label}: rejected ({len(faults)} mismatched; {faults[0]})")

    def verify(candidate_files, candidate_found):
        candidate_found = {**candidate_found,
                           **{evidence_name(run, key): sha256(data) for key, data in candidate_files.items()}}
        return identity_faults(recorded, candidate_found), [n for n in found if candidate_found[n] != found[n]]

    def swap(moves, parts):
        """Gives each (source, slot) ROM's evidence to the slot."""
        candidate, digests, sources = dict(files), dict(found), []
        for source, slot in moves:
            if parts == "rom":
                for extension in ("gba", "elf"):
                    for folder in (f"fl1/{run}/work/roms", PAIRS):
                        name = f"{folder}/{slot}.{extension}"
                        digests[name] = found[f"{folder}/{source}.{extension}"]
                        sources.append((name, f"/{source}.{extension}"))
                continue
            for part in ("run.log",) if parts == "log" else ("run.log", "functions.json"):
                candidate[f"run-{slot}/{part}"] = files[f"run-{source}/{part}"]
                sources.append((evidence_name(run, f"run-{slot}/{part}"), f"/run-{source}/{part}"))
        if parts == "log-table-manifest":
            manifest = json.loads(files["manifest.json"])
            for _, slot in moves:
                manifest["roms"][slot]["log_sha256"] = sha256(candidate[f"run-{slot}/run.log"])
            candidate["manifest.json"] = json.dumps(manifest, indent=1).encode()
        faults, changed = verify(candidate, digests)
        return faults, changed, sources, candidate, digests

    exchanges = []
    by_game = {game: [rom for rom in roms if version_of(rom) == game] for game in ("firered", "leafgreen")}
    for build in (False, True):
        pair = [rom for game in by_game.values() for rom in game if definitive(rom) == build]
        if len(pair) == 2:
            exchanges.append((f"firered-leafgreen-{'definitive' if build else 'retail'}", *pair))
    for game, pair in by_game.items():
        if len(pair) == 2 and definitive(pair[0]) != definitive(pair[1]):
            exchanges.append((f"{game}-retail-definitive", *sorted(pair, key=definitive)))

    replaced_list = None
    for label, one, two in exchanges:
        for parts in ("log", "log-table-manifest", "rom"):
            for way, moves in (("exchanged", [(two, one), (one, two)]), ("first-gets-second", [(two, one)]),
                               ("second-gets-first", [(one, two)])):
                faults, changed, sources, candidate, digests = swap(moves, parts)
                expect(f"{label} {parts} {way}", faults, changed, sources)
                if parts == "log-table-manifest" and replaced_list is None:
                    # A list made from the swapped files agrees with them, and is not the recorded one.
                    digests = {**digests, **{evidence_name(run, k): sha256(v) for k, v in candidate.items()}}
                    replaced_list = "".join(f"{value}  {name}\n" for name, value in sorted(digests.items()))

    for name in found:
        short = name.replace("/", "--")
        for what, value in (("missing", None), ("altered", sha256(f"altered {name}".encode()))):
            faults, changed = identity_faults(recorded, {**found, name: value}), [name]
            expect(f"{what} {short}", faults, changed)

    sibling = next((other for other in PINNED_RUNS.values() if other != run), None)
    folder = archive.parent.parent / sibling / "work"
    for key in ["manifest.json"] + [f"run-{rom}/run.log" for rom in roms]:
        if not (folder / key).is_file():
            print(f"identity control other-run {key}: skipped, no {sibling} beside this run")
            continue
        faults, changed = verify({**files, key: (folder / key).read_bytes()}, found)
        expect(f"other-run {key.replace('/', '--')}", faults, changed,
               [(evidence_name(run, key), f"fl1/{sibling}/")])

    pinned = CHECKSUMS.read_bytes()
    lists = {"replaced-from-swapped-files": replaced_list and replaced_list.encode(),
             "one-line-removed": b"".join(pinned.splitlines(True)[1:]),
             "line-endings-converted": pinned.replace(b"\n", b"\r\n"), "missing": None}
    for label, data in lists.items():
        if label == "replaced-from-swapped-files" and data is None:
            continue
        total += 1
        path = out / f"checksums-{label}.sha256"
        if data is not None:
            path.write_bytes(data)
        entries, problems = load_checksums(path)
        if entries or not problems:
            failures.append(f"list {label}: accepted")
        else:
            print(f"identity control list {label}: rejected ({problems[0]})")

    for failure in failures:
        print(f"CONTROL FAIL: {failure}")
    print(f"identity controls: {total - len(failures)}/{total} rejected for an identity mismatch")
    return len(failures) + (total == 0)


def order_controls(args, files, roms, scenarios, out):
    """Move one record, then replay the copy through the gameplay judge.

    The copy is replayed --unpinned with its new log hash recorded, so only the
    order can be at fault: that replay must exit nonzero, fail the edited case
    alone for the order reason and pass every other case.
    """
    total, failures = 0, []
    cases = [name for name in scenarios if CASES[name].get("trace", {}).get("faint")]
    for rom in roms:
        for name in cases:
            if CASES[name]["trace"]["faint"][0] == 0:
                label, tag, kind, anchor = "faint-before-final", "ko-order", "faint|", "final|"
            else:
                label, tag, kind, anchor = "replacement-before-attack", "replacement-order", "replaced|", "before|"
            lines = files[f"run-{rom}/run.log"].decode().splitlines()
            start = lines.index(f"scenario|{name}")
            moved = next(i for i in range(start, len(lines)) if lines[i].startswith(kind))
            target = next(i for i in range(start, len(lines)) if lines[i].startswith(anchor))
            edited = list(lines)
            edited.insert(target, edited.pop(moved))
            total += 1
            full = f"{Path(rom).name} {name} {label}"
            if target >= moved or sorted(edited) != sorted(lines):
                failures.append(f"{full}: the edit did not only move the record earlier")
                continue
            data = ("\n".join(edited) + "\n").encode()
            manifest = json.loads(files["manifest.json"])
            manifest["roms"][rom]["log_sha256"] = sha256(data)
            work = out / f"order-{Path(rom).name}-{name}-{label}" / "work"
            for key, content in {**files, f"run-{rom}/run.log": data,
                                 "manifest.json": json.dumps(manifest, indent=1).encode()}.items():
                path = work.parent / key if key == "plan.json" else work / key
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(content)
            command = [sys.executable, "-B", str(HERE / "run.py"), "--replay", str(work), "--unpinned",
                       "--no-controls", "--matrix", args.matrix]
            if args.roms:
                command += ["--roms", *args.roms, "--scenarios", *args.scenarios]
            done = subprocess.run(command, capture_output=True, text=True)
            verdict_lines = [line for line in done.stdout.splitlines() if line.startswith(tuple(CASES))]
            failing = {(line.split()[1], line.split()[0]): line.split("  FAIL: ", 1)[1]
                       for line in verdict_lines if "  FAIL: " in line}
            passed = sum(line.endswith("  PASS") for line in verdict_lines)
            reasons = failing.get((Path(rom).name, name), "")
            others = len(roms) * len(scenarios) - 1
            if done.returncode and set(failing) == {(Path(rom).name, name)} and passed == others \
                    and all(reason.startswith(f"[{tag}]") for reason in reasons.split("; ")):
                print(f"order control {full}: rejected (exit {done.returncode}, {passed} other verdicts pass): "
                      f"{reasons}")
            else:
                failures.append(f"{full}: exit {done.returncode}, {passed}/{others} other verdicts pass, "
                                f"failing {dict(list(failing.items())[:3])} {done.stderr[-300:]}")
    for failure in failures:
        print(f"CONTROL FAIL: {failure}")
    if cases:
        print(f"order controls: {total - len(failures)}/{total} reordered logs rejected for the intended reason")
    return len(failures)


def selection(args):
    """The ROMs and cases a replay must find."""
    if bool(args.roms) != bool(args.scenarios):
        sys.exit("to replay a partial run, name both its --roms and its --scenarios")
    roms = [Path(rom).name for rom in args.roms or DEFAULT_ROMS]
    return roms, args.scenarios or MATRICES[args.matrix]


def replay(args):
    archive = Path(args.replay).resolve()
    roms, scenarios = selection(args)
    files = read_archive(archive, Path(args.plan).resolve() if args.plan else archive.parent / "plan.json", roms)
    with tempfile.TemporaryDirectory() as temporary:
        out = Path(args.controls_out or temporary).resolve()
        if out.exists() and any(out.iterdir()):
            sys.exit(f"{out} is not empty")
        if out == archive or archive in out.parents:
            sys.exit("--controls-out must be outside the archive")
        out.mkdir(parents=True, exist_ok=True)
        if args.unpinned:
            label = "UNPINNED: nothing is checked against a checksum list; this is not archived evidence"
        else:
            run = PINNED_RUNS[args.matrix]
            pairs = Path(args.rom_dir).resolve() if args.rom_dir else archive.parent.parent.parent / PAIRS
            found = evidence_digests(run, files, archive, pairs, roms)
            path = Path(args.checksums or CHECKSUMS).resolve()
            recorded, problems = load_checksums(path)
            problems = problems or identity_faults(recorded, found)
            if problems:
                for problem in problems:
                    print(f"EVIDENCE FAIL: {problem}")
                print("verified replay rejected: nothing was judged")
                sys.exit(1)
            label = f"VERIFIED: {len(found)} files match {path} as the {args.matrix} evidence of {run}"
        print(label)
        problems, logs, functions = check_archive(files, roms, scenarios)
        for problem in problems:
            print(f"ARCHIVE FAIL: {problem}")
        print(f"replaying {archive}: {len(scenarios)} cases on {len(roms)} ROMs; {len(logs)} logs usable")
        results = verdicts(roms, logs, functions, scenarios)
        failed = len(problems) + totals(results)
        if not args.no_controls:
            readable = [rom for rom in roms if rom in logs]
            failed += run_controls(readable, logs, functions, scenarios, out, results)
            failed += run_archive_controls(files, roms, scenarios, out)
            if problems or any(found_problems for cases in results.values() for found_problems in cases.values()):
                print("order controls: skipped, the unchanged archive does not pass")
            else:
                failed += order_controls(args, files, roms, scenarios, out)
            if not args.unpinned:
                failed += identity_controls(run, recorded, files, found, archive, roms, out)
        print(label)
    sys.exit(1 if failed else 0)


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--mgba-install", default=r"C:\mGBA-0.11.0")
    parser.add_argument("--msys", default=r"C:\msys64")
    parser.add_argument("--rom-dir", help="folder holding the .gba and .elf files, only read; default: this checkout, "
                        "or for a verified replay the archive's shared pairs")
    parser.add_argument("--base", default="e292a98189f3f8da873d5d014653374d1073476a",
                        help="revision the ROMs were built from; the build inputs here must match it")
    parser.add_argument("--workdir", help="new or empty; must be outside %%TEMP%%, or mGBA stops on a warning")
    parser.add_argument("--roms", nargs="+", help="each retail ROM must come before the builds compared with it; "
                        "default: retail 1.1 and Definitive, FireRed and LeafGreen")
    parser.add_argument("--matrix", default="contact", choices=list(MATRICES), help="the cases to run or require")
    parser.add_argument("--scenarios", nargs="+", choices=list(CASES), help="a partial run, in place of --matrix")
    parser.add_argument("--timeout", type=int, default=1800, help="seconds per mGBA run")
    parser.add_argument("--startup", type=int, default=90, help="seconds for the script to start logging")
    parser.add_argument("--stall", type=int, default=STALL, help="seconds the log may stay unchanged")
    parser.add_argument("--preflight", action="store_true")
    parser.add_argument("--replay", metavar="ARCHIVE")
    parser.add_argument("--plan", help="the run plan of a replayed archive; default: plan.json beside it")
    parser.add_argument("--controls-out", help="keep the edited files here (new or empty)")
    pinning = parser.add_mutually_exclusive_group()
    pinning.add_argument("--unpinned", action="store_true", help="replay fresh output without the checksum list")
    pinning.add_argument("--checksums", help="a copy of the tracked checksum list to verify a replay with")
    parser.add_argument("--no-controls", action="store_true", help="replay: judge only")
    args = parser.parse_args()
    if not args.replay and (args.unpinned or args.checksums or args.no_controls):
        parser.error("--unpinned, --checksums and --no-controls go with --replay")

    for option in ("roms", "scenarios"):
        named = [Path(value).name for value in getattr(args, option) or []]
        if len(set(named)) != len(named):
            sys.exit(f"--{option} names an entry twice")
    if args.replay:
        replay(args)
    args.rom_dir = args.rom_dir or str(REPO)
    args.roms = args.roms or list(DEFAULT_ROMS)
    args.scenarios = args.scenarios or list(MATRICES[args.matrix])
    if args.preflight:
        for rom in args.roms:
            print(rom, json.dumps(preflight(args, rom)))
        return
    work = Path(args.workdir or REPO / "build" / "multistrike-followup" / time.strftime("run-%Y%m%d-%H%M%S"))
    work = work.resolve()
    if work.exists() and any(work.iterdir()):
        sys.exit(f"{work} is not empty")
    changed = git("status", "--porcelain", "--", *BUILD_INPUTS) or git("diff", "--stat", args.base, "--", *BUILD_INPUTS)
    if changed:
        sys.exit(f"the build inputs differ from {args.base}:\n{changed}")
    work.mkdir(parents=True, exist_ok=True)
    args.mgba = private_mgba(args, work)
    copy_roms(args, work)
    stub = build_stub(args, work)
    if struct.pack("<I", MAILBOX) not in stub or struct.pack("<I", STUB_GMAIN) not in stub:
        sys.exit("stub.s does not use the expected mailbox and gMain addresses")

    manifest = {
        "command": sys.argv, "started": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "revision": git("rev-parse", "HEAD"), "rom_base": args.base, "source_changes": git("status", "--short"),
        "mgba": args.mgba, "mgba_sha1": digest(args.mgba), "stub_size": len(stub), "scenarios": args.scenarios,
        "harness_sha1": {n: digest(HERE / n) for n in ("run.py", "multistrike_test.lua")},
        "roms": {rom: preflight(args, rom, len(stub)) for rom in args.roms},
    }
    (work / "expected.json").write_text(json.dumps({n: CASES[n] for n in args.scenarios}, indent=1))

    def save():
        (work / "manifest.json").write_text(json.dumps(manifest, indent=1))
    save()
    logs, functions = {}, {}
    for rom in args.roms:
        table, functions[rom] = symbols(args, rom)
        logs[rom] = launch(args, work, rom, stub, table, functions[rom])
        folder = work / f"run-{Path(rom).name}"
        (folder / "functions.json").write_text(json.dumps(functions[rom]))
        if (folder / "run.log").exists():
            manifest["roms"][rom]["log_sha256"] = digest(folder / "run.log", "sha256")
        save()
        if not logs[rom]:
            sys.exit(f"{rom}: the script never ran; stopping before the other ROMs")
    manifest["finished"] = time.strftime("%Y-%m-%dT%H:%M:%S")
    save()
    failed = totals(verdicts(args.roms, logs, functions, args.scenarios))
    print(f"archive: {work}")
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
