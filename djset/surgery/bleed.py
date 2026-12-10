"""Reference-free bleed measurement — the real-track number.

The bench has ground truth and can use :func:`djset.surgery.measure.bleed_db`. A real track
does not: nobody kept the instrumental "as it would have been". W8 solved this
(``docs/separation-refinement.md`` §2) and the method is worth restating because it is the
one that survives every null test I could throw at it:

    Band-limit both stems to 300–5000 Hz. Fit the bed as a Wiener-filtered copy of the
    vocal stem. Whatever the filter explains *is* the bleed.

Why the band limit is not a convenience
---------------------------------------
Fit the full band and the number is meaningless, in a way that nearly fooled W8 and did
fool my own first three estimators. Measured on ``rap-shook``, 87 % of the fitted energy
came out below 150 Hz — bass and kick present in *both* stems, which is a different
artefact with a different fix. Band-limiting to the vocal range is what makes the number
mean "the voice is still there". :func:`bass_contamination` keeps that separate reading
alive rather than discarding it.

Why it needs a chance floor
---------------------------
Any two music signals can be fitted to each other to some degree. The number only means
something against a null, so :func:`chance_floor` fits the same bed against a *different*
track's vocal stem and reports what the estimator returns when there is nothing to find.
Measured across 40 tracks: real bleed median −16.9 dB, chance −29.5 dB, margin 12.2 dB.
A bed scoring inside the chance floor is effectively clean and no suppressor can improve
it.

What this cannot measure
------------------------
There is no reference for the instrumental as it would have been, so this cannot say how
much legitimate content went with the bleed. The envelope gate bounds the damage in time,
not in spectrum. The honest check remains Chris's ears on an A/B render.

And it counts energy, not voices — which turned out to be the whole story. A stem 17 dB
cleaner by every normalisation was inaudible to the one listener, because the contamination
it removed was unvoiced accompaniment smear rather than a recognisable voice (7.14).
:func:`leaked_content` and :func:`voice_likeness` ask that second question; they explain a
verdict, they never produce one.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from .spectral import StftConfig, band_matrix, erb_bands, stft

__all__ = [
    "BleedReport",
    "VoiceLikeness",
    "bass_contamination",
    "bleed_margin",
    "bleed_margin_vs_mix",
    "chance_floor",
    "leaked_content",
    "voice_likeness",
    "vocal_band",
]

_EPS = 1e-20
VOCAL_BAND_HZ = (300.0, 5000.0)
BASS_BAND_HZ = (40.0, 150.0)

MIN_REFERENCE_DB = -30.0
"""How quiet the reference may be, relative to the bed, before the fit is meaningless.

Set from the corpus distribution, not by eye. Measured across all 40 stem sets
(``reference_level_db``: the reference's 300-5000 Hz energy against the bed's, so the
number is level-invariant — a quiet vocal in a quiet bed reads the same as a loud one in a
loud bed), the population is cleanly bimodal:

    degenerate    rap-shook -59.9, floyd-days -59.2, mulatu-yekermo -49.0,
                  neworder-blue-monday -41.8
    healthy       coconut-dummies -8.9 ... paragons-tide +8.8   (36 stems)

The gap between the loudest degenerate and the quietest healthy stem is **32.8 dB**, and
the floor sits near its middle: 11.8 dB below the quietest healthy stem, 18.2 dB above the
loudest degenerate one.

Why not the −40 dB this started as: −40 also refused the right four stems, but it cleared
``neworder-blue-monday`` by only 1.8 dB. A rule that gives the right answer with 1.8 dB of
margin is a coincidence, not a threshold — one slightly quieter real stem flips it. −30 is
the same decision with margin on both sides.

What the guard is really asking is not "is this stem real" but **"can it do anything"**.
``neworder-blue-monday`` is the case that proves the difference: its peak is −16.1 dBFS and
it has real content, but at −41.8 dB relative to the bed even a *perfect* subtraction could
change at most 0.007 % of the bed's band energy. The surgery cannot matter there, and the
fit at that SNR is dominated by whatever noise the stem contains. If that stem is quiet
because the separator failed on it, that is a separator problem — the ``model_swap`` rung —
not something a mask or a subtraction can fix.

``rap-shook`` is the case that made the guard necessary: its vocal stem is −77.8 dBFS
because the 30 s excerpt is instrumental, not because the separation failed. Against it the
Wiener fit "explained" the bed and reported −8.3 dB of bleed with a 20 dB margin over
chance, then subtracted noise from a clean bed. Every number in that run was fiction.
"""


def reference_level_db(
    bed: np.ndarray, reference: np.ndarray, *, cfg: StftConfig | None = None
) -> float:
    """Reference energy relative to the bed's, dB. Below :data:`MIN_REFERENCE_DB`, stop."""
    cfg = cfg or StftConfig()
    sel = vocal_band(cfg)
    b, r = _as2d(bed), _as2d(reference)
    n = min(b.shape[0], r.shape[0])
    B = stft(b[:n], cfg)[sel]
    R = stft(r[:n], cfg)[sel]
    m = min(B.shape[1], R.shape[1])
    return _db(float((np.abs(R[:, :m]) ** 2).sum()), float((np.abs(B[:, :m]) ** 2).sum()))


def is_measurable(
    bed: np.ndarray, reference: np.ndarray, *, cfg: StftConfig | None = None
) -> bool:
    return reference_level_db(bed, reference, cfg=cfg) >= MIN_REFERENCE_DB


def _as2d(x: np.ndarray) -> np.ndarray:
    x = np.asarray(x, dtype=np.float32)
    return x[:, None] if x.ndim == 1 else x


def _band_mask(cfg: StftConfig, lo: float, hi: float) -> np.ndarray:
    freqs = np.arange(cfg.n_bins) * cfg.bin_hz
    return (freqs >= lo) & (freqs <= hi)


def vocal_band(cfg: StftConfig | None = None) -> np.ndarray:
    cfg = cfg or StftConfig()
    return _band_mask(cfg, *VOCAL_BAND_HZ)


def _fit(
    bed: np.ndarray, reference: np.ndarray, cfg: StftConfig, sel: np.ndarray
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Per-bin Wiener transfer from ``reference`` into ``bed`` over the selected bins."""
    b = _as2d(bed)
    r = _as2d(reference)
    n = min(b.shape[0], r.shape[0])
    B = stft(b[:n], cfg)[sel]
    R = stft(r[:n], cfg)[sel]
    srr = (np.abs(R) ** 2).mean(axis=1)
    sbr = (B * np.conj(R)).mean(axis=1)
    lam = 1e-3 * (srr.mean(axis=0, keepdims=True) + _EPS)
    H = sbr / (srr + lam)
    H = np.where(np.isfinite(H), H, 0.0).astype(np.complex64)
    explained = np.abs(H[:, None, :] * R) ** 2
    return explained, np.abs(B) ** 2, H


def _db(num: float, den: float) -> float:
    return 10.0 * np.log10(max(float(num), _EPS) / max(float(den), _EPS))


def bleed_margin(
    bed: np.ndarray, vocals: np.ndarray, *, cfg: StftConfig | None = None
) -> float:
    """Bleed in ``bed``, dB relative to its own vocal-band energy. More negative = cleaner."""
    cfg = cfg or StftConfig()
    explained, total, _ = _fit(bed, vocals, cfg, vocal_band(cfg))
    return _db(explained.sum(), total.sum())


def bleed_margin_vs_mix(
    bed: np.ndarray, vocals: np.ndarray, *, cfg: StftConfig | None = None
) -> float:
    """Duplicated voice-band energy as a share of the **mix's** — a reference the stem cannot move.

    :func:`bleed_margin` divides by the residual bed's own band energy, and the stem shapes that
    residual, so the ratio has feedback in it. Worse, its numerator is a Wiener projection, which
    saturates: a stem holding a *trace* of the bed's voice at the right phase explains the whole
    bed band and scores as dirty as a stem holding half of it. This figure measures duplication
    instead of predictability — per bin, the squared magnitude coherence between stem and bed times
    the stem's own band energy, over the mix's band energy (``bed + vocals``, the same file for
    every model of a record). Energy relocated out of the band lowers neither side of that.

    Measured on Wyclef Jean (docs/separation-sota.md 7.13): −10.49 dB shipped vs −27.71 dB second
    opinion — a 17 dB gap where :func:`bleed_margin` reported 11.9, and the gap widens rather than
    collapses. The "improvement" was not bookkeeping.
    """
    cfg = cfg or StftConfig()
    sel = vocal_band(cfg)
    b, r = _as2d(bed), _as2d(vocals)
    n = min(b.shape[0], r.shape[0])
    b, r = b[:n], r[:n]
    B = stft(b, cfg)[sel]
    R = stft(r, cfg)[sel]
    srr = (np.abs(R) ** 2).mean(axis=1)
    sbb = (np.abs(B) ** 2).mean(axis=1)
    sbr = (B * np.conj(R)).mean(axis=1)
    coherence = np.abs(sbr) ** 2 / np.maximum(srr * sbb, _EPS)
    leaked = float((coherence * srr).sum())
    mix_band = float((np.abs(stft(b + r, cfg)[sel]) ** 2).mean(axis=1).sum())
    return _db(leaked, mix_band)




@dataclass(frozen=True)
class VoiceLikeness:
    """How much of a signal reads as *a voice*, as opposed to energy in the voice band."""

    voiced_share: float
    """Share of loud frames whose f0 estimate is confident (voiced probability > 0.5)."""
    mean_voiced_prob: float
    """Mean voiced probability over loud frames; 0 is noise, ~0.9 is clean speech."""
    f0_median_hz: float | None


def voice_likeness(
    signal: np.ndarray, sample_rate: int, *, fmin: float = 60.0, fmax: float = 500.0
) -> VoiceLikeness:
    """Measure whether a signal is *voiced*, not merely loud in the vocal band.

    This exists because a bleed dB and an ear disagree, and the disagreement is not an error
    either side makes. Measured on Wyclef Jean (docs/separation-sota.md 7.14): the shipped stem
    carries 9.1 dB-under-the-voice of accompaniment residue, the second opinion 25.6 dB under — a
    16 dB difference in energy — and *neither* residue is voiced (7.0 % and 2.2 % of loud frames,
    mean voiced probability 0.11 and 0.05). The ear counts voices; :func:`bleed_margin` counts
    energy. When the two disagree about a difference this size, this is the number that explains
    the verdict.
    """
    import librosa

    y = np.asarray(signal, dtype=np.float32)
    if y.ndim > 1:
        y = y.mean(axis=1)
    if y.size < 2048:
        return VoiceLikeness(0.0, 0.0, None)
    f0, _voiced, prob = librosa.pyin(
        y, fmin=fmin, fmax=fmax, sr=sample_rate, frame_length=2048, hop_length=512
    )
    prob = np.nan_to_num(prob, nan=0.0)
    rms = librosa.feature.rms(y=y, frame_length=2048, hop_length=512)[0]
    loud = rms > rms.max() * 10 ** (-30 / 20)
    if not loud.any():
        return VoiceLikeness(0.0, 0.0, None)
    median = float(np.nanmedian(f0)) if np.isfinite(f0).any() else None
    return VoiceLikeness(
        voiced_share=round(float((prob > 0.5)[loud].mean()), 4),
        mean_voiced_prob=round(float(prob[loud].mean()), 4),
        f0_median_hz=None if median is None else round(median, 1),
    )


def leaked_content(
    bed: np.ndarray, vocals: np.ndarray, *, cfg: StftConfig | None = None
) -> np.ndarray:
    """The part of the stem that the residual bed explains — the contamination, as audio.

    ``bleed_margin`` collapses this to one number; this returns the signal so it can be asked a
    different question: *is the contamination a voice, or is it smear?* Per bin, the stem's content
    is projected onto the bed (``<S·B*>/<|B|²>``) and resynthesised, so what comes back is the
    accompaniment that came through the separation, at its own level and with its own character.
    """
    import librosa

    cfg = cfg or StftConfig()
    s, b = _as2d(vocals), _as2d(bed)
    n = min(s.shape[0], b.shape[0])
    mono_s = s[:n].mean(axis=1).astype(np.float32)
    mono_b = b[:n].mean(axis=1).astype(np.float32)
    S = librosa.stft(mono_s, n_fft=cfg.n_fft, hop_length=cfg.hop)
    B = librosa.stft(mono_b, n_fft=cfg.n_fft, hop_length=cfg.hop)
    transfer = (S * np.conj(B)).mean(axis=1) / ((np.abs(B) ** 2).mean(axis=1) + _EPS)
    return librosa.istft(
        transfer[:, None] * B, hop_length=cfg.hop, length=len(mono_s)
    ).astype(np.float32)



def chance_floor(
    bed: np.ndarray, other_vocals: np.ndarray, *, cfg: StftConfig | None = None
) -> float:
    """What :func:`bleed_margin` reads when the pairing is wrong — the null."""
    return bleed_margin(bed, other_vocals, cfg=cfg)


def bass_contamination(
    bed: np.ndarray, vocals: np.ndarray, *, cfg: StftConfig | None = None
) -> tuple[float, float]:
    """``(share of fitted energy below 150 Hz, that share's level)``.

    The other artefact, kept separate on purpose: rhythm-section content appearing in both
    stems. It is not bleed of the voice and a suppressor aimed at it would be cutting the
    bed's own bass.
    """
    cfg = cfg or StftConfig()
    full = np.ones(cfg.n_bins, dtype=bool)
    explained, total, _ = _fit(bed, vocals, cfg, full)
    bass = _band_mask(cfg, *BASS_BAND_HZ)
    share = float(explained[bass].sum() / (explained.sum() + _EPS))
    return share, _db(explained[bass].sum(), total[bass].sum())


@dataclass(frozen=True)
class BleedReport:
    """Bleed, its null, and the artefact that is not bleed."""

    bleed_db: float
    chance_db: float | None
    margin_db: float | None
    """Bleed over chance. At or below 0 means nothing to find."""
    bass_share: float
    bass_db: float
    reference_db: float = 0.0
    """Reference level relative to the stem, dB. Very low means nothing to measure."""
    measurable: bool = True

    def as_dict(self) -> dict[str, object]:
        return {
            "bleed_db": round(self.bleed_db, 2),
            "chance_db": round(self.chance_db, 2) if self.chance_db is not None else None,
            "margin_db": round(self.margin_db, 2) if self.margin_db is not None else None,
            "bass_share": round(self.bass_share, 3),
            "bass_db": round(self.bass_db, 2),
            "reference_db": round(self.reference_db, 2),
            "measurable": self.measurable,
        }

    def summary(self) -> str:
        if not self.measurable:
            return (
                f"not measurable: reference is {self.reference_db:.1f} dB under the stem "
                f"(floor {MIN_REFERENCE_DB:.0f} dB)"
            )
        margin = f", {self.margin_db:+.1f} dB over chance" if self.margin_db is not None else ""
        return f"bleed {self.bleed_db:+.1f} dB{margin}, bass share {100 * self.bass_share:.0f}%"


def analyse(
    bed: np.ndarray,
    vocals: np.ndarray,
    *,
    other_vocals: np.ndarray | None = None,
    cfg: StftConfig | None = None,
) -> BleedReport:
    """Everything the reference-free detector can say about one stem pair."""
    cfg = cfg or StftConfig()
    ref_db = reference_level_db(bed, vocals, cfg=cfg)
    measurable = ref_db >= MIN_REFERENCE_DB
    bleed = bleed_margin(bed, vocals, cfg=cfg)
    chance = chance_floor(bed, other_vocals, cfg=cfg) if other_vocals is not None else None
    share, bass_db = bass_contamination(bed, vocals, cfg=cfg)
    return BleedReport(
        bleed_db=bleed,
        chance_db=chance,
        margin_db=(chance - bleed) if chance is not None else None,
        bass_share=share,
        bass_db=bass_db,
        reference_db=ref_db,
        measurable=measurable,
    )
