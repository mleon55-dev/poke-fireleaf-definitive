#!/usr/bin/env python3
"""Controls for alloc_paths.py's verdicts: saved logs pass, edited copies must not.

Point --workdir and --romdir at a passing run. The saved files are only read;
every edit is made in memory.
"""
import argparse
import sys
from pathlib import Path

import run
from alloc_paths import JUDGES, MODES, TRACES, facts, selection
from test_replay import COMPLETION, before_done, check, put, remove

HEAP_END = run.HEAP_START + run.HEAP_SIZE
RETURNED = [
    ("storage menu did not return", put(return_screen="callback2_08000000"), "return_screen="),
    ("storage pointer left set", put(storage_pointer=run.HEAP_START + 16), "storage_pointer="),
    ("cursor moved", put(cursor=0), "cursor=0"),
    ("heap grew", put(menu_heap_after=1), "menu_heap_after=1 differs"),
    ("no tasks record", remove("menu_tasks_before"), "menu_tasks_after="),
    ("retry heap grew", put(retry_heap_after=1), "retry_heap_after=1 differs"),
    ("another window count after dismissal", put(retry_extra_windows=2), "retry_extra_windows=2"),
    ("no window count", remove("retry_extra_windows"), "retry_extra_windows=None"),
    ("retry pointer outside heap", put(retry_pointer=HEAP_END), "block inside the heap"),
]
SPECIFIC = {
    "forced": RETURNED + [
        ("no forced failure", put(forced=0), "forced=0"),
        ("allocation succeeded", put(failed_result=run.HEAP_START + 16), "failed_result="),
        ("another size", put(failed_size=4), "failed_size=4"),
        ("another caller never reached", put(failed_entered=1), "failed_entered=1"),
        ("no assert", remove("assert_line"), "assert_line=None"),
        ("exit path not taken", put(exit_calls=0), "exit_calls=0"),
        ("no positive control", remove("control_pointer", "control_result"), "control_pointer=None"),
    ],
    "nop": RETURNED + [
        ("reopen never seen", put(forced_seen=0), "forced_seen='0'"),
        ("no block marked", put(blocks_marked=0), "blocks_marked='0'"),
        ("large block left free", put(free_blocks_left=0x8000), "is not a list of sizes under"),
        ("marks not restored", remove("restored"), "restored=None"),
        ("no exit", put(exit_seen=0), "exit_seen=0"),
    ],
}


def trace_controls(mode, known, records):
    wrong = f"r0={known['request']:08x} r1=00000000 r3=00000000 lr=08000001"
    controls = [
        ("no exception", put(undef_hit=0), "undef_hit=0"),
        ("steps incomplete", remove("trace_complete"), "trace_complete=None"),
        ("exception from elsewhere", put(before_pc="08000002"), "not AGBAssert's 0xEFFF"),
        ("no state at the exception", remove("at_exception"), "state at the exception is missing"),
        ("another assert", put(last_AGBAssert="r0=00000000 r1=000000c3 r3=00000001 lr=00000000"), "last_AGBAssert="),
        ("another caller", put(last_Alloc=wrong), "last_Alloc="),
        ("no allocation seen", remove("last_Alloc"), "last_Alloc=None"),
    ]
    if mode in ("trace_menu", "trace_leak"):
        controls.append(("window for another menu", put(last_AddWindow=wrong), "last_AddWindow="))
    if mode == "trace_leak":
        controls += [("a dismissal missing", remove("dismissed_7"), "17 dismissals"),
                     ("window would fit", put(largest_free=run.MENU_BUFFER + 16), "largest_free="),
                     ("injected after all", before_done("blocks_marked=1"), "must be absent")]
    else:
        controls += [("no block marked", put(blocks_marked=0), "blocks_marked='0'"),
                     ("large block left free", put(free_blocks_left=0x8000), "is not a list of sizes under")]
    if mode == "trace_return":
        controls.append(("no positive control", remove("control_pointer"), "control_pointer=None"))
    if mode == "trace_entry":
        controls.append(("no positive control", remove("control_pointer"), "control_pointer=None"))
    if mode == "trace_menu":
        controls.append(("menu never opened", put(control_presses=0), "control_presses='0'"))
    return controls


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workdir", type=Path, required=True)
    parser.add_argument("--romdir", type=Path, required=True)
    parser.add_argument("--msys", default=r"C:\msys64")
    parser.add_argument("--modes", nargs="+", choices=MODES, required=True)
    parser.add_argument("--roms", nargs="+", default=run.ROMS)
    args = parser.parse_args()

    failed = total = 0
    for mode, rom in selection(args.modes, args.roms):
        known = facts(args.romdir, args.msys, rom)
        path = args.workdir / mode / rom / "run.log"
        text = path.read_text(errors="replace")
        clean = JUDGES[mode](rom, known, *run.parse_records(text))
        total += 1
        failed += bool(clean)
        print(f"{rom} {mode} unchanged {'FAIL ' + '; '.join(clean) if clean else 'PASS'}")
        if clean:
            continue
        controls = COMPLETION + (trace_controls(mode, known, text) if mode in TRACES else SPECIFIC[mode])
        for name, edit, reason in controls:
            total += 1
            edited = edit(text)
            if edited == text:
                failed += 1
                print(f"{rom} {mode} {name.replace(' ', '-')} FAIL the edit changed nothing")
                continue
            failed += check(f"{rom} {mode}", name, JUDGES[mode](rom, known, *run.parse_records(edited)), reason)
    print(f"{total - failed}/{total} passed")
    sys.exit(f"{failed} control(s) failed" if failed else 0)


if __name__ == "__main__":
    main()
