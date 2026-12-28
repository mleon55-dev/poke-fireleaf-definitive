#!/usr/bin/env python3
"""Roaming-beast outcome test: stock FireRed 1.1 (control) against EarthBrown.

Build both first (make compare_firered_rev1; make fireleafdefinitive). For each mGBA run
this registers roamer_test.lua as an autorun script in the portable mGBA folder's
qt.ini, then restores that file. Each case runs one battle, saves, closes mGBA,
then reloads that save in a new mGBA process.

The saved roamer's IVs are seeded, and the battle Pokemon is the one the game
rebuilds from that record. Stock keeps only HP and 3 bits of Attack.

The "status" case also seeds a status and contest values, then escapes. Stock
reads the status as 4 bytes, so Cool, Beauty and Cute leak into it.
"""
import argparse
import shutil
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]

SYMBOLS = """CallCallbacks CB2_NewGame CB2_ContinueSavedGame CB2_Overworld BattleMainCB2 gMain
gSaveBlock1Ptr gPlayerParty gBattleMons gBattleOutcome gSaveFileStatus sRoamerLocation gActionSelectionCursor
ZeroPlayerPartyMons ScriptGiveMon SetMonMoveSlot InitRoamer AddBagItem StartRoamerBattle
TrySavingData RoamerMoveToOtherLocationSet TryStartRoamerEncounter GetMonData3 gEnemyParty""".split()

# scenario: (B_OUTCOME_*, roamer.active on stock, roamer.active on EarthBrown)
EXPECT = {
    "roar": (5, 0, 1),
    "playerrun": (4, 1, 1),
    "flee": (6, 1, 1),
    "capture": (7, 0, 0),
    "defeat": (1, 0, 0),
    "status": (4, 1, 1),
}

STATS = ("hp", "attack", "defense", "speed", "spattack", "spdefense")
SEED_IVS = (13, 26, 19, 7, 23, 30)  # keep in step with SEED_IVS in roamer_test.lua
# Stock reads only the first byte: HP plus the low 3 bits of Attack.
STOCK_BATTLE_IVS = (13, 2, 0, 0, 0, 0)


def unpack_ivs(packed):
    return tuple((packed >> (5 * i)) & 31 for i in range(6))


def parse_ivs(text):
    return tuple(int(value) for value in text.split(","))


def check_ivs(label, got, wanted):
    return [f"{label} {stat} IV {g}, wanted {w}" for stat, g, w in zip(STATS, got, wanted) if g != w]


SEED_STATUS = 0x40  # paralysis; keep these in step with roamer_test.lua
SEED_CONTEST = (0x11, 0x22, 0x33)  # Cool, Beauty, Cute
STOCK_STATUS_WORD = SEED_STATUS | SEED_CONTEST[0] << 8 | SEED_CONTEST[1] << 16 | SEED_CONTEST[2] << 24


def status_checks(kind, battle, reload):
    """Status word and contest values of each rebuilt encounter, and the saved record."""
    wanted = SEED_STATUS if kind == "fireleafdefinitive" else STOCK_STATUS_WORD
    problems, detail = [], []
    for label, source, prefix in (("battle", battle, "encounter"), ("reload", reload, "reencounter")):
        word = int(source[f"{prefix}_status"])
        contest = parse_ivs(source[f"{prefix}_contest"])
        detail.append(f"{label}_status=0x{word:08X} {label}_contest={'/'.join(map(str, contest))}")
        if word != wanted:
            problems.append(f"{label} status word 0x{word:08X}, wanted 0x{wanted:08X}")
        if contest != SEED_CONTEST:
            problems.append(f"{label} contest {contest}, wanted {SEED_CONTEST}")
    seeds = dict(zip(("status", "cool", "beauty", "cute"), (SEED_STATUS, *SEED_CONTEST)))
    for source, prefix in ((battle, "before"), (battle, "after"), (reload, "reload")):
        problems += [f"{prefix} saved {name} {source[f'{prefix}_{name}']}, wanted {value}"
                     for name, value in seeds.items() if int(source[f"{prefix}_{name}"]) != value]
    return problems, " ".join(detail)


def autorun_entry(script):
    """qt.ini value for one autorun script: mGBA's Qt 5 QVariant encoding."""
    name = b"QGBA::AutorunScriptModel::ScriptInfo\0"
    path = str(script).replace("\\", "/").encode()
    data = ((127).to_bytes(4, "big") + len(name).to_bytes(4, "big") + name
            + (1).to_bytes(2, "big") + len(path).to_bytes(4, "big") + path + b"\1")
    return "[autorunSettings]\n0=@Variant(" + "".join(f"\\x{byte:x}" for byte in data) + ")\n"


def tool(args, name):
    return str(Path(args.msys) / "ucrt64" / "bin" / f"arm-none-eabi-{name}.exe")


def build_stub(args, work):
    obj, binary = work / "stub.o", work / "stub.bin"
    subprocess.run([tool(args, "as"), "-mcpu=arm7tdmi", "-mthumb", str(HERE / "stub.s"), "-o", str(obj)], check=True)
    subprocess.run([tool(args, "objcopy"), "-O", "binary", "-j", ".text", str(obj), str(binary)], check=True)
    return binary.read_bytes()


def symbols(args, rom):
    text = subprocess.run([tool(args, "nm"), str(REPO / f"{rom}.elf")], check=True, capture_output=True, text=True).stdout
    found = {p[2]: int(p[0], 16) for p in (line.split() for line in text.splitlines()) if len(p) == 3 and p[2] in SYMBOLS}
    missing = set(SYMBOLS) - set(found)
    if missing:
        sys.exit(f"{rom}.elf is missing symbols: {sorted(missing)}")
    return found


def read_log(path):
    if not path.exists():
        return {}
    return dict(line.split("=", 1) for line in path.read_text(errors="replace").splitlines() if "=" in line)


def run_phase(args, work, rom_path, scenario, phase, sym, stub):
    log, script = rom_path.parent / f"{phase}.log", work / "autorun.lua"
    table = ",".join(f"{k}={v}" for k, v in sym.items())
    cfg = (f"local CFG = {{scenario='{scenario}', phase='{phase}', log=[[{log}]], "
           f"stub={{{','.join(map(str, stub))}}}, sym={{{table}}}}}\n")
    script.write_text(cfg + (HERE / "roamer_test.lua").read_text())
    (Path(args.mgba).parent / "qt.ini").write_text(autorun_entry(script))
    command = [args.mgba]
    for option in ("videoSync=0", "audioSync=0", "mute=1", "fpsTarget=600"):
        command += ["-C", option]
    process = subprocess.Popen(command + [str(rom_path)])
    try:
        deadline = time.time() + args.timeout
        while time.time() < deadline and process.poll() is None and "done" not in read_log(log):
            time.sleep(0.5)
    finally:
        if process.poll() is None:
            process.kill()  # only the mGBA process started here
            process.wait()
    result = read_log(log)
    if "error" in result or "done" not in result:
        reason = result.get("error") or ("script ran but did not finish" if result else "script never ran")
        raise RuntimeError(f"{phase}: {reason} (see {log})")
    return result


def roamer(result, prefix):
    fields = ("species", "level", "active", "hp", "status", "ivs", "personality")
    return {name: int(result[f"{prefix}_{name}"]) for name in fields}


def iv_checks(scenario, kind, battle, reload, saved):
    """The saved record supplies the expected values; stock truncates them."""
    record = unpack_ivs(saved)
    problems = check_ivs("seeded record", record, SEED_IVS)
    wanted = record if kind == "fireleafdefinitive" else STOCK_BATTLE_IVS
    seen = {}

    def expect(label, source, key, values=wanted):
        seen[label] = parse_ivs(source[key])
        problems.extend(check_ivs(label, seen[label], values))

    expect("battle", battle, "encounter_ivs")
    if scenario == "capture":
        expect("caught", battle, "caught_ivs")
    if reload["met_again"] == "1":
        expect("reload", reload, "reencounter_ivs")
        if scenario == "roar":
            if reload["recapture_outcome"] != "7":
                problems.append(f"recapture outcome {reload['recapture_outcome']}, wanted 7")
            expect("recaptured", reload, "recaptured_ivs")
    return problems, " ".join(f"{k}_ivs={'/'.join(map(str, v))}" for k, v in seen.items())


def check(scenario, kind, first, second):
    outcome, stock, fireleafdefinitive = EXPECT[scenario]
    active = fireleafdefinitive if kind == "fireleafdefinitive" else stock
    before, after, loaded = first["before"], first["after"], second["roamer"]
    problems = []
    if first["outcome"] != outcome:
        problems.append(f"outcome {first['outcome']}, wanted {outcome}")
    if after["active"] != active:
        problems.append(f"active after battle {after['active']}")
    if first["save"] != 1 or second["load"] != 1:
        problems.append("save or load failed")
    if loaded["active"] != active:
        problems.append(f"active after reload {loaded['active']}")
    if second["met"] != active:
        problems.append(f"met again {second['met']}")
    problems += [f"{f} changed" for f in ("species", "level", "ivs", "personality") if loaded[f] != before[f]]
    problems += [f"{f} not saved" for f in ("hp", "status") if loaded[f] != after[f]]
    return problems


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mgba", default=r"C:\mGBA-0.11.0\mGBA.exe")
    parser.add_argument("--msys", default=r"C:\msys64")
    parser.add_argument("--workdir", default=str(REPO / "build" / "roamer-test"),
                        help="must be outside %%TEMP%%, or mGBA stops on a warning dialog")
    parser.add_argument("--scenarios", nargs="+", default=list(EXPECT), choices=list(EXPECT))
    parser.add_argument("--roms", nargs="+", default=["pokefirered_rev1", "pokefireleafdefinitive_firered"])
    parser.add_argument("--timeout", type=int, default=240, help="seconds per mGBA run")
    args = parser.parse_args()

    work = Path(args.workdir)
    work.mkdir(parents=True, exist_ok=True)
    stub = build_stub(args, work)
    failed = 0
    for rom in args.roms:
        sym = symbols(args, rom)
        kind = "fireleafdefinitive" if rom == "pokefireleafdefinitive_firered" else "stock"
        for scenario in args.scenarios:
            folder = work / f"{rom}-{scenario}"
            shutil.rmtree(folder, ignore_errors=True)
            folder.mkdir()
            path = Path(shutil.copy(REPO / f"{rom}.gba", folder))
            settings = Path(args.mgba).parent / "qt.ini"
            saved = settings.read_bytes() if settings.exists() else None
            try:
                battle = run_phase(args, work, path, scenario, "battle", sym, stub)
                reload = run_phase(args, work, path, scenario, "reload", sym, stub)
                first = {"outcome": int(battle["outcome"]), "save": int(battle["save_result"]),
                         "before": roamer(battle, "before"), "after": roamer(battle, "after")}
                second = {"load": int(reload["load_status"]), "met": int(reload["met_again"]),
                          "roamer": roamer(reload, "reload")}
                problems = check(scenario, kind, first, second)
                iv_problems, iv_detail = iv_checks(scenario, kind, battle, reload, first["before"]["ivs"])
                problems += iv_problems
                if scenario == "status":
                    status_problems, status_detail = status_checks(kind, battle, reload)
                    problems += status_problems
                    iv_detail += " " + status_detail
                loaded = second["roamer"]
                detail = (f"outcome={first['outcome']} active={loaded['active']} met_again={second['met']} "
                          f"species={loaded['species']} hp={loaded['hp']} status={loaded['status']} {iv_detail}")
            except (RuntimeError, OSError, ValueError, KeyError) as error:
                problems, detail = [str(error)], ""
            finally:
                if saved is None:
                    settings.unlink(missing_ok=True)
                else:
                    settings.write_bytes(saved)
            failed += bool(problems)
            print(f"{rom:<18} {scenario:<10} {detail}  {'FAIL: ' + '; '.join(problems) if problems else 'PASS'}", flush=True)
    sys.exit(f"{failed} case(s) failed" if failed else 0)


if __name__ == "__main__":
    main()
