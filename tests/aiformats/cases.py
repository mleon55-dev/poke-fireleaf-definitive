"""Rows and sessions of the doubles / special trainer format AI regression.

A row names the score commands each AI battler must run for the candidate move,
as (script label, delta) pairs, for retail ("stock") and Definitive ("fixed").
The wanted score is 100 plus those deltas; the other move is Splash, which no
rule scores. Labels are the nearest script label before the command.
"""

# Species, moves, Abilities, types, weather and flag values used by the rows.
SNORLAX, GRIMER, GOLDEEN, NINJASK, LOMBRE = 143, 88, 118, 302, 296
POUND, DIG, DOUBLE_TEAM, DEFENSE_CURL, HARDEN, COUNTER = 1, 91, 104, 111, 106, 68
RAZOR_WIND, FLY, SPLASH, DIVE, PROTECT, FORESIGHT, LOCK_ON = 13, 19, 150, 291, 182, 193, 199
FACADE, SANDSTORM, MOONLIGHT, MORNING_SUN, SYNTHESIS, RAIN_DANCE, SUNNY_DAY, HAIL = 263, 201, 236, 234, 235, 240, 241, 258
SURF, UNAVAILABLE = 57, 0xFFFF
SAND_VEIL, CLOUD_NINE, IMMUNITY, SWIFT_SWIM, RAIN_DISH, AIR_LOCK = 8, 13, 17, 33, 44, 77
NORMAL, ROCK, GHOST, ICE = 0, 5, 7, 15
CLEAR, RAIN, SAND, SUN, HAILING = 0, 1, 8, 32, 128
POISON, BURN, PARALYSIS, TOXIC, SLEEP = 0x8, 0x10, 0x40, 0x80, 0x2
IDENTIFIED = 1 << 29
HEALS = (MOONLIGHT, MORNING_SUN, SYNTHESIS)

# gBattleTypeFlags
TYPE_DOUBLE, TYPE_TRAINER, TYPE_BATTLE_TOWER, TYPE_TRAINER_TOWER = 1 << 0, 1 << 3, 1 << 8, 1 << 19

NAME = {POUND: "Pound", RAZOR_WIND: "Razor Wind", FLY: "Fly", DIG: "Dig", DIVE: "Dive", SPLASH: "Splash",
        FORESIGHT: "Foresight", FACADE: "Facade", SANDSTORM: "Sandstorm", MOONLIGHT: "Moonlight",
        MORNING_SUN: "Morning Sun", SYNTHESIS: "Synthesis", RAIN_DANCE: "Rain Dance", SUNNY_DAY: "Sunny Day",
        HAIL: "Hail", HARDEN: "Harden", COUNTER: "Counter", PROTECT: "Protect"}


def code(weather):
    """What get_weather should report: AI_WEATHER_*, or 4 for none."""
    for mask, value in ((7, 1), (0x18, 2), (0x60, 0), (0x80, 3)):
        if weather & mask:
            return value
    return 4


# Score commands, by the label they follow.
FORESIGHT_DOWN = [("AI_CV_Foresight", -2)]
FORESIGHT_UP = [("AI_CV_Foresight3", 2)]
IDENTIFIED_DOWN = ("Score_Minus10", -10)
FACADE_UP = [("AI_CV_Facade", 1)]
BAD_WEATHER = ("Score_Minus8", -8)
RAIN_UP = ("AI_CV_RainDance3", 1)
SUNNY_UP = ("AI_CV_SunnyDay2", 1)
HEAL_WEATHER = ("AI_CV_HealWeather_ScoreDown2", -2)
HEAL_UP = ("AI_CV_Heal6", 2)
HEAL_FULL = ("AI_CV_Heal3", -3)
HEAL_CUT = [HEAL_WEATHER, HEAL_UP]
SEMI_PROTECT = [("AI_CV_SemiInvulnerable", -1)]
SEMI_UP = [("AI_CV_SemiInvulnerable_TryEncourage", 1)]
CHARGE_DOWN = [("AI_CV_ChargeUpMove_ScoreDown2", -2)]
COUNTER_UP = [("AI_CV_Counter4", 1)]
COUNTER_DOWN = [("AI_CV_Counter_ScoreDown1", -1)]
DEFENSE_DOWN = [("AI_CV_DefenseUp_ScoreDown2", -2)]

MARKER = 0xEE  # what an unchecked lookup past gBattleMoves reads


def row(name, family, candidate, stock, fixed, mons=None, **extra):
    """One decision. stock and fixed are branch lists, or {battler: list} in doubles."""
    return dict(name=name, family=family, candidate=candidate, stock=stock, fixed=fixed, mons=mons or {}, **extra)


def engine(name, move, weather, types, hp_change):
    """The turn plays out; the AI's only move is move. hp_change is a fraction of
    max HP expressed as a divisor: 0 keeps HP, 16 loses max//16."""
    return dict(name=name, family="weather-limit", candidate=move, stock=None, fixed=None, execute=True,
                weather=weather, mons={1: {"types": types}, 0: {"speed": 500}}, hp_change=hp_change,
                moves=[move])


# --- singles: the AI is battler 1, its target battler 0 ----------------------
HURT_USER = {"hp": 30}
FAST = {"speed": 500}
GHOST1, GHOST2, EVA9, EVA8 = {"types": (GHOST, NORMAL)}, {"types": (NORMAL, GHOST)}, {"evasion": 9}, {"evasion": 8}


def foresight(name, stock, fixed, mons, **extra):
    return row("foresight-" + name, "foresight", FORESIGHT, stock, fixed, mons, **extra)


def facade(name, stock, fixed, mons, **extra):
    return row("facade-" + name, "facade", FACADE, stock, fixed, mons, **extra)


def weather(name, move, sky, stock, fixed, saw, mons=None, **extra):
    """saw is what retail's first get_weather reads (None: retail never reads)."""
    return row("weather-" + name, "weather", move, stock, fixed, mons, weather=sky, saw=saw, **extra)


def heal(name, sky, stock, fixed, saw, move=MOONLIGHT, user=None, foe=None):
    return weather(name, move, sky, stock, fixed, saw,
                   {1: {**HURT_USER, **(user or {})}, 0: {**FAST, **(foe or {})}})


def history(name, candidate, stock, fixed, mons=None, **extra):
    return row("history-" + name, "history", candidate, stock, fixed, mons, **extra)


def looked(last, field_value):
    """Lookups of Counter and the Defense rule: power, then type if power is not 0."""
    return [("power", last, field_value[0])] + ([("type", last, field_value[1])] if field_value[0] else [])


NINJA = {"species": NINJASK, "ability": 3}
STENCH = {"species": GRIMER, "ability": 1}
C9, LOCK = {"ability": CLOUD_NINE}, {"ability": AIR_LOCK}

SINGLES = [
    foresight("plain", FORESIGHT_DOWN, FORESIGHT_DOWN, {}),
    foresight("target-ghost1", FORESIGHT_DOWN, FORESIGHT_UP, {0: GHOST1}),
    foresight("target-ghost2", FORESIGHT_DOWN, FORESIGHT_UP, {0: GHOST2}),
    foresight("target-evasion9", FORESIGHT_DOWN, FORESIGHT_UP, {0: EVA9}),
    foresight("target-evasion8", FORESIGHT_DOWN, FORESIGHT_DOWN, {0: EVA8}),
    foresight("user-ghost1", FORESIGHT_UP, FORESIGHT_DOWN, {1: GHOST1}),
    foresight("user-evasion9", FORESIGHT_UP, FORESIGHT_DOWN, {1: EVA9}),
    foresight("ghost-low-roll", FORESIGHT_DOWN, [], {0: GHOST1}, roll=0),
    foresight("identified-ghost", [IDENTIFIED_DOWN] + FORESIGHT_DOWN, [IDENTIFIED_DOWN] + FORESIGHT_UP,
              {0: {**GHOST1, "status2": IDENTIFIED}}),

    facade("healthy", [], [], {}),
    facade("user-poison", [], FACADE_UP, {1: {"status1": POISON}}),
    facade("user-burn", [], FACADE_UP, {1: {"status1": BURN}}),
    facade("user-paralysis", [], FACADE_UP, {1: {"status1": PARALYSIS}}),
    facade("user-toxic", [], FACADE_UP, {1: {"status1": TOXIC}}),
    facade("target-poison", FACADE_UP, [], {0: {"status1": POISON}}),
    facade("target-burn", FACADE_UP, [], {0: {"status1": BURN}}),
    facade("both", FACADE_UP, FACADE_UP, {0: {"status1": BURN}, 1: {"status1": PARALYSIS}}),
    facade("user-sleep-target-burn", FACADE_UP, [], {0: {"status1": BURN}, 1: {"status1": SLEEP}}),

    # Clear weather: retail reads the target's Ability left in funcResult.
    weather("clear-hail-speedboost", HAIL, CLEAR, [BAD_WEATHER], [], 3, {0: NINJA}),
    weather("clear-raindance-stench", RAIN_DANCE, CLEAR, [BAD_WEATHER], [], 1, {0: STENCH}),
    weather("clear-sunnyday-stench", SUNNY_DAY, CLEAR, [SUNNY_UP], [], 1, {0: STENCH}),
    heal("clear-moonlight-speedboost", CLEAR, HEAL_CUT, [HEAL_UP], 3, foe=NINJA),
    heal("rain-moonlight", RAIN, HEAL_CUT, HEAL_CUT, 1),
    heal("rain-moonlight-cloudnine", RAIN, HEAL_CUT, [HEAL_UP], 1, foe=C9),
    heal("hail-moonlight-airlock", HAILING, HEAL_CUT, [HEAL_UP], 3, foe=LOCK),
    heal("sand-moonlight-user-cloudnine", SAND, HEAL_CUT, [HEAL_UP], 2, user=C9),
    heal("rain-synthesis-airlock", RAIN, HEAL_CUT, [HEAL_UP], 1, move=SYNTHESIS, foe=LOCK),
    heal("sun-morningsun", SUN, [HEAL_UP], [HEAL_UP], 0, move=MORNING_SUN),
    weather("rain-raindance-cloudnine", RAIN_DANCE, RAIN, [BAD_WEATHER], [BAD_WEATHER], 1, {0: C9}),

    history("charge-nothing-known", RAZOR_WIND, CHARGE_DOWN, []),
    history("charge-protect-known", RAZOR_WIND, CHARGE_DOWN, CHARGE_DOWN, history={0: [PROTECT]}),
    history("charge-protect-just-used", RAZOR_WIND, CHARGE_DOWN, CHARGE_DOWN, lastMove={0: PROTECT}),
    history("charge-protect-unused", RAZOR_WIND, CHARGE_DOWN, [], {0: {"moves": [PROTECT]}}),
    history("no-duplicates", RAZOR_WIND, CHARGE_DOWN, [], history={0: [POUND]}, lastMove={0: POUND}),
    history("switch-clears", RAZOR_WIND, CHARGE_DOWN, [], history={0: [PROTECT]}, partyIndex={0: 1}),
    # Effect guard (Fly asks for the effect of the target's last move).
    history("effect-unavailable", FLY, SEMI_PROTECT, SEMI_UP, lastMove={0: UNAVAILABLE},
            lookups={"stock": [], "fixed": [("effect", UNAVAILABLE, 0)]}),
    history("effect-lockon", FLY, SEMI_PROTECT, [], lastMove={0: LOCK_ON},
            lookups={"stock": [], "fixed": [("effect", LOCK_ON, 94)]}),
    # Power guard (Counter).
    history("power-unavailable", COUNTER, COUNTER_DOWN, [], lastMove={0: UNAVAILABLE},
            lookups={"stock": looked(UNAVAILABLE, (MARKER, MARKER)), "fixed": looked(UNAVAILABLE, (0, 0))}),
    history("power-physical", COUNTER, COUNTER_UP, COUNTER_UP, lastMove={0: POUND},
            lookups={"stock": looked(POUND, (40, 0)), "fixed": looked(POUND, (40, 0))}),
    history("power-special", COUNTER, COUNTER_DOWN, COUNTER_DOWN, lastMove={0: SURF},
            lookups={"stock": looked(SURF, (95, 11)), "fixed": looked(SURF, (95, 11))}),
    # Type guard: the last move turns unavailable between the two lookups, which
    # the game cannot do; it is the only way to reach the checked type lookup.
    history("type-unavailable-counter", COUNTER, COUNTER_DOWN, COUNTER_UP, lastMove={0: POUND},
            typeLast=UNAVAILABLE,
            lookups={"stock": [("power", POUND, 40), ("type", UNAVAILABLE, MARKER)],
                     "fixed": [("power", POUND, 40), ("type", UNAVAILABLE, 0)]}),
    history("type-unavailable-harden", HARDEN, DEFENSE_DOWN, [], {1: {"hp": 50}}, lastMove={0: POUND},
            typeLast=UNAVAILABLE, roll=0,
            lookups={"stock": [("power", POUND, 40), ("type", UNAVAILABLE, MARKER)],
                     "fixed": [("power", POUND, 40), ("type", UNAVAILABLE, 0)]}),

    # Known limitations, recorded apart: current behavior, not a claim it is right.
    row("limit-raindish-raining", "weather-limit", RAIN_DANCE, [BAD_WEATHER, RAIN_UP], [BAD_WEATHER, RAIN_UP],
        {1: {"species": LOMBRE, "ability": RAIN_DISH}}, weather=RAIN, saw=1),
    row("limit-replace-sun-cloudnine", "weather-limit", RAIN_DANCE, [RAIN_UP], [RAIN_UP], {0: C9},
        weather=SUN, saw=0),
    row("limit-sandveil", "weather-limit", SANDSTORM, [], [], {1: {"ability": SAND_VEIL}}, weather=CLEAR, saw=17),
    row("limit-dig-hail", "weather-limit", DIG, SEMI_PROTECT, [], {0: FAST}, weather=HAILING, saw=None),
    row("limit-dive-sand", "weather-limit", DIVE, SEMI_PROTECT, [], {0: FAST}, weather=SAND, saw=None),
    row("limit-history-full", "weather-limit", RAZOR_WIND, CHARGE_DOWN, [],
        history={0: [1, 2, 3, 4, 5, 6, 7, 8]}, lastMove={0: PROTECT}),
    engine("limit-engine-dig-hail", DIG, HAILING, (NORMAL, NORMAL), 0),
    engine("limit-engine-splash-hail", SPLASH, HAILING, (NORMAL, NORMAL), 16),
    engine("limit-engine-dive-sand", DIVE, SAND, (NORMAL, NORMAL), 0),
    engine("limit-engine-splash-sand", SPLASH, SAND, (NORMAL, NORMAL), 16),
]


# --- doubles: the AI is battlers 1 and 3, the player 0 and 2 -----------------
def both(branches):
    return {1: branches, 3: branches}


def aimed(flank):
    return {1: flank, 3: flank}


SPLIT = {1: 0, 3: 2}  # battler 1 aims at battler 0, battler 3 at battler 2


def dforesight(name, aim, stock, fixed, mons):
    return row("foresight-" + name, "foresight", FORESIGHT, stock, fixed, mons, aim=aimed(aim))


def dfacade(name, aim, stock, fixed, mons):
    return row("facade-" + name, "facade", FACADE, {1: stock[0], 3: stock[1]}, {1: fixed[0], 3: fixed[1]}, mons,
               aim=aimed(aim))


def status(battler, value):
    return {battler: {"status1": value}}


U, N = FACADE_UP, []
DOUBLE_HEAL_FOES = {0: {**NINJA, "speed": 500}, 2: {"speed": 501}}
DOUBLE_HURT = {1: {"hp": 30}, 3: {"hp": 30}, 0: {"speed": 500}, 2: {"speed": 501}}


def dhistory(name, aim, stock, fixed, **extra):
    return history(name, RAZOR_WIND, both(stock), fixed, aim=aim, **extra)


DOUBLES = [
    dforesight("aim0-ghost0", 0, both(FORESIGHT_DOWN), both(FORESIGHT_UP), {0: GHOST1}),
    dforesight("aim2-ghost0", 2, both(FORESIGHT_DOWN), both(FORESIGHT_DOWN), {0: GHOST1}),
    dforesight("aim2-ghost2", 2, both(FORESIGHT_DOWN), both(FORESIGHT_UP), {2: GHOST1}),
    dforesight("aim0-evasion2", 0, both(FORESIGHT_DOWN), both(FORESIGHT_DOWN), {2: EVA9}),
    dforesight("aim2-evasion2", 2, both(FORESIGHT_DOWN), both(FORESIGHT_UP), {2: EVA9}),
    dforesight("aim0-user1-ghost", 0, {1: FORESIGHT_UP, 3: FORESIGHT_DOWN}, both(FORESIGHT_DOWN), {1: GHOST1}),
    dforesight("aim2-user3-ghost", 2, {1: FORESIGHT_DOWN, 3: FORESIGHT_UP}, both(FORESIGHT_DOWN), {3: GHOST1}),

    # The same poison, burn or paralysis moved from battler to battler.
    dfacade("healthy", 0, (N, N), (N, N), {}),
    dfacade("aim0-status-on-b1", 0, (N, N), (U, N), status(1, POISON)),
    dfacade("aim0-status-on-b3", 0, (N, N), (N, U), status(3, POISON)),
    dfacade("aim0-status-on-b0", 0, (U, U), (N, N), status(0, POISON)),
    dfacade("aim0-status-on-b2", 0, (N, N), (N, N), status(2, POISON)),
    dfacade("aim2-status-on-b0", 2, (N, N), (N, N), status(0, POISON)),
    dfacade("aim2-status-on-b2", 2, (U, U), (N, N), status(2, POISON)),
    dfacade("aim2-status-on-b1", 2, (N, N), (U, N), status(1, BURN)),
    dfacade("aim2-status-on-b3", 2, (N, N), (N, U), status(3, PARALYSIS)),

    weather("clear-hail-aim0-speedboost", HAIL, CLEAR, both([BAD_WEATHER]), both([]), 3, {0: NINJA},
            aim=aimed(0)),
    weather("clear-hail-aim2-plain", HAIL, CLEAR, both([]), both([]), 17, {0: NINJA}, aim=aimed(2)),
    weather("clear-moonlight-aim0-speedboost", MOONLIGHT, CLEAR, both(HEAL_CUT), both([HEAL_UP]), 3,
            {1: {"hp": 30}, 3: {"hp": 30}, **DOUBLE_HEAL_FOES}, aim=aimed(0)),
    weather("rain-moonlight", MOONLIGHT, RAIN, both(HEAL_CUT), both(HEAL_CUT), 1, DOUBLE_HURT, aim=aimed(0)),
    weather("rain-moonlight-partner-cloudnine", MOONLIGHT, RAIN, both(HEAL_CUT), both([HEAL_UP]), 1,
            {**DOUBLE_HURT, 3: {"hp": 30, "ability": CLOUD_NINE}}, aim=aimed(0)),
    weather("rain-moonlight-foe-airlock", MOONLIGHT, RAIN, both(HEAL_CUT), both([HEAL_UP]), 1,
            {**DOUBLE_HURT, 2: {"speed": 501, "ability": AIR_LOCK}}, aim=aimed(0)),

    # Each player position has its own record; a decision reads its target's.
    dhistory("slot0-aim0", aimed(0), CHARGE_DOWN, both(CHARGE_DOWN), history={0: [PROTECT]}),
    dhistory("slot0-aim2", aimed(2), CHARGE_DOWN, both([]), history={0: [PROTECT]}),
    dhistory("slot1-aim2", aimed(2), CHARGE_DOWN, both(CHARGE_DOWN), history={1: [PROTECT]}),
    dhistory("slot1-aim0", aimed(0), CHARGE_DOWN, both([]), history={1: [PROTECT]}),
    dhistory("owner-split", SPLIT, CHARGE_DOWN, {1: CHARGE_DOWN, 3: []}, lastMove={0: PROTECT, 2: POUND}),
    dhistory("switch-clears-slot0", SPLIT, CHARGE_DOWN, {1: [], 3: CHARGE_DOWN},
             history={0: [PROTECT], 1: [PROTECT]}, partyIndex={0: 2}),
    # Only the decision's own target is observed.
    dhistory("untargeted-not-recorded", aimed(0), CHARGE_DOWN, both([]), lastMove={2: PROTECT}),
    history("guard-split-owner", COUNTER, {1: COUNTER_DOWN, 3: COUNTER_DOWN}, {1: [], 3: COUNTER_DOWN},
            aim=SPLIT, lastMove={0: UNAVAILABLE, 2: SURF},
            lookups={"stock": {1: looked(UNAVAILABLE, (MARKER, MARKER)), 3: looked(SURF, (95, 11))},
                     "fixed": {1: looked(UNAVAILABLE, (0, 0)), 3: looked(SURF, (95, 11))}}),
]

# Ordinary trainer with AI flags 0 and no special flag: nothing is scored.
CONTROL = [r for r in SINGLES if r["name"] in (
    "foresight-target-ghost1", "facade-user-poison", "weather-rain-moonlight-cloudnine",
    "history-charge-nothing-known")]


# --- real turns: the player really uses Protect and really switches ----------
def turn(name, stock, fixed, record, stock_record, action, party, **extra):
    """record, stock_record: what each build's AI holds per player position after deciding.
    action: what each player battler does after the decision."""
    return dict(name=name, family="history", candidate=RAZOR_WIND, stock=stock, fixed=fixed, record=record,
                stock_record=stock_record, action=action, party=party, turn=True, mons={}, **extra)


DOWN2 = CHARGE_DOWN
# Retail appends every decision's move, repeats and all, and never clears.
TWICE = [SPLASH, PROTECT]
TURNS_SINGLE = [
    turn("turn1-nothing-seen", DOWN2, [], {0: []}, {0: []}, {0: "splash"}, {0: 0}),
    turn("turn2-splash-seen", DOWN2, [], {0: [SPLASH]}, {0: [SPLASH]}, {0: "protect"}, {0: 0}),
    turn("turn3-protect-seen", DOWN2, DOWN2, {0: TWICE}, {0: TWICE}, {0: "switch"}, {0: 0}),
    turn("turn4-after-switch", DOWN2, [], {0: []}, {0: TWICE}, {0: "splash"}, {0: 1}),
    turn("turn5-new-mon-splash", DOWN2, [], {0: [SPLASH]}, {0: TWICE + [SPLASH]}, {}, {0: 1}),
]
TURNS_DOUBLE = [
    turn("turn1-nothing-seen", both(DOWN2), both([]), {0: [], 1: []}, {0: [], 1: []},
         {0: "protect", 2: "splash"}, {0: 0, 2: 1}, aim=SPLIT),
    turn("turn2-protect-on-slot0", both(DOWN2), {1: DOWN2, 3: []}, {0: [PROTECT], 1: [SPLASH]},
         {0: [PROTECT], 1: [SPLASH]}, {0: "switch", 2: "splash"}, {0: 0, 2: 1}, aim=SPLIT),
    turn("turn3-after-switch", both(DOWN2), both([]), {0: [], 1: [SPLASH]},
         {0: [PROTECT], 1: [SPLASH, SPLASH]}, {}, {0: 2, 2: 1}, aim=SPLIT),
]

# --- the Trainer Tower route ----------------------------------------------------
MENU_YES_NO_INFO, MENU_TOWER_MODE = 16, 64  # multichoice ids the lobby asks, in order
CHALLENGE_SINGLE, CHALLENGE_DOUBLE, CHALLENGE_KNOCKOUT, CHALLENGE_MIXED = 0, 1, 2, 3
ARRIVE = [4, 6]  # the down stairs, where the up stairs of the floor below lead


def tower_floor(number, doubles=False, battles=1):
    """One floor walked: its map, where the player arrives and the battle trigger
    walked onto. Floor N is map 2.N."""
    return dict(map=[2, number], arrive=ARRIVE, trigger=[9, 13] if doubles else [10, 13], battles=battles)


TOWER = TYPE_TRAINER | TYPE_TRAINER_TOWER
SESSIONS = {
    "tower-single": dict(rows=SINGLES, entry="tower", challenge=CHALLENGE_SINGLE, doubles=False, types=TOWER,
                         ai=7, trainer=0, table=0, floors=[tower_floor(1)]),
    "tower-double": dict(rows=DOUBLES, entry="tower", challenge=CHALLENGE_DOUBLE, doubles=True,
                         types=TOWER | TYPE_DOUBLE, ai=7, trainer=0, table=0, floors=[tower_floor(1, True)]),
    "turns-tower-single": dict(rows=TURNS_SINGLE, entry="tower", challenge=CHALLENGE_SINGLE, doubles=False,
                               types=TOWER, ai=7, trainer=0, table=0, turns=True, floors=[tower_floor(1)]),
    "turns-tower-double": dict(rows=TURNS_DOUBLE, entry="tower", challenge=CHALLENGE_DOUBLE, doubles=True,
                               types=TOWER | TYPE_DOUBLE, ai=7, trainer=0, table=0, turns=True,
                               floors=[tower_floor(1, True)]),
    "ordinary-double": dict(rows=DOUBLES, entry="trainer", doubles=True, types=TYPE_TRAINER | TYPE_DOUBLE, ai=7,
                            trainer=484, table=7),
    "flag-battletower": dict(rows=SINGLES, entry="trainer", doubles=False,
                             types=TYPE_TRAINER | TYPE_BATTLE_TOWER, ai=7, trainer=89, table=0,
                             orFlags=TYPE_BATTLE_TOWER),
    "control-noflags": dict(rows=CONTROL, entry="trainer", doubles=False, types=TYPE_TRAINER, ai=0, trainer=89,
                            table=0),
}
