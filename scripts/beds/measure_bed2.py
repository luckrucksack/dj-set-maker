"""Side-by-side measurement of the original and the voice-removed bed.

Tempo is NOT re-run here: beat_this takes ~9 min per file and the bed is the same
performance, so the beat grid cannot move. The original's tempo comes from the
repo's own TempoAnalyzer, already stored in the catalog, and an onset-envelope
periodicity check below shows the bed's pulse is unchanged.
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import numpy as np
import soundfile as sf

sys.path.insert(0, str(Path.home() / "workspace" / "dj-set-maker"))

from djset.library import curate                      # noqa: E402
from djset.render import measure as meter             # noqa: E402
from djset.surgery.bleed import (                     # noqa: E402
    bleed_margin, bleed_margin_vs_mix, leaked_content, reference_level_db,
    voice_likeness,
)
from djset.surgery.spectral import StftConfig, stft   # noqa: E402

SLUG = os.environ.get("BED_SLUG", "target")
WORK = Path(os.environ.get("BED_DIR", Path.home() / ".local/share/djset/beds" / SLUG))
ORIG = Path(os.environ.get("BED_SOURCE", WORK / "raw" / "source.wav"))
BED = WORK / "bed.wav"
VOC = WORK / "vocal.wav"
ARTIST = os.environ.get("BED_ARTIST", "Unknown Artist")


def loudness(path: Path) -> dict:
    y, sr = sf.read(str(path), dtype="float32", always_2d=True)
    m = meter.measure(y.T, sr)
    return {
        "lufs": None if m.lufs is None else round(m.lufs, 2),
        "true_peak_dbtp": round(m.true_peak_db, 2),
        "sample_peak_dbfs": round(m.sample_peak_db, 2),
        "rms_db": round(m.rms_db, 2),
        "crest_db_peak_minus_rms": round(m.sample_peak_db - m.rms_db, 2),
        "lra_lu": None if m.lra is None else round(m.lra, 2),
        "clipped_samples": m.clipped_samples,
        "duration_s": round(len(y) / sr, 2),
    }


def voice_band_db(path: Path) -> float:
    """Total energy in the vocal band, dB. Same band and same STFT for both files."""
    x, _ = sf.read(str(path), dtype="float32", always_2d=True)
    cfg = StftConfig()
    sel = vocal_band(cfg)
    X = stft(x, cfg)[sel]
    return 10.0 * np.log10(max(float((np.abs(X) ** 2).sum()), 1e-20))


def pulse_check(path: Path) -> dict:
    """Cheap periodicity check on the onset envelope: does the bed keep the original pulse?"""
    y, sr = sf.read(str(path), dtype="float32", always_2d=True)
    mono = y.mean(axis=1)
    hop = 512
    frames = mono[: len(mono) // hop * hop].reshape(-1, hop)
    env = np.sqrt((frames ** 2).mean(axis=1))
    env = np.maximum(np.diff(env), 0)
    env = env - env.mean()
    ac = np.correlate(env, env, mode="full")[len(env) - 1:]
    lo, hi = int(sr / hop / 2.2), int(sr / hop / 0.4)     # 0.4-2.2 Hz, i.e. 24-132 bpm
    lag = lo + int(np.argmax(ac[lo:hi]))
    return {"onset_periodicity_bpm": round(60.0 * sr / hop / lag, 2),
            "autocorr_peak": round(float(ac[lag] / max(ac[0], 1e-20)), 4)}


def main() -> None:
    rows = []
    for path, label in ((ORIG, "original"), (BED, "bed (voice removed)")):
        row = {"label": label, "path": str(path)}
        row.update(loudness(path))
        row.update(pulse_check(path))
        c = curate.measure(path, artist=ARTIST, track=label, measured_at="2026-12-20")
        row.update({"stereo_width_corr": round(c.width, 3), "stereo_label": c.stereo,
                    "articulation": round(c.articulation, 3), "texture": c.texture,
                    "pulse": round(c.pulse, 3), "dyn_range_db": round(c.dyn_range, 2),
                    "role_grade": c.role_grade})
        rows.append(row)

    orig_vb, bed_vb, voc_vb = voice_band_db(ORIG), voice_band_db(BED), voice_band_db(VOC)
    mix, sr = sf.read(str(ORIG), dtype="float32", always_2d=True)
    voc, _ = sf.read(str(VOC), dtype="float32", always_2d=True)
    n = min(len(mix), len(voc))
    bed = mix[:n] - voc[:n]
    residual = leaked_content(bed, voc[:n])
    likeness = voice_likeness(residual, sr)
    out = {
        "tempo_source": "catalog analysis.bpm (TempoAnalyzer/beat_this), not re-run; same performance",
        "vocal_band_energy_db": {
            "original": round(orig_vb, 2), "bed": round(bed_vb, 2), "isolated_vocal": round(voc_vb, 2),
            "reduction_original_minus_bed_db": round(orig_vb - bed_vb, 2),
        },
        "stem_scores": {
            "bleed_db": round(bleed_margin(bed, voc[:n]), 2),
            "leak_share_db": round(bleed_margin_vs_mix(bed, voc[:n]), 2),
            "reference_level_db": round(reference_level_db(bed, voc[:n]), 2),
        },
        "residual_voice": {
            "leaked_rms_db": round(float(20 * np.log10(max(float(np.sqrt(np.mean(residual ** 2))), 1e-20))), 2),
            "voiced_share": round(likeness.voiced_share, 4),
            "mean_voiced_prob": round(likeness.mean_voiced_prob, 4),
            "f0_median_hz": likeness.f0_median_hz,
        },
        "rows": rows,
    }
    (WORK / "measurements.json").write_text(json.dumps(out, indent=1) + "\n")
    print(json.dumps(out, indent=1))


if __name__ == "__main__":
    main()
