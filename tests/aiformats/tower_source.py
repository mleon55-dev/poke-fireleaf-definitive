"""What the game's source says a Trainer Tower battle should look like.

Reads src/trainer_tower_sets.c (floors and their Pokemon), src/trainer_tower.c
(which of them each floor uses) and the constants headers. Nothing is taken from
a run.
"""
import functools
import itertools
import json
import re
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
SINGLE, DOUBLE, KNOCKOUT, MIXED = 0, 1, 2, 3
FORMAT_NAMES = {SINGLE: "single", DOUBLE: "double", KNOCKOUT: "knockout"}
EVS = ("hpEV", "attackEV", "defenseEV", "speedEV", "spAttackEV", "spDefenseEV")
IVS = ("hpIV", "attackIV", "defenseIV", "speedIV", "spAttackIV", "spDefenseIV")


@functools.lru_cache(maxsize=None)
def text(relative):
    return (REPO / relative).read_text(encoding="utf-8")


def defines(relative, prefix):
    """{name: number} for the plain numeric #defines and enum-free aliases of a header."""
    return {name: int(value, 0) for name, value in
            re.findall(rf"^#define\s+({prefix}\w+)\s+\(?(0x[0-9A-Fa-f]+|\d+)\)?\s*(?://.*)?$", text(relative), re.M)}


@functools.lru_cache(maxsize=None)
def constants():
    found = {}
    for relative, prefix in (("include/constants/species.h", "SPECIES_"), ("include/constants/moves.h", "MOVE_"),
                             ("include/constants/items.h", "ITEM_")):
        found.update(defines(relative, prefix))
    # Facility classes may be an enum or #defines.
    source = text("include/constants/trainers.h")
    found.update(defines("include/constants/trainers.h", "FACILITY_CLASS_"))
    return found, source


def table(source, name):
    """A [floor][n] table of small numbers from trainer_tower.c."""
    body = re.search(rf"{name}\[[^=]*=\s*\{{(.*?)\n\}};", source, re.S).group(1)
    return [[int(v) for v in row.split(",")] for row in re.findall(r"\{([\d,\s]+)\}", body)]


@functools.lru_cache(maxsize=None)
def charmap():
    found = {}
    for char, code in re.findall(r"^'(\\?.)'\s*=\s*([0-9A-F]{2})\s*$", text("charmap.txt"), re.M):
        found.setdefault(char.lstrip("\\"), int(code, 16))
    return found


def number(value, numbers):
    value = value.strip()
    return numbers[value] if value in numbers else int(value, 0)


@functools.lru_cache(maxsize=None)
def floors():
    """{floor struct name: dict(format, trainers=[dict(name, facility, mons)])}"""
    numbers, _ = constants()
    source = text("src/trainer_tower_sets.c")
    found = {}
    for struct, body in re.findall(r"struct TrainerTowerFloor (sTrainerTowerFloor_\w+) = \{(.*?)\n\};", source, re.S):
        kind = re.search(r"\.challengeType = CHALLENGE_TYPE_(\w+)", body).group(1)
        trainers = []
        for part in re.split(r"(?=\.name = _\()", body)[1:]:
            mons = []
            for mon in re.split(r"(?=\.species = )", part)[1:]:
                def field(name, mon=mon):
                    return re.search(rf"\.{name} = ([^,\n]+),", mon).group(1)
                mons.append(dict(
                    species=number(field("species"), numbers), item=number(field("heldItem"), numbers),
                    moves=[number(m, numbers) for m in re.search(r"\.moves = \{([^}]*)\}", mon).group(1).split(",")],
                    evs=[int(field(k)) for k in EVS], ivs=[int(field(k)) for k in IVS],
                    ability=int(field("abilityNum")), personality=int(field("personality"), 0)))
            trainers.append(dict(name=re.search(r'\.name = _\("([^"]*)"\)', part).group(1),
                                 facility=re.search(r"\.facilityClass = (\w+)", part).group(1), mons=mons))
        found[struct] = dict(format={"SINGLE": SINGLE, "DOUBLE": DOUBLE, "KNOCKOUT": KNOCKOUT}[kind],
                             trainers=trainers)
    return found


@functools.lru_cache(maxsize=None)
def challenge_floors():
    """[challenge][floor index] -> floor struct name."""
    source = text("src/trainer_tower_sets.c")
    body = re.search(r"gTrainerTowerFloors\[[^=]*=\s*\{(.*?)\n\};", source, re.S).group(1)
    found = {}
    for challenge, entries in re.findall(r"\[CHALLENGE_TYPE_(\w+)\] = \{(.*?)\}", body, re.S):
        found[{"SINGLE": SINGLE, "DOUBLE": DOUBLE, "KNOCKOUT": KNOCKOUT, "MIXED": MIXED}[challenge]] = \
            re.findall(r"&(sTrainerTowerFloor_\w+)", entries)
    return found


@functools.lru_cache(maxsize=None)
def layout_id(floor, form):
    """The layout number of floor (1..8) in this format."""
    suffix = {SINGLE: "", DOUBLE: "_DOUBLES", KNOCKOUT: "_KNOCKOUT"}[form]
    layouts = json.loads(text("data/layouts/layouts.json"))["layouts"]
    wanted = f"LAYOUT_TRAINER_TOWER_{floor}F{suffix}"
    # tools/mapjson numbers layouts from 1 by position.
    return next(i for i, entry in enumerate(layouts, 1) if entry.get("id") == wanted)


@functools.lru_cache(maxsize=None)
def facility_number(name):
    """The number of a FACILITY_CLASS_ constant."""
    source = text("include/constants/trainers.h")
    plain = re.search(rf"^#define\s+{name}\s+(0x[0-9A-Fa-f]+|\d+)", source, re.M)
    if plain:
        return int(plain.group(1), 0)
    raise KeyError(name)


@functools.lru_cache(maxsize=None)
def battle(challenge, floor, index):
    """What battle `index` (1-based) on `floor` (1-based) of a challenge holds."""
    data = floors()[challenge_floors()[challenge][floor - 1]]
    source = text("src/trainer_tower.c")
    form, trainers = data["format"], data["trainers"]
    if form == SINGLE:
        trainer = trainers[0]
        team = [trainer["mons"][i] for i in table(source, "sSingleBattleChallengeMonIdxs")[floor - 1]]
    elif form == DOUBLE:
        trainer = trainers[0]
        a, b = table(source, "sDoubleBattleChallengeMonIdxs")[floor - 1]
        team = [trainers[0]["mons"][a], trainers[1]["mons"][b]]
    else:
        trainer = trainers[index - 1]
        team = [trainer["mons"][table(source, "sKnockoutChallengeMonIdxs")[floor - 1][index - 1]]]
    codes = charmap()
    return dict(format=form, name=trainer["name"], name_bytes=[codes[c] for c in trainer["name"]],
                facility=facility_number(trainer["facility"]), team=team)


def battles_on(challenge, floor):
    return 3 if floors()[challenge_floors()[challenge][floor - 1]]["format"] == KNOCKOUT else 1


# --- the party as it sits in memory --------------------------------------------
ORDERS = list(itertools.permutations(range(4)))  # personality % 24 -> order of growth, attacks, EVs, misc


def decrypt(mon):
    """The fields of one 100-byte struct Pokemon, or None for an empty slot."""
    word = lambda at: int.from_bytes(mon[at:at + 4], "little")
    personality, ot = word(0), word(4)
    key = personality ^ ot
    secure = b"".join((word(32 + 4 * i) ^ key).to_bytes(4, "little") for i in range(12))
    order = ORDERS[personality % 24]
    growth, attacks, evs, misc = (secure[12 * order.index(i):12 * order.index(i) + 12] for i in range(4))
    half = lambda data, at: int.from_bytes(data[at:at + 2], "little")
    if not half(growth, 0):
        return None
    checksum = sum(half(secure, i) for i in range(0, 48, 2)) & 0xFFFF
    ivs = int.from_bytes(misc[4:8], "little")
    return dict(species=half(growth, 0), item=half(growth, 2), moves=[half(attacks, 2 * i) for i in range(4)],
                evs=list(evs[:6]), ivs=[(ivs >> (5 * i)) & 31 for i in range(6)], ability=ivs >> 31,
                personality=personality, level=mon[84], checksum_ok=checksum == half(mon, 28))
