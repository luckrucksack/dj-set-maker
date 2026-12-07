"""Transitions are stored data with curves attached, so the curves are what get tested."""

from __future__ import annotations

import numpy as np
import pytest

from djset.mix.transition import Transition, harmonic_relation, repitch_cents


def _tr(**kw) -> Transition:
    base = dict(
        from_index=0, to_index=1, duration_bars=8, kind="crossfade", curve="crossfade",
        strength=100, bass_swap_at=0.5, bass_gap_beats=0, phrase_bars=8, tempo_ratio=1.0,
        tempo_from=128.0, tempo_to=128.0,
        harmonic={"relation": "same", "label": "same key"}, vocal_overlap=False,
        energy_delta=0.0, out_beat=64.0, in_beat=0.0,
    )
    base.update(kw)
    return Transition(**base)


def test_crossfade_is_equal_power_not_linear() -> None:
    """A linear crossfade dips 3 dB in the middle. Equal power does not, and you hear it."""
    curves = _tr().render_curves(400)
    out_v = curves["out"]["volume"]
    in_v = curves["in"]["volume"]
    power = out_v**2 + in_v**2
    # The curve is stored as 33 control points and interpolated linearly, so the power sum is
    # constant to within the interpolation error, not to float precision.
    assert np.allclose(power, 1.0, atol=2e-3)
    assert out_v[0] > 0.99 and out_v[-1] < 0.01
    assert in_v[0] < 0.01 and in_v[-1] > 0.99


def test_bass_swap_hands_over_at_the_midpoint() -> None:
    curves = _tr(kind="bass_swap").render_curves(400)
    assert curves["out"]["bass"][100] > 0.9
    assert curves["out"]["bass"][300] < 0.1
    assert curves["in"]["bass"][100] < 0.1
    assert curves["in"]["bass"][300] > 0.9


def test_bass_gap_silences_both_sides_for_the_gap() -> None:
    """The 1/2/4-beat gap is real technique: both kick drums out, so the swap cannot double."""
    curves = _tr(kind="bass_swap", bass_gap_beats=2).render_curves(400)
    both = np.maximum(curves["out"]["bass"], curves["in"]["bass"])
    quiet = np.flatnonzero(both < 0.02)
    assert quiet.size >= 10, "gap should mute both bass channels for a stretch"
    # and the gap sits around the midpoint, not at the edges
    assert 0.3 < quiet.mean() / len(both) < 0.7


def test_no_gap_means_no_dead_spot() -> None:
    curves = _tr(kind="bass_swap", bass_gap_beats=0).render_curves(400)
    both = np.maximum(curves["out"]["bass"], curves["in"]["bass"])
    assert np.min(both) > 0.5


def test_filter_transition_sweeps_a_cutoff_and_returns_none_otherwise() -> None:
    swept = _tr(kind="filter").render_curves(200)
    assert swept["out"]["lowpass_hz"] is not None
    cutoff = swept["out"]["lowpass_hz"]
    assert cutoff[0] > cutoff[-1]
    plain = _tr(kind="crossfade").render_curves(200)
    assert plain["out"]["lowpass_hz"] is None


def test_curves_are_monotonic_in_the_right_direction() -> None:
    curves = _tr().render_curves(128)
    assert np.all(np.diff(curves["out"]["volume"]) <= 1e-9)
    assert np.all(np.diff(curves["in"]["volume"]) >= -1e-9)


def test_strength_changes_the_shape_but_never_the_endpoints() -> None:
    """Strength is a stored field, so it has to do something. It biases the curve toward an
    S-curve; it must not leave the incoming track short of full level at the end."""
    full = _tr(strength=100).render_curves(200)["out"]["volume"]
    soft = _tr(strength=25).render_curves(200)["out"]["volume"]
    assert full[0] == pytest.approx(1.0, abs=1e-6)
    assert soft[0] == pytest.approx(1.0, abs=1e-6)
    assert full[-1] < 0.01 and soft[-1] < 0.01
    # A lower strength is a lighter touch: the outgoing track holds its level longer and the
    # handover lands later, so `soft` sits above `full` across the whole middle.
    assert abs(full[50] - soft[50]) > 0.05, "a 25% crossfade must sound different from a 100% one"
    assert soft[50] > full[50] and soft[100] > full[100] and soft[150] > full[150]


def test_strength_is_validated() -> None:
    with pytest.raises(ValueError):
        _tr(strength=60)


def test_unknown_kind_is_rejected_at_construction() -> None:
    with pytest.raises(ValueError):
        _tr(kind="backspin")


def test_params_round_trip_through_json_safe_types() -> None:
    tr = _tr(kind="filter", bass_gap_beats=4, strength=75, energy_delta=-0.25)
    params = tr.to_params()
    import json

    revived = Transition.from_params(0, 1, 8, "filter", json.loads(json.dumps(params)))
    assert revived.kind == "filter"
    assert revived.bass_gap_beats == 4
    assert revived.strength == 75
    assert revived.energy_delta == pytest.approx(-0.25)
    a = tr.render_curves(64)
    b = revived.render_curves(64)
    assert np.allclose(a["in"]["volume"], b["in"]["volume"])


def test_harmonic_relation_names_the_interval_not_just_a_number() -> None:
    same = harmonic_relation("8A", "8A", 0.0)
    assert same["kind"] == "same"
    adjacent = harmonic_relation("8A", "9A", 0.0)
    assert adjacent["kind"] in ("adjacent", "energy_boost")
    distant = harmonic_relation("8A", "2B", 0.0)
    assert distant["kind"] in ("distant", "clash")
    assert distant["score"] < same["score"]
    assert "label" in same


def test_harmonic_relation_accounts_for_repitch_shift() -> None:
    """+100 cents on a repitched deck is a semitone: the stored relation must say so."""
    shifted = harmonic_relation("8A", "8A", 100.0)
    assert "cent" in shifted["label"].lower()
    assert shifted["score"] < harmonic_relation("8A", "8A", 0.0)["score"]


def test_repitch_cents_is_the_semitone_distance() -> None:
    assert repitch_cents(128.0, 128.0) == pytest.approx(0.0)
    assert repitch_cents(128.0, 136.0) == pytest.approx(105.0, abs=1.0)
    assert repitch_cents(None, 128.0) == pytest.approx(0.0)
