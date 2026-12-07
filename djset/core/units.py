"""Scalar unit conversions: cents, dB, LUFS, dBTP, BPM, octave folding.

Pure functions of numbers. No I/O, no numpy, no imports from the rest of ``djset``.

Two families that look alike and are not
----------------------------------------

**cents** measure pitch or tempo as a *ratio*: 1200 cents to the octave, so 100 cents is
a semitone whether the subject is a 60 Hz sine or a 128 BPM track. A tempo ratio and a
pitch ratio are the same arithmetic, which is why one pair of functions serves both.

**dB** measure level as a ratio, and audio level is *amplitude*, so the factor is
``20 * log10`` — 6.0206 dB is a doubling. Using ``10 * log10`` here (the power formula)
is the classic way to be 3 dB wrong on every gain stage in the program.

LUFS and dBTP are both dB scales, so moving between them is arithmetic and belongs here.
K-weighting and true-peak oversampling are the *meter's* job, not a unit conversion's:
``lufs_gain_db`` takes two already-measured loudness numbers and reports how far apart
they are. It returns the same answer for a signal the meter measured wrongly, and it
cannot detect that — which is why the meter is a separate, testable thing.

Everything is float in, float out. Bad input raises ``ValueError`` rather than returning
a quiet nan: a nan propagates through a mix until a limiter divides by it.
"""

from __future__ import annotations

import math

__all__ = [
    "ratio_to_cents",
    "cents_to_ratio",
    "db_to_gain",
    "gain_to_db",
    "bpm_ratio",
    "bpm_cents",
    "octave_fold",
    "lufs_gain_db",
    "lufs_gain",
    "true_peak_trim_db",
]

_CENTS_PER_OCTAVE = 1200.0


def ratio_to_cents(ratio: float) -> float:
    """Frequency/tempo ratio to cents. ``ratio_to_cents(2.0) == 1200.0`` exactly."""
    if not ratio > 0.0:
        raise ValueError(f"ratio must be > 0, got {ratio!r}")
    return _CENTS_PER_OCTAVE * math.log2(ratio)


def cents_to_ratio(cents: float) -> float:
    """Cents to ratio. Inverse of :func:`ratio_to_cents` over the whole positive range."""
    return 2.0 ** (cents / _CENTS_PER_OCTAVE)


def db_to_gain(db: float) -> float:
    """Amplitude dB to linear gain. ``db_to_gain(0) == 1.0``, ``db_to_gain(6.0206) ~ 2``."""
    return 10.0 ** (db / 20.0)


def gain_to_db(gain: float) -> float:
    """Linear amplitude gain to dB. ``gain_to_db(0)`` is ``-inf``: silence has no level."""
    if gain < 0.0:
        raise ValueError(f"gain must be >= 0, got {gain!r}")
    if gain == 0.0:
        return -math.inf
    return 20.0 * math.log10(gain)


def bpm_ratio(a: float, b: float) -> float:
    """How many times faster ``a`` is than ``b``: ``bpm_ratio(128, 64) == 2.0``.

    The factor that, applied to ``b``, lands on ``a`` — so ``b * bpm_ratio(a, b) == a``.
    Stated explicitly because "ratio of two tempos" has two defensible conventions and a
    mix that picks the wrong one runs at double speed.
    """
    if not b > 0.0:
        raise ValueError(f"bpm must be > 0, got {b!r}")
    return a / b


def bpm_cents(a: float, b: float) -> float:
    """Signed distance from tempo ``b`` to tempo ``a`` in cents. Positive means faster."""
    return ratio_to_cents(bpm_ratio(a, b))


def octave_fold(bpm: float, lo: float = 70.0, hi: float = 190.0) -> float:
    """Fold a tempo into ``[lo, hi)`` by octaves: the meter is unchanged, the count is.

    A detector that locks onto the half-note reports 64 BPM for a 128 BPM track. Both are
    the same music, so folding is the correct fix — but it is only correct *because* the
    fold is exactly a factor of two, which keeps every ratio to the original intact.

    Same arithmetic as ``djset/analyze/tempo.py:_fold``; the defaults match
    ``TempoAnalyzer.params`` (min_bpm 70, max_bpm 190).
    """
    if not bpm > 0.0:
        raise ValueError(f"bpm must be > 0, got {bpm!r}")
    if not lo > 0.0:
        raise ValueError(f"lo must be > 0, got {lo!r}")
    if not hi > lo:
        raise ValueError(f"hi must be > lo, got lo={lo!r} hi={hi!r}")
    while bpm < lo:
        bpm *= 2.0
    while bpm >= hi:
        bpm /= 2.0
    return bpm


def lufs_gain_db(target_lufs: float, measured_lufs: float) -> float:
    """dB to add to move ``measured_lufs`` to ``target_lufs``. Negative means cut.

    ``lufs_gain_db(-9.0, -11.0) == 2.0``: two dB of gain takes a -11 LUFS master to -9.

    Both arguments are *already measured* loudness values from a BS.1770 meter. This
    function does no weighting and no gating; if the meter was wrong, this is wrong by
    exactly the same amount, and quietly.
    """
    return target_lufs - measured_lufs


def lufs_gain(target_lufs: float, measured_lufs: float) -> float:
    """Linear amplitude gain to move ``measured_lufs`` to ``target_lufs``."""
    return db_to_gain(lufs_gain_db(target_lufs, measured_lufs))


def true_peak_trim_db(measured_dbtp: float, ceiling_dbtp: float = -1.0) -> float:
    """dB to apply to bring ``measured_dbtp`` down to ``ceiling_dbtp``.

    Negative when a trim is needed, zero or positive when the render already fits.
    ``true_peak_trim_db(0.17, -1.0) == -1.17`` — the +0.17 dBTP render that shipped once
    and must not ship again. Callers normally use ``min(0.0, ...)`` so a render that is
    already under the ceiling is never boosted into it.
    """
    return ceiling_dbtp - measured_dbtp
