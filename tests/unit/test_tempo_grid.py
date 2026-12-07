"""The tempo grid is quantised; the tempo must not be.

beat_this emits beats on a 50 Hz frame grid, so every inter-beat interval is a multiple of
20 ms and any period derived from a single interval inherits that. 60/(0.02*n) put 52 of 55
real tracks on a 20 ms lattice, and one of them (joydivision-lwtua) read 150.000 against
146.81 implied by its own grid — 37 cents, and it presented as an exact measurement.
"""

from __future__ import annotations

import numpy as np
import pytest

from djset.analyze.tempo import GRID_QUANTISATION_S, _fold, _refine_period

GRID = GRID_QUANTISATION_S


def _gridded(bpm: float, seconds: float = 30.0, offset: float = 0.0) -> np.ndarray:
    period = 60.0 / bpm
    t = np.arange(0.0, seconds, period) + offset
    return np.round(t / GRID) * GRID


@pytest.mark.parametrize("true_bpm", [128.7, 146.81, 174.3, 133.33, 157.895])
def test_the_grid_quantisation_is_real_and_the_refinement_removes_it(true_bpm: float) -> None:
    beats = _gridded(true_bpm)
    median_ibi = float(np.median(np.diff(beats)))
    coarse = 60.0 / median_ibi

    period, span, n = _refine_period(beats, median_ibi)
    refined = 60.0 / period

    assert n > 8, "the run should cover the whole clip"
    assert span > 20.0
    # The refined tempo is within a cent of the truth; the coarse one can be 30+ cents out.
    assert abs(1200.0 * np.log2(refined / true_bpm)) < 2.0, (
        f"{true_bpm}: refined {refined:.3f} is not within 2 cents"
    )
    assert abs(1200.0 * np.log2(coarse / true_bpm)) < 40.0


def test_a_tempo_that_sits_on_the_grid_is_returned_unchanged() -> None:
    """120 BPM is 0.5 s = 25 grid steps, so there is nothing to correct."""
    beats = _gridded(120.0)
    median_ibi = float(np.median(np.diff(beats)))
    period, _, _ = _refine_period(beats, median_ibi)
    assert 60.0 / period == pytest.approx(120.0, abs=1e-6)


def test_a_dropped_beat_does_not_double_the_tempo() -> None:
    """The reason the refinement uses the longest gapless run, not a fit over the whole grid.

    A least-squares line through a grid with one missing beat is dragged by the gap; the
    longest contiguous run is not, because the gap simply ends the run.
    """
    beats = _gridded(128.7)
    holed = np.delete(beats, 40)

    median_ibi = float(np.median(np.diff(holed)))
    period, _, n = _refine_period(holed, median_ibi)
    assert 60.0 / period == pytest.approx(128.7, abs=0.3)

    # And the naive whole-grid fit really is worse — this is not a hypothetical.
    slope = np.polyfit(np.arange(holed.size), holed, 1)[0]
    assert abs(60.0 / slope - 128.7) > 1.0


def test_a_grid_with_no_long_run_falls_back_and_says_so() -> None:
    """Sparse beats (a gap every few beats) cannot support a refined period."""
    beats = np.array([0.0, 0.5, 1.0, 1.5, 4.0, 4.5, 5.0, 5.5, 8.0, 8.5, 9.0, 9.5])
    median_ibi = float(np.median(np.diff(beats)))
    period, span, n = _refine_period(beats, median_ibi)
    assert n < 8
    assert period == median_ibi
    assert span == 0.0


def test_the_coarse_and_refined_tempos_are_both_kept() -> None:
    """Nothing downstream may silently pick the quantised one."""
    beats = _gridded(146.81)
    median_ibi = float(np.median(np.diff(beats)))
    coarse = _fold(60.0 / median_ibi, 70.0, 190.0)
    period, _, _ = _refine_period(beats, median_ibi)
    refined = _fold(60.0 / period, 70.0, 190.0)

    assert coarse == pytest.approx(150.0, abs=1e-6), "the grid really does say 150.000"
    assert refined == pytest.approx(146.81, abs=0.3)
    assert abs(1200.0 * np.log2(refined / coarse)) > 30.0


def test_a_clean_run_that_caught_every_other_beat_is_rejected(
    tmp_path, cfg, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The guard against a metrical-level change being mistaken for a refinement.

    A long half-time section can be the longest clean run while the median still sits at the
    faster level — one real track went 187.5 to 96.07 that way. Quantisation can only move the
    median by half a grid step, so a move past 1.5 of that is the wrong beat level, and the
    coarse value is the safer answer with the confidence capped to say so.
    """
    from djset.types import AnalysisContext, Track

    from djset.analyze import tempo as tempo_mod

    beats = _gridded(187.5)
    monkeypatch.setattr(
        tempo_mod, "_refine_period", lambda b, m, **kw: (m * 2.0, m * 2.0 * 20, 20)
    )
    analyzer = tempo_mod.TempoAnalyzer()
    monkeypatch.setattr(
        analyzer, "_detect_beat_this", lambda ctx, beats_per_bar: (beats, beats[::4])
    )
    ctx = AnalysisContext(
        track=Track(track_id="trk-half", path=tmp_path / "dummy.wav"),
        audio_path=tmp_path / "dummy.wav",
        cfg=cfg,
    )
    attrs = analyzer.run(ctx)

    grid = attrs["beat_grid"].value
    assert grid["bpm_coarse"] == pytest.approx(187.5, abs=0.5)
    assert attrs["bpm"].value == pytest.approx(187.5, abs=0.5), "the octave must not collapse"
    assert grid["refined_over_intervals"] == 0, "the refinement must have been rejected"
    assert attrs["bpm_confidence"].value <= 0.4, "a rejected refinement is not a confident tempo"


def test_a_refinement_past_the_fold_ceiling_does_not_flip_the_octave(
    tmp_path, cfg, monkeypatch: pytest.MonkeyPatch
) -> None:
    """187.5 refined to 192.1 must stay 192.1, not become 96.05.

    The fold window [70, 190) exists to normalise octave ambiguity, not to clip. A correction
    of a couple of percent that crosses the ceiling is a better measurement of the same beat
    level, so the refined value inherits the octave the coarse value was folded into. This
    happened on a real track (suicide-ghost-rider) before the fix.
    """
    from djset.types import AnalysisContext, Track

    from djset.analyze import tempo as tempo_mod

    beats = _gridded(187.5)
    monkeypatch.setattr(
        tempo_mod, "_refine_period", lambda b, m, **kw: (m * 0.976, m * 20, 20)
    )
    analyzer = tempo_mod.TempoAnalyzer()
    monkeypatch.setattr(
        analyzer, "_detect_beat_this", lambda ctx, beats_per_bar: (beats, beats[::4])
    )
    ctx = AnalysisContext(
        track=Track(track_id="trk-edge", path=tmp_path / "dummy.wav"),
        audio_path=tmp_path / "dummy.wav",
        cfg=cfg,
    )
    attrs = analyzer.run(ctx)

    assert attrs["bpm"].value == pytest.approx(192.1, abs=0.3)
    assert attrs["bpm_raw"].value == pytest.approx(192.1, abs=0.3)
    assert attrs["beat_grid"].value["bpm_coarse"] == pytest.approx(187.5, abs=0.1)
