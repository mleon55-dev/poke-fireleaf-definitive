#!/usr/bin/env python3
"""Judge stored spdef logs again, then require damaged copies of them to fail.

    python tests/spdef/replay.py WORKDIR [WORKDIR ...]

WORKDIR is a run.py work folder (one game). No mGBA, ROM or ELF is needed and the
logs are not written to. Every case of run.py must be there for stock and fixed.
Unchanged logs get run.py's own verdict, completion check included.

Damaged copies, each of which must be rejected for the stated reason:
  stale       the leveler's battle Special Defense stays at what it held before
  lead        it takes the lead's (or, for a lead, the partner's) party value
  no-switch, no-transform, no-award, no-levelup
              that record is removed
  late        the switch or Transform record is moved after the first award
  early       the copied value is already gone at the award
  refreshed   a case with no level up shows refreshed stats
  as-other    stock's log judged as Definitive's and the reverse, where they differ

Copies that break completion or a record, which must fail for that reason alone:
  no-started, no-done, two-started, two-done, started-0, done-0, reversed
              a marker is missing, repeated, wrong, or the two change places
  error       a script error is logged in an otherwise complete log
  bad-number  a hit field is not a number
  truncated   the leveler's menu3 battle record is cut short
  duplicate   a wrong copy of that record precedes the real one
  missing     the menu2 party records are removed

Copies with the last attack moved, which must fail for that reason alone:
  hit-before-award, -levelup, -level-box, -linkflag, -last-linkflag
              ahead of that record or level up snapshot
  hit-inside-menu2, -menu3
              ahead of the last record of the menu snapshot before it
  hit-inside-menu3, -menu4 and hit-after-menu3, -menu4
              into or past the menu snapshot that follows it

Each numeric field of each record one higher and one lower, and each snapshot
removed: the log's own verdict must reject every copy.

Every numeric field of the first record of each kind gets 5,000 digits, a long
nonnumeric value and one past each end of its range: each must be rejected alone,
naming the record and line. Both ends of each range must get past the format check.

Each stock log with the leveler's Special Defense one too low after the level up,
and each with it one too low in the "award2" snapshot alone (well formed, but
wrong), must fail and leave Definitive's comparison not run.

Coordinated edits, made alike to a case's stock and Definitive logs, so that the
two still agree. Each log's own verdict must reject its copy:
  attack-after-level, spdef-after-level
              the leveler's new stat is one higher everywhere after the level up
  partner-attack
              the partner's Attack is one higher in every record
  levelup-first
              the first level up record is moved ahead of the first award
  copied-attack
              the Attack that Transform copied is one higher wherever it is held

Moved records, also made alike to both logs with no field changed: each non-first
record of each snapshot is moved just past the line that follows the snapshot
("-forward", which must fail for that reason alone) and just ahead of the line
before it ("-back"), unless that line is the started or done marker.

Last, the broken edits, the wrong stock logs and oversized values are spread over
scratch copies of each WORKDIR (under the system temporary folder) and run.py
--replay must report every case, exit nonzero, fail only the damaged ones and the
comparisons with a damaged stock log, and not crash.
"""
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import edge  # noqa: E402
import run  # noqa: E402

SPDEF_FIELD = 11  # battler|tag|battler|partyIndex|level|hp|maxHP|atk|def|speed|spatk|spdef|...
FIRST_STAT_FIELD = 7  # atk


def post_tags(scenario):
    _, start, end = run.CASES[scenario]
    after = ["menu2", "menu3"] if scenario == "singles-level" else ["menu3", "menu4"]
    return [f"lvl{n}" for n in range(start + 1, end + 1)] + after


def edit_battler(text, tags, battler, change):
    lines = text.splitlines()
    for number, line in enumerate(lines):
        fields = line.split("|")
        if fields[0] == "battler" and fields[1] in tags and int(fields[2]) == battler:
            change(fields)
            lines[number] = "|".join(fields)
    return "\n".join(lines) + "\n"


def set_spdef(text, tags, battler, value):
    return edit_battler(text, tags, battler, lambda f: f.__setitem__(SPDEF_FIELD, str(value)))


def drop(text, kind):
    return "".join(line for line in text.splitlines(True) if not line.startswith(kind + "|"))


def move_after_award(text, kind):
    lines = text.splitlines(True)
    moved = next(line for line in lines if line.startswith(kind + "|"))
    lines.remove(moved)
    award = next(i for i, line in enumerate(lines) if line.startswith("award|"))
    lines.insert(award + 1, moved)
    return "".join(lines)


def controls(label, scenario, text):
    """(name, damaged text, label to judge it as, words the rejection must use)."""
    seen = run.parse_text(text)
    at, start, end = run.CASES[scenario]
    slot = run.leveler_slot(scenario)
    switching, transforming = scenario.startswith("switch"), scenario.startswith("transform")
    party = seen["party"]["menu1"]
    # The lead's party entry, or the partner's when the leveler is the lead.
    lead = None if scenario == "singles-level" else seen["party"]["menu3"][0 if slot else 1]["spdef"]
    out = []
    levels_up = end > start
    if levels_up:
        if transforming:
            held = seen["battler"]["transformed"][at]["spdef"]
        else:
            held = party[slot]["spdef"]
        words = ["battle Special Defense is", "stale Special Defense is", "behind the party record"]
        stale = set_spdef(text, post_tags(scenario), at, held)
        if run.parse_text(stale) != seen:  # stock already holds it in the right-hand cases
            out.append(("stale", stale, label, words))
        if lead is not None:
            out.append(("lead", set_spdef(text, post_tags(scenario), at, lead), label, words))
    if switching or transforming:
        kind = "switch" if switching else "transform"
        out.append((f"no-{kind}", drop(text, kind), label, [f"0 {kind} records"]))
        out.append(("late", move_after_award(text, kind), label, ["does not precede the experience award"]))
        out.append(("no-award", drop(text, "award"), label, ["no experience award record"]))
        if levels_up:
            out.append(("no-levelup", drop(text, "levelup"), label, ["level up records are"]))
        if transforming:
            out.append(("early", set_spdef(text, ["award1"], at, party[slot]["spdef"]), label,
                        ["changed before the award"]))
        if not levels_up:
            record = seen["party"]["menu3"][slot]
            if transforming:
                values = [record[n] for n in run.STATS[3:]]
                damaged = edit_battler(text, ["menu3"], at, lambda f: f.__setitem__(
                    slice(FIRST_STAT_FIELD, SPDEF_FIELD + 1), [str(v) for v in values]))
            else:
                damaged = set_spdef(text, ["menu3"], at, lead)
            out.append(("refreshed", damaged, label, ["refreshed without a level"]))
    if scenario in run.CHANGED:
        out.append(("as-other", text, "stock" if label == "fixed" else "fixed",
                    ["battle Special Defense is", "behind the party record"]))
    return out


def coordinated(scenario, text):
    """(name, damaged text, words of the rejection). The same edit suits both builds."""
    at, start, end = run.CASES[scenario]
    slot = run.leveler_slot(scenario)
    out = []
    if scenario != "singles-level":
        partner = edge.rewrite(text, lambda f: f[0] == "party" and int(f[2]) == 1 - at // 2, 7, lambda v: v + 1)
        partner = edge.rewrite(partner, lambda f: f[0] == "battler" and int(f[2]) == 2 - at, 7, lambda v: v + 1)
        out.append(("partner-attack", partner, "pinned atk"))
    if end > start:
        match = edge.after_level_up(text, slot, at)
        out.append(("attack-after-level", edge.rewrite(text, match, 7, lambda v: v + 1), "pinned atk"))
        # Stock's battle value is stale in the right-hand cases: edit it only where it is the party's.
        seen = run.parse_text(text)
        new = seen["party"][f"lvl{end}"][slot]["spdef"]
        damaged = edge.rewrite(text, lambda f: match(f) and (f[0] == "party" or int(f[SPDEF_FIELD]) == new),
                               11, lambda v: v + 1)
        out.append(("spdef-after-level", damaged, "pinned spdef"))
        out.append(("levelup-first", edge.move_line(text, "levelup|", "award|"), "level up order"))
    if scenario.startswith("transform"):
        copied = run.COPIED["atk"]
        damaged = edge.rewrite(text, lambda f: f[0] == "battler" and int(f[2]) == at
                               and int(f[FIRST_STAT_FIELD]) == copied, FIRST_STAT_FIELD, lambda v: v + 1)
        out.append(("copied-attack", damaged, "pinned atk"))
    return out


def coordinated_controls(work):
    """Returns (failures, caught, total)."""
    failures, caught, total = [], 0, 0
    for scenario in run.CASES:
        texts = {label: (work / f"{label}-{scenario}" / "run.log").read_text() for label in ("stock", "fixed")}
        copies = {label: coordinated(scenario, text) for label, text in texts.items()}
        for (name, stock, words), (_, fixed, _) in zip(copies["stock"], copies["fixed"]):
            game = run.game_of(work / f"stock-{scenario}", work.name)
            reports, good = [], True
            for label, damaged in (("stock", stock), ("fixed", fixed)):
                rejected = run.assess(label, scenario, damaged, None, "damaged copy")[0]
                found = [p for p in rejected if words in p]
                good &= damaged != texts[label] and not run.check_log(damaged) and bool(found)
                reports.append(f"{label}: {found[0] if found else rejected}")
            total += 1
            caught += good
            if not good:
                failures.append(f"{game} {scenario} {name}: {reports}")
            print(f"coordinated {game} {scenario} {name} {'CAUGHT' if good else 'MISSED'}: {'; '.join(reports)}")
    return failures, caught, total


def straddling(scenario, text):
    """(name, copy with one non-first record of a snapshot moved just across one of
    its boundaries, words of the rejection, whether that must be the only problem).
    No field changes. The boundaries and their names are read from the unchanged
    log: the lines just before and after the snapshot. A record moved forward is
    still not the first of its snapshot; one moved back becomes the first, which
    the order checks may report too. A boundary that is the started or done marker
    is left to the marker rule."""
    _, start, _ = run.CASES[scenario]
    lines = text.splitlines(True)
    kinds = [line.split("|")[0] for line in lines]
    tags = [line.split("|")[1] if kind in ("party", "battler") else None for line, kind in zip(lines, kinds)]
    last_attack = max(i for i, kind in enumerate(kinds) if kind == "hit")

    def named(i):
        kind, count = kinds[i], kinds[:i + 1].count(kinds[i])
        return {"hit": f"attack {count}", "award": f"experience award {count}",
                "levelup": f"the level up to {start + count}", "picked": "the party menu pick",
                "switch": "the switch", "transform": "Transform"}[kind]

    def words(tag, i, forward):
        if i == last_attack:
            return f"the last attack does not {'follow' if forward else 'precede'}: {tag}"
        if kinds[i] == "linkflag":
            return f"a link flag falls between the records of {tag}"
        if tags[i]:
            return f"a record of {tag} comes after {tags[i]}" if forward else f"a record of {tags[i]} comes after {tag}"
        return f"a record of {tag} comes after {named(i)}" if forward else f"a record of {tag} comes before {named(i)}"

    out = []
    for tag in dict.fromkeys(filter(None, tags)):
        records = [i for i, found in enumerate(tags) if found == tag]
        assert records == list(range(records[0], records[-1] + 1)), (scenario, tag)
        before, after = records[0] - 1, records[-1] + 1
        for i in records[1:]:
            name = "-".join(lines[i].split("|")[:3])
            if kinds[after] != "done":
                moved = lines[:i] + lines[i + 1:after + 1] + [lines[i]] + lines[after + 1:]
                out.append((f"{name}-forward", "".join(moved), words(tag, after, True), True))
            if kinds[before] != "started":
                moved = lines[:before] + [lines[i]] + lines[before:i] + lines[i + 1:]
                out.append((f"{name}-back", "".join(moved), words(tag, before, False), False))
    return out


def boundary_controls(work):
    """The same move in a case's stock and Definitive logs; each log's own verdict
    must reject its copy. Returns (failures, caught, total, and of those the moved
    award and level up box records)."""
    failures, caught, total, levels, levels_total = [], 0, 0, 0, 0
    for scenario in run.CASES:
        game = run.game_of(work / f"stock-{scenario}", work.name)
        texts = {label: (work / f"{label}-{scenario}" / "run.log").read_text() for label in ("stock", "fixed")}
        copies = {label: straddling(scenario, text) for label, text in texts.items()}
        here = 0
        for (name, stock, words, alone), (other, fixed, _, _) in zip(copies["stock"], copies["fixed"], strict=True):
            assert name == other, (scenario, name, other)
            reports, good = [], True
            for label, damaged in (("stock", stock), ("fixed", fixed)):
                rejected = [p for p in run.assess(label, scenario, damaged, None, "moved record")[0] if p != NOT_RUN]
                found = rejected == [words] if alone else words in rejected
                moved_only = damaged != texts[label] and sorted(damaged.splitlines()) == sorted(texts[label].splitlines())
                good &= found and moved_only and not run.check_log(damaged)
                reports.append(f"{label}: {'; '.join(rejected) or 'PASS'}")
            total += 1
            caught += good
            here += good
            if name.split("-")[1].startswith(("award", "lvl")):
                levels_total += 1
                levels += good
            if not good:
                failures.append(f"{game} {scenario} {name}: {reports}")
                print(f"boundary {game} {scenario} {name} MISSED (wanted {words!r}): {'; '.join(reports)}")
        print(f"boundary {game} {scenario} {here}/{len(copies['stock'])} moved records rejected in both builds' logs")
    return failures, caught, total, levels, levels_total


def broken(scenario, text):
    """(name, damaged text, words; each problem reported must hold one of them, in order)."""
    at = run.CASES[scenario][0]
    lines = text.splitlines()
    first, body, last = lines[0], lines[1:-1], lines[-1]
    battle = next(i for i, line in enumerate(lines) if line.startswith(f"battler|menu3|{at}|"))
    struck = next(i for i, line in enumerate(lines) if line.startswith("hit|"))
    wrong = lines[battle].split("|")
    wrong[SPDEF_FIELD] = "1"

    def joined(new):
        return "\n".join(new) + "\n"

    def swapped(number, line):
        return joined(lines[:number] + [line] + lines[number + 1:])

    return [
        ("no-started", joined(lines[1:]), ["no started|1 marker"]),
        ("no-done", joined(lines[:-1]), ["no done|1 marker"]),
        ("two-started", joined([first, first, *body, last]), ["duplicate started marker"]),
        ("two-done", joined([*lines, last]), ["duplicate done marker"]),
        ("started-0", swapped(0, "started|0"), ["malformed started marker"]),
        ("done-0", swapped(len(lines) - 1, "done|0"), ["malformed done marker"]),
        ("reversed", joined([last, *body, first]), ["is not the first line", "is not the last line"]),
        ("error", joined([first, *body, "error|control: injected", last]), ["script error"]),
        ("bad-number", swapped(struck, lines[struck].rsplit("|", 1)[0] + "|x"), ["nonnumeric field 'x' in hit"]),
        ("truncated", swapped(battle, "|".join(lines[battle].split("|")[:4])),
         ["battler record has 3 fields, wanted 19"]),
        ("duplicate", joined(lines[:battle] + ["|".join(wrong)] + lines[battle:]),
         [f"duplicate battler record for menu3 slot {at}"]),
        ("missing", "".join(line for line in text.splitlines(True) if not line.startswith("party|menu2|")),
         ["record missing or unusable: KeyError('menu2')"]),
    ]


def intended(problems, words):
    return len(problems) == len(words) and all(w in p for w, p in zip(words, problems))


def reordered(scenario, text):
    """(name, copy with the last attack moved ahead of some evidence, that evidence)."""
    _, start, end = run.CASES[scenario]
    lines = text.splitlines(True)
    struck = lines.pop(max(i for i, line in enumerate(lines) if line.startswith("hit|")))

    def at(prefix, pick=0):
        return [i for i, line in enumerate(lines) if line.startswith(prefix)][pick]

    if scenario == "link-right":
        moves = [("before-linkflag", at("linkflag|"), "linkflag"),
                 ("before-last-linkflag", at("linkflag|", -1), "linkflag")]
    else:
        moves = [("before-award", at("award|"), "award")]
        if end > start:
            moves += [("before-levelup", at("levelup|", -1), "levelup"),
                      ("before-level-box", at(f"party|lvl{end}|"), f"lvl{end}")]
    menu, after = ("menu2", "menu3") if scenario == "singles-level" else ("menu3", "menu4")
    moves += [(f"inside-{menu}", at(f"battler|{menu}|", -1), menu),
              (f"inside-{after}", at(f"party|{after}|") + 1, after),
              (f"after-{after}", len(lines) - 1, after)]
    return [(f"hit-{name}", "".join(lines[:i] + [struck] + lines[i:]), evidence) for name, i, evidence in moves]


def misplaced(problems, evidence):
    return (len(problems) == 1 and problems[0].startswith("the last attack does not ")
            and evidence in problems[0].split(": ", 1)[1].split(", "))


def put(text, number, field, value):
    """The log with one field of one line replaced."""
    lines = text.splitlines()
    fields = lines[number].split("|")
    fields[field] = value
    lines[number] = "|".join(fields)
    return "\n".join(lines) + "\n"


def record_at(text, kind):
    """The line number, from 0, of the first record of a kind, or None."""
    return next((i for i, line in enumerate(text.splitlines()) if line.split("|")[0] == kind), None)


def bounds(label, scenario, text, stock):
    """Bad values in every numeric field. Returns (misses, caught, total, accepted, limits)."""
    misses, caught, total, accepted, limits = [], 0, 0, 0, 0
    for kind, ranges in run.RANGES.items():
        number = record_at(text, kind)
        if number is None:
            continue
        for field, (low, high) in enumerate(ranges, 2 if kind in ("party", "battler") else 1):
            for value, reason in (("1" * 5000, "out of range"), ("1" * 5000 + "x", "nonnumeric"),
                                  (str(high + 1), "out of range"), (str(low - 1), "out of range")):
                problems = run.assess(label, scenario, put(text, number, field, value), stock, "damaged copy")[0]
                words = [f"{reason} field", f" in {kind} record", f"at line {number + 1} "]
                hit = len(problems) == 1 and all(w in problems[0] for w in words) and len(problems[0]) < 300
                total += 1
                caught += hit
                if not hit:
                    misses.append(f"{kind} field {field} {value[:20]}: {str(problems)[:300]}")
            for value in (str(low), str(high)):
                problems = run.check_log(put(text, number, field, value))
                good = not any("out of range" in p or "nonnumeric" in p for p in problems)
                limits += 1
                accepted += good
                if not good:
                    misses.append(f"{kind} field {field} limit {value}: {problems}")
    return misses, caught, total, accepted, limits


def lower_spdef(scenario, text, tags):
    """A well formed but wrong copy: one Special Defense too low in those snapshots."""
    return edit_battler(text, tags, run.CASES[scenario][0],
                        lambda f: f.__setitem__(SPDEF_FIELD, str(int(f[SPDEF_FIELD]) - 1)))


def lower_words(scenario):
    """What every problem of such a stock log must be about."""
    _, start, end = run.CASES[scenario]
    if scenario == "level-right":
        return ["stale Special Defense is 27, wanted 28"]
    if not scenario.startswith(("switch", "transform")):
        return ["battle stats behind the party record: ['spdef']"]
    if end > start:
        return ["battle Special Defense is", "battle stats behind the party record: ['spdef']"]
    return ["battle stats refreshed without a level: ['spdef']"]


NOT_RUN = "stock comparison not run: there is no usable stock log for this case"


def one_off(label, scenario, text):
    """Each numeric field one lower and one higher, and each snapshot removed. The
    log's own verdict must reject every copy. Returns (misses, caught, total)."""
    copies = []
    for number, line in enumerate(text.splitlines()):
        kind, *fields = line.split("|")
        tagged = kind in ("party", "battler")
        for field, (low, high) in enumerate(run.RANGES.get(kind, ()), 1 + tagged):
            for value in (int(fields[field - 1]) - 1, int(fields[field - 1]) + 1):
                if low <= value <= high:
                    copies.append((f"line {number + 1} field {field} to {value}", put(text, number, field, str(value))))
    for tag in run.snapshot_tags(scenario):
        kept = "".join(line for line in text.splitlines(True)
                       if not line.startswith((f"party|{tag}|", f"battler|{tag}|")))
        assert kept != text, (scenario, tag)
        copies.append((f"no {tag} snapshot", kept))
    misses = [name for name, damaged in copies
              if not [p for p in run.assess(label, scenario, damaged, None, "one-off copy")[0] if p != NOT_RUN]]
    return misses, len(copies) - len(misses), len(copies)


def wrong_stock(scenario, work, tags, words):
    """The wrong stock log, judged with the Definitive log beside it. Returns (good, report)."""
    stock_text, fixed_text = ((work / f"{label}-{scenario}" / "run.log").read_text() for label in ("stock", "fixed"))
    wrong = lower_spdef(scenario, stock_text, tags)
    problems, _, seen = run.assess("stock", scenario, wrong, None, "damaged copy")
    fixed, _, _ = run.assess("fixed", scenario, fixed_text, seen, "the Definitive log")
    good = (not run.check_log(wrong) and bool(problems) and seen is None and fixed == [NOT_RUN]
            and all(any(w in p for w in words) for p in problems))
    return good, f"stock: {problems[0] if problems else 'PASS'}; fixed: {'; '.join(fixed) or 'PASS'}"


def broken_plans(work):
    """The broken edits: every other case is damaged, in stock and fixed by turns."""
    cases = list(run.CASES)
    names = [name for name, _, _ in broken(cases[0], (work / f"stock-{cases[0]}" / "run.log").read_text())]

    def change(scenario, name):
        return lambda text: next((d, w) for n, d, w in broken(scenario, text) if n == name)

    return [{scenario: (("stock", "fixed")[i % 2], names[half * len(names) // 2 + i],
                        change(scenario, names[half * len(names) // 2 + i]))
             for i, scenario in enumerate(cases[half::2])} for half in (0, 1)]


def wrong_stock_plans():
    cases = list(run.CASES)

    def change(scenario):
        return lambda text: (lower_spdef(scenario, text, post_tags(scenario)), lower_words(scenario)[:1])

    return [{scenario: ("stock", "wrong-spdef", change(scenario)) for scenario in cases[half::2]}
            for half in (0, 1)]


def oversized_plans():
    cases = list(run.CASES)
    # Record kinds that every log has; battler and party numbers key the duplicate check.
    fields = [("battler", 0), ("party", 0), ("hit", 7), ("party", 2), ("battler", 9), ("hit", 0)]

    def change(kind, field):
        def damage(text):
            number = record_at(text, kind)
            column = field + (2 if kind in ("party", "battler") else 1)
            return (put(text, number, column, "9" * 5000),
                    ["out of range field", "(5000 characters)", f" in {kind} record", f"at line {number + 1} "])
        return damage

    return [{scenario: (("stock", "fixed")[i % 2], f"oversized-{kind}-{field}", change(kind, field))
             for i, scenario in enumerate(cases[half::2]) for kind, field in [fields[i]]} for half in (0, 1)]


def isolation(work, title, plans):
    """Damaged logs among good ones, judged by run.py --replay. Returns (failures, caught, total).

    Each plan is {scenario: (label, name, change)}; change(text) returns the damaged
    log and the words its verdict must hold.
    """
    failures, caught, total = [], 0, 0
    labels, cases = ("stock", "fixed"), list(run.CASES)
    for half, plan in enumerate(plans):
        with tempfile.TemporaryDirectory() as scratch:
            copy = Path(scratch) / work.name
            words = {}
            for scenario in cases:
                for label in labels:
                    folder = copy / f"{label}-{scenario}"
                    folder.mkdir(parents=True)
                    log = Path(shutil.copyfile(work / f"{label}-{scenario}" / "run.log", folder / "run.log"))
                    damaged_label, _, change = plan.get(scenario, (None, None, None))
                    if label == damaged_label:
                        damaged, words[scenario, label] = change(log.read_text())
                        log.write_text(damaged)
            done = subprocess.run([sys.executable, "-B", str(Path(run.__file__)), "--replay", "--workdir", str(copy)],
                                  capture_output=True, text=True)
        verdicts = {(m[1], m[2]): m[3] for m in re.finditer(
            r"^.*? ([a-z][a-z-]+) +(stock|fixed) +(PASS$|FAIL: .*$)", done.stdout, re.M)}
        if done.returncode != 1 or "Traceback" in done.stdout + done.stderr:
            failures.append(f"{title} {half}: exit {done.returncode}\n{done.stderr[-2000:]}")
        for scenario in cases:
            for label in labels:
                result = verdicts.get((scenario, label), "no verdict")
                damaged_label, name, _ = plan.get(scenario, (None, None, None))
                if label == damaged_label:
                    good = result.startswith("FAIL") and all(w in result for w in words[scenario, label])
                elif label == "fixed" and damaged_label == "stock":
                    good = result.startswith("FAIL: stock comparison not run")
                else:
                    good = result == "PASS"
                total += 1
                caught += good
                if not good:
                    failures.append(f"{title} {half} {scenario} {label}: {result}")
                if label == damaged_label or result != "PASS":
                    print(f"{title} {run.game_of(copy, work.name)} {scenario} {label} "
                          f"{name if label == damaged_label else 'comparison'} "
                          f"{'AS EXPECTED' if good else 'WRONG'}: {result.replace(str(copy), work.name)}")
    return failures, caught, total


def replay(work):
    failures, replayed, caught, total, rejected_broken, total_broken = [], 0, 0, 0, 0, 0
    counts = dict.fromkeys(("late", "late_total", "bad", "bad_total", "limit", "limit_total", "one", "one_total",
                            "wrong", "wrong_total", "award", "award_total"), 0)
    for scenario in run.CASES:
        stock = None
        for label in ("stock", "fixed"):
            log = work / f"{label}-{scenario}" / "run.log"
            game = run.game_of(log.parent, work.name)
            case = f"{game} {scenario} {label}"
            text = run.read_log(log)
            problems, _, seen = run.assess(label, scenario, text, stock, log)
            if label == "stock":
                stock = seen
            replayed += not problems
            print(f"replay {case} " + ("FAIL: " + "; ".join(problems) if problems else "PASS"))
            if problems:
                failures.append(f"{case}: {problems}")
                continue
            for name, damaged, as_label, words in controls(label, scenario, text):
                total += 1
                rejected, _ = run.judge(as_label, scenario, run.parse_text(damaged))
                # The copy must still be a complete, well formed log, so that the judge is what rejects it.
                hit = not run.check_log(damaged) and any(word in p for p in rejected for word in words)
                caught += hit
                if not hit:
                    failures.append(f"{case} {name}: {rejected}")
                print(f"control {case} {name} " + ("CAUGHT: " + next(
                    p for p in rejected if any(w in p for w in words)) if hit else f"MISSED: {rejected}"))
            for name, damaged, words in broken(scenario, text):
                total_broken += 1
                rejected, _, _ = run.assess(label, scenario, damaged, stock, "damaged copy")
                hit = intended(rejected, words)
                rejected_broken += hit
                if not hit:
                    failures.append(f"{case} {name}: {rejected}")
                print(f"broken {case} {name} {'CAUGHT' if hit else 'MISSED'}: {'; '.join(rejected)}")
            for name, damaged, evidence in reordered(scenario, text):
                rejected, _, _ = run.assess(label, scenario, damaged, stock, "reordered copy")
                hit = misplaced(rejected, evidence)
                counts["late_total"] += 1
                counts["late"] += hit
                if not hit:
                    failures.append(f"{case} {name}: {rejected}")
                print(f"reorder {case} {name} {'CAUGHT' if hit else 'MISSED'}: {'; '.join(rejected) or 'PASS'}")
            misses, bad, bad_total, limit, limit_total = bounds(label, scenario, text, stock)
            for key, value in zip(("bad", "bad_total", "limit", "limit_total"), (bad, bad_total, limit, limit_total)):
                counts[key] += value
            failures += [f"{case} bounds {miss}" for miss in misses]
            for miss in misses:
                print(f"bounds {case} MISSED: {miss}")
            print(f"bounds {case} {bad}/{bad_total} bad values rejected, {limit}/{limit_total} limits accepted")
            misses, one, one_total = one_off(label, scenario, text)
            counts["one"] += one
            counts["one_total"] += one_total
            failures += [f"{case} one-off {miss}" for miss in misses]
            for miss in misses:
                print(f"one-off {case} MISSED: {miss}")
            print(f"one-off {case} {one}/{one_total} copies rejected")
    isolated, as_expected, verdicts, others = [], 0, 0, []
    together, moved = (0, 0), (0, 0, 0, 0)
    if replayed == 2 * len(run.CASES):
        found, *together = coordinated_controls(work)
        failures += found
        found, *moved = boundary_controls(work)
        failures += found
        for scenario, (_, start, end) in run.CASES.items():
            game = run.game_of(work / f"stock-{scenario}", work.name)
            # The chain of snapshots also reports the field, and counts those past the first few.
            chain = ["spdef is ", "more snapshot fields"]
            variants = [("wrong", "wrong-stock", post_tags(scenario), lower_words(scenario) + chain)]
            if end > start:
                variants.append(("award", "wrong-award", ["award2"], chain))
            for key, title, tags, words in variants:
                good, report = wrong_stock(scenario, work, tags, words)
                counts[f"{key}_total"] += 1
                counts[key] += good
                if not good:
                    failures.append(f"{game} {scenario} {title}: {report}")
                print(f"{title} {game} {scenario} {'CAUGHT' if good else 'MISSED'}: {report}")
        isolated, as_expected, verdicts = isolation(work, "isolation", broken_plans(work))
        for title, plans in (("isolation-wrong-stock", wrong_stock_plans()), ("isolation-oversized", oversized_plans())):
            found, good, judged = isolation(work, title, plans)
            isolated += found
            others.append(f"{title} {good}/{judged}")
    else:
        print(f"isolation {work.name}: not run, it needs every unchanged log to pass")
    print(f"{work.name}: {replayed}/{2 * len(run.CASES)} unchanged logs passed, "
          f"{caught}/{total} damaged copies rejected for the stated reason")
    print(f"{work.name}: {rejected_broken}/{total_broken} broken logs rejected for that reason alone, "
          f"{as_expected}/{verdicts} verdicts as expected beside damaged logs")
    print(f"{work.name}: {counts['late']}/{counts['late_total']} reordered copies rejected for that reason alone")
    print(f"{work.name}: {counts['bad']}/{counts['bad_total']} bad values rejected for that reason alone, "
          f"{counts['limit']}/{counts['limit_total']} range limits accepted")
    print(f"{work.name}: {counts['one']}/{counts['one_total']} one-off edits and removed snapshots rejected "
          f"by the log's own verdict")
    print(f"{work.name}: {counts['wrong']}/{counts['wrong_total']} wrong stock logs and "
          f"{counts['award']}/{counts['award_total']} wrong award2 snapshots failed with the comparison not run")
    print(f"{work.name}: verdicts as expected beside damaged logs: {', '.join(others) or 'not run'}")
    print(f"{work.name}: {together[0]}/{together[1]} coordinated edits to both logs rejected by each log's own verdict")
    print(f"{work.name}: {moved[0]}/{moved[1]} records moved across a snapshot boundary in both logs rejected "
          f"by each log's own verdict ({moved[2]}/{moved[3]} of award and level up box snapshots, "
          f"{moved[0] - moved[2]}/{moved[1] - moved[3]} of menu, switched and transformed)")
    return failures + isolated


def main():
    if len(sys.argv) < 2:
        sys.exit(__doc__)
    failures = []
    for folder in sys.argv[1:]:
        failures += replay(Path(folder))
    sys.exit(1 if failures else 0)


if __name__ == "__main__":
    main()
