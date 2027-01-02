#!/usr/bin/env python3
"""Why a wild battle's first menu comes one frame later on Definitive than retail.

Reuses the Ability Cure battle harness (battle.py + battle_test.lua, given by
--abilitycure) for the setup, and stops at the first action menu. Each case runs
on three variants of one game:

  retail   the retail 1.1 ROM
  def      Definitive
  nocure   Definitive with the one battle-start `bl TryCureStatusOnEntry`
           replaced by `movs r0, #0; nop` in the emulator's copy of the ROM.
           Nothing else moves, so it isolates that call.

--mode quiet and quiet-suite set no breakpoints: they count frames and RNG
advances up to the first menu, pressing B on a fixed beat or exactly as the
Ability Cure suite does. --mode trace logs the scanline at which each main-loop iteration
finishes, which shows the frame that overran.

  probe.py --abilitycure DIR --romdir DIR --mgba PRIVATE/mGBA.exe --workdir NEW

A log is complete only if it ends with exactly one "done|1", directly after what
its mode must record: "quiet" in the quiet modes, "end|menu" in trace mode. That
record, and in trace mode every "vb", "wait" and "mark" record, must have the
fields the Lua writes, each number within what its writer can produce (see
RECORDS). The "end" record of a trace must then have outcome 0: no battle is
over at its first menu. controls.py damages copies of saved logs to check this.
"""

import argparse
import importlib.util
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

sys.dont_write_bytecode = True  # the harness belongs to another checkout

BATTLE_SEED = 0x1234ABCD  # battle_test.lua
NOP_CALL = (0x00, 0x20, 0xC0, 0x46)  # movs r0, #0 ; nop
VARIANTS = ("retail", "def", "nocure")

# What each numeric field can hold, from what writes it. Every range starts at 0.
FRAME = range(2 ** 32)  # emu:currentFrame(): mGBA counts frames in a uint32_t
SCANLINE = range(228)  # VCOUNT: 160 visible and 68 blank lines
QUIET_FRAMES = range(6001)  # probeRun waits at most 6000 frames for the menu
RNG_CALLS = range(200001)  # advances() searches this far, then logs -1
OUTCOME = (*range(11), *range(128, 132))  # B_OUTCOME_*; a link run adds 128 to nothing, won, lost or drew
STATUS1 = range(0x1000)  # sleep up to the toxic counter, include/constants/battle.h
HP = range(715)  # the most any species reaches: base HP 255, level 100, 31 IVs, 252 EVs
WORD = "[0-9a-f]{8}"  # string.format("%08x", ...)

# The fields of each record a summary rests on, as the Lua here and in battle_test.lua writes them:
# a name, and the numbers or the text allowed. "party" is status:HP for six player then six foe slots.
RECORDS = {
    "quiet": (("frames", QUIET_FRAMES), ("random_calls", RNG_CALLS), ("last_frame", FRAME)),
    "end": (("where", "menu"), ("outcome", OUTCOME), ("party", None)),
    "vb": (("frame", FRAME), ("scanline", SCANLINE)),
    "wait": (("frame", FRAME), ("scanline", SCANLINE), ("main", WORD), ("controller", WORD)),
    "mark": (("name", r"\w+"), ("frame", FRAME), ("scanline", SCANLINE)),
}

PROBE = r"""
local PROBE = CFG.probe

local function patchProbe()
    for i, byte in ipairs(PROBE.patch) do patchRom(PROBE.site + i - 1, byte) end
    if #PROBE.patch > 0 then log("patched", string.format("%08x", PROBE.site)) end
end

local function line() return emu:read16(0x04000006) end

local function setProbe()
    emu:setBreakpoint(function()
        if battleStarted then log("vb", emu:currentFrame(), line()) end
    end, S.VBlankIntr)
    emu:setBreakpoint(function()
        if battleStarted then
            log("wait", emu:currentFrame(), line(), string.format("%08x", emu:read32(S.gBattleMainFunc)),
                string.format("%08x", emu:read32(S.gBattlerControllerFuncs)))
        end
    end, S.WaitForVBlank)
    for name, address in pairs(PROBE.marks) do
        emu:setBreakpoint(function()
            if battleStarted then log("mark", name, emu:currentFrame(), line()) end
        end, address)
    end
end

-- Random() calls between the battle seed and the state now.
local function advances()
    local state, now = BATTLE_SEED, emu:read32(S.gRngValue)
    for count = 0, 200000 do
        if state == now then return count end
        state = (state * 1103515245 + 24691) & 0xFFFFFFFF
    end
    return -1
end

local function probeRun()
    patchProbe()
    if not PROBE.quiet then
        setBreakpoints()
        setProbe()
        startBattle()
        play()
        return
    end
    startBattle()
    local first = emu:currentFrame()
    if PROBE.suite then
        -- The suite's own inputs: advance(), stepped one frame at a time.
        local drive = coroutine.wrap(advance)
        for _ = 1, 6000 do
            drive()
            if awaiting(0) then break end
            coroutine.yield()
        end
    else
        -- B on a fixed beat, unrelated to when the battle goes idle.
        for i = 1, 6000 do
            if awaiting(0) then break end
            if i % 60 == 0 then emu:setKeys(B) elseif i % 60 == 3 then emu:setKeys(0) end
            coroutine.yield()
        end
    end
    assert(awaiting(0), "no first menu")
    log("quiet", emu:currentFrame() - first, advances(), emu:currentFrame())
end
"""


def load_harness(folder):
    spec = importlib.util.spec_from_file_location("abilitycure_battle", Path(folder).resolve() / "battle.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def call_site(battle, args, stem):
    """Address of the battle-start call to TryCureStatusOnEntry."""
    text = subprocess.run([battle.base.tool(args, "objdump"), "-d", f"{stem}.elf", "--no-show-raw-insn"],
                          check=True, capture_output=True, text=True).stdout
    body = re.search(r"<TryDoEventsBeforeFirstTurn>:\n(.*?)\n\n", text, re.S)[1]
    sites = re.findall(r"^\s*([0-9a-f]+):\s+bl\s+[0-9a-f]+ <TryCureStatusOnEntry>", body, re.M)
    if len(sites) != 1:
        sys.exit(f"{stem}.elf: expected one battle-start cure call, found {len(sites)}")
    return int(sites[0], 16)


def party_reads(battle, args, stem):
    """Return addresses of the GetMonData calls that open AbilityBattleEffects."""
    text = subprocess.run([battle.base.tool(args, "objdump"), "-d", f"{stem}.elf", "--no-show-raw-insn"],
                          check=True, capture_output=True, text=True).stdout
    body = re.search(r"<AbilityBattleEffects>:\n(.*?)\n\n", text, re.S)[1]
    calls = re.findall(r"^\s*([0-9a-f]+):\s+bl\s+[0-9a-f]+ <GetMonData\w*>", body, re.M)[:4]
    if len(calls) != 4:
        sys.exit(f"{stem}.elf: AbilityBattleEffects does not open with four GetMonData calls")
    return [int(a, 16) + 4 for a in calls]


def symbol_table(battle, args, stem):
    text = subprocess.run([battle.base.tool(args, "nm"), f"{stem}.elf"], check=True, capture_output=True,
                          text=True).stdout
    return {p[2]: int(p[0], 16) for p in (line.split() for line in text.splitlines()) if len(p) == 3}


def run(battle, args, work, game, variant, name, roms, stub):
    rom_name = f"pokefirered_rev1" if game == "firered" else "pokeleafgreen_rev1"
    if variant != "retail":
        rom_name = f"pokefireleafdefinitive_{game}"
    rom = roms[rom_name]
    spec = battle.CASES[name]
    folder = work / f"{game}-{variant}-{name}-{args.mode}"
    folder.mkdir()
    path = Path(shutil.copy(f"{rom['stem']}.gba", folder))
    log, script = folder / "run.log", folder / "autorun.lua"
    table = symbol_table(battle, args, rom["stem"])
    sym = dict(rom["sym"], WaitForVBlank=table["WaitForVBlank"], gBattleMainFunc=table["gBattleMainFunc"])
    marks = {"events": table["TryDoEventsBeforeFirstTurn"], "selection": table["HandleTurnActionSelectionState"],
             "chooseaction": table["PlayerHandleChooseAction"]}
    probe = {"quiet": args.mode != "trace", "suite": args.mode == "quiet-suite", "patch": [], "marks": marks, "site": 0}
    if variant != "retail":
        site = call_site(battle, args, rom["stem"])
        probe["site"] = site
        marks["cure_call"], marks["cure_return"] = site, site + 4
        marks["abilities"] = table["AbilityBattleEffects"]
        for index, address in enumerate(party_reads(battle, args, rom["stem"]), 1):
            marks[f"read{index}"] = address
        if variant == "nocure":
            probe["patch"] = list(NOP_CALL)
    fields = {key: spec[key] for key in ("trainer", "double", "aim", "link", "party", "foes")}
    fields.update(set=False, turns=[])
    cfg = {"log": str(log), "dir": folder.as_posix(), "stub": list(stub), "inverse": pow(1103515245, -1, 2 ** 32),
           "yesnobox": rom["opcodes"]["yesnobox"], "sym": sym, "sites": rom["sites"], "vblank": rom["vblank"],
           "helpers": list(rom["helpers"]), "returns": list(rom["returns"]), "case": fields, "probe": probe}
    text = (Path(args.abilitycure) / "battle_test.lua").read_text()
    steps = "    setBreakpoints()\n    startBattle()\n    play()\n"
    entry = "local main = coroutine.create"
    if text.count(steps) != 1 or text.count(entry) != 1:
        sys.exit("battle_test.lua no longer has the expected main routine")
    text = text.replace(steps, "    probeRun()\n").replace(entry, PROBE + "\n" + entry)
    script.write_text(f"local CFG = {battle.to_lua(cfg)}\n{text}")
    settings = Path(args.mgba).parent / "qt.ini"
    saved = settings.read_bytes() if settings.exists() else None
    try:
        settings.write_text(battle.base.autorun_entry(script))
        command = [args.mgba]
        for option in ("videoSync=0", "audioSync=0", "mute=1", "fpsTarget=600"):
            command += ["-C", option]
        process = subprocess.Popen(command + [str(path)])
        try:
            deadline = time.time() + args.timeout
            started = time.time() + 45
            while time.time() < deadline and process.poll() is None:
                if not log.exists() and time.time() > started:
                    break
                if log.exists() and "\ndone|" in log.read_text(errors="replace"):
                    break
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
    return log.read_text(errors="replace") if log.exists() else ""


# ---------------------------------------------------------------------------
# Reading a log
# ---------------------------------------------------------------------------
def iterations(text):
    """Main-loop iterations of a trace log, in order.

    An iteration starts when a VBlank interrupt releases the loop (scanline 160)
    and ends at WaitForVBlank. "used" is its length in scanlines; an iteration
    that saw a second VBlank overran its frame.
    """
    out, blanks, marks = [], 0, []
    for raw in text.splitlines():
        kind, *f = raw.split("|")
        if kind == "vb":
            blanks += 1
        elif kind == "mark":
            marks.append((f[0], int(f[2])))
        elif kind == "wait":
            scan = int(f[1])
            used = (scan - 160) % 228 + 228 * max(blanks - 1, 0)
            out.append({"used": used, "blanks": blanks, "line": scan, "main": int(f[2], 16) & ~1, "marks": marks})
            blanks, marks = 0, []
    return out


def shown(value):
    """A value for a diagnostic, cut short if it is long."""
    return repr(value) if len(value) <= 20 else f"{len(value)} characters starting {value[:12]!r}"


def number_problem(field, value, allowed):
    """Why value is not a number in allowed, or None. Syntax and length are checked before int()."""
    if len(value) <= len(str(allowed[-1])) and re.fullmatch("0|[1-9][0-9]*", value) and int(value) in allowed:
        return None
    span = "0..10 or 128..131" if allowed is OUTCOME else f"0..{allowed[-1]}"
    return f"field {field}: {shown(value)} is not a number in {span}"


def party_problem(value):
    entries = value.split(",")
    if len(entries) != 12:
        return f"field party: {len(entries)} status:HP entries, wanted 12"
    for index, entry in enumerate(entries):
        slot = f"{'player' if index < 6 else 'foe'} slot {index % 6 + 1}"
        pair = entry.split(":")
        if len(pair) != 2:
            return f"field {slot}: {shown(entry)} is not status:HP"
        problem = (number_problem(f"{slot} status", pair[0], STATUS1)
                   or number_problem(f"{slot} HP", pair[1], HP))
        if problem:
            return problem
    return None


def record_problem(record):
    """The first thing wrong with a record of a kind in RECORDS, or None."""
    fields, values = RECORDS[record[0]], record[1:]
    if len(values) != len(fields):
        names = ", ".join(name for name, _ in fields)
        return f"{len(values)} fields, wanted {len(fields)} ({names})"
    for (name, allowed), value in zip(fields, values):
        if allowed is None:
            problem = party_problem(value)
        elif isinstance(allowed, str):
            problem = None if re.fullmatch(allowed, value) else f"field {name}: {shown(value)} is not {allowed}"
        else:
            problem = number_problem(name, value, allowed)
        if problem:
            return problem
    return None


def completion(text, mode):
    """Why the log is not a finished run of this mode, or None."""
    records = [line.split("|") for line in text.splitlines()]
    done = [i for i, record in enumerate(records) if record[0] == "done"]
    if [records[i] for i in done] != [["done", "1"]] or done[0] != len(records) - 1:
        return 'the log does not end with exactly one "done|1"'
    kind = "end" if mode == "trace" else "quiet"
    found = [i for i, record in enumerate(records) if record[0] == kind]
    if found != [len(records) - 2]:
        return f'the log does not have exactly one "{kind}" record, directly before "done|1"'
    if mode == "trace" and records[-2][1:2] != ["menu"]:
        return f'line {len(records) - 1}: "end" record, field where: the run did not end at the first menu'
    for number, record in enumerate(records, 1):
        if record[0] != kind and (mode != "trace" or record[0] not in ("vb", "wait", "mark")):
            continue
        problem = record_problem(record)
        if problem:
            return f'line {number}: malformed "{record[0]}" record, {problem}'
    # OUTCOME is everything the game can store. At the first menu the battle is still on.
    if mode == "trace" and records[-2][2] != "0":
        return f'line {len(records) - 1}: "end" record, field outcome: {records[-2][2]} at the first menu, wanted 0'
    return None


def window(text):
    """Iterations from the first battle-start event to the first menu."""
    loop = iterations(text)
    starts = [i for i, it in enumerate(loop) if any(m[0] == "events" for m in it["marks"])]
    ends = [i for i, it in enumerate(loop) if any(m[0] == "chooseaction" for m in it["marks"])]
    if not starts or not ends:
        return None
    return loop[starts[0]:ends[0] + 1] or None  # the menu cannot come before the battle starts


def summarise(args, work):
    failed = False
    for game in args.games:
        for name in args.cases:
            results = {}
            for variant in VARIANTS:
                log = work / f"{game}-{variant}-{name}-{args.mode}" / "run.log"
                text = log.read_text(errors="replace") if log.exists() else ""
                errors = [l for l in text.splitlines() if l.startswith("error|")]
                problem = completion(text, args.mode)
                seen = None  # everything the verdict and the summary need, parsed before either
                if not (problem or errors):
                    if args.mode == "trace":
                        seen = window(text)
                        if seen is None:
                            problem = "no battle-start window"
                    else:
                        frames, calls = next(l for l in text.splitlines() if l.startswith("quiet|")).split("|")[1:3]
                        seen = (int(frames), int(calls))
                if problem or errors:
                    print(f"{game:<9} {name:<18} {variant:<7} INCOMPLETE {errors or problem}")
                    print(f"VERDICT {name} {game}-{variant} FAIL")
                    failed = True
                    continue
                print(f"VERDICT {name} {game}-{variant} PASS")  # the run reached the first menu
                results[variant] = seen
                if args.mode != "trace":
                    print(f"{game:<9} {name:<18} {variant:<7} frames={seen[0]} random_calls={seen[1]}")
                else:
                    print(f"{game:<9} {name:<18} {variant:<7} iterations={len(seen)} "
                          f"frames={sum(max(i['blanks'], 1) for i in seen)}")
                    for index, it in enumerate(seen):
                        marks = ",".join(f"{m}@{scan}" for m, scan in it["marks"])
                        print(f"    {index:>3} main={it['main']:08x} used={it['used']:>4} of 228 "
                              f"vblanks={it['blanks']} {marks}")
            if args.mode != "trace":
                retail = results.get("retail")
                for variant in ("def", "nocure"):
                    if retail and variant in results:
                        d = (results[variant][0] - retail[0], results[variant][1] - retail[1])
                        print(f"{game:<9} {name:<18} {variant}-retail frames={d[0]:+d} random_calls={d[1]:+d}")
                if args.parity:
                    # With either side missing there is nothing to compare, which is not a pass.
                    same = retail is not None and results.get("def") == retail
                    print(f"VERDICT parity-{name} {game}-def {'PASS' if same else 'FAIL'}")
                    failed = failed or not same
    return not failed


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--abilitycure", required=True, help="folder holding battle.py and battle_test.lua")
    parser.add_argument("--romdir", help="folder holding the .gba and .elf pairs; only read")
    parser.add_argument("--msys", default=r"C:\msys64")
    parser.add_argument("--mgba", help="a private copy: its qt.ini is rewritten for each run")
    parser.add_argument("--workdir", help="a new folder for this run, outside %%TEMP%%")
    parser.add_argument("--replay", help="summarise the logs in this folder; no mGBA")
    parser.add_argument("--mode", choices=("quiet", "quiet-suite", "trace"), default="quiet")
    parser.add_argument("--games", nargs="+", default=["firered"], choices=("firered", "leafgreen"))
    parser.add_argument("--cases", nargs="+", default=["pass-par"])
    parser.add_argument("--timeout", type=int, default=240)
    parser.add_argument("--parity", action="store_true",
                        help="quiet modes: fail unless Definitive matches retail's frames and RNG advances")
    args = parser.parse_args()
    if args.replay:
        sys.exit(0 if summarise(args, Path(args.replay)) else 1)
    battle = load_harness(args.abilitycure)
    work = Path(args.workdir).resolve()
    if work.exists() and any(work.iterdir()):
        parser.error(f"{work} is not empty")
    work.mkdir(parents=True, exist_ok=True)
    stub = battle.base.build_stub(args, work)
    roms = {}
    for game in args.games:
        for rom_name in (f"poke{game}_rev1", f"pokefireleafdefinitive_{game}"):
            roms[rom_name] = battle.load_rom(args, rom_name)
    for game in args.games:
        for name in args.cases:
            for variant in VARIANTS:
                run(battle, args, work, game, variant, name, roms, stub)
    sys.exit(0 if summarise(args, work) else 1)


if __name__ == "__main__":
    main()
