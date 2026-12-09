"""End-to-end proof on real audio, through the same calls the tutor uses.

Runs the whole MCP surface against the real library: stats -> explain -> sequence (proposal)
-> apply -> inspect -> render -> export -> undo. Prints measured numbers, not claims.

The render directory is the run's lifetime. ``ProofRun`` creates a stamped run under
``$DJSET_PROOF_ROOT`` (default ``~/Music/djset-proofs``) and deletes it on exit — including
when a step raises — so a proof that renders half a gigabyte cannot leave it behind. Pass
``--keep`` to keep the renders on purpose (``djset proofs list`` then shows them, and
``djset proofs purge`` reclaims the space).

    python bench/real_proof.py [--db PATH] [--out ROOT] [--length N] [--keep]
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from djset import proofs
from djset.mcp import engine


def show(label: str, payload: dict, keep: int = 240) -> None:
    text = json.dumps(payload, default=str)
    print(f"{label}: {text[:keep]}{'…' if len(text) > keep else ''}")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default=None)
    ap.add_argument(
        "--out", default=None, metavar="ROOT",
        help="Root for this run's directory (default: $DJSET_PROOF_ROOT or ~/Music/djset-proofs)",
    )
    ap.add_argument("--length", type=int, default=None)
    ap.add_argument("--formats", default="wav24,flac24")
    ap.add_argument(
        "--keep", action="store_true",
        help="Keep this run's renders on purpose instead of deleting them on exit",
    )
    args = ap.parse_args()

    with proofs.ProofRun("real-proof", keep=args.keep, root=args.out) as run:
        if run.path is None:  # __enter__ creates it; narrowed for the type checker
            raise RuntimeError("proof run has no directory")
        return _run(args, run.path)
    raise AssertionError("unreachable: the with block always returns")


def _run(args: argparse.Namespace, out: Path) -> int:
    conn, error = engine._store_or_error(args.db)
    if error:
        print(json.dumps(error, indent=1))
        return 1

    t0 = time.perf_counter()
    stats = engine.library_stats(conn)
    print("== library.stats ==")
    print(json.dumps(stats["data"], indent=1))
    if stats["data"]["empty"]:
        print("Empty library — stopping here, which is the correct answer.")
        return 0

    print("\n== library.search (bpm 120-130) ==")
    found = engine.library_search(conn, bpm_min=120, bpm_max=130, limit=5)
    print(f"{found['data']['count']} match(es); first: {json.dumps(found['data']['tracks'][0], default=str)[:200]}")

    rid = found["data"]["tracks"][0]["recording_id"]
    print("\n== track.explain (camelot) — the evidence chain ==")
    explained = engine.track_explain(conn, rid, "camelot")
    d = explained["data"]
    print(f"{d['title']} by {d['artist']}: {d['value']} (confidence {d['confidence']})")
    print(f"  source: {d['source']}   decided_by: {d['decided_by']}")
    for obs in d["observations"]:
        print(f"  - {obs['source']}: {obs['value']} conf={obs['confidence']} status={obs['verification_status']}")

    print("\n== project.sequence — a proposal, nothing applied ==")
    t1 = time.perf_counter()
    proposal = engine.project_sequence(conn, mode="mood", length=args.length, name="real proof")
    seq_s = time.perf_counter() - t1
    if not proposal["ok"]:
        print(json.dumps(proposal, indent=1))
        return 1
    print(f"proposal {proposal['data']['proposal_id']} in {seq_s:.2f}s, "
          f"{len(proposal['data']['order'])} tracks, applied={proposal['data']['applied']}")
    if proposal["data"]["warnings"]:
        print(f"  warnings: {proposal['data']['warnings']}")

    print("\n== project.apply ==")
    applied = engine.project_apply(conn, proposal["data"]["proposal_id"])
    if not applied["ok"]:
        print(json.dumps(applied, indent=1))
        return 1
    project_id = applied["data"]["project_id"]
    print(f"project {project_id}: {applied['data']['tracks']} tracks, "
          f"{applied['data']['duration_s']:.1f}s")

    print("\n== project.inspect ==")
    inspected = engine.project_inspect(conn, project_id)["data"]
    kinds = {}
    for t in inspected["transitions"]:
        kinds[t["kind"]] = kinds.get(t["kind"], 0) + 1
    print(f"transitions: {kinds}")
    print(f"tempo map segments: {len(inspected['tempo_map'])}, "
          f"first={inspected['tempo_map'][0] if inspected['tempo_map'] else None}")

    print("\n== mix.render ==")
    t2 = time.perf_counter()
    started = engine.mix_render(
        conn, project_id, out=str(out), formats=args.formats.split(","), wait=True
    )
    if not started["ok"]:
        print(json.dumps(started, indent=1))
        return 1
    status = engine.render_status(started["data"]["job_id"])
    render_s = time.perf_counter() - t2
    if not status["ok"]:
        print(json.dumps(status, indent=1))
        return 1
    r = status["data"]["result"]
    print(f"render {render_s:.1f}s for {r['duration_s']:.1f}s of audio "
          f"({r['duration_s'] / max(render_s, 1e-9):.1f}x realtime)")
    print(f"  peak {r['peak_db']:.2f} dBFS, true peak {r['true_peak_db']:.2f} dBTP, "
          f"LUFS {r['lufs'] if r['lufs'] is None else round(r['lufs'], 2)}, "
          f"clipped {r['clipped_samples']}")
    print(f"  keylock {r['keylock']}, checksum {r['checksum']}")
    print(f"  master {r['master']}")
    for e in r["exported"]:
        print(f"  exported {e}")

    print("\n== undo ==")
    undone = engine.undo(conn, project_id)
    print(json.dumps(undone, indent=1)[:300])

    print(f"\ntotal {time.perf_counter() - t0:.1f}s")
    conn.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
