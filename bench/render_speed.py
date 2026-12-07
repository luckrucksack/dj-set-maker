"""Render-speed benchmark: build a long timeline and time a real render.

The number this reports is wall-clock for the whole render path (keylock, EQ, sum, limiter,
write), not a microbenchmark of one function. It repeats the fixture library along the
timeline because render cost is driven by *output* length, not by how many distinct files
the timeline points at — so a 60-minute timeline of three tracks costs what a 60-minute
timeline of sixty tracks costs, minus the file I/O.

    .venv/bin/python bench/render_speed.py --minutes 60
"""

from __future__ import annotations

import argparse
import json
import resource
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from djset.mix.project import build_transitions, plan_placements, save_plan  # noqa: E402
from djset.mix.render import render  # noqa: E402
from djset.mix.sequence import Candidate, sequence  # noqa: E402
from djset.mix.timeline import BeatGrid  # noqa: E402
from djset.store import queries  # noqa: E402
from tests.mixlib import seed_library  # noqa: E402

FIXTURES = Path(__file__).resolve().parents[1] / "tests" / "fixtures"
FILES = ["prog_am_120.wav", "prog_fsm_124.wav", "prog_c_128.wav"]


def build_long_project(conn, base: list[Candidate], grids: dict, minutes: float) -> dict:
    """Repeat the base set until the timeline is long enough, keeping ids distinct."""
    order: list[Candidate] = []
    for k in range(400):
        for cand in base:
            order.append(
                Candidate(
                    recording_id=f"{cand.recording_id}-{k}",
                    asset_id=cand.asset_id,
                    path=cand.path,
                    title=cand.title,
                    bpm=cand.bpm,
                    camelot=cand.camelot,
                    duration_s=cand.duration_s,
                    energy_raw=cand.energy_raw,
                    energy_score=cand.energy_score,
                )
            )
        placements, tempo, _ = plan_placements(order, grids_for(order, grids), transition_bars=4.0)
        if tempo.total_seconds >= minutes * 60.0:
            break
    transitions = build_transitions(order, placements, 4.0)
    return {"order": order, "placements": placements, "tempo": tempo, "transitions": transitions}


def grids_for(order: list[Candidate], grids: dict) -> dict:
    """Map every repeated id back to its source grid."""
    return {c.recording_id: grids[c.recording_id.rsplit("-", 1)[0]] for c in order}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--minutes", type=float, default=60.0)
    ap.add_argument("--keylock", default="repitch", choices=["repitch", "stretch"])
    args = ap.parse_args()

    tmp = Path(tempfile.mkdtemp(prefix="djset-bench-"))
    conn, base = seed_library(tmp, FIXTURES, FILES)
    grids = {}
    for cand in base:
        attrs = queries.get_attributes(conn, cand.recording_id)
        grids[cand.recording_id] = BeatGrid.from_attribute(
            attrs["beat_grid"].value if "beat_grid" in attrs else None, cand.bpm, cand.duration_s
        )

    plan = build_long_project(conn, base, grids, args.minutes)
    # The set-item table keys on recording_id, so the benchmark writes a plan whose ids exist
    # in the library: the timeline is stored against the base tracks and the render is what
    # is being measured, not the bookkeeping.
    ids = save_plan(
        conn,
        "bench",
        base * (len(plan["order"]) // len(base)),
        plan["placements"],
        plan["tempo"],
        plan["transitions"],
        keylock=args.keylock,
    )

    out = tmp / "bench.wav"
    t0 = time.perf_counter()
    result = render(conn, ids["project_id"], out, keylock=args.keylock)
    elapsed = time.perf_counter() - t0
    rss_mb = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / (1024 * 1024)

    report = {
        "minutes": round(result.duration_s / 60.0, 2),
        "tracks": result.track_count,
        "render_seconds": round(elapsed, 1),
        "realtime_factor": round(result.duration_s / elapsed, 1),
        "peak_db": round(result.peak_db, 2),
        "true_peak_db": round(result.true_peak_db, 2),
        "lufs": None if result.lufs is None else round(result.lufs, 2),
        "peak_rss_mb": round(rss_mb, 0),
        "checksum": result.checksum,
        "keylock": result.keylock,
    }
    print(json.dumps(report, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
