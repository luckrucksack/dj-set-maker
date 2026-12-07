"""Unit tests for djset.core.units — the scalar conversion layer.

Every constant in here was computed, not recalled: each expected value below is
``1200 * log2(ratio)`` or ``20 * log10(gain)`` evaluated at full float precision and pasted
in. If a constant ever needs changing, it has to be re-derived the same way.
"""

from __future__ import annotations

import math

import pytest

from djset.core.labels import pair_label
from djset.core.units import (
    bpm_cents,
    bpm_ratio,
    cents_to_ratio,
    db_to_gain,
    gain_to_db,
    lufs_gain,
    lufs_gain_db,
    octave_fold,
    ratio_to_cents,
    true_peak_trim_db,
)

# ratio -> cents, each computed as 1200*log2(ratio) at full precision.
MEASURED_CENTS = [
    (1.0, 0.0),
    (5 / 4, 386.3137138648348),
    (4 / 3, 498.0449991346125),
    (3 / 2, 701.9550008653874),
    (7 / 4, 968.8259064691249),
    (2.0, 1200.0),
    (5 / 2, 1586.3137138648349),
    (3.0, 1901.9550008653873),
    (4.0, 2400.0),
]


@pytest.mark.parametrize("ratio,expected", MEASURED_CENTS)
def test_ratio_to_cents_matches_measured_value(ratio: float, expected: float) -> None:
    assert ratio_to_cents(ratio) == pytest.approx(expected, abs=1e-9)


def test_octave_is_exactly_twelve_hundred_cents() -> None:
    # Exact, not approx: log2(2.0) is 1.0 in IEEE754, so this must be bit-identical.
    assert ratio_to_cents(2.0) == 1200.0
    assert ratio_to_cents(1.0) == 0.0
    assert ratio_to_cents(4.0) == 2400.0


def test_ratio_and_cents_round_trip() -> None:
    """Property: cents_to_ratio inverts ratio_to_cents across the useful range."""
    for i in range(2001):
        ratio = 0.25 * (16.0 ** (i / 2000))  # 0.25 .. 4.0, log-spaced
        assert cents_to_ratio(ratio_to_cents(ratio)) == pytest.approx(ratio, rel=1e-12)


def test_cents_to_ratio_round_trip_from_cents() -> None:
    for cents in range(-2400, 2401, 7):
        assert ratio_to_cents(cents_to_ratio(float(cents))) == pytest.approx(
            float(cents), abs=1e-9
        )


@pytest.mark.parametrize("bad", [0.0, -1.0, -0.001])
def test_ratio_to_cents_rejects_non_positive(bad: float) -> None:
    with pytest.raises(ValueError):
        ratio_to_cents(bad)


def test_db_to_gain_known_values() -> None:
    assert db_to_gain(0.0) == 1.0
    assert db_to_gain(6.020599913279624) == pytest.approx(2.0, rel=1e-12)
    assert db_to_gain(-6.020599913279624) == pytest.approx(0.5, rel=1e-12)
    assert db_to_gain(-6.0) == pytest.approx(0.5011872336272722, rel=1e-15)


def test_gain_to_db_uses_amplitude_not_power() -> None:
    # 2x amplitude is 6.0206 dB. If this ever reads 3.0103 the power formula crept in.
    assert gain_to_db(2.0) == pytest.approx(6.020599913279624, rel=1e-15)
    assert gain_to_db(1.0) == 0.0
    assert gain_to_db(0.0) == -math.inf


def test_gain_and_db_round_trip() -> None:
    for i in range(-600, 121, 1):
        db = i / 10.0
        assert gain_to_db(db_to_gain(db)) == pytest.approx(db, abs=1e-12)


def test_gain_to_db_rejects_negative() -> None:
    with pytest.raises(ValueError):
        gain_to_db(-0.5)


def test_bpm_ratio_is_the_factor_applied_to_b() -> None:
    assert bpm_ratio(128.0, 64.0) == 2.0
    assert bpm_ratio(120.0, 80.0) == 1.5
    # 128 vs 85.33 is 3:2 to within a tenth of a cent — the case core/ratio.py exists for.
    assert bpm_ratio(128.0, 85.33) == pytest.approx(1.500058596038908, rel=1e-15)
    assert 85.33 * bpm_ratio(128.0, 85.33) == pytest.approx(128.0, rel=1e-15)


def test_bpm_cents_is_signed_and_matches_the_ratio() -> None:
    assert bpm_cents(120.0, 80.0) == pytest.approx(701.9550008653874, abs=1e-9)
    assert bpm_cents(80.0, 120.0) == pytest.approx(-701.9550008653874, abs=1e-9)
    assert bpm_cents(120.0, 120.0) == 0.0


def test_bpm_ratio_rejects_zero_tempo() -> None:
    with pytest.raises(ValueError):
        bpm_ratio(120.0, 0.0)


@pytest.mark.parametrize(
    "bpm,expected",
    [
        (60.0, 120.0),  # folded up one octave
        (64.0, 128.0),
        (70.0, 70.0),  # already in [lo, hi)
        (100.0, 100.0),
        (189.9, 189.9),
        (190.0, 95.0),  # hi is exclusive, same as tempo._fold
        (200.0, 100.0),
        (380.0, 95.0),  # two folds
    ],
)
def test_octave_fold(bpm: float, expected: float) -> None:
    assert octave_fold(bpm) == pytest.approx(expected, rel=1e-12)


def test_octave_fold_preserves_ratio_class() -> None:
    """Folding both tempos by two must not change which ratio they sit on."""
    folded = bpm_cents(octave_fold(64.0), octave_fold(42.665))
    assert folded == pytest.approx(bpm_cents(128.0, 85.33), abs=1e-9)


@pytest.mark.parametrize(
    "bpm,lo,hi",
    [(0.0, 70.0, 190.0), (-128.0, 70.0, 190.0), (128.0, 0.0, 190.0), (128.0, 190.0, 70.0)],
)
def test_octave_fold_rejects_bad_bounds(bpm: float, lo: float, hi: float) -> None:
    with pytest.raises(ValueError):
        octave_fold(bpm, lo, hi)


def test_lufs_gain_is_a_db_difference() -> None:
    assert lufs_gain_db(-9.0, -11.0) == 2.0
    assert lufs_gain_db(-11.0, -9.0) == -2.0
    assert lufs_gain_db(-14.0, -14.0) == 0.0
    assert lufs_gain(-9.0, -11.0) == pytest.approx(1.2589254117941673, rel=1e-15)


def test_true_peak_trim() -> None:
    # The +0.17 dBTP render that shipped once, against the -1.00 dBTP ceiling.
    assert true_peak_trim_db(0.17, -1.0) == pytest.approx(-1.17, abs=1e-12)
    assert true_peak_trim_db(-1.0, -1.0) == 0.0
    assert true_peak_trim_db(-3.0, -1.0) == pytest.approx(2.0, abs=1e-12)


def test_pair_label_uses_vs() -> None:
    assert pair_label("Barracuda", "One of These Days") == "Barracuda vs. One of These Days"
    assert pair_label("  Barracuda  ", " One of These Days ") == (
        "Barracuda vs. One of These Days"
    )
    # Never "over", never a bare slash, never an arrow: the standard is one string.
    label = pair_label("A", "B")
    assert " over " not in label and "/" not in label and "->" not in label


@pytest.mark.parametrize("lead,bed", [("", "B"), ("A", ""), ("   ", "B")])
def test_pair_label_rejects_empty_sides(lead: str, bed: str) -> None:
    with pytest.raises(ValueError):
        pair_label(lead, bed)
