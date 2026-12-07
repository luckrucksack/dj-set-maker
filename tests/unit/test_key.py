from __future__ import annotations

from pathlib import Path

import pytest

from djset.analyze.key import KeyAnalyzer, _score_chord_profile
from djset.config import Config
from djset.types import AnalysisContext, Track


def test_chord_derived_key_tonic() -> None:
    """Test 12: chords C, F, G, C all maj -> key C major."""
    chords = [
        {"start": 0.0, "end": 2.0, "root_pc": 0, "quality": "maj"},
        {"start": 2.0, "end": 4.0, "root_pc": 5, "quality": "maj"},
        {"start": 4.0, "end": 6.0, "root_pc": 7, "quality": "maj"},
        {"start": 6.0, "end": 8.0, "root_pc": 0, "quality": "maj"},
    ]
    res = _score_chord_profile(chords, bar_dur_s=2.0, tonic_bonus=1.5, last_bonus=1.0)
    assert (res["tonic_pc"], res["mode"], res["name"]) == (0, "major", "C major")


def test_chord_derived_key_minor() -> None:
    """Test 13: chords A, D, E, A with A, D, E minor/maj/maj -> A minor."""
    chords = [
        {"start": 0.0, "end": 2.0, "root_pc": 9, "quality": "min"},
        {"start": 2.0, "end": 4.0, "root_pc": 2, "quality": "maj"},
        {"start": 4.0, "end": 6.0, "root_pc": 4, "quality": "maj"},
        {"start": 6.0, "end": 8.0, "root_pc": 9, "quality": "min"},
    ]
    res = _score_chord_profile(chords, bar_dur_s=2.0, tonic_bonus=1.5, last_bonus=1.0)
    assert (res["tonic_pc"], res["mode"], res["name"]) == (9, "minor", "A minor")


def test_key_disagreement_lowers_confidence(
    fixtures_dir: Path,
    cfg: Config,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Test 14: forced Tier A / Tier B disagreement lowers confidence to 0.45."""
    audio = fixtures_dir / "prog_c_128.wav"
    ctx = AnalysisContext(
        track=Track(track_id="trk-key-disagree", path=audio),
        audio_path=audio,
        cfg=cfg,
        upstream={
            "tempo": {"beat_grid": {"bpm": 128.0, "beats_per_bar": 4, "beats": []}},
            "chords": {
                "chords": [
                    {"start": 0.0, "end": 2.0, "root_pc": 0, "quality": "maj"},
                    {"start": 2.0, "end": 4.0, "root_pc": 5, "quality": "maj"},
                    {"start": 4.0, "end": 6.0, "root_pc": 7, "quality": "maj"},
                    {"start": 6.0, "end": 8.0, "root_pc": 0, "quality": "maj"},
                ]
            },
        },
    )

    monkeypatch.setattr(
        "djset.analyze.key._score_chroma_profile",
        lambda _ctx, _bg, _name: {
            "tonic_pc": 6,
            "mode": "minor",
            "name": "F# minor",
            "correlation": 0.9,
            "family": "krumhansl",
        },
    )

    attrs = KeyAnalyzer().run(ctx)
    assert attrs["key"].value["name"] == "C major"
    assert attrs["key"].confidence == pytest.approx(0.45)
    assert attrs["key_confidence"].value == pytest.approx(0.45)
    assert attrs["key"].source == "key:1.0.0:chord_profile"
