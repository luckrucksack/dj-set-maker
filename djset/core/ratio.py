"""Tempo-ratio search: is this pair a clean 3:2, or just vaguely near one?

The question the module answers
-------------------------------
Two tracks at 128.0 and 85.33 BPM are not "1.5x apart" in any useful sense — 128/85.33
is 1.5000586, which is 3:2 to within a tenth of a cent. Two tracks at 120 and 82 are
0.68333, which is 2:3 to within 43 cents: close enough that a DJ would call it "a third
down" and close enough that the beat grid cannot rule it out, but far outside what a
musical ratio means. Those are different claims and a caller must be able to tell them
apart. That distinction is the whole point of this module.

The two errors, kept separate
-----------------------------
A match is judged against **two** tolerances, never one:

* ``musical_tolerance_cents`` — how far off a ratio can be and still *be* that ratio as
  music. A few cents. Beyond this the ratio is a coincidence of two numbers.
* ``measurement_cents`` — how far off a stored BPM can be because of how it was measured.
  This one is not small. ``beat_this`` places beats on a 50 Hz frame grid, so a beat
  period is quantised to 20 ms; at 128 BPM that is one 20 ms step on a 469 ms beat, or
  **72 cents**. Any 3:2 claim built from stored BPMs is therefore a claim with a
  tolerance of tens of cents, whether or not the caller knows it.

So :func:`search` returns an ``evidence`` verdict on the best candidate:

``musical``
    inside ``musical_tolerance_cents``. Say "3:2" and mean it.
``measurement``
    outside musical tolerance but inside the measurement band. The stored numbers cannot
    distinguish this from a clean ratio. Say "consistent with 3:2, at the limit of what
    the grid can resolve" — not "3:2".
``none``
    outside both. Whatever the two tempos are, they are not on that ratio.

Passing ``measurement_cents=None`` (the default) disables the middle verdict rather than
guessing a band. Guessing a band is how a sloppy match gets promoted to a clean one:
too wide a band and every coincidence reads as indistinguishable, too narrow and every
real ratio reads as rejected. The band is a property of the analyser that produced the
number, so the analyser's caller supplies it — :func:`stored_bpm_band_cents` derives it
from the grid and the span, which is the only honest way to get one.

The ratios
----------
Just intonation intervals up to two octaves: 1:1, 5:4, 4:3, 3:2, 7:4, 2:1, 5:2, 3:1,
4:1. These are the ratios a DJ actually lands on — double/half time, the perfect fourth
and fifth, the major third, the harmonic seventh that makes a 7:4 mashup sit, and the
3x/4x stretch moves. Not a general interval table: a search over all 12-TET semitones
would match anything within 50 cents and therefore distinguish nothing.

Both directions are searched. A ratio of 2:3 is the same musical relationship as 3:2
seen downward, so ``search(100, 150)`` reports ``2:3`` rather than a distant ``1:1``.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

from .units import bpm_ratio, ratio_to_cents

__all__ = [
    "MUSICAL_RATIOS",
    "MUSICAL",
    "MEASUREMENT",
    "NO_EVIDENCE",
    "RatioMatch",
    "RatioSearch",
    "search",
    "best_ratio",
    "candidates",
    "grid_resolution_cents",
    "stored_bpm_band_cents",
]

#: Numerator, denominator. Ascending, all > 1 except unison.
MUSICAL_RATIOS: tuple[tuple[int, int], ...] = (
    (1, 1),
    (5, 4),
    (4, 3),
    (3, 2),
    (7, 4),
    (2, 1),
    (5, 2),
    (3, 1),
    (4, 1),
)

MUSICAL = "musical"
MEASUREMENT = "measurement"
NO_EVIDENCE = "none"

_DEFAULT_MUSICAL_TOLERANCE_CENTS = 5.0


@dataclass(frozen=True, slots=True)
class RatioMatch:
    """One candidate ratio scored against an observed tempo ratio."""

    label: str
    numerator: int
    denominator: int
    ratio: float
    cents: float
    error_cents: float
    abs_error_cents: float
    evidence: str

    def __str__(self) -> str:
        return f"{self.label} ({self.error_cents:+.2f} cents, {self.evidence})"


@dataclass(frozen=True, slots=True)
class RatioSearch:
    """The result of :func:`search`: best, runner-up, and how much daylight between them."""

    bpm_a: float
    bpm_b: float
    observed_ratio: float
    observed_cents: float
    best: RatioMatch
    runner_up: RatioMatch
    margin_cents: float
    musical_tolerance_cents: float
    measurement_cents: float | None

    @property
    def evidence(self) -> str:
        return self.best.evidence

    @property
    def is_musical(self) -> bool:
        """True only when the best fit is inside musical tolerance — the strong claim."""
        return self.best.evidence == MUSICAL


def candidates(
    ratios: tuple[tuple[int, int], ...] = MUSICAL_RATIOS,
) -> list[RatioMatch]:
    """Every candidate ratio in both directions, with its exact cent value.

    Cent values come from :func:`djset.core.units.ratio_to_cents` on the exact ratio, not
    from a table of rounded constants — a rounded table is how 3:2 becomes 702.0 and
    quietly costs a fifth of a cent at every use.
    """
    out: list[RatioMatch] = []
    for num, den in ratios:
        pairs = [(num, den)]
        if num != den:
            pairs.append((den, num))
        for n, d in pairs:
            ratio = n / d
            cents = ratio_to_cents(ratio)
            out.append(
                RatioMatch(
                    label=f"{n}:{d}",
                    numerator=n,
                    denominator=d,
                    ratio=ratio,
                    cents=cents,
                    error_cents=0.0,
                    abs_error_cents=0.0,
                    evidence=NO_EVIDENCE,
                )
            )
    return out


def _classify(abs_error_cents: float, musical: float, measurement: float | None) -> str:
    if abs_error_cents <= musical:
        return MUSICAL
    if measurement is not None and abs_error_cents <= measurement:
        return MEASUREMENT
    return NO_EVIDENCE


def search(
    bpm_a: float,
    bpm_b: float,
    *,
    musical_tolerance_cents: float = _DEFAULT_MUSICAL_TOLERANCE_CENTS,
    measurement_cents: float | None = None,
    ratios: tuple[tuple[int, int], ...] = MUSICAL_RATIOS,
) -> RatioSearch:
    """Find the simple ratio that best explains ``bpm_a / bpm_b``.

    The ratio is the same one :func:`djset.core.units.bpm_ratio` reports — ``a`` measured
    in units of ``b`` — so ``search(120, 80)`` and ``bpm_ratio(120, 80)`` agree that the
    pair is 3:2. Two functions taking the same two tempos in the same order and answering
    with reciprocal numbers is a bug waiting for a caller to hit it.

    ``error_cents`` is signed ``observed - nominal``: positive means ``a`` is faster than
    the ratio predicts, i.e. the pair sits sharp of it.

    ``margin_cents`` is how much worse the runner-up is. A large margin means the answer
    is not in doubt; a small one means two ratios fit nearly equally well and the caller
    should not present either as fact.
    """
    if not bpm_a > 0.0 or not bpm_b > 0.0:
        raise ValueError(f"bpms must be > 0, got {bpm_a!r}, {bpm_b!r}")
    if musical_tolerance_cents < 0.0:
        raise ValueError(f"musical_tolerance_cents must be >= 0, got {musical_tolerance_cents!r}")
    if measurement_cents is not None and measurement_cents < 0.0:
        raise ValueError(f"measurement_cents must be >= 0, got {measurement_cents!r}")

    observed_ratio = bpm_ratio(bpm_a, bpm_b)
    observed_cents = ratio_to_cents(observed_ratio)

    scored: list[RatioMatch] = []
    for candidate in candidates(ratios):
        error = observed_cents - candidate.cents
        abs_error = abs(error)
        scored.append(
            RatioMatch(
                label=candidate.label,
                numerator=candidate.numerator,
                denominator=candidate.denominator,
                ratio=candidate.ratio,
                cents=candidate.cents,
                error_cents=error,
                abs_error_cents=abs_error,
                evidence=_classify(abs_error, musical_tolerance_cents, measurement_cents),
            )
        )

    # Sort on the label as the tie-break so the result never depends on dict ordering.
    scored.sort(key=lambda m: (m.abs_error_cents, m.label))
    if len(scored) < 2:
        raise ValueError("need at least two candidate ratios to report a margin")
    best, runner_up = scored[0], scored[1]

    return RatioSearch(
        bpm_a=bpm_a,
        bpm_b=bpm_b,
        observed_ratio=observed_ratio,
        observed_cents=observed_cents,
        best=best,
        runner_up=runner_up,
        margin_cents=runner_up.abs_error_cents - best.abs_error_cents,
        musical_tolerance_cents=musical_tolerance_cents,
        measurement_cents=measurement_cents,
    )


def best_ratio(
    bpm_a: float,
    bpm_b: float,
    *,
    musical_tolerance_cents: float = _DEFAULT_MUSICAL_TOLERANCE_CENTS,
    measurement_cents: float | None = None,
    ratios: tuple[tuple[int, int], ...] = MUSICAL_RATIOS,
) -> RatioMatch:
    """Just the winning match, when the caller does not care about the runner-up."""
    return search(
        bpm_a,
        bpm_b,
        musical_tolerance_cents=musical_tolerance_cents,
        measurement_cents=measurement_cents,
        ratios=ratios,
    ).best


def grid_resolution_cents(bpm: float, grid_s: float = 0.02, beats: int = 1) -> float:
    """How coarsely a grid-quantised beat period pins down ``bpm``, in cents.

    A period refined over ``beats`` intervals has one grid step of absolute error spread
    over the whole span, so the relative error — and the cent error — shrinks as the span
    grows::

        1200 * log2(1 + grid_s / (beats * 60/bpm))

    ``beats=1`` reproduces ``djset/mcp/engine.py:_resolution_cents`` exactly, which is
    the single-interval worst case. Pass the span the analyser actually refined over
    (``TempoAnalyzer`` refines over a gapless run of beats); passing 1 for a 64-beat run
    overstates the band by 64x and would make every coincidence look indistinguishable.
    """
    if not bpm > 0.0:
        raise ValueError(f"bpm must be > 0, got {bpm!r}")
    if not grid_s > 0.0:
        raise ValueError(f"grid_s must be > 0, got {grid_s!r}")
    if beats < 1:
        raise ValueError(f"beats must be >= 1, got {beats!r}")
    period_s = 60.0 / bpm
    return 1200.0 * math.log2(1.0 + grid_s / (beats * period_s))


def stored_bpm_band_cents(
    bpm_a: float,
    bpm_b: float,
    *,
    grid_s: float = 0.02,
    beats_a: int = 1,
    beats_b: int = 1,
    beats: int | None = None,
) -> float:
    """Combined cent band on the *ratio* of two grid-quantised tempos.

    Relative errors add when you divide, so the bands add in cents: a 72-cent band on
    each tempo is a 144-cent band on their ratio. Feed the result straight into
    :func:`search` as ``measurement_cents``.

    ``beats`` is shorthand for "both spans are the same" and overrides ``beats_a`` /
    ``beats_b``; it exists because that is what every caller reaches for first.

    This is the honest alternative to a hand-picked constant, and it makes the caller
    state the span it actually measured.
    """
    if beats is not None:
        beats_a = beats_b = beats
    return grid_resolution_cents(bpm_a, grid_s=grid_s, beats=beats_a) + grid_resolution_cents(
        bpm_b, grid_s=grid_s, beats=beats_b
    )
