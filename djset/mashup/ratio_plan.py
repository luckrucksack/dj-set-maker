"""Planning an integer-ratio render: which ratio, and how much of it is actually measured.

`MashupSpec.bed_ratio` has been honoured by the renderer since it was written, and all
twenty-two renders so far are 1:1 because nothing ever set it. This module is the caller.

What a ratio render is
----------------------
At `p:q` (bed:lead) the two grids coincide every `q` lead beats and every `p` bed beats.
Between coincidences the rhythms interlock and separate. Nothing is stretched: both records
play at their own tempo, which is the point — a 5:4 render has no phase-vocoder artefacts on
either side, where a 1:1 lock on the same pair would stretch one of them by a fifth.

Two things this module refuses to hide
--------------------------------------
1. A ratio claim built from stored BPMs is a hypothesis, not a verdict. The beat grid is
   quantised to 20 ms, which at 128 BPM is 72 cents, so two numbers that divide to 0.04 cents
   can still be 40 cents apart in reality. `evidence` carries that: `musical` means inside
   the musical tolerance, `measurement` means the grid cannot tell, `none` means it is not
   that ratio. Only `musical` is a ratio worth rendering, and `require_musical` enforces it.
2. Neither record being stretched is a claim about the *render*, not about the arithmetic,
   so `bed_stretch_cents` is computed from the target the renderer will actually use. A plan
   whose stretch is large is a 1:1 render wearing a ratio's name.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

from djset.core.ratio import search

__all__ = ["RatioPlan", "plan_ratio"]

_DEFAULT_MUSICAL_TOLERANCE_CENTS = 5.0


@dataclass(frozen=True, slots=True)
class RatioPlan:
    """A ratio that has been chosen for a pair, with its measured evidence attached."""

    label: str  # "5:4", lead:bed
    bed_ratio: tuple[int, int]  # (bed, lead) -- the form MashupSpec takes
    error_cents: float  # signed, observed - nominal
    evidence: str  # musical | measurement | none
    margin_cents: float  # how much worse the runner-up is
    lead_bpm: float
    bed_bpm: float
    bed_target_bpm: float  # what the renderer will stretch the bed to
    bed_stretch_cents: float  # and how far that is from the bed's own tempo
    coincidence_s: float | None  # one full lattice coincidence, in seconds

    @property
    def is_unison(self) -> bool:
        return self.bed_ratio == (1, 1)


def plan_ratio(
    lead_bpm: float,
    bed_bpm: float,
    *,
    master_bpm: float | None = None,
    musical_tolerance_cents: float = _DEFAULT_MUSICAL_TOLERANCE_CENTS,
    measurement_cents: float | None = None,
    require_musical: bool = True,
) -> RatioPlan:
    """Choose the simple ratio that explains this pair, in the form the renderer takes.

    `master_bpm` defaults to the lead's tempo, which is what the builder does when a spec
    leaves it unset. `coincidence_s` is measured in master beats, so it stays right when a
    caller pins the master tempo somewhere other than the lead's.

    Raises `ValueError` when `require_musical` is set and the best ratio is not inside the
    musical tolerance. A ratio the grid cannot resolve is a hypothesis; rendering it under a
    ratio's name would launder that hypothesis into a measurement.
    """
    if not lead_bpm > 0.0 or not bed_bpm > 0.0:
        raise ValueError(f"bpms must be > 0, got {lead_bpm!r}, {bed_bpm!r}")

    found = search(
        lead_bpm,
        bed_bpm,
        musical_tolerance_cents=musical_tolerance_cents,
        measurement_cents=measurement_cents,
    )
    best = found.best
    if require_musical and best.evidence != "musical":
        raise ValueError(
            f"{lead_bpm:.3f} x {bed_bpm:.3f} is not a musical ratio: best is {best.label} "
            f"at {best.error_cents:+.2f} cents ({best.evidence}); runner-up "
            f"{found.runner_up.label} at {found.runner_up.error_cents:+.2f}"
        )

    master = float(master_bpm or lead_bpm)
    # search() answers lead:bed, so the spec's (bed, lead) is the reciprocal.
    bed_ratio = (best.denominator, best.numerator)
    bed_target = master * bed_ratio[0] / bed_ratio[1]
    coincidence = best.numerator * 60.0 / master

    return RatioPlan(
        label=best.label,
        bed_ratio=bed_ratio,
        error_cents=best.error_cents,
        evidence=best.evidence,
        margin_cents=found.margin_cents,
        lead_bpm=float(lead_bpm),
        bed_bpm=float(bed_bpm),
        bed_target_bpm=bed_target,
        bed_stretch_cents=1200.0 * math.log2(bed_target / float(bed_bpm)),
        coincidence_s=coincidence,
    )
