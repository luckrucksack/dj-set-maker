"""Track -> ranked loop proposals.

The pipeline is deliberately boring: read the stored beat grid, decode once, compute per-track
features once, measure every window, score, rank. Nothing is re-analysed per candidate and nothing
is sampled at random.

**Exploitation-awareness lives in `pool`, and `pool` is a label you set, not a measurement.**
There is no offline way to know how many records have already sampled a given bar, so the tool does
not guess. What it does instead is carry the provenance of the *source* through to the output: a
run against the exotica and library shelf is labelled as such, and that label is the claim — the
pool is outside the strip-mined canon because of what is in it, not because a filter said so. The
argument and its evidence are in `docs/loop-tool-survey.md` §5.

When the pool is not declared the output says `"pool": null`, and the CLI prints "pool not
declared". An unlabelled run is not a neutral run; it is an unlabelled one, and pretending
otherwise would be the one dishonest thing this tool could do.
"""

from __future__ import annotations

import sqlite3
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable, Sequence

import numpy as np

from djset.decode import decode_audio
from djset.errors import DecodeError, UsageError
from djset.store import queries

from .features import TrackFeatures, compute_features, median_mel
from .grid import Grid, GridError, LoopWindow, enumerate_windows, grid_from_attribute
from .metrics import LoopMetrics, measure
from .score import Ranking, Scored, Scoring, rank, sub_scores

DEFAULT_BAR_LENGTHS: tuple[int, ...] = (1, 2, 4, 8)


@dataclass(frozen=True, slots=True)
class LoopProposal:
    """One proposed loop, with every number that produced its rank."""

    rank: int
    start_bar: int
    n_bars: int
    start_s: float
    end_s: float
    duration_s: float
    bar_s: float
    score: float
    subs: Scored
    metrics: LoopMetrics
    off_beat_ms: float = 0.0
    downbeat_support: float = 0.0

    @property
    def needs_crossfade(self) -> bool:
        """True when the seam is audible as-is and a short crossfade will be needed at render.

        0.05 of the loop's own peak is about -26 dB. Below that the seam is buried in the music;
        above it, a person will hear the loop point unless it is blended.
        """
        return self.metrics.edge_residue > 0.05

    def as_dict(self) -> dict[str, Any]:
        return {
            "rank": self.rank,
            "start_bar": self.start_bar,
            "n_bars": self.n_bars,
            "start_s": round(self.start_s, 4),
            "end_s": round(self.end_s, 4),
            "duration_s": round(self.duration_s, 4),
            "bar_s": round(self.bar_s, 5),
            "score": round(self.score, 4),
            "off_beat_ms": round(self.off_beat_ms, 2),
            "downbeat_support": round(self.downbeat_support, 3),
            "needs_crossfade": self.needs_crossfade,
            "sub_scores": {k: round(v, 4) for k, v in self.subs.as_dict().items()},
            "metrics": {
                k: (round(v, 4) if isinstance(v, float) else v)
                for k, v in self.metrics.as_dict().items()
            },
        }


@dataclass(slots=True)
class TrackProposals:
    track_id: str
    path: str
    bpm: float
    bar_s: float
    beats_per_bar: int
    n_bars_total: int
    n_candidates: int
    n_gated: int
    n_suppressed: int
    gated_by_reason: dict[str, int]
    proposals: list[LoopProposal]
    pool: str | None
    scoring: Scoring
    written: list[str] = field(default_factory=list)

    def as_dict(self) -> dict[str, Any]:
        return {
            "track_id": self.track_id,
            "path": self.path,
            "bpm": round(self.bpm, 3),
            "bar_s": round(self.bar_s, 5),
            "beats_per_bar": self.beats_per_bar,
            "n_bars_total": self.n_bars_total,
            "n_candidates": self.n_candidates,
            "n_gated": self.n_gated,
            "n_suppressed": self.n_suppressed,
            "gated_by_reason": dict(sorted(self.gated_by_reason.items())),
            "pool": self.pool,
            "scoring": self.scoring.as_dict(),
            "deterministic": True,
            "rng": "none",
            "written": list(self.written),
            "proposals": [p.as_dict() for p in self.proposals],
        }


def _native_sample_rate(path: Path, fallback: int | None) -> int:
    """The file's own rate, so the seam is measured on the samples that will actually play."""
    try:
        import soundfile as sf

        return int(sf.info(str(path)).samplerate)
    except Exception:
        if fallback and int(fallback) > 0:
            return int(fallback)
        return 44100


def _load_grid(conn: sqlite3.Connection, track_id: str) -> tuple[Grid, dict[str, Any]]:
    attrs = queries.get_attributes(conn, track_id)
    if "beat_grid" not in attrs:
        raise UsageError(
            f"Track {track_id[:8]} has no beat grid. Run `djset analyze {track_id} --analyzer tempo` first."
        )
    value = attrs["beat_grid"].value
    if not isinstance(value, dict):
        raise UsageError(f"Track {track_id[:8]} has a beat grid of the wrong shape ({type(value).__name__}).")
    try:
        return grid_from_attribute(value), value
    except GridError as exc:
        raise UsageError(f"Track {track_id[:8]} beat grid cannot drive loop arithmetic: {exc}") from exc


def propose_for_track(
    conn: sqlite3.Connection,
    track_id: str,
    *,
    top: int = 5,
    bar_lengths: Sequence[int] = DEFAULT_BAR_LENGTHS,
    scoring: Scoring | None = None,
    pool: str | None = None,
    write_dir: Path | None = None,
) -> TrackProposals:
    """Score every bar-aligned window of one track and return the best distinct loops."""
    cfg = scoring or Scoring()
    track = queries.get_track(conn, track_id)
    if track is None:
        raise UsageError(f"Track {track_id} is not in the library.")
    path = Path(track.path)
    if not path.is_file():
        raise DecodeError(f"Audio for {track_id[:8]} is missing at {path}", track_id=track_id)

    grid, _value = _load_grid(conn, track_id)

    sr = _native_sample_rate(path, track.sample_rate)
    # Stereo, decoded once. The analysis wants mono and the preview wants what will be heard, so
    # the file is decoded once as stereo and the mono downmix is the same average `decode_audio`
    # would have produced. A 6-minute 44.1 kHz track is ~127 MB held for the duration of the call;
    # that is per track and flat, not per candidate.
    decoded = decode_audio(path, sr, channels=2, track_id=track_id)
    if decoded.size == 0:
        raise DecodeError(f"Audio for {track_id[:8]} decoded to zero samples", track_id=track_id)
    stereo = np.ascontiguousarray(decoded, dtype=np.float32)
    mono = np.ascontiguousarray(stereo.mean(axis=1, dtype=np.float32), dtype=np.float32)

    features = compute_features(mono, sr, grid)
    track_mel = median_mel(features)

    windows = enumerate_windows(grid, features.duration_s, bar_lengths)
    items: list[tuple[LoopWindow, LoopMetrics, Scored]] = []
    for window in windows:
        metrics = measure(window, features, grid, track_mel)
        items.append((window, metrics, sub_scores(metrics, cfg)))

    ranking: Ranking = rank(items, cfg, top=top)
    reasons = Counter(reason for _, reason in ranking.gated)

    proposals = [
        LoopProposal(
            rank=i + 1,
            start_bar=w.start_bar,
            n_bars=w.n_bars,
            start_s=w.start_s,
            end_s=w.end_s,
            duration_s=w.duration_s,
            bar_s=w.bar_s,
            score=s.total,
            subs=s,
            metrics=m,
            off_beat_ms=w.off_beat_s * 1000.0,
            downbeat_support=w.downbeat_support,
        )
        for i, (w, m, s) in enumerate(ranking.accepted)
    ]

    written: list[str] = []
    if write_dir is not None and proposals:
        written = _write_previews(stereo, sr, track, proposals, write_dir)

    return TrackProposals(
        track_id=track_id,
        path=str(path),
        bpm=grid.bpm,
        bar_s=grid.bar_s,
        beats_per_bar=grid.beats_per_bar,
        n_bars_total=grid.n_bars(features.duration_s),
        n_candidates=len(windows),
        n_gated=len(ranking.gated),
        n_suppressed=ranking.suppressed,
        gated_by_reason=dict(reasons),
        proposals=proposals,
        pool=pool,
        scoring=cfg,
        written=written,
    )


def _safe_stem(text: str, fallback: str) -> str:
    import re

    stem = re.sub(r"[^A-Za-z0-9._-]+", "-", text.strip()).strip("-._")
    return stem or fallback


def _write_previews(
    stereo: np.ndarray,
    sr: int,
    track: Any,
    proposals: Sequence[LoopProposal],
    write_dir: Path,
) -> list[str]:
    """Write each proposal as a raw slice, for listening. Not a render.

    These are the untouched samples of the track, cut at the proposed boundaries — no crossfade, no
    tempo change, no normalisation. The point is to hear whether the *choice* was right before any
    processing flatters it. If a loop clicks here, the seam number already said it would.

    Files land in `write_dir` and are named `<title>_<rank>_<bars>bar_<start>.wav`. Nothing is
    written into the repository, and nothing is committed: AGENTS.md forbids committing audio.
    """
    import soundfile as sf

    write_dir.mkdir(parents=True, exist_ok=True)
    title = _safe_stem(str(getattr(track, "title", "") or ""), Path(track.path).stem)
    written: list[str] = []
    for p in proposals:
        a = max(0, int(round(p.start_s * sr)))
        b = min(stereo.shape[0], int(round(p.end_s * sr)))
        if b <= a:
            continue
        name = f"{title}_{p.rank:02d}_{p.n_bars}bar_{p.start_s:07.3f}s.wav"
        target = write_dir / name
        sf.write(str(target), stereo[a:b], sr, subtype="PCM_24")
        written.append(str(target))
    return written


def track_ids_with_grid(conn: sqlite3.Connection) -> list[str]:
    """Every recording that has a beat grid, in a stable order."""
    rows = conn.execute(
        """SELECT DISTINCT recording_id
             FROM v_attribute_resolved
            WHERE name = 'beat_grid'
         ORDER BY recording_id"""
    ).fetchall()
    return [str(r[0]) for r in rows]


def propose_for_tracks(
    conn: sqlite3.Connection,
    track_ids: Iterable[str],
    *,
    top: int = 5,
    bar_lengths: Sequence[int] = DEFAULT_BAR_LENGTHS,
    scoring: Scoring | None = None,
    pool: str | None = None,
    write_dir: Path | None = None,
) -> list[TrackProposals]:
    out: list[TrackProposals] = []
    for track_id in track_ids:
        out.append(
            propose_for_track(
                conn,
                track_id,
                top=top,
                bar_lengths=bar_lengths,
                scoring=scoring,
                pool=pool,
                write_dir=write_dir,
            )
        )
    return out


def features_for(path: Path, sr: int, grid: Grid) -> tuple[np.ndarray, TrackFeatures]:
    """Test seam: decode and featurise without a database. Not used by the CLI."""
    y = decode_audio(path, sr, channels=1)
    return y, compute_features(y, sr, grid)
