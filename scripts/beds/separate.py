"""Separate the vocal from a source track to build a bed, with the repo's own measures."""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import numpy as np
import soundfile as sf

sys.path.insert(0, str(Path.home() / "workspace" / "dj-set-maker"))

from djset.mashup.pipeline import (  # noqa: E402
    separate_vocal,
    judge_bed,
    _stem_scores,
)
from djset.surgery.spectral import StftConfig, stft  # noqa: E402
from djset.surgery.bleed import vocal_band, leaked_content, voice_likeness, reference_level_db  # noqa: E402

SLUG = os.environ.get("BED_SLUG", "target")
WORK = Path(os.environ.get("BED_DIR", Path.home() / ".local/share/djset/beds" / SLUG))
SRC = Path(os.environ.get("BED_SOURCE", WORK / "raw" / "source.wav"))
STEM_DIR = WORK / "stems"
OUT_BED = WORK / "bed.wav"
OUT_VOC = WORK / "vocal.wav"


def vocal_band_energy_db(path: Path) -> float:
    x, _ = sf.read(str(path), dtype="float32", always_2d=True)
    cfg = StftConfig()
    sel = vocal_band(cfg)
    X = stft(x, cfg)[sel]
    return 10.0 * np.log10(max(float((np.abs(X) ** 2).sum()), 1e-20))


def main() -> None:
    print("=== separating vocal (mel-band RoFormer) ===", flush=True)
    res = separate_vocal(SRC, out_dir=STEM_DIR, slug=SLUG, force=True)
    voc_path = Path(res["path"])
    print(json.dumps({k: v for k, v in res.items() if k != "licence"}, indent=1), flush=True)

    mix, sr = sf.read(str(SRC), dtype="float32", always_2d=True)
    voc, _ = sf.read(str(voc_path), dtype="float32", always_2d=True)
    n = min(len(mix), len(voc))
    mix, voc = mix[:n], voc[:n]
    bed = mix - voc
    sf.write(str(OUT_BED), bed, sr, subtype="FLOAT")
    sf.write(str(OUT_VOC), voc, sr, subtype="FLOAT")

    scores = _stem_scores(SRC, voc_path)
    verdict = judge_bed(SRC, voc_path, record=SLUG)

    # Direct, plain number: voice-band energy in the output vs the original.
    orig_vb = vocal_band_energy_db(SRC)
    bed_vb = vocal_band_energy_db(OUT_BED)
    voc_vb = vocal_band_energy_db(OUT_VOC)
    residual = leaked_content(bed, voc)
    likeness = voice_likeness(residual, sr)

    report = {
        "source": str(SRC),
        "bed": str(OUT_BED),
        "vocal_stem": str(OUT_VOC),
        "duration_s": round(n / sr, 3),
        "model": res["model"],
        "stem_scores": {k: round(v, 3) for k, v in scores.items()},
        "judge_bed": {
            "bleed_db": round(verdict.bleed_db, 2),
            "leak_share_db": round(verdict.leak_share_db, 2),
            "threshold_db": round(verdict.threshold_db, 2),
        },
        "vocal_band_energy_dbfs": {
            "original_mix": round(orig_vb, 2),
            "bed_output": round(bed_vb, 2),
            "isolated_vocal": round(voc_vb, 2),
            "reduction_original_minus_bed_db": round(orig_vb - bed_vb, 2),
        },
        "reference_level_db": round(reference_level_db(bed, voc), 2),
        "residual_voice": {
            "leaked_rms_db": round(float(20 * np.log10(max(float(np.sqrt(np.mean(residual ** 2))), 1e-20))), 2),
            "voiced_share": round(likeness.voiced_share, 4),
            "mean_voiced_prob": round(likeness.mean_voiced_prob, 4),
            "f0_median_hz": likeness.f0_median_hz,
        },
    }
    print("=== REPORT ===", flush=True)
    print(json.dumps(report, indent=1), flush=True)
    (WORK / "separation-report.json").write_text(json.dumps(report, indent=1) + "\n")


if __name__ == "__main__":
    main()
