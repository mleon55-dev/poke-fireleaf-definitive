#!/usr/bin/env python3
"""Postgame MysticTicket and AuroraTicket test: EarthBrown with the
MysticTicket on and off, with stock FireRed 1.1 as the control and as the
source of existing postgame saves.

Three builds are needed:
  stock  make compare_firered_rev1
  on     make fireleafdefinitive
  off    set FIRELEAF_DEFINITIVE_MYSTIC_TICKET to 0 in include/constants/fireleafdefinitive.h,
         make fireleafdefinitive, copy pokefireleafdefinitive_firered.gba and .elf into
         build/eventtickets-test/off/, set it back to 1 and rebuild
--off takes another path, without extension.

"clear" plays the Elite Four, the Champion, the Hall of Fame, the credits and
Continue with button input. "hof" enters the Hall of Fame room directly, which
runs the same script from there on. Parties, warps, script variables and Bag
edits are made by calling the game's own functions.

mGBA reads its autorun script from qt.ini beside the executable, so two test
runs must not share one mGBA folder at the same time. Point --mgba at a private
copy of the portable folder if something else is using it.
"""
import argparse
import json
import os
import re
import shutil
import struct
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
sys.path.insert(0, str(HERE.parent / "roamer"))
from run import autorun_entry, build_stub, tool  # noqa: E402

SYMBOLS = """CB2_Overworld CB2_ContinueSavedGame CB2_EnterFieldFromQuestLog CB2_DoHallOfFameScreen
EnterHallOfFame ScriptMenu_Multichoice gMain gSaveBlock1Ptr gSaveBlock2Ptr gObjectEvents gBattleMons
gPlayerParty gPlayerPartyCount sLockFieldControls gQuestLogState gSaveCounter gSaveFileStatus
sStartMenuCursorPos sStartMenuOrder ZeroPlayerPartyMons ScriptGiveMon SetMonMoveSlot SetMonData GetMonData3
VarSet SetWarpDestination DoWarp AddBagItem RemoveBagItem sMapCursor GetMapsecUnderCursor""".split()

CONSTANTS = """ITEM_MYSTIC_TICKET ITEM_AURORA_TICKET FLAG_SYS_GAME_CLEAR FLAG_ENABLE_SHIP_NAVEL_ROCK
FLAG_ENABLE_SHIP_BIRTH_ISLAND FLAG_RECEIVED_MYSTIC_TICKET FLAG_RECEIVED_AURORA_TICKET
VAR_MAP_SCENE_VERMILION_CITY VAR_VERMILION_CITY_TICKET_CHECK_TRIGGER
VAR_MAP_SCENE_ONE_ISLAND_POKEMON_CENTER_1F MULTICHOICE_SEVII_NAVEL MULTICHOICE_SEVII_BIRTH
MULTICHOICE_SEVII_NAVEL_BIRTH MULTICHOICE_SEAGALLOP_123 MULTICHOICE_SEAGALLOP_VERMILION ITEM_TOWN_MAP
FLAG_WORLD_MAP_NAVEL_ROCK_EXTERIOR
FLAG_WORLD_MAP_BIRTH_ISLAND_EXTERIOR MAPSEC_NAVEL_ROCK MAPSEC_BIRTH_ISLAND MAPSEC_NONE""".split()

# name in the script: (map folder, tiles to treat as open: doors that open at run time)
MAPS = {
    "PALLET_TOWN": ("PalletTown", []),
    "LORELEI": ("PokemonLeague_LoreleisRoom", [(6, 1), (6, 2)]),
    "BRUNO": ("PokemonLeague_BrunosRoom", [(6, 1), (6, 2)]),
    "AGATHA": ("PokemonLeague_AgathasRoom", [(6, 1), (6, 2)]),
    "LANCE": ("PokemonLeague_LancesRoom", [(6, 5), (6, 6)]),
    "CHAMPION": ("PokemonLeague_ChampionsRoom", []),
    "HALL_OF_FAME": ("PokemonLeague_HallOfFame", []),
    "VERMILION": ("VermilionCity", []),
    "NAVEL_HARBOR": ("NavelRock_Harbor", []),
    "NAVEL_EXTERIOR": ("NavelRock_Exterior", []),
    "BIRTH_HARBOR": ("BirthIsland_Harbor", []),
    "BIRTH_EXTERIOR": ("BirthIsland_Exterior", []),
    "FIVE_ISLAND": ("FiveIsland", []),
    "SEVEN_ISLAND": ("SevenIsland", []),
}


def map_sections():
    """The region map section IDs, which the header lists as an enum."""
    text = (REPO / "include/constants/region_map_sections.h").read_text()
    body = re.sub(r"//.*|/\*.*?\*/", "", text[text.index("enum {") + 6:text.index("};")], flags=re.S)
    values, number = {}, 0
    for entry in filter(None, (part.strip() for part in body.split(","))):
        name, _, given = (part.strip() for part in entry.partition("="))
        number = int(given, 0) if given else number
        values[name] = number
        number += 1
    return values


def constants(args):
    """Numeric values, taken from the project's headers by the preprocessor."""
    headers = ("items flags vars menu").split()
    source = "".join(f'#include "constants/{h}.h"\n' for h in headers)
    source += "".join(f"@@{index} {name}\n" for index, name in enumerate(CONSTANTS) if not name.startswith("MAPSEC_"))
    msys = Path(args.msys) / "usr" / "bin"  # the preprocessor the build uses, and its DLLs
    env = dict(os.environ, PATH=str(msys) + os.pathsep + os.environ["PATH"])
    text = subprocess.run([str(msys / "cpp.exe"), "-P", "-I", "include", "-"], input=source, cwd=REPO, env=env,
                          check=True, capture_output=True, text=True).stdout
    values = {name: number for name, number in map_sections().items() if name in CONSTANTS}
    for line in text.splitlines():
        if line.startswith("@@"):
            index, expression = line[2:].split(" ", 1)
            values[CONSTANTS[int(index)]] = eval(expression, {"__builtins__": {}})
    missing = set(CONSTANTS) - set(values)
    if missing:
        sys.exit(f"constants not found: {sorted(missing)}")
    return values


def map_data():
    """Map ids (group | num << 8), collision rows and each island's warp back to
    its harbor."""
    groups = json.loads((REPO / "data/maps/map_groups.json").read_text())
    ids = {folder: group | number << 8 for group, key in enumerate(groups["group_order"])
           for number, folder in enumerate(groups[key])}
    layouts = {entry.get("id"): entry for entry in
               json.loads((REPO / "data/layouts/layouts.json").read_text())["layouts"]}
    numbers, grids, piers, doors_in = {}, {}, {}, {}
    for name, (folder, doors) in MAPS.items():
        data = json.loads((REPO / "data/maps" / folder / "map.json").read_text())
        layout = layouts[data["layout"]]
        blocks = (REPO / layout["blockdata_filepath"]).read_bytes()
        width = layout["width"]
        # Bits 10-11 are collision; elevation 1 is water, which is not walked on.
        cells = ["#" if (value >> 10) & 3 or value >> 12 == 1 else "."
                 for (value,) in struct.iter_unpack("<H", blocks)]
        for x, y in doors:
            cells[y * width + x] = "."
        numbers[name] = ids[folder]
        grids[ids[folder]] = ["".join(cells[y * width:(y + 1) * width]) for y in range(layout["height"])]
        if data.get("warp_events"):
            doors_in[name] = (data["warp_events"][-1]["x"], data["warp_events"][-1]["y"])
        for warp in data.get("warp_events", []):
            if name.endswith("_EXTERIOR") and warp["dest_map"].endswith("_HARBOR"):
                piers[ids[folder]] = (warp["x"], warp["y"])
    return numbers, grids, piers, doors_in


def symbols(args, rom):
    text = subprocess.run([tool(args, "nm"), f"{rom}.elf"], check=True, capture_output=True, text=True).stdout
    found = {p[2]: int(p[0], 16) for p in (line.split() for line in text.splitlines())
             if len(p) == 3 and p[2] in SYMBOLS}
    missing = set(SYMBOLS) - set(found)
    if missing:
        sys.exit(f"{rom}.elf is missing symbols: {sorted(missing)}")
    return found


def lua(value):
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int):
        return str(value)
    if isinstance(value, str):
        return json.dumps(value)  # these strings are ASCII names and paths
    if isinstance(value, dict):
        return "{" + ",".join(f"[{lua(k)}]={lua(v)}" for k, v in value.items()) + "}"
    return "{" + ",".join(lua(v) for v in value) + "}"


def read_log(path):
    if not path.exists():
        return {}
    return dict(line.split("=", 1) for line in path.read_text(errors="replace").splitlines() if "=" in line)


def run_job(args, work, rom, folder, config, save):
    """One mGBA process. save is the .sav to continue, or None for a new game."""
    shutil.rmtree(folder, ignore_errors=True)
    folder.mkdir(parents=True)
    if save and not save.exists():
        raise RuntimeError(f"no save to continue: {save}")
    path = Path(shutil.copy(f"{rom}.gba", folder / "game.gba"))
    if save:
        shutil.copy(save, path.with_suffix(".sav"))
    log, script = folder / "run.log", work / "autorun.lua"
    config = dict(config, log=str(log), dir=folder.as_posix())
    header = "local CFG = " + lua(config) + "\n"
    script.write_text(header + (HERE / "event_tickets_test.lua").read_text())
    settings = Path(args.mgba).parent / "qt.ini"
    saved = settings.read_bytes() if settings.exists() else None
    try:
        settings.write_text(autorun_entry(script))
        command = [args.mgba]
        for option in ("videoSync=0", "audioSync=0", "mute=1", "fpsTarget=2400"):
            command += ["-C", option]
        process = subprocess.Popen(command + [str(path)])
        try:
            deadline = time.time() + args.timeout
            while time.time() < deadline and process.poll() is None and "done" not in read_log(log):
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
    result = read_log(log)
    if "error" in result or "done" not in result:
        reason = result.get("error") or ("script ran but did not finish" if result else "script never ran")
        raise RuntimeError(f"{reason} (see {log})")
    return result


def state(clear, mystic, aurora, keys, ship=None, recv=None):
    """The line event_tickets_test.lua logs. A ticket flag follows its item
    unless given."""
    ship = ship or (mystic, aurora)
    recv = recv or ship
    return (f"clear:{clear} mystic:{mystic}/{mystic} aurora:{aurora}/{aurora} "
            f"shipM:{ship[0]} shipA:{ship[1]} recvM:{recv[0]} recvA:{recv[1]} keys:{keys}")


NONE, CLEARED = state(0, 0, 0, 0), state(1, 0, 0, 0)
BOTH, AURORA = state(1, 1, 1, 2), state(1, 0, 1, 1)
# A ticket put in the Bag by the stock game, which set no flags.
STOCK_MYSTIC = state(1, 1, 0, 1, ship=(0, 0))
STOCK_AURORA = state(1, 0, 1, 1, ship=(0, 0))
FULL = state(1, 0, 0, 30)
ROUND_TRIPS = {
    "navel": {"navel_arrived": "harbor 8,5", "navel_return_menu": "SEAGALLOP_VERMILION",
              "navel_returned": "Vermilion 23,32"},
    "birth": {"birth_arrived": "harbor 8,5", "birth_return_menu": "SEAGALLOP_VERMILION",
              "birth_returned": "Vermilion 23,32"},
}


def ferry(menu):
    return {"menu_nopass": "none", "menu_tripass": "SEAGALLOP_123", "menu_rainbow": menu,
            "after_menu_nopass": "23,32", "after_menu_tripass": "23,32", "after_menu_rainbow": "23,32"}


def jobs(c):
    """name: (build, phase, save to continue, options, expected log lines)"""
    mystic, aurora = c["ITEM_MYSTIC_TICKET"], c["ITEM_AURORA_TICKET"]
    # 30 other key items fill the pocket. ID 267 is an unused slot, not a key item.
    filler = [item for item in range(259, 289) if item != 267] + [372]  # 372: POWDER_JAR
    trips_both = {"trips": [["navel", 1], ["birth", 2]]}
    trips_birth = {"trips": [["birth", 1]]}
    league = {f"beat_{n}": "1" for n in ("lorelei", "bruno", "agatha", "lance", "champion")}
    cleared = dict(league, new_game=NONE, before_champion=NONE, before_hof=NONE, after_credits_map="PalletTown",
                   ribbons="1/1")
    return {
        # Stock control; also the existing postgame save with neither ticket.
        "stock-clear": ("stock", "clear", None, {}, dict(cleared, after_hof=CLEARED, at_continue=CLEARED,
                                                          playable=CLEARED, saved=CLEARED)),
        # MysticTicket on.
        "on-clear": ("on", "clear", None, {}, dict(cleared, after_hof=BOTH, at_continue=BOTH, playable=BOTH,
                                                    saved=BOTH)),
        "on-clear-reload": ("on", "load", "on-clear", {}, {"at_continue": BOTH, "playable": BOTH, "saved": BOTH}),
        "on-repeat": ("on", "hof", "on-clear", {}, {"start": BOTH, "before_hof": BOTH, "after_hof": BOTH,
                                                     "playable": BOTH, "saved": BOTH}),
        "on-repeat-reload": ("on", "load", "on-repeat", {"bag": True}, {"playable": BOTH, "saved": BOTH}),
        "on-fresh": ("on", "fresh", None, {}, {"new_game": NONE, "saved": NONE}),
        "on-fresh-reload": ("on", "load", "on-fresh", {}, {"playable": NONE, "saved": NONE}),
        "on-existing": ("on", "load", "stock-clear", {"bag": True}, {"at_continue": CLEARED, "playable": BOTH,
                                                                      "ribbons": "1/1", "saved": BOTH}),
        "on-existing-reload": ("on", "load", "on-existing", {}, {"at_continue": BOTH, "playable": BOTH}),
        "prep-mystic": ("stock", "load", "stock-clear", {"add": [mystic]}, {"saved": STOCK_MYSTIC}),
        "on-mystic": ("on", "load", "prep-mystic", {}, {"at_continue": STOCK_MYSTIC, "playable": BOTH,
                                                         "saved": BOTH}),
        "prep-aurora": ("stock", "load", "stock-clear", {"add": [aurora]}, {"saved": STOCK_AURORA}),
        "on-aurora": ("on", "load", "prep-aurora", {}, {"at_continue": STOCK_AURORA, "playable": BOTH,
                                                         "saved": BOTH}),
        "on-ribbons": ("on", "hof", None, {"new": True, "ribbon": True},
                       {"ribbons_before": "1/1", "start": NONE, "before_hof": NONE, "after_hof": BOTH,
                        "playable": BOTH}),
        "prep-full": ("stock", "load", "stock-clear", {"add": filler}, {"saved": FULL}),
        "on-full": ("on", "load", "prep-full", {}, {"playable": FULL, "saved": FULL}),
        "on-full-clear": ("on", "hof", "on-full", {}, {"after_hof": FULL, "playable": FULL, "saved": FULL}),
        "on-full-free1": ("on", "load", "on-full-clear", {"remove": [filler[0]]},
                          {"playable": FULL, "saved": state(1, 0, 0, 29)}),
        "on-full-retry1": ("on", "load", "on-full-free1", {"remove": [filler[1]]},
                           {"at_continue": state(1, 0, 0, 29), "playable": state(1, 0, 1, 30),
                            "saved": state(1, 0, 1, 29)}),
        "on-full-retry2": ("on", "load", "on-full-retry1", {},
                           {"playable": state(1, 1, 1, 30), "saved": state(1, 1, 1, 30)}),
        "on-ferry": ("on", "ferry", "on-clear", trips_both,
                     dict(ferry("SEVII_NAVEL_BIRTH"), final=BOTH, **ROUND_TRIPS["navel"], **ROUND_TRIPS["birth"])),
        "on-navel-save": ("on", "navelSave", "on-clear", {}, {"saved": BOTH, "saved_at": "NavelRock exterior 9,16"}),
        # Each island is named on the Town Map after its own first visit.
        "on-map-birth": ("on", "map", "on-clear",
                         {"visit": ["birth"], "looks": [["BIRTH_EXTERIOR", "birth"], ["SEVEN_ISLAND", "birth"]]},
                         {"visited": "navel:0 birth:1", "name_from_BIRTH_EXTERIOR_at_birth": "BirthIsland",
                          "name_from_SEVEN_ISLAND_at_birth": "BirthIsland"}),
        "on-map-navel": ("on", "map", "on-clear",
                         {"visit": ["navel"], "looks": [["FIVE_ISLAND", "navel"], ["SEVEN_ISLAND", "birth"]]},
                         {"visited": "navel:1 birth:0", "name_from_FIVE_ISLAND_at_navel": "NavelRock",
                          "name_from_SEVEN_ISLAND_at_birth": "none"}),
        # MysticTicket off.
        "off-clear": ("off", "clear", None, {}, dict(cleared, after_hof=AURORA, at_continue=AURORA, playable=AURORA,
                                                      saved=AURORA)),
        "off-ferry": ("off", "ferry", "off-clear", trips_birth,
                      dict(ferry("SEVII_BIRTH"), final=AURORA, **ROUND_TRIPS["birth"])),
        "off-existing": ("off", "load", "stock-clear", {}, {"at_continue": CLEARED, "playable": AURORA,
                                                             "saved": AURORA}),
        "off-older-ferry": ("off", "ferry", "on-clear", trips_birth,
                            dict(ferry("SEVII_BIRTH"), at_continue=BOTH, playable=BOTH, final=BOTH,
                                 **ROUND_TRIPS["birth"])),
        "off-older-reload": ("off", "load", "off-older-ferry", {"bag": True}, {"playable": BOTH}),
        "off-mystic": ("off", "load", "prep-mystic", {},
                       {"playable": state(1, 1, 1, 2, ship=(0, 1)), "saved": state(1, 1, 1, 2, ship=(0, 1))}),
        "off-navel-return": ("off", "navelReturn", "on-navel-save", {},
                             {"continued_at": "NavelRock exterior 9,16", "navel_return_menu": "SEAGALLOP_VERMILION",
                              "navel_returned": "Vermilion 23,32", "menu_rainbow": "SEVII_BIRTH", "playable": BOTH,
                              "final": BOTH}),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mgba", default=r"C:\mGBA-0.11.0\mGBA.exe")
    parser.add_argument("--msys", default=r"C:\msys64")
    parser.add_argument("--stock", default=str(REPO / "pokefirered_rev1"))
    parser.add_argument("--on", default=str(REPO / "pokefireleafdefinitive_firered"))
    parser.add_argument("--off", default=str(REPO / "build" / "eventtickets-test" / "off" / "pokefireleafdefinitive_firered"))
    parser.add_argument("--workdir", default=str(REPO / "build" / "eventtickets-test"),
                        help="must be outside %%TEMP%%, or mGBA stops on a warning dialog")
    parser.add_argument("--jobs", nargs="+", help="default: all. A job needs the save of the job it continues.")
    parser.add_argument("--timeout", type=int, default=900, help="seconds per mGBA run")
    args = parser.parse_args()

    work = Path(args.workdir).resolve()
    work.mkdir(parents=True, exist_ok=True)
    const = constants(args)
    numbers, grids, piers, doors = map_data()
    stub = list(build_stub(args, work))
    roms = {"stock": args.stock, "on": args.on, "off": args.off}
    syms = {}
    table = jobs(const)
    failed = 0
    for name in args.jobs or table:
        build, phase, source, options, expected = table[name]
        started = time.time()
        try:
            if build not in syms:
                syms[build] = symbols(args, roms[build])
            config = {"phase": phase, "opts": options, "sym": syms[build], "const": const, "map": numbers,
                      "grid": grids, "pier": piers, "door": doors, "stub": stub}
            save = work / source / "game.sav" if source else None
            result = run_job(args, work, roms[build], work / name, config, save)
            problems = [f"{key} is {result.get(key)!r}, wanted {value!r}" for key, value in expected.items()
                        if result.get(key) != value]
            if source and result.get("load_status") != "1":
                problems.append(f"load status {result.get('load_status')}")
        except (RuntimeError, OSError, ValueError, KeyError) as error:
            problems = [str(error)]
        failed += bool(problems)
        verdict = "FAIL: " + "; ".join(problems) if problems else "PASS"
        print(f"{name:<20} {time.time() - started:5.0f}s  {verdict}", flush=True)
    sys.exit(f"{failed} job(s) failed" if failed else 0)


if __name__ == "__main__":
    main()
