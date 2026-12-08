"""The effects rack, measured. Every test here asserts a number, not a shape.

The brief's bar was "real measurements, not smoke tests": THD for saturation, spectral centroid
for EQ, crest factor for compression, stereo correlation for width, true peak and LUFS after the
chain, and a null test that must be sample-exact. Those are here. So are the properties the rest
of the product depends on — block invariance, determinism, constant memory, and a master bus that
holds -1.0 dBTP whatever a flavor asks for.
"""

from __future__ import annotations

import json
import math
import os
import subprocess
import sys
from pathlib import Path

import numpy as np
import pytest

from djset.effects import chain as chain_mod
from djset.effects.chain import MODULE_SPECS, Chain, ChainError, parse_chain
from djset.effects.engine import render_chain
from djset.effects.flavors import flavor_names, load_flavor, save_flavor, show_flavor
from djset.effects.meter import LoudnessMeter
from djset.effects.modules import MODULES, build_module

SR = 44100


# --------------------------------------------------------------------------- helpers
def make_chain(*modules: dict) -> Chain:
    return parse_chain({"version": 1, "modules": list(modules)})


def sine(freq: float, dur: float, *, amp: float = 0.2, sr: int = SR) -> np.ndarray:
    t = np.arange(int(dur * sr)) / sr
    return (amp * np.sin(2 * np.pi * freq * t)).astype(np.float32)


def stereo(x: np.ndarray) -> np.ndarray:
    return np.stack([x, x], axis=1).astype(np.float32)


def noise(dur: float, *, sr: int = SR, seed: int = 0) -> np.ndarray:
    rng = np.random.default_rng(seed)
    return rng.standard_normal(int(dur * sr)).astype(np.float32) * 0.1


def brown(dur: float, *, sr: int = SR, seed: int = 0) -> np.ndarray:
    """Brown-ish noise: energy concentrated at the bottom, so a shelf has room to move the
    centroid. White noise at 44.1 kHz already sits at ~11 kHz, half a Nyquist below the ceiling
    and nowhere for a high shelf to take it."""
    rng = np.random.default_rng(seed)
    steps = rng.standard_normal(int(dur * sr))
    walk = np.cumsum(steps)
    walk = walk - np.convolve(walk, np.ones(64) / 64, mode="same")
    return (0.05 * walk / max(float(np.max(np.abs(walk))), 1e-9)).astype(np.float32)


def rms(x: np.ndarray) -> float:
    return float(np.sqrt(np.mean(np.square(x, dtype=np.float64))))


def db(x: float) -> float:
    return 20.0 * math.log10(max(abs(x), 1e-12))


def crest_db(x: np.ndarray) -> float:
    return db(float(np.max(np.abs(x)))) - db(rms(x))


def spectrum(x: np.ndarray, sr: int = SR) -> tuple[np.ndarray, np.ndarray]:
    mono = x if x.ndim == 1 else x.mean(axis=1)
    win = np.hanning(mono.size)
    mag = np.abs(np.fft.rfft(mono * win))
    return np.fft.rfftfreq(mono.size, 1.0 / sr), mag


def spectral_centroid(x: np.ndarray, sr: int = SR) -> float:
    freqs, mag = spectrum(x, sr)
    total = float(np.sum(mag))
    return float(np.sum(freqs * mag) / total) if total else 0.0


def harmonic_ratio(x: np.ndarray, fundamental: float, sr: int = SR) -> float:
    """Energy at 2f..5f relative to the fundamental, in dB — the THD proxy."""
    freqs, mag = spectrum(x, sr)
    def band(f: float, width: float = 25.0) -> float:
        sel = np.abs(freqs - f) <= width
        return float(np.max(mag[sel])) if np.any(sel) else 0.0
    fundamental_energy = band(fundamental)
    harmonics = math.sqrt(sum(band(fundamental * h) ** 2 for h in (2, 3, 4, 5)))
    return 20.0 * math.log10(max(harmonics, 1e-12) / max(fundamental_energy, 1e-12))


def correlation(x: np.ndarray) -> float:
    left = x[:, 0].astype(np.float64)
    right = x[:, 1].astype(np.float64)
    denom = math.sqrt(float(np.dot(left, left)) * float(np.dot(right, right)))
    return float(np.dot(left, right)) / denom if denom else 0.0


def module_output(kind: str, params: dict, x: np.ndarray, *, block: int | None = None) -> np.ndarray:
    module = build_module(kind, {**{k: p.default for k, p in MODULE_SPECS[kind].items()}, **params})
    module.prepare(SR, x.shape[1])
    if block is None:
        return module.process(x)
    parts = [module.process(x[i : i + block]) for i in range(0, x.shape[0], block)]
    return np.concatenate(parts, axis=0)


# --------------------------------------------------------------------------- the chain
def test_registry_matches_parameter_table():
    assert sorted(set(MODULE_SPECS) - {"master"}) == sorted(MODULES)


def test_chain_roundtrip_is_stable():
    chain = make_chain(
        {"type": "filter", "mode": "highpass", "freq": 60.0},
        {"type": "master", "lufs": -13.0},
    )
    again = parse_chain(chain.dumps())
    assert again.fingerprint() == chain.fingerprint()
    assert again.to_json() == chain.to_json()


def test_unknown_module_names_the_valid_ones():
    with pytest.raises(ChainError) as exc:
        parse_chain({"modules": [{"type": "chorus"}]})
    assert "chorus" in str(exc.value)
    assert "compress" in str(exc.value)


def test_unknown_parameter_is_an_error_not_a_silent_no_op():
    with pytest.raises(ChainError) as exc:
        parse_chain({"modules": [{"type": "compress", "threshhold_db": -20}]})
    assert "threshhold_db" in str(exc.value)
    assert "threshold_db" in str(exc.value)


def test_out_of_range_and_bad_enum_are_refused():
    with pytest.raises(ChainError):
        parse_chain({"modules": [{"type": "filter", "freq": 30000}]})
    with pytest.raises(ChainError):
        parse_chain({"modules": [{"type": "autopan", "shape": "square"}]})
    with pytest.raises(ChainError):
        parse_chain({"modules": [{"type": "saturate", "mix": 2.0}]})


def test_master_must_be_last_and_once():
    with pytest.raises(ChainError):
        parse_chain({"modules": [{"type": "master"}, {"type": "filter"}]})
    with pytest.raises(ChainError):
        parse_chain({"modules": [{"type": "master"}, {"type": "master"}]})


def test_master_defaults_apply_even_without_a_master_module():
    chain = make_chain({"type": "filter", "freq": 100.0})
    assert chain.master_params()["true_peak_db"] == -1.0
    assert chain.master_params()["lufs"] == -13.0


# --------------------------------------------------------------------------- null test
def test_identity_chain_is_sample_exact():
    """The null test: identity flavor, loudness match off, signal under the ceiling."""
    x = stereo(sine(440.0, 1.0, amp=0.1))
    result = render_chain(x, SR, load_flavor("identity"))
    assert np.array_equal(result.audio, x)
    assert result.report.master.gain_db == 0.0
    assert not result.report.master.limiter


@pytest.mark.parametrize("width_keep", [0.0, 0.6, 1.0])
def test_autopan_at_zero_depth_is_identity(width_keep: float):
    x = np.stack([noise(0.5, seed=1), noise(0.5, seed=2)], axis=1)
    y = module_output("autopan", {"depth": 0.0, "width_keep": width_keep}, x)
    assert np.allclose(y, x, atol=1e-6)


def side_mid_db(x: np.ndarray) -> float:
    """Side-to-mid energy in dB. The direct read on how much stereo difference survives."""
    mid = 0.5 * (x[:, 0].astype(np.float64) + x[:, 1].astype(np.float64))
    side = 0.5 * (x[:, 0].astype(np.float64) - x[:, 1].astype(np.float64))
    return 20.0 * math.log10(
        max(float(np.sqrt(np.mean(side**2))), 1e-12) / max(float(np.sqrt(np.mean(mid**2))), 1e-12)
    )


def test_autopan_keeps_the_image_of_a_wide_source():
    """Panning must move the signal, not replace its image.

    The first version panned the mono sum and left the sides behind, which on decorrelated
    material (a 60s hard-panned stereo mix) *narrowed* it: correlation +0.25 -> +0.42 and the
    side fell 1.7 dB. width_keep 0 pans the two channels by gain instead, which leaves the
    image alone (side/mid unchanged), and width_keep 1 is the old mid/side pan, still
    available and still narrowing. Both are pinned here so the sign cannot flip again.
    """
    x = np.stack([noise(4.0, seed=21), noise(4.0, seed=22)], axis=1)
    assert correlation(x) < 0.1
    base = side_mid_db(x)
    kept = module_output(
        "autopan", {"shape": "pingpong", "rate": "1/4", "bpm": 100.0, "depth": 0.75,
                    "width_keep": 0.0}, x)
    assert abs(side_mid_db(kept) - base) < 0.5, "a gain pan must not throw the side away"
    assert correlation(kept) < 0.1, "a gain pan must not mono the image"
    replaced = module_output(
        "autopan", {"shape": "pingpong", "rate": "1/4", "bpm": 100.0, "depth": 0.75,
                    "width_keep": 1.0}, x)
    assert correlation(replaced) > 0.2, "width_keep 1.0 is the mid/side pan and still narrows"


def test_autopan_turns_a_mono_source_into_a_ping_pong():
    """On mono there is no side to preserve, so the pan has to manufacture the image: the two
    channels must diverge and alternate. Both width_keep settings coincide here."""
    x = stereo(noise(4.0, seed=23))
    assert correlation(x) > 0.999
    for width_keep in (0.0, 1.0):
        y = module_output(
            "autopan", {"shape": "pingpong", "rate": "1/4", "bpm": 100.0, "depth": 0.75,
                        "width_keep": width_keep}, x)
        assert correlation(y) < 0.8, f"mono stayed mono at width_keep {width_keep}"
        assert side_mid_db(y) > -10.0
        hop = SR // 50
        frames = y[: y.shape[0] // hop * hop].astype(np.float64).reshape(-1, hop, 2)
        env = np.sqrt(np.mean(frames**2, axis=1))
        assert float(np.max(env[:, 0] / np.maximum(env[:, 1], 1e-9))) > 2.5, "no alternation"


# --------------------------------------------------------------------------- EQ
def test_eq_high_shelf_lifts_the_spectral_centroid():
    x = stereo(brown(1.0, seed=3))
    flat = spectral_centroid(x)
    bright = module_output("eq", {"bands": [{"kind": "high_shelf", "freq": 4000.0, "gain_db": 9.0, "q": 0.707}]}, x)
    dark = module_output("eq", {"bands": [{"kind": "high_shelf", "freq": 4000.0, "gain_db": -9.0, "q": 0.707}]}, x)
    assert spectral_centroid(bright) > flat * 1.2
    assert spectral_centroid(dark) < flat * 0.85


def test_eq_peaking_band_moves_its_own_frequency_most():
    x = stereo(noise(1.0, seed=4))
    boosted = module_output("eq", {"bands": [{"kind": "peaking", "freq": 1000.0, "gain_db": 12.0, "q": 4.0}]}, x)
    freqs, mag = spectrum(x)
    _, boosted_mag = spectrum(boosted)
    gain_at_1k = db(float(np.max(boosted_mag[np.abs(freqs - 1000) < 30]) / np.max(mag[np.abs(freqs - 1000) < 30])))
    gain_at_5k = db(float(np.max(boosted_mag[np.abs(freqs - 5000) < 30]) / np.max(mag[np.abs(freqs - 5000) < 30])))
    assert gain_at_1k > 9.0
    assert gain_at_5k < 1.0


# --------------------------------------------------------------------------- saturation
def test_saturation_adds_harmonics_and_more_drive_adds_more():
    x = stereo(sine(1000.0, 0.5, amp=0.25))
    clean = module_output("saturate", {"drive_db": 0.0, "mix": 1.0}, x)
    hot = module_output("saturate", {"drive_db": 18.0, "mix": 1.0}, x)
    clean_thd = harmonic_ratio(clean, 1000.0)
    hot_thd = harmonic_ratio(hot, 1000.0)
    assert hot_thd > -30.0, f"18 dB of drive should be audible distortion, got {hot_thd:.1f} dB"
    assert hot_thd > clean_thd + 10.0


def test_tape_mode_is_asymmetric_so_it_adds_even_harmonics():
    x = stereo(sine(500.0, 0.5, amp=0.3))
    tape = module_output("saturate", {"drive_db": 12.0, "mode": "tape", "mix": 1.0}, x)
    freqs, mag = spectrum(tape)
    def energy(f: float) -> float:
        sel = np.abs(freqs - f) < 20
        return float(np.max(mag[sel])) if np.any(sel) else 0.0
    assert energy(1000.0) > energy(1500.0) * 0.5, "tape asymmetry should produce a 2nd harmonic"
    assert energy(1000.0) > 1e-4


def test_saturate_dry_wet_at_zero_mix_is_identity():
    x = stereo(sine(700.0, 0.3, amp=0.4))
    y = module_output("saturate", {"drive_db": 20.0, "mix": 0.0}, x)
    assert np.allclose(y, x, atol=1e-6)


# --------------------------------------------------------------------------- dynamics
def test_compressor_attacks_the_burst_holds_the_ratio_and_releases():
    """Three claims, three windows: the quiet intro is untouched, the burst is pulled down by
    the ratio, and the tail is back to unity after the release."""
    quiet = sine(300.0, 5.0, amp=0.03)
    burst = quiet.copy()
    burst[int(1.0 * SR) : int(1.3 * SR)] = (
        0.9 * np.sin(2 * np.pi * 300 * np.arange(int(0.3 * SR)) / SR)
    ).astype(np.float32)
    x = stereo(burst)
    y = module_output(
        "compress",
        {"threshold_db": -20.0, "ratio": 8.0, "attack_ms": 5.0, "release_ms": 120.0, "knee_db": 0.0},
        x,
    )

    def peak(signal: np.ndarray, start: float, stop: float) -> float:
        return float(np.max(np.abs(signal[int(start * SR) : int(stop * SR)])))

    intro_before, intro_after = peak(x, 0.2, 0.9), peak(y, 0.2, 0.9)
    assert abs(db(intro_after) - db(intro_before)) < 0.5, "material below the threshold moved"

    burst_before, burst_after = peak(x, 1.15, 1.25), peak(y, 1.15, 1.25)
    reduction = db(burst_before) - db(burst_after)
    # -1 dBFS input against a -20 dB threshold at 8:1 is 19 dB over, so ~16.6 dB of reduction.
    assert 12.0 < reduction < 20.0, f"expected ~16.6 dB of reduction, got {reduction:.1f}"

    tail = peak(y, 4.0, 4.9)
    assert abs(db(tail) - db(peak(x, 4.0, 4.9))) < 1.0, "release did not return to unity"


def test_compressor_leaves_quiet_material_alone():
    x = stereo(sine(300.0, 1.0, amp=0.01))
    y = module_output("compress", {"threshold_db": -20.0, "ratio": 8.0}, x)
    assert abs(db(rms(y)) - db(rms(x))) < 0.5


def test_duck_reduces_level_under_its_own_low_band():
    n = int(2.0 * SR)
    t = np.arange(n) / SR
    tone = 0.2 * np.sin(2 * np.pi * 200 * t)
    kick = np.zeros(n, dtype=np.float32)
    for start in (0.2, 0.7, 1.2, 1.7):
        i = int(start * SR)
        seg = int(0.12 * SR)
        kick[i : i + seg] = (0.8 * np.sin(2 * np.pi * 55 * np.arange(seg) / SR) * np.hanning(seg)).astype(np.float32)
    x = stereo((tone + kick).astype(np.float32))
    flat = module_output("duck", {"depth_db": 0.0}, x)
    ducked = module_output("duck", {"depth_db": -12.0, "threshold_db": -30.0, "range_db": 10.0}, x)
    assert db(rms(ducked)) < db(rms(flat)) - 1.0


# --------------------------------------------------------------------------- stereo
def test_width_changes_stereo_correlation():
    x = np.stack([noise(1.0, seed=5), noise(1.0, seed=6)], axis=1)
    assert abs(correlation(x)) < 0.1
    narrow = module_output("width", {"width": 0.4}, x)
    wide = module_output("width", {"width": 2.0}, x)
    assert correlation(narrow) > 0.3
    assert correlation(wide) < -0.3


def test_width_zero_is_mono():
    x = np.stack([noise(0.5, seed=7), noise(0.5, seed=8)], axis=1)
    y = module_output("width", {"width": 0.0}, x)
    assert np.allclose(y[:, 0], y[:, 1], atol=1e-7)


def test_pingpong_alternates_hard_between_channels():
    x = stereo(sine(220.0, 2.4, amp=0.3))
    y = module_output("autopan", {"shape": "pingpong", "rate": "1/4", "bpm": 100.0, "depth": 1.0}, x)
    win = int(0.02 * SR)
    left = np.array([rms(y[i : i + win, 0]) for i in range(0, y.shape[0] - win, win)])
    right = np.array([rms(y[i : i + win, 1]) for i in range(0, y.shape[0] - win, win)])
    # Somewhere the left is far above the right, and somewhere the reverse: that is a ping-pong,
    # not a pan. A sine sweep would never reach either ratio.
    assert np.max(left / (right + 1e-6)) > 4.0
    assert np.max(right / (left + 1e-6)) > 4.0


def _balance_crossings(y: np.ndarray, win_s: float = 0.01) -> int:
    """How many times the channel balance changes sign — one pair per side-to-side swap."""
    win = int(win_s * SR)
    frames = y[: y.shape[0] // win * win].astype(np.float64).reshape(-1, win, 2)
    left = np.sqrt(np.mean(frames[:, :, 0] ** 2, axis=1))
    right = np.sqrt(np.mean(frames[:, :, 1] ** 2, axis=1))
    bal = np.log(left + 1e-12) - np.log(right + 1e-12)
    return int(np.sum(np.diff(np.sign(bal)) != 0))


def test_autopan_rate_is_the_time_per_side_not_a_full_cycle():
    """``rate`` is one side-to-side excursion, so "1/4" swaps channels on quarter notes.

    Reading it as a full LFO cycle made every ping-pong alternate at *twice* its stated rate:
    pingpong-lounge said "on the quarter" and did eighths, dub-smear said "half-note" and did
    quarters. Measured here from the audio, not from the arithmetic, because the arithmetic is
    what was wrong.
    """
    bpm = 120.0  # one beat = 0.5 s
    x = stereo(sine(220.0, 4.0, amp=0.3))
    y = module_output("autopan", {"shape": "pingpong", "rate": "1/4", "bpm": bpm, "depth": 1.0}, x)
    crossings = _balance_crossings(y)
    # 4 s / 1.0 s full cycle = 4 cycles = 8 crossings. Twice-rate would be ~16.
    assert 7 <= crossings <= 9, f"{crossings} crossings, expected 8 (a swap every quarter)"


def test_autopan_starts_at_centre_so_a_render_enters_the_effect():
    """A render must enter the pan, not begin already hard-panned mid-swing.

    dub-smear shipped with phase 0.25, which puts sin at its peak on sample 0: the file opened
    pinned to one side with a truncated first cycle, heard as the loop starting rushed.
    """
    x = stereo(sine(220.0, 1.0, amp=0.3))
    base = {"shape": "pingpong", "rate": "1/2", "bpm": 90.0, "depth": 0.5}
    head = module_output("autopan", {**base, "phase": 0.0}, x)[: int(0.02 * SR)]
    mid = module_output("autopan", {**base, "phase": 0.25}, x)[: int(0.02 * SR)]
    assert abs(_balance_db(head)) < 1.0, "phase 0 must open at centre"
    assert abs(_balance_db(mid)) > 3.0, "phase 0.25 opens hard-panned"


def _balance_db(y: np.ndarray) -> float:
    left = float(np.sqrt(np.mean(y[:, 0].astype(np.float64) ** 2)))
    right = float(np.sqrt(np.mean(y[:, 1].astype(np.float64) ** 2)))
    return 20.0 * math.log10((left + 1e-12) / (right + 1e-12))


def test_builtin_flavors_alternate_at_the_rate_their_description_claims():
    """The flavors' own copy is the spec: "on the quarter" and "half-note" must be true."""
    from djset.effects.flavors import load_flavor

    cases = {"pingpong-lounge": 1.0, "dub-smear": 2.0}  # beats per side
    for name, beats in cases.items():
        chain = load_flavor(name)
        pan = next(m for m in chain.modules if m.to_json()["type"] == "autopan")
        params = pan.to_json()
        x = stereo(sine(220.0, 8.0, amp=0.3))
        y = module_output("autopan", {**params, "depth": 1.0}, x)
        expected = 8.0 / (beats * 60.0 / params["bpm"])  # one sign change per side-to-side swap
        assert abs(_balance_crossings(y) - expected) <= 2, (
            f"{name}: {_balance_crossings(y)} crossings, expected {expected:.0f} "
            f"({beats} beats per side)"
        )



# --------------------------------------------------------------------------- space / texture
def test_reverb_is_deterministic_and_seeded():
    x = stereo(sine(440.0, 0.5, amp=0.2))
    a = module_output("reverb", {"seed": 1, "wet": 0.5, "decay_s": 0.6}, x)
    b = module_output("reverb", {"seed": 1, "wet": 0.5, "decay_s": 0.6}, x)
    c = module_output("reverb", {"seed": 2, "wet": 0.5, "decay_s": 0.6}, x)
    assert np.array_equal(a, b)
    assert not np.array_equal(a, c)


def test_reverb_is_stereo_decorrelated():
    x = stereo(sine(440.0, 0.5, amp=0.2))
    y = module_output("reverb", {"wet": 1.0, "decay_s": 0.8}, x)
    assert correlation(y) < 0.5


def test_reverb_rings_after_the_input_ends():
    x = stereo(sine(440.0, 0.3, amp=0.2))
    result = render_chain(x, SR, make_chain({"type": "reverb", "wet": 0.5, "decay_s": 1.0}))
    assert result.audio.shape[0] > x.shape[0] + SR // 2
    assert rms(result.audio[x.shape[0] :]) > 1e-5


def test_bitcrush_quantises_to_the_requested_depth():
    x = stereo(sine(300.0, 0.5, amp=0.5))
    y = module_output("bitcrush", {"bits": 4, "downsample": 1, "mix": 1.0}, x)
    values = np.unique(np.round(y[:, 0], 6))
    assert values.size <= 17, f"4 bits gives at most 17 levels, got {values.size}"
    assert harmonic_ratio(y, 300.0) > harmonic_ratio(x, 300.0)


def test_granular_preserves_length_and_changes_texture():
    x = stereo(noise(1.0, seed=9))
    y = module_output("granular", {"grain_ms": 60.0, "overlap": 0.5, "smear": 0.5, "wet": 1.0}, x)
    assert y.shape == x.shape
    assert not np.allclose(y, x, atol=1e-4)


# --------------------------------------------------------------------------- time / pitch
def test_time_stretch_changes_length_by_the_rate():
    x = stereo(sine(220.0, 2.0, amp=0.2))
    y = module_output("stretch", {"rate": 1.5}, x)
    assert abs(y.shape[0] - x.shape[0] / 1.5) < 0.03 * x.shape[0]


def test_keylock_pitch_shift_moves_the_fundamental():
    x = stereo(sine(220.0, 1.0, amp=0.2))
    y = module_output("stretch", {"semitones": 12.0, "keylock": True}, x)
    freqs, mag = spectrum(y)
    peak = float(freqs[int(np.argmax(mag))])
    assert 420.0 < peak < 460.0, f"expected ~440 Hz, got {peak:.0f}"


def test_repitch_mode_moves_pitch_and_length_together():
    """A turntable at double speed: an octave up and half the samples."""
    x = stereo(sine(220.0, 1.0, amp=0.2))
    y = module_output("stretch", {"semitones": 12.0, "keylock": False}, x)
    assert abs(y.shape[0] - x.shape[0] / 2) < 0.02 * x.shape[0]
    freqs, mag = spectrum(y)
    peak = float(freqs[int(np.argmax(mag))])
    assert 400.0 < peak < 480.0, f"expected ~440 Hz, got {peak:.0f}"


# --------------------------------------------------------------------------- engine properties
@pytest.mark.parametrize(
    "kind,params",
    [
        ("filter", {"mode": "highpass", "freq": 120.0}),
        ("eq", {"bands": [{"kind": "peaking", "freq": 800.0, "gain_db": 6.0, "q": 1.0}]}),
        ("compress", {"threshold_db": -25.0, "ratio": 4.0}),
        ("saturate", {"drive_db": 9.0}),
        ("width", {"width": 1.6}),
        ("autopan", {"shape": "pingpong", "rate": "1/8", "bpm": 120.0, "depth": 0.9}),
        ("reverb", {"wet": 0.4, "decay_s": 0.5}),
        ("bitcrush", {"bits": 6, "downsample": 3}),
        ("duck", {"depth_db": -8.0}),
    ],
)
def test_streaming_modules_are_block_invariant(kind, params):
    """A block boundary must not change a single sample beyond float rounding."""
    x = np.stack([noise(1.5, seed=11), noise(1.5, seed=12)], axis=1)
    whole = module_output(kind, params, x)
    blocked = module_output(kind, params, x, block=4096)
    assert whole.shape == blocked.shape
    assert np.allclose(whole, blocked, atol=1e-5, rtol=0), f"{kind} is not block invariant"


def test_render_is_deterministic():
    x = np.stack([noise(1.0, seed=13), noise(1.0, seed=14)], axis=1)
    chain = load_flavor("dub-smear")
    a = render_chain(x, SR, chain).audio
    b = render_chain(x, SR, chain).audio
    assert np.array_equal(a, b)


def test_master_holds_the_ceiling_for_every_flavor():
    """Every built-in flavor, on a hot signal: never above -1.0 dBTP."""
    from djset.mix.dsp import true_peak_db

    n = int(3.0 * SR)
    t = np.arange(n) / SR
    hot = np.stack(
        [
            0.7 * np.sin(2 * np.pi * 80 * t) + 0.4 * np.sin(2 * np.pi * 1500 * t),
            0.7 * np.sin(2 * np.pi * 82 * t) + 0.4 * np.sin(2 * np.pi * 1700 * t),
        ],
        axis=1,
    ).astype(np.float32)
    for name in flavor_names():
        result = render_chain(hot, SR, load_flavor(name))
        peak = true_peak_db(result.audio, SR)
        assert peak <= -1.0 + 0.05, f"{name} left the rack at {peak:.2f} dBTP"
        if result.report.master.lufs_target is not None:
            shortfall = abs((result.report.master.lufs_out or -99) - result.report.master.lufs_target)
            assert shortfall <= 1.5 or result.report.warnings, f"{name} missed loudness silently"


def test_loudness_meter_matches_pyloudnorm():
    import pyloudnorm

    x = np.stack([noise(6.0, seed=15), noise(6.0, seed=16)], axis=1) * 3.0
    meter = LoudnessMeter(SR, 2)
    for i in range(0, x.shape[0], 4096):
        meter.push(x[i : i + 4096])
    mine = meter.integrated_loudness()
    reference = pyloudnorm.Meter(SR).integrated_loudness(x.astype(np.float64))
    assert mine is not None
    assert abs(mine - reference) < 0.15, f"streaming {mine:.2f} vs pyloudnorm {reference:.2f}"


def test_master_reports_a_shortfall_instead_of_hiding_it():
    """A click train: almost no integrated loudness, near-full-scale peaks. Getting it to -6
    LUFS needs +30 dB of gain, which the ceiling refuses, so the loudness lands short and the
    report has to say so rather than claim the target was hit."""
    x = np.zeros((int(2.0 * SR), 2), dtype=np.float32)
    for start in range(0, x.shape[0], SR // 4):
        x[start, :] = 0.99
    result = render_chain(x, SR, make_chain({"type": "master", "lufs": -6.0, "true_peak_db": -1.0}))
    master = result.report.master
    assert master.lufs_out is not None
    assert master.lufs_out < -6.0 + 0.5
    assert any("shortfall" in w or "limiter" in w for w in result.report.warnings), result.report.warnings


def test_master_stops_the_gain_rather_than_squash():
    """A click train needs +30 dB to reach -6 LUFS; the ceiling would make the limiter squash
    it flat. The gain has to stop at the cap instead, land short, and say which."""
    x = np.zeros((int(2.0 * SR), 2), dtype=np.float32)
    for start in range(0, x.shape[0], SR // 4):
        x[start, :] = 0.99
    result = render_chain(x, SR, make_chain({"type": "master", "lufs": -6.0, "true_peak_db": -1.0}))
    master = result.report.master
    assert abs(master.limiter_gr_db) <= 3.0 + 0.02, f"{master.limiter_gr_db:.2f} dB of squash"
    assert any("limiter cap" in w for w in result.report.warnings), result.report.warnings
    assert master.lufs_out is not None and master.lufs_out < -6.0 - 0.5


def test_master_max_gr_db_is_a_dial():
    """Lowering the cap trades loudness for transients, in that order and no other."""
    x = np.zeros((int(2.0 * SR), 2), dtype=np.float32)
    for start in range(0, x.shape[0], SR // 4):
        x[start, :] = 0.99
    gentle = render_chain(x, SR, make_chain(
        {"type": "master", "lufs": -6.0, "true_peak_db": -1.0, "max_gr_db": 1.0})).report.master
    hot = render_chain(x, SR, make_chain(
        {"type": "master", "lufs": -6.0, "true_peak_db": -1.0, "max_gr_db": 9.0})).report.master
    assert abs(gentle.limiter_gr_db) <= 1.0 + 0.02
    assert abs(hot.limiter_gr_db) > abs(gentle.limiter_gr_db)
    # The cap is what holds the gain back, so a tighter cap is a quieter file. (Integrated
    # loudness cannot show this on a click train: the meter gates the silence between clicks.)
    assert hot.gain_db > gentle.gain_db + 3.0


def test_empty_and_non_finite_input_are_refused():
    with pytest.raises(ValueError):
        render_chain(np.zeros((0, 2), dtype=np.float32), SR, make_chain())
    bad = np.zeros((100, 2), dtype=np.float32)
    bad[10, 0] = np.nan
    with pytest.raises(ValueError):
        render_chain(bad, SR, make_chain())


# --------------------------------------------------------------------------- memory
_MEM_SCRIPT = """
import resource, sys
import numpy as np
from djset.effects.chain import parse_chain
from djset.effects.engine import render_chain

modules = json_modules
x = np.random.default_rng(0).standard_normal((44100 * 60, 2)).astype(np.float32) * 0.1
chain = parse_chain({"modules": modules})
render_chain(x, 44100, chain, block_frames=65536)
print(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss)
"""


def test_memory_does_not_grow_with_chain_length(tmp_path: Path):
    """A nine-module chain must cost about what a one-module chain costs.

    Run in subprocesses so each peak RSS is measured from a clean process; ``ru_maxrss`` on macOS
    is in bytes. 60 s of stereo float32 is 21 MB, and the allowed delta is 80 MB — generous
    enough not to be flaky, tight enough that one signal-sized temporary per module would fail.
    """
    def peak(modules: list[dict], script: Path) -> int:
        proc = subprocess.run(
            [sys.executable, str(script)],
            input=None,
            capture_output=True,
            text=True,
            cwd=str(Path(__file__).resolve().parents[2]),
            # pytest puts the repo root on sys.path; a bare subprocess does not inherit it.
            env={**os.environ, "PYTHONPATH": str(Path(__file__).resolve().parents[2])},
            check=False,
        )
        assert proc.returncode == 0, proc.stderr[-2000:]
        return int(proc.stdout.strip().splitlines()[-1])

    one = [{"type": "filter", "freq": 100.0}]
    nine = one + [
        {"type": "eq", "bands": [{"kind": "peaking", "freq": 500.0, "gain_db": 3.0, "q": 1.0}]},
        {"type": "compress", "threshold_db": -20.0},
        {"type": "saturate", "drive_db": 6.0},
        {"type": "width", "width": 1.3},
        {"type": "autopan", "depth": 0.5},
        {"type": "bitcrush", "bits": 10, "mix": 0.3},
        {"type": "duck", "depth_db": -6.0},
        {"type": "reverb", "wet": 0.2, "decay_s": 0.6},
    ]
    # The module list is injected as a literal so each run is a clean process with one chain.
    one_script = tmp_path / "mem1.py"
    one_script.write_text(_MEM_SCRIPT.replace("json_modules", repr(one)))
    nine_script = tmp_path / "mem9.py"
    nine_script.write_text(_MEM_SCRIPT.replace("json_modules", repr(nine)))
    base = peak(one, one_script)
    many = peak(nine, nine_script)
    assert many - base < 80 * 1024 * 1024, f"chain length cost {many - base} bytes of peak RSS"


# --------------------------------------------------------------------------- flavors
@pytest.fixture()
def flavor_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    home = tmp_path / "effects-home"
    monkeypatch.setenv("DJSET_EFFECTS_HOME", str(home))
    return home


def test_builtin_flavors_all_load_and_validate():
    names = flavor_names()
    assert {"identity", "pingpong-lounge", "tape-bed", "dub-smear", "radio-edit"} <= set(names)
    for name in names:
        chain = load_flavor(name)
        assert chain.name == name
        assert parse_chain(chain.dumps()).fingerprint() == chain.fingerprint()


def test_flavor_save_show_and_list_roundtrip(flavor_home: Path):
    chain = make_chain(
        {"type": "filter", "mode": "lowpass", "freq": 8000.0},
        {"type": "master", "lufs": -14.0},
    )
    path = save_flavor("my-flavor", chain, description="a test flavor")
    assert path.is_file()
    assert "my-flavor" in flavor_names()
    info = show_flavor("my-flavor")
    assert info["source"] == "user"
    assert info["description"] == "a test flavor"
    assert info["modules"][0]["set"] == {"mode": "lowpass", "freq": 8000.0}
    loaded = load_flavor("my-flavor")
    assert loaded.fingerprint() == chain.fingerprint()


def test_user_flavor_shadows_builtin(flavor_home: Path):
    chain = make_chain({"type": "bitcrush", "bits": 5})
    save_flavor("tape-bed", chain, overwrite=True)
    assert load_flavor("tape-bed").modules[0].type == "bitcrush"


def test_flavor_save_refuses_to_overwrite_and_refuses_bad_names(flavor_home: Path):
    chain = make_chain({"type": "bitcrush", "bits": 5})
    save_flavor("dup", chain)
    with pytest.raises(ChainError):
        save_flavor("dup", chain)
    with pytest.raises(ChainError):
        save_flavor("../escape", chain)


def test_show_flavor_separates_set_from_defaults():
    info = show_flavor("tape-bed")
    compress = next(m for m in info["modules"] if m["type"] == "compress")
    assert "threshold_db" in compress["set"]
    assert compress["resolved"]["threshold_db"] == compress["set"]["threshold_db"]
    assert "release_ms" in compress["defaults"] or "release_ms" in compress["set"]


# --------------------------------------------------------------------------- loop joins
def test_crossfade_removes_the_join_click():
    from djset.effects.__main__ import _seam_report, _tile

    # 11000 frames of 110 Hz is 27.44 cycles, so the loop ends a third of a cycle away from where
    # it began: a real join. (A half-integer number of cycles would land on zero and prove
    # nothing — the first version of this test did exactly that and measured a -1 dB "click".)
    seg = stereo(sine(110.0, 0.5, amp=0.3))[:11000]
    raw, raw_joins = _tile(seg, 4, 0)
    faded, faded_joins = _tile(seg, 4, int(0.008 * SR))
    raw_report = _seam_report(raw, raw_joins)
    faded_report = _seam_report(faded, faded_joins)
    assert raw_report["worst_click_db"] > 0.0
    assert faded_report["worst_click_db"] < raw_report["worst_click_db"] - 6.0


# --------------------------------------------------------------------------- CLI
def test_cli_apply_end_to_end(tmp_path: Path, capsys, fixtures_dir: Path):
    from djset.effects.__main__ import main as effects_main

    source = fixtures_dir / "prog_am_120.wav"
    out = tmp_path / "applied.wav"
    code = effects_main(
        ["apply", str(source), "--flavor", "tape-bed", "-o", str(out), "--json"]
    )
    assert code == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["ok"] is True
    assert payload["command"] == "effects apply"
    data = payload["data"]
    assert out.is_file() and out.stat().st_size > 1000
    assert data["master"]["true_peak_out"] <= -1.0 + 0.05
    assert data["verified"]["clipped_samples"] == 0
    assert abs(data["verified"]["lufs_agreement_lu"]) <= 0.2
    assert data["chain"]["name"] == "tape-bed"


def test_cli_reports_a_usage_error_as_json(tmp_path: Path, capsys):
    from djset.effects.__main__ import main as effects_main

    code = effects_main(["apply", str(tmp_path / "missing.wav"), "--flavor", "nope", "--json"])
    assert code == 1
    payload = json.loads(capsys.readouterr().out)
    assert payload["ok"] is False
    assert payload["errors"][0]["code"] in ("effects-chain", "not-found")


def test_cli_validate_and_list(tmp_path: Path, capsys):
    from djset.effects.__main__ import main as effects_main

    chain_file = tmp_path / "chain.json"
    chain_file.write_text(json.dumps({"modules": [{"type": "filter", "freq": 90.0}]}))
    assert effects_main(["validate", str(chain_file), "--json"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["data"]["valid"] is True
    assert effects_main(["list", "--json"]) == 0
    listed = json.loads(capsys.readouterr().out)
    assert len(listed["data"]["modules"]) == len(MODULE_SPECS)


def test_cli_flavors_save_then_apply(tmp_path: Path, capsys, fixtures_dir: Path, flavor_home: Path):
    from djset.effects.__main__ import main as effects_main

    chain_file = tmp_path / "chain.json"
    chain_file.write_text(json.dumps({"modules": [{"type": "bitcrush", "bits": 12, "mix": 0.2}]}))
    assert effects_main(["flavors", "save", "crumbly", "--chain", str(chain_file), "--json"]) == 0
    saved = json.loads(capsys.readouterr().out)
    assert saved["data"]["saved"] is True
    out = tmp_path / "crumbly.wav"
    assert effects_main(["apply", str(fixtures_dir / "prog_am_120.wav"), "--flavor", "crumbly", "-o", str(out), "--json"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["data"]["chain"]["name"] == "crumbly"
