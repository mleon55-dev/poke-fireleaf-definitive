#!/usr/bin/env python3
"""Opening "PRESENTS" text and Pokedex category line, per ROM, in mGBA 0.11.

Build each ROM and its ELF first (make compare_firered, compare_firered_rev1,
compare_leafgreen, compare_leafgreen_rev1, fireleafdefinitive_firered,
fireleafdefinitive_leafgreen). Every run uses a fresh folder with no save file
and a private portable mGBA copy under build/textverify/mgba.

Expected: English 1.0 shows no "PRESENTS" under the GAME FREAK logo and cuts a
caught species' category at the first space. 1.1 and both Definitive builds show
both in full. A run passes when a ROM behaves as its revision should, so the 1.0
results demonstrate that the check detects the difference.
"""
import argparse
import re
import shutil
import subprocess
import sys
import struct
import time
import zlib
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
sys.path.insert(0, str(HERE.parent / "roamer"))
from run import autorun_entry, build_stub, read_log, tool  # noqa: E402

ROMS = {
    "pokefirered": False, "pokefirered_rev1": True,
    "pokeleafgreen": False, "pokeleafgreen_rev1": True,
    "pokefireleafdefinitive_firered": True, "pokefireleafdefinitive_leafgreen": True,
}
SYMBOLS = """gMain gTasks gPaletteFade CB2_Overworld FlagSet EnableNationalPokedex GetSetPokedexFlag
Task_StartMenuHandleInput ListMenuDummyTask Task_DexScreen_NumericalOrder Task_DexScreen_ShowMonPage
DexScreen_AddTextPrinterParameterized""".split()
# name: (national number, category). BULBASAUR is the one-word control.
CASES = {"BULBASAUR": (1, "SEED"), "SQUIRTLE": (7, "TINY TURTLE"), "PIDGEY": (16, "TINY BIRD")}
# Screen rectangle of the two "PRESENTS" sprites (centres x=104 and 136, y=108).
PRESENTS_BOX = (88, 104, 152, 112)
# Rectangle of the "GAME FREAK" lettering above it.
NAME_BOX = (48, 80, 192, 96)


def charmap():
    table = {}
    for line in (REPO / "charmap.txt").read_text(encoding="utf-8").splitlines():
        match = re.match(r"'(.|\\')'\s*=\s*([0-9A-F]{2})\s*(@.*)?$", line)
        if match:
            table.setdefault(int(match.group(2), 16), match.group(1).replace("\\'", "'"))
    return table


def decode(hexstring, table):
    return "".join(table.get(b, "?") for b in bytes.fromhex(hexstring))


def symbols(args, rom):
    listing = subprocess.run([tool(args, "nm"), str(REPO / f"{rom}.elf")], check=True,
                             capture_output=True, text=True).stdout
    found = {p[2]: int(p[0], 16) for p in (l.split() for l in listing.splitlines())
             if len(p) == 3 and p[2] in SYMBOLS}
    missing = set(SYMBOLS) - set(found)
    if missing:
        sys.exit(f"{rom}.elf is missing symbols: {sorted(missing)}")
    return found


def emulate(args, work, rom, kind, cfg):
    folder = work / f"{rom}-{kind}"
    shutil.rmtree(folder, ignore_errors=True)
    folder.mkdir(parents=True)
    path = Path(shutil.copy(REPO / f"{rom}.gba", folder))
    log, script = folder / "run.log", folder / "autorun.lua"
    head = f"local CFG = {{log=[[{log}]], dir=[[{folder.as_posix()}]], {cfg}}}\n"
    script.write_text(head + (HERE / f"{kind}_test.lua").read_text())
    (args.mgba.parent / "qt.ini").write_text(autorun_entry(script))
    command = [str(args.mgba)]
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
    return folder, read_log(log)


def pixels(path):
    """Rows of RGB tuples from an 8-bit, non-interlaced PNG (mGBA's screenshots)."""
    data, at, idat = path.read_bytes(), 8, b""
    while at < len(data):
        size, kind = struct.unpack_from(">I4s", data, at)
        body = data[at + 8:at + 8 + size]
        if kind == b"IHDR":
            width, height, depth, colour, _, _, interlace = struct.unpack(">IIBBBBB", body)
        elif kind == b"IDAT":
            idat += body
        at += size + 12
    if depth != 8 or colour not in (2, 6) or interlace:
        sys.exit(f"{path}: unsupported PNG format {depth}/{colour}/{interlace}")
    step = 3 if colour == 2 else 4
    raw, stride, rows = zlib.decompress(idat), width * step, []
    previous = bytearray(stride)
    for y in range(height):
        kind, line = raw[y * (stride + 1)], bytearray(raw[y * (stride + 1) + 1:(y + 1) * (stride + 1)])
        for i in range(stride):
            a = line[i - step] if i >= step else 0
            b, c = previous[i], previous[i - step] if i >= step else 0
            if kind == 1:
                line[i] = (line[i] + a) & 255
            elif kind == 2:
                line[i] = (line[i] + b) & 255
            elif kind == 3:
                line[i] = (line[i] + (a + b) // 2) & 255
            elif kind == 4:
                p = a + b - c
                pa, pb, pc = abs(p - a), abs(p - b), abs(p - c)
                line[i] = (line[i] + (a if pa <= pb and pa <= pc else b if pb <= pc else c)) & 255
        rows.append([tuple(line[x * step:x * step + 3]) for x in range(width)])
        previous = line
    return rows


def lit(image, box):
    """Pixels clearly brighter than the navy background."""
    left, top, right, bottom = box
    return sum(1 for row in image[top:bottom] for p in row[left:right] if sum(p) > 200)


def opening(folder):
    """The logo frame with the most lettering: (presents, name, path)."""
    frames = []
    for path in sorted(folder.glob("frame-*.png")):
        image = pixels(path)
        # Only the logo scene has this flat navy band; later grass scenes do not.
        navy = all(60 < sum(p) < 200 and p[2] > p[0] for p in (image[40][4], image[120][4], image[120][235]))
        if navy and lit(image, NAME_BOX) > 150:
            frames.append((lit(image, PRESENTS_BOX), lit(image, NAME_BOX), path))
    if not frames:
        return None
    return max(frames, key=lambda f: (f[0], f[1]))


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--mgba-source", default=r"C:\mGBA-0.11.0")
    parser.add_argument("--msys", default=r"C:\msys64")
    parser.add_argument("--workdir", default=str(REPO / "build" / "textverify"))
    parser.add_argument("--roms", nargs="+", default=list(ROMS), choices=list(ROMS))
    parser.add_argument("--timeout", type=int, default=600, help="seconds per mGBA run")
    args = parser.parse_args()

    work = Path(args.workdir).resolve()
    work.mkdir(parents=True, exist_ok=True)
    if not (work / "mgba" / "mGBA.exe").exists():
        shutil.copytree(args.mgba_source, work / "mgba", dirs_exist_ok=True)
    (work / "mgba" / "portable.ini").touch()
    args.mgba = work / "mgba" / "mGBA.exe"

    stub = ",".join(map(str, build_stub(args, work)))
    table = charmap()
    flags = (REPO / "include/constants/flags.h").read_text(encoding="utf-8")
    base = int(re.search(r"#define SYS_FLAGS\s.*// (0x[0-9A-Fa-f]+)", flags).group(1), 16)
    dex = base + int(re.search(r"FLAG_SYS_POKEDEX_GET\s+\(SYS_FLAGS \+ (0x[0-9A-Fa-f]+)\)", flags).group(1), 16)

    failed = 0
    for rom in args.roms:
        full = ROMS[rom]
        folder, result = emulate(args, work, rom, "opening", "")
        found = opening(folder) if "done" in result else None
        if found is None:
            print(f"{rom} opening FAIL: no GAME FREAK frame (see {folder})", flush=True)
            failed += 1
        else:
            pixels, _, frame = found
            ok = (pixels > 20) == full
            failed += not ok
            print(f"{rom} opening presents_pixels={pixels} frame={frame.name} "
                  f"{'PASS' if ok else 'FAIL'}", flush=True)

        sym = symbols(args, rom)
        species = ",".join(f"{{name='{n}',species={v[0]}}}" for n, v in CASES.items())
        symtable = ",".join(f"{k}={v}" for k, v in sym.items())
        cfg = f"stub={{{stub}}}, sym={{{symtable}}}, species={{{species}}}, dexFlag={dex}"
        folder, result = emulate(args, work, rom, "pokedex", cfg)
        if "error" in result or "done" not in result:
            print(f"{rom} pokedex FAIL: {result.get('error', 'did not finish')} (see {folder})", flush=True)
            failed += 1
            continue
        for name, (_, category) in CASES.items():
            strings = [decode(s, table) for s in result[name].split(",") if s]
            # The category is printed immediately before the "POKéMON" suffix.
            suffix = next((i for i, s in enumerate(strings) if s.strip() == "POKéMON"), None)
            got = strings[suffix - 1] if suffix else None
            wanted = category if full else category.split(" ")[0]
            ok = got == wanted
            failed += not ok
            print(f"{rom} pokedex {name} category={got!r} wanted={wanted!r} "
                  f"{'PASS' if ok else 'FAIL'}", flush=True)
    sys.exit(f"{failed} case(s) failed" if failed else 0)


if __name__ == "__main__":
    main()
