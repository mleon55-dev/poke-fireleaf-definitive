#!/usr/bin/env python3
"""Offline controls for run.py: no emulator, no ROM.

Without --out, synthetic case folders are built for all four ROM names. With
--out, the controls edit copies of a real run.py output folder; the original is
not changed. Each control removes reload evidence or alters a party record, a
move or a screenshot, and must be rejected for the stated reason.

The evidence controls are counted apart. They spoil the Continue record, the
start and end of a log, and the manifest. The expected evidence is written out
here, so it is checked against run.py and not taken from it.
"""
import argparse
import hashlib
import json
import shutil
import struct
import subprocess
import sys
import tempfile
import zlib
from pathlib import Path

import run

PARTY_STAGES_AFTER = ("after", "saved")
OT = 0xA4D34332
CONTINUE = ("continued_by_CB2_ContinueSavedGame", "continued_by_CB2_EnterFieldFromQuestLog")
SHOTS = {
    "reorder-mons": (), "reorder-egg": (),
    "evolve-a-replace": ("delete",),
    "evolve-b-decline": ("delete", "stop"),
    "evolve-ab-replace": ("delete", "stop", "stop-late", "stop-down", "stop-up", "delete-again"),
    "evolve-ab-decline": ("delete", "stop", "stop-late", "stop-down", "stop-up"),
}


# ---------------------------------------------------------------------------
# Synthetic records, save files, screenshots and logs
# ---------------------------------------------------------------------------
def pack_record(personality, species, moves, pp, level, egg=0):
    parts = {"G": struct.pack("<H", species) + bytes(10), "A": struct.pack("<4H4B", *moves, *pp),
             "E": bytes(12), "M": struct.pack("<III", 0, egg << 30, 0)}
    data = b"".join(parts[name] for name in run.ORDERS[personality % 24])
    record = bytearray(100)
    struct.pack_into("<II", record, 0, personality, OT)
    struct.pack_into("<H", record, 28, sum(struct.unpack("<24H", data)) & 0xFFFF)
    key = personality ^ OT
    record[32:80] = b"".join(struct.pack("<I", w ^ key) for w in struct.unpack("<12I", data))
    record[84] = level
    return bytes(record)


def edit_record(record, species=None, move=None, pp=None):
    """Change one field in place: identity and every other byte are kept."""
    out = bytearray(record)
    personality, ot = struct.unpack_from("<II", record, 0)
    key = personality ^ ot
    data = bytearray(b"".join(struct.pack("<I", w ^ key) for w in struct.unpack_from("<12I", record, 32)))
    order = run.ORDERS[personality % 24]
    growth, attacks = 12 * order.index("G"), 12 * order.index("A")
    if species is not None:
        struct.pack_into("<H", data, growth, species)
    if move is not None:
        struct.pack_into("<H", data, attacks + 2, move)  # second move
    if pp is not None:
        data[attacks + 9] = pp
    struct.pack_into("<H", out, 28, sum(struct.unpack("<24H", data)) & 0xFFFF)
    out[32:80] = b"".join(struct.pack("<I", w ^ key) for w in struct.unpack("<12I", data))
    return bytes(out)


def write_save(path, records, counter=1):
    raw = bytearray(b"\xff" * (32 * run.SECTOR))
    block = bytearray(run.DATA)
    block[run.PARTY_COUNT_OFFSET] = len(records)
    block[run.PARTY_OFFSET:run.PARTY_OFFSET + 100 * len(records)] = b"".join(records)
    for ident in range(run.SECTORS_PER_SLOT):
        sector = bytearray(run.SECTOR)
        if ident == 1:
            sector[:run.DATA] = block
        struct.pack_into("<HHII", sector, run.SECTOR - 12, ident, run.sector_checksum(bytes(sector[:run.DATA])),
                         run.SIGNATURE, counter)
        start = (run.SECTORS_PER_SLOT * (counter % 2) + ident) * run.SECTOR
        raw[start:start + run.SECTOR] = sector
    path.write_bytes(raw)


def write_png(path, value):
    def chunk(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))
    rows = (b"\0" + bytes([value]) * 720) * 160
    path.write_bytes(b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", 240, 160, 8, 2, 0, 0, 0))
                     + chunk(b"IDAT", zlib.compress(rows)) + chunk(b"IEND", b""))


def read_log(path):
    return dict(line.split("=", 1) for line in path.read_text().splitlines())


def write_log(path, values):
    path.write_text("".join(f"{k}={v}\n" for k, v in values.items()))


def party_lines(stage, records):
    lines = {f"{stage}_count": len(records)}
    lines.update({f"{stage}_mon{i}": r.hex() for i, r in enumerate(records)})
    return lines


def synthetic_case(folder, rom, case):
    folder.mkdir(parents=True)
    play = {"started": 1, "phase": "play", "case": case, "boot_status": 0}
    if case.startswith("reorder-"):
        third = (run.TOGEPI, 1) if case == "reorder-egg" else (run.CATERPIE, 0)
        before = [pack_record(100 + i, species, [33, 0, 0, 0], [35, 0, 0, 0], 5, egg)
                  for i, (species, egg) in enumerate(((run.RATTATA, 0), (run.PIDGEY, 0), third))]
        stages, order = {"before": before}, list(before)
        play.update(party_lines("before", before))
        for n, (a, b) in enumerate(run.SWAPS, 1):
            order[a], order[b] = order[b], order[a]
            stages[f"swap{n}"] = list(order)
            play[f"swap{n}_slots"] = f"{a}-{b}"
            play.update(party_lines(f"swap{n}", order))
        for n, (how, after) in enumerate(zip(run.CANCELS, run.CANCEL_AFTER), 1):
            play[f"cancel{n}_how"] = how
            play.update(party_lines(f"cancel{n}", stages[after]))
        play.update(party_lines("closed", order))
        final, saves = order, True
    else:
        how = case[len("evolve-"):]
        neighbour = pack_record(200, run.PIDGEY, [16, 28, 0, 0], [35, 15, 0, 0], 6)
        metapod = pack_record(201, run.METAPOD, run.KEPT, [35, 40, 30, 40], 9)
        replaced = how.endswith("replace")
        evolved = pack_record(201, run.BUTTERFREE, run.REPLACED if replaced else run.KEPT,
                              [25, 40, 30, 40] if replaced else [35, 40, 30, 40], 10)
        final, saves = [neighbour, evolved], not run.is_blackout_only(rom, case)
        play.update(party_lines("before", [neighbour, metapod]))
        play.update(party_lines("after", final))
        labels = ["delete"] + (["stop"] if how == "b-decline" else [])
        if how.startswith("ab-"):
            labels += ["stop", "stop-late", "stop-down", "stop-up"] + (["delete-again"] if replaced else [])
            play.update(stop_still_waiting=1, stop_down=1, stop_up=0)
        if replaced:
            play.update(select_down=1, select_up=0)
        for label in labels:
            black = label != "delete" and not saves
            play[f"shot_{label}"] = f"play-{label}.png"
            write_png(folder / f"play-{label}.png", 0 if black else 255)
    if saves:
        play.update(counter_before_save=0, saved_counter=1)
        play.update(party_lines("saved", final))
        write_save(folder / "saved.sav", final)
        reload = {"started": 1, "phase": "reload", "case": case, "load_status": 1,
                  "continued_by_CB2_EnterFieldFromQuestLog": 1, "reload_counter": 1}
        reload.update(party_lines("reload", final))
        reload["done"] = 1
        write_log(folder / "reload.log", reload)
    play["done"] = 1
    write_log(folder / "play.log", play)


# ---------------------------------------------------------------------------
# Controls
# ---------------------------------------------------------------------------
def edit_log(folder, phase, **changes):
    """Set keys; None removes one."""
    path = folder / f"{phase}.log"
    values = read_log(path)
    for key, value in changes.items():
        if value is None:
            values.pop(key, None)
        else:
            values[key] = value
    write_log(path, values)


def edit_mon(folder, phase, stage, slot, **change):
    key = f"{stage}_mon{slot}"
    record = bytes.fromhex(read_log(folder / f"{phase}.log")[key])
    edit_log(folder, phase, **{key: edit_record(record, **change).hex()})


def swap_mons(folder, phase, stage):
    log = read_log(folder / f"{phase}.log")
    edit_log(folder, phase, **{f"{stage}_mon0": log[f"{stage}_mon1"], f"{stage}_mon1": log[f"{stage}_mon0"]})


def edit_save_party(folder, slot=1):
    counter, records = run.read_save(folder / "saved.sav")
    records[slot] = edit_record(records[slot], move=1)
    write_save(folder / "saved.sav", records, counter)


def corrupt_save(folder):
    counter, _ = run.read_save(folder / "saved.sav")
    raw = bytearray((folder / "saved.sav").read_bytes())
    # Flip a byte in every copy of SaveBlock1's first sector of the newest slot.
    for index in range(2 * run.SECTORS_PER_SLOT):
        ident, _, signature, found = struct.unpack_from("<HHII", raw, (index + 1) * run.SECTOR - 12)
        if signature == run.SIGNATURE and ident == 1 and found == counter:
            raw[index * run.SECTOR + run.PARTY_OFFSET] ^= 1
    (folder / "saved.sav").write_bytes(raw)


def everywhere(folder, **change):
    """The same alteration to every later record and the save file, so only the expectation can catch it."""
    for stage in PARTY_STAGES_AFTER:
        edit_mon(folder, "play", stage, 1, **change)
    edit_mon(folder, "reload", "reload", 1, **change)
    counter, records = run.read_save(folder / "saved.sav")
    records[1] = edit_record(records[1], **change)
    write_save(folder / "saved.sav", records, counter)


def screen(folder, label, source=None):
    log = read_log(folder / "play.log")
    if source:
        shutil.copy(folder / log[f"shot_{source}"], folder / log[f"shot_{label}"])
    else:
        write_png(folder / log[f"shot_{label}"], 0)


RELOAD_CONTROLS = [
    ("reload log removed", lambda f: (f / "reload.log").unlink(), "no reload log"),
    ("reload unfinished", lambda f: edit_log(f, "reload", done=None), "not complete"),
    ("no Continue hit", lambda f: edit_log(f, "reload", continued_by_CB2_ContinueSavedGame=None,
                                           continued_by_CB2_EnterFieldFromQuestLog=None), "no Continue entry"),
    ("load status empty", lambda f: edit_log(f, "reload", load_status="0"), "save status 0"),
    ("load status removed", lambda f: edit_log(f, "reload", load_status=None), "save status None"),
    ("reload counter differs", lambda f: edit_log(f, "reload", reload_counter="99"), "save counter differs"),
    ("reload party removed", lambda f: edit_log(f, "reload", reload_count=None), "no reload party"),
    ("save file removed", lambda f: (f / "saved.sav").unlink(), "no save file"),
    ("save sector corrupted", corrupt_save, "checksum is wrong"),
    ("save file record altered", edit_save_party, "save file: slot 1"),
    ("reloaded record altered", lambda f: edit_mon(f, "reload", "reload", 1, move=1), "after reload: slot 1"),
    ("reloaded records swapped", lambda f: swap_mons(f, "reload", "reload"), "after reload: slot 0"),
    ("saved record altered", lambda f: edit_mon(f, "play", "saved", 1, move=1), "slot 1 record differs"),
]
REORDER_CONTROLS = [
    ("swap not applied", lambda f: swap_mons(f, "play", "swap2"), "swap 2: slot 0"),
    ("cancel changed order", lambda f: swap_mons(f, "play", "cancel3"), "cancel 3: slot 0"),
    ("cancel altered record", lambda f: edit_mon(f, "play", "cancel6", 1, move=1), "cancel 6: slot 1"),
    ("order lost on close", lambda f: swap_mons(f, "play", "closed"), "after closing"),
]
EVOLVE_CONTROLS = [
    ("neighbour altered", lambda f: edit_mon(f, "play", "after", 0, move=1), "slot 0 record differs"),
]
SAVED_EVOLVE_CONTROLS = [
    ("wrong move everywhere", lambda f: everywhere(f, move=1), "moves"),
    ("wrong species everywhere", lambda f: everywhere(f, species=run.METAPOD), "species"),
    ("wrong PP everywhere", lambda f: everywhere(f, pp=1), "PP"),
]


def controls(rom, case):
    blackout = run.is_blackout_only(rom, case)
    found = []
    if not blackout:
        found += RELOAD_CONTROLS
    if case.startswith("reorder-"):
        return found + REORDER_CONTROLS
    found += EVOLVE_CONTROLS
    if blackout:
        found += [("retail prompt visible", lambda f: screen(f, "stop-late", "delete"), "expected black"),
                  ("reload log added", lambda f: (f / "reload.log").write_text("done=1\n"), "saved or reloaded")]
    else:
        found += SAVED_EVOLVE_CONTROLS
        if case.startswith("evolve-ab-"):
            found.append(("black prompt", lambda f: screen(f, "stop"), "BLACKOUT at stop"))
        found.append(("delete prompt black", lambda f: screen(f, "delete"), "BLACKOUT at delete"))
    return found


# ---------------------------------------------------------------------------
# Evidence controls: Continue record, log framing and manifest
# ---------------------------------------------------------------------------
def key_of(line):
    return line.partition("=")[0]


def relog(folder, phase, change):
    """Rewrite a log's lines; their order matters here."""
    path = folder / f"{phase}.log"
    path.write_text("".join(f"{line}\n" for line in change(path.read_text().splitlines())))


def moved(lines, key, anchor, offset):
    """The key's line, moved to the anchor's position (0) or just past it (1)."""
    line = next(l for l in lines if key_of(l) == key)
    rest = [l for l in lines if l != line]
    at = next(i for i, l in enumerate(rest) if key_of(l) == anchor)
    return rest[:at + offset] + [line] + rest[at + offset:]


def added(lines, anchor, line):
    at = next(i for i, l in enumerate(lines) if key_of(l) == anchor)
    return lines[:at + 1] + [line] + lines[at + 1:]


def valued(lines, key, value):
    return [f"{key}={value}" if key_of(l) == key else l for l in lines]


def without(lines, key):
    return [l for l in lines if key_of(l) != key]


def log_controls(folder, rom, case):
    """(name, phase, change, texts the diagnostic must hold); no texts means accept."""
    found = [
        ("play record after done", "play", lambda l: l + ["extra=1"], (case, "extra record after done")),
        ("play started not first", "play", lambda l: moved(l, "started", "phase", 1), (case, "started=1")),
    ]
    if run.is_blackout_only(rom, case):
        return found
    values = read_log(folder / "reload.log")
    mark = next(key for key in CONTINUE if key in values)
    other = next(key for key in CONTINUE if key != mark)

    def after_party(lines):
        return moved(moved(lines, mark, "reload_mon0", 1), "reload_counter", mark, 1)

    changes = [
        ("Continue false", lambda l: valued(l, mark, 0), f"{mark}=0"),
        ("second Continue false", lambda l: added(l, mark, f"{other}=0"), f"{other}=0"),
        ("Continue missing", lambda l: without(l, mark), f"no Continue entry point ran (no {CONTINUE[0]}"),
        ("Continue repeated", lambda l: added(l, mark, f"{mark}=1"), f"repeated {mark}"),
        ("Continue before load status", lambda l: moved(l, mark, "load_status", 0), f"{mark} is before load_status"),
        ("Continue after counter", lambda l: moved(l, mark, "reload_counter", 1), f"{mark} is after reload_counter"),
        ("Continue after party", after_party, f"{mark} is after reload_count"),
        ("Continue after done", lambda l: moved(l, mark, "done", 1), f"{mark} record after done"),
        ("record after done", lambda l: l + ["extra=1"], "extra record after done"),
        ("done repeated", lambda l: l + ["done=1"], "repeated done"),
        ("done not 1", lambda l: valued(l, "done", 0), "no done=1"),
        ("started not first", lambda l: moved(l, "started", "phase", 1), "started=1"),
        ("started not 1", lambda l: valued(l, "started", 0), "started=1"),
    ]
    found += [(name, "reload", change, (case, text)) for name, change, text in changes]
    found += [
        ("other Continue callback", "reload",
         lambda l: [f"{other}=1" if key_of(x) == mark else x for x in l], ()),
        ("both Continue callbacks", "reload", lambda l: added(l, mark, f"{other}=1"), ()),
    ]
    return found


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def write_manifest(out, manifest):
    (out / "manifest.json").write_text(json.dumps(manifest))


def synthetic_manifest(out, roms, cases):
    files = {p.relative_to(out).as_posix(): digest(p) for rom in roms for p in sorted((out / rom).rglob("*"))
             if p.is_file()}
    write_manifest(out, {"roms": roms, "cases": cases, "files": files})


def refusal(folder):
    """Why the manifest check refused the folder, or None if it accepted it."""
    try:
        run.verify_manifest(folder)
    except SystemExit as error:
        return str(error.code)
    except Exception as error:  # what the command line would show as a traceback
        return f"Traceback: {error!r}"
    return None


def cli(folder, *extra):
    return subprocess.run([sys.executable, "-B", str(Path(run.__file__)), "--replay", str(folder), *extra],
                          capture_output=True, text=True)


def evidence_controls(source, temp, roms, cases):
    passed, failures = 0, []

    def check(name, ok, got):
        nonlocal passed
        if ok:
            passed += 1
        else:
            failures.append(f"[{name}]: {got}")

    def rejected(name, got, texts):
        check(name, got is not None and "Traceback" not in got and all(t in got for t in texts),
              "accepted" if got is None else got)

    # Logs, judged on copies of each case.
    for rom in roms:
        for case in cases:
            original, copy = source / rom / case, temp / "copy"

            def fresh():
                shutil.rmtree(copy, ignore_errors=True)
                shutil.copytree(original, copy)

            for name, phase, change, texts in log_controls(original, rom, case):
                fresh()
                relog(copy, phase, change)
                ok, detail = run.judge(copy, rom, case)
                if texts:
                    rejected(f"{rom} {case} {name}", None if ok else detail, texts)
                else:
                    check(f"{rom} {case} {name}", ok, detail)
            for label in SHOTS[case]:
                fresh()
                relog(copy, "play", lambda l: without(l, f"shot_{label}"))
                ok, detail = run.judge(copy, rom, case)
                rejected(f"{rom} {case} no shot_{label} record", None if ok else detail, ("missing", label))

    # The manifest, on one copy of the whole folder that is restored after each control.
    out = temp / "evidence"
    shutil.copytree(source, out, ignore=shutil.ignore_patterns("mgba"))
    original = (out / "manifest.json").read_bytes()
    manifest = json.loads(original)
    files = manifest["files"]

    def with_manifest(name, value, texts):
        write_manifest(out, value)
        rejected(name, refusal(out), texts)
        (out / "manifest.json").write_bytes(original)

    check("intact manifest", refusal(out) is None, refusal(out))
    for rom in roms:
        for case in cases:
            write_manifest(out, dict(manifest, roms=[rom], cases=[case]))
            check(f"subset {rom} {case}", refusal(out) is None, refusal(out))
    (out / "manifest.json").write_bytes(original)

    with_manifest("empty manifest", {"roms": [], "cases": [], "files": {}}, ("roms", "cases", "files"))
    with_manifest("empty object", {}, ("roms", "cases", "files"))
    with_manifest("not an object", [], ("not an object",))
    for key, unknown in (("roms", "pokeruby"), ("cases", "trade")):
        chosen = manifest[key]
        with_manifest(f"empty {key}", dict(manifest, **{key: []}), (f"{key} is not a nonempty list",))
        with_manifest(f"repeated {key}", dict(manifest, **{key: chosen + chosen[:1]}),
                      (f"{key}: repeated {chosen[0]}",))
        with_manifest(f"unsupported {key}", dict(manifest, **{key: chosen + [unknown]}),
                      (f"{key}: unsupported {unknown}",))
        with_manifest(f"{key} not names", dict(manifest, **{key: [{}]}), (f"{key} is not a nonempty list",))
        with_manifest(f"{key} missing", {k: v for k, v in manifest.items() if k != key},
                      (f"{key} is not a nonempty list",))
    with_manifest("empty files", dict(manifest, files={}), ("files is not a nonempty object",))
    with_manifest("files is a list", dict(manifest, files=list(files)), ("files is not a nonempty object",))

    required = []
    for rom in roms:
        for case in cases:
            folder = f"{rom}/{case}"
            names = ["play.log"] + ([] if run.is_blackout_only(rom, case) else ["reload.log", "saved.sav"])
            values = read_log(source / rom / case / "play.log")
            shots = {label: values[f"shot_{label}"] for label in SHOTS[case]}
            required += [(folder, name) for name in names + list(shots.values())]
            # A screenshot record removed from the log, with the manifest brought up to date.
            log = out / folder / "play.log"
            kept = log.read_bytes()
            for label in shots:
                relog(out / folder, "play", lambda l: without(l, f"shot_{label}"))
                with_manifest(f"{folder} unrecorded {label}",
                              dict(manifest, files=dict(files, **{f"{folder}/play.log": digest(log)})),
                              (folder, f"no shot_{label} record"))
                log.write_bytes(kept)

    unused = next(name for name in files if name.endswith(".lua")) if any(n.endswith(".lua") for n in files) else None
    for folder, name in required + ([tuple(unused.rsplit("/", 1))] if unused else []):
        full = f"{folder}/{name}"
        path = out / full
        kept = path.read_bytes()
        if (folder, name) in required:
            with_manifest(f"{full} omitted", dict(manifest, files={k: v for k, v in files.items() if k != full}),
                          (folder, f"no entry for {name}"))
        path.unlink()
        rejected(f"{full} missing", refusal(out), (f"{full}: listed file is missing",))
        path.write_bytes(kept + b"x")
        rejected(f"{full} altered", refusal(out), (f"{full}: checksum mismatch",))
        path.write_bytes(kept)

    # The command line: exit status and no traceback.
    def command(name, result, ok, text):
        output = result.stdout + result.stderr
        check(f"command line, {name}", (result.returncode == 0) == ok and "Traceback" not in output and text in output,
              f"exit {result.returncode}: {output.strip()[-300:]}")

    total = len(roms) * len(cases)
    command("intact", cli(out), True, f"{total}/{total} passed")
    command("repeated --roms", cli(out, "--roms", roms[0], roms[0]), False, "--roms repeats a selection")
    command("repeated --cases", cli(out, "--cases", cases[0], cases[0]), False, "--cases repeats a selection")
    write_manifest(out, {"roms": [], "cases": [], "files": {}})
    command("empty manifest", cli(out), False, "not a nonempty")
    write_manifest(out, dict(manifest, files={k: v for k, v in files.items() if k != "/".join(required[0])}))
    command("omitted entry", cli(out), False, "no entry for")
    (out / "manifest.json").write_text("{")
    command("broken JSON", cli(out), False, "manifest: cannot check")
    (out / "manifest.json").unlink()
    command("no manifest", cli(out), False, "manifest: cannot check")
    return passed, failures


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--out", type=Path, help="a finished run.py output folder")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as temp:
        temp = Path(temp)
        if args.out:
            source = args.out.resolve()
            manifest = run.verify_manifest(source)
            roms, cases = manifest["roms"], manifest["cases"]
        else:
            source, roms, cases = temp / "synthetic", list(run.ROMS), list(run.CASES)
            for rom in roms:
                for case in cases:
                    synthetic_case(source / rom / case, rom, case)
            synthetic_manifest(source, roms, cases)
        failures, passed = [], 0
        for rom in roms:
            for case in cases:
                original = source / rom / case
                ok, detail = run.judge(original, rom, case)
                if not ok:
                    failures.append(f"{rom} {case}: unchanged copy rejected: {detail}")
                    continue
                passed += 1
                for name, change, reason in controls(rom, case):
                    copy = temp / "copy"
                    shutil.rmtree(copy, ignore_errors=True)
                    shutil.copytree(original, copy)
                    change(copy)
                    ok, detail = run.judge(copy, rom, case)
                    if ok or reason not in detail:
                        failures.append(f"{rom} {case} [{name}]: {'accepted' if ok else detail}")
                    else:
                        passed += 1

        # The manifest itself: one altered byte in a listed file.
        if args.out:
            copy = temp / "manifest-copy"
            shutil.copytree(source, copy, ignore=shutil.ignore_patterns("mgba"))
            name = next(iter(json.loads((copy / "manifest.json").read_text())["files"]))
            (copy / name).write_bytes((copy / name).read_bytes() + b"x")
            try:
                run.verify_manifest(copy)
                failures.append("manifest: altered file accepted")
            except SystemExit:
                passed += 1
        new_passed, new_failures = evidence_controls(source, temp, roms, cases)
    for line in failures + new_failures:
        print("FAIL", line)
    print(f"{passed} controls passed, {len(failures)} failed")
    print(f"{new_passed} evidence controls passed, {len(new_failures)} failed")
    sys.exit(bool(failures or new_failures))


if __name__ == "__main__":
    main()
