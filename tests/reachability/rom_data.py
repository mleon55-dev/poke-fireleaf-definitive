#!/usr/bin/env python3
"""Read the roamer table and Four Island map and layout data out of built ROMs
and compare them with this source tree. Offline: no emulator.

    rom_data.py ROMS_DIR    (the four .gba/.elf pairs)

Each item is read where the ELF says the game's symbol is, and the SHA-1 of each
ROM and ELF is printed to compare with the recorded ones. The block data is also
reached as the game reaches it: FourIsland map header -> layout -> map data.
The layout is also looked up as GetMapLayout() in src/overworld.c does it: the
header's layout ID -> gMapLayouts[ID - 1].
rom_data_controls.py damages scratch copies to show what is rejected.
"""
import hashlib
import json
import re
import struct
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
ROM_BASE = 0x08000000
NAMES = ["pokefirered_rev1", "pokeleafgreen_rev1",
         "pokefireleafdefinitive_firered", "pokefireleafdefinitive_leafgreen"]
BLOCKS_SYMBOL = "FourIsland_Layout_Blockdata"


def source_map_ids():
    groups = json.loads((REPO / "data/maps/map_groups.json").read_text())
    ids = {}
    for g, group in enumerate(groups["group_order"]):
        for n, folder in enumerate(groups[group]):
            ids[json.loads((REPO / "data/maps" / folder / "map.json").read_text())["id"]] = (g, n)
    return ids


def source_unused_slot():
    """MAP_NUM(MAP_UNDEFINED), from the definitions in the source tree."""
    header = (REPO / "include/constants/maps.h").read_text()
    undefined = re.search(r"^#define MAP_UNDEFINED \(0x([0-9A-F]+) \| \(0x([0-9A-F]+) << 8\)\)$", header, re.M)
    assert undefined and re.search(r"^#define MAP_NUM\(map\) \(map & 0xFF\)$", header, re.M), "maps.h changed"
    value = (int(undefined[1], 16) | int(undefined[2], 16) << 8) & 0xFF
    assert value == 0xFF, value
    return value


def source_roamer_table(ids):
    """sRoamerLocations as (group, number) per slot, None for an unused slot."""
    source = (REPO / "src/roamer.c").read_text()
    assert re.search(r"^#define ___ MAP_NUM\(MAP_UNDEFINED\)", source, re.M), "roamer.c changed"
    body = re.search(r"sRoamerLocations\[\]\[7\] = \{(.*?)\n\};", source, re.S)[1]
    table = []
    for row in re.findall(r"\{(.*?)\}", body):
        slots = []
        for cell in (c.strip() for c in row.split(",") if c.strip()):
            used = re.fullmatch(r"MAP_NUM\((\w+)\)", cell)
            assert used or cell == "___", cell
            slots.append(ids[used[1]] if used else None)
        assert len(slots) == 7, row
        table.append(slots)
    assert table[-1] == [None] * 7, "no terminating row"
    return table


def source_layout():
    """(ID, layouts.json entry, table length) of Four Island's layout. The ID is the
    entry's place in the table counted from 1, empty entries included, which is
    how tools/mapjson numbers both the constants and gMapLayouts."""
    info = json.loads((REPO / "data/maps/FourIsland/map.json").read_text())
    table = json.loads((REPO / "data/layouts/layouts.json").read_text())
    assert table["layouts_table_label"] == "gMapLayouts", "layouts.json changed"
    found = [(i, e) for i, e in enumerate(table["layouts"], 1) if e.get("id") == info["layout"]]
    assert len(found) == 1, found
    return found[0][0], found[0][1], len(table["layouts"])


def source_four_island():
    info = json.loads((REPO / "data/maps/FourIsland/map.json").read_text())
    entry = source_layout()[1]
    blocks = (REPO / entry["blockdata_filepath"]).read_bytes()
    assert BLOCKS_SYMBOL == entry["name"] + "_Blockdata", entry["name"]
    assert len(blocks) == 2 * entry["width"] * entry["height"], len(blocks)
    return info, blocks


def symbols(elf):
    data = elf.read_bytes()
    shoff, = struct.unpack_from("<I", data, 32)
    shentsize, shnum = struct.unpack_from("<HH", data, 46)
    sections = [struct.unpack_from("<10I", data, shoff + i * shentsize) for i in range(shnum)]
    found = {}
    for s in sections:
        if s[1] != 2:  # SHT_SYMTAB
            continue
        strings = sections[s[6]][4]
        for off in range(s[4], s[4] + s[5], 16):
            name, value = struct.unpack_from("<II", data, off)
            end = data.index(b"\0", strings + name)
            found[data[strings + name:end].decode()] = value
    return found


def pointer_problem(rom, address, size, align):
    """Why size bytes cannot be read at this ROM address, or None."""
    offset = address - ROM_BASE
    if offset < 0 or offset >= len(rom):
        return "0x%08X is not a ROM address (0x%08X-0x%08X)" % (address, ROM_BASE, ROM_BASE + len(rom) - 1)
    if offset + size > len(rom):
        return "0x%08X is out of bounds: %d bytes would run past the end of the ROM" % (address, size)
    if address % align:
        return "0x%08X is not %d-byte aligned" % (address, align)
    return None


def block_data(rom, syms, blocks):
    """(passed, what was found) for the map data the FourIsland header leads to."""
    if "FourIsland" not in syms:
        return False, "map header: the ELF has no FourIsland symbol"
    # struct MapHeader starts with the layout pointer; struct MapLayout has its map data pointer at 0x0C.
    problem = pointer_problem(rom, syms["FourIsland"], 4, 4)
    if problem:
        return False, "map header symbol: " + problem
    layout, = struct.unpack_from("<I", rom, syms["FourIsland"] - ROM_BASE)
    problem = pointer_problem(rom, layout, 0x1A, 4)
    if problem:
        return False, "layout pointer: " + problem
    data, = struct.unpack_from("<I", rom, layout - ROM_BASE + 0x0C)
    problem = pointer_problem(rom, data, len(blocks), 2)
    if problem:
        return False, "map-data pointer: " + problem
    if BLOCKS_SYMBOL not in syms:
        return False, "block data at %s: the ELF has no such symbol" % BLOCKS_SYMBOL
    if data != syms[BLOCKS_SYMBOL]:
        return False, "map-data pointer: 0x%08X is not %s (0x%08X)" % (data, BLOCKS_SYMBOL, syms[BLOCKS_SYMBOL])
    # Only the linked symbol counts: the same bytes elsewhere in the ROM do not.
    found = rom[data - ROM_BASE:data - ROM_BASE + len(blocks)]
    if found != blocks:
        first = next(i for i, (a, b) in enumerate(zip(found, blocks)) if a != b)
        return False, "block data at %s differs from source (first at byte %d)" % (BLOCKS_SYMBOL, first)
    return True, "map header -> layout -> block data at %s equals source (%d bytes)" % (BLOCKS_SYMBOL, len(blocks))


def layout_lookup(rom, syms, layout_id, entry, count):
    """(passed, what was found) for the FourIsland header's layout ID and the layout
    that GetMapLayout() would take from gMapLayouts for it."""
    name = entry["name"]
    for symbol in ("FourIsland", "gMapLayouts", name):
        if symbol not in syms:
            return False, "layout lookup: the ELF has no %s symbol" % symbol
    # struct MapHeader has its layout pointer at 0x00 and its u16 layout ID at 0x12.
    problem = pointer_problem(rom, syms["FourIsland"], 0x14, 4)
    if problem:
        return False, "map header symbol: " + problem
    pointer, = struct.unpack_from("<I", rom, syms["FourIsland"] - ROM_BASE)
    found, = struct.unpack_from("<H", rom, syms["FourIsland"] - ROM_BASE + 0x12)
    if not 1 <= found <= count:
        return False, "header layout ID %d is outside gMapLayouts (1-%d)" % (found, count)
    if found != layout_id:
        return False, "header layout ID is %d, expected %d (%s)" % (found, layout_id, entry["id"])
    slot, address = "gMapLayouts[%d]" % (found - 1), syms["gMapLayouts"] + 4 * (found - 1)
    problem = pointer_problem(rom, address, 4, 4)
    if problem:
        return False, slot + " address: " + problem
    selected, = struct.unpack_from("<I", rom, address - ROM_BASE)
    problem = pointer_problem(rom, selected, 0x1A, 4)
    if problem:
        return False, slot + ": " + problem
    if selected != syms[name]:
        return False, "%s: 0x%08X is not %s (0x%08X)" % (slot, selected, name, syms[name])
    if pointer != selected:
        return False, "header layout pointer 0x%08X is not %s (0x%08X)" % (pointer, slot, selected)
    # struct MapLayout starts with s32 width and s32 height.
    size = struct.unpack_from("<ii", rom, selected - ROM_BASE)
    wrong = ["%s is %d, expected %d" % (field, value, entry[field])
             for field, value in zip(("width", "height"), size) if value != entry[field]]
    if wrong:
        return False, "%s %s" % (name, ", ".join(wrong))
    return True, "layout ID %d -> %s is %s, as the header points, %d x %d as in source" % (
        found, slot, name, size[0], size[1])


def main(roms):
    ids = source_map_ids()
    unused = source_unused_slot()
    table = source_roamer_table(ids)
    sets = table[:-1]
    routes = sorted({c for row in sets for c in row if c})
    assert {g for g, _ in routes} == {3}, routes
    icefall = {k: v for k, v in ids.items() if "ICEFALL" in k}
    print("table: %d sets, %d distinct maps, all in group 3: numbers %s" % (len(sets), len(routes), [n for _, n in routes]))
    print("Icefall Cave maps:", icefall)
    info, blocks = source_four_island()
    layout_id, entry, table_length = source_layout()
    print("Four Island layout: %s ID %d of %d, %s %d x %d" % (
        entry["id"], layout_id, table_length, entry["name"], entry["width"], entry["height"]))
    expected = [unused if c is None else c[1] for row in table for c in row]

    failures = 0
    for name in NAMES:
        rom = (roms / f"{name}.gba").read_bytes()
        syms = symbols(roms / f"{name}.elf")

        def at(sym, size):
            start = syms[sym] - ROM_BASE
            return rom[start:start + size]

        def check(label, ok):
            nonlocal failures
            failures += not ok
            print("  %s %s" % ("ok  " if ok else "FAIL", label))

        elf = (roms / f"{name}.elf").read_bytes()
        print(f"{name} rom={hashlib.sha1(rom).hexdigest()} elf={len(elf)}:{hashlib.sha1(elf).hexdigest()}")
        raw = list(at("sRoamerLocations", len(expected)))
        wrong = [i for i, value in enumerate(expected) if raw[i:i + 1] != [value]]
        label = "roamer table equals source (unused slots 0x%02X)" % unused
        if wrong:
            row, slot = divmod(wrong[0], 7)
            found = "0x%02X" % raw[wrong[0]] if wrong[0] < len(raw) else "past the end of the ROM"
            label += ": %d slot(s) differ, first row %d slot %d is %s, expected 0x%02X" % (
                len(wrong), row, slot, found, expected[wrong[0]])
        check(label, not wrong)

        count, warp_count = at("FourIsland_MapEvents", 2)
        warps_ptr, = struct.unpack_from("<I", at("FourIsland_MapEvents", 12), 8)
        warps = []
        for i in range(warp_count):
            x, y, _, warp_id, num, group = struct.unpack_from("<hhBBBB", rom, warps_ptr - ROM_BASE + 8 * i)
            warps.append((x, y, warp_id, (group, num)))
        check("warp events equal source (%d)" % warp_count,
              warps == [(w["x"], w["y"], int(w["dest_warp_id"]), ids[w["dest_map"]]) for w in info["warp_events"]])
        connections, = struct.unpack_from("<I", at("FourIsland", 16), 12)
        check("no map connections", connections == 0)
        passed, detail = block_data(rom, syms, blocks)
        check(detail, passed)
        passed, detail = layout_lookup(rom, syms, layout_id, entry, table_length)
        check(detail, passed)

        # Every warp event in any map that leads to Four Island, with its landing tile.
        landings = set()
        for map_json in (REPO / "data/maps").glob("*/map.json"):
            for w in json.loads(map_json.read_text()).get("warp_events", []):
                if w["dest_map"] == "MAP_FOUR_ISLAND":
                    landings.add(warps[int(w["dest_warp_id"])][:2])
        check("interior exits land on %s" % sorted(landings), not landings & {(16, 13), (16, 14)})

    print("failures:", failures)
    return bool(failures)


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    sys.exit(main(Path(sys.argv[1])))
