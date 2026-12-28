#!/usr/bin/env python3
"""Evolution move-learning blackout test: stock FireRed 1.1 against EarthBrown.

Build both first (make compare_firered_rev1; make fireleafdefinitive). Each case starts a
new game with no save file, so no existing save is read or written. A level 9
Metapod with four moves is given a Rare Candy from the Bag; it evolves and
Butterfree tries to learn Confusion.

The trigger is A and B newly pressed on the same frame at "Delete a move to make
room for CONFUSION?" with YES highlighted. Stock starts A's fade to black, then
B moves on to "Stop learning?" behind the black screen.

Every screenshot is decoded and checked. EarthBrown must render every prompt and
screen, take input on it, and end with the expected moves. Stock is expected to
be black from the trigger until the next screen reload.

To run an older EarthBrown build, keep its .gba and .elf in a folder and pass
its path without extension, e.g. --roms build/evolearn-test/prefix/pokefireleafdefinitive_firered
"""
import argparse
import shutil
import struct
import subprocess
import sys
import time
import zlib
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
sys.path.insert(0, str(HERE.parent / "roamer"))
from run import autorun_entry, build_stub, read_log, tool  # noqa: E402

SYMBOLS = """CB2_Overworld CB2_BagMenuRun CB2_UpdatePartyMenu CB2_EvolutionSceneUpdate
CB2_RunPokemonSummaryScreen gMain gTasks gPlayerParty gBattleCommunication sLockFieldControls
sMoveSelectionCursorPos Task_BagMenu_HandleInput Task_HandleChooseMonInput Task_StartMenuHandleInput
Task_EvolutionScene ZeroPlayerPartyMons ScriptGiveMon SetMonMoveSlot AddBagItem FlagSet GetMonData3""".split()

TACKLE, STRING_SHOT, HARDEN, GROWL, CONFUSION = 33, 81, 106, 45, 93
METAPOD, BUTTERFREE = 11, 12
KEPT = f"{TACKLE},{STRING_SHOT},{HARDEN},{GROWL}"
REPLACED = f"{CONFUSION},{STRING_SHOT},{HARDEN},{GROWL}"

# scenario: (species, moves) after the run
EXPECT = {
    "ab-replace": (BUTTERFREE, REPLACED),
    "ab-decline": (BUTTERFREE, KEPT),
    "ab-on-stop": (BUTTERFREE, KEPT),
    "b-then-a": (BUTTERFREE, KEPT),
    "a-then-b": (BUTTERFREE, KEPT),
    "a-replace": (BUTTERFREE, REPLACED),
    "b-decline": (BUTTERFREE, KEPT),
    "cancel": (METAPOD, KEPT),
}

# Screenshots that stock renders black, by scenario.
STOCK_BLACK = {
    "ab-replace": {"stop", "stop-late", "stop-down", "stop-up", "delete-again"},
    "ab-decline": {"stop", "stop-late", "stop-down", "stop-up"},
}


def symbols(args, rom):
    text = subprocess.run([tool(args, "nm"), str(REPO / f"{rom}.elf")], check=True,
                          capture_output=True, text=True).stdout
    found = {}
    for parts in (line.split() for line in text.splitlines()):
        if len(parts) == 3 and parts[2] in SYMBOLS:
            if parts[2] in found:
                sys.exit(f"{rom}.elf has two symbols named {parts[2]}")
            found[parts[2]] = int(parts[0], 16)
    missing = set(SYMBOLS) - set(found)
    if missing:
        sys.exit(f"{rom}.elf is missing symbols: {sorted(missing)}")
    return found


def read_png(path):
    """Rows of (r, g, b) pixels from an 8-bit RGB or RGBA PNG."""
    data = path.read_bytes()
    if data[:8] != b"\x89PNG\r\n\x1a\n":
        raise ValueError(f"{path.name} is not a PNG")
    offset, idat = 8, b""
    while offset < len(data):
        length, kind = struct.unpack(">I4s", data[offset:offset + 8])
        chunk = data[offset + 8:offset + 8 + length]
        if kind == b"IHDR":
            width, height, depth, colour, _, _, interlace = struct.unpack(">IIBBBBB", chunk)
            if depth != 8 or colour not in (2, 6) or interlace:
                raise ValueError(f"{path.name}: unsupported PNG format")
        elif kind == b"IDAT":
            idat += chunk
        offset += 12 + length
    raw = zlib.decompress(idat)
    size = 3 if colour == 2 else 4
    stride = width * size
    previous, rows = bytearray(stride), []
    for y in range(height):
        start = y * (stride + 1)
        mode, line = raw[start], bytearray(raw[start + 1:start + 1 + stride])
        for i in range(stride):
            left = line[i - size] if i >= size else 0
            up = previous[i]
            corner = previous[i - size] if i >= size else 0
            if mode == 1:
                line[i] = (line[i] + left) & 255
            elif mode == 2:
                line[i] = (line[i] + up) & 255
            elif mode == 3:
                line[i] = (line[i] + (left + up) // 2) & 255
            elif mode == 4:
                guess = left + up - corner
                pa, pb, pc = abs(guess - left), abs(guess - up), abs(guess - corner)
                line[i] = (line[i] + (left if pa <= pb and pa <= pc else up if pb <= pc else corner)) & 255
        previous = line
        rows.append([tuple(line[x:x + 3]) for x in range(0, stride, size)])
    return rows


def lit(rows, box=(0, 0, 240, 160)):
    """Fraction of the box's pixels that are not close to black."""
    left, top, right, bottom = box
    pixels = [p for row in rows[top:bottom] for p in row[left:right]]
    return sum(max(p) > 40 for p in pixels) / len(pixels)


MESSAGE_BOX = (0, 112, 240, 160)
YES_NO_BOX = (184, 72, 232, 104)


def is_visible(label, rows):
    if lit(rows) < 0.2:
        return False
    # A prompt also needs its question and its Yes/No box.
    if label.startswith(("delete", "stop")):
        return lit(rows, MESSAGE_BOX) > 0.5 and lit(rows, YES_NO_BOX) > 0.5
    return True


def judge(kind, scenario, result, folder):
    problems = []
    shots = {k[len("shot_"):]: v for k, v in result.items() if k.startswith("shot_")}
    images = {label: read_png(folder / name) for label, name in shots.items()}
    black = STOCK_BLACK.get(scenario, set()) if kind == "stock" else set()

    for label, rows in images.items():
        if label in black:
            if lit(rows) > 0.01:
                problems.append(f"{label}: stock was expected to be black, {lit(rows):.0%} lit")
        elif not is_visible(label, rows):
            problems.append(f"BLACKOUT at {label} ({lit(rows):.0%} of the screen lit)")
    problems += [f"no {label} screenshot" for label in black - set(images)]

    # Every cursor check: DOWN then UP, in memory and in the rendered frame.
    for key in [k for k in result if k.endswith("_down")]:
        name = key[:-len("_down")]
        if result[key] != "1" or result.get(f"{name}_up") != "0":
            problems.append(f"{name} cursor did not follow DOWN/UP: {result[key]}/{result.get(name + '_up')}")
        before = "select" if name == "select" else f"{name}-up"
        down = f"{name}-down"
        if down not in black and before in images and images[down] == images[before]:
            problems.append(f"{name} cursor did not move on screen")

    species, moves = EXPECT[scenario]
    wanted = {
        "before_species": str(METAPOD), "before_level": "9", "before_moves": KEPT,
        "after_species": str(species), "after_level": "10", "after_moves": moves,
        "bag_input_task": "1", "start_reopens": "1",
    }
    if "stop_still_waiting" in result:
        wanted["stop_still_waiting"] = "1"
    if scenario == "cancel":
        wanted["cancel_seen"] = "1"
    problems += [f"{k}={result.get(k)} wanted {v}" for k, v in wanted.items() if result.get(k) != v]

    before_pp, after_pp = result["before_pp"].split(","), result["after_pp"].split(",")
    if moves == KEPT and after_pp != before_pp:
        problems.append(f"PP changed without a move change: {result['after_pp']}")
    if moves == REPLACED and (after_pp[1:] != before_pp[1:] or after_pp[0] != "25"):
        problems.append(f"unexpected PP after replacement: {result['after_pp']}")

    latency = " ".join(f"{k[:-len('_latency')]}={v}f" for k, v in result.items() if k.endswith("_latency"))
    stop = f" stop_screen_lit={lit(images['stop-late']):.0%}" if "stop-late" in images else ""
    detail = f"species={result['after_species']} moves={result['after_moves']} {latency}{stop}"
    return problems, detail


def run(args, work, rom, scenario, stub):
    kind = "fireleafdefinitive" if Path(rom).name == "pokefireleafdefinitive_firered" else "stock"
    folder = work / f"{rom.replace('/', '_').replace(chr(92), '_')}-{scenario}"
    shutil.rmtree(folder, ignore_errors=True)
    folder.mkdir()
    path = Path(shutil.copy(REPO / f"{rom}.gba", folder))
    log, script = folder / "run.log", work / "autorun.lua"
    table = ",".join(f"{k}={v}" for k, v in symbols(args, rom).items())
    cfg = (f"local CFG = {{scenario='{scenario}', log=[[{log}]], dir=[[{folder.as_posix()}]], "
           f"stub={{{','.join(map(str, stub))}}}, sym={{{table}}}}}\n")
    script.write_text(cfg + (HERE / "evolearn_test.lua").read_text())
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
    result = read_log(log)
    if "error" in result or "done" not in result:
        reason = result.get("error") or ("script ran but did not finish" if result else "script never ran")
        return [f"{reason} (see {log})"], ""
    return judge(kind, scenario, result, folder)


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--mgba", default=r"C:\mGBA-0.11.0\mGBA.exe")
    parser.add_argument("--msys", default=r"C:\msys64")
    parser.add_argument("--workdir", default=str(REPO / "build" / "evolearn-test"),
                        help="must be outside %%TEMP%%, or mGBA stops on a warning dialog")
    parser.add_argument("--roms", nargs="+", default=["pokefirered_rev1", "pokefireleafdefinitive_firered"])
    parser.add_argument("--scenarios", nargs="+", default=list(EXPECT), choices=list(EXPECT))
    parser.add_argument("--timeout", type=int, default=300, help="seconds per mGBA run")
    args = parser.parse_args()

    work = Path(args.workdir)
    work.mkdir(parents=True, exist_ok=True)
    stub = build_stub(args, work)
    failed = 0
    for rom in args.roms:
        for scenario in args.scenarios:
            try:
                problems, detail = run(args, work, rom, scenario, stub)
            except (OSError, ValueError, KeyError) as error:
                problems, detail = [repr(error)], ""
            failed += bool(problems)
            more = f" (+{len(problems) - 6} more)" if len(problems) > 6 else ""
            verdict = "FAIL: " + "; ".join(problems[:6]) + more if problems else "PASS"
            print(f"{rom}  {scenario:<11} {detail}  {verdict}", flush=True)
    sys.exit(f"{failed} case(s) failed" if failed else 0)


if __name__ == "__main__":
    main()
