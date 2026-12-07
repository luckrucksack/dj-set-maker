from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from djset.analyze.base import Analyzer, Availability, measured
from djset.analyze.models import is_present
from djset.config import Config
from djset.errors import DecodeError, DjsetError, ModelMissing, UpstreamFailed
from djset.types import AnalysisContext, Attribute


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


def _merge_short_sections(
    sections: list[dict[str, Any]],
    min_dur_s: float,
) -> list[dict[str, Any]]:
    """Merge sections shorter than min_dur_s into the previous (or next for first) section."""
    ordered = sorted(sections, key=lambda s: (s["start"], s["end"]))
    merged: list[dict[str, Any]] = []
    for sec in ordered:
        if not merged:
            merged.append(dict(sec))
            continue
        if len(merged) == 1 and (merged[0]["end"] - merged[0]["start"]) < min_dur_s:
            merged[0] = {
                "start": min(merged[0]["start"], sec["start"]),
                "end": max(merged[0]["end"], sec["end"]),
                "label": sec["label"],
            }
            continue
        if (sec["end"] - sec["start"]) < min_dur_s:
            merged[-1]["end"] = max(merged[-1]["end"], sec["end"])
        else:
            merged.append(dict(sec))
    return merged


class StructureAnalyzer(Analyzer):
    """Segment musical structure using optional allin1 model."""

    name = "structure"
    version = "1.0.0"
    requires = ("tempo",)
    prefers = ()
    attrs = ("sections",)
    params = {"min_bars": 2}

    def availability(self, cfg: Config) -> Availability:
        try:
            import allin1  # type: ignore[import-not-found]  # noqa: F401
        except ImportError:
            return Availability(False, "not-installed")

        if not is_present(cfg, "allin1"):
            return Availability(False, "model-missing")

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

        try:
            import allin1  # type: ignore[import-not-found]
        except ImportError as exc:
            raise ModelMissing(
                "allin1 is not installed",
                track_id=ctx.track.track_id,
                analyzer=self.name,
            ) from exc

        try:
            raw = allin1.analyze(str(ctx.audio_path), keep_byproducts=False)
        except DjsetError:
            raise
        except Exception as exc:
            raise DecodeError(
                f"Structure analysis failed for {ctx.audio_path}: {exc}",
                track_id=ctx.track.track_id,
                analyzer=self.name,
            ) from exc

        if isinstance(raw, list):
            if not raw:
                raise DecodeError(
                    "allin1 returned no results",
                    track_id=ctx.track.track_id,
                    analyzer=self.name,
                )
            raw = raw[0]

        raw_segments = raw.segments if hasattr(raw, "segments") else raw["segments"]
        mapped: list[dict[str, Any]] = []
        for seg in raw_segments:
            if isinstance(seg, Mapping):
                start = float(seg["start"])
                end = float(seg["end"])
                label = str(seg["label"]).strip().lower()
            else:
                start = float(seg.start)
                end = float(seg.end)
                label = str(seg.label).strip().lower()
            mapped.append({"start": start, "end": end, "label": label})

        bar_dur = beats_per_bar * 60.0 / bpm
        min_dur_s = float(self.params["min_bars"]) * bar_dur
        sections = _merge_short_sections(mapped, min_dur_s)

        return {
            "sections": measured("sections", sections, f"{self.name}:{self.version}"),
        }
