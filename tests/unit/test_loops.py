"""Tests for the loop finder (`djset/loops/`).

Everything here is synthesised at 8 kHz: the suite must not depend on the machine's music library,
and a loop finder tested only on the files that happened to be lying around is not tested.

The two tests that matter most are the ones that would catch a regression in the thing the tool
exists for:

* `test_seam_of_a_true_loop_is_sample_clean` — cut a loop out of a signal that genuinely repeats
  every bar and assert the seam residue is near zero. If the boundary arithmetic drifts, this
  fails, and a drifting boundary is a click in the render.
* `test_cli_is_byte_identical_twice` — run the whole pipeline twice and compare the JSON. Any
  unseeded randomness, dict-order dependence or float accumulation order shows up here.
"""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

import numpy as np
import pytest

from djset.loops.__main__ import _parse_bars, main
from djset.loops.features import compute_features, median_mel
from djset.loops.propose import _safe_stem
from djset.loops.grid import (
    OFF_BEAT_TOLERANCE_BEATS,
    Grid,
    GridError,
    TAIL_GUARD_S,
    enumerate_windows,
    grid_from_attribute,
)
from djset.loops.metrics import measure
from djset.loops.score import Scoring, gate, rank, sub_scores
from djset.store import db, queries
from djset.types import Attribute, Provenance, Track

SR = 8000
PERIOD = 0.5
BPB = 4
BAR = PERIOD * BPB  # 2.0 s
FIRST_DB = 0.5


# --------------------------------------------------------------------------------------------
# synthetic audio


def _add_click(y: np.ndarray, t: float, amp: float, freq: float = 1200.0) -> None:
    """A short exponentially decaying sine: an onset with a definite peak and a fast decay."""
    a = int(round(t * SR))
    n = int(0.04 * SR)
    b = min(y.size, a + n)
    if b <= a:
        return
    tt = np.arange(b - a, dtype=np.float64) / SR
    y[a:b] += (amp * np.exp(-tt * 120.0) * np.sin(2 * np.pi * freq * tt)).astype(np.float32)


def repeating_track(n_bars: int = 6, pattern: tuple[tuple[float, float], ...] | None = None) -> np.ndarray:
    """Two bars of a figure, repeated. A loop of exactly 2 bars is sample-clean by construction."""
    if pattern is None:
        # (beat offset within the 2-bar figure, amplitude)
        pattern = ((0.0, 0.8), (0.5, 0.3), (1.0, 0.6), (1.5, 0.3), (2.0, 0.8), (2.5, 0.3), (3.0, 0.6), (3.5, 0.45))
    total = FIRST_DB + n_bars * BAR
    y = np.zeros(int(total * SR), dtype=np.float32)
    for bar in range(n_bars):
        base = FIRST_DB + bar * BAR
        shift = 0.0 if bar % 2 == 0 else 0.0  # the figure is 2 bars long, so it repeats every 2
        for offset, amp in pattern:
            _add_click(y, base + offset + shift, amp)
    return y


def grid(n_bars: int = 6, beats: tuple[float, ...] = (), downbeats: tuple[float, ...] = ()) -> Grid:
    return Grid(
        first_downbeat_s=FIRST_DB,
        period_s=PERIOD,
        beats_per_bar=BPB,
        beats=beats,
        downbeats=downbeats,
        bpm=60.0 / PERIOD,
    )


# --------------------------------------------------------------------------------------------
# grid arithmetic


def test_bar_arithmetic_comes_from_the_period() -> None:
    g = grid()
    assert g.bar_s == pytest.approx(2.0)
    assert g.bar_start(0) == pytest.approx(0.5)
    assert g.bar_start(3) == pytest.approx(6.5)
    assert g.n_bars(FIRST_DB + 6 * BAR) == 6


def test_partial_last_bar_is_not_a_bar() -> None:
    g = grid()
    assert g.n_bars(FIRST_DB + 6 * BAR - 0.01) == 5
    assert g.n_bars(FIRST_DB) == 0
    assert g.n_bars(0.0) == 0


@pytest.mark.parametrize("period", [0.0, -1.0, float("nan"), float("inf")])
def test_grid_rejects_impossible_period(period: float) -> None:
    with pytest.raises(GridError):
        Grid(first_downbeat_s=0.0, period_s=period, beats_per_bar=4)


def test_grid_from_attribute_requires_the_core_fields() -> None:
    with pytest.raises(GridError, match="missing"):
        grid_from_attribute({"period_s": 0.5, "beats_per_bar": 4})
    g = grid_from_attribute(
        {
            "first_downbeat_s": 1.0,
            "period_s": 0.6,
            "beats_per_bar": 4,
            "bpm": 100.0,
            "beats": [1.0, 1.6, 2.2],
            "downbeats": [1.0],
        }
    )
    assert g.bpm == pytest.approx(100.0)
    assert g.beats == (1.0, 1.6, 2.2)
    assert g.bar_s == pytest.approx(2.4)


# --------------------------------------------------------------------------------------------
# window enumeration


def test_every_window_is_inside_the_track() -> None:
    g = grid()
    duration = FIRST_DB + 6 * BAR
    windows = enumerate_windows(g, duration)
    assert windows
    for w in windows:
        assert w.start_s >= FIRST_DB - 1e-9
        assert w.end_s <= duration + 1e-9
        assert w.n_bars in (1, 2, 4)
        assert w.duration_s == pytest.approx(w.n_bars * BAR)


def test_window_enumeration_is_deterministic() -> None:
    g = grid()
    a = enumerate_windows(g, FIRST_DB + 6 * BAR)
    b = enumerate_windows(g, FIRST_DB + 6 * BAR)
    assert [w.key for w in a] == [w.key for w in b]
    # Ascending length, then ascending start bar.
    keys = [w.key for w in a]
    assert keys == sorted(keys, key=lambda k: (k[1], k[0]))


def test_windows_on_the_linear_grid_are_not_off_beat() -> None:
    g = grid(beats=tuple(FIRST_DB + i * PERIOD for i in range(40)))
    for w in enumerate_windows(g, FIRST_DB + 6 * BAR):
        assert not w.off_beat, w


def test_a_boundary_away_from_every_beat_is_off_beat() -> None:
    """Beats a third of a beat late: the linear grid no longer sits on the music."""
    g = grid(beats=tuple(FIRST_DB + i * PERIOD + 0.33 * PERIOD for i in range(24)))
    windows = enumerate_windows(g, FIRST_DB + 6 * BAR)
    assert windows
    assert all(w.off_beat for w in windows)
    assert all(w.off_beat_s > OFF_BEAT_TOLERANCE_BEATS * PERIOD for w in windows)


def test_downbeat_support_counts_boundaries_that_are_confirmed() -> None:
    confirmed = grid(
        beats=tuple(FIRST_DB + i * PERIOD for i in range(24)),
        downbeats=tuple(FIRST_DB + i * BAR for i in range(7)),
    )
    for w in enumerate_windows(confirmed, FIRST_DB + 6 * BAR):
        assert w.downbeat_support == pytest.approx(1.0)

    # A downbeat list that only marks bar 0 leaves every later boundary unconfirmed.
    lonely = grid(
        beats=tuple(FIRST_DB + i * PERIOD for i in range(24)),
        downbeats=(FIRST_DB,),
    )
    windows = enumerate_windows(lonely, FIRST_DB + 6 * BAR)
    assert any(w.downbeat_support < 1.0 for w in windows)

    # No downbeats at all is reported as zero support, not as an error.
    empty = enumerate_windows(grid(beats=tuple(FIRST_DB + i * PERIOD for i in range(24))), FIRST_DB + 6 * BAR)
    assert all(w.downbeat_support == 0.0 for w in empty)


# --------------------------------------------------------------------------------------------
# features


def test_peaks_are_stronger_on_the_beat_than_between_it() -> None:
    y = repeating_track()
    f = compute_features(y, SR, grid())
    assert f.n_beats > 8
    on = float(np.mean(f.beat_peak))
    off = float(np.mean(f.offbeat_peak))
    assert on > 2.0 * off, f"on-beat {on:.2f} vs between {off:.2f}"


def test_features_reject_a_multichannel_signal() -> None:
    y = np.zeros((SR, 2), dtype=np.float32)
    with pytest.raises(ValueError, match="mono"):
        compute_features(y, SR, grid())


def test_features_accept_an_n_by_1_signal() -> None:
    """`decode_audio` hands back (samples, channels); a single column must not be a trap."""
    y = repeating_track()[:, None]
    f = compute_features(y, SR, grid())
    assert f.n_beats > 0


def test_median_mel_is_a_distribution() -> None:
    f = compute_features(repeating_track(), SR, grid())
    med = median_mel(f)
    assert med.shape == (f.bar_mel.shape[1],)
    assert float(med.sum()) == pytest.approx(1.0, abs=1e-6)


# --------------------------------------------------------------------------------------------
# metrics


def _first_window(g: Grid, duration: float, n_bars: int):
    return next(w for w in enumerate_windows(g, duration, (n_bars,)) if w.start_bar == 0)


def test_seam_of_a_true_loop_is_sample_clean() -> None:
    """A 2-bar loop out of a figure that repeats every 2 bars must splice with no residue."""
    y = repeating_track(n_bars=8)
    g = grid()
    f = compute_features(y, SR, g)
    w = _first_window(g, f.duration_s, 2)
    m = measure(w, f, g, median_mel(f))
    assert m.edge_residue < 0.01, m.edge_residue
    assert m.edge_residue_db < -30.0, m.edge_residue_db


def test_a_loop_cut_through_a_loud_onset_is_flagged() -> None:
    """A loop whose end does not continue its start leaves a jump; the residue must see it."""
    sr = SR
    t = np.arange(int(6.0 * sr), dtype=np.float64) / sr
    y = (0.5 * np.sin(2 * np.pi * 500.0 * t)).astype(np.float32)
    g = Grid(first_downbeat_s=0.0, period_s=0.5, beats_per_bar=4, beats=tuple(i * 0.5 for i in range(12)))
    f = compute_features(y, sr, g)
    mel = median_mel(f)

    def window(start: float, end: float):
        return type(_first_window(g, f.duration_s, 1))(
            start_bar=0,
            n_bars=1,
            start_s=start,
            end_s=end,
            bar_s=2.0,
            off_beat_s=0.0,
            off_beat=False,
            downbeat_support=0.0,
        )

    # 2.0 s of 500 Hz is exactly 1000 cycles: the end continues the start.
    clean = measure(window(0.0, 2.0), f, g, mel)
    # Ending a quarter-cycle late leaves the waveform at its peak instead of at zero: a real step.
    dirty = measure(window(0.0, 2.0 + 0.0005), f, g, mel)
    assert clean.edge_residue < 0.01, clean.edge_residue
    assert dirty.edge_residue > 0.3, dirty.edge_residue
    assert dirty.edge_residue > 10.0 * clean.edge_residue


def test_a_repeating_loop_scores_high_self_similarity() -> None:
    y = repeating_track(n_bars=8)
    g = grid()
    f = compute_features(y, SR, g)
    w = _first_window(g, f.duration_s, 2)
    m = measure(w, f, g, median_mel(f))
    assert m.self_similarity > 0.85, m.self_similarity


def test_metrics_are_finite() -> None:
    y = repeating_track(n_bars=6)
    g = grid()
    f = compute_features(y, SR, g)
    for w in enumerate_windows(g, f.duration_s):
        m = measure(w, f, g, median_mel(f))
        for key, value in m.as_dict().items():
            if isinstance(value, float):
                assert np.isfinite(value), f"{key} is {value} for {w.key}"


# --------------------------------------------------------------------------------------------
# gating and ranking


def _items(y: np.ndarray, g: Grid):
    f = compute_features(y, SR, g)
    mel = median_mel(f)
    cfg = Scoring()
    return [(w, measure(w, f, g, mel), sub_scores(measure(w, f, g, mel), cfg)) for w in enumerate_windows(g, f.duration_s)]


def test_silence_is_gated_before_anything_else() -> None:
    y = np.zeros(int((FIRST_DB + 6 * BAR) * SR), dtype=np.float32)
    items = _items(y, grid())
    cfg = Scoring()
    assert all(gate(w, m, cfg) == "silent" for w, m, _ in items)


def test_an_off_beat_window_is_gated() -> None:
    y = repeating_track()
    items = _items(y, grid(beats=tuple(FIRST_DB + i * PERIOD + 0.4 * PERIOD for i in range(24))))
    cfg = Scoring()
    assert all(gate(w, m, cfg) == "off-beat" for w, m, _ in items)


def test_no_window_ends_inside_the_tail_guard() -> None:
    """The preview's cut and its short fade live in the last second; no loop may reach them."""
    y = repeating_track(n_bars=8)
    g = grid()
    f = compute_features(y, SR, g)

    guarded = enumerate_windows(g, f.duration_s)
    assert guarded
    assert max(w.end_s for w in guarded) <= f.duration_s - TAIL_GUARD_S + 1e-6

    # The guard is doing work rather than describing a clip that was already short.
    unguarded = enumerate_windows(g, f.duration_s, tail_guard_s=0.0)
    assert max(w.end_s for w in unguarded) > f.duration_s - TAIL_GUARD_S


def test_rank_is_sorted_and_capped() -> None:
    items = _items(repeating_track(n_bars=8), grid())
    cfg = Scoring()
    r = rank(items, cfg, top=3)
    assert 1 <= len(r.accepted) <= 3
    scores = [s.total for _, _, s in r.accepted]
    assert scores == sorted(scores, reverse=True)
    # Overlapping candidates are dropped rather than filling the list with near-duplicates.
    assert r.suppressed > 0
    # Accounting is checked without a cap: `top` stops the pass early by design, so a capped
    # ranking only ever accounts for the candidates it looked at.
    assert rank(items, cfg).n_candidates == len(items)


def test_rank_is_deterministic() -> None:
    items = _items(repeating_track(n_bars=8), grid())
    cfg = Scoring()
    a = [(w.key, round(s.total, 12)) for w, _, s in rank(items, cfg, top=5).accepted]
    b = [(w.key, round(s.total, 12)) for w, _, s in rank(items, cfg, top=5).accepted]
    assert a == b


def test_overlapping_windows_are_suppressed() -> None:
    """Two 2-bar windows one bar apart are 50 % the same music; only one should survive."""
    items = _items(repeating_track(n_bars=8), grid())
    cfg = Scoring()
    r = rank(items, cfg, top=20)
    accepted = [(w.start_bar, w.n_bars) for w, _, _ in r.accepted]
    for i, (a_start, a_len) in enumerate(accepted):
        for b_start, b_len in accepted[i + 1 :]:
            overlap = max(0, min(a_start + a_len, b_start + b_len) - max(a_start, b_start))
            assert overlap / min(a_len, b_len) <= cfg.max_overlap


def test_scoring_weights_must_sum_to_one() -> None:
    with pytest.raises(ValueError, match="sum to 1.0"):
        Scoring(weights=(("splice", 0.5), ("pulse", 0.2)))


def test_scoring_config_is_reported_with_results() -> None:
    cfg = Scoring()
    dumped = cfg.as_dict()
    assert dumped["fitted"] is False
    assert sum(dumped["weights"].values()) == pytest.approx(1.0)


# --------------------------------------------------------------------------------------------
# CLI helpers


def test_parse_bars() -> None:
    assert _parse_bars("1,2,4,8") == (1, 2, 4, 8)
    assert _parse_bars(" 4 ") == (4,)
    for bad in ("", "0", "1,x", "1,,2", "-2"):
        with pytest.raises(Exception):
            _parse_bars(bad)


def test_safe_stem() -> None:
    assert _safe_stem("Nuthin' but a 'G' Thang", "x") == "Nuthin-but-a-G-Thang"
    assert _safe_stem("///", "fallback") == "fallback"


def test_missing_database_is_a_usage_error(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    code = main(["--db", str(tmp_path / "nope.db"), "--json", "anything"])
    payload = json.loads(capsys.readouterr().out)
    assert code == 1
    assert payload["ok"] is False
    assert payload["errors"][0]["code"] == "usage"


# --------------------------------------------------------------------------------------------
# end to end, through a real database and a real WAV


@pytest.fixture
def library(tmp_path: Path) -> tuple[Path, str]:
    """A one-track database whose audio genuinely repeats every two bars."""
    import soundfile as sf

    wav = tmp_path / "figure.wav"
    y = repeating_track(n_bars=8)
    sf.write(str(wav), y, SR, subtype="PCM_16")

    db_path = tmp_path / "library.db"
    db.init_db(db_path)
    conn = db.connect(db_path)
    try:
        track = Track(
            track_id="t" * 32,
            path=wav,
            content_hash="0" * 64,
            format="wav",
            duration_s=float(y.size) / SR,
            sample_rate=SR,
            channels=1,
            size_bytes=wav.stat().st_size,
            mtime_ns=wav.stat().st_mtime_ns,
        )
        queries.insert_track(conn, track)
        queries.upsert_attribute(
            conn,
            track.track_id,
            Attribute(
                name="beat_grid",
                value={
                    "first_downbeat_s": FIRST_DB,
                    "period_s": PERIOD,
                    "beats_per_bar": BPB,
                    "bpm": 60.0 / PERIOD,
                    "n_beats": 32,
                    "beats": [FIRST_DB + i * PERIOD for i in range(32)],
                    "downbeats": [FIRST_DB + i * BAR for i in range(8)],
                },
                provenance=Provenance.MEASURED,
                source="tempo:test",
                analyzer="tempo",
                analyzer_version="test",
            ),
        )
    finally:
        conn.close()
    return db_path, track.track_id


def test_cli_finds_the_two_bar_loop(library: tuple[Path, str], capsys: pytest.CaptureFixture[str]) -> None:
    db_path, track_id = library
    code = main(["--db", str(db_path), "--json", "--top", "3", track_id])
    payload = json.loads(capsys.readouterr().out)
    assert code == 0
    assert payload["ok"] is True
    track = payload["data"]["tracks"][0]
    assert track["n_candidates"] > 0
    assert track["proposals"]
    best = track["proposals"][0]
    # The figure repeats every 2 bars, so only a window whose length is a multiple of 2 bars can
    # splice without a seam. Anything else means the boundary arithmetic drifted.
    assert best["n_bars"] % 2 == 0, best["n_bars"]
    assert best["needs_crossfade"] is False
    assert best["metrics"]["edge_residue_db"] < -30.0


def test_cli_is_byte_identical_twice(library: tuple[Path, str], capsys: pytest.CaptureFixture[str]) -> None:
    db_path, track_id = library
    main(["--db", str(db_path), "--json", "--top", "5", track_id])
    first = capsys.readouterr().out
    main(["--db", str(db_path), "--json", "--top", "5", track_id])
    second = capsys.readouterr().out
    assert first == second


def test_cli_writes_previews_outside_the_repo(
    library: tuple[Path, str], tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    db_path, track_id = library
    out = tmp_path / "previews"
    code = main(["--db", str(db_path), "--json", "--top", "2", "--write-dir", str(out), track_id])
    payload = json.loads(capsys.readouterr().out)
    assert code == 0
    written = payload["data"]["tracks"][0]["written"]
    assert written, "expected at least one preview"
    for path in written:
        assert Path(path).is_file()
        assert Path(path).parent == out


def test_cli_reports_an_unknown_track(library: tuple[Path, str], capsys: pytest.CaptureFixture[str]) -> None:
    db_path, _ = library
    code = main(["--db", str(db_path), "--json", "no-such-track"])
    payload = json.loads(capsys.readouterr().out)
    assert code == 1
    assert payload["ok"] is False
    assert "No track matches" in payload["errors"][0]["message"]


def test_cli_refuses_ids_and_all_together(library: tuple[Path, str], capsys: pytest.CaptureFixture[str]) -> None:
    db_path, track_id = library
    code = main(["--db", str(db_path), "--json", "--all", track_id])
    payload = json.loads(capsys.readouterr().out)
    assert code == 1
    assert "not both" in payload["errors"][0]["message"]


def test_a_track_without_a_grid_says_so(library: tuple[Path, str], tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    db_path, track_id = library
    conn = db.connect(db_path)
    try:
        conn.execute("DELETE FROM attribute")
        conn.commit()
    finally:
        conn.close()
    code = main(["--db", str(db_path), "--json", track_id])
    payload = json.loads(capsys.readouterr().out)
    assert code == 1
    assert "no beat grid" in payload["errors"][0]["message"]
