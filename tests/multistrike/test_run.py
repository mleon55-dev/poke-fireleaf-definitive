#!/usr/bin/env python3
"""Offline checks of run.py: no build, stub assembly or emulator.

The logs here are made up from CASES, so they show that the judge and its
edited-log controls work, not how any ROM behaves. The launcher checks use a
stand-in for the mGBA process.
"""
import contextlib
import hashlib
import importlib.util
import io
import json
import shutil
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "roamer"))
_spec = importlib.util.spec_from_file_location("multistrike_run", HERE / "run.py")
m = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(m)

NAMES = m.SITES + ["SetMoveEffect", "VBlankIntr", "VBlankCB_Battle", "Cmd_moveend"]
FUNCTIONS = [[0x08000000 + i * 0x100, n] for i, n in enumerate(NAMES)] + [[0x08100000, "end"]]
AT = {n: f"{a + 4:08x}" for a, n in FUNCTIONS}
STOCK, DEFINITIVE = "pokefirered_rev1", "pokefireleafdefinitive_firered"
ROMS = [STOCK, DEFINITIVE]
TABLE = {rom: FUNCTIONS for rom in ROMS}
SCENARIOS = m.MATRICES["contact"]
GAMES = {"firered": m.DEFAULT_ROMS[:2], "leafgreen": m.DEFAULT_ROMS[2:]}


def ideal_trace(c, i):
    """HP before each strike and at the end, and the per-strike records of a follow-up case:
    one group for each strike, then those of the final effect command and after it."""
    trace, hits, holder = c["trace"], c["hits"], 81
    atk = list(trace["atk_hp"] or [61] * (hits + 1))
    if trace["sub"] == "holds":
        sub = [holder // 3 - 8 * n for n in range(hits + 1)]
    else:
        sub = list(trace["sub"] or [0] * (hits + 1))
    if trace["def_hp"] == "holds":
        dfn = [holder] * (hits + 1)
    elif trace["def_hp"] == "falls":
        dfn = [holder - 13 * n for n in range(hits + 1)]
    else:
        dfn = list(trace["def_hp"])
    final = c["fixed"] if i else c["stock"]
    states = []
    for n in range(hits + 1):
        point, flags = ("strike", c["flags"] & m.DOUBLE) if n < hits else ("final", trace["bits"])
        status = m.STATUS_VALUE[final[c["attacker"]]] if n == hits else 0
        states.append(f"state|{point}|{atk[n]}|{dfn[n]}|{sub[n]}|{int(sub[n] > 0)}|{status}|0"
                      f"|{trace['rolls'][n]}|{flags}")
    strikes = []
    for n in range(hits):
        lines = [states[n]]
        if sub[n]:
            amount = sub[n] - sub[n + 1] or 1
            amount = max(amount, 12) if not sub[n + 1] else amount
        else:
            amount = dfn[n] - dfn[n + 1] if dfn[n + 1] else 13
        lines.append(f"damage|0|{amount}|0|{dfn[n]}|{sub[n]}")
        if trace["contact_damage"]:
            lines.append(f"damage|1|{trace['contact_damage']}|1|{atk[n]}|0")
        lines.append(f"guard|{trace['bits']}|{trace['guard'][i][n]}|1|0")
        strikes.append(lines)
    fainted = [f"faint|{trace['faint'][0]}|{atk[-1]}|{dfn[-1]}|{hits}|{trace['faint'][1]}"] if trace["faint"] else []
    if fainted and trace["faint"][0] == 1:  # the attacker goes before the final effect command
        strikes[-1] += fainted
        fainted = []
    lines = [states[hits], *fainted, f"guard|{trace['bits']}|0|0|1"]
    for text, count in trace["said"]:
        lines += [f"msg|1|{text} {n}" for n in range(count)]
    lines += [f"msg|1|Hit {n} times!" for n in trace["counted"]]
    return atk, dfn, strikes, lines


def ideal_log(kind, scenarios=SCENARIOS):
    lines = ["started|1"]
    for name in scenarios:
        c = m.CASES[name]
        a, d = c["attacker"], c["defender"]
        final = c["fixed"] if kind == "definitive" else c["stock"]
        i = 1 if kind == "definitive" else 0
        trace = c.get("trace")
        species = list(c["species"])
        abilities = [0, 0, 0, 0]
        abilities[d] = m.ABILITY_ID[c["ability"]]
        abilities[a] = min(m.ATTACKER_ABILITIES[species[a]])
        value = lambda s: 3 if s == "slp" else m.STATUS_VALUE[s]
        before = [value(s) for s in c["before"]]
        after = [value(s) for s in final]
        hp0 = [100 if species[b] else 0 for b in range(4)]
        hp1 = list(hp0)
        hp1[d] = 60
        strikes, traced = [[] for _ in range(c["hits"])], []
        if trace:
            atk, dfn, strikes, traced = ideal_trace(c, i)
            hp0[a], hp0[d], hp1[a], hp1[d] = atk[0], dfn[0], atk[-1], dfn[-1]
            if trace["ending"] == "replace":
                hp1[a] = 200  # the bench Pokemon of the "replaced" record
        join = lambda values: "|".join(map(str, values))
        lines += [f"scenario|{name}", f"menu|{join(before)}|{join(hp0)}",
                  f"before|{a}|{c['chosen']}|{c['flags']}|{join(before)}|{join(hp0)}|{join(species)}"
                  f"|{join(abilities)}|{join(m.ATTACKER_TYPES[species[a]])}|{c['chosen']}|{c['move']}|0|0"]
        if "called" in c:
            picker = "Cmd_metronome" if c["chosen"] == m.METRONOME else "Cmd_trychoosesleeptalkmove"
            lines += [f"called|{a}|{d}|{c['chosen']}|{c['move']}|{c['called']}", f"rand|1|{AT[picker]}|1"]
        lines += [f"rand|1|{AT['AbilityBattleEffects']}|0"] * c["rolls"]
        for h in range(c["hits"]):
            lines += [f"hit|{a}|{d}|{c['chosen']}|{c['move']}|{dfn[h] if trace else 100 - h}", *strikes[h]]
        status = "psn" if name == "sleeptalk" else final[a]
        lines += [f"effect|{a}|{d}|{m.AFFECTS_USER + m.EFFECT_BYTE[status]}|1|{m.ABILITY_ID[c['ability']]}"
                  ] * c["activations"]
        byte = c["byte"][i] if c["byte"] else 0
        lines.append(f"final|{byte}|{m.LINK if c['link'] else 0}|0|{a}|{d}")
        lines += [f"effect|{a}|{d}|{byte or 2}|0|0"] * (c["applied"][i] if c["applied"] else 0)
        lines.append(f"rand|1|{AT['Cmd_seteffectwithchance']}|0")
        if final != c["fixed"] and c["stock"][d] == "slp":
            lines.append(f"rand|1|{AT['SetMoveEffect']}|-")
        lines.append(f"msg|1|{c['ability']} did it" if c["activations"] and name != "sleeptalk" else "msg|1|a move")
        if final[d] != c["fixed"][d]:
            lines.append("msg|1|the holder got the status")
        if not trace and c["move"] != m.TACKLE:
            lines.append(f"msg|1|Hit {c['hits']} times!")
        lines += traced
        lines.append(f"after|{join(after)}|{join(hp1)}")
        won = bool(trace) and trace["ending"] == "won"
        if not won:
            lines.append(f"menu|{join(after)}|{join(hp1)}")
        if trace and trace["ending"] == "replace":
            lines.append(f"replaced|{m.SNORLAX}|200")
        lines.append("continued|1" if c["flags"] & m.TRAINER else f"end|{m.WON if won else 4}")
    return "\n".join(lines + ["done|1"]) + "\n"


class Judge(unittest.TestCase):
    def setUp(self):
        self.logs = {STOCK: ideal_log("stock"), DEFINITIVE: ideal_log("definitive")}

    def results(self, logs):
        return m.verdicts(ROMS, logs, TABLE, SCENARIOS, report=False)

    def test_ideal_logs_pass(self):
        for rom, cases in self.results(self.logs).items():
            self.assertEqual({n: p for n, p in cases.items() if p}, {}, rom)

    def test_edited_logs_are_rejected(self):
        with tempfile.TemporaryDirectory() as out, contextlib.redirect_stdout(io.StringIO()) as said:
            self.assertEqual(m.run_controls(ROMS, self.logs, TABLE, SCENARIOS, Path(out)), 0, said.getvalue())
        for label in ("status-on-defender", "swapped-battlers", "no-called-record"):
            self.assertIn(f"{label}: rejected", said.getvalue())

    def test_retail_records_fail_the_definitive_expectation(self):
        _, found = m.parse(ideal_log("stock", list(m.CASES)))
        for name, c in m.CASES.items():
            differs = c["fixed"] != c["stock"] or any(c[k] and c[k][0] != c[k][1] for k in ("byte", "applied"))
            problems, _ = m.judge("definitive", name, found[name], FUNCTIONS)
            self.assertEqual(bool(problems), differs, (name, problems))

    def test_missing_case_and_run_error_fail(self):
        self.assertTrue(m.judge("stock", "double", None, FUNCTIONS)[0])
        self.logs[DEFINITIVE] = self.logs[DEFINITIVE].replace("done|1", "error|boot|stopped\ndone|1")
        self.assertTrue(all(self.results(self.logs)[DEFINITIVE].values()))

    def test_error_inside_one_case_fails_only_that_case(self):
        self.logs[DEFINITIVE] = self.logs[DEFINITIVE].replace("done|1", "error|double|stopped\ndone|1")
        failed = [n for n, p in self.results(self.logs)[DEFINITIVE].items() if p]
        self.assertEqual(failed, ["double"])


class Archive(unittest.TestCase):
    """--replay on a made-up archive of all four ROMs, as a coordinator run leaves it."""

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.work = self.root / "work"
        self.build(SCENARIOS, m.DEFAULT_ROMS)

    def build(self, scenarios, roms):
        """Writes a consistent archive holding exactly these cases and ROMs."""
        listed = {}
        for rom in roms:
            folder = self.work / f"run-{rom}"
            folder.mkdir(parents=True, exist_ok=True)
            log = ideal_log("definitive" if m.definitive(rom) else "stock", scenarios).encode()
            (folder / "run.log").write_bytes(log)
            (folder / "functions.json").write_text(json.dumps(FUNCTIONS))
            listed[rom] = {"log_sha256": hashlib.sha256(log).hexdigest()}
        self.save("manifest.json", {"scenarios": list(scenarios), "roms": listed, "finished": "now"})
        self.save("expected.json", {name: m.CASES[name] for name in scenarios})
        expected = {f"{rom}/{name}": "PASS" for rom in roms for name in scenarios}
        (self.root / "plan.json").write_text(json.dumps({"steps": [
            {"name": "matrix", "cmd": ["python", "-B", "tests/multistrike/run.py"],
             "verdicts": {"expected": expected}}]}))

    def save(self, name, value):
        (self.work / name).write_text(json.dumps(value))

    def load(self, name):
        return json.loads((self.work / name).read_text())

    def edit_log(self, rom, edit):
        """Changes a log and records its new hash, so only the change is at fault."""
        path = self.work / f"run-{rom}" / "run.log"
        before = path.read_text().splitlines()
        after = edit(list(before))
        self.assertNotEqual(before, after)
        path.write_bytes(("\n".join(after) + "\n").encode())
        manifest = self.load("manifest.json")
        manifest["roms"][rom]["log_sha256"] = hashlib.sha256(path.read_bytes()).hexdigest()
        self.save("manifest.json", manifest)

    def replay(self, *extra):
        """(exit code, output). A traceback would surface here as the exception itself."""
        with mock.patch.object(sys, "argv", ["run.py", "--replay", str(self.work), "--unpinned", *extra]), \
                contextlib.redirect_stdout(io.StringIO()) as said:
            with self.assertRaises(SystemExit) as ended:
                m.main()
        code = ended.exception.code
        return code, said.getvalue() + (code if isinstance(code, str) else "")

    def rejected(self, *reasons):
        code, said = self.replay()
        self.assertNotEqual(code, 0, said)
        for reason in reasons:
            self.assertIn(reason, said)
        return said

    def failures(self, said):
        """{(rom, case)} of the verdict lines that failed, leaving out the controls."""
        return {(line.split()[1], line.split()[0]) for line in said.splitlines()
                if "  FAIL: " in line and not line.startswith(("control", "archive control"))}

    def each_game(self):
        for retail, fixed in GAMES.values():
            self.build(SCENARIOS, m.DEFAULT_ROMS)
            yield retail, fixed

    def test_unchanged_archive_passes(self):
        code, said = self.replay()
        self.assertEqual(code, 0, said)
        for rom in m.DEFAULT_ROMS:
            self.assertIn(f"{rom}: {len(SCENARIOS)}/{len(SCENARIOS)} passed", said)
        self.assertIn("archive controls: unchanged archive passes; 45/45", said)

    def test_followup_archive_passes_and_its_evidence_is_required(self):
        self.build(m.MATRICES["followup"], m.DEFAULT_ROMS)
        code, said = self.replay("--matrix", "followup")
        self.assertEqual(code, 0, said)
        for rom in m.DEFAULT_ROMS:
            self.assertIn(f"{rom}: 8/8 passed", said)
        for label in ("ko-defender no-faint-record", "ko-defender pending-byte-left",
                      "roughskin-ko-early extra-strike", "sub-breaks roll-while-substituted",
                      "sub-holds substitute-hp-unchanged", "multi-double guard-flags",
                      "multi-double-foe guard-byte"):
            for _, fixed in GAMES.values():
                self.assertIn(f"control {fixed} {label}: rejected", said)

    def test_followup_archive_is_not_a_contact_archive(self):
        self.build(m.MATRICES["followup"], m.DEFAULT_ROMS)
        self.rejected("manifest case list lacks")

    def test_consistently_shortened_archive_needs_its_lists(self):
        for retail, fixed in self.each_game():
            short, pair = SCENARIOS[:3], [retail, fixed]
            self.build(short, pair)
            self.rejected("manifest case list lacks", "manifest ROM list lacks", "run plan verdict list lacks")
            code, said = self.replay("--roms", *pair, "--scenarios", *short)
            self.assertEqual(code, 0, said)
            self.assertIn(f"{fixed}: 3/3 passed", said)

    def test_one_list_alone_does_not_select_a_partial_run(self):
        for option, value in (("--roms", STOCK), ("--scenarios", "double")):
            code, said = self.replay(option, value)
            self.assertIn("name both", said)

    def test_shortened_and_repeated_inventories_fail(self):
        for retail, fixed in self.each_game():
            plan = json.loads((self.root / "plan.json").read_text())
            del plan["steps"][0]["verdicts"]["expected"][f"{fixed}/double"]
            (self.root / "plan.json").write_text(json.dumps(plan))
            self.rejected(f"run plan verdict list lacks: {fixed}/double")

            self.build(SCENARIOS, m.DEFAULT_ROMS)
            manifest = self.load("manifest.json")
            manifest["scenarios"].append("double")
            self.save("manifest.json", manifest)
            self.rejected("manifest case list repeats: double")

            self.build(SCENARIOS, m.DEFAULT_ROMS)
            self.edit_log(fixed, lambda lines: lines[:-1] + lines[1:])
            self.rejected("double appears twice")

    def test_missing_rom_log_fails(self):
        for retail, fixed in self.each_game():
            (self.work / f"run-{fixed}" / "run.log").unlink()
            said = self.rejected(f"{fixed}: run.log is missing")
            self.assertEqual(self.failures(said), {(fixed, name) for name in SCENARIOS})

    def test_bad_markers_fail(self):
        edits = {
            "the run has no started marker": lambda ls: ls[1:],
            "started marker appears 2 times": lambda ls: ls[:1] + ls,
            "invalid done marker 'done|0'": lambda ls: ls[:-1] + ["done|0"],
            "done marker appears 2 times": lambda ls: ls + ["done|1"],
            "is not the last record": lambda ls: ls + ["rand|2|08000000|-"],
        }
        for reason, edit in edits.items():
            for retail, fixed in self.each_game():
                self.edit_log(fixed, edit)
                said = self.rejected(reason)
                self.assertEqual(self.failures(said), {(fixed, name) for name in SCENARIOS})

    def test_malformed_records_fail_their_case_only(self):
        def bad_hit(lines):
            at = next(i for i, line in enumerate(lines) if line.startswith("hit|"))
            lines[at] += "x"
            return lines

        def cut(kind):
            def edit(lines):
                at = next(i for i, line in enumerate(lines) if line.startswith(kind + "|"))
                lines[at] = "|".join(lines[at].split("|")[:3])
                return lines
            return edit

        edits = {"[malformed] hit record at line": bad_hit, "[malformed] before record at line": cut("before"),
                 "[malformed] after record at line": cut("after"), "[malformed] final record at line": cut("final")}
        for reason, edit in edits.items():
            for retail, fixed in self.each_game():
                self.edit_log(fixed, edit)
                said = self.rejected(reason)
                self.assertEqual(self.failures(said), {(fixed, "double")})

                self.build(SCENARIOS, m.DEFAULT_ROMS)
                self.edit_log(retail, edit)
                said = self.rejected(reason, "[compare] not run")
                self.assertEqual(self.failures(said), {(retail, "double"), (fixed, "double")})

    def test_damaged_files_fail_without_a_traceback(self):
        damage = {"manifest.json": b"{", "expected.json": b"[]", "run-pokefirered_rev1/functions.json": b"{}"}
        for name, content in damage.items():
            self.build(SCENARIOS, m.DEFAULT_ROMS)
            (self.work / name).write_bytes(content)
            self.rejected("ARCHIVE FAIL")
        self.build(SCENARIOS, m.DEFAULT_ROMS)
        (self.root / "plan.json").unlink()
        self.rejected("plan.json is missing")

    def test_changed_expectation_fails(self):
        recorded = self.load("expected.json")
        recorded["double"]["hits"] = 3
        self.save("expected.json", recorded)
        self.rejected("double: the recorded expectation differs")


def move_record(lines, case, kind, before):
    """The case's first record of a kind, moved to just before its first record of another."""
    start = lines.index(f"scenario|{case}")
    moved, target = (next(i for i in range(start, len(lines)) if lines[i].startswith(k + "|"))
                     for k in (kind, before))
    lines.insert(target, lines.pop(moved))
    return lines


class Order(Archive):
    """Knockout and replacement order, on made-up follow-up logs. Only record order changes."""

    MOVES = (("ko-defender", "faint", "final", "[ko-order] the defender's faint"),
             ("roughskin-ko-early", "replaced", "before", "[replacement-order] the replacement"),
             ("roughskin-ko-last", "replaced", "before", "[replacement-order] the replacement"))

    def setUp(self):
        super().setUp()
        self.build(m.MATRICES["followup"], m.DEFAULT_ROMS)

    def test_moved_records_fail_their_case_only(self):
        for retail, fixed in GAMES.values():
            for rom in (retail, fixed):
                for case, kind, before, reason in self.MOVES:
                    self.build(m.MATRICES["followup"], m.DEFAULT_ROMS)
                    self.edit_log(rom, lambda lines: move_record(lines, case, kind, before))
                    code, said = self.replay("--matrix", "followup", "--no-controls")
                    self.assertEqual(code, 1, said)
                    self.assertIn(reason, said)
                    self.assertEqual(self.failures(said), {(rom, case)}, said)
                    self.assertEqual(sum(line.endswith("  PASS") for line in said.splitlines()), 31, said)

    def test_other_orders_are_rejected(self):
        edits = {
            ("ko-defender", "the battle ending"): lambda ls: move_record(ls, "ko-defender", "end", "faint"),
            ("roughskin-ko-last", "the final effect command"):
                lambda ls: move_record(ls, "roughskin-ko-last", "final", "faint"),
            ("roughskin-ko-early", "is not recorded with the next action menu"):
                lambda ls: move_record(ls, "roughskin-ko-early", "end", "replaced"),
        }
        for (case, reason), edit in edits.items():
            for _, fixed in GAMES.values():
                self.build(m.MATRICES["followup"], m.DEFAULT_ROMS)
                self.edit_log(fixed, edit)
                code, said = self.replay("--matrix", "followup", "--no-controls")
                self.assertEqual(code, 1, said)
                self.assertIn(reason, said)
                self.assertEqual(self.failures(said), {(fixed, case)}, said)

    def test_replacement_hp_must_match_the_menu(self):
        def edit(lines):
            at = next(i for i in range(lines.index("scenario|roughskin-ko-last"), len(lines))
                      if lines[i].startswith("replaced|"))
            lines[at] = f"replaced|{m.SNORLAX}|199"
            return lines

        self.edit_log(DEFINITIVE, edit)
        code, said = self.replay("--matrix", "followup", "--no-controls")
        self.assertEqual(code, 1, said)
        self.assertIn("the replacement has 199 HP, the next menu shows 200", said)


# The inherited archive tests run once, in Archive.
for _name in [n for n in dir(Archive) if n.startswith("test_")]:
    setattr(Order, _name, None)


class Pinned(unittest.TestCase):
    """Verified replay of made-up archives, with a made-up list pinned in place of the tracked one."""

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.list = self.root / "list.sha256"
        self.pairs = self.root / m.PAIRS
        self.pairs.mkdir(parents=True)
        for rom in m.DEFAULT_ROMS:
            for extension in ("gba", "elf"):
                (self.pairs / f"{rom}.{extension}").write_bytes(f"{rom} {extension}".encode())
        for matrix, run in m.PINNED_RUNS.items():
            self.build(matrix, run)
        self.pin()

    def build(self, matrix, run):
        scenarios, work = m.MATRICES[matrix], self.work(run)
        (work / "roms").mkdir(parents=True)
        listed = {}
        for rom in m.DEFAULT_ROMS:
            (work / f"run-{rom}").mkdir()
            # Every ROM's log and table must differ, as real ones do. The judge ignores phase 0 messages.
            lines = ideal_log("definitive" if m.definitive(rom) else "stock", scenarios).split("\n")
            lines.insert(2, f"msg|0|{run} {rom}")
            log = "\n".join(lines).encode()
            (work / f"run-{rom}" / "run.log").write_bytes(log)
            (work / f"run-{rom}" / "functions.json").write_text(json.dumps(FUNCTIONS + [[0x08200000, rom]]))
            listed[rom] = {"log_sha256": hashlib.sha256(log).hexdigest()}
            for extension in ("gba", "elf"):
                shutil.copy(self.pairs / f"{rom}.{extension}", work / "roms")
        (work / "manifest.json").write_text(json.dumps(
            {"scenarios": list(scenarios), "roms": listed, "finished": run}))
        (work / "expected.json").write_text(json.dumps({name: m.CASES[name] for name in scenarios}))
        expected = {f"{rom}/{name}": "PASS" for rom in m.DEFAULT_ROMS for name in scenarios}
        (work.parent / "plan.json").write_text(json.dumps({"steps": [
            {"name": "matrix", "cmd": ["python", "tests/multistrike/run.py"], "verdicts": {"expected": expected}}]}))

    def work(self, run="run-001"):
        return self.root / "fl1" / run / "work"

    def pin(self):
        data = "".join(f"{hashlib.sha256(path.read_bytes()).hexdigest()}  {path.relative_to(self.root).as_posix()}\n"
                       for path in sorted(self.root.rglob("*")) if path.is_file() and path != self.list)
        self.list.write_bytes(data.encode())
        self.pinned = hashlib.sha256(data.encode()).hexdigest()

    def replay(self, *extra, matrix="contact"):
        argv = ["run.py", "--replay", str(self.work(m.PINNED_RUNS[matrix])), "--matrix", matrix, *extra]
        with mock.patch.object(sys, "argv", argv), mock.patch.object(m, "CHECKSUMS", self.list), \
                mock.patch.object(m, "CHECKSUMS_SHA256", self.pinned), \
                contextlib.redirect_stdout(io.StringIO()) as said:
            with self.assertRaises(SystemExit) as ended:
                m.main()
        return ended.exception.code, said.getvalue()

    def rejected(self, *reasons, extra=()):
        code, said = self.replay("--no-controls", *extra)
        self.assertEqual(code, 1, said)
        self.assertIn("verified replay rejected: nothing was judged", said)
        for reason in reasons:
            self.assertIn(reason, said)

    @contextlib.contextmanager
    def changed(self, *files):
        """Puts the files back after the block."""
        saved = {path: path.read_bytes() for path in files}
        try:
            yield
        finally:
            for path, data in saved.items():
                path.write_bytes(data)

    def test_recorded_evidence_passes_and_says_so(self):
        for matrix, run in m.PINNED_RUNS.items():
            code, said = self.replay(matrix=matrix)
            self.assertEqual(code, 0, said)
            self.assertIn(f"as the {matrix} evidence of {run}", said)
            self.assertIn("identity controls: 99/99 rejected", said)
            self.assertNotIn("UNPINNED", said)

    def test_unpinned_replay_is_labelled(self):
        (self.work() / "roms" / f"{STOCK}.gba").write_bytes(b"fresh")
        code, said = self.replay("--unpinned", "--no-controls")
        self.assertEqual(code, 0, said)
        self.assertIn("UNPINNED: nothing is checked against a checksum list", said)
        self.assertNotIn("VERIFIED", said)

    def test_swapped_files_are_identity_mismatches(self):
        fr, fr_fixed = m.DEFAULT_ROMS[:2]
        lg, lg_fixed = m.DEFAULT_ROMS[2:]
        manifest_path = self.work() / "manifest.json"
        for one, two in ((fr, lg), (fr_fixed, lg_fixed), (fr, fr_fixed), (lg, lg_fixed)):
            for source, slot in ((one, two), (two, one)):
                files = {name: (self.work() / f"run-{slot}" / name, self.work() / f"run-{source}" / name)
                         for name in ("run.log", "functions.json")}
                with self.changed(manifest_path, *(path for path, _ in files.values())):
                    for path, other in files.values():
                        path.write_bytes(other.read_bytes())
                    manifest = json.loads(manifest_path.read_text())
                    manifest["roms"][slot]["log_sha256"] = hashlib.sha256(files["run.log"][0].read_bytes()).hexdigest()
                    manifest_path.write_text(json.dumps(manifest))
                    self.rejected(*(f"fl1/run-001/work/run-{slot}/{name} does not match" for name in files),
                                  *(f"it is the recorded fl1/run-001/work/run-{source}/{name}" for name in files))
                with self.changed(self.pairs / f"{slot}.gba"):
                    shutil.copy(self.pairs / f"{source}.gba", self.pairs / f"{slot}.gba")
                    self.rejected(f"{m.PAIRS}/{slot}.gba does not match")

    def test_missing_altered_and_other_run_evidence_fail(self):
        for path in (self.work() / "expected.json", self.work().parent / "plan.json",
                     self.work() / f"run-{STOCK}" / "run.log", self.work() / "roms" / f"{STOCK}.elf",
                     self.pairs / f"{DEFINITIVE}.gba"):
            name = path.relative_to(self.root).as_posix()
            with self.changed(path):
                path.write_bytes(path.read_bytes() + b"\n")
                self.rejected(f"{name} does not match the checksum list")
                path.unlink()
                self.rejected(f"{name} is missing")
        manifest = self.work() / "manifest.json"
        with self.changed(manifest):
            shutil.copy(self.work("run-003") / "manifest.json", manifest)
            self.rejected("it is the recorded fl1/run-003/work/manifest.json")

    def test_replacement_list_fails(self):
        log = self.work() / f"run-{STOCK}" / "run.log"
        log.write_bytes(log.read_bytes() + b"\n")
        pinned = self.pinned
        self.pin()  # a list made from the altered evidence, which agrees with it
        replacement, self.pinned = self.root / "replacement.sha256", pinned
        shutil.copy(self.list, replacement)
        self.rejected("is not the recorded checksum list", extra=("--checksums", str(replacement)))
        self.rejected("cannot read the checksum list", extra=("--checksums", str(self.root / "none")))


class Tracked(unittest.TestCase):
    def test_tracked_list_is_pinned_and_complete(self):
        recorded, problems = m.load_checksums(m.CHECKSUMS)
        self.assertEqual(problems, [])
        wanted = {f"{m.PAIRS}/{rom}.{extension}" for rom in m.DEFAULT_ROMS for extension in ("gba", "elf")}
        for run in m.PINNED_RUNS.values():
            wanted |= {f"fl1/{run}/plan.json", f"fl1/{run}/work/manifest.json", f"fl1/{run}/work/expected.json"}
            for rom in m.DEFAULT_ROMS:
                wanted |= {f"fl1/{run}/work/run-{rom}/{name}" for name in ("run.log", "functions.json")}
                for extension in ("gba", "elf"):
                    name = f"fl1/{run}/work/roms/{rom}.{extension}"
                    wanted.add(name)
                    self.assertEqual(recorded[name], recorded[f"{m.PAIRS}/{rom}.{extension}"])
        self.assertEqual(set(recorded), wanted)


class Process:
    """Stands in for an mGBA that never writes its log."""
    pid = 4321

    def __init__(self):
        self.killed = False

    def poll(self):
        return 1 if self.killed else None

    def kill(self):
        self.killed = True

    def wait(self):
        return 1


class Launcher(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.work = Path(temp.name)
        (self.work / "mgba").mkdir()
        (self.work / "rom.gba").write_bytes(b"rom")
        self.settings = self.work / "mgba" / "qt.ini"
        self.settings.write_bytes(b"original settings")
        self.args = types.SimpleNamespace(mgba=str(self.work / "mgba" / "mGBA.exe"), rom_dir=str(self.work),
                                          timeout=0, stall=0, startup=0, scenarios=["double"])
        self.table = {name: address for address, name in FUNCTIONS}

    def launch(self):
        with contextlib.redirect_stdout(io.StringIO()):
            return m.launch(self.args, self.work, "rom", b"\0", self.table, FUNCTIONS)

    def test_unfinished_run_kills_its_process_and_restores_settings(self):
        process = Process()
        with mock.patch.object(m.subprocess, "Popen", return_value=process):
            self.assertEqual(self.launch(), "")
        self.assertTrue(process.killed)
        self.assertEqual(self.settings.read_bytes(), b"original settings")

    def test_silent_script_ends_the_run(self):
        self.args.timeout = 60
        process = Process()
        with mock.patch.object(m.subprocess, "Popen", return_value=process), \
                mock.patch.object(m.time, "sleep"):
            self.assertEqual(self.launch(), "")
        self.assertTrue(process.killed)

    def test_stalled_log_ends_the_run_within_two_minutes(self):
        self.args.timeout, self.args.startup, self.args.stall = 900, 90, m.STALL
        process, clock = Process(), [0]

        def start(command):
            (self.work / "run-rom" / "run.log").write_text("started|1\n")
            return process

        def sleep(seconds):
            clock[0] += seconds

        with mock.patch.object(m.subprocess, "Popen", side_effect=start), \
                mock.patch.object(m.time, "time", lambda: clock[0]), \
                mock.patch.object(m.time, "sleep", sleep):
            self.assertEqual(self.launch(), "started|1\n")
        self.assertTrue(process.killed)
        self.assertLessEqual(clock[0], 125)

    def test_failed_launch_restores_settings(self):
        with mock.patch.object(m.subprocess, "Popen", side_effect=OSError("no emulator")):
            with self.assertRaises(OSError):
                self.launch()
        self.assertEqual(self.settings.read_bytes(), b"original settings")

    def test_populated_work_folder_is_refused(self):
        with mock.patch.object(sys, "argv", ["run.py", "--workdir", str(self.work)]):
            with self.assertRaises(SystemExit) as refused:
                m.main()
        self.assertIn("is not empty", str(refused.exception))


if __name__ == "__main__":
    unittest.main()
