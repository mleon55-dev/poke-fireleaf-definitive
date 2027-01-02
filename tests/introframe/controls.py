#!/usr/bin/env python3
"""Completion controls for probe.py --replay, on damaged copies of saved logs. No mGBA.

    controls.py --quiet FOLDER --trace FOLDER --out NEW

--quiet is a probe.py --workdir from a quiet-suite run holding pass-par and
roar-wild for both games, --trace one from a trace run holding pass-par and
tr-whirlwind-own. Both are only read. NEW is a folder this creates for the copies.

Each damaging edit goes to one log of each variant and game. The two cases are
judged in one call, so every run is also a mixed batch: the damaged log must get
one FAIL and no PASS, the diagnostic must name its game, case, variant and field,
and the other five logs must still pass. Numbers at their limits must pass,
except a trace's outcome: at the first menu only 0 is right, so every other value
the game can store must fail, with the record's line and the value named.
"""
import argparse
import re
import shutil
import subprocess
import sys
from pathlib import Path

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
GAMES, VARIANTS = ("firered", "leafgreen"), ("retail", "def", "nocure")
CASES = {"quiet-suite": ("pass-par", "roar-wild"), "trace": ("pass-par", "tr-whirlwind-own")}

DONE = 'does not end with exactly one "done|1"'
LONG = "1" * 5000  # more digits than int() accepts

# (record, field number, largest value, field name); restated here, not read from probe.py.
U32 = 2 ** 32 - 1
NUMBERS = {
    "quiet-suite": (("quiet", 1, 6000, "frames"), ("quiet", 2, 200000, "random_calls"),
                    ("quiet", 3, U32, "last_frame")),
    "trace": (("end", 2, 131, "outcome"), ("vb", 1, U32, "frame"), ("vb", 2, 227, "scanline"),
              ("wait", 1, U32, "frame"), ("wait", 2, 227, "scanline"), ("mark", 2, U32, "frame"),
              ("mark", 3, 227, "scanline")),
}
# Every B_OUTCOME value but 0, link flag included: each is in range, none is right at the first menu.
UNFINISHED = tuple(str(value) for value in (*range(1, 11), *range(128, 132)))
# The 24 numbers of the "end" party list: (entry, part, largest value, name).
PARTY = tuple((entry, part, top, f"{'player' if entry < 6 else 'foe'} slot {entry % 6 + 1} {what}")
              for entry in range(12) for part, (what, top) in enumerate((("status", 4095), ("HP", 714))))


def last(lines, kind):
    return max(i for i, line in enumerate(lines) if line.split("|")[0] == kind)


def change(kind, edit):
    """An edit of the fields of the last record of one kind."""
    def changed(lines):
        at = last(lines, kind)
        return lines[:at] + ["|".join(edit(lines[at].split("|")))] + lines[at + 1:]
    return changed


def put(kind, at, value):
    return change(kind, lambda f: f[:at] + [value] + f[at + 1:])


def put_party(values):
    """Set numbers of the "end" party list, given as {(entry, part): text}."""
    def edit(fields):
        pairs = [pair.split(":") for pair in fields[3].split(",")]
        for (entry, part), value in values.items():
            pairs[entry][part] = value
        return fields[:3] + [",".join(":".join(pair) for pair in pairs)]
    return change("end", edit)


def limit_edits(mode):
    """One past each limit, 5000 digits, and text int() would take but the Lua never writes."""
    fields = [(kind, name, top, lambda v, k=kind, i=at: put(k, i, v)) for kind, at, top, name in NUMBERS[mode]]
    if mode == "trace":
        fields += [("end", name, top, lambda v, k=(entry, part): put_party({k: v}))
                   for entry, part, top, name in PARTY]
    for kind, name, top, setter in fields:
        wanted = f'malformed "{kind}" record, field {name}: '
        yield f"{kind} {name} = {top + 1}", setter(str(top + 1)), wanted + repr(str(top + 1))[:1]
        yield f"{kind} {name} = 5000 digits", setter(LONG), wanted + "5000 characters"
    first = NUMBERS[mode][0]
    for value in ("00", "+1", "1_0", " 1"):
        yield (f"{first[0]} {first[3]} = {value!r}", put(first[0], first[1], value),
               f"field {first[3]}: {value!r}")
    if mode == "trace":
        for value in ("11", "127"):  # between the B_OUTCOME values and the link flag's
            yield f"end outcome = {value}", put("end", 2, value), f"field outcome: {value!r}"


def wrong_outcome(line, value):
    """The diagnostic for an "end" record on that line with an in-range outcome other than 0."""
    return f'line {line}: "end" record, field outcome: {value} at the first menu, wanted 0'


def boundary_edits(mode):
    """Edits that stay within every limit: (label, edit, what the output must show).

    A trace's outcome is left as it was saved, 0: no other value is valid there.
    """
    for label, pick in (("largest", str), ("zero", lambda top: "0")):
        steps = [put(kind, at, pick(top)) for kind, at, top, name in NUMBERS[mode] if name != "outcome"]
        if mode == "trace":
            steps.append(put_party({(entry, part): pick(top) for entry, part, top, _ in PARTY}))

        def edit(lines, steps=steps):
            for step in steps:
                lines = step(lines)
            return lines
        shown = f"frames={pick(6000)} random_calls={pick(200000)}" if mode != "trace" else "iterations="
        yield f"every number {label}", edit, shown


def mixed_batches(mode, cases):
    """Bad logs in both games at once: {(game, variant, case): (edit, what the diagnostic names)}."""
    kind = "end" if mode == "trace" else "quiet"
    yield "mixed", {
        ("firered", "def", cases[0]): (lambda l: l[:-1] + ["done|0"], DONE),
        ("firered", "nocure", cases[1]): (lambda l: l[:-1], DONE),
        ("leafgreen", "retail", cases[1]): (change(kind, lambda f: f[:2]), f'malformed "{kind}" record')}
    # The first log judged is among them, so everything after it must still be judged.
    if mode == "trace":
        yield "mixed-limits", {
            ("firered", "retail", cases[0]): (put("end", 2, LONG), "field outcome: 5000 characters"),
            ("firered", "def", cases[1]): (put_party({(0, 1): "715"}), "field player slot 1 HP: '715'"),
            ("leafgreen", "nocure", cases[0]): (put("wait", 2, "228"), "field scanline: '228'")}
    else:
        yield "mixed-limits", {
            ("firered", "retail", cases[0]): (put("quiet", 1, LONG), "field frames: 5000 characters"),
            ("firered", "def", cases[1]): (put("quiet", 2, "200001"), "field random_calls: '200001'"),
            ("leafgreen", "def", cases[0]): (put("quiet", 3, str(U32 + 1)), "field last_frame: '4294967296'")}


def outcome_batch(cases, line):
    """Wrong outcomes in all variants of both games, as mixed_batches' values; line(key) finds "end".

    The last log also has a scanline out of range, which is reported instead.
    """
    wrong = {("firered", "retail", cases[0]): "4", ("firered", "def", cases[1]): "1",
             ("firered", "nocure", cases[0]): "131", ("leafgreen", "retail", cases[1]): "128",
             ("leafgreen", "def", cases[0]): "10", ("leafgreen", "nocure", cases[1]): "4"}
    batch = {key: (put("end", 2, value), wrong_outcome(line(key), value)) for key, value in wrong.items()}

    def both(lines):
        return put("wait", 2, "228")(put("end", 2, "4")(lines))
    batch["leafgreen", "def", cases[1]] = (both, "field scanline: '228'")
    return batch


def record_edits(kind, numbers):
    """Cut short at every length, one field too many, and each number missing or not a number."""
    bad = f'malformed "{kind}" record'
    size = {"quiet": 4, "vb": 3, "wait": 5, "mark": 4, "end": 4}[kind]
    for keep in range(1, size):
        # Cutting "end" before its "menu" is reported as not reaching the menu.
        wanted = "did not end at the first menu" if kind == "end" and keep == 1 else bad
        yield f"{kind} cut to {keep - 1} values", change(kind, lambda f, n=keep: f[:n]), wanted
    yield f"{kind} extra field", change(kind, lambda f: f + ["7"]), bad
    for at in numbers:
        for value in ("", "x", "-1", "1.5"):
            yield (f"{kind} field {at} = {value!r}",
                   change(kind, lambda f, i=at, v=value: f[:i] + [v] + f[i + 1:]), bad)


def edits(mode):
    kind = "end" if mode == "trace" else "quiet"
    yield "done|0", lambda l: l[:-1] + ["done|0"], DONE
    yield "done removed", lambda l: l[:-1], DONE
    yield "done twice", lambda l: l + ["done|1"], DONE
    yield "done early", lambda l: l[:-2] + ["done|1", l[-2]], DONE
    yield "record after done", lambda l: l + ["msg|0|after"], DONE
    yield "logged error", lambda l: l[:-1] + ["error|stand-in failure", l[-1]], "stand-in failure"
    once = f'exactly one "{kind}" record'
    yield f"{kind} removed", lambda l: l[:-2] + l[-1:], once
    yield f"{kind} twice", lambda l: l[:-1] + l[-2:], once
    if mode != "trace":
        yield from record_edits("quiet", (1, 2, 3))
        return
    yield from record_edits("end", (2,))
    yield ("end in the field", change("end", lambda f: f[:1] + ["field"] + f[2:]),
           "did not end at the first menu")
    bad = 'malformed "end" record'
    yield "end party missing", change("end", lambda f: f[:3] + [f[3].rsplit(",", 1)[0]]), bad
    yield "end party HP missing", change("end", lambda f: f[:3] + [f[3].rsplit(":", 1)[0]]), bad
    yield "end party HP text", change("end", lambda f: f[:3] + [f[3].rsplit(":", 1)[0] + ":x"]), bad
    yield from record_edits("vb", (1, 2))
    yield from record_edits("wait", (1, 2))
    for at in (3, 4):
        yield (f"wait address {at} short", change("wait", lambda f, i=at: f[:i] + [f[i][:-1]] + f[i + 1:]),
               'malformed "wait" record')
    yield from record_edits("mark", (2, 3))
    window = "no battle-start window"
    yield "no events mark", lambda l: [x for x in l if not x.startswith("mark|events|")], window
    yield "no chooseaction mark", lambda l: [x for x in l if not x.startswith("mark|chooseaction|")], window

    def swapped(lines):
        names = {"events": "chooseaction", "chooseaction": "events"}
        return [re.sub(r"^mark\|(events|chooseaction)\|", lambda m: f"mark|{names[m[1]]}|", x) for x in lines]
    yield "menu before battle start", swapped, window


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--quiet", required=True)
    parser.add_argument("--trace", required=True)
    parser.add_argument("--out", required=True)
    args = parser.parse_args()
    sources = {"quiet-suite": Path(args.quiet).resolve(), "trace": Path(args.trace).resolve()}
    out = Path(args.out).resolve()
    if out.exists() or any(s == out or s in out.parents for s in sources.values()):
        parser.error("--out must be a new folder outside --quiet and --trace")
    out.mkdir(parents=True)
    results = {game: [] for game in GAMES}

    def check(game, label, ok, note=""):
        results[game].append(ok)
        print(f"{'ok ' if ok else 'BAD'} {game:<9} {label}{'  ' + note if note else ''}")

    def copy(name, mode, games=GAMES):
        for game in games:
            for variant in VARIANTS:
                for case in CASES[mode]:
                    folder = f"{game}-{variant}-{case}-{mode}"
                    (out / name / folder).mkdir(parents=True)
                    shutil.copy(sources[mode] / folder / "run.log", out / name / folder)
        return out / name

    def damage(folder, mode, game, variant, case, edit):
        log = folder / f"{game}-{variant}-{case}-{mode}" / "run.log"
        lines = log.read_text().splitlines()
        changed = edit(lines)
        assert changed != lines, (mode, game, variant, "the edit changed nothing")
        log.write_text("".join(line + "\n" for line in changed))

    def replay(folder, mode, games):
        command = [sys.executable, "-B", str(HERE / "probe.py"), "--abilitycure", "unused-by-replay",
                   "--replay", str(folder), "--mode", mode, "--games", *games, "--cases", *CASES[mode]]
        done = subprocess.run(command + (["--parity"] if mode != "trace" else []), capture_output=True, text=True)
        # Kept as a list: a PASS printed before a FAIL for the same log must not go unseen.
        verdicts = re.findall(r"^VERDICT (\S+ \S+) (\S+)$", done.stdout, re.M)
        return done, verdicts

    def expected(mode, games, failing):
        """Every verdict of a replay in which the (game, variant, case) logs in "failing" are bad."""
        wanted = {}
        for game in games:
            for case in CASES[mode]:
                for variant in VARIANTS:
                    wanted[f"{case} {game}-{variant}"] = "FAIL" if (game, variant, case) in failing else "PASS"
                if mode != "trace":
                    broken = (game, "retail", case) in failing or (game, "def", case) in failing
                    wanted[f"parity-{case} {game}-def"] = "FAIL" if broken else "PASS"
        return sorted(wanted.items())

    def diagnosed(done, failing):
        """One diagnostic per bad log, naming its game, case, variant and what is wrong."""
        lines = [x for x in done.stdout.splitlines() if "INCOMPLETE" in x]
        named = {tuple(x.split()[:3]): x for x in lines}
        return (len(lines) == len(failing) and not done.stderr
                and all(wanted in named.get((game, case, variant), "")
                        for (game, variant, case), wanted in failing.items()))

    for mode, cases in CASES.items():
        folder = copy(f"{mode}-unchanged", mode)
        for game in GAMES:
            done, verdicts = replay(folder, mode, [game])
            ok = done.returncode == 0 and not done.stderr and sorted(verdicts) == expected(mode, [game], set())
            check(game, f"{mode}: unchanged logs", ok, f"{len(verdicts)} verdicts, exit {done.returncode}")
        for number, (label, edit, wanted) in enumerate([*edits(mode), *limit_edits(mode)]):
            for game in GAMES:
                for variant in VARIANTS:
                    folder = copy(f"{mode}-{number:03}-{game}-{variant}", mode, [game])
                    damage(folder, mode, game, variant, cases[0], edit)
                    done, verdicts = replay(folder, mode, [game])
                    ok = (done.returncode == 1 and diagnosed(done, {(game, variant, cases[0]): wanted})
                          and sorted(verdicts) == expected(mode, [game], {(game, variant, cases[0])}))
                    check(game, f"{mode} {variant}: {label}", ok, f"exit {done.returncode}")

        if mode == "trace":
            def end_line(game, variant, case):
                """(line number, record) of the saved log's "end" record."""
                lines = (sources[mode] / f"{game}-{variant}-{case}-{mode}" / "run.log").read_text().splitlines()
                at = last(lines, "end")
                return at + 1, lines[at]

            for game in GAMES:
                saved = [end_line(game, variant, case)[1] for variant in VARIANTS for case in cases]
                done, verdicts = replay(out / f"{mode}-unchanged", mode, [game])
                ok = (all(record.startswith("end|menu|0|") for record in saved) and done.returncode == 0
                      and not done.stderr and sorted(verdicts) == expected(mode, [game], set()))
                check(game, f"{mode} valid: saved end outcome = 0, unchanged", ok, f"{len(saved)} logs")
            for value in UNFINISHED:
                for game in GAMES:
                    for variant in VARIANTS:
                        key = (game, variant, cases[0])
                        folder = copy(f"{mode}-outcome-{value}-{game}-{variant}", mode, [game])
                        damage(folder, mode, *key, put("end", 2, value))
                        done, verdicts = replay(folder, mode, [game])
                        wanted = wrong_outcome(end_line(*key)[0], value)
                        ok = (done.returncode == 1 and diagnosed(done, {key: wanted})
                              and sorted(verdicts) == expected(mode, [game], {key}))
                        check(game, f"{mode} {variant}: end outcome = {value}", ok, f"exit {done.returncode}")
                        if value == "4":
                            (folder / "replay.log").write_text(done.stdout + done.stderr)

        # Values at the limits, in all three variants at once so that parity still holds.
        for number, (label, edit, shown) in enumerate(boundary_edits(mode)):
            for game in GAMES:
                folder = copy(f"{mode}-boundary-{number}-{game}", mode, [game])
                for variant in VARIANTS:
                    damage(folder, mode, game, variant, cases[0], edit)
                done, verdicts = replay(folder, mode, [game])
                ok = (done.returncode == 0 and not done.stderr and done.stdout.count(shown) >= len(VARIANTS)
                      and sorted(verdicts) == expected(mode, [game], set()))
                check(game, f"{mode} valid: {label}", ok, f"exit {done.returncode}")

        batches = list(mixed_batches(mode, cases))
        if mode == "trace":
            batches.append(("mixed-outcomes", outcome_batch(cases, lambda key: end_line(*key)[0])))
        for name, batch in batches:
            folder = copy(f"{mode}-{name}", mode)
            for (game, variant, case), (edit, _) in batch.items():
                damage(folder, mode, game, variant, case, edit)
            done, verdicts = replay(folder, mode, list(GAMES))
            ok = (done.returncode == 1 and diagnosed(done, {key: wanted for key, (_, wanted) in batch.items()})
                  and sorted(verdicts) == expected(mode, GAMES, set(batch)))
            (out / f"{mode}-{name}.log").write_text(done.stdout + done.stderr)
            failures = sum(result == "FAIL" for _, result in verdicts)
            for game in GAMES:
                check(game, f"{mode}: {name} batch", ok, f"{failures} FAIL of {len(verdicts)}")

    for game, mine in results.items():
        print(f"{game}: {sum(mine)}/{len(mine)} controls behaved")
    sys.exit(0 if all(all(mine) for mine in results.values()) else 1)


if __name__ == "__main__":
    main()
