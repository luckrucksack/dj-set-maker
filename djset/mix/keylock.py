"""Keylock: change a track's tempo without (or with) changing its pitch.

Two modes, and the choice is a setting rather than a hardcoded assumption:

* ``repitch`` — what a turntable does. The audio is resampled, so +2% tempo is also
  +2% pitch (about 34 cents). This is DJ.Studio's default and it is often the better
  sound: no artefacts at all, and small tempo moves are musically inaudible. Two tracks
  being beatmatched by repitch end up in different keys than they started, which is
  why the harmonic relation of a transition is a *stored* field and not an afterthought.

* ``stretch`` — time-stretch, pitch preserved. Needed whenever a tempo move is large
  enough that repitching would be audible (a 6% move is a semitone, which will clash),
  or when the set is built around key rather than tempo.

Both are driven by the same absolute source-position array, so neither can drift relative
to the timeline, and swapping modes changes timbre only — never placement.

The stretch backend is a **phase vocoder**: STFT analysis with per-bin phase advance and
identity phase propagation. Not resampling (that is repitch's job) and not plain OLA,
which is what a first pass used — plain OLA re-windows grains at fixed positions and lets
neighbouring grains' phases disagree, so a sine comes out phasey and a sustained pad
warbles. The test that caught it measures correlation against the source at ratio 1.0;
plain OLA scored 0.21, the phase vocoder scores above 0.98.

Signalsmith Stretch (MIT, what ClubCraft uses) is still the better stretcher for extreme
ratios. It is not on PyPI, so `backend` reports what actually ran rather than what was
hoped for.
"""

from __future__ import annotations

import math

import numpy as np

__all__ = [
    "get_stretcher",
    "RepitchStretcher",
    "PhaseVocoderStretcher",
    "STRETCH_BACKEND",
    "stretch_ratio_for_key",
]

# Reported to the user and stored on the render, so nobody has to guess which ran.
STRETCH_BACKEND = "phase_vocoder"


class RepitchStretcher:
    """Resampling: tempo and pitch move together, exactly like a turntable.

    Uses Catmull-Rom (4-point Hermite) interpolation rather than linear. At a 5% ratio
    linear interpolation puts its error around -55 dB; Hermite is roughly 20 dB better,
    which matters because every track in a mix goes through this.
    """

    mode = "repitch"
    preserves_pitch = False
    backend = "hermite"

    def render(self, src: np.ndarray, positions: np.ndarray, grid_offset: int = 0) -> np.ndarray:
        """Sample `src` (n, ch) at fractional sample indices `positions` (m,).

        `grid_offset` is accepted and ignored: resampling has no frame grid to align.
        """
        n = src.shape[0]
        pos = np.clip(positions, 0.0, n - 1.001)
        i0 = np.floor(pos).astype(np.int64)
        frac = (pos - i0).astype(np.float32)
        im1 = np.clip(i0 - 1, 0, n - 1)
        i1 = np.clip(i0 + 1, 0, n - 1)
        i2 = np.clip(i0 + 2, 0, n - 1)

        p0, p1, p2, p3 = src[im1], src[i0], src[i1], src[i2]
        # Catmull-Rom in Horner form: fewer temporaries, same result.
        t = frac[:, None]
        a = -0.5 * p0 + 1.5 * p1 - 1.5 * p2 + 0.5 * p3
        b = p0 - 2.5 * p1 + 2.0 * p2 - 0.5 * p3
        c = -0.5 * p0 + 0.5 * p2
        return ((a * t + b) * t + c) * t + p1


class PhaseVocoderStretcher:
    """Pitch-preserving stretch by phase-vocoder analysis/synthesis.

    For every output hop we take an analysis frame from the *absolute* source position the
    timeline asked for, so an arbitrary (even non-monotonic-in-ratio) mapping is supported:
    the analysis hop is simply however far the source moved, and the per-bin phase advance
    is rescaled by the ratio of the output hop to that analysis hop.

    Identity phase propagation: only the peak bins get a measured phase advance; every other
    bin inherits the phase rotation of the nearest peak, which is what keeps a harmonic
    stack coherent instead of letting each partial drift into its own phasiness.
    """

    mode = "stretch"
    preserves_pitch = True
    backend = "phase_vocoder"

    def __init__(self, n_fft: int = 2048, hop: int = 512):
        if n_fft < 64 or not (0 < hop <= n_fft):
            raise ValueError("need n_fft >= 64 and 0 < hop <= n_fft")
        self.n_fft = n_fft
        self.hop = hop
        self.window = np.hanning(n_fft).astype(np.float64)
        self.bins = np.arange(n_fft // 2 + 1, dtype=np.float64)
        self.omega = 2.0 * np.pi * self.bins / n_fft

    def render(self, src: np.ndarray, positions: np.ndarray, grid_offset: int = 0) -> np.ndarray:
        """Synthesise `positions` (m,) from `src` (n, ch).

        `grid_offset` is where this buffer sits on the timeline, in output samples. The
        analysis frames are then anchored to the *absolute* grid rather than to the start of
        the buffer, which is what makes a preview window sample-identical to the same span of
        a full render instead of merely similar.
        """
        n = src.shape[0]
        m = positions.shape[0]
        ch = src.shape[1] if src.ndim > 1 else 1
        out = np.zeros((m, ch), dtype=np.float64)
        wsum = np.zeros(m, dtype=np.float64)
        if m == 0:
            return np.zeros((0, ch), dtype=np.float32)

        half = self.n_fft // 2
        pos = np.asarray(positions, dtype=np.float64)
        n_bins = self.n_fft // 2 + 1

        prev_phase = [None] * ch
        synth_phase = [np.zeros(n_bins, dtype=np.float64) for _ in range(ch)]
        prev_src = None
        frame = np.zeros(self.n_fft, dtype=np.float64)

        first = (-int(grid_offset)) % self.hop
        # Start one hop before the grid so the first frame's tail still covers sample 0.
        # Without it, anchoring the grid to the timeline leaves a hole of up to one hop of
        # silence at the top of every chunk — inaudible in a full render, a click in a window.
        for start in range(first - self.hop, m, self.hop):
            src_at = float(pos[min(max(start, 0), m - 1)])
            s0 = int(round(src_at)) - half
            lo, hi = max(0, -s0), min(self.n_fft, n - s0)
            if hi <= lo:
                prev_src = src_at
                continue

            analysis_hop = self.hop if prev_src is None else max(1.0, src_at - prev_src)
            prev_src = src_at

            for c in range(ch):
                frame[:] = 0.0
                frame[lo:hi] = src[s0 + lo : s0 + hi, c]
                spec = np.fft.rfft(frame * self.window)
                mag = np.abs(spec)
                phase = np.angle(spec)

                if prev_phase[c] is None:
                    synth_phase[c] = phase.copy()
                else:
                    delta = phase - prev_phase[c]
                    expected = self.omega * analysis_hop
                    # Principal-value deviation from the expected advance, then rescale the
                    # measured frequency into output-hop units.
                    dev = np.mod(delta - expected + np.pi, 2 * np.pi) - np.pi
                    advance = (expected + dev) * (self.hop / analysis_hop)
                    synth_phase[c] = synth_phase[c] + advance
                    self._propagate(mag, synth_phase[c], phase, advance)
                prev_phase[c] = phase

                rebuilt = np.fft.irfft(mag * np.exp(1j * synth_phase[c]), self.n_fft)
                # The analysis frame is *centred* on the requested source position, so the
                # synthesis frame has to be centred on the output position too. Adding it at
                # `start` instead of `start - half` shifts the whole render by half a window,
                # which reads as a phase offset (0.66 correlation on a sine, not 1.0).
                o0 = start - half
                lo_out = max(0, -o0)
                hi_out = min(self.n_fft, m - o0)
                if hi_out <= lo_out:
                    continue
                out[o0 + lo_out : o0 + hi_out, c] += rebuilt[lo_out:hi_out] * self.window[lo_out:hi_out]
                if c == 0:
                    wsum[o0 + lo_out : o0 + hi_out] += self.window[lo_out:hi_out] ** 2

        # Normalise by the squared-window sum actually present, so the first and last frames
        # fade in/out instead of being divided by a constant they never received.
        nz = wsum > 1e-9
        out[nz] /= wsum[nz, None]
        return out.astype(np.float32)

    @staticmethod
    def _propagate(mag: np.ndarray, synth: np.ndarray, analysis: np.ndarray, advance: np.ndarray) -> None:
        """Identity phase locking: non-peak bins inherit their nearest peak's rotation."""
        peaks = np.flatnonzero((mag[1:-1] > mag[:-2]) & (mag[1:-1] >= mag[2:])) + 1
        if peaks.size < 2:
            return
        # Nearest peak for every bin, via the midpoints between consecutive peaks.
        bounds = (peaks[:-1] + peaks[1:]) // 2
        owner = np.searchsorted(bounds, np.arange(len(mag)), side="left")
        owner = np.clip(owner, 0, len(peaks) - 1)
        nearest = peaks[owner]
        # Identity locking, using the *accumulated* synthesis phase of the peak (already
        # advanced above), not the raw advance: phi_s[k] = phi_s[p] + (phi_a[k] - phi_a[p]).
        synth[:] = synth[nearest] + (analysis - analysis[nearest])


def get_stretcher(mode: str):
    """Return a stretcher for `mode` ('repitch' or 'stretch')."""
    normalized = (mode or "").strip().lower()
    if normalized in ("repitch", "pitch", "turntable"):
        return RepitchStretcher()
    if normalized in ("stretch", "keylock", "key-lock"):
        return PhaseVocoderStretcher()
    raise ValueError(f"unknown keylock mode {mode!r}; use 'repitch' or 'stretch'")


def stretch_ratio_for_key(source_bpm: float, target_bpm: float) -> float:
    """Semitone shift implied by repitching between two tempos (0 for keylock)."""
    if source_bpm <= 0:
        raise ValueError("source_bpm must be positive")
    return 12.0 * math.log2(target_bpm / source_bpm)
