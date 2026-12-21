"""Which 30 s window carries the least surviving voice, measured window by window.

The earlier window choice used the *original's* 2-8 kHz energy, which is the wrong
criterion: what matters is how much voice survives in the bed. Same per-bin projection
as measure_reduction.py, applied to every 30 s window, plus a bed-loudness column so the
window is not chosen on reduction alone.
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import numpy as np
import soundfile as sf

sys.path.insert(0, str(Path.home() / "workspace" / "dj-set-maker"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from measure_reduction import residual_db  # noqa: E402

SLUG = os.environ.get("BED_SLUG", "target")
WORK = Path(os.environ.get("BED_DIR", Path.home() / ".local/share/djset/beds" / SLUG))
ORIG = Path(os.environ.get("BED_SOURCE", WORK / "raw" / "source.wav"))
BED = WORK / "bed.wav"
VOC = WORK / "vocal.wav"


def main() -> None:
    mix, sr = sf.read(str(ORIG), dtype="float32", always_2d=True)
    bed, _ = sf.read(str(BED), dtype="float32", always_2d=True)
    voc, _ = sf.read(str(VOC), dtype="float32", always_2d=True)
    total = len(mix) / sr

    rows = []
    t = 0.0
    while t + 30 <= total + 1e-6:
        lo, hi = int(t * sr), int((t + 30) * sr)
        full = residual_db(bed[lo:hi], voc[lo:hi], sr, 300, 5000)
        whisp = residual_db(bed[lo:hi], voc[lo:hi], sr, 1000, 4000)
        b = bed[lo:hi].mean(axis=1).astype(np.float64)
        v = voc[lo:hi].mean(axis=1).astype(np.float64)
        rows.append({
            "window": f"{int(t)}-{int(t + 30)}s",
            "reduction_full_band_db": full["vocal_reduction_db"],
            "reduction_whisper_band_db": whisp["vocal_reduction_db"],
            "residual_vs_bed_band_db": full["residual_relative_to_bed_band_db"],
            "bed_rms_db": round(20 * np.log10(max(float(np.sqrt((b ** 2).mean())), 1e-20)), 2),
            "vocal_rms_db": round(20 * np.log10(max(float(np.sqrt((v ** 2).mean())), 1e-20)), 2),
        })
        t += 30

    rows.sort(key=lambda r: -r["reduction_full_band_db"])
    best = rows[0]
    out = {
        "sorted_by_reduction_best_first": rows,
        "best_window": best["window"],
        "best_reduction_full_band_db": best["reduction_full_band_db"],
        "best_reduction_whisper_band_db": best["reduction_whisper_band_db"],
    }
    (WORK / "window-reduction.json").write_text(json.dumps(out, indent=1) + "\n")
    print(json.dumps(out, indent=1))


if __name__ == "__main__":
    main()
