#!/usr/bin/env python3
"""Storage reopen allocation failure, and the path after the assert's 0xEFFF.

Uses run.py's launcher unchanged, with the same .gba and .elf pairs. Every mode
starts a new game with no save file. Modes, kept apart by what they change:

  forced        CB2_ReturnToPokeStorage's Alloc gets an impossible size at a
                breakpoint, and AGBAssert's stop argument is cleared. Debugger
                intervention; the ROM is unmodified.
  nop           The same route on a temporary ROM copy whose 0xEFFF is a no-op.
                Large free blocks are marked used; no breakpoint is set.
  trace_return  Unmodified ROM, no debugger: large free blocks marked used, then
  trace_entry   single steps from CB2_ReturnToPokeStorage, EnterPokeStorage or
  trace_menu    the PC menu's window through the assert and what follows.
  trace_leak    Unmodified retail ROM, button input only: 18 menu dismissals,
                then steps through the 19th menu's failed window.

A trace's PASS means the expected caller, size and assert were reached, and
that the instruction steps, jumps and later samples after 0xEFFF support the
route's outcome: an exception loop after storage entry or summary reopen, and a
running PC menu with window 0 after the menu's window fails. Every logged
state's pc must also be in range and aligned for its cpsr. It is evidence for
the observed interval only.

--replay judges the logs already in --workdir. It writes nothing; a live run
also writes path.txt, the jumps with each address named, beside its log.
"""
import argparse
import bisect
import collections
import functools
import re
import shutil
import sys
from pathlib import Path

import run

HERE = Path(__file__).resolve().parent
TRACES = ("trace_return", "trace_entry", "trace_menu", "trace_leak")
MODES = ("forced", "nop") + TRACES
EXTRA_SYMBOLS = ("CB2_ReturnToPokeStorage CB2_RunPokemonSummaryScreen AllocInternal AddWindow "
                 "CreatePCMainMenu").split()
ASSERT_LINE = 174
UNDEFINED_MODE, IRQ_MODE, SYSTEM_MODE = 0x1B, 0x12, 0x1F
UNDEFINED_VECTOR, SWI_VECTOR, IRQ_VECTOR = 0x04, 0x08, 0x18
BIOS_END = 0x4000
IWRAM_START, IWRAM_END = 0x03000000, 0x03008000
THUMB = 0x20  # cpsr's state bit
# Where a logged state's instruction may be. The exception handler is in the
# BIOS; once the PC menu is running again, its later states are game code.
ANYWHERE, GAME_RUNNING = ("BIOS", "IWRAM", "ROM"), ("IWRAM", "ROM")
# What alloc_paths.lua records after the exception.
FULL_STEPS, PATH_STEPS, MAX_EDGES, LATER_SAMPLES = 96, 2000000, 3000, 8
LOOP_MIN = 1000  # times a jump is taken, at least, to count as the exception loop
STATE_KEYS = ("pc", "cpsr", "sp", "lr", "r0", "r1", "r2", "r3", "r12")


def disassembly(args, rom, function):
    """A function's rows of address, words and text, checked against the .gba."""
    elf, gba = args.romdir / f"{rom}.elf", args.romdir / f"{rom}.gba"
    start, size = run.sized_symbols(args, str(elf))[function]
    code = run.output(args, "objdump", "-d", f"--start-address={start:#x}",
                      f"--stop-address={start + size:#x}", str(elf))
    rows = [(int(address, 16), words.split(), text) for address, words, text
            in re.findall(r"(?m)^\s*([0-9a-f]+):\t([0-9a-f ]+)\t(.*)$", code)]
    built = b"".join(int(word, 16).to_bytes(len(word) // 2, "little") for _, words, _ in rows for word in words)
    if len(built) != size or gba.read_bytes()[start - run.ROM_START:start - run.ROM_START + size] != built:
        sys.exit(f"{rom}: {function} in the .gba does not match the .elf")
    return rows


def call_returns(args, rom, function, callee):
    """Where each call to callee inside function returns, and the literal in r0."""
    rows = disassembly(args, rom, function)
    literals = {address: int(words[0], 16) for address, words, text in rows if text.startswith(".word")}
    found = []
    for i, (_, _, text) in enumerate(rows):
        if not re.match(rf"bl\t.*<{callee}>", text):
            continue
        load = re.match(r"ldr\tr0, \[pc, #\d+\]\s*[@;] \(([0-9a-f]+) ", rows[i - 1][2])
        found.append((rows[i + 1][0], literals.get(int(load[1], 16)) if load else None))
    return found


def symbol_ranges(args, rom):
    """Every sized symbol's (start, size). Two files can have one static name."""
    found = {}
    for line in run.output(args, "nm", "-S", str(args.romdir / f"{rom}.elf")).splitlines():
        parts = line.split()
        if len(parts) == 4:
            found.setdefault(parts[3], []).append((int(parts[0], 16), int(parts[1], 16)))
    return found


def code_kinds(args, rom):
    """Where Thumb code, ARM code and data start, from the ELF's mapping symbols."""
    marks = {}
    for line in run.output(args, "nm", "--special-syms", "-n", str(args.romdir / f"{rom}.elf")).splitlines():
        parts = line.split()
        if len(parts) == 3 and re.fullmatch(r"\$[atd](\..*)?", parts[2]):
            marks[int(parts[0], 16)] = parts[2][1]
    starts = sorted(marks)
    return starts, [marks[start] for start in starts]


def thumb_code(known, address):
    starts, kinds = known["kinds"]
    i = bisect.bisect_right(starts, address) - 1
    return i >= 0 and kinds[i] == "t"


@functools.lru_cache(maxsize=None)
def facts(romdir, msys, rom):
    """The addresses and sizes a verdict depends on, from this ROM and ELF."""
    args = argparse.Namespace(romdir=romdir, msys=msys)
    entry = run.storage_site(args, rom)
    reopen = call_returns(args, rom, "CB2_ReturnToPokeStorage", "Alloc")
    window = call_returns(args, rom, "AddWindow", "Alloc")
    menu = call_returns(args, rom, "CreatePCMainMenu", "AddWindow")
    if len(reopen) != 1 or len(window) != 2 or len(menu) != 1:
        sys.exit(f"{rom}: unexpected calls: reopen {reopen}, window {window}, menu {menu}")
    if reopen[0][1] != entry.request:
        sys.exit(f"{rom}: the two storage allocations ask for different sizes")
    code = run.output(args, "objdump", "-d", "--disassemble=AGBAssert", str(romdir / f"{rom}.elf"))
    illegal = re.findall(r"(?m)^\s*([0-9a-f]+):\s+efff\b", code)
    if len(illegal) != 1:
        sys.exit(f"{rom}: expected one 0xEFFF in AGBAssert")
    # The soft-float routine the stray code returns from, on every route.
    leave = [address for address, _, text in disassembly(args, rom, "__divdi3")
             if re.match(r"pop\t\{.*pc\}", text)]
    idle = call_returns(args, rom, "AgbMain", "WaitForVBlank")
    if len(leave) != 1 or len(idle) != 1:
        sys.exit(f"{rom}: unexpected returns: __divdi3 {leave}, main loop wait {idle}")
    ranges = symbol_ranges(args, rom)
    one = {name: ranges[name][0] for name in ("gTasks", "CreatePCMainMenu", "WaitForVBlank")}
    callbacks = {name: ranges[name][0][0] | 1 for name in ("CB2_Overworld", "CB2_ReturnToPokeStorage")}
    return {"entry": entry, "reopen": reopen[0][0], "request": entry.request,
            "window": window[1][0], "menu": menu[0][0], "illegal": int(illegal[0], 16),
            "code": (romdir / f"{rom}.gba").read_bytes(), "divdi3_return": leave[0], "idle": idle[0][0],
            "fpadd": ranges["_fpadd_parts"], "kinds": code_kinds(args, rom), **one, **callbacks}


def hex_fields(text):
    return {key: int(value, 16) for key, value in re.findall(r"(\w+)=([0-9a-f]{8})\b", text or "")}


def wanted_values(result, problems, wanted):
    problems += [f"{k}={result.get(k)} wanted {v}" for k, v in wanted.items() if result.get(k) != str(v)]


def same(result, problems, before, after, size=False):
    if before not in result or result.get(before) != result.get(after):
        problems.append(f"{after}={result.get(after)} differs from {before}={result.get(before)}")
    elif size:
        run.positive(result, before, problems)


def at_least_one(result, problems, key):
    value = run.number(result.get(key))
    if not value:
        problems.append(f"{key}={result.get(key)!r} is not a positive integer")


def round_trip(result, problems, prefix, request, debugger=False):
    """A successful pass through the route: the positive control."""
    same(result, problems, f"{prefix}_heap_before", f"{prefix}_heap_after", size=True)
    run.heap_block(result, f"{prefix}_pointer", request, problems)
    if debugger:
        run.heap_block(result, f"{prefix}_result", request, problems)
        same(result, problems, f"{prefix}_result", f"{prefix}_pointer")
        wanted_values(result, problems, {f"{prefix}_size": request})
    else:
        at_least_one(result, problems, f"{prefix}_seen")


def recovered(rom, result, problems):
    """Back at the storage menu with nothing changed, then a working visit."""
    definitive = rom.startswith("pokefireleafdefinitive")
    wanted_values(result, problems, {
        "return_screen": "storage_menu", "storage_pointer": 0, "storage_screen_seen": 0, "cursor": 1,
        "input": "1>2>1", "dma_stale_after": 0, "retry_extra_windows": 0 if definitive else 1, "retry_dma_stale": 0})
    for name in ("windows", "heap", "tasks"):
        same(result, problems, f"menu_{name}_before", f"menu_{name}_after", size=name == "heap")


def injected_heap(result, problems):
    at_least_one(result, problems, "blocks_marked")
    wanted_values(result, problems, {"restored": 1})
    left = result.get("free_blocks_left")
    sizes = [run.number(part) for part in left.split(",")] if left else []
    if left is None or any(size is None or size >= 0x1000 for size in sizes):
        problems.append(f"free_blocks_left={left!r} is not a list of sizes under 4096")


def judge_forced(rom, known, result, faults):
    problems = run.completion(result, faults)
    if any(problem.startswith(run.LOG) for problem in problems):
        return problems
    request = known["request"]
    wanted_values(result, problems, {
        "forced": 1, "forced_total": 1, "control_calls": 1, "failed_calls": 2, "retry_calls": 3,
        "control_entered": 1, "failed_entered": 2, "retry_entered": 3, "failed_size": request,
        "failed_result": 0, "assert_line": ASSERT_LINE, "assert_stop": 1, "assert_stop_skipped": 1,
        "exit_calls": 1, "dma_stale_at_exit": 0,
        "alloc_debugger_intervention": "AGBAssert_r3_1_to_0,skipped_illegal_opcode_0xEFFF"})
    round_trip(result, problems, "control", request, debugger=True)
    round_trip(result, problems, "retry", request, debugger=True)
    recovered(rom, result, problems)
    return problems


def judge_nop(rom, known, result, faults):
    problems = run.completion(result, faults)
    if any(problem.startswith(run.LOG) for problem in problems):
        return problems
    wanted_values(result, problems, {"exit_seen": 1})
    at_least_one(result, problems, "forced_seen")
    injected_heap(result, problems)
    round_trip(result, problems, "control", known["request"])
    round_trip(result, problems, "retry", known["request"])
    recovered(rom, result, problems)
    return problems


def parse_state(value):
    """One logged CPU state, or None unless every register is there."""
    match = re.fullmatch(" ".join(rf"{key}=([0-9a-f]{{8}})" for key in STATE_KEYS), value or "")
    return dict(zip(STATE_KEYS, (int(word, 16) for word in match.groups()))) if match else None


def state_problem(known, ahead, pc, cpsr, regions):
    """Why a logged pc cannot go with its cpsr in any of these regions, or None.

    The instruction's address is behind the pc by the logger's read-ahead. It
    must be in a region and aligned for the state the cpsr's Thumb bit gives.
    """
    thumb = cpsr & THUMB
    width = 2 if thumb else 4
    address = pc - (ahead // 2 if thumb else ahead)
    spans = {"BIOS": (0, BIOS_END), "IWRAM": (IWRAM_START, IWRAM_END),
             "ROM": (run.ROM_START, run.ROM_START + len(known["code"]))}
    state = f"pc={pc:08x} cpsr={cpsr:08x}"
    if not any(spans[name][0] <= address < spans[name][1] for name in regions):
        return f"{state} is outside {', '.join(regions)}"
    if address % width:
        return f"{state} is not {width}-byte aligned for {'Thumb' if thumb else 'ARM'} state"
    return None


def exception_site(result, problems):
    """The instruction that raised the exception and the pc's read-ahead, or None.

    The pc read at the exception shows whether mGBA reports the pipeline's pc
    (vector + 4) or the next instruction's. Every later pc is read the same way:
    in ARM state it is that far past the instruction about to run, in Thumb
    state half as far.
    """
    state = parse_state(result.get("at_exception"))
    before = result.get("before_pc", "")
    if not state or not re.fullmatch(r"[0-9a-f]{8}", before):
        problems.append("the state at the exception is missing or malformed")
        return None
    ahead = state["pc"] - UNDEFINED_VECTOR
    if ahead not in (0, 4) or state["cpsr"] & 0x1F != UNDEFINED_MODE:
        problems.append(f"at_exception={result['at_exception']!r} is not the undefined instruction vector")
        return None
    faulting = int(before, 16) - ahead // 2
    if state["lr"] != faulting + 2:
        problems.append(f"lr={state['lr']:08x} at the exception does not follow {faulting:08x}")
    return faulting, ahead


def in_rom(address):
    return run.ROM_START <= address < run.ROM_END


def halfword(code, address):
    at = address - run.ROM_START
    return int.from_bytes(code[at:at + 2], "little")


def signed(value, bits):
    return value - (1 << bits) if value >> (bits - 1) else value


def targets(code, at, lr):
    """Where the Thumb instruction at a ROM address can go; None means anywhere.

    lr is its value before the instruction, or None when the log does not say.
    """
    op = halfword(code, at)
    if op >> 8 == 0xDF:  # swi
        return {SWI_VECTOR}
    if op >> 11 == 0x1F:  # the second half of bl
        if lr is None:
            first = halfword(code, at - 2)
            if first >> 11 != 0x1E:
                return None
            lr = at + 2 + (signed(first & 0x7FF, 11) << 12)
        return {(lr + ((op & 0x7FF) << 1)) & 0xFFFFFFFE}
    if op >> 12 == 0xD and op >> 8 < 0xDE:  # conditional branch
        return {at + 2, at + 4 + (signed(op & 0xFF, 8) << 1)}
    if op >> 11 == 0x1C:  # branch
        return {at + 4 + (signed(op & 0x7FF, 11) << 1)}
    # bx, pop {..., pc}, and add or mov into pc.
    if op >> 7 == 0x8E or op >> 8 == 0xBD or op & 0xFD87 == 0x4487:
        return None
    return {at + 2}


def step_problem(known, ahead, before, after):
    """Why this ROM's code cannot lead from one stepped state to the next, or None."""
    thumb = after["cpsr"] & THUMB
    then = after["pc"] - (ahead // 2 if thumb else ahead)
    if not before["cpsr"] & THUMB:
        # mGBA's handler is not in the ROM; it only runs forwards until it returns.
        if before["pc"] < BIOS_END and after["pc"] < BIOS_END and before["cpsr"] & 0x1F == UNDEFINED_MODE:
            if after["cpsr"] & 0x1F != UNDEFINED_MODE or after["pc"] <= before["pc"]:
                return "is not the handler running on in undefined mode"
        return None
    at = before["pc"] - ahead // 2
    if not in_rom(at):
        return None
    if then == IRQ_VECTOR and after["cpsr"] & 0x1F == IRQ_MODE:
        return None
    code = known["code"]
    op = halfword(code, at)
    wanted = targets(code, at, before["lr"])
    if op >> 7 == 0x8E:  # bx
        register = (op >> 3) & 0xF
        value = before.get("lr" if register == 14 else f"r{register}")
        wanted = None if value is None else {value & 0xFFFFFFFE}
    if wanted is not None and then not in wanted:
        return f"goes to {then:08x}, which the instruction at {at:08x} ({op:04x}) cannot reach"
    if op >> 11 == 0x1E:
        link = at + 4 + (signed(op & 0x7FF, 11) << 12) & 0xFFFFFFFF
    elif op >> 11 == 0x1F:
        link = (at + 2) | 1
    elif op & 0xFD87 == 0x4486:  # add or mov into lr
        link = after["lr"]
    else:
        link = before["lr"]
    if after["lr"] != link:
        return f"has lr={after['lr']:08x} after {at:08x} ({op:04x}), not {link:08x}"
    # push, pop, and add or mov into sp.
    moves_sp = op >> 8 == 0xB0 or op & 0xF600 == 0xB400 or op & 0xFD87 == 0x4485
    if not moves_sp and after["sp"] != before["sp"]:
        return f"changes sp at {at:08x} ({op:04x})"
    return None


def read_steps(known, ahead, faulting, result, problems):
    """The full states after the exception, if they are whole and consistent."""
    names = [f"step_{i:03d}" for i in range(1, FULL_STEPS + 1)]
    extra = sorted(key for key in result if key.startswith("step_") and key not in names)
    states = [parse_state(result.get(name)) for name in names]
    bad = [name for name, state in zip(names, states) if state is None]
    if bad or extra:
        problems.append(f"instruction steps: {len(bad)} missing or malformed {bad[:3]}, {len(extra)} extra {extra[:3]}")
        return None
    for name, state in zip(names, states):
        why = state_problem(known, ahead, state["pc"], state["cpsr"], ANYWHERE)
        if why:
            problems.append(f"{name} {why}")
            return None
    chain = [parse_state(result["at_exception"])] + states
    for i in range(1, len(chain)):
        why = step_problem(known, ahead, chain[i - 1], chain[i])
        if why:
            problems.append(f"{names[i - 1]} {why}")
            return None
    left = next((i for i, state in enumerate(states) if state["pc"] >= BIOS_END), None)
    back = states[left] if left is not None else None
    if not back or not back["cpsr"] & THUMB or back["pc"] - ahead // 2 != faulting - 2:
        problems.append(f"the handler did not return to {faulting - 2:08x}, the halfword before 0xEFFF")
    elif result.get("before_lr") != f"{back['lr']:08x}":
        problems.append(f"{names[left]} returns with lr={back['lr']:08x}, not before_lr={result.get('before_lr')}")
    else:
        landed = states[left + 1]["pc"] - ahead // 2 if left + 1 < len(states) else 0
        if not any(start <= landed < start + size for start, size in known["fpadd"]):
            problems.append(f"the half bl went to {landed:08x}, not into _fpadd_parts")
    return states


Edge = collections.namedtuple("Edge", "source target first count lr sp")


def read_edges(known, ahead, last_step, result, problems):
    """The jump records in the order first taken, if whole and consistent."""
    total = run.number(result.get("edges"))
    found = sorted(key for key in result if key.startswith("edge_"))
    names = [f"edge_{i:04d}" for i in range(1, total + 1)] if total and total < MAX_EDGES else None
    if found != names:
        problems.append(f"jump records: edges={result.get('edges')!r} but {len(found)} edge records, "
                        f"wanted edge_0001 up to fewer than {MAX_EDGES}")
        return None
    pattern = (r"([0-9a-f]{8})>([0-9a-f]{8}) first=([1-9][0-9]{0,6}) count=([1-9][0-9]{0,6}) "
               r"lr=([0-9a-f]{8}) sp=([0-9a-f]{8})")
    edges = []
    for name in names:
        match = re.fullmatch(pattern, result[name])
        if not match:
            problems.append(f"{name}={result[name]!r} is a malformed jump record")
            return None
        edge = Edge(*(int(match[i], 16 if i in (1, 2, 5, 6) else 10) for i in range(1, 7)))
        why = None
        if (edge.target - edge.source) & 0xFFFFFFFF in (0, 2, 4):
            why = "is not a jump"
        elif edges and edge.first <= edges[-1].first:
            why = "is not in the order first taken"
        elif edges and edge.first == edges[-1].first + 1 and edge.source != edges[-1].target:
            why = "does not start where the jump one step before it went"
        elif edge.first + edge.count - 1 > PATH_STEPS:
            why = "counts more steps than were taken"
        elif (in_rom(edge.source - ahead // 2) and thumb_code(known, edge.source - ahead // 2)
                and edge.target != IRQ_VECTOR + ahead):
            at = edge.source - ahead // 2
            then = edge.target - (ahead // 2 if edge.target >= BIOS_END or edge.target < ahead else ahead)
            wanted = targets(known["code"], at, None)
            if wanted == {SWI_VECTOR}:
                then = edge.target - ahead
            if wanted is not None and then not in wanted:
                why = f"cannot be made by the instruction at {at:08x}"
            elif halfword(known["code"], at) >> 11 == 0x1F and wanted and edge.lr != (at + 2) | 1:
                why = f"is a bl whose lr is not {(at + 2) | 1:08x}"
        if why:
            problems.append(f"{name}={result[name]!r} {why}")
            return None
        edges.append(edge)
    if len({edge[:2] for edge in edges}) != len(edges):
        problems.append("a jump is recorded twice")
    elif sum(edge.count for edge in edges) > PATH_STEPS:
        problems.append("the jump counts add up to more steps than were taken")
    elif last_step and not 0 <= edges[0].source - last_step["pc"] <= 4 * (edges[0].first - 1):
        problems.append(f"edge_0001 does not follow on from step_{FULL_STEPS:03d}")
    else:
        return edges
    return None


def later_records(known, ahead, regions, result, problems):
    """after_steps and the later samples as (pc, lr, cpsr), if well formed.

    A pc outside the route's regions or misaligned is a problem, but the
    records are still returned for the route's own checks.
    """
    after = parse_state(result.get("after_steps"))
    if not after:
        problems.append(f"after_steps={result.get('after_steps')!r} is missing or malformed")
    text = result.get("later_pc_lr_cpsr", "")
    sample = r"[0-9a-f]{8}/[0-9a-f]{8}/[0-9a-f]{8}"
    if not re.fullmatch(",".join([sample] * LATER_SAMPLES), text):
        problems.append(f"later_pc_lr_cpsr={text!r} is not {LATER_SAMPLES} PC/LR/CPSR samples")
        return None
    samples = [tuple(int(word, 16) for word in part.split("/")) for part in text.split(",")]
    logged = [("after_steps", after["pc"], after["cpsr"])] if after else []
    logged += [(f"later_pc_lr_cpsr sample {i}", pc, cpsr) for i, (pc, _, cpsr) in enumerate(samples, 1)]
    for name, pc, cpsr in logged:
        why = state_problem(known, ahead, pc, cpsr, regions)
        if why:
            problems.append(f"{name} {why}")
    return (after, samples) if after else None


def outside_game_code(ahead, pc, cpsr):
    """A state the exception loop or an interrupt can show, and no main loop."""
    mode, thumb = cpsr & 0x1F, cpsr & THUMB
    if IWRAM_START <= pc < IWRAM_END:
        return True
    if pc >= BIOS_END:
        return False
    # Undefined or IRQ mode in the BIOS, or running the zeroes-page as Thumb.
    return mode in (UNDEFINED_MODE, IRQ_MODE) or (mode == SYSTEM_MODE and bool(thumb) and pc - ahead // 2 <= 2)


def judge_loop(mode, known, ahead, states, edges, later, result, problems):
    """Storage entry and summary reopen end in an undefined instruction loop."""
    zero = ahead // 2  # the pc read for Thumb code at address 0
    leaving = [e for e in edges if e.source == known["divdi3_return"] + ahead // 2]
    if len(leaving) != 1 or leaving[0].count != 1:
        problems.append(f"the return path: {len(leaving)} jumps leave __divdi3's return, wanted one, taken once")
        return
    parted = leaving[0]
    if mode == "trace_return":
        if parted.target != zero:
            problems.append(f"the return path: __divdi3 returned to {parted.target:08x}, not to address 0")
    else:
        start, size = known["gTasks"]
        if not start <= parted.target - ahead // 2 < start + size:
            problems.append(f"the return path: __divdi3 returned to {parted.target:08x}, not into gTasks")
        elif not any(e.target == zero and in_rom(e.source - ahead // 2) and e.first > parted.first for e in edges):
            problems.append("the return path: no later jump from game code to address 0")
    handler = states[0]["pc"]
    loop = [e for e in edges if e.first > parted.first and e.count >= LOOP_MIN]
    if not (any(e.source == UNDEFINED_VECTOR + ahead and e.target == handler for e in loop)
            and any(e.source < BIOS_END and e.target == zero for e in loop)):
        problems.append(f"no exception loop: the vector and the return to address 0 are not both taken "
                        f"{LOOP_MIN} times after the return")
    after, samples = later
    if not outside_game_code(ahead, after["pc"], after["cpsr"]):
        problems.append(f"after_steps is at {after['pc']:08x}, outside the exception loop")
    stray = [pc for pc, _, cpsr in samples if not outside_game_code(ahead, pc, cpsr)]
    if stray:
        problems.append(f"{len(stray)} later samples are outside the exception loop, first at {stray[0]:08x}")
    if not any(pc < BIOS_END and cpsr & 0x1F == UNDEFINED_MODE for pc, _, cpsr in samples):
        problems.append("no later sample is in undefined mode")


def judge_menu(known, ahead, edges, later, result, problems):
    """A failed menu window returns into CreatePCMainMenu, and the game runs on."""
    def within(name, pc):
        start, size = known[name]
        return start <= pc - ahead // 2 < start + size

    leaving = [e for e in edges if e.source == known["divdi3_return"] + ahead // 2]
    if len(leaving) != 1 or leaving[0].count != 1 or leaving[0].target - ahead // 2 != known["menu"]:
        went = ",".join(f"{e.target:08x}" for e in leaving) or "nowhere"
        problems.append(f"the return path: __divdi3 returned to {went}, not once to CreatePCMainMenu's "
                        f"AddWindow call at {known['menu']:08x}")
        return
    later_edges = [e for e in edges if e.first > leaving[0].first]
    if not any(within("CreatePCMainMenu", e.source) for e in later_edges):
        problems.append("no jump records CreatePCMainMenu running on after the return")
    if not any(within("WaitForVBlank", e.source) for e in later_edges):
        problems.append("no jump records the main loop's wait after the return")
    if any(e.source == UNDEFINED_VECTOR + ahead or e.target == ahead // 2 for e in edges):
        problems.append("a jump records another exception or address 0")
    after, samples = later
    if after["cpsr"] & 0x1F == UNDEFINED_MODE:
        problems.append("after_steps is in undefined mode")
    stray = [pc for pc, lr, cpsr in samples
             if not (cpsr & 0x1F == SYSTEM_MODE and cpsr & THUMB and within("WaitForVBlank", pc)
                     and lr == known["idle"] | 1)]
    if stray:
        problems.append(f"{len(stray)} later samples are not the main loop waiting, first at {stray[0]:08x}")


def judge_after(mode, known, ahead, faulting, result, problems):
    """Everything recorded after 0xEFFF: whole, consistent, and the route's outcome."""
    menu = mode in ("trace_menu", "trace_leak")
    if run.number(result.get("steps_to_exception")) in (None, 0):
        problems.append(f"steps_to_exception={result.get('steps_to_exception')!r} is not a positive integer")
    if result.get("header_9c") != str(known["code"][0x9C]):
        problems.append(f"header_9c={result.get('header_9c')!r} is not this ROM's byte")
    callback = f"{known['CB2_ReturnToPokeStorage' if mode == 'trace_return' else 'CB2_Overworld']:08x}"
    for key in ("callback2_at_exception", "later_callback2"):
        if result.get(key) != callback:
            problems.append(f"{key}={result.get(key)!r} is not the route's callback {callback}")
    task = "state=2,window=0" if menu else "none"
    if result.get("later_menu_task") != task:
        problems.append(f"later_menu_task={result.get('later_menu_task')!r} wanted {task!r}")
    states = read_steps(known, ahead, faulting, result, problems)
    edges = read_edges(known, ahead, states and states[-1], result, problems)
    later = later_records(known, ahead, GAME_RUNNING if menu else ANYWHERE, result, problems)
    if not (states and edges and later):
        return
    if menu:
        judge_menu(known, ahead, edges, later, result, problems)
    else:
        judge_loop(mode, known, ahead, states, edges, later, result, problems)


def judge_trace(mode, rom, known, result, faults):
    problems = run.completion(result, faults)
    if any(problem.startswith(run.LOG) for problem in problems):
        return problems
    wanted_values(result, problems, {"undef_hit": 1, "trace_complete": 1})
    site = exception_site(result, problems)
    if site and site[0] != known["illegal"]:
        problems.append(f"the exception came from {site[0]:08x}, not AGBAssert's 0xEFFF at {known['illegal']:08x}")
    elif site:
        judge_after(mode, known, site[1], site[0], result, problems)
    asserted = hex_fields(result.get("last_AGBAssert"))
    if (asserted.get("r1"), asserted.get("r3")) != (ASSERT_LINE, 1):
        problems.append(f"last_AGBAssert={result.get('last_AGBAssert')!r} is not line {ASSERT_LINE} with stop 1")

    alloc = hex_fields(result.get("last_Alloc"))
    if mode in ("trace_menu", "trace_leak"):
        caller, size = known["window"], run.MENU_BUFFER
        added = hex_fields(result.get("last_AddWindow"))
        if added.get("lr", 0) & ~1 != known["menu"]:
            problems.append(f"last_AddWindow={result.get('last_AddWindow')!r} is not CreatePCMainMenu's call")
    else:
        caller = known["entry"].alloc_return if mode == "trace_entry" else known["reopen"]
        size = known["request"]
    if (alloc.get("lr", 0) & ~1, alloc.get("r0")) != (caller, size):
        problems.append(f"last_Alloc={result.get('last_Alloc')!r} is not {size} bytes from {caller:08x}")

    if mode == "trace_leak":
        dismissed = [i for i in range(1, 19) if result.get(f"dismissed_{i}") == "1"]
        if len(dismissed) != 18:
            problems.append(f"{len(dismissed)} dismissals recorded, wanted 18")
        largest = run.number(result.get("largest_free"))
        if largest is None or largest >= run.MENU_BUFFER:
            problems.append(f"largest_free={result.get('largest_free')!r} still holds the menu's window")
        problems += [f"{key} must be absent: nothing is written to the game"
                     for key in ("blocks_marked", "restored") if key in result]
        return problems
    injected_heap(result, problems)
    if mode == "trace_return":
        round_trip(result, problems, "control", known["request"])
        at_least_one(result, problems, "forced_seen")
    elif mode == "trace_entry":
        run.heap_block(result, "control_pointer", known["request"], problems)
    else:
        at_least_one(result, problems, "control_presses")
    return problems


JUDGES = {"forced": judge_forced, "nop": judge_nop,
          **{mode: functools.partial(judge_trace, mode) for mode in TRACES}}


def symbolizer(args, rom):
    rows = {}
    for line in run.output(args, "nm", "-n", str(args.romdir / f"{rom}.elf")).splitlines():
        parts = line.split()
        if len(parts) == 3 and not parts[2].startswith("$"):
            rows.setdefault(int(parts[0], 16), parts[2])
    starts = sorted(rows)

    def name(address):
        if address < 0x4000:
            return f"BIOS+{address:#x}"
        i = bisect.bisect_right(starts, address) - 1
        if i < 0 or (address >> 24) != (starts[i] >> 24):
            return f"{address:08x}"
        return f"{rows[starts[i]]}+{address - starts[i]:#x}"

    return name


def write_path(args, rom, folder, result):
    """path.txt: the recorded jumps with each address named."""
    name = symbolizer(args, rom)
    ahead = hex_fields(result.get("at_exception")).get("pc", UNDEFINED_VECTOR) - UNDEFINED_VECTOR

    def at(pc):
        # The same convention as exception_site: the next instruction is this far back.
        return f"{pc:08x} {name(pc - ahead // 2 if pc >= 0x4000 else pc - ahead)}"

    lines = [f"rom={rom} pc_read_ahead={ahead}"]
    for key in ("last_Alloc", "last_AddWindow", "last_AGBAssert", "before_pc", "at_exception", "header_9c"):
        lines.append(f"{key}: {result.get(key)}")
    for i in range(1, 97):
        state = hex_fields(result.get(f"step_{i:03d}"))
        if state:
            lines.append(f"step {i:3d} {at(state['pc'])} cpsr={state['cpsr']:08x} lr={state['lr']:08x} "
                         f"sp={state['sp']:08x}")
    lines.append("jumps, in the order first taken:")
    for key in sorted(k for k in result if re.fullmatch(r"edge_\d+", k)):
        match = re.fullmatch(r"([0-9a-f]{8})>([0-9a-f]{8}) first=(\d+) count=(\d+) lr=(\w+) sp=(\w+)", result[key])
        if match:
            source, target = int(match[1], 16), int(match[2], 16)
            lines.append(f"{key[5:]} step={match[3]} x{match[4]} {at(source)} -> {at(target)} lr={match[5]}")
    for key in ("after_steps", "later_pc_lr_cpsr", "later_callback2", "later_menu_task"):
        lines.append(f"{key}: {result.get(key)}")
    (folder / "path.txt").write_text("\n".join(lines) + "\n")


def selection(modes, roms):
    """The (mode, rom) pairs to judge; trace_leak is a retail-only route."""
    pairs = [(mode, rom) for mode in modes for rom in roms
             if not (mode == "trace_leak" and rom.startswith("pokefireleafdefinitive"))]
    if not pairs:
        sys.exit(f"nothing to judge: no selected mode applies to the selected ROMs "
                 f"(modes: {' '.join(modes)}; ROMs: {' '.join(roms)}). trace_leak needs a retail ROM.")
    for mode in modes:
        if not any(mode == judged for judged, _ in pairs):
            print(f"{mode}: skipped, no selected ROM has this route", flush=True)
    return pairs


def compose(args, mode, rom, folder):
    """The launcher's Lua folder: run.py's helpers with this file's scenarios."""
    known = facts(args.romdir, args.msys, rom)
    main = (HERE / "pc_window_test.lua").read_text()
    parts = main.split("local main = coroutine.create(function()")
    if len(parts) != 2:
        sys.exit("pc_window_test.lua changed: its main block was not found")
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "pc_window_test.lua").write_text(
        f"CFG.mode, CFG.returnSite = '{mode}', {known['reopen']}\n" + parts[0]
        + (HERE / "alloc_paths.lua").read_text())
    shutil.copy(HERE / "pc_followup.lua", folder)


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--mgba", default=r"C:\mGBA-0.11.0\mGBA.exe")
    parser.add_argument("--msys", default=r"C:\msys64")
    parser.add_argument("--romdir", type=Path, required=True)
    parser.add_argument("--workdir", type=Path, required=True, help="must be outside %%TEMP%%")
    parser.add_argument("--roms", nargs="+", default=run.ROMS)
    parser.add_argument("--modes", nargs="+", choices=MODES, required=True)
    parser.add_argument("--replay", action="store_true", help="judge existing logs only")
    parser.add_argument("--timeout", type=int, default=900, help="seconds per mGBA run")
    parser.add_argument("--stall", type=int, default=120, help="seconds without a new log line before giving up")
    args = parser.parse_args()

    pairs = selection(args.modes, args.roms)
    run.SYMBOLS += EXTRA_SYMBOLS
    stub, failed, total = None, 0, 0
    for mode, rom in pairs:
        work = args.workdir / mode
        known = facts(args.romdir, args.msys, rom)
        if args.replay:
            result, faults = run.read_records(work / rom / "run.log")
            problems = JUDGES[mode](rom, known, result, faults)
        else:
            work.mkdir(parents=True, exist_ok=True)
            stub = stub or run.build_stub(args, args.workdir)
            compose(args, mode, rom, work / "lua")
            # run.py's launcher, pointed at this folder and this judge.
            run.HERE = work / "lua"
            run.judge = lambda name, result, faults, cycles, site: JUDGES[mode](name, known, result, faults)
            launch = argparse.Namespace(mgba=args.mgba, msys=args.msys, romdir=args.romdir, cycles=1,
                                        control_cycles=1, timeout=args.timeout, stall=args.stall,
                                        probe=False, nop_assert=mode == "nop")
            problems, result = run.run(launch, work, rom, stub)
        total += 1
        failed += bool(problems)
        for problem in problems:
            print(f"{rom}: {mode}: problem: {problem.removeprefix(run.LOG)}", flush=True)
        if mode in TRACES and "at_exception" in result:
            if not args.replay:
                write_path(args, rom, work / rom, result)
            print(f"{rom}: {mode}: {result.get('last_Alloc')} callback2_later={result.get('later_callback2')}",
                  flush=True)
        print(f"{rom} {mode} {'FAIL' if problems else 'PASS'}", flush=True)
    print(f"{total - failed}/{total} passed")
    sys.exit(f"{failed} case(s) failed" if failed else 0)


if __name__ == "__main__":
    main()
