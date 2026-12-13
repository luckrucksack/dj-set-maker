"""The console's headphone disclosure.

The rule these tests hold: a correction curve is a measurement of a *configuration* — device x
connection x ANC — and the page is not allowed to say more than the catalogue knows. Three
connections, one measured, and the difference has to survive the trip from the resolver to the
words on the page.

The one thing worth noticing here is what is *not* asserted: that a value is present. Several of
these tests assert that a value is **absent** — no correction figures for an unmeasured curve, no
device when nothing is chosen — because a plausible-looking number where there is no measurement
is the failure this whole block exists to prevent.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from djset.gui import actions, data
from djset.headphones import describe, load_profile, modes, resolve

BEATS = "beats-studio-pro"


def _detected(connection: str | None, name: str = "Beats Studio Pro"):
    return modes.Detected(
        device_name=name,
        transport="coreaudio_device_type_test",
        connection=connection,
        output_source=name,
        source="test",
    )


@pytest.fixture()
def root(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A private data root. The real settings file is never read or written here."""
    monkeypatch.setattr(data, "DATA_ROOT", tmp_path)
    monkeypatch.setattr(data, "_HP_DETECTED", {"at": 0.0, "value": None})
    return tmp_path


@pytest.fixture()
def beats(root: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Beats Studio Pro chosen, the machine naming it over Bluetooth."""
    monkeypatch.setattr(data, "detected_output", lambda ttl=30.0: _detected("bluetooth"))
    _write_settings(root, {"device": BEATS})
    return root


def _write_settings(root: Path, doc: dict) -> None:
    import json

    path = root / "gui" / "settings.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(doc))


# ------------------------------------------------------------------ the words

def test_describe_says_exactly_what_the_cli_says() -> None:
    """The page and `djset headphones show` print one sentence, from one function."""
    profile = load_profile(BEATS)
    assert describe(resolve(profile, "bluetooth")) == "measured on bluetooth"
    assert describe(resolve(profile, "usb-c")) == "NOT MEASURED on usb-c"
    assert describe(resolve(profile, "analog-3.5mm")) == "NOT MEASURED on analog-3.5mm"
    assert (
        describe(resolve(profile, None))
        == "ASSUMED — measured on bluetooth, not a stated connection"
    )


def test_the_cli_formatter_and_the_page_formatter_are_one_function() -> None:
    """Two formatters for one fact is how a page starts claiming a measurement it lacks."""
    from djset.headphones.__main__ import _conn_line

    profile = load_profile(BEATS)
    for connection in ("bluetooth", "usb-c", "analog-3.5mm", None):
        resolution = resolve(profile, connection)
        assert _conn_line(resolution.as_dict()) == describe(resolution)


def test_describe_accepts_the_dict_the_cli_carries() -> None:
    profile = load_profile(BEATS)
    assert describe(resolve(profile, "usb-c").as_dict()) == "NOT MEASURED on usb-c"
    assert describe(None) == "an unspecified configuration (no resolution recorded)"


# ------------------------------------------------------- what the page claims

def test_bluetooth_is_reported_as_measured_and_carries_its_figures(beats: Path) -> None:
    doc = data.headphones()
    assert doc["device"]["id"] == BEATS
    assert doc["basis"] == "measured"
    assert doc["line"] == "measured on bluetooth"
    assert doc["correction"] is not None
    assert doc["correction"]["applied"] > 0
    assert doc["correction"]["preamp_db"] == pytest.approx(-3.8, abs=0.01)


def test_usb_c_is_reported_as_unmeasured_and_claims_no_correction(beats: Path, monkeypatch) -> None:
    """The load-bearing one: same device, a connection we never measured, and no numbers."""
    monkeypatch.setattr(data, "detected_output", lambda ttl=30.0: _detected("usb-c"))
    doc = data.headphones()
    assert doc["device"]["id"] == BEATS
    assert doc["basis"] == "unmeasured"
    assert doc["line"] == "NOT MEASURED on usb-c"
    assert doc["correction"] is None, "an unmeasured curve must not carry figures"
    assert doc["why"], "an unmeasured curve must say why"
    assert len(doc["usb_profiles"]) == 3


def test_analog_is_unmeasured_too(beats: Path, monkeypatch) -> None:
    monkeypatch.setattr(data, "detected_output", lambda ttl=30.0: _detected("analog-3.5mm"))
    doc = data.headphones()
    assert doc["basis"] == "unmeasured"
    assert doc["line"] == "NOT MEASURED on analog-3.5mm"
    assert doc["correction"] is None


def test_no_connection_is_assumed_not_measured(beats: Path, monkeypatch) -> None:
    """The machine answered — with internal speakers, which is not a headphone path."""
    monkeypatch.setattr(data, "detected_output", lambda ttl=30.0: _detected(None, "MacBook Air Speakers"))
    doc = data.headphones()
    assert doc["basis"] == "assumed"
    assert doc["line"].startswith("ASSUMED — measured on bluetooth, not")
    # Assumed is still disclosed, and the CLI applies it with the label rather than refusing.
    assert doc["correction"] is not None
    # The live output is a separate fact from the curve's basis, and it is carried.
    assert doc["detected"]["device"] == "MacBook Air Speakers"
    assert doc["detected"]["connection"] is None


def test_the_reason_does_not_say_nobody_said_anything_when_the_machine_did(
    beats: Path, monkeypatch
) -> None:
    """'no connection was specified' is false here: the machine answered, and said speakers."""
    monkeypatch.setattr(data, "detected_output", lambda ttl=30.0: _detected(None, "MacBook Air Speakers"))
    doc = data.headphones()
    assert "no connection was specified" not in doc["why"]
    assert "MacBook Air Speakers" in doc["why"]
    assert "measured over bluetooth" in doc["why"]


def test_the_reason_says_the_machine_could_not_be_asked(root: Path, monkeypatch) -> None:
    _write_settings(root, {"device": BEATS})
    monkeypatch.setattr(data, "detected_output", lambda ttl=30.0: None)
    doc = data.headphones()
    assert doc["detection"] == "the machine could not be asked"
    assert "could not be asked" in doc["why"]
    assert "no connection was specified" not in doc["why"]


def test_the_inspector_is_allowed_to_scroll() -> None:
    """A declaration check, not a rendering check — but these two rules are the whole contract.

    `overflow-y: auto` on its own does nothing when the panel is a grid child with an auto row:
    the row grows to the content, the parent clips, and the panel renders correct content that
    cannot be reached. Both declarations are load-bearing, so both are asserted; the real proof
    is the measurement in docs/gui.md.
    """
    from djset.gui import server

    css = (Path(__file__).resolve().parents[2] / "djset/gui/static/shared/shell.css").read_text()
    info = css[css.index("\n.info {"):]
    info = info[: info.index("}")]
    assert "min-height: 0" in info, "the panel must be allowed to shrink below its content"
    assert "overflow-y: auto" in info

    # `.main` is the family's panel grid, so it lives in the shared skin, not in this app. A
    # checkout without the skin cannot answer this half of the question, and says so instead of
    # passing on a file it never read.
    skin = server.skin_path()
    if not skin.is_file():
        pytest.skip(f"cannot check the main row: no family skin at {skin}")
    main = skin.read_text()
    main = main[main.index("\n.main {"):]
    main = main[: main.index("}")]
    assert "grid-template-rows: minmax(0, 1fr)" in main, "the main row must be bounded"


def test_the_cli_still_says_the_caller_did_not_say(beats: Path) -> None:
    """The default wording is the resolver's own, for a caller that had a choice and did not use it."""
    profile = load_profile(BEATS)
    assert "no connection was specified" in modes.resolve(profile, None).as_dict()["why"]


def test_nothing_chosen_claims_nothing(root: Path, monkeypatch) -> None:
    monkeypatch.setattr(data, "detected_output", lambda ttl=30.0: _detected(None, "MacBook Air Speakers"))
    doc = data.headphones()
    assert doc["device"] is None
    assert doc["basis"] is None
    assert doc["correction"] is None
    assert doc["line"].startswith("no device chosen")
    assert len(doc["devices"]) > 10


def test_the_machine_naming_a_device_selects_it(root: Path, monkeypatch) -> None:
    monkeypatch.setattr(data, "detected_output", lambda ttl=30.0: _detected("bluetooth", "Chris's Beats Studio Pro"))
    doc = data.headphones()
    assert doc["device"]["id"] == BEATS
    assert doc["device_source"] == "named by the machine"


def test_an_ambiguous_machine_name_is_not_a_match(root: Path, monkeypatch) -> None:
    """'Beats Studio' alone names two catalogue entries; a guess here is the thing we refuse."""
    monkeypatch.setattr(data, "detected_output", lambda ttl=30.0: _detected("bluetooth", "Beats Studio"))
    doc = data.headphones()
    assert doc["device"] is None


# ------------------------------------------------------------- the user control

def test_the_usb_profile_is_written_and_read_back(beats: Path) -> None:
    doc = actions.headphones(usb_profile="entertainment")
    assert doc["usb_profile"] == "entertainment"
    assert doc["usb_profile_basis"] == "your setting, not detected"
    assert data.gui_settings()["usb_profile"] == "entertainment"


def test_setting_the_usb_profile_does_not_upgrade_the_claim(beats: Path, monkeypatch) -> None:
    """The earcup profile is his statement; it cannot turn an unmeasured curve into a measured one."""
    monkeypatch.setattr(data, "detected_output", lambda ttl=30.0: _detected("usb-c"))
    doc = actions.headphones(usb_profile="beats-signature")
    assert doc["usb_profile"] == "beats-signature"
    assert doc["basis"] == "unmeasured"
    assert doc["line"] == "NOT MEASURED on usb-c"
    assert doc["correction"] is None


def test_a_profile_the_device_does_not_have_is_refused(beats: Path) -> None:
    """A wired Sennheiser has no earcup profiles; recording one against it would be a fiction."""
    with pytest.raises(ValueError, match="no USB-C profile"):
        actions.headphones(device="sennheiser-hd-600", usb_profile="beats-signature")


def test_an_unknown_device_is_refused(beats: Path) -> None:
    with pytest.raises(ValueError, match="no such device"):
        actions.headphones(device="beats-studio-pro-ultra")


def test_a_profile_saved_for_another_device_is_dropped(beats: Path) -> None:
    """A USB-C setting recorded for the Beats is not a setting for a wired Sennheiser."""
    _write_settings(beats, {"device": BEATS, "usb_profile": "entertainment"})
    doc = actions.headphones(device="sennheiser-hd-600")
    assert doc["device"]["id"] == "sennheiser-hd-600"
    assert doc["usb_profile"] is None
    assert doc["usb_profiles"] == []


def test_settings_are_written_under_the_private_root(root: Path) -> None:
    assert data.settings_path() == root / "gui" / "settings.json"