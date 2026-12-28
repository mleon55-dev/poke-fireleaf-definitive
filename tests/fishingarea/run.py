#!/usr/bin/env python3
"""Pokedex fishing-area test: stock FireRed 1.1 and EarthBrown.

IsSpeciesOnMap scans a fishing table with the 12-slot land count although it has
10 slots. In the linked ROMs the two extra slots hold struct padding (species 0)
and half of a ROM pointer (species 0x083C), so no real species can match. Every
ROM is therefore expected to show exactly the areas derived from
wild_encounters.json. What differs is the number of slots scanned: 12 on stock
and pre-fix EarthBrown, 10 on fixed EarthBrown.

The "synthetic" run makes the over-read visible. It patches a COPY of each ROM so
that slot 10 of Pallet Town's fishing table names Bulbasaur. The unfixed ROMs
must then mark Pallet Town and the fixed ROM must not. No retail data does this.

Each mGBA run starts a new game with no save file. A ROM whose path contains
"prefix" or "firered" is expected to scan 12 slots.

mGBA's qt.ini is rewritten for each run and restored. Give --mgba a private copy
of the portable folder if other mGBA tests may be running.
"""
import argparse
import json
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
from run import autorun_entry, build_stub, read_log, tool  # noqa: E402

SYMBOLS = """CB2_Overworld gMain gTasks gPaletteFade FlagSet EnableNationalPokedex GetSetPokedexFlag
Task_StartMenuHandleInput ListMenuDummyTask Task_DexScreen_NumericalOrder Task_DexScreen_ShowMonPage
Task_ShowAreaMarkers GetSpeciesPokedexAreaMarkers GetAreaMarkerSubsprite
IsSpeciesInEncounterTable""".split()

# Species opened, in Pokedex order, with what each one covers.
CASES = {
    "PIDGEY": "land only (control)",
    "TENTACOOL": "surfing and no fishing (control)",
    "SHELLDER": "fishing only, super rod slot 6",
    "KRABBY": "fishing only, good rod slot 4, many locations",
    "MAGIKARP": "fishing only, first slot, many locations",
    "DRAGONAIR": "fishing only, last slot (9)",
    "QWILFISH": "fishing only, Sevii only (progression)",
    "BULBASAUR": "no wild location (Area Unknown)",
}
PALLET_PATCH = "sPalletTown_FireRed_FishingMonsInfo"


def text(path):
    return (REPO / path).read_text(encoding="utf-8")


def constants(path, prefix):
    return {name: int(value) for name, value in
            re.findall(rf"#define {prefix}(\w+)\s+(\d+)\b", text(path))}


def sys_flag(name):
    base = int(re.search(r"#define SYS_FLAGS\s.*// (0x[0-9A-Fa-f]+)", text("include/constants/flags.h")).group(1), 16)
    return base +int(re.search(rf"#define {name}\s+\(SYS_FLAGS \+ (0x[0-9A-Fa-f]+)\)",
                                text("include/constants/flags.h")).group(1), 16)


def source_data():
    """Everything the expected result comes from. None of it is read from a ROM."""
    enum = re.search(r"DEX_AREA_NONE,(.*?)}", text("include/pokedex.h"), re.S).group(1)
    names = ["DEX_AREA_NONE"] + re.findall(r"^\s*(DEX_AREA_\w+)", enum, re.M)
    areas = {name: number for number, name in enumerate(names)}

    code = text("src/wild_pokemon_area.c")
    tables = {name: re.findall(r"{\s*MAPSEC_(\w+),\s*(DEX_AREA_\w+)\s*}", body)
              for name, body in re.findall(r"sDexAreas_(\w+)\[\]\[2\] = {(.*?)\n};", code, re.S)}

    positions = {name: (int(x), int(y)) for name, x, y in
                 re.findall(r"\[(DEX_AREA_\w+)\]\s*=\s*{\s*MARKER_\w+,\s*(-?\d+),\s*(-?\d+)\s*}",
                            text("src/pokedex_area_markers.c"))}

    sections = {}
    for path in (REPO / "data" / "maps").glob("*/map.json"):
        data = json.loads(path.read_text(encoding="utf-8"))
        sections[data["id"]] = data["region_map_section"].removeprefix("MAPSEC_")

    groups = json.loads(text("src/data/wild_encounters.json"))["wild_encounter_groups"]
    group = next(g for g in groups if g["label"] == "gWildMonHeaders")
    headers = [e for e in group["encounters"] if "LeafGreen" not in e["base_label"]]
    return areas, tables, positions, sections, headers


def expected_areas(species, unlocked, data):
    """Area names in the order the game adds them: header order, one per matching map."""
    _, tables, _, sections, headers = data
    order = ["Kanto"] + ([f"Sevii{i}" for i in range(1, 8)] if unlocked else [])
    result, altering = [], 0
    for header in headers:
        section = sections[header["map"]]
        if section == "ALTERING_CAVE":
            altering += 1
            if altering != 1:  # VAR_ALTERING_CAVE_WILD_SET is 0 in a new game
                continue
        if not any(mon["species"] == f"SPECIES_{species}"
                   for kind in ("land_mons", "water_mons", "fishing_mons", "rock_smash_mons")
                   for mon in header.get(kind, {}).get("mons", [])):
            continue
        result += [area for table in order for mapsec, area in tables[table] if mapsec == section]
    return result


def symbols(args, rom):
    listing = subprocess.run([tool(args, "nm"), str(REPO / f"{rom}.elf")], check=True,
                             capture_output=True, text=True).stdout
    found, fishing, patch = {}, [], None
    for parts in (line.split() for line in listing.splitlines()):
        if len(parts) != 3:
            continue
        address, name = int(parts[0], 16), parts[2]
        if name in SYMBOLS:
            found[name] = address
        if name.endswith("_FishingMonsInfo"):
            fishing.append(address)
        if name == PALLET_PATCH:
            patch = address
    missing = set(SYMBOLS) - set(found)
    if missing or not fishing or patch is None:
        sys.exit(f"{rom}.elf is missing symbols: {sorted(missing) or 'fishing tables'}")
    return found, fishing, patch


def run(args, work, rom, scenario, stub, species_ids, flags, names):
    sym, fishing, patch = symbols(args, rom)
    folder = work / f"{rom.replace('/', '_')}-{scenario}"
    shutil.rmtree(folder, ignore_errors=True)
    folder.mkdir(parents=True)
    path = Path(shutil.copy(REPO / f"{rom}.gba", folder))
    if scenario == "synthetic":
        image = bytearray(path.read_bytes())
        # Slot 10 of the table is the padded first word of the Info struct that follows it.
        offset = patch - 0x08000000 + 2
        if struct.unpack_from("<H", image, offset)[0] != 0 or struct.unpack_from("<I", image, offset + 2)[0] != patch - 40:
            sys.exit(f"{rom}: {PALLET_PATCH} is not laid out as expected")
        struct.pack_into("<H", image, offset, species_ids["BULBASAUR"])
        path.write_bytes(image)

    log, script = folder / "run.log", work / "autorun.lua"
    table = ",".join(f"{k}={v}" for k, v in sym.items())
    entries = ",".join(f"{{name='{n}',species={species_ids[n]}}}" for n in sorted(names, key=species_ids.get))
    cfg = (f"local CFG = {{log=[[{log}]], dir=[[{folder.as_posix()}]], stub={{{','.join(map(str, stub))}}}, "
           f"sym={{{table}}}, fishingInfos={{{','.join(map(str, fishing))}}}, species={{{entries}}}, "
           f"flags={{{','.join(map(str, flags))}}}}}\n")
    script.write_text(cfg + (HERE / "fishing_area_test.lua").read_text())
    settings = Path(args.mgba).parent / "qt.ini"
    saved = settings.read_bytes() if settings.exists() else None
    try:
        settings.write_text(autorun_entry(script))
        command = [args.mgba]
        for option in ("videoSync=0", "audioSync=0", "mute=1", "fpsTarget=600"):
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
    return read_log(log), log


def judge(result, name, wanted, data, slots, species_id):
    areas, _, positions, _, _ = data
    ids = ",".join(str(areas[a]) for a in wanted)
    markers = ",".join(f"{positions[a][0]}:{positions[a][1]}" for a in wanted)
    problems, got = [], {}
    for phase in ("first", "reopen"):
        got = dict(part.split(":", 1) for part in result[f"{name}_{phase}"].split("|"))
        checks = {"searched": str(species_id), "areas": ids, "count": str(len(wanted)), "markers": markers,
                  "fish_min": str(slots), "fish_max": str(slots)}
        problems += [f"{name} {phase} {key}={got[key]} wanted {value}"
                     for key, value in checks.items() if got[key] != value]
    return problems, got


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--mgba", default=r"C:\mGBA-0.11.0\mGBA.exe")
    parser.add_argument("--msys", default=r"C:\msys64")
    parser.add_argument("--workdir", default=str(REPO / "build" / "fishingarea-test"),
                        help="must be outside %%TEMP%%, or mGBA stops on a warning dialog")
    parser.add_argument("--roms", nargs="+", default=["pokefirered_rev1", "build/fishingarea-test/prefix/pokefireleafdefinitive_firered",
                                                      "pokefireleafdefinitive_firered"])
    parser.add_argument("--scenarios", nargs="+", default=["locked", "sevii", "synthetic"],
                        choices=["locked", "sevii", "synthetic"])
    parser.add_argument("--timeout", type=int, default=600, help="seconds per mGBA run")
    args = parser.parse_args()

    args.mgba = str(Path(args.mgba).resolve())
    work = Path(args.workdir).resolve()
    work.mkdir(parents=True, exist_ok=True)
    stub = build_stub(args, work)
    data = source_data()
    species_ids = constants("include/constants/species.h", "SPECIES_")
    dex = sys_flag("FLAG_SYS_POKEDEX_GET")
    sevii = [sys_flag(f"FLAG_WORLD_MAP_{n}_ISLAND") for n in
             ("ONE", "TWO", "THREE", "FOUR", "FIVE", "SIX", "SEVEN")]

    failed = 0
    for rom in args.roms:
        slots = 12 if "prefix" in rom or "firered" in rom else 10
        for scenario in args.scenarios:
            names = ["MAGIKARP", "BULBASAUR"] if scenario == "synthetic" else list(CASES)
            flags = [dex] + (sevii if scenario == "sevii" else [])
            result, log = run(args, work, rom, scenario, stub, species_ids, flags, names)
            if "error" in result or "done" not in result:
                reason = result.get("error") or ("script ran but did not finish" if result else "script never ran")
                print(f"{rom} {scenario}  FAIL: {reason} (see {log})", flush=True)
                failed += 1
                continue
            for name in sorted(names, key=species_ids.get):
                wanted = expected_areas(name, scenario == "sevii", data)
                if scenario == "synthetic" and name == "BULBASAUR" and slots == 12:
                    wanted = ["DEX_AREA_PALLET_TOWN"]
                problems, got = judge(result, name, wanted, data, slots, species_ids[name])
                failed += bool(problems)
                verdict = "FAIL: " + "; ".join(problems[:3]) if problems else "PASS"
                print(f"{rom} {scenario} {name:10} markers={got['count']:>2} slots={got['fish_max']} "
                      f"areas={got['areas'] or '-'}  {verdict}", flush=True)
    sys.exit(f"{failed} case(s) failed" if failed else 0)


if __name__ == "__main__":
    main()
