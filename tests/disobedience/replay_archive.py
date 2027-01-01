#!/usr/bin/env python3
"""Replay the FL2 disobedience archive offline: 280 follow-up and 124 wild-battle results.

    python tests/disobedience/replay_archive.py --archive ARCHIVE/fl2 \
        --shared ARCHIVE/fireleaf-shared/e292a9818 --out build/disobedience-replay/NAME

A replay is verified unless --unpinned is given: before anything is judged,
every file it reads (the run logs and records, the ROM copies and the shared
ROM and ELF pairs) must match fl2-archive.sha256, which ties each one to its
run, game, build and case. That manifest is itself pinned by MANIFEST_SHA256;
--manifest names a copy of it, not a replacement. --unpinned replays fresh
output or deliberately edited logs, says so, and is not evidence about the
archive.

No emulator is started, nothing is built and no stub is assembled. The archive
and the shared ROMs are only read; every file under them is hashed before and
after. --out must not exist yet. It receives the combined follow-up logs
(expanded/), the verdicts, a manifest of which archived log each one is and the
hashes.

Follow-up: run-002 (FireRed) and run-003 (LeafGreen), with both builds' logs of
link-double-twister and ref-double-revenge-dig taken from run-004 and run-005.
followup.py --replay judges them.

Wild battles: run-006 and run-007, judged by run.py's verdict(), which the live
runner uses too. Its logs record no case name ("started|1"), so a case is
identified by its folder, and the build by the ROM copy in that folder; only the
manifest ties a wild log to its game. Each replayed line must also equal the one
the live run printed (step-matrix.log).

A retail pass includes reproducing the documented leak where there is one.
"""
import argparse
import hashlib
import importlib.util
import json
import re
import shutil
import subprocess
import sys
from pathlib import Path

import followup as f

spec = importlib.util.spec_from_file_location("disobedience_wild", f.HERE / "run.py")
wild = importlib.util.module_from_spec(spec)
spec.loader.exec_module(wild)

FOLLOWUP = {"firered": ("run-002", "run-004"), "leafgreen": ("run-003", "run-005")}
RERUN = ("link-double-twister", "ref-double-revenge-dig")
WILD = {"firered": "run-006", "leafgreen": "run-007"}
KINDS = ("stock", "fixed")
MANIFEST = f.HERE / "fl2-archive.sha256"
MANIFEST_SHA256 = "1069332e9a15fd2bceddef61a047f159ea88957cbedac1c78cc3c6b7e4a8e57b"
SHARED_NAME = "fireleaf-shared/e292a9818"  # the shared build, as the manifest names it
METADATA = ("plan.json", "result.json", "source.patch", "step-matrix.log")


def sha256(path):
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def snapshot(roots):
    return {path.as_posix(): sha256(path) for root in roots
            for path in sorted(root.rglob("*")) if path.is_file()}


def roms_of(game):
    return dict(zip(KINDS, f.GAMES[game]))


def inventory(archive, shared):
    """{manifest name: (binding, path)} of every file a replay reads. The binding
    is run,game,build,case, with "-" where a file belongs to no single one."""
    files = {}

    def add(root, prefix, relative, *binding):
        files[f"{prefix}/{relative}"] = (",".join(binding), root / relative)

    for game, (base, again) in FOLLOWUP.items():
        for run in (base, again):
            for name in METADATA:
                add(archive, "fl2", f"{run}/{name}", run, game, "-", "-")
        add(archive, "fl2", f"{base}/work/verdicts-{game}.json", base, game, "-", "-")
        for kind in KINDS:
            for case in f.CASES:
                run = again if case in RERUN else base
                add(archive, "fl2", f"{run}/work/runs/{kind}-{game}-{case}/run.log", run, game, kind, case)
    for game, run in WILD.items():
        for name in METADATA:
            add(archive, "fl2", f"{run}/{name}", run, game, "-", "-")
        for kind, rom in roms_of(game).items():
            for case in wild.CASES:
                for name in ("run.log", f"{rom}.gba"):
                    add(archive, "fl2", f"{run}/work/{kind}-{case}/{name}", run, game, kind, case)
    add(shared, SHARED_NAME, "result.json", "-", "-", "-", "-")
    for game in FOLLOWUP:
        for kind, rom in roms_of(game).items():
            for suffix in (".gba", ".elf"):
                add(shared, SHARED_NAME, f"roms/{rom}{suffix}", "-", game, kind, "-")
    return files


def verify(archive, shared, manifest, hashes):
    """Why the files are not the pinned evidence. hashes is snapshot()'s."""
    try:
        data = manifest.read_bytes()
    except OSError as error:
        return [f"cannot read the manifest {manifest}: {error.strerror}"]
    found = hashlib.sha256(data).hexdigest()
    if found != MANIFEST_SHA256:
        return [f"{manifest} is not the pinned manifest: SHA-256 {found}, wanted {MANIFEST_SHA256}"]
    recorded = {name: (digest, binding) for digest, name, binding in
                (line.split("  ") for line in data.decode().splitlines())}
    files, problems = inventory(archive, shared), []
    for name, (binding, path) in files.items():
        if name not in recorded:
            problems.append(f"{name}: the manifest has no entry for it")
            continue
        wanted, bound = recorded[name]
        actual = hashes.get(path.as_posix())
        if bound != binding:
            problems.append(f"{name}: the manifest binds it to {bound}, the replay reads it as {binding}")
        if actual is None:
            problems.append(f"{name} [{binding}] is missing")
        elif actual != wanted:
            other = next((other for other, (digest, _) in recorded.items() if digest == actual), None)
            also = f"; it is the recorded {other} [{recorded[other][1]}]" if other else ""
            problems.append(f"{name} [{binding}] does not match the manifest "
                            f"(SHA-256 {actual[:16]}, recorded {wanted[:16]}{also})")
    problems += [f"{name}: the manifest lists it, but the replay does not read it"
                 for name in recorded if name not in files]
    return problems


def check_shared(shared, problems):
    """The shared build record must describe a passing build of these files."""
    result = json.loads((shared / "result.json").read_text(encoding="utf-8"))
    if not result.get("passed") or result.get("source", {}).get("head") != f.SHARED_REVISION:
        problems.append(f"the shared build did not pass at {f.SHARED_REVISION}")
    for game in FOLLOWUP:
        for rom in f.GAMES[game]:
            for suffix in (".gba", ".elf"):
                recorded = result.get("artifacts", {}).get(rom + suffix, {}).get("sha256")
                if recorded != sha256(shared / "roms" / (rom + suffix)):
                    problems.append(f"the shared build record does not match {rom}{suffix}")


def check_build(run, shared, game, problems):
    """The archived run must have used the shared ROM and ELF files replayed with."""
    built = json.loads((run / "result.json").read_text(encoding="utf-8"))["artifacts"]
    for rom in f.GAMES[game]:
        for suffix in (".gba", ".elf"):
            recorded = built.get("{outdir}/roms/" + rom + suffix, {}).get("sha256")
            if recorded != sha256(shared / "roms" / (rom + suffix)):
                problems.append(f"{run.name}: {rom}{suffix} is not the shared file")


def combine(archive, shared, out, problems):
    """Copy each follow-up log that counts into out/expanded, one per build, game and case."""
    manifest = {}
    for game, (base, again) in FOLLOWUP.items():
        expected = {f"{kind}-{game}-{name}" for kind in KINDS for name in f.CASES}
        replaced = {f"{kind}-{game}-{name}" for kind in KINDS for name in RERUN}
        for run, wanted in ((base, expected), (again, replaced)):
            check_build(archive / run, shared, game, problems)
            have = {p.name for p in (archive / run / "work" / "runs").iterdir()}
            if have != wanted:
                problems.append(f"{run}: missing {sorted(wanted - have)}, unexpected {sorted(have - wanted)}")
        # The logs being replaced are the ones whose verdicts failed (or their other build).
        original = json.loads((archive / base / "work" / f"verdicts-{game}.json").read_text())
        failed = sorted(key for key, v in original.items() if v["problems"])
        print(f"{base} kept as archived; failed there: {', '.join(failed)}; replaced by {again}")
        if not {key.split()[1] for key in failed} <= set(RERUN):
            problems.append(f"{base}: a failed case has no rerun: {failed}")
        for label in sorted(expected):
            run = again if label in replaced else base
            source = archive / run / "work" / "runs" / label / "run.log"
            if not source.is_file():
                continue  # the replay reports it as missing
            copy = out / "expanded" / "runs" / label / "run.log"
            copy.parent.mkdir(parents=True)
            shutil.copyfile(source, copy)
            manifest[label] = {"source": source.relative_to(archive).as_posix(), "sha256": sha256(copy)}
    (out / "manifest.json").write_text(json.dumps(manifest, indent=1))
    return manifest


def expanded(args, out, problems):
    command = [sys.executable, "-B", str(f.HERE / "followup.py"), "--replay", "--workdir", str(out / "expanded"),
               "--roms", str(args.shared / "roms"), "--msys", args.msys]
    done = subprocess.run(command, capture_output=True, text=True)
    (out / "expanded" / "replay.log").write_text(done.stdout + done.stderr)
    if done.returncode:
        problems.append(f"followup.py --replay exited {done.returncode}; see {out / 'expanded' / 'replay.log'}")
    counts = {}
    for game in FOLLOWUP:
        saved = out / "expanded" / f"verdicts-{game}.json"
        verdicts = json.loads(saved.read_text()) if saved.exists() else {}
        for kind in KINDS:
            counts[game, kind] = (sum(not verdicts.get(f"{kind} {n}", {"problems": 1})["problems"]
                                      for n in f.CASES), len(f.CASES))
    return counts


def wild_battles(args, out, problems):
    counts, report = {}, {}
    for game, run in WILD.items():
        folder, roms = args.archive / run / "work", roms_of(game)
        check_build(args.archive / run, args.shared, game, problems)
        expected = {f"{kind}-{name}" for kind in KINDS for name in wild.CASES}
        have = {p.name for p in folder.iterdir() if p.is_dir()}
        if have != expected:
            problems.append(f"{run}: missing {sorted(expected - have)}, unexpected {sorted(have - expected)}")
        live = {}
        for line in (args.archive / run / "step-matrix.log").read_text(errors="replace").splitlines():
            found = re.match(r"(\S+)\s+(stock|fixed)\s", line)
            if found:
                live[found[2], found[1]] = line.rstrip()
        tables = {kind: wild.symbols(args, str(args.shared / "roms" / rom)) for kind, rom in roms.items()}
        hashes = {kind: sha256(args.shared / "roms" / f"{rom}.gba") for kind, rom in roms.items()}
        stock, passed = {}, dict.fromkeys(KINDS, 0)
        for name in wild.CASES:  # reference cases come first
            for kind in KINDS:
                label = f"{kind}-{game}-{name}"
                case = folder / f"{kind}-{name}"
                issues, detail, seen = wild.verdict(kind, name, case / "run.log", tables[kind][1], stock, game)
                rom = case / f"{roms[kind]}.gba"
                if not rom.is_file() or sha256(rom) != hashes[kind]:
                    issues.insert(0, f"{label}: the folder's ROM copy is not {roms[kind]}.gba")
                    seen = None
                if kind == "stock" and seen is not None:
                    stock[name] = seen
                verdict = "FAIL: " + "; ".join(issues) if issues else "PASS"
                line = f"{name:<19} {kind:<6} {detail}  {verdict}"
                same = live.get((kind, name)) == line.rstrip()
                if not same:
                    problems.append(f"{label}: differs from the live run's line: {line}")
                passed[kind] += not issues
                report[label] = {"problems": issues, "detail": detail, "same_as_live": same,
                                 "log": (case / "run.log").relative_to(args.archive).as_posix()}
        for kind in KINDS:
            counts[game, kind] = (passed[kind], len(wild.CASES))
    (out / "wild-verdicts.json").write_text(json.dumps(report, indent=1))
    for label, result in report.items():
        if result["problems"]:
            problems.append(f"{label}: {result['problems'][:3]}")
    print(f"wild replayed lines equal to the live run's: "
          f"{sum(r['same_as_live'] for r in report.values())}/{len(report)}")
    return counts


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--archive", type=Path, required=True, help="the fl2 archive folder")
    parser.add_argument("--shared", type=Path, required=True, help="the shared build with roms/")
    parser.add_argument("--out", type=Path, required=True, help="new folder for the evidence")
    parser.add_argument("--msys", default=r"C:\msys64")
    pinning = parser.add_mutually_exclusive_group()
    pinning.add_argument("--manifest", type=Path, default=MANIFEST,
                         help="a copy of the tracked manifest to verify with")
    pinning.add_argument("--unpinned", action="store_true",
                         help="replay fresh output or edited logs without the manifest")
    args = parser.parse_args()
    args.archive, args.shared, out = args.archive.resolve(), args.shared.resolve(), args.out.resolve()
    if any(out.is_relative_to(root) for root in (args.archive, args.shared)):
        sys.exit("--out must be outside the archive")
    try:
        out.mkdir(parents=True)
    except FileExistsError:
        sys.exit(f"{out} exists; give a new folder")

    problems = []
    try:
        before = snapshot([args.archive, args.shared])
        if args.unpinned:
            label = "UNPINNED: nothing is checked against the manifest; this is not archived evidence"
        else:
            faults = verify(args.archive, args.shared, args.manifest.resolve(), before)
            for fault in faults:
                print(f"EVIDENCE FAIL: {fault}")
            if faults:
                sys.exit("verified replay rejected: nothing was judged")
            label = (f"VERIFIED: {len(inventory(args.archive, args.shared))} files match "
                     f"{args.manifest.resolve()} (SHA-256 {MANIFEST_SHA256})")
        print(label, flush=True)
        (out / "archive-hashes.sha256").write_text("".join(f"{v}  {k}\n" for k, v in before.items()))
        check_shared(args.shared, problems)
        manifest = combine(args.archive, args.shared, out, problems)
        followup_counts = expanded(args, out, problems)
        wild_counts = wild_battles(args, out, problems)
        after = snapshot([args.archive, args.shared])
    except (OSError, ValueError, KeyError, subprocess.CalledProcessError) as error:
        sys.exit(f"the replay could not run: {error!r}")

    changed = sorted(k for k in before.keys() | after.keys() if before.get(k) != after.get(k))
    if changed:
        problems.append(f"archive files changed: {changed[:5]}")
    total = [0, 0]
    for title, counts in (("expanded follow-up", followup_counts), ("original wild battles", wild_counts)):
        for (game, kind), (passed, cases) in counts.items():
            print(f"{title:<21} {game:<9} {kind:<5} {passed}/{cases}")
            total[0] += passed
            total[1] += cases
    print(f"total {total[0]}/{total[1]} expected outcomes; {len(manifest)} follow-up logs combined; "
          f"{len(before)} archive and ROM files hashed, {len(changed)} changed")
    if total != [404, 404]:
        problems.append(f"wanted 404/404, got {total[0]}/{total[1]}")
    for problem in problems:
        print("PROBLEM", problem)
    print("OK" if not problems else f"{len(problems)} problems")
    print(label)
    sys.exit(1 if problems else 0)


if __name__ == "__main__":
    main()
