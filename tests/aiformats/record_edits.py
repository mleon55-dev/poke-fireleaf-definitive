"""In-memory edits of one row's chosen, mon and history records, with the reasons the
judge must give for each. floors.py and replay.py use them as negative controls.

records is a list of records holding a ["row", case] marker ahead of the row's
own. Every edit returns a copy; None means it found nothing to edit.
"""


def in_row(records, case):
    """(position, deciding battler or None, record) of one row's records."""
    inside, decider = False, None
    for at, record in enumerate(records):
        if record[0] == "row":
            inside, decider = record[1] == case, None
        elif inside:
            if record[0] == "decide":
                decider = int(record[1])
            yield at, decider, record


def edit_record(records, case, head, replace, decider=None):
    """A copy with one record of a row replaced by replace(record), a list of
    records: the first that starts with head and, if decider is given, follows
    that battler's decision. None if there is none."""
    for at, deciding, record in in_row(records, case):
        if record[:len(head)] == head and (decider is None or deciding == decider):
            result = [list(r) for r in records]
            result[at:at + 1] = replace(list(record))
            return result
    return None


def record_cases(case, noun, battler, stranger, after=""):
    """(name, replacement, the reasons the row must give) for one record. Field 2
    is a chosen record's move and a mon record's species."""
    missing = f"{case}: missing {noun} record for battler {battler}{after}"
    duplicate = f"{case}: duplicate {noun} records for battler {battler}{after}"
    unexpected = f"{case}: unexpected {noun} record for battler {stranger}{after}"

    def other(r):
        return r[:2] + [str(int(r[2]) + 1000)] + r[3:]

    def moved(r):
        return r[:1] + [str(stranger)] + r[2:]

    return [
        ("missing", lambda r: [], [missing]),
        ("identical-duplicate", lambda r: [r, list(r)], [duplicate]),
        ("conflict-valid-first", lambda r: [r, other(r)], [duplicate]),
        ("conflict-valid-last", lambda r: [other(r), r], [duplicate]),
        ("unexpected-battler", lambda r: [r, moved(r)], [unexpected]),
        ("wrong-battler", lambda r: [moved(r)], [missing, unexpected]),
    ]


def mon_edits(records, case, deciders, field):
    """(tag, name, edited records, reasons) for one row's mon records. deciders
    are the AI battlers; field is every battler on the field."""
    # A single's battler 3 is not on the field; a double has all four, so 4.
    stranger = 3 if len(field) == 2 else 4
    for decider in deciders:
        for battler in field:
            head, tag = ["mon", str(battler)], f"d{decider} b{battler}"
            after = f" at battler {decider}'s decision"
            for name, replace, reasons in record_cases(case, "mon", battler, stranger, after):
                yield tag, name, edit_record(records, case, head, replace, decider), reasons
            # Moved to the other decision: the row still holds the same number.
            for there in (d for d in deciders if d != decider):
                record = next(list(r) for _, d, r in in_row(records, case) if d == decider and r[:2] == head)
                without = edit_record(records, case, head, lambda r: [], decider)
                edited = edit_record(without, case, head, lambda r: [r, record], there)
                yield tag, "moved-to-other-decision", edited, [
                    f"{case}: missing mon record for battler {battler}{after}",
                    f"{case}: duplicate mon records for battler {battler} at battler {there}'s decision"]
    first = next(list(r) for _, _, r in in_row(records, case) if r[0] == "mon")
    edited = edit_record(records, case, ["decide"], lambda r: [first, r])
    yield "-", "before-first-decision", edited, [f"{case}: mon record for battler {first[1]} before any decision"]


def history_edits(records, case, deciders):
    """(tag, name, edited records, reasons) for one row's history records: each
    decision has the decider's own record of player slots 0 and 1."""
    for decider in deciders:
        for slot in (0, 1):
            head, tag = ["history", str(decider), str(slot)], f"d{decider} slot{slot}"
            whose = f"slot {slot} of battler {decider} at battler {decider}'s decision"
            missing = f"{case}: missing history record for {whose}"
            duplicate = f"{case}: duplicate history records for {whose}"
            stray = f"{case}: unexpected history record for slot 2 of battler {decider} at battler {decider}'s decision"

            def other(r):  # another party index
                return r[:4] + [str(int(r[4]) + 1000)]

            def moved(r):  # to a slot there is no player for
                return r[:2] + ["2"] + r[3:]

            for name, replace, reasons in (
                    ("missing", lambda r: [], [missing]),
                    ("identical-duplicate", lambda r: [r, list(r)], [duplicate]),
                    ("conflict-valid-first", lambda r: [r, other(r)], [duplicate]),
                    ("conflict-valid-last", lambda r: [other(r), r], [duplicate]),
                    ("unexpected-slot", lambda r: [r, moved(r)], [stray]),
                    ("wrong-slot", lambda r: [moved(r)], [missing, stray])):
                yield tag, name, edit_record(records, case, head, replace, decider), reasons
            for there in (d for d in deciders if d != decider):
                record = next(list(r) for _, d, r in in_row(records, case) if d == decider and r[:3] == head)
                without = edit_record(records, case, head, lambda r: [], decider)
                edited = edit_record(without, case, ["history", str(there)], lambda r: [r, record], there)
                yield tag, "moved-to-other-decision", edited, [
                    missing,
                    f"{case}: unexpected history record for slot {slot} of battler {decider} "
                    f"at battler {there}'s decision"]
    first = next(list(r) for _, _, r in in_row(records, case) if r[0] == "history")
    edited = edit_record(records, case, ["decide"], lambda r: [first, r])
    yield "-", "before-first-decision", edited, [
        f"{case}: history record for slot {first[2]} of battler {first[1]} before any decision"]


def reasons_of(problems):
    """Problems without their parenthesised detail, for comparing with reasons."""
    return sorted(problem.split(" (")[0] for problem in problems)
