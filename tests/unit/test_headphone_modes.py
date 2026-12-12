"""The connection dimension: which signal path a curve is a measurement of.

The failure this guards against is specific and quiet: applying the Bluetooth curve over USB-C
because the catalogue only had one curve per device and nothing said otherwise. Every test here is
about making that visible or impossible.
"""

from __future__ import annotations

import json
import subprocess

import numpy as np
import pytest

from djset.headphones import catalogue, load_profile, modes
from djset.headphones.modes import (
    CONNECTIONS,
    UNSTATED,
    Assumed,
    Detected,
    Measured,
    Unmeasured,
    connection_from_transport,
    normalise_connection,
    resolve,
)

PROFILE = "beats-studio-pro"
UNSTATED_DEVICE = "sennheiser-hd-600"


@pytest.fixture(scope="module")
def beats():
    return load_profile(PROFILE)


@pytest.fixture(scope="module")
def unstated_device():
    return load_profile(UNSTATED_DEVICE)


# ------------------------------------------------------------------ the catalogue carries it
def test_every_device_states_which_connection_it_was_measured_on() -> None:
    """An absent table would read as 'no difference between paths', which nobody claimed."""
    for device in catalogue.devices():
        assert device.connections, f"{device.id} has no connection table"
        assert any(v.get("measured") for v in device.connections.values()), (
            f"{device.id} records no measured connection at all"
        )


def test_beats_measures_exactly_one_path_and_omits_the_others_with_a_reason(beats) -> None:
    measured = [c for c, v in beats.connections.items() if v.get("measured")]
    assert measured == ["bluetooth"], f"expected one measured path, got {measured}"
    assert set(beats.connections) <= set(CONNECTIONS), (
        "every documented path must be one of the connections the resolver understands"
    )
    for path in ("usb-c", "analog-3.5mm"):
        entry = beats.connections[path]
        assert not entry.get("measured"), f"{path} must not claim a measurement"
        assert len(str(entry.get("reason", ""))) > 80, f"{path} needs a stated reason"
        assert "fabricated" in entry["reason"], (
            f"{path}: the reason must say why reusing the Bluetooth curve is wrong"
        )


def test_the_beats_usb_profiles_are_named_where_apple_documents_them(beats) -> None:
    assert beats.usb_profiles == ("beats-signature", "entertainment", "conversation")


# ------------------------------------------------------------------ the three verdicts
def test_bluetooth_transport_gets_the_measured_curve(beats) -> None:
    r = resolve(beats, "bluetooth")
    assert isinstance(r, Measured)
    assert r.connection == "bluetooth"
    assert "Rtings" in r.basis_note, "a measured verdict has to name the measurement it rests on"


def test_usb_c_returns_no_measurement_rather_than_the_bluetooth_curve(beats) -> None:
    r = resolve(beats, "usb-c")
    assert isinstance(r, Unmeasured), "USB-C must not resolve to a curve"
    assert r.requested == "usb-c"
    assert r.measured_in == "bluetooth"
    assert "fabricated" in r.reason
    # The nearest curve is offered for display, and named as the nearest, never as the answer.
    assert r.nearest is beats
    assert "nearest_not_applied" in r.as_dict()


def test_an_unmeasured_result_cannot_be_mistaken_for_a_curve() -> None:
    """The type gate: no ``profile`` attribute, so code reaching for bands fails where it does."""
    r = resolve(load_profile(PROFILE), "usb-c")
    assert isinstance(r, Unmeasured)
    assert not hasattr(r, "profile"), (
        "Unmeasured must not expose .profile — a caller that wants bands has to handle the "
        "absence, not get a HeadphoneProfile and use it by accident"
    )
    with pytest.raises(AttributeError):
        r.profile  # type: ignore[attr-defined]


def test_analog_is_its_own_unmeasured_path(beats) -> None:
    r = resolve(beats, "analog-3.5mm")
    assert isinstance(r, Unmeasured)
    assert "battery" in r.reason, "the 3.5 mm reason rests on Apple's no-battery-power statement"


# ------------------------------------------------------------------ the labelled fallback
def test_accepting_an_unmeasured_path_yields_a_labelled_assumption(beats) -> None:
    r = resolve(beats, "usb-c", accept_unmeasured=True, usb_profile="entertainment")
    assert isinstance(r, Assumed)
    assert not isinstance(r, Measured), "an accepted fallback must never become 'measured'"
    assert r.measured_in == "bluetooth"
    assert r.used_for == "usb-c"
    assert r.usb_profile == "entertainment"
    assert "not a measurement of this one" in r.reason
    assert r.as_dict()["basis"] == "assumed"


def test_a_device_with_no_stated_connection_is_assumed_when_you_name_one(unstated_device) -> None:
    r = resolve(unstated_device, "usb-c")
    assert isinstance(r, Assumed)
    assert r.measured_in == UNSTATED
    assert "absence of evidence" in r.reason


def test_naming_no_connection_on_an_unstated_device_is_not_an_assumption(unstated_device) -> None:
    """There is no configuration to compare against, so there is nothing being assumed."""
    r = resolve(unstated_device, None)
    assert isinstance(r, Measured)
    assert r.connection == UNSTATED


def test_naming_no_connection_on_a_connection_dependent_device_is_an_assumption(beats) -> None:
    r = resolve(beats, None)
    assert isinstance(r, Assumed)
    assert r.measured_in == "bluetooth"


def test_an_anc_mismatch_downgrades_a_measured_curve_to_an_assumption(beats) -> None:
    r = resolve(beats, "bluetooth", anc="on")
    assert isinstance(r, Assumed), "a curve of an unstated ANC state is not a measurement of 'on'"
    assert "ANC" in r.reason
    # Stating the state the measurement actually records is not an assumption.
    assert isinstance(resolve(beats, "bluetooth", anc=beats.anc), Measured)


# ------------------------------------------------------------------ inputs
@pytest.mark.parametrize(
    "typed,expected",
    [
        ("bt", "bluetooth"),
        ("usb", "usb-c"),
        ("USB-C", "usb-c"),
        ("3.5mm", "analog-3.5mm"),
        ("wired", "analog-3.5mm"),
        ("analog", "analog-3.5mm"),
        ("auto", None),
        ("", None),
        (None, None),
        ("unstated", UNSTATED),
    ],
)
def test_connection_names_are_accepting_without_being_sloppy(typed, expected) -> None:
    assert normalise_connection(typed) == expected


def test_an_unknown_connection_names_the_valid_ones() -> None:
    with pytest.raises(ValueError, match="bluetooth"):
        normalise_connection("thunderbolt")


def test_an_unknown_usb_profile_is_rejected_with_the_real_ones(beats) -> None:
    with pytest.raises(ValueError, match="beats-signature"):
        resolve(beats, "usb-c", usb_profile="cinema")


# ------------------------------------------------------------------ detection
@pytest.mark.parametrize(
    "transport,source,expected",
    [
        ("coreaudio_device_type_bluetooth", "", "bluetooth"),
        ("coreaudio_device_type_bluetoothle", "", "bluetooth"),
        ("coreaudio_device_type_usb", "", "usb-c"),
        ("coreaudio_device_type_builtin", "Headphones", "analog-3.5mm"),
        ("coreaudio_device_type_builtin", "External Headphones", "analog-3.5mm"),
        # The internal speakers are not a headphone path and must not be reported as one.
        ("coreaudio_device_type_builtin", "MacBook Air Speakers", None),
        ("coreaudio_device_type_virtual", "", None),
    ],
)
def test_transport_values_map_onto_connections(transport, source, expected) -> None:
    assert connection_from_transport(transport, source) == expected


def _fake_profiler(transport: str, source: str, name: str = "Beats Studio Pro"):
    payload = {
        "SPAudioDataType": [
            {
                "_items": [
                    {
                        "_name": name,
                        "coreaudio_default_audio_output_device": "spaudio_yes",
                        "coreaudio_device_transport": transport,
                        "coreaudio_output_source": source,
                    }
                ]
            }
        ]
    }

    def run(*_a, **_kw):
        return subprocess.CompletedProcess(
            args=["system_profiler"], returncode=0, stdout=json.dumps(payload), stderr=""
        )

    return run


def test_detect_reads_the_os_and_maps_it(monkeypatch) -> None:
    monkeypatch.setattr(modes.subprocess, "run", _fake_profiler("coreaudio_device_type_usb", ""))
    found = modes.detect()
    assert isinstance(found, Detected)
    assert found.connection == "usb-c"
    assert found.device_name == "Beats Studio Pro"


def test_detect_says_so_when_the_output_is_not_a_headphone(monkeypatch) -> None:
    monkeypatch.setattr(
        modes.subprocess,
        "run",
        _fake_profiler("coreaudio_device_type_builtin", "MacBook Air Speakers", "Speakers"),
    )
    found = modes.detect()
    assert found is not None and found.connection is None
    assert "not a headphone path" in found.note


def test_detect_returns_none_when_the_machine_cannot_be_asked(monkeypatch) -> None:
    def boom(*_a, **_kw):
        raise OSError("no system_profiler here")

    monkeypatch.setattr(modes.subprocess, "run", boom)
    assert modes.detect() is None


def test_detect_runs_on_this_machine() -> None:
    """Not a fixture: the real call, on whatever this host is. None is a legitimate answer."""
    found = modes.detect()
    if found is None:
        pytest.skip("this host cannot report its audio transport")
    assert found.transport, "a Detected result must carry the raw transport it read"


# ------------------------------------------------------------------ the engine gate
def _tone(n: int = 4096, sr: int = 44100) -> np.ndarray:
    t = np.arange(n) / sr
    x = 0.1 * np.sin(2 * np.pi * 440.0 * t)
    return np.stack([x, x], axis=1).astype(np.float32)


def test_the_engine_refuses_to_correct_an_unmeasured_connection() -> None:
    from djset.headphones import ProfileError, Settings, render

    with pytest.raises(ProfileError, match="no measured correction"):
        render(_tone(), 44100, Settings(profile=PROFILE, connection="usb-c"))


def test_the_engine_reports_the_assumption_when_it_is_accepted() -> None:
    from djset.headphones import Settings, render

    result = render(
        _tone(), 44100,
        Settings(profile=PROFILE, connection="usb-c", accept_unmeasured=True,
                 usb_profile="entertainment"),
    )
    res = result.report.as_dict()["profile"]["connection_resolution"]
    assert res["basis"] == "assumed"
    assert res["measured_in"] == "bluetooth"
    assert res["used_for"] == "usb-c"
    assert any("assumption, not a measurement" in w for w in result.report.warnings)


def test_the_engine_says_measured_when_it_is_measured() -> None:
    from djset.headphones import Settings, render

    result = render(_tone(), 44100, Settings(profile=PROFILE, connection="bluetooth"))
    res = result.report.as_dict()["profile"]["connection_resolution"]
    assert res["basis"] == "measured"
    assert res["measured_in"] == "bluetooth"


def test_crossfeed_only_needs_no_correction_and_so_needs_no_measurement() -> None:
    """With the correction switched off there is nothing to be unmeasured about."""
    from djset.headphones import Settings, render

    result = render(
        _tone(), 44100,
        Settings(profile=PROFILE, connection="usb-c", correction=False, crossfeed="bs2b"),
    )
    res = result.report.as_dict()["profile"]["connection_resolution"]
    assert res["basis"] == "unmeasured"
    assert any("none available" in w for w in result.report.warnings)
