#!/usr/bin/env python3
"""Stuck Thunder/Thunderbolt audio: m4aMPlayImmInit against the sound interrupt.

m4aMPlayImmInit changes music tracks without the lock every other such routine
takes. If the VBlank sound update runs between its check of a track's start
flag and its clearing of the track, the update starts a note and the clear then
forgets it. The note is never ended; a looped sample sounds until reset.

Each case starts a new game with no save file, uses one move twice in a scripted
wild battle, wins with a third use and returns to the field.

  NAME-natural  the game is left alone
  NAME-N        during the first use, the main thread is held at the N-th track
                clear of the move until one VBlank interrupt has run
  NAME-off      battle animations disabled

The fadein and fadeback cases cover the other caller of that routine,
FadeInNewBGM. The player rides the bicycle from Lavender Town to Route 8 and
back, which makes the game fade in each map's music.

  fadein-natural   both crossings are left alone
  fadein-N         held at the N-th music track clear of the first crossing
  fadeback-N       held at the N-th music track clear of the return crossing

With --expect stuck a held case must leave a looped note with PCM output,
except for those listed as clean or as leaving a tone-generator note.

A held fade-in case must record one hold and one resume, of the track clear it
names. The music player must be locked at the hold under --expect clean and
unlocked under --expect stuck, whatever the case goes on to leave behind.

Build the ROMs first (make compare_firered_rev1; make fireleafdefinitive_firered
and so on). Give --expect stuck for stock and pre-fix ROMs and --expect clean
for fixed ROMs. ROM paths are given without extension, with their .elf beside
them. --rejudge applies the verdicts to logs already in the work folder without
running mGBA:
    --expect stuck --roms pokefirered_rev1 build/thunderaudio-test/prefix/pokefireleafdefinitive_firered
    --expect clean --roms pokefireleafdefinitive_firered pokefireleafdefinitive_leafgreen
"""
import argparse
import importlib.util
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

SITES = "Cmd_critcalc Cmd_accuracycheck Cmd_adjustnormaldamage Cmd_seteffectwithchance".split()
SYMBOLS = SITES + """CB2_Overworld BattleMainCB2 gMain gPlayerParty gEnemyParty gBattleMons gBattleOutcome
gBattlerControllerFuncs HandleInputChooseMove gRngValue gSaveBlock1Ptr gSaveBlock2Ptr Random
ZeroPlayerPartyMons ScriptGiveMon SetMonMoveSlot FlagSet CreateScriptedWildMon StartScriptedWildBattle
gSoundInfo gMPlayInfo_BGM gMPlayInfo_SE1 gMPlayInfo_SE2 gMPlayInfo_SE3 gMPlayTrack_BGM gMPlayTrack_SE1
gMPlayTrack_SE2 gMPlayTrack_SE3 gPokemonCryTracks m4aSongNumStart m4aMPlayAllStop m4aMPlayImmInit
FadeInNewBGM MapMusicMain AddBagItem SetWarpDestination DoWarp""".split()

INVERSE = pow(1103515245, -1, 1 << 32)  # undoes ISO_RANDOMIZE1's multiplier
MOVES = {"thunder": 87, "thunderbolt": 85, "tackle": 33}
# Track clears to hold at, per move. A natural run logs all of them ("imm").
# The ones listed leave a looped note stuck on stock ROMs: the move's own sounds,
# and for thunder-11 and thunderbolt-15 the foe's Splash. Tackle is not immune
# when held, so its natural run is the control.
STUB_GMAIN = 0x030030F0  # assembled into tests/roamer/stub.s; the Switch revisions differ
CASES = (["thunder-natural", "thunderbolt-natural", "tackle-natural", "thunder-off", "thunderbolt-off"]
         + [f"thunder-{n}" for n in (1, 7, 11)] + [f"thunderbolt-{n}" for n in (1, 7, 9, 15)] + ["tackle-1"])
# Held cases that unfixed code survives too, so they are clean under either
# expectation: a sound's second (noise) track, the first track of the "super
# effective" sound, Tackle's later clears, and the music tracks whose orphan is
# never made or is replaced by a later note on the same tone generator.
CLEAN_WHEN_HELD = ({f"thunder-{n}" for n in (2, 4, 6, 8, 9)}
                   | {f"thunderbolt-{n}" for n in (2, 4, 6, 8, 10, 12, 13)} | {"tackle-2", "tackle-3"}
                   | {f"fadein-{n}" for n in (6, 7, 8)} | {f"fadeback-{n}" for n in (1, 3, 4, 5, 6, 7, 8)})
# Unfixed code orphans a tone-generator note here. It stays on after every player
# is stopped, but has no sample to loop and is not part of the PCM output.
PSG_WHEN_HELD = {"fadein-3", "fadein-4", "fadein-9"}
ID_NUMBER = 0x68736D53  # m4a's marker for an unlocked music player
CROSSINGS = {1: "mus_route3", 2: "mus_lavender"}  # song faded in by each bicycle crossing


def symbols(args, rom):
    """Addresses the script needs, and names for song headers and samples."""
    text = subprocess.run([tool(args, "nm"), "-n", str(REPO / f"{rom}.elf")], check=True,
                          capture_output=True, text=True).stdout
    found, names = {}, {}
    for parts in (line.split() for line in text.splitlines()):
        if len(parts) == 3:
            found.setdefault(parts[2], []).append(int(parts[0], 16))
            if int(parts[0], 16) >= 0x08000000 and parts[2].startswith(("se_", "mus_", "DirectSoundWaveData_")):
                names[int(parts[0], 16)] = parts[2]
    missing = set(SYMBOLS + ["HandleInputChooseAction"]) - set(found)
    if missing:
        sys.exit(f"{rom}.elf is missing symbols: {sorted(missing)}")
    table = {name: found[name][0] for name in SYMBOLS}
    table["HandleInputChooseAction"] = max(a for a in found["HandleInputChooseAction"]
                                           if a < table["HandleInputChooseMove"])
    functions = sorted(a for values in found.values() for a in values)
    sites = {name: (table[name], next(a for a in functions if a > table[name])) for name in SITES}
    table["MapMusicMainEnd"] = next(a for a in functions if a > table["MapMusicMain"])

    start = table["m4aMPlayImmInit"]
    listing = subprocess.run([tool(args, "objdump"), "-d", f"--start-address={start:#x}",
                              f"--stop-address={start + 0x80:#x}", str(REPO / f"{rom}.elf")],
                             check=True, capture_output=True, text=True).stdout
    clears = [int(line.split(":")[0], 16) for line in listing.splitlines()
              if "\tbl\t" in line and "<Clear64byte>" in line]
    if not clears:
        sys.exit(f"{rom}.elf: no Clear64byte call in m4aMPlayImmInit")
    return table, sites, clears[0], names


def build_spin(args, work):
    obj, binary = work / "spin.o", work / "spin.bin"
    subprocess.run([tool(args, "as"), "-mcpu=arm7tdmi", "-mthumb", str(HERE / "spin.s"), "-o", str(obj)], check=True)
    subprocess.run([tool(args, "objcopy"), "-O", "binary", "-j", ".text", str(obj), str(binary)], check=True)
    return binary.read_bytes()


def number(text, base=10):
    """The unsigned number a log field holds, or None when it does not hold one."""
    digits = "0123456789abcdef"[:base]
    return int(text, base) if text and set(text.lower()) <= set(digits) else None


def parse(log):
    result = {"imm": [], "orphan": [], "snap": {}, "chan": [], "turnframes": [],
              "held": [], "resumed": [], "fadein": [], "faded": []}
    if not log.exists():
        return result
    for line in log.read_text(errors="replace").splitlines():
        kind, *fields = line.split("|")
        if kind in ("imm", "orphan", "chan", "turnframes", "held", "resumed", "fadein", "faded"):
            result[kind].append(fields)
        elif kind == "snap":
            # A value that is not a number is kept as text, for judge to report.
            result["snap"][fields[0]] = [v if number(v) is None else number(v) for v in fields[1:]]
        else:
            result[kind] = "|".join(fields)
    return result


def pcm_peak(seen):
    """The recorded output peak, or None when it is missing or not a sample magnitude."""
    text = seen.get("pcm", "")
    return int(text) if text.isdigit() and int(text) <= 128 else None


def expected(expect, case):
    """What a case should leave behind: "clean", "stuck" or "psg"."""
    if expect == "clean" or not case.split("-")[1].isdigit() or case in CLEAN_WHEN_HELD:
        return "clean"
    return "psg" if case in PSG_WHEN_HELD else "stuck"


def final_problems(wanted, seen):
    """Checks on what is left once every player has been stopped, and on recovery."""
    problems = []
    orphaned, looped = seen["snap"]["silenced"][:2]
    psg = seen["snap"]["silenced"][5:]  # not recorded by earlier versions of the script
    listed = [row for row in seen["chan"] if row[0] == "silenced"]
    peak = pcm_peak(seen)
    if peak is None:
        problems.append(f"no valid PCM peak was recorded: {seen.get('pcm')!r}")
    if wanted == "clean":
        if psg and psg[0]:
            problems.append(f"a tone generator is still sounding (mask {psg[0]})")
        if peak:
            problems.append(f"output after stopping all players, PCM peak {peak}")
        if orphaned or looped or listed:
            problems.append(f"final snapshot has {max(orphaned, len(listed))} orphaned channel(s), {looped} looped")
    elif wanted == "psg":
        if not (orphaned > 0 and looped == 0 and peak == 0 and psg and psg[0]):
            problems.append("expected a stuck tone-generator note and none was left")
    elif not (looped > 0 and peak):
        problems.append("expected a stuck note and none was left")
    if seen.get("field") != "1":
        problems.append("the player could not walk")
    if int(seen.get("bgm", 0)) <= 0:
        problems.append("field music clock did not advance")
    if seen.get("se") != "1|1":
        problems.append(f"a new sound effect did not start and end: {seen.get('se')}")
    return problems


def final_detail(seen):
    orphaned, looped = seen["snap"]["silenced"][:2]
    peak = pcm_peak(seen)
    samples = sorted({row[6] for row in seen["chan"] if row[0] == "silenced"})
    psg = seen["snap"]["silenced"][5:]
    state = ("STUCK" if looped and peak else "STUCK-PSG" if orphaned and psg and psg[0]
             else "silent" if peak == 0 and not orphaned else "CHECK")
    tone = f" psg={psg[0]}" if psg else ""
    samples = [s for s in samples if int(s, 16)]
    return f"after_stop_all={orphaned} looped={looped} pcm_peak={peak}{tone} {state}", samples


def snapshot_problem(seen, need_mask):
    """What is wrong with the record of the final snapshot, or None."""
    values = seen["snap"]["silenced"]
    if len(values) < 5 or not all(isinstance(v, int) for v in values[:5]):
        return f"the final snapshot record is malformed: {values}"
    mask = values[5:]  # battle logs from earlier versions of the script have none
    if not mask:
        return "no tone-generator mask was recorded in the final snapshot" if need_mask else None
    if len(mask) != 1 or not isinstance(mask[0], int) or mask[0] > 15:
        return f"the tone-generator mask is not a four-bit number: {mask}"
    return None


def hold_problems(expect, crossing, variant, seen):
    """Checks that a fade case was held where its name says, or not at all."""
    held, resumed = seen["held"], seen["resumed"]
    injected = [row for row in seen["imm"] if row[-1] == "1"]
    if not variant.isdigit():
        if held or resumed or injected:
            return [f"the natural case was held: held={held} resumed={resumed} injected={injected}"]
        return []
    if len(held) != 1 or len(held[0]) != 7:
        return [f"wanted exactly one complete hold record, got {held}"]
    turn, clear, _, player, _, lock, counter = held[0]
    problems = []
    if player != "BGM":
        problems.append(f"the hold was on the {player} player, not the music player")
    if turn != str(crossing):
        problems.append(f"held in crossing {turn}, wanted {crossing}")
    if clear != variant:
        problems.append(f"held at track clear {clear}, wanted {variant}")
    if len(injected) != 1 or injected[0][:5] != held[0][:5]:
        problems.append(f"the hold does not match the injected clear: {injected}")
    # A fixed build holds the player's lock here; before the fix it is free.
    wanted = ID_NUMBER + 1 if expect == "clean" else ID_NUMBER
    if number(lock, 16) != wanted:
        problems.append(f"lock at the hold was {lock!r}, wanted {wanted:08x}")
    if len(resumed) != 1 or len(resumed[0]) != 2 or resumed[0][0] != variant:
        problems.append(f"wanted exactly one resume of track clear {variant}, got {resumed}")
    else:
        before, after = number(counter), number(resumed[0][1])
        if before is None or after is None or after <= before:
            problems.append(f"the VBlank counter did not advance during the hold ({counter!r} to {resumed[0][1]!r})")
    return problems


def judge_fade(expect, case, seen, names):
    name, variant = case.split("-")
    needed = {"silenced"}
    if not needed <= set(seen["snap"]):
        return [f"missing snapshots {needed - set(seen['snap'])}"], ""
    broken = snapshot_problem(seen, need_mask=True)
    if broken:
        return [broken], ""
    crossing = 1 if name == "fadein" else 2
    problems, where = hold_problems(expect, crossing, variant, seen), ""
    if variant.isdigit() and len(seen["held"]) == 1 and len(seen["held"][0]) == 7:
        row = seen["held"][0]
        state = {ID_NUMBER: "free", ID_NUMBER + 1: "taken"}.get(number(row[5], 16), row[5])
        where = f"held={row[3]}[{row[4]}] lock={state} "

    faded = {int(row[0]): row for row in seen["faded"]}
    for index, song in CROSSINGS.items():
        label = f"crossing {index}"
        if not any(row[0] == str(index) and row[3] == "1" for row in seen["fadein"]):
            problems.append(f"{label}: MapMusicMain did not call FadeInNewBGM")
        if not any(row[0] == str(index) and row[3] == "BGM" for row in seen["imm"]):
            problems.append(f"{label}: no music track was cleared by m4aMPlayImmInit")
        if index not in faded:
            problems.append(f"{label}: no record of the finished fade")
            continue
        _, header, status, fade_oi, fade_ov, clock, ident, volumes, peak = faded[index]
        status, volumes = int(status, 16), [int(v) for v in volumes.split(",")]
        if names.get(int(header, 16)) != song:
            problems.append(f"{label}: playing {names.get(int(header, 16), header)}, wanted {song}")
        if not status & 0xFFFF or status >> 31:
            problems.append(f"{label}: the music is not playing (status {status:#x})")
        if (int(fade_oi), int(fade_ov)) != (0, 256) or set(volumes) != {64}:
            problems.append(f"{label}: the fade did not complete (speed {fade_oi}, volume {fade_ov}, tracks {volumes})")
        if int(clock) <= 0:
            problems.append(f"{label}: the music clock did not advance")
        if int(ident, 16) != ID_NUMBER:
            problems.append(f"{label}: the music player was left locked ({ident})")
        if int(peak) <= 0:
            problems.append(f"{label}: no PCM output while the music played")

    wanted = expected(expect, case)
    clean = wanted == "clean" and (expect == "clean" or not variant.isdigit())
    problems += final_problems(wanted, seen)
    for index in CROSSINGS:
        if clean and seen["snap"].get(f"crossing{index}", [None])[0] != 0:
            problems.append(f"crossing {index}: an orphaned channel remained after the fade")
    if clean and seen["orphan"]:
        problems.append(f"orphaned channels appeared: {seen['orphan']}")
    final, samples = final_detail(seen)
    clears = "/".join(str(sum(row[0] == str(i) and row[3] == "BGM" for row in seen["imm"])) for i in CROSSINGS)
    music = "/".join(row[8] for row in seen["faded"])
    detail = (f"{where}bgm_clears={clears} music_peak={music} orphans_seen={len(seen['orphan'])} {final}"
              f"{' ' + ','.join(names.get(int(s, 16), s) for s in samples) if samples else ''}")
    return problems, detail


def judge(expect, case, seen, names):
    """The problems with one finished case, and a summary of it."""
    try:
        return (judge_fade if case.startswith("fade") else judge_battle)(expect, case, seen, names)
    except (ValueError, KeyError, IndexError, TypeError) as error:
        return [f"required evidence is missing or malformed: {error!r}"], ""


def judge_battle(expect, case, seen, names):
    name, variant = case.split("-")
    needed = {"menu1", "menu2", "field", "silenced"}
    if not needed <= set(seen["snap"]):
        return [f"missing snapshots {needed - set(seen['snap'])}"], ""
    broken = snapshot_problem(seen, need_mask=False)
    if broken:
        return [broken], ""
    problems = []
    injected = [row for row in seen["imm"] if row[0] == "1" and row[-1] == "1"]
    if variant.isdigit() and not injected:
        problems.append("the move never reached that track clear")
    if seen["held"] and not seen["resumed"]:
        problems.append("execution did not resume after the hold")
    if seen.get("outcome") != "1":
        problems.append(f"battle outcome {seen.get('outcome')}, wanted 1 (won)")
    problems += final_problems(expected(expect, case), seen)
    # Unfixed code held on a noise track orphans a note that then ends by itself,
    # so sightings during the run are only a failure where none should happen.
    if (expect == "clean" or not variant.isdigit()) and seen["orphan"]:
        problems.append(f"orphaned channels appeared: {seen['orphan']}")

    where = ""
    if injected:
        row = injected[0]
        where = f"held={names.get(int(row[5], 16), row[5])}/{row[3]}[{row[4]}] "
    final, samples = final_detail(seen)
    frames = "/".join(row[1] for row in seen["turnframes"])
    detail = (f"{where}clears={sum(row[0] == '1' for row in seen['imm'])} "
              f"orphans_seen={len(seen['orphan'])} left_in_field={seen['snap']['field'][0]} "
              f"{final}{' ' + ','.join(names.get(int(s, 16), s) for s in samples) if samples else ''} turns={frames}")
    return problems, detail


def run(args, work, mgba, rom, case, stub, spin, syms):
    sym, sites, clear, names = syms
    name, variant = case.split("-")
    folder = work / f"{rom.replace('/', '_').replace(chr(92), '_')}-{case}"
    if args.rejudge:
        if not (folder / "run.log").exists():
            return [f"no log at {folder / 'run.log'}"], ""
        return verdict(args, case, folder / "run.log", names)
    assert stub.count(struct.pack("<I", STUB_GMAIN)) == 1
    stub = stub.replace(struct.pack("<I", STUB_GMAIN), struct.pack("<I", sym["gMain"]))
    shutil.rmtree(folder, ignore_errors=True)
    folder.mkdir()
    path = Path(shutil.copy(REPO / f"{rom}.gba", folder))
    log, script = folder / "run.log", folder / "autorun.lua"
    table = ",".join(f"{k}={v}" for k, v in sym.items())
    cfg = (f"local CFG = {{move={MOVES.get(name, 0)}, anims={'false' if variant == 'off' else 'true'}, "
           f"fade={'true' if name.startswith('fade') else 'false'}, turn={2 if name == 'fadeback' else 1}, "
           f"inject={int(variant) if variant.isdigit() else 0}, log=[[{log}]], dir=[[{folder.as_posix()}]], "
           f"clear={clear}, inverse={INVERSE}, stub={{{','.join(map(str, stub))}}}, "
           f"spin={{{','.join(map(str, spin))}}}, sym={{{table}}}, "
           f"sites={{{','.join(f'{k}={{{a},{b}}}' for k, (a, b) in sites.items())}}}}}\n")
    script.write_text(cfg + (HERE / "thunderaudio_test.lua").read_text())
    (mgba.parent / "qt.ini").write_text(autorun_entry(script))
    command = [str(mgba)]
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
    return verdict(args, case, log, names)


def verdict(args, case, log, names):
    seen = parse(log)
    if "error" in seen or "done" not in seen:
        reason = seen.get("error") or ("script ran but did not finish" if "started" in seen else "script never ran")
        return [f"{reason} (see {log})"], ""
    return judge(args.expect, case, seen, names)


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--mgba", default=r"C:\mGBA-0.11.0",
                        help="portable mGBA folder; copied into the work folder, never written to")
    parser.add_argument("--msys", default=r"C:\msys64")
    parser.add_argument("--workdir", default=str(REPO / "build" / "thunderaudio-test"),
                        help="must be outside %%TEMP%%, or mGBA stops on a warning dialog")
    parser.add_argument("--expect", choices=("stuck", "clean"), required=True)
    parser.add_argument("--roms", nargs="+", required=True)
    parser.add_argument("--cases", nargs="+", default=CASES)
    parser.add_argument("--rejudge", action="store_true",
                        help="judge the logs already in the work folder; nothing is run or written")
    parser.add_argument("--timeout", type=int, default=300, help="seconds per mGBA run")
    args = parser.parse_args()

    work = Path(args.workdir)
    emulator = work / "mgba"
    mgba = emulator / "mGBA.exe"
    stub = spin = None
    if not args.rejudge:
        work.mkdir(parents=True, exist_ok=True)
        if not mgba.exists():
            shutil.copytree(args.mgba, emulator, dirs_exist_ok=True)
        stub, spin = build_stub(args, work), build_spin(args, work)
    failed = 0
    for rom in args.roms:
        syms = symbols(args, rom)
        for case in args.cases:
            try:
                problems, detail = run(args, work, mgba, rom, case, stub, spin, syms)
            except (OSError, ValueError, KeyError, IndexError) as error:
                problems, detail = [repr(error)], ""
            failed += bool(problems)
            result = "FAIL: " + "; ".join(problems) if problems else "PASS"
            print(f"{case:<20} {rom}  {detail}  {result}", flush=True)
    print(f"{failed} case(s) failed")
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
