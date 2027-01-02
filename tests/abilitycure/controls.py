#!/usr/bin/env python3
"""Completion controls for run.py, on damaged copies of saved logs. No mGBA.

    controls.py --logs FOLDER --romdir DIR --roms RETAIL DEFINITIVE --out NEW

FOLDER is a run.py --workdir holding all 16 cases of one game pair, and DIR the
ROM/ELF pairs that made it. Both are only read. NEW is a folder this creates for
the copies. Run once per game.

Each edit goes to a one-party case (lead) and a two-party case (faint), on retail
and on Definitive, through run.py's --replay. The unchanged and mixed batches run
run.py as a command; the single edits call its main() here, reading each ELF once.
The live wait loop and the live
verdict are run through run() with a stand-in process that writes a saved log a
few bytes at a time.
"""
import argparse
import contextlib
import importlib.util
import io
import shutil
import subprocess
import sys
import types
from pathlib import Path

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location("abilitycure_run", HERE / "run.py")
wild = importlib.util.module_from_spec(spec)
spec.loader.exec_module(wild)



def once_per_rom(function):
    """Reading an ELF takes seconds and the same two serve every control."""
    seen = {}

    def read(args, rom):
        if rom not in seen:
            seen[rom] = function(args, rom)
        return seen[rom]
    return read


wild.symbols, wild.call_sites = once_per_rom(wild.symbols), once_per_rom(wild.call_sites)

UNFINISHED = 'no "done|1" record'
NOT_LAST = '"done|1" is not the last record'
END = 'exactly one "end" record, directly before "done|1"'
BAD_END = 'malformed "end" record'
EDITS = [  # label, edit of the log's lines, what the failure must say
    ("done|0", lambda l: l[:-1] + ["done|0"], 'completion record is "done|0"'),
    ("done with no value", lambda l: l[:-1] + ["done"], 'completion record is "done"'),
    ("done with an extra field", lambda l: l[:-1] + ["done|1|0"], 'completion record is "done|1|0"'),
    ("done removed", lambda l: l[:-1], UNFINISHED),
    ("done twice", lambda l: l + ["done|1"], '2 "done" records'),
    ("done early", lambda l: l[:-2] + ["done|1", l[-2]], NOT_LAST),
    ("record after done", lambda l: l + ["msg|0|after"], NOT_LAST),
    ("blank line after done", lambda l: l + [""], NOT_LAST),
    ("logged error", lambda l: l[:-1] + ["error|stand-in failure", l[-1]], "logged error: stand-in failure"),
    ("end removed", lambda l: l[:-2] + l[-1:], END),
    ("end twice", lambda l: l[:-1] + l[-2:], END),
    ("record between end and done", lambda l: l[:-1] + ["msg|0|between", l[-1]], END),
    ("end with no values", lambda l: l[:-2] + ["end", l[-1]], BAD_END),
    ("end cut short", lambda l: l[:-2] + [l[-2].rsplit("|", 1)[0], l[-1]], BAD_END),
    ("end extra field", lambda l: l[:-2] + [l[-2] + "|0", l[-1]], BAD_END),
    ("end outcome text", lambda l: l[:-2] + [l[-2].replace("end|4", "end|x"), l[-1]], BAD_END),
    ("end empty status", lambda l: l[:-2] + [l[-2].rsplit("|", 1)[0] + "|", l[-1]], BAD_END),
    ("empty log", lambda l: [], "the script never ran"),
    ("cut menu record", lambda l: [x[:6] if x.startswith("menu|") else x for x in l], "malformed record"),
    ("menu record twice", lambda l: [y for x in l for y in ([x, x] if x.startswith("menu|") else [x])],
     "no screenshot"),
]
SCENARIOS = ("lead", "faint")


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--logs", required=True)
    parser.add_argument("--romdir", required=True)
    parser.add_argument("--roms", nargs=2, required=True, metavar=("RETAIL", "DEFINITIVE"))
    parser.add_argument("--msys", default=r"C:\msys64")
    parser.add_argument("--out", required=True)
    args = parser.parse_args()
    logs, out = Path(args.logs).resolve(), Path(args.out).resolve()
    if out.exists() or logs == out or logs in out.parents:
        parser.error("--out must be a new folder outside --logs")
    out.mkdir(parents=True)
    retail, fixed = args.roms
    results = []

    def check(label, ok, note=""):
        results.append(ok)
        print(f"{'ok ' if ok else 'BAD'} {label}{'  ' + note if note else ''}")

    def copy(name, roms, scenarios):
        for rom in roms:
            for scenario in scenarios:
                shutil.copytree(wild.run_folder(logs, rom, scenario), wild.run_folder(out / name, rom, scenario),
                                ignore=shutil.ignore_patterns("*.gba", "*.sav"))
        return out / name

    def damage(folder, rom, scenario, edit):
        log = wild.run_folder(folder, rom, scenario) / "run.log"
        lines = log.read_text().splitlines()
        changed = edit(lines)
        assert changed != lines, (rom, scenario, "the edit changed nothing")
        log.write_text("".join(line + "\n" for line in changed))

    def command_line(arguments):
        return subprocess.run([sys.executable, "-B", str(HERE / "run.py"), *arguments], capture_output=True, text=True)

    def in_process(arguments):
        printed, argv, code = io.StringIO(), sys.argv, None
        sys.argv = [str(HERE / "run.py"), *arguments]
        try:
            with contextlib.redirect_stdout(printed):
                wild.main()
        except SystemExit as stop:
            code = stop.code
        finally:
            sys.argv = argv
        return types.SimpleNamespace(returncode=code, stdout=printed.getvalue(), stderr="")

    def replay(folder, scenarios, how=in_process):
        done = how(["--replay", str(folder), "--romdir", args.romdir, "--msys", args.msys, "--roms", retail, fixed,
                    "--scenarios", *scenarios])
        lines = done.stdout.splitlines()
        verdicts = {(s, r): next((x for x in lines if x.startswith(f"{s:<17} {r}  ")), "")
                    for s in scenarios for r in args.roms}
        return done, verdicts

    done, verdicts = replay(logs, list(wild.CASES), command_line)
    passed = sum(v.endswith("  PASS") for v in verdicts.values())
    check("unchanged logs, all cases", done.returncode == 0 and passed == 2 * len(wild.CASES),
          f"{passed}/{2 * len(wild.CASES)} passed, exit {done.returncode}")

    for number, (label, edit, wanted) in enumerate(EDITS):
        for which, rom in enumerate(args.roms):
            for scenario in SCENARIOS:
                folder = copy(f"edit-{number:02}-{which}-{scenario}", args.roms, [scenario])
                damage(folder, rom, scenario, edit)
                done, verdicts = replay(folder, [scenario])
                bad = verdicts[scenario, rom]
                ok = done.returncode == 1 and "FAIL: " in bad and wanted in bad and not done.stderr
                other = verdicts[scenario, args.roms[1 - which]]
                # Definitive is compared with retail, so a retail log that cannot be read fails its partner
                # too. The screenshot check still reads the log, so there is something to compare with.
                if which:
                    ok = ok and other.endswith("  PASS")
                elif wanted != "no screenshot":
                    ok = ok and "no stock result to compare with" in other
                check(f"{scenario} {rom}: {label}", ok, f"exit {done.returncode}")

    # Four bad logs among 32: each is named, and every other case keeps its verdict.
    folder = copy("mixed", args.roms, list(wild.CASES))
    bad = {("faint", fixed): (lambda l: l[:-1] + ["done|0"], 'completion record is "done|0"'),
           ("switch", fixed): (lambda l: l[:-1], UNFINISHED),
           ("control-trace", retail): (lambda l: l + ["msg|0|after"], NOT_LAST),
           ("link-faint", fixed): (lambda l: l[:-2] + ["end|4", l[-1]], BAD_END)}
    for (scenario, rom), (edit, _) in bad.items():
        damage(folder, rom, scenario, edit)
    done, verdicts = replay(folder, list(wild.CASES), command_line)
    unexpected = []
    for key, line in verdicts.items():
        if key in bad:
            ok = "FAIL: " in line and bad[key][1] in line
        elif key == ("control-trace", fixed):
            ok = "no stock result to compare with" in line
        else:
            ok = line.endswith("  PASS")
        if not ok:
            unexpected.append(f"{key}: {line}")
    tallies = [f"{retail}: 15/16 passed", f"{fixed}: 12/16 passed"]
    ok = done.returncode == 1 and not unexpected and all(t in done.stdout for t in tallies) and not done.stderr
    check("mixed batch", ok, f"exit {done.returncode}, 27 PASS and 5 FAIL wanted {unexpected or ''}")
    (out / "mixed.log").write_text(done.stdout + done.stderr)

    live_controls(args, out, logs, check)
    print(f"{fixed}: {sum(results)}/{len(results)} controls behaved")
    sys.exit(0 if all(results) else 1)


def live_controls(args, out, logs, check):
    """run() with a stand-in for mGBA: no emulator, no stub."""
    rom, scenario = args.roms[1], "faint"
    syms = (*wild.symbols(args, rom), wild.call_sites(args, rom))
    saved = wild.run_folder(logs, rom, scenario)
    text = (saved / "run.log").read_text()

    class Process:
        """Appends the next 7 bytes of "content" each time run() asks whether it is alive."""

        def __init__(self, content, stays):
            self.content, self.stays, self.written, self.killed, self.folder = content, stays, 0, False, None

        def __call__(self, command):
            self.folder = Path(command[-1]).parent
            for shot in saved.glob("*.png"):
                shutil.copy(shot, self.folder)
            (self.folder / "run.log").write_bytes(b"")
            return self

        def poll(self):
            if self.killed or (self.written >= len(self.content) and not self.stays):
                return 0
            with (self.folder / "run.log").open("ab") as log:
                log.write(self.content[self.written:self.written + 7])
            self.written += 7
            return None

        def kill(self):
            self.killed = True

        def wait(self):
            pass

    good = text.replace("\n", "\r\n").encode()  # as the Lua writes it on Windows
    cases = [  # label, bytes, process stays open, wanted failure
        ("complete log", good, True, None),
        ("done|0", good.replace(b"done|1", b"done|0"), True, 'completion record is "done|0"'),
        ("emulator exits mid-log", good[:len(good) // 2], False, UNFINISHED),
        ("emulator exits inside done", good[:-3], False, 'completion record is "done|"'),
    ]
    real = wild.subprocess, wild.time.sleep
    for number, (label, content, stays, wanted) in enumerate(cases):
        work = out / f"live-{number}"
        work.mkdir()
        process = Process(content, stays)
        # A deadline far off: a complete log must end the wait by itself.
        run_args = types.SimpleNamespace(romdir=args.romdir, mgba=str(work / "mGBA.exe"), timeout=600)
        wild.subprocess, wild.time.sleep = types.SimpleNamespace(Popen=process), lambda seconds: None
        try:
            _, problems, detail, _ = wild.run(run_args, work, rom, scenario, b"", syms)
        finally:
            wild.subprocess, wild.time.sleep = real
        joined = "; ".join(problems)
        if wanted:
            ok = wanted in joined
        else:
            ok = not problems and "cured=entry" in detail
        # The wait must not stop before the whole done line is there.
        ok = ok and process.written >= len(content)
        check(f"live {scenario} {rom}: {label}", ok, joined.split(" (see ")[0])

    growing = out / "growing.log"
    early = []
    # Everything short of "done|1" and a line ending. A lone CR reads back as one.
    for size in range(len(good) - 1):
        growing.write_bytes(good[:size])
        if wild.finished(growing):
            early.append(size)
    growing.write_bytes(good)
    check("live wait: no prefix of a log ends it", not early and wild.finished(growing), f"{len(good) - 1} prefixes, ended early at {early}")


if __name__ == "__main__":
    main()
