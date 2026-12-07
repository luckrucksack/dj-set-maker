from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

import librosa
import numpy as np

from djset.analyze.base import Analyzer, Availability, inferred
from djset.config import Config
from djset.errors import DecodeError, UpstreamFailed
from djset.types import AnalysisContext, Attribute

_KIND_PRIORITY: dict[str, int] = {
    "drop": 0,
    "load": 1,
    "cue": 2,
    "outro": 3,
}
_DROP_LABELS = frozenset(("drop", "chorus"))
_HOP_LENGTH = 512
_SR = 22050


def snap(t: float, downbeats: Sequence[float] | np.ndarray, tol: float) -> float:
    """Snap timestamp t to the nearest downbeat if within tol seconds, else return t."""
    t_val = float(t)
    if len(downbeats) == 0:
        return t_val
    nearest = min((float(d) for d in downbeats), key=lambda d: abs(d - t_val))
    if abs(nearest - t_val) <= tol:
        return nearest
    return t_val


def bar_of(pos: float, first_downbeat: float, bar_dur: float) -> int:
    """Return the 1-indexed bar number for position pos."""
    return int(round((float(pos) - float(first_downbeat)) / float(bar_dur))) + 1


def _extract_beat_grid(ctx: AnalysisContext, analyzer_name: str) -> Mapping[str, Any]:
    tempo_up = ctx.upstream.get("tempo")
    if not isinstance(tempo_up, Mapping) or "beat_grid" not in tempo_up:
        raise UpstreamFailed(
            "tempo beat_grid missing from upstream",
            track_id=ctx.track.track_id,
            analyzer=analyzer_name,
        )
    beat_grid = tempo_up["beat_grid"]
    if isinstance(beat_grid, Attribute):
        beat_grid = beat_grid.value
    if not isinstance(beat_grid, Mapping):
        raise UpstreamFailed(
            "tempo beat_grid has invalid type",
            track_id=ctx.track.track_id,
            analyzer=analyzer_name,
        )
    return beat_grid


def _extract_sections(ctx: AnalysisContext) -> list[Mapping[str, Any]] | None:
    struct_up = ctx.upstream.get("structure")
    if not isinstance(struct_up, Mapping) or "sections" not in struct_up:
        return None
    sections = struct_up["sections"]
    if isinstance(sections, Attribute):
        sections = sections.value
    if (
        isinstance(sections, Sequence)
        and not isinstance(sections, (str, bytes))
        and len(sections) >= 2
    ):
        return [s for s in sections if isinstance(s, Mapping)]
    return None


def _make_cue(
    pos_s: float,
    kind: str,
    label: str,
    confidence: float,
    first_downbeat: float,
    bar_dur: float,
) -> dict[str, Any]:
    pos_val = float(pos_s)
    return {
        "pos_s": pos_val,
        "bar": bar_of(pos_val, first_downbeat, bar_dur),
        "label": str(label),
        "kind": str(kind),
        "confidence": float(confidence),
    }


def _cues_from_structure(
    sections: list[Mapping[str, Any]],
    downbeats: list[float],
    first_downbeat: float,
    bar_dur: float,
    *,
    max_cues: int,
    snap_tol: float,
    min_gap_bars: float,
) -> list[dict[str, Any]]:
    min_gap_s = min_gap_bars * bar_dur

    # Rule 1: load cue at first downbeat.
    candidates: list[dict[str, Any]] = [
        {"pos_s": float(downbeats[0]), "kind": "load", "label": "first downbeat"}
    ]

    # Rule 2: one cue per section boundary after the first, snapped.
    for idx in range(1, len(sections)):
        sec = sections[idx]
        prev_sec = sections[idx - 1]
        sec_label = str(sec["label"]).strip().lower()
        prev_label = str(prev_sec["label"]).strip().lower()
        pos_s = snap(float(sec["start"]), downbeats, snap_tol)
        kind = "drop" if sec_label in _DROP_LABELS and sec_label != prev_label else "cue"
        candidates.append({"pos_s": pos_s, "kind": kind, "label": sec_label})

    # Rule 3: drop any cue within min_gap_bars bars of the previous cue.
    spaced: list[dict[str, Any]] = [candidates[0]]
    for cand in candidates[1:]:
        if (cand["pos_s"] - spaced[-1]["pos_s"]) >= min_gap_s:
            spaced.append(cand)

    # Rule 4: cap at max_cues, keeping the first, prioritizing drop > load > cue > outro then position.
    if len(spaced) > max_cues:
        first = spaced[0]
        remainder = sorted(
            spaced[1:],
            key=lambda c: (_KIND_PRIORITY.get(c["kind"], 99), c["pos_s"]),
        )
        kept = [first] + remainder[: max(0, max_cues - 1)]
        kept.sort(key=lambda c: c["pos_s"])
    else:
        kept = spaced

    # Rule 5: always include the last section's start as kind "outro" if a slot remains.
    outro_pos = snap(float(sections[-1]["start"]), downbeats, snap_tol)
    outro_label = str(sections[-1]["label"]).strip().lower() or "outro"
    existing_outro = next(
        (c for c in kept[1:] if abs(c["pos_s"] - outro_pos) < 1e-6),
        None,
    )
    if existing_outro is not None:
        if existing_outro["kind"] == "cue":
            existing_outro["kind"] = "outro"
    elif len(kept) < max_cues and all(
        abs(c["pos_s"] - outro_pos) >= min_gap_s for c in kept
    ):
        kept.append({"pos_s": outro_pos, "kind": "outro", "label": outro_label})
        kept.sort(key=lambda c: c["pos_s"])

    return [
        _make_cue(
            c["pos_s"],
            c["kind"],
            c["label"],
            0.8,
            first_downbeat,
            bar_dur,
        )
        for c in kept
    ]


def _cues_fallback(
    ctx: AnalysisContext,
    beats: list[float],
    downbeats: list[float],
    first_downbeat: float,
    bar_dur: float,
    *,
    fallback_max: int,
    fallback_min_bars: float,
    analyzer_name: str,
) -> list[dict[str, Any]]:
    try:
        y, sr = ctx.load(sr=_SR, mono=True)
    except DecodeError as exc:
        raise DecodeError(
            exc.message,
            track_id=ctx.track.track_id,
            analyzer=analyzer_name,
        ) from exc

    peak_times: list[float] = []
    if y.size > 0 and len(beats) >= 2:
        chroma = librosa.feature.chroma_cqt(y=y, sr=sr, hop_length=_HOP_LENGTH)
        if chroma.shape[1] > 0:
            beat_frames = np.clip(
                librosa.time_to_frames(
                    np.asarray(beats, dtype=np.float64),
                    sr=sr,
                    hop_length=_HOP_LENGTH,
                ),
                0,
                chroma.shape[1],
            )
            bounds = np.append(beat_frames, chroma.shape[1])
            sync_chroma = librosa.util.sync(
                chroma, bounds, aggregate=np.median, pad=False
            )
            if sync_chroma.shape[1] >= 2:
                odf = librosa.onset.onset_strength_multi(
                    S=sync_chroma, aggregate=np.mean
                )[0]
                max_odf = float(np.max(odf)) if odf.size > 0 else 0.0
                if max_odf > 0.0:
                    norm_odf = odf / max_odf
                    peaks = librosa.util.peak_pick(
                        norm_odf,
                        pre_max=2,
                        post_max=2,
                        pre_avg=4,
                        post_avg=4,
                        delta=0.15,
                        wait=4,
                    )
                    for idx in peaks:
                        if 0 <= int(idx) < len(beats):
                            raw_t = float(beats[int(idx)])
                            snapped_t = snap(raw_t, downbeats, bar_dur)
                            peak_times.append(snapped_t)

    min_gap_s = fallback_min_bars * bar_dur
    kept_times: list[float] = []
    for t in sorted(peak_times):
        if not kept_times or (t - kept_times[-1]) >= min_gap_s:
            kept_times.append(t)
        if len(kept_times) >= fallback_max:
            break

    if not kept_times:
        return [
            _make_cue(
                float(downbeats[0]),
                "load",
                "first downbeat",
                0.2,
                first_downbeat,
                bar_dur,
            )
        ]

    return [
        _make_cue(
            t,
            "cue",
            f"bar {bar_of(t, first_downbeat, bar_dur)}",
            0.35,
            first_downbeat,
            bar_dur,
        )
        for t in kept_times
    ]


class CuesAnalyzer(Analyzer):
    """Derive DJ cue points from track structure or beat-synchronous novelty."""

    name = "cues"
    version = "1.0.0"
    requires = ("tempo",)
    prefers = ("structure",)
    attrs = ("cues",)
    params = {
        "max_cues": 8,
        "snap_tol": 0.25,
        "min_gap_bars": 1,
        "fallback_max": 6,
        "fallback_min_bars": 8,
    }

    def availability(self, cfg: Config) -> Availability:
        return Availability(True)

    def run(self, ctx: AnalysisContext) -> dict[str, Attribute]:
        beat_grid = _extract_beat_grid(ctx, self.name)
        bpm = float(beat_grid.get("bpm", 0.0))
        beats_per_bar = int(beat_grid.get("beats_per_bar", 4))
        if bpm <= 0.0 or beats_per_bar <= 0:
            raise UpstreamFailed(
                "tempo beat_grid has invalid bpm or beats_per_bar",
                track_id=ctx.track.track_id,
                analyzer=self.name,
            )

        raw_downbeats = beat_grid.get("downbeats") or []
        raw_beats = beat_grid.get("beats") or []
        first_downbeat = float(
            beat_grid.get("first_downbeat_s", raw_downbeats[0] if raw_downbeats else 0.0)
        )
        downbeats = (
            [float(d) for d in raw_downbeats] if raw_downbeats else [first_downbeat]
        )
        beats = [float(b) for b in raw_beats] if raw_beats else list(downbeats)
        bar_dur = beats_per_bar * 60.0 / bpm

        sections = _extract_sections(ctx)
        if sections is not None and len(sections) >= 2:
            cues = _cues_from_structure(
                sections,
                downbeats,
                first_downbeat,
                bar_dur,
                max_cues=int(self.params["max_cues"]),
                snap_tol=float(self.params["snap_tol"]),
                min_gap_bars=float(self.params["min_gap_bars"]),
            )
        else:
            cues = _cues_fallback(
                ctx,
                beats,
                downbeats,
                first_downbeat,
                bar_dur,
                fallback_max=int(self.params["fallback_max"]),
                fallback_min_bars=float(self.params["fallback_min_bars"]),
                analyzer_name=self.name,
            )

        return {
            "cues": inferred("cues", cues, f"{self.name}:{self.version}"),
        }
