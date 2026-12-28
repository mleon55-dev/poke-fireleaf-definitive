#!/usr/bin/env python3
"""Trainer AI move-history checks: stock FireRed 1.1 against EarthBrown.

Build both first (make compare_firered_rev1; make fireleafdefinitive). Each run starts a
new game with no save file, so no existing save is read or written, and reads the
scores of the normal trainer AI decision. The harness and the mGBA script are
those of tests/weatherai/.

Rows write what the player is known to have used (gLastMoves, the AI's history)
as BattleAI_SetupAIData is entered, so the game's own recorder and script
commands run. "turns" writes nothing: the player really uses Protect and really
switches, and the AI decides again each turn.

Every candidate under test sits beside Splash, which no rule scores and so stays
at 100. row.roll is what every if_random_less_than sees: "less than N" branches
with N above it are taken. It is 255 (none taken) unless a row says otherwise.
Stock is the control and is expected to show the errors.

To run the build from before the fix, keep its .gba and .elf in a folder and pass
its path without extension with --prefix. It must score as stock does. The
default is used when the files exist:
    build/movehistoryai-test/matched/prefix/pokefireleafdefinitive_firered

Rows with a "lookup" also check the AI commands that index the move table: the
move ID that goes in, the value that comes out and that the script advances by
one. The "-last-" rows cover the effect lookup of EarthBrown's Fly and Dig rule,
which stock and the pre-fix build must not reach. The defense, spdef, disable,
counter and mirrorcoat rows cover the power and type lookups, which stock reaches
too and leaves unchecked. The script marks the byte an unchecked lookup would
read with 0xEE.

The "-typeswap" rows change the target's last move to an unavailable one between
the two lookups. The game cannot do that; the scripts ask for power first, so it
is the only way to hand the checked type lookup an unavailable move.

To see an EarthBrown build without a range check fail, pass it with --fixed.
"""
import argparse
import hashlib
import importlib.util
import shutil
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
spec = importlib.util.spec_from_file_location("weatherai", HERE.parent / "weatherai" / "run.py")
weatherai = importlib.util.module_from_spec(spec)
spec.loader.exec_module(weatherai)

weatherai.SYMBOLS += ["gLastMoves", "gBattlerPartyIndexes", "gDisableStructs", "Cmd_get_move_effect_from_result",
                      "Cmd_if_not_equal", "sAIScriptPtr", "gBattleMoves", "AI_CV_SemiInvulnerable5",
                      "AI_CV_SemiInvulnerable_TryEncourage", "Cmd_get_move_power_from_result",
                      "Cmd_get_move_type_from_result", "Cmd_if_in_bytes", "Cmd_if_not_in_bytes"]
SNORLAX, state = weatherai.SNORLAX, weatherai.state

EFFECT_HIT, EFFECT_LOCK_ON = 0, 94  # EFFECT_HIT is MOVE_NONE's
MARKER = 0xEE  # what an unchecked lookup past the table reads

POUND, RAZOR_WIND, FLY, SING, DIG, RECOVER, DEFENSE_CURL, SKULL_BASH = 1, 13, 19, 47, 91, 105, 111, 130
DREAM_EATER, SKY_ATTACK, SPLASH, REST, NIGHTMARE, PROTECT, DETECT, LOCK_ON = 138, 143, 150, 156, 171, 182, 197, 199
ENDURE, SNATCH = 203, 289
DISABLE, SURF, COUNTER, HARDEN, AMNESIA, MIRROR_COAT = 50, 57, 68, 106, 133, 243
UNAVAILABLE = 0xFFFF
# (power, type) of the target's last moves; TYPE_NORMAL is 0, TYPE_WATER 11.
LAST = {0: (0, 0), POUND: (40, 0), SURF: (95, 11)}
NAME = {POUND: "Pound", RAZOR_WIND: "Razor Wind", FLY: "Fly", SING: "Sing", DIG: "Dig", RECOVER: "Recover",
        DEFENSE_CURL: "Defense Curl", SKULL_BASH: "Skull Bash", DREAM_EATER: "Dream Eater",
        SKY_ATTACK: "Sky Attack", SPLASH: "Splash", REST: "Rest", NIGHTMARE: "Nightmare", PROTECT: "Protect",
        DETECT: "Detect", ENDURE: "Endure", SNATCH: "Snatch", LOCK_ON: "Lock-On", UNAVAILABLE: "unavailable",
        DISABLE: "Disable", SURF: "Surf", COUNTER: "Counter", HARDEN: "Harden", AMNESIA: "Amnesia",
        MIRROR_COAT: "Mirror Coat"}


def single(name, move, stock, fixed, known=(), last=None, ai=None, foe=None, others=(), history=None, **extra):
    """One decision. stock and fixed are the candidate's score. others are (move,
    score) pairs that no build may change. known preloads the AI's history, last is
    the target's last move (not written if None), history is what the fixed build
    must hold afterwards."""
    # A penalized candidate takes slot 0, so that the forced lowest-slot tie-break
    # makes both the penalty and its absence visible.
    first = [(move, None), (SPLASH, 100)] if min(stock, fixed) < 100 else [(SPLASH, 100), (move, None)]
    slots = first + list(others)
    moves = [m for m, _ in slots]
    want = {label: {1: [score if m == move else s for m, s in slots]}
            for label, score in (("stock", stock), ("fixed", fixed))}
    user = state(**{**dict(moves=moves), **(ai or {})})
    target = state(**{**dict(speed=50), **(foe or {})})
    row = dict(name=name, weather=0, mons={1: user, 0: target}, moves={1: moves}, want=want, **extra)
    if known:
        row["history"] = {0: list(known)}
    if last is not None:
        row["lastMove"] = {0: last}
    if history is not None:
        row["wantHistory"] = {0: list(history)}
    return row


def charge(name, stock, fixed, move=RAZOR_WIND, **kwargs):
    return single(name, move, stock, fixed, **kwargs)


def semi(name, stock, fixed, move=FLY, **kwargs):
    """A semi-invulnerable move in clear weather with a faster target."""
    return single(name, move, stock, fixed, foe={"speed": 500}, **kwargs)


def lookup(name, move, last, effect, fixed, history):
    """Fly or Dig from a faster user with no Protect seen, so EarthBrown looks up
    the effect of the target's last move. effect is what the lookup must give."""
    return single(name, move, 99, fixed, last=last, history=history, candidate=move,
                  lookup={"stock": [], "fixed": [("effect", last, effect)]})


def rule(name, move, last, stock, fixed, swap=False, **kwargs):
    """A rule that looks up the power of the target's last move and, for a
    damaging move, its type. swap makes the type lookup's move unavailable."""
    def looked(checked):
        def value(move_id, field):
            if move_id == UNAVAILABLE:
                return 0 if checked else MARKER  # MOVE_NONE's power and type are 0
            return LAST[move_id][field]
        found = [("power", last, value(last, 0))]
        if move != DISABLE and found[0][2]:
            move_in = UNAVAILABLE if swap else last
            found.append(("type", move_in, value(move_in, 1)))
        return found
    if swap:
        kwargs["typeLast"] = UNAVAILABLE
    return single(name, move, stock, fixed, last=last, candidate=move,
                  lookup={"stock": looked(False), "fixed": looked(True)}, **kwargs)


def defense(name, last, stock, fixed, **kwargs):
    """Harden at half HP; "less than" branches taken."""
    return rule(name, HARDEN, last, stock, fixed, ai={"hp": 50}, roll=0, **kwargs)


def spdef(name, last, stock, fixed, **kwargs):
    return rule(name, AMNESIA, last, stock, fixed, ai={"hp": 50}, roll=0, **kwargs)


def heal(name, stock, fixed, **kwargs):
    """Recover at 30% HP against a faster target."""
    return single(name, RECOVER, stock, fixed, ai={"hp": 30}, foe={"speed": 500}, **kwargs)


def rest(name, stock, fixed, **kwargs):
    return single(name, REST, stock, fixed, ai={"hp": 30}, foe={"speed": 500}, **kwargs)


def snatch(name, stock, fixed, **kwargs):
    """Past the first turn, against a faster target with little HP."""
    return single(name, SNATCH, stock, fixed, foe={"speed": 500, "hp": 20}, firstTurn={1: 0}, **kwargs)


def sleep(name, stock, fixed, others=(), **kwargs):
    return single(name, SING, stock, fixed, others=others, **kwargs)


# Dream Eater and Nightmare fail on an awake target and are scored down for it.
EATER, MARE = ((DREAM_EATER, 92),), ((NIGHTMARE, 92),)

SINGLES = [
    # Razor Wind and the other charge-up moves: -2 if the target can Protect.
    charge("charge-nothing-known", 98, 100),
    charge("charge-protect-known", 98, 98, known=[PROTECT]),
    charge("charge-protect-just-used", 98, 98, last=PROTECT, history=[PROTECT]),
    charge("charge-detect-known", 98, 98, known=[DETECT]),
    charge("charge-endure-known", 98, 100, known=[ENDURE]),
    charge("charge-protect-unused", 98, 100, foe={"moves": [PROTECT]}),
    charge("charge-nothing-known-lowhp", 98, 99, ai={"hp": 30}),
    charge("skullbash-nothing-known", 98, 100, move=SKULL_BASH),
    charge("skyattack-nothing-known", 98, 100, move=SKY_ATTACK),
    # Fly and Dig: -1 if the target can Protect, else the weather and status rules.
    semi("fly-nothing-known", 99, 100),
    semi("fly-protect-known", 99, 99, known=[PROTECT]),
    semi("fly-detect-known", 99, 99, known=[DETECT]),
    semi("dig-nothing-known", 99, 100, move=DIG),
    single("fly-nothing-known-userfaster", FLY, 99, 101),
    # +1 unless the target's last move was Lock-On.
    lookup("fly-last-unavailable", FLY, UNAVAILABLE, EFFECT_HIT, 101, history=[]),
    lookup("fly-last-none", FLY, 0, EFFECT_HIT, 101, history=[]),
    lookup("fly-last-lockon", FLY, LOCK_ON, EFFECT_LOCK_ON, 100, history=[LOCK_ON]),
    lookup("dig-last-unavailable", DIG, UNAVAILABLE, EFFECT_HIT, 101, history=[]),
    lookup("dig-last-none", DIG, 0, EFFECT_HIT, 101, history=[]),
    lookup("dig-last-lockon", DIG, LOCK_ON, EFFECT_LOCK_ON, 100, history=[LOCK_ON]),
    # Raising Defense: -2 after a special attack.
    defense("defense-last-unavailable", UNAVAILABLE, 98, 100),
    defense("defense-last-none", 0, 100, 100),
    defense("defense-last-physical", POUND, 100, 100),
    defense("defense-last-special", SURF, 98, 98),
    defense("defense-typeswap", POUND, 98, 100, swap=True),
    # Raising Sp. Def: -2 after a physical attack.
    spdef("spdef-last-unavailable", UNAVAILABLE, 100, 100),
    spdef("spdef-last-none", 0, 100, 100),
    spdef("spdef-last-physical", POUND, 98, 98),
    spdef("spdef-last-special", SURF, 100, 100),
    spdef("spdef-typeswap", POUND, 100, 98, swap=True),
    # Disable: +1 after a damaging move, else -1.
    rule("disable-last-unavailable", DISABLE, UNAVAILABLE, 101, 99),
    rule("disable-last-none", DISABLE, 0, 99, 99),
    rule("disable-last-damaging", DISABLE, POUND, 101, 101),
    # Counter: +1 after a physical attack, -1 after a special one.
    rule("counter-last-unavailable", COUNTER, UNAVAILABLE, 99, 100),
    rule("counter-last-none", COUNTER, 0, 100, 100),
    rule("counter-last-physical", COUNTER, POUND, 101, 101),
    rule("counter-last-special", COUNTER, SURF, 99, 99),
    rule("counter-typeswap", COUNTER, POUND, 99, 101, swap=True),
    # Mirror Coat: +1 after a special attack, -1 after a physical one.
    rule("mirrorcoat-last-unavailable", MIRROR_COAT, UNAVAILABLE, 99, 100, roll=0),
    rule("mirrorcoat-last-none", MIRROR_COAT, 0, 100, 100, roll=0),
    rule("mirrorcoat-last-physical", MIRROR_COAT, POUND, 99, 99),
    rule("mirrorcoat-last-special", MIRROR_COAT, SURF, 101, 101),
    rule("mirrorcoat-typeswap", MIRROR_COAT, POUND, 99, 99, swap=True),
    # Sing: +1 if the AI's own Pokemon can use the sleep.
    sleep("sleep-no-followup", 101, 100),
    sleep("sleep-user-dreameater", 101, 101, others=EATER),
    sleep("sleep-user-nightmare", 101, 101, others=MARE),
    sleep("sleep-target-dreameater-known", 101, 100, known=[DREAM_EATER]),
    sleep("sleep-target-nightmare-known", 101, 100, known=[NIGHTMARE]),
    # Recover and Rest: a chance to skip the bonus if the target can Snatch it.
    heal("heal-nothing-known", 100, 102, roll=50),
    heal("heal-snatch-known", 100, 100, roll=50, known=[SNATCH]),
    heal("heal-nothing-known-highroll", 102, 102),
    rest("rest-nothing-known", 100, 103, roll=20),
    rest("rest-snatch-known", 100, 100, roll=20, known=[SNATCH]),
    rest("rest-nothing-known-highroll", 103, 103),
    # Snatch: aimed at healing and Defense Curl the target is known to have.
    snatch("snatch-nothing-known", 102, 98, roll=200),
    snatch("snatch-recover-known", 102, 102, roll=200, known=[RECOVER]),
    snatch("snatch-defensecurl-known", 102, 102, roll=200, known=[DEFENSE_CURL]),
    snatch("snatch-nothing-known-highroll", 102, 101),
    # Protect: not encouraged against a target known to heal or curl up.
    single("protect-nothing-known", PROTECT, 100, 102),
    single("protect-recover-known", PROTECT, 100, 100, known=[RECOVER]),
    single("protect-defensecurl-known", PROTECT, 100, 100, known=[DEFENSE_CURL]),
    # What the history holds.
    charge("history-older-move", 98, 98, known=[PROTECT, POUND], last=POUND, history=[PROTECT, POUND]),
    charge("history-no-duplicates", 98, 100, known=[POUND], last=POUND, history=[POUND]),
    charge("history-unavailable-skipped", 98, 100, last=UNAVAILABLE, history=[]),
    charge("history-full", 98, 98, known=[1, 2, 3, 4, 5, 6, 7, PROTECT], last=POUND + 8,
           history=[1, 2, 3, 4, 5, 6, 7, PROTECT]),
    charge("history-after-switch", 98, 100, known=[PROTECT], partyIndex={0: 1}, history=[]),
    charge("history-after-switch-new-move", 98, 100, known=[PROTECT], last=POUND, partyIndex={0: 1},
           history=[POUND]),
    charge("history-same-pokemon", 98, 98, known=[PROTECT], partyIndex={0: 0}, history=[PROTECT]),
]


def double(name, stock, fixed, target, history=None, last=None, want_history=None):
    """Both of the AI's Pokemon weigh Razor Wind against one target's history.
    history, last and want_history are keyed by the player's slot, 0 or 1."""
    moves = [RAZOR_WIND, SPLASH]
    mons = {battler: state(moves=moves, speed=100 + battler) for battler in (1, 3)}
    mons |= {battler: state(speed=50 + battler) for battler in (0, 2)}
    row = dict(name=name, weather=0, mons=mons, target=target, moves={1: moves, 3: moves},
               want={label: {1: [score, 100], 3: [score, 100]} for label, score in
                     (("stock", stock), ("fixed", fixed))})
    if history:
        row["history"] = history
    if last:
        row["lastMove"] = {slot * 2: move for slot, move in last.items()}
    if want_history:
        row["wantHistory"] = want_history
    return row


DOUBLES = [
    double("double-left-knows-protect-target-left", 98, 98, 0, history={0: [PROTECT]}),
    double("double-left-knows-protect-target-right", 98, 100, 2, history={0: [PROTECT]}),
    double("double-right-knows-protect-target-right", 98, 98, 2, history={1: [PROTECT]}),
    double("double-right-knows-protect-target-left", 98, 100, 0, history={1: [PROTECT]}),
    double("double-right-just-used-protect", 98, 98, 2, last={1: PROTECT}, want_history={0: [], 1: [PROTECT]}),
]

# Real play: the player's moves and switch fill and empty the history.
# (name, what the player does next, scores stock/fixed, history fixed must hold)
TURN_PLAN = [
    ("turn01-nothing-seen", SPLASH, 98, 100, []),
    *[(f"turn{n:02}-splash-seen", SPLASH, 98, 100, [SPLASH]) for n in range(2, 9)],
    ("turn09-splash-seen", PROTECT, 98, 100, [SPLASH]),
    ("turn10-protect-seen", SPLASH, 98, 98, [SPLASH, PROTECT]),
    ("turn11-protect-remembered", "switch", 98, 98, [SPLASH, PROTECT]),
    ("turn12-new-pokemon", POUND, 98, 100, []),
    ("turn13-new-pokemon-seen", None, 98, 100, [POUND]),
]
FIRST_MOVES, SECOND_MOVES = [SPLASH, PROTECT], [POUND]


def turns():
    rows = []
    for name, action, stock, fixed, history in TURN_PLAN:
        moves = [SPLASH, RAZOR_WIND]
        row = dict(name=name, moves={1: moves}, wantHistory={0: history},
                   want={label: {1: [100, score]} for label, score in (("stock", stock), ("fixed", fixed))})
        if action == "switch":
            row["switch"] = True
        elif action is not None:
            row["playerSlot"] = FIRST_MOVES.index(action) if action != POUND else 0
        rows.append(row)
    return rows


PADDING = [POUND] * 4
SESSIONS = {
    "singles": dict(rows=SINGLES, trainer=89, players=[(SNORLAX, 50, [SPLASH])], foes=[(SNORLAX, 50, PADDING)]),
    "doubles": dict(rows=DOUBLES, trainer=484, players=[(SNORLAX, 50, [SPLASH])] * 2,
                    foes=[(SNORLAX, 50, PADDING)] * 2),
    "turns": dict(rows=turns(), trainer=89, players=[(SNORLAX, 50, FIRST_MOVES), (SNORLAX, 50, SECOND_MOVES)],
                  foes=[(SNORLAX, 50, [SPLASH, RAZOR_WIND])]),
}
weatherai.SESSIONS = SESSIONS


def judge(label, spec, seen):
    """One row on one build: problems and a one-line summary."""
    build = "fixed" if label == "fixed" else "stock"
    problems, details = [], []
    for battler, moves in sorted(spec["moves"].items()):
        decision = seen["decide"].get(battler)
        if not decision:
            return [f"battler {battler} made no decision"], ""
        wanted = spec["want"][build][battler]
        wanted = wanted + [0] * (4 - len(wanted))
        scores = decision["scores"]
        if scores != wanted:
            problems.append(f"battler {battler}: scores {scores}, wanted {wanted}")
        best = moves[wanted.index(max(wanted[:len(moves)]))]
        if seen["chosen"].get(battler) != best:
            problems.append(f"battler {battler}: chose {seen['chosen'].get(battler)}, wanted {best}")
        shown = " ".join(f"{NAME[m]}={scores[i]}" for i, m in enumerate(moves))
        details.append(f"b{battler}[{shown} chose={NAME.get(seen['chosen'].get(battler), '?')}]")
    if build == "fixed":
        for slot, moves in spec.get("wantHistory", {}).items():
            held = seen["history"].get(slot)
            if held != list(moves) + [0] * (8 - len(moves)):
                problems.append(f"history {slot}: {held}, wanted {list(moves)}")
    known = [NAME.get(m, m) for m in seen["history"].get(0, []) if m]
    shown = " ".join(details) + f" history0={known}"
    if "lookup" in spec:
        # (kind, battler, candidate, move ID in, value out, script advance)
        wanted = [(kind, 1, spec["candidate"], move, out, 1) for kind, move, out in spec["lookup"][build]]
        looked = [record[:6] for record in seen["lookups"]]
        if looked != wanted:
            problems.append(f"lookups {looked}, wanted {wanted}")
        for record in seen["lookups"]:
            kind, _, _, move_in, out, advance, byte = record
            shown += f" {kind}[{move_in:#06x}->{out} advance={advance}"
            shown += "]" if byte is None else f" unpoisoned={byte}]"
        if not seen["lookups"]:
            shown += " lookup[none]"
    return problems, shown


def parse(log):
    """weatherai's records, plus the history as first logged after a decision and
    the move table lookups."""
    rows, seen = base_parse(log)
    by_row = iter(rows)
    current = None
    for line in log.read_text(errors="replace").splitlines() if log.exists() else []:
        kind, *fields = line.split("|")
        if kind == "row":
            current = next(by_row, None)  # None: written since base_parse read the log
            if current is not None:
                current["history"], current["lookups"] = {}, []
        elif kind == "history" and current is not None:
            current["history"].setdefault(int(fields[0]), [int(v) for v in fields[1].split(",")])
        elif kind == "lookup" and current is not None:
            current["lookups"].append((fields[0], *(None if v == "-" else int(v) for v in fields[1:])))
    return rows, seen


base_parse, weatherai.parse = weatherai.parse, parse


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--mgba", default=r"C:\mGBA-0.11.0\mGBA.exe")
    parser.add_argument("--msys", default=r"C:\msys64")
    parser.add_argument("--workdir", default=str(REPO / "build" / "movehistoryai-test"),
                        help="must be outside %%TEMP%%, or mGBA stops on a warning dialog")
    parser.add_argument("--stock", default="pokefirered_rev1")
    parser.add_argument("--fixed", default="pokefireleafdefinitive_firered")
    parser.add_argument("--prefix", help="pre-fix EarthBrown, path without extension")
    parser.add_argument("--sessions", nargs="+", default=list(SESSIONS), choices=list(SESSIONS))
    parser.add_argument("--timeout", type=int, default=900, help="seconds per mGBA run")
    args = parser.parse_args()

    work = Path(args.workdir).resolve()
    work.mkdir(parents=True, exist_ok=True)
    mgba = work / "mgba" / Path(args.mgba).name
    if not mgba.exists():
        shutil.copytree(Path(args.mgba).parent, mgba.parent, dirs_exist_ok=True)
    prefix = args.prefix
    default = "build/movehistoryai-test/matched/prefix/pokefireleafdefinitive_firered"
    if not prefix and (REPO / f"{default}.gba").exists():
        prefix = default
    roms = {"stock": args.stock, **({"prefix": prefix} if prefix else {}), "fixed": args.fixed}
    if not prefix:
        print("no pre-fix ROM: running stock and fixed EarthBrown only")
    for label, rom in roms.items():
        print(f"{label}: {rom}.gba SHA-1 {hashlib.sha1((REPO / f'{rom}.gba').read_bytes()).hexdigest()}")
    stub = weatherai.build_stub(args, work)
    tables = {label: weatherai.symbols(args, rom) for label, rom in roms.items()}
    totals = {label: [0, 0] for label in roms}  # passed, failed
    for session in args.sessions:
        print(f"-- {session}")
        for label, rom in roms.items():
            (rows, seen), log = weatherai.run(args, work, mgba, label, rom, session, stub, tables[label])
            by_name = {row["name"]: row for row in rows}
            if "error" in seen or "done" not in seen:
                print(f"{label}: {seen.get('error', 'did not finish')} (see {log})")
            for row in SESSIONS[session]["rows"]:
                if row["name"] in by_name:
                    problems, detail = judge(label, row, by_name[row["name"]])
                else:
                    problems, detail = ["not run"], ""
                totals[label][bool(problems)] += 1
                verdict = "FAIL: " + "; ".join(problems) if problems else "PASS"
                print(f"{row['name']:<42} {label:<6} {detail}  {verdict}", flush=True)
    for label, (passed, failed) in totals.items():
        print(f"{label} ({roms[label]}): {passed}/{passed + failed} passed")
    sys.exit(1 if any(failed for _, failed in totals.values()) else 0)


if __name__ == "__main__":
    main()
