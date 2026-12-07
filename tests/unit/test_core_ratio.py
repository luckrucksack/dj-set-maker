"""Unit tests for djset.core.ratio — the tempo-ratio search and its two tolerances.

The point of the module is the distinction between *musical* error and *measurement*
error, so the tests are built around pairs that sit on either side of it:

    120 vs 80     exactly 3:2, 0.00 cents      -> musical
    128 vs 85.33  3:2, +0.068 cents            -> musical
    120 vs 82     3:2, -42.75 cents            -> measurement (outside musical, inside band)
    120 vs 100    5:4, -70.67 cents            -> none
"""

from __future__ import annotations

import pytest

from djset.core.ratio import (
    MEASUREMENT,
    MUSICAL,
    MUSICAL_RATIOS,
    NO_EVIDENCE,
    best_ratio,
    candidates,
    grid_resolution_cents,
    search,
    stored_bpm_band_cents,
)

# label -> cents, each computed as 1200*log2(num/den) at full precision.
MEASURED_CENTS = {
    "1:1": 0.0,
    "5:4": 386.3137138648348,
    "4:3": 498.0449991346125,
    "3:2": 701.9550008653874,
    "7:4": 968.8259064691249,
    "2:1": 1200.0,
    "5:2": 1586.3137138648349,
    "3:1": 1901.9550008653873,
    "4:1": 2400.0,
}


def test_ratio_table_cent_values() -> None:
    """The measured cent value of every ratio, both directions."""
    table = {m.label: m.cents for m in candidates()}
    for label, cents in MEASURED_CENTS.items():
        assert table[label] == pytest.approx(cents, abs=1e-9)
        num, den = (int(x) for x in label.split(":"))
        if num != den:
            assert table[f"{den}:{num}"] == pytest.approx(-cents, abs=1e-9)


def test_candidate_table_is_complete_and_unique() -> None:
    labels = [m.label for m in candidates()]
    assert len(labels) == 1 + 2 * (len(MUSICAL_RATIOS) - 1)  # unison has no reciprocal
    assert len(labels) == len(set(labels))
    assert set(MEASURED_CENTS) <= set(labels)


def test_clean_three_to_two() -> None:
    result = search(120.0, 80.0)
    assert result.best.label == "3:2"
    assert result.best.error_cents == pytest.approx(0.0, abs=1e-12)
    assert result.best.evidence == MUSICAL
    assert result.is_musical is True


def test_stored_tempos_that_are_three_to_two() -> None:
    """128 vs 85.33: the real pair from this project, 3:2 to within a tenth of a cent."""
    result = search(128.0, 85.33)
    assert result.best.label == "3:2"
    assert result.best.error_cents == pytest.approx(0.067627650903, abs=1e-9)
    assert result.best.evidence == MUSICAL


def test_vaguely_near_three_to_two_is_not_the_same_claim() -> None:
    """120 vs 82: 42.75 cents off 3:2. Inside the grid's band, outside musical tolerance."""
    loose = search(120.0, 82.0, measurement_cents=stored_bpm_band_cents(120.0, 82.0))
    assert loose.best.label == "3:2"
    assert loose.best.error_cents == pytest.approx(-42.74869167686575, abs=1e-9)
    assert loose.best.evidence == MEASUREMENT
    assert loose.is_musical is False

    # Same pair, no measurement band supplied: the honest answer is "no".
    strict = search(120.0, 82.0)
    assert strict.best.label == "3:2"
    assert strict.best.evidence == NO_EVIDENCE


def test_no_ratio_explains_120_versus_100() -> None:
    result = search(120.0, 100.0, measurement_cents=60.0)
    assert result.best.label == "5:4"
    assert result.best.error_cents == pytest.approx(-70.67242686428222, abs=1e-9)
    assert result.best.evidence == NO_EVIDENCE


def test_descending_ratios_are_named_downward() -> None:
    down = search(100.0, 150.0)
    assert down.best.label == "2:3"
    assert down.best.error_cents == pytest.approx(0.0, abs=1e-9)

    # 90 against 120 is 3:4 exactly, not "near 1:1".
    assert search(90.0, 120.0).best.label == "3:4"


def test_error_sign_is_observed_minus_nominal() -> None:
    # a slightly faster than the 3:2 prediction -> positive error.
    assert search(120.0, 79.5).best.error_cents > 0
    assert search(120.0, 80.5).best.error_cents < 0


def test_margin_at_unison() -> None:
    result = search(120.0, 120.0)
    assert result.best.label == "1:1"
    assert result.runner_up.label in ("4:5", "5:4")
    assert result.margin_cents == pytest.approx(386.3137138648348, abs=1e-9)


def test_best_never_loses_to_runner_up() -> None:
    """Property: the reported best is the closest candidate, and the margin is >= 0."""
    for a in (80.0, 100.0, 120.0, 128.0, 137.5, 174.0):
        for b in (64.0, 82.0, 85.33, 100.0, 128.0, 174.0, 200.0):
            result = search(a, b)
            assert result.best.abs_error_cents <= result.runner_up.abs_error_cents
            assert result.margin_cents >= 0.0


def test_margin_is_zero_when_two_ratios_fit_equally() -> None:
    # Exactly halfway between 1:1 and 5:4 in cents, so ``a`` is the faster of the two.
    bpm_b = 120.0 / 2.0 ** (193.15685693241784 / 1200.0)
    result = search(120.0, bpm_b)
    assert result.margin_cents == pytest.approx(0.0, abs=1e-9)
    assert {result.best.label, result.runner_up.label} == {"1:1", "5:4"}


def test_tolerance_controls_the_verdict() -> None:
    assert search(120.0, 82.0, musical_tolerance_cents=5.0).best.evidence == NO_EVIDENCE
    assert search(120.0, 82.0, musical_tolerance_cents=50.0).best.evidence == MUSICAL


def test_best_ratio_convenience_matches_search() -> None:
    assert best_ratio(128.0, 85.33) == search(128.0, 85.33).best


def test_search_is_deterministic() -> None:
    first, second = search(128.0, 85.33), search(128.0, 85.33)
    assert first == second


def test_grid_resolution_reproduces_the_engine_formula() -> None:
    # 120 BPM: period 0.5 s, one 20 ms step -> 1200*log2(1 + 0.02/0.5).
    assert grid_resolution_cents(120.0) == pytest.approx(67.90023403964102, abs=1e-9)
    # Same formula djset/mcp/engine.py:_resolution_cents uses, for 128 BPM.
    assert grid_resolution_cents(128.0) == pytest.approx(72.3336143089308, abs=1e-9)


def test_band_shrinks_with_the_span_the_period_was_refined_over() -> None:
    """A 64-beat run pins the period 64x finer than a single interval — the whole caveat."""
    one = grid_resolution_cents(120.0, beats=1)
    sixteen = grid_resolution_cents(120.0, beats=16)
    assert sixteen == pytest.approx(4.32268401623463, abs=1e-9)
    assert sixteen < one / 15


def test_stored_bpm_band_adds_both_tempos() -> None:
    assert stored_bpm_band_cents(120.0, 82.0) == pytest.approx(114.58546739749168, abs=1e-9)


def test_a_perfect_ratio_on_stored_values_is_still_uncertain() -> None:
    """The quantisation reality, stated as a test.

    192 against 128 is 3:2 with zero error on the stored numbers, but each stored tempo
    carries a band of tens of cents, so the *claim* is only as strong as the band.
    """
    result = search(192.0, 128.0)
    assert result.best.label == "3:2"
    assert result.best.error_cents == pytest.approx(0.0, abs=1e-12)
    band = stored_bpm_band_cents(192.0, 128.0)
    assert band > 100.0
    assert search(192.0, 128.0, measurement_cents=band).best.evidence == MUSICAL


@pytest.mark.parametrize("a,b", [(0.0, 120.0), (120.0, 0.0), (-1.0, 120.0)])
def test_search_rejects_non_positive_tempo(a: float, b: float) -> None:
    with pytest.raises(ValueError):
        search(a, b)


def test_search_rejects_negative_tolerances() -> None:
    with pytest.raises(ValueError):
        search(120.0, 80.0, musical_tolerance_cents=-1.0)
    with pytest.raises(ValueError):
        search(120.0, 80.0, measurement_cents=-1.0)


@pytest.mark.parametrize("bpm", [0.0, -128.0])
def test_grid_resolution_rejects_bad_input(bpm: float) -> None:
    with pytest.raises(ValueError):
        grid_resolution_cents(bpm)


def test_grid_resolution_rejects_bad_span() -> None:
    with pytest.raises(ValueError):
        grid_resolution_cents(120.0, beats=0)
    with pytest.raises(ValueError):
        grid_resolution_cents(120.0, grid_s=0.0)
