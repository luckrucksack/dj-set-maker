"""Bar arithmetic over a measured beat grid.

Everything here is derived from `period_s`, never from a single entry of `beats[]`. The reason is
in `djset/analyze/tempo.py`: `beat_this` emits beats on a 50 Hz frame lattice, so every beat time
is a multiple of 20 ms. A loop point taken from one beat index inherits that 20 ms error, and 20 ms
of a 2.5 s bar is enough to hear. `period_s` was refined *off* that lattice over a long span, so
it is the smooth quantity; `first_downbeat_s` is a single measured instant and anchors it.

**The `downbeats[]` array is not a bar marker.** Measured on this library (194 recordings,
2026-12-07): 28.4 % of consecutive downbeat gaps are not one bar — 394 gaps at half a bar, 308 at
three quarters, 196 at a quarter — and 35 % of tracks contain at least one such gap. The median
track has 1.07 downbeats per available bar and the worst has 2.94. So a bar boundary cannot be
placed by walking `downbeats[]`, and a window cannot be validated by "is there a downbeat here?",
because there almost always is one, often at beat 3.

Two separate checks replace it:

* `off_beat` — is the boundary actually on a *beat*? Measured against `beats[]` with a quarter-beat
  tolerance. This is the check that decides whether a loop's end lands in the music or between two
  notes, and it is a gate.
* `downbeat_support` — of the window's bar boundaries, what fraction has a detected downbeat
  within a quarter beat? Reported, not gated. Low support is a hint that the bar phase is
  uncertain, and on this library it is a weak hint, so it does not get to veto a loop.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass

import numpy as np

# How far a boundary may sit from a measured beat before it is not on the beat. A quarter of a
# beat is ~160 ms at 94 BPM — far looser than the 20 ms lattice and far tighter than a half bar.
OFF_BEAT_TOLERANCE_BEATS = 0.25


class GridError(ValueError):
    """The stored beat grid cannot support bar arithmetic."""


@dataclass(frozen=True, slots=True)
class Grid:
    """A beat grid in the terms loop finding needs: seconds per bar, and where bar 0 starts."""

    first_downbeat_s: float
    period_s: float
    beats_per_bar: int
    downbeats: tuple[float, ...] = ()
    beats: tuple[float, ...] = ()
    bpm: float = 0.0

    def __post_init__(self) -> None:
        if not np.isfinite(self.period_s) or self.period_s <= 0:
            raise GridError(f"period_s must be positive and finite, got {self.period_s!r}")
        if self.beats_per_bar < 1:
            raise GridError(f"beats_per_bar must be >= 1, got {self.beats_per_bar!r}")
        if not np.isfinite(self.first_downbeat_s):
            raise GridError(f"first_downbeat_s must be finite, got {self.first_downbeat_s!r}")

    @property
    def bar_s(self) -> float:
        """Bar duration in seconds, from the refined period. Not from two downbeat entries."""
        return self.period_s * self.beats_per_bar

    @property
    def beat_s(self) -> float:
        return self.period_s

    def bar_start(self, index: int) -> float:
        """Start of bar `index`, counted from the first detected downbeat."""
        return self.first_downbeat_s + index * self.bar_s

    def n_bars(self, duration_s: float) -> int:
        """Whole bars available after the first downbeat. A partial last bar is not a bar."""
        if duration_s <= self.first_downbeat_s:
            return 0
        return int(np.floor((duration_s - self.first_downbeat_s) / self.bar_s + 1e-9))

    def _nearest(self, grid_times: Sequence[float], t: float) -> float | None:
        if not grid_times:
            return None
        arr = np.asarray(grid_times, dtype=np.float64)
        return float(arr[np.argmin(np.abs(arr - t))])

    def beat_offset_s(self, t: float) -> float:
        """Distance from `t` to the nearest measured beat, in seconds.

        Returns 0.0 when there is no beat list, and also when `t` sits outside the region the beat
        list covers. "No evidence" is not "evidence of a problem": a window past the last analysed
        beat should not be gated for the analyser having stopped early.
        """
        nearest = self._nearest(self.beats, t)
        if nearest is None:
            return 0.0
        offset = abs(nearest - t)
        if offset > 0.9 * self.period_s:
            # Closer to "this time is not covered" than to "this time is off the beat". A boundary
            # genuinely between two beats sits at most half a beat away, so anything near a whole
            # beat away is the edge of the data, not a mistake in the grid.
            return 0.0
        return offset

    def downbeat_offset_s(self, t: float) -> float | None:
        """Distance from `t` to the nearest detected downbeat, or None if none was stored."""
        nearest = self._nearest(self.downbeats, t)
        if nearest is None:
            return None
        return abs(nearest - t)


def grid_from_attribute(value: Mapping[str, object]) -> Grid:
    """Build a Grid from the stored `beat_grid` attribute value."""
    missing = [
        key for key in ("first_downbeat_s", "period_s", "beats_per_bar") if key not in value
    ]
    if missing:
        raise GridError(f"beat_grid is missing {', '.join(missing)}")

    period = float(value["period_s"])  # type: ignore[arg-type]
    return Grid(
        first_downbeat_s=float(value["first_downbeat_s"]),  # type: ignore[arg-type]
        period_s=period,
        beats_per_bar=int(value["beats_per_bar"]),  # type: ignore[arg-type]
        downbeats=tuple(float(d) for d in (value.get("downbeats") or ())),  # type: ignore[union-attr]
        beats=tuple(float(b) for b in (value.get("beats") or ())),  # type: ignore[union-attr]
        bpm=float(value.get("bpm", 60.0 / period)),  # type: ignore[arg-type]
    )


@dataclass(frozen=True, slots=True)
class LoopWindow:
    """One candidate: `n_bars` bars starting at `start_bar`, in seconds."""

    start_bar: int
    n_bars: int
    start_s: float
    end_s: float
    bar_s: float
    off_beat_s: float
    off_beat: bool
    downbeat_support: float

    @property
    def duration_s(self) -> float:
        return self.end_s - self.start_s

    @property
    def key(self) -> tuple[int, int]:
        return (self.start_bar, self.n_bars)


#: The last stretch of an Apple preview is where the cut lives. Measured on 144 fetched previews
#: (2026-12-08): the level is within 1 dB of the clip's body until a median of 29.89 s, and the fade
#: that follows is 0.07 s long at the median — 4 files longer than 0.5 s, one 1.36 s, none longer
#: than 2 s. So the fade is late and short, not "the last few seconds"; what is still true is that a
#: loop ending inside it repeats the cut every cycle.
#:
#: 1.5 s is the smallest round guard that covers the longest fade measured. Checked against real
#: beat grids on 170 previews: unguarded, 24 windows in 6 files ended past the fade onset; at 1.0 s,
#: 4 windows in 1 file still did (the 1.36 s fade); at 1.5 s, none — for 6.7% fewer candidate
#: windows than the unguarded set. A guaranteed artefact is worth that.
TAIL_GUARD_S = 1.5


def enumerate_windows(
    grid: Grid,
    duration_s: float,
    bar_lengths: Sequence[int] = (1, 2, 4, 8),
    *,
    tail_guard_s: float = TAIL_GUARD_S,
) -> list[LoopWindow]:
    """Every bar-aligned window of each length, at one-bar offsets.

    Order is deterministic — length ascending, then start bar ascending — so a caller that sorts
    on score alone still gets the same answer twice.

    ``tail_guard_s`` keeps the window off the end of the file, where the preview's cut and its
    short fade live. A loop built across that edge repeats the artefact every cycle, which is a
    guaranteed defect rather than a taste question, so it is excluded before scoring rather than
    penalised in it.
    """
    usable_s = duration_s - max(tail_guard_s, 0.0)
    total = grid.n_bars(usable_s)
    windows: list[LoopWindow] = []
    gate_s = OFF_BEAT_TOLERANCE_BEATS * grid.period_s
    db_tol = OFF_BEAT_TOLERANCE_BEATS * grid.period_s

    for n_bars in sorted({int(n) for n in bar_lengths}):
        if n_bars < 1:
            raise ValueError(f"bar length must be >= 1, got {n_bars}")
        if n_bars > total:
            continue
        for start_bar in range(0, total - n_bars + 1):
            start_s = grid.bar_start(start_bar)
            end_s = start_s + n_bars * grid.bar_s
            if end_s > usable_s + 1e-6:
                break

            off_beat = max(grid.beat_offset_s(start_s), grid.beat_offset_s(end_s))

            boundaries = [start_s + j * grid.bar_s for j in range(n_bars + 1)]
            support_hits = 0
            for b in boundaries:
                offset = grid.downbeat_offset_s(b)
                if offset is not None and offset <= db_tol:
                    support_hits += 1
            support = support_hits / len(boundaries) if grid.downbeats else 0.0

            windows.append(
                LoopWindow(
                    start_bar=start_bar,
                    n_bars=n_bars,
                    start_s=start_s,
                    end_s=end_s,
                    bar_s=grid.bar_s,
                    off_beat_s=off_beat,
                    off_beat=off_beat > gate_s,
                    downbeat_support=support,
                )
            )
    return windows


def windows_for_bars(
    grid: Grid, duration_s: float, lengths: Iterable[int]
) -> list[LoopWindow]:
    """Convenience wrapper kept separate so `bar_lengths` parsing lives in one place."""
    return enumerate_windows(grid, duration_s, tuple(lengths))
