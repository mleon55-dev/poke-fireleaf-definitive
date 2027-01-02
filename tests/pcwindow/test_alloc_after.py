#!/usr/bin/env python3
"""Controls for what alloc_paths.py requires after 0xEFFF, and for --replay.

Point --workdir and --romdir at a passing run; its files are only read. Every
damaged copy of a log is written under --scratch and judged from there, with
trace_complete=1 and done=1 left in place. Each menu trace also gets two PC
edits, counted apart, that must each be its only problem: after_steps at
0xFFFFFFFF, and a Thumb sample in WaitForVBlank moved to an odd address.
The command line checks then run
alloc_paths.py --replay on a scratch copy of the logs: it must write nothing,
leave an existing path.txt alone, and refuse a selection with nothing to judge.
No ROM is built or run.
"""
import argparse
import re
import shutil
import subprocess
import sys
from pathlib import Path

import run
from alloc_paths import JUDGES, MODES, TRACES, facts, selection
from test_replay import before_done, check, put, remove

HERE = Path(__file__).resolve().parent
LOOPS = ("trace_return", "trace_entry")
DEFINITIVE = ["pokefireleafdefinitive_firered", "pokefireleafdefinitive_leafgreen"]
IDLE_SAMPLE = "080008c0/080004bf/6000003f"  # what the PC menu routes record
LOOP_SAMPLE = "00000008/00000004/0000009b"  # what the exception loops record
MIXER_SAMPLE = "03002c3c/00000001/2000001f"
SENTINEL = b"an existing path.txt that a replay must not rewrite\n"


def value(text, key):
    return re.search(rf"(?m)^{key}=(.*)$", text)[1]


def change(key, function):
    """Replace one record's value with a function of it."""
    return lambda text: put(**{key: function(value(text, key))})(text)


def register(key, name, function):
    """Change one register in a logged state."""
    return change(key, lambda state: re.sub(
        rf"\b{name}=([0-9a-f]{{8}})", lambda m: f"{name}={function(int(m[1], 16)) & 0xFFFFFFFF:08x}", state))


def samples(function):
    return change("later_pc_lr_cpsr", lambda text: ",".join(function(text.split(","))))


def jumps(text):
    """The jump records as [source, target, the rest], in order."""
    return [list(m) for m in re.findall(r"(?m)^edge_\d{4}=([0-9a-f]{8})>([0-9a-f]{8}) (.*)$", text)]


def with_jumps(text, rows):
    """The log with these jump records, renumbered so the numbering stays right."""
    block = "".join(f"edge_{i:04d}={source}>{target} {rest}\n" for i, (source, target, rest) in enumerate(rows, 1))
    first = re.search(r"(?m)^edge_0001=", text).start()
    text = text[:first] + block + re.sub(r"(?m)^edge_\d{4}=.*\n", "", text[first:])
    return put(edges=len(rows))(text)


def jump_edit(function):
    return lambda text: with_jumps(text, function(jumps(text)))


def dropped(match):
    return jump_edit(lambda rows: [row for row in rows if not match(int(row[0], 16), int(row[1], 16))])


def altered(match, function):
    return jump_edit(lambda rows: [function(row) if match(int(row[0], 16), int(row[1], 16)) else row
                                   for row in rows])


def appended(source, target):
    """One more jump after the last, well formed, so only its meaning is wrong."""
    def add(rows):
        first = int(re.match(r"first=(\d+)", rows[-1][2])[1]) + 100
        return rows + [[source, target, f"first={first} count=1 lr=00000004 sp=03007fe8"]]
    return jump_edit(add)


def duplicate(key):
    return lambda text: re.sub(rf"(?m)^{key}=.*\n", lambda m: m[0] * 2, text)


def controls(mode, known, text):
    """name, edit of the log's text, text one of the problems must carry."""
    parting = known["divdi3_return"] + 2

    def parted(source, target):
        return source == parting

    def goes_to(address):
        return altered(parted, lambda row: [row[0], f"{address:08x}", row[2]])

    def in_function(name):
        start, size = known[name]
        return lambda source, target: start <= source - 2 < start + size

    # A jump from a direct branch, whose target its instruction fixes.
    code = known["code"]
    direct = next(i for i, (source, target, _) in enumerate(jumps(text), 1)
                  if source.startswith("08") and target.startswith("08")
                  and code[int(source, 16) - 2 - run.ROM_START + 1] in range(0xD0, 0xDE))
    # A jump with a gap either side, so copying an earlier one onto it breaks nothing else.
    firsts = [int(re.match(r"first=(\d+)", row[2])[1]) for row in jumps(text)]
    twice = next(i for i in range(19, len(firsts) - 1) if firsts[i - 1] + 1 < firsts[i] < firsts[i + 1] - 1)
    repeated = jumps(text)[18]
    found = [
        # Evidence removed.
        ("all steps removed", remove(r"step_\d{3}"), "instruction steps:"),
        ("a middle step removed", remove("step_050"), "instruction steps:"),
        ("the last step removed", remove("step_096"), "instruction steps:"),
        ("all jump records removed", remove(r"edge_\d{4}"), "jump records:"),
        ("one jump record removed", remove("edge_0005"), "jump records:"),
        ("the jump total removed", remove("edges"), "jump records:"),
        ("after_steps removed", remove("after_steps"), "after_steps=None"),
        ("later samples removed", remove("later_pc_lr_cpsr"), "later_pc_lr_cpsr=''"),
        ("later callback removed", remove("later_callback2"), "later_callback2=None"),
        ("later menu task removed", remove("later_menu_task"), "later_menu_task=None"),
        ("callback at the exception removed", remove("callback2_at_exception"), "callback2_at_exception=None"),
        ("return address before removed", remove("before_lr"), "before_lr=None"),
        ("step count removed", remove("steps_to_exception"), "steps_to_exception=None"),
        ("header byte removed", remove("header_9c"), "header_9c=None"),
        ("the return jump removed", dropped(parted), "the return path:"),
        # Malformed records.
        ("a truncated step", put(step_050="pc=08000000"), "instruction steps:"),
        ("an extra step", before_done(f"step_097={value(text, 'step_096')}"), "1 extra ['step_097']"),
        ("a repeated step", duplicate("step_050"), "step_050 recorded more than once"),
        ("a repeated jump record", duplicate("edge_0005"), "edge_0005 recorded more than once"),
        ("a malformed jump", put(edge_0005="081e0000>junk"), "is a malformed jump record"),
        ("jump total short by one", change("edges", lambda n: int(n) - 1), "jump records:"),
        ("an absurd jump total", put(edges=9999999999), "jump records:"),
        ("truncated later samples", samples(lambda s: s[:-1]), "is not 8 PC/LR/CPSR samples"),
        ("an extra later sample", samples(lambda s: s + s[:1]), "is not 8 PC/LR/CPSR samples"),
        ("a malformed later sample", samples(lambda s: ["nil"] + s[1:]), "is not 8 PC/LR/CPSR samples"),
        ("malformed after_steps", put(after_steps="pc=08000000"), "after_steps="),
        # Records that the ROM's code or the other records cannot have produced.
        ("a step off the code path", register("step_050", "pc", lambda pc: pc + 0x40), "cannot reach"),
        ("a step with another lr", register("step_050", "lr", lambda lr: lr + 2), "has lr="),
        ("a step with another sp", register("step_050", "sp", lambda sp: sp - 8), "changes sp"),
        ("the handler in another mode", register("step_003", "cpsr", lambda c: c | 0x1F),
         "handler running on in undefined mode"),
        ("another return address before", put(before_lr="08000001"), "returns with lr="),
        ("a handler return elsewhere", register("step_015", "pc", lambda pc: pc + 2), "step_016 goes to"),
        ("a branch to another target",
         change(f"edge_{direct:04d}", lambda e: re.sub(
             r">([0-9a-f]{8})", lambda m: f">{int(m[1], 16) + 0x40:08x}", e)),
         "cannot be made by the instruction"),
        ("a sequential step as a jump",
         change("edge_0005", lambda e: re.sub(
             r"^([0-9a-f]{8})>[0-9a-f]{8}", lambda m: f"{m[1]}>{int(m[1], 16) + 2:08x}", e)), "is not a jump"),
        ("jumps out of order", jump_edit(lambda r: r[:9] + [r[10], r[9]] + r[11:]), "order first taken"),
        ("a jump recorded twice", jump_edit(
            lambda r: r[:twice] + [[repeated[0], repeated[1], r[twice][2]]] + r[twice + 1:]),
         "a jump is recorded twice"),
        ("a count past the run", change("edge_0005", lambda e: re.sub(r"count=\d+", "count=2000000", e)),
         "counts more steps than were taken"),
        ("another header byte", put(header_9c=165), "header_9c="),
        # Later state that contradicts the route.
        ("another later callback", put(later_callback2="08000001"), "later_callback2="),
    ]
    if mode in LOOPS:
        vector = 0x08
        found += [
            ("the return into the PC menu", goes_to(known["menu"] + 2), "the return path:"),
            ("no vector jump", dropped(lambda s, t: s == vector), "no exception loop"),
            ("the loop taken once",
             altered(lambda s, t: s == vector, lambda r: [r[0], r[1], re.sub(r"count=\d+", "count=1", r[2])]),
             "no exception loop"),
            ("no BIOS return to address 0", dropped(lambda s, t: s < 0x4000 and t == 2), "no exception loop"),
            ("a later sample in game code", samples(lambda s: [IDLE_SAMPLE] + s[1:]), "outside the exception loop"),
            ("later samples all in game code", samples(lambda s: [IDLE_SAMPLE] * 8), "outside the exception loop"),
            ("no sample in undefined mode", samples(lambda s: [MIXER_SAMPLE] * 8),
             "no later sample is in undefined mode"),
            ("after_steps in game code", register("after_steps", "pc", lambda pc: 0x080008C0), "after_steps is at"),
            ("a PC menu task later", put(later_menu_task="state=2,window=0"), "later_menu_task="),
        ]
        if mode == "trace_entry":
            found += [
                ("the return straight to address 0", goes_to(2), "not into gTasks"),
                ("no game code jump to address 0", dropped(lambda s, t: s >= 0x08000000 and t == 2),
                 "no later jump from game code to address 0"),
            ]
    else:
        found += [
            ("the return to address 0", goes_to(2), "the return path:"),
            ("the return past the menu call", goes_to(known["menu"] + 0x22), "the return path:"),
            ("nothing more in CreatePCMainMenu", dropped(in_function("CreatePCMainMenu")),
             "CreatePCMainMenu running on"),
            ("no main loop wait", dropped(in_function("WaitForVBlank")), "the main loop's wait"),
            ("a second exception", appended("00000008", "00000394"), "another exception or address 0"),
            ("a later jump to address 0", appended("000003dc", "00000002"), "another exception or address 0"),
            ("a later sample in the loop", samples(lambda s: [LOOP_SAMPLE] + s[1:]), "not the main loop waiting"),
            ("later samples all in the loop", samples(lambda s: [LOOP_SAMPLE] * 8), "not the main loop waiting"),
            ("a later sample elsewhere", samples(lambda s: s[:-1] + ["08000500/080004bf/6000003f"]),
             "not the main loop waiting"),
            ("after_steps in undefined mode", register("after_steps", "cpsr", lambda c: 0x9B),
             "after_steps is in undefined mode"),
            ("no PC menu task later", put(later_menu_task="none"), "later_menu_task='none'"),
            ("another window later", put(later_menu_task="state=2,window=1"), "later_menu_task="),
            ("another menu state later", put(later_menu_task="state=0,window=0"), "later_menu_task="),
        ]
    return found


def address_controls(known, text):
    """The two PC edits on a menu trace: name, edit, the only problem expected."""
    ahead = int(re.match(r"pc=([0-9a-f]{8})", value(text, "at_exception"))[1], 16) - 0x04
    cpsr = int(re.search(r"cpsr=([0-9a-f]{8})", value(text, "after_steps"))[1], 16)
    later = value(text, "later_pc_lr_cpsr").split(",")
    # The first Thumb sample, moved one byte on: still inside WaitForVBlank.
    index, (pc, lr, mode) = next((i, part.split("/")) for i, part in enumerate(later)
                                 if int(part.split("/")[2], 16) & 0x20)
    odd = int(pc, 16) + 1
    start, size = known["WaitForVBlank"]
    if odd % 2 != 1 or not start <= odd - ahead // 2 < start + size:
        sys.exit(f"no odd address in WaitForVBlank can be made from sample {index + 1}, pc={pc}")
    moved = later[:index] + [f"{odd:08x}/{lr}/{mode}"] + later[index + 1:]
    return [
        ("after_steps pc all ones", register("after_steps", "pc", lambda _: 0xFFFFFFFF),
         f"after_steps pc=ffffffff cpsr={cpsr:08x} is outside IWRAM, ROM"),
        ("later sample pc odd", put(later_pc_lr_cpsr=",".join(moved)),
         f"later_pc_lr_cpsr sample {index + 1} pc={odd:08x} cpsr={mode} is not 2-byte aligned for Thumb state"),
    ]


def snapshot(folder):
    """Every file and folder under folder, with each file's bytes and time."""
    return {str(path.relative_to(folder)): (path.read_bytes(), path.stat().st_mtime_ns) if path.is_file() else None
            for path in sorted(folder.rglob("*"))}


def script(name, *options):
    return subprocess.run([sys.executable, "-B", str(HERE / name), *map(str, options)], capture_output=True, text=True)


def command_line(args, pairs, verdict):
    """--replay writes nothing, and an empty selection fails before any work."""
    root = args.scratch / "command-line"
    shutil.rmtree(root, ignore_errors=True)
    copy = root / "input"
    for mode, rom in pairs:
        folder = copy / mode / rom
        folder.mkdir(parents=True)
        shutil.copyfile(args.workdir / mode / rom / "run.log", folder / "run.log")
        (folder / "path.txt").write_bytes(SENTINEL)
    options = ["--romdir", args.romdir, "--msys", args.msys, "--modes", *args.modes, "--roms", *args.roms]

    def unchanged(name, folder, passes, reason=""):
        before = snapshot(folder) if folder.exists() else None
        done = script("alloc_paths.py", "--replay", "--workdir", folder, *options)
        after = snapshot(folder) if folder.exists() else None
        verdict(name, (done.returncode == 0) == passes and reason in done.stdout + done.stderr and before == after,
                f"exit {done.returncode}, tree {'unchanged' if before == after else 'CHANGED'}: "
                f"{(done.stdout + done.stderr)[-300:]}")

    unchanged("replay-leaves-path.txt-and-tree", copy, True, f"{len(pairs)}/{len(pairs)} passed")
    mode, rom = pairs[0]
    log = copy / mode / rom / "run.log"
    log.write_text(log.read_text().replace("\ndone=1", "\nerror=injected\ndone=1"))
    unchanged("failing-replay-leaves-tree", copy, False, "error='injected'")
    log.unlink()
    unchanged("missing-log-creates-nothing", copy, False, "done=1 is missing")
    (root / "empty").mkdir()
    unchanged("missing-folders-create-nothing", root / "empty", False, "done=1 is missing")

    leak = ["--modes", "trace_leak", "--roms", *DEFINITIVE]
    nowhere = root / "never-made"
    for name, extra in (("empty-selection-replay", ["--replay"]),
                        # No --replay: it must stop before a folder, stub or emulator.
                        ("empty-selection-live", ["--mgba", nowhere / "mGBA.exe"])):
        done = script("alloc_paths.py", *extra, "--workdir", nowhere, "--romdir", args.romdir,
                      "--msys", args.msys if extra == ["--replay"] else nowhere, *leak)
        verdict(name, done.returncode != 0 and "nothing to judge" in done.stderr and "passed" not in done.stdout
                and not nowhere.exists(), f"exit {done.returncode}: {done.stdout}{done.stderr}")
    done = script("test_alloc_paths.py", "--workdir", args.workdir, "--romdir", args.romdir, "--msys", args.msys, *leak)
    verdict("empty-selection-controls", done.returncode != 0 and "nothing to judge" in done.stderr
            and "passed" not in done.stdout, f"exit {done.returncode}: {done.stdout}{done.stderr}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workdir", type=Path, required=True)
    parser.add_argument("--romdir", type=Path, required=True)
    parser.add_argument("--scratch", type=Path, required=True, help="outside --workdir and --romdir")
    parser.add_argument("--msys", default=r"C:\msys64")
    parser.add_argument("--modes", nargs="+", choices=MODES, default=list(TRACES))
    parser.add_argument("--roms", nargs="+", default=run.ROMS)
    args = parser.parse_args()
    args.workdir, args.romdir, args.scratch = (p.resolve() for p in (args.workdir, args.romdir, args.scratch))
    for inputs in (args.workdir, args.romdir):
        if args.scratch.is_relative_to(inputs) or inputs.is_relative_to(args.scratch):
            parser.error("--scratch must be apart from --workdir and --romdir")

    counts = {kind: [0, 0] for kind in ("unchanged baselines", "damaged copies", "menu PC edits",
                                        "command line checks")}

    def count(kind, ok):
        counts[kind][0] += ok
        counts[kind][1] += 1

    pairs = selection(args.modes, args.roms)
    for mode, rom in pairs:
        known = facts(args.romdir, args.msys, rom)
        path = args.workdir / mode / rom / "run.log"
        clean = JUDGES[mode](rom, known, *run.read_records(path))
        count("unchanged baselines", not clean)
        print(f"{rom} {mode} unchanged {'FAIL ' + '; '.join(clean) if clean else 'PASS'}")
        if clean or mode not in TRACES:
            continue
        text = path.read_text(errors="replace")
        folder = args.scratch / "damaged" / mode / rom
        folder.mkdir(parents=True, exist_ok=True)
        cases = [("damaged copies", case) for case in controls(mode, known, text)]
        if mode not in LOOPS:
            cases += [("menu PC edits", case) for case in address_controls(known, text)]
        for kind, (name, edit, reason) in cases:
            edited = edit(text)
            copy = folder / f"{name.replace(' ', '-')}.log"
            copy.write_text(edited)
            if edited == text or "\ntrace_complete=1\n" not in edited or not edited.endswith("\ndone=1\n"):
                count(kind, False)
                print(f"{rom} {mode} {name.replace(' ', '-')} FAIL the edit changed nothing or broke completion")
                continue
            problems = JUDGES[mode](rom, known, *run.read_records(copy))
            # A PC edit leaves the route's own checks satisfied, so its reason must be the only one.
            if kind == "menu PC edits" and len(problems) != 1:
                count(kind, False)
                print(f"{rom} {mode} {name.replace(' ', '-')} FAIL wanted one problem, got {problems}")
                continue
            count(kind, not check(f"{rom} {mode}", name, problems, reason))

    def verdict(name, ok, detail):
        count("command line checks", ok)
        print(f"{name} {'PASS' if ok else 'FAIL ' + detail}")

    command_line(args, pairs, verdict)
    for kind, (passed, total) in counts.items():
        print(f"{kind}: {passed}/{total} passed")
    failed = sum(total - passed for passed, total in counts.values())
    sys.exit(f"{failed} control(s) failed" if failed else 0)


if __name__ == "__main__":
    main()
