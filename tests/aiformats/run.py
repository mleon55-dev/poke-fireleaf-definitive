#!/usr/bin/env python3
"""Trainer AI in doubles and special trainer formats: retail 1.1 and Definitive.

Covers the Foresight, Facade, weather and move-history rules. Sessions, rows and
expected script branches are in cases.py; the mGBA script, ai_formats_test.lua,
describes the Trainer Tower route, the flag fixtures and the controlled RNG.

Each run starts a new game with no save file. ROM and ELF pairs are read from
--romdir and copied into --workdir, where a private copy of mGBA runs one process
at a time. One verdict line per ROM, session and row:

    <rom> <session>/<row> PASS|FAIL <detail>

--inventory prints the expected verdict map. --replay judges the logs already in
--workdir without starting anything; replay.py also edits them.
"""
import argparse
import collections
import hashlib
import json
import shutil
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent / "roamer"))
import cases as C  # noqa: E402
import logs as L  # noqa: E402
from run import autorun_entry, build_stub, tool  # noqa: E402  (tests/roamer/run.py)

# rom label: (file name, which expectations)
ROMS = {
    "fire-retail": ("pokefirered_rev1", "stock"),
    "fire-def": ("pokefireleafdefinitive_firered", "fixed"),
    "leaf-retail": ("pokeleafgreen_rev1", "stock"),
    "leaf-def": ("pokefireleafdefinitive_leafgreen", "fixed"),
}

SITES = "BattleAI_SetupAIData BattleAI_ChooseMoveOrAction Cmd_get_ability Cmd_if_random_less_than".split()
SYMBOLS = SITES + """CB2_Overworld BattleMainCB2 gMain gPlayerParty gBattleMons gBattleWeather gWishFutureKnock
gBattleResources gBattlerTarget gBattlerAttacker gActiveBattler gChosenMoveByBattler gDisplayedStringBattle
gBattlerControllerFuncs HandleInputChooseMove HandleInputChooseAction gRngValue gTrainers
gTrainerBattleOpponent_A gBattleTypeFlags gLastMoves gBattlerPartyIndexes gBattleMoves sAIScriptPtr
AI_CV_SemiInvulnerable5 AI_CV_SemiInvulnerable_TryEncourage Random Cmd_get_weather Cmd_if_equal
Cmd_if_not_equal Cmd_if_in_bytes Cmd_if_not_in_bytes Cmd_get_move_effect_from_result
Cmd_get_move_power_from_result Cmd_get_move_type_from_result Cmd_score Cmd_get_type
Cmd_if_stat_level_more_than Cmd_if_status Cmd_if_not_status Cmd_if_has_move_with_effect
Cmd_if_doesnt_have_move_with_effect ZeroPlayerPartyMons ScriptGiveMon SetMonMoveSlot FlagSet
StartTrainerBattle SetWarpDestination DoWarp StartTrainerTowerChallenge DoTrainerTowerBattle
ScriptMenu_Multichoice gSaveBlock1Ptr gSpecialVar_0x8005""".split()

INVERSE = pow(1103515245, -1, 1 << 32)  # undoes ISO_RANDOMIZE1's multiplier
MAILBOX, STUB, PARTY, EWRAM_END = 0x0203FC00, 0x0203FD00, 0x0203FE00, 0x02040000
STUB_GMAIN = 0x030030F0  # hard-coded in tests/roamer/stub.s


# --- symbols and preflight ----------------------------------------------------
def nm(args, elf):
    text = subprocess.run([tool(args, "nm"), "-n", "-S", str(elf)], check=True, capture_output=True, text=True).stdout
    for parts in (line.split() for line in text.splitlines()):
        if len(parts) == 4:
            yield int(parts[0], 16), int(parts[1], 16), parts[2], parts[3]
        elif len(parts) == 3:
            yield int(parts[0], 16), 0, parts[1], parts[2]


def symbols(args, elf, extra=()):
    """(symbol table, call site ranges, script labels, preflight notes)."""
    found, functions, labels, ewram_top = collections.defaultdict(list), [], [], 0
    for address, size, kind, name in nm(args, elf):
        found[name].append(address)
        if kind in "tT" and 0x08000000 <= address:
            functions.append(address)
        if name.startswith(("AI_", "Score_")) and address >= 0x08000000:
            labels.append((address, name))
        if 0x02000000 <= address < EWRAM_END:
            end = address + max(size, 1)
            ewram_top = max(ewram_top, end)
            if end > MAILBOX:
                sys.exit(f"{elf}: {name} at {address:08x}+{size:x} overlaps the test's EWRAM scratch")
    wanted = SYMBOLS + list(extra)
    missing = sorted(set(wanted) - set(found))
    if missing:
        sys.exit(f"{elf} is missing symbols: {missing}")
    # Several controllers define the input handlers: the player's pair comes first.
    anchor = min(found["HandleInputChooseAction"])
    found["HandleInputChooseAction"] = [anchor]
    for name in ("HandleInputChooseMove", "HandleInputChooseTarget"):
        if name in wanted:
            found[name] = [min(found[name], key=lambda a: abs(a - anchor))]
    repeated = [name for name in wanted if len(set(found[name])) != 1]
    if repeated:
        sys.exit(f"{elf} has more than one of: {repeated}")
    table = {name: found[name][0] for name in wanted}
    if table["gMain"] != STUB_GMAIN:
        sys.exit(f"{elf}: gMain is {table['gMain']:08x}, the stub writes {STUB_GMAIN:08x}")
    functions.sort()
    ranges = {name: [table[name], next(a for a in functions if a > table[name])] for name in SITES}
    notes = dict(gMain=f"{table['gMain']:08x}", ewram_symbols_end=f"{ewram_top:08x}",
                 scratch=f"{MAILBOX:08x}-{EWRAM_END:08x}", gTrainers=f"{table['gTrainers']:08x}",
                 gBattleMoves=f"{table['gBattleMoves']:08x}")
    return table, ranges, sorted(labels), notes


# --- Trainer Tower collision grids --------------------------------------------
def grid(layout, objects, warps):
    """Rows of "." (free) and "#" from the layout's collision bits."""
    layouts = json.loads((REPO / "data/layouts/layouts.json").read_text())["layouts"]
    entry = next(e for e in layouts if e.get("id") == layout)
    data = (REPO / entry["blockdata_filepath"]).read_bytes()
    blocked = set(objects) | set(warps)
    rows = []
    for y in range(entry["height"]):
        line = ""
        for x in range(entry["width"]):
            tile = int.from_bytes(data[2 * (y * entry["width"] + x):][:2], "little")
            line += "#" if (tile >> 10) & 3 or (x, y) in blocked else "."
        rows.append(line)
    return rows


def tower_maps(floor_route):
    lobby = dict(map=[2, 10], start=[9, 8], trigger=[9, 7], stairs=[9, 2],
                 grid=grid("LAYOUT_TRAINER_TOWER_LOBBY",
                           [(4, 9), (14, 9), (11, 7), (12, 13), (2, 12)], [(9, 15), (17, 8)]))
    if floor_route["trigger"] == [9, 13]:
        floor = dict(map=floor_route["map"], trigger=floor_route["trigger"],
                     grid=grid("LAYOUT_TRAINER_TOWER_1F_DOUBLES", [(10, 12), (10, 13)], [(15, 6), (4, 6)]))
    else:
        floor = dict(map=floor_route["map"], trigger=floor_route["trigger"],
                     grid=grid("LAYOUT_TRAINER_TOWER_1F", [(15, 13)], [(15, 6), (4, 6)]))
    return lobby, floor


# --- planned state --------------------------------------------------------------
def ai_battlers(session):
    return (1, 3) if session["doubles"] else (1,)


def per_battler(value, battler):
    return value[battler] if isinstance(value, dict) else value


def score_of(row, kind, battler):
    return 100 + sum(delta for _, delta in per_battler(row[kind], battler))


def ai_moves(session, row):
    if row.get("execute"):
        return row["moves"]
    if row.get("turn"):
        return [C.SPLASH, row["candidate"]]
    lowest = min(score_of(row, kind, b) for kind in ("stock", "fixed") for b in ai_battlers(session))
    return [row["candidate"], C.SPLASH] if lowest < 100 else [C.SPLASH, row["candidate"]]


def planned(session, row):
    """The state written per battler. "turns" rows write the AI's Pokemon only."""
    mons = {}
    for battler in range(4 if session["doubles"] else 2):
        ai = battler % 2 == 1
        if row.get("turn") and not ai:
            continue
        state = dict(species=C.SNORLAX, ability=C.IMMUNITY, types=(C.NORMAL, C.NORMAL), hp=100,
                     speed=(100 if ai else 50) + (battler >= 2), stats=100, evasion=6, status1=0, status2=0,
                     moves=ai_moves(session, row) if ai else [C.SPLASH])
        state.update(row["mons"].get(battler, {}))
        mons[battler] = state
    return mons


def aim(session, row):
    return row.get("aim") or {b: 0 for b in ai_battlers(session)}


# --- expectation ----------------------------------------------------------------
def position_of(battler):
    """Party index of a player battler as the battle starts."""
    return battler // 2


def expected_history(kind, session, row):
    """{(decider, slot): (moves, party index or None)}"""
    if row.get("turn"):
        last = ai_battlers(session)[-1]
        record = row["record"] if kind == "fixed" else row["stock_record"]
        return {(last, slot): (tuple(record.get(slot, [])), None) for slot in (0, 1)}
    party = {0: 0, 2: 1, **row.get("partyIndex", {})}
    slots = {s: list(row.get("history", {}).get(s, [])) for s in (0, 1)}
    ids = {s: position_of(2 * s) if s in row.get("history", {}) else 0 for s in (0, 1)}
    known = set(row.get("history", {}))
    result = {}
    for battler in ai_battlers(session):
        target = aim(session, row)[battler]
        slot, move = target // 2, row.get("lastMove", {}).get(target, 0)
        if kind == "fixed":
            known.add(slot)
            if ids[slot] != party[target]:
                slots[slot], ids[slot] = [], party[target]
            if move not in (0, C.UNAVAILABLE) and move not in slots[slot] and len(slots[slot]) < 8:
                slots[slot].append(move)
        elif move and len(slots[slot]) < 8:
            slots[slot].append(move)
        for s in (0, 1):
            result[battler, s] = (tuple(slots[s]), ids[s] if kind == "fixed" and s in known else None)
    return result


def expected_reads(kind, session, row, battler, mons):
    """The operands the rule reads: (what, battler read, value), in order."""
    target = aim(session, row)[battler]
    if row["family"] == "foresight":
        read = target if kind == "fixed" else battler
        state = mons[read]
        reads = [("type1", read, state["types"][0])]
        if state["types"][0] != C.GHOST:
            reads.append(("type2", read, state["types"][1]))
            if state["types"][1] != C.GHOST:
                reads.append(("evasion", read, state["evasion"]))
        return reads
    if row["family"] == "facade":
        read = battler if kind == "fixed" else target
        return [("status", read, mons[read]["status1"])]
    return []


def expected_weather(kind, row, mons):
    """("all", code) every read gives code; ("first", code) the first one does."""
    if "weather" not in row or row.get("execute"):
        return None
    if kind == "stock":
        return None if row["saw"] is None else ("first", row["saw"])
    suppressed = any(m["ability"] in (C.CLOUD_NINE, C.AIR_LOCK) for m in mons.values())
    if suppressed and row["candidate"] in C.HEALS + (C.FLY, C.DIG, C.DIVE):
        return ("all", 4)
    return ("all", C.code(row["weather"]))


def expected(kind, name, row):
    session = C.SESSIONS[name]
    scripts, mons = session["ai"] != 0, planned(session, row)
    result = dict(flags={}, decide={}, chosen={}, state={}, history=expected_history(kind, session, row),
                  lookups=[], branches={}, reads={}, weather={})
    for battler in ai_battlers(session):
        target, moves = aim(session, row)[battler], ai_moves(session, row)
        result["flags"][battler] = (session["types"], session["ai"], session["trainer"], session["table"])
        if row.get("execute"):
            result["decide"][battler] = (row["weather"], None, target)
            result["chosen"][battler] = row["candidate"]
        else:
            score = score_of(row, kind, battler) if scripts else 100
            scores = [0, 0, 0, 0]
            for slot, move in enumerate(moves):
                scores[slot] = score if move == row["candidate"] else 100
            result["decide"][battler] = (row.get("weather", 0), tuple(scores), target)
            result["chosen"][battler] = moves[scores.index(max(scores))]
            result["branches"][battler] = [tuple(b) for b in per_battler(row[kind], battler)] if scripts else []
            result["reads"][battler] = expected_reads(kind, session, row, battler, mons) if scripts else []
            result["weather"][battler] = expected_weather(kind, row, mons) if scripts else None
        for other, state in mons.items():
            result["state"][battler, other] = state
        lookups = row.get("lookups", {}).get(kind, [])
        if scripts:
            result["lookups"] += [(what, battler, row["candidate"], into, out, 1)
                                  for what, into, out in per_battler(lookups, battler)]
    if row.get("execute"):
        result["after"] = row["hp_change"]
    if row.get("turn"):
        result["party"] = dict(row["party"])
    return result


# --- observation ----------------------------------------------------------------
def parse(log):
    """(session records, [(row name, records)]). A record is a list of fields."""
    return L.split(L.read(log))


def label_at(labels, address):
    name = "?"
    for start, label in labels:
        if start > address:
            break
        name = label
    return name


def signed(value):
    return value - 256 if value > 127 else value


def numbers(text):
    return tuple(int(v) for v in text.split(",") if v != "")


def observe(name, row, records, labels):
    """What the log shows, in expected()'s shape. Extra or missing records show
    up as differences."""
    session = C.SESSIONS[name]
    mons = planned(session, row)
    by = collections.defaultdict(list)
    for kind, *fields in records:
        by[kind].append(fields)
    seen = dict(flags={}, decide={}, chosen={}, state={}, history={}, lookups=[], branches={}, reads={},
                weather={}, problems=[], uncounted=set(), unrecorded=set())
    watched = ai_battlers(session)

    for battler, types, ai, trainer, table in (map(int, f) for f in by["flags"]):
        if battler in seen["flags"]:
            seen["problems"].append(f"two flag records for battler {battler}")
        seen["flags"][battler] = (types & ~0x24, ai, trainer, table)  # IS_MASTER, LINK_IN_BATTLE
    for battler, weather, s0, s1, s2, s3, target in (map(int, f) for f in by["decide"]):
        if battler in seen["decide"]:
            seen["problems"].append(f"battler {battler} decided twice")
        scores = None if row.get("execute") else (s0, s1, s2, s3)
        seen["decide"][battler] = (weather, scores, target)
    for battler, move in (map(int, f) for f in by["chosen"]):
        if battler in seen["chosen"]:
            seen["problems"].append(f"two chosen moves for battler {battler}")
        seen["chosen"][battler] = move

    # mon and history records follow their decision. Every one is kept, so that a
    # second one cannot overwrite the first.
    decisions, max_hp = [], {}
    for kind, *fields in records:
        if kind == "decide":
            decisions.append((int(fields[0]), collections.defaultdict(list), collections.defaultdict(list)))
        elif kind == "mon":
            if decisions:
                decisions[-1][1][int(fields[0])].append(fields)
            else:
                seen["problems"].append(f"{row['name']}: mon record for battler {int(fields[0])} before any decision")
        elif kind == "history":
            who, slot = int(fields[0]), int(fields[1])
            if decisions:
                decisions[-1][2][who, slot].append(fields)
            else:
                seen["problems"].append(f"{row['name']}: history record for slot {slot} of battler {who} "
                                        "before any decision")

    # Each decision has exactly one history record for each of the two player
    # slots, its own, and exactly one mon record for every battler on the field.
    on_field = range(4 if session["doubles"] else 2)
    for decider, found, records_of in decisions:
        own = {(decider, 0), (decider, 1)}
        for who, slot in sorted(own | set(records_of)):
            count = len(records_of.get((who, slot), []))
            whose = f"for slot {slot} of battler {who} at battler {decider}'s decision"
            if (who, slot) not in own:
                seen["problems"].append(f"{row['name']}: unexpected history record {whose} "
                                        f"({count} found, wanted battler {decider}'s slots 0 and 1 only)")
            elif count != 1:
                seen["unrecorded"].add((who, slot))
                what = f"duplicate history records {whose} ({count} found, wanted exactly one)"
                seen["problems"].append(f"{row['name']}: " + (what if count else f"missing history record {whose}"))
            else:
                fields = records_of[who, slot][0]
                moves = tuple(m for m in numbers(fields[2]) if m)
                seen["history"][who, slot] = (moves, int(fields[3]))
        for battler in sorted(set(on_field) | set(found)):
            count = len(found.get(battler, []))
            whose = f"for battler {battler} at battler {decider}'s decision"
            if battler not in on_field:
                seen["problems"].append(f"{row['name']}: unexpected mon record {whose} "
                                        f"({count} found, wanted battlers {list(on_field)} only)")
                continue
            if count != 1:
                seen["uncounted"].add((decider, battler))
                what = f"duplicate mon records {whose} ({count} found, wanted exactly one)"
                seen["problems"].append(f"{row['name']}: " + (what if count else f"missing mon record {whose}"))
                continue
            fields = found[battler][0]
            (species, ability, type1, type2, hp, most, speed, attack, defense, spatk, spdef, status1, status2,
             item) = map(int, fields[1:15])
            stages, moves, pp = map(numbers, fields[15:18])
            if battler not in mons:
                continue  # "turns" rows write, and check, the AI's Pokemon only
            want = mons[battler]
            got = dict(species=species, ability=ability, types=(type1, type2),
                       hp=want["hp"] if hp == most * want["hp"] // 100 else f"{hp}/{most}", speed=speed,
                       stats=attack if attack == defense == spatk == spdef else (attack, defense, spatk, spdef),
                       evasion=stages[7] if len(stages) == 8 and set(stages[:7]) == {6} else stages,
                       status1=status1, status2=status2,
                       moves=[m for m in moves if m] if item == 0 else f"item {item}")
            wanted_pp = tuple(20 if i < len(want["moves"]) else 0 for i in range(4))
            if pp != wanted_pp:
                got["moves"] = f"pp {pp}"
            seen["state"][decider, battler] = got
            max_hp[battler] = (hp, most)

    for fields in by["lookup"]:
        what, battler, move, into, out, step = fields[0], *map(int, fields[1:6])
        seen["lookups"].append((what, battler, move, into, out, step))

    for battler in watched:
        if not row.get("execute"):
            seen["branches"][battler], seen["reads"][battler] = [], []
    for fields in by["cmd"]:
        battler, target, move, command, address, o1, o2, o3, o4, o5, value = (
            v if i == 3 else int(v) for i, v in enumerate(fields))
        if battler not in watched or target != aim(session, row).get(battler):
            seen["problems"].append(f"{command} by battler {battler} against {target}")
            continue
        if row.get("execute"):
            continue
        label = label_at(labels, address)
        if command == "score":
            if move != row["candidate"]:
                seen["problems"].append(f"{label} scored move {move}")
            else:
                seen["branches"][battler].append((label, signed(o1)))
        elif row["family"] == "foresight" and label.startswith("AI_CV_Foresight"):
            if command == "get_type":
                read = battler if o1 % 2 else target
                seen["reads"][battler].append(("type2" if o1 >= 2 else "type1", read, value))
            elif command == "stat_more":
                what = "evasion" if o2 == 7 else f"stat {o2}"
                seen["reads"][battler].append((what, battler if o1 == 1 else target, value))
        elif row["family"] == "facade" and label == "AI_CV_Facade" and command == "if_not_status":
            seen["reads"][battler].append(("status", battler if o1 == 1 else target, value))

    for battler in () if row.get("execute") else watched:
        values = [int(v) for who, move, v in by["saw"] if int(who) == battler and int(move) == row["candidate"]]
        seen["weather"][battler] = values

    if row.get("execute"):
        after = by["after"]
        seen["after"] = "missing"
        if len(after) == 1 and 1 in max_hp:
            hp, most = int(after[0][1]), int(after[0][2])
            change = hp - max_hp[1][0]
            seen["after"] = 0 if change == 0 else 16 if change == -(most // 16) else f"{change} of {most}"
    if row.get("turn"):
        parties = [f for f in by["party"] if int(f[0]) == watched[-1]]
        seen["party"] = {}
        if len(parties) == 1:
            values = numbers(parties[0][1])
            seen["party"] = {b: values[b] for b in row["party"] if b < len(values)}
    return seen


def differences(want, seen):
    problems = list(seen["problems"])
    # A missing or repeated mon or history record is reported once, by observe(),
    # and not again through what depends on it: that state or history, and
    # battler 1's maximum HP.
    uncounted = seen["uncounted"]
    for key in ("flags", "decide", "chosen", "lookups", "branches", "reads", "after", "party"):
        if key == "after" and any(battler == 1 for _, battler in uncounted):
            continue
        if key in want and want[key] != seen.get(key):
            problems.append(f"{key}: {seen.get(key)}, wanted {want[key]}")
    for key, state in want["state"].items():
        if key in uncounted:
            continue
        got = seen["state"].get(key)
        if got != state:
            wrong = "missing" if got is None else {k: got.get(k) for k in state if got.get(k) != state[k]}
            problems.append(f"state of battler {key[1]} at battler {key[0]}'s decision: {wrong}")
    for key, (moves, party) in want["history"].items():
        if key in seen["unrecorded"]:
            continue
        got = seen["history"].get(key)
        if got is None or got[0] != moves or (party is not None and got[1] != party):
            problems.append(f"history of slot {key[1]} at battler {key[0]}: {got}, wanted {(moves, party)}")
    for battler, rule in want["weather"].items():
        values = seen["weather"].get(battler, [])
        if rule is None:
            if values and want["weather_row"]:
                problems.append(f"battler {battler} read the weather: {values}")
        elif not values:
            problems.append(f"battler {battler} never read the weather")
        elif rule[0] == "all" and set(values) != {rule[1]}:
            problems.append(f"battler {battler} weather reads {values}, wanted {rule[1]}")
        elif rule[0] == "first" and values[0] != rule[1]:
            problems.append(f"battler {battler} weather reads {values}, wanted first {rule[1]}")
    return problems


def judge(label_kind, name, row, records, labels):
    """Problems of one row and a one-line summary."""
    # A record that cannot be read is reported with its line and nothing is
    # guessed from the rest of the row.
    bad = [f"unreadable records: {L.where(r)}: {reason}" for r in records if (reason := L.malformed(r))]
    if bad:
        return bad, ""
    try:
        want = expected(label_kind, name, row)
        want["weather_row"] = "weather" in row
        seen = observe(name, row, records, labels)
        problems = differences(want, seen)
        parts = []
        for battler, decision in sorted(seen["decide"].items()):
            flags = seen["flags"].get(battler, ("?",) * 4)
            scores = "-" if decision[1] is None else ",".join(map(str, decision[1][:2]))
            branches = "+".join(f"{label}{delta:+d}" for label, delta in seen["branches"].get(battler, [])) or "-"
            reads = seen["weather"].get(battler) or [r[1:] for r in seen["reads"].get(battler, [])]
            parts.append(f"b{battler}>b{decision[2]} flags={flags[0]}/ai{flags[1]} scores={scores} "
                         f"chose={seen['chosen'].get(battler)} branch={branches} reads={reads or '-'}")
    except (KeyError, IndexError, ValueError, TypeError) as error:
        return [f"unreadable records: {error!r}"], ""
    return problems, " ".join(parts)


ROUTE_LABELS = {"menu": [("menu", 1)], "challenge": [("challenge", 1)],
                "floor": [("floor map", 2), ("floor arrival", 2)], "trigger": [("floor trigger", 2)]}


def expected_events(name):
    """The route records and rows of a session's log, in order."""
    session = C.SESSIONS[name]
    events = []
    if session["entry"] == "tower":
        events += [("route", "menu", C.MENU_YES_NO_INFO), ("route", "menu", C.MENU_TOWER_MODE),
                   ("route", "challenge", session["challenge"])]
        for floor in session["floors"]:
            events += [("route", "floor", *floor["map"], *floor["arrive"]), ("route", "trigger", *floor["trigger"])]
            events += [("route", "dobattle")] * floor["battles"]
    else:
        events += [("route", "trainerbattle")]
    if not session.get("turns"):
        events += [("route", "savestate", None)]
    return events + [("row", row["name"]) for row in session["rows"]]


def judge_entry(name, records):
    """Problems of one session's markers, route and row inventory, given every
    record of its log, and a summary of the route."""
    session = C.SESSIONS[name]
    problems = L.marker_problems(records) + L.session_problems(records)
    problems += L.event_problems(records, expected_events(name), ROUTE_LABELS)
    routes = [r for r in records if r[0] == "route" and not L.malformed(r)]
    if not session.get("turns"):
        # Before the AI decides; a flag fixture adds its flag later.
        natural = session["types"] & ~session.get("orFlags", 0)
        states = [int(r[2]) & ~0x24 for r in routes if r[1] == "savestate"]
        if states != [natural]:
            problems.append(f"battle type flags at the savestate {states}, wanted {natural}")
    by = collections.defaultdict(list)
    for record in routes:
        by[record[1]].append(record[2:])
    detail = " ".join(f"{k}={'/'.join(','.join(v) for v in values) or len(values)}" for k, values in by.items())
    return problems, detail


# --- running ----------------------------------------------------------------------
def lua(value):
    if value is None:
        return "nil"
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int):
        return str(value)
    if isinstance(value, str):
        return json.dumps(value)  # a Lua string literal for the ASCII used here
    if isinstance(value, dict):
        return "{" + ",".join(f"[ {lua(k)} ]={lua(v)}" for k, v in value.items()) + "}"
    return "{" + ",".join(map(lua, value)) + "}"


def config(name):
    session = C.SESSIONS[name]
    keys = ("weather", "history", "lastMove", "partyIndex", "typeLast", "roll", "foeGuess", "execute", "action")
    rows = []
    for row in session["rows"]:
        spec = {k: row[k] for k in keys if k in row}
        spec.update(name=row["name"], mons=planned(session, row), aim=aim(session, row))
        rows.append(spec)
    moves = [C.SPLASH, C.PROTECT] if session.get("turns") else [C.SPLASH]
    cfg = dict(rows=rows, entry=session["entry"], doubles=session["doubles"], turns=bool(session.get("turns")),
               players=[dict(species=C.SNORLAX, level=50, moves=moves)] * 3, orFlags=session.get("orFlags"),
               trainer=session["trainer"], tableFlags=session["table"], inverse=INVERSE)
    if session["entry"] == "tower":
        cfg["challenge"] = session["challenge"]
        cfg["lobby"], cfg["floor"] = tower_maps(session["floors"][0])
    else:
        cfg["foes"] = [dict(species=C.SNORLAX, level=50, moves=[C.POUND] * 4)] * (2 if session["doubles"] else 1)
    return cfg


def run(args, work, mgba, label, name, stub, info):
    table, ranges, _, _ = info
    folder = work / f"{label}-{name}"
    if folder.exists():
        shutil.rmtree(folder)
    folder.mkdir()
    rom = Path(shutil.copy(work / "roms" / f"{ROMS[label][0]}.gba", folder))
    log, script = folder / "run.log", folder / "autorun.lua"
    cfg = config(name)
    cfg.update(sym=table, sites=ranges, stub=list(stub), log=str(log), dir=folder.as_posix(),
               stampHistory=ROMS[label][1] == "fixed")
    body = ",".join(f"{k}={lua(v)}" for k, v in cfg.items() if v is not None)
    script.write_text(f"local CFG = {{{body}}}\n" + (HERE / "ai_formats_test.lua").read_text())
    (mgba.parent / "qt.ini").write_text(autorun_entry(script))
    command = [str(mgba)]
    for option in ("videoSync=0", "audioSync=0", "mute=1", "fpsTarget=900"):
        command += ["-C", option]
    process = subprocess.Popen(command + [str(rom)])
    try:
        stalled = watch(process, log, args.timeout, args.stall)
    finally:
        if process.poll() is None:
            process.kill()  # only the mGBA process started here
            process.wait()
    if stalled:
        lines = log.read_text(errors="replace").splitlines() if log.exists() else []
        print(f"stall {label} {name}: {stalled}, mGBA ended; last line {lines[-1:]}", flush=True)
    return stalled


def watch(process, log, timeout, stall):
    """Wait for the script to finish. Returns why it was given up on, or None."""
    started = changed = time.time()
    size = -1
    while process.poll() is None:
        now = time.time()
        if log.exists():
            if "\ndone|" in log.read_text(errors="replace"):
                return None
            if log.stat().st_size != size:
                size, changed = log.stat().st_size, now
        if now - changed > stall:
            return f"no new log line for {stall}s"
        if now - started > timeout:
            return f"not done after {timeout}s"
        time.sleep(0.5)
    return None


def selection_problems(roms, sessions, known=None):
    """A request must name something, once."""
    problems = []
    for what, values, valid in (("ROM", roms, ROMS), ("session", sessions, known or C.SESSIONS)):
        if not values:
            problems.append(f"empty {what} selection")
        twice = [v for v, n in collections.Counter(values).items() if n > 1]
        if twice:
            problems.append(f"duplicate {what} request: {', '.join(twice)}")
        unknown = [v for v in values if v not in valid]
        if unknown:
            problems.append(f"unknown {what}: {', '.join(unknown)}")
    return problems


def load_roms(work, roms):
    """(script labels, {rom: why it cannot be judged}) from work/symbols.json and
    work/roms. Every requested ROM needs its metadata, ROM and matching ELF."""
    labels, rejected = {}, {}
    try:
        saved = json.loads((work / "symbols.json").read_text())
        if not isinstance(saved, dict):
            raise ValueError("not an object")
    except (OSError, ValueError) as error:
        return labels, {label: f"no readable {work / 'symbols.json'}: {error}" for label in roms}
    for label in roms:
        stem = ROMS[label][0]
        entry = saved.get(label)
        if not isinstance(entry, dict):
            rejected[label] = f"missing ROM metadata for {label} ({stem}) in {work / 'symbols.json'}"
            continue
        try:
            assert entry["rom"] == stem
            hashes = {".gba": str(entry["sha1"]), ".elf": str(entry["elf_sha1"])}
            found = [(int(address), str(name)) for address, name in entry["labels"]]
            assert found
        except (KeyError, TypeError, ValueError, AssertionError):
            rejected[label] = f"bad ROM metadata for {label} ({stem}) in {work / 'symbols.json'}"
            continue
        problems = []
        for suffix, sha1 in hashes.items():
            path = work / "roms" / f"{stem}{suffix}"
            if not path.is_file():
                problems.append(f"missing {'ROM' if suffix == '.gba' else 'ELF'} file {path}")
            elif hashlib.sha1(path.read_bytes()).hexdigest() != sha1:
                problems.append(f"{path} does not match symbols.json")
        if problems:
            rejected[label] = f"{label} ({stem}): " + "; ".join(problems)
        else:
            labels[label] = found
    return labels, rejected


def judge_session(label, name, log, labels):
    """[(row, family, problems, detail)] for one log, the route check first."""
    session = C.SESSIONS[name]
    everything = ["entry"] + [row["name"] for row in session["rows"]]
    families = ["entry"] + [row["family"] for row in session["rows"]]
    try:
        records = L.read(log)
    except OSError as error:
        return [(row, family, [f"missing session log {log} ({error.strerror})"], "")
                for row, family in zip(everything, families)]
    try:
        problems, detail = judge_entry(name, records)
    except Exception as error:  # a defect of the judge must not hide the other sessions
        problems, detail = [f"unreadable session records: {error!r}"], ""
    found = [("entry", "entry", problems, detail)]
    rows = L.split(records)[1]
    counts = collections.Counter(row_name for row_name, _ in rows)
    by_name = dict(rows)
    for row in session["rows"]:
        if counts[row["name"]] != 1:
            problems, detail = [f"{counts[row['name']]} records of this row"], ""
        else:
            problems, detail = judge(ROMS[label][1], name, row, by_name[row["name"]], labels)
        found.append((row["name"], row["family"], problems, detail))
    return found


def report(work, roms, sessions, labels, out=print, rejected=None):
    """Judge the logs under work. Returns {(rom, session/row): passed}. Every
    requested verdict appears: a rejected ROM or a missing log fails its rows."""
    verdicts, totals = {}, collections.Counter()
    for name in sessions:
        for label in roms:
            if label in (rejected or {}):
                rows = [("entry", "entry")] + [(r["name"], r["family"]) for r in C.SESSIONS[name]["rows"]]
                found = [(row, family, [rejected[label]], "") for row, family in rows]
            else:
                found = judge_session(label, name, work / f"{label}-{name}" / "run.log", labels[label])
            for row_name, family, problems, detail in found:
                verdicts[label, f"{name}/{row_name}"] = not problems
                totals[label, family, name, not problems] += 1
                verdict = "FAIL" if problems else "PASS"
                out(f"{label} {name}/{row_name} {verdict} {detail}" + (" :: " + "; ".join(problems) if problems else ""))
    for label, family, name in sorted({key[:3] for key in totals}):
        passed, failed = totals[label, family, name, True], totals[label, family, name, False]
        out(f"total {label} family={family} session={name}: {passed}/{passed + failed} passed")
    for label in roms:
        passed = sum(v for (rom, _), v in verdicts.items() if rom == label)
        out(f"total {label}: {passed}/{sum(rom == label for rom, _ in verdicts)} passed")
    return verdicts


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--mgba", default=r"C:\mGBA-0.11.0\mGBA.exe")
    parser.add_argument("--msys", default=r"C:\msys64")
    parser.add_argument("--workdir", default=str(REPO / "build" / "ai-formats" / "runs"),
                        help="must be outside %%TEMP%%, or mGBA stops on a warning dialog")
    parser.add_argument("--romdir", default=str(REPO), help="folder with the .gba and .elf pairs")
    parser.add_argument("--roms", nargs="*", default=list(ROMS))
    parser.add_argument("--sessions", nargs="*", default=list(C.SESSIONS))
    parser.add_argument("--timeout", type=int, default=600, help="seconds per mGBA run")
    parser.add_argument("--stall", type=int, default=120,
                        help="seconds without a new log line before mGBA is ended")
    parser.add_argument("--inventory", action="store_true")
    parser.add_argument("--replay", action="store_true")
    args = parser.parse_args()

    problems = selection_problems(args.roms, args.sessions)
    if problems:
        sys.exit("refused: " + "; ".join(problems))

    if args.inventory:
        keys = [f"{label}/{name}/{row}" for label in args.roms for name in args.sessions
                for row in ["entry"] + [r["name"] for r in C.SESSIONS[name]["rows"]]]
        print(json.dumps({key: "PASS" for key in keys}))
        return

    work = Path(args.workdir).resolve()
    rejected = {}
    if args.replay:
        labels, rejected = load_roms(work, args.roms)
    else:
        work.mkdir(parents=True, exist_ok=True)
        (work / "roms").mkdir(exist_ok=True)
        mgba = work / "mgba" / Path(args.mgba).name
        if not mgba.exists():
            shutil.copytree(Path(args.mgba).parent, mgba.parent,
                            ignore=shutil.ignore_patterns("qt.ini", "config.ini", "library.sqlite3"))
        if not (mgba.parent / "portable.ini").exists():
            sys.exit(f"{mgba.parent} is not portable: mGBA would use the user's settings")
        stub = build_stub(args, work)
        if MAILBOX + 48 > STUB or STUB + len(stub) > PARTY:
            sys.exit("the stub does not fit between the mailbox and the party")
        info, record = {}, {}
        for label in args.roms:
            stem = ROMS[label][0]
            for suffix in (".gba", ".elf"):
                shutil.copy(Path(args.romdir) / f"{stem}{suffix}", work / "roms" / f"{stem}{suffix}")
            info[label] = symbols(args, work / "roms" / f"{stem}.elf")
            gba = (work / "roms" / f"{stem}.gba").read_bytes()
            elf = (work / "roms" / f"{stem}.elf").read_bytes()
            record[label] = dict(rom=stem, size=len(gba), sha1=hashlib.sha1(gba).hexdigest(),
                                 sha256=hashlib.sha256(gba).hexdigest(), elf_sha1=hashlib.sha1(elf).hexdigest(),
                                 stub_bytes=len(stub), labels=info[label][2], preflight=info[label][3])
            print(f"rom {label}: {stem}.gba {len(gba)} bytes SHA-1 {record[label]['sha1']} "
                  f"elf SHA-1 {record[label]['elf_sha1']} preflight {info[label][3]}", flush=True)
        (work / "symbols.json").write_text(json.dumps(record))
        labels = {label: info[label][2] for label in args.roms}
        for name in args.sessions:
            for label in args.roms:
                (work / f"{label}-{name}" / "run.log").unlink(missing_ok=True)
        stalls = 0
        for name in args.sessions:
            for label in args.roms:
                if stalls >= 2:  # give the slot back; the runs left are reported as failed
                    print(f"not running {label} {name}: {stalls} runs stalled", flush=True)
                    continue
                print(f"running {label} {name}", flush=True)
                stalls += bool(run(args, work, mgba, label, name, stub, info[label]))
    verdicts = report(work, args.roms, args.sessions, labels, rejected=rejected)
    for reason in rejected.values():
        print("REJECTED", reason)
    sys.exit(0 if verdicts and all(verdicts.values()) else 1)


if __name__ == "__main__":
    main()
