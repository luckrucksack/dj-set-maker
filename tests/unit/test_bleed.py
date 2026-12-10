"""The bleed probe's two normalisations, and the hypothesis that made the second one necessary.

After the Wyclef Jean A/B the open question was whether the probe's 11.8 dB "improvement" was
bookkeeping — a stem that moves energy into the bass scoring clean because the ratio moved, not
because the leak went. `bleed_margin` divides by the residual bed, which the stem shapes; the mix
is the same file for every model, so `bleed_margin_vs_mix` is the reference without feedback.

The property that decides it: **relocating energy outside the vocal band must not move either
figure.** Measured on the real pair it does not (docs/separation-sota.md 7.13), and these tests
hold the probe to it. Band-limited noise rather than tones: two pure sinusoids make the Wiener fit
degenerate and the test then measures spectral leakage, not the property.
"""

from __future__ import annotations

import numpy as np
import pytest

from djset.surgery.bleed import (
    bass_contamination,
    bleed_margin,
    bleed_margin_vs_mix,
    leaked_content,
    voice_likeness,
)

SR = 22050
N = SR * 2


def _band(lo: float, hi: float, amp: float, seed: int) -> np.ndarray:
    rng = np.random.default_rng(seed)
    x = rng.standard_normal(N).astype(np.float32)
    spec = np.fft.rfft(x)
    freqs = np.fft.rfftfreq(N, 1 / SR)
    spec[(freqs < lo) | (freqs > hi)] = 0.0
    y = np.fft.irfft(spec, N).astype(np.float32)
    return y / np.std(y) * amp


LEAD = _band(1800.0, 2600.0, 0.20, 1)    # the voice we want
BED_VOICE = _band(600.0, 1000.0, 0.20, 2)  # the record's own vocal: the leak
BASS = _band(40.0, 120.0, 0.30, 3)       # rhythm section, outside the 300-5000 Hz band
MIX = LEAD + BED_VOICE + BASS


def _scores(stem: np.ndarray) -> tuple[float, float, float]:
    bed = MIX - stem
    share, _bass_db = bass_contamination(bed, stem)
    return float(bleed_margin(bed, stem)), float(bleed_margin_vs_mix(bed, stem)), float(share)


def test_a_leaking_stem_reads_dirtier_than_a_clean_one():
    clean = _scores(LEAD)
    leaky = _scores(LEAD + 0.5 * BED_VOICE)
    assert leaky[0] > clean[0], (leaky[0], clean[0])
    assert leaky[1] > clean[1], (leaky[1], clean[1])


def test_less_leak_reads_cleaner_on_both_figures():
    heavy = _scores(LEAD + 0.5 * BED_VOICE)
    light = _scores(LEAD + 0.05 * BED_VOICE)
    assert light[0] < heavy[0], (light[0], heavy[0])
    assert light[1] < heavy[1], (light[1], heavy[1])


def test_moving_energy_into_the_bass_does_not_change_either_figure():
    """The hypothesis, as an executable check: same leak, 3x the bass, same score on both axes.

    If this ever fails the probe has started measuring energy distribution, and every flag it has
    raised needs re-reading.
    """
    plain = _scores(LEAD + 0.5 * BED_VOICE)
    bassy = _scores(LEAD + 0.5 * BED_VOICE + 3.0 * BASS)
    # 0.25 dB of tolerance: a bass line three times the voice's amplitude leaks a little through
    # the window into the band. The effect being excluded is 12-17 dB, so the margin is the point.
    assert bassy[0] == pytest.approx(plain[0], abs=0.25), (bassy[0], plain[0])
    assert bassy[1] == pytest.approx(plain[1], abs=0.25), (bassy[1], plain[1])


def test_voice_likeness_separates_a_voice_from_smear():
    """The axis §7.14 says the ear is actually using: harmonic structure, not level."""
    t = np.arange(N) / SR
    voice = sum(np.sin(2 * np.pi * 130 * k * t) / k for k in range(1, 12)).astype(np.float32)
    rng = np.random.default_rng(5)
    smear = (0.3 * rng.standard_normal(N)).astype(np.float32)
    assert voice_likeness(voice, SR).voiced_share > 0.6
    assert voice_likeness(smear, SR).voiced_share < 0.1


def test_leaked_content_returns_what_the_bed_explains():
    """The contamination, as audio: a stem that keeps a known share of the bed gives it back."""
    rng = np.random.default_rng(9)
    bed = _band(600, 1000, 0.2, 4)
    stem = _band(1800, 2600, 0.2, 5) + 0.3 * bed
    leaked = leaked_content(bed, stem)
    corr = float(np.corrcoef(leaked, bed)[0, 1])
    assert corr > 0.8, corr
    # And its level is the leak's level, not the stem's: ~0.3 of the bed against a 0.2 lead.
    assert -20.0 < 20 * np.log10(np.sqrt(np.mean(leaked**2)) / np.sqrt(np.mean(stem**2))) < -3.0


def test_the_bass_axis_sees_what_the_bleed_axis_cannot():
    """Same two stems: identical bleed, very different bass contamination. Two axes, and neither
    alone decides anything."""
    plain = _scores(LEAD + 0.5 * BED_VOICE)
    bassy = _scores(LEAD + 0.5 * BED_VOICE + 3.0 * BASS)
    assert bassy[2] > plain[2] + 0.1, (bassy[2], plain[2])
