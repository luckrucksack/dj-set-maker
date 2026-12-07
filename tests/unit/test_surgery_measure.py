"""The measurement layer, tested against known contamination.

The central claim of :mod:`djset.surgery.measure` is that the complex two-reference fit
recovers a bleed level to within a fraction of a dB. That is checkable exactly: build
``target = wanted + g·unwanted`` and the answer is ``20·log10(g)``. Anything that fails
this test cannot produce a ship number.
"""

from __future__ import annotations

import numpy as np
import pytest

from djset.surgery.measure import (
    HarmBudget,
    band_bleed_db,
    bleed_db,
    evaluate,
    level_delta_db,
    removed_db,
    spectral_delta_db,
)
from djset.surgery.spectral import StftConfig


def _musiclike(n: int, seed: int, channels: int = 2) -> np.ndarray:
    """Broadband noise plus partials that depend on ``seed``.

    The seed-dependence is load-bearing, not cosmetic. A two-reference fit needs the two
    references to be spectrally *distinguishable*; when both carry the same partials the
    2×2 system is nearly singular and the bleed estimate is garbage no matter how good the
    estimator is. Two real songs differ this way and two identical test tones do not —
    an earlier version of this fixture used fixed partials and made a correct estimator
    look broken.
    """
    rng = np.random.default_rng(seed)
    t = np.arange(n, dtype=np.float64) / 44100.0
    x = rng.standard_normal((n, channels)) * 0.05
    base = 110.0 * (1.0 + 0.37 * (seed % 7))
    for k, f in enumerate((base, base * 3.1, base * 8.3, base * 17.0)):
        x += (0.2 / (k + 1)) * np.sin(2 * np.pi * f * t)[:, None]
    return x.astype(np.float32)


def test_bleed_db_recovers_a_known_gain() -> None:
    cfg = StftConfig()
    wanted = _musiclike(44100, seed=1)
    unwanted = _musiclike(44100, seed=2)
    for g in (0.05, 0.12, 0.25):
        target = wanted + g * unwanted
        measured = bleed_db(target, wanted, g * unwanted, cfg=cfg)
        expected = 20.0 * np.log10(g)
        assert abs(measured - expected) < 1.0, (
            f"g={g}: measured {measured:.2f} dB, expected {expected:.2f} dB"
        )


def test_bleed_db_is_monotone_in_contamination() -> None:
    cfg = StftConfig()
    wanted = _musiclike(22050, seed=3)
    unwanted = _musiclike(22050, seed=4)
    levels = [bleed_db(wanted + g * unwanted, wanted, g * unwanted, cfg=cfg) for g in (0.02, 0.1, 0.4)]
    assert levels[0] < levels[1] < levels[2]


def test_clean_target_reads_at_the_floor() -> None:
    cfg = StftConfig()
    wanted = _musiclike(22050, seed=5)
    unwanted = _musiclike(22050, seed=6)
    # No contamination at all: the fit has nothing to explain and must say so.
    assert bleed_db(wanted, wanted, unwanted, cfg=cfg) < -20.0


def test_band_bleed_returns_one_number_per_band() -> None:
    cfg = StftConfig()
    wanted = _musiclike(22050, seed=7)
    unwanted = _musiclike(22050, seed=8)
    bands = band_bleed_db(wanted + 0.1 * unwanted, wanted, 0.1 * unwanted, cfg=cfg, n_bands=12)
    assert len(bands) == 12
    assert all(b <= 0.0 for b in bands)


def test_level_and_removed_are_exact_on_a_scalar_gain() -> None:
    x = _musiclike(10000, seed=9)
    assert abs(level_delta_db(0.5 * x, x) - (-6.02)) < 0.01
    # Removing half the amplitude leaves a difference of the same size.
    assert abs(removed_db(0.5 * x, x) - (-6.02)) < 0.01


def test_spectral_delta_is_zero_for_an_identical_signal() -> None:
    x = _musiclike(10000, seed=10)
    deltas = spectral_delta_db(x, x, n_bands=8)
    assert max(abs(d) for d in deltas) < 0.01


def test_spectral_delta_is_per_band_not_one_number_repeated() -> None:
    """The profile has to separate a selective removal from a broadband one. Summing the whole
    array before the log collapsed every band to the same value, which made the function unable
    to answer the only question it is asked."""
    sr, n = 44100, 44100
    t = np.arange(n) / sr
    low = 0.5 * np.sin(2 * np.pi * 200.0 * t)
    high = 0.5 * np.sin(2 * np.pi * 8000.0 * t)
    deltas = spectral_delta_db(low + 0.1 * high, low + high, n_bands=8)
    assert abs(deltas[0]) < 1.5          # the band that did not move
    assert deltas[-1] < -15.0            # the band that lost 20 dB
    assert len({round(d, 1) for d in deltas}) > 2


def test_evaluate_reports_bleed_only_when_ground_truth_is_given() -> None:
    wanted = _musiclike(10000, seed=11)
    unwanted = _musiclike(10000, seed=12)
    without = evaluate(wanted, wanted)
    assert without.bleed_db is None
    with_truth = evaluate(wanted + 0.1 * unwanted, wanted, true_wanted=wanted, true_unwanted=0.1 * unwanted)
    assert with_truth.bleed_db is not None


def test_harm_budget_passes_a_no_op() -> None:
    x = _musiclike(20000, seed=13)
    unwanted = _musiclike(20000, seed=14)
    assert HarmBudget().violations(x, x, unwanted) == ()


def test_harm_budget_catches_a_gutted_stem() -> None:
    """The blondie-tide case: a rung that cut −14 dB for +3 dB of bleed must not pass."""
    x = _musiclike(20000, seed=15)
    unwanted = _musiclike(20000, seed=16)
    gutted = 0.2 * x
    problems = HarmBudget().violations(gutted, x, unwanted)
    assert any("total level" in p for p in problems), problems


def test_harm_budget_protects_bands_the_unwanted_does_not_occupy() -> None:
    """A quiet reference in a band means any loss there is damage, not cleaning."""
    x = _musiclike(20000, seed=17)
    # Unwanted lives in the mids only; the bass of the wanted stem must survive untouched.
    unwanted = np.zeros_like(x)
    unwanted[:, :] = 1e-6
    after = x.copy()
    after[:, :] *= 0.25  # broad damage everywhere, including where the reference is absent
    problems = HarmBudget().violations(after, x, unwanted)
    assert problems, "a quartered stem against a near-silent reference must trip the budget"


def test_harm_budget_thresholds_are_dials() -> None:
    """Raising a dial must let through what the default refused — no 'always' behaviour."""
    x = _musiclike(20000, seed=18)
    unwanted = _musiclike(20000, seed=19)
    gutted = 0.3 * x
    strict = HarmBudget(max_total_loss_db=1.0)
    loose = HarmBudget(max_total_loss_db=20.0)
    assert strict.violations(gutted, x, unwanted)
    assert not any("total level" in p for p in loose.violations(gutted, x, unwanted))


def test_removal_depth_is_per_operation_not_cumulative() -> None:
    """Removal depth guards the cut being made now, not the sum of every cut.

    Measured on the mechanism bench: reading removal against the original rejected a
    multi-rung path that took 18 dB of bleed for 0.07 dB of level — the exact trade the
    ladder exists to make — and six cases lost up to 7.5 dB of suppression for 0.01 dB of
    damage relief before the two clocks were separated.
    """
    original = _musiclike(20000, seed=20)
    unwanted = _musiclike(20000, seed=21)
    # The contaminant must *dominate* the bands it is removed from, or removing it barely
    # moves them: at equal power the band is only ~38 % unwanted, so dropping the unwanted
    # part changes the band by ~2 dB and the depth guard has nothing to catch.
    contaminated = 0.05 * original + 1.00 * unwanted
    nearly_clean = 0.05 * original + 0.06 * unwanted  # an earlier rung already took ~24 dB
    step = 0.05 * original + 0.05 * unwanted  # this rung takes ~1.6 dB more
    budget = HarmBudget()

    cumulative = budget.violations(step, contaminated, unwanted)
    assert any("removed" in p for p in cumulative), (
        f"against the original, a ~26 dB removal must trip the depth guard: {cumulative}"
    )

    per_step = budget.violations(step, contaminated, unwanted, previous=nearly_clean)
    assert not any("removed" in p for p in per_step), (
        f"a 1.6 dB cut must not trip the depth guard: {per_step}"
    )


def test_level_harm_stays_cumulative_even_when_the_step_is_gentle() -> None:
    """A gentle step cannot excuse the stem being down 14 dB from where it started."""
    x = _musiclike(20000, seed=22)
    unwanted = _musiclike(20000, seed=23)
    gutted = 0.2 * x
    problems = HarmBudget().violations(gutted, x, unwanted, previous=gutted)
    assert any("total level" in p for p in problems), problems
