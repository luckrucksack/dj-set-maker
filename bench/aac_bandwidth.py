"""What does Apple's AAC encoder actually carry above 16 kHz?

[measured] probe for docs/headphones.md. Encodes white noise with Apple's own
AAC encoder (the same AudioToolbox encoder CoreAudio uses for Bluetooth AAC on a
Mac), decodes it back, and compares third-octave band levels against the source.

Run: .venv/bin/python bench/aac_bandwidth.py
"""
from __future__ import annotations

import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import numpy as np
import soundfile as sf

SR = 44100
SECONDS = 20
BITRATES = (128_000, 256_000)  # 128k = low end of BT AAC, 256k = Apple Music AAC


def make_noise(path: Path) -> np.ndarray:
    rng = np.random.default_rng(20261211)
    x = rng.standard_normal((SECONDS * SR, 2)) * 0.05
    sf.write(path, x, SR, subtype="PCM_24")
    return x


def encode(src: Path, dst: Path, bitrate: int) -> None:
    subprocess.run(
        ["afconvert", str(src), str(dst), "-f", "m4af", "-d", "aac", "-b", str(bitrate), "-c", "2"],
        check=True, capture_output=True,
    )


def decode(src: Path, dst: Path) -> None:
    subprocess.run(
        ["afconvert", str(src), str(dst), "-f", "WAVE", "-d", "LEI24", "-c", "2"],
        check=True, capture_output=True,
    )


def band_levels(x: np.ndarray, freqs: np.ndarray) -> np.ndarray:
    """Mean third-octave band level in dB, averaged over channels and time."""
    mono = x.mean(axis=1)
    n = 1 << 16
    hop = n // 2
    win = np.hanning(n)
    spec = np.zeros(n // 2 + 1)
    count = 0
    for start in range(0, len(mono) - n, hop):
        seg = mono[start : start + n] * win
        spec += np.abs(np.fft.rfft(seg)) ** 2
        count += 1
    spec /= max(count, 1)
    f = np.fft.rfftfreq(n, 1 / SR)
    out = []
    for fc in freqs:
        lo, hi = fc / 2 ** (1 / 6), fc * 2 ** (1 / 6)
        m = (f >= lo) & (f < hi)
        out.append(10 * np.log10(spec[m].mean() + 1e-30))
    return np.array(out)


def main() -> int:
    tmp = Path(tempfile.mkdtemp(prefix="aacprobe-", dir=Path(__file__).resolve().parent))
    try:
        src = tmp / "noise.wav"
        x = make_noise(src)
        centers = np.array([125, 250, 500, 1000, 2000, 4000, 8000,
                            10000, 12500, 16000, 18000, 20000])
        ref = band_levels(x, centers)
        print(f"source: {SECONDS}s stereo white noise, {SR} Hz, Apple AAC encoder (afconvert)\n")
        print(f"{'band':>8} | " + " | ".join(f"{b//1000}k" for b in BITRATES))
        print("-" * 40)
        report = {}
        for b in BITRATES:
            enc, dec = tmp / f"e{b}.m4a", tmp / f"d{b}.wav"
            encode(src, enc, b)
            decode(enc, dec)
            y, sr = sf.read(dec, always_2d=True)
            assert sr == SR, sr
            got = band_levels(y, centers)
            delta = got - ref
            report[str(b)] = {int(c): round(float(d), 1) for c, d in zip(centers, delta)}
            print(f"{b//1000:>6}k  | " + " | ".join(f"{d:+6.1f}" for d in delta))
        print("\nDelta in dB per third-octave band (decoded minus source).")
        print(json.dumps(report, indent=1))
        return 0
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
