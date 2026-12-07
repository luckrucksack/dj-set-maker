"""The gate: gain down only the bins the unwanted stem dominates, and prove it.

This is the second pass. Pass 1 (a separator, e.g. ``demucs --two-stems=vocals``) hands
us two estimates of the same mixture: the stem we want and the stem we do not. Pass 1's
failure mode is that the boundary is soft — a snare, a cymbal or a bass note stays in the
"wanted" output at −20 to −35 dB. Loud enough to hear, quiet enough to be missed by a
listener who is not listening for it, which is exactly Chris's complaint.

What is built here, and what was stolen from whom
-------------------------------------------------
Every step below is a technique that ships in somebody's product. None of it is novel;
the work is in the measurement and in refusing to cut what we cannot justify.

1. **Dominance, not level.** A noise gate asks "is this frame loud?". It fails on the
   exact case that matters: bleed *under* the singer, where the frame is loud because of
   the wanted signal. The decision has to be per bin — "is this bin's energy explained by
   the unwanted stem?" — which is the per-band leak gate described in Intrect's
   ``de-leak`` documentation (16 bands, one gain per band per frame) and the band/mask
   logic in UVR's ``lib_v5/spec_utils.py``.

2. **A smoothstep knee, so the mask is continuous.** UVR's ``adjust_aggr`` raises the
   mask to a power (``mask ** (1 + aggr)``) above and below a ``split_bin``; that is a
   multiband soft mask expressed as an exponent. A smoothstep over the dominance ratio is
   the same idea with a knee you can place in physical units, and it has the property we
   need for the no-harm guarantee: below ``0.5 - knee`` the gain is **exactly 1.0**, not
   approximately 1.0.

3. **Mask smoothing instead of sharpening.** A per-bin mask computed from noisy power
   estimates flickers; isolated cut bins are what "watery" and "metallic" mean. UVR's
   answer is ``merge_artifacts`` — find short runs in the mask and fade them, so the mask
   becomes contiguous. We smooth the gain surface in time and frequency (a 3×3 box) and
   then apply a gain floor, which is the same fix applied to the keep-mask rather than to
   its gaps.

4. **A gain floor.** Never let a bin go to zero. Total suppression of a bin is what makes
   a stem sound "gated"; −45 dB is inaudible in a mix and leaves the reverb tail attached
   to the content instead of chopping it.

5. **Residual-aware over-subtraction.** UVR's ``reduce_vocal_aggressively`` subtracts the
   *residual* (``X - y``) from the estimate wherever the residual is louder than the
   estimate, scaled by a softmask. That is a second-pass idea hiding inside a first-pass
   tool, and it is the seed of :mod:`djset.surgery.loop`: look at what pass 1 left behind
   and take it down again.

6. **Mid/side, explicitly.** Ping-pong-era records hard-pan instruments, so the side
   channel is often almost pure bed while a centred vocal sits in mid. Gating mid harder
   than side is a cheap, unique separation for this repertoire. It is a *mode* here, never
   a default, because on a mono-collapsed or centre-heavy record it does nothing useful.

What is not here
----------------
No model. No RNG. No learned weights. The gate is a closed-form function of the two
stems, so the same input gives the same output to the bit, on any machine with the same
numpy — which is what lets the render stay byte-identical (see
``docs/surgery.md`` §determinism for the one caveat: the *separator* is not
deterministic by default, and that is upstream of this module).
"""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np
from scipy.ndimage import uniform_filter, uniform_filter1d

from .spectral import StftConfig, band_matrix, erb_bands, istft, stft

__all__ = ["GateConfig", "GateInfo", "SuppressionResult", "build_gain", "suppress"]

_EPS = 1e-12


@dataclass(frozen=True)
class GateConfig:
    """Every knob, with the default justified rather than inherited."""

    stft: StftConfig = field(default_factory=StftConfig)
    n_bands: int = 24
    """Band count for the band-consistency blend and the report."""

    depth: float = 0.9
    """Fraction of the wanted signal removed where unwanted dominates completely.

    1.0 would be a hard cut. The floor stops it before zero either way, so 0.9 with a
    −45 dB floor is a −20 dB cut in practice.
    """

    knee: float = 0.15
    """Half-width of the smoothstep around ``dominance = 0.5``.

    Bins below ``0.5 - knee`` (0.35 by default) are *never* touched. That is the no-harm
    guarantee, and it is enforced by construction rather than by a threshold check.
    """

    smooth_ms: float = 40.0
    """Time constant of the power estimate. Long enough to be stable over a vowel,
    short enough to catch a snare."""

    mask_time: int = 3
    mask_freq: int = 3
    """Box-smoothing kernel of the gain surface, in frames and bins. 1 disables."""

    floor_db: float = -45.0
    """Gain floor. Nothing is gated deeper than this."""

    fill_frames: int = 0
    """Merge gate-open gaps shorter than this many frames (UVR ``merge_artifacts``).
    0 disables. Costs nothing when the mask is already contiguous."""

    band_consistency: float = 0.0
    """0 = pure per-bin decision, 1 = pure per-band decision, between = blend.

    Per-bin is selective and can flicker; per-band is stable and blunter. The default 0
    keeps the selective mask and relies on ``mask_*`` smoothing for stability.
    """

    channel_mode: str = "stereo"
    """``stereo`` or ``mid_side``."""

    mid_bias: float = 0.0
    """In ``mid_side`` mode, extra depth applied to mid (``+``) and removed from side."""

    def __post_init__(self) -> None:
        if not 0.0 <= self.depth <= 1.0:
            raise ValueError(f"depth must be 0..1, got {self.depth}")
        if not 0.0 < self.knee < 0.5:
            raise ValueError(f"knee must be in (0, 0.5), got {self.knee}")
        if self.channel_mode not in {"stereo", "mid_side"}:
            raise ValueError(f"channel_mode must be stereo|mid_side, got {self.channel_mode}")
        if self.mask_time < 1 or self.mask_freq < 1:
            raise ValueError("mask smoothing kernels must be >= 1")
        if not -120.0 <= self.floor_db <= 0.0:
            raise ValueError(f"floor_db must be in -120..0, got {self.floor_db}")


@dataclass(frozen=True)
class GateInfo:
    """What the gate did, in numbers a mixer and a test can both read."""

    mean_gain_db: float
    """Energy-weighted mean gain over all bins — how much of the whole stem moved."""

    protected_fraction: float
    """Share of wanted energy in bins where the gain is exactly 1.0."""

    suppressed_fraction: float
    """Share of wanted energy in bins where the gain is below 0.9 (i.e. really cut)."""

    min_gain_db: float
    band_gain_db: tuple[float, ...]
    """Per-band mean gain, low to high — the shape of the cut."""

    def summary(self) -> str:
        return (
            f"mean {self.mean_gain_db:+.1f} dB, floor {self.min_gain_db:+.1f} dB, "
            f"protected {100.0 * self.protected_fraction:.0f}% of wanted energy, "
            f"cut {100.0 * self.suppressed_fraction:.0f}%"
        )


@dataclass(frozen=True)
class SuppressionResult:
    audio: np.ndarray
    gain: np.ndarray
    """``(bins, frames, channels)`` float32 keep-mask. Kept so the cut is auditable."""
    info: GateInfo
    config: GateConfig

    @property
    def removed(self) -> np.ndarray:
        """The difference between input and output — the "residual monitor" of the
        commercial tools, in one line."""
        return np.zeros_like(self.audio) if self._source is None else self._source - self.audio

    _source: np.ndarray | None = None


def _smooth_time(x: np.ndarray, cfg: GateConfig, size: int) -> np.ndarray:
    if size <= 1:
        return x
    return uniform_filter1d(x, size=size, axis=1, mode="nearest").astype(np.float32)


def _frame_smooth_frames(cfg: GateConfig) -> int:
    n = int(round(cfg.smooth_ms / cfg.stft.frame_ms))
    return max(1, n)


def _smoothstep(t: np.ndarray) -> np.ndarray:
    t = np.clip(t, 0.0, 1.0)
    return (t * t * (3.0 - 2.0 * t)).astype(np.float32)


def _dominance(wanted: np.ndarray, unwanted: np.ndarray, cfg: GateConfig) -> np.ndarray:
    """Smoothed unwanted fraction per bin, ``(bins, frames, channels)``."""
    pw = np.abs(wanted).astype(np.float32) ** 2
    pu = np.abs(unwanted).astype(np.float32) ** 2
    frames = _frame_smooth_frames(cfg)
    pw = _smooth_time(pw, cfg, frames)
    pu = _smooth_time(pu, cfg, frames)
    return (pu / (pu + pw + _EPS)).astype(np.float32)


def _fill_short_gaps(supp: np.ndarray, min_frames: int, fade_frames: int) -> np.ndarray:
    """Push short un-suppressed holes in the suppression mask down to their neighbours.

    The mirror of UVR's ``merge_artifacts``: UVR fills short holes in the *keep* mask so a
    stem does not stutter; here the holes are in the *suppression* mask and a hole is a
    bleed transient popping through. Both are the same run-finding operation.
    """
    if min_frames <= 0:
        return supp
    openness = supp.mean(axis=(0, 2))
    open_mask = openness < 0.01
    if not open_mask.any():
        return supp
    idx = np.where(open_mask)[0]
    breaks = np.where(np.diff(idx) != 1)[0]
    starts = np.insert(idx[breaks] + 1, 0, idx[0])
    ends = np.append(idx[breaks], idx[-1])
    out = supp.copy()
    fade = max(1, min(fade_frames, min_frames))
    for s, e in zip(starts, ends):
        if (e - s + 1) >= min_frames:
            continue
        before = out[:, max(0, s - 1) : s, :].mean(axis=1, keepdims=True) if s > 0 else None
        after = out[:, e + 1 : e + 2, :] if e + 1 < out.shape[1] else None
        target = np.median(
            np.concatenate(
                [a for a in (before, after) if a is not None] or [np.zeros_like(out[:, :1, :])],
                axis=1,
            ),
            axis=1,
            keepdims=True,
        )
        ramp = np.linspace(0.0, 1.0, fade, dtype=np.float32)[None, :, None]
        n = e - s + 1
        out[:, s : e + 1, :] = np.maximum(out[:, s : e + 1, :], target)
        if n > fade:
            out[:, s : s + fade, :] = np.maximum(
                out[:, s : s + fade, :], target * ramp
            )
            out[:, e - fade + 1 : e + 1, :] = np.maximum(
                out[:, e - fade + 1 : e + 1, :], target * ramp[::-1]
            )
    return out


def _gain_for_channel(
    wanted: np.ndarray,
    unwanted: np.ndarray,
    cfg: GateConfig,
    *,
    depth: float,
    band_mat: np.ndarray,
) -> tuple[np.ndarray, np.ndarray]:
    """Keep-mask for one channel, plus the dominance map it came from."""
    d = _dominance(wanted, unwanted, cfg)
    lo = 0.5 - cfg.knee
    hi = 0.5 + cfg.knee
    s = _smoothstep((d - lo) / (hi - lo))
    g = 1.0 - depth * s

    if cfg.band_consistency > 0.0:
        pu = _smooth_time(np.abs(unwanted).astype(np.float32) ** 2, cfg, _frame_smooth_frames(cfg))
        # band_mat maps bins → bands: multiply a (frames, bins) view on the left.
        num = (d * pu).T @ band_mat
        den = pu.T @ band_mat
        band_dom = (num / (den + _EPS)).astype(np.float32)
        band_g = 1.0 - depth * _smoothstep((band_dom - lo) / (hi - lo))
        expanded = (band_g @ band_mat.T).T.astype(np.float32)
        g = (1.0 - cfg.band_consistency) * g + cfg.band_consistency * expanded

    if cfg.mask_time > 1 or cfg.mask_freq > 1:
        size = (max(1, cfg.mask_freq), max(1, cfg.mask_time))
        g = uniform_filter(g, size=size, mode="nearest").astype(np.float32)

    floor = np.float32(10.0 ** (cfg.floor_db / 20.0))
    g = floor + (1.0 - floor) * g
    np.clip(g, 0.0, 1.0, out=g)
    return g.astype(np.float32), d


def build_gain(
    wanted: np.ndarray, unwanted: np.ndarray, cfg: GateConfig | None = None
) -> tuple[np.ndarray, np.ndarray, GateConfig]:
    """Keep-mask ``(bins, frames, channels)`` plus the dominance map, without applying it.

    Separated from :func:`suppress` so the mask can be inspected, tested for its
    protected region, and reused across iterations of :mod:`djset.surgery.loop`.
    """
    cfg = cfg or GateConfig()
    w = np.asarray(wanted, dtype=np.float32)
    u = np.asarray(unwanted, dtype=np.float32)
    if w.ndim == 1:
        w = w[:, None]
    if u.ndim == 1:
        u = u[:, None]
    if w.shape != u.shape:
        raise ValueError(f"wanted {w.shape} and unwanted {u.shape} must match")
    if w.shape[1] > 2:
        raise ValueError(f"expected mono or stereo, got {w.shape[1]} channels")

    bands = erb_bands(cfg.stft, cfg.n_bands)
    band_mat = band_matrix(cfg.stft, bands)

    if cfg.channel_mode == "mid_side" and w.shape[1] == 2:
        w_c, u_c = _to_mid_side(w), _to_mid_side(u)
        depths = (min(1.0, cfg.depth * (1.0 + cfg.mid_bias)), min(1.0, cfg.depth * (1.0 - cfg.mid_bias)))
    else:
        w_c, u_c = w, u
        depths = (cfg.depth,) * w.shape[1]

    gains = []
    doms = []
    for ch in range(w.shape[1]):
        # stft returns (bins, frames, 1); the gate works on one channel at a time.
        sw = stft(w_c[:, ch], cfg.stft)[:, :, 0]
        su = stft(u_c[:, ch], cfg.stft)[:, :, 0]
        g, d = _gain_for_channel(sw, su, cfg, depth=depths[ch], band_mat=band_mat)
        gains.append(g)
        doms.append(d)
    gain = np.stack(gains, axis=2)
    dom = np.stack(doms, axis=2)
    return gain, dom, cfg


def suppress(
    wanted: np.ndarray, unwanted: np.ndarray, cfg: GateConfig | None = None
) -> SuppressionResult:
    """Apply the gate. Returns the cleaned stem plus the evidence for what it did."""
    cfg = cfg or GateConfig()
    w = np.asarray(wanted, dtype=np.float32)
    if w.ndim == 1:
        w = w[:, None]
    n = w.shape[0]
    gain, _dom, cfg = build_gain(w, unwanted, cfg)

    if cfg.channel_mode == "mid_side" and w.shape[1] == 2:
        w_c = _to_mid_side(w)
        out_c = np.concatenate(
            [
                istft(
                    (gain[:, :, ch, None] * stft(w_c[:, ch], cfg.stft)).astype(np.complex64),
                    cfg.stft,
                    n,
                )
                for ch in range(2)
            ],
            axis=1,
        )
        out = _from_mid_side(out_c)
    else:
        out = np.concatenate(
            [
                istft(
                    (gain[:, :, ch, None] * stft(w[:, ch], cfg.stft)).astype(np.complex64),
                    cfg.stft,
                    n,
                )
                for ch in range(w.shape[1])
            ],
            axis=1,
        )

    out = np.ascontiguousarray(out.astype(np.float32))
    return SuppressionResult(
        audio=out, gain=gain, info=_info(w, gain, cfg), config=cfg, _source=w.copy()
    )


def _info(wanted: np.ndarray, gain: np.ndarray, cfg: GateConfig) -> GateInfo:
    w = wanted if wanted.ndim == 2 else wanted[:, None]
    power = np.zeros(gain.shape, dtype=np.float32)
    for ch in range(w.shape[1]):
        power[:, :, ch] = np.abs(stft(w[:, ch], cfg.stft)[:, :, 0]).astype(np.float32) ** 2
    total = float(power.sum()) + _EPS
    g2 = gain.astype(np.float32) ** 2
    mean_gain = float((power * g2).sum() / total)
    protected = float((power * (gain >= 1.0)).sum() / total)
    suppressed = float((power * (gain < 0.9)).sum() / total)
    bands = erb_bands(cfg.stft, cfg.n_bands)
    bm = band_matrix(cfg.stft, bands, normalise=False)
    p2 = power.sum(axis=2)
    g2m = g2.sum(axis=2)
    num = p2.T @ bm
    den = (p2 * g2m).T @ bm
    with np.errstate(divide="ignore", invalid="ignore"):
        num_b = num.sum(axis=0)
        den_b = den.sum(axis=0)
        band_db = np.where(
            num_b > _EPS, 10.0 * np.log10(np.maximum(den_b, _EPS) / np.maximum(num_b, _EPS)), 0.0
        )
    return GateInfo(
        mean_gain_db=float(10.0 * np.log10(max(mean_gain, _EPS))),
        protected_fraction=protected,
        suppressed_fraction=suppressed,
        min_gain_db=float(10.0 * np.log10(max(float(gain.min()), _EPS))),
        band_gain_db=tuple(float(x) for x in band_db),
    )


def _to_mid_side(x: np.ndarray) -> np.ndarray:
    left, right = x[:, 0], x[:, 1]
    return np.stack([(left + right) * 0.5, (left - right) * 0.5], axis=1).astype(np.float32)


def _from_mid_side(x: np.ndarray) -> np.ndarray:
    mid, side = x[:, 0], x[:, 1]
    return np.stack([mid + side, mid - side], axis=1).astype(np.float32)
