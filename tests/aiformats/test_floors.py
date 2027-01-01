#!/usr/bin/env python3
"""Offline check of floors.py's judge and controls, before or without a live run.

Builds made-up floor logs: route, roster and native records written from the
source expectations, and row records copied from the passing 1F Trainer Tower
logs of an FL7 archive (same format). The made-up logs must pass, and every
floors.py control on them must fail exactly the cases it names. This says
nothing about the game: only a live run does.

    python test_floors.py --archive <queue>/archive/fl7
"""
import argparse
import importlib.util
import json
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location("aiformats_floors", HERE / "floors.py")
F = importlib.util.module_from_spec(spec)
spec.loader.exec_module(F)
R, C, L, T = F.R, F.C, F.L, F.T


def encrypt(mon):
    """A 100-byte struct Pokemon holding the wanted fields."""
    def halves(*values):
        return b"".join(v.to_bytes(2, "little") for v in values)

    ivs = sum(v << (5 * i) for i, v in enumerate(mon["ivs"])) | (mon["ability"] << 31)
    parts = [halves(mon["species"], mon["item"]) + bytes(8), halves(*mon["moves"]) + bytes(4),
             bytes(mon["evs"]) + bytes(6), bytes(4) + ivs.to_bytes(4, "little") + bytes(4)]
    order = T.ORDERS[mon["personality"] % 24]
    secure = b"".join(parts[kind] for kind in order)
    checksum = sum(int.from_bytes(secure[i:i + 2], "little") for i in range(0, 48, 2)) & 0xFFFF
    key = mon["personality"]  # OT id 0 in these made-up records
    body = b"".join((int.from_bytes(secure[i:i + 4], "little") ^ key).to_bytes(4, "little")
                    for i in range(0, 48, 4))
    raw = bytearray(100)
    raw[0:4] = mon["personality"].to_bytes(4, "little")
    raw[28:30] = checksum.to_bytes(2, "little")
    raw[32:80] = body
    raw[84] = F.PLAYER["level"]
    return bytes(raw)


def native(want):
    double = want["format"] == T.DOUBLE
    deciders, players = ((1, 3), (0, 2)) if double else ((1,), (0,))
    types = C.TOWER | (C.TYPE_DOUBLE if double else 0)
    lines = []

    def mon(battler):
        if battler in deciders:
            entry = want["team"][deciders.index(battler)]
            species, moves = entry["species"], entry["moves"]
        else:
            species, moves = C.SNORLAX, [332, C.SPLASH, 0, 0]
        stats = "17|0|0|200|200|50|100|100|100|100|0|0|0|6,6,6,6,6,6,6,6"
        return f"mon|{battler}|{species}|{stats}|{','.join(map(str, moves))}|20,20,20,20"

    for battler in deciders:
        scores = [100 if move else 0 for move in want["team"][deciders.index(battler)]["moves"]]
        lines.append(f"flags|{battler}|{types | 4}|7|0|0")
        lines.append(f"decide|{battler}|0|{'|'.join(map(str, scores))}|{players[0]}")
        lines += [mon(b) for b in sorted(deciders + players)]
        lines += [f"history|{battler}|{slot}|0,0,0,0,0,0,0,0|0" for slot in (0, 1)]
        lines.append(f"party|{battler}|{','.join(['0'] * len(deciders + players))}")
    lines += [f"chosen|{b}|{want['team'][deciders.index(b)]['moves'][0]}" for b in deciders]
    return lines


def made_up(session, bodies):
    """The log a clean run of this session would write. bodies: {row set: {row: lines}}."""
    plan = F.SESSIONS[session]
    lines = ["started|1", f"route|menu|{C.MENU_YES_NO_INFO}", f"route|menu|{C.MENU_TOWER_MODE}",
             f"route|challenge|{plan['challenge']}"]
    for floor in range(1, plan["floors"] + 1):
        x, y = F.trigger_of(session, floor)
        lines += [f"route|floor|2|{floor}|4|6", f"route|healed|{floor}", f"route|trigger|{x}|{y}"]
        for number, index, name in F.battles(session):
            if number != floor:
                continue
            want = T.battle(plan["challenge"], floor, index)
            types = C.TOWER | (C.TYPE_DOUBLE if want["format"] == T.DOUBLE else 0) | 4
            party = b"".join(encrypt(m) for m in want["team"]).ljust(600, b"\0")
            opponent = (want["name_bytes"] + [255] * 11)[:11]
            lines += ["route|dobattle",
                      f"route|roster|{floor}|{index}|{plan['challenge']}|{floor - 1}|{types}|"
                      f"{T.layout_id(floor, want['format'])}|{','.join(map(str, opponent))}|"
                      f"{want['format']},{want['facility']}|{party.hex()}",
                      f"route|savestate|{types}"]
            key = f"F{floor}B{index}"
            for row in F.ROWS.get(name, []):
                lines += [f"row|{key}/{row['name']}"] + bodies[name][row["name"]]
            lines += [f"row|{key}/native"] + native(want)
            lines.append(f"route|outcome|1|{types}")
        lines.append(f"route|cleared|{floor}")
    return "\n".join(lines + ["done|1"]) + "\n"


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--archive", required=True, help="the FL7 archive folder")
    args = parser.parse_args()
    archive = Path(args.archive).resolve()
    passed = True
    for game, run in (("fire", "run-002/work-fire"), ("leaf", "run-003/work-leaf")):
        roms = [f"{game}-retail", f"{game}-def"]
        saved = json.loads((archive / run / "symbols.json").read_text())
        labels = {label: [tuple(v) for v in saved[label]["labels"]] for label in roms}
        with tempfile.TemporaryDirectory(prefix="aiformats-floors-") as temporary:
            work = Path(temporary)
            for label in roms:
                bodies = {}
                for name, source in (("floor-single", "tower-single"), ("floor-double", "tower-double")):
                    rows = L.split(L.read(archive / run / f"{label}-{source}" / "run.log"))[1]
                    bodies[name] = {row: ["|".join(r) for r in records if r[0] != "done"] for row, records in rows}
                for session in F.SESSIONS:
                    (work / f"{label}-{session}").mkdir()
                    (work / f"{label}-{session}" / "run.log").write_text(made_up(session, bodies))
            failures = []
            verdicts = F.report(work, roms, list(F.SESSIONS), labels,
                                out=lambda line: failures.append(line) if " FAIL " in line else None)
            print(f"made-up {game}: {sum(verdicts.values())}/{len(verdicts)} PASS")
            for line in failures[:10]:
                print(line[:400])
            caught, judged = F.controls(work, roms, list(F.SESSIONS), labels,
                                        out=lambda line: print(line) if " FAIL" in line else None)
            print(f"made-up {game} controls: {caught}/{judged} PASS")
            good, tried = F.record_controls(work, roms, list(F.SESSIONS), labels,
                                            out=lambda line: print(line) if " FAIL" in line else None)
            print(f"made-up {game} record controls: {good}/{tried} PASS")
            passed &= all(verdicts.values()) and bool(verdicts) and caught == judged and judged > 0
            passed &= good == tried and tried > 0
    print("test_floors", "PASS" if passed else "FAIL")
    sys.exit(0 if passed else 1)


if __name__ == "__main__":
    main()
