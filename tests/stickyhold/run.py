#!/usr/bin/env python3
"""Sticky Hold knockout by Thief or Covet: stock FireRed/LeafGreen against FireLeaf Definitive.

Build first (make compare_firered compare_firered_rev1 compare_leafgreen
compare_leafgreen_rev1; make fireleafdefinitive). Each case starts a new game
with no save file, so no existing save is read or written. The fixture is
described in sticky_hold_test.lua.

Retail skips the faint step when Sticky Hold blocks the theft: the holder stays
on screen at 0 HP and no "fainted" message prints. Stock is the control and must
show that. Definitive must faint the holder in these local battles, and otherwise
match stock. Link battles keep the retail path; no case here is a link battle.

The "link-*" cases test that branch only: BATTLE_TYPE_LINK is set while the
link check is evaluated and restored as soon as it returns, and a Definitive
build must then match stock exactly. Every Definitive case that reaches the
Sticky Hold script also records which way the check went.

Every verdict needs its records to be present and requires exact faint counts,
friendship and HP, and exact differences from stock.

To run the build from before the fix, keep its .gba and .elf in a folder; the
default is build/stickyhold-test/prefix/. It must behave as stock does.

--work chooses where stub, runs/ and prefix/ live, so a new run can leave older
logs alone. --replay judges the logs already under <work>/runs/ without
building or starting anything. It also requires the pre-fix logs to fail the
fixed expectations in the affected cases, and each in-memory edit of a fixed log
to be rejected for its own reason.
"""
import argparse
import bisect
import hashlib
import shutil
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
sys.path.insert(0, str(HERE.parent / "roamer"))
from run import autorun_entry, build_stub, tool  # noqa: E402

SITES = ["Cmd_critcalc", "Cmd_adjustnormaldamage", "Cmd_accuracycheck"]
SYMBOLS = SITES + """CB2_Overworld BattleMainCB2 CB2_UpdatePartyMenu gMain gPlayerParty gBattleMons
gBattlerControllerFuncs HandleInputChooseMove HandleInputChooseTarget gDisplayedStringBattle gRngValue
gMultiUsePlayerCursor gTrainers gTrainerBattleOpponent_A HandleFaintedMonActions SetMoveEffect
gBattleCommunication gSprites gMultiuseSpriteTemplate gBattlerSpriteIds gBattleOutcome gBattleResults
gSpeciesInfo gSaveBlock2Ptr Cmd_openpartyscreen Random ZeroPlayerPartyMons ScriptGiveMon SetMonMoveSlot FlagSet
StartTrainerBattle GetMonData3 Cmd_jumpifword Cmd_tryfaintmon gBattleTypeFlags gBattlescriptCurrInstr
BattleScript_StickyHoldActivates BattleScript_MoveEnd""".split()
BATTLE_TYPE_LINK = 1 << 1
INVERSE = pow(1103515245, -1, 1 << 32)  # undoes ISO_RANDOMIZE1's multiplier

SURVIVE = {"thief-survive", "covet-survive", "thief-survive-plain", "trick-sticky", "knockoff-sticky"}
CASES = ["thief-ko", "covet-ko", "thief-survive", "covet-survive", "thief-ko-plain", "covet-ko-plain",
         "thief-survive-plain", "thief-ko-noitem", "thief-ko-fullhands", "thief-ko-last", "covet-ko-last",
         "thief-ko-animsoff", "thief-ko-double", "thief-ko-double-plain", "thief-ko-dbond",
         "thief-ko-dbond-plain", "enemy-thief-ko", "enemy-thief-ko-plain", "trick-sticky",
         "knockoff-sticky"]
NUGGET, PEARL, STICKY_HOLD = 110, 106, 60
REV0_CASES = ["thief-ko", "covet-ko", "enemy-thief-ko", "thief-ko-plain"]  # archived for retail 1.0
END_KEYS = {f"party{slot}_{field}" for slot in (0, 1) for field in ("item", "exp", "friendship", "hp")} | {
    "outcome", "playerFaints", "foeFaints"}
FULL_HP = 106  # the level 50 Meowth


def affected(name):
    """Cases where retail loses the faint step."""
    return not name.endswith("-plain") and name not in SURVIVE and name != "thief-ko-noitem"


LINK_CASES = [f"link-{name}" for name in CASES if affected(name)]


def symbols(args, rom):
    text = subprocess.run([tool(args, "nm"), "-n", str(rom.with_suffix(".elf"))], check=True,
                          capture_output=True, text=True).stdout
    found, functions = {}, []
    for parts in (line.split() for line in text.splitlines()):
        if len(parts) == 3:
            found.setdefault(parts[2], []).append(int(parts[0], 16))
            if parts[1] in "tT" and parts[0].startswith("08"):
                functions.append(int(parts[0], 16))
    missing = set(SYMBOLS + ["HandleInputChooseAction"]) - set(found)
    if missing:
        sys.exit(f"{rom.name}: missing symbols {sorted(missing)}")
    table = {name: found[name][0] for name in SYMBOLS if len(found[name]) == 1}
    # Several controllers define the input handlers; the player's sit together.
    anchor = max(found["HandleInputChooseTarget"])
    for name in ("HandleInputChooseTarget", "HandleInputChooseMove", "HandleInputChooseAction"):
        table[name] = min(found[name], key=lambda a: abs(a - anchor))
    duplicated = [name for name in SYMBOLS if name not in table]
    if duplicated:
        sys.exit(f"{rom.name}: more than one of {duplicated}")
    if table["gMain"] != 0x030030F0:
        sys.exit(f"{rom.name}: gMain moved; update tests/roamer/stub.s")
    sites = {name: (table[name], functions[bisect.bisect(functions, table[name])]) for name in SITES}
    return table, sites


def parse(log):
    return parse_text(log.read_text(errors="replace") if log.exists() else "")


def parse_text(text):
    result = {"msgs": [], "state": {}, "sprites": {}, "end": {}, "guard": [], "faintstep": []}
    for line in text.splitlines():
        kind, *fields = line.split("|")
        if kind == "msg":
            result["msgs"].append(fields[0])
        elif kind == "state":
            result["state"][fields[0]] = [tuple(int(v) for v in f.split(",")) for f in fields[1:]]
        elif kind == "sprites":
            drawn = [tuple(int(v) for v in s.split(":")) for s in fields[2].split()]
            result["sprites"][fields[0]] = (int(fields[1]), drawn, [int(v) for v in fields[3].split(",")])
        elif kind == "after":
            result["after"] = [int(v) for v in fields]
        elif kind in ("guard", "faintstep"):
            result[kind].append([int(v) for v in fields])
        elif kind == "end":
            key, value = fields[0].split("=")
            result["end"][key] = int(value)
        else:
            result[kind] = "|".join(fields)
    return result


def count(seen, text):
    return sum(text in message for message in seen["msgs"])


def faint_counts(name, lost_faint):
    """(playerFaints, foeFaints) once the battle is over. A lost faint step takes
    one from the holder's side, and Destiny Bond's from the attacker's."""
    player = int(name.startswith("enemy") or "dbond" in name)
    foe = 1 if name.endswith("-last") else 3 if "double" in name else 2
    if lost_faint:
        if name.startswith("enemy"):
            player -= 1
        else:
            foe -= 1
        if "dbond" in name:
            player -= 1
    return player, foe


def missing_records(kind, name, seen):
    """Records the verdict rests on that the log does not hold."""
    lost_faint = affected(name) and kind != "fixed"
    tags = ["before"]
    if name != "thief-ko-noitem":
        tags.append("stole" if name.endswith("-plain") else "sticky")
    if name not in SURVIVE:
        tags.append("exp")
        if not lost_faint:
            tags.append("fainted")
    if not name.endswith("-last"):
        tags.append("next")
    if name in ("thief-ko", "covet-ko"):
        tags.append("reshow")
    missing = [f"state|{tag}" for tag in tags + ["after"] if tag not in seen["state"]]
    if name.startswith("enemy"):
        tags.append("replace")
    missing += [f"sprites|{tag}" for tag in tags if tag not in seen["sprites"]]
    missing += [record for record in ("started", "after", "done") if record not in seen]
    if name in SURVIVE:
        missing += [] if "done-turn" in seen else ["done-turn"]
    else:
        missing += [f"end|{key}" for key in sorted(END_KEYS - set(seen["end"]))]
    return missing


def judge(kind, name, seen):
    fixed = kind == "fixed"
    holder = 0 if name.startswith("enemy") else 1
    thief = 1 - holder
    sticky = not name.endswith("-plain") and name != "thief-ko-noitem"
    survive = name in SURVIVE
    lost_faint = affected(name) and not fixed
    if "error" in seen:
        return [f"the script stopped: {seen['error']}"], ""
    missing = missing_records(kind, name, seen)
    if missing:
        return [f"missing records: {', '.join(missing)}"], ""
    problems = []

    def require(what, got, wanted):
        if got != wanted:
            problems.append(f"{what} {got}, wanted {wanted}")

    require("Sticky Hold messages", count(seen, "STICKY HOLD made"), int(sticky))
    after = seen["state"]["after"]
    if (after[holder][0] > 0) != survive:
        problems.append(f"holder HP {after[holder][0]} after the move")
    if sticky:
        require("holder Ability", after[holder][2], STICKY_HOLD)

    # Who has the item once the move has resolved.
    start = seen["state"]["before"]
    items = (after[thief][1], after[holder][1])
    if name == "thief-ko-noitem":
        wanted = (0, 0)
    elif sticky:
        wanted = (start[thief][1], start[holder][1])
    else:
        wanted = (NUGGET, 0)
    require("items (thief, holder)", items, wanted)

    fainted = count(seen, "GRIMER fainted")
    require("holder faint messages", fainted, int(not survive and not lost_faint))

    # What a knockout does besides the picture.
    if not survive:
        end = seen["end"]
        enemy, dbond = name.startswith("enemy"), "dbond" in name
        require("battle outcome", end["outcome"], 1)
        require("faint counts (player, foe)", (end["playerFaints"], end["foeFaints"]),
                faint_counts(name, lost_faint))
        friendship = 70 if lost_faint else 65 if enemy else 69 if dbond else 70
        require("party0_friendship", end["party0_friendship"], friendship)
        require("party1_friendship", end["party1_friendship"], 70)
        require("party0_hp", end["party0_hp"], 0 if enemy or (dbond and not lost_faint) else FULL_HP)
    if "dbond" in name:
        took = int(not lost_faint)
        attacker_hp = FULL_HP if lost_faint else 0
        require("Destiny Bond set up", count(seen, "trying to take its foe with it"), 1)
        require("Destiny Bond message printed", count(seen, "GRIMER took MEOWTH with it"), took)
        require("attacker faint messages", sum(m.strip() == "MEOWTH fainted!" for m in seen["msgs"]), took)
        require("attacker HP after the move", seen["after"][thief], attacker_hp)
        require("attacker HP in the after state", after[thief][0], attacker_hp)

    # Sprites. After a knockout the holder's picture must be gone by the time
    # Exp. Points print and at the next turn.
    detail = []
    for tag in ("replace", "exp", "next", "reshow", "trainer"):
        if tag not in seen["sprites"]:
            continue
        still, drawn, owned = seen["sprites"][tag]
        detail.append(f"{tag}:holder_drawn={still}")
        # A rebuilt battle screen (the party screen) draws no fainted battler.
        rebuilt = (tag == "reshow" or (holder == 0 and tag != "replace")
                   or (tag == "trainer" and name in ("thief-ko", "covet-ko")))  # after the party screen
        if not survive and bool(still) != (lost_faint and not rebuilt):
            problems.append(f"holder picture {'still drawn' if still else 'gone'} at {tag}")
    if "next" in seen["sprites"]:
        state = seen["state"]["next"]
        _, drawn, owned = seen["sprites"]["next"]
        strays = [s for s in drawn if s[0] != owned[s[1]] or state[s[1]][0] == 0] if len(owned) > 1 else []
        detail.append(f"strays={len(strays)}")
        if bool(strays) != (lost_faint and holder == 1):
            problems.append(f"pictures on screen that no living battler owns: {strays}, owned {owned}")

    detail.insert(0, f"hp_after={seen['after'][holder]} items={items} "
                     f"sticky={count(seen, 'STICKY HOLD made')} fainted={fainted}")
    return problems, " ".join(detail)


def knockout_changes(name):
    """How the end values of a fixed affected case must differ from stock."""
    if "dbond" in name:
        # Meowth faints too, so Pidgey takes the second knockout and its Exp.
        return {"foeFaints": 1, "playerFaints": 1, "party0_hp": -FULL_HP, "party0_friendship": -1,
                "party0_exp": -252, "party1_exp": 60}
    if name.startswith("enemy"):
        return {"playerFaints": 1, "party0_friendship": -5}
    return {"foeFaints": 1}


def compare(kind, name, seen, stock):
    """A Definitive build against the matching stock game."""
    changed = kind == "fixed" and affected(name)
    keys = set() if name in SURVIVE else END_KEYS
    if "after" not in stock or set(stock["end"]) != keys:
        return ["the stock control lacks records"]
    problems = []
    after, end = list(stock["after"]), dict(stock["end"])
    if changed:
        for key, change in knockout_changes(name).items():
            end[key] += change
        if "dbond" in name:
            after[0] = 0
    if seen.get("after") != after:
        problems.append(f"HP after the move {seen.get('after')}, wanted {after} from stock")
    differs = sorted(k for k in set(seen["end"]) | set(end) if seen["end"].get(k) != end.get(k))
    if differs:
        problems.append("end values against stock: "
                        + ", ".join(f"{k} {seen['end'].get(k)}, wanted {end.get(k)}" for k in differs))
    if not changed and seen["msgs"] != stock["msgs"]:
        problems.append("messages differ from stock")
    return problems


def verdict(kind, name, text, stock=None):
    seen = parse_text(text)
    problems, _ = judge(kind, name, seen)
    if stock is not None:
        problems += compare(kind, name, seen, parse_text(stock))
    return problems


def drop(start):
    """An edit that removes the records beginning with start."""
    def edit(text):
        lines = text.splitlines()
        kept = [line for line in lines if not line.startswith(start)]
        assert len(kept) < len(lines), f"no record begins with {start}"
        return "\n".join(kept)
    return edit


def change(old, new):
    """An edit that rewrites the one record that begins with old."""
    def edit(text):
        lines = text.splitlines()
        found = [i for i, line in enumerate(lines) if line.startswith(old)]
        assert len(found) == 1, f"{len(found)} records begin with {old}"
        lines[found[0]] = new + lines[found[0]][len(old):]
        return "\n".join(lines)
    return edit


# (what is done to a fixed log, case, edit, the reason it must be rejected for)
MUTATIONS = [
    ("remove foeFaints", "thief-ko", drop("end|foeFaints="), "missing records: end|foeFaints"),
    ("remove playerFaints", "thief-ko-dbond", drop("end|playerFaints="), "missing records: end|playerFaints"),
    ("remove friendship", "enemy-thief-ko", drop("end|party0_friendship="),
     "missing records: end|party0_friendship"),
    ("remove attacker's end HP", "thief-ko-dbond", drop("end|party0_hp="), "missing records: end|party0_hp"),
    ("remove after record", "thief-ko", drop("after|"), "missing records: after"),
    ("remove after state", "thief-ko", drop("state|after|"), "missing records: state|after"),
    ("remove Exp. sprites", "thief-ko", drop("sprites|exp|"), "missing records: sprites|exp"),
    ("remove next-turn sprites", "thief-ko", drop("sprites|next|"), "missing records: sprites|next"),
    ("remove party-screen sprites", "thief-ko", drop("sprites|reshow|"), "missing records: sprites|reshow"),
    ("remove replacement sprites", "enemy-thief-ko", drop("sprites|replace|"),
     "missing records: sprites|replace"),
    ("remove survivor's turn end", "thief-survive", drop("done-turn|"), "missing records: done-turn"),
    ("remove holder faint message", "thief-ko", drop("msg|Foe GRIMER fainted"), "holder faint messages 0, wanted 1"),
    ("retail foe faint count", "thief-ko", change("end|foeFaints=2", "end|foeFaints=1"),
     "faint counts (player, foe) (0, 1), wanted (0, 2)"),
    ("retail player faint count", "enemy-thief-ko", change("end|playerFaints=1", "end|playerFaints=0"),
     "faint counts (player, foe) (0, 2), wanted (1, 2)"),
    ("retail attacker faint count", "thief-ko-dbond", change("end|playerFaints=1", "end|playerFaints=0"),
     "faint counts (player, foe) (0, 2), wanted (1, 2)"),
    ("retail holder faint count", "thief-ko-dbond", change("end|foeFaints=2", "end|foeFaints=1"),
     "faint counts (player, foe) (1, 1), wanted (1, 2)"),
    ("retail friendship", "enemy-thief-ko", change("end|party0_friendship=65", "end|party0_friendship=70"),
     "party0_friendship 70, wanted 65"),
    ("remove Destiny Bond message", "thief-ko-dbond", drop("msg|Foe GRIMER took MEOWTH"),
     "Destiny Bond message printed 0, wanted 1"),
    ("remove Meowth's faint message", "thief-ko-dbond", drop("msg|MEOWTH fainted!"),
     "attacker faint messages 0, wanted 1"),
    ("restore HP, after record", "thief-ko-dbond", change("after|0|", "after|106|"),
     "attacker HP after the move 106, wanted 0"),
    ("restore HP, after state", "thief-ko-dbond", change("state|after|0,", "state|after|106,"),
     "attacker HP in the after state 106, wanted 0"),
    ("restore HP, end value", "thief-ko-dbond", change("end|party0_hp=0", "end|party0_hp=106"),
     "party0_hp 106, wanted 0"),
]


def replay(work):
    """Judge the archived logs. Reads only; no ROM, ELF or emulator is used.

    A missing log fails the replay and skips only what needs it: the case's own
    verdict, a comparison with it, or an edit of it.
    """
    runs = work / "runs"

    def digest():
        total = hashlib.sha256()
        for log in sorted(runs.glob("*/run.log")):
            total.update(log.parent.name.encode() + log.read_bytes())
        return total.hexdigest()

    before, failures, replayed = digest(), [], 0
    cases_passed = cases_total = negative_failed = negative_total = caught_total = 0
    for game in ("firered", "leafgreen"):
        builds = (("stock 1.1", "stock", f"stock-{game}_rev1", CASES),
                  ("pre-fix", "prefix", f"prefix-{game}", CASES),
                  ("fixed", "fixed", f"fixed-{game}", CASES),
                  ("stock 1.0", "stock", f"stock-{game}", REV0_CASES))
        paths = {(build, name): runs / f"{label}-{name}" / "run.log"
                 for build, _, label, cases in builds for name in cases}
        logs = {key: path.read_text(errors="replace") for key, path in paths.items() if path.is_file()}
        for key, path in paths.items():
            if key not in logs:
                print(f"missing log: {path}")
                failures.append(f"missing log: {path}")

        def skipped(what, key):
            print(f"{game:<10} skipped {what}: needs {paths[key]}")

        for build, kind, label, cases in builds:
            passed = 0
            for name in cases:
                cases_total += 1
                if (build, name) not in logs:
                    skipped(f"{build} {name}", (build, name))
                    continue
                control, complete = None, True
                if kind != "stock":
                    control = logs.get(("stock 1.1", name))
                    if control is None:
                        complete = False
                        skipped(f"comparison of {build} {name} with stock 1.1", ("stock 1.1", name))
                problems = verdict(kind, name, logs[build, name], control)
                replayed += 1
                passed += complete and not problems
                if problems:
                    failures.append(f"{label} {name}: {'; '.join(problems)}")
            cases_passed += passed
            print(f"{game:<10} {build:<10} {passed}/{len(cases)} passed")

        # The pre-fix logs held to the fixed expectations.
        checkable = []
        for name in CASES:
            if ("pre-fix", name) not in logs:
                skipped(f"pre-fix {name} judged as fixed", ("pre-fix", name))
                continue
            if ("stock 1.1", name) not in logs:
                skipped(f"comparison of pre-fix {name}, judged as fixed, with stock 1.1", ("stock 1.1", name))
            checkable.append(name)
        rejected = [name for name in checkable
                    if verdict("fixed", name, logs["pre-fix", name], logs.get(("stock 1.1", name)))]
        wanted = [name for name in checkable if affected(name)]
        negative_total += sum(map(affected, CASES))
        negative_failed += len([name for name in rejected if affected(name)])
        print(f"{game:<10} pre-fix judged as fixed: {len(rejected)} fail ({', '.join(rejected)})")
        if rejected != wanted:
            failures.append(f"{game}: pre-fix judged as fixed failed {rejected}, wanted {wanted}")

        caught = 0
        for what, name, mutate, reason in MUTATIONS:
            if ("fixed", name) not in logs:
                skipped(f"mutation '{what}'", ("fixed", name))
                continue
            original, control = logs["fixed", name], logs.get(("stock 1.1", name))
            if control is None:
                skipped(f"comparison in mutation '{what}'", ("stock 1.1", name))
            try:
                clean = verdict("fixed", name, original, control)
                problems = verdict("fixed", name, mutate(original), control)
            except AssertionError as error:  # the log lacks the record to be edited
                failures.append(f"{game} {name}, {what}: {error}")
                continue
            hit = [p for p in problems if reason in p]
            if clean or not hit:
                failures.append(f"{game} {name}, {what}: wanted '{reason}', unedited {clean}, edited {problems}")
                continue
            caught += 1
            print(f"{game:<10} {what:<30} {name:<16} rejected: {hit[0]}")
        caught_total += caught
        print(f"{game:<10} mutations rejected for the intended reason: {caught}/{len(MUTATIONS)}")

    unchanged = digest() == before
    print(f"{replayed} archived cases replayed; logs {'unchanged' if unchanged else 'CHANGED'} (sha256 {before[:16]})")
    print(f"cases passed {cases_passed}/{cases_total}; pre-fix judged as fixed {negative_failed}/{negative_total} "
          f"affected cases fail; mutations rejected {caught_total}/{2 * len(MUTATIONS)}")
    if not unchanged:
        failures.append("an archived log changed during the replay")
    for failure in failures:
        print("FAIL:", failure)
    print("replay " + ("FAILED" if failures else "passed"))
    return 1 if failures else 0


def guard_problems(build, linked, name, seen, table):
    """Which way the new script's link check went. Only a Definitive build has
    one, and only a case that reaches the Sticky Hold script evaluates it."""
    sticky = not name.endswith("-plain") and name != "thief-ko-noitem"
    if build != "fixed" or not sticky:
        return ["a link check was recorded where none is expected"] if seen["guard"] else []
    if len(seen["guard"]) != 1:
        return [f"link check evaluated {len(seen['guard'])} times, wanted 1"]
    during, next_instruction, after, before = seen["guard"][0]
    script = table["BattleScript_StickyHoldActivates"]
    wanted = table["BattleScript_MoveEnd"] if linked else script + 23  # tryfaintmon
    problems = []
    if bool(during & BATTLE_TYPE_LINK) != linked:
        problems.append(f"BATTLE_TYPE_LINK {'clear' if linked else 'set'} at the link check")
    if next_instruction != wanted:
        problems.append(f"link check went to {next_instruction:#010x}, wanted {wanted:#010x}")
    if after != before or before & BATTLE_TYPE_LINK:
        problems.append(f"battle flags {before:#x} before the check, {after:#x} after it")
    if len(seen["faintstep"]) != (0 if linked else 1):
        problems.append(f"faint step reached {len(seen['faintstep'])} times")
    return problems


def run(args, work, label, rom, name, stub, syms):
    sym, sites = syms
    folder = work / "runs" / f"{label}-{name}"
    shutil.rmtree(folder, ignore_errors=True)
    folder.mkdir(parents=True)
    path = Path(shutil.copy(rom, folder))
    log, script = folder / "run.log", folder / "autorun.lua"
    cfg = (f"local CFG = {{scenario='{name}', log=[[{log}]], dir=[[{folder.as_posix()}]], "
           f"stub={{{','.join(map(str, stub))}}}, sym={{{','.join(f'{k}={v}' for k, v in sym.items())}}}, "
           f"inverse={INVERSE}, sites={{{','.join(f'{k}={{{a},{b}}}' for k, (a, b) in sites.items())}}}}}\n")
    script.write_text(cfg + (HERE / "sticky_hold_test.lua").read_text())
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
    return seen


def main():
    work = REPO / "build" / "stickyhold-test"
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--work", type=Path, default=work, help="holds stub files, runs/ and prefix/")
    parser.add_argument("--mgba", default=str(work / "mgba" / "mGBA.exe"),
                        help="a private portable install; its qt.ini is overwritten")
    parser.add_argument("--msys", default=r"C:\msys64")
    parser.add_argument("--game", choices=("firered", "leafgreen"), default="firered")
    parser.add_argument("--revision", choices=("0", "1"), default="1", help="stock revision to compare with")
    parser.add_argument("--builds", nargs="+", default=["stock", "prefix", "fixed"],
                        choices=["stock", "prefix", "fixed"])
    parser.add_argument("--scenarios", nargs="+", default=CASES, choices=CASES + LINK_CASES,
                        help="default: the 20 local cases")
    parser.add_argument("--link-guard", action="store_true", help="also run the link-* branch cases")
    parser.add_argument("--timeout", type=int, default=300, help="seconds per mGBA run")
    parser.add_argument("--replay", action="store_true",
                        help="judge every archived log for both games; only --work also applies")
    args = parser.parse_args()
    work = args.work.resolve()
    if args.replay:
        sys.exit(replay(work))

    suffix = "_rev1" if args.revision == "1" else ""
    definitive = f"pokefireleafdefinitive_{args.game}.gba"
    roms = {"stock": REPO / f"poke{args.game}{suffix}.gba", "prefix": work / "prefix" / definitive,
            "fixed": REPO / definitive}
    roms = {label: roms[label] for label in roms if label in args.builds}  # stock first
    missing = [str(rom) for rom in roms.values() if not rom.exists()]
    if missing:
        sys.exit(f"missing ROMs: {missing}")
    if args.link_guard:
        args.scenarios = args.scenarios + [name for name in LINK_CASES if name not in args.scenarios]
    work.mkdir(parents=True, exist_ok=True)
    stub = build_stub(args, work)
    tables = {label: symbols(args, rom) for label, rom in roms.items()}
    failed = {label: 0 for label in roms}
    for name in args.scenarios:
        linked, case = name.startswith("link-"), name.removeprefix("link-")
        stock = None
        for label, rom in roms.items():
            key = f"{label}-{args.game}{suffix if label == 'stock' else ''}"
            try:
                seen = run(args, work, key, rom, name, stub, tables[label])
                # A linked Definitive case is held to everything retail does.
                kind = "linked" if linked and label == "fixed" else label
                problems, detail = judge(kind, case, seen)
                problems += guard_problems(label, linked, case, seen, tables[label][0])
                if case not in SURVIVE and "trainer" not in seen["sprites"]:  # archived logs predate it
                    problems.append("the defeated trainer's screen was not recorded")
                if label == "stock":
                    stock = seen
                elif stock:
                    problems += compare(kind, case, seen, stock)
                elif "stock" in roms:
                    problems.append("no stock control to compare with")
                if seen["guard"]:
                    went = "move end" if seen["guard"][0][1] == tables[label][0]["BattleScript_MoveEnd"] else "faint step"
                    detail += f" guard={went}"
            except (OSError, RuntimeError, ValueError, KeyError, IndexError) as error:
                problems, detail = [repr(error)], ""
            failed[label] += bool(problems)
            verdict = "FAIL: " + "; ".join(problems) if problems else "PASS"
            print(f"{name:<22} {key:<22} {detail}  {verdict}", flush=True)
    for label, errors in failed.items():
        print(f"{label} ({roms[label].name}): {len(args.scenarios) - errors}/{len(args.scenarios)} passed")
    sys.exit(1 if any(failed.values()) else 0)


if __name__ == "__main__":
    main()
