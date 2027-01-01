#!/usr/bin/env python3
"""Controls for run.py's verdicts: saved logs pass, edited copies must not.

Point --workdir at a passing run and, except with --leak, --romdir at its .gba
and .elf pairs. The saved files are only read; every edit is made in memory.
--probe, --probe --no-return and --leak take the logs of those runs, and
--probe-format means what it does for run.py --replay.
"""
import argparse
import re
import sys
from pathlib import Path

from run import (HEAP_SIZE, HEAP_START, LATER_PROBE_FIELDS, LEAK_CASES, MENU_BUFFER, REPO, ROMS, judge,
                 judge_leak, judge_no_return, judge_probe, parse_records, read_records, storage_site)

HEAP_END = HEAP_START + HEAP_SIZE

# name, edit of the records, text one of the problems must carry
HOF, OAK = "hof_", "oak_"
CONTROLS = [
    ("no forced failure", lambda r: drop(r, "alloc_forced"), "alloc_forced=None"),
    ("allocation succeeded", lambda r: r | {"alloc_return": r["alloc_retry1_return"]}, "alloc_return="),
    ("wrong return screen", lambda r: r | {"alloc_return_screen": "callback2_00000000"}, "alloc_return_screen="),
    ("cursor not restored", lambda r: r | {"alloc_cursor": "0"}, "alloc_cursor="),
    ("no Hall of Fame entry", lambda r: drop(r, HOF), "hof_species=None"),
    ("no Prof. Oak entry", lambda r: drop(r, OAK), "oak_messages=None"),
]


def drop(records, prefix):
    return {k: v for k, v in records.items() if not k.startswith(prefix)}


def put(**values):
    """Replace these records' values in a log's text."""
    def edit(text):
        for key, value in values.items():
            text = re.sub(rf"(?m)^{key}=.*$", lambda _: f"{key}={value}", text)
        return text
    return edit


def remove(*keys):
    return lambda text: re.sub(rf"(?m)^(?:{'|'.join(keys)})=.*\n", "", text)


def before_done(line):
    return lambda text: re.sub(r"(?m)^done=1$", lambda _: f"{line}\ndone=1", text)


def sizes(value):
    return put(alloc_size=value, alloc_retry1_size=value, alloc_retry2_size=value)


def drop_last_sample(text):
    return re.sub(r"(?m)^(nodebug_cpu_pc_lr=.*),[^,\n]*$", r"\1", text)


def retention(kept):
    """Controls for the heap bytes a stock run keeps; Definitive's must be 0."""
    key = "extra_heap_after_cycles"
    return [("missing retained heap", remove(key), f"{key}=None wanted {kept}"),
            ("zero retained heap", put(**{key: 0}), f"{key}=0 wanted {kept}"),
            ("short retained heap", put(**{key: kept - MENU_BUFFER}), f"{key}={kept - MENU_BUFFER} wanted {kept}")]


# name, edit of the log's text, text one of the problems must carry
COMPLETION = [
    ("done=0", put(done=0), "done record 'done=0' is malformed"),
    ("missing completion", remove("done"), "done=1 is missing"),
    ("duplicate completion", lambda t: t + "done=1\n", "done recorded 2 times"),
    ("misplaced completion", lambda t: t + "tick\n", "done is not the last record"),
    ("malformed completion", lambda t: t.replace("\ndone=1", "\ndone"), "done record 'done' is malformed"),
    ("error with valid completion", before_done("error=injected"), "error='injected'"),
]
FIELDS = [
    ("matching nonnumeric sizes", sizes("abc"), "alloc_size='abc' is not a positive integer"),
    ("matching zero sizes", sizes("0"), "alloc_size='0' is not a positive integer"),
    ("matching negative sizes", sizes("-4"), "alloc_size='-4' is not a positive integer"),
    ("matching nonnumeric heap use", put(hof_heap_before="abc", hof_heap_after="abc"), "hof_heap_before='abc'"),
    ("nonnumeric retry size", put(alloc_retry2_size="nil"), "alloc_retry2_size='nil' is not a positive integer"),
    ("different retry size", put(alloc_retry1_size=16), "alloc_retry1_size=16 differs"),
    ("nonnumeric failed return", put(alloc_return="nil"), "alloc_return='nil' is not a number"),
    ("nonnumeric retry pointer", put(alloc_retry1_return="nil"), "alloc_retry1_return='nil' is not a number"),
    ("misaligned pointer", put(alloc_retry1_return=HEAP_START + 18), "is not aligned"),
    ("pointer above the heap", put(alloc_retry2_return=HEAP_END), "is not a 25276-byte block inside the heap"),
    ("pointer below the first block", put(alloc_retry2_return=HEAP_START), "block inside the heap"),
    ("pointer in IWRAM", put(alloc_retry1_return=0x03000000), "block inside the heap"),
    ("block past the heap end", put(alloc_retry1_return=HEAP_END - 25272), "block inside the heap"),
    ("matching wrong sizes", sizes("4"), "alloc_size=4 differs"),
]
PROBE = [
    ("nonnumeric block count", put(nodebug_blocks_marked="abc"), "nodebug_blocks_marked='abc'"),
    ("no block marked", put(nodebug_blocks_marked=0), "nodebug_blocks_marked='0'"),
    ("nonnumeric storage pointer", put(nodebug_storage_pointer="nil"), "nodebug_storage_pointer='nil'"),
    ("storage pointer set", put(nodebug_storage_pointer=HEAP_START + 16), "is not a null pointer"),
    ("nonnumeric heap use", put(nodebug_heap_before="abc", nodebug_heap_after="abc"), "nodebug_heap_before='abc'"),
]
RECOVERED = [
    ("not reentered", put(nodebug_reentered=0), "nodebug_reentered=0"),
]
# The records run-003's probe script did not write.
LATER = [
    ("no free block list", remove("nodebug_free_blocks_left"), "nodebug_free_blocks_left=None"),
    ("no return address", remove("nodebug_alloc_return_on_stack"), "nodebug_alloc_return_on_stack=None"),
    ("no CPU samples", remove("nodebug_cpu_pc_lr"), "nodebug_cpu_pc_lr=None"),
    ("all later records missing", remove(*LATER_PROBE_FIELDS), "nodebug_cpu_pc_lr=None"),
    # A Thumb address in ROM, from run-004 FireRed's stack, that is not the call site.
    ("unrelated return address", put(nodebug_alloc_return_on_stack="08000793"),
     "nodebug_alloc_return_on_stack='08000793' is not EnterPokeStorage's"),
    ("truncated CPU samples", drop_last_sample, "is not 5 PC/LR samples"),
]
FIRST_FORMAT = [
    ("later record in run-003 format", before_done("nodebug_free_blocks_left="), "is not part of the run-003 format"),
]
NO_RETURN = [
    ("no error", remove("error"), "error=None is not the documented"),
    ("another error", put(error="timed out"), "error='timed out' is not the documented"),
    ("returned after all", put(nodebug_return_screen="storage_menu"), "nodebug_return_screen='storage_menu'"),
    ("record from after the failure", before_done("nodebug_reentered=1"), "must be absent"),
]
GAME_CODE = [
    ("CPU sampled in game code", put(nodebug_cpu_pc_lr=",".join(["080008c0/080004bf"] * 5)),
     "is not BIOS or internal RAM"),
]
LEAK = [
    ("missing visit", remove("leak_visit_30"), "leak_visit_30=None"),
    ("stopped early", remove("leak_completed"), "leak_completed=None"),
    ("malformed visit", put(leak_visit_5="used=abc"), "leak_visit_5='used=abc'"),
    ("failure logged", before_done("leak_failed_visit=19"), "leak_failed_visit='19' was logged"),
]
RETAIL_LEAK = [
    ("no menu failure", put(leak_visit_19="used=115992,largest_free=0,menu_window=19"), "leak_visit_19="),
]
DEFINITIVE_LEAK = [
    ("heap grew", put(leak_visit_40="used=18072,largest_free=96424,menu_window=1"), "leak_visit_40="),
]


def check(rom, name, problems, reason):
    """Print one control's verdict; True if it did not reject for the reason."""
    caught = any(reason in problem for problem in problems)
    print(f"{rom} {name.replace(' ', '-')} "
          f"{'PASS rejected for ' + reason if caught else 'FAIL ' + str(problems)}")
    return not caught


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workdir", default=str(REPO / "build" / "pcwindow-test"))
    parser.add_argument("--roms", nargs="+")
    parser.add_argument("--romdir", type=Path, default=REPO, help="folder holding the run's .gba and .elf pairs")
    parser.add_argument("--msys", default=r"C:\msys64")
    parser.add_argument("--cycles", type=int, default=40)
    parser.add_argument("--control-cycles", type=int, default=5)
    parser.add_argument("--probe", action="store_true", help="logs of run.py --probe")
    parser.add_argument("--no-return", action="store_true", help="with --probe: logs that show no return")
    parser.add_argument("--probe-format", choices=("current", "run-003"), default="current",
                        help="with --no-return: the records the logs must carry")
    parser.add_argument("--leak", action="store_true", help="heap exhaustion logs")
    args = parser.parse_args()
    if (args.no_return and not args.probe) or (args.leak and args.probe):
        parser.error("use --probe, --probe --no-return or --leak")
    first_format = args.probe_format == "run-003"
    if first_format and not args.no_return:
        parser.error("--probe-format run-003 applies to --probe --no-return logs")

    failed = total = 0
    for rom in args.roms or (LEAK_CASES if args.leak else ROMS):
        folder = Path(args.workdir) / rom
        if args.leak:
            folder /= rom.removesuffix("-nop")
        path = folder / "run.log"
        records, faults = read_records(path)
        definitive = rom.startswith("pokefireleafdefinitive")
        cycles = args.cycles if definitive else args.control_cycles
        site = None if args.leak else storage_site(args, rom)
        if args.leak:
            judged = lambda r, f: judge_leak(rom, r, f)
            controls = COMPLETION + LEAK + (DEFINITIVE_LEAK if "definitive" in rom else RETAIL_LEAK)
        elif args.no_return:
            judged = lambda r, f: judge_no_return(r, f, site, first_format)
            # These logs already carry the documented error; a second is a duplicate.
            controls = COMPLETION[:-1] + PROBE + NO_RETURN + [
                ("second error", before_done("error=injected"), "error recorded more than once")]
            controls += FIRST_FORMAT if first_format else LATER + GAME_CODE
        elif args.probe:
            judged = lambda r, f: judge_probe(r, f, site)
            controls = COMPLETION + PROBE + RECOVERED + LATER
        else:
            judged = lambda r, f: judge(rom, r, f, cycles, site)
            controls = COMPLETION + FIELDS + ([] if definitive else retention(2 * cycles * MENU_BUFFER))

        clean = judged(records, faults)
        total += 1
        failed += bool(clean)
        print(f"{rom} unchanged {'FAIL ' + '; '.join(clean) if clean else 'PASS'}")
        if clean:
            continue
        if not (args.probe or args.leak):
            for name, edit, reason in CONTROLS:
                total += 1
                failed += check(rom, name, judged(edit(dict(records)), faults), reason)
        text = path.read_text(errors="replace")
        for name, edit, reason in controls:
            total += 1
            edited = edit(text)
            if edited == text:
                failed += 1
                print(f"{rom} {name.replace(' ', '-')} FAIL the edit changed nothing")
                continue
            failed += check(rom, name, judged(*parse_records(edited)), reason)
    print(f"{total - failed}/{total} passed")
    sys.exit(f"{failed} control(s) failed" if failed else 0)


if __name__ == "__main__":
    main()
