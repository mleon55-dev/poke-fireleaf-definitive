#!/usr/bin/env python3
"""Stale Special Defense edge cases: switch-in, Transform, Skill Swap and level up.

Each case is data: the party (species, level, moves, IVs, personality), the two
foes and the menu choices. run.py hands it to spdef_test.lua, and expected()
works the whole log out from the same inputs, species data and game formulas.
Nothing is read back from a log, so the same bad edit made to the stock and the
Definitive log fails both.

    python tests/spdef/edge.py WORKDIR [WORKDIR ...]

judges the edge logs in a run.py work folder again (no mGBA, ROM or ELF) and then
requires damaged copies, each made the same way to both builds, to fail. Last, it
runs run.py --replay --prefix on scratch copies of the CHANGED cases, with the
retail log standing in for the pre-fix build (must pass) and then the Definitive
log (must fail). No pre-fix ROM was run for the edge cases.

Cases ("-left" is the left-slot control, battler 0):
  combo-*    a Snorlax switches to a Ditto (party slot 2), which Transforms into
             the foe's Chansey; the partner knocks Chansey out, the Ditto gains
             levels, and the foe attacks again.
  lv24-right a level 24 Hypno reaches 25. lv25-right is the no-level control: a
             level 25 Hypno ends 39 Exp. Points short of 26.
  swap-*     a level 17 Hypno Skill Swaps with the foe's Dewgong (Insomnia for
             Thick Fat), reaches 18, then swaps back. Only the Ability fields and
             the Ice damage may follow the swaps; Sp. Def follows the level up.
"""
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

MACHAMP, DEWGONG, HYPNO, CHANSEY, DITTO, JOLTEON, SNORLAX = 68, 87, 97, 113, 132, 135, 143
WATER_GUN, AURORA_BEAM, TRANSFORM, SPLASH, VITAL_THROW, SKILL_SWAP = 55, 62, 144, 150, 233, 285
NORMAL, FIGHTING, WATER, ELECTRIC, PSYCHIC, ICE = 0, 1, 11, 13, 14, 15
GUTS, THICK_FAT, INSOMNIA, LIMBER, VOLT_ABSORB, IMMUNITY, NATURAL_CURE = 62, 47, 15, 7, 10, 17, 30

# Base stats in the game's order (HP, Atk, Def, Speed, Sp. Atk, Sp. Def), the
# first Ability slot (every personality here is even) and types.
SPECIES = {
    MACHAMP: ((90, 130, 80, 55, 65, 85), GUTS, (FIGHTING, FIGHTING)),
    DEWGONG: ((90, 70, 80, 70, 70, 95), THICK_FAT, (WATER, ICE)),
    HYPNO: ((85, 73, 70, 67, 73, 115), INSOMNIA, (PSYCHIC, PSYCHIC)),
    CHANSEY: ((250, 5, 5, 50, 35, 105), NATURAL_CURE, (NORMAL, NORMAL)),
    DITTO: ((48, 48, 48, 48, 48, 48), LIMBER, (NORMAL, NORMAL)),
    JOLTEON: ((65, 65, 60, 130, 110, 95), VOLT_ABSORB, (ELECTRIC, ELECTRIC)),
    SNORLAX: ((160, 110, 65, 30, 65, 110), IMMUNITY, (NORMAL, NORMAL)),
}
# Total experience at a level, by each species' growth rate.
EXP_AT = {
    DITTO: lambda n: n ** 3,
    HYPNO: lambda n: n ** 3,
    SNORLAX: lambda n: 5 * n ** 3 // 4,
    MACHAMP: lambda n: 6 * n ** 3 // 5 - 15 * n ** 2 + 100 * n - 140,
}
MOVES = {WATER_GUN: (40, WATER), AURORA_BEAM: (65, ICE)}
CHANSEY_YIELD, CHANSEY_LEVEL = 255, 70

# The game's characters for the names that seed a trainer Pokemon's personality.
CHARS = {" ": 0x00, "&": 0x2D} | {chr(ord("A") + i): 0xBB + i for i in range(26)}
TRAINER_NAME = "ELI & ANNE"
NAMES = {CHANSEY: "CHANSEY", JOLTEON: "JOLTEON", DEWGONG: "DEWGONG"}

STATS = ("atk", "def", "speed", "spatk", "spdef")
CALM = 20  # +Sp. Def, -Attack. Every party member has it, with an even personality.
IVS_LEAD = (31, 31, 31, 31, 31, 31)
IVS_HYPNO = (31, 9, 17, 0, 23, 31)  # Speed 0: the Dewgong moves before it
IVS_DITTO = (31, 5, 11, 7, 13, 31)


def member(species, level, moves, ivs, number):
    return {"species": species, "level": level, "moves": (*moves, 0, 0, 0, 0)[:4], "ivs": ivs,
            "personality": CALM + 50 * number}


MACHAMP_70 = member(MACHAMP, 70, (VITAL_THROW, SPLASH), IVS_LEAD, 1)
SNORLAX_50 = member(SNORLAX, 50, (SPLASH, SPLASH), IVS_LEAD, 2)
DITTO_10 = member(DITTO, 10, (TRANSFORM,), IVS_DITTO, 3)

SPLASHES = (1, None)        # (move menu slot, target battler)
KNOCKOUT = (0, 1)           # Vital Throw at the Chansey
USE_TRANSFORM = (0, 1)
USE_SKILL_SWAP = (0, 3)


def case(at, party, foe, turns):
    """turns: one {battler: choice} per turn; a choice is (slot, target) or "switch"."""
    return {"at": at, "party": party, "foes": ((CHANSEY, CHANSEY_LEVEL, SPLASH), foe), "turns": turns}


def combo(at):
    me, partner = at, 2 - at
    party = [SNORLAX_50, MACHAMP_70] if at == 0 else [MACHAMP_70, SNORLAX_50]
    return case(at, party + [DITTO_10], (JOLTEON, 14, WATER_GUN), (
        {me: "switch", partner: SPLASHES},
        {me: USE_TRANSFORM, partner: SPLASHES},
        {me: SPLASHES, partner: KNOCKOUT},
        {me: SPLASHES, partner: SPLASHES},
    ))


def level(at, start):
    me, partner = at, 2 - at
    hypno = member(HYPNO, start, (SPLASH, SPLASH), IVS_HYPNO, 0)
    return case(at, [MACHAMP_70, hypno] if at else [hypno, MACHAMP_70], (JOLTEON, 40, WATER_GUN), (
        {me: SPLASHES, partner: SPLASHES},
        {me: SPLASHES, partner: KNOCKOUT},
        {me: SPLASHES, partner: SPLASHES},
    ))


def swap(at):
    me, partner = at, 2 - at
    hypno = member(HYPNO, 17, (SKILL_SWAP, SPLASH), IVS_HYPNO, 0)
    return case(at, [MACHAMP_70, hypno] if at else [hypno, MACHAMP_70], (DEWGONG, 20, AURORA_BEAM), (
        {me: USE_SKILL_SWAP, partner: SPLASHES},
        {me: SPLASHES, partner: KNOCKOUT},
        {me: USE_SKILL_SWAP, partner: SPLASHES},
        {me: SPLASHES, partner: SPLASHES},
    ))


CASES = {
    "combo-right": combo(2),
    "combo-left": combo(0),
    "lv24-right": level(2, 24),
    "lv25-right": level(2, 25),
    "swap-right": swap(2),
    "swap-left": swap(0),
}
# Right-hand level ups, where stock keeps the old battle Special Defense.
CHANGED = ("combo-right", "lv24-right", "swap-right")


def switches(fixture):
    return any(choice == "switch" for turn in fixture["turns"] for choice in turn.values())


def leveler_slot(fixture):
    return 2 if switches(fixture) else fixture["at"] // 2


def lua(scenario):
    """The case as the CFG.edge table spdef_test.lua reads."""
    fixture = CASES[scenario]

    def table(values):
        return "{" + ",".join(map(str, values)) + "}"

    def choice(value):
        if value == "switch":
            return f"{{switchTo={leveler_slot(fixture)}}}"
        slot, target = value
        return f"{{slot={slot}" + ("}" if target is None else f",target={target}}}")

    party = (f"{{species={m['species']},level={m['level']},"
             f"ivs={sum(iv << 5 * i for i, iv in enumerate(m['ivs']))},"
             f"personality={m['personality']},moves={table(m['moves'])}}}" for m in fixture["party"])
    turns = ("{" + ",".join(f"[{b}]={choice(c)}" for b, c in sorted(t.items())) + "}" for t in fixture["turns"])
    return (f"{{at={fixture['at']},slot={leveler_slot(fixture)},switch={str(switches(fixture)).lower()},"
            f"party={table(party)},foes={table(table(f) for f in fixture['foes'])},turns={table(turns)}}}")


def stat(species, ivs, at_level, nature, index):
    """CalculateMonStats, without EVs: the 2 HP EVs a Chansey gives change nothing."""
    value = (2 * SPECIES[species][0][index] + ivs[index]) * at_level // 100
    if index == 0:
        return value + at_level + 10
    value += 5
    raised, lowered = divmod(nature, 5)  # both in the order Atk, Def, Speed, Sp. Atk, Sp. Def
    if raised != lowered and index - 1 in (raised, lowered):
        value = value * (110 if index - 1 == raised else 90) // 100
    return value


def all_stats(species, ivs, at_level, nature):
    return {name: stat(species, ivs, at_level, nature, i) for i, name in enumerate(("maxHP", *STATS))}


def trainer_mons(foes, personality_base=0x80):
    """CreateNPCTrainerParty: the name hash runs on from one Pokemon to the next."""
    name_hash, out = 0, []
    for species, at_level, move in foes:
        name_hash += sum(CHARS[c] for c in TRAINER_NAME + NAMES[species])
        personality = personality_base + (name_hash << 8) & 0xFFFFFFFF
        _, ability, types = SPECIES[species]
        out.append({"species": species, "level": at_level, "move": move, "ability": ability, "types": types,
                    "personality": personality, **all_stats(species, (0,) * 6, at_level, personality % 25)})
    return out


def damage(foe, target):
    """CalculateBaseDamage for a special move at full roll, then STAB."""
    power, move_type = MOVES[foe["move"]]
    spatk = foe["spatk"] // 2 if target["ability"] == THICK_FAT and move_type == ICE else foe["spatk"]
    value = spatk * power * (2 * foe["level"] // 5 + 2) // target["spdef"] // 50 + 2
    return value * 15 // 10 if move_type in foe["types"] else value


def expected(scenario, kind):
    """The log's lines for one build, and a summary. kind: "stock" or "fixed"."""
    fixture = CASES[scenario]
    at, slot = fixture["at"], leveler_slot(fixture)
    chansey, attacker = trainer_mons(fixture["foes"])
    party = []
    for m in fixture["party"]:
        values = all_stats(m["species"], m["ivs"], m["level"], m["personality"] % 25)
        party.append({"species": m["species"], "personality": m["personality"], "level": m["level"],
                      "exp": EXP_AT[m["species"]](m["level"]), "hp": values["maxHP"], **values})

    def entering(index):
        record = party[index]
        _, ability, types = SPECIES[record["species"]]
        return {"index": index, "ability": ability, "types": types,
                **{n: record[n] for n in ("species", "personality", "level", "hp", "maxHP", *STATS)}}

    # The party is in battler order: 0, then 2, then the reserve.
    battlers = {0: entering(0), 2: entering(1)}
    lines, menus, hits, abilities = ["started|1"], 0, [], []

    def record(*fields):
        lines.append("|".join(map(str, fields)))

    def snapshot(tag):
        for index, mon in enumerate(party):
            record("party", tag, index, *(mon[n] for n in ("level", "exp", "hp", "maxHP", *STATS)))
        for battler, mon in battlers.items():
            record("battler", tag, battler, *(mon[n] for n in ("index", "level", "hp", "maxHP", *STATS)), *[6] * 8)
        for index, mon in enumerate(party):
            record("ident", tag, index, mon["species"], mon["personality"])
        for battler, mon in (*battlers.items(), (3, attacker)):
            record("form", tag, battler, mon["species"], mon["ability"], *mon["types"], mon["personality"])

    def menu():
        nonlocal menus
        menus += 1
        snapshot(f"menu{menus}")
        now = (battlers[at]["ability"], attacker["ability"])
        if abilities[-1:] != [now]:
            abilities.append(now)

    def knockout():
        share = CHANSEY_YIELD * CHANSEY_LEVEL // 7 // len(party) * 150 // 100
        for mon in party[:slot]:
            mon["exp"] += share
        mon = party[slot]
        species, ivs, nature = mon["species"], fixture["party"][slot]["ivs"], mon["personality"] % 25
        total, left, number = mon["exp"] + share, share, 1
        record("award", at, slot, left, number)
        snapshot(f"award{number}")
        while total >= EXP_AT[species](mon["level"] + 1):
            record("levelup", at, slot)
            left = total - EXP_AT[species](mon["level"] + 1)
            mon["level"] += 1
            mon["exp"] = EXP_AT[species](mon["level"])
            values = all_stats(species, ivs, mon["level"], nature)
            mon["hp"] += values["maxHP"] - mon["maxHP"]
            mon.update(values)
            copied = ["level", "hp", "maxHP", *STATS]
            if kind == "stock" and at == 2:
                copied.remove("spdef")  # retail copies Speed twice instead
            battlers[at].update({n: mon[n] for n in copied})
            snapshot(f"lvl{mon['level']}")
            number += 1
            record("award", at, slot, left, number)
            snapshot(f"award{number}")
        mon["exp"] = total
        for other in party[slot + 1:]:
            other["exp"] += share

    menu()
    for turn in fixture["turns"]:
        choice = turn[at]
        if choice == "switch":
            old = battlers[at]["index"]
            record("picked", at, slot)
            battlers[at] = entering(slot)
            record("switch", at, old, slot, battlers[at]["species"], battlers[at]["spdef"], battlers[at]["level"])
            snapshot("switched")
        # The foe attacks before the leveler's Transform or Skill Swap.
        mon = battlers[at]
        taken = damage(attacker, mon)
        assert taken < mon["hp"], (scenario, kind, "the leveler would faint")
        hits.append((mon["spdef"], mon["ability"], taken))
        record("hit", 3, at, attacker["move"], attacker["level"], attacker["spatk"], mon["spdef"], 6, taken)
        mon["hp"] -= taken
        party[mon["index"]]["hp"] -= taken
        if choice in (USE_TRANSFORM, USE_SKILL_SWAP) and fixture["party"][mon["index"]]["moves"][choice[0]] in (
                TRANSFORM, SKILL_SWAP):
            assert attacker["speed"] > mon["speed"], (scenario, "the foe must move first")
            if fixture["party"][mon["index"]]["moves"][choice[0]] == TRANSFORM:
                mon.update(species=chansey["species"], ability=chansey["ability"], types=chansey["types"],
                           **{n: chansey[n] for n in STATS})
                record("transform", at, 1, mon["index"], mon["species"], mon["spdef"], chansey["spdef"])
                snapshot("transformed")
            else:
                mon["ability"], attacker["ability"] = attacker["ability"], mon["ability"]
        if turn[2 - at] == KNOCKOUT:
            knockout()
        menu()
    record("done", 1)

    mon, battle = party[slot], battlers[at]
    start = fixture["party"][slot]
    first = all_stats(start["species"], start["ivs"], start["level"], start["personality"] % 25)
    detail = [
        f"    battler {at}, party slot {slot}, personality {mon['personality']}, level {start['level']} "
        f"to {mon['level']}",
        f"    Sp. Def: own {first['spdef']} at the start, party {mon['spdef']} at the end, "
        f"battle {battle['spdef']} at the end",
        f"    Ability at the menus (leveler's battler, foe): {' then '.join(map(str, abilities))}",
        "    hits (Sp. Def read, Ability, damage): " + ", ".join(map(str, hits)),
    ]
    return lines, detail


# Names for the fields of each record, for the messages.
FIELDS = {
    "party": ("level", "exp", "hp", "maxHP", *STATS),
    "battler": ("party slot", "level", "hp", "maxHP", *STATS,
                *(f"{n} stage" for n in ("hp", "atk", "def", "speed", "spatk", "spdef", "acc", "evasion"))),
    "ident": ("species", "personality"),
    "form": ("species", "ability", "type 1", "type 2", "personality"),
    "hit": ("attacker", "target", "move", "level", "Sp. Atk", "Sp. Def read", "stage", "damage"),
    "picked": ("battler", "party slot"),
    "switch": ("battler", "old slot", "new slot", "species", "Sp. Def", "level"),
    "transform": ("battler", "target", "party slot", "species", "copied Sp. Def", "target Sp. Def"),
    "award": ("battler", "party slot", "Exp.", "number"),
    "levelup": ("battler", "party slot"),
}
TAGGED = ("party", "battler", "ident", "form")


def key(line):
    fields = line.split("|")
    return " ".join(fields[:3] if fields[0] in TAGGED else fields[:1])


def judge(kind, scenario, text):
    """Compare a complete, well formed log with the derived one. Only "fixed" is held
    to Definitive's values: the pre-fix build ("prefix") must behave as stock does."""
    wanted, detail = expected(scenario, "fixed" if kind == "fixed" else "stock")
    lines = text.splitlines()
    got_keys, wanted_keys = [key(x) for x in lines], [key(x) for x in wanted]
    if got_keys != wanted_keys:
        at = next((i for i, (a, b) in enumerate(zip(got_keys, wanted_keys)) if a != b),
                  min(len(got_keys), len(wanted_keys)))
        got, want = (keys[at] if at < len(keys) else "nothing" for keys in (got_keys, wanted_keys))
        return [f"record order differs: line {at + 1} is {got!r}, wanted {want!r}"], detail
    problems = []
    for number, (got, want) in enumerate(zip(lines, wanted), 1):
        if got == want:
            continue
        name = got.split("|")[0]
        skip = 3 if name in TAGGED else 1
        for field, a, b in zip(FIELDS[name], got.split("|")[skip:], want.split("|")[skip:]):
            if a != b:
                problems.append(f"line {number} {key(got)}: {field} is {a}, wanted {b}")
    if len(problems) > 6:
        problems[6:] = [f"and {len(problems) - 6} more fields"]
    return problems, detail


# ---------------------------------------------------------------------------
# Offline controls
# ---------------------------------------------------------------------------
def rewrite(text, match, field, change):
    """Every line match(fields) accepts, with one field changed."""
    lines = text.splitlines()
    for number, line in enumerate(lines):
        fields = line.split("|")
        if match(fields):
            fields[field] = str(change(int(fields[field])))
            lines[number] = "|".join(fields)
    return "\n".join(lines) + "\n"


def after_level_up(text, slot, at):
    """Tags from the last level up box on, and a test for the leveler's records there."""
    order = list(dict.fromkeys(x.split("|")[1] for x in text.splitlines() if x.startswith("party|")))
    first = [t for t in order if t.startswith("lvl")][-1]
    tags = order[order.index(first):]
    return lambda f: f[0] in ("party", "battler") and f[1] in tags and int(f[2]) == (slot if f[0] == "party" else at)


def move_line(text, prefix, before):
    lines = text.splitlines(True)
    moved = next(x for x in lines if x.startswith(prefix))
    lines.remove(moved)
    lines.insert(next(i for i, x in enumerate(lines) if x.startswith(before)), moved)
    return "".join(lines)


def coordinated(scenario, text):
    """(name, the edit applied to one log). Each is made to both builds' logs alike."""
    fixture = CASES[scenario]
    at, slot = fixture["at"], leveler_slot(fixture)
    out = [
        # The partner's Attack, higher in every record.
        ("partner-attack", rewrite(rewrite(text, lambda f: f[0] == "party" and int(f[2]) == 1 - at // 2,
                                           7, lambda v: v + 1),
                                   lambda f: f[0] == "battler" and int(f[2]) == 2 - at, 7, lambda v: v + 1)),
        ("identity", rewrite(text, lambda f: f[0] == "ident" and int(f[2]) == slot, 4, lambda v: v + 50)),
    ]
    if "\nlevelup|" in text:
        match = after_level_up(text, slot, at)
        out += [
            ("attack-after-level", rewrite(text, match, 7, lambda v: v + 1)),
            ("spdef-after-level", rewrite(text, lambda f: match(f) and f[0] == "party", 11, lambda v: v + 1)),
            ("levelup-first", move_line(text, "levelup|", "award|")),
        ]
    if "\ntransform|" in text:
        out.append(("copied-spdef", rewrite(rewrite(text, lambda f: f[0] == "transform", 5, lambda v: v - 1),
                                            lambda f: f[0] == "transform", 6, lambda v: v - 1)))
    if scenario.startswith("swap"):
        # The level up box forgets the swapped Ability.
        out.append(("ability-reverts", rewrite(text, lambda f: f[0] == "form" and f[1].startswith("lvl")
                                               and int(f[2]) == at, 4, lambda v: INSOMNIA)))
        out.append(("spdef-moves-with-swap", rewrite(text, lambda f: f[0] == "battler" and f[1] == "menu2"
                                                     and int(f[2]) == at, 11, lambda v: v + 1)))
    return out


def replay(work):
    import run  # the verdict the live run uses

    failures, passed, caught, total = [], 0, 0, 0
    for scenario in CASES:
        for label in ("stock", "fixed"):
            log = work / f"{label}-{scenario}" / "run.log"
            case_name = f"{run.game_of(log.parent, work.name)} {scenario} {label}"
            text = run.read_log(log)
            problems, _, _ = run.assess(label, scenario, text, None, log)
            passed += not problems
            print(f"replay {case_name} " + ("FAIL: " + "; ".join(problems) if problems else "PASS"))
            if problems:
                failures.append(f"{case_name}: {problems}")
                continue
            controls = coordinated(scenario, text)
            if scenario in CHANGED:
                other = work / f"{'fixed' if label == 'stock' else 'stock'}-{scenario}" / "run.log"
                controls.append(("other-build", run.read_log(other) or ""))
            for name, damaged in controls:
                total += 1
                rejected, _, _ = run.assess(label, scenario, damaged, None, "damaged copy")
                hit = damaged != text and not run.check_log(damaged, run.EDGE_RANGES) and bool(rejected)
                caught += hit
                if not hit:
                    failures.append(f"{case_name} {name}: {rejected}")
                print(f"control {case_name} {name} " + (f"CAUGHT: {rejected[0]}" if hit else f"MISSED: {rejected}"))
    print(f"{work.name}: {passed}/{2 * len(CASES)} edge logs passed, "
          f"{caught}/{total} coordinated and swapped edits rejected")
    if passed == 2 * len(CASES):
        failures += prefix_controls(work)
    else:
        print(f"{work.name}: --prefix controls not run, they need every unchanged log to pass")
    return failures


# The first record that differs when a Definitive log is judged as the pre-fix
# build: (snapshot, Definitive's Sp. Def, the one retail keeps).
FIRST_STALE = {"combo-right": ("lvl11", 19, 152), "lv24-right": ("lvl25", 77, 73), "swap-right": ("lvl18", 56, 53)}


def prefix_controls(work, runner=None):
    """The CHANGED cases through run.py --replay --prefix, on scratch copies.

    No pre-fix ROM was run for these cases. Each "prefix" log is a stand-in: the
    retail log, which must pass, then the Definitive log, which must fail on the
    Sp. Def that retail would have kept.
    """
    runner = runner or Path(__file__).resolve().with_name("run.py")
    failures, intended, total = [], 0, 0
    for source, stands_in in (("stock", "STAND-IN-retail-log"), ("fixed", "STAND-IN-definitive-log")):
        with tempfile.TemporaryDirectory() as scratch:
            copy = Path(scratch) / work.name  # the folder name gives run.py the game
            for scenario in CHANGED:
                for label, origin in (("stock", "stock"), ("prefix", source), ("fixed", "fixed")):
                    (copy / f"{label}-{scenario}").mkdir(parents=True)
                    shutil.copyfile(work / f"{origin}-{scenario}" / "run.log", copy / f"{label}-{scenario}" / "run.log")
            done = subprocess.run([sys.executable, "-B", str(runner), "--replay", "--workdir", str(copy),
                                   "--prefix", stands_in, "--scenarios", *CHANGED], capture_output=True, text=True)
        verdicts = {(m[2], m[3]): (m[1], m[4]) for m in re.finditer(
            r"^(FireRed|LeafGreen) (\S+) +(stock|prefix|fixed) +(PASS$|FAIL: .*$)", done.stdout, re.M)}
        wanted_exit = 0 if source == "stock" else 1
        if done.returncode != wanted_exit:
            failures.append(f"{work.name} {stands_in}: exit {done.returncode}, wanted {wanted_exit}\n"
                            f"{done.stderr[-2000:]}")
        for scenario, (tag, own, kept) in ((s, FIRST_STALE[s]) for s in CHANGED):
            for label in ("stock", "prefix", "fixed"):
                game, result = verdicts.get((scenario, label), ("unknown game", "no verdict"))
                if label == "prefix" and source == "fixed":
                    first = result.removeprefix("FAIL: ").split("; ")[0]
                    good = result.startswith("FAIL: ") and first.endswith(f"battler {tag} 2: spdef is {own}, wanted {kept}")
                else:
                    good = result == "PASS"
                if label == "prefix":
                    total += 1
                    intended += good
                    print(f"prefix-control {game} {scenario} {stands_in} (no pre-fix ROM) "
                          f"{'AS INTENDED' if good else 'WRONG'}: {result}")
                if not good:
                    failures.append(f"{work.name} {stands_in} {scenario} {label}: {result}")
    print(f"{work.name}: {intended}/{total} --prefix verdicts on stand-in logs as intended "
          f"(retail log passes, Definitive log fails on Sp. Def)")
    return failures


def main():
    if len(sys.argv) < 2:
        sys.exit(__doc__)
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    failures = []
    for folder in sys.argv[1:]:
        failures += replay(Path(folder))
    sys.exit(1 if failures else 0)


if __name__ == "__main__":
    main()
