"""Spectral primitives for stem surgery: one STFT, one band layout, no hidden padding.

Everything in :mod:`djset.surgery` measures and cuts in the same time-frequency
representation, so the transform lives here once. It is written on numpy rather than
delegated to ``librosa.stft`` for one reason: a render has to be byte-identical, and
that means the padding, the window, the frame count and the normalisation are all
visible in this file instead of being defaults of a library that may change them.

The transform
-------------
Analysis window: periodic Hann, ``n_fft`` samples, hop ``n_fft // 4``. The signal is
zero-padded by ``n_fft`` at each end before framing and the padding is trimmed on
reconstruction, so *every* real sample is covered by four complete windows and the
window-sum normalisation never divides by a near-zero at an edge. Weighted
overlap-add (analysis and synthesis both Hann, divided by the summed squared window)
reconstructs to float32 rounding — measured at −121 dBFS error on music and on a
sweep, see ``tests/unit/test_surgery_spectral.py``.

Channels are the last axis throughout: ``(samples, channels)`` in, ``(bins, frames,
channels)`` transformed. Stereo is two independent channels in one array, not a
mid/side transform — mid/side is an explicit option in :mod:`djset.surgery.gate`,
never an implicit one.

Bands
-----
:func:`erb_bands` lays out overlapping-free bands on the ERB scale (Glasberg & Moore
1990), which is what the ear does and therefore what a band gate should decide on.
The industry chains we borrowed from pick 16 bands (Intrect's de-leak gate) and 64
(de-leak's direct-sound model); 24 is the default here — fine enough to separate a
hi-hat from a vowel, coarse enough that each band has thousands of bins behind it.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np

__all__ = [
    "StftConfig",
    "erb_bands",
    "band_matrix",
    "stft",
    "istft",
    "frame_count",
]


@dataclass(frozen=True)
class StftConfig:
    """The one transform. Change these and every number in the repo moves."""

    n_fft: int = 4096
    hop: int = 0
    """0 means ``n_fft // 4`` — resolved in ``__post_init__`` so the field is never None."""
    sample_rate: int = 44100

    def __post_init__(self) -> None:
        hop = self.n_fft // 4 if not self.hop else int(self.hop)
        object.__setattr__(self, "hop", hop)
        if hop <= 0 or hop > self.n_fft:
            raise ValueError(f"hop must be in 1..n_fft, got {hop}")

    @property
    def n_bins(self) -> int:
        return self.n_fft // 2 + 1

    @property
    def bin_hz(self) -> float:
        return self.sample_rate / self.n_fft

    @property
    def frame_ms(self) -> float:
        return 1000.0 * self.hop / self.sample_rate


def _hann(n: int) -> np.ndarray:
    """Periodic Hann. Periodic, not symmetric — the COLA identity needs the periodic one."""
    return (0.5 - 0.5 * np.cos(2.0 * np.pi * np.arange(n, dtype=np.float64) / n)).astype(
        np.float32
    )


def frame_count(n_samples: int, cfg: StftConfig) -> int:
    """Frames produced for ``n_samples`` after the ``n_fft`` pad at each end."""
    padded = int(n_samples) + 2 * cfg.n_fft
    if padded < cfg.n_fft:
        return 1
    return 1 + (padded - cfg.n_fft) // cfg.hop


def stft(x: np.ndarray, cfg: StftConfig) -> np.ndarray:
    """``(samples, channels)`` float32 → ``(bins, frames, channels)`` complex64."""
    x = np.ascontiguousarray(x, dtype=np.float32)
    if x.ndim == 1:
        x = x[:, None]
    if x.ndim != 2:
        raise ValueError(f"expected (samples, channels), got shape {x.shape}")
    n, ch = x.shape
    window = _hann(cfg.n_fft)
    padded = np.zeros((n + 2 * cfg.n_fft, ch), dtype=np.float32)
    padded[cfg.n_fft : cfg.n_fft + n] = x
    frames = frame_count(n, cfg)
    idx = np.arange(cfg.n_fft)[None, :] + cfg.hop * np.arange(frames)[:, None]
    # (frames, n_fft, ch) — gather then window then rFFT along the frame axis.
    buf = padded[idx] * window[None, :, None]
    spec = np.fft.rfft(buf, n=cfg.n_fft, axis=1)
    return np.ascontiguousarray(spec.transpose(1, 0, 2).astype(np.complex64))


def istft(spec: np.ndarray, cfg: StftConfig, length: int) -> np.ndarray:
    """``(bins, frames, channels)`` → ``(length, channels)`` float32. Inverse of :func:`stft`."""
    spec = np.asarray(spec)
    if spec.ndim != 3:
        raise ValueError(f"expected (bins, frames, channels), got shape {spec.shape}")
    _, frames, ch = spec.shape
    window = _hann(cfg.n_fft)
    time_frames = np.fft.irfft(spec.transpose(1, 0, 2), n=cfg.n_fft, axis=1).astype(
        np.float32
    )
    time_frames *= window[None, :, None]
    out = np.zeros((cfg.hop * (frames - 1) + cfg.n_fft, ch), dtype=np.float64)
    wsum = np.zeros((frames - 1) * cfg.hop + cfg.n_fft, dtype=np.float64)
    wsq = (window.astype(np.float64) ** 2)
    for t in range(frames):
        s = t * cfg.hop
        out[s : s + cfg.n_fft] += time_frames[t]
        wsum[s : s + cfg.n_fft] += wsq
    safe = np.where(wsum > 1e-8, wsum, 1.0)
    out /= safe[:, None]
    start = cfg.n_fft
    return np.ascontiguousarray(out[start : start + length].astype(np.float32))


def erb_bands(
    cfg: StftConfig, n_bands: int = 24, f_lo: float = 40.0, f_hi: float | None = None
) -> np.ndarray:
    """``(n_bands, 2)`` array of ``[lo_hz, hi_hz]`` band edges on the ERB scale."""
    f_hi = cfg.sample_rate / 2.0 if f_hi is None else float(f_hi)
    if not 0 < f_lo < f_hi <= cfg.sample_rate / 2.0:
        raise ValueError(f"bad band range {f_lo}..{f_hi} at {cfg.sample_rate} Hz")
    e_lo = 21.4 * math.log10(1.0 + 0.00437 * f_lo)
    e_hi = 21.4 * math.log10(1.0 + 0.00437 * f_hi)
    edges = np.linspace(e_lo, e_hi, n_bands + 1)
    hz = (10.0 ** (edges / 21.4) - 1.0) / 0.00437
    return np.stack([hz[:-1], hz[1:]], axis=1).astype(np.float64)


def band_matrix(
    cfg: StftConfig,
    bands: np.ndarray,
    *,
    per_row: bool = False,
    normalise: bool = True,
) -> np.ndarray:
    """``(n_bins, n_bands)`` membership matrix.

    ``per_row=False`` (default) maps bins → bands; ``per_row=True`` maps bands → bins.

    ``normalise=True`` (default) makes each mapping an average — a band's column sums to
    one, so ``power @ matrix`` is the band's *mean* bin power. ``normalise=False`` leaves
    a plain 0/1 indicator, so the same product is the band's *total* power. Use the
    indicator whenever a number has to add up across bands (shares, dB relative to a
    total); use the average when you want a scale-free per-band statistic.
    """
    n_bins = cfg.n_bins
    freqs = np.arange(n_bins, dtype=np.float64) * cfg.bin_hz
    m = np.zeros((n_bins, bands.shape[0]), dtype=np.float32)
    for b, (lo, hi) in enumerate(bands):
        sel = (freqs >= lo) & (freqs < hi)
        if not sel.any():
            # A band narrower than one bin still needs a representative bin, or the
            # lowest bands silently vanish from the report.
            centre = int(round(0.5 * (lo + hi) / cfg.bin_hz))
            sel[max(0, min(n_bins - 1, centre))] = True
        m[sel, b] = 1.0
    if not normalise:
        return m
    axis = 1 if per_row else 0
    total = m.sum(axis=axis, keepdims=True)
    return m / np.where(total > 0, total, 1.0)
