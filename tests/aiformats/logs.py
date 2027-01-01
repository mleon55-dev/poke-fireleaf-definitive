"""Strict reading of the regression logs: record shapes, markers and order.

Nothing here knows what a verdict should be. It refuses to read past a record it
does not understand, and keeps line numbers so a problem can be found in the log.
"""
import collections
import re
from pathlib import Path

NUMBER = re.compile(r"-?\d+")
LIST = re.compile(r"(-?\d+(,-?\d+)*)?")
HEX = re.compile(r"[0-9a-f]+")

# One letter per field: i number, s text, c comma list, n number or "-", h hex.
SHAPES = {
    "started": "i", "done": "i", "phase": "si", "row": "s", "flags": "iiiii", "cmd": "iiisiiiiiii",
    "saw": "iii", "lookup": "siiiiin", "decide": "iiiiiii", "mon": "i" * 15 + "ccc", "history": "iici",
    "party": "ic", "chosen": "ii", "after": "iii",
}
ROUTES = {
    "menu": "i", "challenge": "i", "floor": "iiii", "trigger": "ii", "dobattle": "", "trainerbattle": "",
    "savestate": "i",
    # Trainer Tower floor sessions (floors.py).
    "roster": "iiiiiicch", "outcome": "ii", "cleared": "i", "healed": "i",
}
CHECKS = {"i": NUMBER.fullmatch, "c": LIST.fullmatch, "h": HEX.fullmatch,
          "n": lambda v: v == "-" or NUMBER.fullmatch(v), "s": lambda v: v != ""}
TYPES = {"i": "a number", "c": "a number list", "h": "hex", "n": "a number or -", "s": "text"}
# Record kinds that belong to the session and not to the row before them.
SESSION_KINDS = ("started", "done", "error", "route", "phase")


class Record(list):
    """The fields of one line. line is None for a record a control made up."""
    line = None


def read(log):
    """Every line of a log (a Path or its text) as a Record."""
    text = log.read_text(errors="replace") if isinstance(log, Path) else log
    records = []
    for number, line in enumerate(text.splitlines(), 1):
        record = Record(line.split("|"))
        record.line = number
        records.append(record)
    return records


def where(record):
    text = "|".join(record)
    text = text if len(text) <= 90 else text[:87] + "..."
    line = getattr(record, "line", None)
    return f"line {line}: {text!r}" if line else f"edited record {text!r}"


def malformed(record):
    """Why a record cannot be read, or None."""
    kind = record[0]
    if kind == "error":
        return None  # reported as a script error, whatever it says
    if kind == "route":
        if len(record) < 2 or record[1] not in ROUTES:
            return "unknown route record"
        shape, fields, first = ROUTES[record[1]], record[2:], 2
    elif kind in SHAPES:
        shape, fields, first = SHAPES[kind], record[1:], 1
    else:
        return "unknown record"
    if len(fields) != len(shape):
        return f"{len(fields)} fields, wanted {len(shape)}"
    for index, (letter, value) in enumerate(zip(shape, fields), first):
        if not CHECKS[letter](value):
            return f"field {index} {value!r} is not {TYPES[letter]}"
    return None


def split(records):
    """(session records, [(row name, records)])."""
    head, rows, current = [], [], None
    for record in records:
        if record[0] == "row":
            current = []
            rows.append((record[1] if len(record) > 1 and record[1] else "?", current))
        elif record[0] in SESSION_KINDS or current is None:
            head.append(record)
        else:
            current.append(record)
    return head, rows


def marker_problems(records):
    """Exactly one started|1 as the first line, one done|1 as the last, no error."""
    if not records:
        return ["the log is empty"]
    problems = []
    for marker, index, place in (("started", 0, "first"), ("done", len(records) - 1, "last")):
        found = [i for i, record in enumerate(records) if record[0] == marker]
        if not found:
            problems.append(f"no {marker}|1 marker")
        elif len(found) > 1:
            lines = ", ".join(str(getattr(records[i], "line", "?")) for i in found)
            problems.append(f"{len(found)} {marker} markers (lines {lines})")
        elif list(records[found[0]]) != [marker, "1"]:
            problems.append(f"invalid {marker} marker, {where(records[found[0]])}")
        elif found[0] != index:
            problems.append(f"{marker}|1 is not the {place} line, {where(records[found[0]])}")
    problems += [f"script error, {where(record)}" for record in records if record[0] == "error"]
    return problems


def session_problems(records):
    """Session records that cannot be read or do not belong outside a row."""
    head, _ = split(records)
    problems = []
    for record in head:
        if record[0] in ("started", "done", "error"):
            continue
        reason = malformed(record)
        if not reason and record[0] not in SESSION_KINDS:
            reason = "record outside a row"
        if reason:
            problems.append(f"malformed record, {where(record)}: {reason}")
    problems += [f"malformed record, {where(r)}: no row name" for r in records
                 if r[0] == "row" and malformed(r)]
    return problems


def key(event):
    return f"{event[0]} {event[1]}" if len(event) > 1 else event[0]


def count_text(counter):
    return ", ".join(name if n == 1 else f"{name} x{n}" for name, n in counter.items())


def event_problems(records, wanted, labels):
    """Compare the route records and row markers, in order, with wanted.

    wanted is a list of ("route", sub, value...) and ("row", name) tuples; a value
    of None is not compared. labels names a route record's values for a message:
    {sub: [(label, number of fields)]}.
    """
    actual = [record for record in records if record[0] in ("route", "row")]
    have = collections.Counter(key(record) for record in actual)
    want = collections.Counter(key(event) for event in wanted)
    problems = []
    for kind, what in (("row", "row"), ("route", "route record")):
        missing = collections.Counter({k[len(kind) + 1:]: n for k, n in (want - have).items() if k.startswith(kind)})
        extra = collections.Counter({k[len(kind) + 1:]: n for k, n in (have - want).items() if k.startswith(kind)})
        if missing:
            problems.append(f"missing {what}s: {count_text(missing)}")
        if extra:
            problems.append(f"unexpected {what}s: {count_text(extra)}")
    if not problems:
        for record, event in zip(actual, wanted):
            if key(record) != key(event):
                problems.append(f"out of order, {where(record)} where {key(event)} was expected")
                break
    # Values, matched by occurrence so that one misplaced record is reported once.
    seen = collections.Counter()
    expected = collections.defaultdict(list)
    for event in wanted:
        if event[0] == "route":
            expected[event[1]].append(event[2:])
    for record in actual:
        if record[0] != "route" or len(record) < 2 or malformed(record):
            continue
        sub, values = record[1], record[2:]
        index, seen[sub] = seen[sub], seen[sub] + 1
        if index >= len(expected[sub]):
            continue
        start = 0
        for label, size in labels.get(sub, []):
            got = values[start:start + size]
            goal = expected[sub][index][start:start + size]
            start += size
            if any(g is not None and v != str(g) for v, g in zip(got, goal)):
                problems.append(f"{label} {','.join(got)}, wanted {','.join(map(str, goal))}, {where(record)}")
    return problems
