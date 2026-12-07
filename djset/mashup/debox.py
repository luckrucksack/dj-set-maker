"""De-boxing: remove what the first separation pass left behind, and nothing else.

"Boxy" is what a bed sounds like when it is carrying the ghost of a vocal that was supposed to
be gone. The stem model removes most of the voice but leaves a filtered copy of it in the
instrumental -- measured across our corpus at a median -16.9 dB re the instrumental's vocal
band, against a -29.5 dB chance floor, so on a typical record about 14 % of the bed's vocal
band is the removed voice coming back (docs/separation-refinement.md §2).

That is a linear prediction problem, not a modelling problem: the thing to remove is a filtered
copy of a stem we already hold. So the method here is classical adaptive noise cancelling
(Widrow) / the Wiener post-filter in speech enhancement, with the vocal stem as the reference
channel rather than an estimate:

    H(f) = P_yx(f) / (P_xx(f) + lam)        ghost = H * vocal        bed -= strength * ghost

Four decisions, each of them a place where the obvious version is worse:

**Band-limit the fit to 300-5000 Hz.** Fitting broadband reports far bigger numbers and they are
not the voice: W8's first cut measured 87 % of the "bleed" sitting in 40-80 Hz, which is the
rhythm section appearing in both stems. That is a different artefact with a different fix. Only
the vocal band makes the number mean "the voice is still there".

**Cap the subtraction per bin.** Spectral subtraction's failure mode is musical noise -- isolated
tones where an over-confident estimate took too much (Berouti 1979). Capping the ghost at a
fraction of the bed's own magnitude keeps the gain bounded by the estimate, so there is nothing
to sing.

**Leave every bin outside the band bit-identical.** The no-harm rule for a bed is not "sounds
fine", it is "the groove bands did not move". Everything below 300 Hz and above 5 kHz passes
through untouched, so a bass line and a hi-hat are provably unaffected rather than
plausibly unaffected.

**Report selectivity, not just the reduction.** A suppressor that removed energy uniformly would
score a large reduction and wreck the record. Selectivity is the share of removed energy that
falls in frames where the vocal is actually active -- high selectivity is the evidence that the
removal followed the voice.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np
from scipy.signal import lfilter

from djset.mix.dsp import Biquad

__all__ = [
    "BAND_LO",
    "BAND_HI",
    "Bleed",
    "band_bleed",
    "subtract_ghost",
    "band_db",
    "overlap_carve",
    "apply_carve",
    "stereo_correlation",
    "OCTAVE_CENTRES",
]

BAND_LO = 300.0
BAND_HI = 5000.0
# Octave centres inside the overlap band. Carving is decided per band, because "the bed is
# 4 dB louder than the lead" says nothing about which part of the spectrum is fighting.
OCTAVE_CENTRES = (315.0, 630.0, 1250.0, 2500.0, 5000.0)


@dataclass(frozen=True, slots=True)
class Bleed:
    """How much of a bed is a filtered copy of a vocal, and how sure that is."""

    bleed_db: float  # 10log10(ghost energy / bed band energy); lower is cleaner
    chance_db: float  # the same fit against a vocal that has nothing to do with this bed
    margin_db: float  # bleed_db - chance_db; how far above coincidence the leak sits
    selectivity: float  # share of removed energy in frames where the vocal is active
    band: tuple[float, float]

    @property
    def is_clean(self) -> bool:
        return self.margin_db <= 3.0


def _window(n: int) -> np.ndarray:
    return np.hanning(n + 1)[:-1].astype(np.float64)


def _frames(x: np.ndarray, nfft: int, hop: int) -> np.ndarray:
    """rfft frames, (frames, bins). No padding: only whole frames are analysed."""
    if len(x) < nfft:
        x = np.pad(x, (0, nfft - len(x)))
    n = 1 + (len(x) - nfft) // hop
    idx = np.arange(nfft)[None, :] + hop * np.arange(n)[:, None]
    return np.fft.rfft(x[idx] * _window(nfft), axis=1)


def _overlap_add(spec: np.ndarray, nfft: int, hop: int, length: int) -> np.ndarray:
    """Inverse of `_frames`, normalised by the actual window overlap so nothing is scaled.

    The normaliser is floored *relative to its own peak*, not at an absolute epsilon. A Hann
    window goes to zero at the frame edges, so the first and last few samples of a file have an
    overlap sum around 1e-12; dividing a modified spectrum's residual by that amplified it to
    2328x full scale in seven bursts of up to 24 samples, all at the file boundaries. The audio
    either side was correct, so clipping hid it and the renders survived -- but the ghost
    estimate there is 1/w^2 of nothing. Where the window cannot see the signal there is no ghost
    to subtract, so the honest answer is zero and the caller leaves the bed alone.
    """
    frames = np.fft.irfft(spec, nfft, axis=1) * _window(nfft)
    out = np.zeros(length + nfft, dtype=np.float64)
    norm = np.zeros(length + nfft, dtype=np.float64)
    w2 = _window(nfft) ** 2
    for i in range(len(frames)):
        s = i * hop
        out[s : s + nfft] += frames[i]
        norm[s : s + nfft] += w2
    norm = np.maximum(norm, max(1e-3 * float(norm.max()), 1e-12))
    return (out / norm)[:length]


def _band_mask(freqs: np.ndarray, lo: float, hi: float) -> np.ndarray:
    return (freqs >= lo) & (freqs <= hi)


def _smooth(a: np.ndarray, k: int) -> np.ndarray:
    """Moving average along frames. Keeps time structure, kills the per-frame noise.

    `k` is clamped to the signal length rather than silently skipped: an unsmoothed fit is not
    "no smoothing", it is a one-complex-degree-of-freedom projection that fits the bed exactly
    and reports 0.0 dB of bleed for any input at all.
    """
    k = max(1, min(k, len(a)))
    if k <= 1:
        return a
    # Asymmetric padding for even k: (k-1)//2 + (k-1-(k-1)//2) == k-1 always, so the moving
    # average is exactly as long as its input. Padding k//2 on both sides adds a sample when k
    # is even, which showed up as a broadcast error between the gain and the vocal frames.
    pad = (k - 1) // 2
    # Centre before summing. A plain cumsum over large magnitudes loses the window difference
    # to cancellation: at k = 81 the moving average returned 0.0 for every bin, which read as
    # "no bleed anywhere" rather than as a numerical failure.
    m = a.mean(axis=0, keepdims=True)
    ap = np.pad(a - m, ((pad, k - 1 - pad), (0, 0)), mode="edge")
    c = np.cumsum(ap, axis=0)
    c = np.vstack([np.zeros((1, a.shape[1]), dtype=c.dtype), c])
    return (c[k:] - c[:-k]) / k + m


def _fit_gain(bed: np.ndarray, vocal: np.ndarray, mask: np.ndarray, smooth: int = 41) -> np.ndarray:
    """Per-bin, per-frame complex Wiener gain, zero outside the band. Shape (frames, bins).

    Time-varying on purpose. A single complex gain per bin is only a spectral filter: it
    reproduces the vocal's *spectrum*, so any signal with a similar spectrum -- including the
    same vocal rolled in time, which is the null test -- fits just as well. Measured on a
    synthetic bed with a planted 30 % ghost, the one-gain version reported a 0.69 dB margin
    over its own null, i.e. it could not tell a ghost from a coincidence.

    smoothing the cross-spectra over ~0.5 s keeps the temporal correlation (a ghost tracks the
    vocal frame by frame) while suppressing the estimator's noise. The window has to be long:
    averaging k frames of a random-phase product leaves a random walk of magnitude |V|^2/sqrt(k),
    so a 5-frame average left the null reading within 1.9 dB of a real ghost. Measured on a
    synthetic bed with a planted ghost, the margin rises 2.2 / 4.0 / 5.6 / 6.5 dB at k = 5 / 11 /
    21 / 41 and then stops improving, which is where the default comes from. A ghost is a filter
    and a filter is slow, so the window costs nothing.
    """
    # A window wider than a quarter of the frames is not a smoother, it is the whole signal.
    # Forced odd so the centred window has a single frame at its centre.
    smooth = max(3, min(smooth, len(bed) // 4)) | 1
    pxx = _smooth(np.abs(vocal) ** 2, smooth)
    pyx = _smooth(bed * np.conj(vocal), smooth)
    lam = 1e-6 * float(np.mean(pxx[:, mask]) if mask.any() else np.mean(pxx) + 1e-30)
    h = pyx / (pxx + lam)
    return np.where(mask[None, :], h, 0.0)


def _active_frames(vocal: np.ndarray, floor_db: float = -40.0) -> np.ndarray:
    e = np.mean(np.abs(vocal) ** 2, axis=1)
    ref = float(np.max(e)) if e.size else 0.0
    if ref <= 0.0:
        return np.zeros(len(e), dtype=bool)
    return e > ref * (10.0 ** (floor_db / 10.0))


def band_bleed(
    bed: np.ndarray,
    vocal: np.ndarray,
    sr: int,
    *,
    lo: float = BAND_LO,
    hi: float = BAND_HI,
    nfft: int = 2048,
    hop: int | None = None,
    smooth: int = 41,
) -> Bleed:
    """How much of `bed` is a filtered copy of `vocal`, band-limited to the vocal range.

    `chance_db` is the same measurement against a vocal rolled by half the bed's length -- a
    vocal that still has the right spectrum and level but cannot be this bed's ghost. Without
    that floor the number is uninterpretable: two dense mixes correlate by accident.
    """
    hop = hop or nfft // 2
    x = np.asarray(bed, dtype=np.float64)
    v = np.asarray(vocal, dtype=np.float64)
    n = min(len(x), len(v))
    x, v = x[:n], v[:n]
    freqs = np.fft.rfftfreq(nfft, 1.0 / sr)
    mask = _band_mask(freqs, lo, hi)

    X = _frames(x, nfft, hop)
    V = _frames(v, nfft, hop)
    band_energy = float(np.sum(np.abs(X[:, mask]) ** 2)) + 1e-30

    h = _fit_gain(X, V, mask, smooth)
    ghost_spec = h * V
    ghost_energy = float(np.sum(np.abs(ghost_spec[:, mask]) ** 2))

    # The null: the same fit against a phase-randomised surrogate of the vocal -- identical
    # magnitude spectrum and level in every frame, no phase relationship to this bed.
    #
    # Not a circular shift. Rolling a signal multiplies every bin by exp(-j2*pi*f*tau), a
    # per-bin constant phase, so |H| is unchanged and the "chance" fit scores exactly what the
    # real one does. Measured: a planted 50 % ghost gave a 0.91 dB margin against its own
    # rolled self, which is a null that cannot fail. Randomising phase per frame destroys the
    # frame-to-frame coherence a ghost must share, and leaves everything else intact.
    V_null = V * np.exp(2j * np.pi * np.random.default_rng(20261207).random(V.shape))
    h_chance = _fit_gain(X, V_null, mask, smooth)
    chance_energy = float(np.sum(np.abs((h_chance * V_null)[:, mask]) ** 2))

    # Selectivity: the share of the ghost that lands where the voice is singing.
    active = _active_frames(V)
    g_e = np.abs(ghost_spec[:, mask]) ** 2
    sel = float(g_e[active].sum() / (g_e.sum() + 1e-30)) if active.any() else 0.0
    share_active = float(active.mean()) if len(active) else 0.0

    bleed = 10.0 * math.log10((ghost_energy + 1e-30) / band_energy)
    chance = 10.0 * math.log10((chance_energy + 1e-30) / band_energy)
    # Selectivity is only meaningful against how often the voice is active at all: a bed that
    # is 50 % singing scores 0.5 by chance. Report the lift, floored at 0.
    sel_lift = max(0.0, (sel / share_active) - 1.0) if share_active > 0.0 else 0.0
    return Bleed(bleed_db=bleed, chance_db=chance, margin_db=bleed - chance,
                 selectivity=sel_lift, band=(lo, hi))


def subtract_ghost(
    bed: np.ndarray,
    vocal: np.ndarray,
    sr: int,
    *,
    strength: float = 1.0,
    cap: float = 0.8,
    lo: float = BAND_LO,
    hi: float = BAND_HI,
    nfft: int = 2048,
    hop: int | None = None,
    smooth: int = 41,
) -> tuple[np.ndarray, dict]:
    """Remove the bed's ghost of `vocal`. Returns (bed_without_ghost, report).

    `strength` scales the estimate (1.0 = the fitted Wiener gain, lower is gentler);
    `cap` bounds the removed magnitude at that fraction of the bed's own, per bin per frame,
    which is what keeps this from turning into spectral subtraction with its musical noise.
    """
    hop = hop or nfft // 2
    x = np.asarray(bed, dtype=np.float64)
    v = np.asarray(vocal, dtype=np.float64)
    n = min(len(x), len(v))
    x, v = x[:n], v[:n]
    freqs = np.fft.rfftfreq(nfft, 1.0 / sr)
    mask = _band_mask(freqs, lo, hi)

    X = _frames(x, nfft, hop)
    V = _frames(v, nfft, hop)
    h = _fit_gain(X, V, mask, smooth)
    g = h * V

    # Bound the removal by the bed's own magnitude: never take more than `cap` of a bin.
    mag_g = np.abs(g)
    limit = cap * np.abs(X)
    scale = np.ones_like(mag_g)
    over = mag_g > limit
    np.divide(limit, mag_g, out=scale, where=over)
    g = g * scale * strength

    ghost = _overlap_add(g, nfft, hop, n)
    out = x - ghost

    before = band_bleed(x, v, sr, lo=lo, hi=hi, nfft=nfft, hop=hop, smooth=smooth)
    after = band_bleed(out, v, sr, lo=lo, hi=hi, nfft=nfft, hop=hop, smooth=smooth)
    report = {
        "band": [lo, hi],
        "bleed_before_db": round(before.bleed_db, 2),
        "bleed_after_db": round(after.bleed_db, 2),
        "removed_db": round(before.bleed_db - after.bleed_db, 2),
        "chance_db": round(before.chance_db, 2),
        "margin_before_db": round(before.margin_db, 2),
        "margin_after_db": round(after.margin_db, 2),
        "selectivity_lift": round(before.selectivity, 3),
        "strength": strength,
        "cap": cap,
        "smooth_frames": smooth,
        "capped_share": round(float(over.mean()) if over.size else 0.0, 4),
    }
    return out, report


# ------------------------------------------------------------------ the overlap band

def band_db(x: np.ndarray, sr: int, lo: float, hi: float, nfft: int = 4096) -> float:
    """Energy in [lo, hi) as dBFS. Welch-style average over whole frames."""
    x = np.asarray(x, dtype=np.float64)
    if x.ndim > 1:
        x = x.mean(axis=1)
    if len(x) < nfft:
        x = np.pad(x, (0, nfft - len(x)))
    spec = _frames(x, nfft, nfft // 2)
    freqs = np.fft.rfftfreq(nfft, 1.0 / sr)
    m = (freqs >= lo) & (freqs < hi)
    if not m.any():
        return -200.0
    return 10.0 * math.log10(float(np.mean(np.abs(spec[:, m]) ** 2)) + 1e-30)


def overlap_carve(
    lead: np.ndarray,
    bed: np.ndarray,
    sr: int,
    *,
    centres: tuple[float, ...] = OCTAVE_CENTRES,
    headroom_db: float = 3.0,
    max_cut_db: float = 6.0,
    lead_reach_db: float = 15.0,
) -> list[dict]:
    """Measure where the bed is louder than the lead inside the overlap band, and how much.

    A fixed cut is a guess. The rule here is: a band is carved only by the amount the bed
    exceeds the lead beyond `headroom_db`, never more than `max_cut_db`. If the bed is already
    quieter than the lead in a band, that band is left alone -- cutting it would be subtracting
    the lead's own space.

    `lead_reach_db` is the guard that stops the rule from firing on a non-collision. "The bed is
    7 dB louder at 5 kHz" sounds like a fight, but on the Tide pair the lead's 5 kHz sits 28 dB
    below its own peak: there is no vocal up there to unmask, the bed is simply carrying cymbals
    the lead does not have. Carving that would dull the bed's hi-hat to fix a conflict that does
    not exist. A band is eligible only when the lead is within `lead_reach_db` of its loudest
    band, i.e. when it actually occupies the space being contested.
    """
    lead_levels = []
    for i, c in enumerate(centres):
        lo = c / math.sqrt(2.0)
        hi = centres[i + 1] / math.sqrt(2.0) if i + 1 < len(centres) else c * math.sqrt(2.0)
        lead_levels.append(band_db(lead, sr, lo, hi))
    lead_peak = max(lead_levels) if lead_levels else -200.0

    out = []
    for i, c in enumerate(centres):
        lo = c / math.sqrt(2.0)
        hi = centres[i + 1] / math.sqrt(2.0) if i + 1 < len(centres) else c * math.sqrt(2.0)
        lead_db = lead_levels[i]
        bed_db = band_db(bed, sr, lo, hi)
        excess = bed_db - lead_db
        in_reach = (lead_db - lead_peak) >= -lead_reach_db
        cut = min(max_cut_db, max(0.0, excess - headroom_db)) if in_reach else 0.0
        out.append({"centre_hz": c, "band": [round(lo, 1), round(hi, 1)],
                    "lead_db": round(lead_db, 2), "bed_db": round(bed_db, 2),
                    "excess_db": round(excess, 2), "lead_in_reach": in_reach,
                    "cut_db": round(-cut, 2)})
    return out


def apply_carve(x: np.ndarray, sr: int, carve: list[dict]) -> np.ndarray:
    """Apply measured peaking cuts. Deterministic, forward-filtered, state carried per channel."""
    y = np.asarray(x, dtype=np.float64).copy()
    for band in carve:
        cut = band.get("cut_db", 0.0)
        if cut >= -0.05:
            continue
        bq = Biquad.peaking(sr, float(band["centre_hz"]), float(cut), q=1.0)
        b, a = bq.as_tuple()
        if y.ndim == 1:
            y = lfilter(b, a, y)
        else:
            for ch in range(y.shape[1]):
                y[:, ch] = lfilter(b, a, y[:, ch])
    return y


def stereo_correlation(x: np.ndarray) -> float:
    """L/R correlation. +1 is mono, 0 is wide/uncorrelated, negative is out of phase."""
    a = np.asarray(x, dtype=np.float64)
    if a.ndim != 2 or a.shape[1] < 2:
        return 1.0
    l, r = a[:, 0], a[:, 1]
    d = float(np.linalg.norm(l) * np.linalg.norm(r))
    return 0.0 if d == 0.0 else float(np.dot(l, r) / d)
