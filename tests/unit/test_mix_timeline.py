"""The timeline is the part that must be exact, so it is tested against arithmetic."""

from __future__ import annotations

import math

import numpy as np
import pytest

from djset.mix.timeline import BeatGrid, Placement, TempoMap, TempoSegment


def _numeric_seconds(segments: list[TempoSegment], upto: float, steps: int = 200000) -> float:
    b = np.linspace(0.0, upto, steps)
    bpm = np.array([_bpm(segments, x) for x in b])
    return float(np.trapezoid(60.0 / bpm, b))


def _bpm(segments: list[TempoSegment], x: float) -> float:
    for seg in segments:
        if seg.b0 <= x <= seg.b1:
            return seg.bpm_at(x)
    return segments[-1].bpm1


def test_analytic_integral_matches_numeric_over_ramps() -> None:
    segs = [
        TempoSegment(0, 64, 128, 128),
        TempoSegment(64, 96, 128, 132),
        TempoSegment(96, 160, 132, 132),
        TempoSegment(160, 192, 132, 124),
    ]
    tm = TempoMap(segs)
    numeric = _numeric_seconds(segs, 192.0)
    assert tm.total_seconds == pytest.approx(numeric, abs=1e-6)


def test_analytic_integral_is_exact_for_a_single_ramp() -> None:
    # ∫ 60/T db with T linear has a closed form; compare it to the log expression directly.
    seg = TempoSegment(0, 100, 120, 140)
    tm = TempoMap([seg])
    # slope = (140-120)/100 = 0.2 bpm per beat, so the integral is (60/0.2) * ln(140/120)
    expected = (60.0 / 0.2) * math.log(140 / 120)
    assert tm.total_seconds == pytest.approx(expected, rel=1e-12)


def test_seconds_to_beats_round_trips_to_float_precision() -> None:
    tm = TempoMap([TempoSegment(0, 64, 124, 124), TempoSegment(64, 96, 124, 130)])
    for b in np.linspace(0, 96, 400):
        assert tm.beat_at(tm.seconds_at(b)) == pytest.approx(b, abs=1e-9)


def test_constant_tempo_is_plain_arithmetic() -> None:
    tm = TempoMap.constant(120.0, 64)
    assert tm.total_seconds == pytest.approx(32.0)
    assert tm.seconds_at(8) == pytest.approx(4.0)
    assert tm.beat_at(4.0) == pytest.approx(8.0)


def test_tempo_map_rejects_a_gap() -> None:
    with pytest.raises(ValueError):
        TempoMap([TempoSegment(0, 32, 120, 120), TempoSegment(40, 64, 120, 120)])


def test_speed_factor_is_the_ratio_of_tempos() -> None:
    tm = TempoMap([TempoSegment(0, 32, 128, 128)])
    assert tm.speed_factor(0, 128) == pytest.approx(1.0)
    assert tm.speed_factor(0, 64) == pytest.approx(2.0)
    assert tm.speed_factor(0, 256) == pytest.approx(0.5)


def test_beatmatching_is_one_source_beat_per_mix_beat() -> None:
    """The invariant the whole renderer rests on."""
    grid = BeatGrid(beats=[0.0, 0.5, 1.0, 1.5, 2.0], bpm=120.0)
    p = Placement(
        index=0, recording_id="r", asset_id="a", path="/x", bpm=120.0,
        grid=grid, start_beat=16.0, n_beats=8, in_beat=2.0,
    )
    for mix_beat in (16.0, 17.0, 20.0, 23.5):
        src_beat = p.source_beat_at(mix_beat)
        assert src_beat - p.in_beat == mix_beat - p.start_beat
    # and it maps to real seconds through the measured grid
    assert p.source_time_at(16.0) == pytest.approx(1.0)
    assert p.source_time_at(20.0) == pytest.approx(3.0)


def test_grid_uses_measured_beats_so_internal_drift_is_respected() -> None:
    # A track that slows down: 0.5 s beats, then 0.55 s beats. A constant-BPM model would be
    # 0.25 s off by beat 10, which is more than a semiquaver at 120.
    beats = [0.0, 0.5, 1.0, 1.5, 2.05, 2.6, 3.15, 3.7]
    grid = BeatGrid(beats=beats, bpm=120.0)
    assert grid.time_at_beat(4.0) == pytest.approx(2.05)
    assert grid.time_at_beat(6.5) == pytest.approx(3.15 + 0.5 * 0.55)
    # and the inverse agrees
    assert grid.beat_at_time(grid.time_at_beat(5.5)) == pytest.approx(5.5, abs=1e-9)


def test_grid_extrapolates_past_the_measured_beats_without_accelerating() -> None:
    grid = BeatGrid(beats=[0.0, 0.5, 1.0, 1.5], bpm=120.0)
    # last measured beat is index 3 at 1.5 s; 7 further beats at the local 0.5 s period
    assert grid.time_at_beat(10.0) == pytest.approx(1.5 + 7 * 0.5)


def test_grid_falls_back_to_bar_counting_when_analysis_is_missing() -> None:
    """Phrase data will be missing on some tracks. Falling back must never crash."""
    grid = BeatGrid.from_attribute(None, 124.0, 30.0)
    assert len(grid.beats) > 4
    assert grid.time_at_beat(4.0) == pytest.approx(4 * 60 / 124, rel=1e-6)


def test_grid_survives_an_empty_beat_list() -> None:
    grid = BeatGrid.from_attribute({"beats": [], "bpm": None}, None, None)
    assert grid.bpm == 120.0
    assert grid.time_at_beat(0.0) == pytest.approx(0.0)


def test_placement_coverage_is_inclusive_at_the_edges() -> None:
    grid = BeatGrid(beats=[0.0, 0.5, 1.0], bpm=120.0)
    p = Placement(
        index=0, recording_id="r", asset_id="a", path="/x", bpm=120.0,
        grid=grid, start_beat=4.0, n_beats=4,
    )
    assert p.covers(4.0) and p.covers(8.0) and not p.covers(8.1)
