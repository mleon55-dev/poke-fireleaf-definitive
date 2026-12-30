#!/usr/bin/env python3
"""Read BattleScript_StickyHoldActivates out of built ROMs and require its shape.

Each command is named by looking its opcode up in the ROM's own command table,
so nothing rests on the source or the macros except the command lengths.

  --retail     the Sticky Hold message, then move end
  --unguarded  an unconditional faint step (the Definitive fix before the link check)
  --guarded    a jump to move end when BATTLE_TYPE_LINK is set, else the faint step

Each ROM needs its .elf beside it.
"""
import argparse
import struct
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "roamer"))
from run import tool  # noqa: E402

LENGTHS = {"Cmd_pause": 3, "Cmd_printstring": 3, "Cmd_waitmessage": 3, "Cmd_jumpifword": 14,
           "Cmd_tryfaintmon": 7, "Cmd_goto": 5}
CMP_COMMON_BITS, BATTLE_TYPE_LINK, BS_TARGET = 4, 1 << 1, 0


def check(args, kind, rom):
    text = subprocess.run([tool(args, "nm"), str(rom.with_suffix(".elf"))], check=True,
                          capture_output=True, text=True).stdout
    symbols, names = {}, {}
    for parts in (line.split() for line in text.splitlines()):
        if len(parts) == 3:
            symbols[parts[2]] = int(parts[0], 16)
            if parts[2].startswith("Cmd_"):
                names[int(parts[0], 16)] = parts[2]
    data = rom.read_bytes()

    def word(address):
        return struct.unpack_from("<I", data, address - 0x08000000)[0]

    script = address = symbols["BattleScript_StickyHoldActivates"]
    move_end, flags = symbols["BattleScript_MoveEnd"], symbols["gBattleTypeFlags"]
    commands = []
    while not commands or commands[-1] not in ("goto move end", "goto elsewhere"):
        at = address - 0x08000000
        handler = names.get(word(symbols["gBattleScriptingCommandsTable"] + 4 * data[at]) & ~1, "?")
        if handler not in LENGTHS:
            sys.exit(f"{rom}: unexpected command {handler} at {address:#010x}")
        if handler == "Cmd_jumpifword":
            compare, memory, value, target = struct.unpack_from("<BIII", data, at + 1)
            assert (compare, memory, value, target) == (CMP_COMMON_BITS, flags, BATTLE_TYPE_LINK, move_end), (
                f"{rom}: jumpifword {compare}, {memory:#x}, {value:#x}, {target:#x}")
            shown = "if BATTLE_TYPE_LINK goto move end"
        elif handler == "Cmd_tryfaintmon":
            assert data[at + 1:at + 7] == bytes([BS_TARGET, 0, 0, 0, 0, 0]), f"{rom}: not tryfaintmon BS_TARGET"
            shown = "tryfaintmon BS_TARGET"
        elif handler == "Cmd_goto":
            shown = "goto move end" if word(address + 1) == move_end else "goto elsewhere"
        else:
            shown = handler[4:]
        commands.append(shown)
        address += LENGTHS[handler]

    message = ["pause", "printstring", "waitmessage"]
    wanted = {"retail": message,
              "unguarded": message + ["tryfaintmon BS_TARGET"],
              "guarded": message + ["if BATTLE_TYPE_LINK goto move end", "tryfaintmon BS_TARGET"]}[kind]
    good = commands == wanted + ["goto move end"]
    print(f"{'PASS' if good else 'FAIL'} {kind:<9} {rom.name} script {script:#010x}, move end {move_end:#010x}: "
          + "; ".join(commands))
    return good


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--msys", default=r"C:\msys64")
    for kind in ("retail", "unguarded", "guarded"):
        parser.add_argument(f"--{kind}", nargs="+", type=Path, default=[])
    args = parser.parse_args()
    results = [check(args, kind, rom) for kind in ("retail", "unguarded", "guarded") for rom in getattr(args, kind)]
    if not results:
        parser.error("name at least one ROM")
    print(f"{sum(results)}/{len(results)} ROMs as expected")
    sys.exit(0 if all(results) else 1)


if __name__ == "__main__":
    main()
