#!/usr/bin/env python3
"""Trainer Tower Knockout, Mixed and upper floors: retail 1.1 and Definitive.

Both challenges are entered through the lobby and every floor is reached by
walking the stairs. At each trainer: the native roster, trainer and format are
recorded, one AI decision is recorded with nothing written or forced, and on
some trainers the four AI rule families' rows run from a savestate taken before
it. Battles are won by button input with two labelled fixtures: the opposing
active Pokemon's HP is set to 1 before each of the player's choices, and the
game's HealPlayerParty is called before each floor's trigger, because the Tower
does not heal between floors.

Expected rosters come from the source (tower_source.py), expected scores from
cases.py. One verdict line per ROM, session and case:

    <rom> <session>/<case> PASS|FAIL <detail>

--inventory prints the expected verdict map. --replay judges the logs already in
--workdir. --controls edits those logs in memory and requires every edit to
fail; it then alters the chosen and mon records of every native row and the mon
and history records of every rule row, which must fail for the intended reason,
and swaps in moves tied for the best score, which must pass. Neither starts
anything.
"""
import argparse
import collections
import hashlib
import importlib.util
import json
import shutil
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import tower_source as T  # noqa: E402
from record_edits import edit_record, history_edits, in_row, mon_edits, reasons_of, record_cases  # noqa: E402

# By path: run.py itself imports another module named "run" (tests/roamer).
spec = importlib.util.spec_from_file_location("aiformats_run", HERE / "run.py")
R = importlib.util.module_from_spec(spec)
spec.loader.exec_module(R)

C, L = R.C, R.L

# The rows of the four rule families; the limitation and engine rows stay with
# the 1F sessions.
FAMILIES = ("foresight", "facade", "weather", "history")
ROWS = {"floor-single": [r for r in C.SINGLES if r["family"] in FAMILIES],
        "floor-double": [r for r in C.DOUBLES if r["family"] in FAMILIES]}
for fmt, name in ((False, "floor-single"), (True, "floor-double")):
    C.SESSIONS[name] = dict(rows=ROWS[name], entry="tower", doubles=fmt,
                            types=C.TOWER | (C.TYPE_DOUBLE if fmt else 0), ai=7, trainer=0, table=0)

# challenge, floors walked from 1F, trainers (floor, battle) whose rows run
SESSIONS = {
    "knockout": dict(challenge=T.KNOCKOUT, floors=2, rows=[(1, 1), (2, 1)]),
    "mixed": dict(challenge=T.MIXED, floors=6, rows=[(1, 1), (4, 1), (6, 1)]),
}
PLAYER = dict(species=C.SNORLAX, level=50, moves=[332, C.SPLASH])  # Aerial Ace never misses
EXTRA_SYMBOLS = """HealPlayerParty CB2_EndTrainerTowerBattle gBattleOutcome gEnemyParty sTrainerTowerOpponent sLockFieldControls
HandleInputChooseTarget""".split()
WON, SINGLE_BATTLE_TRIGGER, DOUBLE_TRIGGERS = 1, [10, 13], ([9, 12], [9, 13])


def form_of(session, floor):
    return T.floors()[T.challenge_floors()[SESSIONS[session]["challenge"]][floor - 1]]["format"]


def row_set(session, floor):
    return "floor-double" if form_of(session, floor) == T.DOUBLE else "floor-single"


def battles(session):
    """[(floor, battle, row set or None)] in the order played."""
    plan = SESSIONS[session]
    return [(floor, index, row_set(session, floor) if (floor, index) in plan["rows"] else None)
            for floor in range(1, plan["floors"] + 1)
            for index in range(1, T.battles_on(plan["challenge"], floor) + 1)]


def cases(session):
    """Every verdict of a session, as (case, family)."""
    found = [("entry", "entry")]
    for floor in range(1, SESSIONS[session]["floors"] + 1):
        found.append((f"F{floor}/floor", "floor"))
        for number, index, rows in battles(session):
            if number != floor:
                continue
            key = f"F{floor}B{index}"
            found += [(f"{key}/battle", "battle"), (f"{key}/native", "native")]
            found += [(f"{key}/{row['name']}", row["family"]) for row in ROWS.get(rows, [])]
    return found


def trigger_of(session, floor):
    return DOUBLE_TRIGGERS[1] if form_of(session, floor) == T.DOUBLE else SINGLE_BATTLE_TRIGGER


def expected_events(session):
    plan = SESSIONS[session]
    events = [("route", "menu", C.MENU_YES_NO_INFO), ("route", "menu", C.MENU_TOWER_MODE),
              ("route", "challenge", plan["challenge"])]
    for floor in range(1, plan["floors"] + 1):
        events += [("route", "floor", 2, floor, *C.ARRIVE), ("route", "healed", floor),
                   ("route", "trigger", *trigger_of(session, floor))]
        for number, index, rows in battles(session):
            if number != floor:
                continue
            key = f"F{floor}B{index}"
            events += [("route", "dobattle"), ("route", "roster"), ("route", "savestate", None)]
            events += [("row", f"{key}/{row['name']}") for row in ROWS.get(rows, [])]
            events += [("row", f"{key}/native"), ("route", "outcome")]
        events += [("route", "cleared")]
    return events


# --- judging ---------------------------------------------------------------------
def segments(records):
    """({floor: its route records}, {(floor, battle): roster, outcome, savestate}).
    A floor starts at its arrival record, a battle at its roster."""
    floors, fights, floor, fight = collections.defaultdict(list), {}, None, None
    for record in records:
        if record[0] != "route" or L.malformed(record):
            continue
        sub = record[1]
        if sub == "floor":
            floor, fight = int(record[3]), None
        if floor is not None:
            floors[floor].append(record)
        if sub == "cleared":
            floor = None  # what follows belongs to the next arrival, if there is one
        if sub == "roster":
            fight = (int(record[2]), int(record[3]))
            fights.setdefault(fight, collections.defaultdict(list))
        if sub in ("roster", "outcome", "savestate") and fight:
            fights[fight][sub].append(record[2:])
        if sub == "outcome":
            fight = None
    return floors, fights


def judge_floor(session, floor, floors):
    """The evidence that this floor was reached, fought and cleared."""
    by = collections.defaultdict(list)
    for record in floors.get(floor, []):
        by[record[1]].append(record[2:])
    count = T.battles_on(SESSIONS[session]["challenge"], floor)
    problems = []
    if by["floor"] != [["2", str(floor), *map(str, C.ARRIVE)]]:
        problems.append(f"missing progression evidence: arrival on {floor}F, found {by['floor']}")
    if len(by["dobattle"]) != count:
        problems.append(f"{len(by['dobattle'])} battle entries, wanted {count}")
    outcomes = [int(v[0]) for v in by["outcome"]]
    if outcomes != [WON] * count:
        problems.append(f"missing progression evidence: battle outcomes {outcomes}, wanted {[WON] * count}")
    cleared = [int(v[0]) for v in by["cleared"]]
    if cleared != [floor]:
        problems.append(f"missing progression evidence: floors cleared {cleared}, wanted [{floor}]")
    return problems, f"outcomes={outcomes} floorsCleared={cleared}"


def expected_team(session, floor, index):
    return T.battle(SESSIONS[session]["challenge"], floor, index)


def judge_battle(session, floor, index, fights):
    """Challenge, format, layout, trainer, roster and flags as the battle starts."""
    plan = SESSIONS[session]
    fight = fights.get((floor, index))
    if not fight or len(fight["roster"]) != 1:
        return ["missing progression evidence: no single roster record"], ""
    values = fight["roster"][0]
    challenge, cleared, types, layout = map(int, values[2:6])
    name, extra, party = R.numbers(values[6]), R.numbers(values[7]), bytes.fromhex(values[8])
    want = expected_team(session, floor, index)
    double = want["format"] == T.DOUBLE
    problems = []
    if challenge != plan["challenge"]:
        problems.append(f"challenge {challenge}, wanted {plan['challenge']}")
    if cleared != floor - 1:
        problems.append(f"{cleared} floors cleared before the battle, wanted {floor - 1}")
    flags = C.TOWER | (C.TYPE_DOUBLE if double else 0)
    if types & ~0x24 != flags:
        problems.append(f"battle type flags {types & ~0x24}, wanted {flags}")
    if layout != T.layout_id(floor, want["format"]):
        problems.append(f"layout {layout}, wanted {T.layout_id(floor, want['format'])}")
    shown = name[:name.index(255)] if 255 in name else name
    if list(shown) != want["name_bytes"]:
        problems.append(f"trainer name bytes {list(shown)}, wanted {want['name']}")
    if extra != (want["format"], want["facility"]):
        problems.append(f"trainer format and class {extra}, wanted {(want['format'], want['facility'])}")
    team = [T.decrypt(party[i:i + 100]) for i in range(0, len(party), 100)]
    if len(team) != 6:
        problems.append(f"party record of {len(party)} bytes")
    for slot, got in enumerate(team):
        mon = want["team"][slot] if slot < len(want["team"]) else None
        if mon is None:
            if got is not None:
                problems.append(f"party slot {slot} holds species {got['species']}, wanted nothing")
            continue
        if got is None:
            problems.append(f"party slot {slot} is empty, wanted species {mon['species']}")
            continue
        wanted = dict(mon, level=PLAYER["level"], checksum_ok=True)
        wrong = {k: got[k] for k in wanted if got[k] != wanted[k]}
        if wrong:
            problems.append(f"party slot {slot}: {wrong}, wanted {({k: wanted[k] for k in wrong})}")
    if fight["outcome"] and int(fight["outcome"][0][1]) & ~0x24 != flags:
        problems.append(f"battle type flags at the end {int(fight['outcome'][0][1]) & ~0x24}, wanted {flags}")
    detail = (f"challenge={challenge} format={T.FORMAT_NAMES[want['format']]} layout={layout} "
              f"trainer={want['name']} class={extra[-1] if extra else '?'} "
              f"species={[m['species'] for m in team if m]} flags={types & ~0x24}")
    return problems, detail


def sides(want):
    """(AI battlers, player battlers) of an expected battle."""
    return ((1, 3), (0, 2)) if want["format"] == T.DOUBLE else ((1,), (0,))


def judge_native(session, floor, index, rows):
    """One decision with nothing written or forced: flags, actor, target, scoring
    inputs, scores and choice, and the AI's Pokemon as the roster has it. Each AI
    battler has exactly one chosen record, and each decision exactly one mon
    record for every battler on the field; no other battler has either."""
    name = f"F{floor}B{index}/native"
    want = expected_team(session, floor, index)
    double = want["format"] == T.DOUBLE
    deciders, players = sides(want)
    types = C.TOWER | (C.TYPE_DOUBLE if double else 0)
    bad = [f"unreadable records: {L.where(r)}: {reason}" for r in rows if (reason := L.malformed(r))]
    if bad:
        return bad, ""
    by = collections.defaultdict(list)
    for record in rows:
        by[record[0]].append(record[1:])
    problems, parts = [], []
    flags = {int(v[0]): (int(v[1]) & ~0x24, int(v[2]), int(v[3]), int(v[4])) for v in by["flags"]}
    if len(by["flags"]) != len(deciders) or flags != {b: (types, 7, 0, 0) for b in deciders}:
        problems.append(f"flags records {flags}, wanted {(types, 7, 0, 0)} for battlers {deciders}")
    # Every record is kept: a second one must not overwrite the first.
    records_of = collections.defaultdict(list)
    for battler, move in by["chosen"]:
        records_of[int(battler)].append(int(move))
    chosen = {}
    for battler in sorted(set(deciders) | set(records_of)):
        moves = records_of.get(battler, [])
        if battler not in deciders:
            problems.append(f"{name}: unexpected chosen record for battler {battler} "
                            f"(moves {moves}, wanted records for battlers {list(deciders)} only)")
        elif not moves:
            problems.append(f"{name}: missing chosen record for battler {battler}")
        elif len(moves) > 1:
            problems.append(f"{name}: duplicate chosen records for battler {battler} "
                            f"(moves {moves}, wanted exactly one)")
        else:
            chosen[battler] = moves[0]
    decided = [int(v[0]) for v in by["decide"]]
    if sorted(decided) != list(deciders):
        problems.append(f"decisions by battlers {decided}, wanted {list(deciders)}")
        return problems, ""
    # A decision's scoring inputs are the mon records up to the next decision.
    # Every one is kept, as with the chosen records.
    decisions = []
    for record in rows:
        if record[0] == "decide":
            decisions.append((record, collections.defaultdict(list)))
        elif record[0] == "mon":
            if decisions:
                decisions[-1][1][int(record[1])].append(record[2:])
            else:
                problems.append(f"{name}: mon record for battler {int(record[1])} before any decision")
    field = sorted(deciders + players)
    for record, mons in decisions:
        battler, target = int(record[1]), int(record[7])
        scores = [int(v) for v in record[3:7]]
        if target not in players:
            problems.append(f"battler {battler} aimed at battler {target}, wanted one of {players}")
        for other in sorted(set(field) | set(mons)):
            count = len(mons.get(other, []))
            whose = f"for battler {other} at battler {battler}'s decision"
            if other not in field:
                problems.append(f"{name}: unexpected mon record {whose} "
                                f"({count} found, wanted battlers {field} only)")
            elif not count:
                problems.append(f"{name}: missing mon record {whose}")
            elif count > 1:
                problems.append(f"{name}: duplicate mon records {whose} ({count} found, wanted exactly one)")
        # Species, moves and choice need the decider's own record; see above if not.
        if len(mons.get(battler, [])) != 1:
            continue
        species, moves = int(mons[battler][0][0]), R.numbers(mons[battler][0][15])
        mon = want["team"][deciders.index(battler)]
        if species != mon["species"] or list(moves) != mon["moves"]:
            problems.append(f"battler {battler} is species {species} with moves {list(moves)}, "
                            f"wanted {mon['species']} with {mon['moves']}")
        usable = [score for score, move in zip(scores, moves) if move]
        picked = [score for score, move in zip(scores, moves) if move and move == chosen.get(battler)]
        # Without exactly one record there is no choice to score; reported above.
        if battler in chosen and (not picked or max(picked) != max(usable)):
            problems.append(f"battler {battler} chose move {chosen[battler]}, not a best score of {scores}")
        parts.append(f"b{battler}>b{target} species={species} moves={list(moves)} scores={scores} "
                     f"chose={chosen.get(battler)}")
    commands = sum(1 for _ in by["cmd"])
    strangers = [v for v in by["cmd"] if int(v[0]) not in deciders or int(v[1]) not in players]
    if strangers:
        problems.append(f"{len(strangers)} AI commands by another actor or target")
    return problems, f"flags={types}/ai7 " + " ".join(parts) + f" scoreCommands={commands}"


def judge_log(kind, session, records, labels):
    """{case: (problems, detail)} for one log."""
    results = {}
    problems = L.marker_problems(records) + L.session_problems(records)
    problems += L.event_problems(records, expected_events(session), R.ROUTE_LABELS)
    results["entry"] = problems, f"floors walked={SESSIONS[session]['floors']}"
    floors, fights = segments(records)
    rows = L.split(records)[1]
    counts = collections.Counter(name for name, _ in rows)
    by_name = dict(rows)

    def guard(case, function, *args):
        try:
            results[case] = function(*args)
        except Exception as error:  # a damaged log must not stop the other cases
            results[case] = [f"unreadable records: {error!r}"], ""

    def row_case(case, function, *args):
        if counts[case] != 1:
            results[case] = [f"{counts[case]} records of this row"], ""
        else:
            guard(case, function, *args)

    for floor in range(1, SESSIONS[session]["floors"] + 1):
        guard(f"F{floor}/floor", judge_floor, session, floor, floors)
    for floor, index, name in battles(session):
        key = f"F{floor}B{index}"
        guard(f"{key}/battle", judge_battle, session, floor, index, fights)
        row_case(f"{key}/native", judge_native, session, floor, index, by_name.get(f"{key}/native"))
        for row in ROWS.get(name, []):
            case = f"{key}/{row['name']}"
            row_case(case, R.judge, kind, name, row, by_name.get(case), labels)
    return results


def report(work, roms, sessions, labels, out=print, rejected=None):
    verdicts = {}
    for session in sessions:
        for label in roms:
            log = work / f"{label}-{session}" / "run.log"
            if label in (rejected or {}):
                results = {case: ([rejected[label]], "") for case, _ in cases(session)}
            else:
                try:
                    results = judge_log(R.ROMS[label][1], session, L.read(log), labels[label])
                except OSError as error:
                    results = {case: ([f"missing session log {log} ({error.strerror})"], "")
                               for case, _ in cases(session)}
            for case, _ in cases(session):
                problems, detail = results[case]
                verdicts[label, f"{session}/{case}"] = not problems
                out(f"{label} {session}/{case} {'FAIL' if problems else 'PASS'} {detail}"
                    + (" :: " + "; ".join(problems) if problems else ""))
    for label in roms:
        found = [passed for (rom, _), passed in verdicts.items() if rom == label]
        out(f"total {label}: {sum(found)}/{len(found)} passed")
    return verdicts


# --- negative controls -------------------------------------------------------------
def edit_route(records, sub, index, value, which=0):
    """Replace field `index` of the which-th route record of a kind."""
    result = [list(r) for r in records]
    found = [r for r in result if r[:2] == ["route", sub]]
    if len(found) <= which:
        return None
    found[which][index] = value(found[which][index])
    return result


def drop_route(records, sub, which=0):
    found = [i for i, r in enumerate(records) if r[:2] == ["route", sub]]
    if len(found) <= which:
        return None
    return [list(r) for i, r in enumerate(records) if i != found[which]]


def plus(amount):
    return lambda v: str(int(v) + amount)


def other_first_letter(name):
    first, rest = name.split(",", 1)
    return f"{int(first) + 1},{rest}"


def party_byte(at):
    return lambda v: v[:2 * at] + f"{int(v[2 * at:2 * at + 2], 16) ^ 1:02x}" + v[2 * at + 2:]


def session_controls(session):
    """(name, edit, the cases that must fail). Field numbers of a roster record:
    4 challenge, 5 floors cleared, 6 types, 7 layout, 8 name, 9 format and class,
    10 party."""
    last = SESSIONS[session]["floors"]
    first = "F1B1/battle"
    return [
        ("wrong-challenge", lambda r: edit_route(r, "challenge", 2, plus(1)), ["entry"]),
        ("wrong-roster-challenge", lambda r: edit_route(r, "roster", 4, plus(1)), [first]),
        ("wrong-floor-map", lambda r: edit_route(r, "floor", 3, lambda v: "9", 1), ["entry", "F2/floor"]),
        ("wrong-floor-trigger", lambda r: edit_route(r, "trigger", 3, plus(-1)), ["entry"]),
        ("wrong-floor-count", lambda r: edit_route(r, "roster", 5, plus(1)), [first]),
        ("wrong-format-flags", lambda r: edit_route(r, "roster", 6, lambda v: str(int(v) ^ C.TYPE_DOUBLE)),
         [first]),
        ("wrong-format-layout", lambda r: edit_route(r, "roster", 7, plus(68)), [first]),
        ("wrong-trainer-name", lambda r: edit_route(r, "roster", 8, other_first_letter), [first]),
        ("wrong-trainer-class", lambda r: edit_route(r, "roster", 9, lambda v: v.split(",")[0] + ",1"), [first]),
        ("wrong-trainer-party", lambda r: edit_route(r, "roster", 10, party_byte(32)), [first]),
        ("missing-roster", lambda r: drop_route(r, "roster"), ["entry", first]),
        ("missing-heal", lambda r: drop_route(r, "healed", last - 1), ["entry"]),
        ("missing-outcome", lambda r: drop_route(r, "outcome"), ["entry", "F1/floor"]),
        ("lost-battle", lambda r: edit_route(r, "outcome", 2, lambda v: "2"), ["F1/floor"]),
        ("missing-floor-clear", lambda r: drop_route(r, "cleared", last - 1), ["entry", f"F{last}/floor"]),
        ("wrong-floor-clear", lambda r: edit_route(r, "cleared", 2, plus(-1), last - 1), [f"F{last}/floor"]),
        ("missing-upper-arrival", lambda r: drop_route(r, "floor", last - 1), ["entry", f"F{last}/floor"]),
        ("did-not-finish", lambda r: [list(f) for f in r if f[0] != "done"], ["entry"]),
        ("native-wrong-ai-flags", lambda r: native_edit(r, "flags", 3, plus(-4)), ["F1B1/native"]),
        ("native-wrong-actor", lambda r: native_edit(r, "decide", 1, plus(2)), ["F1B1/native"]),
        ("native-wrong-target", lambda r: native_edit(r, "decide", 7, plus(1)), ["F1B1/native"]),
        ("native-wrong-choice", lambda r: native_edit(r, "chosen", 2, plus(1000)), ["F1B1/native"]),
        ("native-wrong-species", lambda r: native_edit(r, "mon", 2, plus(1), battler=1), ["F1B1/native"]),
        ("native-missing-inputs", lambda r: native_edit(r, "mon", None, None), ["F1B1/native"]),
    ]


def native_edit(records, kind, index, value, battler=None):
    """Edit (or with no index, drop) the first such record of the first native row."""
    inside = False
    for at, record in enumerate(records):
        if record[0] == "row":
            inside = record[1].endswith("/native")
        elif inside and record[0] == kind and (battler is None or record[1] == str(battler)):
            result = [list(r) for r in records]
            if index is None:
                del result[at]
            else:
                result[at][index] = value(result[at][index])
            return result
    return None


def controls(work, roms, sessions, labels, out=print):
    """Edit each passing log in memory; the named cases must turn FAIL and every
    other case must stay PASS. Returns (caught, judged)."""
    caught = judged = 0
    for session in sessions:
        for label in roms:
            records = L.read(work / f"{label}-{session}" / "run.log")
            kind = R.ROMS[label][1]
            original = judge_log(kind, session, records, labels[label])
            if any(problems for problems, _ in original.values()):
                out(f"control {label} {session} original FAIL")
                judged += 1
                continue
            for name, edit, targets in session_controls(session):
                edited = edit(records)
                judged += 1
                if edited is None or edited == records:
                    out(f"control {label} {session} {name} FAIL: the edit did not apply")
                    continue
                failed = {case for case, (problems, _) in judge_log(kind, session, edited, labels[label]).items()
                          if problems}
                good = failed == set(targets)
                caught += good
                out(f"control {label} {session} {name} {'PASS' if good else 'FAIL'} "
                    f"failed={sorted(failed)}" + ("" if good else f" wanted={targets}"))
    out(f"controls {caught}/{judged} PASS")
    return caught, judged


# --- chosen and mon record controls -------------------------------------------------
def tied_moves(records, case, battler, moves):
    """Moves that share the chosen move's score when that is the best score."""
    scores, chosen = None, None
    for _, _, record in in_row(records, case):
        if record[:2] == ["decide", str(battler)]:
            scores = [int(v) for v in record[3:7]]
        elif record[:2] == ["chosen", str(battler)]:
            chosen = int(record[2])
    best = max(score for score, move in zip(scores, moves) if move)
    return [move for score, move in zip(scores, moves) if move and move != chosen and score == best]


def record_controls(work, roms, sessions, labels, out=print):
    """In every native row of each passing log, edit the chosen and mon records in
    memory. An altered row must fail with exactly the intended reasons; a switch
    to a move tied for the best score must still pass. Either way every other
    case must still get a verdict, and PASS. The mon and history records of every
    rule row are edited the same way, judging that row alone. Returns (good,
    judged)."""
    total = collections.Counter()

    def summary(who, count):
        for group, noun in (("chosen", "chosen"), ("mon", "mon"), ("rule", "rule-row mon"),
                            ("rule-history", "rule-row history")):
            out(f"{noun} controls {who}: {count[group, 'good']}/{count[group, 'judged']} altered rows rejected")
        out(f"tied-choice controls {who}: {count['tied', 'good']}/{count['tied', 'judged']} accepted")

    for label in roms:
        count = collections.Counter()
        for session in sessions:
            records = L.read(work / f"{label}-{session}" / "run.log")
            kind = R.ROMS[label][1]
            every = {case for case, _ in cases(session)}
            original = judge_log(kind, session, records, labels[label])
            if set(original) != every or any(problems for problems, _ in original.values()):
                out(f"record-control {label} {session} original FAIL")
                count["chosen", "judged"] += 1
                continue

            def check(group, prefix, edited, case, reasons):
                count[group, "judged"] += 1
                if edited is None or edited == records:
                    out(f"{prefix} FAIL: the edit did not apply")
                    return
                results = judge_log(kind, session, edited, labels[label])
                failed = {name for name, (problems, _) in results.items() if problems}
                good = (set(results) == every and failed == ({case} if reasons else set())
                        and reasons_of(results[case][0]) == sorted(reasons))
                count[group, "good"] += good
                out(f"{prefix} {'PASS' if good else 'FAIL'} verdicts={len(results)}/{len(every)} "
                    f":: {'; '.join(results[case][0]) or 'row passed'}")

            for floor, index, _ in battles(session):
                case = f"F{floor}B{index}/native"
                want = expected_team(session, floor, index)
                deciders, players = sides(want)
                form = "doubles" if len(deciders) == 2 else "singles"
                where = f"{label} {session} {case} {form}"
                for slot, battler in enumerate(deciders):
                    # In a single, battler 3 is the AI slot that is not there; in
                    # a double, the neighbouring battler is the player's.
                    stranger = 3 if len(deciders) == 1 else battler - 1
                    for name, replace, reasons in record_cases(case, "chosen", battler, stranger):
                        edited = edit_record(records, case, ["chosen", str(battler)], replace)
                        check("chosen", f"chosen-control {where} b{battler} {name}", edited, case, reasons)
                    for move in tied_moves(records, case, battler, want["team"][slot]["moves"]):
                        edited = edit_record(records, case, ["chosen", str(battler)],
                                             lambda r: [r[:2] + [str(move)]])
                        check("tied", f"tied-control {where} b{battler} move-{move}", edited, case, [])
                for tag, name, edited, reasons in mon_edits(records, case, deciders, sorted(deciders + players)):
                    check("mon", f"mon-control {where} {tag} {name}", edited, case, reasons)
            rows = dict(L.split(records)[1])
            for floor, index, name in battles(session):
                for row in ROWS.get(name, []):
                    case = f"F{floor}B{index}/{row['name']}"
                    only = [["row", row["name"]]] + rows[case]
                    field = range(4 if C.SESSIONS[name]["doubles"] else 2)
                    deciders = R.ai_battlers(C.SESSIONS[name])
                    for group, edits in (("rule", mon_edits(only, row["name"], deciders, field)),
                                         ("rule-history", history_edits(only, row["name"], deciders))):
                        for tag, edit_name, edited, reasons in edits:
                            count[group, "judged"] += 1
                            problems = [] if edited is None else R.judge(kind, name, row, edited[1:], labels[label])[0]
                            good = reasons_of(problems) == sorted(reasons)
                            count[group, "good"] += good
                            if not good:
                                out(f"{group}-control {label} {session} {case} {tag} {edit_name} FAIL "
                                    f":: {'; '.join(problems) or 'row passed'}")
        summary(label, count)
        total += count
    summary("total", total)
    return (sum(n for (_, what), n in total.items() if what == "good"),
            sum(n for (_, what), n in total.items() if what == "judged"))


# --- running ---------------------------------------------------------------------
def floor_grid(floor, form, fought=False):
    """fought: for the walk to the stairs, when the trainers have left their
    starting tiles (walk() goes round the ones they stand on) and the triggers
    are spent."""
    suffix, objects = {T.SINGLE: ("", []), T.DOUBLE: ("_DOUBLES", [(10, 12), (10, 13)]),
                       T.KNOCKOUT: ("_KNOCKOUT", [])}[form]
    warps = [(15, 6), (4, 6)] + ([(13, 5)] if floor > 1 else [])
    if fought and form == T.DOUBLE:
        objects = []
    elif form == T.DOUBLE:
        warps.append(tuple(DOUBLE_TRIGGERS[0]))  # walk to the lower trigger, not over the upper one
    return R.grid(f"LAYOUT_TRAINER_TOWER_{floor}F{suffix}", objects, warps)


def config(session):
    plan = SESSIONS[session]
    floors = []
    for floor in range(1, plan["floors"] + 1):
        form = form_of(session, floor)
        entries = []
        for number, index, name in battles(session):
            if number != floor:
                continue
            key = f"F{floor}B{index}"
            rows = []
            if name:
                keys = ("weather", "history", "lastMove", "partyIndex", "typeLast", "roll", "foeGuess")
                for row in ROWS[name]:
                    spec = {k: row[k] for k in keys if k in row}
                    spec.update(name=f"{key}/{row['name']}", mons=R.planned(C.SESSIONS[name], row),
                                aim=R.aim(C.SESSIONS[name], row), benchless=form == T.SINGLE)
                    rows.append(spec)
            entries.append(dict(rows=rows, native=f"{key}/native"))
        floors.append(dict(map=[2, floor], doubles=form == T.DOUBLE, trigger=trigger_of(session, floor),
                           grid=floor_grid(floor, form),
                           after=floor_grid(floor, form, fought=True), battles=entries))
    lobby = R.tower_maps(C.tower_floor(1))[0]
    return dict(entry="tower", doubles=False, turns=False, players=[PLAYER] * 3, trainer=0, tableFlags=0,
                inverse=R.INVERSE, challenge=plan["challenge"], lobby=lobby, plan=floors, rows=[])


def run(args, work, mgba, label, session, stub, info):
    table, ranges = info[0], info[1]
    folder = work / f"{label}-{session}"
    if folder.exists():
        shutil.rmtree(folder)
    folder.mkdir()
    rom = Path(shutil.copy(work / "roms" / f"{R.ROMS[label][0]}.gba", folder))
    log, script = folder / "run.log", folder / "autorun.lua"
    cfg = config(session)
    cfg.update(sym=table, sites=ranges, stub=list(stub), log=str(log), dir=folder.as_posix(),
               stampHistory=R.ROMS[label][1] == "fixed")
    body = ",".join(f"{k}={R.lua(v)}" for k, v in cfg.items() if v is not None)
    script.write_text(f"local CFG = {{{body}}}\n" + (HERE / "ai_formats_test.lua").read_text())
    (mgba.parent / "qt.ini").write_text(R.autorun_entry(script))
    command = [str(mgba)]
    for option in ("videoSync=0", "audioSync=0", "mute=1", "fpsTarget=900"):
        command += ["-C", option]
    process = subprocess.Popen(command + [str(rom)])
    try:
        stalled = R.watch(process, log, args.timeout, args.stall)
    finally:
        if process.poll() is None:
            process.kill()  # only the mGBA process started here
            process.wait()
    if stalled:
        lines = log.read_text(errors="replace").splitlines() if log.exists() else []
        print(f"stall {label} {session}: {stalled}, mGBA ended; last line {lines[-1:]}"[:400], flush=True)
    return stalled


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--mgba", default=r"C:\mGBA-0.11.0\mGBA.exe")
    parser.add_argument("--msys", default=r"C:\msys64")
    parser.add_argument("--workdir", default=str(R.REPO / "build" / "ai-formats" / "floors"),
                        help="must be outside %%TEMP%%, or mGBA stops on a warning dialog")
    parser.add_argument("--romdir", default=str(R.REPO), help="folder with the .gba and .elf pairs")
    parser.add_argument("--roms", nargs="*", default=list(R.ROMS))
    parser.add_argument("--sessions", nargs="*", default=list(SESSIONS))
    parser.add_argument("--timeout", type=int, default=900, help="seconds per mGBA run")
    parser.add_argument("--stall", type=int, default=150, help="seconds without a new log line")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--inventory", action="store_true")
    mode.add_argument("--replay", action="store_true")
    mode.add_argument("--controls", action="store_true")
    args = parser.parse_args()

    problems = R.selection_problems(args.roms, args.sessions, SESSIONS)
    if problems:
        sys.exit("refused: " + "; ".join(problems))
    if args.inventory:
        print(json.dumps({f"{label}/{session}/{case}": "PASS" for label in args.roms
                          for session in args.sessions for case, _ in cases(session)}))
        return

    work = Path(args.workdir).resolve()
    rejected = {}
    if args.replay or args.controls:
        labels, rejected = R.load_roms(work, args.roms)
    else:
        work.mkdir(parents=True, exist_ok=True)
        (work / "roms").mkdir(exist_ok=True)
        mgba = work / "mgba" / Path(args.mgba).name
        if not mgba.exists():
            shutil.copytree(Path(args.mgba).parent, mgba.parent,
                            ignore=shutil.ignore_patterns("qt.ini", "config.ini", "library.sqlite3"))
        if not (mgba.parent / "portable.ini").exists():
            sys.exit(f"{mgba.parent} is not portable: mGBA would use the user's settings")
        stub = R.build_stub(args, work)
        if R.MAILBOX + 48 > R.STUB or R.STUB + len(stub) > R.PARTY:
            sys.exit("the stub does not fit between the mailbox and the party")
        info, record = {}, {}
        for label in args.roms:
            stem = R.ROMS[label][0]
            for suffix in (".gba", ".elf"):
                shutil.copy(Path(args.romdir) / f"{stem}{suffix}", work / "roms" / f"{stem}{suffix}")
            info[label] = R.symbols(args, work / "roms" / f"{stem}.elf", EXTRA_SYMBOLS)
            gba = (work / "roms" / f"{stem}.gba").read_bytes()
            elf = (work / "roms" / f"{stem}.elf").read_bytes()
            record[label] = dict(rom=stem, size=len(gba), sha1=hashlib.sha1(gba).hexdigest(),
                                 sha256=hashlib.sha256(gba).hexdigest(), elf_sha1=hashlib.sha1(elf).hexdigest(),
                                 stub_bytes=len(stub), labels=info[label][2], preflight=info[label][3])
            print(f"rom {label}: {stem}.gba {len(gba)} bytes SHA-1 {record[label]['sha1']} "
                  f"elf SHA-1 {record[label]['elf_sha1']} preflight {info[label][3]}", flush=True)
        (work / "symbols.json").write_text(json.dumps(record))
        labels = {label: info[label][2] for label in args.roms}
        for session in args.sessions:
            for label in args.roms:
                (work / f"{label}-{session}" / "run.log").unlink(missing_ok=True)
        stalls = 0
        for session in args.sessions:
            for label in args.roms:
                if stalls >= 2:  # give the slot back; the runs left are reported as failed
                    print(f"not running {label} {session}: {stalls} runs stalled", flush=True)
                    continue
                print(f"running {label} {session}", flush=True)
                stalls += bool(run(args, work, mgba, label, session, stub, info[label]))

    if args.controls:
        if rejected:
            sys.exit("rejected: " + "; ".join(rejected.values()))
        caught, judged = controls(work, args.roms, args.sessions, labels)
        good, tried = record_controls(work, args.roms, args.sessions, labels)
        sys.exit(0 if judged and caught == judged and tried and good == tried else 1)
    verdicts = report(work, args.roms, args.sessions, labels, rejected=rejected)
    for reason in rejected.values():
        print("REJECTED", reason)
    sys.exit(0 if verdicts and all(verdicts.values()) else 1)


if __name__ == "__main__":
    main()
