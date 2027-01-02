#!/usr/bin/env python3
"""Leftover data in a vacant slot: stock FireRed 1.1 against EarthBrown.

Build both first (make compare_firered_rev1; make fireleafdefinitive). Each case starts a
new game with no save file, so no existing save is read or written, fights a
double battle from the ordinary battle menus, and plays one more turn after the
move under test. The fixture and roll setup are described in
lightning_rod_test.lua.

Stock is the control and is expected to show the bug. Retail clears a fainted
battler's Ability while it handles Exp. Points, but skips that for a player
Pokemon whose party index matches a foe that already fainted. If that Pokemon
had Lightning Rod and has no replacement, its empty slot keeps drawing the foes'
Electric moves. EarthBrown must hit the living target there. Every other
Lightning Rod case, including the "link-*" ones, must match stock.

Other Abilities and the held item are left behind the same way. Each leftover
case is paired with a "-cleared" control where nothing is left behind: stock
must differ from its control, and EarthBrown must match it. "link-pressure"
handles the faint with the link flag set and must keep the retail behavior.

--replay judges the logs of an earlier run again, without an emulator:

    run.py --replay --workdir THAT_FOLDER --stock .../pokefirered_rev1 --fixed ...

It reads symbols from the ROMs' .elf files and writes nothing. The expected
cases come from the queue plan recorded beside the folder, or from --scenarios.
A log is judged only if its first record is its one "started|1" and its last
its one "done|1", it logs no "error" and every record has the fields the script
writes. With --checksums the replay is of archived evidence: the plan, the ROM
and ELF pair and each log must also match the recorded SHA-256 list.

To run the build from before the fix, keep its .gba and .elf in a folder and
pass its path without extension with --prefix. It must behave as stock does. The
default is used when the files exist:
    build/lightningrod-test/prefix/pokefireleafdefinitive_firered
"""
import argparse
import bisect
import collections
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

# Functions whose chance rolls the script decides.
SITES = """BattleAI_SetupAIData Cmd_metronome GetMoveTarget Cmd_critcalc Cmd_adjustnormaldamage Cmd_accuracycheck
Cmd_seteffectwithchance ShouldSwitchIfNaturalCure""".split()
SYMBOLS = SITES + """CB2_Overworld BattleMainCB2 gMain gPlayerParty gBattleMons gBattleTypeFlags gBattleStruct
gBattlerControllerFuncs HandleInputChooseMove HandleInputChooseTarget gDisplayedStringBattle gRngValue
gBattlerByTurnOrder gCurrentTurnActionNumber gCurrentMove gChosenMoveByBattler gBattlerTarget
gAbsentBattlerFlags gMultiUsePlayerCursor gTrainers gTrainerBattleOpponent_A HandleAction_UseMove
HandleAction_ActionFinished Cmd_attackcanceler GetBattlerTurnOrderNum AbilityBattleEffects
PrepareBufferDataTransfer Random VBlankIntr VBlankCB_Battle ZeroPlayerPartyMons ScriptGiveMon
SetMonMoveSlot FlagSet StartTrainerBattle HandleFaintedMonActions BattleScriptExecute""".split()

INVERSE = pow(1103515245, -1, 1 << 32)  # undoes ISO_RANDOMIZE1's multiplier
LIGHTNING_ROD = 31
THUNDERBOLT, TACKLE, METRONOME = 85, 33, 118
LINK_FLAG = 2
SLOT = ("hp", "ability", "absent", "species")
MESSAGE = "took the attack"

# Battlers: 0 and 2 are the player's, 1 and 3 the opposing left and right.
# name: (attacker, slot under test, state of its data, survivor, actual target on
#        stock, actual target when fixed, message on stock, message when fixed,
#        move that must run)
# State: "stale" fainted with Lightning Rod left behind, "cleared" fainted with
# no Ability left, "plain" fainted with another Ability left, "living" alive
# with Lightning Rod.
CASES = {
    "cleared-left": (3, 0, "cleared", 2, 2, 2, False, False, THUNDERBOLT),
    "cleared-right": (1, 2, "cleared", 0, 0, 0, False, False, THUNDERBOLT),
    "vacant-left": (3, 0, "stale", 2, 0, 2, True, False, THUNDERBOLT),
    "vacant-right": (1, 2, "stale", 0, 2, 0, True, False, THUNDERBOLT),
    "later-left": (3, 0, "stale", 2, 0, 2, True, False, THUNDERBOLT),
    "later-right": (1, 2, "stale", 0, 2, 0, True, False, THUNDERBOLT),
    "metronome-left": (3, 0, "stale", 2, 0, 2, True, False, THUNDERBOLT),
    "metronome-right": (1, 2, "stale", 0, 2, 0, True, False, THUNDERBOLT),
    "chosen-vacant": (3, 0, "stale", 2, 2, 2, False, False, THUNDERBOLT),
    "tackle-left": (3, 0, "stale", 2, 2, 2, False, False, TACKLE),
    "plain-left": (3, 0, "plain", 2, 2, 2, False, False, THUNDERBOLT),
    "plain-right": (1, 2, "plain", 0, 0, 0, False, False, THUNDERBOLT),
    "living-left": (3, 0, "living", 2, 0, 0, True, True, THUNDERBOLT),
    "living-right": (1, 2, "living", 0, 2, 2, True, True, THUNDERBOLT),
    "living-metronome": (3, 0, "living", 2, 0, 0, True, True, THUNDERBOLT),
    "foe-vacant-left": (2, 1, "cleared", 3, 3, 3, False, False, THUNDERBOLT),
    "foe-vacant-right": (2, 3, "cleared", 1, 1, 1, False, False, THUNDERBOLT),
    "foe-living-left": (2, 1, "living", 3, 1, 1, True, True, THUNDERBOLT),
    "link-left": (3, 0, "stale", 2, 0, 0, True, True, THUNDERBOLT),
    "link-right": (1, 2, "stale", 0, 2, 2, True, True, THUNDERBOLT),
    "link-metronome-left": (3, 0, "stale", 2, 0, 0, True, True, THUNDERBOLT),
    "link-metronome-right": (1, 2, "stale", 0, 2, 2, True, True, THUNDERBOLT),
    "link-living-left": (3, 0, "living", 2, 0, 0, True, True, THUNDERBOLT),
}
# Where the fix changes the outcome, and the stock case whose survivor the fixed
# build must damage exactly as much: the same attack with no data left behind.
CHANGED = {name: "cleared-left" if case[1] == 0 else "cleared-right"
           for name, case in CASES.items() if case[4] != case[5]}


# What else the leftover data does. name: (measure, Ability left behind). Each
# name has a "<name>-cleared" control with nothing left behind.
LEFTOVERS = {
    "pressure": ("foe's PP used", 46),
    "pressure-own": ("own PP used", 46),
    "plus": ("foe's HP lost", 57),
    "airlock": ("foe's HP lost", 77),
    "trap": ("foe switched out", 23),
}
CHARCOAL = 215
LEFTOVER_CASES = [f"{name}{suffix}" for name in LEFTOVERS for suffix in ("-cleared", "")] + ["link-pressure"]


def judge_leftover(kind, scenario, seen, stock):
    """One leftover case on one build. Stock's controls run first."""
    link = scenario == "link-pressure"
    name = "pressure" if link else scenario.removesuffix("-cleared")
    control = scenario.endswith("-cleared")
    measure, ability = LEFTOVERS[name]
    if "continued" not in seen:
        return [f"battle did not continue: {len(seen['menus'])} menus"], ""
    problems = []
    probe = 2  # the menu that opens turn 3
    if len(seen["menus"]) <= probe + 1:
        return [f"battle did not continue: {len(seen['menus'])} menus"], ""
    before, after = seen["menus"][probe], seen["menus"][-1]
    slot = [slots for tag, slots in seen["slots"] if tag == "menu"][probe][0]
    item = seen["items"][probe][0]
    if slot["hp"] != 0 or slot["absent"] != 1:
        problems.append(f"slot 0 is not vacant: {slot}")
    kept = not control and (kind != "fixed" or link)
    wanted = (ability, CHARCOAL) if kept else (0, 0)
    if (slot["ability"], item) != wanted:
        problems.append(f"slot 0 has ability and item {(slot['ability'], item)}, wanted {wanted}")

    def used(battler):
        start, end = seen["pp"][probe], seen["pp"][probe + 1]
        return sum(start[4 * battler:4 * battler + 4]) - sum(end[4 * battler:4 * battler + 4])

    if name == "pressure":
        value = used(3)
    elif name == "pressure-own":
        value = used(2)
    elif name == "trap":
        species = [slots for tag, slots in seen["slots"] if tag == "menu"][-1][3]["species"]
        value = int(species != 113)
        if value != int(any("withdrew" in text for _, text in seen["msgs"])):
            problems.append("switch message and battler 3's species disagree")
    else:
        value = before[3] - after[3]
    if link:
        if seen.get("faint") != str(LINK_FLAG):
            problems.append("the faint was not handled with the link flag set")
        value_wanted = 2
    elif control:
        value_wanted = {"pressure": 1, "pressure-own": 1, "trap": 1}.get(name)
    else:
        other = stock.get(name + "-cleared")
        if other is None or "value" not in other:
            return problems + ["no stock control to compare with"], ""
        value_wanted = None
        clean = other["value"]
        if kind == "fixed" and value != clean:
            problems.append(f"{measure} {value}, clean control {clean}")
        bug = {"pressure": value > clean, "pressure-own": value > clean, "plus": value > clean,
               "airlock": value < clean, "trap": value < clean}[name]
        if kind != "fixed" and not bug:
            problems.append(f"the effect did not show: {measure} {value}, clean control {clean}")
    if value_wanted is not None and value != value_wanted:
        problems.append(f"{measure} {value}, wanted {value_wanted}")
    seen["value"] = value
    return problems, f"slot0(ability={slot['ability']} item={item}) {measure}={value}"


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
    names = SYMBOLS
    # Several controllers define the input handlers; the player's three sit together.
    table = {name: found[name][0] for name in names if len(found[name]) == 1}
    anchor = max(found["HandleInputChooseTarget"])
    for name in ("HandleInputChooseTarget", "HandleInputChooseMove", "HandleInputChooseAction"):
        table[name] = min(found[name], key=lambda a: abs(a - anchor))
    duplicated = [name for name in names if name not in table]
    if duplicated:
        sys.exit(f"{rom}.elf has more than one of: {duplicated}")
    return table, functions


# ---- saved logs, for live runs and replays --------------------------------

# Every record the Lua script writes, one letter per field: d integer, x hex
# word, v integer or "-", s text. "done" and "error" are checked on their own.
RECORDS = {
    "started": "d", "continued": "d", "rand": "dxv", "msg": "ds", "write": "dxd", "slots": "s" + "d" * 16,
    "items": "dddd", "pp": "d" * 16, "party": "d" * 7, "index": "dddd", "ids": "dddd", "flags": "dd",
    "getexp": "dddd", "nowatch": "s", "gate": "sdd", "lookup": "ddx", "absorb": "dd", "act": "ddd",
    "cancel": "ddd", "before": "dddd", "after": "dddd", "chosen": "ddd", "faint": "d", "menu": "dddd",
    "asked": "d", "revived": "d", "same-turn": "d", "inject": "dd", "switched": "d", "switchmsg": "s",
    "foes": "d" * 6, "pick": "d" * 6, "expmark": "ddd", "faintcheck": "ddd",
}
FIELD = {"d": r"-?[0-9]+", "x": r"[0-9a-f]{8}", "v": r"-|-?[0-9]+", "s": r".*"}
# Written at most once in a run. Every other record may repeat.
ONCE = {"started", "continued", "before", "after", "chosen", "faint", "inject", "revived", "same-turn",
        "switched", "switchmsg", "slots|decision"}
# Written exactly once after each "menu"; the second set only by followup.py runs.
PER_MENU = ("slots|menu", "items", "pp")
FOLLOW_PER_MENU = PER_MENU + ("index", "ids", "flags", "party|0", "party|1", "party|2")
SHOWN = 4  # problems named for one log


def needed(scenario):
    """Records a case's judge reads without checking that they are there."""
    return ("before", "after", "chosen", "cancel", "slots|decision") if scenario in CASES else ()


def marker_problems(lines):
    """Why the start and completion records do not bracket the evidence of a case."""
    found = {"started": [], "done": []}
    for number, line in enumerate(lines, 1):
        kind = line.split("|")[0]
        if kind in found:
            found[kind].append((number, line))
    started, done = found["started"], found["done"]
    problems = [f"line {number}: completion record {line!r}, wanted 'done|1'"
                for number, line in done if line != "done|1"]
    if not done:
        reason = "script ran but did not finish" if started else "script never ran"
        problems.append(f"no completion record: {reason}")
    else:
        end = done[0][0]
        if len(done) > 1:
            problems.append(f"line {done[1][0]}: second completion record {done[1][1]!r}, "
                            f"the first is {done[0][1]!r} at line {end}")
        if not any(line.split("|")[0] == "menu" for line in lines[:end - 1]):
            problems.append(f"line {end}: completion record before any case evidence (no menu record)")
        if end < len(lines):
            problems.append(f"line {end + 1}: record after the completion record at line {end}: "
                            f"{lines[end][:40]!r}")
    problems += [f"line {number}: start record {line!r}, wanted 'started|1'"
                 for number, line in started if line != "started|1"]
    if started and started[0][0] != 1:
        problems.append(f"line {started[0][0]}: the start record is not the first record, "
                        f"line 1 is {lines[0][:40]!r}")
    return problems


def validate(log, follow=False, required=(), menu_records=()):
    """Why a saved log cannot be judged. An empty list means that it can.

    menu_records names records one case writes once per menu besides the usual.
    """
    if not log.is_file():
        return ["missing log"]
    problems, found, menus = [], {}, []
    per_menu = (FOLLOW_PER_MENU if follow else PER_MENU) + tuple(menu_records)
    lines = log.read_text(errors="replace").splitlines()
    for number, line in enumerate(lines, 1):
        kind, *fields = line.split("|")
        if kind == "done":
            continue  # checked with the start record
        if kind == "error":
            problems.append(f"line {number}: logged error: {'|'.join(fields)}")
            continue
        shape = RECORDS.get(kind)
        if kind == "menu":  # even a malformed one starts a menu, so the records after it are not blamed
            menus.append((number, set()))
        if shape is None:
            problems.append(f"line {number}: unknown record {line[:40]!r}")
            continue
        if len(fields) != len(shape):
            problems.append(f"line {number}: {kind} record has {len(fields)} fields, wanted {len(shape)}")
            continue
        bad = [(i, v) for i, (form, v) in enumerate(zip(shape, fields), 1) if not re.fullmatch(FIELD[form], v)]
        if bad:
            problems.append(f"line {number}: {kind} record field {bad[0][0]} is not a number: {bad[0][1]!r}")
            continue
        key = f"{kind}|{fields[0]}" if kind in ("slots", "party") else kind
        if kind == "slots" and fields[0] not in ("menu", "decision"):
            problems.append(f"line {number}: slots record has the unknown tag {fields[0]!r}")
        elif key in per_menu or key.startswith("party|"):
            if key not in per_menu and follow:
                problems.append(f"line {number}: party record for unknown member {fields[0]}")
            elif not menus:
                problems.append(f"line {number}: {key} record before the first menu")
            elif key in menus[-1][1]:
                problems.append(f"line {number}: second {key} record for the menu at line {menus[-1][0]}")
            else:
                menus[-1][1].add(key)
        elif key in ONCE and key in found:
            problems.append(f"line {number}: second {key} record, the first is at line {found[key]}")
        found.setdefault(key, number)
    for index, (number, keys) in enumerate(menus, 1):
        problems += [f"menu {index} at line {number}: no {key} record" for key in per_menu if key not in keys]
    problems += [f"no {key} record" for key in ("started",) + tuple(required) if key not in found]
    # Named first, so that shortening the list cannot hide them.
    problems = marker_problems(lines) + problems
    if len(problems) > SHOWN:
        problems = problems[:SHOWN] + [f"{len(problems) - SHOWN} more problems in this log"]
    return problems


def plan_step(work, script):
    """Options of the step in the recorded queue plan that filled a work folder.

    The queue keeps plan.json beside the folders its steps write. Returns None
    without a plan; exits if the plan has no such step, or more than one.
    """
    path = work.parent / "plan.json"
    if not path.is_file():
        return None
    try:
        steps = []
        for step in json.loads(path.read_text())["steps"]:
            command = step["cmd"]
            if f"tests/lightningrod/{script}" not in command or "--replay" in command:
                continue
            options = {}
            for word in command:
                if word.startswith("--"):
                    current = options.setdefault(word, [])
                elif options:
                    current.append(word)
            if Path(options["--workdir"][0]).name == work.name:
                options["name"], options["expected"] = step["name"], step.get("verdicts", {}).get("expected")
                steps.append(options)
    except (OSError, ValueError, KeyError, IndexError, TypeError, AttributeError) as error:
        sys.exit(f"{path}: cannot read the recorded plan: {error!r}")
    if len(steps) != 1:
        sys.exit(f"{path}: {len(steps)} steps write {work.name}, wanted 1")
    return steps[0]


def check_selection(names, known, source):
    """Why a list of case names cannot be the inventory of a run."""
    if not isinstance(names, list) or not all(isinstance(name, str) for name in names):
        return [f"{source} is not a list of case names"]
    problems = [] if names else [f"{source}: the inventory is empty"]
    problems += [f"{source}: duplicate case {name}" for name, n in collections.Counter(names).items() if n > 1]
    problems += [f"{source}: unknown case {name}" for name in dict.fromkeys(names) if name not in known]
    return problems


def unexpected_logs(work, expected):
    """Case folders in a work folder that the selection does not account for."""
    problems = []
    for folder in sorted(work.iterdir()):
        match = re.fullmatch(r"(stock|fixed|prefix)-(.+)", folder.name)
        if match and (folder / "run.log").is_file() and match[2] not in expected:
            problems.append(f"log of an unexpected case {match[2]}, build {match[1]}")
    return problems


def game_of(rom):
    return next((game for game in ("firered", "leafgreen") if game in Path(rom).name.lower()), "unknown game")


# ---- archived evidence ----------------------------------------------------

CHECKSUMS = Path(__file__).resolve().with_name("fl3-archive.sha256")
# SHA-256 of that list as recorded. A list made later from the files being
# judged proves nothing about them.
CHECKSUMS_SHA256 = "32f3cffe77295dbae771f6fe4042b71f639476cb9aede87f15db2be1890093df"
IDENTITY = "archive identity: "


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


class Evidence:
    """The recorded SHA-256 of each archived file, by its path below the archive.

    problems holds what is wrong with the list itself. The list is only read:
    nothing here records the hash of a file being judged.
    """

    def __init__(self, path):
        self.path = Path(path)
        self.entries = collections.defaultdict(list)
        self.problems = []
        try:
            data = self.path.read_bytes()
        except OSError as error:
            self.problems.append(f"cannot read the checksum list {self.path}: {error.strerror}")
            return
        actual = hashlib.sha256(data).hexdigest()
        if actual != CHECKSUMS_SHA256:
            self.problems.append(f"{self.path} is not the recorded checksum list: SHA-256 {actual}, "
                                 f"wanted {CHECKSUMS_SHA256}")
        for number, line in enumerate(data.decode(errors="replace").splitlines(), 1):
            match = re.fullmatch(r"([0-9a-f]{64}) [ *](.+)", line)
            if match:
                self.entries[match[2].replace("\\", "/").removeprefix("./")].append(match[1])
            else:
                self.problems.append(f"checksum list line {number} is malformed: {line[:40]!r}")
        for name, hashes in self.entries.items():
            if len(hashes) > 1:
                self.problems += self.recorded(name)[1]

    def recorded(self, name):
        """(SHA-256, problems) of one archived path."""
        hashes = self.entries.get(name, [])
        if len(hashes) == 1:
            return hashes[0], []
        if not hashes:
            return None, [f"{IDENTITY}no checksum entry for {name}"]
        kind = "duplicate" if len(set(hashes)) == 1 else "ambiguous"
        return None, [f"{IDENTITY}{kind} checksum entries for {name}"]

    def named(self, filename):
        """(SHA-256, problems) that every archived file of this name shares."""
        found = {value for name, hashes in self.entries.items() if name.rsplit("/", 1)[-1] == filename
                 for value in hashes}
        if len(found) == 1:
            return found.pop(), []
        kind = "ambiguous checksum entries" if found else "no checksum entry"
        return None, [f"{IDENTITY}{kind} for files named {filename}"]

    def check(self, name, path):
        """Why the file at path is not the archived file of that name."""
        wanted, problems = self.recorded(name)
        if problems:
            return problems
        if not path.is_file():
            return [f"{IDENTITY}{name} is missing"]
        actual = digest(path)
        if actual == wanted:
            return []
        other = next((other for other, hashes in self.entries.items() if actual in hashes), None)
        also = f"; it is the recorded {other}" if other else ""
        return [f"{IDENTITY}{name} does not match the checksum list "
                f"(SHA-256 {actual[:16]}, recorded {wanted[:16]}{also})"]


def recorded_pair(evidence, step, label, rom):
    """Why rom is not the ROM and ELF pair the recorded run used for a build."""
    recorded = step.get(f"--{label}") if step else None
    if not recorded:
        return [f"{IDENTITY}no recorded plan names the {label} ROM"]
    name = Path(rom).name
    if Path(recorded[0]).name != name:
        return [f"{IDENTITY}the recorded plan ran {Path(recorded[0]).name} as the {label} build, not {name}"]
    problems = []
    for extension in (".gba", ".elf"):
        wanted, found = evidence.named(name + extension)
        problems += found
        path = REPO / f"{rom}{extension}"
        if wanted and (not path.is_file() or digest(path) != wanted):
            problems.append(f"{IDENTITY}{path} is not the archived {name}{extension}")
    return problems


def function_range(functions, address):
    starts = [a for a, _ in functions]
    return address, starts[bisect.bisect(starts, address)]


def parse(log, functions=()):
    result = {"msgs": [], "rand": [], "gate": [], "cancel": [], "menus": [], "slots": [], "items": [], "pp": []}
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
        elif kind == "slots":
            values = [int(v) for v in fields[1:]]
            result["slots"].append((fields[0], {b: dict(zip(SLOT, values[4 * b:4 * b + 4])) for b in range(4)}))
        elif kind == "gate":
            result["gate"].append((fields[0], int(fields[1]), int(fields[2])))
        elif kind == "cancel":
            result["cancel"].append(tuple(int(v) for v in fields))
        elif kind in ("menu", "items", "pp"):
            result["menus" if kind == "menu" else kind].append([int(v) for v in fields])
        elif kind in ("before", "after", "chosen"):
            result[kind] = [int(v) for v in fields]
        else:
            result[kind] = "|".join(fields)
    return result


def move_messages(seen):
    return [text for phase, text in seen["msgs"] if phase == 1 and text]


def move_randoms(seen):
    return [name for phase, name, _ in seen["rand"] if phase == 1]


def lost(seen):
    return [before - after for before, after in zip(seen["before"], seen["after"])]


def judge(kind, scenario, seen):
    user, slot, data, survivor, stock_target, fixed_target, stock_message, fixed_message, move = CASES[scenario]
    fixed = kind == "fixed"
    target = fixed_target if fixed else stock_target
    message = fixed_message if fixed else stock_message
    link = scenario.startswith("link")
    if not all(key in seen for key in ("before", "after", "chosen")) or not seen["cancel"]:
        return ["the move never finished"], ""
    problems = []

    at = dict(seen["slots"])["decision"][slot]
    vacant = data != "living"
    # Whether a fainted holder's data is still there: always, except on the fixed
    # build outside link battles.
    kept = not fixed or link
    if (at["hp"] == 0) != vacant or at["absent"] != int(vacant):
        problems.append(f"slot under test is not as set up: {at}")
    wanted = {"stale": at["ability"] == (LIGHTNING_ROD if kept else 0), "living": at["ability"] == LIGHTNING_ROD,
              "cleared": at["ability"] == 0,
              "plain": at["ability"] not in (0, LIGHTNING_ROD) if kept else at["ability"] == 0}[data]
    if not wanted:
        problems.append(f"slot under test has ability {at['ability']}, wanted it {data}")

    chosen, chosen_move = seen["chosen"][0], seen["chosen"][1]
    metronome = "metronome" in scenario
    if chosen_move != (METRONOME if metronome else move):
        problems.append(f"chosen move {chosen_move}")
    if not metronome and chosen != (slot if scenario.startswith("chosen-vacant") else survivor):
        problems.append(f"chosen target {chosen}")
    ran, actual = seen["cancel"][-1][0], seen["cancel"][-1][1]
    if ran != move:
        problems.append(f"move {ran} ran, wanted {move}")
    if actual != target:
        problems.append(f"actual target {actual}, wanted {target}")
    text = " / ".join(move_messages(seen))
    if text.count(MESSAGE) != int(message):
        problems.append(f"Lightning Rod message {'missing' if message else 'unexpected'}: {text}")

    # Only the living survivor can lose HP: the holder is immune or already at 0.
    hurt = lost(seen)
    if any(value for battler, value in enumerate(hurt) if battler != target):
        problems.append(f"HP changed away from the target: {hurt}")
    if (hurt[target] > 0) != (target == survivor):
        problems.append(f"target lost {hurt[target]} HP")

    flags = [flag for _, flag, _ in seen["gate"]]
    if any(flag != (LINK_FLAG if link else 0) for flag in flags):
        problems.append(f"link flag at the decision points: {seen['gate']}")
    if message and not flags:
        problems.append("no decision point was recorded")
    if link and vacant and seen.get("faint") != str(LINK_FLAG):
        problems.append("the faint was not handled with the link flag set")
    # In the extra turn the surviving foe attacks Starmie again, and the link flag
    # is not set. Only an empty slot still holding Lightning Rod or a living
    # holder keeps Starmie from taking damage.
    if "continued" not in seen:
        problems.append(f"battle did not continue: {len(seen['menus'])} menus")
    elif not scenario.startswith("foe"):
        taken = seen["menus"][-2][survivor] - seen["menus"][-1][survivor]
        drawn = data == "living" or (data == "stale" and kept and move == THUNDERBOLT)
        if (taken > 0) == drawn:
            problems.append(f"Starmie lost {taken} HP in the extra turn")

    detail = (f"slot{slot}(hp={at['hp']} ability={at['ability']} absent={at['absent']}) "
              f"chosen={'-' if metronome else chosen} actual={actual} hp_lost={hurt} "
              f"message={'yes' if MESSAGE in text else 'no'} gates={len(flags)} "
              f"random_calls={len(move_randoms(seen))} "
              f"extra_turn_lost={seen['menus'][-2][survivor] - seen['menus'][-1][survivor]}")
    return problems, detail


def compare(kind, scenario, seen, stock):
    """EarthBrown against stock: stock's results by scenario name."""
    changes = kind == "fixed" and scenario in CHANGED
    name = CHANGED[scenario] if changes else scenario
    other = stock.get(name)
    if other is None or "after" not in other:
        return ["no stock result to compare with"]
    problems = []
    if changes:
        # The survivor takes the damage a battle with no leftover data gives it.
        if lost(seen) != lost(other):
            problems.append(f"HP lost {lost(seen)}, stock {name} lost {lost(other)}")
        return problems
    # Everything up to the extra turn, where the two builds may differ (judged above).
    for key in ("before", "after", "chosen"):
        if seen[key] != other[key]:
            problems.append(f"{key} differs from stock: {seen[key]} vs {other[key]}")
    if seen["menus"][:-1] != other["menus"][:-1]:
        problems.append(f"menus differ from stock: {seen['menus']} vs {other['menus']}")
    if [c[:2] for c in seen["cancel"]] != [c[:2] for c in other["cancel"]]:
        problems.append(f"targets differ from stock: {seen['cancel']} vs {other['cancel']}")
    if [r[:2] for r in seen["rand"] if r[0] != 3] != [r[:2] for r in other["rand"] if r[0] != 3]:
        problems.append(f"Random() callers differ: {move_randoms(seen)} vs {move_randoms(other)}")
    if move_messages(seen) != move_messages(other):
        problems.append(f"messages differ: {move_messages(seen)} vs {move_messages(other)}")
    return problems


def evaluate(label, scenario, log, functions, stock):
    """(problems, detail, parsed log) of one case on one build.

    The parsed log is None when the log cannot be judged, so that no other case
    is compared with it.
    """
    problems = validate(log, required=needed(scenario))
    if problems:
        return problems, "", None
    try:
        seen = parse(log, functions)
        if scenario in LEFTOVER_CASES:
            problems, detail = judge_leftover(label, scenario, seen, stock)
        else:
            problems, detail = judge(label, scenario, seen)
            if label != "stock":
                problems = problems + compare(label, scenario, seen, stock)
    except (KeyError, IndexError, ValueError, TypeError) as error:
        return [f"the records do not fit the case: {error!r}"], "", None
    return problems, detail, seen


def run(args, work, label, rom, scenario, stub, syms, stock):
    sym, functions = syms
    folder = work / f"{label}-{scenario}"
    shutil.rmtree(folder, ignore_errors=True)
    folder.mkdir()
    path = Path(shutil.copy(REPO / f"{rom}.gba", folder))
    log, script = folder / "run.log", work / "autorun.lua"
    table = ",".join(f"{k}={v}" for k, v in sym.items())
    pair = lambda name: "{%d,%d}" % function_range(functions, sym[name])
    sites = SITES + ["HandleAction_UseMove"]
    cfg = (f"local CFG = {{scenario='{scenario}', log=[[{log}]], dir=[[{folder.as_posix()}]], "
           f"stub={{{','.join(map(str, stub))}}}, sym={{{table}}}, inverse={INVERSE}, "
           f"vblank={{{pair('VBlankIntr')},{pair('VBlankCB_Battle')}}}, "
           f"sites={{{','.join(f'{name}={pair(name)}' for name in sites)}}}}}\n")
    script.write_text(cfg + (HERE / "lightning_rod_test.lua").read_text())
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
    problems, detail, seen = evaluate(label, scenario, log, functions, stock)
    if seen is None:
        problems = problems + [f"see {log}"]
    return problems, detail, seen


def with_references(chosen):
    """A selection and the controls it is compared with, controls first."""
    references = [CHANGED[s] for s in chosen if s in CHANGED]
    references += [f"{s}-cleared" for s in chosen if s in LEFTOVERS]
    return sorted((s for s in list(CASES) + LEFTOVER_CASES if s in chosen or s in references),
                  key=lambda s: not (s.startswith("cleared") or s.endswith("-cleared")))


def replay(args, work):
    """Judge the logs of an earlier run again. Nothing in the folder is written."""
    if not work.is_dir():
        sys.exit(f"no work folder {work}")
    known = list(CASES) + LEFTOVER_CASES
    step = plan_step(work, "run.py")
    recorded = step and step.get("--scenarios", known)
    chosen = args.scenarios or recorded
    if chosen is None:
        sys.exit(f"{work}: no recorded plan beside it, so name the selection with --scenarios")
    problems = check_selection(recorded, known, "recorded plan") if recorded is not None else []
    problems += check_selection(chosen, known, "selection")
    if recorded is not None and args.scenarios and set(args.scenarios) != set(recorded):
        problems.append("--scenarios differs from the selection in the recorded plan")
    scenarios = with_references(chosen)
    roms = {"stock": args.stock, **({"prefix": args.prefix} if args.prefix else {}), "fixed": args.fixed}
    absent = [f"{rom}.elf" for rom in roms.values() if not (REPO / f"{rom}.elf").is_file()]
    if absent:
        sys.exit(f"--replay needs the symbols of the ROMs that ran; not found: {absent}")
    context = f"{game_of(args.stock)} {work.parent.name}/{work.name}"
    archived = f"{work.parent.name}/{work.name}"
    evidence = Evidence(args.checksums) if args.checksums else None
    untrusted = {label: [] for label in roms}
    if evidence:
        plan = evidence.check(f"{work.parent.name}/plan.json", work.parent / "plan.json")
        for label, rom in roms.items():
            untrusted[label] = plan + recorded_pair(evidence, step, label, rom)
        for problem in evidence.problems:
            print(f"evidence FAIL: {context}: {problem}")
        print(f"evidence {context}: checked against {evidence.path}")
    else:
        print("not verified as archived evidence: nothing was checked against a checksum list (--checksums)")
    # The symbols of a pair that is not the recorded one are not used.
    tables = {label: symbols(args, rom)[1] for label, rom in roms.items() if not untrusted[label]}
    problems += unexpected_logs(work, scenarios)
    for problem in problems:
        print(f"inventory FAIL: {context}: {problem}")
    stock, failed = {}, {label: 0 for label in roms}
    for scenario in scenarios:
        for label, rom in roms.items():
            folder, found = f"{label}-{scenario}", list(untrusted[label])
            log = work / folder / "run.log"
            if evidence:
                # The run kept a copy of the ROM it booted beside each log.
                copy = f"{archived}/{folder}/{Path(rom).name}.gba"
                path = work / folder / f"{Path(rom).name}.gba"
                found += evidence.check(copy, path) if path.is_file() else evidence.recorded(copy)[1]
                if log.is_file():
                    found += evidence.check(f"{archived}/{folder}/run.log", log)
            if found:
                detail, seen = "", None
            else:
                found, detail, seen = evaluate(label, scenario, log, tables[label], stock)
            if label == "stock":
                stock[scenario] = seen
            failed[label] += bool(found)
            verdict = f"FAIL: {context}: " + "; ".join(found) if found else "PASS"
            print(f"{scenario:<21} {label:<6} {detail}  {verdict}")
    for label, count in failed.items():
        print(f"total {context} {label}: {len(scenarios) - count}/{len(scenarios)} passed")
    return 1 if problems or any(failed.values()) or (evidence and evidence.problems) else 0


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--mgba", default=r"C:\mGBA-0.11.0\mGBA.exe")
    parser.add_argument("--msys", default=r"C:\msys64")
    parser.add_argument("--workdir", default=str(REPO / "build" / "lightningrod-test"),
                        help="must be outside %%TEMP%%, or mGBA stops on a warning dialog")
    parser.add_argument("--stock", default="pokefirered_rev1")
    parser.add_argument("--fixed", default="pokefireleafdefinitive_firered")
    parser.add_argument("--prefix", help="pre-fix EarthBrown, path without extension")
    parser.add_argument("--scenarios", nargs="+", choices=list(CASES) + LEFTOVER_CASES,
                        help="default: every case, or with --replay the recorded plan's")
    parser.add_argument("--replay", action="store_true", help="judge the logs in --workdir again")
    parser.add_argument("--checksums", nargs="?", const=str(CHECKSUMS),
                        help="with --replay: verify the logs as archived evidence against this SHA-256 list")
    parser.add_argument("--timeout", type=int, default=300, help="seconds per mGBA run")
    args = parser.parse_args()
    if args.checksums and not args.replay:
        parser.error("--checksums goes with --replay")

    work = Path(args.workdir)
    if args.replay:
        sys.exit(replay(args, work.resolve()))
    args.scenarios = args.scenarios or list(CASES) + LEFTOVER_CASES
    work.mkdir(parents=True, exist_ok=True)
    prefix = args.prefix
    default = "build/lightningrod-test/prefix/pokefireleafdefinitive_firered"
    if not prefix and (REPO / f"{default}.gba").exists():
        prefix = default
    # Stock comes first: the others are compared with it.
    roms = {"stock": args.stock, **({"prefix": prefix} if prefix else {}), "fixed": args.fixed}
    if not prefix:
        print("no pre-fix ROM: running stock and fixed EarthBrown only")
    stub = build_stub(args, work)
    tables = {label: symbols(args, rom) for label, rom in roms.items()}
    # A changed case also needs the case it is compared with, run first.
    scenarios = with_references(args.scenarios)
    stock, failed = {}, {label: 0 for label in roms}
    for scenario in scenarios:
        for label, rom in roms.items():
            try:
                problems, detail, seen = run(args, work, label, rom, scenario, stub, tables[label], stock)
                if label == "stock":
                    stock[scenario] = seen
            except (OSError, ValueError, KeyError, IndexError) as error:
                problems, detail = [repr(error)], ""
            failed[label] += bool(problems)
            verdict = "FAIL: " + "; ".join(problems) if problems else "PASS"
            print(f"{scenario:<21} {label:<6} {detail}  {verdict}", flush=True)
    for label, count in failed.items():
        print(f"{label} ({roms[label]}): {len(scenarios) - count}/{len(scenarios)} passed")
    sys.exit(1 if any(failed.values()) else 0)


if __name__ == "__main__":
    main()
