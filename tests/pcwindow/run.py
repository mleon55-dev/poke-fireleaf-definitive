#!/usr/bin/env python3
"""PC storage menu window test: stock FireRed 1.1 (control) against EarthBrown.

Build both first (make compare_firered_rev1; make fireleafdefinitive). Each ROM starts a
new game with no save file, so no existing save is read or written. The player
opens the PC in Viridian's Pokemon Center with button presses and dismisses the
storage menu with B, then with SEE YA!, many times. EarthBrown must release the
window exactly once each time and return to the starting window and heap use.
A breakpoint on RemoveWindow checks that no pending DMA request still reads
from the storage window's tile buffer when it is freed.
Stock is expected to keep one more window per visit.

EarthBrown also goes into each of the four storage screens and the player's PC
and back.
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

SYMBOLS = """CB2_Overworld CB2_PokeStorage gMain gTasks gWindows gHeap gSaveBlock1Ptr sLockFieldControls
sGlobalScriptContextStatus Task_PCMainMenu Task_MultichoiceMenu_HandleInput RemoveWindow
gDma3Requests ZeroPlayerPartyMons ScriptGiveMon FlagSet SetWarpDestination DoWarp MapGridGetMetatileBehaviorAt""".split()
PLAYER_MENU = "Task_TopMenuHandleInput"


def symbols(args, rom):
    text = subprocess.run([tool(args, "nm"), "-n", str(REPO / f"{rom}.elf")], check=True,
                          capture_output=True, text=True).stdout
    found, player_pc = {}, False
    for parts in (line.split() for line in text.splitlines()):
        if len(parts) != 3:
            continue
        address, name = int(parts[0], 16), parts[2]
        # Two files have a static of this name; the player's PC one follows this.
        player_pc = player_pc or name == "Task_DrawPlayerPcTopMenu"
        if name == PLAYER_MENU and player_pc and "Task_PlayerPcTopMenu" not in found:
            found["Task_PlayerPcTopMenu"] = address
        elif name in SYMBOLS:
            found[name] = address
    missing = set(SYMBOLS + ["Task_PlayerPcTopMenu"]) - set(found)
    if missing:
        sys.exit(f"{rom}.elf is missing symbols: {sorted(missing)}")
    return found


def run(args, work, rom, stub):
    kind = "fireleafdefinitive" if rom == "pokefireleafdefinitive_firered" else "stock"
    folder = work / rom
    shutil.rmtree(folder, ignore_errors=True)
    folder.mkdir()
    path = Path(shutil.copy(REPO / f"{rom}.gba", folder))
    log, script = folder / "run.log", work / "autorun.lua"
    cycles = args.cycles if kind == "fireleafdefinitive" else args.control_cycles
    table = ",".join(f"{k}={v}" for k, v in symbols(args, rom).items())
    cfg = (f"local CFG = {{kind='{kind}', cycles={cycles}, log=[[{log}]], dir=[[{folder.as_posix()}]], "
           f"stub={{{','.join(map(str, stub))}}}, sym={{{table}}}}}\n")
    script.write_text(cfg + (HERE / "pc_window_test.lua").read_text())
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
        return [f"{reason} (see {log})"], result

    wanted = {"b_cycles": cycles, "exit_cycles": cycles,
              "extra_windows_after_cycles": 2 * cycles if kind == "stock" else 0}
    if kind == "fireleafdefinitive":
        # Every dismissal: the cycles, four box round trips, two reopenings.
        wanted |= {"extra_heap_after_cycles": 0, "reopened": 1, "dma_checks": 2 * cycles + 6}
    return [f"{k}={result.get(k)} wanted {v}" for k, v in wanted.items() if result.get(k) != str(v)], result


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--mgba", default=r"C:\mGBA-0.11.0\mGBA.exe")
    parser.add_argument("--msys", default=r"C:\msys64")
    parser.add_argument("--workdir", default=str(REPO / "build" / "pcwindow-test"),
                        help="must be outside %%TEMP%%, or mGBA stops on a warning dialog")
    parser.add_argument("--roms", nargs="+", default=["pokefirered_rev1", "pokefireleafdefinitive_firered"])
    parser.add_argument("--cycles", type=int, default=40,
                        help="EarthBrown visits per dismissal method; more than the 32 window slots")
    parser.add_argument("--control-cycles", type=int, default=5,
                        help="stock visits per method; each leaks, so keep this small")
    parser.add_argument("--timeout", type=int, default=600, help="seconds per mGBA run")
    args = parser.parse_args()

    work = Path(args.workdir)
    work.mkdir(parents=True, exist_ok=True)
    stub = build_stub(args, work)
    failed = 0
    for rom in args.roms:
        problems, result = run(args, work, rom, stub)
        failed += bool(problems)
        detail = " ".join(f"{k}={result.get(k)}" for k in
                          ("b_cycles", "exit_cycles", "extra_windows_after_cycles", "extra_heap_after_cycles", "dma_checks"))
        print(f"{rom:<18} {detail}  {'FAIL: ' + '; '.join(problems) if problems else 'PASS'}", flush=True)
    sys.exit(f"{failed} case(s) failed" if failed else 0)


if __name__ == "__main__":
    main()
