"""Every cached stem set through the ladder, with the numbers that survive having no truth.

The corpus is pass-1 output, so there is no "what this should have been" — no ground truth
and therefore no true bleed dB. What *is* measurable across all of it:

* **reference level** — the unwanted stem against the bed. Decides refusal.
* **reference-free margin** — the bed's vocal-band energy against a phase-randomised
  surrogate of the reference (W8's metric). More negative = cleaner. A *difference* here is
  the suppression number this sweep can honestly report.
* **harm** — level, removal, and the worst single band, all against the original bed.
* **how often the ladder refuses**, and where.

The end-to-end bench is the ship gate because it has real ground truth. This is the
distribution: does the module behave sanely on all forty, or only on the four that were
picked?

    python bench/surgery_sweep.py --json out.json
    python bench/surgery_sweep.py --seconds 10 --limit 5
"""

from __future__ import annotations

import argparse
import json
import statistics
import sys
import time
from pathlib import Path
from typing import Any

import numpy as np
import soundfile as sf

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from djset.surgery import GateConfig, HarmBudget, StftConfig, run
from djset.surgery.bleed import MIN_REFERENCE_DB, bleed_margin, reference_level_db

STEMS = Path.home() / "Music" / "djset-mashups" / "stems" / "htdemucs"


def _plain(o: object) -> object:
    """Recursively coerce numpy scalars and arrays to JSON-native types."""
    if o is None or isinstance(o, (bool, int, float, str)):
        return o
    if isinstance(o, np.bool_):
        return bool(o)
    if isinstance(o, np.integer):
        return int(o)
    if isinstance(o, np.floating):
        return float(o)
    if isinstance(o, np.ndarray):
        if o.ndim == 0:
            return _plain(o.item())
        return [_plain(x) for x in o.tolist()]
    if isinstance(o, dict):
        return {str(k): _plain(v) for k, v in o.items()}
    if isinstance(o, (list, tuple)):
        return [_plain(x) for x in o]
    item = getattr(o, "item", None)
    if callable(item):
        return _plain(item())
    raise TypeError(f"not JSON serialisable: {type(o).__name__}")


def stem_sets(root: Path) -> list[Path]:
    return sorted(p for p in root.iterdir() if p.is_dir() and (p / "vocals.wav").exists())


def sweep_one(
    folder: Path, cfg: GateConfig, budget: HarmBudget, seconds: float
) -> dict[str, Any]:
    vocals, sr = sf.read(str(folder / "vocals.wav"), always_2d=True, dtype="float32")
    bed, sr2 = sf.read(str(folder / "no_vocals.wav"), always_2d=True, dtype="float32")
    if sr != sr2:
        raise SystemExit(f"{folder.name}: sample rates differ ({sr} vs {sr2})")
    n = int(seconds * sr)
    bed = np.ascontiguousarray(bed[:n])
    vocals = np.ascontiguousarray(vocals[: min(n, len(vocals))])

    ref_db = reference_level_db(bed, vocals, cfg=cfg.stft)
    row: dict[str, Any] = {
        "stem": folder.name,
        "reference_db": ref_db,
        "refused": ref_db < MIN_REFERENCE_DB,
    }
    if row["refused"]:
        row["reason"] = f"ref {ref_db:.1f} dB < floor {MIN_REFERENCE_DB:.0f} dB"
        return row

    before = bleed_margin(bed, vocals, cfg=cfg.stft)
    t0 = time.perf_counter()
    result = run(bed, vocals, config=cfg, budget=budget, target_db=None)
    secs = time.perf_counter() - t0
    after = bleed_margin(result.audio, vocals, cfg=cfg.stft)

    bands = result.numbers.spectral_delta_db
    row |= {
        "margin_before_db": before,
        "margin_after_db": after,
        "suppressed_db": before - after,
        "level_db": result.numbers.level_delta_db,
        "removed_db": result.numbers.removed_db,
        "worst_band_db": min(bands) if bands else None,
        "path": result.path(),
        "converged": bool(result.converged),
        "seconds": secs,
    }
    return row


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Ladder over the whole stem cache.")
    ap.add_argument("--seconds", type=float, default=30.0, help="audio per stem")
    ap.add_argument("--bands", type=int, default=16)
    ap.add_argument("--limit", type=int, default=0, help="first N stems only")
    ap.add_argument("--json", type=Path, default=None)
    args = ap.parse_args(argv)

    cfg = GateConfig(stft=StftConfig(sample_rate=44100), n_bands=args.bands)
    budget = HarmBudget()
    folders = stem_sets(STEMS)
    if args.limit:
        folders = folders[: args.limit]
    print(f"corpus sweep — {len(folders)} stem sets, {args.seconds:.0f}s each\n")

    rows: list[dict[str, Any]] = []
    for folder in folders:
        try:
            row = sweep_one(folder, cfg, budget, args.seconds)
        except Exception as exc:  # one bad stem must not lose the sweep
            row = {"stem": folder.name, "error": f"{type(exc).__name__}: {exc}"}
        rows.append(row)
        if "error" in row:
            print(f"  {folder.name:<26} ERROR {row['error']}")
        elif row["refused"]:
            print(f"  {folder.name:<26} refused  {row['reason']}")
        else:
            print(
                f"  {folder.name:<26} margin {row['margin_before_db']:+6.1f} → "
                f"{row['margin_after_db']:+6.1f} ({row['suppressed_db']:+5.1f})  "
                f"level {row['level_db']:+6.2f}  worst band {row['worst_band_db']:+6.2f}  "
                f"{row['path']}"
            )

    ok = [r for r in rows if "error" not in r and not r["refused"]]
    refused = [r for r in rows if r.get("refused")]
    errored = [r for r in rows if "error" in r]
    print(
        f"\n{len(ok)} measured, {len(refused)} refused (no usable reference), "
        f"{len(errored)} errored"
    )
    if ok:
        sup = [float(r["suppressed_db"]) for r in ok]
        lvl = [float(r["level_db"]) for r in ok]
        worst = [float(r["worst_band_db"]) for r in ok if r["worst_band_db"] is not None]
        print(
            f"suppressed: median {statistics.median(sup):+.1f} dB, "
            f"min {min(sup):+.1f}, max {max(sup):+.1f}"
        )
        print(f"wanted level: worst {min(lvl):+.2f} dB, median {statistics.median(lvl):+.2f} dB")
        print(f"worst single band: {min(worst):+.2f} dB" if worst else "")
        over = [r["stem"] for r in ok if float(r["level_db"]) < -budget.max_total_loss_db - 0.05]
        print(f"over the {budget.max_total_loss_db} dB cap: {over or 'none'}")
        quiet = [r["stem"] for r in ok if float(r["suppressed_db"]) < 0.5]
        print(f"did nothing (<0.5 dB): {len(quiet)} — {quiet}")

    if args.json:
        args.json.parent.mkdir(parents=True, exist_ok=True)
        args.json.write_text(json.dumps(_plain(rows), indent=2))
        print(f"\nwrote {args.json}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
