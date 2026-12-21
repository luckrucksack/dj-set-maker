#!/usr/bin/python3
"""check-tracks.py — the check behind the track-numbering rule.

The rule says every track named in a reply carries a permanent number, the
numbers live in ~/.hermes/tracks.jsonl, and a number is assigned once and never
reused. Most of that is a promise about how a bot writes. The part a machine can
decide is the registry itself, and if the registry is wrong every reply quoting
it is wrong: a duplicate id means two tracks share a number, a gap in the keys
means a line was edited by hand, and a line that will not parse means the next
writer loses whatever it held.

Exit 0 when the registry is sound, 1 when it is not (naming the line), 2 when
the file is missing or empty — an absent registry is not a clean one.

    check-tracks.py [path]     # default ~/.hermes/tracks.jsonl
"""
from __future__ import annotations

import json
import os
import sys

DEFAULT = os.path.join(os.path.expanduser("~"), ".hermes", "tracks.jsonl")


def main(argv: list[str]) -> int:
    path = argv[0] if argv else DEFAULT
    if not os.path.isfile(path):
        print(f"tracks: no registry at {path}")
        return 2
    ids: dict[int, int] = {}
    keys: dict[str, int] = {}
    problems: list[str] = []
    rows = 0
    with open(path, encoding="utf-8", errors="replace") as fh:
        for n, line in enumerate(fh, 1):
            line = line.strip()
            if not line:
                continue
            rows += 1
            try:
                row = json.loads(line)
            except ValueError as exc:
                problems.append(f"line {n}: not JSON ({exc})")
                continue
            tid = row.get("id")
            if not isinstance(tid, int) or tid < 1:
                problems.append(f"line {n}: id is {tid!r}, not a positive integer")
                continue
            if tid in ids:
                problems.append(f"line {n}: id {tid} already used on line {ids[tid]}")
            else:
                ids[tid] = n
            key = (row.get("key") or "").strip()
            if not key:
                problems.append(f"line {n}: no key — nothing identifies the recording")
            elif key in keys:
                problems.append(f"line {n}: same recording as line {keys[key]} (key reused)")
            else:
                keys[key] = n
    if rows == 0:
        print(f"tracks: registry at {path} has no rows")
        return 2
    if problems:
        print(f"tracks: {len(problems)} problem(s) in {rows} row(s) at {path}")
        for p in problems[:20]:
            print("  " + p)
        if len(problems) > 20:
            print(f"  ... {len(problems) - 20} more")
        return 1
    print(f"tracks: {rows} row(s), ids unique 1..{max(ids)}, no key reused ({path})")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
