"""Direct measurement of original vs bed. Pure numpy + soundfile, streamed in blocks.

Never materialises the whole spectrogram: on an 8 GB machine already swapping, the
naive n_frames x n_fft array peaks around 1 GB and is the difference between a result
and a swap death.

Reports voice-band energy (300-5000 Hz), RMS, peak, crest, stereo correlation and
side/mid balance for both files, the per-30s voice-band profile used to choose the cut
window, and the isolated vocal stem as the reference.
"""
from __future__ import annotations

import json
import os
from pathlib import Path

import numpy as np
import soundfile as sf

SLUG = os.environ.get("BED_SLUG", "target")
WORK = Path(os.environ.get("BED_DIR", Path.home() / ".local/share/djset/beds" / SLUG))
ORIG = Path(os.environ.get("BED_SOURCE", WORK / "raw" / "source.wav"))
BED = WORK / "bed.wav"
VOC = WORK / "vocal.wav"

N_FFT, HOP, BLOCK = 2048, 512, 512
WIN = np.hanning(N_FFT).astype(np.float64)


def band_power(x: np.ndarray, sr: int, lo: float, hi: float, want_series: bool = False):
    """Total power in [lo, hi] Hz, streamed. Optionally also the per-frame series (dB)."""
    mono = x.mean(axis=1).astype(np.float64)
    freqs = np.fft.rfftfreq(N_FFT, 1.0 / sr)
    sel = (freqs >= lo) & (freqs <= hi)
    n = (len(mono) - N_FFT) // HOP + 1
    total = 0.0
    series = np.empty(n, dtype=np.float64) if want_series else None
    for start in range(0, n, BLOCK):
        stop = min(start + BLOCK, n)
        idx = np.arange(N_FFT)[None, :] + HOP * np.arange(start, stop)[:, None]
        X = np.fft.rfft(mono[idx] * WIN, axis=1)
        p = (np.abs(X) ** 2)[:, sel].sum(axis=1)
        total += float(p.sum())
        if want_series:
            series[start:stop] = p
    return (10.0 * np.log10(max(total, 1e-20)), series) if want_series else 10.0 * np.log10(max(total, 1e-20))


def basics(path: Path) -> dict:
    y, sr = sf.read(str(path), dtype="float32", always_2d=True)
    p = float(np.abs(y).max())
    rms = float(np.sqrt((y.astype(np.float64) ** 2).mean()))
    l, r = y[:, 0].astype(np.float64), y[:, 1].astype(np.float64)
    side, mid = (l - r) / 2.0, (l + r) / 2.0
    return {
        "duration_s": round(len(y) / sr, 3),
        "sample_peak_dbfs": round(20 * np.log10(max(p, 1e-20)), 2),
        "rms_db": round(20 * np.log10(max(rms, 1e-20)), 2),
        "crest_db": round(20 * np.log10(max(p, 1e-20)) - 20 * np.log10(max(rms, 1e-20)), 2),
        "stereo_corr": round(float(np.corrcoef(l, r)[0, 1]), 3),
        "side_minus_mid_db": round(20 * np.log10(max(float(np.sqrt((side ** 2).mean())), 1e-20))
                                   - 20 * np.log10(max(float(np.sqrt((mid ** 2).mean())), 1e-20)), 2),
        "clipped": int((np.abs(y) >= 0.999).sum()),
    }


def window_profile(path: Path, step: float = 30.0) -> list:
    x, sr = sf.read(str(path), dtype="float32", always_2d=True)
    total = len(x) / sr
    out, t = [], 0.0
    while t + step <= total + 1e-6:
        out.append({"t0": int(t), "t1": int(t + step),
                    "voice_band_db": round(band_power(x[int(t * sr):int((t + step) * sr)], sr, 300, 5000), 2)})
        t += step
    return out


def main() -> None:
    res = {"rows": []}
    for path, label in ((ORIG, "original"), (BED, "bed (voice removed)")):
        row = {"label": label, "file": path.name}
        row.update(basics(path))
        row["voice_band_300_5000_db"] = round(
            band_power(sf.read(str(path), dtype="float32", always_2d=True)[0], 44100, 300, 5000), 2)
        res["rows"].append(row)

    ov = band_power(sf.read(str(ORIG), dtype="float32", always_2d=True)[0], 44100, 300, 5000)
    bv = band_power(sf.read(str(BED), dtype="float32", always_2d=True)[0], 44100, 300, 5000)
    vv = band_power(sf.read(str(VOC), dtype="float32", always_2d=True)[0], 44100, 300, 5000)
    res["vocal_band"] = {
        "band_hz": [300, 5000], "original_db": round(ov, 2), "bed_db": round(bv, 2),
        "isolated_vocal_db": round(vv, 2), "reduction_original_minus_bed_db": round(ov - bv, 2),
    }

    # residual voice: does the bed's band energy still track the isolated vocal's envelope?
    mix, sr = sf.read(str(ORIG), dtype="float32", always_2d=True)
    voc, _ = sf.read(str(VOC), dtype="float32", always_2d=True)
    n = min(len(mix), len(voc))
    bed = mix[:n] - voc[:n]
    _, s_bed = band_power(bed, sr, 300, 5000, want_series=True)
    _, s_voc = band_power(voc[:n], sr, 300, 5000, want_series=True)
    m = min(len(s_bed), len(s_voc))
    a, b = 10 * np.log10(s_bed[:m] + 1e-20), 10 * np.log10(s_voc[:m] + 1e-20)
    res["residual_voice"] = {
        "frame_corr_bed_band_vs_vocal_band": round(float(np.corrcoef(a, b)[0, 1]), 4),
        "bed_band_db": round(10 * np.log10(max(float(s_bed.sum()), 1e-20)), 2),
        "vocal_band_db": round(10 * np.log10(max(float(s_voc.sum()), 1e-20)), 2),
        "residual_below_vocal_db": round(
            10 * np.log10(max(float(s_bed.sum()), 1e-20)) - 10 * np.log10(max(float(s_voc.sum()), 1e-20)), 2),
    }
    res["windows_original"] = window_profile(ORIG)
    res["windows_bed"] = window_profile(BED)

    (WORK / "measurements-direct.json").write_text(json.dumps(res, indent=1) + "\n")
    print(json.dumps(res, indent=1))


if __name__ == "__main__":
    main()
