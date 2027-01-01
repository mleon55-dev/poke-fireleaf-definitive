#!/usr/bin/env python3
"""Four Island Day Care follow-up: continue a trapped-position save that plays no
Quest Log recap, and try Fly and Teleport from the pen, on retail 1.1 and
Definitive FireRed and LeafGreen.

The trapped position is seeded, not reached: a game function loads the map with
the player on (16, 14), the tile the Day Care Man steps to, which no in-game
warp lands on. Flags (including a waiting Egg), badge and party are also set by
game functions. From there all movement, saving, Fly and Teleport use buttons.
Fixtures are written by retail of the same version and continued, unchanged, by
retail (control) and Definitive.

Run with --roms-dir holding the four .gba/.elf/.map sets, or --replay to judge
an archived --workdir and check that edited copies of its logs are rejected.
"""
import importlib.util
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "icefall"))
from followup_common import Phase, ROMS, main  # noqa: E402
from followup_geometry import Grid  # noqa: E402

spec = importlib.util.spec_from_file_location("icefall_followup", Path(__file__).parents[1] / "icefall" / "followup.py")
icefall = importlib.util.module_from_spec(spec)
spec.loader.exec_module(icefall)
CAVE = icefall.E

ISLAND = Grid("FourIsland")
# Block collision only: the script blocks the loaded objects itself, and the man moves.
ROWS = ["".join("#" if ISLAND.collision[y * ISLAND.width + x] else "." for x in range(ISLAND.width))
        for y in range(ISLAND.height)]
FOUR_ISLAND, PALLET = "3.15", "3.0"
HOME, ASIDE = "16,14", "15,14"  # the man stepped forward; the man moved aside by the fix
NO_SCENES, SCENES = "0,0,0,0", "!0,0,0,0"


def state(pos, man, **more):
    return {"map": FOUR_ISLAND, "pos": pos, "man": man, "egg": "1", "locked": "0", "field": "1", **more}


def ev(name, expect, *extras):
    return ("ev", name, list(extras), expect)


SETUP = [("newgame",), ("call", "FlagSet", 0x828), ("call", "FlagSet", 0x822), ("call", "FlagSet", 0x89E),
         ("call", "FlagSet", 0x846), ("call", "VarSet", 0x4086, 1), ("call", "ZeroPlayerPartyMons"),
         ("call", "ScriptGiveMon", 18, 40), ("call", "ScriptSetMonMoveSlot", 0, 19, 0),  # Pidgeot with Fly
         ("call", "ScriptGiveMon", 63, 10),  # Abra, which knows Teleport
         ("call", "FlagSet", 0x266)]  # FLAG_PENDING_DAYCARE_EGG
INTO_PEN = [("warp", 3, 15, 16, 14), ev("seeded", state("16,14", HOME)),
            ("path", [("U", 16, 13), ("U", 16, 12)]), ev("penned", state("16,12", HOME)),
            ("save", {"map": FOUR_ISLAND, "pos": "16,12"})]


# A wild battle won after the League is a Quest Log event; SETUP then replaces
# the party. It is walked in Icefall Cave on the route the first suite uses.
RECORD_SCENE = [("call", "FlagSet", 0x82C), ("call", "ZeroPlayerPartyMons"), ("call", "ScriptGiveMon", 150, 100),
                ("call", "ScriptSetMonMoveSlot", 0, 94, 0), ("warp", 1, 111, *CAVE.warp),
                ("path", CAVE.route[:-1]), ("hook", "battle", 1), ("walkinto", *CAVE.route[-1], 1),
                ("hit", "battle"), ("battle", "win", "1")]


def fixture(ops):
    return {"phases": [Phase("first", SETUP + ops)], "roles": ["retail"]}


def outside(tile, name):
    return [("warp", 3, 15, 12, 15), ("walkto", *tile),
            ev(name, state(f"{tile[0]},{tile[1]}", HOME)), ("save", {"pos": f"{tile[0]},{tile[1]}"})]


def continued(fixture_case, ops_by_role, roles=("retail", "definitive")):
    """One Continue of a fixture save; ops_by_role(role) gives what follows it."""
    def phases(rom):
        return [Phase("continue", [("continue", "skip"), *ops_by_role(ROMS[rom][0])],
                      save="{retail}-" + fixture_case + "/first")]
    return {"phases": phases, "roles": list(roles)}


def no_recap():
    return [("hit", "ql_check", {"scenes": NO_SCENES}), ("hit", "continue_direct")]


def pen_ops(role):
    """From a continued trapped position: retail has no way out, Definitive does."""
    if role == "retail":
        return [ev("continued", state("16,12", HOME)), ("explore", "0"), ev("still", state("16,12", HOME))]
    return [ev("continued", state("16,12", ASIDE)), ("explore", "1"), ("walkto", 12, 15),
            ev("outside", state("12,15", ASIDE))]


def field_move(move, role):
    man = HOME if role == "retail" else ASIDE
    slot, arrival, key, step = {
        "fly": (0, state("18,21", HOME), "D", "18,22"),
        "teleport": (1, state("6,8", "-", map=PALLET), "D", "6,9"),
    }[move]
    return no_recap() + [
        ev("before", state("16,12", man, party="2"), "heal"), ("hook", move, 1), ("fieldmove", slot, move),
        ("hit", move), ev("arrived", arrival), ("push", "after", key, {"map": arrival["map"], "pos": step})]


def nearby(tile, pushed, key):
    """An ordinary save next to the fence: nobody moves."""
    return lambda role: no_recap() + [ev("continued", state(tile, HOME)),
                                      ("push", "walk", key, state(pushed, HOME))]


CASES = {
    "fix-trapped": fixture(INTO_PEN),
    "fix-front": fixture(outside((16, 15), "front")),
    "fix-east": fixture(outside((18, 12), "east")),
    # The same trapped position, but with a recorded scene first.
    "fix-recap": {"phases": [Phase("first", SETUP[:1] + RECORD_SCENE + SETUP[1:] + INTO_PEN)],
                  "roles": ["retail"]},
    "trapped-continue": continued("fix-trapped", lambda role: no_recap() + pen_ops(role)),
    "front-continue": continued("fix-front", nearby("16,15", "15,15", "L")),
    "east-continue": continued("fix-east", nearby("18,12", "19,12", "R")),
    "recap-continue": continued("fix-recap", lambda role: [
        ("hit", "ql_check", {"scenes": SCENES}), ("hit", "ql_begin"), ("hit", "ql_field"), *pen_ops(role)]),
    "fly": continued("fix-trapped", lambda role: field_move("fly", role)),
    "teleport": continued("fix-trapped", lambda role: field_move("teleport", role)),
}
# A load with a recap must not pass as the load without one.
CASES["recap-continue"]["cross_controls"] = [
    ("recap load claimed as no-recap", "recap-continue", "continue", "trapped-continue")]

if __name__ == "__main__":
    main(__doc__, "daycare", CASES, grid=ROWS)
