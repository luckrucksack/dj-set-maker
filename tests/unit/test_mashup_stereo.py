"""Stereo treatment: the free separation, and the ways it can be quietly wrong.

Chris's rule change: stereo preservation is a preference, not a gate — but the reason it is
interesting is that a ping-pong record's channels *are* different instruments, so splitting them
is a real separation that costs no fidelity. These tests pin down what each mode actually does,
because "side" and "mono" are easy to swap by accident and the difference is total.
"""

from __future__ import annotations

import math

import numpy as np
import pytest
import soundfile as sf

from djset.mashup import Layer, MashupSpec, build_mashup
from djset.mashup.build import _apply_stereo, _take_channel


def _stereo(centre: float = 0.5, panned: float = 0.5, n: int = 64) -> np.ndarray:
    """A layer with `centre` shared by both channels and `panned` in opposite polarity."""
    left = np.full(n, centre + panned, dtype=np.float32)
    right = np.full(n, centre - panned, dtype=np.float32)
    return np.stack([left, right], axis=1)


# ------------------------------------------------------------------ the modes

def test_as_is_touches_nothing():
    audio = _stereo()
    assert np.array_equal(_apply_stereo(audio, "as-is", 1.0), audio)


def test_mono_keeps_what_is_centred_and_drops_what_is_panned():
    out = _apply_stereo(_stereo(centre=0.5, panned=0.5), "mono", 1.0)
    assert np.allclose(out[:, 0], 0.5)
    assert np.allclose(out[:, 0], out[:, 1])


def test_side_keeps_what_is_panned_and_drops_what_is_centred():
    out = _apply_stereo(_stereo(centre=0.5, panned=0.5), "side", 1.0)
    assert np.allclose(out[:, 0], 0.5)
    assert np.allclose(out[:, 1], -0.5)
    # A centred-only signal must vanish entirely: it is the thing side mode exists to remove.
    centred = _stereo(centre=0.7, panned=0.0)
    assert np.allclose(_apply_stereo(centred, "side", 1.0), 0.0)


def test_side_still_collapses_to_silence_in_mono():
    """The defining property: side content is what a mono fold-down throws away."""
    out = _apply_stereo(_stereo(centre=0.0, panned=0.8), "side", 1.0)
    assert np.allclose(out.sum(axis=1), 0.0)


def test_swap_exchanges_the_channels():
    out = _apply_stereo(_stereo(), "swap", 1.0)
    assert np.allclose(out[:, 0], -0.0 + _stereo()[:, 1])
    assert np.allclose(out[:, 1], _stereo()[:, 0])


def test_width_zero_is_mono_and_width_one_is_identity():
    audio = _stereo()
    assert np.allclose(_apply_stereo(audio, "width", 0.0), _apply_stereo(audio, "mono", 1.0))
    assert np.allclose(_apply_stereo(audio, "width", 1.0), audio)


def test_width_scales_the_sides_without_touching_the_middle():
    audio = _stereo(centre=0.5, panned=0.25)
    out = _apply_stereo(audio, "width", 2.0)
    assert np.allclose(out[:, 0], 0.5 + 0.5)
    assert np.allclose(out[:, 1], 0.5 - 0.5)


def test_an_unknown_mode_is_refused_rather_than_ignored():
    with pytest.raises(ValueError, match="unknown stereo mode"):
        _apply_stereo(_stereo(), "widen-ish", 1.0)


# ------------------------------------------------------------------ the channel split

def test_taking_a_channel_is_lossless_and_duplicates_to_both_sides():
    audio = _stereo(centre=0.5, panned=0.5)
    left = _take_channel(audio, 0)
    assert np.allclose(left[:, 0], 1.0)
    assert np.allclose(left[:, 1], 1.0)
    right = _take_channel(audio, 1)
    assert np.allclose(right[:, 0], 0.0)


def test_no_channel_means_both_channels_untouched():
    audio = _stereo()
    assert np.array_equal(_take_channel(audio, None), audio)


def test_a_channel_index_outside_zero_and_one_is_refused():
    with pytest.raises(ValueError, match="channel must be 0 or 1"):
        _take_channel(_stereo(), 2)


def test_asking_for_a_channel_on_a_mono_source_is_refused():
    mono = np.zeros((16, 1), dtype=np.float32)
    with pytest.raises(ValueError, match="not stereo"):
        _take_channel(mono, 0)


# ------------------------------------------------------------------ it reaches the render

def _grid(bpm: float, n: int = 64, t0: float = 0.25) -> list[float]:
    period = 60.0 / bpm
    return [round((t0 + i * period) / 0.020) * 0.020 for i in range(n)]


def _pingpong(path, bpm: float, seconds: float = 8.0, sr: int = 44100):
    """A click track with the clicks hard left and a tone hard right — a ping-pong record."""
    n = int(sr * seconds)
    t = np.arange(n) / sr
    left = (0.05 * np.sin(2 * math.pi * 440.0 * t)).astype(np.float32)
    right = np.zeros(n, dtype=np.float32)
    period = 60.0 / bpm
    for k in range(int(seconds / period)):
        i = int(k * period * sr)
        m = min(400, n - i)
        left[i : i + m] += (0.7 * np.exp(-np.arange(m) / 60.0)).astype(np.float32)
    sf.write(path, np.stack([left, right], axis=1), sr, subtype="PCM_16")
    return path


def test_the_plan_records_the_stereo_treatment(tmp_path):
    src = _pingpong(tmp_path / "pingpong.wav", 120.0)
    spec = MashupSpec(
        name="exp",
        lead=Layer(label="lead", path=str(src), role="vocal", beats=_grid(120.0),
                   bpm_hint=120.0, stereo="side", channel=0, width=0.5),
        bed=Layer(label="bed", path=str(src), role="instrumental", beats=_grid(120.0),
                  bpm_hint=120.0, stereo="mono"),
        master_bpm=120.0,
        seconds=4.0,
    )
    plan = build_mashup(spec, tmp_path / "out.wav")
    assert plan["lead"]["stereo"] == "side"
    assert plan["lead"]["channel"] == 0
    assert plan["lead"]["width"] == 0.5
    assert plan["bed"]["stereo"] == "mono"
    assert plan["bed"]["channel"] is None


def test_the_default_is_untreated_so_existing_renders_are_unchanged():
    layer = Layer(label="x", path="/dev/null", role="vocal", beats=[0.0])
    assert layer.stereo == "as-is"
    assert layer.width == 1.0
    assert layer.channel is None
