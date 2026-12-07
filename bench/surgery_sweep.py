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
from djset.surgery.residue import analyse as residue_analyse
from djset.surgery.report import plain as _plain, write_json as _write_json

STEMS = Path.home() / "Music" / "djset-mashups" / "stems" / "htdemucs"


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
    # Dominance answers "was that deep band damage, or the band being cleaned?" without ground
    # truth: `dominance` is the energy-weighted unwanted fraction of the source in that band, so
    # > 0.5 means removing it was the job. It does not say the removal is artifact-free — only
    # the ear can — but it rules out gutting a wanted-dominant band.
    # Dominance must be measured at the profile's own resolution: `loop` builds its numbers
    # with `evaluate`'s default n_bands=24 regardless of `--bands`, which only changes what the
    # ladder SELECTS. Measuring dominance at cfg.n_bands mixed two tables and indexed out of
    # range on four of six stems.
    res = residue_analyse(bed, vocals, cfg=cfg.stft, n_bands=len(bands))
    dom = [b.dominance for b in res.bands]
    deepest = int(np.argmin(bands)) if bands else None
    deep = [i for i, x in enumerate(bands) if x < -3.0]
    row |= {
        "margin_before_db": before,
        "margin_after_db": after,
        "suppressed_db": before - after,
        "level_db": result.numbers.level_delta_db,
        "removed_db": result.numbers.removed_db,
        "worst_band_db": min(bands) if bands else None,
        "worst_band_hz": [res.bands[deepest].lo_hz, res.bands[deepest].hi_hz] if deepest is not None else None,
        "worst_band_dominance": dom[deepest] if deepest is not None else None,
        "deep_bands": len(deep),
        "deep_bands_unwanted_dominant": sum(1 for i in deep if dom[i] > 0.5),
        "path": result.path(),
        "converged": bool(result.converged),
        "seconds": secs,
    }
    return row


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Ladder over the whole stem cache.")
    ap.add_argument("--seconds", type=float, default=30.0, help="audio per stem")
    ap.add_argument("--bands", type=int, default=16,
                    help="bands the ladder selects with; the reported profile is always 24")
    ap.add_argument("--limit", type=int, default=0, help="first N stems only")
    ap.add_argument("--only", default="", help="comma-separated stem names")
    ap.add_argument("--json", type=Path, default=None)
    args = ap.parse_args(argv)

    cfg = GateConfig(stft=StftConfig(sample_rate=44100), n_bands=args.bands)
    budget = HarmBudget()
    folders = stem_sets(STEMS)
    if args.only:
        want = {s.strip() for s in args.only.split(",") if s.strip()}
        folders = [f for f in folders if f.name in want]
        missing = want - {f.name for f in folders}
        if missing:
            raise SystemExit(f"no such stem set: {sorted(missing)}")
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
                f"level {row['level_db']:+6.2f}  worst band {row['worst_band_db']:+6.2f} dB "
                f"({row['worst_band_dominance']:.3f} unwanted)  {row['path']}"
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
        deep = sum(int(r["deep_bands"]) for r in ok)
        targeted = sum(int(r["deep_bands_unwanted_dominant"]) for r in ok)
        if deep:
            print(
                f"bands deeper than -3 dB: {deep}, of which unwanted-dominant: {targeted} "
                f"({100.0 * targeted / deep:.0f}%) — a deep band that was mostly the unwanted "
                f"stem is the job, not damage"
            )
        over = [r["stem"] for r in ok if float(r["level_db"]) < -budget.max_total_loss_db - 0.05]
        print(f"over the {budget.max_total_loss_db} dB cap: {over or 'none'}")
        quiet = [r["stem"] for r in ok if float(r["suppressed_db"]) < 0.5]
        print(f"did nothing (<0.5 dB): {len(quiet)} — {quiet}")

    if args.json:
        _write_json(args.json, rows)
        print(f"\nwrote {args.json}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
