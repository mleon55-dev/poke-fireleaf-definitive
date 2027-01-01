#!/usr/bin/env python3
"""Controls for the pinned FL2 replay and for the shared wild-log validation.

    python tests/disobedience/test_archive_controls.py --archive ARCHIVE/fl2 \\
        --shared ARCHIVE/fireleaf-shared/e292a9818 --out build/disobedience-controls/NAME

No emulator is started, nothing is built and no stub is assembled. The archive
and shared build are only read: every edit is made to a copy under --out, which
must not exist yet.

origin    each manifest entry agrees with the coordinator checksums and build records
checkout  the manifest keeps its bytes through a CRLF-converting clone
pinned    verified replays of swapped, wrong-case, missing or altered evidence and
          of replacement manifests must be rejected before anything is judged
order     unpinned: a follow-up log whose end|0 follows "started" must fail
wild      unpinned: edited wild-battle records must fail their case and what is
          compared with it, and nothing else
live      the same edits through run.py's live runner, with a stand-in process in
          place of mGBA, which must also leave qt.ini as it was
"""
import argparse
import contextlib
import hashlib
import io
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import followup as f
import replay_archive as r

wild = r.wild
GAMES = tuple(r.WILD)
NOT_JUDGED = ("expanded", "wild-verdicts.json", "manifest.json")
# One case of each family for the evidence swaps, and the case a wrong-case log comes from.
FOLLOWUP_CASE, FOLLOWUP_OTHER = "stomp", "twister"
WILD_CASE, WILD_OTHER = "obey-overheat", "loaf"

results, problems = {}, []


def check(group, label, condition, why=""):
    results.setdefault(group, [0, 0])
    results[group][0] += bool(condition)
    results[group][1] += 1
    print(f"{group} {label}: {'as intended' if condition else 'CONTROL FAIL'}", flush=True)
    if not condition:
        problems.append(f"{group} {label}: {why}")


def followup_log(game, kind, case):
    run = r.FOLLOWUP[game][case in r.RERUN]
    return f"fl2/{run}/work/runs/{kind}-{game}-{case}/run.log"


def wild_log(game, kind, case):
    return f"fl2/{r.WILD[game]}/work/{kind}-{case}/run.log"


class Mirror:
    """A copy of what a replay reads, which the controls may edit."""

    def __init__(self, args):
        self.root = args.out / "mirror"
        self.archive, self.shared = self.root / "fl2", self.root / "shared"
        sources = r.inventory(args.archive, args.shared)
        # The replay also lists the runs folder that holds the logs a rerun replaced.
        for game, (base, _) in r.FOLLOWUP.items():
            for kind in r.KINDS:
                for case in r.RERUN:
                    name = f"fl2/{base}/work/runs/{kind}-{game}-{case}/run.log"
                    sources[name] = ("-", args.archive / name.removeprefix("fl2/"))
        roms = {}
        # Shared files first: the wild case folders' ROM copies link to the mirror's.
        for name, (_, source) in sorted(sources.items(), key=lambda item: item[0].startswith("fl2/")):
            target = self.path(name)
            target.parent.mkdir(parents=True, exist_ok=True)
            if source.suffix == ".gba":
                digest = r.sha256(source)
                if digest in roms:
                    os.link(roms[digest], target)  # a link within the mirror, never to the archive
                    continue
                roms[digest] = target
            shutil.copyfile(source, target)

    def path(self, name):
        if name.startswith(r.SHARED_NAME + "/"):
            return self.shared / name.removeprefix(r.SHARED_NAME + "/")
        return self.root / name

    def read(self, name):
        return self.path(name).read_bytes()

    def lines(self, name):
        return self.read(name).decode(errors="replace").splitlines()

    @contextlib.contextmanager
    def edited(self, changes):
        """changes: {manifest name: new bytes, or None to remove it}. Restored afterwards."""
        saved = {name: self.read(name) for name in changes}

        def put(values):
            for name, data in values.items():
                path = self.path(name)
                path.unlink(missing_ok=True)  # never write through a link
                if data is not None:
                    path.write_bytes(data)

        put(changes)
        try:
            yield
        finally:
            put(saved)


def replay(args, mirror, label, *flags):
    out = args.out / "replays" / label
    command = [sys.executable, "-B", str(f.HERE / "replay_archive.py"), "--archive", str(mirror.archive),
               "--shared", str(mirror.shared), "--out", str(out), "--msys", args.msys, *flags]
    done = subprocess.run(command, capture_output=True, text=True)
    output = done.stdout + done.stderr
    if out.is_dir():
        (out / "console.log").write_text(output)
    return done.returncode, output, out


def rejected(args, mirror, group, label, wanted, *flags):
    """A verified replay that must stop before judging, naming each text in wanted."""
    code, output, out = replay(args, mirror, f"{group}-{label}", *flags)
    missing = [text for text in wanted if text not in output]
    judged = [name for name in NOT_JUDGED if (out / name).exists()]
    check(group, label, code == 1 and "nothing was judged" in output and not missing and not judged
          and "VERDICT" not in output and "Traceback" not in output,
          f"exit {code}, missing {missing[:3]}, judged {judged}: {output[-600:]}")


# ---------------------------------------------------------------------------
def origin_controls(args):
    """The tracked manifest against records that were not made from it."""
    entries = {name: digest for digest, name, _ in
               (line.split("  ") for line in r.MANIFEST.read_text().splitlines())}
    built = json.loads((args.shared / "result.json").read_text(encoding="utf-8"))["artifacts"]
    runs = {run for pair in r.FOLLOWUP.values() for run in pair} | set(r.WILD.values())
    for run in sorted(runs):
        listed = json.loads((args.coordinator / f"fl2-{run}.sha256.json").read_text())
        recorded = json.loads((args.archive / run / "result.json").read_text(encoding="utf-8"))["artifacts"]
        bad = [name for name, digest in entries.items()
               if name.startswith(f"fl2/{run}/") and listed.get(name.removeprefix(f"fl2/{run}/")) != digest]
        bad += [key for key, value in recorded.items()
                if value["sha256"] != listed.get(key.removeprefix("{outdir}/"))
                or value["sha256"] != entries.get(f"{r.SHARED_NAME}/roms/{Path(key).name}")]
        count = sum(name.startswith(f"fl2/{run}/") for name in entries)
        check("origin", f"{run} ({count} entries)", count and not bad, f"differ: {bad[:3]}")
    bad = [name for name, value in built.items()
           if value["sha256"] != entries.get(f"{r.SHARED_NAME}/roms/{name}")]
    check("origin", f"shared build ({len(built)} ROM and ELF files)", not bad, f"differ: {bad[:3]}")


def checkout_controls(args):
    """A clone with core.autocrlf=true, with and without tests/disobedience/.gitattributes."""
    def git(*words, cwd):
        subprocess.run(["git", "-c", "core.autocrlf=true", "-c", "user.name=control",
                        "-c", "user.email=control@example.invalid", *words], cwd=cwd, check=True,
                       capture_output=True)

    relative = Path("tests") / "disobedience"
    for label, attributes in (("kept", True), ("converted-without-attributes", False)):
        source, clone = args.out / f"checkout-{label}", args.out / f"clone-{label}"
        (source / relative).mkdir(parents=True)
        shutil.copyfile(r.MANIFEST, source / relative / r.MANIFEST.name)
        if attributes:
            shutil.copyfile(f.HERE / ".gitattributes", source / relative / ".gitattributes")
        git("init", "-q", cwd=source)
        git("add", ".", cwd=source)
        git("commit", "-q", "-m", "manifest", cwd=source)
        git("clone", "-q", str(source), str(clone), cwd=args.out)
        same = r.sha256(clone / relative / r.MANIFEST.name) == r.MANIFEST_SHA256
        check("checkout", label, same is attributes, f"manifest bytes kept: {same}")


def pinned_controls(args, mirror):
    code, output, _ = replay(args, mirror, "pinned-intact")
    check("pinned", "intact-mirror", code == 0 and "VERIFIED: " in output and "total 404/404" in output
          and "wild replayed lines equal to the live run's: 124/124" in output, f"exit {code}: {output[-900:]}")

    def copied(label, source, slot, check_name=None):
        """slot's log replaced by source's: rejected, and reported as source's."""
        with mirror.edited({slot: mirror.read(source)}):
            rejected(args, mirror, "pinned", check_name or label,
                     [f"EVIDENCE FAIL: {slot} [", f"it is the recorded {source} ["])

    for family, log, case, other in (("followup", followup_log, FOLLOWUP_CASE, FOLLOWUP_OTHER),
                                     ("wild", wild_log, WILD_CASE, WILD_OTHER)):
        for kind in r.KINDS:
            for source, slot in (GAMES, GAMES[::-1]):
                copied(f"{family}-{slot}-{kind}-gets-{source}", log(source, kind, case), log(slot, kind, case))
        for game in GAMES:
            for source, slot in (r.KINDS, r.KINDS[::-1]):
                copied(f"{family}-{game}-{slot}-gets-{source}", log(game, source, case), log(game, slot, case))
            for kind in r.KINDS:
                copied(f"{family}-{game}-{kind}-wrong-case", log(game, kind, other), log(game, kind, case))

    # Wild logs name no game: exchanged between the games, the verdict lines do not change.
    one_case = {kind: [(wild_log("firered", kind, "ref-tackle"), wild_log("leafgreen", kind, "ref-tackle"))]
                for kind in r.KINDS}
    every = [(wild_log("firered", kind, case), wild_log("leafgreen", kind, case))
             for kind in r.KINDS for case in wild.CASES]
    for label, pairs in (("ref-tackle-stock", one_case["stock"]), ("ref-tackle-fixed", one_case["fixed"]),
                         ("all-wild", every)):
        changes = {}
        for one, two in pairs:
            changes[one], changes[two] = mirror.read(two), mirror.read(one)
        with mirror.edited(changes):
            code, output, out = replay(args, mirror, f"pinned-exchange-{label}-unpinned", "--unpinned")
            saved = json.loads((out / "wild-verdicts.json").read_text())
            same = sum(v["same_as_live"] and not v["problems"] for v in saved.values())
            check("pinned", f"exchange-{label}-same-verdict-text-unpinned",
                  code == 0 and "UNPINNED" in output and same == len(saved) == 124
                  and all(mirror.read(one) != mirror.read(two) for one, two in pairs),
                  f"exit {code}, {same} lines unchanged")
            rejected(args, mirror, "pinned", f"exchange-{label}",
                     [f"EVIDENCE FAIL: {slot} [" for pair in pairs for slot in pair]
                     + [f"it is the recorded {name} [" for pair in pairs for name in pair])

    rom = r.roms_of("firered")["fixed"]
    evidence = {
        "shared-rom": f"{r.SHARED_NAME}/roms/{rom}.gba",
        "shared-elf": f"{r.SHARED_NAME}/roms/{rom}.elf",
        "shared-record": f"{r.SHARED_NAME}/result.json",
        "plan": "fl2/run-002/plan.json",
        "run-record": "fl2/run-003/result.json",
        "source-patch": "fl2/run-006/source.patch",
        "live-lines": "fl2/run-007/step-matrix.log",
        "live-verdicts": "fl2/run-002/work/verdicts-firered.json",
        "followup-log": followup_log("leafgreen", "fixed", "ref-stomp"),
        "rerun-log": followup_log("firered", "stock", r.RERUN[0]),
        "wild-log": wild_log("leafgreen", "stock", "loaf"),
        "wild-rom-copy": f"fl2/run-006/work/fixed-nap/{rom}.gba",
    }
    for label, name in evidence.items():
        data = bytearray(mirror.read(name) or b"\0")
        data[-1] ^= 1
        for what, value in (("altered", bytes(data)), ("missing", None)):
            wanted = "does not match the manifest" if what == "altered" else "is missing"
            with mirror.edited({name: value}):
                # A missing record is reported before anything reads it.
                rejected(args, mirror, "pinned", f"{what}-{label}", [f"EVIDENCE FAIL: {name} [", wanted])

    pinned = r.MANIFEST.read_bytes()
    slot, source = wild_log("firered", "stock", WILD_CASE), wild_log("leafgreen", "stock", WILD_CASE)
    swapped = mirror.read(source)
    agreeing = re.sub(rb"(?m)^[0-9a-f]{64}(?=  " + re.escape(slot.encode()) + rb"  )",
                      hashlib.sha256(swapped).hexdigest().encode(), pinned)
    lists = {"made-from-swapped-files": agreeing, "one-line-removed": b"".join(pinned.splitlines(True)[1:]),
             "line-endings-converted": pinned.replace(b"\n", b"\r\n"), "missing": None, "exact-copy": pinned}
    for label, data in lists.items():
        path = args.out / f"manifest-{label}.sha256"
        if data is not None:
            path.write_bytes(data)
        changes = {slot: swapped} if label == "made-from-swapped-files" else {}
        with mirror.edited(changes):
            if label == "exact-copy":
                code, output, _ = replay(args, mirror, f"pinned-manifest-{label}", "--manifest", str(path))
                check("pinned", f"manifest-{label}-accepted", code == 0 and "total 404/404" in output,
                      output[-600:])
                continue
            reason = "cannot read the manifest" if data is None else "is not the pinned manifest"
            rejected(args, mirror, "pinned", f"manifest-{label}", [reason], "--manifest", str(path))
    code, output, _ = replay(args, mirror, "pinned-both-modes", "--unpinned", "--manifest", str(r.MANIFEST))
    check("pinned", "manifest-with-unpinned", code == 2 and "not allowed with" in output, output[-300:])


# ---------------------------------------------------------------------------
def order_controls(args, mirror):
    """end|0 moved directly after "started": values and marker order stay valid."""
    for game in GAMES:
        for kind in r.KINDS:
            name = followup_log(game, kind, FOLLOWUP_CASE)
            lines = mirror.lines(name)
            end = lines.index("end|0")
            moved = [lines[0], lines[end], *lines[1:end], *lines[end + 1:]]
            with mirror.edited({name: ("\n".join(moved) + "\n").encode()}):
                code, output, out = replay(args, mirror, f"order-{game}-{kind}", "--unpinned")
            failing, own, others = set(), "", {}
            for other in GAMES:
                saved = json.loads((out / "expanded" / f"verdicts-{other}.json").read_text())
                others[other] = saved
                failing |= {(other, key) for key, v in saved.items() if v["problems"]}
            wanted = {(game, f"{kind} {FOLLOWUP_CASE}")}
            if kind == "stock":
                wanted.add((game, f"fixed {FOLLOWUP_CASE}"))
            own = " ".join(others[game][f"{kind} {FOLLOWUP_CASE}"]["problems"])
            blocked = kind != "stock" or f"comparison with stock-{game}-{FOLLOWUP_CASE} could not run" in \
                " ".join(others[game][f"fixed {FOLLOWUP_CASE}"]["problems"])
            check("order", f"{game}-{kind}-end-after-started",
                  code == 1 and failing == wanted and blocked
                  and f"{kind}-{game}-{FOLLOWUP_CASE} line 2: end is not immediately before finished" in own
                  and f"total {404 - len(wanted)}/404" in output,
                  f"exit {code}, failing {sorted(failing)}: {own[:300]}")


def position(lines, kind):
    return next(i for i, line in enumerate(lines) if line.split("|")[0] == kind)


def move_end(lines, after_kind):
    """end|4 moved to directly after the first record of after_kind."""
    end = lines.pop(position(lines, "end"))
    lines.insert(position(lines, after_kind) + 1, end)
    return lines


def duplicate(lines, kind):
    at = position(lines, kind)
    return lines[:at + 1] + lines[at:]


def set_field(lines, kind, index, value):
    at = position(lines, kind)
    parts = lines[at].split("|")
    parts[index] = value
    lines[at] = "|".join(parts)
    return lines


# name: (edit of a wild log's lines, what the verdict of the edited log must say)
EDITS = {
    "done-zero": (lambda s: set_field(s, "done", 1, "0"), "done|0, wanted done|1"),
    "two-done": (lambda s: duplicate(s, "done"), "2 done records, wanted 1"),
    "two-after": (lambda s: duplicate(s, "after"), "2 after records, wanted 1"),
    "end-before-battle": (lambda s: move_end(s, "started"), "started, after, end and done are out of order"),
    "end-after-result": (lambda s: move_end(s, "after"), "end is not immediately before done"),
    "nonnumeric-after": (lambda s: set_field(s, "after", 1, "x"),
                         "after record has a field that is not a number"),
}
# Runs whose log is edited: one that others are compared with, and one that nothing is.
TARGETS = (("stock", "ref-tackle"), ("fixed", "overheat-tackle"))


def expected(kind, case, cases):
    """The runs that must fail when this run's log cannot be used."""
    dependents = {("fixed", name) for name in cases
                  if kind == "stock" and case in (name, wild.LEAKS.get(name, (None,))[0])}
    return {(kind, case)} | dependents


def wild_controls(args, mirror):
    for game in GAMES:
        for kind, case in TARGETS:
            for edit, (change, reason) in EDITS.items():
                name = wild_log(game, kind, case)
                data = ("\r\n".join(change(mirror.lines(name))) + "\r\n").encode()
                with mirror.edited({name: data}):
                    code, output, out = replay(args, mirror, f"wild-{game}-{kind}-{case}-{edit}", "--unpinned")
                saved = json.loads((out / "wild-verdicts.json").read_text())
                failing = {label for label, v in saved.items() if v["problems"]}
                wanted = expected(kind, case, wild.CASES)
                labels = {f"{k}-{game}-{n}" for k, n in wanted}
                own = " ".join(saved[f"{kind}-{game}-{case}"]["problems"])
                blocked = all(f"comparison with stock-{game}-{case} could not run" in
                              " ".join(saved[f"{k}-{game}-{n}"]["problems"]) for k, n in wanted - {(kind, case)})
                check("wild", f"{game}-{kind}-{case}-{edit}",
                      code == 1 and len(saved) == 124 and failing == labels and blocked
                      and f"{kind}-{game}-{case}" in own and reason in own
                      and f"total {404 - len(labels)}/404" in output and "Traceback" not in output,
                      f"exit {code}, failing {sorted(failing)}, wanted {sorted(labels)}: {own[:300]}")


# A stand-in for mGBA: writes the log it is given, if any, and then waits to be ended.
STAND_IN = """
import os, sys, time
log, source = sys.argv[1], sys.argv[2]
if source != "-":
    with open(source, "rb") as stream:
        data = stream.read()
    with open(log + ".part", "wb") as stream:
        stream.write(data)
    os.replace(log + ".part", log)
    time.sleep(600)
"""
SETTINGS = b"[General]\r\nlanguage=\xff\r\n"  # not UTF-8, CRLF: only a byte copy restores it
LIVE_CASES = ("ref-tackle", "overheat-tackle", "loaf")


def live_run(args, mirror, game, label, target, source, launch_error=False):
    """run.py's main() on LIVE_CASES. Each stand-in writes its run's archived log,
    except the target's, which gets source (a path, or "-" to write nothing)."""
    folder = args.out / "live" / label
    (folder / "mgba").mkdir(parents=True)
    settings = folder / "mgba" / "qt.ini"
    settings.write_bytes(SETTINGS)
    started, unrestored = [], []

    def popen(command):
        run = Path(command[-1]).parent.name  # <build>-<case>
        if launch_error and run == "-".join(target):
            raise OSError("stand-in launch failure")
        kind, case = run.split("-", 1)
        written = source if (kind, case) == target else str(mirror.path(wild_log(game, kind, case)))
        if b"autorun" not in settings.read_bytes().lower():
            unrestored.append(f"{run}: started without its own settings")
        process = subprocess.Popen([sys.executable, "-I", "-c", STAND_IN,
                                    str(Path(command[-1]).parent / "run.log"), written])
        started.append(process)
        return process

    roms = {kind: str(mirror.shared / "roms" / rom) for kind, rom in r.roms_of(game).items()}
    argv = ["run.py", "--mgba", str(folder / "mgba" / "mGBA.exe"), "--msys", args.msys,
            "--workdir", str(folder / "work"), "--stock", roms["stock"], "--fixed", roms["fixed"],
            "--scenarios", *LIVE_CASES, "--timeout", "60"]
    saved = wild.subprocess, wild.build_stub, sys.argv
    output, code = io.StringIO(), None
    try:
        wild.subprocess = SimpleNamespace(Popen=popen, run=subprocess.run)
        wild.build_stub = lambda *_: [0]  # no stub is assembled
        sys.argv = argv
        with contextlib.redirect_stdout(output):
            wild.main()
    except SystemExit as stop:
        code = stop.code
    finally:
        wild.subprocess, wild.build_stub, sys.argv = saved
        for process in started:
            if process.poll() is None:
                unrestored.append("a stand-in process was left running")
                process.kill()
                process.wait()
    if settings.read_bytes() != SETTINGS:
        unrestored.append("qt.ini was not restored")
    (folder / "console.log").write_text(output.getvalue())
    for copy in (folder / "work").glob("*/*.gba"):
        copy.unlink()  # this control's own ROM copies
    lines = {(m[2], m[1]): m for m in
             re.finditer(r"^(\S+)\s+(stock|fixed)\s.*?  (PASS|FAIL)(?:: (.*))?$", output.getvalue(), re.M)}
    return code, output.getvalue(), lines, unrestored


def live_controls(args, mirror):
    ran = {(kind, case) for kind in r.KINDS for case in LIVE_CASES}
    for game in GAMES:
        recorded = set((args.archive / r.WILD[game] / "step-matrix.log").read_text(errors="replace").splitlines())
        intact = str(mirror.path(wild_log(game, "stock", "loaf")))
        code, output, lines, faults = live_run(args, mirror, game, f"{game}-intact", ("stock", "loaf"), intact)
        check("live", f"{game}-intact",
              code == 0 and not faults and set(lines) == ran
              and all(m[0].rstrip() in recorded for m in lines.values()),
              f"exit {code}, {faults}: {output[-600:]}")
        for kind, case in TARGETS:
            for edit in (*EDITS, "no-log", "launch-fails"):
                label = f"{game}-{kind}-{case}-{edit}"
                source = "-"
                if edit in EDITS:
                    change, reason = EDITS[edit]
                    source = args.out / f"live-{label}.log"
                    source.write_bytes(("\r\n".join(change(mirror.lines(wild_log(game, kind, case))))
                                        + "\r\n").encode())
                    reason = [f"{kind}-{case}", reason]
                elif edit == "no-log":
                    reason = [f"{kind}-{case}: missing log"]
                else:
                    reason = ["stand-in launch failure"]
                code, output, lines, faults = live_run(args, mirror, game, label, (kind, case), str(source),
                                                       launch_error=edit == "launch-fails")
                wanted = expected(kind, case, LIVE_CASES)
                failing = {key for key, m in lines.items() if m[3] == "FAIL"}
                own = lines[kind, case][4] or "" if (kind, case) in lines else ""
                blocked = all(f"comparison with stock-{case} could not run" in (lines[key][4] or "")
                              for key in wanted - {(kind, case)} if key in lines)
                check("live", label,
                      code == 1 and not faults and set(lines) == ran and failing == wanted and blocked
                      and all(text in own for text in reason),
                      f"exit {code}, {faults}, failing {sorted(failing)}, wanted {sorted(wanted)}: {own[:300]}")


# ---------------------------------------------------------------------------
GROUPS = ("origin", "checkout", "pinned", "order", "wild", "live")


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--archive", type=Path, required=True, help="the fl2 archive folder")
    parser.add_argument("--shared", type=Path, required=True, help="the shared build with roms/")
    parser.add_argument("--coordinator", type=Path, help="default: the coordinator folder beside the archive")
    parser.add_argument("--out", type=Path, required=True, help="new folder for the copies and results")
    parser.add_argument("--msys", default=r"C:\msys64")
    parser.add_argument("--groups", nargs="+", default=list(GROUPS), choices=GROUPS)
    args = parser.parse_args()
    args.archive, args.shared, args.out = args.archive.resolve(), args.shared.resolve(), args.out.resolve()
    args.coordinator = (args.coordinator or args.archive.parent / "coordinator").resolve()
    if any(args.out.is_relative_to(root) for root in (args.archive, args.shared)):
        sys.exit("--out must be outside the archive")
    try:
        args.out.mkdir(parents=True)
    except FileExistsError:
        sys.exit(f"{args.out} exists; give a new folder")

    before = r.snapshot([args.archive, args.shared, args.coordinator])
    mirror = Mirror(args) if set(args.groups) - {"origin", "checkout"} else None
    for group in GROUPS:
        if group not in args.groups:
            continue
        if group == "origin":
            origin_controls(args)
        elif group == "checkout":
            checkout_controls(args)
        else:
            {"pinned": pinned_controls, "order": order_controls, "wild": wild_controls,
             "live": live_controls}[group](args, mirror)
    after = r.snapshot([args.archive, args.shared, args.coordinator])
    changed = sorted(k for k in before.keys() | after.keys() if before.get(k) != after.get(k))
    if changed:
        problems.append(f"archive files changed: {changed[:5]}")
    for group, (passed, total) in results.items():
        print(f"{group}: {passed}/{total} as intended")
    print(f"total {sum(p for p, _ in results.values())}/{sum(t for _, t in results.values())}; "
          f"{len(before)} archive, ROM and coordinator files hashed, {len(changed)} changed")
    for problem in problems:
        print("PROBLEM", problem)
    print("OK" if not problems else f"{len(problems)} problems")
    sys.exit(1 if problems else 0)


if __name__ == "__main__":
    main()
