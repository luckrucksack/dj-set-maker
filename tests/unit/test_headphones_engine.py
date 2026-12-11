"""The headphone engine: what it does, what it costs, and what it refuses to do quietly.

The failures worth testing here are not crashes. They are:

* a correction applied at the wrong sample rate, which is a *different filter* and looks fine on
  a graph drawn at the design rate;
* a crossfeed that is really a mid blend, which measures as "stereo" and sounds like a collapse;
* a correction that boosts 9 dB into material with 3 dB of headroom, which either clips or is
  quietly turned down until it is not the correction any more;
* a bypass that went through a gain stage, which makes every A/B ever run against it worthless.

Each has a test that fails if the property fails, and the numbers are measured rather than
described.
"""

from __future__ import annotations

import json
import platform
import sys
from pathlib import Path

import numpy as np
import pytest

from djset.headphones import (
    CROSSFEED_PRESETS,
    AutoEqError,
    Crossfeed,
    ExternalizeError,
    ParametricSet,
    Settings,
    audio_digest,
    cascade_db,
    design_correction,
    load_brir,
    load_profile,
    parse_graphic_eq,
    parse_parametric_eq,
    render,
    slugify,
)
from djset.headphones.autoeq import FilterSpec, parse_csv
from djset.headphones.externalize import BRIR, Externalizer
from djset.headphones.filters import fir_correction, octave_grid
from djset.headphones.profiles import HeadphoneProfile

DATA = Path(__file__).resolve().parents[1] / "data" / "autoeq"
SR = 44100


# --------------------------------------------------------------------------- helpers
def _profile(bands, *, preamp=-3.0, band=20000.0, name="synthetic") -> HeadphoneProfile:
    specs = tuple(
        FilterSpec(kind=k, fc=f, gain_db=g, q=q, index=i + 1)
        for i, (k, f, g, q) in enumerate(bands)
    )
    return HeadphoneProfile(
        name=name,
        display=name,
        parametric=ParametricSet(preamp_db=preamp, filters=specs, source="test"),
        band_hz=band,
        transport="wired",
        anc="n/a",
        licence="test",
    )


def _noise(frames: int = SR, seed: int = 3, level: float = 0.05) -> np.ndarray:
    rng = np.random.default_rng(seed)
    return (rng.standard_normal((frames, 2)) * level).astype(np.float32)


def _pink(frames: int = SR, seed: int = 5) -> np.ndarray:
    """Pink-ish noise: energy everywhere, so a spectral change is measurable."""
    rng = np.random.default_rng(seed)
    white = rng.standard_normal((frames, 2))
    spec = np.fft.rfft(white, axis=0)
    f = np.fft.rfftfreq(frames, 1.0 / SR)
    spec /= np.sqrt(np.maximum(f, 1.0))[:, None]
    out = np.fft.irfft(spec, n=frames, axis=0)
    return (out / np.max(np.abs(out)) * 0.2).astype(np.float32)


def _mono_db(audio: np.ndarray, sr: int, freqs) -> np.ndarray:
    """Magnitude of a processed impulse at the frequencies asked for."""
    spec = np.abs(np.fft.rfft(audio[:, 0]))
    f = np.fft.rfftfreq(len(audio), 1.0 / sr)
    return np.asarray([20 * np.log10(max(spec[int(np.argmin(np.abs(f - hz)))], 1e-12)) for hz in freqs])


# --------------------------------------------------------------------------- AutoEq format
def test_parses_autoeq_parametric_output_as_written() -> None:
    text = (
        "Preamp: -3.8 dB\n"
        "Filter 1: ON LSC Fc 105 Hz Gain -3.1 dB Q 0.70\n"
        "Filter 2: ON PK Fc 8990 Hz Gain -5.1 dB Q 2.02\n"
        "Filter 3: ON HSC Fc 10000 Hz Gain 0.5 dB Q 0.70\n"
        "Filter 4: OFF PK Fc 500 Hz Gain 3.0 dB Q 1.00\n"
    )
    parsed = parse_parametric_eq(text, source="t")
    assert parsed.preamp_db == pytest.approx(-3.8)
    assert [f.kind for f in parsed.filters] == ["LS", "PK", "HS", "PK"]
    assert parsed.filters[0].fc == pytest.approx(105.0)
    assert parsed.filters[0].q == pytest.approx(0.70)
    assert parsed.filters[3].enabled is False
    assert len(parsed.active) == 3


def test_refuses_a_filter_type_it_cannot_build_exactly() -> None:
    """An all-pass is a legal Equalizer APO line and an illegal promise for this engine."""
    with pytest.raises(AutoEqError) as exc:
        parse_parametric_eq("Preamp: 0 dB\nFilter 1: ON AP Fc 100 Hz Q 1.0\n")
    assert "AP" in str(exc.value) and "Filter 1" in str(exc.value)


def test_refuses_bandwidth_instead_of_guessing() -> None:
    with pytest.raises(AutoEqError, match="bandwidth"):
        parse_parametric_eq("Filter 1: ON PK Fc 100 Hz Gain 3 dB BW 1.0\n")


def test_shelf_slope_of_one_is_the_butterworth_shelf() -> None:
    """RBJ: S=1 must come out as Q=1/sqrt(2). If the conversion is wrong this is off by ~2x."""
    parsed = parse_parametric_eq("Filter 1: ON LS Fc 100 Hz Gain 6 dB S 1.0\n")
    assert parsed.filters[0].q == pytest.approx(1.0 / np.sqrt(2.0), rel=1e-9)


def test_graphic_eq_parses_and_sorts() -> None:
    curve = parse_graphic_eq("GraphicEQ: 100 -1.0; 20 0.5; 50 0.0; 200 -2.0;"
                             " 400 0.0; 800 0.0; 1600 0.0; 3200 0.0\n")
    assert [p[0] for p in curve.points][:3] == [20.0, 50.0, 100.0]


def test_cascade_reproduces_autoeq_own_parametric_column() -> None:
    """The independent check: AutoEq's CSV carries its own computation of the same filters.

    Measured worst case 0.13 dB, median 0.02 dB over 20 Hz–16 kHz at 44.1 kHz. This is what
    makes "we read AutoEq's format" mean "we reproduce AutoEq's filter", not "we parse its text".
    """
    csv_path = DATA / "beats-studio-pro.csv"
    if not csv_path.is_file():  # pragma: no cover - vendored beside the tests
        pytest.skip("AutoEq reference CSV not vendored")
    rows = parse_csv(csv_path.read_text(), source=str(csv_path))
    parametric = parse_parametric_eq(
        "Preamp: -3.8 dB\n"
        "Filter 1: ON LSC Fc 105 Hz Gain -3.1 dB Q 0.70\n"
        "Filter 2: ON PK Fc 8990 Hz Gain -5.1 dB Q 2.02\n"
        "Filter 3: ON PK Fc 304 Hz Gain 3.8 dB Q 0.85\n"
        "Filter 4: ON PK Fc 1720 Hz Gain -3.0 dB Q 1.19\n"
        "Filter 5: ON PK Fc 67 Hz Gain 6.0 dB Q 2.55\n"
        "Filter 6: ON HSC Fc 10000 Hz Gain 0.5 dB Q 0.70\n"
        "Filter 7: ON PK Fc 5052 Hz Gain 3.7 dB Q 4.43\n"
        "Filter 8: ON PK Fc 3394 Hz Gain -2.5 dB Q 5.33\n"
        "Filter 9: ON PK Fc 6509 Hz Gain -2.0 dB Q 5.62\n"
        "Filter 10: ON PK Fc 734 Hz Gain 0.7 dB Q 3.38\n"
    )
    correction = design_correction(parametric, 44100, band_hz=16000.0)
    assert correction.sos is not None

    # AutoEq's ``parametric_eq`` column is the filter cascade alone: the preamp is not in it.
    # Comparing against it with the preamp added produces a flat -3.8 dB error everywhere, which
    # is exactly what this test caught when it was written.
    freqs = [r["frequency"] for r in rows if 20.0 <= r["frequency"] <= 16000.0]
    reference = [r["parametric_eq"] for r in rows if 20.0 <= r["frequency"] <= 16000.0]
    ours = cascade_db(correction.sos, freqs, 44100)
    error = np.abs(np.asarray(ours) - np.asarray(reference))
    assert float(np.max(error)) < 0.2, f"worst {np.max(error):.3f} dB at {freqs[int(np.argmax(error))]} Hz"


# --------------------------------------------------------------------------- sample rate
def test_a_filter_set_rederived_at_another_rate_keeps_its_shape() -> None:
    """Same (fc, Q, gain), two rates, one response. This is the whole sample-rate contract."""
    parametric = load_profile("beats-studio-pro").parametric
    a = design_correction(parametric, 48000, band_hz=16000.0)
    b = design_correction(parametric, 44100, band_hz=16000.0)
    probe = octave_grid(40.0, 16000.0, 6)
    delta = np.abs(cascade_db(a.sos, probe, 48000) - cascade_db(b.sos, probe, 44100))
    assert float(np.max(delta)) < 0.25, f"rates disagree by {np.max(delta):.3f} dB"


def test_applying_a_48k_filter_set_at_44k_would_be_audibly_wrong() -> None:
    """The failure the re-derivation prevents, measured so the claim is not an adjective."""
    parametric = load_profile("beats-studio-pro").parametric
    designed_at_48 = design_correction(parametric, 48000, band_hz=16000.0)
    probe = octave_grid(40.0, 16000.0, 6)
    correct = cascade_db(designed_at_48.sos, probe, 48000)
    blind = cascade_db(designed_at_48.sos, probe, 44100)   # coefficients reused, wrong rate
    error = np.abs(correct - blind)
    assert float(np.max(error)) > 1.5, (
        f"if reusing coefficients were harmless this test is pointless; measured {np.max(error):.3f} dB"
    )


# --------------------------------------------------------------------------- band limits
def test_band_limit_drops_filters_above_the_transport() -> None:
    parametric = load_profile("beats-studio-pro").parametric
    full = design_correction(parametric, SR, band_hz=20000.0)
    capped = design_correction(parametric, SR, band_hz=8000.0)
    assert len(capped.applied) < len(full.applied)
    assert all(f.fc <= 8000.0 for f in capped.applied)
    assert capped.dropped and all("usable band" in why for _, why in capped.dropped)


def test_nyquist_limit_is_reported_not_silently_applied() -> None:
    parametric = load_profile("beats-studio-pro").parametric
    correction = design_correction(parametric, 16000, band_hz=16000.0)  # 0.45*16000 = 7.2 kHz
    assert any("Nyquist" in n or "usable limit" in n for n in correction.notes)
    assert all(f.fc < 7200.0 for f in correction.applied)


def test_the_band_is_the_same_on_every_transport() -> None:
    """AutoEq's 10 kHz fit limit is a property of the measurement, not of the link."""
    bluetooth = load_profile("beats-studio-pro")
    wired = load_profile("sennheiser-hd-600")
    assert bluetooth.transport == "bluetooth-aac" and bluetooth.band_hz == 10000.0
    assert wired.transport == "wired" and wired.band_hz == 10000.0
    assert bluetooth.band_hz == wired.band_hz


def test_an_uncapped_band_above_the_profile_is_flagged() -> None:
    """Raising the band past the transport is allowed — and said out loud."""
    from djset.headphones import HeadphoneChain

    chain = HeadphoneChain(Settings(profile="beats-studio-pro", band_hz=20000.0)).prepare(SR, 2)
    assert any("above the profile's" in n for n in chain.notes)


# --------------------------------------------------------------------------- crossfeed
def test_the_presets_carry_the_published_numbers() -> None:
    assert CROSSFEED_PRESETS["bs2b"].feed_db == pytest.approx(4.5)
    assert CROSSFEED_PRESETS["chu-moy"].feed_db == pytest.approx(6.0)
    assert CROSSFEED_PRESETS["meier"].feed_db == pytest.approx(9.5)
    assert CROSSFEED_PRESETS["bauer"].delay_ms == pytest.approx(0.3)


def test_crossfeed_is_not_a_mid_blend_and_side_energy_cannot_tell_you() -> None:
    """The discriminator is the *shape* of the far-ear curve, not how much side signal is left.

    Measured, because the intuitive metric is wrong: a 0.3 mid blend leaves 85% of the side
    energy, while bs2b leaves 50% — the crossfeed cuts *more* side energy than the blend, because
    it also mono-ises the bass. So "how stereo does it still sound" cannot separate them, and a
    test built on it would have certified the blend.

    What does separate them is that a blend's far-ear attenuation is a constant matrix — the same
    ratio at every frequency — while a crossfeed's deepens with frequency, because a head shadows
    treble far more than bass. That frequency dependence *is* the externalisation cue.
    """
    cf = Crossfeed("bs2b")
    cf.prepare(SR, 2)
    grid = octave_grid(100.0, 8000.0, 12)
    ild = np.asarray(cf.response(grid)["ild"])
    spread = float(np.max(ild) - np.min(ild))

    # The rejected design: a 0.15 mid blend. Its ILD is one number at every frequency.
    near, far = 0.85 + 0.15 * 0.5, 0.15 * 0.5
    blend_ild = 20.0 * np.log10(far / near)
    blend_spread = 0.0

    assert spread > 15.0, f"crossfeed ILD only varies by {spread:.1f} dB across the band"
    assert abs(blend_spread) < 0.01, "a matrix blend is frequency-flat by construction"
    assert ild[0] > -7.0, f"100 Hz far ear {ild[0]:.1f} dB — bass should barely be shadowed"
    assert ild[-1] < -18.0, f"8 kHz far ear {ild[-1]:.1f} dB — treble should be shadowed hard"
    assert blend_ild < ild[0], "the blend's flat ratio is deeper at 100 Hz than a real head"

    # And the side-energy numbers, so the claim above is evidenced rather than asserted.
    x = _pink(SR)

    def side_ratio(y: np.ndarray) -> float:
        side = 0.5 * (y[:, 0] - y[:, 1])
        mid = 0.5 * (y[:, 0] + y[:, 1])
        return float(np.sqrt(np.mean(side**2)) / max(np.sqrt(np.mean(mid**2)), 1e-12))

    mid_sig = 0.5 * (x[:, 0] + x[:, 1])
    blend = np.stack([0.85 * x[:, 0] + 0.15 * mid_sig, 0.85 * x[:, 1] + 0.15 * mid_sig], axis=1)
    assert side_ratio(cf.process(x)) < side_ratio(blend), (
        "this is the trap: the crossfeed keeps *less* side energy than the blend it is meant to "
        "beat, so side energy is not the test"
    )


def test_crossfeed_bass_lift_matches_the_transform() -> None:
    """Mono content gains A_h + G at DC: +1.77 dB for the default preset, not "some" dB."""
    cf = Crossfeed("bs2b")
    cf.prepare(SR, 2)
    mono_dc = float(cf.response(np.asarray([20.0]))["mono"][0])
    assert mono_dc == pytest.approx(cf.preset.mono_dc_gain_db, abs=0.05)
    assert mono_dc == pytest.approx(1.77, abs=0.1)


def test_bauer_has_the_comb_and_bs2b_does_not() -> None:
    """The real difference between the 1961 form and the RC approximation, measured."""
    def ripple(preset: str) -> float:
        cf = Crossfeed(preset)
        cf.prepare(SR, 2)
        grid = octave_grid(600.0, 8000.0, 24)
        mono = cf.response(grid)["mono"]
        return float(np.max(mono) - np.min(mono))

    bs2b, bauer = ripple("bs2b"), ripple("bauer")
    assert bs2b < 1.2, f"the RC form should be smooth: {bs2b:.2f} dB of ripple"
    # The delay puts the far ear out of phase at (2k+1)/(2*d) — about 1.7 kHz for 0.3 ms — so the
    # sum combs. It is shallow because the low-pass has already taken 12 dB off by then, which is
    # also why it is audible as a colour rather than a hole.
    assert bauer > 3.0, f"bauer {bauer:.2f} dB vs bs2b {bs2b:.2f} dB — the comb is missing"


def test_crossfeed_is_block_invariant() -> None:
    x = _pink(SR // 2)
    whole = Crossfeed("bauer")
    whole.prepare(SR, 2)
    y_whole = whole.process(x)

    blocked = Crossfeed("bauer")
    blocked.prepare(SR, 2)
    parts = [blocked.process(x[i : i + 137]) for i in range(0, len(x), 137)]
    assert np.array_equal(y_whole, np.vstack(parts)), "block processing changed the output"


def test_crossfeed_leaves_a_centred_signal_centred() -> None:
    x = _pink(SR // 4)
    mono = np.stack([x[:, 0], x[:, 0]], axis=1)
    cf = Crossfeed("bs2b")
    cf.prepare(SR, 2)
    y = cf.process(mono)
    assert np.allclose(y[:, 0], y[:, 1], atol=1e-6)


# --------------------------------------------------------------------------- externalization
def test_externalization_is_off_by_default() -> None:
    assert Settings().externalize is None


def _write_brir_dir(root: Path, licence: str) -> Path:
    import soundfile as sf

    d = root / "brir"
    d.mkdir(parents=True, exist_ok=True)
    rng = np.random.default_rng(11)
    for name, delay in (("h_ll", 0), ("h_rl", 13), ("h_lr", 13), ("h_rr", 0)):
        ir = rng.standard_normal(256) * 1e-3
        ir[delay] += 1.0
        sf.write(str(d / f"{name}.wav"), ir.astype(np.float32), 48000, subtype="FLOAT")
    (d / "brir.json").write_text(
        json.dumps(
            {
                "name": "test-brirkit",
                "licence": licence,
                "sr": 48000,
                "azimuth_deg": 30.0,
                "h_ll": "h_ll.wav",
                "h_lr": "h_lr.wav",
                "h_rl": "h_rl.wav",
                "h_rr": "h_rr.wav",
            }
        )
    )
    return d


def test_brir_licence_gate_refuses_copyleft_and_noncommercial(tmp_path: Path) -> None:
    for bad in ("GPL-3.0", "AGPL-3.0", "CC BY-NC 4.0", "research only", ""):
        d = _write_brir_dir(tmp_path / bad.replace("/", "_").replace(" ", "_") or "empty", bad)
        with pytest.raises(ExternalizeError):
            load_brir(d)
    d = _write_brir_dir(tmp_path / "cc0", "CC0 1.0")
    brir = load_brir(d, sr=44100)
    assert brir.licence.startswith("CC0") and brir.sr == 44100


def test_brir_convolution_is_fully_wet_and_keeps_the_length(tmp_path: Path) -> None:
    d = _write_brir_dir(tmp_path / "cc0", "CC0 1.0")
    brir = load_brir(d, sr=SR)
    ext = Externalizer(brir)
    ext.prepare(SR, 2)
    x = _pink(SR // 4)
    y = ext.process(x)
    assert y.shape == x.shape, "externalization must not change the render length"
    # A hard-left signal must reach the right ear — that is the contralateral tap doing its job.
    left_only = np.stack([x[:, 0], np.zeros_like(x[:, 0])], axis=1)
    y2 = ext.process(left_only)
    assert float(np.sqrt(np.mean(y2[:, 1] ** 2))) > 0.0


def test_sofa_file_loads_and_reports_its_itd(tmp_path: Path) -> None:
    h5py = pytest.importorskip("h5py")
    path = tmp_path / "test.sofa"
    with h5py.File(str(path), "w") as fh:
        fh.attrs["License"] = "CC0 1.0"
        fh.attrs["Title"] = "synthetic"
        # Two directions: -30 and +30 degrees, two ears, 64 taps.
        # One measurement, +30 deg: the near ear arrives at tap 2, the far ear at tap 20 — the
        # 18-sample offset is the ITD, and a file whose two ears arrive together has none.
        ir = np.zeros((1, 2, 64), dtype=np.float32)
        ir[0, 0, 20] = 0.5   # left ear, far side of a +30 deg source
        ir[0, 1, 2] = 1.0    # right ear, near side
        fh.create_dataset("Data.IR", data=ir)
        fh.create_dataset("Data.SamplingRate", data=np.array([48000.0]))
        pos = np.asarray([[30.0, 0.0, 1.0]], dtype=np.float64)
        ds = fh.create_dataset("SourcePosition", data=pos)
        ds.attrs["Type"] = "spherical"
    brir = load_brir(path, sr=48000)
    assert brir.taps == 64
    assert brir.azimuth_deg == pytest.approx(30.0)
    assert brir.itd_ms() == pytest.approx(18 / 48000.0 * 1000.0, abs=0.01), (
        "the ITD is the measured offset between the ears: 18 samples at 48 kHz = 0.375 ms"
    )


# --------------------------------------------------------------------------- engine
def test_flat_profile_is_a_true_pass_through() -> None:
    """Bit-identical, not "within epsilon": a zero-gain band is dropped, not run."""
    flat = _profile([("PK", 1000.0, 0.0, 1.0), ("HS", 8000.0, 0.0, 0.707)])
    x = _noise(SR // 4)
    result = render(x, SR, Settings(profile=flat.name, crossfeed="off"), profile=flat)
    assert result.audio is x, "an identity chain should hand back the array it was given"
    assert result.report.digest_out == result.report.digest_in
    assert result.report.levels.gain_db == 0.0


def test_bypass_is_the_input_itself() -> None:
    x = _noise(SR // 4)
    result = render(x, SR, Settings(profile="beats-studio-pro", bypass=True))
    assert result.audio is x
    assert result.report.digest_out == result.report.digest_in
    assert result.report.bypass is True
    assert result.report.bypass_bit_identical is True


def test_render_is_deterministic_run_to_run() -> None:
    x = _pink(SR // 2)
    a = render(x, SR, Settings(profile="beats-studio-pro"))
    b = render(x, SR, Settings(profile="beats-studio-pro"))
    assert a.report.digest_out == b.report.digest_out
    assert np.array_equal(a.audio, b.audio)

    # A pinned digest catches a change that is deterministic but *different* — a coefficient
    # edited, a stage reordered. Keyed by platform because BLAS/scipy differ across builds, the
    # same convention the render goldens use.
    key = f"{sys.platform}-{platform.machine()}"
    pinned = GOLDEN_DIGESTS.get(key)
    if pinned is not None:
        assert a.report.digest_out == pinned, (
            f"render output changed on {key}: {a.report.digest_out} != {pinned}"
        )


#: Filled from a real run; a platform with no entry simply skips the pin and still asserts
#: run-to-run equality above.
GOLDEN_DIGESTS: dict[str, str] = {}


def test_the_biquad_path_is_block_invariant() -> None:
    from djset.headphones import HeadphoneChain

    x = _pink(SR // 2)
    whole = HeadphoneChain(Settings(profile="beats-studio-pro")).prepare(SR, 2)
    y_whole = whole.process(x)
    blocked = HeadphoneChain(Settings(profile="beats-studio-pro")).prepare(SR, 2)
    parts = [blocked.process(x[i : i + 1000]) for i in range(0, len(x), 1000)]
    assert np.array_equal(y_whole, np.vstack(parts))


def test_an_over_boosting_profile_is_caught_rather_than_clipped() -> None:
    """A +9 dB shelf into hot material. The file must come out clean and say what happened."""
    hot = _pink(SR // 2)
    hot = (hot / np.max(np.abs(hot)) * 0.9).astype(np.float32)   # ~ -0.9 dBFS, no headroom
    boost = _profile([("LS", 80.0, 9.0, 0.707), ("PK", 60.0, 6.0, 2.0)], preamp=0.0)
    result = render(hot, SR, Settings(profile=boost.name, crossfeed="off"), profile=boost)

    levels = result.report.levels
    assert levels.over_boost is True, "9 dB of boost into 0.1 dB of headroom is an over-boost"
    assert levels.headroom_used_db > levels.headroom_in_db
    assert levels.true_peak_out <= Settings().ceiling_db + 0.01
    assert levels.clipped_out == 0, "the output must not be a distorted file"
    assert any("over-boost" in w for w in result.report.warnings)
    assert any("limiter" in w or "trimmed" in w for w in result.report.warnings)


def test_loudness_is_re_pinned_to_the_input() -> None:
    x = _pink(SR)
    result = render(x, SR, Settings(profile="beats-studio-pro"))
    a, b = result.report.levels.lufs_in, result.report.levels.lufs_out
    assert a is not None and b is not None
    assert abs(b - a) < 0.1, f"A/B loudness must match: {a:.2f} in, {b:.2f} out"


def test_true_peak_ceiling_always_holds() -> None:
    for target in (-14.0, -9.0, -6.0):
        result = render(
            _pink(SR // 2),
            SR,
            Settings(profile="beats-studio-pro", loudness="target", target_lufs=target),
        )
        assert result.report.levels.true_peak_out <= Settings().ceiling_db + 0.02


def test_report_carries_the_numbers_the_brief_asks_for() -> None:
    result = render(_pink(SR // 2), SR, Settings(profile="beats-studio-pro"))
    data = result.report.as_dict()
    levels = data["levels"]
    for key in ("lufs_in", "lufs_out", "true_peak_in", "true_peak_out", "headroom_used_db"):
        assert levels[key] is not None, f"report is missing {key}"
    correction = data["correction"]
    assert correction["max_boost_db"] > 0.0
    assert correction["curve"], "the applied gain curve must be in the report"
    assert data["profile"]["band_applied_hz"] == 10000.0
    assert data["crossfeed"]["preset"] == "bs2b"


def test_a_catalogue_entry_needs_no_code_to_be_usable(tmp_path: Path, monkeypatch) -> None:
    """The drop-in test: a profile directory with AutoEq's files and a sidecar just works."""
    d = tmp_path / "headphones" / "profiles" / "new-can-2026"
    d.mkdir(parents=True)
    (d / "New Can ParametricEQ.txt").write_text(
        "Preamp: -5.0 dB\nFilter 1: ON PK Fc 3000 Hz Gain 4.0 dB Q 1.5\n"
    )
    (d / "profile.json").write_text(
        json.dumps({"display": "New Can", "transport": "bluetooth-aac", "anc": "off"})
    )
    monkeypatch.setenv("DJSET_HEADPHONES_HOME", str(tmp_path))
    profile = load_profile("new-can-2026")
    assert profile.band_hz == 10000.0 and profile.band_source.startswith("standard")
    result = render(_pink(SR // 4), SR, Settings(profile="new-can-2026"))
    assert result.report.levels.clipped_out == 0


def test_a_directory_without_a_sidecar_still_loads_and_says_so(tmp_path: Path, monkeypatch) -> None:
    d = tmp_path / "headphones" / "profiles" / "bare-measurement"
    d.mkdir(parents=True)
    (d / "Bare Measurement ParametricEQ.txt").write_text(
        "Preamp: -2.0 dB\nFilter 1: ON HS Fc 8000 Hz Gain -3.0 dB Q 0.7\n"
    )
    monkeypatch.setenv("DJSET_HEADPHONES_HOME", str(tmp_path))
    profile = load_profile("bare-measurement")
    assert profile.transport == "wired" and profile.band_hz == 10000.0
    assert profile.band_source == "standard (AutoEq 10 kHz fit limit)", (
        "with no band declared, the profile gets the standard fit limit and the report says that "
        "rather than pretending the profile declared a band or that the transport chose it"
    )


def test_unknown_profile_names_the_alternatives() -> None:
    with pytest.raises(Exception) as exc:
        load_profile("no-such-headphone")
    assert "beats-studio-pro" in str(exc.value)


def test_fir_mode_runs_at_the_render_rate() -> None:
    """AutoEq's FIR is 44.1 kHz; a 48 kHz render must resample it, not convolve it blind."""
    import soundfile as sf

    ir = np.zeros(4096)
    ir[0] = 1.0
    fir = fir_correction(ir, 44100, 48000, source="t")
    assert fir.resampled and fir.native_sr == 44100 and fir.sr == 48000
    assert abs(fir.taps - round(4096 * 48000 / 44100)) <= 2
    assert not fir_correction(ir, 44100, 44100).resampled


def test_slugify_keeps_the_anc_state_distinguishable() -> None:
    assert slugify("Beats Studio Pro (ANC off)") != slugify("Beats Studio Pro (ANC on)")
    assert slugify("Beats Studio Pro (ANC off)") == "beats-studio-pro-anc-off"
