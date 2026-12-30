#!/usr/bin/env python3
"""Kanto Safari Zone bait and rock rules: retail builds against FireLeaf Definitive.

Build first (make compare_firered compare_leafgreen compare_firered_rev1
compare_leafgreen_rev1 fireleafdefinitive_firered fireleafdefinitive_leafgreen).
Use a portable mGBA 0.11 copy (with portable.ini), by default build/mgba: this
registers safari_test.lua as an autorun script in its qt.ini, then restores it.

Each ROM gets one fresh mGBA run with no save file. Every case is its own Safari
battle, driven through the menu, with each flee, bait, rock and shake roll chosen
by the case. The expected values below are the retail rules; all ROMs must match
them and each other.
"""
import argparse
import math
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]

SYMBOLS = """CB2_Overworld BattleMainCB2 gMain gRngValue gBattleStruct gBattlerControllerFuncs
gActionSelectionCursor gChosenActionByBattler gBattleOutcome gNumSafariBalls
gEnemyParty ZeroPlayerPartyMons ZeroEnemyPartyMons ScriptGiveMon CreateMon EnterSafariMode
StartWildBattle Cmd_if_random_safari_flee HandleAction_ThrowBait HandleAction_ThrowRock
Cmd_handleballthrow Sqrt BtlController_EmitBallThrowAnim PrepareStringBattle""".split()

ROMS = ["pokefirered", "pokeleafgreen", "pokefirered_rev1", "pokeleafgreen_rev1",
        "pokefireleafdefinitive_firered", "pokefireleafdefinitive_leafgreen"]

VENONAT, CHANSEY, TAUROS = 48, 113, 128
# species: (catchRate, safariZoneFleeRate, initial catch factor, initial escape factor)
SPECIES = {VENONAT: (190, 50, 14, 3), CHANSEY: (30, 125, 2, 9), TAUROS: (45, 125, 3, 9)}

WATCHING, ANGRY, EATING = 0, 1, 2
RAN, FLED, CAUGHT = 4, 6, 7
B_ACTION_RUN, B_ACTION_WATCH = 3, 4
NEVER = 99  # flee roll that no state reaches (the highest threshold is 90%)


def shake_limit(factor):
    """A shake passes while Random() < this, for a full-HP, healthy target."""
    odds = (factor * 1275 // 100) * 15 // 10 // 3
    return 1048560 // math.isqrt(math.isqrt(16711680 // odds))


# ---- Controlled rolls ------------------------------------------------------
MULT, INC, MASK = 1103515245, 24691, 0xFFFFFFFF
INVERSE = pow(MULT, -1, 1 << 32)


def outputs(seed, count):
    result = []
    for _ in range(count):
        seed = (seed * MULT + INC) & MASK
        result.append(seed >> 16)
    return result


def seed_for(first, rest_at_most=None):
    """A gRngValue whose next Random() is `first` (and next three <= rest_at_most)."""
    for low in range(1 << 16):
        seed = ((((first << 16) | low) - INC) * INVERSE) & MASK
        rolls = outputs(seed, 4)
        assert rolls[0] == first
        if rest_at_most is None or max(rolls[1:]) <= rest_at_most:
            return seed
    raise ValueError(f"no seed for {first}")


# ---- Cases -----------------------------------------------------------------
# A step is (act, flee roll, extra, expected). `flee roll` is Random() % 100 for the
# check made while this turn's action is selected, before the action applies.
# `extra` is the duration added by bait/rock (2-6) or the ball's first shake roll
# (the other three rolls are no higher). `expected` is (rock, bait, catch factor,
# message) after the turn, plus shakes for a ball; or an end outcome.
B2, B3, B7, B14, B20 = (shake_limit(f) for f in (2, 3, 7, 14, 20))
MISS = 65000

CASES = {
    # Unaffected control: Safari Ball and Run only.
    "control_catch_edge": (VENONAT, [
        ("ball", NEVER, B14, (0, 0, 14, WATCHING, 0)),
        ("ball", NEVER, B14 - 1, ("end", CAUGHT, 4))]),
    "control_flee_edge": (VENONAT, [
        ("ball", 15, MISS, (0, 0, 14, WATCHING, 0)),
        ("ball", 14, MISS, ("end", FLED, 0))]),
    "control_run": (VENONAT, [("run", NEVER, None, ("end", RAN))]),

    # Bait alone: duration, quartered flee rate, and what survives expiry.
    "bait_expiry_keeps_catch_penalty": (VENONAT, [
        ("bait", NEVER, 2, (0, 1, 7, EATING)),
        ("ball", 5, MISS, (0, 0, 7, WATCHING, 0)),
        ("ball", 15, B7, (0, 0, 7, WATCHING, 0)),
        ("ball", NEVER, B7 - 1, ("end", CAUGHT, 4))]),
    "bait_flee_edge": (VENONAT, [
        ("bait", NEVER, 3, (0, 2, 7, EATING)),
        ("ball", 4, MISS, ("end", FLED, 0))]),
    "bait_expired_flee_back_to_base": (VENONAT, [
        ("bait", NEVER, 2, (0, 1, 7, EATING)),
        ("ball", NEVER, MISS, (0, 0, 7, WATCHING, 0)),
        ("ball", 14, MISS, ("end", FLED, 0))]),

    # Rock alone: doubled rates, then both return to base at expiry.
    "rock_expiry_restores_catch": (VENONAT, [
        ("rock", 15, 2, (1, 0, 20, ANGRY)),
        ("ball", 30, MISS, (0, 0, 14, WATCHING, 0)),
        ("ball", 15, B14, (0, 0, 14, WATCHING, 0)),
        ("run", NEVER, None, ("end", RAN))]),
    "rock_raises_catch": (VENONAT, [
        ("rock", NEVER, 3, (2, 0, 20, ANGRY)),
        ("ball", NEVER, B14, ("end", CAUGHT, 4))]),
    "rock_flee_starts_next_turn": (VENONAT, [
        ("rock", 29, 3, (2, 0, 20, ANGRY)),
        ("ball", 29, MISS, ("end", FLED, 0))]),

    # Consecutive and mixed actions.
    "caps_and_switching": (VENONAT, [
        ("rock", NEVER, 6, (5, 0, 20, ANGRY)),
        ("rock", NEVER, 6, (5, 0, 20, ANGRY)),
        ("bait", NEVER, 2, (0, 1, 10, EATING)),
        ("rock", NEVER, 2, (1, 0, 20, ANGRY)),
        ("ball", NEVER, MISS, (0, 0, 14, WATCHING, 0)),
        ("run", NEVER, None, ("end", RAN))]),
    "bait_then_rock": (VENONAT, [
        ("bait", NEVER, 4, (0, 3, 7, EATING)),
        ("rock", NEVER, 3, (2, 0, 14, ANGRY)),
        ("ball", NEVER, MISS, (1, 0, 14, ANGRY, 0)),
        ("ball", NEVER, MISS, (0, 0, 14, WATCHING, 0)),
        ("run", NEVER, None, ("end", RAN))]),
    "rock_then_bait": (VENONAT, [
        ("rock", NEVER, 3, (2, 0, 20, ANGRY)),
        ("bait", NEVER, 2, (0, 1, 10, EATING)),
        ("ball", NEVER, MISS, (0, 0, 10, WATCHING, 0)),
        ("run", NEVER, None, ("end", RAN))]),
    "two_baits_then_rock_expiry": (VENONAT, [
        ("bait", NEVER, 2, (0, 1, 7, EATING)),
        ("bait", NEVER, 2, (0, 2, 3, EATING)),
        ("ball", NEVER, MISS, (0, 1, 3, EATING, 0)),
        ("ball", NEVER, MISS, (0, 0, 3, WATCHING, 0)),
        ("rock", NEVER, 2, (1, 0, 6, ANGRY)),
        ("ball", NEVER, MISS, (0, 0, 14, WATCHING, 0)),
        ("run", NEVER, None, ("end", RAN))]),

    # Low catch factors: the floor of 3 after bait.
    "chansey_bait_raises_catch": (CHANSEY, [
        ("ball", NEVER, B2, (0, 0, 2, WATCHING, 0)),
        ("bait", NEVER, 2, (0, 1, 3, EATING)),
        ("ball", NEVER, B2, ("end", CAUGHT, 4))]),
    "chansey_base_and_rock_flee_edges": (CHANSEY, [
        ("ball", 45, MISS, (0, 0, 2, WATCHING, 0)),
        ("rock", 45, 3, (2, 0, 4, ANGRY)),
        ("ball", 90, MISS, (1, 0, 4, ANGRY, 0)),
        ("ball", 89, MISS, ("end", FLED, 0))]),
    "chansey_bait_flee_edges": (CHANSEY, [
        ("bait", NEVER, 3, (0, 2, 3, EATING)),
        ("ball", 10, MISS, (0, 1, 3, EATING, 0)),
        ("ball", 9, MISS, ("end", FLED, 0))]),
    "tauros_bait_costs_nothing": (TAUROS, [
        ("ball", NEVER, B3, (0, 0, 3, WATCHING, 0)),
        ("bait", NEVER, 2, (0, 1, 3, EATING)),
        ("ball", NEVER, B3 - 1, ("end", CAUGHT, 4))]),
}


def lua_step(act, flee, extra):
    fields = [f"act='{act}'", f"flee={seed_for(30000 + flee)}"]
    if act in ("bait", "rock"):
        fields.append(f"dur={seed_for(1000 + extra - 2)}")
    elif act == "ball":
        fields.append(f"shake={seed_for(extra, rest_at_most=extra)}")
    return "{" + ",".join(fields) + "}"


def lua_cases(names):
    entries = []
    for name in names:
        species, steps = CASES[name]
        body = ",".join(lua_step(*step[:3]) for step in steps)
        entries.append(f"{{name='{name}',species={species},lastFlee={seed_for(30000 + NEVER)},steps={{{body}}}}}")
    return "{" + ",".join(entries) + "}"


def fields_of(line):
    return dict(part.split("=", 1) for part in line.split() if "=" in part)


def check_case(name, lines):
    species, steps = CASES[name]
    rock = bait = 0
    catch, escape = SPECIES[species][2:]
    before = [fields_of(line) for line in lines if " before " in line]
    records = [line for line in lines if " after " in line]
    after = [fields_of(line) for line in records]
    if len(before) != len(steps) or len(after) != len(steps):
        return [f"{len(before)} menus and {len(after)} results for {len(steps)} steps"]
    problems = []
    balls = 30
    for turn, ((act, flee, extra, expected), b, a, record) in enumerate(zip(steps, before, after, records), 1):
        def want(source, key, value, what=""):
            got = source.get(key)
            if got != str(value):
                problems.append(f"turn {turn} {what}{key}={got}, wanted {value}")

        # Menu state is the previous turn's result; the flee check read the same counters.
        for key, value in (("rock", rock), ("bait", bait), ("catch", catch), ("escape", escape), ("balls", balls)):
            want(b, key, value, "before ")
        want(b, "flee_inputs", f"{rock},{bait},{escape}")
        rate = min(escape * 2, 20) if rock else max(escape // 4, 1) if bait else escape
        fled = flee < rate * 5
        want(b, "opponent", B_ACTION_RUN if fled else B_ACTION_WATCH)
        # Count in the raw record: `a` keeps only the last of repeated fields.
        acts = [part for part in record.split() if part.startswith("act=")]
        if len(acts) > 1:
            problems.append(f"{name} turn {turn}: {len(acts)} act fields ({' '.join(acts)}), wanted one act={act}")
        else:
            want(a, "act", act)

        if act == "ball":
            balls -= 1
            odds = (catch * 1275 // 100) * 15 // 10 // 3
            want(a, "ball_factor", catch)
            want(a, "sqrt_arg", 16711680 // odds)
        elif act in ("bait", "rock"):
            want(a, f"{act}_calls", 1)

        if expected[0] == "end":
            want(a, "ended", expected[1])
            if act == "ball":
                want(a, "shakes", expected[2])
        else:
            rock, bait, catch, message = expected[:4]
            for key, value in (("rock", rock), ("bait", bait), ("catch", catch), ("escape", escape),
                               ("balls", balls), ("message", message)):
                want(a, key, value)
            if act == "ball":
                want(a, "shakes", expected[4])
    return problems


def autorun_entry(script):
    """qt.ini value for one autorun script: mGBA's Qt 5 QVariant encoding."""
    name = b"QGBA::AutorunScriptModel::ScriptInfo\0"
    path = str(script).replace("\\", "/").encode()
    data = ((127).to_bytes(4, "big") + len(name).to_bytes(4, "big") + name
            + (1).to_bytes(2, "big") + len(path).to_bytes(4, "big") + path + b"\1")
    return "[autorunSettings]\n0=@Variant(" + "".join(f"\\x{byte:x}" for byte in data) + ")\n"


def tool(args, name):
    return str(Path(args.msys) / "ucrt64" / "bin" / f"arm-none-eabi-{name}.exe")


def symbols(args, rom):
    text = subprocess.run([tool(args, "nm"), str(REPO / f"{rom}.elf")], check=True, capture_output=True, text=True).stdout
    rows = [p for p in (line.split() for line in text.splitlines()) if len(p) == 3]
    found, missing = {}, []
    for name in SYMBOLS:
        addresses = {int(p[0], 16) for p in rows if p[2] == name}
        if len(addresses) == 1:
            found[name] = addresses.pop()
        else:
            missing.append(f"{name} ({len(addresses)})")
    if missing:
        sys.exit(f"{rom}.elf symbols not unique or absent: {missing}")
    # Several controllers have a static function of this name; the Safari one is among them.
    handlers = sorted({int(p[0], 16) for p in rows if p[2] == "HandleInputChooseAction"})
    return found, handlers


def build_stub(args, work, gmain):
    obj, binary = work / "stub.o", work / "stub.bin"
    subprocess.run([tool(args, "as"), "-mcpu=arm7tdmi", "-mthumb", "--defsym", f"GMAIN={gmain:#x}",
                    str(HERE / "stub.s"), "-o", str(obj)], check=True)
    subprocess.run([tool(args, "objcopy"), "-O", "binary", "-j", ".text", str(obj), str(binary)], check=True)
    return binary.read_bytes()


def run_rom(args, work, rom, names):
    folder = work / rom
    shutil.rmtree(folder, ignore_errors=True)
    folder.mkdir(parents=True)
    path = Path(shutil.copy(REPO / f"{rom}.gba", folder))
    sym, handlers = symbols(args, rom)
    stub = build_stub(args, folder, sym["gMain"])
    log, script = folder / "trace.log", folder / "autorun.lua"
    table = ",".join(f"{k}={v}" for k, v in sym.items())
    watching = (REPO / "include/constants/battle_string_ids.h").read_text()
    watching = int(re.search(r"STRINGID_PKMNWATCHINGCAREFULLY (\d+)", watching)[1]) + 0
    cfg = (f"local CFG = {{log=[[{log}]], watchingString={watching}, stub={{{','.join(map(str, stub))}}}, sym={{{table}}}, "
           f"inputHandlers={{{','.join(map(str, handlers))}}}, cases={lua_cases(names)}}}\n")
    script.write_text(cfg + (HERE / "safari_test.lua").read_text())

    settings = Path(args.mgba).parent / "qt.ini"
    saved = settings.read_bytes() if settings.exists() else None
    command = [args.mgba]
    for option in ("videoSync=0", "audioSync=0", "mute=1", "fpsTarget=600"):
        command += ["-C", option]
    process = None
    try:
        settings.write_text(autorun_entry(script))
        process = subprocess.Popen(command + [str(path)])
        deadline = time.time() + args.timeout
        while time.time() < deadline and process.poll() is None:
            if log.exists() and "\ndone" in log.read_text(errors="replace"):
                break
            time.sleep(0.5)
    finally:
        try:
            if process is not None and process.poll() is None:
                process.kill()  # only the mGBA process started here
                process.wait()
        finally:
            if saved is None:
                settings.unlink(missing_ok=True)
            else:
                settings.write_bytes(saved)
    return log.read_text(errors="replace").splitlines() if log.exists() else []


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mgba", default=str(REPO / "build" / "mgba" / "mGBA.exe"))
    parser.add_argument("--msys", default=r"C:\msys64")
    parser.add_argument("--workdir", default=str(REPO / "build" / "safari-test"),
                        help="must be outside %%TEMP%%, or mGBA stops on a warning dialog")
    parser.add_argument("--roms", nargs="+", default=ROMS)
    parser.add_argument("--cases", nargs="+", default=list(CASES), choices=list(CASES))
    parser.add_argument("--timeout", type=int, default=600, help="seconds per mGBA run")
    args = parser.parse_args()
    if not (Path(args.mgba).parent / "portable.ini").exists():
        sys.exit(f"{args.mgba} is not a portable mGBA (no portable.ini beside it)")

    work = Path(args.workdir)
    work.mkdir(parents=True, exist_ok=True)
    print(f"shake limits: factor 2={B2} 3={B3} 7={B7} 14={B14} 20={B20}")
    failed, traces = 0, {}
    for rom in args.roms:
        lines = run_rom(args, work, rom, args.cases)
        errors = [line for line in lines if line.startswith("error")]
        if "done" not in lines or errors:
            failed += 1
            print(f"{rom:<34} run failed: {errors or 'no finish'} (see {work / rom / 'trace.log'})", flush=True)
        for name in args.cases:
            mine = [line for line in lines if line.startswith(name + " ")]
            traces.setdefault(name, {})[rom] = mine
            problems = check_case(name, mine) if f"{name} end" in mine else ["did not finish"]
            failed += bool(problems)
            print(f"{rom:<34} {name:<34} {'FAIL: ' + '; '.join(problems) if problems else 'PASS'}", flush=True)

    differing = [name for name, by_rom in traces.items() if len({tuple(t) for t in by_rom.values()}) > 1]
    print(f"trace comparison across {len(args.roms)} ROMs: "
          + (f"DIFFER in {differing}" if differing else "identical for every case"))
    sys.exit(f"{failed + len(differing)} failure(s)" if failed or differing else 0)


if __name__ == "__main__":
    main()
