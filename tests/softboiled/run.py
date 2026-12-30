#!/usr/bin/env python3
"""Softboiled's egg must not inherit transparency left on by an earlier animation.

Brick Break, Rage and Whirlpool turn alpha blending on and never turn it off.
Softboiled's egg is a semi-transparent object, so it came out see-through.

Build the ROMs first. Each case starts a new game with no save file, so no
existing save is read or written. The controls are expected to show the bug:

    run.py --control stock=pokefirered_rev1 \
           --control prefix=build/softboiled-test/prefix-roms/pokefireleafdefinitive_firered \
           --fixed pokefireleafdefinitive_firered

ROMs are given without extension, with a matching .elf beside each. --mgba must
be a portable install: this script rewrites the qt.ini next to it.
"""
import argparse
import bisect
import shutil
import struct
import subprocess
import sys
import time
import zlib
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
sys.dont_write_bytecode = True
sys.path.insert(0, str(HERE.parent / "roamer"))
from run import autorun_entry, build_stub, tool  # noqa: E402

SITES = "Cmd_critcalc Cmd_adjustnormaldamage Cmd_accuracycheck".split()
STEPS = ["AnimSoftBoiledEgg"] + [f"AnimSoftBoiledEgg_{s}" for s in
         "Step1 Step2 Step3 Step3_Callback1 Step3_Callback2 Step4 Step4_Callback".split()]
SYMBOLS = SITES + STEPS + """CB2_Overworld BattleMainCB2 gMain gPlayerParty gEnemyParty gBattleMons
gBattlerControllerFuncs HandleInputChooseMove gDisplayedStringBattle gRngValue gBattleOutcome Random
VBlankIntr VBlankCB_Battle ZeroPlayerPartyMons ScriptGiveMon SetMonMoveSlot FlagSet CreateScriptedWildMon
StartScriptedWildBattle DoMoveAnim LaunchBattleAnimation gAnimScriptActive gSprites
gSaveBlock2Ptr""".split()
INVERSE = pow(1103515245, -1, 1 << 32)

SOFT_BOILED = 135
FADE_STEP = 5  # Step3_Callback2 fades the empty shell out: transparency is meant there
TGT2 = 0x3F00
OPAQUE = 16  # EVA 16, EVB 0
# Step3_Callback1 enables blending at EVA 16, EVB 0; Step3_Callback2 then moves one
# level every third frame until EVA 0, EVB 16.
FADE_BLEND = 0x3F40  # BLDCNT_TGT2_ALL | BLDCNT_EFFECT_BLEND
FADE_LEVELS = [(eva, 16 - eva) for eva in range(16, -1, -1)]

# name: (number of Softboiled animations, whether a control shows the bug)
CASES = {
    "plain": (1, False),
    "brick-break": (1, True),
    "rage": (1, True),
    "whirlpool": (1, True),
    "previous-turn": (1, True),
    "whirlpool-trap": (1, True),
    "own-brick-break": (1, True),
    "foe-softboiled": (1, True),
    "trigger-only": (0, False),
    "animations-off": (0, False),
}


def symbols(args, rom):
    text = subprocess.run([tool(args, "nm"), "-n", str(REPO / f"{rom}.elf")], check=True,
                          capture_output=True, text=True).stdout
    found, functions = {}, []
    for parts in (line.split() for line in text.splitlines()):
        if len(parts) == 3:
            found.setdefault(parts[2], []).append(int(parts[0], 16))
            if parts[1] in "tT" and parts[0].startswith("08"):
                functions.append((int(parts[0], 16), parts[2]))
    missing = set(SYMBOLS + ["HandleInputChooseAction"]) - set(found)
    if missing:
        sys.exit(f"{rom}.elf is missing symbols: {sorted(missing)}")
    table = {name: found[name][0] for name in SYMBOLS}
    table["HandleInputChooseAction"] = max(a for a in found["HandleInputChooseAction"]
                                           if a < table["HandleInputChooseMove"])
    return table, functions


def parse(log):
    seen = {"anim": [], "launch": [], "f": [], "sbend": [], "msg": [], "rand": [], "turn": []}
    if not log.exists():
        return seen
    for line in log.read_text(errors="replace").splitlines():
        kind, _, rest = line.partition("|")
        if kind in seen:
            seen[kind].append(rest.split("|"))
        else:
            seen[kind] = rest
    return seen


def frames(seen):
    """Per Softboiled frame: (sb, rel, BLDCNT, BLDALPHA, shown, [(step, visible, objMode)])."""
    for sb, rel, cnt, alpha, shown, eggs in seen["f"]:
        parsed = [tuple(int(v) for v in egg.split(":")) for egg in eggs.split(",") if egg]
        yield int(sb), int(rel), int(cnt), int(alpha), int(shown), parsed


def see_through(seen):
    """Frames where a whole egg is on screen but blends with what is behind it."""
    bad, fading = [], set()
    total = 0
    for sb, rel, cnt, alpha, shown, eggs in frames(seen):
        # The other shell half reaches Step4 before the fade starts, so one egg at
        # a later step is not enough. All of them later covers lost fade records.
        steps = [step for step, _, _ in eggs]
        if FADE_STEP in steps or steps and min(steps) >= FADE_STEP:
            fading.add(sb)
        if sb in fading or not shown or not any(visible and mode == 1 for _, visible, mode in eggs):
            continue
        total += 1
        if cnt & TGT2 and (alpha & 0x1F1F) != OPAQUE:
            bad.append((sb, rel, cnt, alpha & 0x1F, alpha >> 8 & 0x1F))
    return bad, total


def shell_fade(seen, sb):
    """What is wrong with the empty shell's fade in one animation, or None.

    Judged from the record before the first fading one to the record after the
    last, which holds the final level.
    """
    records = [r for r in frames(seen) if r[0] == sb]
    steps = [{step for step, _, _ in r[5]} for r in records]
    fading = [i for i, found in enumerate(steps) if FADE_STEP in found]
    if not fading:
        return "shell fade records missing"
    first, last = fading[0] - 1, fading[-1] + 1
    if first < 0 or last >= len(records) or FADE_STEP - 1 not in steps[first] or FADE_STEP + 1 not in steps[last]:
        return "shell fade records incomplete: no step before or after the fade"
    span = records[first:last + 1]
    for before, after in zip(span, span[1:]):
        if after[1] != before[1] + 1:
            return f"shell fade records incomplete: frame {before[1]} is followed by frame {after[1]}"
    levels = []
    for _, rel, cnt, alpha, *_ in span[1:]:
        if cnt != FADE_BLEND:
            return f"shell fade not blending: frame {rel} BLDCNT=0x{cnt:04X}, wanted 0x{FADE_BLEND:04X}"
        level = (alpha & 0x1F, alpha >> 8 & 0x1F)
        if not levels or levels[-1] != level:
            levels.append(level)
    if levels != FADE_LEVELS:
        shown = " ".join(f"{a}/{b}" for a, b in levels)
        return f"shell fade alpha does not run 16/0 to 0/16 one level at a time: {shown}"
    return None


def judge(label, scenario, seen):
    count, triggers = CASES[scenario]
    problems = []
    bad, total = see_through(seen)
    if len(seen["sbend"]) != count:
        problems.append(f"{len(seen['sbend'])} Softboiled animations, wanted {count}")
    if count and total < 100:
        problems.append(f"only {total} egg frames seen")
    if label == "fixed" or not triggers:
        if bad:
            problems.append(f"{len(bad)} see-through egg frames, first {bad[0]}")
    elif len(bad) < total // 2:
        problems.append(f"control does not show the bug: {len(bad)}/{total} see-through")
    for sb in range(1, count + 1):
        fade = shell_fade(seen, sb)
        if fade:
            problems.append(fade)
    for _, _, cnt, alpha in seen["sbend"]:
        if int(cnt) or int(alpha):
            problems.append(f"blending left on after Softboiled: {cnt}/{alpha}")
    if seen.get("end", "").split("|")[0] != "1":
        problems.append(f"battle not won: end={seen.get('end')}")
    hp = " ".join(f"{t[1]}/{t[2]}" for t in seen["turn"])
    detail = f"egg_frames={total} see_through={len(bad)} hp={hp}"
    if bad:
        detail += f" first=frame{bad[0][1]}(BLDCNT=0x{bad[0][2]:04X},EVA={bad[0][3]},EVB={bad[0][4]})"
    return problems, detail


def pixels(path):
    """Rows of an 8-bit RGB or RGBA PNG."""
    data = path.read_bytes()
    at, body = 8, b""
    while at < len(data):
        size, = struct.unpack(">I", data[at:at + 4])
        kind, chunk = data[at + 4:at + 8], data[at + 8:at + 8 + size]
        if kind == b"IHDR":
            width, height, depth, colour = struct.unpack(">IIBB", chunk[:10])
            assert depth == 8 and colour in (2, 6), (depth, colour)
            step = 3 if colour == 2 else 4
        elif kind == b"IDAT":
            body += chunk
        at += 12 + size
    raw, rows, previous = zlib.decompress(body), [], bytearray(width * step)
    for y in range(height):
        start = y * (width * step + 1)
        mode, row = raw[start], bytearray(raw[start + 1:start + 1 + width * step])
        for i in range(len(row)):
            left = row[i - step] if i >= step else 0
            up = previous[i]
            corner = previous[i - step] if i >= step else 0
            if mode == 1:
                row[i] = (row[i] + left) & 255
            elif mode == 2:
                row[i] = (row[i] + up) & 255
            elif mode == 3:
                row[i] = (row[i] + (left + up) // 2) & 255
            elif mode == 4:
                p = left + up - corner
                pa, pb, pc = abs(p - left), abs(p - up), abs(p - corner)
                row[i] = (row[i] + (left if pa <= pb and pa <= pc else up if pb <= pc else corner)) & 255
        rows.append(bytes(row))
        previous = row
    return rows


def same_picture(a, b):
    return a.read_bytes() == b.read_bytes() or pixels(a) == pixels(b)


def compare(scenario, fixed, control):
    """The fixed ROM against a control: same battle and timing, and against the
    pre-fix build the same pictures wherever the blend state matches."""
    seen, other = fixed["seen"], control["seen"]
    problems, notes = [], []
    for key, what in (("turn", "HP at the menus"), ("msg", "messages"), ("sbend", "animation length")):
        mine, theirs = seen[key], other[key]
        if key == "turn":  # blend registers at the menu are reported, not compared
            mine, theirs = [t[:3] for t in mine], [t[:3] for t in theirs]
        if key == "sbend":
            mine, theirs = [t[:2] for t in mine], [t[:2] for t in theirs]
        if mine != theirs:
            problems.append(f"{what} differ from {control['label']}")
    if control["label"] == "prefix":
        if len(seen["rand"]) != len(other["rand"]):
            problems.append("number of game-logic Random() calls differs from prefix")
        names = sorted(p.name for p in control["folder"].glob("*.png"))
        if names != sorted(p.name for p in fixed["folder"].glob("*.png")):
            problems.append("different set of screenshots")
        else:
            differ = [n for n in names if not same_picture(fixed["folder"] / n, control["folder"] / n)]
            # A picture may differ only where the two ROMs' blend registers do
            # (a screenshot can lag its register reading by a frame or two).
            mine = {(sb, rel): (cnt, alpha) for sb, rel, cnt, alpha, *_ in frames(seen)}
            allowed = {f"sb{sb}-{rel + d:04d}.png" for sb, rel, cnt, alpha, *_ in frames(other)
                       if mine.get((sb, rel)) != (cnt, alpha) for d in (-2, -1, 0, 1, 2)}
            stray = [n for n in differ if n not in allowed]
            if stray:
                problems.append(f"pictures differ from prefix where the blend state matches: {stray[:6]}")
            if CASES[scenario][1] and not differ:
                problems.append("fixed and prefix look identical")
            notes.append(f"{len(differ)}/{len(names)} shots differ from prefix"
                         + (f", first {differ[0]}" if differ else ""))
    return problems, "; ".join(notes)


def run(args, work, label, rom, scenario, stub, syms):
    sym, functions = syms
    folder = work / f"{label}-{Path(rom).name}-{scenario}"
    shutil.rmtree(folder, ignore_errors=True)
    folder.mkdir()
    path = Path(shutil.copy(REPO / f"{rom}.gba", folder))
    log, script = folder / "run.log", work / "autorun.lua"
    table = ",".join(f"{k}={v}" for k, v in sym.items())
    starts = [a for a, _ in functions]
    span = lambda name: "{%d,%d}" % (sym[name], starts[bisect.bisect(starts, sym[name])])
    cfg = (f"local CFG = {{scenario='{scenario}', log=[[{log.as_posix()}]], dir=[[{folder.as_posix()}]], "
           f"stub={{{','.join(map(str, stub))}}}, sym={{{table}}}, inverse={INVERSE}, "
           f"vblank={{{span('VBlankIntr')},{span('VBlankCB_Battle')}}}, "
           f"sites={{{','.join(f'{name}={span(name)}' for name in SITES)}}}}}\n")
    script.write_text(cfg + (HERE / "softboiled_test.lua").read_text())
    (Path(args.mgba).parent / "qt.ini").write_text(autorun_entry(script))
    command = [args.mgba]
    for option in ("videoSync=0", "audioSync=0", "mute=1", "fpsTarget=600"):
        command += ["-C", option]
    process = subprocess.Popen(command + [str(path)])
    try:
        deadline = time.time() + args.timeout
        while time.time() < deadline and process.poll() is None and "done" not in parse(log):
            time.sleep(0.5)
    finally:
        if process.poll() is None:
            process.kill()  # only the mGBA process started here
            process.wait()
    seen = parse(log)
    if "error" in seen or "done" not in seen:
        reason = seen.get("error") or ("script ran but did not finish" if "started" in seen else "script never ran")
        raise RuntimeError(f"{reason} (see {log})")
    return {"label": label, "folder": folder, "seen": seen}


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--mgba", default=str(REPO / "build" / "softboiled-test" / "mgba" / "mGBA.exe"))
    parser.add_argument("--msys", default=r"C:\msys64")
    parser.add_argument("--workdir", default=str(REPO / "build" / "softboiled-test" / "runs"),
                        help="must be outside %%TEMP%%, or mGBA stops on a warning dialog")
    parser.add_argument("--control", action="append", default=[], metavar="stock=ROM|prefix=ROM")
    parser.add_argument("--fixed", help="ROM that must not show the bug")
    parser.add_argument("--scenarios", nargs="+", default=list(CASES), choices=list(CASES))
    parser.add_argument("--timeout", type=int, default=300, help="seconds per mGBA run")
    args = parser.parse_args()

    work = Path(args.workdir)
    work.mkdir(parents=True, exist_ok=True)
    roms = [tuple(c.split("=", 1)) for c in args.control] + ([("fixed", args.fixed)] if args.fixed else [])
    stub = build_stub(args, work)
    tables = {rom: symbols(args, rom) for _, rom in roms}
    failures = total = 0
    for scenario in args.scenarios:
        results = []
        for label, rom in roms:
            total += 1
            try:
                result = run(args, work, label, rom, scenario, stub, tables[rom])
                problems, detail = judge(label, scenario, result["seen"])
                if label == "fixed":
                    for control in results:
                        more, note = compare(scenario, result, control)
                        problems += more
                        detail += f" [{note}]" if note else ""
                results.append(result)
            except (OSError, ValueError, KeyError, IndexError, RuntimeError, AssertionError) as error:
                problems, detail = [repr(error)], ""
            failures += bool(problems)
            verdict = "FAIL: " + "; ".join(problems) if problems else "PASS"
            print(f"{scenario:<16} {label:<7} {Path(rom).name:<34} {detail}  {verdict}", flush=True)
    print(f"{total - failures}/{total} passed")
    sys.exit(1 if failures else 0)


if __name__ == "__main__":
    main()
