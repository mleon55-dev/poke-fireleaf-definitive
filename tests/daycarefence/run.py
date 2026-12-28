#!/usr/bin/env python3
"""Four Island Day Care fence: stock FireRed 1.1 and pre-fix EarthBrown against
EarthBrown.

The pen beside the Day Care has one way in, the tile the Day Care Man stands on.
With an Egg waiting, a map load steps him one tile south. A player on that tile
or behind it then has no way out. No in-game warp lands there, so the "trap" and
"sweep" phases reach that state by loading the map with a game function. Every
other phase uses button input, and all saves are made from the Start menu by the
game itself. Each build starts a new game with no save file.

Build both first (make compare_firered_rev1; make fireleafdefinitive). To compare with
the build from before the fix, keep its .gba and .elf in a folder and pass its
path without extension with --prefix. The default is used when the files exist:
    build/daycarefence-test/prefix/pokefireleafdefinitive_firered

mGBA reads its autorun script from qt.ini beside the executable, so two test
runs must not share one mGBA folder at the same time. Point --mgba at a private
copy of the portable folder if something else is using it.
"""
import argparse
import json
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

SYMBOLS = """CB2_Overworld CB2_ContinueSavedGame CB2_EnterFieldFromQuestLog gMain gSaveBlock1Ptr
gObjectEvents gPlayerParty gPlayerPartyCount sLockFieldControls gQuestLogState gSaveCounter gSaveFileStatus
sStartMenuCursorPos sStartMenuOrder ZeroPlayerPartyMons ScriptGiveMon FlagSet FlagClear VarSet
SetWarpDestination DoWarp GetMonData3""".split()

GATE, FRONT, OUTSIDE = (16, 13), (16, 14), (12, 15)
AREA = (range(8, 25), range(6, 16))  # tiles swept around the fence
PEN_NPCS = {(12, 9), (13, 7), (14, 7), (17, 9)}  # the Pokemon in the pen
CENTER_1F = 35 | 1 << 8  # group | num << 8, as the script reads the save
LAYOUTS = {
    3 | 15 << 8: "LAYOUT_FOUR_ISLAND",
    35 | 0 << 8: "LAYOUT_FOUR_ISLAND_POKEMON_DAY_CARE",
    CENTER_1F: "LAYOUT_POKEMON_CENTER_1F",
}


def collision_grids():
    """Rows of '.' (walkable) and '#' from each map's block data."""
    layouts = {entry.get("id"): entry for entry in
               json.loads((REPO / "data/layouts/layouts.json").read_text())["layouts"]}
    grids = {}
    for number, name in LAYOUTS.items():
        layout = layouts[name]
        data = (REPO / layout["blockdata_filepath"]).read_bytes()
        width = layout["width"]
        # Bits 10-11 are collision; elevation 1 is water, which is not walked on.
        cells = [(value >> 10) & 3 or value >> 12 == 1 for (value,) in struct.iter_unpack("<H", data)]
        grids[number] = ["".join("#" if c else "." for c in cells[y * width:(y + 1) * width])
                         for y in range(layout["height"])]
    return grids


GRIDS = collision_grids()
ISLAND = GRIDS[3 | 15 << 8]


def walkable(tile):
    x, y = tile
    return 0 <= y < len(ISLAND) and 0 <= x < len(ISLAND[0]) and ISLAND[y][x] == "."


def can_leave(start, man):
    """Whether a path leads from start to the open ground with the man standing
    where he is. Independent of the condition used in the game code."""
    seen, queue = {start}, [start]
    while queue:
        x, y = queue.pop()
        if (x, y) == OUTSIDE:
            return True
        for tile in ((x + 1, y), (x - 1, y), (x, y + 1), (x, y - 1)):
            if tile not in seen and tile != man and walkable(tile):
                seen.add(tile)
                queue.append(tile)
    return False


SWEEP = [(x, y) for y in AREA[1] for x in AREA[0] if walkable((x, y)) and (x, y) not in PEN_NPCS]
SEALED = [tile for tile in SWEEP if not can_leave(tile, GATE)]  # the pen itself
ASIDE = "15,14"


def wanted_man(kind, egg, tile):
    """Where the man should stand after a map load with the player on tile."""
    home = FRONT if egg else GATE
    if kind == "fixed" and (not can_leave(tile, home) or (egg and tile == FRONT)):
        return ASIDE
    return f"{home[0]},{home[1]}"


# name: (phase, the phase of the build whose save it continues)
STEPS = [
    ("build", "build", None),
    ("approach", "approach", "build"),
    ("trap", "trap", "build"),
    ("recover", "recover", "trap"),
    ("reload", "load", "recover"),
    ("sweep", "sweep", "build"),
]


def symbols(args, rom):
    text = subprocess.run([tool(args, "nm"), str(REPO / f"{rom}.elf")], check=True,
                          capture_output=True, text=True).stdout
    found = {p[2]: int(p[0], 16) for p in (line.split() for line in text.splitlines())
             if len(p) == 3 and p[2] in SYMBOLS}
    missing = set(SYMBOLS) - set(found)
    if missing:
        sys.exit(f"{rom}.elf is missing symbols: {sorted(missing)}")
    return found


def read_log(path):
    if not path.exists():
        return {}
    return dict(line.split("=", 1) for line in path.read_text(errors="replace").splitlines() if "=" in line)


def lua_config(phase, log, folder, stub, sym):
    grids = ",".join("[%d]={%s}" % (number, ",".join(f"'{row}'" for row in rows)) for number, rows in GRIDS.items())
    table = ",".join(f"{k}={v}" for k, v in sym.items())
    tiles = ",".join("{%d,%d}" % tile for tile in SWEEP)
    return (f"local CFG = {{phase='{phase}', log=[[{log}]], dir=[[{folder.as_posix()}]], "
            f"stub={{{','.join(map(str, stub))}}}, sym={{{table}}}, grid={{{grids}}}, tiles={{{tiles}}}, "
            f"center={CENTER_1F}, centerExit={{7,8}}}}\n")


def run_phase(args, work, rom, folder, phase, save, stub, sym):
    """One mGBA process. save is the .sav to continue, or None for a new game."""
    shutil.rmtree(folder, ignore_errors=True)
    folder.mkdir(parents=True)
    if save and not Path(save).exists():
        raise RuntimeError(f"no save to continue: {save}")
    path = Path(shutil.copy(REPO / f"{rom}.gba", folder / "game.gba"))
    if save:
        shutil.copy(save, path.with_suffix(".sav"))
    log, script = folder / "run.log", work / "autorun.lua"
    script.write_text(lua_config(phase, log, folder, stub, sym) + (HERE / "day_care_fence_test.lua").read_text())
    settings = Path(args.mgba).parent / "qt.ini"
    saved = settings.read_bytes() if settings.exists() else None
    try:
        settings.write_text(autorun_entry(script))
        command = [args.mgba]
        for option in ("videoSync=0", "audioSync=0", "mute=1", "fpsTarget=1200"):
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


def state(player, man, egg, party):
    return f"player:{player} man:{man} egg:{egg} party:{party}"


def expect(result, wanted):
    return [f"{key} is {result.get(key)!r}, wanted {value!r}" for key, value in wanted.items()
            if result.get(key) != value]


def judge_build(kind, result):
    return expect(result, {
        "arrived": state("18,21", "16,13", 0, 3),
        "deposited": state("12,14", "16,13", 0, 1),
        "in_front": state("16,14", "16,13", 1, 1),  # the Egg alone does not move him
        "saved": "16,14",
    }), f"egg after {result.get('egg_after_frames')} frames of walking"


def judge_approach(kind, result):
    return expect(result, {
        "continued": state("16,14", "16,13", 1, 1),  # continuing does not move him
        "reentered": state("12,14", "16,14", 1, 1),
        "try_16_15_up": "blocked",
        "try_15_14_right": "blocked",
        "try_17_14_left": "blocked",
        "try_15_14_up": "blocked",
        "try_17_14_up": "blocked",
        "path_to_gate": "none",
        "path_to_pen": "none",
        "egg_received": "party:2",
        "after_egg": state("16,15", "16,14", 0, 2),
        "reentered_without_egg": state("12,14", "16,13", 0, 2),
        "checked_on_mons": state("16,14", "16,13", 0, 2),
        "withdrawn": "party:3",
        "after_withdraw": state("12,14", "16,13", 0, 3),
        "after_center": state("18,21", "16,13", 0, 3),
        "final": state("16,14", "16,13", 0, 3),
    }), "stepped-forward man blocks every way in; Egg, check-up, withdrawal, re-entry"


def judge_trap(kind, result):
    fixed = kind == "fixed"
    man = ASIDE if fixed else "16,14"
    problems = expect(result, {
        "loaded_on_his_tile": state("16,14", man, 1, 1),
        "at_gate": state("16,13", man, 1, 1),
        "gate_down": "moved to 16,14" if fixed else "blocked",
        "gate_left": "blocked",
        "gate_right": "blocked",
    })
    escaped = f"escaped:{int(fixed)} "
    if escaped not in result.get("pen_explore", ""):
        problems.append(f"pen_explore {result.get('pen_explore')!r}, wanted {escaped.strip()}")
    return problems, f"map loaded on his tile: {result.get('pen_explore')}"


def judge_recover(kind, result, source):
    """source built the save; kind is the build that continues it."""
    fixed = kind == "fixed"
    aside = fixed or source == "fixed"
    start = result.get("continued", "")
    player = start.split()[0].removeprefix("player:")
    problems = []
    if start != state(player, ASIDE if aside else "16,14", 1, 1):
        problems.append(f"continued: {start}")
    escaped = f"escaped:{int(aside)} "
    if escaped not in result.get("continued_explore", ""):
        problems.append(f"continued_explore {result.get('continued_explore')!r}, wanted {escaped.strip()}")
    if aside:
        problems += expect(result, {
            "reentered": state("12,14", "16,14", 1, 1),  # back to normal once he has room
            "path_to_pen": "none",
            "egg_received": "party:2",
            "after_egg": state("16,15", "16,14", 0, 2),
            "saved": "12,15",
        })
    return problems, f"{start}; {result.get('continued_explore')}"


def judge_reload(kind, result):
    return expect(result, {
        "continued": state("12,15", "16,14", 0, 2),
        "path_to_outside": "found",
    }), result.get("continued", "")


def judge_sweep(kind, result):
    problems, moved = [], {1: 0, 0: 0}
    for egg in (1, 0):
        for tile in SWEEP:
            got = result.get(f"sweep_{egg}_{tile[0]}_{tile[1]}")
            wanted = wanted_man(kind, egg, tile)
            moved[egg] += got == ASIDE
            if got != wanted:
                problems.append(f"egg={egg} tile={tile}: man {got}, wanted {wanted}")
    detail = (f"{len(SWEEP)} tiles ({len(SEALED)} in the pen); man moved aside on {moved[1]} with an Egg, "
              f"{moved[0]} without")
    return problems[:5] + ([f"and {len(problems) - 5} more"] if len(problems) > 5 else []), detail


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--mgba", default=r"C:\mGBA-0.11.0\mGBA.exe")
    parser.add_argument("--msys", default=r"C:\msys64")
    parser.add_argument("--workdir", default=str(REPO / "build" / "daycarefence-test"),
                        help="must be outside %%TEMP%%, or mGBA stops on a warning dialog")
    parser.add_argument("--stock", default="pokefirered_rev1")
    parser.add_argument("--fixed", default="pokefireleafdefinitive_firered")
    parser.add_argument("--prefix", help="pre-fix EarthBrown, path without extension")
    parser.add_argument("--timeout", type=int, default=900, help="seconds per mGBA run")
    args = parser.parse_args()

    work = Path(args.workdir).resolve()
    work.mkdir(parents=True, exist_ok=True)
    prefix = args.prefix
    default = "build/daycarefence-test/prefix/pokefireleafdefinitive_firered"
    if not prefix and (REPO / f"{default}.gba").exists():
        prefix = default
    roms = {"stock": args.stock, **({"prefix": prefix} if prefix else {}), "fixed": args.fixed}
    if not prefix:
        print("no pre-fix ROM: running stock and fixed EarthBrown only")
    stub = build_stub(args, work)
    tables = {label: symbols(args, rom) for label, rom in roms.items()}
    failed, total = 0, 0

    def report(name, label, action):
        nonlocal failed, total
        try:
            problems, detail = action()
        except (RuntimeError, OSError, ValueError, KeyError, IndexError) as error:
            problems, detail = [str(error)], ""
        total += 1
        failed += bool(problems)
        print(f"{name:<22} {label:<6} {detail}  {'FAIL: ' + '; '.join(problems) if problems else 'PASS'}", flush=True)

    def folder(name, label):
        return work / f"{label}-{name}"

    def phase(name, label, script, save):
        return run_phase(args, work, roms[label], folder(name, label), script, save, stub, tables[label])

    judges = {"build": judge_build, "approach": judge_approach, "trap": judge_trap, "reload": judge_reload,
              "sweep": judge_sweep}
    for name, script, needs in STEPS:
        for label in roms:
            save = folder(needs, label) / "game.sav" if needs else None

            def action(name=name, label=label, script=script, save=save):
                result = phase(name, label, script, save)
                if name == "recover":
                    return judge_recover(label, result, label)
                return judges[name](label, result)

            if name == "reload" and label != "fixed":
                continue  # the unfixed builds stay trapped and save nothing new
            report(name, label, action)

    # Saves written by the other builds, continued by EarthBrown with the fix:
    # one made on or behind the gate, and an ordinary one made in front of him.
    for source in [label for label in roms if label != "fixed"]:
        def trapped(source=source):
            result = phase(f"recover-from-{source}", "fixed", "recover", folder("trap", source) / "game.sav")
            return judge_recover("fixed", result, source)

        report(f"recover-from-{source}", "fixed", trapped)

        def reloaded(source=source):
            save = folder(f"recover-from-{source}", "fixed") / "game.sav"
            return judge_reload("fixed", phase(f"reload-from-{source}", "fixed", "load", save))

        report(f"reload-from-{source}", "fixed", reloaded)

        def ordinary(source=source):
            result = phase(f"load-from-{source}", "fixed", "load", folder("build", source) / "game.sav")
            return expect(result, {"continued": state("16,14", "16,13", 1, 1), "path_to_outside": "found"}), \
                result.get("continued", "")

        report(f"load-from-{source}", "fixed", ordinary)

    print(f"{total - failed}/{total} passed; " + ", ".join(f"{label}={rom}" for label, rom in roms.items()))
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
