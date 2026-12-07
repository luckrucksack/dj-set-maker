"""Tempo ramps: the linear closed form, and the S-curve that replaces it audibly."""

from __future__ import annotations

import math

import numpy as np
import pytest

from djset.mix.timeline import TempoSegment


def _trapz(seg: TempoSegment, n: int = 400_000) -> float:
    u = np.linspace(seg.b0, seg.b1, n)
    return float(np.trapezoid(60.0 / np.array([seg.bpm_at(b) for b in u]), u))


def test_s_curve_hits_both_endpoints() -> None:
    seg = TempoSegment(0.0, 32.0, 124.0, 128.0, shape="s_curve")
    assert seg.bpm_at(0.0) == pytest.approx(124.0)
    assert seg.bpm_at(32.0) == pytest.approx(128.0)
    assert seg.bpm_at(16.0) == pytest.approx(126.0)  # smoothstep(0.5) == 0.5


def test_s_curve_is_flat_at_the_ends_where_linear_is_not() -> None:
    """The whole reason for the shape: no corner when the ramp starts or stops."""
    lin = TempoSegment(0.0, 32.0, 124.0, 128.0)
    s = TempoSegment(0.0, 32.0, 124.0, 128.0, shape="s_curve")
    # A tenth of the way in, the linear ramp has already moved a tenth of the way.
    assert lin.bpm_at(3.2) == pytest.approx(124.4)
    # The S-curve has barely moved: 3*0.01 - 2*0.001 = 2.8% of the change.
    assert s.bpm_at(3.2) == pytest.approx(124.0 + 4.0 * 0.028, abs=1e-9)
    # And it catches up in the middle, where the linear ramp is at its slowest relative move.
    assert s.bpm_at(16.0) == lin.bpm_at(16.0)


def test_s_curve_duration_matches_numeric_integration() -> None:
    seg = TempoSegment(0.0, 32.0, 124.0, 128.0, shape="s_curve")
    assert seg.seconds_of() == pytest.approx(_trapz(seg), abs=1e-6)


def test_s_curve_round_trips_between_beats_and_seconds() -> None:
    seg = TempoSegment(10.0, 42.0, 128.0, 122.0, shape="s_curve")
    # beats_for_seconds is an offset from the segment start; seconds_to takes an absolute beat.
    for dt in (0.0, 0.5, 3.0, 7.5, 14.0, seg.seconds_of()):
        b = seg.b0 + seg.beats_for_seconds(dt)
        assert seg.seconds_to(b) == pytest.approx(dt, abs=1e-6)


def test_s_curve_vectorised_inverse_matches_the_scalar_one() -> None:
    seg = TempoSegment(0.0, 32.0, 120.0, 130.0, shape="s_curve")
    dt = np.array([0.0, 1.0, 5.0, 12.0])
    vec = seg.beats_at_offsets(dt)
    scalar = np.array([seg.beats_for_seconds(float(x)) for x in dt])
    assert np.allclose(vec, scalar, atol=1e-9)


def test_linear_segments_are_unchanged_by_the_shape_field() -> None:
    """The default path must stay bit-identical: everything else is built on it."""
    seg = TempoSegment(0.0, 32.0, 124.0, 128.0)
    assert seg.shape == "linear"
    assert seg.seconds_of() == pytest.approx((60.0 / seg.slope) * math.log(128.0 / 124.0))
    assert seg.seconds_of() == pytest.approx(_trapz(seg), abs=1e-6)


def test_an_unknown_shape_is_rejected() -> None:
    with pytest.raises(ValueError, match="shape"):
        TempoSegment(0.0, 32.0, 124.0, 128.0, shape="parabolic")
