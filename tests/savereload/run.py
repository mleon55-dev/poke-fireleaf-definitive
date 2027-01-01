#!/usr/bin/env python3
"""Save/reload follow-up: party reorder and evolution move learning.

FireRed and LeafGreen Definitive against retail 1.1. Every case starts a new
game with no save file, in its own folder, so no existing save is read or
written. The "play" process changes the party with button presses and saves from
the Start menu. A second "reload" process continues that save.

Verdicts come from the raw party records in the logs, decoded here, and from the
save file the game wrote. Reload evidence is a second process, gSaveFileStatus
OK, a breakpoint hit on a Continue entry point, the save counter, and records
equal to those in the save file's newest slot. A log starts with started=1, ends
with done=1 and repeats no record. A Continue record is 1 and sits between the
load status and what was read back after Continue.

--replay first checks the manifest: every selected ROM and case must list its
logs, save file and judged screenshots, and every listed file must match.

Retail blacks out on the same-frame A+B input. Those two retail cases record the
blackout and do not save; the retail save/reload baseline is a-replace and
b-decline, which every ROM runs.

The output folder must not exist. mGBA is copied into it. --replay judges an
existing output folder again without an emulator.
"""
import argparse
import hashlib
import importlib.util
import json
import shutil
import struct
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


harness = load("roamer_run", HERE.parent / "roamer" / "run.py")
# evolearn does "from run import ..." and means the roamer harness.
previous = sys.modules.get("run")
sys.modules["run"] = harness
screens = load("evolearn_run", HERE.parent / "evolearn" / "run.py")
if previous:
    sys.modules["run"] = previous
else:
    del sys.modules["run"]

SYMBOLS = """CB2_Overworld CB2_BagMenuRun CB2_UpdatePartyMenu CB2_EvolutionSceneUpdate CB2_RunPokemonSummaryScreen
CB2_ContinueSavedGame CB2_EnterFieldFromQuestLog gMain gTasks gPlayerParty gPlayerPartyCount gPartyMenu
gBattleCommunication sLockFieldControls gQuestLogState gSaveCounter gSaveFileStatus sStartMenuCursorPos
sStartMenuOrder sMoveSelectionCursorPos Task_BagMenu_HandleInput Task_HandleChooseMonInput
Task_HandleSelectionMenuInput Task_StartMenuHandleInput Task_EvolutionScene ZeroPlayerPartyMons ScriptGiveMon
ScriptGiveEgg SetMonMoveSlot AddBagItem FlagSet""".split()

ROMS = ("pokefirered_rev1", "pokeleafgreen_rev1",
        "pokefireleafdefinitive_firered", "pokefireleafdefinitive_leafgreen")

RATTATA, PIDGEY, CATERPIE, TOGEPI, METAPOD, BUTTERFREE = 19, 16, 10, 175, 11, 12
TACKLE, STRING_SHOT, HARDEN, GROWL, CONFUSION = 33, 81, 106, 45, 93
KEPT = [TACKLE, STRING_SHOT, HARDEN, GROWL]
REPLACED = [CONFUSION, STRING_SHOT, HARDEN, GROWL]
CONFUSION_PP = 25

CASES = ("reorder-mons", "reorder-egg", "evolve-a-replace", "evolve-b-decline",
         "evolve-ab-replace", "evolve-ab-decline")
SWAPS = ((0, 1), (1, 2))
CANCELS = ("b", "same", "button", "b", "same", "button")
# Party stage each cancel must equal.
CANCEL_AFTER = ("before", "before", "swap1", "swap2", "swap2", "swap2")


def is_definitive(rom):
    return "fireleafdefinitive" in rom


def is_blackout_only(rom, case):
    return case.startswith("evolve-ab-") and not is_definitive(rom)


def required_shots(case):
    """Labels of the screenshots a verdict depends on."""
    if not case.startswith("evolve-"):
        return ()
    how = case[len("evolve-"):]
    shots = ["delete"]
    if how != "a-replace":
        shots.append("stop")
    if how.startswith("ab-"):
        shots += ["stop-late", "stop-down", "stop-up"]
    if how == "ab-replace":
        shots.append("delete-again")
    return tuple(shots)


def required_logs_and_saves(rom, case):
    """A retail blackout case has play evidence only."""
    return ("play.log",) if is_blackout_only(rom, case) else ("play.log", "reload.log", "saved.sav")


# ---------------------------------------------------------------------------
# Party records and save file
# ---------------------------------------------------------------------------
ORDERS = ("GAEM GAME GEAM GEMA GMAE GMEA AGEM AGME AEGM AEMG AMGE AMEG "
          "EGAM EGMA EAGM EAMG EMGA EMAG MGAE MGEA MAGE MAEG MEGA MEAG").split()


def decode(record):
    """Identity, species, moves, PP, Egg bit and level of a 100-byte party record."""
    if len(record) != 100:
        raise ValueError(f"party record is {len(record)} bytes")
    personality, ot = struct.unpack_from("<II", record, 0)
    key = personality ^ ot
    data = b"".join(struct.pack("<I", word ^ key) for word in struct.unpack_from("<12I", record, 32))
    checksum = sum(struct.unpack("<24H", data)) & 0xFFFF
    if checksum != struct.unpack_from("<H", record, 28)[0]:
        raise ValueError("party record checksum does not match its data")
    part = {name: data[12 * i:12 * i + 12] for i, name in enumerate(ORDERS[personality % 24])}
    return {
        "identity": (personality, ot),
        "species": struct.unpack_from("<H", part["G"], 0)[0],
        "moves": list(struct.unpack_from("<4H", part["A"], 0)),
        "pp": list(part["A"][8:12]),
        "egg": struct.unpack_from("<I", part["M"], 4)[0] >> 30 & 1,
        "level": record[84],
    }


SECTOR, DATA = 0x1000, 3968
SIGNATURE = 0x08012025
SECTORS_PER_SLOT = 14
PARTY_COUNT_OFFSET, PARTY_OFFSET = 0x34, 0x38  # in SaveBlock1's first sector


def sector_checksum(data):
    total = sum(struct.unpack(f"<{DATA // 4}I", data)) & 0xFFFFFFFF
    return ((total >> 16) + total) & 0xFFFF


def read_save(path):
    """(counter, party records) of the newest complete slot of a save file."""
    raw = path.read_bytes()
    if len(raw) < 32 * SECTOR:
        raise ValueError(f"save file is {len(raw)} bytes")
    slots = {}
    for index in range(2 * SECTORS_PER_SLOT):
        sector = raw[index * SECTOR:(index + 1) * SECTOR]
        ident, checksum, signature, counter = struct.unpack_from("<HHII", sector, SECTOR - 12)
        if signature != SIGNATURE or ident >= SECTORS_PER_SLOT:
            continue
        if sector_checksum(sector[:DATA]) != checksum:
            raise ValueError(f"save sector {index} checksum is wrong")
        slots.setdefault((index // SECTORS_PER_SLOT, counter), {})[ident] = sector[:DATA]
    complete = [(counter, found) for (_, counter), found in slots.items() if len(found) == SECTORS_PER_SLOT]
    if not complete:
        raise ValueError("save file has no complete slot")
    counter, found = max(complete, key=lambda item: item[0])
    block = found[1]
    count = block[PARTY_COUNT_OFFSET]
    if count > 6:
        raise ValueError(f"saved party count is {count}")
    return counter, [block[PARTY_OFFSET + 100 * i:PARTY_OFFSET + 100 * (i + 1)] for i in range(count)]


# ---------------------------------------------------------------------------
# Judging
# ---------------------------------------------------------------------------
class Bad(Exception):
    pass


def need(ok, message):
    if not ok:
        raise Bad(message)


def read_phase(folder, phase, case):
    """The log's records, in the order they were written."""
    path = folder / f"{phase}.log"
    need(path.is_file(), f"no {phase} log ({case})")
    name = f"{case} {phase} log"
    result = {}
    for line in path.read_text(errors="replace").splitlines():
        key, sep, value = line.partition("=")
        need(sep, f"{name}: malformed line")
        need(key not in result, f"{name}: repeated {key}")
        need("done" not in result, f"{name}: {key} record after done")
        result[key] = value
    need("error" not in result, f"{phase}: {result.get('error')}")
    need(next(iter(result.items()), None) == ("started", "1"),
         f"{name} is not complete: the first record is not started=1")
    need(result.get("done") == "1", f"{name} is not complete: no done=1")
    need(result.get("phase") == phase and result.get("case") == case, f"{name} is for another run")
    return result


def party(log, stage):
    need(f"{stage}_count" in log, f"no {stage} party")
    records = []
    for slot in range(int(log[f"{stage}_count"])):
        need(f"{stage}_mon{slot}" in log, f"no {stage} record for slot {slot}")
        records.append(bytes.fromhex(log[f"{stage}_mon{slot}"]))
    return records


def same(got, wanted, what):
    need(len(got) == len(wanted), f"{what}: party count {len(got)}, wanted {len(wanted)}")
    for slot, (g, w) in enumerate(zip(got, wanted)):
        need(g == w, f"{what}: slot {slot} record differs")


# One title-screen Continue runs one of these: the second ends a Quest Log recap.
# ContinueSavedGame can also run later, from link error recovery, so a log with
# both is not rejected; each one present must be valid.
CONTINUE_RECORDS = ("continued_by_CB2_ContinueSavedGame", "continued_by_CB2_EnterFieldFromQuestLog")


def check_continue(case, reload):
    """A Continue entry point ran after the save loaded and before anything was read back."""
    order = list(reload)
    found = [key for key in CONTINUE_RECORDS if key in reload]
    need(found, f"{case} reload log: no Continue entry point ran (no {' or '.join(CONTINUE_RECORDS)} record)")
    status_at = order.index("load_status")
    read_back = [i for i, key in enumerate(order) if key == "reload_counter" or key == "reload_count"
                 or key.startswith("reload_mon")]
    for key in found:
        need(reload[key] == "1", f"{case} reload log: {key}={reload[key]}, wanted 1")
        at = order.index(key)
        need(at > status_at, f"{case} reload log: {key} is before load_status")
        if read_back and at > read_back[0]:
            raise Bad(f"{case} reload log: {key} is after {order[read_back[0]]}")


def check_reload(folder, case, play, saved):
    """The second process loaded exactly what the first one saved."""
    reload = read_phase(folder, "reload", case)
    need(reload.get("load_status") == "1", f"reload: save status {reload.get('load_status')}, wanted 1")
    check_continue(case, reload)
    need(int(play["saved_counter"]) > int(play["counter_before_save"]), "save counter did not advance")
    need(reload.get("reload_counter") == play["saved_counter"], "reload: save counter differs from the saved one")
    need((folder / "saved.sav").is_file(), "no save file")
    counter, in_file = read_save(folder / "saved.sav")
    need(counter == int(play["saved_counter"]), "save file counter differs from the saved one")
    same(in_file, saved, "save file")
    same(party(reload, "reload"), saved, "after reload")


def judge_reorder(folder, case, play):
    before = party(play, "before")
    mons = [decode(r) for r in before]
    need(len(mons) == 3 and len({m["identity"] for m in mons}) == 3, "the three records are not distinct")
    egg = case == "reorder-egg"
    need([m["species"] for m in mons] == [RATTATA, PIDGEY, TOGEPI if egg else CATERPIE], "unexpected fixture species")
    need([m["egg"] for m in mons] == [0, 0, int(egg)], "unexpected Egg bits")

    stages, order = {"before": before}, list(before)
    for n, (a, b) in enumerate(SWAPS, 1):
        need(play.get(f"swap{n}_slots") == f"{a}-{b}", f"swap {n} was not slots {a}-{b}")
        order[a], order[b] = order[b], order[a]
        stages[f"swap{n}"] = list(order)
        same(party(play, f"swap{n}"), order, f"swap {n}")
    for n, (how, after) in enumerate(zip(CANCELS, CANCEL_AFTER), 1):
        need(play.get(f"cancel{n}_how") == how, f"cancel {n} was not by {how}")
        same(party(play, f"cancel{n}"), stages[after], f"cancel {n}")
    same(party(play, "closed"), order, "after closing the menu")
    saved = party(play, "saved")
    same(saved, order, "at save")
    check_reload(folder, case, play, saved)
    names = [("Egg" if m["egg"] else str(m["species"])) for m in map(decode, order)]
    return f"order={','.join(names)} saved=reloaded"


def check_screens(folder, case, play, black):
    shots = {k[len("shot_"):]: v for k, v in play.items() if k.startswith("shot_")}
    wanted = set(required_shots(case))
    need(wanted <= set(shots), f"missing screenshots: {sorted(wanted - set(shots))}")
    for label, name in shots.items():
        if not label.startswith(("delete", "stop")):
            continue
        rows = screens.read_png(folder / name)
        if label in black:
            need(screens.lit(rows) <= 0.01, f"{label}: expected black, {screens.lit(rows):.0%} lit")
        else:
            need(screens.is_visible(label, rows), f"BLACKOUT at {label} ({screens.lit(rows):.0%} lit)")


def judge_evolve(folder, rom, case, play):
    how = case[len("evolve-"):]
    before = party(play, "before")
    need(len(before) == 2, "fixture party is not two")
    neighbour, metapod = map(decode, before)
    need(neighbour["species"] == PIDGEY and metapod["species"] == METAPOD and metapod["level"] == 9
         and metapod["moves"] == KEPT, "unexpected fixture")

    black = set(required_shots(case)) - {"delete"} if is_blackout_only(rom, case) else set()
    check_screens(folder, case, play, black)
    if how.startswith("ab-"):
        need(play.get("stop_still_waiting") == "1", "Stop learning was not still waiting")
        need((play.get("stop_down"), play.get("stop_up")) == ("1", "0"), "Stop learning cursor did not move")
    replaced = how in ("a-replace", "ab-replace")
    if replaced:
        need((play.get("select_down"), play.get("select_up")) == ("1", "0"), "move selection cursor did not move")

    def evolved(records, what):
        need(len(records) == 2, f"{what}: party count {len(records)}")
        need(records[0] == before[0], f"{what}: slot 0 record differs")
        mon = decode(records[1])
        need(mon["identity"] == metapod["identity"], f"{what}: slot 1 is another Pokemon")
        need(mon["species"] == BUTTERFREE, f"{what}: species {mon['species']}, wanted {BUTTERFREE}")
        need(mon["level"] == 10, f"{what}: level {mon['level']}, wanted 10")
        moves = REPLACED if replaced else KEPT
        need(mon["moves"] == moves, f"{what}: moves {mon['moves']}, wanted {moves}")
        pp = [CONFUSION_PP] + metapod["pp"][1:] if replaced else metapod["pp"]
        need(mon["pp"] == pp, f"{what}: PP {mon['pp']}, wanted {pp}")
        return mon

    after = party(play, "after")
    mon = evolved(after, "after evolution")
    detail = f"slot=1 species={mon['species']} moves={','.join(map(str, mon['moves']))}"
    if is_blackout_only(rom, case):
        need("saved_count" not in play and not (folder / "reload.log").exists(), "evidence case saved or reloaded")
        return detail + " retail_blackout=confirmed (no save)"
    saved = party(play, "saved")
    same(saved, after, "at save")
    evolved(saved, "saved record")
    check_reload(folder, case, play, saved)
    return detail + " saved=reloaded"


def judge(folder, rom, case):
    """(passed, detail or reason) for one case folder."""
    try:
        play = read_phase(folder, "play", case)
        need(play.get("boot_status") == "0", "play did not start with an empty save")
        if case.startswith("reorder-"):
            return True, judge_reorder(folder, case, play)
        return True, judge_evolve(folder, rom, case, play)
    except Bad as error:
        return False, str(error)
    except (OSError, ValueError, KeyError) as error:
        return False, repr(error)


# ---------------------------------------------------------------------------
# Running
# ---------------------------------------------------------------------------
def sha256(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def run_phase(args, mgba, folder, rom_path, case, phase, sym, stub):
    log, script = folder / f"{phase}.log", folder / f"{phase}.lua"
    table = ",".join(f"{k}={v}" for k, v in sym.items())
    save = "false" if is_blackout_only(folder.parent.name, case) else "true"
    cfg = (f"local CFG = {{case='{case}', phase='{phase}', save={save}, log=[[{log}]], dir=[[{folder.as_posix()}]], "
           f"stub={{{','.join(map(str, stub))}}}, sym={{{table}}}}}\n")
    script.write_text(cfg + (HERE / "save_reload_test.lua").read_text())
    (mgba.parent / "qt.ini").write_text(harness.autorun_entry(script))
    command = [str(mgba)]
    for option in ("videoSync=0", "audioSync=0", "mute=1", "fpsTarget=600", f"savegamePath={folder}"):
        command += ["-C", option]
    process = subprocess.Popen(command + [str(rom_path)])
    try:
        deadline = time.time() + args.timeout
        while time.time() < deadline and process.poll() is None and "done" not in harness.read_log(log):
            time.sleep(0.5)
    finally:
        if process.poll() is None:
            process.kill()  # only the mGBA process started here
            process.wait()


def run_case(args, mgba, folder, rom, case, sym, stub):
    folder.mkdir(parents=True)
    rom_path = Path(shutil.copy(args.romdir / f"{rom}.gba", folder / "game.gba"))
    sav = folder / "game.sav"
    run_phase(args, mgba, folder, rom_path, case, "play", sym, stub)
    play = harness.read_log(folder / "play.log")
    if not is_blackout_only(rom, case) and "done" in play and "error" not in play:
        if sav.is_file():
            shutil.copy(sav, folder / "saved.sav")
            run_phase(args, mgba, folder, rom_path, case, "reload", sym, stub)
    rom_path.unlink()


def symbols(args, rom):
    harness.SYMBOLS = SYMBOLS
    harness.REPO = args.romdir
    return harness.symbols(args, rom)


def archive_files(out, roms):
    """The manifest's file table for a run's output folder."""
    return {p.relative_to(out).as_posix(): sha256(p) for rom in roms
            for p in sorted((out / rom).rglob("*")) if p.suffix in (".log", ".png", ".sav", ".lua")
            and p.name != "game.sav"}


def selection_problems(manifest):
    problems = []
    for key, supported in (("roms", ROMS), ("cases", CASES)):
        chosen = manifest.get(key)
        if not isinstance(chosen, list) or not chosen or not all(isinstance(item, str) for item in chosen):
            problems.append(f"{key} is not a nonempty list of names")
            continue
        problems += [f"{key}: unsupported {item}" for item in sorted(set(chosen) - set(supported))]
        problems += [f"{key}: repeated {item}" for item in sorted(set(chosen)) if chosen.count(item) > 1]
    return problems


def manifest_problems(out, manifest):
    if not isinstance(manifest, dict):
        return ["manifest.json is not an object"]
    problems = selection_problems(manifest)
    files = manifest.get("files")
    if not isinstance(files, dict) or not files:
        problems.append("files is not a nonempty object")
    if problems:
        return problems
    verified = set()
    for name, digest in files.items():
        path = out / name
        if not path.is_file():
            problems.append(f"{name}: listed file is missing")
        elif sha256(path) != digest:
            problems.append(f"{name}: checksum mismatch")
        else:
            verified.add(name)
    for rom in manifest["roms"]:
        for case in manifest["cases"]:
            folder = f"{rom}/{case}"
            problems += [f"{folder}: no entry for {name}" for name in required_logs_and_saves(rom, case)
                         if f"{folder}/{name}" not in files]
            if f"{folder}/play.log" not in verified:
                continue  # reported above; screenshot names come from this log
            text = (out / folder / "play.log").read_text(errors="replace")
            play = dict(line.split("=", 1) for line in text.splitlines() if "=" in line)
            for label in required_shots(case):
                name = play.get(f"shot_{label}")
                if name is None:
                    problems.append(f"{folder}: play.log has no shot_{label} record")
                elif f"{folder}/{name}" not in files:
                    problems.append(f"{folder}: no entry for {name} (shot_{label})")
    return problems


def verify_manifest(out):
    try:
        manifest = json.loads((out / "manifest.json").read_text())
        problems = manifest_problems(out, manifest)
    except (OSError, ValueError, RecursionError) as error:
        sys.exit(f"manifest: cannot check {out}: {error}")
    if problems:
        sys.exit("\n".join(f"manifest: {problem}" for problem in problems))
    return manifest


def report(out, roms, cases):
    # [passed, judged], keyed by whether the case is a retail blackout control.
    tally = {False: [0, 0], True: [0, 0]}
    for rom in roms:
        for case in cases:
            passed, detail = judge(out / rom / case, rom, case)
            kind = tally[is_blackout_only(rom, case)]
            kind[0] += passed
            kind[1] += 1
            print(f"{rom:<33} {case:<18} {'PASS' if passed else 'FAIL:'} {detail}", flush=True)
        print(f"{rom}: judged {len(cases)}", flush=True)
    print(f"save/reload cases: {tally[False][0]}/{tally[False][1]} passed")
    print(f"retail blackout controls: {tally[True][0]}/{tally[True][1]} passed")
    good, total = (tally[False][i] + tally[True][i] for i in (0, 1))
    print(f"{good}/{total} passed")
    if good != total:
        sys.exit(1)


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--mgba-dir", type=Path, default=Path(r"C:\mGBA-0.11.0"), help="copied into the output")
    parser.add_argument("--msys", default=r"C:\msys64")
    parser.add_argument("--romdir", type=Path, default=REPO, help="folder with matching .gba and .elf files")
    parser.add_argument("--out", type=Path, help="new output folder, outside %%TEMP%%")
    parser.add_argument("--replay", type=Path, help="judge an existing output folder")
    parser.add_argument("--roms", nargs="+", default=list(ROMS), choices=ROMS)
    parser.add_argument("--cases", nargs="+", default=list(CASES), choices=CASES)
    parser.add_argument("--timeout", type=int, default=300, help="seconds per mGBA process")
    args = parser.parse_args()
    for name, chosen in (("--roms", args.roms), ("--cases", args.cases)):
        if len(set(chosen)) != len(chosen):
            parser.error(f"{name} repeats a selection")

    if args.replay:
        manifest = verify_manifest(args.replay.resolve())
        report(args.replay.resolve(), manifest["roms"], manifest["cases"])
        return
    if not args.out:
        parser.error("--out or --replay is required")
    out, args.romdir = args.out.resolve(), args.romdir.resolve()
    out.mkdir(parents=True)  # fails rather than touch an earlier archive
    shutil.copytree(args.mgba_dir, out / "mgba")
    mgba = out / "mgba" / "mGBA.exe"
    stub = harness.build_stub(args, out)
    for rom in args.roms:
        sym = symbols(args, rom)
        for case in args.cases:
            started = time.time()
            run_case(args, mgba, out / rom / case, rom, case, sym, stub)
            print(f"ran {rom} {case} in {time.time() - started:.0f}s", flush=True)
    manifest = {
        "roms": args.roms,
        "cases": args.cases,
        "inputs": {f"{rom}.{ext}": sha256(args.romdir / f"{rom}.{ext}") for rom in args.roms for ext in ("gba", "elf")},
        "runner": {name: sha256(HERE / name) for name in ("run.py", "save_reload_test.lua")},
        "files": archive_files(out, args.roms),
    }
    (out / "manifest.json").write_text(json.dumps(manifest, indent=1))
    report(out, args.roms, args.cases)


if __name__ == "__main__":
    main()
