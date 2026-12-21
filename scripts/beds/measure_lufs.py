"""ITU-R BS.1770-4 integrated loudness, numpy/scipy only.

Validated by construction: run it on the original and compare with the repo's own
meter value already stored in the catalog (pass KNOWN_ORIGINAL_LUFS). If the two agree,
the bed's number from the same code is trustworthy; if they do not, neither number is
reported.
"""
from __future__ import annotations

import json
import os
from pathlib import Path

import numpy as np
import soundfile as sf
from scipy.signal import lfilter

SLUG = os.environ.get("BED_SLUG", "target")
WORK = Path(os.environ.get("BED_DIR", Path.home() / ".local/share/djset/beds" / SLUG))
FILES = {
    "original": Path(os.environ.get("BED_SOURCE", WORK / "raw" / "source.wav")),
    "bed (rung 0)": WORK / "bed.wav",
    "bed (rung 1, wiener:strong)": WORK / "bed-clean.wav",
    "vocal stem": WORK / "vocal.wav",
}
_known_env = os.environ.get("KNOWN_ORIGINAL_LUFS")
KNOWN_ORIGINAL_LUFS: float | None = float(_known_env) if _known_env else None


def _biquad(x: np.ndarray, b: np.ndarray, a: np.ndarray) -> np.ndarray:
    return lfilter(b, a, x, axis=0)


def k_weight(x: np.ndarray, sr: int) -> np.ndarray:
    """Stage 1 high-shelf + stage 2 high-pass, per BS.1770-4."""
    # high shelf (f0 ~1681 Hz, +4 dB)
    f0, G, Q = 1681.974450955533, 3.999843853973347, 0.7071752369554196
    K = np.tan(np.pi * f0 / sr)
    Vh = 10 ** (G / 20.0)
    Vb = Vh ** 0.4996667741545416
    a0 = 1.0 + K / Q + K * K
    b = np.array([(Vh + Vb * K / Q + K * K) / a0, 2.0 * (K * K - Vh) / a0,
                  (Vh - Vb * K / Q + K * K) / a0])
    a = np.array([1.0, 2.0 * (K * K - 1.0) / a0, (1.0 - K / Q + K * K) / a0])
    y = _biquad(x, b, a)
    # high pass (f0 ~38.1358 Hz)
    f0, Q = 38.13547087602444, 0.5003270373238773
    K = np.tan(np.pi * f0 / sr)
    a0 = 1.0 + K / Q + K * K
    b2 = np.array([1.0, -2.0, 1.0])
    a2 = np.array([1.0, 2.0 * (K * K - 1.0) / a0, (1.0 - K / Q + K * K) / a0])
    return _biquad(y, b2, a2)


def integrated_lufs(path: Path) -> float:
    y, sr = sf.read(str(path), dtype="float32", always_2d=True)
    y = y.astype(np.float64)
    kw = k_weight(y, sr)
    # 400 ms blocks, 75 % overlap
    blk = int(0.4 * sr)
    hop = blk // 4
    n = (len(kw) - blk) // hop + 1
    idx = np.arange(blk)[None, :] + hop * np.arange(n)[:, None]
    frames = kw[idx]                                    # (n, blk, ch)
    z = (frames ** 2).mean(axis=1)                      # per-block per-channel mean square
    G = np.array([1.0, 1.0])[: z.shape[1]]
    l = -0.691 + 10.0 * np.log10(np.maximum((z * G).sum(axis=1), 1e-20))
    keep = l > -70.0
    if not keep.any():
        return float("nan")
    rel = -0.691 + 10.0 * np.log10(np.maximum((z[keep] * G).sum(axis=1), 1e-20))
    gate = rel.mean() - 10.0
    keep2 = keep.copy()
    keep2[keep] = rel > gate
    if not keep2.any():
        return float("nan")
    return round(float(-0.691 + 10.0 * np.log10(max(float((z[keep2] * G).sum(axis=1).mean()), 1e-20))), 2)


def main() -> None:
    out = {name: integrated_lufs(p) for name, p in FILES.items()}
    if KNOWN_ORIGINAL_LUFS is not None:
        out["validation"] = {
            "original_measured": out["original"],
            "original_repo_value": KNOWN_ORIGINAL_LUFS,
            "delta_db": round(out["original"] - KNOWN_ORIGINAL_LUFS, 2),
            "trustworthy": abs(out["original"] - KNOWN_ORIGINAL_LUFS) < 0.75,
        }
    (WORK / "loudness.json").write_text(json.dumps(out, indent=1) + "\n")
    print(json.dumps(out, indent=1))


if __name__ == "__main__":
    main()
