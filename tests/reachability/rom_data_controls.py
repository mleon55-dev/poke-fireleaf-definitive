#!/usr/bin/env python3
"""Damage scratch copies of the four ROM/ELF pairs and require rom_data.py to
reject each one for the intended reason. Offline: no emulator, no build.

    rom_data_controls.py ROMS_DIR    (the four .gba/.elf pairs; only read)

Each control changes all four copies the same way and passes only if every ROM
reports exactly the expected failures and its other checks still pass. That is
one failure per ROM, except that a damaged header layout pointer is reported
both by the block data check and by the layout lookup check.
"""
import hashlib
import importlib.util
import re
import shutil
import struct
import subprocess
import sys
import tempfile
from pathlib import Path

CHECKER = Path(__file__).resolve().parent / "rom_data.py"
spec = importlib.util.spec_from_file_location("rom_data", CHECKER)
rom_data = importlib.util.module_from_spec(spec)
spec.loader.exec_module(rom_data)

CHECKS = 6  # per ROM
ADDRESS = r"0x[0-9A-F]{8}"


def offset(syms, name):
    return syms[name] - rom_data.ROM_BASE


def layout_field(rom, syms):
    """Where the layout that the FourIsland header names keeps its map data pointer."""
    layout, = struct.unpack_from("<I", rom, offset(syms, "FourIsland"))
    return layout - rom_data.ROM_BASE + 0x0C


def spare_copy(rom, blocks):
    """Put a copy of the block data in unused space at the end of the ROM."""
    spare = len(rom) - len(blocks)
    assert spare % 2 == 0 and set(rom[spare:]) <= {0x00, 0xFF}, "no unused space at the end of the ROM"
    rom[spare:] = blocks
    return spare


def redirect(rom, elf, syms, blocks):
    # The new target holds the right bytes and the linked symbol is untouched,
    # so only the pointer itself is wrong.
    start = offset(syms, rom_data.BLOCKS_SYMBOL)
    struct.pack_into("<I", rom, layout_field(rom, syms), rom_data.ROM_BASE + spare_copy(rom, blocks))
    assert rom[start:start + len(blocks)] == blocks


def set_pointer(where, value):
    def change(rom, elf, syms, blocks):
        field = layout_field(rom, syms) if where == "map data" else offset(syms, "FourIsland")
        struct.pack_into("<I", rom, field, value(len(rom)))
    return change


def sentinels(pick):
    def change(rom, elf, syms, blocks):
        table = rom_data.source_roamer_table(rom_data.source_map_ids())
        unused = [i for i, slot in enumerate(c for row in table for c in row) if slot is None]
        assert set(unused) >= set(range(len(table) * 7 - 7, len(table) * 7)), "terminating row"
        for i in pick(unused):
            assert rom[offset(syms, "sRoamerLocations") + i] == 0xFF
            rom[offset(syms, "sRoamerLocations") + i] = 0xFE
    return change


def changed_blocks(rom, elf, syms, blocks):
    rom[offset(syms, rom_data.BLOCKS_SYMBOL)] ^= 1
    spare_copy(rom, blocks)


def missing_symbol(rom, elf, syms, blocks):
    name = rom_data.BLOCKS_SYMBOL.encode() + b"\0"
    assert elf.count(name) == 1
    elf[:] = elf.replace(name, name[:-2] + b"x\0")


def redirected_copy(field):
    """Point one layout pointer at an intact copy of the layout, so that only the
    pointer is wrong: the copy has the right size and map data pointer."""
    def change(rom, elf, syms, blocks):
        layout_id, entry, _ = rom_data.source_layout()
        layout = offset(syms, entry["name"])
        size = 0x1C  # struct MapLayout with its padding
        spare = len(rom) - size
        assert spare % 4 == 0 and set(rom[spare:]) <= {0x00, 0xFF}, "no unused space at the end of the ROM"
        rom[spare:] = rom[layout:layout + size]
        where = offset(syms, "FourIsland") if field == "header" else offset(syms, "gMapLayouts") + 4 * (layout_id - 1)
        assert struct.unpack_from("<I", rom, where)[0] == syms[entry["name"]]
        struct.pack_into("<I", rom, where, rom_data.ROM_BASE + spare)
    return change


def header_id(value):
    def change(rom, elf, syms, blocks):
        where = offset(syms, "FourIsland") + 0x12
        assert struct.unpack_from("<H", rom, where)[0] == rom_data.source_layout()[0]
        struct.pack_into("<H", rom, where, value)
    return change


def table_entry(value):
    def change(rom, elf, syms, blocks):
        layout_id, entry, _ = rom_data.source_layout()
        where = offset(syms, "gMapLayouts") + 4 * (layout_id - 1)
        assert struct.unpack_from("<I", rom, where)[0] == syms[entry["name"]]
        struct.pack_into("<I", rom, where, value(len(rom)))
    return change


def layout_size(field, value):
    def change(rom, elf, syms, blocks):
        entry = rom_data.source_layout()[1]
        where = offset(syms, entry["name"]) + {"width": 0, "height": 4}[field]
        assert struct.unpack_from("<i", rom, where)[0] == entry[field]
        struct.pack_into("<i", rom, where, value)
    return change


def intact_blocks(change):
    """Require that a layout control leaves the block data as it was."""
    def checked(rom, elf, syms, blocks):
        start = offset(syms, rom_data.BLOCKS_SYMBOL)
        assert rom[start:start + len(blocks)] == blocks
        change(rom, elf, syms, blocks)
        assert rom[start:start + len(blocks)] == blocks
    return checked


def main(roms):
    blocks = rom_data.source_four_island()[1]
    table = rom_data.source_roamer_table(rom_data.source_map_ids())
    unused = sum(slot is None for row in table for slot in row)
    end_row = sum(slot is None for row in table[:-1] for slot in row)
    roamer = r"roamer table equals source \(unused slots 0xFF\): %d slot\(s\) differ, first row \d+ slot \d is " \
             r"0xFE, expected 0xFF"
    base = rom_data.ROM_BASE
    layout_id, entry, count = rom_data.source_layout()
    slot, name = r"gMapLayouts\[%d\]" % (layout_id - 1), entry["name"]
    width, height = entry["width"], entry["height"]
    # The layout lookup line when only the header's layout pointer is wrong.
    disagrees = r"header layout pointer %s is not %s \(%s\)" % (ADDRESS, slot, ADDRESS)
    # (name, change, pattern of each FAIL line every ROM must report, in order: one
    # pattern, a tuple of them, or None for none)
    controls = [
        ("untouched", None, None),
        ("map-data pointer redirected to an intact copy, symbol bytes unchanged", redirect,
         r"map-data pointer: %s is not FourIsland_Layout_Blockdata \(%s\)" % (ADDRESS, ADDRESS)),
        ("all %d unused roamer slots 0xFE, terminating row included" % unused,
         sentinels(lambda found: found), roamer % unused),
        ("one unused roamer slot 0xFE, in the first set", sentinels(lambda found: found[:1]), roamer % 1),
        ("one unused roamer slot 0xFE, in the terminating row",
         sentinels(lambda found: found[end_row:end_row + 1]), roamer % 1),
        ("block data changed at the symbol, intact copy elsewhere", changed_blocks,
         r"block data at FourIsland_Layout_Blockdata differs from source \(first at byte 0\)"),
        ("block data symbol missing", missing_symbol,
         r"block data at FourIsland_Layout_Blockdata: the ELF has no such symbol"),
        ("map-data pointer null", set_pointer("map data", lambda size: 0),
         r"map-data pointer: 0x00000000 is not a ROM address \(.*\)"),
        ("map-data pointer just past the ROM", set_pointer("map data", lambda size: base + size),
         r"map-data pointer: %s is not a ROM address \(.*\)" % ADDRESS),
        ("map-data pointer too near the end", set_pointer("map data", lambda size: base + size - 2),
         r"map-data pointer: %s is out of bounds: %d bytes would run past the end of the ROM"
         % (ADDRESS, len(blocks))),
        ("map-data pointer odd", set_pointer("map data", lambda size: base + 0x101),
         r"map-data pointer: 0x08000101 is not 2-byte aligned"),
        ("layout pointer null", set_pointer("layout", lambda size: 0),
         (r"layout pointer: 0x00000000 is not a ROM address \(.*\)", disagrees)),
        ("layout pointer too near the end", set_pointer("layout", lambda size: base + size - 4),
         (r"layout pointer: %s is out of bounds: 26 bytes would run past the end of the ROM" % ADDRESS, disagrees)),
    ]
    controls += [(label, intact_blocks(change), pattern) for label, change, pattern in (
        ("header layout ID %d changed to %d" % (layout_id, layout_id + 1), header_id(layout_id + 1),
         r"header layout ID is %d, expected %d \(%s\)" % (layout_id + 1, layout_id, entry["id"])),
        ("header layout ID 0", header_id(0), r"header layout ID 0 is outside gMapLayouts \(1-%d\)" % count),
        ("header layout ID past the table", header_id(count + 1),
         r"header layout ID %d is outside gMapLayouts \(1-%d\)" % (count + 1, count)),
        ("gMapLayouts entry redirected to an intact layout copy", redirected_copy("table"),
         r"%s: %s is not %s \(%s\)" % (slot, ADDRESS, name, ADDRESS)),
        ("header layout pointer redirected to an intact layout copy", redirected_copy("header"), disagrees),
        ("gMapLayouts entry null", table_entry(lambda size: 0),
         r"%s: 0x00000000 is not a ROM address \(.*\)" % slot),
        ("gMapLayouts entry not 4-byte aligned", table_entry(lambda size: base + 0x102),
         r"%s: 0x08000102 is not 4-byte aligned" % slot),
        ("gMapLayouts entry too near the end", table_entry(lambda size: base + size - 4),
         r"%s: %s is out of bounds: 26 bytes would run past the end of the ROM" % (slot, ADDRESS)),
        ("layout width %d changed to %d" % (width, width - 1), layout_size("width", width - 1),
         r"%s width is %d, expected %d" % (name, width - 1, width)),
        ("layout height %d changed to %d" % (height, height - 1), layout_size("height", height - 1),
         r"%s height is %d, expected %d" % (name, height - 1, height)),
    )]

    files = [roms / f"{name}.{kind}" for name in rom_data.NAMES for kind in ("gba", "elf")]
    before = [hashlib.sha256(p.read_bytes()).hexdigest() for p in files]
    passed = 0
    for label, change, pattern in controls:
        with tempfile.TemporaryDirectory() as temporary:
            copy = Path(temporary)
            for path in files:
                shutil.copy(path, copy / path.name)
            for name in rom_data.NAMES if change else []:
                gba, elf_path = copy / f"{name}.gba", copy / f"{name}.elf"
                rom, elf = bytearray(gba.read_bytes()), bytearray(elf_path.read_bytes())
                change(rom, elf, rom_data.symbols(elf_path), blocks)
                gba.write_bytes(rom)
                elf_path.write_bytes(elf)
            done = subprocess.run([sys.executable, "-I", "-B", str(CHECKER), str(copy)],
                                  capture_output=True, text=True)
        lines = done.stdout.splitlines()
        oks = sum(line.startswith("  ok   ") for line in lines)
        fails, per_rom = [], {}
        for line in lines:
            if line.split(" ")[0] in rom_data.NAMES:
                current = per_rom.setdefault(line.split(" ")[0], [])
            elif line.startswith("  FAIL "):
                fails.append(line[7:])
                current.append(line[7:])
        patterns = () if pattern is None else (pattern,) if isinstance(pattern, str) else pattern
        wanted = len(patterns) * len(rom_data.NAMES)
        good = (not done.stderr and done.returncode == bool(wanted) and f"failures: {wanted}" in lines
                and len(fails) == wanted and oks == CHECKS * len(rom_data.NAMES) - wanted
                and sorted(per_rom) == sorted(rom_data.NAMES)
                and all(len(found) == len(patterns) and all(map(re.fullmatch, patterns, found))
                        for found in per_rom.values()))
        passed += good
        print("%s %s: exit %d, %d ok, %d FAIL" % ("ok  " if good else "FAIL", label, done.returncode, oks, len(fails)))
        for line in sorted(set(fails)):
            print("       " + line)
        if not good:
            print(done.stdout + done.stderr)
    unchanged = before == [hashlib.sha256(p.read_bytes()).hexdigest() for p in files]
    print("source ROM/ELF files unchanged:", unchanged)
    print("rom data controls: %d/%d as required" % (passed, len(controls)))
    return passed != len(controls) or not unchanged


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    sys.exit(main(Path(sys.argv[1])))
