"""De-boxing measured on signals with known answers.

Every number in the module is a claim about a real record, so each one gets a synthetic case
where the right answer is arithmetic: a bed that is already clean reads no better than chance,
a band the lead does not occupy is not carved, a mono signal correlates at 1.0.

The ghost subtraction these tests used to cover lives in `djset.surgery` now; its own suite
covers the removal, and docs/surgery.md 7 records why this path lost.
"""

from __future__ import annotations

import numpy as np
import pytest

from djset.mashup.debox import (
    SilentReferenceError,
    apply_carve,
    band_bleed,
    band_db,
    overlap_carve,
    stereo_correlation,
)

SR = 44100


def _noise(seed: int, n: int) -> np.ndarray:
    rng = np.random.default_rng(seed)
    return rng.standard_normal(n)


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


def test_a_silent_reference_is_refused_not_measured():
    """The corpus table's worst bleed numbers were fits against silence.

    Four stems whose vocal sat below the reference floor produced -8 to -16 dB of "bleed" --
    the worst in the corpus and the least real. The fit had nothing to find and reported noise.
    Refusing is the only honest answer: a number cannot be produced and then disowned.
    """
    bed = _noise(3, 65536)
    with pytest.raises(SilentReferenceError, match="no ghost to fit"):
        band_bleed(bed, np.zeros(65536), SR)
    with pytest.raises(SilentReferenceError):
        band_bleed(bed, 0.01 * bed, SR)  # 40 dB down: quiet, not silent, still unfittable


def test_a_reference_above_the_floor_still_measures():
    """The guard must not refuse real measurements: a loud reference returns a number."""
    bed = _noise(4, 65536)
    b = band_bleed(bed, 0.3 * bed, SR)
    assert b.bleed_db < 0.0 and b.margin_db == pytest.approx(b.bleed_db - b.chance_db)
