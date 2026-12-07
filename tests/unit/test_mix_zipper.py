"""Zipper noise: a parameter that moves must not be heard as a staircase.

The failure mode is not "the filter is wrong", it is "the filter is right every 64 samples and
jumps in between". So these tests compare the block-updated output against a per-sample
reference, and look for steps rather than for absolute error.
"""

from __future__ import annotations

import numpy as np
import pytest

from djset.mix.dsp import apply_eq, apply_lowpass

SR = 44100


def _noise_sine(seconds: float = 1.0) -> np.ndarray:
    n = int(SR * seconds)
    t = np.arange(n) / SR
    rng = np.random.default_rng(0)
    sig = 0.5 * np.sin(2 * np.pi * 220 * t) + 0.2 * rng.standard_normal(n)
    return np.stack([sig, sig], axis=1).astype(np.float32)


def test_a_filter_sweep_adds_no_discontinuity() -> None:
    """A swept filter must not produce a step the source material did not have."""
    x = _noise_sine()
    cut = np.geomspace(18000.0, 200.0, x.shape[0])
    y = apply_lowpass(x, SR, cut)

    step_in = float(np.max(np.abs(np.diff(x[:, 0]))))
    step_out = float(np.max(np.abs(np.diff(y[:, 0]))))
    # A lowpass can only smooth, never steepen. Anything above the input's own worst step is
    # a discontinuity introduced by the coefficient updates, not by the signal.
    assert step_out <= step_in * 1.05, f"sweep added a step: {step_out:.4f} > {step_in:.4f}"


def test_a_filter_sweep_tracks_a_per_sample_reference() -> None:
    """Block updates are an optimisation; the sound must match updating every sample."""
    x = _noise_sine(0.5)
    cut = np.geomspace(12000.0, 400.0, x.shape[0])
    coarse = apply_lowpass(x, SR, cut, block=64)
    fine = apply_lowpass(x, SR, cut, block=1)

    # Compare on the steady part: both start from zero state and diverge briefly at the top.
    a, b = coarse[2000:, 0], fine[2000:, 0]
    corr = float(np.corrcoef(a, b)[0, 1])
    assert corr > 0.995, f"block updates drifted from the reference (corr {corr:.4f})"
    assert float(np.max(np.abs(a - b))) < 0.05


def test_a_gain_ramp_tracks_a_per_sample_reference() -> None:
    """Killing a bass line over half a second: the envelope must be a ramp, not steps.

    Zipper noise is the *difference* between updating the coefficients on a block and
    updating them every sample. Comparing the two directly is the only measurement that
    isolates it — an envelope test alone would be measuring the filter's own start-up
    transient, which is loud and legitimate.
    """
    n = SR // 2
    t = np.arange(n) / SR
    x = np.stack([0.8 * np.sin(2 * np.pi * 60 * t)] * 2, axis=1).astype(np.float32)
    gains = np.linspace(1.0, 0.0, n)
    coarse = apply_eq(x, SR, gains, "bass", block=64)
    fine = apply_eq(x, SR, gains, "bass", block=1)

    corr = float(np.corrcoef(coarse[:, 0], fine[:, 0])[0, 1])
    assert corr > 0.999, f"block gain updates drifted from the reference (corr {corr:.5f})"
    assert float(np.max(np.abs(coarse[:, 0] - fine[:, 0]))) < 0.02

    # And the envelope really does fall: the ramp is applied, not ignored.
    win = int(0.01 * SR)
    env = np.array(
        [np.sqrt(np.mean(np.square(coarse[i * win : (i + 1) * win, 0]))) for i in range(len(coarse) // win)]
    )
    assert env[-1] < env[len(env) // 4] < env[1]


def test_the_sweep_is_reproducible() -> None:
    x = _noise_sine(0.3)
    cut = np.geomspace(8000.0, 300.0, x.shape[0])
    a = apply_lowpass(x, SR, cut)
    b = apply_lowpass(x, SR, cut)
    assert np.array_equal(a, b)
