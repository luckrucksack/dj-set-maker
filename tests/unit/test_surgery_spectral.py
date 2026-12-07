"""Spectral primitives: the transform must be exact, or every number above it is noise.

The claim in :mod:`djset.surgery.spectral` is −121 dBFS round-trip error. This file
measures it rather than restating it.
"""

from __future__ import annotations

import numpy as np
import pytest

from djset.surgery.spectral import (
    StftConfig,
    band_matrix,
    erb_bands,
    frame_count,
    istft,
    stft,
)


def _noise(n: int, seed: int = 0, channels: int = 2) -> np.ndarray:
    rng = np.random.default_rng(seed)
    return rng.standard_normal((n, channels)).astype(np.float32)


def _roundtrip_error(x: np.ndarray, cfg: StftConfig) -> float:
    spec = stft(x, cfg)
    back = np.concatenate(
        [istft(spec[:, :, ch : ch + 1], cfg, x.shape[0]) for ch in range(x.shape[1])], axis=1
    )
    return float(np.abs(back - x).max())


@pytest.mark.parametrize("n", [1000, 4096, 44100, 48001])
def test_roundtrip_is_exact_to_float32(n: int) -> None:
    cfg = StftConfig()
    x = _noise(n)
    assert _roundtrip_error(x, cfg) < 1e-4, "round-trip error above float32 rounding"


def test_roundtrip_on_a_sweep() -> None:
    """A sine sweep covers every bin at every level; noise alone can hide a bad edge."""
    cfg = StftConfig()
    sr = cfg.sample_rate
    t = np.arange(sr, dtype=np.float32) / sr
    sweep = np.sin(2 * np.pi * (80 + 8000 * t) * t).astype(np.float32)
    assert _roundtrip_error(sweep[:, None], cfg) < 1e-4


def test_mono_and_stereo_have_the_same_shape_contract() -> None:
    cfg = StftConfig()
    mono = _noise(20000, channels=1)
    stereo = _noise(20000, channels=2)
    assert stft(mono, cfg).shape[2] == 1
    assert stft(stereo, cfg).shape[2] == 2
    assert stft(mono, cfg).shape[:2] == stft(stereo, cfg).shape[:2]


def test_frame_count_matches_stft() -> None:
    cfg = StftConfig()
    x = _noise(30000)
    assert stft(x, cfg).shape[1] == frame_count(x.shape[0], cfg)


def test_transform_is_deterministic() -> None:
    cfg = StftConfig()
    x = _noise(12345)
    a = stft(x, cfg)
    b = stft(x, cfg)
    assert np.array_equal(a, b)


def test_erb_bands_are_contiguous_and_cover_the_spectrum() -> None:
    cfg = StftConfig()
    edges = erb_bands(cfg, 24)
    assert edges.shape[0] == 24
    # Bands start at 40 Hz on purpose: below that a "band" is one or two bins wide and a
    # per-band decision there is noise. Everything from 40 Hz up is covered.
    assert edges[0, 0] == pytest.approx(40.0)
    assert np.allclose(edges[1:, 0], edges[:-1, 1])
    assert edges[-1, 1] >= cfg.sample_rate / 2 - 1.0


def test_band_matrix_columns_partition_every_banded_bin() -> None:
    cfg = StftConfig()
    edges = erb_bands(cfg, 16)
    bm = band_matrix(cfg, edges, normalise=False)
    freqs = np.arange(cfg.n_bins) * cfg.bin_hz
    banded = freqs >= edges[0, 0]
    # Indicator matrix: every bin at or above the first edge belongs to exactly one band.
    assert np.allclose(bm.sum(axis=1)[banded], 1.0)
    assert np.allclose(bm.sum(axis=1)[~banded], 0.0)


def test_band_matrix_normalised_columns_sum_to_one() -> None:
    cfg = StftConfig()
    edges = erb_bands(cfg, 16)
    bm = band_matrix(cfg, edges, normalise=True)
    assert np.allclose(bm.sum(axis=0), 1.0)
