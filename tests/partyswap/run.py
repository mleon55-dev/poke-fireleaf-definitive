#!/usr/bin/env python3
"""Party reorder buffer test: stock FireRed 1.1 (control) against EarthBrown.

Build both first (make compare_firered_rev1; make fireleafdefinitive). Each ROM starts a
new game with no save file, so no existing save is read or written. Three
different Pokemon are given, then the party menu is opened from the start menu
and SWITCH is used with button presses, keeping the menu open.

After every swap the three 100-byte records must be in the expected order, and
the heap is measured once the menu is idle again. EarthBrown must stay at the
heap use it had before the first swap. Stock is expected to keep both slide
animation buffers from every swap. Cancelled swaps must change neither order nor
heap, and the order must survive closing and reopening the menu. No DMA request
may read from either buffer.

Returning to the field resets the whole heap, on both ROMs. The leak therefore
only shows while the party menu stays open, which is where it is measured.

To run an older EarthBrown build, keep its .gba and .elf in a folder and pass
its path without extension, e.g. --roms build/partyswap-test/prefix/pokefireleafdefinitive_firered
"""
import argparse
import shutil
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
sys.path.insert(0, str(HERE.parent / "roamer"))
from run import autorun_entry, build_stub, read_log, tool  # noqa: E402

SYMBOLS = """CB2_Overworld CB2_UpdatePartyMenu gMain gTasks gHeap gPartyMenu gPlayerParty gPlayerPartyCount
sLockFieldControls gDma3Requests sSlot1TilemapBuffer sSlot2TilemapBuffer Free RequestDma3Copy
Task_StartMenuHandleInput Task_HandleChooseMonInput Task_HandleSelectionMenuInput
ZeroPlayerPartyMons ScriptGiveMon FlagSet""".split()

# Tilemap bytes of the party boxes: slot 0 is 10x7 tiles, slots 1-5 are 18x3.
SLOT_BYTES = (10 * 7 * 2, 18 * 3 * 2, 18 * 3 * 2)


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


def fields(text):
    return dict(part.split(":", 1) for part in text.split(","))


def judge(kind, result, swaps):
    """Problems found, and a summary of the memory results."""
    total = swaps + 1  # one more after reopening
    base = int(result["party_before_heap"])
    base_blocks = int(result["party_before_blocks"])
    leaked, leaked_blocks, problems = 0, 0, []
    for n in range(1, total + 1):
        swap = fields(result[f"swap{n}"])
        first, second = map(int, swap["slots"].split("-"))
        if n == total:
            # Returning to the field reset the heap, so only this swap counts.
            leaked, leaked_blocks = 0, 0
        if kind == "stock":
            leaked += SLOT_BYTES[first] + SLOT_BYTES[second]
            leaked_blocks += 2
        wanted = (base + leaked, base_blocks + leaked_blocks, 0 if kind == "stock" else 2)
        got = (int(swap["heap"]), int(swap["blocks"]), int(swap["releases"]))
        if got != wanted:
            problems.append(f"swap {n}: heap/blocks/releases {got}, wanted {wanted}")
        if int(swap["dma_requests"]) == 0:
            problems.append(f"swap {n}: the DMA probe saw no request")
    for n in range(1, 7):
        cancel = fields(result[f"cancel{n}"])
        if cancel["heap_delta"] != "0" or cancel["blocks_delta"] != "0":
            problems.append(f"cancel {n} ({cancel['how']}) changed the heap by {cancel['heap_delta']}")

    field = int(result["field_before_heap"])
    wanted = {
        "swaps": total,
        "cancels": 6,
        "releases": 0 if kind == "stock" else 2 * total,
        "release_checks": 0 if kind == "stock" else 2 * total,
        "dma_bytes_from_buffers": 0,
        "field_after_heap": field,
        "field_end_heap": field,
        "party_reopened_heap": base,
    }
    problems += [f"{k}={result.get(k)} wanted {v}" for k, v in wanted.items() if result.get(k) != str(v)]

    after = int(result["party_after_heap"])
    detail = (f"swaps={result['swaps']} party_heap={base}->{after} (+{after - base} bytes, "
              f"+{int(result['party_after_blocks']) - base_blocks} blocks after {swaps}) "
              f"field_heap={field}->{result['field_end_heap']} releases={result['releases']} "
              f"dma_requests={result['dma_requests']} dma_bytes_from_buffers={result['dma_bytes_from_buffers']}")
    return problems, detail


def run(args, work, rom, stub):
    kind = "fireleafdefinitive" if Path(rom).name == "pokefireleafdefinitive_firered" else "stock"
    folder = work / rom.replace("/", "_").replace("\\", "_")
    shutil.rmtree(folder, ignore_errors=True)
    folder.mkdir()
    path = Path(shutil.copy(REPO / f"{rom}.gba", folder))
    log, script = folder / "run.log", work / "autorun.lua"
    table = ",".join(f"{k}={v}" for k, v in symbols(args, rom).items())
    cfg = (f"local CFG = {{swaps={args.swaps}, log=[[{log}]], dir=[[{folder.as_posix()}]], "
           f"stub={{{','.join(map(str, stub))}}}, sym={{{table}}}}}\n")
    script.write_text(cfg + (HERE / "party_swap_test.lua").read_text())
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
    return judge(kind, result, args.swaps)


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--mgba", default=r"C:\mGBA-0.11.0\mGBA.exe")
    parser.add_argument("--msys", default=r"C:\msys64")
    parser.add_argument("--workdir", default=str(REPO / "build" / "partyswap-test"),
                        help="must be outside %%TEMP%%, or mGBA stops on a warning dialog")
    parser.add_argument("--roms", nargs="+", default=["pokefirered_rev1", "pokefireleafdefinitive_firered"])
    parser.add_argument("--swaps", type=int, default=30,
                        help="swaps with the menu open; stock leaks each, so keep this small")
    parser.add_argument("--timeout", type=int, default=600, help="seconds per mGBA run")
    args = parser.parse_args()
    if args.swaps < 3:
        parser.error("--swaps must be at least 3")

    work = Path(args.workdir)
    work.mkdir(parents=True, exist_ok=True)
    stub = build_stub(args, work)
    failed = 0
    for rom in args.roms:
        problems, detail = run(args, work, rom, stub)
        failed += bool(problems)
        more = f" (+{len(problems) - 4} more)" if len(problems) > 4 else ""
        verdict = "FAIL: " + "; ".join(problems[:4]) + more if problems else "PASS"
        print(f"{rom}  {detail}  {verdict}", flush=True)
    sys.exit(f"{failed} case(s) failed" if failed else 0)


if __name__ == "__main__":
    main()
