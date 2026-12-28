#!/usr/bin/env python3
"""Held-Mail consistency test: stock FireRed 1.1 (control) against EarthBrown.

Build both first (make compare_firered_rev1; make fireleafdefinitive). Each mGBA run
registers mail_test.lua as an autorun script in the portable mGBA folder's
qt.ini, then restores that file. Saves are disposable, one folder per case.

battle_mail    Knock Off, then Recycle, against a Pokemon holding Mail
battle_nugget  the same turns with an ordinary held item
menus          give, write, read, send to PC, Mailbox give, remove, cancel
invalid        unbacked Mail item; no free party record
mailbox_full   Mailbox give with no free party record
logic          direct calls: validation, Recycle rules, trade, daycare
repair         save with stranded records, then load it
repair_import  load the save stock made in battle_mail, then take it back to stock
               (EarthBrown only; needs the stock battle_mail run first)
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
from run import autorun_entry, read_log, tool  # noqa: E402

SYMBOLS = """CallCallbacks CB2_NewGame CB2_ContinueSavedGame CB2_Overworld BattleMainCB2 CB2_UpdatePartyMenu
CB2_BagMenuRun CB2_EasyChatScreen CB2_RunShowMailCB CB2_PartyMenuFromStartMenu CB2_BagMenuFromStartMenu
gMain gSaveBlock1Ptr gPokemonStoragePtr gPlayerParty gEnemyParty gSaveFileStatus gSpecialVar_ItemId gPartyMenu
gBattleMons gBattleStruct gBattleOutcome gBattleTypeFlags gBattlerAttacker gBattlerPartyIndexes gBattlerPositions
gBattlescriptCurrInstr gBattleControllerExecFlags gBattlerControllerFuncs gWishFutureKnock gLinkPartnerMail
sTradeAnim ZeroPlayerPartyMons ScriptGiveMon SetMonMoveSlot SetMonData GetMonData3 AddBagItem RemoveBagItem
CheckBagHasItem FlagSet Alloc TrySavingData ClearMailData GiveMailToMon MonHasMail TakeMailFromMon
TakeMailFromMon2 CreateScriptedWildMon StartScriptedWildBattle BedroomPC Cmd_tryrecycleitem TradeMons
StorePokemonInDaycare HandleInputChooseMove HandleInputChooseAction SavePlayerParty""".split()
FIRELEAF_DEFINITIVE_ONLY = ["HasFreePartyMailRecord", "ClearUnbackedMailId", "RepairStrandedPartyMail"]
SCENARIOS = ["logic", "battle_mail", "battle_nugget", "menus", "invalid", "mailbox_full", "repair", "repair_import"]
SAVED = ("battle_mail", "battle_nugget", "menus")

NONE, NUGGET, ORANGE, HARBOR, CHERI = 0, 110, 121, 122, 133
STATE = ("mon0", "mon1", "mon2", "raw0", "raw1", "raw2", "records", "recordhash", "storage", "record2", "record6")


def symbols(args, rom):
    text = subprocess.run([tool(args, "nm"), str(REPO / f"{rom}.elf")], check=True,
                          capture_output=True, text=True).stdout
    found, actions = {}, []
    for parts in (line.split() for line in text.splitlines()):
        if len(parts) != 3 or parts[2] not in SYMBOLS + FIRELEAF_DEFINITIVE_ONLY:
            continue
        address, name = int(parts[0], 16), parts[2]
        if name == "HandleInputChooseAction":
            actions.append(address)
        else:
            found[name] = address
    # Several controllers have a static of this name; take the player's.
    player = [a for a in actions if a < found["HandleInputChooseMove"]]
    found["HandleInputChooseAction"] = max(player)
    wanted = set(SYMBOLS) | (set(FIRELEAF_DEFINITIVE_ONLY) if rom == "pokefireleafdefinitive_firered" else set())
    missing = wanted - set(found)
    if missing:
        sys.exit(f"{rom}.elf is missing symbols: {sorted(missing)}")
    return found


def build_stub(args, work):
    obj, binary = work / "stub.o", work / "stub.bin"
    source = HERE.parent / "roamer" / "stub.s"
    subprocess.run([tool(args, "as"), "-mcpu=arm7tdmi", "-mthumb", str(source), "-o", str(obj)], check=True)
    subprocess.run([tool(args, "objcopy"), "-O", "binary", "-j", ".text", str(obj), str(binary)], check=True)
    return binary.read_bytes()


def run_phase(args, work, rom_path, scenario, phase, sym, stub):
    folder = rom_path.parent
    log, script = folder / f"{phase}.log", work / "autorun.lua"
    table = ",".join(f"{k}={v}" for k, v in sym.items())
    cfg = (f"local CFG = {{scenario='{scenario}', phase='{phase}', log=[[{log}]], dir=[[{folder.as_posix()}]], "
           f"stub={{{','.join(map(str, stub))}}}, sym={{{table}}}}}\n")
    script.write_text(cfg + (HERE / "mail_test.lua").read_text())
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


def records(*items, **at):
    """Item IDs of the 16 Mail records, comma separated."""
    table = list(items) + [0] * (16 - len(items))
    for key, value in at.items():
        table[int(key[1:])] = value
    return ",".join(map(str, table))


def expect(result, wanted):
    return [f"{key}={result.get(key)} wanted {value}" for key, value in wanted.items()
            if result.get(key) != str(value)]


def reload_checks(first, second):
    problems = expect(first, {"save_result": 1}) + expect(second, {"load_status": 1})
    for name in ("mon0", "mon1", "mon2", "raw0", "raw1", "raw2", "records", "recordhash", "storage"):
        if first[f"after_{name}"] != second[f"reload_{name}"]:
            problems.append(f"{name} changed across save/reload")
    return problems


def check(scenario, eb, first):
    problems = []
    if scenario == "battle_mail":
        wanted = {"start_mon1": f"{ORANGE}/0", "turn1_used": CHERI, "turn2_party": f"{ORANGE}/0",
                  "turn2_battle_item": NONE, "turn2_knocked": 2,
                  "turn3_party": f"{ORANGE}/0" if eb else f"{CHERI}/0",
                  "after_mon1": f"{ORANGE}/0" if eb else f"{CHERI}/0",
                  "turn3_used": CHERI if eb else NONE, "after_records": records(ORANGE)}
        problems = expect(first, wanted)
    elif scenario == "battle_nugget":
        problems = expect(first, {"turn2_battle_item": NONE, "turn2_knocked": 2, "turn3_party": f"{CHERI}/255",
                                  "after_mon1": f"{CHERI}/255", "after_records": records()})
    if scenario.startswith("battle"):
        if first["start_raw2"] != first["after_raw2"]:
            problems.append("bystander Pokemon changed")
        if first["start_storage"] != first["after_storage"]:
            problems.append("PC storage changed")
    if scenario == "menus":
        held = f"{ORANGE}/0"
        steps = {  # step: (first Pokemon, records, Mail in bag, Nugget in bag)
            "start": (f"0/255", records(), 1, 0), "give": (held, records(ORANGE), 1, 0),
            "read": (held, records(ORANGE), 1, 0), "topc": ("0/255", records(r6=ORANGE), 1, 0),
            "mailbox": (held, records(ORANGE), 1, 0), "lose": ("0/255", records(), 1, 0),
            "cancel": ("0/255", records(), 1, 0), "giveitem": (f"{NUGGET}/255", records(), 0, 0),
            "takeitem": ("0/255", records(), 0, 1), "final": (held, records(ORANGE), 0, 0),
        }
        for step, (mon0, table, bagmail, bagnugget) in steps.items():
            problems += expect(first, {f"{step}_mon0": mon0, f"{step}_records": table,
                                       f"{step}_bagmail": bagmail, f"{step}_bagnugget": bagnugget,
                                       f"{step}_others": first["start_others"],
                                       f"{step}_storage": first["start_storage"]})
        problems += expect(first, {"read_view": 1})
        if first.get("give_message") in (None, "65535", "0"):
            problems.append("no message word was written")
    if scenario == "invalid":
        full = records(*[HARBOR] * 6, ORANGE)
        if eb:
            problems = expect(first, {
                "unbacked_mon0": "0/255", "unbacked_bagmail": 1,
                "unbacked_recordhash_after": first["unbacked_recordhash_before"],
                "full_writing_screen": 0, "full_mon0": "0/255", "full_records": full,
                "full_recordhash_after": first["full_recordhash_before"], "full_bagmail": 1,
                "fullbag_writing_screen": 0, "fullbag_mon0": "0/255", "fullbag_bagmail": 1,
                "fullbag_recordhash_after": first["full_recordhash_before"]})
        else:  # control: stock opens the writing screen with Mail index 255
            problems = expect(first, {"full_writing_screen": 1, "full_mon0": "0/255"})
    if scenario == "mailbox_full":
        after = records(*[HARBOR] * 6) if not eb else records(*[HARBOR] * 6, ORANGE)
        problems = expect(first, {"records": after, "mon0": "0/255"})
    if scenario == "logic":
        problems = logic_checks(eb, first)
    return problems


def same_state(first, first_prefix, second, second_prefix, names=STATE):
    return [f"{name} differs between {first_prefix} and {second_prefix}" for name in names
            if first[f"{first_prefix}_{name}"] != second[f"{second_prefix}_{name}"]]


def repair_checks(eb, first, second, third):
    problems = expect(first, {"save_result": 1, "after_records": records(
        ORANGE, HARBOR, ORANGE, NUGGET, r6=ORANGE)})
    problems += expect(second, {"load_status": 1, "save_result": 1}) + expect(third, {"load_status": 1})
    if eb:
        problems += expect(second, {"reload_records": records(r2=ORANGE, r6=ORANGE), "reload_mon0": f"{CHERI}/255",
                                    "reload_mon1": f"{ORANGE}/2", "reload_mon2": f"{HARBOR}/255"})
        problems += same_state(first, "after", second, "reload", ("raw1", "storage", "record2", "record6"))
    else:  # stock leaves everything as it was
        problems += same_state(first, "after", second, "reload")
    return problems + same_state(second, "reload", third, "reload")


def run_import(args, work, folder, path, sym, stock_sym, stub):
    """A save that stock stranded Mail in, loaded by EarthBrown and then by stock again."""
    source = work / "pokefirered_rev1-battle_mail" / "pokefirered_rev1.sav"
    if not source.exists():
        raise RuntimeError("run battle_mail on pokefirered_rev1 first")
    before = read_log(source.parent / "run.log")
    shutil.copy(source, path.with_suffix(".sav"))
    loaded = run_phase(args, work, path, "repair_import", "reload", sym, stub)
    stock = Path(shutil.copy(REPO / "pokefirered_rev1.gba", folder))
    shutil.copy(path.with_suffix(".sav"), stock.with_suffix(".sav"))
    back = run_phase(args, work, stock, "repair_import", "reload-stock", stock_sym, stub)
    problems = expect(before, {"after_mon1": f"{CHERI}/0", "after_records": records(ORANGE)})
    problems += expect(loaded, {"load_status": 1, "save_result": 1, "reload_records": records(),
                                "reload_mon1": f"{CHERI}/255"})
    problems += same_state(before, "after", loaded, "reload", ("mon0", "raw0", "mon2", "raw2", "storage"))
    problems += expect(back, {"load_status": 1})
    return problems + same_state(loaded, "reload", back, "reload")


def logic_checks(eb, got):
    valid = {0, 5}
    wanted = {f"has_{i}": int(i in valid) if eb else int(i != 255) for i in (0, 5, 6, 15, 16, 254, 255)}
    wanted |= {"has_mismatch": int(not eb), "has_nonmail": 0,
               "topc0_return": 6, "topc0_mon0": "0/255", "topc0_records": records(r6=ORANGE),
               # An index naming a PC record: stock moves that PC Mail, EarthBrown refuses.
               "topc6_return": 255 if eb else 7,
               "topc6_mon0": f"{ORANGE}/6" if eb else "0/255",
               "topc6_records": records(r6=ORANGE) if eb else records(r7=ORANGE),
               "recycle_wild_mail": "failed" if eb else "recycled",
               "recycle_tower_mail": "failed" if eb else "recycled",
               "recycle_link_mail": "recycled", "recycle_opponent": "recycled",
               "recycle_nugget": "recycled", "recycle_empty": "recycled",
               "trade_valid_mon0": f"{HARBOR}/0", "trade_valid_records": records(HARBOR),
               "trade_valid_copied": 1,
               "daycare_valid_daycare_item": ORANGE, "daycare_valid_records_after": records()}
    if eb:
        for i in (16, 254, 255):
            wanted |= {f"reject{i}_return": 255, f"reject{i}_unchanged": 1,
                       f"reject{i}_mon0": f"{ORANGE}/{i}", f"reject{i}_cleared": f"{ORANGE}/255"}
        wanted |= {"keep_valid": f"{ORANGE}/0", "keep_nonmail": f"{NUGGET}/9",
                   "free_empty": 1, "free_full": 0, "free_last": 1,
                   "trade_badpartner_mon0": f"{HARBOR}/255", "trade_badpartner_block_unchanged": 1,
                   "trade_emptypartner_mon0": f"{HARBOR}/255", "trade_emptypartner_block_unchanged": 1,
                   "trade_mismatch_berry_mon0": f"{CHERI}/255", "trade_mismatch_berry_records_unchanged": 1,
                   "trade_mismatch_mail_mon0": f"{ORANGE}/255", "trade_mismatch_mail_records_unchanged": 1,
                   "trade_noroom_mon0": f"{HARBOR}/255", "trade_noroom_records_unchanged": 1,
                   "trade_badsent_mon0": "0/255", "trade_badsent_beyond_unchanged": 1,
                   "trade_notowner_records": records(r2=ORANGE),
                   "daycare_unbacked_daycare_item": 0, "daycare_unbacked_records_after": records(),
                   "daycare_pcindex_daycare_item": 0, "daycare_pcindex_records_after": records(r7=ORANGE),
                   "swapped_records": records(r2=ORANGE)}
    else:  # controls showing what stock does with the same input
        wanted |= {"trade_badsent_beyond_unchanged": 0, "trade_notowner_records": records()}
    return expect(got, wanted)


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--mgba", default=r"C:\mGBA-0.11.0\mGBA.exe")
    parser.add_argument("--msys", default=r"C:\msys64")
    parser.add_argument("--workdir", default=str(REPO / "build" / "mail-test"),
                        help="must be outside %%TEMP%%, or mGBA stops on a warning dialog")
    parser.add_argument("--scenarios", nargs="+", default=SCENARIOS, choices=SCENARIOS)
    parser.add_argument("--roms", nargs="+", default=["pokefirered_rev1", "pokefireleafdefinitive_firered"])
    parser.add_argument("--timeout", type=int, default=300, help="seconds per mGBA run")
    args = parser.parse_args()

    work = Path(args.workdir)
    work.mkdir(parents=True, exist_ok=True)
    stub = build_stub(args, work)
    failed = 0
    for rom in args.roms:
        sym = symbols(args, rom)
        eb = rom == "pokefireleafdefinitive_firered"
        for scenario in args.scenarios:
            if scenario == "repair_import" and not eb:
                continue
            folder = work / f"{rom}-{scenario}"
            shutil.rmtree(folder, ignore_errors=True)
            folder.mkdir()
            path = Path(shutil.copy(REPO / f"{rom}.gba", folder))
            settings = Path(args.mgba).parent / "qt.ini"
            saved = settings.read_bytes() if settings.exists() else None
            try:
                if scenario == "repair_import":
                    stock_sym = symbols(args, "pokefirered_rev1")
                    problems = run_import(args, work, folder, path, sym, stock_sym, stub)
                elif scenario == "repair":
                    first, second, third = (run_phase(args, work, path, scenario, phase, sym, stub)
                                            for phase in ("run", "reload", "reload2"))
                    problems = repair_checks(eb, first, second, third)
                else:
                    first = run_phase(args, work, path, scenario, "run", sym, stub)
                    problems = check(scenario, eb, first)
                    if scenario in SAVED:
                        second = run_phase(args, work, path, scenario, "reload", sym, stub)
                        problems += reload_checks(first, second)
            except (RuntimeError, OSError, ValueError, KeyError) as error:
                problems = [str(error)]
            finally:
                if saved is None:
                    settings.unlink(missing_ok=True)
                else:
                    settings.write_bytes(saved)
            failed += bool(problems)
            print(f"{rom:<18} {scenario:<14} {'FAIL: ' + '; '.join(problems) if problems else 'PASS'}", flush=True)
    sys.exit(f"{failed} case(s) failed" if failed else 0)


if __name__ == "__main__":
    main()
