#!/usr/bin/env python3
"""Follow-up to the leftover Ability cases, on a retail 1.1 and Definitive pair.

    followup.py --stock .../pokefirered_rev1 --fixed .../pokefireleafdefinitive_firered
                --workdir NEW_FOLDER --batch abilities
    followup.py --replay --workdir THAT_FOLDER --batch abilities [--checksums [LIST]] [--out SCRATCH]
    followup.py --archive .../archive/fl3 [--checksums LIST | --unverified] [--out SCRATCH]

ROM arguments are paths without extension; each needs its .gba and .elf. A live
run copies both ROMs, a portable mGBA and its settings into the work folder and
runs one mGBA process at a time, each case from a new game with no save file.
--replay judges the saved logs again without an emulator, then judges edited
copies of them; every edit must fail for the stated reason. The work folder is
only read. The edited copies go to --out, a new or empty folder, by default a
new temporary one.

The expected cases come from the batches below, as chosen by --batch or --cases,
or else by the queue plan recorded beside the work folder; the two must agree.
cases.json never decides what is complete: it is checked against them. A log is
judged only if "started|1" and "done|1" are its first and last records, once
each, it logs no "error" and every record in it has the fields the script writes
(run.py's validate, used by live runs too).

Archived evidence is also checked against the SHA-256 list recorded for it
(run.py's Evidence): the plan, preflight and symbol records, the ROM and ELF pair
and each log must be the ones listed for that folder, build and case. A log that
is not is reported and not judged. --archive always does this unless it is given
--unverified, which is only for judging edited copies. --replay does it with
--checksums, and needs the folder under its run folder as in the archive.

--archive replays the queue folders listed in FINAL below and checks that
together they count every case of every batch once per build and game.

Batches:
  existing   the 34 cases of run.py, judged by run.py
  abilities  Magnet Pull, Arena Trap, Cloud Nine and Minus: living holder,
             leftover and cleared, holder in the left and right slot
  mirrors    the other player side cases of run.py in the right slot
  paths      revival of the fainted partner, ways a foe can faint, and injected
             foe slot checks
  collision  two foe slots end up holding the same party member, so the second
             one to faint is already marked as given Exp. The fixture trainer
             has four Pokemon, which no retail double battle trainer has: this
             is not a natural reproduction. Not part of --archive.

Stock is the control. The fixture and roll setup are described in
lightning_rod_test.lua.
"""
import argparse
import bisect
import collections
import hashlib
import importlib.util
import json
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]


def load_runner():
    spec = importlib.util.spec_from_file_location("lightningrod_run", HERE / "run.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


lr = load_runner()

EXTRA_SYMBOLS = """gBattlerPartyIndexes gBattlerAttacker gBattlerFainted gPartyMenu gStringVar4 AddBagItem
SetMonData Cmd_getexp gActiveBattler gLastLandedMoves gEnemyParty BtlController_EmitChosenMonReturnValue""".split()
EXTRA_SITES = ["FindMonThatAbsorbsOpponentsMove", "Cmd_forcerandomswitch"]
EXISTING = list(lr.CASES) + list(lr.LEFTOVER_CASES)
lr.SITES += EXTRA_SITES
lr.SYMBOLS += EXTRA_SITES + EXTRA_SYMBOLS

# Right slot mirrors with the same judge as the run.py case they mirror.
lr.CASES.update({
    "chosen-vacant-right": (1, 2, "stale", 0, 0, 0, False, False, lr.THUNDERBOLT),
    "tackle-right": (1, 2, "stale", 0, 0, 0, False, False, lr.TACKLE),
    "living-metronome-right": (1, 2, "living", 0, 2, 2, True, True, lr.THUNDERBOLT),
    "link-living-right": (1, 2, "living", 0, 2, 2, True, True, lr.THUNDERBOLT),
})
RIGHT_ROD = ["chosen-vacant-right", "tackle-right", "living-metronome-right", "link-living-right"]

CHARCOAL = lr.CHARCOAL
WATER_GUN = 55
NEW = ["magnetpull", "arenatrap", "cloudnine", "cloudninesand", "minus"]
# name: (Ability, holder species, AI foe species, abilityNum or None)
ABILITY = {
    "pressure": (46, 376, None, None), "pressure-own": (46, 376, None, None), "plus": (57, 353, 143, None),
    "airlock": (77, 406, 143, None), "trap": (23, 202, 113, None),
    "magnetpull": (42, 81, 227, 0), "arenatrap": (71, 50, 113, 1), "cloudnine": (13, 54, 143, 1),
    "cloudninesand": (13, 54, 143, 1), "minus": (58, 354, 143, 0),
}
SWITCH = {"trap", "magnetpull", "arenatrap"}
# Where the Ability is looked up: (caseID, function). 12 other side, 14 every
# slot without an HP test, 19 every slot with HP.
LOOKUP = {"magnetpull": (14, "ShouldSwitch"), "arenatrap": (12, "ShouldSwitch"),
          "cloudnine": (14, "CalculateBaseDamage"), "cloudninesand": (19, None), "minus": (14, "CalculateBaseDamage")}

ABILITY_CASES = [f"{name}{side}{variant}" for name in NEW for side in ("", "-right")
                 for variant in ("-cleared", "-live", "")]
MIRROR_CASES = RIGHT_ROD + [f"{name}-right{variant}" for name in lr.LEFTOVERS for variant in ("-cleared", "")] \
    + ["link-pressure-right"]
REVIVE_CASES = ["revive-left", "revive-right", "revive-cleared-left", "revive-cleared-right"]
FOE_CASES = ["foe-direct-left", "foe-direct-right", "foe-after-player-left", "foe-after-player-right",
             "foe-selfdestruct-left", "foe-endturn-left", "foe-spikes-left"]
INJECTED_CASES = ["injected-rod-left", "injected-rod-right", "injected-shadowtag-left", "injected-magnetpull-left"]
COLLISION_CASES = ["collision-cleared-right", "collision-live-right", "collision-right", "collision-left"]
# The records of one collision menu, in the order turnMenu in lightning_rod_test.lua logs them.
SNAPSHOT = ("menu", "slots|menu", "items", "pp", "party|0", "party|1", "party|2", "index", "ids", "flags", "foes")
BATCHES = {"existing": EXISTING, "abilities": ABILITY_CASES, "mirrors": MIRROR_CASES,
           "paths": REVIVE_CASES + FOE_CASES + INJECTED_CASES, "collision": COLLISION_CASES}
# The batches the archived matrix was recorded with, which --archive counts.
ARCHIVE_BATCHES = ["existing", "abilities", "mirrors", "paths"]
LABELS = ("stock", "fixed")
STALL_LIMIT = 3  # stalled runs in a row that end the batch

# The queue folders that make up the recorded result of each game:
# (run, step folder, batch or cases, cases replaced by a later folder).
MAGNETPULL = [name for name in ABILITY_CASES if name.startswith("magnetpull")]
FINAL = {
    "firered": [
        ("run-007", "firered-existing", "existing", []),
        ("run-002", "firered-abilities", "abilities", MAGNETPULL),
        ("run-003", "firered-cases", MAGNETPULL, []),
        ("run-003", "firered-mirrors", "mirrors", ["chosen-vacant-right"]),
        ("run-007", "firered-cases", ["chosen-vacant-right"], []),
        ("run-003", "firered-paths", "paths", []),
    ],
    "leafgreen": [("run-008", f"leafgreen-{batch}", batch, []) for batch in ARCHIVE_BATCHES],
}
# Why a folder's own results for the replaced cases are not counted. Both
# causes were in the test, not the game.
SUPERSEDED = {
    ("run-002", "firered-abilities"): "the Magnet Pull setup used Splash, so the cleared control never switched",
    ("run-003", "firered-mirrors"): "the judge expected a foe to aim at the vacant slot only in a case named "
                                    "chosen-vacant; the case was run again live after the fix",
}


# ---- logs -----------------------------------------------------------------

def function_name(functions, address):
    return functions[bisect.bisect(functions, (address, chr(0x10FFFF))) - 1][1]


def follow(log, functions):
    """The follow-up records: one entry per menu, and events with their turn."""
    menus, events = [], []
    for line in log.read_text(errors="replace").splitlines() if log.exists() else []:
        kind, *fields = line.split("|")
        if kind == "menu":
            menus.append({"hp": [int(v) for v in fields], "party": {}})
        elif kind == "slots" and fields[0] == "menu":
            values = [int(v) for v in fields[1:]]
            menus[-1]["slots"] = [dict(zip(lr.SLOT, values[4 * b:4 * b + 4])) for b in range(4)]
        elif kind in ("items", "pp", "index", "ids", "flags", "foes"):
            menus[-1][kind] = [int(v) for v in fields]
        elif kind == "party":
            index, *values = (int(v) for v in fields)
            menus[-1]["party"][index] = dict(zip(("species", "item", "abilityNum", "hp", "maxHP", "id"), values))
        elif kind in ("act", "asked", "revived", "same-turn", "inject", "switched", "getexp", "absorb",
                      "pick", "expmark", "faintcheck"):
            events.append((len(menus), kind, [int(v) for v in fields]))
        elif kind == "write":
            battler, pc, value = fields
            events.append((len(menus), kind, [int(battler), function_name(functions, int(pc, 16)), int(value)]))
        elif kind == "lookup":
            events.append((len(menus), kind, [int(fields[0]), int(fields[1]),
                                              function_name(functions, int(fields[2], 16))]))
        elif kind in ("msg", "switchmsg", "nowatch"):
            events.append((len(menus), kind, fields))
    return {"menus": menus, "events": events}


def read(log, functions):
    seen = lr.parse(log, functions)
    seen["follow"] = follow(log, functions)
    return seen


def events(seen, kind):
    return [(turn, fields) for turn, k, fields in seen["follow"]["events"] if k == kind]


def writers(seen, battler, turn):
    """Functions that wrote the slot's Ability byte during one turn."""
    return {fields[1] for t, fields in events(seen, "write") if t == turn and fields[0] == battler}


def ownership(seen):
    """Every player slot's data must belong to the party member it names."""
    problems = []
    for number, menu in enumerate(seen["follow"]["menus"], 1):
        for battler in (0, 2):
            if "slots" not in menu or "index" not in menu:
                return [f"menu {number} is missing its slot records"]
            slot = menu["slots"][battler]
            if slot["species"] == 0:
                continue
            member = menu["party"].get(menu["index"][battler])
            if member is None:
                continue  # a fourth party member is not recorded
            if member["id"] != menu["ids"][battler] or member["species"] != slot["species"]:
                problems.append(f"menu {number}: slot {battler} does not match party member {menu['index'][battler]}")
            elif slot["absent"] == 0 and member["hp"] != slot["hp"]:
                problems.append(f"menu {number}: slot {battler} HP {slot['hp']}, party HP {member['hp']}")
    return problems


def flag_checks(menu):
    """The absent byte must agree with the per slot records."""
    byte = menu["flags"][0]
    if [(byte >> b) & 1 for b in range(4)] != [menu["slots"][b]["absent"] for b in range(4)]:
        return [f"absent byte {byte} disagrees with the slot records"]
    return []


def slot_state(menu, battler):
    return menu["slots"][battler]["ability"], menu["items"][battler]


# ---- judges ---------------------------------------------------------------

def parse_name(name):
    link = name.startswith("link-")
    base, variant = name.removeprefix("link-"), ""
    for suffix in ("-cleared", "-live"):
        if base.endswith(suffix):
            base, variant = base.removesuffix(suffix), suffix[1:]
    side = base.endswith("-right")
    return base.removesuffix("-right"), side, variant, link


def judge_ability(label, name, seen, refs):
    base, right, variant, link = parse_name(name)
    ability, species, foe_species, ability_num = ABILITY[base]
    slot = 2 if right else 0
    pos, survivor, user, fodder = slot // 2, 2 - slot, 3 - slot, slot + 1
    menus = seen["follow"]["menus"]
    if "continued" not in seen or len(menus) < 4:
        return [f"battle did not continue: {len(menus)} menus"], ""
    probe, end = menus[2], menus[-1]
    problems = flag_checks(probe)
    kept = variant == "live" or (variant == "" and (label == "stock" or link))
    wanted = (ability, CHARCOAL) if kept else (0, 0)
    now = probe["slots"][slot]
    if slot_state(probe, slot) != wanted:
        problems.append(f"slot {slot} has ability and item {slot_state(probe, slot)}, wanted {wanted}")
    if variant == "live":
        if now["hp"] == 0 or now["absent"]:
            problems.append(f"slot {slot} should hold a living holder, absent flags {probe['flags'][0]}")
    else:
        # The knocked out fodder is absent too unless a spare replaced it.
        absent = 1 << slot
        if variant != "cleared" and base not in SWITCH:
            absent |= 1 << fodder
        if now["hp"] != 0 or probe["flags"][0] != absent:
            problems.append(f"slot {slot} is not vacant: hp {now['hp']}, absent flags {probe['flags'][0]}, "
                            f"wanted {absent}")
    member = probe["party"][pos]
    if (member["species"], member["item"], member["hp"]) != (species, CHARCOAL, now["hp"]) \
            or probe["index"][slot] != pos or probe["ids"][slot] != member["id"]:
        problems.append(f"party member {pos} is not the holder behind slot {slot}: {member}, index {probe['index']}")
    if ability_num is not None and member["abilityNum"] != ability_num:
        problems.append(f"party member {pos} has abilityNum {member['abilityNum']}")

    def used(battler):
        return sum(probe["pp"][4 * battler:4 * battler + 4]) - sum(menus[3]["pp"][4 * battler:4 * battler + 4])

    if base == "pressure":
        measure, value = "foe's PP used", used(user)
    elif base == "pressure-own":
        measure, value = "own PP used", used(survivor)
    elif base in SWITCH:
        measure, value = "foe switched out", int(end["slots"][user]["species"] != foe_species)
        if value != int(any("withdrew" in text for _, text in seen["msgs"])):
            problems.append("switch message and the foe's species disagree")
    elif base == "cloudninesand":
        measure, value = "survivor HP lost to the weather", probe["hp"][survivor] - menus[3]["hp"][survivor]
    else:
        measure, value = "foe's HP lost", probe["hp"][user] - menus[3]["hp"][user]

    reference = f"{base}{'-right' if right else ''}"
    clean = refs.get(("stock", reference + "-cleared"))
    live = refs.get((label, reference + "-live"))
    if link:
        if seen.get("faint") != str(lr.LINK_FLAG):
            problems.append("the faint was not handled with the link flag set")
        if value != 2:
            problems.append(f"{measure} {value}, wanted 2")
    elif base in SWITCH:
        # A foe that stays in proves nothing unless it switches in the same setup without the holder.
        control = refs.get((label, reference + "-cleared"))
        if variant != "cleared" and (control is None or control.get("value") != 1):
            problems.append("the cleared control did not switch, so this result proves nothing")
        want = 0 if kept else 1
        if value != want:
            problems.append(f"{measure} {value}, wanted {want}")
    elif base.startswith("pressure"):
        want = 2 if kept else 1
        if value != want:
            problems.append(f"{measure} {value}, wanted {want}")
    elif base == "cloudninesand":
        # The weather lookup tests HP, so only a living holder suppresses it.
        if (value == 0) != (variant == "live") or value < 0:
            problems.append(f"{measure} {value}")
    elif variant != "cleared":
        if clean is None or "value" not in clean:
            problems.append("no stock cleared control to compare with")
        else:
            other = clean["value"]
            better = value > other if base in ("plus", "minus") else value < other
            if kept and not better:
                problems.append(f"the effect did not show: {measure} {value}, clean control {other}")
            if not kept and value != other:
                problems.append(f"{measure} {value}, clean control {other}")
    if base in NEW and variant == "" and kept and base != "cloudninesand":
        if live is None or live.get("value") != value:
            problems.append(f"{measure} {value}, living holder {live and live.get('value')}")
    seen["value"] = value
    detail_extra = ""
    if base == "magnetpull":
        # Magnet Pull returns before the absorbing check; without it the AI weighs the Water Gun.
        weighed = [fields[1] for _, fields in events(seen, "absorb") if fields[0] == user]
        if kept and weighed:
            problems.append(f"the AI got past Magnet Pull: last landed moves {weighed}")
        if not kept and WATER_GUN not in weighed:
            problems.append(f"the AI did not weigh the Water Gun: last landed moves {weighed}")
        detail_extra = f" absorb check saw={weighed}"

    lookups = {(fields[0], fields[2]) for _, fields in events(seen, "lookup") if fields[1] == ability}
    if base in LOOKUP:
        case_id, function = LOOKUP[base]
        if not any(c == case_id and function in (None, f) for c, f in lookups):
            problems.append(f"no lookup {case_id} from {function or 'the battle engine'}: {sorted(lookups)}")
    return problems, (f"slot{slot}(party={pos} ability={now['ability']} item={probe['items'][slot]} "
                      f"absent={probe['flags'][0]}) {measure}={value}{detail_extra}")


def clear_checks(label, name, seen, slot):
    """What wrote the vacant slot's Ability in the turn the holder fainted."""
    base, _, variant, link = parse_name(name)
    if events(seen, "nowatch"):
        return ["no watchpoint: what cleared the slot was not recorded"]
    wrote = writers(seen, slot, 2)
    if variant == "live":
        return []
    if variant == "cleared":
        return [] if "Cmd_getexp" in wrote else [f"the slot was not cleared by Cmd_getexp: {sorted(wrote)}"]
    if label == "fixed" and not link:
        if "HandleFaintedMonActions" not in wrote:
            return [f"the slot was not cleared by HandleFaintedMonActions: {sorted(wrote)}"]
    elif wrote & {"Cmd_getexp", "HandleFaintedMonActions"}:
        return [f"the slot was written although the data should stay: {sorted(wrote)}"]
    return []


def judge_revive(label, name, seen):
    cleared = "cleared" in name
    slot = 2 if name.endswith("right") else 0
    pos, survivor = slot // 2, 2 - slot
    menus = seen["follow"]["menus"]
    if "continued" not in seen or len(menus) < 5:
        return [f"battle did not continue: {len(menus)} menus"], ""
    vacant, back, later = menus[2], menus[3], menus[4]
    problems = flag_checks(vacant) + flag_checks(back)
    stale = label == "stock" and not cleared
    wanted = (lr.LIGHTNING_ROD, CHARCOAL) if stale else (0, 0)
    member = vacant["party"][pos]
    if slot_state(vacant, slot) != wanted:
        problems.append(f"vacant slot {slot} has {slot_state(vacant, slot)}, wanted {wanted}")
    if vacant["slots"][slot]["hp"] != 0 or not vacant["slots"][slot]["absent"]:
        problems.append(f"slot {slot} was not vacant before the Revive")
    if (member["species"], member["item"], member["hp"]) != (111, CHARCOAL, 0):
        problems.append(f"party member {pos} before the Revive: {member}")

    if [fields for _, fields in events(seen, "revived")] != [[slot]]:
        problems.append("no revival recorded")
    now, after = back["slots"][slot], back["party"][pos]
    if now["hp"] == 0 or now["absent"]:
        problems.append(f"the partner did not re-enter: slot {slot} {now}")
    if after["hp"] != after["maxHP"] // 2 or now["hp"] != after["hp"]:
        problems.append(f"HP after the Revive: slot {now['hp']}, party {after['hp']} of {after['maxHP']}")
    if slot_state(back, slot) != (lr.LIGHTNING_ROD, CHARCOAL):
        problems.append(f"revived slot {slot} has {slot_state(back, slot)}")
    if (after["species"], after["item"], after["id"]) != (111, CHARCOAL, member["id"]) \
            or back["index"][slot] != pos or back["ids"][slot] != member["id"]:
        problems.append(f"slot {slot} does not belong to party member {pos}: {after}, index {back['index']}")
    other, was = back["party"][1 - pos], vacant["party"][1 - pos]
    if (other["id"], other["item"], other["species"]) != (was["id"], was["item"], was["species"]) \
            or back["index"][survivor] != 1 - pos:
        problems.append(f"the other party member changed: {was} then {other}")
    splash = [turn for turn, fields in events(seen, "act") if fields[0] == slot and fields[1] == 150 and turn >= 4]
    asked = [turn for turn, fields in events(seen, "asked") if fields[0] == slot and turn >= 3]
    if not splash or not asked:
        problems.append(f"no re-entry: the revived partner was asked at {asked} and acted at {splash}")
    if later["slots"][slot]["hp"] != now["hp"] or later["slots"][slot]["absent"]:
        problems.append(f"the partner did not stay in: {later['slots'][slot]}")
    # Its Ability works again: the foe's Thunderbolt is drawn to it.
    drawn = [turn for turn, fields in events(seen, "act") if fields[1] == lr.THUNDERBOLT and fields[2] == slot
             and turn >= 3]
    if not drawn or not (back["hp"][survivor] == vacant["hp"][survivor] == later["hp"][survivor]):
        problems.append(f"Lightning Rod did not work after re-entry: drawn at {drawn}")
    return problems, (f"slot{slot} before={slot_state(vacant, slot)} revived hp={now['hp']} "
                      f"after={slot_state(back, slot)} party={pos} asked={asked} acted={splash}")


def judge_foe(label, name, seen):
    slot = 3 if name.endswith("right") else 1
    path = name.removeprefix("foe-").rsplit("-", 1)[0]
    menus = seen["follow"]["menus"]
    if "continued" not in seen or len(menus) < 3:
        return [f"battle did not continue: {len(menus)} menus"], ""
    after, turn = menus[-2], len(menus) - 2
    other = 4 - slot
    problems = flag_checks(after)
    now = after["slots"][slot]
    if now["hp"] != 0 or not now["absent"] or after["slots"][other]["absent"]:
        problems.append(f"slot {slot} is not the vacant foe slot: absent flags {after['flags'][0]}")
    if slot_state(after, slot) != (0, 0):
        problems.append(f"vacant foe slot {slot} has ability and item {slot_state(after, slot)}, wanted (0, 0)")
    index = after["index"][slot]
    if not after["flags"][1] & (1 << index):
        problems.append(f"foe party index {index} was not marked as given Exp")
    # The holder still had its Ability and item when Cmd_getexp started.
    held = [f for _, f in events(seen, "getexp") if f[0] == slot and f[1] != 0 and f[2] == CHARCOAL]
    if not held:
        problems.append("the holder's Ability and item were not seen before the faint")
    wrote = writers(seen, slot, turn)
    if events(seen, "nowatch") or "Cmd_getexp" not in wrote:
        problems.append(f"the slot was not cleared by Cmd_getexp: {sorted(wrote)}")
    acts = [fields for _, fields in events(seen, "act")]
    text = " / ".join(t for _, fields in events(seen, "msg") for t in fields[1:])
    if path == "direct":
        ran = [0, 55, slot] in acts
    elif path == "after-player":
        weak, strong = (0, 2) if slot == 1 else (2, 0)
        first = menus[1]
        ran = [strong, 55, weak] in acts and [strong, 55, slot] in acts
        position = weak // 2
        if first["index"][weak] != 2 or first["party"][position]["hp"] != 0 or first["flags"][1] & (1 << position):
            problems.append(f"the player Pokemon with the foe's party index did not faint first: {first['index']}")
    elif path == "selfdestruct":
        ran = any(a[:2] == [slot, 120] for a in acts)
    elif path == "endturn":
        ran = "buffeted" in text and not any(a[0] in (0, 2) and a[1] != 150 for a in acts)
    else:
        ran = [0, 191] in [a[:2] for a in acts] and "SPIKES" in text and index == 2
    if not ran:
        problems.append(f"the {path} path did not run: {acts}")
    return problems, (f"slot{slot}(party={index} hp={now['hp']} ability={now['ability']} item={after['items'][slot]} "
                      f"absent={after['flags'][0]} givenExp={after['flags'][1]}) cleared by {sorted(wrote)}")


def judge_injected(label, name, seen):
    slot = 3 if name.endswith("right") else 1
    kind = name.split("-")[1]
    menus = seen["follow"]["menus"]
    if "continued" not in seen or len(menus) < 3:
        return [f"battle did not continue: {len(menus)} menus"], ""
    after = menus[1]
    problems = flag_checks(after)
    now = after["slots"][slot]
    injected = [fields for _, fields in events(seen, "inject")]
    index = after["index"][slot]
    if len(injected) != 1 or injected[0][0] & (1 << index) or not injected[0][1] & (1 << index):
        problems.append(f"injection missing or already set: {injected}")
    ability = {"rod": lr.LIGHTNING_ROD, "shadowtag": 23, "magnetpull": 42}[kind]
    stale = label == "stock"
    wanted = (ability, CHARCOAL) if stale else (0, 0)
    if now["hp"] != 0 or not now["absent"]:
        problems.append(f"slot {slot} is not vacant: {now}")
    if slot_state(after, slot) != wanted:
        problems.append(f"slot {slot} has ability and item {slot_state(after, slot)}, wanted {wanted}")
    wrote = writers(seen, slot, 1)
    if stale and wrote & {"Cmd_getexp", "HandleFaintedMonActions"}:
        problems.append(f"the slot was written although the data should stay: {sorted(wrote)}")
    if not stale and "HandleFaintedMonActions" not in wrote:
        problems.append(f"the slot was not cleared by HandleFaintedMonActions: {sorted(wrote)}")
    detail = f"slot{slot}(party={index} ability={now['ability']} item={after['items'][slot]})"
    if kind == "rod":
        other = 4 - slot
        bolts = [f for _, f in events(seen, "act") if f[:2] == [2, lr.THUNDERBOLT]]
        target = slot if stale else other
        lost = menus[0]["hp"][other] - after["hp"][other]
        message = any(lr.MESSAGE in t for _, fields in events(seen, "msg") for t in fields[1:])
        if not bolts or bolts[0][2] != target:
            problems.append(f"Thunderbolt target {bolts}, wanted {target}")
        if (lost == 0) != stale or message != stale:
            problems.append(f"the other foe lost {lost} HP, Lightning Rod message {message}")
        detail += f" target={bolts[0][2] if bolts else None} other foe lost={lost}"
    else:
        partner = 227 if kind == "magnetpull" else 19
        word = {"shadowtag": "SHADOW TAG", "magnetpull": "MAGNET PULL"}[kind]
        refused = [fields[0] for _, fields in events(seen, "switchmsg")]
        switched = events(seen, "switched")
        species = menus[2]["slots"][2]["species"]
        if stale and (len(refused) != 1 or word not in refused[0] or switched or species != partner):
            problems.append(f"the switch was not refused: {refused}, slot 2 species {species}")
        if not stale and (refused or len(switched) != 1 or species != 19 or menus[2]["index"][2] != 2):
            problems.append(f"the switch did not happen: {refused}, slot 2 species {species}")
        detail += f" switch refused={refused} slot2 species={species}"
    return problems, detail


def collision_switches(name):
    """(battler, party index) of each foe AI switch choice a collision case must make."""
    slot = 1 if name.endswith("left") else 3
    other = 4 - slot
    # Both voluntary switches, then battler 1's replacement for Shedinja.
    switches = [(1, 2), (3, 0)] + ([] if "cleared" in name else [(1, 0)])
    # The bench, sent in as the other battler is knocked out twice.
    return switches + [(other, 1), (other, 3)]


def collision_evidence(label, name):
    """The switch picks, Exp. marks, faint checks and Thunderbolt of one case.

    In log order, as (menus logged so far, record, values), taken from the R6
    logs. The no Spikes and living holder controls have their own sequences.
    """
    cleared, live = "cleared" in name, "live" in name
    slot = 1 if name.endswith("left") else 3
    other = 4 - slot

    def faint(turn, battler, index, marked):
        """One faint being handled: givenExpMons before and after Cmd_getexp."""
        after = marked | 1 << index
        return [(turn, kind, (battler, index, bits)) for kind, bits in
                (("faintcheck", marked), ("expmark", marked), ("expmark", after), ("faintcheck", after))]

    def pick(turn, battler, chosen, held, pending):
        """held and pending are given as (the picking battler's, its partner's)."""
        if battler == 3:
            held, pending = held[::-1], pending[::-1]
        return (turn, "pick", (battler, chosen, *held, *pending))

    records = [(4, "pick", (1, 2, 3, 1, 2, 6)), (4, "pick", (3, 0, 3, 1, 2, 0))]
    if cleared:
        records += faint(6, 1, 2, 0) + [pick(6, 1, 1, (2, 0), (1, 6))]
        records += faint(7, 1, 1, 4) + [pick(7, 1, 3, (1, 0), (3, 6))]
        records += faint(8, slot, 0, 6)
    else:
        # Shedinja faints to Spikes and its replacement takes the pending member.
        records += [(5, "expmark", (3, 1, 0)), (5, "expmark", (1, 2, 4)), (5, "pick", (1, 0, 2, 1, 0, 0))]
        records += faint(6, other, 0, 4) + [pick(6, other, 1, (0, 0), (1, 6))]
        records += faint(7, other, 1, 5) + [pick(7, other, 3, (1, 0), (3, 6))]
        if not live:  # the second copy faints: seen marked, so Cmd_getexp is skipped
            records.append((8, "faintcheck", (slot, 0, 7)))
    probe = 8 if live else 9
    drawn = live or (not cleared and label == "stock")
    records.append((probe, "act", (2, lr.THUNDERBOLT, slot if drawn else other)))
    if drawn:
        records.append((probe, "redirect", ()))
    return records


def recorded_evidence(seen):
    """The same records as one log has them."""
    records = []
    for turn, kind, fields in seen["follow"]["events"]:
        if kind in ("pick", "expmark", "faintcheck") or (kind == "act" and fields[1] == lr.THUNDERBOLT):
            records.append((turn, kind, tuple(fields)))
        elif kind == "msg" and any(lr.MESSAGE in text for text in fields[1:]):
            records.append((turn, "redirect", ()))
    return records


def evidence_order(label, name, seen):
    found, wanted = recorded_evidence(seen), collision_evidence(label, name)
    if found == wanted:
        return []
    at = next((i for i, (a, b) in enumerate(zip(found, wanted)) if a != b), min(len(found), len(wanted)))
    return [f"event order: entry {at + 1} is {found[at] if at < len(found) else 'missing'}, "
            f"wanted {wanted[at] if at < len(wanted) else 'no further entry'}"]


def collision_hp(name, menus):
    """The menu, slot and party records must give one HP for each Pokemon.

    One exception, which the fixture makes on purpose: with Spikes both foe
    slots hold party index 0 at menu 6. The party record then follows the copy
    sent out last (slot 3). Once the other copy has fainted, the party record is
    0 and the copy in the slot under test keeps the battle HP it had at menu 6.
    """
    spikes = "cleared" not in name
    slot = 1 if name.endswith("left") else 3
    problems, kept = [], None
    for number, menu in enumerate(menus, 1):
        foes, index = menu["foes"], menu["index"]
        hp = [menu["slots"][b]["hp"] for b in range(4)]

        def wrong(text):
            problems.append(f"HP disagrees at menu {number}: {text}")

        if min(foes) < 0 or foes[4:] != [0, 0]:
            wrong(f"the foe party record is not four Pokemon: {foes}")
            continue
        if menu["hp"] != hp:
            wrong(f"menu record {menu['hp']}, slot records {hp}")
        for battler in (0, 2):
            member = menu["party"].get(index[battler])
            if member is None or member["hp"] != hp[battler]:
                wrong(f"slot {battler} HP {hp[battler]}, party member {index[battler]} {member}")
        shared = index[1] == index[3]
        if shared != (spikes and number == 6) or (shared and index[1] != 0):
            wrong(f"foe slots hold party indexes {index[1]} and {index[3]}")
        elif shared:
            kept = hp[slot]
            if min(hp[1], hp[3]) <= 0 or foes[0] != hp[3]:
                wrong(f"shared party index 0 has HP {foes[0]}, slots 1 and 3 have {hp[1]} and {hp[3]}")
        else:
            for battler in (1, 3):
                member = index[battler]
                if member >= 4:
                    wrong(f"slot {battler} holds party index {member}")
                elif battler == slot and kept is not None and member == 0 and not menu["slots"][slot]["absent"]:
                    if foes[0] != 0 or hp[slot] != kept:
                        wrong(f"the copy left in slot {slot} has HP {hp[slot]} and its party record {foes[0]}, "
                              f"wanted {kept} and 0")
                elif foes[member] != hp[battler]:
                    wrong(f"slot {battler} HP {hp[battler]}, foe party member {member} HP {foes[member]}")
    return problems


def completion_marker(log):
    """"continued|1" once, after all the probe evidence: right before "done|1"."""
    lines = log.read_text(errors="replace").splitlines()
    found = [(number, line) for number, line in enumerate(lines, 1) if line.split("|")[0] == "continued"]
    if found == [(len(lines) - 1, "continued|1")]:
        return []
    return [f"completion marker: wanted one 'continued|1' at line {len(lines) - 1}, right before 'done|1', "
            f"found {found}"]


def snapshot_order(log):
    """Each menu snapshot of a collision log must be in the order it was written.

    turnMenu in lightning_rod_test.lua logs the SNAPSHOT records one after the
    other without letting the game run, so no event can fall among them and no
    two can change places. An event moved there keeps its menu count and its
    order among the other events. validate() has already found each record once
    for every menu.
    """
    lines = log.read_text(errors="replace").splitlines()
    starts = [number for number, line in enumerate(lines) if line.split("|")[0] == "menu"]
    for menu, start in enumerate(starts, 1):
        for number, wanted in enumerate(SNAPSHOT, start):
            kind, *fields = lines[number].split("|")
            if (f"{kind}|{fields[0]}" if kind in ("slots", "party") else kind) != wanted:
                return [f"menu snapshot {menu} is broken: line {number + 1}, wanted the {wanted!r} record, "
                        f"found {lines[number][:40]!r}"]
    return []


def negative_values(menus):
    """No menu snapshot can hold a negative party index or HP.

    The script reads both as unsigned. Python would resolve a negative index to
    an entry counted from the end, and records that agree on a negative HP
    would pass collision_hp.
    """
    for number, menu in enumerate(menus, 1):
        if min(menu["index"]) < 0:
            return [f"negative party index at menu {number}: {menu['index']}"]
        records = {"menu": menu["hp"], "battler": [slot["hp"] for slot in menu["slots"]],
                   "player party": [member["hp"] for _, member in sorted(menu["party"].items())],
                   "foe party": menu["foes"]}
        found = [f"{record} record {values}" for record, values in records.items() if min(values) < 0]
        if found:
            return [f"negative HP at menu {number}: {', '.join(found)}"]
    return []


def judge_collision(label, name, seen):
    cleared, live = "cleared" in name, "live" in name
    slot = 1 if name.endswith("left") else 3
    other = 4 - slot
    menus = seen["follow"]["menus"]
    wanted_menus = 9 if live else 10
    if "continued" not in seen or len(menus) != wanted_menus:
        return [f"battle did not continue: {len(menus)} menus, wanted {wanted_menus}"], ""
    problems = []
    for menu in menus:
        problems += flag_checks(menu)
    problems += evidence_order(label, name, seen)
    problems += collision_hp(name, menus)
    if events(seen, "inject"):
        problems.append("the fixture wrote givenExpMons")

    # Roar moves foe party index 3 into battler 1, then both foes switch in turn 5.
    if [menus[0]["index"][b] for b in (1, 3)] != [0, 1] or [menus[1]["index"][b] for b in (1, 3)] != [3, 1]:
        problems.append(f"Roar did not set up the slots: {menus[0]['index']} then {menus[1]['index']}")
    picks = [fields for _, fields in events(seen, "pick")]
    chosen = [(p[0], p[1]) for p in picks]
    if chosen != collision_switches(name):
        problems.append(f"foe switch choices {chosen}, wanted {collision_switches(name)}")
    elif not cleared and (picks[2][4], picks[2][5]) != (0, 0):
        problems.append(f"the replacement did not take the pending switch's member: {picks[2]}")
    after = menus[5]
    held = [after["index"][1], after["index"][3]]
    if cleared:
        if held != [2, 0]:
            problems.append(f"the control should hold party indexes [2, 0], holds {held}")
    else:
        same = after["ids"][1] == after["ids"][3] and after["slots"][1]["species"] == after["slots"][3]["species"] == 111
        if held != [0, 0] or not same:
            problems.append(f"the foe slots are not duplicated: party indexes {held}, species "
                            f"{[after['slots'][b]['species'] for b in (1, 3)]}")
        if not [f for _, f in events(seen, "expmark") if f[:2] == [1, 2] and f[2] & 4]:
            problems.append("Cmd_getexp did not mark Shedinja after Spikes")
    if bool(after["flags"][1] & 4) == cleared:
        problems.append(f"givenExpMons {after['flags'][1]} after the switches")
    if after["flags"][1] & 1:
        problems.append("party index 0 was marked before any Rhyhorn fainted")

    probe, end = menus[-2], menus[-1]
    bolts = [f for _, f in events(seen, "act") if f[:2] == [2, lr.THUNDERBOLT]]
    stale = not cleared and not live and label == "stock"
    drawn = stale or live
    living = slot if live else other
    target = slot if drawn else other
    if len(bolts) != 1 or bolts[0][2] != target:
        problems.append(f"Thunderbolt target {bolts}, wanted {target}")
    aimed = other
    lost = probe["hp"][aimed] - end["hp"][aimed]
    message = any(lr.MESSAGE in t for _, fields in events(seen, "msg") for t in fields[1:])
    if (lost != 0 if drawn else lost <= 0) or message != drawn:
        problems.append(f"the other foe lost {lost} HP, Lightning Rod message {message}")
    if probe["index"][aimed] != 3 or end["index"][aimed] != 3:
        problems.append(f"the Thunderbolt target changed: party indexes {probe['index']} then {end['index']}")

    rod = (lr.LIGHTNING_ROD, CHARCOAL)
    detail = f"slot{slot} "
    if live:
        now = probe["slots"][slot]
        if now["hp"] == 0 or now["absent"] or slot_state(probe, slot) != rod or probe["index"][slot] != 0:
            problems.append(f"slot {slot} is not the living second Rhyhorn: {now}, {slot_state(probe, slot)}")
        if slot_state(end, slot) != rod or end["slots"][slot]["hp"] == 0:
            problems.append(f"the living holder changed: {end['slots'][slot]}, {slot_state(end, slot)}")
        if not probe["flags"][1] & 1 or probe["foes"][0] != 0:
            problems.append(f"the first Rhyhorn had not fainted: givenExpMons {probe['flags'][1]}, "
                            f"foe HP {probe['foes']}")
        detail += f"living(party=0 hp={now['hp']} party_hp={probe['foes'][0]})"
    else:
        before, after_ko = menus[7], menus[8]
        turn = 8
        now = before["slots"][slot]
        if now["hp"] == 0 or before["index"][slot] != 0 or slot_state(before, slot) != rod:
            problems.append(f"slot {slot} did not hold a living Rhyhorn before the knockout: {now}")
        if bool(before["flags"][1] & 1) == cleared:
            problems.append(f"givenExpMons {before['flags'][1]} before the knockout")
        for menu in (after_ko, end):
            gone = menu["slots"][slot]
            if gone["hp"] != 0 or not gone["absent"] or menu["slots"][other]["absent"]:
                problems.append(f"slot {slot} is not the vacant foe slot: absent flags {menu['flags'][0]}")
            if menu["index"][slot] != 0 or menu["index"][other] != 3:
                problems.append(f"party indexes {menu['index']} after the knockout")
            wanted = rod if stale else (0, 0)
            if slot_state(menu, slot) != wanted:
                problems.append(f"vacant foe slot {slot} has ability and item {slot_state(menu, slot)}, "
                                f"wanted {wanted}")
        checks = [f for _, f in events(seen, "faintcheck") if f[0] == slot and f[1] == 0]
        # The second Rhyhorn's faint is the last one recorded for this slot and index.
        if not checks or bool(checks[-1 if not cleared else 0][2] & 1) == cleared:
            problems.append(f"givenExpMons as the faint was first handled: {checks}")
        wrote = writers(seen, slot, turn)
        if events(seen, "nowatch"):
            problems.append("no watchpoint: what cleared the slot was not recorded")
        elif cleared and "Cmd_getexp" not in wrote:
            problems.append(f"the slot was not cleared by Cmd_getexp: {sorted(wrote)}")
        elif stale and wrote & {"Cmd_getexp", "HandleFaintedMonActions"}:
            problems.append(f"the slot was written although the data should stay: {sorted(wrote)}")
        elif not cleared and not stale and ("HandleFaintedMonActions" not in wrote or "Cmd_getexp" in wrote):
            problems.append(f"the slot was not cleared by HandleFaintedMonActions alone: {sorted(wrote)}")
        detail += (f"vacant(party=0 ability,item={slot_state(after_ko, slot)} givenExp={after_ko['flags'][1]} "
                   f"wrote={sorted(wrote)})")
    return problems, detail + f" switches={chosen} target={bolts[0][2] if bolts else None} other foe lost={lost}"


def evaluate(label, name, log, functions, refs):
    """(problems, detail, parsed log) of one case on one build.

    The parsed log is None when the log cannot be judged, so that no other case
    is compared with it.
    """
    collision = name in COLLISION_CASES
    problems = lr.validate(log, follow=True, required=lr.needed(name), menu_records=("foes",) if collision else ())
    if not problems and collision:
        problems = completion_marker(log) or snapshot_order(log)
    if problems:
        return problems, "", None
    try:
        return judge_log(label, name, read(log, functions), refs)
    except (KeyError, IndexError, ValueError, TypeError) as error:
        return [f"the records do not fit the case: {error!r}"], "", None


def judge_log(label, name, seen, refs):
    if name in COLLISION_CASES:
        refused = negative_values(seen["follow"]["menus"])
        if refused:  # before any record is looked up by a party index
            return refused, "", None
    problems = ownership(seen)
    if name in REVIVE_CASES:
        more, detail = judge_revive(label, name, seen)
    elif name in FOE_CASES:
        more, detail = judge_foe(label, name, seen)
    elif name in INJECTED_CASES:
        more, detail = judge_injected(label, name, seen)
    elif name in COLLISION_CASES:
        more, detail = judge_collision(label, name, seen)
    elif name in lr.CASES:
        more, detail = lr.judge(label, name, seen)
        if label != "stock":
            stock = {n: s for (l, n), s in refs.items() if l == "stock"}
            more = more + lr.compare(label, name, seen, stock)
    elif name in lr.LEFTOVER_CASES:
        stock = {n: s for (l, n), s in refs.items() if l == "stock"}
        more, detail = lr.judge_leftover(label, name, seen, stock)
    else:
        more, detail = judge_ability(label, name, seen, refs)
        base, right, _, _ = parse_name(name)
        more = more + clear_checks(label, name, seen, 2 if right else 0)
    return problems + more, detail, seen


def ordered(names):
    """Controls first: cleared, then living holders, then the rest."""
    wanted = set(names)
    for name in names:
        if name in lr.CHANGED:
            wanted.add(lr.CHANGED[name])
        base, right, _, _ = parse_name(name)
        if base in ABILITY:
            reference = base + ("-right" if right else "")
            if name in lr.LEFTOVER_CASES or name in ABILITY_CASES + MIRROR_CASES:
                wanted.add(reference + "-cleared")
                if base in NEW:
                    wanted.add(reference + "-live")
    every = sum(BATCHES.values(), [])
    rank = lambda n: 0 if n.startswith("cleared") or n.endswith("-cleared") else 1 if n.endswith("-live") else 2
    return sorted((n for n in every if n in wanted), key=rank)


# ---- live runs ------------------------------------------------------------

def preflight(args, rom):
    """Sizes and hashes of a ROM pair, and that the fixture's EWRAM is unused."""
    elf, gba = f"{rom}.elf", f"{rom}.gba"
    text = subprocess.run([lr.tool(args, "nm"), "-n", "-S", elf], check=True, capture_output=True, text=True).stdout
    ewram_end, gmain = 0, None
    for parts in (line.split() for line in text.splitlines()):
        address = int(parts[0], 16)
        if parts[-1] == "gMain":
            gmain = address
        # Linker script end markers carry no size and are not data.
        if len(parts) == 4 and 0x02000000 <= address < 0x02040000:
            ewram_end = max(ewram_end, address + int(parts[1], 16))
    if ewram_end > 0x0203FC00 or gmain != 0x030030F0:
        sys.exit(f"{elf}: EWRAM used up to {ewram_end:08x}, gMain {gmain}: the fixture ranges are not free")
    data = Path(gba).read_bytes()
    return {"rom": str(gba), "sha1": hashlib.sha1(data).hexdigest(), "bytes": len(data),
            "elf_sha1": hashlib.sha1(Path(elf).read_bytes()).hexdigest(),
            "ewram_end": f"{ewram_end:08x}", "gMain": f"{gmain:08x}",
            "fixture_ewram": "0203fc00-02040000", "title": data[0xA0:0xB0].decode("ascii", "replace")}


def run_case(args, work, label, rom, name, stub, syms):
    sym, functions = syms
    folder = work / f"{label}-{name}"
    folder.mkdir()
    path = Path(shutil.copy(f"{rom}.gba", folder))
    log, script = folder / "run.log", folder / "autorun.lua"
    table = ",".join(f"{k}={v}" for k, v in sym.items())
    pair = lambda n: "{%d,%d}" % lr.function_range(functions, sym[n])
    sites = lr.SITES + ["HandleAction_UseMove"]
    cfg = (f"local CFG = {{follow=true, scenario='{name}', log=[[{log}]], dir=[[{folder.as_posix()}]], "
           f"stub={{{','.join(map(str, stub))}}}, sym={{{table}}}, inverse={lr.INVERSE}, "
           f"vblank={{{pair('VBlankIntr')},{pair('VBlankCB_Battle')}}}, "
           f"sites={{{','.join(f'{n}={pair(n)}' for n in sites)}}}}}\n")
    script.write_text(cfg + (HERE / "lightning_rod_test.lua").read_text())
    settings = Path(args.mgba).parent / "qt.ini"
    settings.write_text(lr.autorun_entry(script))
    command = [args.mgba]
    for option in ("videoSync=0", "audioSync=0", "mute=1", "fpsTarget=600"):
        command += ["-C", option]
    process = subprocess.Popen(command + [str(path)])
    try:
        stopped = watch(process, log, args.timeout, args.stall)
    finally:
        if process.poll() is None:
            process.kill()  # only the mGBA process started here
            process.wait()
    path.unlink()  # the ROM is kept once, in roms/
    return log, stopped


def watch(process, log, timeout, stall):
    """Wait for the script to finish. Returns why the run has to be cut short, or None.

    The script flushes every line, so a log that stops growing means a stalled
    emulator or script. The same limit covers a script that never starts.
    """
    start = changed = time.monotonic()
    size = 0
    while process.poll() is None:
        now = time.monotonic()
        if log.exists():
            if "\ndone|" in log.read_text(errors="replace"):
                return None
            if log.stat().st_size != size:
                size, changed = log.stat().st_size, now
        if now - changed >= stall:
            return f"stalled: no new log line for {stall} s"
        if now - start >= timeout:
            return f"not finished after {timeout} s"
        time.sleep(0.5)
    return None


def live(args, work):
    if work.exists() and any(work.iterdir()):
        sys.exit(f"refusing populated work folder {work}")
    work.mkdir(parents=True, exist_ok=True)
    (work / "roms").mkdir()
    roms, facts = {}, {}
    for label, source in (("stock", args.stock), ("fixed", args.fixed)):
        target = work / "roms" / Path(source).name
        for extension in (".gba", ".elf"):
            shutil.copy(f"{source}{extension}", f"{target}{extension}")
        roms[label] = str(target)
        facts[label] = preflight(args, target)
        print(f"{label}: {json.dumps(facts[label])}", flush=True)
    (work / "preflight.json").write_text(json.dumps(facts, indent=2))
    if not args.mgba:
        shutil.copytree(args.mgba_source, work / "mgba", ignore=shutil.ignore_patterns("qt.ini"))
        args.mgba = str(work / "mgba" / "mGBA.exe")
    stub = lr.build_stub(args, work)
    tables = {}
    for label, rom in roms.items():
        tables[label] = lr.symbols(args, rom)
        (work / f"symbols-{label}.json").write_text(json.dumps(tables[label]))
    names = ordered(args.cases or BATCHES[args.batch])
    (work / "cases.json").write_text(json.dumps(names))
    refs, failed, stalls = {}, {label: 0 for label in LABELS}, 0
    for name in names:
        for label in LABELS:
            if stalls >= STALL_LIMIT:
                problems, detail = [f"not run: batch stopped after {STALL_LIMIT} stalls in a row"], ""
            else:
                try:
                    log, stopped = run_case(args, work, label, roms[label], name, stub, tables[label])
                    stalls = stalls + 1 if stopped and stopped.startswith("stalled") else 0
                    problems, detail, seen = evaluate(label, name, log, tables[label][1], refs)
                    if seen is not None:
                        refs[label, name] = seen
                    if stopped:
                        problems = [stopped] + problems
                except (OSError, ValueError, KeyError, IndexError, TypeError) as error:
                    problems, detail = [repr(error)], ""
            failed[label] += bool(problems)
            verdict = "FAIL: " + "; ".join(problems) if problems else "PASS"
            print(f"{name:<28} {label:<6} {detail}  {verdict}", flush=True)
    for label, count in failed.items():
        print(f"total {label}: {len(names) - count}/{len(names)} passed")
    return 1 if any(failed.values()) else 0


# ---- offline replay and edited logs ---------------------------------------

def edit(lines, menu, change):
    """A copy of the log with change(fields) applied to the records of one menu onwards."""
    out, count = [], 0
    for line in lines:
        fields = line.split("|")
        if fields[0] == "menu":
            count += 1
        if count >= menu:
            fields = change(fields)
        if fields is not None:
            out.append("|".join(fields))
    return out


def set_slot(battler, column, value):
    """Rewrite one column (0 hp, 1 ability, 2 absent) of a slot in the menu records."""
    def change(fields):
        if fields[0] == "slots" and fields[1] in ("menu", "decision"):
            fields = list(fields)
            fields[2 + 4 * battler + column] = str(value(int(fields[2 + 4 * battler + column])))
        return fields
    return change


def move_absent(source, target):
    """Move the absent flag from one slot to another, in every record of it."""
    def change(fields):
        fields = list(fields)
        if fields[0] == "slots" and fields[1] in ("menu", "decision"):
            a, b = 2 + 4 * source + 2, 2 + 4 * target + 2
            fields[a], fields[b] = "0", "1"
        if fields[0] == "flags":
            fields[1] = str(int(fields[1]) & ~(1 << source) | (1 << target))
        return fields
    return change


def drop(predicate):
    return lambda fields: None if predicate(fields) else fields


def edits(label, name, lines):
    """(edit name, edited log, text the failure must contain) for one passing log."""
    out = []
    if name in COLLISION_CASES:
        slot = 1 if name.endswith("left") else 3
        cleared, live = "cleared" in name, "live" in name
        stale = not cleared and not live and label == "stock"
        if live:
            out.append(("drop-ability", edit(lines, 8, set_slot(slot, 1, lambda v: 0)), "living second Rhyhorn"))
        else:
            out.append(("drop-stale" if stale else "retain-stale",
                        edit(lines, 9, set_slot(slot, 1, lambda v: 0 if stale else 31)), "vacant foe slot"))
            out.append(("move-absent", edit(lines, 9, move_absent(slot, 4 - slot)), "not the vacant foe slot"))
        if not cleared:
            def unpair(fields):
                if fields[0] == "index":
                    fields = fields[:4] + ["1"]
                return fields
            out.append(("no-duplicate", edit(lines, 6, unpair), "not duplicated"))
        out.append(("no-switch-choices", edit(lines, 0, drop(lambda f: f[0] == "pick")), "foe switch choices"))
        out.append(("injected", lines[:1] + ["inject|0|1"] + lines[1:], "fixture wrote givenExpMons"))
    elif name in REVIVE_CASES:
        slot = 2 if name.endswith("right") else 0
        stale = label == "stock" and "cleared" not in name
        out.append(("retain-stale" if not stale else "drop-stale",
                    edit(lines, 3, lambda f: set_slot(slot, 1, lambda v: 0 if stale else 31)(f)
                         if f[0] == "slots" else f), "vacant slot"))
        out.append(("move-absent", edit(lines, 3, move_absent(slot, slot ^ 2)), "was not vacant"))
        out.append(("no-revival", edit(lines, 1, drop(lambda f: f[0] == "revived")), "no revival recorded"))
        out.append(("no-reentry-actions",
                    edit(lines, 4, drop(lambda f: f[0] in ("act", "asked") and f[1] == str(slot))), "no re-entry"))
        out.append(("not-reentered", edit(lines, 4, set_slot(slot, 0, lambda v: 0)), "did not re-enter"))
    elif name in FOE_CASES:
        slot = 3 if name.endswith("right") else 1
        menus = sum(1 for line in lines if line.startswith("menu|"))
        out.append(("retain-stale", edit(lines, menus - 1, set_slot(slot, 1, lambda v: 31)), "vacant foe slot"))
        out.append(("move-absent", edit(lines, menus - 1, move_absent(slot, 4 - slot)), "not the vacant foe slot"))
        out.append(("no-clear-writes", edit(lines, 1, drop(lambda f: f[0] == "write" and f[1] == str(slot))),
                    "not cleared by Cmd_getexp"))
    elif name in INJECTED_CASES:
        slot = 3 if name.endswith("right") else 1
        ability = 31 if "rod" in name else 23 if "shadowtag" in name else 42
        stale = label == "stock"
        out.append(("drop-stale" if stale else "retain-stale",
                    edit(lines, 2, set_slot(slot, 1, lambda v: 0 if stale else ability)), "has ability and item"))
        out.append(("move-absent", edit(lines, 2, move_absent(slot, 4 - slot)), "is not vacant"))
        out.append(("no-injection", edit(lines, 1, drop(lambda f: f[0] == "inject")), "injection missing"))
    elif name in lr.CASES:
        slot, data = lr.CASES[name][1], lr.CASES[name][2]
        kept = label == "stock" or name.startswith("link")
        if data == "living" or (data != "cleared" and kept):
            out.append(("drop-ability", edit(lines, 0, set_slot(slot, 1, lambda v: 0)), "wanted it"))
        else:
            out.append(("retain-stale", edit(lines, 0, set_slot(slot, 1, lambda v: 31)), "wanted it"))
        if data == "living":
            out.append(("set-absent", edit(lines, 0, move_absent(slot ^ 2, slot)), "not as set up"))
        else:
            out.append(("move-absent", edit(lines, 0, move_absent(slot, slot ^ 2)), "not as set up"))
    else:
        base, right, variant, link = parse_name(name)
        slot = 2 if right else 0
        kept = variant == "live" or (variant == "" and (label == "stock" or link))
        ability = ABILITY[base][0]
        out.append(("drop-ability" if kept else "retain-stale",
                    edit(lines, 3, set_slot(slot, 1, lambda v: 0 if kept else ability)), "ability and item"))
        if variant == "live":
            out.append(("set-absent", edit(lines, 3, move_absent(slot ^ 2, slot)), "living holder"))
        else:
            out.append(("move-absent", edit(lines, 3, move_absent(slot, slot ^ 2)), "not vacant"))
        if base == "magnetpull" and not kept:
            out.append(("no-absorb-check", edit(lines, 0, drop(lambda f: f[0] == "absorb")), "did not weigh"))
        if base in LOOKUP and name not in EXISTING:
            out.append(("no-lookup", edit(lines, 0, drop(lambda f: f[0] == "lookup")), "no lookup"))
    return out


def collision_controls(label, name, lines):
    """(control name, edited log, reason) for the order, HP and completion checks.

    Made from a passing collision log, and counted apart from edits().
    """
    cleared, live = "cleared" in name, "live" in name
    slot = 1 if name.endswith("left") else 3
    other = 4 - slot
    drawn = live or (not cleared and label == "stock")
    last = sum(line.startswith("menu|") for line in lines)
    probe = [line for line in lines if line.startswith("menu|")][-2].split("|")
    probed = int(probe[1 + other])
    out = []

    def add(kind, edited, reason):
        out.append((kind, edited, reason))

    def before_end(rest, moved):
        """rest with moved put after the final menu's records."""
        return rest[:-2] + moved + rest[-2:]

    def late(kind, match):
        add(kind, before_end([l for l in lines if not match(l)], [l for l in lines if match(l)]), "event order")

    def find(prefix, start=0):
        return next(i for i in range(start, len(lines)) if lines[i].startswith(prefix))

    def at_menu(number, change):
        """change(fields) gives the records that replace one record of one menu."""
        result, count = [], 0
        for line in lines:
            fields = line.split("|")
            count += fields[0] == "menu"
            result += ["|".join(f) for f in change(fields)] if count == number else [line]
        return result

    def put(fields, position, value):
        return fields[:position] + [str(value(int(fields[position])))] + fields[position + 1:]

    def hp(value, battler, menu=False, slots=False, party=None):
        """Rewrite one HP in the chosen records of a menu."""
        def change(fields):
            if menu and fields[0] == "menu":
                fields = put(fields, 1 + battler, value)
            if slots and fields[:2] == ["slots", "menu"]:
                fields = put(fields, 2 + 4 * battler, value)
            if party is not None and fields[0] == "foes":
                fields = put(fields, 1 + party, value)
            return [fields]
        return change

    def foe_record(copies):
        return lambda fields: copies(fields) if fields[0] == "foes" else [fields]

    late("order-picks", lambda l: l.startswith("pick|"))
    late("order-expmarks", lambda l: l.startswith("expmark|"))
    late("order-faintchecks", lambda l: l.startswith("faintcheck|"))
    late("order-thunderbolt", lambda l: l.startswith(f"act|2|{lr.THUNDERBOLT}|"))
    if drawn:
        late("order-redirect", lambda l: l.startswith("msg|") and lr.MESSAGE in l)
    first = find("faintcheck|")
    mark = find("expmark|", first)
    swapped = list(lines)
    swapped[first], swapped[mark] = swapped[mark], swapped[first]
    add("order-within-turn", swapped, "event order")
    add("order-missing", lines[:first] + lines[first + 1:], "event order")
    add("order-extra", before_end(lines, [f"faintcheck|{slot}|0|7"]), "event order")

    add("hp-missing", at_menu(last, foe_record(lambda f: [])), "no foes record")
    add("hp-duplicate", at_menu(last, foe_record(lambda f: [f, f])), "second foes record")
    add("hp-malformed", at_menu(last, foe_record(lambda f: [f[:-1]])), "foes record has 5 fields")
    add("hp-menu", at_menu(last, hp(lambda v: v - 1, other, menu=True)), "HP disagrees")
    add("hp-slot", at_menu(last, hp(lambda v: v + 1, other, slots=True)), "HP disagrees")
    add("hp-party", at_menu(last, hp(lambda v: v + 1, other, party=3)), "HP disagrees")
    everywhere = {"menu": True, "slots": True, "party": 3}
    add("hp-increase", at_menu(last, hp(lambda v: probed + 1, other, **everywhere)), "the other foe lost")
    add("hp-damage-flip", at_menu(last, hp(lambda v: probed - 1 if drawn else probed, other, **everywhere)),
        "the other foe lost")
    add("hp-target", at_menu(last, lambda f: [put(f, 1 + other, lambda v: 2)] if f[0] == "index" else [f]),
        "Thunderbolt target changed")
    if not cleared:
        survivor = int([line for line in lines if line.startswith("menu|")][6].split("|")[1 + slot])
        add("hp-shared", at_menu(6, hp(lambda v: v + 1, slot, party=0)), "shared party index 0")
        add("hp-orphan", at_menu(7, hp(lambda v: v - 1, slot, menu=True, slots=True)), "copy left in slot")
        add("hp-orphan-party", at_menu(7, hp(lambda v: survivor, slot, party=0)), "copy left in slot")

    at = find("continued|")
    without = lines[:at] + lines[at + 1:]
    final = max(i for i, line in enumerate(without) if line.startswith("menu|"))
    add("done-false", lines[:at] + ["continued|0"] + lines[at + 1:], "completion marker")
    add("done-missing", without, "completion marker")
    add("done-duplicate", lines[:at] + [lines[at]] + lines[at:], "second continued record")
    add("done-early", without[:final + 1] + [lines[at]] + without[final + 1:], "completion marker")
    add("done-at-start", without[:1] + [lines[at]] + without[1:], "completion marker")
    return out


def inventory(work, expected):
    """Why a work folder does not hold the run it should."""
    try:
        listed = json.loads((work / "cases.json").read_text())
    except (OSError, ValueError) as error:
        return [f"cannot read cases.json: {error}"]
    problems = lr.check_selection(listed, set(sum(BATCHES.values(), [])), "cases.json")
    if isinstance(listed, list) and all(isinstance(name, str) for name in listed):
        problems += [f"cases.json: missing case {name}" for name in expected if listed and name not in listed]
        problems += [f"cases.json: case {name} is not in the selection" for name in dict.fromkeys(listed)
                     if name not in expected and name in sum(BATCHES.values(), [])]
    return problems + lr.unexpected_logs(work, expected)


def load_symbols(work, labels=LABELS):
    try:
        tables = {label: json.loads((work / f"symbols-{label}.json").read_text()) for label in labels}
        return {label: [(int(a), str(n)) for a, n in tables[label][1]] for label in labels}
    except (OSError, ValueError, KeyError, IndexError, TypeError) as error:
        sys.exit(f"{work}: cannot read the symbol records: {error!r}")


def folder_identity(evidence, work):
    """What is not as recorded in one archived work folder, apart from its logs.

    Returns the problems of each build and the number of ROM and ELF files that
    were there to be checked; a copy of the records alone has none. The game,
    build and ROM pair come from the recorded plan and preflight, and both must
    match the checksum list before they are believed.
    """
    archived = f"{work.parent.name}/{work.name}"
    shared = evidence.check(f"{work.parent.name}/plan.json", work.parent / "plan.json")
    step = None if shared else lr.plan_step(work, "followup.py")
    records = evidence.check(f"{archived}/preflight.json", work / "preflight.json")
    facts = None if records else json.loads((work / "preflight.json").read_text())
    shared += records
    game = lr.game_of(step["--stock"][0]) if step and step.get("--stock") else None
    names = {"stock": f"poke{game}_rev1", "fixed": f"pokefireleafdefinitive_{game}"}
    untrusted, files = {}, 0
    for label in LABELS:
        problems = shared + evidence.check(f"{archived}/symbols-{label}.json", work / f"symbols-{label}.json")
        recorded = step.get(f"--{label}") if step else None
        if step and (not recorded or Path(recorded[0]).name != names[label]):
            problems.append(f"{lr.IDENTITY}the recorded plan ran {Path(recorded[0]).name if recorded else 'no ROM'} "
                            f"as the {label} build, not {names[label]}")
        elif recorded:
            name = names[label]
            if facts and Path(facts[label]["rom"]).name != f"{name}.gba":
                problems.append(f"{lr.IDENTITY}preflight.json records another ROM for the {label} build")
            for extension, key in ((".gba", "sha1"), (".elf", "elf_sha1")):
                entry, path = f"{archived}/roms/{name}{extension}", work / "roms" / f"{name}{extension}"
                wanted, found = evidence.recorded(entry)
                problems += found
                if wanted and evidence.named(name + extension)[0] != wanted:
                    problems.append(f"{lr.IDENTITY}{entry} differs from other archived files of that name")
                if path.is_file():
                    files += 1
                    problems += evidence.check(entry, path)
                    if facts and hashlib.sha1(path.read_bytes()).hexdigest() != facts[label][key]:
                        problems.append(f"{lr.IDENTITY}{entry} is not the file preflight.json records")
        untrusted[label] = problems
    return untrusted, files


def replay_folder(work, expected, context, out, skip=(), evidence=None):
    """Judge one work folder and edited copies of its passing logs.

    Returns the verdicts by (build, case), the inventory problems, the counts of
    edits rejected and made, and the same two counts for collision_controls().
    Every expected case gets a verdict, whether or not its log is there. With
    evidence, a log is judged only if it and the
    records needed to read it are the recorded ones; the edited copies are
    judged without that check, so that each fails for its own reason.
    """
    archived = f"{work.parent.name}/{work.name}"
    untrusted = {label: [] for label in LABELS}
    problems = inventory(work, expected)
    if evidence:
        untrusted, files = folder_identity(evidence, work)
        problems += evidence.check(f"{archived}/cases.json", work / "cases.json")
        print(f"evidence {context}: checked against the list; {files} of 4 ROM and ELF files present")
    functions = load_symbols(work, [label for label in LABELS if not untrusted[label]])
    for problem in problems:
        print(f"inventory FAIL: {context}: {problem}")
    refs, verdicts = {}, {}
    for name in expected:
        if name in skip:
            continue
        for label in LABELS:
            log, found = work / f"{label}-{name}" / "run.log", list(untrusted[label])
            if evidence and log.is_file():
                found += evidence.check(f"{archived}/{label}-{name}/run.log", log)
            if found:
                detail, seen = "", None
            else:
                found, detail, seen = evaluate(label, name, log, functions[label], refs)
            if seen is not None:
                refs[label, name] = seen
            verdicts[label, name] = found
            verdict = f"FAIL: {context}: " + "; ".join(found) if found else "PASS"
            print(f"{name:<28} {label:<6} {detail}  {verdict}")
    counts = {"edit": [0, 0], "control": [0, 0]}  # rejected, made
    for (label, name), found in verdicts.items():
        if found:
            continue
        lines = (work / f"{label}-{name}" / "run.log").read_text(errors="replace").splitlines()
        (out / f"{label}-{name}").mkdir(parents=True, exist_ok=True)
        damaged = [("edit", *made) for made in edits(label, name, lines)]
        if name in COLLISION_CASES:
            damaged += [("control", *made) for made in collision_controls(label, name, lines)]
        for group, kind, edited, reason in damaged:
            path = out / f"{label}-{name}" / f"{kind}.log"
            path.write_text("\n".join(edited) + "\n")
            seen_problems = evaluate(label, name, path, functions[label], refs)[0]
            good = edited != lines and any(reason in p for p in seen_problems)
            counts[group][0] += good
            counts[group][1] += 1
            print(f"{group} {name:<28} {label:<6} {kind:<20} "
                  f"{'REJECTED' if good else 'NOT-REJECTED'}: {'; '.join(seen_problems)}")
    return (verdicts, problems, *counts["edit"], *counts["control"])


def scratch(args, source):
    """The folder for edited logs: new or empty, and outside what is replayed."""
    if not args.out:
        return Path(tempfile.mkdtemp(prefix="fl3-replay-"))
    out = Path(args.out).resolve()
    if out == source or source in out.parents:
        sys.exit(f"--out must be outside {source}, which is only read")
    if out.exists() and (not out.is_dir() or any(out.iterdir())):
        sys.exit(f"refusing populated output folder {out}")
    out.mkdir(parents=True, exist_ok=True)
    return out


def recorded_selection(step):
    """The case names a recorded plan step chose, unexpanded."""
    if "--cases" in step:
        return step["--cases"]
    batch = step.get("--batch", ["abilities"])[0]
    return BATCHES.get(batch, [f"batch {batch}"])


def replay(args, work):
    if not work.is_dir():
        sys.exit(f"no work folder {work}")
    known = set(sum(BATCHES.values(), []))
    step = lr.plan_step(work, "followup.py")
    recorded = recorded_selection(step) if step else None
    given = args.cases if args.cases is not None else BATCHES[args.batch] if args.batch else None
    chosen = given if given is not None else recorded
    if chosen is None:
        sys.exit(f"{work}: no recorded plan beside it, so name the selection with --batch or --cases")
    problems = lr.check_selection(recorded, known, "recorded plan") if recorded is not None else []
    problems += lr.check_selection(chosen, known, "selection")
    if recorded is not None and given is not None and set(recorded) != set(given):
        problems.append("the selection differs from the one in the recorded plan")
    game = lr.game_of(step["--stock"][0]) if step and step.get("--stock") else "unknown game"
    context = f"{game} {work.parent.name}/{work.name}"
    for problem in problems:
        print(f"inventory FAIL: {context}: {problem}")
    evidence = lr.Evidence(args.checksums) if args.checksums else None
    if evidence:
        for problem in evidence.problems:
            print(f"evidence FAIL: {context}: {problem}")
    else:
        print("not verified as archived evidence: nothing was checked against a checksum list (--checksums)")
    out = scratch(args, work)
    print(f"edited logs are written to {out}")
    verdicts, more, rejected, total, caught, made = replay_folder(work, ordered(chosen), context, out,
                                                                  evidence=evidence)
    failed = 0
    for label in LABELS:
        found = [v for (l, _), v in verdicts.items() if l == label]
        failed += sum(map(bool, found))
        print(f"total {context} {label}: {sum(not v for v in found)}/{len(found)} passed")
    print(f"unchanged logs: {len(verdicts) - failed}/{len(verdicts)} passed")
    print(f"edited logs: {rejected}/{total} rejected for the intended reason")
    if made:
        print(f"collision judge controls: {caught}/{made} rejected for the intended reason")
    untrusted = evidence and evidence.problems
    return 1 if problems or more or untrusted or failed or not verdicts or rejected != total or caught != made else 0


def recorded_failures(folder):
    """Cases the queue recorded as failed when a folder's step ran live."""
    result = json.loads((folder.parent / "result.json").read_text())
    (step,) = [s for s in result["steps"] if s["name"] == folder.name]
    return {match[1] for problem in step["problems"]
            for match in [re.fullmatch(r"unexpected failure: (\S+) \(FAIL\)", problem)] if match}


def check_part(folder, game, names, skip, evidence=None):
    """Check one FINAL entry against what the queue recorded for its folder."""
    step = lr.plan_step(folder, "followup.py")
    if step is None:
        return ["no recorded plan"]
    problems = lr.check_selection(recorded_selection(step), set(sum(BATCHES.values(), [])), "recorded plan")
    if set(recorded_selection(step)) != set(names):
        problems.append("the recorded plan chose other cases than FINAL lists")
    if lr.game_of(step.get("--stock", [""])[0]) != game or lr.game_of(step.get("--fixed", [""])[0]) != game:
        problems.append(f"the recorded plan did not run the {game} ROMs")
    if step["expected"] != {f"{label}/{name}": "PASS" for name in ordered(names) for label in LABELS}:
        problems.append("the plan's expected verdicts are not one PASS for each case and build")
    if evidence:
        problems += evidence.check(f"{folder.parent.name}/result.json", folder.parent / "result.json")
    try:
        failures = recorded_failures(folder)
    except (OSError, ValueError, KeyError, TypeError) as error:
        return problems + [f"cannot read the recorded results: {error!r}"]
    replaced = {f"{label}/{name}" for name in skip for label in LABELS}
    if failures != replaced:
        problems.append(f"recorded failures {sorted(failures)} are not the replaced cases {sorted(replaced)}")
    problems += [f"superseded evidence is gone: {label}-{name}/run.log" for name in skip for label in LABELS
                 if not (folder / f"{label}-{name}" / "run.log").is_file()]
    return problems


def archive(args, root):
    """Replay the whole recorded matrix from the queue folders."""
    if not root.is_dir():
        sys.exit(f"no archive folder {root}")
    out = scratch(args, root)
    print(f"edited logs are written to {out}")
    evidence = None if args.unverified else lr.Evidence(args.checksums or lr.CHECKSUMS)
    every = sum((BATCHES[batch] for batch in ARCHIVE_BATCHES), [])
    failed, summary = False, []
    if evidence:
        print(f"logs and records are checked against {evidence.path}")
        for problem in evidence.problems:
            print(f"evidence FAIL: {problem}")
            failed = True
    else:
        print("UNVERIFIED: nothing is checked against a checksum list; this is not archived evidence")
    for game, parts in FINAL.items():
        counted, passed = collections.Counter(), collections.Counter()
        cases = collections.Counter()
        edits_made = edits_rejected = 0
        for run_name, folder_name, what, skip in parts:
            folder = root / run_name / folder_name
            context = f"{game} {run_name}/{folder_name}"
            names = BATCHES[what] if isinstance(what, str) else what
            if not folder.is_dir():
                print(f"inventory FAIL: {context}: missing work folder; cases {', '.join(ordered(names))}, "
                      f"builds {' and '.join(LABELS)}")
                failed = True
                continue
            problems = check_part(folder, game, names, skip, evidence)
            for problem in problems:
                print(f"inventory FAIL: {context}: {problem}")
            if skip:
                print(f"superseded {context}: {', '.join(skip)} ({len(skip) * len(LABELS)} results kept in the "
                      f"folder and not counted): {SUPERSEDED[run_name, folder_name]}")
            verdicts, more, rejected, total, caught, made = replay_folder(
                folder, ordered(names), context, out / f"{run_name}-{folder_name}", skip, evidence)
            failed = failed or bool(problems or more) or caught != made  # no collision batch here: 0 of 0
            edits_made += total
            edits_rejected += rejected
            for (label, name), found in verdicts.items():
                batch = next(b for b, listed in BATCHES.items() if name in listed)
                counted[label, name] += 1
                cases[batch, label] += 1
                passed[batch, label] += not found
        for name in every:
            for label in LABELS:
                if counted[label, name] != 1:
                    print(f"coverage FAIL: {game} case {name} build {label} is counted {counted[label, name]} times")
                    failed = True
        for batch in ARCHIVE_BATCHES:
            summary.append(f"{game:<9} {batch:<9} " + "  ".join(
                f"{label} {passed[batch, label]}/{len(BATCHES[batch])}" for label in LABELS))
        totals = {label: sum(passed[batch, label] for batch in ARCHIVE_BATCHES) for label in LABELS}
        summary.append(f"{game:<9} {'total':<9} " + "  ".join(
            f"{label} {totals[label]}/{len(every)}" for label in LABELS))
        summary.append(f"{game:<9} edited logs {edits_rejected}/{edits_made} rejected for the intended reason")
        failed = failed or any(n != len(every) for n in totals.values()) or edits_rejected != edits_made
    print("\n".join(summary))
    note = "" if evidence else ", UNVERIFIED: logs not checked against the checksum list"
    print(("archive replay FAILED" if failed else "archive replay passed") + note)
    return 1 if failed else 0


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--replay", action="store_true")
    parser.add_argument("--archive", help="the queue's archive/fl3 folder: replay the whole recorded matrix")
    parser.add_argument("--workdir")
    parser.add_argument("--out", help="with --replay or --archive: a new folder for the edited logs")
    parser.add_argument("--checksums", nargs="?", const=str(lr.CHECKSUMS),
                        help="SHA-256 list of the archive. --replay: verify against it. --archive: use this copy")
    parser.add_argument("--unverified", action="store_true",
                        help="with --archive: judge edited copies without the checksum list")
    parser.add_argument("--batch", choices=list(BATCHES), help="live default: abilities")
    parser.add_argument("--cases", nargs="+", choices=sum(BATCHES.values(), []))
    parser.add_argument("--stock")
    parser.add_argument("--fixed")
    parser.add_argument("--mgba", help="an already private portable mGBA; otherwise --mgba-source is copied")
    parser.add_argument("--mgba-source", default=r"C:\mGBA-0.11.0")
    parser.add_argument("--msys", default=r"C:\msys64")
    parser.add_argument("--timeout", type=int, default=240, help="seconds per mGBA run")
    parser.add_argument("--stall", type=int, default=120, help="seconds without a new log line before mGBA is stopped")
    args = parser.parse_args()
    if args.unverified and (not args.archive or args.checksums):
        parser.error("--unverified goes with --archive, without --checksums")
    if args.checksums and not (args.archive or args.replay):
        parser.error("--checksums goes with --replay or --archive")
    if args.archive:
        sys.exit(archive(args, Path(args.archive).resolve()))
    if not args.workdir:
        parser.error("--workdir is required")
    work = Path(args.workdir).resolve()
    if args.replay:
        sys.exit(replay(args, work))
    if not (args.stock and args.fixed):
        parser.error("a live run needs --stock and --fixed")
    args.batch = args.batch or "abilities"
    sys.exit(live(args, work))


if __name__ == "__main__":
    main()
