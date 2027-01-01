#!/usr/bin/env python3
"""Negative controls for replay.py's selection, ROM and entry checks.

Starts no emulator and builds nothing. For each game, part of an FL7 archive is
copied to a temporary folder, one thing in the copy or in the request is changed,
and replay.py is run on it as a user would. A control passes when replay.py exits
as required without a traceback, says why, and fails exactly the verdicts the
change affects. The archive is only read.

    python controls.py --archive <queue>/archive/fl7
"""
import argparse
import contextlib
import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import cases as C  # noqa: E402

# game: (roms, stems, {session: archive folder it passed in}, folder of symbols and ROMs)
GAMES = {
    "fire": (["fire-retail", "fire-def"], ["pokefirered_rev1", "pokefireleafdefinitive_firered"],
             {"turns-tower-single": "run-003/work-fire", "control-noflags": "run-001/work",
              "tower-single": "run-002/work-fire", "flag-battletower": "run-001/work"}, "run-003/work-fire"),
    "leaf": (["leaf-retail", "leaf-def"], ["pokeleafgreen_rev1", "pokefireleafdefinitive_leafgreen"],
             {name: "run-003/work-leaf" for name in ("turns-tower-single", "control-noflags", "tower-single",
                                                     "flag-battletower")}, "run-003/work-leaf"),
}
TOWER, TRAINER = "turns-tower-single", "control-noflags"
BOTH = [TOWER, TRAINER]


def size(session):
    return len(C.SESSIONS[session]["rows"]) + 1


def build(archive, folder, game):
    roms, stems, sessions, images = GAMES[game]
    shutil.copytree(archive / images / "roms", folder / "roms", ignore=shutil.ignore_patterns("*.map"))
    shutil.copy(archive / images / "symbols.json", folder)
    for rom in roms:
        for session, run in sessions.items():
            (folder / f"{rom}-{session}").mkdir()
            shutil.copy(archive / run / f"{rom}-{session}" / "run.log", folder / f"{rom}-{session}")


@contextlib.contextmanager
def changed(path, edit):
    """Apply edit to a fixture file's lines, or remove the file, then restore it."""
    original = path.read_bytes()
    try:
        if edit is None:
            path.unlink()
        else:
            lines = original.decode().splitlines()
            edited = edit(list(lines))
            assert edited != lines, f"the edit of {path} changed nothing"
            path.write_bytes(("\n".join(edited) + "\n").encode())
        yield
    finally:
        path.write_bytes(original)


def find(lines, start):
    return next(i for i, line in enumerate(lines) if line == start or line.startswith(start + "|"))


def replace(start, new):
    def edit(lines):
        lines[find(lines, start)] = new
        return lines
    return edit


def delete(start):
    def edit(lines):
        del lines[find(lines, start)]
        return lines
    return edit


def duplicate(start):
    def edit(lines):
        index = find(lines, start)
        lines.insert(index, lines[index])
        return lines
    return edit


def move(start, after):
    """Move the first line starting with start to just after the first one starting with after."""
    def edit(lines):
        line = lines.pop(find(lines, start))
        lines.insert(find(lines, after) + 1, line)
        return lines
    return edit


def insert_before(start, new):
    def edit(lines):
        lines.insert(find(lines, start), new)
        return lines
    return edit


def request(folder, roms, sessions, works=None):
    command = [sys.executable, "-B", str(HERE / "replay.py"), "--workdir", *map(str, works or [folder])]
    if roms is not None:
        command += ["--roms", *roms]
    command += ["--sessions", *sessions]
    return subprocess.run(command, capture_output=True, text=True)


def controls(game, folder):
    """Yield (name, result, exit code wanted, texts wanted, (passed, judged) or None)."""
    roms, stems, _, _ = GAMES[game]
    others = GAMES["leaf" if game == "fire" else "fire"]
    total = len(roms) * sum(map(size, BOTH))
    log = lambda session: folder / f"{roms[0]}-{session}" / "run.log"

    def run(name, code, texts, counts, sessions=BOTH, chosen=roms, works=None):
        return name, request(folder, chosen, sessions, works), code, texts, counts

    # What must keep passing.
    yield run("unchanged-partial-selection", 0, ["replay PASS misses=0"], (total, total))
    yield run("unchanged-one-rom-one-session", 0, ["replay PASS"], (size(TRAINER), size(TRAINER)),
              sessions=[TRAINER], chosen=roms[:1])
    yield run("unchanged-savestate-sessions", 0, ["replay PASS"],
              (len(roms) * (size("tower-single") + size("flag-battletower")),) * 2,
              sessions=["tower-single", "flag-battletower"])

    # The request.
    missing = [f"missing ROM metadata for {rom} ({stem})" for rom, stem in zip(others[0], others[1])]
    yield run("missing-requested-roms", 1, missing, (0, total), chosen=others[0])
    yield run("default-roms-on-one-game", 1, missing, (total, 2 * total), chosen=None)
    yield run("missing-requested-session", 1, ["missing session log", f"{roms[0]}-ordinary-double"],
              (size(TRAINER) * len(roms), (size(TRAINER) + size("ordinary-double")) * len(roms)),
              sessions=[TRAINER, "ordinary-double"])
    yield run("empty-rom-selection", 1, ["REFUSED empty ROM selection"], None, chosen=[])
    yield run("empty-session-selection", 1, ["REFUSED empty session selection"], None, sessions=[])
    yield run("unknown-rom", 1, ["REFUSED unknown ROM: ruby"], None, chosen=["ruby"])
    yield run("duplicate-rom-request", 1, [f"REFUSED duplicate ROM request: {roms[0]}"], None,
              chosen=[roms[0], roms[0]])
    yield run("duplicate-session-request", 1, [f"REFUSED duplicate session request: {TRAINER}"], None,
              sessions=[TRAINER, TRAINER])
    yield run("duplicate-workdir-request", 1, ["REFUSED duplicate workdir request"], None,
              works=[folder, folder])

    # ROM metadata and files. The other ROM of the game is still judged.
    rest = (total // 2, total)
    symbols = folder / "symbols.json"

    def without(rom):
        def edit(lines):
            saved = json.loads("\n".join(lines))
            del saved[rom]
            return [json.dumps(saved)]
        return edit

    for name, path, edit, text in (
            ("missing-rom-metadata", symbols, without(roms[0]), f"missing ROM metadata for {roms[0]}"),
            ("unreadable-symbols", symbols, lambda lines: ["{"], "no readable"),
            ("missing-symbols", symbols, None, "no readable"),
            ("missing-rom-file", folder / "roms" / f"{stems[0]}.gba", None, "missing ROM file"),
            ("missing-elf-file", folder / "roms" / f"{stems[0]}.elf", None, "missing ELF file")):
        counts = (0, total) if "symbols" in name else rest
        with changed(path, edit):
            yield run(name, 1, [text], counts)
    elf = folder / "roms" / f"{stems[0]}.elf"
    original = elf.read_bytes()
    try:
        elf.write_bytes(original + b"x")
        yield run("altered-elf-file", 1, ["does not match symbols.json"], rest)
    finally:
        elf.write_bytes(original)

    # Log markers, entry evidence and records. One verdict of one log is affected.
    one = (total - 1, total)
    lines = log(TOWER).read_text().splitlines()
    challenge = find(lines, "route|challenge") + 1
    entry = f"original {roms[0]} {TOWER}/entry FAIL"
    for name, edit, text in (
            ("done-0", replace("done", "done|0"), "invalid done marker"),
            ("done-missing", delete("done"), "no done|1 marker"),
            ("done-duplicate", duplicate("done"), "2 done markers"),
            ("done-misplaced", move("done", "route|challenge"), "done|1 is not the last line"),
            ("started-missing", delete("started"), "no started|1 marker"),
            ("started-0", replace("started", "started|0"), "invalid started marker"),
            ("started-duplicate", duplicate("started"), "2 started markers"),
            ("started-misplaced", move("started", "route|challenge"), "started|1 is not the first line"),
            ("logged-error", insert_before("done", "error|injected"), "script error, line"),
            ("nonnumeric-challenge", replace("route|challenge", "route|challenge|x"),
             f"line {challenge}: 'route|challenge|x': field 2 'x' is not a number"),
            ("wrong-challenge", replace("route|challenge", "route|challenge|1"), "challenge 1, wanted 0"),
            ("wrong-floor-map", replace("route|floor", "route|floor|2|2|4|6"), "floor map 2,2, wanted 2,1"),
            ("wrong-floor-arrival", replace("route|floor", "route|floor|2|1|4|7"), "floor arrival 4,7, wanted 4,6"),
            ("wrong-floor-trigger", replace("route|trigger", "route|trigger|10|12"),
             "floor trigger 10,12, wanted 10,13"),
            ("short-floor-record", replace("route|floor", "route|floor|2"), "1 fields, wanted 4"),
            ("missing-floor-record", delete("route|floor"), "missing route records: floor"),
            ("missing-dobattle", delete("route|dobattle"), "missing route records: dobattle"),
            ("duplicate-dobattle", duplicate("route|dobattle"), "unexpected route records: dobattle"),
            ("route-after-first-row", move("route|dobattle", "row"), "out of order")):
        with changed(log(TOWER), edit):
            yield run(name, 1, [entry, text], one)
    with changed(log(TRAINER), delete("route|trainerbattle")):
        yield run("missing-trainer-battle-start", 1,
                  [f"{TRAINER}/entry FAIL", "missing route records: trainerbattle"], one)
    flagged = (len(roms) * size("flag-battletower") - 1, len(roms) * size("flag-battletower"))
    with changed(log("flag-battletower"), replace("route|savestate", "route|savestate|268")):
        yield run("fixture-flag-already-set", 1, ["battle type flags at the savestate [264], wanted 8"],
                  flagged, sessions=["flag-battletower"])

    # Row records: the row named fails, with its line; the others are judged.
    row = C.SESSIONS[TOWER]["rows"][0]["name"]
    lines = log(TOWER).read_text().splitlines()
    first = find(lines, "row")
    decide = find(lines, "decide")
    for name, edit, texts, counts in (
            ("nonnumeric-row-record", replace("decide", "decide|1|x|100|98|0|0|0"),
             [f"{TOWER}/{row} FAIL", f"unreadable records: line {decide + 1}:", "is not a number"], one),
            ("truncated-row-record", replace("decide", "decide|1|0"),
             [f"{TOWER}/{row} FAIL", "2 fields, wanted 7"], one),
            ("unknown-row-record", insert_before("decide", "garbage|1"),
             [f"{TOWER}/{row} FAIL", "unknown record"], one),
            ("nameless-row", replace("row", "row"),
             [f"{TOWER}/entry FAIL", f"line {first + 1}: 'row': no row name", f"{TOWER}/{row} FAIL"],
             (total - 2, total))):
        with changed(log(TOWER), edit):
            yield run(name, 1, texts, counts)


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--archive", required=True, help="the FL7 archive folder")
    args = parser.parse_args()
    archive = Path(args.archive).resolve()
    passed = judged = 0
    for game in GAMES:
        with tempfile.TemporaryDirectory(prefix="aiformats-controls-") as temporary:
            folder = Path(temporary) / game
            folder.mkdir()
            build(archive, folder, game)
            for name, result, code, texts, counts in controls(game, folder):
                output = result.stdout + result.stderr
                wrong = []
                if result.returncode != code:
                    wrong.append(f"exit {result.returncode}, wanted {code}")
                if "Traceback" in output:
                    wrong.append("traceback")
                wrong += [f"no {text!r}" for text in texts if text not in output]
                if counts and f"total verdicts: {counts[0]}/{counts[1]} PASS" not in output:
                    found = [line for line in output.splitlines() if line.startswith("total verdicts")]
                    wrong.append(f"{found}, wanted {counts[0]}/{counts[1]}")
                judged, passed = judged + 1, passed + (not wrong)
                note = "" if not counts else f" verdicts {counts[0]}/{counts[1]}"
                print(f"control {game} {name} {'FAIL' if wrong else 'PASS'}{note}" + "".join(f" :: {w}" for w in wrong))
    print(f"controls {passed}/{judged} PASS")
    sys.exit(0 if judged and passed == judged else 1)


if __name__ == "__main__":
    main()
