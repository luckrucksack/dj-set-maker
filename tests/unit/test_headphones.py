"""Headphone correction: the curve that ships is the curve that is applied, and nothing else is.

The interesting failure here is not a crash — it is a correction that measures right on a graph and
is quietly different in the audio (a re-normalised preamp, a band silently dropped because the
module could not build it, a crossfeed that leaks treble and blurs the stereo image). So the tests
below compare the *rendered* response against the analytic one, and check what the crossfeed does
to the two channels rather than only that it changed something.
"""

from __future__ import annotations

import numpy as np
import pytest

from djset import headphones as hp
from djset.effects.modules import build_module


def _impulse_response(module, sr: int = 48000, frames: int = 48000) -> np.ndarray:
    module.prepare(sr, 2)
    x = np.zeros((frames, 2), dtype=np.float32)
    x[0, :] = 1.0
    return module.process(x)


def _magnitude_db(y: np.ndarray, sr: int, freqs: list[float]) -> np.ndarray:
    spec = np.fft.rfft(y[:, 0])
    f = np.fft.rfftfreq(len(y), 1.0 / sr)
    out = []
    for hz in freqs:
        i = int(np.argmin(np.abs(f - hz)))
        out.append(20.0 * np.log10(max(abs(spec[i]), 1e-12)))
    return np.asarray(out)


def test_profiles_ship_and_are_well_formed() -> None:
    devices = hp.devices()
    assert len(devices) >= 20, "the curated set should cover the gear people actually own"
    for d in devices:
        assert d.id and d.name and d.family
        assert d.preamp_db < 0, f"{d.name}: AutoEq preamps are headroom, so they are negative"
        assert 1 <= len(d.bands) <= 12, f"{d.name}: {len(d.bands)} bands"
        for b in d.bands:
            assert b["kind"] in {"peaking", "low_shelf", "high_shelf"}
            assert 10.0 <= b["freq"] <= 22000.0
            assert -20.0 <= b["gain_db"] <= 20.0
            assert 0.1 <= b["q"] <= 20.0


def test_source_is_attributed() -> None:
    src = hp.source()
    assert src["name"] == "AutoEq"
    assert src["licence"] == "MIT"
    assert "oratory1990" in src["measurements"]


def test_find_resolves_id_name_and_fragment() -> None:
    by_id = hp.find("sennheiser-hd-600")
    assert by_id.name == "Sennheiser HD 600"
    assert hp.find("Sennheiser HD 600").id == by_id.id
    assert hp.find("hd 600").id == by_id.id
    assert hp.find("solo pro").id == "beats-solo-pro"
    with pytest.raises(KeyError):
        hp.find("no such headphone")
    with pytest.raises(KeyError):
        hp.find("")


def test_find_refuses_to_guess_between_candidates() -> None:
    # 'hd 6' matches HD 600 / 650 / 6XX; picking one silently would be the wrong answer twice a day.
    with pytest.raises(KeyError) as exc:
        hp.find("hd 6")
    assert "matches" in str(exc.value)


@pytest.mark.parametrize("model", ["sennheiser-hd-600", "beats-studio3-wireless", "sony-wh-1000xm5"])
def test_rendered_response_matches_the_analytic_curve(model: str) -> None:
    profile = hp.find(model)
    module = build_module("headphones", {"model": model, "crossfeed": 0.0, "width": 1.0})
    y = _impulse_response(module)
    freqs = [30.0, 100.0, 1000.0, 3000.0, 10000.0]
    measured = _magnitude_db(y, 48000, freqs)
    analytic = hp.response(profile, freqs, 48000)
    assert np.allclose(measured, analytic, atol=0.1), (
        f"{profile.name}: rendered {np.round(measured, 2)} vs analytic {np.round(analytic, 2)}"
    )


def test_preamp_is_applied_not_renormalised() -> None:
    profile = hp.find("sennheiser-hd-600")
    module = build_module("headphones", {"model": profile.id, "crossfeed": 0.0, "width": 1.0})
    y = _impulse_response(module, frames=4800)
    # The DC-ish gain of the whole chain cannot be the preamp alone (the bands have gain), so the
    # invariant is the analytic curve at 1 kHz, which already contains the preamp.
    measured = _magnitude_db(y, 48000, [1000.0])[0]
    assert measured == pytest.approx(hp.response(profile, [1000.0], 48000)[0], abs=0.1)
    assert any("preamp" in n for n in module.notes)


def test_crossfeed_moves_low_frequencies_across_and_leaves_high_ones_alone() -> None:
    """The Bauer cue: bass is shared between the ears, treble stays put. If treble leaks, the
    image blurs — which is the failure this parameter can have."""
    sr = 48000
    frames = 48000

    def opposite_share(hz: float, crossfeed: float) -> float:
        module = build_module(
            "headphones", {"model": "sennheiser-hd-600", "crossfeed": crossfeed, "width": 1.0}
        )
        module.prepare(sr, 2)
        t = np.arange(frames) / sr
        tone = np.sin(2 * np.pi * hz * t).astype(np.float32)
        x = np.stack([tone, np.zeros_like(tone)], axis=1)
        y = module.process(x)
        tail = slice(frames // 2, None)
        return float(np.sqrt(np.mean(y[tail, 1] ** 2)) / max(np.sqrt(np.mean(y[tail, 0] ** 2)), 1e-12))

    assert opposite_share(60.0, 0.0) == pytest.approx(0.0, abs=1e-6)
    low = opposite_share(60.0, 0.6)
    high = opposite_share(8000.0, 0.6)
    assert low > 0.05, f"crossfeed should put bass in the far ear, got {low:.3f}"
    assert high < low / 4.0, f"crossfeed must not smear treble: low {low:.3f} high {high:.3f}"


def test_crossfeed_is_monotonic_and_bounded() -> None:
    def share(crossfeed: float) -> float:
        module = build_module(
            "headphones", {"model": "akg-k371", "crossfeed": crossfeed, "width": 1.0}
        )
        module.prepare(48000, 2)
        t = np.arange(24000) / 48000
        tone = np.sin(2 * np.pi * 80 * t).astype(np.float32)
        x = np.stack([tone, np.zeros_like(tone)], axis=1)
        y = module.process(x)
        return float(np.sqrt(np.mean(y[12000:, 1] ** 2)) / max(np.sqrt(np.mean(y[12000:, 0] ** 2)), 1e-12))

    a, b, c = share(0.2), share(0.6), share(1.0)
    assert a < b < c
    assert c < 1.0, "crossfeed is a feed, never a swap"


def test_width_zero_collapses_to_mono_through_the_correction() -> None:
    """Width acts on the side signal *after* the correction, so the invariant is the mid path:
    a width-0 render must equal the same chain fed the mono sum twice."""
    rng = np.random.default_rng(0)
    x = rng.standard_normal((24000, 2)).astype(np.float32)
    mid = 0.5 * (x[:, 0] + x[:, 1])
    mono = np.stack([mid, mid], axis=1)

    def run(signal: np.ndarray, width: float) -> np.ndarray:
        m = build_module("headphones", {"model": "sennheiser-hd-600", "crossfeed": 0.0, "width": width})
        m.prepare(48000, 2)
        return m.process(signal)

    narrow = run(x, 0.0)
    reference = run(mono, 1.0)
    assert np.allclose(narrow[:, 0], narrow[:, 1], atol=1e-6)
    assert np.allclose(narrow[:, 0], reference[:, 0], atol=1e-4)
    def side_rms(width: float) -> float:
        y = run(x, width)
        side = 0.5 * (y[:, 0] - y[:, 1])
        return float(np.sqrt(np.mean(side**2)))

    # Side scaling is linear in ``width``, and the correction is identical on both channels, so
    # 1.6x the width must be exactly 1.6x the side — not merely "wider".
    assert side_rms(1.6) == pytest.approx(1.6 * side_rms(1.0), rel=1e-4)


def test_a_band_above_nyquist_is_clamped_and_reported() -> None:
    module = build_module("headphones", {"model": "sennheiser-hd-600", "crossfeed": 0.0, "width": 1.0})
    module.prepare(16000, 2)  # 10 kHz shelf sits above 0.45 * 16000 = 7.2 kHz
    assert any("Hz" in n and "limit" in n for n in module.notes)


# --------------------------------------------------------------------------- the target, per device
# 26 entries share a measurement rig and a target; one does not. That exception is safe only while
# it is *carried* by the data rather than remembered by a human, because the failure mode is silent:
# every field goes to "" at some refactor seam, two curves from different rigs come out looking
# identical, and somebody compares them. These tests are the thing that stops that.

def test_every_device_carries_its_own_target_and_rig() -> None:
    from djset.headphones import catalogue

    for device in catalogue.devices():
        assert device.target, f"{device.id} has no target — its gains have no scale to belong to"
        assert device.rig, f"{device.id} has no rig — a target alone does not say what it is on"


def test_the_catalogue_is_not_uniform_and_is_mostly_on_one_line() -> None:
    from djset.headphones import catalogue

    dominant = catalogue.dominant_target()
    assert dominant, "no dominant target means there is no baseline to be an exception to"
    odd = [d for d in catalogue.devices() if d.target != dominant]
    assert odd, "the catalogue reads as uniform; delete this test deliberately, not by accident"
    # 26 against 1 is a labelled exception. 13 against 14 would be two incompatible sets sharing a
    # file while pretending to be one, which is the thing this whole mechanism exists to prevent.
    assert len(odd) < len(catalogue.devices()) / 2


def test_beats_studio_pro_is_the_5128_exception() -> None:
    from djset.headphones import catalogue

    device = next(d for d in catalogue.devices() if d.id == "beats-studio-pro")
    assert "5128" in device.target, device.target
    assert "5128" in device.rig, device.rig
    assert device.anc == "unverified", "the ANC state is unknown and must stay unsaid"
    assert device.usable_band_hz == 10000.0  # AutoEq's fit limit, not a transport cap


def test_the_target_survives_every_seam_it_crosses() -> None:
    """catalogue entry -> Profile -> HeadphoneProfile -> as_dict() -> the listing row."""
    profile = hp.load_profile("beats-studio-pro")
    assert profile.target == "5128 (AutoEq's Rtings target)"
    assert profile.rig == "Bruel & Kjaer 5128 over-ear"

    as_dict = profile.as_dict()
    assert as_dict["target"] == profile.target
    assert as_dict["rig"] == profile.rig

    listed = {row["name"]: row for row in hp.list_profiles()}
    assert listed["beats-studio-pro"]["target"] == profile.target
    assert listed["beats-studio-pro"]["rig"] == profile.rig
    # And the majority is still on the other target, so the listing shows both lines at once.
    assert len({row["target"] for row in listed.values()}) == 2


def test_a_foreign_target_says_so_out_loud() -> None:
    chain = hp.HeadphoneChain(hp.Settings(), profile=hp.load_profile("beats-studio-pro"))
    chain.prepare(44100, 2)
    note = " ".join(chain.notes)
    assert "5128" in note, note
    assert "do not compare" in note.lower(), note

    # A profile on the dominant target gets no such note: a warning that always fires is noise.
    other = hp.HeadphoneChain(hp.Settings(), profile=hp.load_profile("sennheiser-hd-600"))
    other.prepare(44100, 2)
    assert "do not compare" not in " ".join(other.notes).lower()


def test_no_profile_is_fitted_above_the_fit_limit() -> None:
    """AutoEq averages above 10 kHz rather than fitting, so nothing here should aim there.

    The clamp would drop an 11 kHz band and say so, but the shipped catalogue should not be in
    that state to begin with: a curve that reaches past the limit is a curve built on a different
    method than the one this module claims to follow.
    """
    from djset.headphones import catalogue

    limit = catalogue.FIT_LIMIT_HZ
    assert limit == 10000.0, "the fit limit is AutoEq's, not a dial to be nudged"

    for device in catalogue.devices():
        assert device.usable_band_hz == limit, f"{device.id} carries band {device.usable_band_hz}"
        for band in device.bands:
            assert float(band["freq"]) <= limit, (
                f"{device.id}: a band at {band['freq']:g} Hz is above the {limit:g} Hz fit limit"
            )
