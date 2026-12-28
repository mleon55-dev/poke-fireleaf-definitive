#!/usr/bin/env python3
"""Trainer AI weather scoring: stock FireRed 1.1 against EarthBrown.

Build both first (make compare_firered_rev1; make fireleafdefinitive). Each run starts a
new game with no save file, so no existing save is read or written, and reads the
scores of the normal trainer AI decision. The fixtures, the state written and the
controlled RNG are described in weather_ai_test.lua.

Every row holds one candidate under test and Splash, which no rule scores and so
stays at 100. Stock is the control and is expected to show the errors; EarthBrown
must give the score the move's behavior in this engine calls for. "engine-*" rows
let the turn play out to show that behavior.

To run the build from before the fix, keep its .gba and .elf in a folder and pass
its path without extension with --prefix. It must score as stock does. The
default is used when the files exist:
    build/weatherai-test/prefix/pokefireleafdefinitive_firered

mGBA is copied into the work folder and run from there, so its autorun setting
cannot collide with another harness using the installed copy.
"""
import argparse
import bisect
import hashlib
import json
import shutil
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
sys.path.insert(0, str(HERE.parent / "roamer"))
from run import autorun_entry, build_stub, tool  # noqa: E402

SITES = """BattleAI_SetupAIData BattleAI_ChooseMoveOrAction Cmd_get_ability Cmd_if_random_less_than""".split()
SYMBOLS = SITES + """CB2_Overworld BattleMainCB2 gMain gPlayerParty gBattleMons gBattleWeather gWishFutureKnock
gBattleResources gBattlerTarget gBattlerAttacker gActiveBattler gChosenMoveByBattler gDisplayedStringBattle
gBattlerControllerFuncs HandleInputChooseMove gRngValue gTrainers gTrainerBattleOpponent_A Random
Cmd_get_weather Cmd_if_equal ZeroPlayerPartyMons ScriptGiveMon SetMonMoveSlot FlagSet StartTrainerBattle""".split()
INVERSE = pow(1103515245, -1, 1 << 32)  # undoes ISO_RANDOMIZE1's multiplier

GRIMER, GOLDEEN, JOLTEON, SNORLAX, LOMBRE, NINJASK, KYOGRE = 88, 118, 135, 143, 296, 302, 404
POUND, FLY, SPLASH, SANDSTORM, MORNING_SUN, SYNTHESIS, MOONLIGHT = 1, 19, 150, 201, 234, 235, 236
RAIN_DANCE, SUNNY_DAY, HAIL = 240, 241, 258
SPEED_BOOST, CLOUD_NINE, IMMUNITY = 3, 13, 17
SWIFT_SWIM, WATER_VEIL, RAIN_DISH, AIR_LOCK = 33, 41, 44, 77
NORMAL, GROUND, ROCK, STEEL, ICE = 0, 4, 5, 8, 15
CLEAR, RAIN, DOWNPOUR, DRIZZLE_RAIN, SAND, SAND_STREAM, SUN, DROUGHT, HAILING = 0, 1, 2, 5, 8, 16, 32, 64, 128
WEATHER_NAME = {0: "clear", 1: "rain", 2: "downpour", 5: "drizzle", 8: "sand", 16: "sandstream", 32: "sun",
                64: "drought", 128: "hail"}
HEALS = (MORNING_SUN, SYNTHESIS, MOONLIGHT)
NAME = {SPLASH: "Splash", FLY: "Fly", SANDSTORM: "Sandstorm", MORNING_SUN: "Morning Sun", SYNTHESIS: "Synthesis",
        MOONLIGHT: "Moonlight", RAIN_DANCE: "Rain Dance", SUNNY_DAY: "Sunny Day", HAIL: "Hail"}

# Foes (the AI's targets) by the ability stock mistakes for a weather in clear
# weather: AI_WEATHER_SUN 0, RAIN 1, SANDSTORM 2, HAIL 3.
PLAIN = {}  # Snorlax, Immunity or Thick Fat: matches no weather
NINJA = {"species": NINJASK}  # Speed Boost, 3: "hail"
STENCH = {"species": GRIMER}  # Stench, 1: "rain" (Sticky Hold with foeGuess=0)
DRIZ = {"species": KYOGRE}  # Drizzle, 2: "sandstorm"; only with clear weather written


def code(weather):
    """What get_weather should report: AI_WEATHER_*, or 4 for none."""
    for mask, value in ((7, 1), (0x18, 2), (0x60, 0), (0x80, 3)):
        if weather & mask:
            return value
    return 4


def state(species=SNORLAX, ability=IMMUNITY, types=(NORMAL, NORMAL), hp=100, speed=100, moves=None):
    values = dict(species=species, ability=ability, types=types, hp=hp, speed=speed)
    if moves:
        values["moves"] = moves
    return values


def single(name, move, weather, stock, fixed, ai=None, foe=None, **extra):
    """One decision. stock and fixed are the candidate's score; Splash is 100."""
    # The candidate takes slot 0 when a build penalizes it, so that the forced
    # lowest-slot tie-break makes both the penalty and its absence visible.
    moves = [move, SPLASH] if min(stock, fixed) < 100 else [SPLASH, move]
    user = state(**{**dict(moves=moves), **(ai or {})})
    target = state(**{**dict(speed=50), **(foe or {})})
    return dict(name=name, weather=weather, mons={1: user, 0: target}, move=move,
                want={"stock": {1: stock}, "fixed": {1: fixed}}, moves={1: moves}, **extra)


def heal(name, weather, stock, fixed, move=MOONLIGHT, ai=None, foe=None):
    """A healing candidate: 30% HP and slower than the target unless changed."""
    return single(name, move, weather, stock, fixed, ai={"hp": 30, **(ai or {})},
                  foe={"speed": 500, **(foe or {})})


def fly(name, weather, types, stock, fixed, foe=None):
    """A semi-invulnerable candidate with a faster target."""
    return single(name, FLY, weather, stock, fixed, ai={"types": types}, foe={"speed": 500, **(foe or {})})


def rain_user(name, species, ability, speed, stock, fixed, hp=100):
    """Rain Dance in clear weather. speed is the target's; the user's is 100."""
    return single(name, RAIN_DANCE, CLEAR, stock, fixed, ai={"species": species, "ability": ability, "hp": hp},
                  foe={"speed": speed})


def engine(name, move, weather, ai=None, foe=None, hp_change=None, message=None):
    """The turn plays out. hp_change(max HP, starting HP) is what the engine does."""
    user = state(**{**dict(moves=[move]), **(ai or {})})
    return dict(name=name, weather=weather, mons={1: user, 0: state(**{**dict(speed=50), **(foe or {})})},
                move=move, moves={1: [move]}, execute=True, hp_change=hp_change, message=message)


def sand_or_hail(max_hp):
    return max_hp // 16


def healed(fraction, damaged=False):
    def change(max_hp, start):
        amount = {"half": max_hp // 2, "quarter": max_hp // 4, "sun": 20 * max_hp // 30}[fraction]
        return min(amount, max_hp - start) - (sand_or_hail(max_hp) if damaged else 0)
    return change


C9, LOCK = {"ability": CLOUD_NINE}, {"ability": AIR_LOCK}

SINGLES = [
    # Hail: -8 if already hailing (bad move), +1 to replace another weather.
    single("hail-clear", HAIL, CLEAR, 100, 100),
    single("hail-clear-speedboost-foe", HAIL, CLEAR, 92, 100, foe=NINJA),
    single("hail-clear-stench-foe", HAIL, CLEAR, 101, 100, foe=STENCH),
    single("hail-clear-stickyhold-foe", HAIL, CLEAR, 100, 100, foe=STENCH, foeGuess=0),
    single("hail-clear-lowhp", HAIL, CLEAR, 99, 99, ai={"hp": 30}, foe=STENCH),
    single("hail-hail", HAIL, HAILING, 92, 92, foe=NINJA),
    single("hail-rain", HAIL, RAIN, 101, 101),
    single("hail-sun", HAIL, SUN, 101, 101),
    single("hail-sand", HAIL, SAND, 101, 101),
    # Sunny Day.
    single("sunny-clear", SUNNY_DAY, CLEAR, 100, 100),
    single("sunny-clear-speedboost-foe", SUNNY_DAY, CLEAR, 101, 100, foe=NINJA),
    single("sunny-clear-stench-foe", SUNNY_DAY, CLEAR, 101, 100, foe=STENCH),
    single("sunny-clear-lowhp", SUNNY_DAY, CLEAR, 99, 99, ai={"hp": 30}, foe=NINJA),
    single("sunny-sun", SUNNY_DAY, SUN, 92, 92, foe=NINJA),
    single("sunny-drought", SUNNY_DAY, DROUGHT, 92, 92),
    single("sunny-rain", SUNNY_DAY, RAIN, 101, 101),
    single("sunny-sand", SUNNY_DAY, SAND, 101, 101),
    single("sunny-hail", SUNNY_DAY, HAILING, 101, 101),
    # Rain Dance.
    single("rain-clear", RAIN_DANCE, CLEAR, 100, 100),
    single("rain-clear-stench-foe", RAIN_DANCE, CLEAR, 92, 100, foe=STENCH),
    single("rain-clear-stickyhold-foe", RAIN_DANCE, CLEAR, 100, 100, foe=STENCH, foeGuess=0),
    single("rain-clear-speedboost-foe", RAIN_DANCE, CLEAR, 101, 100, foe=NINJA),
    single("rain-rain", RAIN_DANCE, RAIN, 92, 92),
    single("rain-downpour", RAIN_DANCE, DOWNPOUR, 92, 92),
    single("rain-drizzle", RAIN_DANCE, DRIZZLE_RAIN, 92, 92),
    single("rain-sun", RAIN_DANCE, SUN, 101, 101),
    single("rain-sand", RAIN_DANCE, SAND, 101, 101),
    single("rain-hail", RAIN_DANCE, HAILING, 101, 101),
    # Rain Dance and the user's own Ability and speed.
    rain_user("rain-faster-swiftswim", LOMBRE, SWIFT_SWIM, 50, 100, 100),
    rain_user("rain-faster-raindish", LOMBRE, RAIN_DISH, 50, 101, 101),
    rain_user("rain-slower-waterveil", GOLDEEN, WATER_VEIL, 500, 100, 100),
    rain_user("rain-slower-swiftswim", GOLDEEN, SWIFT_SWIM, 500, 101, 101),
    rain_user("rain-slower-speedboost", NINJASK, SPEED_BOOST, 500, 101, 100),
    rain_user("rain-faster-speedboost", NINJASK, SPEED_BOOST, 50, 100, 100),
    rain_user("rain-slower-lowhp", GOLDEEN, WATER_VEIL, 500, 99, 99, hp=30),
    # Sandstorm has only the bad-move check.
    single("sand-clear", SANDSTORM, CLEAR, 100, 100),
    single("sand-clear-speedboost-foe", SANDSTORM, CLEAR, 100, 100, foe=NINJA),
    single("sand-clear-drizzle-foe", SANDSTORM, CLEAR, 92, 100, foe=DRIZ),
    single("sand-sand", SANDSTORM, SAND, 92, 92),
    single("sand-sandstream", SANDSTORM, SAND_STREAM, 92, 92),
    single("sand-rain", SANDSTORM, RAIN, 100, 100),
    # Cloud Nine and Air Lock do not change the weather moves' rules: the move
    # still fails on set weather (engine-* rows), and replacing weather still scores.
    single("rain-rain-cloudnine", RAIN_DANCE, RAIN, 92, 92, foe=C9),
    single("sunny-sun-airlock", SUNNY_DAY, SUN, 92, 92, foe=LOCK),
    single("sand-sand-cloudnine", SANDSTORM, SAND, 92, 92, foe=C9),
    single("hail-hail-airlock", HAIL, HAILING, 92, 92, foe=LOCK),
    single("hail-rain-cloudnine", HAIL, RAIN, 101, 101, foe=C9),
    # Moonlight, Synthesis and Morning Sun: -2 when the weather cuts the healing.
    heal("heal-clear", CLEAR, 102, 102),
    heal("heal-clear-speedboost-foe", CLEAR, 100, 102, foe=NINJA),
    heal("heal-clear-stench-foe", CLEAR, 100, 102, foe=STENCH),
    heal("heal-clear-drizzle-foe", CLEAR, 100, 102, foe=DRIZ),
    heal("heal-rain", RAIN, 100, 100),
    heal("heal-sand", SAND, 100, 100),
    heal("heal-hail", HAILING, 100, 100),
    heal("heal-sun", SUN, 102, 102),
    heal("heal-rain-cloudnine", RAIN, 100, 102, foe=C9),
    heal("heal-hail-airlock", HAILING, 100, 102, foe=LOCK),
    heal("heal-sand-user-cloudnine", SAND, 100, 102, ai=C9),
    heal("heal-sun-cloudnine", SUN, 102, 102, foe=C9),
    heal("heal-clear-cloudnine", CLEAR, 102, 102, foe=C9),
    heal("heal-rain-fullhp", RAIN, 95, 95, ai={"hp": 100}),
    heal("heal-clear-fullhp-speedboost-foe", CLEAR, 95, 97, ai={"hp": 100}, foe=NINJA),
    heal("heal-rain-userfaster", RAIN, 90, 90, foe={"speed": 50}),
    heal("heal-clear-userfaster-speedboost-foe", CLEAR, 90, 92, foe={**NINJA, "speed": 50}),
    heal("morningsun-clear-speedboost-foe", CLEAR, 100, 102, move=MORNING_SUN, foe=NINJA),
    heal("morningsun-sun", SUN, 102, 102, move=MORNING_SUN),
    heal("synthesis-rain", RAIN, 100, 100, move=SYNTHESIS),
    heal("synthesis-rain-airlock", RAIN, 100, 102, move=SYNTHESIS, foe=LOCK),
    # Fly, with nothing seen of the target's moves. Stock always scores it as if
    # the target could Protect, -1, and never reads the weather. EarthBrown: +1
    # for a type the weather spares, or for a user the target does not outspeed.
    fly("fly-clear", CLEAR, (NORMAL, NORMAL), 99, 100),
    fly("fly-clear-speedboost-foe", CLEAR, (ROCK, ROCK), 99, 100, foe=NINJA),
    fly("fly-hail-ice", HAILING, (ICE, ICE), 99, 101),
    fly("fly-hail-rock", HAILING, (ROCK, ROCK), 99, 100),
    fly("fly-sand-ice", SAND, (ICE, ICE), 99, 100),
    fly("fly-sand-rock", SAND, (ROCK, ROCK), 99, 101),
    fly("fly-hail-ice-cloudnine", HAILING, (ICE, ICE), 99, 100, foe=C9),
    fly("fly-sand-rock-airlock", SAND, (ROCK, ROCK), 99, 100, foe=LOCK),
    single("fly-hail-rock-userfaster", FLY, HAILING, 99, 101, ai={"types": (ROCK, ROCK)}),
    # What the engine does with these moves in the same states.
    engine("engine-moonlight-clear", MOONLIGHT, CLEAR, ai={"hp": 30}, hp_change=healed("half")),
    engine("engine-moonlight-rain", MOONLIGHT, RAIN, ai={"hp": 30}, hp_change=healed("quarter")),
    engine("engine-moonlight-sun", MOONLIGHT, SUN, ai={"hp": 30}, hp_change=healed("sun")),
    engine("engine-moonlight-sand", MOONLIGHT, SAND, ai={"hp": 30}, hp_change=healed("quarter", True)),
    engine("engine-moonlight-hail", MOONLIGHT, HAILING, ai={"hp": 30}, hp_change=healed("quarter", True)),
    engine("engine-moonlight-rain-cloudnine", MOONLIGHT, RAIN, ai={"hp": 30}, foe=C9, hp_change=healed("half")),
    engine("engine-moonlight-hail-airlock", MOONLIGHT, HAILING, ai={"hp": 30}, foe=LOCK, hp_change=healed("half")),
    engine("engine-fly-sand-rock", FLY, SAND, ai={"types": (ROCK, ROCK)}, hp_change=lambda m, s: 0),
    engine("engine-fly-sand-ice", FLY, SAND, ai={"types": (ICE, ICE)}, hp_change=lambda m, s: -sand_or_hail(m)),
    engine("engine-fly-hail-ice", FLY, HAILING, ai={"types": (ICE, ICE)}, hp_change=lambda m, s: 0),
    engine("engine-fly-hail-rock", FLY, HAILING, ai={"types": (ROCK, ROCK)},
           hp_change=lambda m, s: -sand_or_hail(m)),
    engine("engine-fly-hail-rock-cloudnine", FLY, HAILING, ai={"types": (ROCK, ROCK)}, foe=C9,
           hp_change=lambda m, s: 0),
    engine("engine-raindance-rain-cloudnine", RAIN_DANCE, RAIN, foe=C9, message="But it failed!"),
    engine("engine-sunnyday-sun-airlock", SUNNY_DAY, SUN, foe=LOCK, message="But it failed!"),
]


def double(name, move, weather, stock, fixed, users=({}, {}), foes=({}, {}), target=0, **extra):
    """Both of the AI's Pokemon decide. stock and fixed are (battler 1, battler 3)."""
    moves = [move, SPLASH] if min(stock + fixed) < 100 else [SPLASH, move]
    mons = {battler: state(**{**dict(moves=moves, speed=100 + battler), **users[i]})
            for i, battler in enumerate((1, 3))}
    mons |= {battler: state(**{**dict(speed=50 + battler), **foes[i]}) for i, battler in enumerate((0, 2))}
    return dict(name=name, weather=weather, mons=mons, move=move, target=target,
                want={"stock": dict(zip((1, 3), stock)), "fixed": dict(zip((1, 3), fixed))},
                moves={1: moves, 3: moves}, **extra)


FAST = ({"speed": 500}, {"speed": 501})
HURT = ({"hp": 30}, {"hp": 30})
NINJA_LEFT = ({"species": NINJASK}, {})
DOUBLES = [
    double("double-hail-clear-target-speedboost", HAIL, CLEAR, (92, 92), (100, 100), foes=NINJA_LEFT, target=0),
    double("double-hail-clear-target-plain", HAIL, CLEAR, (100, 100), (100, 100), foes=NINJA_LEFT, target=2),
    double("double-fly-hail", FLY, HAILING, (99, 99), (101, 100),
           users=({"types": (ICE, ICE)}, {"types": (ROCK, ROCK)}), foes=FAST),
    double("double-rain-user-ability", RAIN_DANCE, CLEAR, (101, 100), (101, 100),
           users=({"species": GOLDEEN, "ability": SWIFT_SWIM}, {"species": GOLDEEN, "ability": WATER_VEIL}),
           foes=FAST),
    double("double-heal-rain", MOONLIGHT, RAIN, (100, 100), (100, 100), users=HURT, foes=FAST),
    double("double-heal-rain-partner-cloudnine", MOONLIGHT, RAIN, (100, 100), (102, 102),
           users=({"hp": 30}, {"hp": 30, "ability": CLOUD_NINE}), foes=FAST),
    double("double-heal-clear-target-speedboost", MOONLIGHT, CLEAR, (100, 100), (102, 102), users=HURT,
           foes=({"species": NINJASK, "speed": 500}, {"speed": 501}), target=0),
    double("double-heal-clear-target-plain", MOONLIGHT, CLEAR, (102, 102), (102, 102), users=HURT,
           foes=({"species": NINJASK, "speed": 500}, {"speed": 501}), target=2),
]

# The player changes the weather between turns; no battle state is written. The
# AI's Jolteon is faster, so the player's weather move is the last word. Grimer's
# Stench is what stock reads as "rain" in clear weather.
# (player's move slot after this decision, weather expected at this decision)
TURN_PLAN = [(0, CLEAR), (1, RAIN), (2, SUN), (3, SAND), (3, SAND), (3, SAND), (3, SAND), (None, CLEAR)]
TURNS = [dict(name=f"turn{i + 1}-{WEATHER_NAME[weather]}", move=MOONLIGHT, expected_weather=weather,
              foeGuess=1, **({} if slot is None else {"playerSlot": slot}))
         for i, (slot, weather) in enumerate(TURN_PLAN)]

PADDING = [POUND] * 4
SESSIONS = {
    "singles": dict(rows=SINGLES, trainer=89, players=[(SNORLAX, 50, [SPLASH])], foes=[(SNORLAX, 50, PADDING)]),
    "doubles": dict(rows=DOUBLES, trainer=484, players=[(SNORLAX, 50, [SPLASH])] * 2,
                    foes=[(SNORLAX, 50, PADDING)] * 2),
    "turns": dict(rows=TURNS, trainer=89, players=[(GRIMER, 50, [RAIN_DANCE, SUNNY_DAY, SANDSTORM, SPLASH])],
                  foes=[(JOLTEON, 50, [SPLASH, MOONLIGHT])]),
}


def lua(value):
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return str(value)
    if isinstance(value, str):
        return json.dumps(value)  # a Lua string literal for the ASCII used here
    if isinstance(value, dict):
        return "{" + ",".join(f"[{lua(k)}]={lua(v)}" for k, v in value.items()) + "}"
    return "{" + ",".join(lua(v) for v in value) + "}"


def symbols(args, rom):
    text = subprocess.run([tool(args, "nm"), "-n", str(REPO / f"{rom}.elf")], check=True,
                          capture_output=True, text=True).stdout
    found, functions = {}, []
    for parts in (line.split() for line in text.splitlines()):
        if len(parts) == 3:
            found.setdefault(parts[2], []).append(int(parts[0], 16))
            if parts[1] in "tT" and parts[0].startswith("08"):
                functions.append(int(parts[0], 16))
    missing = set(SYMBOLS + ["HandleInputChooseAction"]) - set(found)
    if missing:
        sys.exit(f"{rom}.elf is missing symbols: {sorted(missing)}")
    # Several controllers define the input handlers; the player's sit together.
    anchor = min(found["HandleInputChooseAction"])
    table = {name: found[name][0] for name in SYMBOLS if len(found[name]) == 1}
    table["HandleInputChooseAction"] = anchor
    table["HandleInputChooseMove"] = min(found["HandleInputChooseMove"], key=lambda a: abs(a - anchor))
    duplicated = [name for name in SYMBOLS if name not in table]
    if duplicated:
        sys.exit(f"{rom}.elf has more than one of: {duplicated}")
    ranges = {name: [table[name], functions[bisect.bisect(functions, table[name])]] for name in SITES}
    return table, ranges


def parse(log):
    """Rows in order, each with its records."""
    rows, current, seen = [], None, {}
    if not log.exists():
        return rows, seen
    for line in log.read_text(errors="replace").splitlines():
        kind, *fields = line.split("|")
        if kind == "row":
            current = dict(name=fields[0], saw=[], decide={}, chosen={}, mons={}, msgs=[])
            rows.append(current)
        elif kind in ("error", "done", "started"):
            seen[kind] = "|".join(fields)
        elif current is None:
            continue
        elif kind == "saw":
            current["saw"].append(tuple(int(v) for v in fields))
        elif kind == "decide":
            battler, weather, *rest = (int(v) for v in fields)
            current["decide"].setdefault(battler, dict(weather=weather, scores=rest[:4], target=rest[4]))
        elif kind == "chosen":
            current["chosen"][int(fields[0])] = int(fields[1])
        elif kind == "mon":
            tag, battler, *rest = fields
            current["mons"].setdefault((tag, int(battler)), [int(v) for v in rest])
        elif kind == "msg":
            current["msgs"].append(fields[0])
        elif kind == "weather":
            current["end_weather"] = int(fields[0])
    return rows, seen


def judge(label, spec, seen):
    """One row on one build: problems and a one-line summary."""
    move, fixed = spec["move"], label == "fixed"
    problems = []
    if spec.get("execute"):
        for battler in spec["moves"]:
            if seen["chosen"].get(battler) != move:
                problems.append(f"battler {battler} chose {seen['chosen'].get(battler)}, wanted {move}")
        start, end = seen["mons"].get(("decide", 1)), seen["mons"].get(("after", 1))
        if not start or not end:
            return problems + ["the turn did not finish"], ""
        change = end[0] - start[0]
        detail = f"HP {start[0]}->{end[0]} of {start[1]}"
        if spec["hp_change"]:
            wanted = spec["hp_change"](start[1], start[0])
            if change != wanted:
                problems.append(f"HP changed by {change}, wanted {wanted}")
        if spec["message"]:
            if spec["message"] not in seen["msgs"]:
                problems.append(f"no message {spec['message']!r}: {seen['msgs']}")
            else:
                detail += f" \"{spec['message']}\""
        return problems, detail

    details = []
    suppressed = any(m.get("ability") in (CLOUD_NINE, AIR_LOCK) for m in spec.get("mons", {}).values())
    for battler in sorted(spec.get("want", {}).get("stock", {1: None})):
        decision = seen["decide"].get(battler)
        if not decision:
            return [f"battler {battler} made no decision"], ""
        scores = decision["scores"]
        if "want" in spec:
            moves = spec["moves"][battler]
            weather = spec["weather"]
            score = spec["want"]["fixed" if fixed else "stock"][battler]
        else:  # turns: the expectation follows the weather and HP at this decision
            moves = [SPLASH, MOONLIGHT]
            weather = spec["expected_weather"]
            hp, max_hp = seen["mons"][("decide", battler)][:2]
            # Stock reads the foe's Stench as rain in clear weather.
            penalty = 2 if code(weather) in (1, 2, 3) or (not fixed and weather == CLEAR) else 0
            score = 100 - penalty - (3 if hp == max_hp else 8)
        if decision["weather"] != weather:
            problems.append(f"battler {battler}: weather {decision['weather']}, wanted {weather}")
        wanted = [0, 0, 0, 0]
        for slot, candidate in enumerate(moves):
            wanted[slot] = 100 if candidate == SPLASH else score
        if scores != wanted:
            problems.append(f"battler {battler}: scores {scores}, wanted {wanted}")
        # A tie goes to the lowest slot.
        best = moves[wanted.index(max(wanted[:len(moves)]))]
        if seen["chosen"].get(battler) != best:
            problems.append(f"battler {battler}: chose {seen['chosen'].get(battler)}, wanted {best}")
        values = [value for who, considered, value in seen["saw"] if who == battler and considered == move]
        if fixed:
            want_code = 4 if suppressed and move in HEALS + (FLY,) else code(weather)
            if not values:
                problems.append(f"battler {battler}: the weather was never read")
            if any(value != want_code for value in values):
                problems.append(f"battler {battler}: get_weather gave {values}, wanted {want_code}")
        elif move == FLY and values:
            problems.append(f"battler {battler}: semi-invulnerable scoring read the weather")
        shown = " ".join(f"{NAME[m]}={scores[i]}" for i, m in enumerate(moves))
        details.append(f"b{battler}[{shown} chose={NAME.get(seen['chosen'].get(battler), '?')} "
                       f"saw={'/'.join(map(str, values)) or '-'} target={decision['target']}]")
    return problems, f"weather={WEATHER_NAME.get(weather, weather)} " + " ".join(details)


def run(args, work, mgba, label, rom, session, stub, syms):
    sym, ranges = syms
    folder = work / f"{label}-{session}"
    shutil.rmtree(folder, ignore_errors=True)
    folder.mkdir()
    path = Path(shutil.copy(REPO / f"{rom}.gba", folder))
    log, script = folder / "run.log", folder / "autorun.lua"
    spec = SESSIONS[session]
    rows = [{k: v for k, v in row.items() if k not in ("want", "hp_change", "message", "moves")}
            for row in spec["rows"]]
    member = lambda m: dict(species=m[0], level=m[1], moves=m[2])
    cfg = dict(session=session, rows=rows, trainer=spec["trainer"], players=[member(m) for m in spec["players"]],
               foes=[member(m) for m in spec["foes"]], sym=sym, sites=ranges, stub=list(stub), inverse=INVERSE,
               log=str(log), dir=folder.as_posix(), stampHistory=label == "fixed")
    script.write_text(f"local CFG = {lua(cfg)}\n" + (HERE / "weather_ai_test.lua").read_text())
    (mgba.parent / "qt.ini").write_text(autorun_entry(script))
    command = [str(mgba)]
    for option in ("videoSync=0", "audioSync=0", "mute=1", "fpsTarget=900"):
        command += ["-C", option]
    process = subprocess.Popen(command + [str(path)])
    try:
        deadline, start_by = time.time() + args.timeout, time.time() + 60
        while time.time() < deadline and process.poll() is None and "done" not in parse(log)[1]:
            if time.time() > start_by and not log.exists():
                break  # the autorun script did not load
            time.sleep(0.5)
    finally:
        if process.poll() is None:
            process.kill()  # only the mGBA process started here
            process.wait()
    return parse(log), log


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--mgba", default=r"C:\mGBA-0.11.0\mGBA.exe")
    parser.add_argument("--msys", default=r"C:\msys64")
    parser.add_argument("--workdir", default=str(REPO / "build" / "weatherai-test"),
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
    default = "build/weatherai-test/prefix/pokefireleafdefinitive_firered"
    if not prefix and (REPO / f"{default}.gba").exists():
        prefix = default
    roms = {"stock": args.stock, **({"prefix": prefix} if prefix else {}), "fixed": args.fixed}
    if not prefix:
        print("no pre-fix ROM: running stock and fixed EarthBrown only")
    for label, rom in roms.items():
        print(f"{label}: {rom}.gba SHA-1 {hashlib.sha1((REPO / f'{rom}.gba').read_bytes()).hexdigest()}")
    stub = build_stub(args, work)
    tables = {label: symbols(args, rom) for label, rom in roms.items()}
    totals = {label: [0, 0] for label in roms}  # passed, failed
    for session in args.sessions:
        print(f"-- {session}")
        for label, rom in roms.items():
            (rows, seen), log = run(args, work, mgba, label, rom, session, stub, tables[label])
            by_name = {row["name"]: row for row in rows}
            if "error" in seen or "done" not in seen:
                print(f"{label}: {seen.get('error', 'did not finish')} (see {log})")
            for spec in SESSIONS[session]["rows"]:
                if spec["name"] in by_name:
                    try:
                        problems, detail = judge(label, spec, by_name[spec["name"]])
                    except (KeyError, IndexError, ValueError) as error:
                        problems, detail = [repr(error)], ""
                else:
                    problems, detail = ["not run"], ""
                totals[label][bool(problems)] += 1
                verdict = "FAIL: " + "; ".join(problems) if problems else "PASS"
                print(f"{spec['name']:<40} {label:<6} {detail}  {verdict}", flush=True)
    for label, (passed, failed) in totals.items():
        print(f"{label} ({roms[label]}): {passed}/{passed + failed} passed")
    sys.exit(1 if any(failed for _, failed in totals.values()) else 0)


if __name__ == "__main__":
    main()
