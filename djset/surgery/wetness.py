"""How much of a bed's leak is *wet* — the ceiling a de-reverb could reach, with no model in it.

Why this exists
---------------
:mod:`djset.surgery.bleed` fits the bed as a per-bin complex gain of the vocal stem and reports
what that gain explains. It answers "how much voice is still in the bed". It cannot answer the next
question, which is the one that decides whether to build a de-reverb: **how much of that voice
arrived late** — reverb tail, slapback, a doubled take — and would therefore disappear if the mix
were dereverberated before separation.

The obvious way to ask it does not work, and it is worth recording because it is not obvious:

    A per-bin complex gain is a linear-phase-capable filter. A pure delay of τ is representable at
    lag 0 as ``exp(-j·2πfτ)``, and reverberation in the STFT narrowband approximation is a per-bin
    complex gain too. So extending the probe across lags and splitting by tap reads **0.02 dB** on
    a mixture whose answer is 3.01 dB. The instrument reports a perfect null and the null is its
    own construction.

So the fit here is **one scalar gain per lag**, shared across the band. A scalar filter cannot
rotate phase per bin, so a delayed copy of the voice must land on its own tap:

    bed(t) ≈ Σ_k g_k · stem(t − k·h)

and the least-squares residual is orthogonal to every regressor, so the explained energy splits
exactly by tap — ``k=0`` is the copy that arrives *with* the voice, ``k>0`` is the copy that
arrives *after* it. With ``dry`` and ``wet`` those two sums,

    ceiling_db = 10·log10((dry + wet) / dry)

is the improvement in the probe's number if every delayed copy of the voice were removed from the
bed, which is what a perfect de-reverb applied before separation would achieve. Equivalently, for a
voice that is ``w`` reverberant, the ceiling is ``-10·log10(1-w)``.

Read it against a null
----------------------
``analyse`` also runs the identical fit against another record's voice, level-matched, and reports
its figures beside the real ones. A ceiling that does not clear its own null is not a ceiling. When
the null's lag-0 tap lands at nothing its *ratio* is meaningless — that is why ``null_ceiling_db``
is ``None`` rather than a large number, and why the wet levels are reported as levels.

What this cannot say
--------------------
If the vocal stem carries the same reverb as the bed, that reverb is time-aligned and lands in the
dry bucket, so the number is a *lower* bound on what a perfect de-reverb could buy. On the four
records that bleed badly the bound is 0.04–0.70 dB against a target of 12.7–22.0 dB, and the beds
hold no more delayed voice than a foreign pairing does — ``docs/separation-sota.md`` §7.16.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

from .bleed import BASS_BAND_HZ, VOCAL_BAND_HZ  # noqa: F401  (band contract lives in one place)

HOP = 256        # samples per tap — 5.8 ms at 44.1 kHz
N_TAPS = 105     # 0 … 604 ms
NEG_TAPS = 3     # negative lags, fitted as a check that the stem is time-aligned
BAND_HZ = (300.0, 5000.0)
EPS = 1e-20


def band_limit(x: np.ndarray, sr: int = 44100, band: tuple[float, float] = BAND_HZ) -> np.ndarray:
    """Brickwall in the FFT domain. The same filter for bed and stem, so ringing is common-mode."""
    x = np.asarray(x, dtype=np.float64)
    n = len(x)
    spec = np.fft.rfft(x)
    freqs = np.fft.rfftfreq(n, 1.0 / sr)
    spec[(freqs < band[0]) | (freqs > band[1])] = 0.0
    return np.fft.irfft(spec, n=n).astype(np.float64)


def scalar_lag_fit(
    bed: np.ndarray, stem: np.ndarray, n_taps: int = N_TAPS, neg: int = NEG_TAPS, hop: int = HOP
) -> tuple[np.ndarray, float]:
    """Least-squares fit of ``bed(t) ≈ Σ_k g_k·stem(t − k·hop)``, one scalar per lag.

    Returns ``(per_tap, total_bed)``: the explained energy at each tap and the bed's energy. The
    normal equations are Toeplitz — ``A[j,k] = C[j-k]`` — so the structure costs ``2·T``
    correlations rather than ``T²``, which is the difference between a second and a minute on a
    30 s clip. Tap ``neg`` is lag zero.
    """
    lag_samples = np.arange(-neg, n_taps) * hop
    n = len(bed)
    t_count = len(lag_samples)

    r = np.empty(t_count)
    for k, d in enumerate(lag_samples):
        if d >= 0:
            r[k] = float(np.dot(bed[d:], stem[: n - d]))
        else:
            r[k] = float(np.dot(bed[: n + d], stem[-d:]))

    diffs = np.abs(lag_samples[:, None] - lag_samples[None, :])
    autocorr: dict[int, float] = {}
    for d in np.unique(diffs):
        d = int(d)
        autocorr[d] = float(np.dot(stem[: n - d], stem[d:])) if d else float(np.dot(stem, stem))
    a = np.empty((t_count, t_count))
    for k in range(t_count):
        for j in range(t_count):
            a[k, j] = autocorr[int(diffs[k, j])]

    lam = 1e-9 * np.trace(a) / t_count
    g = np.linalg.solve(a + np.eye(t_count) * lam, r)
    return g * r, float(np.dot(bed, bed))


@dataclass(frozen=True)
class WetnessReport:
    """What one bed's leak is made of, and what a perfect de-reverb could do about it.

    Levels are dB relative to the bed's own energy in the voice band, so they read directly
    against :func:`djset.surgery.bleed.bleed_margin`.
    """

    dry_db: float
    wet_db: float
    all_db: float
    ceiling_db: float | None
    null_dry_db: float
    null_wet_db: float
    null_ceiling_db: float | None
    neg_taps_db: tuple[float, ...] = ()
    wet_by_lag_db: tuple[float, ...] = field(default=())
    hop_ms: float = 0.0
    span_ms: float = 0.0

    def table(self) -> str:
        ceil = "n/a" if self.ceiling_db is None else f"{self.ceiling_db:+.2f} dB"
        null = "n/a" if self.null_ceiling_db is None else f"{self.null_ceiling_db:+.2f} dB"
        return (
            f"dry {self.dry_db:+7.2f} dB   wet {self.wet_db:+7.2f} dB   "
            f"ceiling {ceil}  (null {null})\n"
            f"delayed content over {self.span_ms:.0f} ms in {self.hop_ms:.1f} ms taps; "
            f"null wet {self.null_wet_db:+7.2f} dB"
        )


def analyse(
    mix: np.ndarray,
    stem: np.ndarray,
    other: np.ndarray,
    n_taps: int = N_TAPS,
    neg: int = NEG_TAPS,
    hop: int = HOP,
    sr: int = 44100,
) -> WetnessReport:
    """Measure one record: ``mix``, the ``stem`` separated from it, and a foreign voice as null."""
    n = min(len(mix), len(stem), len(other))

    def mono(x: np.ndarray) -> np.ndarray:
        y = x[:n].mean(axis=1) if x.ndim > 1 else x[:n]
        return band_limit(y, sr)

    bed = mono(mix) - mono(stem)
    voc = mono(stem)
    oth = mono(other)
    # Level-match the foreign voice, so the null is a fair comparison and not a louder stem.
    se, oe = float(np.dot(voc, voc)), float(np.dot(oth, oth))
    if oe > 0:
        oth *= np.sqrt(se / oe)

    per_tap, total = scalar_lag_fit(bed, voc, n_taps, neg, hop)
    null_tap, _ = scalar_lag_fit(bed, oth, n_taps, neg, hop)
    dry, wet = float(per_tap[neg]), float(per_tap[neg + 1 :].sum())
    null_dry, null_wet = float(null_tap[neg]), float(null_tap[neg + 1 :].sum())

    def db(x: float) -> float:
        return round(10.0 * np.log10(max(x, EPS) / max(total, EPS)), 2)

    def ratio(den: float, num: float) -> float | None:
        """``(den+num)/den`` in dB, or ``None`` when the denominator cannot carry the ratio."""
        if den <= total * 1e-12:
            return None
        return round(10 * np.log10(max(den + num, EPS) / den), 2)

    return WetnessReport(
        dry_db=db(dry),
        wet_db=db(wet),
        all_db=db(dry + wet),
        ceiling_db=ratio(dry, wet),
        null_dry_db=db(null_dry),
        null_wet_db=db(null_wet),
        null_ceiling_db=ratio(null_dry, null_wet),
        neg_taps_db=tuple(db(float(per_tap[i])) for i in range(neg)),
        wet_by_lag_db=tuple(db(float(per_tap[neg + k])) for k in range(1, n_taps)),
        hop_ms=round(1000 * hop / sr, 2),
        span_ms=round(1000 * hop * (n_taps - 1) / sr, 1),
    )
