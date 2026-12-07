"""EQ, curves and the limiter: the parts that decide whether a render sounds clean."""

from __future__ import annotations

import numpy as np
import pytest

from djset.mix.dsp import (
    Biquad,
    Curve,
    apply_eq,
    apply_lowpass,
    db_to_gain,
    equal_power,
    limit,
    true_peak_db,
)

SR = 44100


def _tone(freq: float, seconds: float = 1.0, amp: float = 0.5) -> np.ndarray:
    t = np.arange(int(SR * seconds)) / SR
    return (amp * np.sin(2 * np.pi * freq * t)).astype(np.float32)


def _peak_freq(x: np.ndarray) -> float:
    spectrum = np.abs(np.fft.rfft(x * np.hanning(len(x))))
    return float(np.argmax(spectrum) * SR / len(x))


def test_low_shelf_kill_actually_removes_the_low_end() -> None:
    low = _tone(80.0)
    out = apply_eq(low[:, None], SR, np.zeros(len(low)), "bass")
    assert 20 * np.log10(np.max(np.abs(out)) / np.max(np.abs(low))) < -20


def test_low_shelf_at_unity_leaves_the_signal_alone() -> None:
    low = _tone(80.0)
    out = apply_eq(low[:, None], SR, np.ones(len(low)), "bass")
    # A 0 dB shelf is an identity filter up to float error, not approximately so.
    assert np.max(np.abs(out[:, 0] - low)) < 1e-5


def test_peaking_mid_kills_only_around_its_centre() -> None:
    """The EQ is a kill EQ (0..1), the same model ClubCraft uses: 1.0 is unity, 0 is gone."""
    at_centre = _tone(1200.0)
    far = _tone(120.0)
    killed_centre = apply_eq(at_centre[:, None], SR, np.zeros(len(at_centre)), "mid")
    killed_far = apply_eq(far[:, None], SR, np.zeros(len(far)), "mid")
    # Steady state only: a filter's start-up transient is louder than its settled response,
    # and measuring the transient would flatter the filter.
    n = len(at_centre) // 2
    gain_centre = np.max(np.abs(killed_centre[n:])) / np.max(np.abs(at_centre[n:]))
    gain_far = np.max(np.abs(killed_far[n:])) / np.max(np.abs(far[n:]))
    assert 20 * np.log10(gain_centre) == pytest.approx(-12.0, abs=1.0)
    assert 20 * np.log10(gain_far) > -1.5


def test_constant_gain_takes_the_single_pass_fast_path() -> None:
    x = _tone(200.0)[:, None]
    a = apply_eq(x, SR, np.full(len(x), 0.5), "bass")
    b = apply_eq(x, SR, 0.5, "bass")
    assert np.allclose(a, b)


def test_a_ramping_gain_does_not_produce_zipper_noise() -> None:
    """The test for the thing that actually goes wrong: coefficient steps clicking."""
    x = _tone(120.0, 1.0)[:, None]
    gains = np.linspace(1.0, 0.0, x.shape[0])
    out = apply_eq(x, SR, gains, "bass")[:, 0]
    d = np.abs(np.diff(out))
    # A zipper click is a step in the signal, so it shows up as a derivative outlier.
    median = np.median(d)
    assert np.max(d) < max(median * 40, 0.02)


def test_lowpass_sweep_is_smooth_and_attenuates() -> None:
    x = _tone(4000.0, 1.0)[:, None]
    cutoffs = np.geomspace(18000.0, 400.0, x.shape[0])
    out = apply_lowpass(x, SR, cutoffs)[:, 0]
    tail = out[-2000:]
    assert 20 * np.log10(np.max(np.abs(tail)) / 0.5) < -20
    # Smoothness has to be judged against the signal's own slope, not an absolute number:
    # a 4 kHz sine legitimately moves 0.28 between samples at full scale.
    d = np.abs(np.diff(out))
    assert np.max(d) < np.median(d[d > 0]) * 60


def test_limiter_never_exceeds_the_ceiling() -> None:
    loud = (np.sin(2 * np.pi * 220 * np.arange(SR) / SR) * 1.6).astype(np.float32)[:, None]
    result = limit(loud, SR, ceiling_db=-1.0)
    assert np.max(np.abs(result.audio)) <= db_to_gain(-1.0) + 1e-4
    assert result.gain_reduction_db < 0


def test_the_limiter_holds_the_true_peak_ceiling_not_the_sample_peak() -> None:
    """Two tones a few kHz apart reconstruct far above their samples.

    A limiter that watches samples reports -1.00 dBFS and hands the converter +2.9 dBTP to
    clip. The ceiling has to be measured the way a converter sees it — and the number the
    limiter reports has to be the same measurement the meter prints.
    """
    from djset.mix.dsp import true_peak_db

    t = np.arange(SR * 3) / SR
    x = (0.7 * np.sin(2 * np.pi * 997 * t) + 0.7 * np.sin(2 * np.pi * 11003 * t)).astype(np.float32)
    assert true_peak_db(x, SR) > 1.0, "the fixture must actually reconstruct above 0 dBFS"

    result = limit(x, SR, ceiling_db=-1.0)
    assert true_peak_db(result.audio, SR) <= -1.0 + 0.05
    # Stereo, with the two channels' inter-sample peaks in different places: an envelope built
    # from a mono downmix misses both, and this is how a real mix is shaped.
    st = np.stack([x, np.roll(x, 37)], axis=1).astype(np.float32)
    stereo = limit(st, SR, ceiling_db=-1.0)
    assert true_peak_db(stereo.audio, SR) <= -1.0 + 0.05
    assert result.true_peak_db == pytest.approx(true_peak_db(result.audio, SR), abs=0.02)
    # Sample peak now sits below the ceiling: the bound is the reconstructed peak, not this.
    assert np.max(np.abs(result.audio)) <= db_to_gain(-1.0) + 1e-4


def test_limiter_leaves_quiet_material_untouched() -> None:
    quiet = (np.sin(2 * np.pi * 220 * np.arange(SR) / SR) * 0.1).astype(np.float32)[:, None]
    result = limit(quiet, SR, ceiling_db=-1.0)
    assert result.gain_reduction_db == pytest.approx(0.0, abs=0.01)


def test_limiter_holds_the_reduction_through_a_transient() -> None:
    """Release is not instant: a burst of peaks must not reopen the gain between them."""
    x = np.zeros((SR, 1), dtype=np.float32)
    for start in range(0, SR, 2000):
        x[start : start + 40] = 0.99
    result = limit(x, SR, ceiling_db=-3.0)
    assert np.max(np.abs(result.audio)) <= db_to_gain(-3.0) + 1e-4


def test_equal_power_crossfade_sums_to_constant_power() -> None:
    x = np.linspace(0, 1, 200)
    total = equal_power(x, "in") ** 2 + equal_power(x, "out") ** 2
    assert np.allclose(total, 1.0, atol=1e-9)


def test_the_limiter_lands_on_its_ceiling_for_noise_not_only_for_tones() -> None:
    """The ceiling is a promise measured by the true-peak meter, on material that is not a sine.

    Noise is the case that broke the old meter. Collapsing channels before oversampling
    under-reported a stereo noise peak, so a render could sit over its ceiling while the meter
    printed exactly -1.000 -- and two shipped keepers did, by 0.04 and 0.11 dB. A tone cannot
    catch that: on a tone the same collapse reads *high*, which is why the defect survived a
    suite full of sine waves.
    """
    rng = np.random.default_rng(7)
    x = (rng.standard_normal((SR * 3, 2)) * 0.9).astype(np.float32)
    out = limit(x, SR, ceiling_db=-1.0)
    assert true_peak_db(out.audio, SR) <= -1.0 + 0.01
    assert out.true_peak_db == pytest.approx(true_peak_db(out.audio, SR), abs=1e-9)


def test_the_limiter_reports_the_same_peak_the_meter_would() -> None:
    """One ruler: what the limiter says it achieved is what the meter measures afterwards."""
    x = _tone(440.0, 2.0, 0.9)[:, None]
    out = limit(x, SR, ceiling_db=-1.0)
    assert out.true_peak_db == pytest.approx(true_peak_db(out.audio, SR), abs=1e-9)


def test_curve_interpolates_and_clamps() -> None:
    c = Curve([(0.0, 0.0), (0.5, 1.0), (1.0, 0.0)])
    assert c.at(0.25) == pytest.approx(0.5)
    assert c.at(-1.0) == pytest.approx(0.0)
    assert c.at(2.0) == pytest.approx(0.0)
    assert c.at(np.array([0.5]))[0] == pytest.approx(1.0)


def test_biquad_rejects_nothing_but_is_stable_at_nyquist_adjacent_cutoffs() -> None:
    x = _tone(1000.0)[:, None]
    out = apply_lowpass(x, SR, np.full(x.shape[0], 22000.0))
    assert np.all(np.isfinite(out))
    assert Biquad.lowpass(SR, 1000.0).a1 < 2.0
