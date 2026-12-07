"""DSP for the renderer: curves, biquad EQ, and a limiter that actually limits.

Two rules drive the design.

**No zipper noise.** A filter whose coefficients jump once per block will click when the
jump is large. So: gains are *interpolated per sample* from control points, coefficients
are recomputed on a short block (64 samples = 1.45 ms at 44.1 kHz) with the filter state
carried across the update, and a constant-gain span is detected and run through a single
unbroken `lfilter` call. The fast path is therefore also the cleanest one.

**Curves are data, not code.** A transition stores its curves as control points, so a
curve can be edited, re-rendered, and compared without touching the renderer.
"""

from __future__ import annotations

import math

import numpy as np
from scipy.ndimage import minimum_filter1d
from scipy.signal import lfilter

__all__ = [
    "Curve",
    "equal_power",
    "linear_fade",
    "Biquad",
    "apply_eq",
    "LimitResult",
    "limit",
    "db_to_gain",
]

_EPS = 1e-9


# --------------------------------------------------------------------------- curves
class Curve:
    """Piecewise-linear curve over normalised transition time [0, 1].

    Values outside the control points clamp to the nearest end, so a curve is defined
    everywhere and can never produce a NaN in the middle of a render.
    """

    __slots__ = ("points",)

    def __init__(self, points: list[tuple[float, float]]):
        if not points:
            raise ValueError("curve needs at least one control point")
        cleaned = sorted((float(x), float(y)) for x, y in points)
        for x, _ in cleaned:
            if not -_EPS <= x <= 1.0 + _EPS:
                raise ValueError(f"curve x must be within [0, 1], got {x}")
        self.points = cleaned

    @classmethod
    def constant(cls, y: float) -> "Curve":
        return cls([(0.0, y), (1.0, y)])

    def at(self, x: float | np.ndarray):
        xs = np.asarray(x, dtype=np.float64)
        px = np.array([p[0] for p in self.points])
        py = np.array([p[1] for p in self.points])
        if px.size == 1:
            out = np.full(xs.shape, py[0])
        else:
            out = np.interp(xs, px, py)
        return float(out) if np.isscalar(x) or out.ndim == 0 else out

    def to_json(self) -> list[list[float]]:
        return [[x, y] for x, y in self.points]

    @classmethod
    def from_json(cls, data) -> "Curve":
        return cls([(float(a), float(b)) for a, b in data])

    def __repr__(self) -> str:  # pragma: no cover - debugging aid
        return f"Curve({self.points})"


def equal_power(x: np.ndarray, side: str) -> np.ndarray:
    """Constant-power fade: cos/sin so the summed power stays 1.0 through the crossfade."""
    angle = (math.pi / 2.0) * np.clip(x, 0.0, 1.0)
    return np.sin(angle) if side == "in" else np.cos(angle)


def linear_fade(x: np.ndarray, side: str) -> np.ndarray:
    x = np.clip(x, 0.0, 1.0)
    return x if side == "in" else 1.0 - x


def curve_for(kind: str, side: str, strength: int = 100) -> Curve:
    """Named fade shapes. `strength` scales how much of the region the fade occupies."""
    k = (kind or "crossfade").lower()
    s = max(0.0, min(1.0, strength / 100.0))
    if k == "none":
        return Curve.constant(1.0)
    if k == "cut":
        return Curve([(0.0, 1.0), (0.9999, 1.0), (1.0, 0.0)] if side == "out" else [(0.0, 0.0), (0.0001, 1.0), (1.0, 1.0)])
    if k == "crossfade":
        # Strength shapes the *curve*, never the endpoints: the incoming must finish at full
        # level and the outgoing at zero or the mix would break. Full strength is the plain
        # equal-power curve; lower strengths blend toward an S-curve, which holds the outgoing
        # track up longer and hands over faster in the middle. Before this, strength was
        # stored on every transition and changed nothing for the default kind.
        n = 33
        xs = np.linspace(0.0, 1.0, n)
        # A power warp: at full strength the handover is centred (plain equal power); at 25%
        # the outgoing track holds its level longer and the swap happens later and faster,
        # which is what "a lighter touch" means when you hear it.
        gamma = 1.0 + 1.5 * (1.0 - s)
        shaped = xs**gamma
        ys = equal_power(shaped, side)
        return Curve(list(zip(xs.tolist(), ys.tolist())))
    if k in ("fade_in", "fade_out"):
        # A fade moves one side only: the incoming rises from silence, the outgoing stays up
        # until its own fade. The "other" side is a straight line, which is what makes a
        # fade-in and a crossfade different objects.
        if k == "fade_in":
            pts = [(0.0, 0.0), (s, 1.0), (1.0, 1.0)] if side == "in" else [(0.0, 1.0), (1.0, 1.0)]
        else:
            pts = [(0.0, 1.0), (1.0 - s, 1.0), (1.0, 0.0)] if side == "out" else [(0.0, 1.0), (1.0, 1.0)]
        return Curve(pts)
    if k == "swap":
        # Exchange at the midpoint, with a short ramp either side so it is a cut, not a click.
        r = max(0.01, 0.08 * (1.0 - s) + 0.01)
        if side == "out":
            return Curve([(0.0, 1.0), (0.5 - r, 1.0), (0.5 + r, 0.0), (1.0, 0.0)])
        return Curve([(0.0, 0.0), (0.5 - r, 0.0), (0.5 + r, 1.0), (1.0, 1.0)])
    if k == "manual":
        return Curve.constant(1.0)  # replaced by the stored points
    raise ValueError(f"unknown curve {kind!r}")


# --------------------------------------------------------------------------- biquad
class Biquad:
    """RBJ cookbook biquad coefficients, normalised so a0 == 1."""

    __slots__ = ("b0", "b1", "b2", "a1", "a2")

    def __init__(self, b0, b1, b2, a1, a2):
        self.b0, self.b1, self.b2, self.a1, self.a2 = b0, b1, b2, a1, a2

    def as_tuple(self):
        return (np.array([self.b0, self.b1, self.b2]), np.array([1.0, self.a1, self.a2]))

    @staticmethod
    def _norm(b0, b1, b2, a0, a1, a2) -> "Biquad":
        return Biquad(b0 / a0, b1 / a0, b2 / a0, a1 / a0, a2 / a0)

    @classmethod
    def peaking(cls, sr: int, freq: float, gain_db: float, q: float = 1.0) -> "Biquad":
        a = 10 ** (gain_db / 40.0)
        w0 = 2 * math.pi * freq / sr
        alpha = math.sin(w0) / (2 * q)
        cw = math.cos(w0)
        return cls._norm(
            1 + alpha * a, -2 * cw, 1 - alpha * a,
            1 + alpha / a, -2 * cw, 1 - alpha / a,
        )

    @classmethod
    def low_shelf(cls, sr: int, freq: float, gain_db: float, q: float = 0.707) -> "Biquad":
        a = 10 ** (gain_db / 40.0)
        w0 = 2 * math.pi * freq / sr
        alpha = math.sin(w0) / (2 * q)
        cw = math.cos(w0)
        sq = 2 * math.sqrt(a) * alpha
        return cls._norm(
            a * ((a + 1) - (a - 1) * cw + sq),
            2 * a * ((a - 1) - (a + 1) * cw),
            a * ((a + 1) - (a - 1) * cw - sq),
            (a + 1) + (a - 1) * cw + sq,
            -2 * ((a - 1) + (a + 1) * cw),
            (a + 1) + (a - 1) * cw - sq,
        )

    @classmethod
    def high_shelf(cls, sr: int, freq: float, gain_db: float, q: float = 0.707) -> "Biquad":
        a = 10 ** (gain_db / 40.0)
        w0 = 2 * math.pi * freq / sr
        alpha = math.sin(w0) / (2 * q)
        cw = math.cos(w0)
        sq = 2 * math.sqrt(a) * alpha
        return cls._norm(
            a * ((a + 1) + (a - 1) * cw + sq),
            -2 * a * ((a - 1) + (a + 1) * cw),
            a * ((a + 1) + (a - 1) * cw - sq),
            (a + 1) - (a - 1) * cw + sq,
            2 * ((a - 1) - (a + 1) * cw),
            (a + 1) - (a - 1) * cw - sq,
        )

    @classmethod
    def lowpass(cls, sr: int, freq: float, q: float = 0.707) -> "Biquad":
        w0 = 2 * math.pi * freq / sr
        alpha = math.sin(w0) / (2 * q)
        cw = math.cos(w0)
        return cls._norm(
            (1 - cw) / 2, 1 - cw, (1 - cw) / 2,
            1 + alpha, -2 * cw, 1 - alpha,
        )

    @classmethod
    def highpass(cls, sr: int, freq: float, q: float = 0.707) -> "Biquad":
        w0 = 2 * math.pi * freq / sr
        alpha = math.sin(w0) / (2 * q)
        cw = math.cos(w0)
        return cls._norm(
            (1 + cw) / 2, -(1 + cw), (1 + cw) / 2,
            1 + alpha, -2 * cw, 1 - alpha,
        )


def _kill_to_db(v: float, floor_db: float = -60.0) -> float:
    """Map a 0..1 channel level to dB. 1.0 -> 0 dB, 0.0 -> `floor_db`."""
    return max(20.0 * math.log10(max(v, 1e-6)), floor_db)


def apply_eq(
    x: np.ndarray,
    sr: int,
    band_gains: np.ndarray,
    band: str,
    block: int = 64,
    grid_offset: int = 0,
    low_hz: float = 200.0,
    mid_hz: float = 1200.0,
    high_hz: float = 6000.0,
    filter_hz: float | None = None,
) -> np.ndarray:
    """Apply one EQ band to `x` (n, ch) with time-varying gain.

    `band_gains` is one 0..1 level per *output sample* (or a scalar). When the level never
    moves, this is a single `lfilter` over the whole array. When it moves, coefficients are
    recomputed every `block` samples and the filter state is carried across the update —
    which is what stops the zipper noise that per-block coefficient jumps cause.

    `grid_offset` is where `x` starts on the timeline, in samples. Block boundaries are then
    anchored to the timeline instead of to the buffer, so a chunk that begins mid-project
    updates its coefficients at the same instants the full render does. Without it a preview
    window and a final render agree only to within one block, which is a real difference on a
    fast sweep and shows up as a transient mismatch at every curve knee.
    """
    gains = np.asarray(band_gains, dtype=np.float64)
    if gains.ndim == 0:
        gains = np.full(x.shape[0], float(gains))
    # Bass and treble are isolators: fully off means fully gone, as on a DJM. The mid band is
    # a peaking filter with a bounded range, because an RBJ peak at -60 dB takes the octave
    # below it with it (-19 dB at 300 Hz for a 1.2 kHz centre), which is not a mid knob.
    floor = -12.0 if band == "mid" else -60.0
    dbs = np.array([_kill_to_db(v, floor) for v in (float(gains.min()), float(gains.max()))])

    def make(db: float) -> Biquad:
        if band == "bass":
            return Biquad.low_shelf(sr, low_hz, db)
        if band == "mid":
            return Biquad.peaking(sr, mid_hz, db, q=0.9)
        if band == "high":
            return Biquad.high_shelf(sr, high_hz, db)
        if band == "lowpass":
            return Biquad.lowpass(sr, filter_hz or 20000.0)
        if band == "highpass":
            return Biquad.highpass(sr, filter_hz or 20.0)
        raise ValueError(f"unknown EQ band {band!r}")

    # zeros, not empty: the block grid is anchored to the timeline, so the first block can
    # begin before this buffer does. Every sample must still be written by a block, or the
    # head of the chunk is whatever the allocator happened to leave there.
    out = np.zeros_like(x)
    # Fast path: constant gain -> one pass, no coefficient churn at all.
    if dbs[1] - dbs[0] < 1e-6:
        b, a = make(dbs[0]).as_tuple()
        for c in range(x.shape[1]):
            out[:, c] = lfilter(b, a, x[:, c])
        return out

    zi = np.zeros((x.shape[1], 2), dtype=np.float64)
    first = (-int(grid_offset)) % block
    # Begin one block early so the samples ahead of the first grid line are processed by the
    # block that owns them, not skipped. Skipping them is a hole of up to 63 unprocessed
    # samples at every chunk that starts off the grid.
    for start in range(first - block, x.shape[0], block):
        end = min(start + block, x.shape[0])
        lo = max(0, start)
        if end <= lo:
            continue
        db = _kill_to_db(float(np.mean(gains[lo:end])))
        b, a = make(db).as_tuple()
        for c in range(x.shape[1]):
            seg, zi[c] = lfilter(b, a, x[lo:end, c], zi=zi[c])
            out[lo:end, c] = seg
    return out


def apply_lowpass(
    x: np.ndarray,
    sr: int,
    cutoffs: np.ndarray,
    block: int = 64,
    q: float = 0.707,
    grid_offset: int = 0,
) -> np.ndarray:
    """Low-pass with a time-varying cutoff, for filter transitions.

    Same discipline as `apply_eq`: coefficients move on a short block with the filter state
    carried across the update, so a sweep is a sweep and not a staircase of clicks, and the
    block grid is anchored to the timeline by `grid_offset`.
    """
    cut = np.asarray(cutoffs, dtype=np.float64)
    if cut.ndim == 0:
        cut = np.full(x.shape[0], float(cut))
    nyq = 0.45 * sr
    cut = np.clip(cut, 20.0, nyq)
    out = np.zeros_like(x)
    if float(cut.max() - cut.min()) < 1e-3 and cut[0] >= nyq - 1e-3:
        return x.copy()
    zi = np.zeros((x.shape[1], 2), dtype=np.float64)
    first = (-int(grid_offset)) % block
    for start in range(first - block, x.shape[0], block):
        end = min(start + block, x.shape[0])
        lo = max(0, start)
        if end <= lo:
            continue
        b, a = Biquad.lowpass(sr, float(np.mean(cut[lo:end])), q).as_tuple()
        for c in range(x.shape[1]):
            seg, zi[c] = lfilter(b, a, x[lo:end, c], zi=zi[c])
            out[lo:end, c] = seg
    return out


# --------------------------------------------------------------------------- limiter
class LimitResult:
    __slots__ = ("audio", "gain_reduction_db", "true_peak_db")

    def __init__(self, audio: np.ndarray, gain_reduction_db: float, true_peak_db: float):
        self.audio = audio
        self.gain_reduction_db = gain_reduction_db
        self.true_peak_db = true_peak_db


def db_to_gain(db: float) -> float:
    return 10 ** (db / 20.0)


def true_peak_envelope(
    x: np.ndarray, sr: int, factor: int = 4, block_s: float = 1.0
) -> np.ndarray:
    """Per-sample peak as a 4x oversampled converter would reconstruct it.

    The limiter must bound what the converter reconstructs, not what the samples happen to be.
    Limiting on sample peak lets a render read -1.00 dBFS and +0.66 dBTP at once — which is
    precisely what the first real-audio mix did. Meter and limiter now share this one measure,
    so they cannot disagree.

    Blockwise with a small overlap, so the envelope never costs 4x the mix in RAM.
    """
    mono = x if x.ndim == 1 else np.max(np.abs(x), axis=1)
    n = int(mono.shape[0])
    env = np.abs(mono).astype(np.float64, copy=True)
    if n < 32:
        return env

    from scipy.ndimage import maximum_filter1d
    from scipy.signal import resample_poly

    # resample_poly is a polyphase FIR with a real group delay: without aligning for it, the
    # envelope sits ~10 samples to the side of the peaks it is supposed to bound, and the
    # limiter lets inter-sample peaks through while believing it bounded them. Measure the
    # delay once, from the filter itself, rather than trusting a constant.
    probe = np.zeros(64)
    probe[32] = 1.0
    delay_out = int(np.argmax(np.abs(resample_poly(probe, factor, 1))))
    delay = delay_out // factor

    blk = max(1024, int(sr * block_s))
    lead = 16 + delay
    for start in range(0, n, blk):
        stop = min(start + blk, n)
        seg_start = max(0, start - lead)
        seg = mono[seg_start : min(n, stop + lead)]
        if seg.size < 32:
            continue
        up = np.abs(resample_poly(seg, factor, 1))
        pooled = up[: (up.size // factor) * factor].reshape(-1, factor).max(axis=1)
        # Two samples of slack either side of the measured delay, so a peak that lands a
        # fraction of a sample off is still inside the envelope that bounds it.
        pooled = maximum_filter1d(pooled, size=5, mode="nearest")
        lo = start - seg_start - delay
        dst = start + max(0, -lo)
        lo = max(0, lo)
        span = min(pooled.size - lo, stop - dst)
        if span <= 0:
            continue
        env[dst : dst + span] = np.maximum(env[dst : dst + span], pooled[lo : lo + span])
    return env


def limit(
    x: np.ndarray, sr: int, ceiling_db: float = -1.0, lookahead_ms: float = 5.0, release_ms: float = 80.0
) -> LimitResult:
    """Lookahead peak limiter.

    A plain `np.clip` would distort; a compressor without lookahead overshoots because it
    only reacts after the peak has passed. This uses a delayed signal plus a gain envelope
    that starts ramping down *before* the peak arrives, so the ceiling is respected without
    hard clipping. Release is exponential, which is what makes it inaudible on material
    that only occasionally touches the ceiling.
    """
    ceiling = db_to_gain(ceiling_db)
    # True peak, not sample peak: the ceiling has to mean what the meter says it means.
    peak = true_peak_envelope(x, sr)
    if peak.size == 0:
        return LimitResult(x, 0.0, -120.0)

    look = max(1, int(sr * lookahead_ms / 1000.0))
    hold = max(look, int(sr * release_ms / 1000.0))
    need = np.minimum(1.0, ceiling / np.maximum(peak, 1e-9))

    # Attack: look *forward*, so the gain is already down when the peak arrives.
    attack = minimum_filter1d(np.concatenate([need, np.ones(look)]), size=look, mode="nearest")[: need.size]
    # Release: look *backward*, so the reduction is held for release_ms instead of snapping
    # back the instant the peak passes. Both are exact sliding minima in C, not Python loops.
    release = minimum_filter1d(need, size=hold, mode="nearest", origin=(hold - 1) // 2)
    env = np.minimum(attack, release)

    # Boxcar smoothing removes the stair steps a sliding minimum leaves behind; at ~3 ms the
    # smoothing itself is far too short to be heard as pumping.
    k = max(1, int(sr * 0.003))
    kernel = np.ones(k, dtype=np.float64) / k
    smoothed = np.convolve(env, kernel, mode="same")
    # Normalise by the window actually available at each point. Without this, the zero-padded
    # convolution ducks the first and last k/2 samples by up to 6 dB for no reason at all.
    norm = np.convolve(np.ones_like(env), kernel, mode="same")
    smoothed = np.minimum(smoothed / np.maximum(norm, 1e-9), env)

    # Delay the audio by the lookahead so the gain ramp lines up with the peak.
    delayed = np.empty_like(x)
    delayed[:look] = 0.0
    delayed[look:] = x[:-look]
    out = delayed * smoothed[:, None] if x.ndim > 1 else delayed * smoothed

    gr = 20.0 * math.log10(max(float(smoothed.min()), 1e-9))
    out = out.astype(np.float32, copy=False)

    # The gain envelope is derived from the *input*, but the gain modulation itself reshapes
    # the waveform and can create reconstruction peaks the input never had. On the real
    # 12-minute mix that residual measured -0.28 dBTP against a -1.0 ceiling. One measured
    # trim closes it; the ceiling is the number the meter prints, so it has to be true.
    tp = true_peak_db(out, sr)
    if tp > ceiling_db:
        trim_db = ceiling_db - tp
        out = (out * db_to_gain(trim_db)).astype(np.float32, copy=False)
        gr += trim_db
        tp = true_peak_db(out, sr)

    return LimitResult(out, gr, tp)


def _channel_true_peak(x: np.ndarray, factor: int, block: int, margin: int) -> float:
    """Peak of one channel's ``factor``x oversampled signal, ignoring the filter's edges."""
    from scipy.signal import resample_poly

    n = int(len(x))
    if n == 0:
        return 0.0
    guard = factor * (margin // 2)
    peak = 0.0
    for start in range(0, n, block):
        lo = max(0, start - margin)
        hi = min(n, start + block + margin)
        up = resample_poly(x[lo:hi].astype(np.float64), factor, 1)
        # The guard is only needed where real signal continues past the window. At the
        # file's own edges there is nothing to protect against, and skipping samples there
        # would blind the meter to a peak in the first or last few milliseconds.
        a = (start - lo) * factor + (guard if start > 0 else 0)
        b = (min(start + block, n) - lo) * factor - (guard if start + block < n else 0)
        peak = max(peak, float(np.max(np.abs(up))) if b <= a else float(np.max(np.abs(up[a:b]))))
    return peak


def true_peak_db(x: np.ndarray, sr: int, factor: int = 4, block_s: float = 1.0) -> float:
    """ITU-R BS.1770-4 style true peak: the maximum of the 4x oversampled signal, per channel.

    Sample peak is not true peak. A signal that reads -1.0 dBFS at 44.1 kHz can reconstruct
    above 0 dBFS between samples, and a converter (or a lossy encoder) will clip there even
    though the samples never did. Meters that report `max(abs(x))` and call it true peak are
    reporting a number that cannot see the problem it claims to measure.

    Two things this does that the previous version here did not, both measured:

    * **Per channel, then the maximum.** Collapsing to ``max(|L|,|R|)`` first is a different,
      rectified signal: it read +0.09 to +0.14 dB high on tones with differing content per
      channel, and **-0.84 dB low on stereo noise** — the direction that lets a render exceed
      its ceiling while the meter says it did not.
    * **No block-edge ringing.** The previous version resampled overlapping blocks and took
      the max over the whole resampled segment, counting the filter transient at each block
      edge as a peak: a mono sine read **+0.76 dB high** at the default block size, and
      correctly with one block covering the file. Here each block is resampled with a margin
      of real signal and only the interior is read, so the answer is a property of the signal
      rather than of ``block_s``. Verified against an unblocked per-channel resample: exact
      to 1e-6 at block sizes from 0.05 s to 10 s.

    Oversampling is still done in blocks, so a 90-minute mix never exists in RAM at 4x its
    own size. Cost is one pass per channel: 2.5 s for five minutes of stereo at 44.1 kHz.
    """
    if x.size == 0:
        return -120.0
    audio = x if x.ndim == 2 else x[:, None]
    block = max(1024, int(sr * block_s))
    margin = 256
    peak = 0.0
    for ch in range(audio.shape[1]):
        peak = max(peak, _channel_true_peak(audio[:, ch], factor, block, margin))
    return 20.0 * math.log10(max(peak, 1e-9))



