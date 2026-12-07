"""The loop bed: tool boundaries, sample-exact tiling, and a seam metric that can fail."""
from __future__ import annotations

import numpy as np
import pytest

from djset.mashup.loopbed import (DEFAULT_XFADE_MS, raw_wrap_residue, seam_metrics,
                                  tile_from_proposal)

SR = 8000
HOP_S = 4.0          # 2 bars at 120 BPM
HOP = int(HOP_S * SR)


def _proposal(start_s: float, hop_s: float = HOP_S, n_bars: int = 2) -> dict:
    return {"start_s": start_s, "end_s": start_s + hop_s, "n_bars": n_bars,
            "start_bar": 3, "rank": 1, "score": 0.66, "off_beat_ms": 4.3,
            "downbeat_support": 1.0}


def _noise(n: int, seed: int = 7) -> np.ndarray:
    return (0.2 * np.random.default_rng(seed).standard_normal(n)).astype(np.float32)


def test_tiles_to_the_requested_length(tmp_path):
    audio = _noise(SR * 12)
    bed, meta = tile_from_proposal(audio, SR, _proposal(0.125), 9.0, tmp_path / "b.wav")
    assert len(bed) == 9 * SR
    assert meta["loop_samples"] == HOP
    assert meta["loop_bpm"] == pytest.approx(120.0, abs=1e-6)


def test_cut_starts_where_the_tool_says_not_on_a_beat_lattice(tmp_path):
    """The tool's start_s is the anchor. It is deliberately off any round beat time."""
    audio = _noise(SR * 12)
    i0 = int(round(0.1237 * SR))
    audio[i0] = 0.8125  # marker
    bed, meta = tile_from_proposal(audio, SR, _proposal(0.1237), 5.0, tmp_path / "b.wav")
    assert bed[0] == pytest.approx(0.8125)
    assert meta["tool_start_s"] == 0.1237


def test_the_period_is_sample_exact_and_does_not_drift(tmp_path):
    """Every join sits on k*hop exactly -- the tiled tempo is the measured tempo.

    Timing, not value: with a crossfade the sample *at* the joint is a blend, so the test asks
    where the content resumes, not whether it equals the first tile sample for sample.
    """
    audio = _noise(SR * 12)
    bed, meta = tile_from_proposal(audio, SR, _proposal(0.0), 12.0, tmp_path / "b.wav",
                                   xfade_ms=1e-3)  # one sample of pre-roll: no blend to speak of
    hop = meta["loop_samples"]
    for k in range(1, len(bed) // hop):
        assert bed[k * hop + 1] == pytest.approx(audio[1], abs=1e-6)


def test_empty_window_is_refused(tmp_path):
    with pytest.raises(ValueError, match="empty"):
        tile_from_proposal(_noise(SR * 4), SR, _proposal(2.0, hop_s=0.0), 4.0, tmp_path / "b.wav")


def test_window_past_the_audio_is_refused(tmp_path):
    with pytest.raises(ValueError, match="past the audio"):
        tile_from_proposal(_noise(SR * 2), SR, _proposal(1.9), 4.0, tmp_path / "b.wav")


def test_a_broken_wrap_clicks_without_a_crossfade_and_not_with_one(tmp_path):
    """The metric has to be able to say "this seam clicks", or it proves nothing."""
    audio = _noise(SR * 12)
    i0 = 1000
    # The loop's head and its continuation are far apart, which is what a real break does when
    # the bar after the loop does not sound like the bar it loops back to.
    audio[i0:i0 + 3] = 0.5
    audio[i0 + HOP:i0 + HOP + 3] = -0.5

    hard, _ = tile_from_proposal(audio, SR, _proposal(i0 / SR), 12.0, tmp_path / "hard.wav",
                                 xfade_ms=1e-3)
    soft, _ = tile_from_proposal(audio, SR, _proposal(i0 / SR), 12.0, tmp_path / "soft.wav",
                                 xfade_ms=DEFAULT_XFADE_MS)
    hard_m = seam_metrics(hard, SR, HOP, 8, 2)
    soft_m = seam_metrics(soft, SR, HOP, 8, 2)
    assert hard_m["click_db_max"] > -20.0
    assert soft_m["click_db_max"] < hard_m["click_db_max"] - 10.0


def test_one_beat_seam_costs_downbeat_transient(tmp_path):
    """A longer seam cannot fix a click that is not there, but it does soften the attack."""
    # Hits inside the loop only, and silence after it. If the audio continued past the loop the
    # crossfade would blend two copies of the same hit and the seam would look free no matter how
    # long it was -- which is how a metric ends up measuring nothing.
    audio = np.zeros(SR * 12, dtype=np.float32)
    i0 = 800
    bar = HOP // 2
    burst = np.exp(-np.arange(60) / 12.0).astype(np.float32) * 0.8
    for m in range(0, 2):
        audio[i0 + m * bar:i0 + m * bar + 60] += burst  # a hit on each bar line of the loop

    four, _ = tile_from_proposal(audio, SR, _proposal(i0 / SR), 12.0, tmp_path / "four.wav",
                                 xfade_ms=4.0)
    beat, meta = tile_from_proposal(audio, SR, _proposal(i0 / SR), 12.0, tmp_path / "beat.wav",
                                    xfade_ms=HOP_S * 1000.0 / 8)  # one beat
    four_m = seam_metrics(four, SR, HOP, 8, 2)
    beat_m = seam_metrics(beat, SR, HOP, 8, 2)

    assert meta["xfade_fraction_of_loop"] == pytest.approx(0.125, abs=1e-3)
    assert beat_m["onset_db"] < four_m["onset_db"] - 2.0


def test_seam_metrics_floors_on_a_periodic_loop(tmp_path):
    """A loop that is genuinely periodic wraps without a click, and reports the floor."""
    period = np.sin(2 * np.pi * 50.0 * np.arange(HOP) / SR).astype(np.float32)
    audio = np.tile(period, 4)
    bed, _ = tile_from_proposal(audio, SR, _proposal(0.0), 12.0, tmp_path / "b.wav",
                                xfade_ms=DEFAULT_XFADE_MS)
    m = seam_metrics(bed, SR, HOP, 8, 2)
    assert m["click_db_max"] <= -60.0


def test_raw_wrap_residue_reports_a_periodic_loop_as_clean():
    period = np.sin(2 * np.pi * 50.0 * np.arange(HOP) / SR).astype(np.float32)
    audio = np.tile(period, 4)
    r = raw_wrap_residue(audio, SR, 0.0, HOP / SR)
    assert r["residue"] < 0.01
