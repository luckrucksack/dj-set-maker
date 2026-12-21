"""Lean side-by-side measurement: original vs voice-removed bed.

Avoids librosa.pyin (voice_likeness) which takes minutes on a 4.4-minute track; the
separation's own second-opinion score already reports voiced contamination (0.0), so
that question is answered without re-running the pitch tracker.
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import numpy as np
import soundfile as sf

sys.path.insert(0, str(Path.home() / "workspace" / "dj-set-maker"))

from djset.analyze.key import KeyAnalyzer                 # noqa: E402
from djset.config import Config                          # noqa: E402
from djset.library import curate                         # noqa: E402
from djset.render import measure as meter                # noqa: E402
from djset.surgery.spectral import StftConfig, stft      # noqa: E402

SLUG = os.environ.get("BED_SLUG", "target")
WORK = Path(os.environ.get("BED_DIR", Path.home() / ".local/share/djset/beds" / SLUG))
ORIG = Path(os.environ.get("BED_SOURCE", WORK / "raw" / "source.wav"))
BED = WORK / "bed.wav"
VOC = WORK / "vocal.wav"
ARTIST = os.environ.get("BED_ARTIST", "Unknown Artist")

# vocal band from the repo's own StftConfig-derived selection (300-5000 Hz per bleed.py)
CFG = StftConfig()
FREQS = np.fft.rfftfreq(CFG.n_fft, 1.0 / CFG.sample_rate)
VB = (FREQS >= 300.0) & (FREQS <= 5000.0)


def voice_band_db(path: Path, lo: float | None = None, hi: float | None = None) -> float:
    x, _ = sf.read(str(path), dtype="float32", always_2d=True)
    if lo is not None:
        x = x[int(lo * CFG.sample_rate):int(hi * CFG.sample_rate)]
    X = stft(x, CFG)[VB]
    return 10.0 * np.log10(max(float((np.abs(X) ** 2).sum()), 1e-20))


def basics(path: Path) -> dict:
    y, sr = sf.read(str(path), dtype="float32", always_2d=True)
    peak = float(np.abs(y).max())
    rms = float(np.sqrt((y.astype(np.float64) ** 2).mean()))
    l = y[:, 0].astype(np.float64)
    r = y[:, 1].astype(np.float64)
    corr = float(np.corrcoef(l, r)[0, 1]) if y.shape[1] > 1 else 1.0
    side = (l - r) / 2.0
    mid = (l + r) / 2.0
    return {
        "duration_s": round(len(y) / sr, 3),
        "sample_peak_dbfs": round(20 * np.log10(max(peak, 1e-20)), 2),
        "rms_db": round(20 * np.log10(max(rms, 1e-20)), 2),
        "crest_db": round(20 * np.log10(max(peak, 1e-20)) - 20 * np.log10(max(rms, 1e-20)), 2),
        "stereo_corr": round(corr, 3),
        "side_over_mid_db": round(20 * np.log10(max(float(np.sqrt((side ** 2).mean())), 1e-20))
                                  - 20 * np.log10(max(float(np.sqrt((mid ** 2).mean())), 1e-20)), 2),
        "clipped_samples": int((np.abs(y) >= 0.999).sum()),
    }


def main() -> None:
    out = {"rows": []}
    for path, label in ((ORIG, "original"), (BED, "bed (voice removed)")):
        row = {"label": label, "path": path.name}
        row.update(basics(path))
        row["voice_band_300_5000_db"] = round(voice_band_db(path), 2)
        try:
            m = meter.measure(sf.read(str(path), dtype="float32", always_2d=True)[0].T, 44100)
            row.update({"lufs": round(m.lufs, 2), "true_peak_dbtp": round(m.true_peak_db, 2),
                        "lra_lu": round(m.lra, 2)})
        except Exception as exc:                                   # noqa: BLE001
            row["meter_error"] = f"{type(exc).__name__}: {exc}"
        try:
            c = curate.measure(path, artist=ARTIST, track=label, measured_at="2026-12-20")
            row.update({"curate_width": round(c.width, 3), "curate_stereo": c.stereo,
                        "articulation": round(c.articulation, 3), "texture": c.texture,
                        "pulse": round(c.pulse, 3), "dyn_range_db": round(c.dyn_range, 2),
                        "role_grade": c.role_grade})
        except Exception as exc:                                   # noqa: BLE001
            row["curate_error"] = f"{type(exc).__name__}: {exc}"
        out["rows"].append(row)

    # key: the bed keeps the harmony, so measure it and compare with the original's catalog value
    try:
        cfg = Config.resolve()
        for path, label in ((ORIG, "original"), (BED, "bed (voice removed)")):
            from djset.analyze.context import AnalysisContext
            from djset.library.catalog import Track
            ctx = AnalysisContext(track=Track(track_id=label, path=path), audio_path=path, cfg=cfg)
            k = KeyAnalyzer().run(ctx)
            out.setdefault("keys", {})[label] = {
                "key": getattr(k, "key_name", None) or getattr(k, "key", None),
                "camelot": getattr(k, "camelot", None),
                "confidence": getattr(k, "confidence", None),
            }
    except Exception as exc:                                       # noqa: BLE001
        out["key_error"] = f"{type(exc).__name__}: {exc}"

    orig_vb, bed_vb, voc_vb = voice_band_db(ORIG), voice_band_db(BED), voice_band_db(VOC)
    out["vocal_band"] = {
        "band_hz": [300, 5000],
        "original_db": round(orig_vb, 2), "bed_db": round(bed_vb, 2),
        "isolated_vocal_db": round(voc_vb, 2),
        "reduction_original_minus_bed_db": round(orig_vb - bed_vb, 2),
        "reduction_on_voice_only_window_db": round(
            voice_band_db(ORIG, 150, 180) - voice_band_db(BED, 150, 180), 2),
    }
    (WORK / "measurements.json").write_text(json.dumps(out, indent=1) + "\n")
    print(json.dumps(out, indent=1))


if __name__ == "__main__":
    main()
