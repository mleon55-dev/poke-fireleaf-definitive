#!/usr/bin/env python3
"""Offline controls on the input-save receipts of the archived Continue phases.

    receipt_controls.py ARCHIVE    (the shared queue's archive folder)

Copies the logs, receipts and source saves of all 52 archived Continue phases
into temporary folders and runs each suite's --replay on the copies. Unchanged
copies must pass. Then one thing at a time is damaged in every Continue phase,
and each must fail with exactly the problem named for that damage. The archive
is only read, and no ROM or emulator is used.
"""
import hashlib
import importlib.util
import shutil
import subprocess
import sys
import tempfile
from collections import Counter
from pathlib import Path
from types import SimpleNamespace

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from followup_common import RECEIPT, ROMS, continues, phase_folder, phases_for, source_save  # noqa: E402

SUITES = {"icefall": HERE / "followup.py", "daycare": HERE.parent / "daycarefence" / "followup.py",
          "onhistile": HERE.parent / "daycarefence" / "onhistile.py"}
FIRERED = [rom for rom, (_, version) in ROMS.items() if version == "firered"]
LEAFGREEN = [rom for rom, (_, version) in ROMS.items() if version == "leafgreen"]
SAVES = ["save-b1f-floor", "save-b1f-ice", "quest-log-fall", "quest-log-ice"]
# (name, suite, archived work folder, ROMs, Continue cases): the selections the checklist replays.
GROUPS = [
    ("icefall FireRed", "icefall", "fl6/run-003/work/icefall", FIRERED, SAVES),
    ("icefall LeafGreen", "icefall", "fl6/run-004/work/icefall", LEAFGREEN, SAVES),
    ("daycare run-002", "daycare", "fl6/run-002/work/daycarefence", list(ROMS),
     ["trapped-continue", "front-continue", "east-continue", "fly"]),
    ("daycare run-005", "daycare", "fl6/run-005/work/daycarefence", list(ROMS), ["teleport", "recap-continue"]),
    ("onhistile", "onhistile", "r8/run-002/work/onhistile", list(ROMS), ["onhis-continue", "onhis-recap-continue"]),
    ("trapped control", "daycare", "r8/run-001/work/control", list(ROMS), ["trapped-continue"]),
]
# The case on the same ROM whose save differs in whether a recap plays.
OTHER_RECAP = {
    "save-b1f-floor": "quest-log-fall", "quest-log-fall": "save-b1f-floor",
    "save-b1f-ice": "quest-log-ice", "quest-log-ice": "save-b1f-ice",
    "onhis-continue": "onhis-recap-continue", "onhis-recap-continue": "onhis-continue",
    **{case: "recap-continue" for case in ("trapped-continue", "front-continue", "east-continue", "fly", "teleport")},
    "recap-continue": "trapped-continue",
}
MALFORMED = {
    "empty receipt": lambda d: b"",
    "digest one character short": lambda d: d[:63] + b"\n",
    "digest one character long": lambda d: d + b"0\n",
    "non-hex character": lambda d: b"g" + d[1:] + b"\n",
    "uppercase digest": lambda d: d.upper() + b"\n",
    "two digests": lambda d: d + b"\n" + d + b"\n",
    "file name after the digest": lambda d: d + b"  game.sav\n",
    "space before the digest": lambda d: b" " + d + b"\n",
    "extra blank line": lambda d: d + b"\n\n",
}
CHANGED = {
    "one save byte changed": lambda b: b[:len(b) // 2] + bytes([b[len(b) // 2] ^ 1]) + b[len(b) // 2 + 1:],
    "one byte added to the save": lambda b: b + b"\0",
    "save one byte short": lambda b: b[:-1],
}
NOT_ONE = f"{RECEIPT} does not hold exactly one SHA-256 digest"


def load_cases(suite):
    sys.path.insert(0, str(SUITES[suite].parent))  # onhistile.py imports its neighbour
    spec = importlib.util.spec_from_file_location(f"{suite}_cases", SUITES[suite])
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    sys.path.pop(0)
    return module.CASES


def recap(phase):
    return next(need["scenes"] for _, name, need in phase.expected() if name == "ql_check") != "0,0,0,0"


def continue_phases(archive):
    """One entry per archived Continue phase, with the paths the replay will use."""
    items = []
    suites = {suite: load_cases(suite) for suite in SUITES}
    for group, suite, folder, roms, cases in GROUPS:
        args = SimpleNamespace(workdir=archive / folder)
        for case in cases:
            for rom in roms:
                if ROMS[rom][0] not in suites[suite][case]["roles"]:
                    continue
                phases = phases_for(suites[suite], case, rom)
                phase, = [p for p in phases if continues(p)]
                source = source_save(args, rom, case, phase)
                receipt = phase_folder(args, rom, case, phase) / RECEIPT
                items.append(SimpleNamespace(
                    group=group, suite=suite, case=case, rom=rom, phase=phase.name, recap=recap(phase),
                    logs=[(phase_folder(args, rom, case, p) / "run.log").relative_to(args.workdir) for p in phases],
                    receipt=receipt.relative_to(args.workdir), source=source.relative_to(args.workdir),
                    text=receipt.read_bytes(), digest=hashlib.sha256(source.read_bytes()).hexdigest()))
    return items


def donor(items, item, case, rom):
    """The archived receipt of another Continue phase, from the same work folder if it has one."""
    found = [i for i in items if (i.suite, i.case, i.rom) == (item.suite, case, rom)]
    return next((i for i in found if i.group == item.group), found[0])


def other_game(rom):
    return next(other for other, (role, version) in ROMS.items()
                if role == ROMS[rom][0] and version != ROMS[rom][1])


def damages(items):
    """(kind, label, damage): damage(tree, item) edits the scratch copy for one
    Continue phase and returns the problem the replay must then report."""
    def mismatch(item):
        return f"{RECEIPT} does not match source save {item.source.as_posix()}"

    def no_source(tree, item):
        (tree / item.source).unlink(missing_ok=True)  # several phases can share a source
        return f"no source save {item.source.as_posix()}"

    def no_receipt(tree, item):
        (tree / item.receipt).unlink()
        return f"no {RECEIPT} receipt"

    def malformed(make):
        def damage(tree, item):
            (tree / item.receipt).write_bytes(make(item.digest.encode()))
            return NOT_ONE
        return damage

    def changed(make):
        def damage(tree, item):
            path = tree / item.source
            data = path.read_bytes()
            if hashlib.sha256(data).hexdigest() == item.digest:  # once per shared source
                path.write_bytes(make(data))
            return mismatch(item)
        return damage

    def copied(pick):
        def damage(tree, item):
            other = pick(item)
            (tree / item.receipt).write_bytes(other.text)
            return mismatch(item) if other.digest != item.digest else None
        return damage

    def wrong_recap(item):
        other = donor(items, item, OTHER_RECAP[item.case], item.rom)
        assert other.recap != item.recap, (item.case, item.rom)
        return other

    yield "missing source", "missing source save", no_source
    yield "missing receipt", "missing receipt", no_receipt
    for label, make in MALFORMED.items():
        yield "malformed receipt", label, malformed(make)
    for label, make in CHANGED.items():
        yield "changed save", label, changed(make)
    yield "wrong game", "receipt from the other game", \
        copied(lambda item: donor(items, item, item.case, other_game(item.rom)))
    yield "wrong recap variant", "receipt from the other recap variant", copied(wrong_recap)


def replay(suite, tree, members):
    """(exit code, {(case, rom): (verdict, problem lines)}, whether it crashed)."""
    roms = list(dict.fromkeys(item.rom for item in members))
    cases = list(dict.fromkeys(item.case for item in members))
    done = subprocess.run([sys.executable, "-B", str(SUITES[suite]), "--replay", "--workdir", str(tree),
                           "--roms", *roms, "--cases", *cases], capture_output=True, text=True)
    results = {}
    for line in done.stdout.splitlines():
        words = line.split()
        if line.startswith("    "):
            case, rom, problem = line.strip().split(" ", 2)
            results.setdefault((case, rom), [None, []])[1].append(problem)
        elif len(words) > 2 and words[1] in ROMS and words[2] in ("PASS", "FAIL"):
            results.setdefault((words[0], words[1]), [None, []])[0] = words[2]
    return done.returncode, results, bool(done.stderr)


def main():
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    archive = Path(sys.argv[1]).resolve()
    items = continue_phases(archive)
    totals, ok = Counter(), True
    with tempfile.TemporaryDirectory() as temporary:
        for group, suite, folder, _, _ in GROUPS:
            members = [item for item in items if item.group == group]
            clean = Path(temporary) / "clean" / group
            for item in members:
                for relative in (*item.logs, item.receipt, item.source):
                    (clean / relative).parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy(archive / folder / relative, clean / relative)

            code, results, crashed = replay(suite, clean, members)
            passed = sum(results.get((i.case, i.rom)) == ["PASS", []] for i in members)
            ok &= code == 0 and not crashed and passed == len(members)
            totals["unchanged"] += len(members)
            totals["unchanged passed"] += passed
            print(f"control {group}: unchanged copies: {passed}/{len(members)} pass, exit {code}")

            for kind, label, damage in damages(items):
                tree = Path(temporary) / "damaged"
                shutil.rmtree(tree, ignore_errors=True)
                shutil.copytree(clean, tree)
                wanted = [damage(tree, item) for item in members]
                code, results, crashed = replay(suite, tree, members)
                good = made = 0
                for item, problem in zip(members, wanted):
                    got = results.get((item.case, item.rom))
                    if problem is None:  # the copied receipt is identical, so nothing is damaged
                        totals["same hash"] += 1
                        ok &= got == ["PASS", []]
                        continue
                    made += 1
                    right = got == ["FAIL", [f"{item.phase}: {problem}"]]
                    good += right
                    if not right:
                        print(f"    {item.case} {item.rom} {label}: got {got}, wanted {problem!r}")
                ok &= good == made and not crashed and code == (1 if made else 0)
                totals[kind] += made
                totals[kind + " right"] += good
                print(f"control {group}: {label}: {good}/{made} fail for the intended reason, exit {code}")

    print(f"receipt controls: {totals['unchanged passed']}/{totals['unchanged']} unchanged Continue phases pass")
    damaged = right = 0
    for kind in ("missing source", "missing receipt", "malformed receipt", "changed save", "wrong game",
                 "wrong recap variant"):
        print(f"receipt controls: {kind}: {totals[kind + ' right']}/{totals[kind]} fail as intended")
        damaged += totals[kind]
        right += totals[kind + " right"]
    print(f"receipt controls: {right}/{damaged} damaged copies fail as intended; "
          f"{totals['same hash']} copied receipts had the same hash and were not damage")
    print("PASS" if ok else "FAIL")
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
