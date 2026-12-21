"""How much of the voice is left in the bed, in dB. Streamed, per-bin projection.

The repo's bleed method: band-limit both signals, fit the bed as a Wiener-filtered copy
of the vocal stem, and whatever the filter explains IS the residual voice. Reported over
300-5000 Hz (the repo's band) and over 1000-4000 Hz, where a whisper's energy actually
sits: a whisper is unvoiced, so a pitch-based "voiced residue" number cannot speak to it.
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

N_FFT, HOP, BLOCK = 4096, 1024, 512
WIN = np.hanning(N_FFT).astype(np.float64)


def band_indices(sr: int, lo: float, hi: float) -> np.ndarray:
    f = np.fft.rfftfreq(N_FFT, 1.0 / sr)
    return (f >= lo) & (f <= hi)


def residual_db(bed: np.ndarray, voc: np.ndarray, sr: int, lo: float, hi: float) -> dict:
    """Project the stem onto the bed per bin; the projection is the residual voice."""
    b = bed.mean(axis=1).astype(np.float64)
    v = voc.mean(axis=1).astype(np.float64)
    n = min(len(b), len(v))
    b, v = b[:n], v[:n]
    nf = (n - N_FFT) // HOP + 1
    sel = band_indices(sr, lo, hi)
    num = np.zeros(int(sel.sum()), dtype=np.complex128)
    den = np.zeros(int(sel.sum()), dtype=np.float64)
    bv_pow = 0.0
    for s in range(0, nf, BLOCK):
        e = min(s + BLOCK, nf)
        idx = np.arange(N_FFT)[None, :] + HOP * np.arange(s, e)[:, None]
        B = np.fft.rfft(b[idx] * WIN, axis=1)[:, sel]
        V = np.fft.rfft(v[idx] * WIN, axis=1)[:, sel]
        num += (B * np.conj(V)).sum(axis=0)
        den += (np.abs(V) ** 2).sum(axis=0)
        bv_pow += float((np.abs(B) ** 2).sum())
    H = num / np.maximum(den, 1e-20)
    # residual voice power the bed still carries = |H|^2 * sum|V|^2
    resid = float((np.abs(H) ** 2 * den).sum())
    voice = float(den.sum())
    bedband = bv_pow
    return {
        "band_hz": [lo, hi],
        "voice_stem_power_db": round(10 * np.log10(max(voice, 1e-20)), 2),
        "residual_voice_in_bed_db": round(10 * np.log10(max(resid, 1e-20)), 2),
        "vocal_reduction_db": round(10 * np.log10(max(voice, 1e-20)) - 10 * np.log10(max(resid, 1e-20)), 2),
        "bed_power_in_band_db": round(10 * np.log10(max(bedband, 1e-20)), 2),
        "residual_relative_to_bed_band_db": round(
            10 * np.log10(max(resid, 1e-20)) - 10 * np.log10(max(bedband, 1e-20)), 2),
    }


def main() -> None:
    mix, sr = sf.read(str(ORIG), dtype="float32", always_2d=True)
    bed, _ = sf.read(str(BED), dtype="float32", always_2d=True)
    voc, _ = sf.read(str(VOC), dtype="float32", always_2d=True)

    out = {
        "method": "per-bin Wiener projection of the vocal stem onto the bed (repo bleed method)",
        "full_vocal_band": residual_db(bed, voc, sr, 300, 5000),
        "whisper_band": residual_db(bed, voc, sr, 1000, 4000),
        "low_mid_band": residual_db(bed, voc, sr, 300, 1000),
    }

    # the chosen cut window on its own, so the window claim carries its own number
    lo, hi = int(150 * sr), int(180 * sr)
    out["cut_window_150_180"] = residual_db(bed[lo:hi], voc[lo:hi], sr, 300, 5000)
    out["cut_window_whisper_band"] = residual_db(bed[lo:hi], voc[lo:hi], sr, 1000, 4000)

    # null: the same estimator against a shifted stem, so the number has a floor
    rng = np.random.default_rng(7)
    shift = sr * 37
    voc_shift = np.roll(voc, shift, axis=0)
    out["null_shifted_stem"] = residual_db(bed, voc_shift, sr, 300, 5000)

    (WORK / "vocal-reduction.json").write_text(json.dumps(out, indent=1) + "\n")
    print(json.dumps(out, indent=1))


if __name__ == "__main__":
    main()
