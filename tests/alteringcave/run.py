#!/usr/bin/env python3
"""Altering Cave encounter test: the FireLeaf Definitive FireRed and LeafGreen
builds against stock FireRed and LeafGreen, revisions 1.0 and 1.1.

Builds needed:
  make compare_firered
  make compare_firered_rev1
  make compare_leafgreen
  make compare_leafgreen_rev1
  make fireleafdefinitive_firered
  make fireleafdefinitive_leafgreen

Each ROM and its ELF are copied into the work folder when the run starts, and
every job uses that pair. All saves are made by the test itself and are
disposable. The combined pool is POOL below; the retail tables come from
wild_encounters.json. Both are compared with the tables linked into each ROM.

Encounters come from walking with button input. The controlled values are the
0-99 land slot roll, the level roll and the held item roll; the "natural" job
controls nothing.

mGBA reads its autorun script from qt.ini beside the executable, so this copies
the portable folder into the work folder and runs that copy.
"""
import argparse
import json
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
sys.path.insert(0, str(HERE.parent / "roamer"))
from run import autorun_entry, build_stub, read_log, tool  # noqa: E402

# The modified builds' JSON override, and the builds to compare.
OVERRIDE = "fireleafdefinitive_land_mons"
# build: (default ROM path without extension, game version, kind)
BUILDS = {
    "stockfr10": (REPO / "pokefirered", "FireRed", "stock"),
    "stockfr11": (REPO / "pokefirered_rev1", "FireRed", "stock"),
    "definitivefr": (REPO / "pokefireleafdefinitive_firered", "FireRed", "modified"),
    "stocklg10": (REPO / "pokeleafgreen", "LeafGreen", "stock"),
    "stocklg11": (REPO / "pokeleafgreen_rev1", "LeafGreen", "stock"),
    "definitivelg": (REPO / "pokefireleafdefinitive_leafgreen", "LeafGreen", "modified"),
}
FAMILIES = [{"stock10": "stockfr10", "stock11": "stockfr11", "new": "definitivefr", "old": None},
            {"stock10": "stocklg10", "stock11": "stocklg11", "new": "definitivelg", "old": None}]

# The intended combined pool, by land slot. Every entry is that species' retail
# table entry for the same slot.
POOL = (("STANTLER", 22), ("PINECO", 25), ("HOUNDOUR", 14), ("TEDDIURSA", 26), ("AIPOM", 22),
        ("SHUCKLE", 24), ("ZUBAT", 16), ("MAREEP", 3), ("SMEARGLE", 20), ("SMEARGLE", 26),
        ("ZUBAT", 8), ("MAREEP", 11))
SYMBOLS = """CB2_Overworld CB2_ContinueSavedGame CB2_EnterFieldFromQuestLog BattleMainCB2 gMain gSaveBlock1Ptr
gSaveCounter gSaveFileStatus sLockFieldControls gQuestLogState sStartMenuCursorPos sStartMenuOrder gPlayerAvatar
gPlayerParty gPlayerPartyCount gBattleMons gActionSelectionCursor ZeroPlayerPartyMons ScriptGiveMon SetMonMoveSlot
GetMonData3 SetWarpDestination DoWarp AddBagItem VarGet VarSet FlagSet ScriptContext_SetupScript
MysteryEventScript_AlteringCave GetSpeciesPokedexAreaMarkers ChooseWildMonIndex_Land ChooseWildMonLevel
SetWildMonHeldItem gWildMonHeaders""".split()

MAPS = {"CAVE": "SixIsland_AlteringCave", "OUTCAST": "SixIsland_OutcastIsland",
        "PATTERN_BUSH": "SixIsland_PatternBush"}
WEIGHTS = (20, 20, 10, 10, 10, 10, 5, 5, 4, 4, 1, 1)
# The table each Mystery Event step selects, in order (table 0 is Zubat).
CAVE_SPECIES = ("ZUBAT", "MAREEP", "PINECO", "HOUNDOUR", "TEDDIURSA", "AIPOM", "SHUCKLE", "STANTLER", "SMEARGLE")
SELECTED = 3  # Houndour: how many times the Mystery Event script is run
CATCH_SLOT = 7  # Level 3 Mareep
BERRY_JUICE = 44  # Shuckle's only held item
ORAN_BERRY, SITRUS_BERRY = 139, 142  # Teddiursa's common and rare held items
HIGH_ROLL = 65535


def text(path):
    return (REPO / path).read_text(encoding="utf-8")


def species_ids():
    return {name: int(value) for name, value in
            re.findall(r"#define SPECIES_(\w+)\s+(\d+)\b", text("include/constants/species.h"))}


def flag_value(name):
    flags = text("include/constants/flags.h")
    base = int(re.search(r"#define SYS_FLAGS\s.*// (0x[0-9A-Fa-f]+)", flags).group(1), 16)
    return base + int(re.search(rf"#define {name}\s+\(SYS_FLAGS \+ (0x[0-9A-Fa-f]+)\)", flags).group(1), 16)


def map_ids():
    groups = json.loads(text("data/maps/map_groups.json"))
    ids = {folder: group | number << 8 for group, key in enumerate(groups["group_order"])
           for number, folder in enumerate(groups[key])}
    return {name: ids[folder] for name, folder in MAPS.items()}


def tables(version):
    """The version's cave tables as [(species id, level)] per land slot (retail
    ones in selection order and the combined pool), their walking
    encounter rate and the nearby control map."""
    group = json.loads(text("src/data/wild_encounters.json"))["wild_encounter_groups"][0]
    ids = species_ids()

    def slots(mons):
        assert all(mon["min_level"] == mon["max_level"] for mon in mons)
        return [(ids[mon["species"].removeprefix("SPECIES_")], mon["min_level"]) for mon in mons]

    def pool(entries):
        return [(ids[name], level) for name, level in entries]

    mine = [e for e in group["encounters"] if e["base_label"].endswith("_" + version)]
    cave = [e for e in mine if e["map"] == "MAP_SIX_ISLAND_ALTERING_CAVE"]
    bush = next(e for e in mine if e["map"] == "MAP_SIX_ISLAND_PATTERN_BUSH")
    retail = [slots(e["land_mons"]["mons"]) for e in cave]
    combined = pool(POOL)
    # The data file holds the intended pool, each slot taken from a retail table.
    assert len(retail) == len(CAVE_SPECIES)
    assert slots(cave[0][OVERRIDE]["mons"]) == combined, f"{version}: {OVERRIDE} is not the intended pool"
    for slot, entry in enumerate(combined):
        assert entry in [table[slot] for table in retail], f"slot {slot} is in no retail table"
    assert {s for s, _ in combined} == {ids[n] for n in CAVE_SPECIES}
    assert (ids["MAREEP"], 3) in combined and (ids["ZUBAT"], 16) in combined
    rates = {e["land_mons"]["encounter_rate"] for e in cave}
    assert len(rates) == 1
    return {"retail": retail, "modified": [combined] + retail[1:], "stock": retail, "rate": rates.pop(),
            "bush": [(ids[m["species"].removeprefix("SPECIES_")], m["min_level"], m["max_level"])
                     for m in bush["land_mons"]["mons"]]}


def symbols(args, elf):
    listing = subprocess.run([tool(args, "nm"), str(elf)], check=True, capture_output=True, text=True).stdout
    parsed = [p for p in (line.split() for line in listing.splitlines()) if len(p) == 3]
    found = {p[2]: int(p[0], 16) for p in parsed if p[2] in SYMBOLS}
    missing = set(SYMBOLS) - set(found)
    if missing:
        sys.exit(f"{elf} is missing symbols: {sorted(missing)}")
    high = [p[2] for p in parsed if 0x0203FD00 <= int(p[0], 16) < 0x02040000]
    if high:
        sys.exit(f"{elf}: the test's scratch area is in use by {high[:4]}")
    return found


def disassemble(args, elf, start, length):
    return subprocess.run([tool(args, "objdump"), "-d", f"--start-address={start}",
                           f"--stop-address={start + length}", str(elf)],
                          check=True, capture_output=True, text=True).stdout


def roll_address(args, elf, function):
    """The instruction after Random() in ChooseWildMonIndex_Land, where r0 holds
    the value about to be reduced modulo 100."""
    found = re.findall(r"^\s*([0-9a-f]+):.*\bmovs\s+r1, #100\b", disassemble(args, elf, function, 0x20), re.M)
    if len(found) != 1:
        sys.exit(f"{elf}: cannot find the slot roll in ChooseWildMonIndex_Land")
    return int(found[0], 16)


def after_random(args, elf, function):
    """The instruction after the function's first call to Random()."""
    found = re.search(r"^\s*([0-9a-f]+):.*\bbl\s+[0-9a-f]+ <Random>", disassemble(args, elf, function, 0x80), re.M)
    if not found:
        sys.exit(f"{elf}: no call to Random at {function:#x}")
    return int(found.group(1), 16) + 4


def snapshot(args, work, name, source):
    """Copy a ROM and its ELF together and check that the two belong together."""
    folder = work / "snapshot" / name
    shutil.rmtree(folder, ignore_errors=True)
    folder.mkdir(parents=True)
    rom = Path(shutil.copy(f"{source}.gba", folder / "game.gba"))
    elf = Path(shutil.copy(f"{source}.elf", folder / "game.elf"))
    code = folder / "text.bin"
    subprocess.run([tool(args, "objcopy"), "-O", "binary", "-j", ".text", str(elf), str(code)], check=True)
    # gbafix rewrites the header, so compare from past it.
    if rom.read_bytes()[0x200:code.stat().st_size] != code.read_bytes()[0x200:]:
        sys.exit(f"{source}.gba does not match {source}.elf")
    sym = symbols(args, elf)
    return {"rom": rom, "sym": sym, "roll": roll_address(args, elf, sym["ChooseWildMonIndex_Land"]),
            "level": after_random(args, elf, sym["ChooseWildMonLevel"]),
            "held": after_random(args, elf, sym["SetWildMonHeldItem"])}


def lua(value):
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int):
        return str(value)
    if isinstance(value, str):
        return json.dumps(value)  # ASCII names and paths
    if isinstance(value, dict):
        return "{" + ",".join(f"[{lua(k)}]={lua(v)}" for k, v in value.items()) + "}"
    return "{" + ",".join(lua(v) for v in value) + "}"


def run_job(args, work, build, folder, config, save):
    """One mGBA process. save is the .sav to continue, or None for a new game."""
    shutil.rmtree(folder, ignore_errors=True)
    folder.mkdir(parents=True)
    if save and not save.exists():
        raise RuntimeError(f"no save to continue: {save}")
    path = Path(shutil.copy(build["rom"], folder / "game.gba"))
    if save:
        shutil.copy(save, path.with_suffix(".sav"))
    log, script = folder / "run.log", work / "autorun.lua"
    config = dict(config, log=str(log), dir=folder.as_posix(), sym=build["sym"], rollAddress=build["roll"],
                  levelAddress=build["level"], heldAddress=build["held"])
    script.write_text("local CFG = " + lua(config) + "\n" + (HERE / "altering_cave_test.lua").read_text())
    (Path(args.mgba).parent / "qt.ini").write_text(autorun_entry(script))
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
    result = read_log(log)
    if "error" in result or "done" not in result:
        reason = result.get("error") or ("script ran but did not finish" if result else "script never ran")
        raise RuntimeError(f"{reason} (see {log})")
    return result


def jobs():
    """name: (build, phase, save to continue, options)"""
    table = {}
    for family in FAMILIES:
        old, new = family["old"], family["new"]
        stock10, stock11 = family["stock10"], family["stock11"]
        make, select = f"make-{stock11}", f"select-{stock11}"
        retail_selected = {"active": SELECTED, "levelRoll": HIGH_ROLL}
        table[make] = (stock11, "make", None, {})
        table[select] = (stock11, "select", make, {"times": SELECTED})
        # Default selection, saved by an unchanged game.
        for build in (stock10, stock11, new):
            table[f"default-{build}"] = (build, "cave", make, {})
        if old:
            table[f"make-{old}"] = (old, "make", None, {})
            table[f"default-{old}"] = (old, "cave", f"make-{old}", {})
            table[f"default-pre-on-{new}"] = (new, "cave", f"make-{old}", {})
        table[f"natural-{new}"] = (new, "natural", make, {"limit": 600})
        # A save that already holds a selection.
        for build in (stock10, stock11):
            table[f"selected-{build}"] = (build, "cave", select, retail_selected)
        if old:
            table[f"selected-{old}"] = (old, "cave", select, {})
        table[f"selected-{new}"] = (new, "cave", select, {"catch": CATCH_SLOT, "save": True, "levelRoll": HIGH_ROLL})
        table[f"reload-{new}"] = (new, "cave", f"selected-{new}", {})
        table[f"reload-{stock11}"] = (stock11, "cave", f"selected-{new}", {"active": SELECTED})
        # Every selector value, and one that is out of range.
        table[f"selector-{stock11}"] = (stock11, "selector", make,
                                        {"values": list(range(1, 9)), "slots": [6, 7]})
        table[f"selector-{new}"] = (new, "selector", make,
                                    {"values": list(range(1, 9)) + [HIGH_ROLL], "slots": list(range(9))})
        table[f"fresh-{new}"] = (new, "cave", None, {"new": True})
        for build in (stock10, stock11, old, new):
            if build:
                table[f"nearby-{build}"] = (build, "nearby", f"make-{old}" if build == old else make, {})
        for build in (stock11, new):
            table[f"gate-nosurf-{build}"] = (build, "gate", None, {"surf": False})
            table[f"gate-surf-{build}"] = (build, "gate", None, {"surf": True})
    return table


def table_line(rate, table):
    return f"{rate} " + " ".join(f"{level}-{level}:{s}" for s, level in table)


def mon_line(entry, ids):
    species, level = entry
    return f"{species}:{level}:{BERRY_JUICE if species == ids['SHUCKLE'] else 0}"


def dex_problems(result, prefix, table, ids, modified):
    """A species only found in the cave is marked once, at the cave, exactly when
    the table in use holds it. A modified build also marks the cave for Zubat."""
    problems, cave = [], set()
    present = {s for s, _ in table}
    for name in CAVE_SPECIES[1:]:
        key = f"{prefix}dex_{ids[name]}"
        count, _, marks = result.get(key, "?:").partition(":")
        if count != str(int(ids[name] in present)):
            problems.append(f"{key} count {count}, wanted {int(ids[name] in present)}")
        cave.update(marks.split(",") if marks else [])
    if len(cave) > 1:
        problems.append(f"{prefix}cave markers differ: {sorted(cave)}")
    zubat = result.get(f"{prefix}dex_{ids['ZUBAT']}", "0:").partition(":")[2].split(",")
    if modified and cave and not cave <= set(zubat):
        problems.append(f"{prefix}Zubat is not marked at the cave")
    return problems


def judge(phase, source, options, result, ids, kind, data):
    wanted, problems = {}, []
    if source:
        wanted["load_status"] = "1"
    selected = SELECTED if (source or "").startswith("select") else 0
    linked = data[kind]

    if phase == "make":
        wanted.update(selection="0", saved="1", saved_selection="0")
    elif phase == "select":
        wanted.update(selection_before="0", selection=str(SELECTED), saved="1", saved_selection=str(SELECTED))
    elif phase in ("cave", "nearby"):
        wanted["weights"] = ",".join(map(str, WEIGHTS))
        if phase == "cave":
            table = linked[selected if kind == "stock" else 0]
            wanted["tables"] = str(len(linked))
            wanted.update({f"table_{k}": table_line(data["rate"], t) for k, t in enumerate(linked)})
            wanted["range_demo"] = "3,4,5"
            wanted.update({f"levels_{i}": str(level) for i, (_, level) in enumerate(table)})
            wanted.update({f"slot_{i}": mon_line(entry, ids) for i, entry in enumerate(table)})
            wanted.update(selection=str(selected), selection_after=str(selected))
            problems += dex_problems(result, "", table, ids, kind != "stock")
            if options.get("catch") is not None:
                s, level = table[CATCH_SLOT]
                wanted.update(party_count="1", caught_wild=f"{s}:{level}", party_count_after="2",
                              saved="1", saved_selection=str(selected))
                if not result.get("caught", "").startswith(f"{s}:{level}:"):
                    problems.append(f"caught {result.get('caught')}")
        else:
            for i, (s, low, high) in enumerate(data["bush"]):
                got = result.get(f"slot_{i}", "0:0").split(":")
                if int(got[0]) != s or not low <= int(got[1]) <= high:
                    problems.append(f"slot_{i} {':'.join(got)}, wanted {s}:{low}-{high}")
    elif phase == "selector":
        for value in options["values"]:
            table = linked[value if kind == "stock" and value < len(linked) else 0]
            prefix = f"sel{value}_"
            wanted[f"{prefix}selection"] = str(value)
            wanted.update({f"{prefix}slot_{i}": mon_line(table[i], ids) for i in options["slots"]})
            problems += dex_problems(result, prefix, table, ids, kind != "stock")
    elif phase == "natural":
        wanted["missing"] = "0"
        # The held item roll is not controlled here, so allow every item the species can hold.
        items = {ids["SHUCKLE"]: (BERRY_JUICE,), ids["TEDDIURSA"]: (0, ORAN_BERRY, SITRUS_BERRY)}
        legal = {f"{s}:{level}:{item}" for s, level in linked[0] for item in items.get(s, (0,))}
        stray = set(result.get("pairs", "").split()) - legal
        if stray:
            problems.append(f"encounters outside the table: {sorted(stray)}")
    elif options["surf"]:
        wanted.update(walk_into_water="7,25 surfing:false", after_a="surfing:true",
                      back_ashore="7,22 surfing:false", entered="cave 18,22")
    else:
        wanted.update(walk_into_water="7,25 surfing:false", after_a="surfing:false")

    problems += [f"{key} is {result.get(key)!r}, wanted {value!r}" for key, value in wanted.items()
                 if result.get(key) != value]
    return problems


def summary(phase, result, names):
    def mon(value):
        parts = value.split(":")
        return f"{names.get(int(parts[0]), parts[0])} L{parts[1]}"

    lines = []
    slots = [(i, result[f"slot_{i}"]) for i in range(12) if f"slot_{i}" in result]
    if slots:
        lines.append("    slots " + ", ".join(
            f"{i}={mon(v)}" + (f" item {v.split(':')[2]}" if v.split(":")[2:] not in ([], ["0"]) else "")
            for i, v in slots))
    if "table_0" in result:
        lines.append(f"    {result['tables']} linked cave tables, walking rate {result['table_0'].split()[0]}, "
                     f"range 3-5 gives levels {result['range_demo']}")
    for key in ("weights", "selection", "selection_after", "caught", "party_second", "walk_into_water", "after_a",
                "on_water", "back_ashore", "entered"):
        if key in result:
            value = result[key]
            if key in ("caught", "party_second"):
                value = f"{mon(value)} personality {value.split(':')[2]}"
            lines.append(f"    {key}: {value}")
    if phase == "selector":
        walked = [(k, v) for k, v in result.items() if "_slot_" in k]
        seen = sorted({mon(v) for _, v in walked})
        lines.append(f"    {len(walked)} encounters over the selector values: {', '.join(seen)}")
    if phase == "natural" and "counts" in result:
        counts = [c.split(":") for c in result["counts"].split()]
        lines.append(f"    {result['encounters']} uncontrolled encounters: "
                     + ", ".join(f"{names[int(s)]} {n}" for s, n in sorted(counts, key=lambda c: -int(c[1]))))
    return "\n".join(lines)


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--mgba", default=r"C:\mGBA-0.11.0\mGBA.exe")
    parser.add_argument("--msys", default=r"C:\msys64")
    parser.add_argument("--workdir", default=str(REPO / "build" / "alteringcave-test"),
                        help="must be outside %%TEMP%%, or mGBA stops on a warning dialog")
    for name, (path, _, _) in BUILDS.items():
        parser.add_argument(f"--{name}", default=str(path), help="ROM path without extension")
    parser.add_argument("--jobs", nargs="+", help="default: all. A job needs the save of the job it continues.")
    parser.add_argument("--timeout", type=int, default=1800, help="seconds per mGBA run")
    args = parser.parse_args()

    work = Path(args.workdir).resolve()
    work.mkdir(parents=True, exist_ok=True)
    private = work / "mgba"
    if not private.exists():
        shutil.copytree(Path(args.mgba).parent, private)
    args.mgba = str(private / Path(args.mgba).name)

    ids = species_ids()
    names = {number: name.title() for name, number in ids.items()}
    expected = {version: tables(version) for version in {version for _, version, _ in BUILDS.values()}}
    config = {"stub": list(build_stub(args, work)), "map": map_ids(),
              "slotRolls": [sum(WEIGHTS[:i]) for i in range(12)],
              "dexSpecies": [ids[n] for n in CAVE_SPECIES],
              "sixIslandFlag": flag_value("FLAG_WORLD_MAP_SIX_ISLAND"), "badgeFlag": flag_value("FLAG_BADGE05_GET")}

    table = jobs()
    chosen = args.jobs or list(table)
    builds = {name: snapshot(args, work, name, getattr(args, name))
              for name in sorted({table[job][0] for job in chosen})}

    failed = 0
    for job in chosen:
        build, phase, source, options = table[job]
        _, version, kind = BUILDS[build]
        data = expected[version]
        options = dict(options)
        if phase == "natural":
            options["species"] = [ids[n] for n in CAVE_SPECIES]
        started = time.time()
        result = {}
        try:
            save = work / source / "game.sav" if source else None
            result = run_job(args, work, builds[build], work / job, dict(config, phase=phase, opts=options), save)
            problems = judge(phase, source, options, result, ids, kind, data)
            if source and source.startswith("selected-"):
                # Same species, level and personality as the catch, after a reload.
                caught = read_log(work / source / "run.log").get("caught")
                if not caught or result.get("party_count") != "2" or result.get("party_second") != caught:
                    problems.append(f"caught {caught}, reloaded {result.get('party_second')}")
        except (RuntimeError, OSError, ValueError, KeyError) as error:
            problems = [str(error)]
        failed += bool(problems)
        verdict = "FAIL: " + "; ".join(problems[:4]) if problems else "PASS"
        print(f"{job:<28} {build:<14} {time.time() - started:5.0f}s  {verdict}", flush=True)
        print(summary(phase, result, names), flush=True)
    print(f"{len(chosen) - failed} of {len(chosen)} jobs passed")
    sys.exit(f"{failed} job(s) failed" if failed else 0)


if __name__ == "__main__":
    main()
