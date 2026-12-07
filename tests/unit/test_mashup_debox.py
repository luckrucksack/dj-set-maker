"""De-boxing measured on signals with known answers.

Every number in the module is a claim about a real record, so each one gets a synthetic case
where the right answer is arithmetic: a planted ghost at a known level, a tone outside the band
that must not move, a bed that is already clean.
"""

from __future__ import annotations

import numpy as np
import pytest

from djset.mashup.debox import (
    BAND_HI,
    BAND_LO,
    apply_carve,
    band_bleed,
    band_db,
    overlap_carve,
    stereo_correlation,
    subtract_ghost,
)

SR = 44100


def test_ghost_estimate_does_not_blow_up_at_the_file_edges() -> None:
    """A Hann window cannot see the first and last samples; dividing by that overlap is not a
    subtraction. Before the relative floor, a planted ghost came out at 12997x full scale in
    bursts at both boundaries, with correct audio either side -- so clipping hid it and the
    renders looked fine. The edge must stay inside the bed's own range."""
    rng = np.random.default_rng(3)
    n = SR * 2
    voc = 0.3 * rng.standard_normal(n)
    bed = 0.25 * rng.standard_normal(n) + 0.30 * voc  # a ghost worth subtracting
    out, _ = subtract_ghost(bed, voc, SR, strength=1.0, smooth=81)
    peak = float(np.abs(bed).max())
    assert np.abs(out[:64]).max() < 2.0 * peak
    assert np.abs(out[-64:]).max() < 2.0 * peak
    assert np.abs(out).max() < 3.0 * peak


def _noise(seed: int, n: int) -> np.ndarray:
    rng = np.random.default_rng(seed)
    return rng.standard_normal(n)


def _vocal(seed: int = 1, n: int = 65536) -> np.ndarray:
    """A voice-ish signal: a few harmonics with an amplitude envelope, plus breath noise."""
    t = np.arange(n) / SR
    env = 0.5 * (1.0 + np.sin(2 * np.pi * 0.7 * t))
    x = sum(np.sin(2 * np.pi * f * t) / (i + 1) for i, f in enumerate((220.0, 440.0, 660.0, 880.0)))
    return (0.4 * x * env + 0.05 * _noise(seed, n)).astype(np.float64)


def test_a_planted_ghost_is_found_and_removed():
    # 6 s, not 1.5 s: the estimator averages over ~1 s of frames, so a short file leaves the
    # window covering a third of the data and the margin reads low for want of evidence.
    n = 262144
    v = _vocal(1, n)
    bed = 0.30 * _noise(2, n) + 0.50 * v  # a 50 % copy of the voice over a quiet bed

    before = band_bleed(bed, v, SR)
    assert -10.0 < before.bleed_db < -2.0, before.bleed_db
    assert before.margin_db > 5.0, "the planted ghost must sit clearly above the chance floor"

    out, rep = subtract_ghost(bed, v, SR)
    assert rep["removed_db"] > 8.0, rep
    assert rep["bleed_after_db"] < rep["bleed_before_db"] - 8.0
    assert rep["bleed_after_db"] < -14.0, rep


def test_bins_outside_the_band_are_untouched():
    """The no-harm rule, as a number: a sub and a cymbal must not move at all."""
    n = 65536
    t = np.arange(n) / SR
    v = _vocal(3, n)
    sub = 0.30 * np.sin(2 * np.pi * 60.0 * t)
    air = 0.10 * np.sin(2 * np.pi * 10000.0 * t)
    bed = 0.3 * _noise(4, n) + 0.50 * v + sub + air

    out, _ = subtract_ghost(bed, v, SR)
    assert abs(band_db(out, SR, 40.0, 90.0) - band_db(bed, SR, 40.0, 90.0)) < 0.15
    assert abs(band_db(out, SR, 8000.0, 12000.0) - band_db(bed, SR, 8000.0, 12000.0)) < 0.15
    # and the band we did touch did move
    assert band_db(out, SR, BAND_LO, BAND_HI) < band_db(bed, SR, BAND_LO, BAND_HI) - 0.3


def test_an_unrelated_vocal_is_left_alone():
    n = 65536
    bed = 0.3 * _noise(5, n)
    v = _vocal(6, n)  # nothing to do with this bed
    before = band_bleed(bed, v, SR)
    assert before.margin_db <= 3.0
    assert before.is_clean


def test_subtraction_is_deterministic():
    n = 32768
    v = _vocal(7, n)
    bed = _noise(8, n) + 0.3 * v
    a, _ = subtract_ghost(bed, v, SR)
    b, _ = subtract_ghost(bed, v, SR)
    assert np.array_equal(a, b)


def test_a_gentler_strength_removes_less():
    n = 32768
    v = _vocal(9, n)
    bed = _noise(10, n) + 0.3 * v
    _, full = subtract_ghost(bed, v, SR, strength=1.0)
    _, half = subtract_ghost(bed, v, SR, strength=0.5)
    assert half["removed_db"] < full["removed_db"]
    assert half["removed_db"] > 0.0


def test_the_smoother_never_changes_the_length():
    """Even windows used to add a frame, which broadcast-failed against the vocal's frames."""
    from djset.mashup.debox import _smooth

    a = np.random.default_rng(16).standard_normal((1290, 7))
    for k in (1, 2, 3, 4, 41, 322, 400, 5000):
        assert _smooth(a, k).shape == a.shape, k


def test_a_window_longer_than_the_signal_is_clamped_not_skipped():
    """Skipping the smoother silently returns a perfect fit: 0.0 dB of bleed for any input."""
    from djset.mashup.debox import _smooth

    a = np.random.default_rng(17).standard_normal((63, 5))
    out = _smooth(a, 401)
    assert out.shape == a.shape
    assert not np.allclose(out, a), "a clamped window must still average, not pass through"


# ------------------------------------------------------------------ the overlap carve

def test_carve_only_cuts_where_the_bed_is_louder():
    n = 65536
    t = np.arange(n) / SR
    # The lead must actually occupy 2.5 kHz for this to be a collision: a lead at 1250 Hz alone
    # with a bed at 2500 Hz is the non-collision the reach guard exists to refuse.
    lead = 0.5 * np.sin(2 * np.pi * 1250.0 * t) + 0.15 * np.sin(2 * np.pi * 2500.0 * t)
    bed = 0.05 * _noise(12, n) + 0.5 * np.sin(2 * np.pi * 2500.0 * t)

    carve = overlap_carve(lead, bed, SR)
    by_centre = {c["centre_hz"]: c for c in carve}
    assert by_centre[2500.0]["cut_db"] < -3.0, by_centre[2500.0]
    assert by_centre[1250.0]["cut_db"] == 0.0, "the lead's own band must not be carved"


def test_a_band_the_lead_does_not_occupy_is_not_carved():
    """A louder bed at 5 kHz is not a fight if the lead has nothing there to unmask."""
    n = 65536
    t = np.arange(n) / SR
    lead = 0.5 * np.sin(2 * np.pi * 1250.0 * t)  # nothing above ~1.3 kHz
    bed = 0.05 * _noise(18, n) + 0.5 * np.sin(2 * np.pi * 5000.0 * t)

    carve = overlap_carve(lead, bed, SR)
    by_centre = {c["centre_hz"]: c for c in carve}
    assert by_centre[5000.0]["excess_db"] > 20.0, "the bed really is louder up there"
    assert by_centre[5000.0]["lead_in_reach"] is False
    assert by_centre[5000.0]["cut_db"] == 0.0, "and it still must not be carved"


def test_applying_the_carve_moves_only_the_measured_band():
    n = 65536
    t = np.arange(n) / SR
    x = 0.3 * np.sin(2 * np.pi * 2500.0 * t) + 0.3 * np.sin(2 * np.pi * 315.0 * t)
    carve = [{"centre_hz": 2500.0, "cut_db": -4.0}]
    y = apply_carve(x, SR, carve)
    assert band_db(y, SR, 2200.0, 2800.0) == pytest.approx(band_db(x, SR, 2200.0, 2800.0) - 4.0, abs=0.4)
    assert abs(band_db(y, SR, 280.0, 350.0) - band_db(x, SR, 280.0, 350.0)) < 0.1


def test_a_zero_cut_changes_nothing():
    x = _noise(13, 4096)
    assert np.array_equal(apply_carve(x, SR, [{"centre_hz": 1250.0, "cut_db": 0.0}]), x)


def test_stereo_correlation_reads_mono_and_wide():
    a = _noise(14, 4096)
    assert stereo_correlation(np.stack([a, a], axis=1)) == pytest.approx(1.0)
    assert stereo_correlation(np.stack([a, -a], axis=1)) == pytest.approx(-1.0)
    b = _noise(15, 4096)
    assert abs(stereo_correlation(np.stack([a, b], axis=1))) < 0.1
