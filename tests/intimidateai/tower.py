#!/usr/bin/env python3
"""The AI's Ability record after a foe's Intimidate, in real Trainer Tower battles.

Both challenges are entered through the lobby, floors 1-4 are won by button
input and 5F is the targeted floor. Its Intimidate Pokemon is the Tower's own:

  single-5f  Single challenge, Joey. Tauros comes in after Nidoking faints, so
             Intimidate runs in the faint-handling step.
  double-5f  Double challenge, Jos & Anne. Blissey and Arcanine lead, so
             Intimidate runs before the first turn, and both AI Pokemon decide.

Fixtures: the party and the warp to the lobby come from debugger calls; on floors
1-4 the opposing active Pokemon's HP is set to 1 and the player's Speed to 999
before each player choice and HealPlayerParty is called before each floor. The
singles knockout on 5F uses both, and restores the Speed. On 5F the rows write what
tower_intimidate_test.lua describes. "native-moves" rows write nothing.

--retail and --prefix are controls. Retail is judged against the old behavior.
--prefix (Definitive from before the fix) is judged against the new behavior and
must FAIL on every 5F row, with exactly the old values; other values print WRONG.
--fixed is judged against the new behavior. The "cross" verdicts compare the
move scores of the fixed and pre-fix builds on rows whose scores are not
predicted outright.

--replay judges the logs already in --workdir without starting anything. Each
Ability the deciding battler reads from a player Pokemon must come from the
row's target slot. tower_controls.py damages copies of the logs to check this.
"""
import argparse
import hashlib
import importlib.util
import json
import shutil
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
TESTS = HERE.parent
sys.path.insert(0, str(TESTS / "aiformats"))
import tower_source as T  # noqa: E402
import logs as L  # noqa: E402


def load(name, path):
    # By path: three of the suites' runners are all called run.py or import one.
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


F = load("aiformats_floors", TESTS / "aiformats" / "floors.py")
V = load("intimidateai_run", HERE / "run.py")
R, C = F.R, F.C

LABELS = ("retail", "prefix", "fixed")
SNORLAX, VAPOREON, JOLTEON, WEEZING, NIDOKING, TAUROS, ARCANINE, BLISSEY = 143, 134, 135, 110, 34, 128, 59, 242
SURF, BODY_SLAM, EARTHQUAKE, PSYCHIC, ATTRACT, LIGHT_SCREEN, RETURN, THUNDERBOLT = 57, 34, 89, 94, 213, 113, 216, 85
DREAM_EATER, ROAR, DIG, PURSUIT, AERIAL_ACE, SPLASH = 138, 46, 91, 228, 332, 150
ROCK_TOMB, EXTREME_SPEED, HEAT_WAVE = 317, 245, 257
VOLT_ABSORB, WATER_ABSORB, INTIMIDATE, LEVITATE, POISON = 10, 11, 22, 26, 3
NORMAL_STAGE, LOWERED_STAGE = 6, 5
PLAYER_SLOTS = (0, 2)  # the player's battlers; singles only uses 0
TAUROS_MOVES = [EARTHQUAKE, BODY_SLAM, ROCK_TOMB, PURSUIT]
BLISSEY_MOVES = [LIGHT_SCREEN, ATTRACT, RETURN, PSYCHIC]
ARCANINE_MOVES = [HEAT_WAVE, EXTREME_SPEED, ROAR, DIG]

PLAYERS = [dict(species=species, level=F.PLAYER["level"], moves=[AERIAL_ACE, SPLASH])
           for species in (VAPOREON, JOLTEON, SNORLAX)]

USED, AVOIDED = [100, 92, 0, 0], [88, 92, 0, 0]  # Dream Eater is 92 against an awake target


def pick(move, target=0):
    """The AI's moves replaced by the move under test and Dream Eater."""
    return [move, DREAM_EATER, 0, 0]


def row(name, moves, ability, scores=None, target=0, **extra):
    """moves: {AI battler: its four moves at the decision}. ability: the player
    Pokemon's real Abilities by battler. scores: (old, new) lists when predicted."""
    return dict(name=name, moves=moves, ability=ability, scores=scores, target=target, **extra)


def written(move, battlers):
    return {b: {"moves": [move, DREAM_EATER]} for b in battlers}


SESSIONS = {
    "single-5f": dict(challenge=T.SINGLE, replacement=True, doubles=False, rows=[
        row("native-moves", {1: TAUROS_MOVES}, {0: WATER_ABSORB}, cross={}),
        row("surf-water-absorb", {1: pick(SURF)}, {0: WATER_ABSORB}, scores=(USED, AVOIDED),
            mons=written(SURF, [1])),
        row("surf-water-absorb-unforced", {1: pick(SURF)}, {0: WATER_ABSORB}, scores=(USED, AVOIDED),
            mons=written(SURF, [1]), unforced=True),
        # Tauros's own moves; only the player's Pokemon is written. Earthquake is slot 0.
        row("earthquake-levitate-native-moves", {1: TAUROS_MOVES}, {0: LEVITATE}, cross={0: -10},
            mons={0: {"species": WEEZING, "ability": LEVITATE, "types": [POISON, POISON]}}),
    ]),
    "double-5f": dict(challenge=T.DOUBLE, replacement=False, doubles=True, rows=[
        row("native-moves", {1: BLISSEY_MOVES, 3: ARCANINE_MOVES}, {0: WATER_ABSORB, 2: VOLT_ABSORB}, cross={}),
        row("left-water-absorb", {1: pick(SURF), 3: pick(SURF)}, {0: WATER_ABSORB, 2: VOLT_ABSORB},
            scores=(USED, AVOIDED), mons=written(SURF, [1, 3])),
        row("right-volt-absorb", {1: pick(THUNDERBOLT), 3: pick(THUNDERBOLT)},
            {0: WATER_ABSORB, 2: VOLT_ABSORB}, scores=(USED, AVOIDED), target=2,
            mons=written(THUNDERBOLT, [1, 3])),
    ]),
}
for name, data in SESSIONS.items():
    F.SESSIONS[name] = dict(challenge=data["challenge"], floors=5, rows=[])


def ai_battlers(data):
    return (1, 3) if data["doubles"] else (1,)


def cases(session):
    return (["entry"] + [f"F{floor}" for floor in range(1, 5)] + ["F5-battle"]
            + [spec["name"] for spec in SESSIONS[session]["rows"]])


def inventory(game, sessions, labels):
    found = {}
    for label in labels:
        for session in sessions:
            rows = {spec["name"] for spec in SESSIONS[session]["rows"]}
            for case in cases(session):
                found[f"{session}/{case}/{label}-{game}"] = \
                    "CONTROL_FAIL" if label == "prefix" and case in rows else "PASS"
    if "prefix" in labels and "fixed" in labels:
        for session in sessions:
            for spec in SESSIONS[session]["rows"]:
                if "cross" in spec:
                    found[f"{session}/{spec['name']}/cross-{game}"] = "PASS"
    return found


# --- reading a log ----------------------------------------------------------------
def numbers(text):
    return [int(v) for v in text.split(",")]


def parse(lines, names):
    """(rows by name, records before the first row, what makes the log invalid)."""
    rows, current, head, problems = {}, None, [], []
    for number, line in enumerate(lines or [], 1):
        kind, *fields = line.split("|")
        try:
            if kind == "row":
                name = fields[0]
                if name not in names or name in rows:
                    problems.append(f"record {number}: unexpected or repeated row {name!r}")
                    current = None
                    continue
                current = rows[name] = dict(flags={}, reads=[], decide={}, mons={}, moves={}, chosen={},
                                            msgs=[], targets=[])
                continue
            if current is None:
                head.append(line.split("|"))
                if kind in ("decide", "chosen"):
                    problems.append(f"record {number}: {kind} outside a row")
                continue
            if kind == "decide":
                battler, *scores, target, player, foes = map(int, fields)
                current["targets"].append((battler, target))
                current["decide"].setdefault(battler, dict(scores=scores, history=player, foes=foes))
            elif kind == "mon":
                battler, species, ability, attack = map(int, fields)
                current["mons"].setdefault(battler, dict(species=species, ability=ability, attack=attack))
            elif kind == "moves":
                current["moves"].setdefault(int(fields[0]), numbers(fields[1]))
            elif kind == "chosen":
                battler, move = map(int, fields)
                if battler in current["chosen"]:
                    problems.append(f"record {number}: duplicate chosen")
                current["chosen"].setdefault(battler, move)
            elif kind == "flags":
                battler, types, ai, trainer = map(int, fields)
                current["flags"].setdefault(battler, (types & ~0x24, ai, trainer))
            elif kind == "read":
                attacker, move, battler, value, record = map(int, fields)
                current["reads"].append((attacker, move, battler, value, record))
            elif kind == "msg":
                current["msgs"].append("|".join(fields))
            elif kind == "route":
                head.append(line.split("|"))
        except (ValueError, IndexError):
            problems.append(f"record {number}: malformed {line!r}")
    return rows, head, V.log_problems(lines) + problems


# --- judging ----------------------------------------------------------------------
def judge_row(session, data, spec, new, seen):
    """One 5F row against the new or old behavior: problems."""
    problems = [f"b{b} target {t}, wanted {spec['target']}" for b, t in seen["targets"] if t != spec["target"]]
    wanted_flags = (C.TOWER | (C.TYPE_DOUBLE if data["doubles"] else 0), 7, 0)
    players = (0, 2) if data["doubles"] else (0,)
    for battler in ai_battlers(data):
        decision = seen["decide"].get(battler)
        if not decision:
            problems.append(f"battler {battler} made no decision")
            continue
        if seen["flags"].get(battler) != wanted_flags:
            problems.append(f"b{battler} flags {seen['flags'].get(battler)}, wanted {wanted_flags}")
        if seen["moves"].get(battler) != spec["moves"][battler]:
            problems.append(f"b{battler} moves {seen['moves'].get(battler)}, wanted {spec['moves'][battler]}")
        scores, chosen = decision["scores"], seen["chosen"].get(battler)
        if spec["scores"] and scores != spec["scores"][new]:
            problems.append(f"b{battler} scores {scores}, wanted {spec['scores'][new]}")
        best = [move for move, score in zip(spec["moves"][battler], scores) if score == max(scores)]
        if chosen not in best:
            problems.append(f"b{battler} chose {chosen}, wanted one of {best}")
        target = spec["target"]
        history = 0 if new else INTIMIDATE
        if (decision["history"], decision["foes"]) != (history, 0):
            problems.append(f"b{battler} records {(decision['history'], decision['foes'])}, wanted {(history, 0)}")
        read = spec["ability"][target] if new else INTIMIDATE
        reads = [(slot, value) for attacker, _, slot, value, _ in seen["reads"]
                 if attacker == battler and slot in PLAYER_SLOTS]
        for slot in sorted({slot for slot, _ in reads} - {target}):
            problems.append(f"{session}/{spec['name']}: b{battler} read Ability from player slot {slot}, "
                            f"wanted slot {target}")
        got = sorted({value for _, value in reads})
        if got != [read]:
            problems.append(f"b{battler} read Ability {got} for its target, wanted [{read}]")
    for battler, ability in spec["ability"].items():
        if seen["mons"].get(battler, {}).get("ability") != ability:
            problems.append(f"battler {battler} Ability {seen['mons'].get(battler)}, wanted {ability}")
    for battler in ((0, 2, 1, 3) if data["doubles"] else (0, 1)):
        stage = LOWERED_STAGE if battler in players else NORMAL_STAGE
        if seen["mons"].get(battler, {}).get("attack") != stage:
            problems.append(f"battler {battler} Attack stage {seen['mons'].get(battler)}, wanted {stage}")
    if not any("INTIMIDATE cuts" in text for text in seen["msgs"]):
        problems.append("no Intimidate message")
    return problems


def describe(data, seen):
    parts = []
    for battler in ai_battlers(data):
        decision = seen["decide"].get(battler)
        if not decision:
            continue
        reads = sorted({v for a, _, b, v, _ in seen["reads"] if a == battler and b in PLAYER_SLOTS})
        parts.append(f"b{battler}[moves={seen['moves'].get(battler)} scores={decision['scores']} "
                     f"chose={seen['chosen'].get(battler)} target={[t for b, t in seen['targets'] if b == battler]} "
                     f"read={reads} record={decision['history']} flags={seen['flags'].get(battler)}]")
    return " ".join(parts)


def judge_entry(session, head):
    """The Tower was entered by its own menus, and the challenge is the session's."""
    menus = [r for r in head if r[:2] == ["route", "menu"]]
    chosen = [r[2] for r in head if r[:2] == ["route", "challenge"]]
    wanted = [str(SESSIONS[session]["challenge"])]
    problems = []
    if [r[2] for r in menus] != [str(C.MENU_YES_NO_INFO), str(C.MENU_TOWER_MODE)]:
        problems.append(f"lobby menus {menus}")
    if chosen != wanted:
        problems.append(f"challenge {chosen}, wanted {wanted}")
    return problems, f"challenge={chosen}"


def validate(session, label, log):
    """(invalid reasons, [(case, detail, problems, result, expected?)], rows)."""
    data = SESSIONS[session]
    lines = V.records(log)
    rows, head, invalid = parse(lines, [spec["name"] for spec in data["rows"]])
    records = [L.Record(line.split("|")) if hasattr(L, "Record") else line.split("|") for line in lines or []]
    floors, fights = F.segments(records)
    verdicts = []

    def add(case, problems, detail):
        result = "FAIL" if problems else "PASS"
        verdicts.append((case, detail, problems, result, result == "PASS"))

    add("entry", *judge_entry(session, head))
    for floor in range(1, 5):
        add(f"F{floor}", *F.judge_floor(session, floor, floors))
    add("F5-battle", *F.judge_battle(session, 5, 1, fights))
    for spec in data["rows"]:
        seen = rows.get(spec["name"])
        if seen is None:
            verdicts.append((spec["name"], "", ["not run"], "WRONG", False))
            continue
        problems = judge_row(session, data, spec, label != "retail", seen)
        result = "FAIL" if problems else "PASS"
        if label == "prefix":
            old = judge_row(session, data, spec, False, seen)
            if old:
                problems, result = old, "WRONG"
        expected = "FAIL" if label == "prefix" else "PASS"
        verdicts.append((spec["name"], describe(data, seen), problems, result, result == expected))
    return invalid, verdicts, rows


def cross(session, before, after):
    """[(row, problems, detail)]: fixed scores less pre-fix scores, move by move."""
    found = []
    for spec in SESSIONS[session]["rows"]:
        if "cross" not in spec:
            continue
        old, new = before.get(spec["name"]), after.get(spec["name"])
        problems, parts = [], []
        for battler in ai_battlers(SESSIONS[session]):
            a = old and old["decide"].get(battler)
            b = new and new["decide"].get(battler)
            if not a or not b:
                problems.append(f"b{battler} made no decision in both builds")
                continue
            delta = [y - x for x, y in zip(a["scores"], b["scores"])]
            wanted = [spec["cross"].get(slot, 0) for slot in range(4)]
            if delta != wanted:
                problems.append(f"b{battler} score change {delta}, wanted {wanted}")
            parts.append(f"b{battler}[pre-fix={a['scores']} chose={old['chosen'].get(battler)} "
                         f"fixed={b['scores']} chose={new['chosen'].get(battler)}]")
        found.append((spec["name"], problems, " ".join(parts)))
    return found


def report(game, sessions, labels, log_of):
    total = unexpected = broken = 0
    for session in sessions:
        seen = {}
        for label in labels:
            log = log_of(label, session)
            invalid, verdicts, seen[label] = validate(session, label, log)
            if invalid:
                broken += 1
                print(f"{label}-{game} {session}: invalid log: {'; '.join(invalid)} (see {log})")
            for case, detail, problems, result, expected in verdicts:
                why = f" ({'; '.join(problems)})" if problems else ""
                print(f"{session}/{case}/{label}-{game} {detail}{why} {result}", flush=True)
                total += 1
                unexpected += not expected
        if "prefix" in labels and "fixed" in labels:
            for case, problems, detail in cross(session, seen["prefix"], seen["fixed"]):
                why = f" ({'; '.join(problems)})" if problems else ""
                print(f"{session}/{case}/cross-{game} {detail}{why} {'FAIL' if problems else 'PASS'}", flush=True)
                total += 1
                unexpected += bool(problems)
    print(f"{total - unexpected}/{total} verdicts as expected")
    if broken:
        print(f"{broken} invalid logs")
    sys.exit(1 if unexpected or broken else 0)


# --- running ----------------------------------------------------------------------
def config(session):
    data = SESSIONS[session]
    form = T.DOUBLE if data["doubles"] else T.SINGLE
    plan = []
    for floor in range(1, 6):
        assert F.form_of(session, floor) == form
        plan.append(dict(map=[2, floor], trigger=F.trigger_of(session, floor), grid=F.floor_grid(floor, form),
                         after=F.floor_grid(floor, form, fought=True)))
    rows = []
    for spec in data["rows"]:
        entry = {k: spec[k] for k in ("name", "mons", "target", "unforced") if k in spec}
        if data["replacement"]:
            entry["foe"] = TAUROS
        rows.append(entry)
    return dict(players=PLAYERS, challenge=data["challenge"], doubles=data["doubles"],
                replacement=data["replacement"], lobby=R.tower_maps(C.tower_floor(1))[0], plan=plan, rows=rows,
                inverse=R.INVERSE)


def run(args, work, mgba, label, rom, session, stub, info):
    table, ranges = info[0], info[1]
    folder = work / f"{label}-{args.game}-{session}"
    shutil.rmtree(folder, ignore_errors=True)
    folder.mkdir()
    path = Path(shutil.copy(f"{rom}.gba", folder))
    log, script = folder / "run.log", folder / "autorun.lua"
    cfg = config(session)
    cfg.update(sym=table, sites=ranges, stub=list(stub), log=str(log), dir=folder.as_posix())
    body = ",".join(f"{k}={R.lua(v)}" for k, v in cfg.items())
    script.write_text(f"local CFG = {{{body}}}\n" + (HERE / "tower_intimidate_test.lua").read_text())
    (mgba.parent / "qt.ini").write_text(R.autorun_entry(script))
    command = [str(mgba)]
    for option in ("videoSync=0", "audioSync=0", "mute=1", "fpsTarget=900"):
        command += ["-C", option]
    process = subprocess.Popen(command + [str(path)])
    try:
        stalled = R.watch(process, log, args.timeout, args.stall)
    finally:
        if process.poll() is None:
            process.kill()  # only the mGBA process started here
            process.wait()
    if stalled:
        print(f"stall {label} {session}: {stalled}", flush=True)
    return log


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--mgba", default=r"C:\mGBA-0.11.0\mGBA.exe")
    parser.add_argument("--msys", default=r"C:\msys64")
    parser.add_argument("--workdir", default=str(V.REPO / "build" / "intimidateai-tower"),
                        help="must be outside %%TEMP%%, or mGBA stops on a warning dialog")
    parser.add_argument("--retail", help="path without extension")
    parser.add_argument("--prefix", help="Definitive before the fix, path without extension")
    parser.add_argument("--fixed", help="path without extension")
    parser.add_argument("--game", default="fr", help="verdict label suffix: fr or lg")
    parser.add_argument("--sessions", nargs="+", default=list(SESSIONS), choices=list(SESSIONS))
    parser.add_argument("--labels", nargs="+", default=list(LABELS), choices=LABELS)
    parser.add_argument("--timeout", type=int, default=900, help="seconds per mGBA run")
    parser.add_argument("--stall", type=int, default=150, help="seconds without a new log line")
    parser.add_argument("--inventory", action="store_true")
    parser.add_argument("--replay", action="store_true", help="judge the logs in --workdir")
    args = parser.parse_args()

    if args.inventory:
        print(json.dumps(inventory(args.game, args.sessions, args.labels)))
        return
    work = Path(args.workdir).resolve()
    log_of = lambda label, session: work / f"{label}-{args.game}-{session}" / "run.log"
    if args.replay:
        report(args.game, args.sessions, args.labels, log_of)

    roms = {label: getattr(args, label) for label in args.labels}
    missing = [label for label, rom in roms.items() if not rom]
    if missing:
        sys.exit(f"no ROM given for: {missing}")
    roms = {label: str(Path(rom).resolve()) for label, rom in roms.items()}
    work.mkdir(parents=True, exist_ok=True)
    mgba = work / "mgba" / Path(args.mgba).name
    if not mgba.exists():
        shutil.copytree(Path(args.mgba).parent, mgba.parent,
                        ignore=shutil.ignore_patterns("qt.ini", "config.ini", "library.sqlite3"))
    if not (mgba.parent / "portable.ini").exists():
        sys.exit(f"{mgba.parent} is not portable: mGBA would use the user's settings")
    for label, rom in roms.items():
        print(f"{label}: {rom}.gba SHA-1 {hashlib.sha1(Path(f'{rom}.gba').read_bytes()).hexdigest()}")
    stub = R.build_stub(args, work)
    info = {label: R.symbols(args, f"{rom}.elf", F.EXTRA_SYMBOLS) for label, rom in roms.items()}
    for session in args.sessions:
        for label, rom in roms.items():
            run(args, work, mgba, label, rom, session, stub, info[label])
    report(args.game, args.sessions, args.labels, log_of)


if __name__ == "__main__":
    main()
