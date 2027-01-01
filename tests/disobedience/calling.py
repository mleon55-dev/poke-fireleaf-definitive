#!/usr/bin/env python3
"""Disobedience with calling moves: stock FireRed/LeafGreen 1.1 against FireLeaf Definitive.

The random-move branch of IsMonDisobedient has no rule about calling moves: any
other move that passes CheckMoveLimitations can replace the selected one. These
cases take that branch into Mirror Move, Assist, Nature Power, Sleep Talk and
Metronome, through the ordinary battle menus.

Sleep Talk can replace a move but cannot call one that way. A sleeping Pokemon
that selects any move other than Snore or Sleep Talk stops in
AtkCanceller_UnableToUseMove, before the obedience check, and one that selects
Snore or Sleep Talk takes BattleScript_IgnoresWhileAsleep, before the random
branch. So the replacement is always used awake, and fails. The "asleep-" and
"wake-" cases are the rejection controls for this.

Each "ref-" case selects a move that arms nothing and reaches the same
replacement and called move. FireLeaf Definitive must do what stock does in that
run; stock must show the selected move's state where the called move reads it.
Cases without a reference must match stock exactly. The next selection in every
case is obeyed, in the same battle.

The fixture, roll setup and record format are followup_test.lua's, extended by
calling_test.lua. Logs are checked with followup.py's defects().

    python tests/disobedience/calling.py --prepare SHARED    copy ROMs and mGBA, then stop
    python tests/disobedience/calling.py                     run and judge
    python tests/disobedience/calling.py --replay            judge the saved logs again
"""
import argparse
import json
import re
import shutil
import subprocess
import sys
from pathlib import Path

import followup as f

WORK = f.REPO / "build" / "disobedience-calling"
MOVE, SPECIES, EFFECT = f.MOVE, f.SPECIES, f.EFFECT
CALL_SITES = ["Cmd_trymirrormove", "Cmd_assistattackselect", "Cmd_callterrainattack"]
PINNED_SITES = ["Cmd_setprotectlike", "BattleAI_SetupAIData", "BattleAI_ChooseMoveOrAction", "Cmd_get_ability"]

# This process only: followup.py's own runs and replays are unchanged.
f.LUA_PARTS = ("followup_test.lua", "calling_test.lua")
f.SITES = f.SITES + CALL_SITES + PINNED_SITES
f.SYMBOLS = f.SYMBOLS + CALL_SITES + PINNED_SITES + ["gBattleTerrain"]
f.FIELDS.update(call="turn actor text", stages="turn actor text")

MOVE_PP = {name: int(pp) for name, pp in re.findall(
    r"\[MOVE_(\w+)\]\s*=\s*\{.*?\.pp\s*=\s*(\d+)",
    (f.REPO / "src/data/battle_moves.h").read_text(encoding="utf-8"), re.S)}
POISON = 0x8
ATK, DEF = 1, 2
PRINTED = {"FARFETCHD": "FARFETCH'D"}

COMMAND = {"MIRROR_MOVE": "Cmd_trymirrormove", "ASSIST": "Cmd_assistattackselect",
           "NATURE_POWER": "Cmd_callterrainattack", "METRONOME": "Cmd_metronome",
           "SLEEP_TALK": "Cmd_trychoosesleeptalkmove"}
TARGETS_BOTH = {name for name, body in re.findall(
    r"\[MOVE_(\w+)\]\s*=\s*\{(.*?)\n    \}",
    (f.REPO / "src/data/battle_moves.h").read_text(encoding="utf-8"), re.S)
    if re.search(r"\.target\s*=\s*MOVE_TARGET_BOTH\b", body)}
NOTHING_ARMED = (0, 1, 0)
ARMED = {"FACADE": (0, 2, 0), "REVENGE": (0, 2, 0), "BODY_SLAM": (EFFECT["PARALYSIS"], 1, 0)}
TWO_TURN = {"FLY": ("flew up high!", f.ON_AIR), "SKULL_BASH": ("lowered its head!", 0)}
CHARGE_STAGES = {"SKULL_BASH": {DEF: 1}}
FAILED = {"MIRROR_MOVE": "The MIRROR MOVE failed!", "ASSIST": "But it failed!",
          "SLEEP_TALK": "But it failed!"}


def all_cases():
    cases = {}

    def add(name, species, level, selected, replacement, foe, *, called=None, status=None,
            hits=(), leak=None, next_hits=None, stages=None, partner=None, double=False,
            retarget=1, role="replace", ref=None):
        """called is the move the replacement resolves to (None: it fails or changes
        nothing else). hits are Definitive's (target, multiplier) pairs; leak is
        stock's where the selected move's state changes them."""
        assert name not in cases, name
        case = f.build_case(name, species, level, selected, replacement, foe, double=double,
                            retarget=retarget, role=role, ref=ref,
                            called=called if replacement == "METRONOME" else None,
                            obey=(255,) if role == "asleep" else (255, 0, 1))
        case["attackerStatus"] = status
        if partner is not None:
            moves = [MOVE[m] for m in partner]
            member = {"species": SPECIES["RATTATA"], "level": 30, "moves": moves, "traded": False}
            case["party"] = [case["party"][0], member]
        case.update(resolved=called, hits=list(hits), leak=list(hits if leak is None else leak),
                    nextHits=list(hits if next_hits is None else next_hits), stages=stages or {})
        cases[name] = case

    def pair(name, species, level, selected, neutral, replacement, foe, *, leak=None, **kwargs):
        """A replacement after an armed selected move, and after one that arms nothing."""
        add("ref-" + name, species, level, neutral, replacement, foe, **kwargs)
        add(name, species, level, selected, replacement, foe, leak=leak, ref="ref-" + name, **kwargs)

    # Farfetch'd is slower than Staryu, so Swift has hit it before it acts.
    duck = ("FARFETCHD", 30, "FACADE", "LEER", "MIRROR_MOVE")
    pair("mirrormove", *duck, "swift", called="SWIFT", status=POISON, hits=[(1, 1)], leak=[(1, 2)])
    pair("mirrormove-failed", *duck, "plain", status=POISON)
    skitty = ("SKITTY", 30, "FACADE", "GROWL", "ASSIST", "plain")
    # Protect is first in the partner's list, so rolling the first eligible move
    # gives Tackle only if Protect is left out.
    pair("assist", *skitty, called="TACKLE", status=POISON, partner=["PROTECT", "TACKLE"],
         hits=[(1, 1)], leak=[(1, 2)])
    pair("assist-failed", *skitty, status=POISON)
    nuzleaf = ("NUZLEAF", 30, "FACADE", "HARDEN", "NATURE_POWER", "plain")
    pair("naturepower", *nuzleaf, called="SWIFT", status=POISON, hits=[(1, 1)], leak=[(1, 2)])
    snorlax = ("SNORLAX", 40, "BODY_SLAM", "DEFENSE_CURL", "SLEEP_TALK", "plain")
    pair("sleeptalk", *snorlax)
    pair("wake-sleeptalk", *snorlax, status=1)

    # Doubles: Swift hits both foes, so only the first target keeps stock's multiplier.
    both, doubled = [(1, 1), (3, 1)], [(1, 2), (3, 1)]
    pair("double-mirrormove", *duck, "swift", called="SWIFT", status=POISON, double=True,
         hits=both, leak=doubled)
    # The partner is on the field here. Splash would be eligible too, so the first
    # eligible move is still Tackle only if Protect is left out.
    pair("double-assist", *skitty, called="TACKLE", status=POISON, double=True, retarget=3,
         partner=["PROTECT", "TACKLE"], hits=[(3, 1)], leak=[(3, 2)])
    pair("double-naturepower", *nuzleaf, called="SWIFT", status=POISON, double=True,
         hits=both, leak=doubled)

    # Metronome. Each called move clears or never reads the multiplier before a hit.
    machop = ("MACHOP", 30, "REVENGE", "LEER", "METRONOME", "swift")
    pair("metronome-fly", *machop, called="FLY", hits=[(1, 1)])
    pair("metronome-skullbash", *machop, called="SKULL_BASH", hits=[(1, 1)])
    pair("metronome-furyswipes", *machop, called="FURY_SWIPES", hits=[(1, 1)] * 3)
    pair("metronome-swordsdance", *machop, called="SWORDS_DANCE", stages={ATK: 2})
    pair("double-metronome-fly", *machop, called="FLY", double=True, retarget=3, hits=[(3, 1)])

    # Rejection controls: asleep with Sleep Talk in the other slot.
    for selected in ("BODY_SLAM", "SNORE"):
        add(f"asleep-{selected.lower().replace('_', '')}-sleeptalk", "SNORLAX", 40, selected,
            "SLEEP_TALK", "plain", status=f.SLEEP_TURNS, role="asleep",
            called="BODY_SLAM" if selected == "BODY_SLAM" else "SNORE", next_hits=[(1, 1)])
    return cases


CASES = all_cases()


def text_of(window):
    return " / ".join(r["text"] for r in f.of(window, "msg"))


def after_obedience(window):
    """The records after the obedience check, or all of them if there was none."""
    for index, record in enumerate(window):
        if record["kind"] == "branch":
            return window[index:]
    return window


def canc_moves(window):
    return [r["move"] for r in f.of(window, "canc")]


def calls(window):
    return [r["text"].split()[0] for r in f.of(window, "call")]


def stage_change(window):
    """{(battler, stat): change} over one action."""
    found = [[[int(v) for v in part.split(",")] for part in r["text"].split(";")]
             for r in f.of(window, "stages")]
    if len(found) != 2:
        return None
    return {(b, s): after - before for b, (old, new) in enumerate(zip(*found))
            for s, (before, after) in enumerate(zip(old, new)) if after != before}


def names(moves):
    return [f.MOVE_NAME.get(m, f"move {m}") for m in moves]


def out_of_order(window):
    """(damage record, last execution record or None) for each damage record in one
    action that does not follow the execution of its own move on its own target. A
    multi-hit move runs once for all its hits, and Swift in doubles once per foe."""
    ran, found = None, []
    for record in window:
        if record["kind"] == "canc":
            ran = record
        elif record["kind"] == "dmg" \
                and (ran is None or (ran["target"], ran["move"]) != (record["target"], record["move"])):
            found.append((record, ran))
    return found


def judge(case, kind, records):
    """Problems with what one run did. The log must already have passed defects()."""
    problems, where = [], ""

    def check(condition, text):
        if not condition:
            problems.append(where + text)

    def about(number):
        """Name the attacker action, counted from 1, that the next checks are about."""
        nonlocal where
        where = f"action {number} (turn {own[number - 1][0]['turn']}): "

    attacker, role = case["attacker"], case["role"]
    battlers = 4 if case["double"] else 2
    selected, replacement = case["selectedName"], case["replacementName"]
    resolved = case["resolved"]
    species = PRINTED.get(case["species"], case["species"])
    two_turn = resolved in TWO_TURN and replacement == "METRONOME"

    # A move aimed at both foes runs its script once per foe in doubles.
    passes = 2 if case["double"] and resolved in TARGETS_BOTH else 1
    resolved_passes = [MOVE[resolved]] * passes if resolved else []

    menus = f.of(records, "menu", actor=attacker)
    check([m["selection"] for m in menus] == [1, 2, 3], f"attacker menus {[m['selection'] for m in menus]}")
    own = f.actions(records, attacker)
    wanted_actions = 4 if two_turn else 2
    if len(own) != wanted_actions:
        problems.append(f"{len(own)} attacker actions, wanted {wanted_actions}")
        return problems
    for number, (_, ran_in, _) in enumerate(own, 1):
        about(number)
        for hit, ran in out_of_order(ran_in):
            last = "no move had run" if ran is None else f"last run {names([ran['move']])[0]} on battler {ran['target']}"
            check(False, f"damage does not follow its execution record: {names([hit['move']])[0]} "
                         f"on battler {hit['target']}, {last}")
    about(1)
    use, window, done = own[0]
    after = after_obedience(window)
    gates = f.of(window, "gate")
    asleep_cancel = role == "asleep" and selected == "BODY_SLAM"
    if len(gates) != (0 if asleep_cancel else 1):
        check(False, f"{len(gates)} obedience checks in the first action")
        return problems

    armed = NOTHING_ARMED if selected not in ARMED else ARMED[selected]
    pending = (armed[0], armed[1], 0, 0, armed[2]) if kind == "stock" else f.CLEAR
    rolls = len(f.of(window, "rand", caller="IsMonDisobedient"))
    if gates:
        gate = gates[0]
        check(gate["move"] == MOVE[selected], f"selected {gate['move']}, wanted {MOVE[selected]}")
        got = (gate["effect"], gate["mult"], gate["markers"])
        # Snore's script arms its flinch after the obedience check.
        check(got == armed, f"armed {got}, wanted {armed}")
    branch = [(r["result"], r["script"], r["called"]) for r in f.of(window, "branch")]
    jumps = [(r["called"], (r["effect"], r["mult"], r["power"], r["type"], r["markers"]))
             for r in f.of(window, "jump")]
    got_hits = [(r["target"], r["mult"]) for r in f.of(window, "dmg")]
    pp = done["pp"][attacker]
    full = 100 * MOVE_PP[selected] + MOVE_PP[replacement]

    if role == "replace":
        check(rolls == 3, f"{rolls} obedience rolls, wanted 3")
        wanted = [(2, "BattleScript_IgnoresAndUsesRandomMove", MOVE[replacement])]
        check(branch == wanted, f"branch {branch}, wanted {wanted}")
        wanted_jumps = [(MOVE[replacement], pending)]
        if replacement == "ASSIST" and resolved:
            wanted_jumps.append((MOVE[resolved], pending))
        check(jumps == wanted_jumps, f"jumps {jumps}, wanted {wanted_jumps}")
        wanted_calls = [] if replacement == "SLEEP_TALK" else [COMMAND[replacement]]
        check(calls(window) == wanted_calls, f"calling commands {calls(window)}, wanted {wanted_calls}")
        wanted_moves = [MOVE[replacement]] + resolved_passes
        check(canc_moves(after) == wanted_moves,
              f"moves run {names(canc_moves(after))}, wanted {names(wanted_moves)}")
        texts = text_of(window)
        check("ignored orders!" in texts, f"no ignored-orders message: {texts}")
        check(f"{species} used {f.MOVE_NAME[MOVE[replacement]]}!" in texts,
              f"{replacement} not announced: {texts}")
        check(("fast asleep" in texts) is False, f"asleep message: {texts}")
        check(("woke up!" in texts) == (case["attackerStatus"] == 1), f"wake message: {texts}")
        if replacement == "NATURE_POWER":
            check(f"NATURE POWER turned into {f.MOVE_NAME[MOVE[resolved]]}!" in texts,
                  f"no Nature Power message: {texts}")
        elif resolved and not two_turn:
            check(f"{species} used {f.MOVE_NAME[MOVE[resolved]]}!" in texts,
                  f"{resolved} not announced: {texts}")
        if not resolved:
            check(FAILED[replacement] in texts, f"no failure message: {texts}")
        if two_turn:
            check(f"{species} {TWO_TURN[resolved][0]}" in texts, f"no charging message: {texts}")
        if case["hits"] and len(case["hits"]) == 3:
            check("Hit 3 time" in texts, f"no hit count message: {texts}")
        wanted_hits = [] if two_turn else case["leak" if kind == "stock" else "hits"]
        check(got_hits == wanted_hits, f"hits (target, multiplier) {got_hits}, wanted {wanted_hits}")
        check(all(r["move"] == MOVE[resolved] for r in f.of(window, "dmg")) if resolved else not got_hits,
              "damage from another move")
        check(pp == full - 1, f"PP {pp}, wanted {full - 1}")
        stages = CHARGE_STAGES.get(resolved, {}) if two_turn else case["stages"]
        wanted_stages = {(attacker, stat): change for stat, change in stages.items()}
        check(stage_change(window) == wanted_stages, f"stages {stage_change(window)}, wanted {wanted_stages}")
    else:
        texts = text_of(window)
        check(not jumps and not calls(window) and not got_hits,
              f"something ran: jumps {jumps}, commands {calls(window)}, hits {got_hits}")
        check(pp == full, f"PP {pp}, wanted {full}")
        check(done["status1"][attacker] == f.SLEEP_TURNS - 1, f"attacker status {done['status1'][attacker]}")
        check("ignored orders!" not in texts, f"a replacement was announced: {texts}")
        check(f"{species} used" not in texts, f"a move was announced: {texts}")
        if asleep_cancel:
            check(not rolls and not branch, f"obedience reached: rolls {rolls}, branch {branch}")
            check("fast asleep" in texts, f"no asleep message: {texts}")
        else:
            check(rolls == 1, f"{rolls} obedience rolls, wanted 1")
            wanted = [(1, "BattleScript_IgnoresWhileAsleep", 0)]
            check(branch == wanted, f"branch {branch}, wanted {wanted}")
            check("ignored orders while asleep" in texts, f"no asleep message: {texts}")

    lost = f.lost(use, done, battlers)
    check(set(lost) == {t for t, _ in got_hits}, f"HP lost {lost}")
    if len(got_hits) == 3:
        before = [r["hp"] for r in f.of(window, "dmg")]
        target = got_hits[0][0]
        check(before == sorted(set(before), reverse=True) and before[-1] > done["hp"][target],
              f"hit sequence {before} then {done['hp'][target]}")

    def second_turn(first_done, number, label):
        about(number)
        use2, window2, done2 = own[number - 1]
        target = case["hits"][0][0]
        check(first_done["status2"][attacker] & f.MULTIPLETURNS
              and first_done["status3"][attacker] & f.ON_AIR == TWO_TURN[resolved][1],
              f"{label}: the first turn did not leave the attacker charging")
        check(use2["turn"] == first_done["turn"] + 1 and not f.of(window2, "gate") and not calls(window2),
              f"{label}: no locked second turn")
        check(canc_moves(window2) == [MOVE[resolved]], f"{label}: second turn moves {canc_moves(window2)}")
        got = [(r["target"], r["mult"]) for r in f.of(window2, "dmg")]
        check(got == [(target, 1)], f"{label}: second turn hits {got}")
        wrong = [r["move"] for r in f.of(window2, "dmg") if r["move"] != MOVE[resolved]]
        check(not wrong, f"{label}: second turn damage from [{', '.join(names(wrong))}], wanted {resolved}")
        check(set(f.lost(use2, done2, battlers)) == {target},
              f"{label}: second turn HP lost {f.lost(use2, done2, battlers)}")
        check(done2["target"] == target, f"{label}: second turn target {done2['target']}, wanted {target}")
        check(not done2["status2"][attacker] & f.MULTIPLETURNS and not done2["status3"][attacker] & f.ON_AIR,
              f"{label}: the attacker is still charging")
        check(done2["pp"][attacker] == first_done["pp"][attacker], f"{label}: the second turn used PP")
        check(f"{species} used {f.MOVE_NAME[MOVE[resolved]]}!" in text_of(window2),
              f"{label}: no second turn message")

    if two_turn:
        second_turn(done, 2, "replacement")

    # The next selection, obeyed in the same battle.
    next_action = 3 if two_turn else 2
    about(next_action)
    use3, window3, done3 = own[next_action - 1]
    gates3 = f.of(window3, "gate")
    next_move = MOVE[replacement]
    check([g["move"] for g in gates3] == [next_move], "next selection was not the second move")
    check([r["result"] for r in f.of(window3, "branch")] == [0], "next selection was not obeyed")
    got = canc_moves(after_obedience(window3))
    check(got == resolved_passes, f"next turn called {names(got)}, wanted {names(resolved_passes)}")
    check(calls(window3) == ([COMMAND[replacement]] if replacement != "SLEEP_TALK" or role == "asleep" else []),
          f"next turn calling commands {calls(window3)}")
    dmg3 = f.of(window3, "dmg")
    if two_turn:
        check(not dmg3, "a hit on the next charging turn")
        second_turn(done3, 4, "next selection")
        about(next_action)
    else:
        got = [(r["target"], r["mult"]) for r in dmg3]
        check(got == case["nextHits"], f"next turn hits {got}, wanted {case['nextHits']}")
    if not resolved:
        check(FAILED[replacement] in text_of(window3), f"next turn did not fail: {text_of(window3)}")
    if case["stages"]:
        wanted_stages = {(attacker, stat): change for stat, change in case["stages"].items()}
        check(stage_change(window3) == wanted_stages, f"next turn stages {stage_change(window3)}")
    return problems


def trace(records, attacker, *, whole):
    """What happened, without addresses. Unless "whole", only the attacker's
    actions, without the selected move's own attackcanceler."""
    if whole:
        return f.trace(records, attacker, whole=True)
    out = []
    for index, (use, window, done) in enumerate(f.actions(records, attacker)):
        foes = range(1, len(use["hp"]), 2)
        out.append(("action", index, use["turn"], f.lost(use, done, len(use["hp"])),
                    [(done["hp"][b], done["status1"][b], done["status2"][b], done["status3"][b]) for b in foes],
                    done["status1"][attacker], done["status2"][attacker], done["status3"][attacker],
                    done["move"], done["target"]))
        out.append(("canc", [(r["target"], r["move"]) for r in f.of(after_obedience(window), "canc")]))
        out.append(("dmg", [(r["target"], r["move"], r["mult"], r["markers"], r["hp"], r["damage"])
                            for r in f.of(window, "dmg")]))
        out.append(("order", [(r["kind"], r["target"], r["move"]) for r in after_obedience(window)
                              if r["kind"] in ("canc", "dmg")]))
        out.append(("call",[r["text"] for r in f.of(window, "call")]))
        out.append(("stages", stage_change(window)))
        out.append(("jump", [r["called"] for r in f.of(window, "jump")]))
        out.append(("msg", [r["text"] for r in f.of(window, "msg") if r["text"]]))
        out.append(("rand", [(r["caller"], r["forced"]) for r in f.of(window, "rand")]))
    return out


def compare(case, stock, fixed, stock_ref):
    """FireLeaf Definitive against stock."""
    leaks = case["ref"] is not None
    # The replacement after a neutral move, and the asleep controls, match stock as a whole.
    mine = trace(fixed, case["attacker"], whole=not leaks)
    theirs = trace(stock_ref if leaks else stock, case["attacker"], whole=not leaks)
    if not mine or not theirs:
        return ["nothing to compare"]
    problems = []
    if mine != theirs:
        difference = next((pair for pair in zip(mine, theirs) if pair[0] != pair[1]), (len(mine), len(theirs)))
        wanted = "stock with nothing armed" if leaks else "stock"
        problems.append(f"differs from {wanted}: {difference[0]} vs {difference[1]}")
    if leaks and case["leak"] != case["hits"] \
            and not f.first_loss(case, stock) > f.first_loss(case, stock_ref):
        problems.append("stock damage is not above the run with nothing armed")
    return problems


def summary(case, records):
    """One line: selected, replacement, resolved move, targets and effects."""
    own = f.actions(records, case["attacker"])
    if not own:
        return "no action"
    use, window, done = own[0]
    gate = f.of(window, "gate")
    after = canc_moves(after_obedience(window))
    replaced = case["role"] == "replace"
    hits = " ".join(f"b{r['target']}x{r['mult']}" for r in f.of(window, "dmg")) or "-"
    text = (f"sel={case['selectedName']} "
            f"armed={'-' if not gate else '%d/%d/%d' % (gate[0]['effect'], gate[0]['mult'], gate[0]['markers'])} "
            f"repl={f.MOVE_NAME.get(after[0], '?') if replaced and after else 'none'} "
            f"called={'>'.join(names(after[1:])) if replaced and after[1:] else 'none'} "
            f"hits={hits} lost={f.lost(use, done, 4 if case['double'] else 2)}")
    terrain = {r["text"].split("=")[1] for r in f.of(window, "call")
               if r["text"].startswith("Cmd_callterrainattack")}
    if terrain:
        text += f" terrain={','.join(sorted(terrain))}"
    if stage_change(window):
        text += f" stages={stage_change(window)}"
    if case["replacementName"] == "METRONOME" and case["resolved"] in TWO_TURN and len(own) > 1:
        use2, window2, done2 = own[1]
        text += " turn2=" + " ".join(f"b{r['target']}x{r['mult']}" for r in f.of(window2, "dmg")) \
            + f" lost={f.lost(use2, done2, 4 if case['double'] else 2)}"
    return text


def verdict(name, game, kind, logs):
    """Problems and the summary line for one build's run of one case."""
    case = CASES[name]
    label = f"{kind}-{game}-{name}"
    problems, detail = f.defects(logs[kind, name], label), ""
    usable = not problems
    blocked = []
    if kind == "fixed":
        for other in dict.fromkeys([name, case["ref"] or name]):
            stock = f"stock-{game}-{other}"
            bad = f.defects(logs["stock", other], stock)
            if bad:
                blocked.append(f"comparison with {stock} could not run: that log is unusable ({bad[0]})")
    if usable:
        try:
            problems += [f"{label}: {problem}" for problem in judge(case, kind, logs[kind, name])]
            detail = summary(case, logs[kind, name])
            if kind == "fixed" and not blocked:
                problems += [f"{label}: {problem}" for problem in
                             compare(case, logs["stock", name], logs["fixed", name],
                                     logs["stock", case["ref"] or name])]
        except (KeyError, IndexError, ValueError, TypeError) as error:
            problems.append(f"{label}: the judge could not read the records: {error!r}")
    return problems + blocked, detail


def evaluate(work, game, selected_names, tables):
    logs, verdicts = {}, {}
    for kind in ("stock", "fixed"):
        for name in selected_names:
            logs[kind, name] = f.parse(work / "runs" / f"{kind}-{game}-{name}" / "run.log", tables[kind][1])
    for name in selected_names:
        for kind in ("stock", "fixed"):
            problems, detail = verdicts[kind, name] = verdict(name, game, kind, logs)
            print(f"{game:<9} {kind:<5} {name:<30} {detail}" + ("  " + "; ".join(problems[:4]) if problems else ""))
            print(f"VERDICT {kind}-{game} {name} {'FAIL' if problems else 'PASS'}", flush=True)
    return verdicts


def prepare(shared, roms, mgba, mgba_source):
    """followup.prepare, except that .gitattributes may differ from the shared
    build's revision: since then it has only gained a line for tests/."""
    result = json.loads((shared / "result.json").read_text(encoding="utf-8"))
    if not result.get("passed"):
        sys.exit(f"the shared build did not pass: {shared}")
    if subprocess.run(["git", "-C", str(f.REPO), "diff", "--quiet", f.SHARED_REVISION, "--", ".",
                       ":!tests", ":!docs", ":!.gitattributes"]).returncode:
        sys.exit(f"this worktree's sources differ from {f.SHARED_REVISION}")
    roms.mkdir(parents=True, exist_ok=True)
    for rom in (rom for pair in f.GAMES.values() for rom in pair):
        for suffix in (".gba", ".elf"):
            source = shared / "roms" / (rom + suffix)
            copy = Path(shutil.copy2(source, roms / source.name))
            if f.sha1(copy) != f.sha1(source):
                sys.exit(f"copy of {source.name} differs")
    mgba.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(mgba_source / "mGBA.exe", mgba)
    (mgba.parent / "portable.ini").write_bytes(b"")
    print(f"prepared {roms} and {mgba}")


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--mgba", type=Path, help="default: <workdir>/mgba/mGBA.exe")
    parser.add_argument("--msys", default=r"C:\msys64")
    parser.add_argument("--roms", type=Path, help="default: <workdir>/roms")
    parser.add_argument("--workdir", type=Path, default=WORK,
                        help="must be outside %%TEMP%%, or mGBA stops on a warning dialog")
    parser.add_argument("--games", nargs="+", default=list(f.GAMES), choices=list(f.GAMES))
    parser.add_argument("--cases", nargs="+", default=list(CASES), choices=list(CASES), metavar="CASE")
    parser.add_argument("--replay", action="store_true", help="judge saved logs; do not start mGBA")
    parser.add_argument("--timeout", type=int, default=240, help="seconds per mGBA run")
    parser.add_argument("--prepare", type=Path, metavar="SHARED", help="copy ROMs and mGBA, then run")
    parser.add_argument("--prepare-only", action="store_true", help="with --prepare, stop after copying")
    parser.add_argument("--mgba-source", type=Path, default=Path(r"C:\mGBA-0.11.0"))
    args = parser.parse_args()
    for option in ("games", "cases"):
        values = getattr(args, option)
        repeated = sorted({v for v in values if values.count(v) > 1})
        if repeated:
            parser.error(f"--{option} asks twice for {', '.join(repeated)}")
    work = args.workdir.resolve()
    args.mgba = (args.mgba or work / "mgba" / "mGBA.exe").resolve()
    args.roms = (args.roms or work / "roms").resolve()
    work.mkdir(parents=True, exist_ok=True)
    if args.prepare:
        prepare(args.prepare.resolve(), args.roms, args.mgba, args.mgba_source)
        if args.prepare_only:
            return
    if not args.replay and not (args.mgba.parent / "portable.ini").exists():
        sys.exit(f"{args.mgba.parent} is not a portable mGBA folder")

    wanted = set(args.cases) | {CASES[n]["ref"] for n in args.cases if CASES[n]["ref"]}
    selected_names = [n for n in CASES if n in wanted]
    failed, stub, stalls = 0, None, 0
    if args.replay:
        if not (work / "runs").is_dir():
            sys.exit(f"no saved runs in {work}")
        known = {f"{kind}-{game}-{name}" for kind in ("stock", "fixed") for game in f.GAMES for name in CASES}
        for folder in sorted((work / "runs").iterdir()):
            if folder.name not in known:
                failed += 1
                print(f"UNEXPECTED {folder.name} in {work / 'runs'} is not a build-game-case run")
    else:
        (work / "states").mkdir(exist_ok=True)
        stub = f.build_stub(args, work)
    for game in args.games:
        roms = dict(zip(("stock", "fixed"), f.GAMES[game]))
        try:
            tables = {kind: f.symbols(args, args.roms / f"{rom}.elf") for kind, rom in roms.items()}
            for kind, rom in roms.items():
                print(f"{game} {kind}: {rom}.gba sha1 {f.sha1(args.roms / f'{rom}.gba')} "
                      f"({(args.roms / f'{rom}.gba').stat().st_size} bytes), elf sha1 "
                      f"{f.sha1(args.roms / f'{rom}.elf')}, EWRAM symbols end 0x{tables[kind][2]:08X}, "
                      f"fixture 0x0203FC00-0x0203FF3F")
        except (OSError, subprocess.CalledProcessError) as error:
            sys.exit(f"{game}: cannot read the ROM and ELF files in {args.roms}: {error}")
        if not args.replay:
            for kind in roms:
                (work / "states" / f"{kind}-{game}.ss").unlink(missing_ok=True)
            for name in selected_names:
                for kind, rom in roms.items():
                    if stalls >= f.STALL_LIMIT:
                        continue
                    try:
                        hung = f.run(args, work, f"{kind}-{game}", rom, CASES[name], stub, tables[kind])
                    except OSError as error:
                        sys.exit(f"{kind}-{game}-{name} could not run: {error}")
                    records = f.parse(work / "runs" / f"{kind}-{game}-{name}" / "run.log", tables[kind][1])
                    state = "ERROR" if f.defects(records, f"{kind}-{game}-{name}") else "ran"
                    if hung:
                        state = "STALLED"
                        stalls = f.STALL_LIMIT if hung == "silent" else stalls + 1
                    else:
                        stalls = 0
                    print(f"  {state} {game} {kind} {name}", flush=True)
                    if stalls >= f.STALL_LIMIT:
                        print("stopping: the emulator keeps stalling; the remaining cases are not run", flush=True)
        verdicts = evaluate(work, game, selected_names, tables)
        for kind in roms:
            bad = sum(bool(verdicts[kind, n][0]) for n in selected_names)
            failed += bad
            print(f"{game} {kind} ({roms[kind]}): {len(selected_names) - bad}/{len(selected_names)} passed")
        (work / f"verdicts-{game}.json").write_text(json.dumps(
            {f"{kind} {n}": {"problems": v[0], "detail": v[1]} for (kind, n), v in verdicts.items()}, indent=1))
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
