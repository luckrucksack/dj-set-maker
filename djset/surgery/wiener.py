"""Reference-channel adaptive subtraction — the strong rung.

The observation that makes this cheap: **the leftover voice in a bed is a filtered copy of
a stem we already hold.** Pass 1 gave us ``vocals``; the bed still contains a version of
it through a different transfer function. That is not a modelling problem, it is a linear
prediction problem, and it has a closed-form solution.

The structure is classical **adaptive noise cancelling** (Widrow et al., 1975) and the
**Wiener post-filter** from speech enhancement, with a reference *channel* instead of a
model estimate::

    H(f) = <Y·conj(X)> / (<|X|²> + λ)          averaged over time (Welch)
    Y_clean = Y − gate(t) · H(f) · X

``X`` is the unwanted stem, ``Y`` the one we keep. ``H`` is one complex gain per bin, so
the subtraction follows the bleed's actual transfer function — a spectral notch the
separator left, a phase rotation, a level tilt — instead of assuming the bleed is a plain
scaled copy the way a dominance mask does.

Measured by W8 on the same 40-track corpus (``docs/separation-refinement.md`` §3): median
**−19.3 dB** of bleed removal, with the removed signal's envelope correlating 0.84–0.96
with the vocal's. That last number is the no-harm evidence: the subtraction happens where
the voice is actually singing, not uniformly across the record.

Two guards, because a Wiener solve with a bad estimate will happily invent a subtraction:

* **λ regularisation**, scaled to the reference's own mean power, so a bin where the
  unwanted stem is silent gets ``H ≈ 0`` rather than a wild quotient.
* **Magnitude clamp** — the subtraction in a bin may not exceed what is there. Without it,
  over-subtraction adds energy with inverted phase, which is audible as a hollow ring.

The gate
--------
``gate(t)`` is a soft envelope gate on the reference, normalised between the 10th and 90th
percentile of its frame energy. It does two things: it keeps the subtraction off during
passages where the unwanted stem is silent (where any subtraction is pure damage), and it
keeps the operation from being a static EQ across the whole record.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

from .spectral import StftConfig, istft, stft

__all__ = ["WienerConfig", "WienerResult", "subtract"]

_EPS = 1e-12


@dataclass(frozen=True)
class WienerConfig:
    stft: StftConfig = field(default_factory=StftConfig)
    regularise: float = 1e-2
    """λ as a fraction of the reference's mean bin power. Larger = more conservative."""
    strength: float = 1.0
    """Scale on the subtraction, 0..1+. 1.0 is the plain Wiener solution."""
    gate: bool = True
    """Envelope-gate the subtraction to where the reference is active."""
    gate_lo: float = 10.0
    gate_hi: float = 90.0
    """Percentiles of the reference's frame energy that bound the gate."""
    gate_floor: float = 0.0
    """Residual subtraction outside the gate, 0..1. 0 = none where the reference is silent."""
    clamp: bool = True
    """Never subtract more than the bin holds."""

    def __post_init__(self) -> None:
        if self.strength < 0.0:
            raise ValueError(f"strength must be >= 0, got {self.strength}")
        if not 0.0 <= self.gate_floor <= 1.0:
            raise ValueError(f"gate_floor must be 0..1, got {self.gate_floor}")
        if self.gate_hi <= self.gate_lo:
            raise ValueError("gate_hi must exceed gate_lo")


@dataclass(frozen=True)
class WienerResult:
    audio: np.ndarray
    transfer: np.ndarray
    """``(bins, channels)`` complex filter that was applied."""
    gate: np.ndarray
    """``(frames,)`` envelope gate, shared across channels."""


def _envelope_gate(x: np.ndarray, cfg: StftConfig, w: WienerConfig) -> np.ndarray:
    """Soft gate over frames from the reference's own frame energy."""
    if not w.gate:
        return np.ones(x.shape[1], dtype=np.float32)
    energy = np.sqrt((np.abs(x) ** 2).mean(axis=(0, 2)))
    lo = float(np.percentile(energy, w.gate_lo))
    hi = float(np.percentile(energy, w.gate_hi))
    if hi - lo < _EPS:
        return np.ones(x.shape[1], dtype=np.float32)
    t = np.clip((energy - lo) / (hi - lo), 0.0, 1.0)
    soft = t * t * (3.0 - 2.0 * t)
    return (w.gate_floor + (1.0 - w.gate_floor) * soft).astype(np.float32)


def subtract(
    wanted: np.ndarray, unwanted: np.ndarray, config: WienerConfig | None = None
) -> WienerResult:
    """Remove ``unwanted``'s filtered copy from ``wanted``.

    Deterministic: one STFT each way, a mean over frames, a solve per bin. No RNG, no
    iteration, no model.
    """
    w = config or WienerConfig()
    y_in = np.asarray(wanted, dtype=np.float32)
    if y_in.ndim == 1:
        y_in = y_in[:, None]
    x_in = np.asarray(unwanted, dtype=np.float32)
    if x_in.ndim == 1:
        x_in = x_in[:, None]
    if y_in.shape[1] != x_in.shape[1]:
        raise ValueError(f"channel mismatch: {y_in.shape} vs {x_in.shape}")
    n = min(y_in.shape[0], x_in.shape[0])

    Y = stft(y_in[:n], w.stft)
    X = stft(x_in[:n], w.stft)

    # Welch-style averages over time. Mean, not sum, so the regulariser scales with level.
    sxx = (np.abs(X) ** 2).mean(axis=1)  # (bins, ch)
    syx = (Y * np.conj(X)).mean(axis=1)  # (bins, ch)
    lam = w.regularise * (sxx.mean(axis=0, keepdims=True) + _EPS)
    H = syx / (sxx + lam)
    H = np.where(np.isfinite(H), H, 0.0).astype(np.complex64)

    gate = _envelope_gate(X, w.stft, w)
    removal = H[:, None, :] * X * gate[None, :, None] * w.strength

    if w.clamp:
        # A bin cannot give up more than it holds: cap |removal| at |Y| and keep the
        # subtraction's phase. This is the guard against over-subtraction adding energy.
        mag_r = np.abs(removal)
        mag_y = np.abs(Y)
        scale = np.where(mag_r > mag_y, mag_y / np.maximum(mag_r, _EPS), 1.0).astype(np.float32)
        removal = removal * scale

    out = np.concatenate(
        [
            istft(
                (Y[:, :, ch] - removal[:, :, ch])[:, :, None].astype(np.complex64), w.stft, n
            )
            for ch in range(y_in.shape[1])
        ],
        axis=1,
    )
    return WienerResult(
        audio=np.ascontiguousarray(out, dtype=np.float32), transfer=H, gate=gate
    )
