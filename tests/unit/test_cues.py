from __future__ import annotations

import pytest

from djset.analyze.cues import _cues_from_structure, bar_of, snap


def test_cue_snapping() -> None:
    """Test 15: cue at 1.37 s snaps to downbeat at 1.40 s."""
    downbeats = [0.40, 1.40, 2.40]
    assert snap(1.37, downbeats, tol=0.25) == pytest.approx(1.40)
    assert snap(1.00, downbeats, tol=0.25) == pytest.approx(1.00)


def test_cue_bar_numbering() -> None:
    """Test 16: cue at first downbeat has bar == 1."""
    assert bar_of(0.50, first_downbeat=0.50, bar_dur=2.0) == 1

    downbeats = [0.50, 2.50, 4.50, 6.50]
    sections = [
        {"start": 0.50, "end": 4.50, "label": "intro"},
        {"start": 4.50, "end": 8.50, "label": "drop"},
    ]
    cues = _cues_from_structure(
        sections,
        downbeats,
        first_downbeat=0.50,
        bar_dur=2.0,
        max_cues=8,
        snap_tol=0.25,
        min_gap_bars=1,
    )
    assert cues[0]["kind"] == "load"
    assert cues[0]["bar"] == 1


def test_cue_cap() -> None:
    """Test 17: 12 boundaries cap at 8 cues with first cue kind 'load'."""
    bar_dur = 2.0
    downbeats = [i * bar_dur for i in range(30)]
    labels = [
        "intro",
        "verse",
        "chorus",
        "verse",
        "breakdown",
        "drop",
        "verse",
        "chorus",
        "breakdown",
        "drop",
        "verse",
        "outro",
    ]
    sections = [
        {"start": idx * 4.0, "end": (idx + 1) * 4.0, "label": label}
        for idx, label in enumerate(labels)
    ]

    cues = _cues_from_structure(
        sections,
        downbeats,
        first_downbeat=0.0,
        bar_dur=bar_dur,
        max_cues=8,
        snap_tol=0.25,
        min_gap_bars=1,
    )
    assert len(cues) == 8
    assert cues[0]["kind"] == "load"
    assert [c["pos_s"] for c in cues] == sorted(c["pos_s"] for c in cues)
