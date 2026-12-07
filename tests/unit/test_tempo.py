from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest

from djset.analyze.tempo import TempoAnalyzer
from djset.config import Config
from djset.types import AnalysisContext, Track


@pytest.mark.parametrize(
    ("raw_bpm", "expected_bpm"),
    [
        (64.0, 128.0),
        (174.0, 174.0),
        (200.0, 100.0),
        (69.9, 139.8),
    ],
)
def test_bpm_octave_fold(
    tmp_path: Path,
    cfg: Config,
    monkeypatch: pytest.MonkeyPatch,
    raw_bpm: float,
    expected_bpm: float,
) -> None:
    """Test 8: TempoAnalyzer folds raw BPM into [70, 190)."""
    ibi = 60.0 / raw_bpm
    beats = np.arange(0.5, 0.5 + 16 * ibi, ibi, dtype=np.float64)
    downbeats = beats[::4]

    analyzer = TempoAnalyzer()
    monkeypatch.setattr(
        analyzer,
        "_detect_beat_this",
        lambda ctx, beats_per_bar: (beats, downbeats),
    )

    ctx = AnalysisContext(
        track=Track(track_id="trk-tempo", path=tmp_path / "dummy.wav"),
        audio_path=tmp_path / "dummy.wav",
        cfg=cfg,
    )
    attrs = analyzer.run(ctx)
    assert attrs["bpm_raw"].value == pytest.approx(raw_bpm, rel=1e-6)
    assert attrs["bpm"].value == pytest.approx(expected_bpm, rel=1e-6)
