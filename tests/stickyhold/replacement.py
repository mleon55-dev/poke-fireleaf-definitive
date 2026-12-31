"""Verdicts and offline replay for the bench-* cases of run.py: double battles
in which the Sticky Hold holder's side has a third Pokemon in reserve.

bench-<move>-ko-<via>-<side>[-plain]
  holder  the holder is robbed and knocked out, and the reserve replaces it
  trace   a lead faints, the reserve Porygon replaces it and Traces the other
          side's Meowth, and is then robbed and knocked out
  own/foe the holder's side; -plain is the control without Sticky Hold

Everything here reads log text only. The records are listed in
sticky_hold_test.lua. run.py --replay --replacement-only judges an archive, and
plain --replay comes here too. Pre-fix logs are optional for each game, but one
of a game's 16 asks for all of them.

"stock" is retail 1.1, "prefix" the build from before the fix and "fixed" is
Definitive. With Sticky Hold, retail and the pre-fix build skip the faint step,
so the picture and health box must still be up at the replacement point. Where
they clear after that is reported, not required. Only "fixed" may differ from
stock.
"""
import hashlib
import re
from collections import Counter

CASES = [f"bench-{move}-ko-{via}-{side}{control}" for move in ("thief", "covet")
         for via in ("holder", "trace") for side in ("own", "foe") for control in ("", "-plain")]
NOTE = "replacement-doubles-cases.txt"
# (holder, attacker, other, partner) by battler; 0 and 2 are the player's.
SLOTS = {("own", "thief"): (2, 1, 3, 0), ("own", "covet"): (0, 3, 1, 2),
         ("foe", "thief"): (1, 0, 2, 3), ("foe", "covet"): (3, 2, 0, 1)}
MOVES = {"thief": 168, "covet": 343}
PIDGEY, RATTATA, MEOWTH, GRIMER, PORYGON, SNORLAX = 16, 19, 52, 88, 137, 143
NAMES = {GRIMER: "GRIMER", PORYGON: "PORYGON", SNORLAX: "SNORLAX", RATTATA: "RATTATA"}
STENCH, IMMUNITY, TRACE, THICK_FAT, RUN_AWAY, KEEN_EYE, PICKUP, STICKY_HOLD, GUTS = 1, 17, 36, 47, 50, 51, 53, 60, 62
NUGGET, PEARL, STARDUST = 110, 106, 108
FLAG_SYS_POKEMON_GET, TRAINER_TWINS, SECRET_BASE = 0x828, 484, 0x400
DOUBLE, LINK, TRAINER = 1 << 0, 1 << 1, 1 << 3
RETIRED = "000"  # a health box with none of its three sprites shown
SHOWN = "111"


class Case:
    def __init__(self, name):
        parts = name.split("-")
        self.name, self.move_name, self.via, self.side = name, parts[1], parts[3], parts[4]
        self.sticky = not name.endswith("-plain")
        self.own, self.trace = self.side == "own", self.via == "trace"
        self.move = MOVES[self.move_name]
        self.h, self.a, self.o, self.p = SLOTS[self.side, self.move_name]
        self.first = RATTATA if self.trace else GRIMER  # in the holder's slot at the start
        self.reserve = PORYGON if self.trace else SNORLAX
        self.robbed = PORYGON if self.trace else GRIMER
        self.robbed_index = 2 if self.trace else self.h // 2  # in its side's party
        self.thief_side = "foe" if self.own else "own"
        self.prefix = "" if self.own else "Foe "
        self.gained = STICKY_HOLD if self.sticky else (PICKUP if self.trace else STENCH)
        self.partner = SNORLAX if self.trace else RATTATA
        self.species = [0] * 4
        self.species[self.h], self.species[self.p] = self.first, self.partner
        self.species[self.a], self.species[self.o] = PIDGEY, MEOWTH
        self.items = [0] * 4
        self.items[self.h] = 0 if self.trace else NUGGET
        self.items[self.p], self.items[self.o] = STARDUST, PEARL
        self.reserve_item = NUGGET if self.trace else 0
        self.tags = ["before", "replace", "entered", "next", "later"]
        if self.trace:
            self.tags += ["vacated", "copied"]

    def lost(self, kind):
        """Retail and the pre-fix build skip the faint step when Sticky Hold blocks
        the theft."""
        return self.sticky and kind != "fixed"

    def faint_message(self):
        return f"{self.prefix}{NAMES[self.robbed]} fainted!"


def sentences(messages):
    return [m for m in messages if m.rstrip().endswith(("!", "?", "."))]


def _numbers(count, separator=","):
    return separator.join([r"-?\d+"] * count)


_INT, _TAG = r"-?\d+", r"\w+"
_PICTURE = _numbers(5, ":")  # id:battler:species:x:y
# What may follow "kind|" in each record sticky_hold_test.lua writes for these
# cases. An "error" record may hold anything; other kinds are not read.
SHAPES = {kind: re.compile(shape) for kind, shape in {
    "started": _INT, "done": _INT, "flagset": _INT, "tracecall": _INT, "restored": _INT,
    "faintstep": _INT, "picked": _INT,
    "msg": r"[^|]*",
    "end": r"\w+=-?\d+",
    "roll": rf"trace\|{_INT}",
    "copy": rf"trace\|{_numbers(5, '[|]')}",
    "switchin": rf"(replace|switch)\|{_numbers(5, '[|]')}",
    "in": _numbers(4, "[|]"),
    "hit": _numbers(6, "[|]"),
    "secretbase": _numbers(3, "[|]"),
    "guard": _numbers(4, "[|]"),
    "after": _numbers(4, "[|]"),
    "state": rf"{_TAG}(\|{_numbers(4)}){{4}}",
    "field": rf"{_TAG}(\|{_numbers(7)}){{4}}",
    "boxes": rf"{_TAG}(\|[01]{{3}}){{4}}",
    "faints": rf"{_TAG}\|{_INT}\|{_INT}",
    "party": rf"{_TAG}\|(own|foe)(\|{_numbers(5)})+",
    "sprites": rf"{_TAG}\|[01]\|({_PICTURE}( {_PICTURE})*)?\|{_numbers(4)}",
}.items()}
TAGGED = ("state", "sprites", "field", "boxes", "faints", "party")


def label(kind, fields):
    """How a diagnostic names a record: its kind, and its tag or key."""
    if not fields:
        return kind
    if kind == "party":
        return "|".join([kind] + fields[:2])
    if kind == "end":
        return f"end|{fields[0].split('=')[0]}"
    return f"{kind}|{fields[0]}" if kind in TAGGED else kind


def parse(text):
    """The records of a log. A malformed one is listed in "bad" and left out, so
    nothing later reads it; a repeated end value is listed in "again"."""
    log = {"msgs": [], "lines": {}, "end": {}, "at": {}, "seq": [], "bad": [], "again": []}
    for number, line in enumerate(text.splitlines(), 1):
        kind, *fields = line.split("|")
        if kind in SHAPES and not SHAPES[kind].fullmatch("|".join(fields)):
            shown = line if len(line) <= 80 else line[:77] + "..."
            log["bad"].append(f"malformed {label(kind, fields)} record on line {number}: {shown!r}")
            continue
        log["seq"].append((kind, fields))
        if kind == "msg":
            log["msgs"].append(fields[0])
        elif kind == "end":
            key, value = fields[0].split("=")
            if key in log["end"]:
                log["again"].append(key)
            log["end"][key] = int(value)
        elif kind in ("state", "sprites", "field", "boxes", "faints"):
            log["at"].setdefault((kind, fields[0]), []).append(fields[1:])
        elif kind == "party":
            log["at"].setdefault((kind, fields[0], fields[1]), []).append(fields[2:])
        else:
            log["lines"].setdefault(kind, []).append(fields)
    return log


def rows(fields):
    return [tuple(int(v) for v in f.split(",")) for f in fields]


class Log:
    def __init__(self, parsed):
        self.data = parsed

    def one(self, kind, tag):
        return self.data["at"][kind, tag][0]

    def field(self, tag):
        """(party index, species, personality, hp, item, ability, absent) by battler."""
        return rows(self.one("field", tag))

    def state(self, tag):
        return rows(self.one("state", tag))

    def boxes(self, tag):
        return list(self.one("boxes", tag))

    def faints(self, tag):
        """(holder's side, other side) is left to the caller: this is (player, foe)."""
        return tuple(int(v) for v in self.one("faints", tag))

    def party(self, tag, side):
        """(species, personality, item, hp, friendship) by party slot."""
        return rows(self.data["at"]["party", tag, side][0])

    def pictures(self, tag):
        """(id, battler, species) of each battle picture shown, and the owned ids."""
        fields = self.one("sprites", tag)
        drawn = [tuple(int(v) for v in s.split(":"))[:3] for s in fields[1].split()]
        return drawn, [int(v) for v in fields[2].split(",")]

    def lines(self, kind):
        return self.data["lines"].get(kind, [])


def missing_records(case, parsed):
    missing = []
    for tag in case.tags:
        missing += [f"{record}|{tag}" for record in ("state", "sprites", "field", "boxes", "faints")
                    if (record, tag) not in parsed["at"]]
        missing += [f"party|{tag}|{side}" for side in ("own", "foe") if ("party", tag, side) not in parsed["at"]]
    missing += [f"state|{tag}" for tag in ("hit", "after") if ("state", tag) not in parsed["at"]]
    missing += ["sprites|trainer"] if ("sprites", "trainer") not in parsed["at"] else []
    missing += [f"party|end|{side}" for side in ("own", "foe") if ("party", "end", side) not in parsed["at"]]
    records = ["started", "hit", "after", "done", "flagset", "switchin", "in"]
    records += ["picked", "secretbase", "restored"] if case.own else []
    records += ["copy", "tracecall", "roll"] if case.trace else []
    missing += [record for record in records if record not in parsed["lines"]]
    keys = [f"party{slot}_{field}" for slot in range(3 if case.own else 2)
            for field in ("item", "exp", "friendship", "hp")] + ["outcome", "playerFaints", "foeFaints"]
    missing += [f"end|{key}" for key in keys if key not in parsed["end"]]
    return missing


def unusable(case, parsed):
    """Why a log cannot be judged, or stand as a control; empty when it can.
    Records are never chosen between: each one read once must be there once."""
    if "error" in parsed["lines"]:
        return [f"the script stopped: {'|'.join(parsed['lines']['error'][0])}"]
    if parsed["bad"]:
        return list(parsed["bad"])
    missing = missing_records(case, parsed)
    if missing:
        return [f"missing records: {', '.join(missing)}"]
    wanted = [(record, tag) for tag in case.tags for record in ("state", "sprites", "field", "boxes", "faints")]
    wanted += [("state", "hit"), ("state", "after"), ("sprites", "trainer")]
    wanted += [("party", tag, side) for tag in case.tags + ["end"] for side in ("own", "foe")]
    problems = [f"{len(parsed['at'][key])} {'|'.join(key)} records, wanted 1"
                for key in wanted if len(parsed["at"][key]) != 1]
    problems += [f"2 or more end|{key} records, wanted 1" for key in sorted(set(parsed["again"]))]
    done = ["|".join(["done"] + fields) for fields in parsed["lines"]["done"]]
    if done != ["done|1"]:
        problems.append(f"completion records {done}, wanted one done|1")
    for key in wanted:
        if key[0] == "party":
            size = 3 if key[2] == case.side else 2
            if len(parsed["at"][key][0]) != size:
                problems.append(f"malformed {'|'.join(key)} record: {len(parsed['at'][key][0])} Pokemon, "
                                f"wanted {size}")
    return problems


def order_events(case, parsed):
    """The lead's faint, its replacement, each Trace copy and the theft hit."""
    lead = f"{case.prefix}RATTATA fainted!"
    events = []
    for kind, fields in parsed["seq"]:
        if kind == "msg" and fields[0].strip() == lead:
            events.append("leadfaint")
        elif kind in ("switchin", "copy", "hit"):
            events.append(kind)
    return events


def in_slot(log, tag, battler):
    """(species, is it the sprite the game holds for the slot) of each picture
    in a battler's slot. Sprite ids change when the battle screen is rebuilt."""
    drawn, owned = log.pictures(tag)
    return [(s, i == owned[battler]) for i, b, s in drawn if b == battler]


def stale_pictures(case, log, tag):
    """Pictures in the holder's slot that are the fainted Pokemon's."""
    return [p for p in in_slot(log, tag, case.h) if p[0] == case.robbed]


def judge(kind, name, parsed):
    """(problems, one line of what was seen). kind is "stock", "prefix" or "fixed"."""
    case = Case(name)
    broken = unusable(case, parsed)
    if broken:
        return broken, ""
    try:
        return checks(case, kind, Log(parsed))
    except (IndexError, KeyError, ValueError) as error:
        return [f"contradictory records: {error!r}"], ""


def checks(case, kind, log):
    problems = []

    def require(what, got, wanted):
        if got != wanted:
            problems.append(f"{what} {got}, wanted {wanted}")

    h, a, o, p = case.h, case.a, case.o, case.p
    own, trace, sticky = case.own, case.trace, case.sticky
    lost = case.lost(kind)
    parsed = log.data
    msgs = [m.strip() for m in parsed["msgs"]]
    holding = case.side

    def said(text):
        return msgs.count(text)

    def having(text):
        return sum(text in m for m in msgs)

    def side_faints(tag):
        player, foe = log.faints(tag)
        return (player, foe) if own else (foe, player)

    # One record each of what happens once.
    for record in ("hit", "after", "switchin", "in") + (("picked",) if own else ()) \
            + (("copy", "tracecall", "roll") if trace else ()):
        require(f"number of {record} records", len(log.lines(record)), 1)
    if not trace:
        require("number of copy records", len(log.lines("copy")), 0)
    if not own:
        require("party menu picks", len(log.lines("picked")), 0)
    # The fixture's flag and opponent.
    require("game flags set", log.lines("flagset"), [[str(FLAG_SYS_POKEMON_GET)]])
    base = [[int(v) for v in row] for row in log.lines("secretbase")]
    require("secret base changes (opponent, now)", [row[:2] for row in base],
            [[TRAINER_TWINS, SECRET_BASE]] if own else [])
    require("battle flags at the secret base change (double, link, trainer)",
            [tuple(bool(row[2] & bit) for bit in (DOUBLE, LINK, TRAINER)) for row in base],
            [(True, False, True)] if own else [])
    require("opponent restored", log.lines("restored"), [[str(TRAINER_TWINS)]] if own else [])

    # Who was there at the start, read from battle memory and the parties.
    start, party = log.field("before"), {s: log.party("before", s) for s in ("own", "foe")}
    reserve = party[holding][2]
    require("party sizes (holder's side, other)", (len(party[holding]), len(party[case.thief_side])), (3, 2))
    require("reserve (species, item)", (reserve[0], reserve[2]), (case.reserve, case.reserve_item))
    require("reserve standing", reserve[3] > 0, True)
    require("species by battler before", [row[1] for row in start], case.species)
    require("items by battler before", [row[4] for row in start], case.items)
    for b in range(4):
        side = "own" if b in (0, 2) else "foe"
        index, _, pid, hp, _, _, absent = start[b]
        require(f"battler {b} party slot before", index, b // 2)
        require(f"battler {b} personality before", pid, party[side][b // 2][1])
        require(f"battler {b} standing before", (hp > 0, hp == party[side][b // 2][3], absent), (True, True, 0))
    if own:
        require("knockout HP before", (start[h][3], reserve[3] == 1), (1, trace))
    lead_abilities = (RUN_AWAY, GUTS)
    holder_ability = start[h][5]
    if trace:
        require("lead Ability", holder_ability in lead_abilities, True)
        require("partner Ability", start[p][5] in (IMMUNITY, THICK_FAT), True)
    else:
        require("holder Ability before", holder_ability, case.gained)
        require("partner Ability", start[p][5] in lead_abilities, True)
    require("attacker Ability", start[a][5], KEEN_EYE)
    require("donor Ability", start[o][5], STICKY_HOLD if trace and sticky else PICKUP)
    drawn, owned = log.pictures("before")
    require("pictures before", sorted((b, s) for _, b, s in drawn), sorted(enumerate(case.species)))
    require("pictures before are the battlers' own", [i == owned[b] for i, b, _ in drawn], [True] * 4)
    require("health boxes before", log.boxes("before"), [SHOWN] * 4)

    # The replacement: who left, who arrived, and by which way.
    arrived = log.field("entered")[h]
    switch = log.lines("switchin")[0]
    how, slot, out, standing, into, ability = [switch[0]] + [int(v) for v in switch[1:]]
    require("replacement record (how, battler, out, out HP, in)", (how, slot, out, standing, into),
            ("replace", h, case.first, 0, case.reserve))
    require("replacement Ability on arrival", ability in ((TRACE,) if trace else (IMMUNITY, THICK_FAT)), True)
    require("replacement identity (battler, party slot, species, personality)",
            tuple(int(v) for v in log.lines("in")[0]), (h, 2, case.reserve, reserve[1]))
    if own:
        require("party menu slot picked", log.lines("picked"), [["2"]])
    require("replacement in battle (party slot, species, personality, hp, item, absent)",
            (arrived[0], arrived[1], arrived[2], arrived[3], arrived[4], arrived[6]),
            (2, case.reserve, reserve[1], reserve[3], case.reserve_item, 0))
    require("health box of the replacement", log.boxes("entered")[h], SHOWN)

    def replacement_picture(tag):
        return [p for p in in_slot(log, tag, h) if p == (case.reserve, True)]

    require("replacement pictures at entered", len(replacement_picture("entered")), 1)

    # The survivors: nothing about them but the thief's new item may change.
    def intact(tag, fainted_holder):
        now = log.field(tag)
        require(f"partner at {tag}", now[p], start[p])
        require(f"partner picture at {tag}", in_slot(log, tag, p), [(case.species[p], True)])
        require(f"partner health box at {tag}", log.boxes(tag)[p], SHOWN)
        for b in (a, o):
            wanted_item = start[b][4]
            if b == a and fainted_holder and not sticky:
                wanted_item = NUGGET
            wanted_ability = start[b][5]
            require(f"battler {b} at {tag} (slot, species, personality, hp, item, ability, absent)", now[b],
                    start[b][:4] + (wanted_item, wanted_ability, 0))
            require(f"battler {b} picture at {tag}", in_slot(log, tag, b), [(case.species[b], True)])
            require(f"battler {b} health box at {tag}", log.boxes(tag)[b], SHOWN)

    intact("entered", not trace)

    if trace:
        # The lead faints in the ordinary way in every build.
        vacated = log.field("vacated")[h]
        require("lead at the vacated point (species, hp)", (vacated[1], vacated[3]), (RATTATA, 0))
        require("lead faint messages", said(f"{case.prefix}RATTATA fainted!"), 1)
        require("faint counts at the vacated point (holder's side, other)", side_faints("vacated"), (1, 0))
        require("lead picture at the vacated point", in_slot(log, "vacated", h), [])
        require("lead health box at the vacated point", log.boxes("vacated")[h], RETIRED)
        intact("vacated", False)

        require("event order", " > ".join(order_events(case, parsed)), "leadfaint > switchin > copy > hit")
        copy = log.lines("copy")[0]
        require("copy record (route, holder, donor, holder Ability, donor Ability, holder item)",
                [copy[0]] + [int(v) for v in copy[1:]], ["trace", h, o, TRACE, case.gained, NUGGET])
        require("Trace ran from the Ability handler", log.lines("tracecall"), [["1"]])
        require("donor pick fixed", log.lines("roll"), [["trace", str(int(o >= 2))]])
        verb = f"{case.prefix}PORYGON TRACED {'Foe ' if own else ''}MEOWTH's " \
               f"{'STICKY HOLD' if sticky else 'PICKUP'}!"
        require(f"copy messages '{verb}'", said(verb), 1)
        require("copy messages of any kind", having(" TRACED ") + having(" copied "), 1)
        copied = log.field("copied")
        require("Porygon after the copy (slot, species, personality, hp, item, ability, absent)", copied[h],
                (2, PORYGON, reserve[1], reserve[3], NUGGET, case.gained, 0))
        require("donor after the copy (slot, species, personality, item, ability)",
                (copied[o][0], copied[o][1], copied[o][2], copied[o][4], copied[o][5]),
                (o // 2, MEOWTH, party[case.thief_side][o // 2][1], PEARL, case.gained))
        require("donor standing at the copy", copied[o][3] > 0, True)
        intact("copied", False)

    # The theft.
    hit = [int(v) for v in log.lines("hit")[0]]
    require("hit (attacker, target, move, slot)", tuple(hit[:4]), (a, h, case.move, 1))
    require("battle flags at the hit (double, link, trainer)",
            tuple(bool(hit[5] & bit) for bit in (DOUBLE, LINK, TRAINER)), (True, False, True))
    at_hit, after = log.state("hit"), log.state("after")
    require("target at the hit (hp up, item, ability, species)",
            (at_hit[h][0] > 0,) + at_hit[h][1:], (True, NUGGET, case.gained, case.robbed))
    require("donor at the hit (species, ability)", (at_hit[o][3], at_hit[o][2]),
            (MEOWTH, case.gained if trace else PICKUP))
    wanted_hp = [at_hit[b][0] if b != h else 0 for b in range(4)]
    require("HP after the move", [row[0] for row in after], wanted_hp)
    require("HP after the move, after record", [int(v) for v in log.lines("after")[0]], wanted_hp)
    require("items (thief, holder) after the move", (after[a][1], after[h][1]),
            (0, NUGGET) if sticky else (NUGGET, 0))
    require("holder Ability after the move", after[h][2], case.gained)
    require("Sticky Hold messages", having("STICKY HOLD made"), int(sticky))
    theft = f"{'Foe ' if own else ''}PIDGEY stole {case.prefix}{NAMES[case.robbed]}'s NUGGET!"
    require(f"theft messages '{theft}'", said(theft), int(not sticky))
    require("theft messages of any kind", having("stole"), int(not sticky))
    require("holder faint messages", said(case.faint_message()), int(not lost))
    if not lost:
        order = [(k, f) for k, f in parsed["seq"]
                 if (k == "msg" and f[0].strip() == case.faint_message()) or (k == "field" and f[0] == "replace")]
        require("faint message before the replacement point", [k for k, _ in order], ["msg", "field"])

    # The replacement point, then every later look at the field.
    counted = (2 if trace else 1) - lost
    held = NUGGET if sticky else 0

    def holder_kept(tag):
        record = log.party(tag, holding)
        require(f"robbed Pokemon in the party at {tag} (species, personality, item, hp)",
                record[case.robbed_index][:4],
                (case.robbed, reserve[1] if trace else party[holding][h // 2][1], held, 0))
        thieves = log.party(tag, case.thief_side)
        require(f"thief's party item at {tag}", thieves[a // 2][2], 0 if sticky else NUGGET)

    point = log.field("replace")
    require("fainted holder in battle memory at the replacement point (species, hp, item, ability)",
            (point[h][1], point[h][3], point[h][4], point[h][5]), (case.robbed, 0, 0, 0))
    require("faint counts at the replacement point (holder's side, other)", side_faints("replace"), (counted, 0))
    require("holder picture at the replacement point", [s for s, _ in in_slot(log, "replace", h)],
            [case.robbed] if lost else [])
    require("holder health box at the replacement point", log.boxes("replace")[h], SHOWN if lost else RETIRED)
    intact("replace", True)
    holder_kept("replace")
    if not trace:
        require("replacement came after the replacement point",
                [f[0] for k, f in parsed["seq"] if k == "field" and f[0] in ("replace", "entered")],
                ["replace", "entered"])

    for tag in ("next", "later"):
        now = log.field(tag)
        require(f"faint counts at {tag} (holder's side, other)", side_faints(tag), (counted, 0))
        intact(tag, True)
        holder_kept(tag)
        theirs = in_slot(log, tag, h)
        if trace:  # nobody left to send
            require(f"vacated slot at {tag} (species, hp, absent)", (now[h][1], now[h][3], now[h][6]),
                    (PORYGON, 0, 1))
            if not lost:
                require(f"holder picture at {tag}", theirs, [])
                require(f"holder health box at {tag}", log.boxes(tag)[h], RETIRED)
        else:
            require(f"replacement at {tag}", now[h], arrived)
            require(f"replacement picture at {tag}", len(replacement_picture(tag)), 1)
            require(f"replacement health box at {tag}", log.boxes(tag)[h], SHOWN)
            if not lost:
                require(f"other pictures in the holder's slot at {tag}", len(theirs), 1)
        require(f"HP by battler at {tag}", [row[0] for row in log.state(tag)],
                [now[b][3] for b in range(4)])
    if not trace and not lost:
        require("other pictures in the holder's slot at entered", len(in_slot(log, "entered", h)), 1)
    require("old holder picture on the trainer's screen",
            stale_pictures(case, log, "trainer") if not lost else [], [])

    # The end of the battle, from the game's own reads and from the party data.
    end = parsed["end"]
    require("battle outcome", end["outcome"], 1)
    total = ((2 if trace else 1) if own else 3) - lost
    wanted = (total, 2) if own else (0, total)
    require("faint counts (player, foe)", (end["playerFaints"], end["foeFaints"]), wanted)
    mine = log.party("end", "own")
    for slot, record in enumerate(mine):
        require(f"party data against the game's read, slot {slot} (item, hp, friendship)",
                (record[2], record[3], record[4]),
                (end[f"party{slot}_item"], end[f"party{slot}_hp"], end[f"party{slot}_friendship"]))
    holder_kept("end")
    if own:
        fainted = {case.robbed_index} | ({h // 2} if trace else set())
        require("saved friendship by party slot", [end[f"party{s}_friendship"] for s in range(3)],
                [70 if s not in fainted or (lost and s == case.robbed_index) else 69 for s in range(3)])
        require("saved HP of the fainted", [end[f"party{s}_hp"] for s in sorted(fainted)], [0] * len(fainted))
        require("saved HP of the partner", end[f"party{p // 2}_hp"], start[p][3])
    else:
        require("saved friendship by party slot", [end[f"party{s}_friendship"] for s in range(2)], [70, 70])

    # The Definitive script's link check.
    if kind == "fixed" and sticky:
        guard = [[int(v) for v in row] for row in log.lines("guard")]
        require("link checks", len(guard), 1)
        require("BATTLE_TYPE_LINK at the link check", [bool(row[0] & LINK) for row in guard], [False])
        require("faint step reached", len(log.lines("faintstep")), 1)
    else:
        require("link check records", len(log.lines("guard")) + len(log.lines("faintstep")), 0)

    old = []
    for tag in ("replace", "next", "later", "trainer"):
        boxes = f"/box={log.boxes(tag)[h]}" if ("boxes", tag) in parsed["at"] else ""
        old.append(f"{tag}:{int(bool(stale_pictures(case, log, tag)))}{boxes}")
    detail = (f"holder={h} hit={a}>{h} " + (f"donor={o} " if trace else "")
              + f"in={case.reserve} items=({after[a][1]}, {after[h][1]}) "
              + f"faints=({end['playerFaints']}, {end['foeFaints']}) old-picture {' '.join(old)}")
    return problems, detail


def compare(kind, name, parsed, stock):
    """A pre-fix or Definitive log against the matching retail one. Only
    Definitive may differ: the faint message, its counter and the friendship."""
    case = Case(name)
    broken = unusable(case, stock)
    if broken:
        return [f"stock control: {problem}" for problem in broken]
    problems = []
    lost = case.lost("stock") and not case.lost(kind)

    def require(what, got, wanted):
        if got != wanted:
            problems.append(f"{what} {got}, wanted {wanted} from stock")

    for record in ("hit", "after", "switchin", "in", "copy", "roll", "picked", "secretbase"):
        require(record, parsed["lines"].get(record), stock["lines"].get(record))
    mine, theirs = Log(parsed), Log(stock)
    for tag in case.tags:
        require(f"battlers at {tag}", mine.field(tag), theirs.field(tag))
    earlier = ("before", "vacated", "entered", "copied") if case.trace else ("before",)
    for tag in case.tags + ["end"]:
        for side in ("own", "foe"):
            wanted = theirs.party(tag, side)
            if lost and side == case.side and tag not in earlier:
                wanted = [row if i != case.robbed_index or not case.own else row[:4] + (row[4] - 1,)
                          for i, row in enumerate(wanted)]
            require(f"{side} party at {tag}", mine.party(tag, side), wanted)
    end = dict(stock["end"])
    if lost:
        end["playerFaints" if case.own else "foeFaints"] += 1
        if case.own:
            end[f"party{case.robbed_index}_friendship"] -= 1
    require("end values", parsed["end"], end)
    ours, retail = Counter(sentences(parsed["msgs"])), Counter(sentences(stock["msgs"]))
    extra = [m.strip() for m in (ours - retail).elements()]
    require("messages only Definitive printed", extra, [case.faint_message()] if lost else [])
    require("messages only retail printed", list((retail - ours).elements()), [])
    return problems


def assess(kind, name, parsed, stock=None):
    """judge(), then compare() with a retail log if there is one and this log can
    be judged. run.py's live cases and the replay both go through here."""
    problems, detail = judge(kind, name, parsed)
    if stock is not None and not unusable(Case(name), parsed):
        problems = problems + compare(kind, name, parsed, stock)
    return problems, detail


def verdict(kind, name, text, stock=None):
    return assess(kind, name, parse(text), None if stock is None else parse(stock))[0]


# Edited logs. Each edit must find what it changes, or it raises AssertionError.
def drop(prefix):
    def edit(text):
        lines = text.splitlines()
        kept = [line for line in lines if not line.startswith(prefix)]
        assert len(kept) < len(lines), f"no record begins with {prefix}"
        return "\n".join(kept)
    return edit


def only(lines, prefix):
    found = [i for i, line in enumerate(lines) if line.startswith(prefix)]
    assert len(found) == 1, f"{len(found)} records begin with {prefix}"
    return found[0]


def value(prefix, column, part, new):
    """Sets the part-th comma-separated value of a field; new may take the old."""
    def edit(text):
        lines = text.splitlines()
        at = only(lines, prefix)
        fields = lines[at].split("|")
        parts = fields[column].split(",")
        wanted = str(new(int(parts[part])) if callable(new) else new)
        assert parts[part] != wanted, f"{prefix} already holds {wanted}"
        parts[part] = wanted
        fields[column] = ",".join(parts)
        lines[at] = "|".join(fields)
        return "\n".join(lines)
    return edit


def move(record, anchor, after=False):
    def edit(text):
        lines = text.splitlines()
        moved = lines.pop(only(lines, record))
        lines.insert(only(lines, anchor) + after, moved)
        return "\n".join(lines)
    return edit


def twice(record):
    def edit(text):
        lines = text.splitlines()
        at = only(lines, record)
        lines.insert(at, lines[at])
        return "\n".join(lines)
    return edit


def repeat_message(part):
    def edit(text):
        lines = text.splitlines()
        at = next((i for i, line in enumerate(lines) if line.startswith("msg|") and part in line), None)
        assert at is not None, f"no message holds {part}"
        lines.insert(at, lines[at])
        return "\n".join(lines)
    return edit


def rename(prefix, old, new):
    def edit(text):
        lines = text.splitlines()
        at = only(lines, prefix)
        assert old in lines[at], f"{old} is not in {lines[at]}"
        lines[at] = lines[at].replace(old, new)
        return "\n".join(lines)
    return edit


def draw(tag, battler, source="before", species=None):
    """Adds to a sprites record the picture a battler had at an earlier point."""
    def edit(text):
        lines = text.splitlines()
        had = lines[only(lines, f"sprites|{source}|")].split("|")[3].split()
        had = [p for p in had if p.split(":")[1] == str(battler)
               and (species is None or p.split(":")[2] == str(species))]
        assert had, f"sprites|{source} draws no battler {battler}"
        at = only(lines, f"sprites|{tag}|")
        fields = lines[at].split("|")
        assert had[0] not in fields[3].split(), f"sprites|{tag} already draws it"
        fields[3] = f"{fields[3]} {had[0]}".strip()
        lines[at] = "|".join(fields)
        return "\n".join(lines)
    return edit


def undraw(tag, battler):
    def edit(text):
        lines = text.splitlines()
        at = only(lines, f"sprites|{tag}|")
        fields = lines[at].split("|")
        kept = [p for p in fields[3].split() if p.split(":")[1] != str(battler)]
        assert len(kept) < len(fields[3].split()), f"sprites|{tag} draws no battler {battler}"
        fields[3] = " ".join(kept)
        lines[at] = "|".join(fields)
        return "\n".join(lines)
    return edit


def mutations(case):
    """(what, edit, the reason it must be rejected for) for one fixed log."""
    h, a, o, p = case.h, case.a, case.o, case.p
    name = NAMES[case.robbed]
    one_less = lambda v: v - 1
    found = [
        # A missing or wrong replacement.
        ("missing replacement record", drop("switchin|"), "missing records: switchin"),
        ("missing replacement identity", drop("in|"), "missing records: in"),
        ("missing replacement state", drop("field|entered|"), "missing records: field|entered"),
        ("wrong replacement species", value("switchin|", 5, 0, MEOWTH), "replacement record"),
        ("wrong replacement party slot", value("in|", 2, 0, 1), "replacement identity"),
        ("wrong replacement personality", value("in|", 4, 0, one_less), "replacement identity"),
        ("wrong vacated slot", value("switchin|", 2, 0, p), "replacement record"),
        ("replacement lost its picture", undraw("entered", h), "replacement pictures at entered"),
        # The theft.
        ("wrong theft target", value("hit|", 2, 0, p), "hit (attacker, target"),
        ("wrong thief", value("hit|", 1, 0, o), "hit (attacker, target"),
        ("holder lost its item", value(f"party|next|{case.side}|", 3 + case.robbed_index, 2,
                                       0 if case.sticky else NUGGET),
         "robbed Pokemon in the party at next"),
        ("missing theft state", drop("state|hit|"), "missing records: state|hit"),
        # Faint handling.
        ("missing faint message", drop(f"msg|{case.faint_message()}"), "holder faint messages 0"),
        ("counter not updated", value("faints|replace|", 2 if case.own else 3, 0, one_less),
         "faint counts at the replacement point"),
        ("short counter at the end",
         value(f"end|{'playerFaints' if case.own else 'foeFaints'}=", 1, 0,
               f"{'playerFaints' if case.own else 'foeFaints'}={(2 if case.trace else 1) - 1 if case.own else 2}"),
         "faint counts (player, foe)"),
        # Stale holder graphics.
        ("stale picture at the replacement", draw("replace", h, "copied" if case.trace else "before"),
         "holder picture at the replacement point"),
        ("stale health box at the replacement", value("boxes|replace|", 2 + h, 0, SHOWN),
         "holder health box at the replacement point"),
        ("stale picture at the next turn", draw("next", h, "copied" if case.trace else "before"),
         "holder picture at next" if case.trace else "other pictures in the holder's slot at next"),
        ("stale picture on the trainer's screen", draw("trainer", h, "copied" if case.trace else "before"),
         "old holder picture on the trainer's screen"),
        # The next turn.
        ("wrong partner HP at the next turn", value("field|next|", 2 + p, 3, one_less), "partner at next"),
        ("wrong holder-slot HP at the next turn", value("field|next|", 2 + h, 3, lambda v: v + 1),
         "vacated slot at next" if case.trace else "replacement at next"),
        ("wrong thief HP at the next turn", value("field|next|", 2 + a, 3, one_less), f"battler {a} at next"),
        ("disagreeing HP at the next turn", value("state|next|", 2 + p, 0, one_less), "HP by battler at next"),
        ("wrong HP on the turn after", value("field|later|", 2 + p, 3, one_less), "partner at later"),
        ("partner's picture gone", undraw("next", p), "partner picture at next"),
        ("missing next-turn record", drop("field|next|"), "missing records: field|next"),
    ]
    if case.sticky:
        found.append(("missing link check", drop("guard|"), "link checks 0"))
        found.append(("missing faint step", drop("faintstep|"), "faint step reached 0"))
    if case.own:
        found.append(("another party member picked", value("picked|", 1, 0, 1), "party menu slot picked"))
        found.append(("missing party pick", drop("picked|"), "missing records: picked"))
    else:
        found.append(("replacement as the old Pokemon", value("switchin|", 3, 0, SNORLAX if case.trace else PIDGEY),
                      "replacement record"))
    if case.trace:
        copied = f"msg|{case.prefix}PORYGON TRACED"
        found += [
            ("late Trace", move("copy|trace|", "hit|", after=True), "event order"),
            ("Trace before the replacement", move("copy|trace|", "switchin|"), "event order"),
            ("duplicate Trace record", twice("copy|trace|"), "number of copy records 2"),
            ("duplicate Trace message", repeat_message(" TRACED "), "copy messages"),
            ("missing Trace record", drop("copy|"), "missing records: copy"),
            ("missing Trace message", drop(copied), "copy messages"),
            ("wrong donor slot", value("copy|", 3, 0, a), "copy record"),
            ("wrong donor named", rename(copied, "MEOWTH's", "PIDGEY's"), "copy messages"),
            ("wrong donor identity", value("field|copied|", 2 + o, 2, one_less), "donor after the copy"),
            ("donor already down", value("field|copied|", 2 + o, 3, 0), "donor standing at the copy"),
            ("Trace gained nothing", value("field|copied|", 2 + h, 5, TRACE), "Porygon after the copy"),
            ("copy outside the handler", value("tracecall|", 1, 0, 0), "Trace ran from the Ability handler"),
            ("unfixed donor pick", drop("roll|"), "missing records: roll"),
            ("missing lead faint", drop(f"msg|{case.prefix}RATTATA fainted!"), "lead faint messages 0"),
        ]
    return found


def beside(prefix, change, first=False):
    """Keeps the one record beginning with prefix and adds the copy of it that
    change makes, after it or (first) before it. No change: an identical copy."""
    def edit(text):
        lines = text.splitlines()
        at = only(lines, prefix)
        other = lines[at] if change is None else change(text).splitlines()[at]
        assert change is None or other != lines[at], f"{prefix} was not changed"
        lines.insert(at if first else at + 1, other)
        return "\n".join(lines)
    return edit


def reshape(prefix, change):
    """Rewrites the fields of the one record beginning with prefix."""
    def edit(text):
        lines = text.splitlines()
        at = only(lines, prefix)
        lines[at] = "|".join(change(lines[at].split("|")))
        return "\n".join(lines)
    return edit


def append(record):
    return lambda text: f"{text.rstrip(chr(10))}\n{record}"


def record_controls(case):
    """(what, which log is edited, edit, the reason it must be rejected for):
    records that are repeated, incomplete or malformed. "stock" edits the retail
    control of an unedited Definitive log."""
    h, p, side = case.h, case.p, case.side
    stale = draw("trainer", h, "copied" if case.trace else "before")
    unfinished = value("done|", 1, 0, 0)
    trainers = "2 sprites|trainer records"
    bad_field = "malformed field|entered record"
    malformed_field = [
        ("bad value", value("field|entered|", 2, 1, "x")),
        ("missing field", reshape("field|entered|", lambda f: f[:-1])),
        ("short row", reshape("field|entered|", lambda f: f[:2] + [f[2].rsplit(",", 1)[0]] + f[3:])),
    ]
    found = [
        ("missing trainer record", drop("sprites|trainer|"), "missing records: sprites|trainer"),
        ("identical trainer duplicate", beside("sprites|trainer|", None), trainers),
        ("clean then stale trainer", beside("sprites|trainer|", stale), trainers),
        ("stale then clean trainer", beside("sprites|trainer|", stale, first=True), trainers),
        ("done|0", unfinished, "completion records ['done|0']"),
        ("missing completion", drop("done|"), "missing records: done"),
        ("identical completion duplicate", beside("done|", None), "completion records ['done|1', 'done|1']"),
        ("done|1 then done|0", beside("done|", unfinished), "completion records ['done|1', 'done|0']"),
        ("done|0 then done|1", beside("done|", unfinished, first=True), "completion records ['done|0', 'done|1']"),
        ("logged error", append("error|edited in"), "the script stopped: edited in"),
        ("conflicting end value", beside("end|outcome=", value("end|outcome=", 1, 0, "outcome=2"), first=True),
         "end|outcome records"),
        ("conflicting next-turn sprites", beside("sprites|next|", undraw("next", p)), "2 sprites|next records"),
        ("conflicting next-turn party", beside(f"party|next|{side}|", value(f"party|next|{side}|", 3, 3, 1)),
         f"2 party|next|{side} records"),
        ("conflicting next-turn counters", beside("faints|next|", value("faints|next|", 2, 0, 9)),
         "2 faints|next records"),
        ("party member missing", reshape(f"party|next|{side}|", lambda f: f[:-1]),
         f"malformed party|next|{side} record"),
        ("sprites with a bad value", value("sprites|trainer|", 2, 0, "x"), "malformed sprites|trainer record"),
        ("short hit record", reshape("hit|", lambda f: f[:-1]), "malformed hit record"),
        ("end value not a number", reshape("end|outcome=", lambda f: ["end", "outcome=won"]),
         "malformed end|outcome record"),
    ]
    found = [(what, "fixed", edit, reason) for what, edit, reason in found]
    found += [(f"field|entered, {what}", "fixed", edit, bad_field) for what, edit in malformed_field]
    found += [(f"retail field|entered, {what}", "stock", edit, f"stock control: {bad_field}")
              for what, edit in malformed_field]
    found += [
        # Retail may already draw the old holder there, so this copy flips its flag instead.
        ("retail conflicting trainer", "stock",
         beside("sprites|trainer|", value("sprites|trainer|", 2, 0, lambda v: 1 - v)), f"stock control: {trainers}"),
        ("retail done|0", "stock", unfinished, "stock control: completion records"),
    ]
    return found


def replay(work):
    """Judge the bench-* logs from retail 1.1 and Definitive, and each game's
    pre-fix logs if it has any. Reads only."""
    runs = work / "runs"
    games = ("firered", "leafgreen")
    paths = {(label, game, name): runs / f"{label}-{game}{suffix}-{name}" / "run.log"
             for label, suffix in (("stock", "_rev1"), ("fixed", "")) for game in games for name in CASES}
    # A game is in the pre-fix check once any of its own cases has a pre-fix log.
    prefix = {("prefix", game, name): runs / f"prefix-{game}-{name}" / "run.log"
              for game in games for name in CASES}
    prefixed = [game for game in games if any(prefix["prefix", game, name].is_file() for name in CASES)]
    prefix = {key: path for key, path in prefix.items() if key[1] in prefixed}

    def digest(of):
        total = hashlib.sha256()
        for path in sorted(of.values()):
            if path.is_file():
                total.update(path.parent.name.encode() + path.read_bytes())
        return total.hexdigest()

    before, before_prefix, failures = digest(paths), digest(prefix), []
    logs = {key: path.read_text(errors="replace")
            for key, path in {**paths, **prefix}.items() if path.is_file()}
    for key, path in {**paths, **prefix}.items():
        if key not in logs:
            print(f"missing log: {path}")
            failures.append(f"missing log: {path}")
    sticky = [name for name in CASES if Case(name).sticky]
    passed = 0
    prefix_passed = {}
    negatives = 0
    total = {"edited logs": [0, 0], "record controls": [0, 0]}  # rejected, made
    for game in games:
        builds = [("stock", "stock 1.1"), ("fixed", "fixed")]
        builds += [("prefix", "pre-fix")] if game in prefixed else []
        for label, what in builds:
            good = 0
            for name in CASES:
                control = logs.get(("stock", game, name)) if label != "stock" else None
                if (label, game, name) not in logs:
                    continue  # already reported missing
                if label != "stock" and control is None:
                    print(f"{game:<10} skipped comparison of {what} {name} with stock 1.1")
                    continue
                problems = verdict(label, name, logs[label, game, name], control)
                good += not problems
                if problems:
                    failures.append(f"{label}-{game} {name}: {'; '.join(problems)}")
            if label == "prefix":
                prefix_passed[game] = good
            else:
                passed += good
            print(f"{game:<10} {what:<10} {good}/{len(CASES)} replacement cases passed")
        for name in sticky:
            if ("stock", game, name) not in logs:
                continue
            problems = verdict("fixed", name, logs["stock", game, name])
            if any(p.startswith("holder faint messages 0") for p in problems):
                negatives += 1
            else:
                failures.append(f"{game} {name}: retail judged as fixed did not lack the faint: {problems}")
        usable = {}  # name: (Definitive log, retail log) that pass unedited
        for name in CASES:
            original, control = logs.get(("fixed", game, name)), logs.get(("stock", game, name))
            if original is None or control is None:
                print(f"{game:<10} skipped the edits of {name}: log missing")
            elif verdict("fixed", name, original, control):
                print(f"{game:<10} skipped the edits of {name}: the unedited logs do not pass")
            else:
                usable[name] = original, control
        for group, total_row in total.items():
            tally, here = {}, [0, 0]
            for name in CASES:
                found = (record_controls(Case(name)) if group == "record controls" else
                         [(what, "fixed", edit, reason) for what, edit, reason in mutations(Case(name))])
                here[1] += len(found)
                if name not in usable:
                    continue
                for what, which, edit, reason in found:
                    row = tally.setdefault(what, [0, 0, reason])
                    row[1] += 1
                    original, control = usable[name]
                    try:
                        if which == "stock":
                            control = edit(control)
                        else:
                            original = edit(original)
                    except AssertionError as error:  # the log lacks what was to be edited
                        failures.append(f"{game} {name}, {what}: {error}")
                        continue
                    problems = verdict("fixed", name, original, control)
                    if not any(reason in problem for problem in problems):
                        failures.append(f"{game} {name}, {what}: wanted '{reason}', edited {problems}")
                        continue
                    row[0] += 1
                    here[0] += 1
            for what, (rejected, applied, reason) in tally.items():
                print(f"{game:<10} {what:<40} rejected {rejected}/{applied} for '{reason}'")
            print(f"{game:<10} {group}: {here[0]}/{here[1]} rejected")
            total_row[0] += here[0]
            total_row[1] += here[1]
    unchanged = digest(paths) == before and digest(prefix) == before_prefix
    archived = sum(key in logs for key in paths)
    print(f"replacement: {archived} archived logs; {'unchanged' if unchanged else 'CHANGED'} (sha256 {before[:16]})")
    caught, edits = total["edited logs"]
    print(f"replacement: cases passed {passed}/{len(paths)}; retail judged as fixed "
          f"{negatives}/{2 * len(sticky)} Sticky Hold cases fail; edited logs rejected {caught}/{edits}")
    print("replacement: record controls rejected {}/{}".format(*total["record controls"]))
    if prefixed:
        tallies = ", ".join(f"{game} {prefix_passed[game]}/{len(CASES)}" for game in prefixed)
        print(f"replacement: pre-fix cases passed {tallies}")
    if not unchanged:
        failures.append("an archived log changed during the replay")
    return failures
