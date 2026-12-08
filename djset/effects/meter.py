"""A streaming BS.1770-4 loudness meter: the same answer as pyloudnorm, in O(hops) memory.

Why this exists
---------------
`djset/render/measure.py` measures LUFS with ``pyloudnorm``, deliberately: it is the reference
implementation, and a hand-rolled K-weighting that is 0.1 LU wrong looks exactly like a correct
one. That stays true — and it is why this meter is *tested against* pyloudnorm rather than
trusted.

But ``pyloudnorm`` wants the whole signal. Its K-weighting allocates a float64 copy per channel
and its gating loop is pure Python, so measuring a 10-minute stereo render costs ~400 MB on top
of the audio and several seconds. An effect chain that streams in blocks and then measures the
whole buffer at the end has not saved any memory at all.

So: K-weighting is applied block by block with carried filter state (the coefficients are the
same RBJ designs, built by the same :class:`djset.mix.dsp.Biquad` the rest of the tree uses),
per-hop energy is accumulated, and gating runs over a few thousand numbers instead of millions of
samples. The test suite asserts the agreement on real material (≤0.1 LU), and the report prints
both meters so a disagreement is visible rather than silent.
"""

from __future__ import annotations

import math

import numpy as np
from scipy.signal import sosfilt

from djset.mix.dsp import Biquad

__all__ = ["LoudnessMeter", "BLOCK_S", "OVERLAP"]

#: BS.1770-4 gating block, and the 75 % overlap that gives a 100 ms hop.
BLOCK_S = 0.4
OVERLAP = 0.75

#: Channel weights for 1–5 channels. Stereo is [1, 1]; LFE would be 0 in a 5.1 layout.
_WEIGHTS = (1.0, 1.0, 1.0, 1.41, 1.41)

#: Absolute gate. Below this a block is silence, not quiet music.
_ABSOLUTE_GATE = -70.0

#: Relative gate, in LU below the ungated mean.
_RELATIVE_GATE = -10.0

_OFFSET = -0.691  # the BS.1770 constant


class LoudnessMeter:
    """Push blocks, then ask for integrated loudness. Stateful and chunk-invariant."""

    def __init__(self, sr: int, channels: int) -> None:
        self.sr = int(sr)
        self.channels = int(channels)
        if self.channels > len(_WEIGHTS):
            raise ValueError(f"loudness meter supports up to {len(_WEIGHTS)} channels")
        shelf = Biquad.high_shelf(self.sr, 1500.0, 4.0, 1.0 / math.sqrt(2.0))
        high = Biquad.highpass(self.sr, 38.0, 0.5)
        self._sos = np.asarray(
            [
                [shelf.b0, shelf.b1, shelf.b2, 1.0, shelf.a1, shelf.a2],
                [high.b0, high.b1, high.b2, 1.0, high.a1, high.a2],
            ],
            dtype=np.float64,
        )
        self._zi = np.zeros((2, 2, self.channels), dtype=np.float64)

        self._hop = max(1, int(round(self.sr * BLOCK_S * (1.0 - OVERLAP))))
        self._block_hops = max(1, int(round(BLOCK_S / (BLOCK_S * (1.0 - OVERLAP)))))
        self._hop_sum = np.zeros(self.channels, dtype=np.float64)
        self._hop_pos = 0
        self._energy: list[np.ndarray] = []
        self._total = 0

    def push(self, block: np.ndarray) -> None:
        """K-weight ``block`` and fold it into the hop accumulators."""
        x = block if block.ndim == 2 else block[:, None]
        if x.size == 0:
            return
        if x.shape[1] != self.channels:
            raise ValueError(f"expected {self.channels} channels, got {x.shape[1]}")
        z, self._zi = sosfilt(self._sos, x, axis=0, zi=self._zi)
        n = z.shape[0]
        self._total += n
        pos = 0
        while pos < n:
            take = min(self._hop - self._hop_pos, n - pos)
            seg = z[pos : pos + take]
            self._hop_sum += np.sum(np.square(seg, dtype=np.float64), axis=0)
            self._hop_pos += take
            pos += take
            if self._hop_pos == self._hop:
                self._energy.append(self._hop_sum / self._hop)
                self._hop_sum = np.zeros(self.channels, dtype=np.float64)
                self._hop_pos = 0

    def _blocks(self) -> np.ndarray:
        """Per-block mean square per channel, shape (n_blocks, channels)."""
        hops = np.asarray(self._energy) if self._energy else np.zeros((0, self.channels))
        k = self._block_hops
        if hops.shape[0] < k:
            return np.zeros((0, self.channels))
        # Sliding sum of k consecutive hop energies, divided by k: the block mean square.
        csum = np.cumsum(np.vstack([np.zeros((1, self.channels)), hops]), axis=0)
        return (csum[k:] - csum[:-k]) / k

    def integrated_loudness(self) -> float | None:
        """BS.1770-4 integrated loudness, gated. ``None`` when the signal is too short."""
        blocks = self._blocks()
        if blocks.shape[0] == 0:
            return None
        weights = np.asarray(_WEIGHTS[: self.channels])
        power = blocks @ weights
        with np.errstate(divide="ignore"):
            loudness = _OFFSET + 10.0 * np.log10(np.maximum(power, 1e-30))
        keep = loudness > _ABSOLUTE_GATE
        if not np.any(keep):
            return None
        gated_power = float(np.mean(power[keep]))
        threshold = _OFFSET + 10.0 * math.log10(max(gated_power, 1e-30)) + _RELATIVE_GATE
        keep &= loudness > threshold
        if not np.any(keep):
            return None
        value = _OFFSET + 10.0 * math.log10(max(float(np.mean(power[keep])), 1e-30))
        return value if math.isfinite(value) else None

    @property
    def samples_seen(self) -> int:
        return self._total
