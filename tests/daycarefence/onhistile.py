#!/usr/bin/env python3
"""Save on (16, 14) with a Day Care Egg waiting, then Continue, on retail 1.1
and Definitive FireRed and LeafGreen.

(16, 14) is the tile the Day Care Man steps to. Here the Egg starts waiting
while the player is already on Four Island, so he still stands on (16, 13): the
player walks to (16, 14), saves from the Start menu, and Continue must leave him
where he was. The player then steps away and goes in and out of the Day Care;
that map load moves him to (16, 14), which shows the Egg was waiting all along.

The Egg flag, other flags and party are set by game functions, and a game
function brings the player to (12, 15). Walking, saving, Continue and doors use
buttons. Retail of each version writes the saves; retail (control) and
Definitive continue them unchanged, with and without a Quest Log recap.

Run with --roms-dir holding the four .gba/.elf/.map sets, or --replay to judge
an archived --workdir and check that edited copies of its logs are rejected.
"""
from followup import (CAVE, RECORD_SCENE, SCENES, SETUP, Phase, continued, ev,  # noqa: E402
                      main, no_recap, state, ROWS)

DAY_CARE = "35.0"
IN_FRONT, UNMOVED, MOVED = "16,14", "16,13", "16,14"

BASE = SETUP[:-1]  # the last entry sets the Egg flag, which here waits until after the load
TO_HIS_TILE = [("warp", 3, 15, 12, 15), ev("arrived", state("12,15", UNMOVED, egg="0")),
               ("call", "FlagSet", 0x266),  # FLAG_PENDING_DAYCARE_EGG
               ("walkto", 16, 14), ev("in_front", state(IN_FRONT, UNMOVED)),
               ("save", {"map": "3.15", "pos": IN_FRONT})]

AFTER = [ev("continued", state(IN_FRONT, UNMOVED)),
         ("push", "walk", "D", state("16,15", UNMOVED)),
         ("walkto", 12, 14), ("through", "U", DAY_CARE), ("through", "D", "3.15"),
         ev("reloaded", state("12,14", MOVED))]

CASES = {
    # Not followup.fixture(), which adds all of SETUP, Egg flag included, by itself.
    "fix-onhis": {"phases": [Phase("first", BASE + TO_HIS_TILE)], "roles": ["retail"]},
    # The same save, but with a recorded scene first.
    "fix-onhis-recap": {"phases": [Phase("first", BASE[:1] + RECORD_SCENE + BASE[1:] + TO_HIS_TILE)],
                        "roles": ["retail"]},
    "onhis-continue": continued("fix-onhis", lambda role: no_recap() + AFTER),
    "onhis-recap-continue": continued("fix-onhis-recap", lambda role: [
        ("hit", "ql_check", {"scenes": SCENES}), ("hit", "ql_begin"), ("hit", "ql_field"), *AFTER]),
}
# A load with a recap must not pass as the load without one.
CASES["onhis-recap-continue"]["cross_controls"] = [
    ("recap load claimed as no-recap", "onhis-recap-continue", "continue", "onhis-continue")]

if __name__ == "__main__":
    main(__doc__, "daycare", CASES, grid=ROWS)
