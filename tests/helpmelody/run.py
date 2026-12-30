#!/usr/bin/env python3
"""Help during the Poke Flute and Jigglypuff melodies.

Both melodies play on the SE2 sound player while their event counts down a
fixed wait. Entering Help stops SE1 and SE2 and freezes the event, so without
the fix the melody is gone and the rest of the wait is silent.

Build the ROMs first (make compare_firered_rev1; make
fireleafdefinitive_firered). Each run starts a new game with no save file, so
no existing save is read or written. To compare with a build from before the
fix, keep its .gba and .elf together and pass the path without extension:

  python -I tests/helpmelody/run.py --roms stock=pokefirered_rev1 \
      prefix=build/helpmelody-test/prefix/pokefireleafdefinitive_firered \
      fixed=pokefireleafdefinitive_firered

The "stock" and "prefix" builds are expected to lose the melody. "fixed" must
sound on the same game frames as the run without Help, apart from the note held
when Help opened (the sound engine releases it and resumes at the next note),
and the event must end as it does without Help.

replay.py judges the logs of earlier runs with the same expectations.

mGBA reads its autorun script from qt.ini beside the executable, so --mgba must
be a private portable copy that nothing else is using.
"""
import argparse
import json
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
sys.path.insert(0, str(HERE.parent / "roamer"))
from run import autorun_entry, build_stub, read_log, tool  # noqa: E402

SYMBOLS = """CB2_Overworld gMain gSaveBlock1Ptr gPlayerParty gTasks sLockFieldControls sInHelpSystem sFanfareCounter
gMPlayInfo_BGM gMPlayInfo_SE1 gMPlayInfo_SE2 gMPlayTrack_BGM gMPlayTrack_SE2 gSoundInfo gCgbChans gSongTable
ZeroPlayerPartyMons ScriptGiveMon FlagSet AddBagItem SetWarpDestination DoWarp PlayFanfare""".split()

MAPS = {"pallet": "PalletTown", "pewter": "PewterCity_PokemonCenter_1F", "route12": "Route12"}

# name: (scene, plan, open the first-time Help welcome during the melody)
SCENARIOS = {f"{scene}-{plan}": (scene, plan, False)
             for scene in ("jigglypuff", "flute_field", "snorlax")
             for plan in ("none", "once", "start", "long", "late", "tail", "held", "twice", "nav", "after")}
SCENARIOS.update({
    # The first-time welcome only appears if Help was never opened before.
    "jigglypuff-nowarmup": ("jigglypuff", "none", True),
    "flute_field-nowarmup": ("flute_field", "none", True),
    "jigglypuff-intro": ("jigglypuff", "once", True),
    "flute_field-intro": ("flute_field", "once", True),
    "flute_bag-none": ("flute_bag", "none", False),
    "flute_bag-once": ("flute_bag", "once", False),
    "other_fanfare-none": ("other_fanfare", "none", False),
    "other_fanfare-once": ("other_fanfare", "once", False),
    "ordinary": ("ordinary", "none", False),
})
MELODY_SCENES = ("jigglypuff", "flute_field", "flute_bag", "snorlax")
EVENTS = {"jigglypuff": "released", "snorlax": "battle", "flute_field": "status:0",
          "flute_bag": "status:0", "other_fanfare": "done", "ordinary": "done"}
HELP_ENTRIES = {"none": 0, "twice": 2}  # every other plan opens Help once
# The hold the Lua plan asks for. Opening and closing Help only add frames.
MIN_HELP_FRAMES = {"long": 900}

# What each kind of reading looks like in a log.
COUNT, TEXT = r"\d+", r".+"
FRAME_OR_NEVER = r"\d+|never"
SPANS = r"(\d+-\d+(,\d+-\d+)*)?"
PER_ENTRY = r"((-1|\d+)(/(-1|\d+))*)?"  # one number per Help entry


def symbols(args, rom):
    text = subprocess.run([tool(args, "nm"), str(rom.with_suffix(".elf"))], check=True,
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


def map_ids():
    groups = json.loads((REPO / "data/maps/map_groups.json").read_text())
    ids = {}
    for group, name in enumerate(groups["group_order"]):
        for number, folder in enumerate(groups[name]):
            ids[folder] = group + 256 * number
    return {key: ids[folder] for key, folder in MAPS.items()}


def songs():
    text = (REPO / "include/constants/songs.h").read_text()
    return {int(value): name for name, value in re.findall(r"#define\s+((?:MUS|SE)_\w+)\s+(\d+)\b", text)}


def lua_table(mapping):
    return "{" + ",".join(f"[{k!r}]={v!r}" if isinstance(k, int) else f"{k}={v!r}" for k, v in mapping.items()) + "}"


def run_one(args, work, label, rom, scenario, stub, sym):
    scene, plan, intro = SCENARIOS[scenario]
    folder = work / label / scenario
    shutil.rmtree(folder, ignore_errors=True)
    folder.mkdir(parents=True)
    path = Path(shutil.copy(rom.with_suffix(".gba"), folder))
    log, script = folder / "run.log", work / "autorun.lua"
    names = songs()
    cfg = (f"local CFG = {{scene='{scene}', plan='{plan}', intro={str(intro).lower()}, "
           f"log=[[{log}]], dir=[[{folder.as_posix()}]], maps={lua_table(map_ids())}, songs={lua_table(names)}, "
           f"song_count={max(names) + 1}, mus_obtain_item={next(k for k, v in names.items() if v == 'MUS_OBTAIN_ITEM')}, "
           f"stub={{{','.join(map(str, stub))}}}, sym={lua_table(sym)}}}\n")
    script.write_text(cfg + (HERE / "helpmelody_test.lua").read_text())
    (Path(args.mgba).parent / "qt.ini").write_text(autorun_entry(script))
    command = [args.mgba]
    for option in ("videoSync=0", "audioSync=0", "mute=1", f"fpsTarget={args.fps}"):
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
    return load(log)


def load(log):
    """A run's readings from its log, marked "failed" if the script did not finish."""
    result = read_log(log)
    if "error" in result or "done" not in result:
        result["failed"] = result.get("error") or ("did not finish" if result else "script never ran")
    return result


def spans(text):
    """Game frames in a list of ranges such as "0-60,90-414"."""
    frames = set()
    for part in filter(None, text.split(",")):
        first, last = map(int, part.split("-"))
        frames.update(range(first, last + 1))
    return frames


def lost_more_than_held_notes(result, reference):
    """Differences from the run without Help that a pause does not explain."""
    heard, wanted = spans(result["melody_sound_frames"]), spans(reference["melody_sound_frames"])
    entries = [int(x) for x in result["help_entry_frames"].split("/") if x]
    missing = sorted(wanted - heard)
    starts = [f for f in missing if f - 1 not in missing]
    problems = []
    if any(min((abs(start - entry) for entry in entries), default=99) > 2 for start in starts):
        problems.append(f"sound missing away from Help: from frames {starts}, Help at {entries}")
    # The longest note is the flute's last one: about 100 frames with its release.
    if len(missing) > 100 * len(entries):
        problems.append(f"{len(missing)} frames of the melody missing")
    if len(heard - wanted) > 2:
        problems.append(f"{len(heard - wanted)} frames sound that are silent without Help")
    return problems


def required(scene, plan="none"):
    """The readings a run must have, and the shape of each."""
    if scene == "ordinary":
        keys = {"event": TEXT, "before_bgm_vol": COUNT}
        for i in (1, 2, 3):
            keys.update({f"open{i}_bgm": TEXT, f"open{i}_bgm_vol": COUNT, f"closed{i}_bgm": TEXT,
                         f"closed{i}_bgm_vol": COUNT, f"closed{i}_bgm_notes": COUNT})
        return keys
    keys = dict.fromkeys(("help_entries", "blip_frames_se1", "blip_frames_se2", "melody_max_clock",
                          "melody_audible_in_help", "melody_audible_after_help", "end_bgm_vol",
                          "end_locked", "end_help", "event_done_game_frame", "bgm_back_game_frame"), COUNT)
    keys.update(dict.fromkeys(("help_entry_frames", "melody_clock_at_entry", "melody_clock_at_exit"), PER_ENTRY))
    keys.update(dict.fromkeys(("event", "end_bgm", "end_bgm_state"), TEXT))
    keys.update(melody_sound_frames=SPANS, melody_resume_after_close=FRAME_OR_NEVER)
    if plan in MIN_HELP_FRAMES:
        keys["help_frames"] = COUNT
    return keys


def unreadable(result, scene, plan="none"):
    problems = []
    for key, shape in required(scene, plan).items():
        if key not in result:
            problems.append(f"missing reading {key}")
        elif not re.fullmatch(shape, result[key]):
            problems.append(f"malformed reading {key}={result[key]!r}")
    return problems


def per_entry(text):
    return [int(x) for x in text.split("/") if x]


def judge(label, scenario, result, reference):
    """Problems with one run. reference is the same ROM's run without Help."""
    if "failed" in result:
        return [result["failed"]]
    scene, plan, intro = SCENARIOS[scenario]
    problems = unreadable(result, scene, plan)
    if problems:
        return problems

    def want(key, value):
        if result[key] != str(value):
            problems.append(f"{key}={result[key]} wanted {value}")

    want("event", EVENTS[scene])
    if scene == "ordinary":
        for i in (1, 2, 3):
            want(f"open{i}_bgm_vol", int(result["before_bgm_vol"]) // 2)
            want(f"closed{i}_bgm_vol", result["before_bgm_vol"])
            want(f"closed{i}_bgm", result[f"open{i}_bgm"])
            want(f"closed{i}_bgm_notes", 1)
        return problems

    want("end_help", 0)
    if reference is None or "failed" in reference:
        return problems + ["no run without Help to compare with"]
    bad = unreadable(reference, scene)
    if bad:
        return problems + [f"run without Help: {problem}" for problem in bad]

    entries = HELP_ENTRIES.get(plan, 1)
    want("help_entries", entries)
    if plan in MIN_HELP_FRAMES and int(result["help_frames"]) < MIN_HELP_FRAMES[plan]:
        problems.append(f"help_frames={result['help_frames']} wanted at least {MIN_HELP_FRAMES[plan]}")
    for key in ("help_entry_frames", "melody_clock_at_entry", "melody_clock_at_exit"):
        if len(per_entry(result[key])) != entries:
            problems.append(f"{key}={result[key]!r} wanted {entries} reading(s)")

    # Navigating Help and leaving the first-time welcome make a menu sound.
    # Retail plays it on SE2, over the melody; the fix moves it to SE1.
    menu = plan == "nav" or (intro and plan != "none")
    if not menu:
        want("blip_frames_se1", 0)
        want("blip_frames_se2", 0)
    elif label == "fixed":
        if int(result["blip_frames_se1"]) == 0:
            problems.append("no menu sound on SE1")
        if int(result["blip_frames_se2"]):
            problems.append(f"menu sound on SE2 for {result['blip_frames_se2']} frames")
    else:
        want("blip_frames_se1", 0)
        if int(result["blip_frames_se2"]) == 0:
            problems.append("no menu sound on SE2")

    # While Help is open the melody is silent and its clock stands still.
    want("melody_audible_in_help", 0)
    for entry, after in zip(per_entry(result["melody_clock_at_entry"]), per_entry(result["melody_clock_at_exit"])):
        # -1: the retail menu sound has taken SE2 from the stopped melody.
        expected = -1 if menu and label != "fixed" else entry
        if entry < 0:
            problems.append("no melody on SE2 when Help opened")
        elif after != expected:
            problems.append(f"melody clock at Help exit is {after}, wanted {expected} ({entry} at entry)")

    same = ["event_done_game_frame", "bgm_back_game_frame", "end_bgm", "end_bgm_state", "end_bgm_vol", "end_locked"]
    for key in same:
        # The event, map music and final state never depend on Help.
        got, wanted = result[key], reference[key]
        if key.endswith("game_frame"):
            if abs(int(got) - int(wanted)) > 2:
                problems.append(f"{key}={got}, {wanted} without Help")
        elif got != wanted:
            problems.append(f"{key}={got}, {wanted} without Help")

    opened = plan != "none"
    # Retail loses a melody that Help interrupts. Other fanfares still are lost.
    cut = opened and plan != "after" and (
        scene == "other_fanfare" or (scene in MELODY_SCENES and label != "fixed"))
    if cut:
        want("melody_audible_after_help", 0)
        want("melody_resume_after_close", "never")
        if int(result["melody_max_clock"]) >= int(reference["melody_max_clock"]):
            problems.append("expected the melody to be cut short")
    elif scene in MELODY_SCENES:
        # The whole melody plays: same length in engine ticks, notes after Help.
        # After the last note the silent tail may be cut anywhere, so skip that.
        if plan != "after" and abs(int(result["melody_max_clock"]) - int(reference["melody_max_clock"])) > 2:
            problems.append(f"melody_max_clock={result['melody_max_clock']}, "
                            f"{reference['melody_max_clock']} without Help")
        problems += lost_more_than_held_notes(result, reference)
        # A note held at Help open is not restarted, so after the last one
        # starts (tail, held) there may be nothing left to hear.
        if opened and plan not in ("after", "tail", "held") and result["melody_resume_after_close"] == "never":
            problems.append("melody not heard after Help")
    return problems


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--mgba", default=str(REPO / "build" / "mgba" / "mGBA.exe"))
    parser.add_argument("--msys", default=r"C:\msys64")
    parser.add_argument("--workdir", default=str(REPO / "build" / "helpmelody-test"),
                        help="must be outside %%TEMP%%, or mGBA stops on a warning dialog")
    parser.add_argument("--roms", nargs="+", default=["fixed=pokefireleafdefinitive_firered"],
                        help="label=path without extension; labels: stock, prefix, fixed")
    parser.add_argument("--scenarios", nargs="+", default=list(SCENARIOS), choices=list(SCENARIOS))
    parser.add_argument("--fps", type=int, default=600)
    parser.add_argument("--timeout", type=int, default=240, help="seconds per mGBA run")
    args = parser.parse_args()

    work = Path(args.workdir).resolve()
    work.mkdir(parents=True, exist_ok=True)
    stub = build_stub(args, work)
    failed, everything = 0, {}
    for spec in args.roms:
        label, _, name = spec.partition("=")
        if label not in ("stock", "prefix", "fixed"):
            parser.error(f"unknown label in {spec}")
        rom = (REPO / name).resolve()
        sym = symbols(args, rom)
        results = everything[label] = {}
        for scenario in args.scenarios:
            scene, plan, intro = SCENARIOS[scenario]
            base = f"{scene}-nowarmup" if intro else f"{scene}-none"
            if scene != "ordinary" and base not in results:
                results[base] = run_one(args, work, label, rom, base, stub, sym)
            if scenario not in results:
                results[scenario] = run_one(args, work, label, rom, scenario, stub, sym)
            result = results[scenario]
            problems = judge(label, scenario, result, results.get(base))
            failed += bool(problems)
            keys = ("help_frames", "blip_frames_se1", "blip_frames_se2", "melody_max_clock", "melody_audible", "melody_audible_after_help",
                    "melody_resume_after_close", "bgm_back_game_frame", "event_done_game_frame", "event")
            detail = " ".join(f"{k}={result[k]}" for k in keys if k in result)
            print(f"{label} {scenario}: {'FAIL: ' + '; '.join(problems) if problems else 'PASS'}  {detail}", flush=True)
        (work / f"results-{label}.json").write_text(json.dumps(results, indent=1))
    sys.exit(f"{failed} case(s) failed" if failed else 0)


if __name__ == "__main__":
    main()
