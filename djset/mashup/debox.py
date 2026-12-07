"""De-boxing measurements, and the band carves -- the subtraction itself now lives in surgery.

"Boxy" is what a bed sounds like when it is carrying the ghost of a vocal that was supposed to
be gone. The stem model removes most of the voice but leaves a filtered copy of it in the
instrumental -- measured across our corpus at a median -16.9 dB re the instrumental's vocal
band, against a -29.5 dB chance floor (docs/separation-refinement.md 2).

This module used to remove that ghost itself (`subtract_ghost`, a band-limited Wiener
subtraction). It no longer does. A/B'd against `djset.surgery` on the G Thang bed, the
band-limited fit removed 3.00 dB inside 300 Hz-5 kHz and **nothing at all outside it** -- the
vocal's fundamental and its sibilance stayed in the bed, and the metric that made it look better
was measured in the only band it was allowed to touch. Surgery's wiener rung removes 1.10 dB
across the full band for the same 0.01 dB of damage to the bed where nobody is singing, and it
carries a silent-reference guard this path never had. Two implementations of one idea do not
ship, so the weaker one is gone; the numbers are in docs/surgery.md 7.

What stays here is what surgery does not do:

**`band_bleed`** -- the measurement that decides whether a bed is clean. It fits the bed against
the vocal stem and reports the result against a chance floor built from a phase-randomised
surrogate, because two dense mixes correlate by accident and a reduction without a floor is not
evidence. That floor is also why these numbers need a reference: a stem whose vocal sits below
-30 dBFS has nothing to fit (`djset.surgery.bleed.MIN_REFERENCE_DB`), and a figure computed
against it is an artifact of fitting silence.

**`band_db`, `overlap_carve`, `apply_carve`** -- the band carves, which attenuate or remove a
frequency range in a bed on purpose, for the arrangements where an instrument has to get out of
the way rather than a ghost be subtracted.

**`stereo_correlation`** -- how much of a bed's width is real, used to label ping-pong records.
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
    "SilentReferenceError",
    "REFERENCE_FLOOR_DB",
    "band_bleed",
    "band_db",
    "overlap_carve",
    "apply_carve",
    "stereo_correlation",
    "OCTAVE_CENTRES",
]

BAND_LO = 300.0
BAND_HI = 5000.0
# Same floor as djset.surgery.bleed.MIN_REFERENCE_DB: below this the vocal stem is too quiet to
# be a reference at all, and a fit against it measures noise.
REFERENCE_FLOOR_DB = -30.0


class SilentReferenceError(ValueError):
    """Raised instead of returning a bleed figure fitted against a silent reference."""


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
    floor_db: float = REFERENCE_FLOOR_DB,
) -> Bleed:
    """How much of `bed` is a filtered copy of `vocal`, band-limited to the vocal range.

    `chance_db` is the same measurement against a phase-randomised vocal -- a vocal that still
    has the right spectrum and level but cannot be this bed's ghost. Without that floor the
    number is uninterpretable: two dense mixes correlate by accident.

    Raises :class:`SilentReferenceError` when the reference is too quiet to fit. A vocal stem
    that is silent -- an instrumental opening, a track with no singing at all -- has no ghost to
    find, and the fit then reports whatever the noise happens to be: measured at -8 to -16 dB
    on stems whose reference sat below the floor, against a true range of -25.6 to -11.4 dB.
    Those are the worst numbers in the corpus and the least real, which is exactly the wrong way
    round. The floor is the same one surgery uses (`MIN_REFERENCE_DB`); the guard lives here so
    a silent-reference figure cannot be produced at all, rather than being produced and then
    marked invalid.
    """
    hop = hop or nfft // 2
    x = np.asarray(bed, dtype=np.float64)
    v = np.asarray(vocal, dtype=np.float64)
    n = min(len(x), len(v))
    x, v = x[:n], v[:n]
    ref_db = 20.0 * math.log10(
        (math.sqrt(float(np.mean(v**2))) + 1e-30) / (math.sqrt(float(np.mean(x**2))) + 1e-30)
    )
    if ref_db < floor_db:
        raise SilentReferenceError(
            f"reference sits {ref_db:.1f} dB below the bed (floor {floor_db:.0f} dB): "
            "there is no ghost to fit, so any bleed number here would be an artifact of silence"
        )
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
