#!/usr/bin/env python3
"""Show that run.py's verdicts reject a passing log once it is damaged.

Takes the run.log of a case that passes, writes damaged copies into OUT and
judges each. The original is only read. No emulator is run.

    check_verdicts.py build/thunderaudio-test/.../run.log --case thunder-1 --out build/verdicts

A fade case also needs the build it came from, for the song names in its .elf,
and that build's expectation:

    check_verdicts.py build/.../run.log --case fadein-3 --out build/verdicts
        --rom pokefireleafdefinitive_firered --expect clean
"""
import argparse
import importlib.util
import re
import sys
from pathlib import Path

spec = importlib.util.spec_from_file_location("thunderaudio_run", Path(__file__).with_name("run.py"))
runner = importlib.util.module_from_spec(spec)
spec.loader.exec_module(runner)

SNAP = re.compile(r"^snap\|silenced\|0\|0\|", re.M)


def orphan(text, looped):
    """One orphaned channel in the final snapshot, with the peak left at zero."""
    text, count = SNAP.subn(f"snap|silenced|1|{looped}|", text)
    assert count == 1, "the log has no clean final snapshot"
    return text + f"chan|silenced|0|130|255|64|64|00000000|{looped}|00000000\n"


def change(text, pattern, replacement, count=1):
    """text with exactly count lines rewritten."""
    text, made = re.subn(pattern, replacement, text, flags=re.M)
    assert made == count, f"expected {count} line(s) matching {pattern}, found {made}"
    return text


def battle_variants(text):
    assert len(re.findall(r"^pcm\|0$", text, re.M)) == 1, "the log has no zero PCM peak"
    return [
        ("pcm-removed", change(text, r"^pcm\|0\n", ""), "no valid PCM peak"),
        ("pcm-nonzero", change(text, r"^pcm\|0$", "pcm|7"), "PCM peak 7"),
        ("pcm-invalid", change(text, r"^pcm\|0$", "pcm|"), "no valid PCM peak"),
        ("orphan-unlooped", orphan(text, 0), "orphaned channel"),
        ("orphan-looped", orphan(text, 1), "orphaned channel"),
    ]


def fade_variants(text, expect, variant):
    mask = r"^(snap\|silenced(?:\|\d+){5})\|\d+$"
    variants = [
        ("mask-missing", change(text, mask, r"\1"), "no tone-generator mask"),
        ("mask-empty", change(text, mask, r"\1|"), "not a four-bit number"),
        ("mask-text", change(text, mask, r"\1|x"), "not a four-bit number"),
        ("mask-too-big", change(text, mask, r"\1|16"), "not a four-bit number"),
    ]
    if not variant.isdigit():
        record = f"held|1|1|222|BGM|0|{runner.ID_NUMBER:08x}|100\nresumed|1|101\n"
        return variants + [("hold-added", record + text, "the natural case was held")]

    # The other build's lock value, and a clear number one past the real one.
    lock = runner.ID_NUMBER + (0 if expect == "clean" else 1)
    other = str(int(variant) + 1)
    wrong_clear = change(text, rf"^(held\|\d+\|){variant}\|", rf"\g<1>{other}|")
    wrong_clear = change(wrong_clear, rf"^resumed\|{variant}\|", f"resumed|{other}|")
    wrong_everywhere = change(wrong_clear, rf"^(imm\|\d+\|){variant}(\|.*\|1)$", rf"\g<1>{other}\2")
    return variants + [
        ("lock-wrong", change(text, r"^(held(?:\|\w+){5})\|[0-9a-f]{8}\|", rf"\g<1>|{lock:08x}|"),
         "lock at the hold"),
        ("clear-wrong", wrong_clear, f"held at track clear {other}"),
        # The injected clear agrees too, so only the case's own number can object.
        ("clear-wrong-all", wrong_everywhere, f"held at track clear {other}"),
        ("hold-removed", change(text, r"^held\|.*\n", ""), "exactly one complete hold"),
        ("resume-removed", change(text, r"^resumed\|.*\n", ""), "exactly one resume"),
        ("resume-twice", change(text, r"^(resumed\|.*\n)", r"\1\1"), "exactly one resume"),
        ("counter-stopped", change(text, r"^(resumed\|\d+)\|\d+$",
                                   r"\1|" + re.search(r"^held\|.*\|(\d+)$", text, re.M)[1]),
         "did not advance"),
    ]


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("log", type=Path)
    parser.add_argument("--case", required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--expect", choices=("stuck", "clean"), default="clean")
    parser.add_argument("--rom", help="path without extension, for a fade case's song names")
    parser.add_argument("--msys", default=r"C:\msys64")
    args = parser.parse_args()
    fade = args.case.startswith("fade")
    if fade and not args.rom:
        parser.error("a fade case needs --rom")

    names = runner.symbols(args, args.rom)[3] if fade else {}
    original = args.log.read_bytes()
    text = original.decode().replace(chr(13), "")  # mGBA writes CRLF on Windows
    variants = fade_variants(text, args.expect, args.case.split("-")[1]) if fade else battle_variants(text)
    args.out.mkdir(parents=True, exist_ok=True)
    wrong = 0
    for label, damaged, reason in [("unchanged", text, None)] + variants:
        copy = args.out / f"{args.case}-{label}.log"
        copy.write_bytes(damaged.encode())
        problems, _ = runner.judge(args.expect, args.case, runner.parse(copy), names)
        # A damaged copy must fail, and for the reason it was damaged.
        ok = not problems if reason is None else any(reason in problem for problem in problems)
        wrong += not ok
        print(f"{label:<16} {'PASS' if not problems else 'FAIL: ' + '; '.join(problems)}"
              f"{'' if ok else '  <- UNEXPECTED'}")
    assert args.log.read_bytes() == original
    print(f"{wrong} unexpected verdict(s); original log unchanged")
    sys.exit(1 if wrong else 0)


if __name__ == "__main__":
    main()
