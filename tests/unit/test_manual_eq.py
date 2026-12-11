"""The ten-band manual EQ: composition, the summed curve, and the headroom number.

The failure this file exists to prevent is not a crash. It is a graphic EQ that quietly becomes
part of the correction — ten sliders stacked onto a parametric cascade until the summed boost eats
the headroom, the limiter engages, and the render reports "fine". So the tests are about
arithmetic that can be checked without listening:

* flat must be an exact bypass, not a cascade of ten 0 dB biquads;
* the summed curve must equal correction + manual + preamp at every frequency, or the report is
  lying about what the chain does;
* the headroom number must be the maximum of that summed curve, so it can be shown *before* a
  render rather than discovered after one;
* and the top band must admit it is mostly inaudible over AAC.
"""

from __future__ import annotations

import numpy as np
import pytest

from djset.headphones import load_profile
from djset.headphones.filters import design_correction
from djset.manual_eq import (
    BANDS_HZ,
    BAND_LABELS,
    OCTAVE_Q,
    ManualEQ,
    ManualEQError,
    band_reach,
    composite_curve,
    compose,
    headroom,
    render_manual,
)
from djset.headphones import Settings

SR = 44100
PROFILE = "beats-studio-pro"
WIRED = "sennheiser-hd-600"


def _noise(frames: int = SR, seed: int = 4, level: float = 0.06) -> np.ndarray:
    rng = np.random.default_rng(seed)
    return (rng.standard_normal((frames, 2)) * level).astype(np.float32)


def _pink(frames: int = SR, seed: int = 6) -> np.ndarray:
    rng = np.random.default_rng(seed)
    white = rng.standard_normal((frames, 2))
    spec = np.fft.rfft(white, axis=0)
    f = np.fft.rfftfreq(frames, 1.0 / SR)
    spec /= np.sqrt(np.maximum(f, 1.0))[:, None]
    out = np.fft.irfft(spec, n=frames, axis=0)
    return (out / np.max(np.abs(out)) * 0.2).astype(np.float32)


# --------------------------------------------------------------------------- shape of the object
def test_ten_bands_at_the_octave_centres() -> None:
    assert len(BANDS_HZ) == 10 == len(BAND_LABELS)
    assert BANDS_HZ[0] == 31.5 and BANDS_HZ[-1] == 16000.0
    # One octave apart: each centre is 2x the last.
    for lo, hi in zip(BANDS_HZ, BANDS_HZ[1:]):
        assert hi / lo == pytest.approx(2.0, rel=0.01)
    assert OCTAVE_Q == pytest.approx(1.4142, abs=1e-4)


def test_a_band_is_a_peaking_filter_at_its_centre() -> None:
    eq = ManualEQ.from_string("0,0,0,0,0,0,0,0,0,+6")
    assert eq.gain_at(16000.0) == pytest.approx(6.0, abs=0.05)
    assert abs(eq.gain_at(16000.0 / 2)) < 3.5, "an octave down should be well down"
    assert abs(eq.gain_at(16000.0 * 1.4)) < 3.5, "and an octave up likewise"


def test_adjacent_bands_do_not_notch_each_other() -> None:
    """Q=1.414 is chosen so one slider barely moves its neighbours. Narrower Q leaves holes."""
    eq = ManualEQ.from_string("0,0,0,0,0,+6,0,0,0,0")   # 1 kHz
    at_500 = eq.gain_at(500.0)
    at_2k = eq.gain_at(2000.0)
    assert 0.0 < at_500 < 3.5, f"the 1k slider put {at_500:+.2f} dB into 500 Hz"
    assert 0.0 < at_2k < 3.5, f"the 1k slider put {at_2k:+.2f} dB into 2 kHz"


# --------------------------------------------------------------------------- constructors
def test_three_ways_to_say_the_same_thing() -> None:
    a = ManualEQ.from_string("+3,-2,0,0,1,0,0,-1,0,+2")
    b = ManualEQ.from_list([3, -2, 0, 0, 1, 0, 0, -1, 0, 2])
    c = ManualEQ.from_dict({"31.5": 3, "63": -2, "500": 1, "4k": -1, "16000": 2})
    assert a == b == c
    assert a.moved() == [("31.5", 3.0), ("63", -2.0), ("500", 1.0), ("4k", -1.0), ("16k", 2.0)]


def test_refuses_the_wrong_number_of_bands() -> None:
    with pytest.raises(ManualEQError, match="10 bands"):
        ManualEQ.from_list([1, 2, 3])


def test_refuses_a_gain_that_is_really_a_correction() -> None:
    with pytest.raises(ManualEQError, match="correction, not a taste"):
        ManualEQ.from_string("+30,0,0,0,0,0,0,0,0,0")


# --------------------------------------------------------------------------- composition
def test_flat_is_an_exact_bypass_of_the_whole_stage() -> None:
    """Not ten 0 dB biquads — the same profile object, so the engine never sees them."""
    profile = load_profile(PROFILE)
    assert ManualEQ.flat().is_flat
    assert compose(profile, ManualEQ.flat()) is profile


def test_composition_puts_correction_first_and_sums_the_preamp() -> None:
    profile = load_profile(PROFILE)
    eq = ManualEQ.from_string("0,0,0,0,0,0,0,0,0,+2")
    eq = ManualEQ(gains_db=eq.gains_db, preamp_db=-1.0)
    merged = compose(profile, eq)

    assert merged is not profile
    n = len(profile.parametric.filters)
    assert merged.parametric.filters[:n] == profile.parametric.filters, "correction must lead"
    assert merged.parametric.filters[n:] == eq.bands(), "manual must follow"
    assert merged.parametric.preamp_db == pytest.approx(
        profile.parametric.preamp_db + eq.preamp_db
    )
    assert "manual:" in merged.notes
    # Everything else about the headphone survives composition untouched.
    assert merged.band_hz == profile.band_hz
    assert merged.transport == profile.transport
    assert merged.target == profile.target


def test_the_summed_curve_is_the_three_parts_added_up() -> None:
    """If this is off by a constant, every number in the report is off by that constant."""
    profile = load_profile(PROFILE)
    eq = ManualEQ.from_string("+3,-2,0,0,1,0,0,-1,0,+2")
    grid = [31.5, 63.0, 125.0, 250.0, 500.0, 1000.0, 2000.0, 4000.0, 8000.0, 16000.0]
    curve = composite_curve(profile, eq, grid, SR)

    for i in range(len(grid)):
        expected = curve["correction_db"][i] + curve["manual_db"][i] + curve["preamp_db"]
        assert curve["summed_db"][i] == pytest.approx(expected, abs=1e-9)

    # And the correction half really is the engine's own cascade, not a re-derivation.
    design = design_correction(profile.parametric, SR, band_hz=profile.band_hz)
    from djset.headphones.filters import cascade_db

    assert curve["correction_db"] == pytest.approx(
        list(cascade_db(design.sos, grid, SR)), abs=1e-9
    )


def test_headroom_is_the_peak_of_the_summed_curve() -> None:
    profile = load_profile(PROFILE)
    eq = ManualEQ.from_string("+6,0,0,0,0,0,0,0,0,0")
    head = headroom(profile, eq, SR)
    grid = [20.0, 31.5, 63.0, 125.0, 250.0, 500.0, 1000.0, 2000.0, 4000.0, 8000.0, 16000.0, 20000.0]
    peak = composite_curve(profile, eq, grid, SR)["peak_boost_db"]
    assert head["needed_db"] == pytest.approx(max(0.0, peak), abs=1e-9)
    assert head["manual_peak_db"] == pytest.approx(6.0, abs=0.01)
    assert head["needed_db"] > 0.0


def test_a_larger_manual_boost_asks_for_more_headroom_monotonically() -> None:
    # 250 Hz, not 31.5: the correction is already a *cut* below 50 Hz, so a small manual boost
    # there lifts the curve without lifting it above zero — and "headroom needed" is the peak
    # above 0 dB, which would correctly stay at nothing.
    profile = load_profile(PROFILE)
    prev = -99.0
    for g in (0.0, 2.0, 4.0, 6.0):
        eq = ManualEQ.from_list([0.0, 0.0, 0.0, g, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0])
        need = headroom(profile, eq, SR)["needed_db"]
        assert need > prev, f"+{g:g} dB at 250 Hz asked for {need:.2f}, not more than {prev:.2f}"
        prev = need


# --------------------------------------------------------------------------- the fit limit
def test_the_top_band_admits_most_of_it_is_above_the_fit_limit() -> None:
    """AutoEq fits to 10 kHz and averages above it, so the 16 kHz slider is mostly taste."""
    eq = ManualEQ.from_list([0.0] * 9 + [3.0])
    for name in (PROFILE, WIRED):
        rows = {r["band"]: r for r in band_reach(load_profile(name), eq, SR)}
        assert rows["16k"]["fitted"] < 0.15, (
            f"{name}: a 16 kHz band should sit almost entirely above the fit limit; "
            f"got {rows['16k']['fitted']:.2f}"
        )
        assert "fit limit" in rows["16k"]["note"]


def test_the_fit_limit_does_not_depend_on_the_transport() -> None:
    """A wired link gets the same numbers as Bluetooth: the limit belongs to the measurement."""
    eq = ManualEQ.from_list([3.0] * 10)
    bt = {r["band"]: r["fitted"] for r in band_reach(load_profile(PROFILE), eq, SR)}
    wired = {r["band"]: r["fitted"] for r in band_reach(load_profile(WIRED), eq, SR)}
    assert bt == wired


def test_bands_well_below_the_limit_are_fully_fitted() -> None:
    eq = ManualEQ.from_list([3.0] * 10)
    rows = {r["band"]: r for r in band_reach(load_profile(PROFILE), eq, SR)}
    for band in ("31.5", "63", "125", "250", "500", "1k", "2k"):
        assert rows[band]["fitted"] == pytest.approx(1.0), f"{band} should be fully fitted"
    assert rows["4k"]["fitted"] > 0.95


def test_the_honesty_note_fires_on_the_top_band_everywhere() -> None:
    from djset.manual_eq import _honesty

    with_top = ManualEQ.from_list([0.0] * 9 + [2.0])
    for name in (PROFILE, WIRED):
        notes = _honesty(load_profile(name), with_top)
        assert notes, f"{name}: a 16 kHz boost is above the fit limit and must be called out"
        assert "fit limit" in notes[0]
        assert not _honesty(load_profile(name), ManualEQ.flat()), "nothing moved, nothing to say"


# --------------------------------------------------------------------------- render
def test_manual_eq_changes_the_audio_and_stays_in_its_own_scale() -> None:
    profile = load_profile(PROFILE)
    x = _pink(SR)
    base = render_manual(x, SR, profile=profile, eq=ManualEQ.flat(), settings=Settings())
    moved = render_manual(
        x, SR, profile=profile, eq=ManualEQ.from_string("+6,0,0,0,0,0,0,0,0,0"), settings=Settings()
    )
    assert moved.report.digest_out != base.report.digest_out, "6 dB at 31.5 Hz must be audible"

    def band_energy(y: np.ndarray, lo: float, hi: float) -> float:
        spec = np.abs(np.fft.rfft(y[:, 0]))
        f = np.fft.rfftfreq(len(y), 1.0 / SR)
        return float(np.sum(spec[(f >= lo) & (f <= hi)] ** 2))

    boost = 20 * np.log10(
        np.sqrt(band_energy(moved.audio, 25, 45)) / np.sqrt(band_energy(base.audio, 25, 45))
    )
    assert 3.0 < boost < 9.0, f"a +6 dB band moved 25-45 Hz by {boost:+.1f} dB"


def test_manual_render_keeps_the_loudness_pin_and_the_ceiling() -> None:
    profile = load_profile(PROFILE)
    result = render_manual(
        _pink(SR), SR, profile=profile, eq=ManualEQ.from_string("+4,-3,0,0,2,0,0,-2,0,+2")
    )
    lv = result.report.levels
    assert abs(lv.lufs_out - lv.lufs_in) < 0.1
    assert lv.true_peak_out <= Settings().ceiling_db + 0.02
    assert lv.clipped_out == 0


def test_a_big_manual_boost_is_caught_rather_than_clipped() -> None:
    profile = load_profile(PROFILE)
    hot = _pink(SR)
    hot = (hot / np.max(np.abs(hot)) * 0.95).astype(np.float32)
    eq = ManualEQ.from_string("+12,+8,+4,0,0,0,0,0,0,0")
    result = render_manual(hot, SR, profile=profile, eq=eq, settings=Settings(crossfeed="off"))
    lv = result.report.levels
    assert lv.clipped_out == 0, "the file must not come out distorted"
    assert lv.true_peak_out <= Settings().ceiling_db + 0.02
    assert lv.limiter is True or lv.over_boost is True, (
        "17 dB of manual boost into 0.4 dB of headroom must engage something and say so"
    )
    assert any("limiter" in w.lower() or "over-boost" in w.lower() or "trimmed" in w.lower()
               for w in result.report.warnings)


def test_manual_render_is_deterministic() -> None:
    profile = load_profile(PROFILE)
    eq = ManualEQ.from_string("+2,-1,0,1,0,0,-1,0,0,+1")
    x = _pink(SR // 2)
    a = render_manual(x, SR, profile=profile, eq=eq)
    b = render_manual(x, SR, profile=profile, eq=eq)
    assert a.report.digest_out == b.report.digest_out
    assert np.array_equal(a.audio, b.audio)


def test_the_report_carries_the_manual_block() -> None:
    profile = load_profile(PROFILE)
    eq = ManualEQ.from_string("0,0,0,+3,0,0,0,0,0,0")
    data = render_manual(_pink(SR // 2), SR, profile=profile, eq=eq).as_dict()
    manual = data["manual"]
    assert manual["eq"]["gains_db"][3] == 3.0
    assert manual["composite"]["summed_db"], "the summed curve must be in the report"
    assert manual["headroom"]["needed_db"] > 0.0
    assert data["profile"]["band_applied_hz"] == 10000.0
