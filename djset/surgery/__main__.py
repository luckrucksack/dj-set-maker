"""``python -m djset.surgery`` — walk the ladder on a pair of pass-1 stems.

    python -m djset.surgery --wanted bed.wav --unwanted vocals.wav --out bed-clean.wav

Prints the reference-free bleed reading, the residue table, every rung of the ladder with
its measurement and verdict, and the before/after numbers. Writes only the file you name;
inputs are opened read-only.

The score column is the band-limited reference-free bleed from
:mod:`djset.surgery.bleed` — the same measure W8 validated on this corpus, so the numbers
are comparable to ``docs/separation-refinement.md``. Pass ``--other-vocals`` (any other
track's vocal stem) to get the chance floor printed alongside: a bed already at the floor
has nothing left for any method to find.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

import numpy as np
import soundfile as sf

from . import report
from .bleed import analyse as bleed_analyse
from .gate import GateConfig
from .loop import methods, run
from .measure import HarmBudget, evaluate
from .residue import analyse
from .spectral import StftConfig


def _load(path: Path) -> tuple[np.ndarray, int]:
    audio, sr = sf.read(str(path), dtype="float32", always_2d=True)
    return np.ascontiguousarray(audio, dtype=np.float32), int(sr)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        prog="djset.surgery",
        description="Second-pass suppression of the unwanted stem's residue.",
    )
    ap.add_argument("--wanted", required=True, type=Path, help="pass-1 stem to keep")
    ap.add_argument("--unwanted", required=True, type=Path, help="pass-1 stem to suppress")
    ap.add_argument("--other-vocals", type=Path, default=None,
                    help="a different track's vocals stem, for the chance floor")
    ap.add_argument("--out", type=Path, help="write the cleaned stem here")
    ap.add_argument("--depth", type=float, default=0.9, help="mask depth, default 0.9")
    ap.add_argument("--knee", type=float, default=0.15, help="smoothstep half-width, 0.15")
    ap.add_argument("--floor-db", type=float, default=-45.0, help="mask gain floor, -45")
    ap.add_argument("--bands", type=int, default=24, help="report band count, 24")
    ap.add_argument("--target-db", type=float, default=6.0,
                    help="score that counts as done, default 6; 0 walks the whole ladder")
    ap.add_argument("--max-methods", type=int, default=6, help="ladder length, default 6")
    ap.add_argument("--json", action="store_true", help="emit a JSON report instead of text")
    args = ap.parse_args(argv)

    wanted, sr = _load(args.wanted)
    unwanted, sr2 = _load(args.unwanted)
    if sr != sr2:
        print(f"error: sample rates differ ({sr} vs {sr2})", file=sys.stderr)
        return 2
    if wanted.shape != unwanted.shape:
        n = min(wanted.shape[0], unwanted.shape[0])
        ch = min(wanted.shape[1], unwanted.shape[1])
        wanted, unwanted = wanted[:n, :ch], unwanted[:n, :ch]

    cfg = GateConfig(
        stft=StftConfig(sample_rate=sr),
        n_bands=args.bands,
        depth=args.depth,
        knee=args.knee,
        floor_db=args.floor_db,
    )
    other = _load(args.other_vocals)[0] if args.other_vocals else None
    bleed = bleed_analyse(wanted, unwanted, other_vocals=other, cfg=cfg.stft)
    residue = analyse(wanted, unwanted, cfg=cfg.stft, n_bands=cfg.n_bands)

    ladder = run(
        wanted,
        unwanted,
        config=cfg,
        budget=HarmBudget(),
        target_db=args.target_db or None,
        ladder=methods(cfg, n_methods=args.max_methods),
    )
    after = bleed_analyse(ladder.audio, unwanted, cfg=cfg.stft)
    numbers = evaluate(wanted, wanted, cfg=cfg.stft, n_bands=cfg.n_bands)

    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        sf.write(str(args.out), ladder.audio, sr, subtype="FLOAT")

    if args.json:
        print(
            report.dumps(
                {
                    "wanted": str(args.wanted),
                    "unwanted": str(args.unwanted),
                    "sample_rate": sr,
                    "score": "band_limited_reference_free_margin",
                    "bleed_before": bleed.as_dict(),
                    "bleed_after": after.as_dict(),
                    "suppressed_db": round(bleed.bleed_db - after.bleed_db, 2),
                    "before": numbers.as_dict(),
                    "after": ladder.numbers.as_dict(),
                    "residue": residue.as_dict(),
                    "rungs": [
                        {
                            "rung": r.rung,
                            "method": r.method,
                            "setting": r.setting,
                            "score_db": round(r.score_db, 2),
                            "margin_db": round(r.margin_db, 2) if r.margin_db is not None else None,
                            "level_delta_db": round(r.level_delta_db, 3),
                            "removed_db": round(r.removed_db, 2),
                            "harm": list(r.harm_violations),
                            "accepted": r.accepted,
                            "reason": r.reason,
                        }
                        for r in ladder.rungs
                    ],
                    "path": ladder.path(),
                    "converged": ladder.converged,
                    "reason": ladder.reason,
                },
                indent=2,
            )
        )
        return 0

    print(f"wanted   {args.wanted}")
    print(f"unwanted {args.unwanted}")
    print()
    print("bleed — reference-free, band-limited 300–5000 Hz (W8's measure)")
    print(f"  before: {bleed.summary()}")
    print(f"  after:  {after.summary()}")
    print(f"  suppressed {bleed.bleed_db - after.bleed_db:+.2f} dB")
    print()
    print("residue — where the unwanted stem lives inside the wanted one")
    print(residue.table())
    print(f"  {residue.summary()}")
    print()
    print("ladder — score is the reference-free margin, not a ground-truth bleed")
    print(ladder.table())
    print()
    print(f"  path: {ladder.path()}  ({ladder.reason}, converged={ladder.converged})")
    if ladder.reason == "degenerate_reference":
        # Loud on purpose. The failure this guards against is not a crash, it is a
        # plausible-looking table: against rap-shook's empty vocal stem the fit reported
        # −8.3 dB of bleed with a 20 dB margin and then subtracted noise from a clean bed.
        # A quiet line here would let that through.
        print()
        print("  " + "!" * 74)
        print("  WARNING: REFUSED — the unwanted stem carries no usable reference signal.")
        print(f"           {ladder.rungs[0].setting}")
        print("           Nothing was changed; the stem is returned untouched.")
        print("           A bleed number from this pairing would be fiction, not measurement.")
        print("  " + "!" * 74)
    print(
        f"  wanted level {ladder.numbers.level_delta_db:+.2f} dB, "
        f"removed {ladder.numbers.removed_db:+.1f} dB of the stem, "
        f"worst band {min(ladder.numbers.spectral_delta_db):+.1f} dB"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
