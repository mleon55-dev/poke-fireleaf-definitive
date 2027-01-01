#!/usr/bin/env python3
"""PC storage menu window test: retail 1.1 (control) against FireLeaf Definitive.

Build first (make compare_firered_rev1 compare_leafgreen_rev1
fireleafdefinitive_firered fireleafdefinitive_leafgreen). Each ROM starts a
new game with no save file, so no existing save is read or written. The player
opens the PC in Viridian's Pokemon Center with button presses and dismisses the
storage menu with B, then with SEE YA!, many times. Definitive must release the
window exactly once each time and return to the starting window and heap use.
A breakpoint on RemoveWindow checks that no pending DMA request still reads
from the storage window's tile buffer when it is freed.
Stock is expected to keep one more window and its tile buffer per visit.

Definitive also goes into each of the four storage screens and the player's PC
and back.

Each ROM then runs, in the same session (tests/pcwindow/pc_followup.lua):
a forced failure of the one allocation made on entry to the storage screen,
followed by two successful visits; the Hall of Fame PC on a team saved by the
fixture; and Prof. Oak's PC. Each is followed by another storage visit.

--replay judges the logs already in --workdir without starting mGBA. Except with
--leak, --romdir must then hold the .gba and .elf pairs of that run, from which
the storage allocation's call site and size are read. With --probe --no-return
it expects the shipped ROMs' documented failure instead of a recovery, and
--probe-format run-003 selects the first probe script's fewer records. With --leak it judges the logs of the heap exhaustion probe, which is
not part of this suite (see the checklist).
"""
import argparse
import collections
import importlib.util
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
CASES = ("dismiss", "alloc", "hof", "oak")
# The roamer runner is also called run.py, so load it under another name.
_spec = importlib.util.spec_from_file_location("roamer_run", HERE.parent / "roamer" / "run.py")
_roamer = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_roamer)
autorun_entry, build_stub, read_log, tool = (_roamer.autorun_entry, _roamer.build_stub,
                                             _roamer.read_log, _roamer.tool)

SYMBOLS = """CB2_Overworld CB2_PokeStorage gMain gTasks gWindows gHeap gSaveBlock1Ptr sLockFieldControls
sGlobalScriptContextStatus Task_PCMainMenu Task_MultichoiceMenu_HandleInput RemoveWindow
gDma3Requests ZeroPlayerPartyMons ScriptGiveMon FlagSet SetWarpDestination DoWarp MapGridGetMetatileBehaviorAt
Alloc EnterPokeStorage CB2_ExitPokeStorage gStorage gDecompressionBuffer TrySavingData Task_HofPC_HandleInput
sHofMonPtr sHofGfxPtr ShowFieldMessage AGBAssert""".split()
PLAYER_MENU = "Task_TopMenuHandleInput"
TEXT_PREFIXES = ("Text_Accessed", "Text_HavePokedexRated", "Text_ClosedLinkToProfOaksPC",
                 "Text_AccessWhichPC", "PokedexRating_Text_")
ROMS = ["pokefirered_rev1", "pokeleafgreen_rev1",
        "pokefireleafdefinitive_firered", "pokefireleafdefinitive_leafgreen"]
LEAK_CASES = ROMS + [f"{rom}-nop" for rom in ROMS[:2]]
MAILBOX, STUB, EWRAM_END, STUB_GMAIN = 0x0203FC00, 0x0203FD00, 0x02040000, 0x030030F0

# The heap: ld_script*.ld puts gHeap at the start of EWRAM (fixtures() checks it
# against the ELF), include/malloc.h gives the size, and src/malloc.c rounds a
# request up to 4 bytes behind a 16-byte block header.
HEAP_START, HEAP_SIZE, BLOCK_HEADER = 0x02000000, 0x1C000, 16
ROM_START, ROM_END = 0x08000000, 0x0A000000
MARKED_BLOCK_MIN = 0x1000  # pc_followup.lua marks free blocks at least this big
MENU_BUFFER = 5440         # the storage menu window's tile buffer
LEAK_VISITS, LEAK_FAILS_AT = 40, 19
NO_RETURN_ERROR = "storage menu did not come back after the failed allocation"
PC_LR_SAMPLES = 5          # CPU samples pc_followup.lua takes after the probe
# The probe records added after run-003's script.
LATER_PROBE_FIELDS = ("nodebug_free_blocks_left", "nodebug_alloc_return_on_stack", "nodebug_cpu_pc_lr")
LOG = "log: "              # marks a fault in the log itself, which fails every case
# EnterPokeStorage's Alloc call: where it returns, and how many bytes it asks for.
Site = collections.namedtuple("Site", "alloc_return request")


def case_of(problem):
    """The case a problem belongs to, by the record it names."""
    prefix = problem.split("_", 1)[0]
    return prefix if prefix in CASES else "dismiss"


def verdicts(problems):
    """PASS or FAIL per case."""
    if any(problem.startswith(LOG) for problem in problems):
        return dict.fromkeys(CASES, "FAIL")  # the run stopped, so nothing is verified
    failed = {case_of(problem) for problem in problems}
    return {case: "FAIL" if case in failed else "PASS" for case in CASES}


def number(text):
    """A recorded unsigned decimal, or None if it is anything else."""
    return int(text) if text is not None and re.fullmatch(r"0|[1-9][0-9]{0,9}", text) else None


def positive(records, key, problems):
    value = number(records.get(key))
    if value:
        return value
    problems.append(f"{key}={records.get(key)!r} is not a positive integer")
    return None


def null_pointer(records, key, problems):
    value = number(records.get(key))
    if value is None:
        problems.append(f"{key}={records.get(key)!r} is not a number")
    elif value:
        problems.append(f"{key}={records.get(key)} is not a null pointer")


def heap_block(records, key, size, problems):
    """A pointer Alloc could have returned for a request of this many bytes."""
    text = records.get(key)
    value = number(text)
    length = (size + 3) // 4 * 4
    if value is None:
        problems.append(f"{key}={text!r} is not a number")
    elif value % 4:
        problems.append(f"{key}={text} is not aligned to 4 bytes")
    elif not (HEAP_START + BLOCK_HEADER <= value and value + length <= HEAP_START + HEAP_SIZE):
        problems.append(f"{key}={text} is not a {length}-byte block inside the heap "
                        f"{HEAP_START:08x}-{HEAP_START + HEAP_SIZE:08x}")


def symbols(args, rom):
    text = subprocess.run([tool(args, "nm"), "-n", str(args.romdir / f"{rom}.elf")], check=True,
                          capture_output=True, text=True).stdout
    found, player_pc = {}, False
    for parts in (line.split() for line in text.splitlines()):
        if len(parts) != 3:
            continue
        address, name = int(parts[0], 16), parts[2]
        # Two files have a static of this name; the player's PC one follows this.
        player_pc = player_pc or name == "Task_DrawPlayerPcTopMenu"
        if name == PLAYER_MENU and player_pc and "Task_PlayerPcTopMenu" not in found:
            found["Task_PlayerPcTopMenu"] = address
        elif name in SYMBOLS:
            found[name] = address
    missing = set(SYMBOLS + ["Task_PlayerPcTopMenu"]) - set(found)
    if missing:
        sys.exit(f"{rom}.elf is missing symbols: {sorted(missing)}")
    return found


def output(args, name, *options):
    return subprocess.run([tool(args, name), *options], check=True, capture_output=True, text=True).stdout


def sized_symbols(args, elf):
    """Each sized symbol's address and size."""
    return {p[3]: (int(p[0], 16), int(p[1], 16))
            for p in (line.split() for line in output(args, "nm", "-S", elf).splitlines()) if len(p) == 4}


def storage_site(args, rom):
    """EnterPokeStorage's Alloc call, read from this ROM and ELF pair."""
    elf, gba = args.romdir / f"{rom}.elf", args.romdir / f"{rom}.gba"
    for path in (elf, gba):
        if not path.is_file():
            sys.exit(f"{rom}: {path} is missing; --romdir must hold the .gba and .elf of the run")
    start, size = sized_symbols(args, str(elf))["EnterPokeStorage"]
    code = output(args, "objdump", "-d", f"--start-address={start:#x}", f"--stop-address={start + size:#x}", str(elf))
    rows = [(int(address, 16), words.split(), text) for address, words, text
            in re.findall(r"(?m)^\s*([0-9a-f]+):\t([0-9a-f ]+)\t(.*)$", code)]
    built = b"".join(int(word, 16).to_bytes(len(word) // 2, "little") for _, words, _ in rows for word in words)
    if len(built) != size or gba.read_bytes()[start - ROM_START:start - ROM_START + size] != built:
        sys.exit(f"{rom}: EnterPokeStorage in the .gba does not match the .elf")
    calls = [i for i, (_, _, text) in enumerate(rows) if re.match(r"bl\t.*<Alloc>", text)]
    if len(calls) != 1:
        sys.exit(f"{rom}: expected one Alloc call in EnterPokeStorage, found {len(calls)}")
    # The request is the literal loaded into r0 just before the call.
    load = re.match(r"ldr\tr0, \[pc, #\d+\]\s*[@;] \(([0-9a-f]+) ", rows[calls[0] - 1][2])
    literals = {address: int(words[0], 16) for address, words, text in rows if text.startswith(".word")}
    if not load or int(load[1], 16) not in literals:
        sys.exit(f"{rom}: cannot read the size EnterPokeStorage passes to Alloc")
    return Site(rows[calls[0] + 1][0], literals[int(load[1], 16)])


def fixtures(args, rom, sym, stub):
    """Check the injected ranges against this ELF; find the values only it knows."""
    elf = str(args.romdir / f"{rom}.elf")
    sized = sized_symbols(args, elf)
    ends = [int(p[3], 16) + int(p[2], 16)
            for p in (line.split() for line in output(args, "objdump", "-h", elf).splitlines())
            if len(p) >= 6 and p[0].isdigit() and 0x02000000 <= int(p[3], 16) < EWRAM_END]
    ewram_end = max(ends)
    if ewram_end > MAILBOX or STUB + len(stub) > EWRAM_END:
        sys.exit(f"{rom}: EWRAM ends at {ewram_end:08x}; the mailbox or stub does not fit")
    if sym["gMain"] != STUB_GMAIN:
        sys.exit(f"{rom}: gMain is {sym['gMain']:08x}, but the stub writes {STUB_GMAIN:08x}")
    if sym["gHeap"] != HEAP_START:
        sys.exit(f"{rom}: gHeap is {sym['gHeap']:08x}, but the judge expects {HEAP_START:08x}")
    if sized["gDecompressionBuffer"][1] < 0x2000:
        sys.exit(f"{rom}: gDecompressionBuffer is smaller than the Hall of Fame fixture")
    site = storage_site(args, rom)
    texts = {int(p[0], 16): p[2] for p in (line.split() for line in output(args, "nm", elf).splitlines())
             if len(p) == 3 and p[2].startswith(TEXT_PREFIXES)}
    print(f"{rom}: ewram_end={ewram_end:08x} mailbox={MAILBOX:08x} stub={STUB:08x}+{len(stub)} "
          f"gMain={sym['gMain']:08x} alloc_return={site.alloc_return:08x} request={site.request}", flush=True)
    return site, texts


def parse_records(text):
    """A log's records, and what is wrong with the log's shape.

    run.py's Lua writes "key=value" lines and "tick" heartbeats, and ends with
    one done=1. Only pc_tile is recorded more than once.
    """
    records, faults, completions, last = {}, [], [], None
    for line in filter(None, text.splitlines()):
        key, equals, value = line.partition("=")
        last = line
        if key.strip().lower() == "done":
            completions.append(line)
        elif not equals:
            if line != "tick":
                faults.append(f"{LOG}line {line!r} is not a record")
            continue
        if key in records and key not in ("pc_tile", "done"):
            fault = f"{key} recorded more than once: {records[key]!r} then {value!r}"
            faults.append(LOG + fault if key == "error" else fault)
        records[key] = value
    if not completions:
        faults.append(f"{LOG}no completed run: done=1 is missing")
    faults += [f"{LOG}done record {line!r} is malformed, wanted 'done=1'"
               for line in completions if line != "done=1"]
    if len(completions) > 1:
        faults.append(f"{LOG}done recorded {len(completions)} times: {completions}")
    elif completions and last != completions[0]:
        faults.append(f"{LOG}done is not the last record; {last!r} follows it")
    return records, faults


def read_records(path):
    return parse_records(path.read_text(errors="replace") if path.is_file() else "")


def completion(records, faults, expected_error=None):
    """The one completion check, for every kind of log."""
    problems = list(faults)
    error = records.get("error")
    if expected_error is None:
        if error is not None:
            problems.append(f"{LOG}error={error!r} was logged")
    elif error is None or not error.endswith(expected_error):
        problems.append(f"{LOG}error={error!r} is not the documented {expected_error!r}")
    return problems


def judge(rom, result, faults, cycles, site):
    """Problems with one run's records; an empty list is a pass."""
    definitive = rom.startswith("pokefireleafdefinitive")
    problems = completion(result, faults)
    if any(problem.startswith(LOG) for problem in problems):
        return problems
    # Each stock dismissal, B and SEE YA! alike, keeps a window and its tile buffer.
    kept = 0 if definitive else 2 * cycles
    wanted = {"b_cycles": cycles, "exit_cycles": cycles,
              "extra_windows_after_cycles": kept, "extra_heap_after_cycles": kept * MENU_BUFFER}
    if definitive:
        # Every dismissal: the cycles, four box round trips, two reopenings.
        wanted |= {"reopened": 1, "dma_checks": 2 * cycles + 6}

    wanted |= {"alloc_forced": 1, "alloc_forced_total": 1, "alloc_calls": 3,
               "alloc_assert_line": 174, "alloc_assert_stop": 1, "alloc_assert_stop_skipped": 1,
               "alloc_debugger_intervention": "AGBAssert_r3_1_to_0,skipped_illegal_opcode_0xEFFF",
               "alloc_exit_calls": 1, "alloc_storage_screen_seen": 0, "alloc_storage_pointer": 0,
               "alloc_return_screen": "storage_menu", "alloc_cursor": 2, "alloc_input": "2>3>2",
               "alloc_dma_stale_at_exit": 0, "alloc_dma_stale_after": 0, "alloc_retry_visits": 2,
               "hof_save_status": 1, "hof_species": 19, "hof_mons": 2, "hof_selection": "0>1",
               "hof_return_screen": "top_menu", "hof_pointers_after": "0,0", "hof_dma_stale": 0,
               "oak_return_screen": "top_menu", "oak_dma_stale": 0}
    releases = 1 if definitive else 0
    for visit in (1, 2):
        wanted |= {f"alloc_retry{visit}_releases": releases, f"alloc_retry{visit}_dma_stale": 0}
    for entry in ("hof", "oak"):
        wanted |= {f"{entry}_storage_entered": 1, f"{entry}_storage_releases": releases,
                   f"{entry}_storage_dma_stale": 0}
    problems += [f"{k}={result.get(k)} wanted {v}" for k, v in wanted.items() if result.get(k) != str(v)]

    pairs = [(f"alloc_{n}_before", f"alloc_{n}_after") for n in ("windows", "heap", "tasks")]
    pairs += [(f"{e}_{n}_before", f"{e}_{n}_after") for e in ("hof", "oak")
              for n in ("windows", "heap", "overworld_windows", "overworld_heap")]
    for before, after in pairs:
        if before not in result or after not in result:
            problems.append(f"{before} or {after} missing")
        elif result[before] != result[after]:
            problems.append(f"{after}={result[after]} differs from {before}={result[before]}")
        elif before.endswith("heap_before"):
            positive(result, before, problems)  # two equal values must still be sizes

    null_pointer(result, "alloc_return", problems)
    for key in ("alloc_size", "alloc_retry1_size", "alloc_retry2_size"):
        size = positive(result, key, problems)
        if size is not None and size != site.request:
            problems.append(f"{key}={size} differs from this build's {site.request}-byte request")
    for visit in (1, 2):
        heap_block(result, f"alloc_retry{visit}_return", site.request, problems)
        dma = result.get(f"alloc_retry{visit}_dma", "")
        if not (dma.endswith(",from_buffer:0") if definitive else dma == "not_removed"):
            problems.append(f"alloc_retry{visit}_dma={dma or None}")

    shown = result.get("oak_messages", "").split(",")
    opening = ["Text_AccessedProfOaksPC", "Text_HavePokedexRated", "PokedexRating_Text_SeenXOwnedY"]
    closing = ["Text_ClosedLinkToProfOaksPC", "Text_AccessWhichPC"]
    rating = shown[len(opening):-len(closing)]
    if (shown[:3] != opening or shown[-2:] != closing or not rating
            or not all(name.startswith("PokedexRating_Text_") for name in rating)):
        problems.append(f"oak_messages={','.join(shown) or None} is not the rating dialogue")
    return problems


def probe_fields(result, problems, site, recovered, first_format=False):
    """The allocation and pointer fields of a probe with no debugger."""
    positive(result, "nodebug_blocks_marked", problems)
    positive(result, "nodebug_heap_before", problems)
    null_pointer(result, "nodebug_storage_pointer", problems)
    if first_format:
        problems += [f"{key}={result[key]!r} is not part of the run-003 format"
                     for key in LATER_PROBE_FIELDS if key in result]
        return
    free = result.get("nodebug_free_blocks_left")  # empty when no block is left free
    sizes = [number(part) for part in free.split(",")] if free else []
    if free is None or any(size is None or size >= MARKED_BLOCK_MIN for size in sizes):
        problems.append(f"nodebug_free_blocks_left={free!r} is not a list of sizes under {MARKED_BLOCK_MIN}")
    # The Lua writes this from run.py's configuration, not from a read of the
    # stack, so it shows only that the run watched this build's call site.
    back, expected = result.get("nodebug_alloc_return_on_stack"), f"{site.alloc_return | 1:08x}"
    if back != expected:
        problems.append(f"nodebug_alloc_return_on_stack={back!r} is not EnterPokeStorage's {expected}")
    samples = result.get("nodebug_cpu_pc_lr")
    pairs = [re.fullmatch(r"([0-9a-f]{8})/[0-9a-f]{8}", part) for part in (samples or "").split(",")]
    if len(pairs) != PC_LR_SAMPLES or not all(pairs):
        problems.append(f"nodebug_cpu_pc_lr={samples!r} is not {PC_LR_SAMPLES} PC/LR samples")
    # Documented without a return: the CPU was in BIOS or internal RAM, not in the game's code.
    elif not recovered and not all(int(pair[1], 16) < 0x4000 or 0x03000000 <= int(pair[1], 16) < 0x03008000
                                   for pair in pairs):
        problems.append(f"nodebug_cpu_pc_lr={samples!r} is not BIOS or internal RAM")


def judge_probe(result, faults, site):
    """The failed allocation with no debugger attached, expecting a recovery."""
    problems = completion(result, faults)
    if any(problem.startswith(LOG) for problem in problems):
        return problems
    wanted = {"nodebug_exit_seen": 1, "nodebug_storage_screen_seen": 0,
              "nodebug_return_screen": "storage_menu", "nodebug_cursor": 2, "nodebug_input": "2>3>2",
              "nodebug_reentered": 1, "nodebug_closed": 1}
    problems += [f"{k}={result.get(k)} wanted {v}" for k, v in wanted.items() if result.get(k) != str(v)]
    probe_fields(result, problems, site, recovered=True)
    positive(result, "nodebug_heap_after", problems)
    for name in ("windows", "heap", "tasks"):
        before, after = result.get(f"nodebug_{name}_before"), result.get(f"nodebug_{name}_after")
        if before is None or before != after:
            problems.append(f"nodebug_{name}_after={after} differs from before={before}")
    return problems


def judge_no_return(result, faults, site, first_format=False):
    """The same probe on a shipped ROM: documented not to come back."""
    problems = completion(result, faults, expected_error=NO_RETURN_ERROR)
    if any(problem.startswith(LOG) for problem in problems):
        return problems
    wanted = {"nodebug_exit_seen": 0, "nodebug_storage_screen_seen": 0}
    problems += [f"{k}={result.get(k)} wanted {v}" for k, v in wanted.items() if result.get(k) != str(v)]
    probe_fields(result, problems, site, recovered=False, first_format=first_format)
    screen = result.get("nodebug_return_screen", "")
    match = re.fullmatch(r"callback2_([0-9a-f]{8})", screen)
    if not match or not ROM_START <= int(match[1], 16) < ROM_END:
        problems.append(f"nodebug_return_screen={screen!r} does not show the storage menu missing")
    problems += [f"nodebug_{name}={result.get(f'nodebug_{name}')!r} must be absent after no return"
                 for name in ("cursor", "windows_after", "heap_after", "tasks_after", "input",
                              "reentered", "closed") if f"nodebug_{name}" in result]
    return problems


def judge_leak(case, result, faults):
    """The heap exhaustion probe: storage menu dismissals by button input.

    Retail keeps one menu buffer a visit until visit 19 cannot allocate, and
    carries on. Definitive's heap does not move. Window 0 is what the shipped
    retail ROM stored for the failed menu; a copy without 0xEFFF stores 255,
    AddWindow's failure value.
    """
    problems = completion(result, faults)
    if any(problem.startswith(LOG) for problem in problems):
        return problems
    problems += [f"{k}={result[k]!r} was logged" for k in ("leak_failed_visit", "leak_error") if k in result]
    if result.get("leak_completed") != str(LEAK_VISITS):
        problems.append(f"leak_completed={result.get('leak_completed')!r} wanted {LEAK_VISITS}")
    visits = {f"leak_visit_{i}" for i in range(1, LEAK_VISITS + 1)}
    problems += [f"{key}={result[key]!r} is beyond visit {LEAK_VISITS}"
                 for key in result if key.startswith("leak_visit_") and key not in visits]
    start = re.fullmatch(r"used=([1-9][0-9]{0,9}),largest_free=([1-9][0-9]{0,9})", result.get("leak_start", ""))
    if not start:
        return problems + [f"leak_start={result.get('leak_start')!r} is malformed"]
    used, free = int(start[1]), int(start[2])
    definitive = case.startswith("pokefireleafdefinitive")
    fits = free // (MENU_BUFFER + BLOCK_HEADER)
    if not definitive and fits + 1 != LEAK_FAILS_AT:
        problems.append(f"leak_start={result['leak_start']!r} does not put the failure at visit {LEAK_FAILS_AT}")
    for i in range(1, LEAK_VISITS + 1):
        kept = 0 if definitive else min(i, fits)
        window = 1 if definitive else i if i <= fits else 255 if case.endswith("-nop") else 0
        wanted = (f"used={used + kept * MENU_BUFFER},"
                  f"largest_free={free - kept * (MENU_BUFFER + BLOCK_HEADER)},menu_window={window}")
        if result.get(f"leak_visit_{i}") != wanted:
            problems.append(f"leak_visit_{i}={result.get(f'leak_visit_{i}')!r} wanted {wanted!r}")
    return problems


def nop_assert(args, rom, path):
    """Replace the assert's illegal opcode 0xEFFF with a no-op in this ROM copy."""
    elf = str(args.romdir / f"{rom}.elf")
    code = output(args, "objdump", "-d", "--disassemble=AGBAssert", elf)
    found = re.findall(r"^\s*([0-9a-f]+):\s+efff\b", code, re.MULTILINE)
    if len(found) != 1:
        sys.exit(f"{rom}: expected one 0xEFFF in AGBAssert, found {len(found)}")
    offset = int(found[0], 16) - 0x08000000
    data = bytearray(path.read_bytes())
    if data[offset:offset + 2] != b"\xff\xef":
        sys.exit(f"{rom}: ROM bytes at {offset:#x} are not 0xEFFF")
    data[offset:offset + 2] = b"\xc0\x46"
    path.write_bytes(data)
    print(f"{rom}: PATCHED ROM COPY: 0xEFFF at {int(found[0], 16):08x} replaced by a no-op; "
          "this is not the shipped ROM", flush=True)


def run(args, work, rom, stub):
    kind = "fireleafdefinitive" if rom.startswith("pokefireleafdefinitive") else "stock"
    folder = work / rom
    shutil.rmtree(folder, ignore_errors=True)
    folder.mkdir()
    path = Path(shutil.copy(args.romdir / f"{rom}.gba", folder))
    if args.nop_assert:
        nop_assert(args, rom, path)
    log, script = folder / "run.log", work / "autorun.lua"
    cycles = args.cycles if kind == "fireleafdefinitive" else args.control_cycles
    sym = symbols(args, rom)
    site, texts = fixtures(args, rom, sym, stub)
    table = ",".join(f"{k}={v}" for k, v in sym.items())
    names = ",".join(f"[{address}]='{name}'" for address, name in texts.items())
    cfg = (f"local CFG = {{probe={str(args.probe).lower()}, kind='{kind}', cycles={cycles}, log=[[{log}]], dir=[[{folder.as_posix()}]], "
           f"stub={{{','.join(map(str, stub))}}}, sym={{{table}}}, allocReturn={site.alloc_return}, "
           f"texts={{{names}}}}}\n")
    main_script = (HERE / "pc_window_test.lua").read_text()
    script.write_text(cfg + main_script.replace("--[[FOLLOWUP]]", (HERE / "pc_followup.lua").read_text(), 1))
    settings = Path(args.mgba).parent / "qt.ini"
    saved = settings.read_bytes() if settings.exists() else None
    try:
        settings.write_text(autorun_entry(script))
        command = [args.mgba]
        for option in ("videoSync=0", "audioSync=0", "mute=1", "fpsTarget=600"):
            command += ["-C", option]
        process = subprocess.Popen(command + [str(path)])
        try:
            deadline = time.time() + args.timeout
            size, changed = -1, time.time()
            while time.time() < deadline and process.poll() is None and "done" not in read_log(log):
                time.sleep(0.5)
                grown = log.stat().st_size if log.exists() else 0
                if grown != size:
                    size, changed = grown, time.time()
                elif time.time() - changed > args.stall:
                    print(f"{rom}: stalled, no new log line for {args.stall}s", flush=True)
                    break
        finally:
            if process.poll() is None:
                process.kill()  # only the mGBA process started here
                process.wait()
    finally:
        if saved is None:
            settings.unlink(missing_ok=True)
        else:
            settings.write_bytes(saved)
    result, faults = read_records(log)
    if "alloc_debugger_intervention" in result:
        print(f"{rom}: DEBUGGER INTERVENTION on the forced failure: {result['alloc_debugger_intervention']}; "
              "recovery after the assert is not shown for normal play or hardware", flush=True)
    problems = judge_probe(result, faults, site) if args.probe else judge(rom, result, faults, cycles, site)
    problems = [f"{p} (see {log})" if p.startswith(LOG) else p for p in problems]
    return problems, result


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--mgba", default=r"C:\mGBA-0.11.0\mGBA.exe")
    parser.add_argument("--msys", default=r"C:\msys64")
    parser.add_argument("--workdir", default=str(REPO / "build" / "pcwindow-test"),
                        help="must be outside %%TEMP%%, or mGBA stops on a warning dialog")
    parser.add_argument("--roms", nargs="+", help="default: all four (with --leak, also both -nop copies)")
    parser.add_argument("--romdir", type=Path, default=REPO, help="folder holding the .gba and .elf pairs")
    parser.add_argument("--probe", action="store_true",
                        help="only the failed allocation, with no breakpoints and so no debugger")
    parser.add_argument("--nop-assert", action="store_true",
                        help="with --probe: run a ROM copy whose assert does not execute 0xEFFF")
    parser.add_argument("--replay", action="store_true", help="judge existing logs only")
    parser.add_argument("--no-return", action="store_true",
                        help="with --probe --replay: expect the documented failure to return")
    parser.add_argument("--probe-format", choices=("current", "run-003"), default="current",
                        help="with --no-return: the records the logs must carry")
    parser.add_argument("--leak", action="store_true",
                        help="with --replay: judge heap exhaustion logs, at WORKDIR/CASE/ROM/run.log")
    parser.add_argument("--cycles", type=int, default=40,
                        help="Definitive visits per dismissal method; more than the 32 window slots")
    parser.add_argument("--control-cycles", type=int, default=5,
                        help="stock visits per method; each leaks, so keep this small")
    parser.add_argument("--timeout", type=int, default=900, help="seconds per mGBA run")
    parser.add_argument("--stall", type=int, default=120, help="seconds without a new log line before giving up")
    args = parser.parse_args()
    if args.nop_assert and not args.probe:
        parser.error("--nop-assert is a control for --probe")
    if args.no_return and not (args.probe and args.replay):
        parser.error("--no-return judges --probe --replay logs")
    if args.probe_format != "current" and not args.no_return:
        parser.error("--probe-format run-003 applies to --probe --replay --no-return logs")
    if args.leak and (args.probe or not args.replay):
        parser.error("--leak judges logs with --replay, and not with --probe")
    if args.roms is None:
        args.roms = LEAK_CASES if args.leak else ROMS

    work = Path(args.workdir)
    work.mkdir(parents=True, exist_ok=True)
    stub = None if args.replay else build_stub(args, work)
    failed = 0
    mode = "leak" if args.leak else "no_return" if args.no_return else "nodebug" if args.probe else None
    for rom in args.roms:
        if args.replay:
            name = rom.removesuffix("-nop") if args.leak else rom
            folder = work / rom / name if args.leak else work / rom
            result, faults = read_records(folder / "run.log")
            cycles = args.cycles if rom.startswith("pokefireleafdefinitive") else args.control_cycles
            site = None if args.leak else storage_site(args, rom)
            if args.leak:
                problems = judge_leak(rom, result, faults)
            elif args.no_return:
                problems = judge_no_return(result, faults, site, args.probe_format == "run-003")
            elif args.probe:
                problems = judge_probe(result, faults, site)
            else:
                problems = judge(rom, result, faults, cycles, site)
        else:
            problems, result = run(args, work, rom, stub)
        failed += bool(problems)
        if not mode:
            detail = " ".join(f"{k}={result.get(k)}" for k in
                              ("b_cycles", "exit_cycles", "extra_windows_after_cycles",
                               "extra_heap_after_cycles", "dma_checks"))
            print(f"{rom}: {detail}", flush=True)
        for problem in problems:
            where = mode or ("log" if problem.startswith(LOG) else case_of(problem))
            print(f"{rom}: {where}: problem: {problem.removeprefix(LOG)}", flush=True)
        cases = {mode: "FAIL" if problems else "PASS"} if mode else verdicts(problems)
        for case, verdict in cases.items():
            print(f"{rom} {case} {verdict}", flush=True)
    sys.exit(f"{failed} case(s) failed" if failed else 0)


if __name__ == "__main__":
    main()
