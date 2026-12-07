"""Real-audio checks: the m4a key fix, and the tempo-jump transition."""

from __future__ import annotations

import json
import os
import shutil
import sqlite3
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import soundfile as sf

from djset.store import db

DEMO = Path.home() / "Music" / "djset-demo"
WAV = DEMO / "wav"
M4A = DEMO


def fresh(root: Path) -> sqlite3.Connection:
    if root.exists():
        shutil.rmtree(root)
    root.mkdir(parents=True)
    db.init_db(root / "library.db")
    return db.connect(root / "library.db")


def attr(conn, name, rec):
    row = conn.execute(
        "select value_json, source_immediate from v_attribute_resolved "
        "where recording_id=? and name=? and rn=1",
        (rec, name),
    ).fetchone()
    if not row:
        return None, None
    return json.loads(row[0]), row[1]


def report(label, conn):
    print(f"\n--- {label} ---")
    for rid, path in conn.execute(
        "select r.recording_id, a.path from recording r join asset a on a.recording_id=r.recording_id"
    ):
        bpm, bsrc = attr(conn, "bpm", rid)
        key, ksrc = attr(conn, "key", rid)
        keyname = key["value"]["name"] if key and isinstance(key["value"], dict) else key
        bpmv = bpm["value"] if bpm else None
        print(f"  {Path(path).name[:46]:<46} bpm={bpmv} key={keyname}  [{bsrc}]")


def main() -> int:
    root = Path("/tmp/tj/check")
    conn = fresh(root)
    os.environ["DJSET_DB"] = str(root / "library.db")
    from djset.cli import main as cli

    print("== analysing the two m4a previews (the format that used to fall back) ==")
    t0 = time.perf_counter()
    rc = cli(["scan", "--json", str(M4A)])
    print("scan rc", rc)
    rc = cli(["analyze", "--all", "--json"])
    print("analyze rc", rc, f"{time.perf_counter() - t0:.1f}s")
    report("m4a", conn)

    print("\n== the same audio as WAV ==")
    conn2 = fresh(root / "wavlib")
    os.environ["DJSET_DB"] = str(root / "wavlib" / "library.db")
    rc = cli(["scan", "--json", str(WAV)])
    rc = cli(["analyze", "--all", "--json"])
    report("wav", conn2)

    print("\n== tempo-jump render: 81 BPM vs 130 BPM ==")
    for keylock in ("repitch", "stretch"):
        out = Path(f"/tmp/tj/mix_{keylock}.wav")
        rc = cli([
            "mix", "build", "--out", str(out), "--allow-tempo-jump",
            "--keylock", keylock, "--json",
        ])
        if out.exists():
            info = sf.info(str(out))
            data, sr = sf.read(str(out), dtype="float32", always_2d=True)
            import numpy as np

            win = int(0.01 * sr)
            frames = len(data) // win
            rms = np.array([float(np.sqrt(np.mean(data[i * win:(i + 1) * win] ** 2))) for i in range(frames)])
            silent = np.where(rms < 1e-5)[0]
            tail_silence = 0.0
            for k in range(len(rms) - 1, -1, -1):
                if rms[k] < 1e-5:
                    tail_silence += 0.01
                else:
                    break
            print(f"  {keylock:<8} {info.duration:.3f}s frames={info.frames} "
                  f"silent_10ms_frames={len(silent)} tail_silence={tail_silence:.3f}s "
                  f"peak={float(np.abs(data).max()):.4f}")
        else:
            print(f"  {keylock}: no file")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
