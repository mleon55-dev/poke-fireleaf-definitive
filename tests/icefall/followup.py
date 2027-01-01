#!/usr/bin/env python3
"""Icefall Cave follow-up: the five thin tiles the first suite did not walk, step
events around the ice, saving on B1F and Quest Log playback, on retail 1.1 and
Definitive FireRed and LeafGreen.

Everything is on 1F (map 1.111) unless it says B1F (map 1.112). Coordinates are
local map coordinates. Each route is computed from the map data and walked with
button input; the log judge requires the map, position, ice and flags at each
point.

Fixture setup (not ordinary play): a new game, then game functions give the
party, flags, items and Egg and warp to a ladder of the floor; some cases write
party status/HP and step counters, and the forced roamer case writes the
roamer's location. Wild encounter rolls are chosen by debugger breakpoints.

Run with --roms-dir holding the four .gba/.elf/.map sets, or --replay to judge
an archived --workdir and check that edited copies of its logs are rejected.
"""
from followup_common import Phase, main
from followup_geometry import Grid, DIRS

F1, B1 = Grid("FourIsland_IcefallCave_1F"), Grid("FourIsland_IcefallCave_B1F")
ICE = [(8, 3), (10, 5), (15, 5), (8, 9), (9, 9), (16, 9), (8, 10), (9, 10), (8, 14)]
MAP_1F, MAP_B1F = "1.111", "1.112"
# Thin tile -> the floor tile it is stepped onto from.
NEIGHBOUR = {(10, 5): (9, 5), (16, 9): (16, 8), (8, 10): (8, 11), (9, 10): (9, 11), (8, 14): (8, 15)}
FLAG_POKEDEX_GET, FLAG_GAME_CLEAR, VAR_POISON_STEP_COUNTER = 0x829, 0x82C, 0x4022
STEP_COUNTER = 0x309A  # gSaveBlock1Ptr->daycare.stepCounter
STATUS_1, HP_1 = 100 + 80, 100 + 86  # second party Pokemon
STATUS_0, HP_0 = 80, 86


def letters(cracked):
    return "".join("C" if tile in cracked else "T" for tile in ICE)


def bits(cracked):
    return "".join("1" if tile in cracked else "0" for tile in ICE)


def xy(tile):
    return f"{tile[0]},{tile[1]}"


def on1f(tile, cracked, **more):
    return {"map": MAP_1F, "pos": xy(tile), "ice": letters(cracked), "flags": bits(cracked), "temp1": "0",
            "locked": "0", "field": "1", **more}


def onb1(tile, **more):
    return {"map": MAP_B1F, "pos": xy(tile), "ice": "-", "flags": "000000000", "temp1": "0", "locked": "0",
            "field": "1", **more}


def ev(name, expect, *extras):
    return ("ev", name, list(extras), expect)


def towards(start, end):
    return next(k for k, (dx, dy) in DIRS.items() if (start[0] + dx, start[1] + dy) == end)


class Crossing:
    """How to reach one thin tile, fall through it and get back to 1F."""

    def __init__(self, tile):
        self.tile, self.near = tile, NEIGHBOUR[tile]
        self.key, self.back = towards(self.near, tile), towards(tile, self.near)
        routes = [(warp, F1.route(warp, self.near, avoid=set(ICE))) for warp in F1.warps]
        if not any(r is not None for _, r in routes):
            routes = [(warp, F1.route(warp, self.near, avoid={tile})) for warp in F1.warps]
        self.warp, self.route = min(((w, r) for w, r in routes if r is not None), key=lambda item: len(item[1]))
        self.on_way = [(x, y) for _, x, y in self.route if (x, y) in ICE]
        assert len(self.on_way) == len(set(self.on_way)), f"{tile}: route crosses a tile twice"
        ladders = [(w, B1.route(tile, w)) for w in B1.warps]
        self.ladder, self.below = min(((w, r) for w, r in ladders if r is not None), key=lambda item: len(item[1]))
        self.off_key, self.off = next(
            (k, (self.ladder[0] + dx, self.ladder[1] + dy)) for k, (dx, dy) in DIRS.items()
            if F1.open((self.ladder[0] + dx, self.ladder[1] + dy))
            and (self.ladder[0] + dx, self.ladder[1] + dy) not in ICE + F1.warps)
        self.all = set(self.on_way) | {tile}

    def arrive(self):
        return [("warp", 1, 111, *self.warp), ev("start", on1f(self.warp, [])),
                ("path", self.route), ev("approach", on1f(self.near, self.on_way))]

    def step_on(self):
        return ("path", [(self.key, *self.tile)])

    def step_off(self):
        return ("path", [(self.back, *self.near)])

    def fall(self):
        return [("walkinto", self.key, *self.tile), ("awaitmap", MAP_B1F)]

    def climb(self, done=0):
        """Back up to 1F by the nearest B1F ladder, then one step away from it."""
        rest, last = self.below[done:-1], self.below[-1]
        return ([("path", rest), ("walkinto", *last), ("awaitmap", MAP_1F),
                 ev("climbed", on1f(self.ladder, [])), ("path", [(self.off_key, *self.off)]),
                 ev("moved", on1f(self.off, []))])


SETUP = [("newgame",), ("call", "FlagSet", 0x828), ("call", "FlagSet", 0x82F), ("call", "ZeroPlayerPartyMons"),
         ("call", "ScriptGiveMon", 150, 100), ("call", "ScriptSetMonMoveSlot", 0, 94, 0)]
EGG = [("call", "ScriptGiveEgg", 16), ("setmondata", 1, 32, 0)]  # a Pidgey Egg with no cycles left
RATTATA = [("call", "ScriptGiveMon", 19, 30)]


def one(ops):
    return {"phases": [Phase("first", ops)], "roles": ["retail", "definitive"]}


def walk_tile(tile):
    """Crack, leave, come back, fall, walk out of B1F."""
    c = Crossing(tile)
    return one(SETUP + c.arrive() + [
        c.step_on(), ev("cracked", on1f(tile, c.all)),
        c.step_off(), ev("left", on1f(c.near, c.all)),
        *c.fall(), ev("fallen", onb1(tile)),
        *c.climb()])


E = Crossing((8, 14))  # the event cases use this tile


def fall_and_climb(c=E):
    return [c.step_off(), ev("left", on1f(c.near, c.all)), *c.fall(), ev("fallen", onb1(c.tile)), *c.climb()]


def hatch_crack():
    """An Egg that is due hatches on the step that cracks the ice."""
    return one(SETUP + EGG + E.arrive() + [
        ("poke", "sb1", STEP_COUNTER, 1, 254), ev("ready", on1f(E.near, [], counter="254", species="412", party="2"),
                                                 "species"),
        ("hook", "hatch", 1), ("walkinto", E.key, *E.tile), ("drive",), ("hit", "hatch"),
        ev("hatched", on1f(E.tile, E.all, species="16", party="2"), "species"),
        *fall_and_climb()])


def hatch_break():
    """An Egg that is due on the breaking step waits for the first step on B1F."""
    first = E.below[0]
    return one(SETUP + EGG + E.arrive() + [
        E.step_on(), E.step_off(), ("poke", "sb1", STEP_COUNTER, 1, 254),
        ev("ready", on1f(E.near, E.all, counter="254", species="412"), "species"),
        ("hook", "hatch", 1), *E.fall(), ev("fallen", onb1(E.tile, counter="254", species="412"), "species"),
        ("walkinto", *first), ("drive",), ("hit", "hatch"),
        ev("hatched", onb1((first[1], first[2]), species="16"), "species"),
        *E.climb(done=1)])


def poisoned(slot_status, slot_hp, hp):
    return [("poke", "gPlayerParty", slot_status, 4, 8), ("poke", "gPlayerParty", slot_hp, 2, hp)]


def due():
    return [("call", "VarSet", VAR_POISON_STEP_COUNTER, 4), ("hook", "poison", 1)]


def poison_tick():
    return one(SETUP + RATTATA + E.arrive() + poisoned(STATUS_1, HP_1, 20) + [
        ev("ready", on1f(E.near, [], hp1="20")), *due(), E.step_on(), ("hit", "poison"),
        ev("ticked", on1f(E.tile, E.all, hp1="19", party="2")),
        *fall_and_climb()])


def poison_faint():
    return one(SETUP + RATTATA + E.arrive() + poisoned(STATUS_1, HP_1, 1) + [
        ev("ready", on1f(E.near, [], hp1="1")), *due(), ("walkinto", E.key, *E.tile), ("drive",),
        ("hit", "poison"), ev("fainted", on1f(E.tile, E.all, hp1="0", party="2")),
        *fall_and_climb()])


def poison_break():
    """Poison due on the breaking step waits for the first step on B1F."""
    first = E.below[0]
    return one(SETUP + RATTATA + E.arrive() + poisoned(STATUS_1, HP_1, 20) + [
        E.step_on(), E.step_off(), ev("ready", on1f(E.near, E.all, hp1="20")), *due(),
        *E.fall(), ev("fallen", onb1(E.tile, hp1="20")),
        ("path", [first]), ("hit", "poison"), ev("ticked", onb1((first[1], first[2]), hp1="19")),
        *E.climb(done=1)])


def poison_whiteout():
    """The only Pokemon faints on the ice step; the game moves the player out."""
    return one(SETUP + E.arrive() + poisoned(STATUS_0, HP_0, 1) + [
        *due(), ("walkinto", E.key, *E.tile), ("drive",), ("hit", "poison"),
        ev("whiteout", {"map": "4.0", "flags": "000000000", "temp1": "0", "locked": "0", "field": "1"}),
        ("push", "house", "D", {"map": "4.0", "locked": "0"})])


def encounter_on_ice(extra, hook, how, outcome, name, expect, *extras):
    return SETUP + extra + E.arrive() + [
        ("hook", hook, 1), ("walkinto", E.key, *E.tile, 1), ("hit", hook), ("battle", how, outcome),
        ev(name, expect, *extras), *fall_and_climb()]


def capture():
    return one(encounter_on_ice(
        [("call", "FlagSet", FLAG_POKEDEX_GET), ("call", "AddBagItem", 1, 1)], "battle", "ball", "7",
        "captured", on1f(E.tile, E.all, party="2")))


def roamer_forced():
    """Forced: no roamer location table holds Icefall Cave, so it is written."""
    ops = encounter_on_ice([], "roamer", "run", "4", "returned",
                           on1f(E.tile, E.all, roamer_group="3"), "roamer")
    at = next(i for i, op in enumerate(ops) if op[:2] == ("hook", "roamer"))
    ops[at:at] = [("call", "InitRoamer"),
                  ev("legal_location", {"map": MAP_1F, "roamer_group": "3"}, "roamer"),
                  ("poke", "sRoamerLocation", 0, 1, 1), ("poke", "sRoamerLocation", 1, 1, 111),
                  ev("forced_location", {"roamer_group": "1", "roamer_map": "111"}, "roamer")]
    return one(ops)


def save_on_b1f(tile):
    c = Crossing(tile)
    first = SETUP + c.arrive() + [c.step_on(), c.step_off(), *c.fall(), ev("fallen", onb1(tile)),
                                  ("save", {"map": MAP_B1F, "pos": xy(tile)})]
    then = [("continue", "skip"), ("hit", "ql_check", {"scenes": "0,0,0,0"}), ("hit", "continue_direct"),
            ev("continued", onb1(tile)), *c.climb()]
    return {"phases": [Phase("first", first), Phase("continue", then, save="{rom}-{case}/first")],
            "roles": ["retail", "definitive"]}


def recap(c=E):
    """A recorded scene: a wild battle won after the League records the walk after it."""
    return (SETUP + [("call", "FlagSet", FLAG_GAME_CLEAR), ("warp", 1, 111, *c.warp), ("path", c.route[:-1]),
                     ("hook", "battle", 1), ("walkinto", *c.route[-1], 1), ("hit", "battle"),
                     ("battle", "win", "1"), ev("after_battle", on1f(c.near, c.on_way))])


def watch(start_map):
    return [("continue", "watch"), ("hit", "ql_check", {"scenes": "!0,0,0,0"}), ("hit", "ql_begin"),
            ("hit", "ql_field"), ("playback", {"played": "1", "maps": "~" + start_map})]


def ql_fall():
    step = E.below[0]
    stop = (step[1], step[2])
    first = recap() + [E.step_on(), E.step_off(), *E.fall(), ev("fallen", onb1(E.tile)), ("path", [step]),
                       ("save", {"map": MAP_B1F, "pos": xy(stop)})]
    then = watch(MAP_1F) + [ev("continued", onb1(stop)), *E.climb(done=1)]
    return {"phases": [Phase("first", first), Phase("continue", then, save="{rom}-{case}/first")],
            "roles": ["retail", "definitive"]}


def ql_ice():
    """Saved on 1F beside cracked ice; after the recap the ice must still be cracked."""
    first = recap() + [E.step_on(), E.step_off(), ev("before_save", on1f(E.near, E.all)),
                       ("save", {"map": MAP_1F, "pos": xy(E.near)})]
    then = watch(MAP_1F) + [ev("continued", on1f(E.near, E.all)), *E.fall(), ev("fallen", onb1(E.tile)), *E.climb()]
    return {"phases": [Phase("first", first), Phase("continue", then, save="{rom}-{case}/first")],
            "roles": ["retail", "definitive"]}


CASES = {
    **{f"tile-{x}x{y}": walk_tile((x, y)) for x, y in [(10, 5), (16, 9), (8, 10), (9, 10), (8, 14)]},
    "hatch-crack": hatch_crack(), "hatch-break": hatch_break(), "poison-tick": poison_tick(),
    "poison-faint": poison_faint(), "poison-break": poison_break(), "poison-whiteout": poison_whiteout(),
    "capture": capture(), "roamer-forced": roamer_forced(),
    "save-b1f-floor": save_on_b1f((8, 14)), "save-b1f-ice": save_on_b1f((16, 9)),
    "quest-log-fall": ql_fall(), "quest-log-ice": ql_ice(),
}

if __name__ == "__main__":
    main(__doc__, "ice", CASES)
