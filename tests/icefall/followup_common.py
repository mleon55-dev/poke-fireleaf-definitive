"""Runner, judge and offline controls shared by the two follow-up test suites.

A case is a list of phases; each phase is one mGBA process running a list of
operations on one ROM (see followup.lua). The same operations list says what
the log must hold: the "E|" state lines and "B|" function hits in this exact
order, with the named fields equal. The judge is used for live runs and for
--replay, so an archived log is judged by the same rules.

A Continue phase must also still have the source save its case definition names,
and an "input.sav.sha256" holding that save's SHA-256.
"""
import argparse
import hashlib
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
sys.path.insert(0, str(HERE.parent / "roamer"))
from run import autorun_entry, tool  # noqa: E402

ROMS = {
    "pokefirered_rev1": ("retail", "firered"),
    "pokeleafgreen_rev1": ("retail", "leafgreen"),
    "pokefireleafdefinitive_firered": ("definitive", "firered"),
    "pokefireleafdefinitive_leafgreen": ("definitive", "leafgreen"),
}
RETAIL = {version: name for name, (role, version) in ROMS.items() if role == "retail"}

SYMBOLS = """CB2_Overworld BattleMainCB2 gMain gTasks gSaveBlock1Ptr gObjectEvents gPlayerAvatar VMap
sLockFieldControls gPaletteFade gRngValue gBattlerControllerFuncs gBattleOutcome Random gQuestLogState
gSaveCounter gSaveFileStatus sStartMenuCursorPos sStartMenuOrder gPlayerParty gPlayerPartyCount
sRoamerLocation sWildEncounterData DoWildEncounterRateDiceRoll HandleInputChooseAction
DoStandardWildBattle StartRoamerBattle EggHatch DoPoisonFieldEffect TryStartQuestLogPlayback
Task_BeginQuestLogPlayback CB2_ContinueSavedGame CB2_EnterFieldFromQuestLog CB2_OpenFlyMap
FieldCallback_Teleport ZeroPlayerPartyMons ScriptGiveMon ScriptSetMonMoveSlot ScriptGiveEgg SetMonData
GetMonData3 FlagSet VarSet AddBagItem SetWarpDestination DoWarp InitRoamer""".split()

# Unused top of EWRAM: mailbox, fixture byte and the call stub. The other
# suites' mailbox at 0x0203FC00 overlaps the end of libc's unused mallinfo.
SCRATCH_RANGE = (0x0203FE00, 0x02040000)
STUB_GMAIN = 0x030030F0  # assembled into followup_stub.s


class Phase:
    def __init__(self, name, ops, rom="self", save=None):
        self.name, self.ops, self.rom, self.save = name, ops, rom, save

    def expected(self):
        """The E and B lines this phase's log must hold, in order."""
        wanted = []
        for op in self.ops:
            kind = op[0]
            if kind == "ev":
                wanted.append(("E", op[1], op[3] if len(op) > 3 else {}))
            elif kind == "hit":
                wanted.append(("B", op[1], op[2] if len(op) > 2 else {}))
            elif kind == "save":
                wanted.append(("E", "saved", op[1] if len(op) > 1 else {}))
            elif kind == "battle":
                wanted.append(("E", "battle_end", {"outcome": op[2]}))
            elif kind == "push":
                wanted.append(("E", op[1], op[3]))
                wanted.append(("E", op[1] + "_moved", {"moved": "1"}))
            elif kind == "explore":
                wanted.append(("E", "explore", {"escaped": op[1]}))
            elif kind == "playback":
                wanted.append(("E", "playback", op[1]))
        return wanted

    def lua_ops(self):
        out = []
        for op in self.ops:
            kind = op[0]
            if kind in ("hit", "playback"):
                continue  # expectations only; breakpoints and continue write these
            if kind == "ev":
                op = ("ev", op[1], list(op[2]) if len(op) > 2 else [])
            elif kind == "save":
                op = ("save",)
            elif kind == "battle":
                op = ("battle", op[1])
            elif kind == "push":
                op = ("push", op[1], op[2])
            elif kind == "explore":
                op = ("explore",)
            out.append(op)
        return out


def lua(value):
    if isinstance(value, (list, tuple)):
        return "{" + ",".join(lua(v) for v in value) + "}"
    if isinstance(value, str):
        return "'" + value.replace("\\", "\\\\").replace("'", "\\'") + "'"
    return str(int(value))


STARTED = "started=1"  # the first line of every log
START_LIKE = re.compile(r"\s*started\b", re.I)
MARKERS = ("completed=1", "done=1")  # the script writes them in this order, last
MARKER_LIKE = re.compile(r"\s*(completed|done)\b", re.I)
# The three kinds of "T|" line followup.lua writes. Nothing else may be in a log.
TRACE = re.compile(
    r"T\|(?:op[0-9]{3,}\|[a-z]+\|frame=[0-9]+"
    r"|load_status=[0-9]+"
    r"|[0-9]{6,}\|field=[01]\|map=[0-9]+\.[0-9]+\|pos=(?:-|-?[0-9]+,-?[0-9]+)\|locked=[0-9]+\|ql=[0-9]+"
    r"(?:\|ice=(?:-|[TCH?]{9})\|flags=[01]{9}\|temp1=[0-9]+)?)")
LOADED = "1"  # SAVE_STATUS_OK
RECEIPT = "input.sav.sha256"  # run_phase writes it beside the save it copied in
DIGEST = re.compile(rb"([0-9a-f]{64})(?:\r?\n)?")
SCENE_LIST = re.compile(r"(?:0|[1-9][0-9]*)(?:,(?:0|[1-9][0-9]*)){3}")  # one type per Quest Log scene
SCENE_BYTE = "scene types in 0-255"  # followup.lua reads each one with read8
ERROR_LIKE = re.compile(r"\s*error\s*=", re.I)
RECORD_LIKE = re.compile(r"\s*[EB]\|")
NAME = re.compile(r"[A-Za-z_]\w*", re.ASCII)  # record names and keys
VALUE = re.compile(r"[!-<>-~]+")  # printable ASCII without space or "="


def record(row):
    """(kind, name, fields) of one "E|" or "B|" row; ValueError says what is wrong."""
    kind, name, *parts = row.split("|")
    if kind not in ("E", "B"):
        raise ValueError("text before the record")
    if not NAME.fullmatch(name):
        raise ValueError(f"invalid record name {name!r}")
    fields = {}
    for part in parts:
        key, equals, value = part.partition("=")
        # "maps" is empty when a playback showed no map.
        if not (equals and NAME.fullmatch(key) and (VALUE.fullmatch(value) or (key == "maps" and not value))):
            raise ValueError(f"malformed field {part!r}")
        if key in fields:
            raise ValueError(f"duplicate key {key!r}")
        fields[key] = value
    return kind, name, fields


def parse(text):
    """(records, problems): the records of one log, and what is wrong with its
    form. A good log has "started=1" on its first line and nowhere else, then
    only well-formed records and "T|" lines, then "completed=1" and "done=1" as
    its last two lines, and no script error."""
    records, problems, markers, last = [], [], {marker: [] for marker in MARKERS}, 0
    rows, starts = text.removesuffix("\n").split("\n"), []
    for number, row in enumerate(rows, 1):
        if RECORD_LIKE.match(row):
            last = number
            try:
                records.append(record(row))
            except ValueError as error:
                problems.append(f"line {number} ({'|'.join(row.split('|')[:2])!r}): {error}")
        elif ERROR_LIKE.match(row):
            problems.append(f"line {number}: script error: {row.partition('=')[2]}")
        elif row in MARKERS:
            markers[row].append(number)
        elif MARKER_LIKE.match(row):
            problems.append(f"line {number}: malformed completion marker {row!r}")
        elif row == STARTED:
            starts.append(number)
        elif START_LIKE.match(row):
            problems.append(f"line {number}: malformed start marker {row!r}")
        elif not TRACE.fullmatch(row):
            problems.append(f"line {number}: unrecognised line {row!r}")
    if len(starts) != 1:
        problems.append(f"{len(starts)} {STARTED} markers (lines {starts}), wanted one")
    elif starts[0] != 1:
        problems.append(f"line {starts[0]}: {STARTED} is not the first line")
    if rows[-2:] != list(MARKERS):
        problems.append("completed=1 and done=1 are not the last two lines")
    for marker, found in markers.items():
        if len(found) != 1:
            problems.append(f"{len(found)} {marker} markers (lines {found}), wanted one")
    completed, done = markers.values()
    if len(completed) == 1 and completed[0] < last:
        problems.append(f"line {completed[0]}: completed=1 is before the record on line {last}")
    if len(completed) == len(done) == 1 and done[0] < completed[0]:
        problems.append(f"line {done[0]}: done=1 is before completed=1 on line {completed[0]}")
    return records, problems


def continues(phase):
    return any(op[0] == "continue" for op in phase.ops)


def load_problems(text):
    """A Continue must show one successful load, before the Quest Log check."""
    rows = text.split("\n")
    loads = [i for i, row in enumerate(rows) if row.startswith("T|load_status=")]
    if len(loads) != 1:
        return [f"{len(loads)} load_status records (lines {[i + 1 for i in loads]}), wanted one"]
    status = rows[loads[0]].partition("=")[2]
    if status != LOADED:
        return [f"load_status is {status!r}, wanted {LOADED!r}"]
    if any(row.startswith("B|ql_check|") for row in rows[:loads[0]]):
        return ["load_status is not before ql_check"]
    return []


def judge(phase, text):
    """Problems with one phase's log; empty when it shows what the phase requires."""
    lines, problems = parse(text)
    if problems:
        return problems  # the contents of a badly formed log are not judged
    if continues(phase):
        problems = load_problems(text)
    wanted = phase.expected()
    names = [f"{k}|{n}" for k, n, _ in lines]
    want_names = [f"{k}|{n}" for k, n, _ in wanted]
    if names != want_names:
        return problems + [f"records {names}, wanted {want_names}"]
    for (_, name, got), (_, _, need) in zip(lines, wanted):
        # The recap and no-recap expectations apply only to a real scene list.
        if name == "ql_check":
            scenes, unmet = got.get("scenes", ""), None
            if not SCENE_LIST.fullmatch(scenes):
                unmet = "four numeric scene types"
            # Length first: int() raises on a number thousands of digits long.
            elif any(len(number) > 3 or int(number) > 255 for number in scenes.split(",")):
                unmet = SCENE_BYTE
            if unmet:
                problems.append(f"{name}: scenes is {got.get('scenes')!r}, wanted {unmet}")
                continue
        for key, value in need.items():
            found = got.get(key)
            if value.startswith("~"):
                ok = found is not None and value[1:] in found.split(">")
            elif value.startswith("!"):
                ok = found is not None and found != value[1:]
            else:
                ok = found == value
            if not ok:
                problems.append(f"{name}: {key} is {found!r}, wanted {value!r}")
    return problems


def mutations(phase, text):
    """(label, edited log) pairs that the judge must reject."""
    rows = text.splitlines()
    judged = [i for i, row in enumerate(rows) if row.startswith(("E|", "B|"))]
    wanted = phase.expected()

    def edit(index, row):
        return "\n".join(rows[:index] + ([row] if row is not None else []) + rows[index + 1:]) + "\n"

    for n, index in enumerate(judged):
        kind, name, need = wanted[n]
        yield f"missing {kind}|{name}", edit(index, None)
        yield f"repeated {kind}|{name}", edit(index, rows[index] + "\n" + rows[index])
        parts = rows[index].split("|")
        for key, value in need.items():
            position = next(i for i, p in enumerate(parts) if p.startswith(key + "="))
            if value.startswith("!"):
                wrong = value[1:]
            elif value.startswith("~"):
                wrong = "9.9"
            elif key == "map":
                wrong = "9.9"
            elif key == "pos":
                x, y = value.split(",")
                wrong = f"{int(x) + 1},{y}"
            else:
                wrong = value + "1"
            changed = parts[:position] + [f"{key}={wrong}"] + parts[position + 1:]
            yield f"wrong {name}.{key}", edit(index, "|".join(changed))
    done = rows.index("completed=1")
    yield "no completion", edit(done, None)
    yield "script error added", edit(done, "error=injected\ncompleted=1")
    if any(name == "continue_direct" for _, name, _ in wanted):
        # A recap load claimed to be a load without one.
        index = judged[[n for _, n, _ in wanted].index("continue_direct")]
        yield "recap load relabeled", edit(index, "B|ql_field")
        yield "recap hit added", edit(index, rows[index] + "\nB|ql_begin")


def form_mutations(text):
    """(label, edited log, diagnostic) for a log that passed: each copy is badly
    formed, and the judge must reject it with that diagnostic."""
    rows = text.splitlines()
    records = [i for i, row in enumerate(rows) if row.startswith(("E|", "B|"))]
    completed, done = (rows.index(marker) for marker in MARKERS)

    def log(new):
        return "\n".join(new) + "\n"

    def edit(index, *new):
        return log(rows[:index] + list(new) + rows[index + 1:])

    def move(marker, before):
        rest = [row for row in rows if row != marker]
        return log(rest[:before] + [marker] + rest[before:])

    early = "completed=1 is before the record"
    yield "completion before the last record", move("completed=1", records[-1]), early
    yield "completion before all records", move("completed=1", records[0]), early
    yield "both markers before all records", log(
        rows[:records[0]] + list(MARKERS) + [r for r in rows[records[0]:] if r not in MARKERS]), early
    yield "markers reversed", log(
        [MARKERS[1] if i == completed else MARKERS[0] if i == done else r for i, r in enumerate(rows)]), \
        "done=1 is before completed=1"
    yield "done first", move("done=1", 0), "done=1 is before completed=1"
    yield "no done", edit(done), "0 done=1 markers"
    for marker, index in zip(MARKERS, (completed, done)):
        yield f"repeated {marker}", edit(index, marker, marker), f"2 {marker} markers"
    yield "completed=1 repeated after done", log(rows + ["completed=1"]), "2 completed=1 markers"
    bad = "malformed completion marker"
    yield "done=0 before done=1", edit(done, "done=0", "done=1"), bad
    yield "done=0 after done=1", edit(done, "done=1", "done=0"), bad
    for index, values in ((completed, ("completed=0", "completed", "completed=1 ", " completed=1", "Completed=1")),
                          (done, ("done=0", "done=10", "done", "done = 1"))):
        for value in values:
            yield f"marker {value!r}", edit(index, value), bad
    yield "error after done", log(rows + ["error=injected"]), "script error"

    for i in records:
        kind, name, fields = record(rows[i])
        parts = rows[i].split("|")
        where = f"{kind}|{name} line {i + 1}"
        if "map" in fields:
            same, other = f"map={fields['map']}", "map=9.9"
            position = parts.index(same)
            for label, extra, at in (("identical", same, position), ("wrong before right", other, position),
                                     ("right before wrong", other, position + 1)):
                yield f"duplicate map, {label}, {where}", edit(i, "|".join(parts[:at] + [extra] + parts[at:])), \
                    "duplicate key 'map'"
        if kind == "B":
            yield f"stray field, {where}", edit(i, rows[i] + "|junk"), "malformed field"
            for key, value in fields.items():
                yield f"duplicate {key}, {where}", edit(i, rows[i] + f"|{key}={value}"), f"duplicate key '{key}'"
    for i in sorted({records[0], records[-1]}):
        kind, name, _ = record(rows[i])
        parts = rows[i].split("|")
        for field in ("junk", "", "=1", "extra=", "extra=1=2", "a b=1", "extra=1 "):
            yield f"field {field!r}, line {i + 1}", edit(i, f"{rows[i]}|{field}"), "malformed field"
        for label, value in (("empty", ""), ("spaced", f"{name} x")):
            yield f"{label} record name, line {i + 1}", edit(i, "|".join([kind, value] + parts[2:])), \
                "invalid record name"
        yield f"indented record, line {i + 1}", edit(i, " " + rows[i]), "text before the record"


def boundary_mutations(text):
    """(label, edited log, diagnostic) for a log that passed: the start marker, the
    last two lines or a line that is no record is wrong."""
    rows = text.removesuffix("\n").split("\n")
    body = rows[1:-2]

    def log(*parts):
        return "\n".join(row for part in parts for row in part) + "\n"

    head, tail = [STARTED], list(MARKERS)
    yield "no start", log(body, tail), "0 started=1 markers"
    yield "start repeated at once", log(head, head, body, tail), "2 started=1 markers"
    yield "start repeated before completion", log(head, body, head, tail), "2 started=1 markers"
    for value in ("started=0", "started", "started=1 ", " started=1", "Started=1", "started = 1"):
        yield f"start {value!r}", log([value], body, tail), "malformed start marker"
        yield f"extra start {value!r}", log(head, [value], body, tail), "malformed start marker"
    moved = "started=1 is not the first line"
    yield "start on line 2", log(body[:1], head, body[1:], tail), moved
    yield "start before completion", log(body, head, tail), moved
    yield "start after done", log(body, tail, head), moved
    yield "blank line before start", log([""], rows), moved
    record_row = next(row for row in reversed(body) if RECORD_LIKE.match(row))
    ending = "are not the last two lines"
    for label, row in (("trace", body[0]), ("record", record_row), ("blank line", ""), ("text", "junk")):
        yield f"trailing {label}", log(rows, [row]), ending
    yield "trace between the markers", log(head, body, tail[:1], body[:1], tail[1:]), ending
    for row in ("B |ql_begin", "B |continue_direct", "E |explore", "b|ql_begin", "Bql_begin", "junk", "",
                "T |load_status=1", "T|load_status=1 ", "T|load_status=", "T|junk", "T|"):
        yield f"line {row!r}", log(head, body, [row], tail), "unrecognised line"


def evidence_mutations(phase, text):
    """(label, edited log, diagnostic) for a Continue log that passed: its load
    status or its Quest Log scene list is wrong."""
    rows = text.removesuffix("\n").split("\n")
    load = next(i for i, row in enumerate(rows) if row.startswith("T|load_status="))
    check = next(i for i, row in enumerate(rows) if row.startswith("B|ql_check|"))

    def edit(index, *new):
        return "\n".join(rows[:index] + list(new) + rows[index + 1:]) + "\n"

    yield "no load_status", edit(load), "0 load_status records"
    yield "load_status repeated", edit(load, rows[load], rows[load]), "2 load_status records"
    yield "load_status failed then succeeded", edit(load, "T|load_status=2", rows[load]), "2 load_status records"
    yield "second load_status after the check", edit(check, rows[check], rows[load]), "2 load_status records"
    for status in ("0", "2", "4", "255", "01"):
        yield f"load_status {status}", edit(load, f"T|load_status={status}"), f"load_status is '{status}'"
    yield "load_status after the check", "\n".join(
        rows[:load] + rows[load + 1:check + 1] + [rows[load]] + rows[check + 1:]) + "\n", "not before ql_check"

    def scenes(value):
        return edit(check, f"B|ql_check|scenes={value}")

    got = record(rows[check])[2]["scenes"]
    four = got.split(",")
    unnumbered = "four numeric scene types"
    for value in (",".join(four[:1]), ",".join(four[:3]), ",".join(four + ["0"]), ",".join(four * 2),
                  ",".join(["a"] + four[1:]), ",".join(["-1"] + four[1:]), ",".join(["1.0"] + four[1:]),
                  ",".join(["00"] + four[1:]), ",".join(four[:3] + [""]), ",".join([""] + four[1:]),
                  ",".join(four) + ",", ";".join(four), "junk", "!0,0,0,0"):
        yield f"scenes {value!r}", scenes(value), unnumbered
    yield "empty scenes", scenes(""), "malformed field"
    yield "no scenes", edit(check, "B|ql_check"), unnumbered
    # Well formed, but the other case's answer.
    need = next(need for _, name, need in phase.expected() if name == "ql_check")["scenes"]
    wrong = "0,0,0,0" if need.startswith("!") else "1,0,0,0"
    yield f"scenes {wrong!r}", scenes(wrong), f"wanted {need!r}"


def range_mutations(phase, text):
    """(kind, label, edited log, problems wanted) for a Continue log that passed,
    with one Quest Log scene type replaced. Above 255 only the range is reported.
    255 passes the range check, so only a no-recap expectation still fails."""
    rows = text.removesuffix("\n").split("\n")
    check = next(i for i, row in enumerate(rows) if row.startswith("B|ql_check|"))
    four = record(rows[check])[2]["scenes"].split(",")
    need = next(need for _, name, need in phase.expected() if name == "ql_check")["scenes"]
    for position in range(4):
        for kind, label, number in (("range", "256", "256"), ("range", "1000", "1000"),
                                    ("range", "5000 digits", "9" * 5000), ("limit", "255", "255")):
            value = ",".join(four[:position] + [number] + four[position + 1:])
            if kind == "range":
                wanted = [f"ql_check: scenes is {value!r}, wanted {SCENE_BYTE}"]
            elif need.startswith("!"):
                wanted = []
            else:
                wanted = [f"ql_check: scenes is {value!r}, wanted {need!r}"]
            edited = "\n".join(rows[:check] + [f"B|ql_check|scenes={value}"] + rows[check + 1:]) + "\n"
            yield kind, f"scene {position + 1} is {label}", edited, wanted


def code_range(folder, rom, obj):
    text = (folder / f"{rom}.map").read_text()
    match = re.search(rf"^ \.text +0x([0-9a-f]+) +0x([0-9a-f]+) (?:\S*/)?src/{obj}\.o$", text, re.M)
    if not match:
        sys.exit(f"{rom}.map has no .text for {obj}.o")
    start = int(match[1], 16)
    return start, start + int(match[2], 16)


def symbols(args, rom):
    """The symbols the script uses, after checking the scratch ranges against the ELF."""
    text = subprocess.run([tool(args, "nm"), "-S", str(args.roms_dir / f"{rom}.elf")], check=True,
                          capture_output=True, text=True).stdout
    control = code_range(args.roms_dir, rom, "battle_controller_player")
    found, used = {}, []
    for parts in (line.split() for line in text.splitlines()):
        if len(parts) not in (3, 4):
            continue
        address, name = int(parts[0], 16), parts[-1]
        size = int(parts[1], 16) if len(parts) == 4 else 0
        if size and address < SCRATCH_RANGE[1] and address + size > SCRATCH_RANGE[0]:
            used.append(name)
        if name not in SYMBOLS:
            continue
        if name == "HandleInputChooseAction" and not control[0] <= address < control[1]:
            continue
        if found.get(name, address) != address:
            sys.exit(f"{rom}.elf has two symbols named {name}")
        found[name] = address
    if used:
        sys.exit(f"{rom}.elf uses the scratch range: {used}")
    missing = set(SYMBOLS) - set(found)
    if missing:
        sys.exit(f"{rom}.elf is missing symbols: {sorted(missing)}")
    if found["gMain"] != STUB_GMAIN:
        sys.exit(f"{rom}.elf has gMain at {found['gMain']:#x}, the stub expects {STUB_GMAIN:#x}")
    return found


def build_stub(args):
    obj, binary = args.workdir / "stub.o", args.workdir / "stub.bin"
    subprocess.run([tool(args, "as"), "-mcpu=arm7tdmi", "-mthumb", str(HERE / "followup_stub.s"), "-o", str(obj)],
                   check=True)
    subprocess.run([tool(args, "objcopy"), "-O", "binary", "-j", ".text", str(obj), str(binary)], check=True)
    stub = binary.read_bytes()
    if len(stub) > SCRATCH_RANGE[1] - 0x0203FF00:
        sys.exit("the stub does not fit its range")
    return stub


def prepare_mgba(args):
    """A private portable copy, so no other session's settings are touched."""
    folder = args.workdir / "mgba"
    if not (folder / "mGBA.exe").exists():
        shutil.copytree(args.mgba_source, folder,
                        ignore=shutil.ignore_patterns("*.sav", "*.ss*", "qt.ini", "library.sqlite3"))
        (folder / "portable.ini").touch()
    return folder / "mGBA.exe"


STALL_SECONDS = 120  # no new log line for this long ends the emulator


class Stalled(RuntimeError):
    pass


def wait_for_done(process, log, timeout):
    """Wait for the script to finish; False if the log stopped growing first."""
    deadline = time.time() + timeout
    size, changed = -1, time.time()
    while time.time() < deadline and process.poll() is None:
        now = log.stat().st_size if log.exists() else 0
        if now != size:
            size, changed = now, time.time()
            if "\ndone=1" in log.read_text(errors="replace") if now else False:
                break
        elif time.time() - changed >= STALL_SECONDS:
            return False
        time.sleep(0.5)
    return True


def run_phase(args, context, case, phase, rom, folder):
    shutil.rmtree(folder, ignore_errors=True)
    folder.mkdir(parents=True)
    path = Path(shutil.copy(args.roms_dir / f"{rom}.gba", folder / "game.gba"))
    if phase.save:
        source = source_save(args, rom, case, phase)
        if not source.exists():
            raise RuntimeError(f"no save to continue: {source}")
        shutil.copy(source, path.with_suffix(".sav"))
        (folder / RECEIPT).write_text(hashlib.sha256(source.read_bytes()).hexdigest() + "\n")
    log, script = folder / "run.log", folder / "autorun.lua"
    wild = code_range(args.roms_dir, rom, "wild_encounter")
    roamer = code_range(args.roms_dir, rom, "roamer")
    table = ",".join(f"{k}={v}" for k, v in context["symbols"][rom].items())
    config = (f"local CFG = {{area='{context['area']}', log=[[{log}]], dir=[[{folder.as_posix()}]], "
              f"wild_start={wild[0]}, wild_end={wild[1]}, roamer_start={roamer[0]}, roamer_end={roamer[1]}, "
              f"stub={lua(list(context['stub']))}, grid={lua(context['grid'])}, sym={{{table}}},\n"
              f"ops={lua(phase.lua_ops())}}}\n")
    script.write_text(config + (HERE / "followup.lua").read_text())
    mgba = context["mgba"]
    (mgba.parent / "qt.ini").write_text(autorun_entry(script))
    command = [str(mgba)]
    for option in ("videoSync=0", "audioSync=0", "mute=1", "fpsTarget=900"):
        command += ["-C", option]
    process = subprocess.Popen(command + [str(path)])

    def text():
        return log.read_text(errors="replace") if log.exists() else ""

    try:
        alive = wait_for_done(process, log, args.timeout)
        time.sleep(1)  # let the save file reach disk
    finally:
        if process.poll() is None:
            process.kill()  # only the mGBA process started here
            process.wait()
    if not alive:
        raise Stalled(f"{phase.name}: no new log line for {STALL_SECONDS} s; emulator ended")
    if not text():
        raise RuntimeError("the script never ran")


def phase_folder(args, rom, case, phase):
    return args.workdir / f"{rom}-{case}" / phase.name


def phases_for(cases, case, rom):
    """A case's phases; expectations may differ between retail and Definitive."""
    phases = cases[case]["phases"]
    return phases(rom) if callable(phases) else phases


def source_save(args, rom, case, phase):
    """The save the case definition has this phase start from."""
    return args.workdir / phase.save.format(rom=rom, retail=RETAIL[ROMS[rom][1]], case=case) / "game.sav"


def receipt_problems(args, rom, case, phase):
    """What is wrong with a Continue phase's source save or its receipt."""
    if not phase.save:
        return ["the case names no source save"]
    source = source_save(args, rom, case, phase)
    name = source.relative_to(args.workdir).as_posix()
    receipt = phase_folder(args, rom, case, phase) / RECEIPT
    problems, digest = [], None
    if not source.is_file():
        problems.append(f"no source save {name}")
    if not receipt.is_file():
        problems.append(f"no {RECEIPT} receipt")
    else:
        digest = DIGEST.fullmatch(receipt.read_bytes())
        if not digest:
            problems.append(f"{RECEIPT} does not hold exactly one SHA-256 digest")
    if not problems and digest[1].decode() != hashlib.sha256(source.read_bytes()).hexdigest():
        problems.append(f"{RECEIPT} does not match source save {name}")
    return problems


def judge_case(args, rom, case, phases):
    problems = []
    for phase in phases:
        log = phase_folder(args, rom, case, phase) / "run.log"
        found = judge(phase, log.read_text(errors="replace")) if log.exists() else ["no log"]
        if continues(phase):
            found += receipt_problems(args, rom, case, phase)
        problems += [f"{phase.name}: {p}" for p in found]
    return problems


def report(case, rom, problems):
    """One line per problem, below the verdict line and never read as one."""
    for problem in problems:
        print(f"    {case} {rom} {problem}")


def replay(args, cases, selected):
    """Judge archived logs again, then make sure edited copies of each are rejected."""
    totals = {"unchanged": 0, "failed": 0, "edits": 0, "accepted": 0, "forms": 0, "formed": 0,
              "boundary": 0, "bounded": 0, "evidence": 0, "evidenced": 0, "range": 0, "limit": 0, "misranged": 0}
    # version -> [results, failed, edited, badly formed, boundary, Continue-evidence,
    #             out-of-range and byte-limit copies]
    games = {}
    receipts = unmatched = 0
    before = {p: hashlib.sha256(p.read_bytes()).hexdigest() for p in args.workdir.rglob("run.log")}
    for rom, case in selected:
        phases = phases_for(cases, case, rom)
        problems = judge_case(args, rom, case, phases)
        for phase in filter(continues, phases):
            receipts += 1
            unmatched += bool(receipt_problems(args, rom, case, phase))
        totals["unchanged"] += 1
        totals["failed"] += bool(problems)
        edits = accepted = 0
        copies = {"forms": [0, 0], "boundary": [0, 0], "evidence": [0, 0]}  # kind -> [made, accepted]
        ranged, misranged = {"range": 0, "limit": 0}, 0
        if not problems:
            for phase in phases:
                text = (phase_folder(args, rom, case, phase) / "run.log").read_text(errors="replace")
                for label, edited in mutations(phase, text):
                    edits += 1
                    if not judge(phase, edited):
                        accepted += 1
                        print(f"    accepted an edited copy: {case} {rom} {phase.name}: {label}")
                # These copies must be rejected for the stated reason.
                for kind, what, made in (
                        ("forms", "badly formed", form_mutations(text)),
                        ("boundary", "wrongly bounded", boundary_mutations(text)),
                        ("evidence", "wrongly evidenced", evidence_mutations(phase, text) if continues(phase) else ())):
                    for label, edited, diagnostic in made:
                        copies[kind][0] += 1
                        if not any(diagnostic in found for found in judge(phase, edited)):
                            copies[kind][1] += 1
                            print(f"    accepted a {what} copy: {case} {rom} {phase.name}: {label}")
                # These copies must give exactly the stated problems.
                for kind, label, edited, wanted in range_mutations(phase, text) if continues(phase) else ():
                    ranged[kind] += 1
                    if judge(phase, edited) != wanted:
                        misranged += 1
                        print(f"    misjudged a scene byte copy: {case} {rom} {phase.name}: {label}")
        totals["range"] += ranged["range"]
        totals["limit"] += ranged["limit"]
        totals["misranged"] += misranged
        (forms, formed), (boundary, bounded), (evidence, evidenced) = copies.values()
        for key, count in (("edits", edits), ("accepted", accepted), ("forms", forms), ("formed", formed),
                           ("boundary", boundary), ("bounded", bounded), ("evidence", evidence),
                           ("evidenced", evidenced)):
            totals[key] += count
        wrong = bool(problems or accepted or formed or bounded or evidenced or misranged)
        game = games.setdefault(ROMS[rom][1], [0, 0, 0, 0, 0, 0, 0, 0])
        for i, count in enumerate((1, wrong, edits, forms, boundary, evidence, ranged["range"], ranged["limit"])):
            game[i] += count
        print(f"{case} {rom} {'FAIL' if wrong else 'PASS'}  edits={edits} forms={forms} "
              f"boundary={boundary} evidence={evidence} range={ranged['range']} limit={ranged['limit']}")
        report(case, rom, problems)
    for control in cases.values():
        for name, rom_case, phase_name, against in control.get("cross_controls", []):
            for rom in ROMS:
                log = args.workdir / f"{rom}-{rom_case}" / phase_name / "run.log"
                if (rom, rom_case) not in selected or not log.exists():
                    continue
                problems = judge(phases_for(cases, against, rom)[-1], log.read_text(errors="replace"))
                totals["edits"] += 1
                totals["accepted"] += not problems
                print(f"control {name} {rom}: {'rejected' if problems else 'ACCEPTED'} {problems[:2]}")
    changed = [p for p, digest in before.items() if hashlib.sha256(p.read_bytes()).hexdigest() != digest]
    for version, (results, failed, edits, forms, boundary, evidence, above, limit) in sorted(games.items()):
        print(f"replay {version}: {results} results ({failed} failed), {edits} edited copies, "
              f"{forms} badly formed copies, {boundary} boundary copies, {evidence} Continue-evidence copies, "
              f"{above} out-of-range copies, {limit} byte-limit copies")
    print(f"replay receipts: {receipts} Continue phases, {receipts - unmatched} matching their source save, "
          f"{unmatched} failed")
    print(f"replay: {totals['unchanged']} unchanged ({totals['failed']} failed), {totals['edits']} edited or "
          f"mislabeled copies ({totals['accepted']} accepted), {totals['forms']} badly formed copies "
          f"({totals['formed']} accepted), {totals['boundary']} boundary copies ({totals['bounded']} accepted), "
          f"{totals['evidence']} Continue-evidence copies ({totals['evidenced']} accepted), "
          f"{totals['range']} out-of-range and {totals['limit']} byte-limit copies ({totals['misranged']} misjudged), "
          f"{len(changed)} logs changed")
    wrong = ("failed", "accepted", "formed", "bounded", "evidenced", "misranged")
    return 1 if changed or any(totals[key] for key in wrong) else 0


def main(description, area, cases, grid=(), argv=None):
    """cases: name -> {"phases": [Phase], "roms": [...]}; order is execution order."""
    parser = argparse.ArgumentParser(description=description, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--roms-dir", type=Path, help="folder with the .gba, .elf and .map files")
    parser.add_argument("--workdir", type=Path, required=True, help="outside %%TEMP%%, or mGBA stops on a warning")
    parser.add_argument("--mgba-source", type=Path, default=Path(r"C:\mGBA-0.11.0"))
    parser.add_argument("--msys", default=r"C:\msys64")
    parser.add_argument("--roms", nargs="+", default=list(ROMS), choices=list(ROMS))
    parser.add_argument("--cases", nargs="+", default=list(cases), choices=list(cases))
    parser.add_argument("--timeout", type=int, default=600, help="seconds per mGBA process")
    parser.add_argument("--replay", action="store_true", help="judge the logs in --workdir; no emulator")
    parser.add_argument("--list", action="store_true", help="print the case/ROM inventory")
    args = parser.parse_args(argv)
    repeated = sorted({rom for rom in args.roms if args.roms.count(rom) > 1})
    if repeated:  # one log must not be judged, or counted, twice
        parser.error(f"repeated ROM request: {' '.join(repeated)}")
    args.workdir = args.workdir.resolve()
    selected = [(rom, case) for case in cases if case in args.cases
                for rom in args.roms if ROMS[rom][0] in cases[case]["roles"]]
    if not selected:
        parser.error(f"no applicable case/ROM pair: {' '.join(args.cases)} on {' '.join(args.roms)}")
    if args.list:
        for rom, case in selected:
            print(case, rom)
        return
    if args.replay:
        sys.exit(replay(args, cases, selected))
    if not args.roms_dir:
        parser.error("--roms-dir is required for a live run")
    args.roms_dir = args.roms_dir.resolve()
    args.workdir.mkdir(parents=True, exist_ok=True)
    needed = {rom for rom, _ in selected}
    context = {
        "area": area, "grid": list(grid), "stub": build_stub(args),
        "mgba": prepare_mgba(args), "symbols": {rom: symbols(args, rom) for rom in sorted(needed)},
    }
    for rom in sorted(needed):
        files = [args.roms_dir / f"{rom}{suffix}" for suffix in (".gba", ".elf")]
        print("rom " + " ".join(f"{f.name}={f.stat().st_size}:{hashlib.sha256(f.read_bytes()).hexdigest()}"
                                for f in files), flush=True)
    failed = stalls = 0
    for index, (rom, case) in enumerate(selected):
        started = time.time()
        try:
            phases = phases_for(cases, case, rom)
            for phase in phases:
                used = RETAIL[ROMS[rom][1]] if phase.rom == "retail" else rom
                run_phase(args, context, case, phase, used, phase_folder(args, rom, case, phase))
            problems = judge_case(args, rom, case, phases)
            stalls = 0
        except Stalled as error:
            problems, stalls = [str(error)], stalls + 1
        except (RuntimeError, OSError, KeyError) as error:
            problems = [str(error)]
        failed += bool(problems)
        print(f"{case} {rom} {'FAIL' if problems else 'PASS'}  {time.time() - started:.0f}s")
        report(case, rom, problems)
        sys.stdout.flush()
        if stalls == 2:  # a harness fault: give the shared slot back
            left = len(selected) - index - 1
            print(f"stopped after two stalls in a row; {left} case/ROM not run", flush=True)
            failed += left
            break
    print(f"{len(selected) - failed}/{len(selected)} passed")
    sys.exit(1 if failed else 0)
