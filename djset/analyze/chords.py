from __future__ import annotations

from collections.abc import Mapping
import contextlib
import math
import os
from typing import Any

from djset.analyze.base import Analyzer, Availability, inferred, measured
from djset.config import Config
from djset.errors import DecodeError, DjsetError, UpstreamFailed
from djset.types import AnalysisContext, Attribute

_ROOT_TO_PC: dict[str, int] = {
    "C": 0,
    "B#": 0,
    "C#": 1,
    "Db": 1,
    "D": 2,
    "D#": 3,
    "Eb": 3,
    "E": 4,
    "Fb": 4,
    "E#": 5,
    "F": 5,
    "F#": 6,
    "Gb": 6,
    "G": 7,
    "G#": 8,
    "Ab": 8,
    "A": 9,
    "A#": 10,
    "Bb": 10,
    "B": 11,
    "Cb": 11,
}

_QUALITY_MAP: dict[str, str] = {
    "maj": "maj",
    "min": "min",
    "dim": "dim",
    "aug": "aug",
    "sus2": "sus2",
    "sus4": "sus4",
    "maj7": "maj7",
    "min7": "min7",
    "7": "dom7",
    "dom7": "dom7",
    "hdim7": "hdim7",
    "m7b5": "hdim7",
    "minmaj7": "minmaj7",
    "maj6": "maj6",
    "min6": "min6",
    "9": "9",
    "maj9": "maj9",
    "min9": "min9",
    "11": "11",
    "13": "13",
}


def _parse_harte(chord: str) -> tuple[int | None, str]:
    """Parse a Harte chord label into (root_pc, normalized_quality)."""
    text = chord.strip()
    if not text or text == "N":
        return None, "other"

    base = text.split("/", 1)[0].strip()
    if not base or base == "N":
        return None, "other"

    if ":" in base:
        root_str, qual_str = base.split(":", 1)
        root_pc = _ROOT_TO_PC.get(root_str.strip())
        if root_pc is None:
            return None, "other"
        return root_pc, _QUALITY_MAP.get(qual_str.strip(), "other")

    root_pc = _ROOT_TO_PC.get(base)
    if root_pc is None:
        return None, "other"
    return root_pc, "maj"


def _merge_and_filter(
    entries: list[dict[str, Any]],
    *,
    merge_gap: float,
    min_dur: float,
) -> list[dict[str, Any]]:
    """Sort, merge matching adjacent chords, drop short chords and edge 'other' entries."""
    ordered = sorted(entries, key=lambda c: (c["start"], c["end"]))
    merged: list[dict[str, Any]] = []
    for item in ordered:
        if (
            merged
            and item["label"] == merged[-1]["label"]
            and (item["start"] - merged[-1]["end"]) < merge_gap
        ):
            merged[-1]["end"] = max(merged[-1]["end"], item["end"])
        else:
            merged.append(dict(item))

    filtered = [c for c in merged if (c["end"] - c["start"]) >= min_dur]

    while filtered and filtered[0]["quality"] == "other":
        filtered.pop(0)
    while filtered and filtered[-1]["quality"] == "other":
        filtered.pop()

    return filtered


def _extract_beat_grid(ctx: AnalysisContext) -> Mapping[str, Any]:
    tempo_up = ctx.upstream.get("tempo")
    if not isinstance(tempo_up, Mapping) or "beat_grid" not in tempo_up:
        raise UpstreamFailed(
            "tempo beat_grid missing from upstream",
            track_id=ctx.track.track_id,
            analyzer="chords",
        )
    beat_grid = tempo_up["beat_grid"]
    if isinstance(beat_grid, Attribute):
        beat_grid = beat_grid.value
    if not isinstance(beat_grid, Mapping):
        raise UpstreamFailed(
            "tempo beat_grid has invalid type",
            track_id=ctx.track.track_id,
            analyzer="chords",
        )
    return beat_grid


class ChordsAnalyzer(Analyzer):
    """Recognize time-aligned chord labels and compute chord change pace."""

    name = "chords"
    version = "1.0.0"
    requires = ("tempo",)
    prefers = ()
    attrs = ("chords", "chord_pace")
    params = {"min_dur": 0.1, "merge_gap": 0.05}

    def availability(self, cfg: Config) -> Availability:
        try:
            import lv_chordia  # noqa: F401
        except ImportError:
            return Availability(False, "not-installed")
        return Availability(True)

    def run(self, ctx: AnalysisContext) -> dict[str, Attribute]:
        beat_grid = _extract_beat_grid(ctx)

        try:
            import lv_chordia
        except ImportError as exc:
            raise DecodeError(
                "lv_chordia is not installed",
                track_id=ctx.track.track_id,
                analyzer=self.name,
            ) from exc

        # lv_chordia loads its checkpoint through torch.load with no weights_only argument,
        # and torch's default is True from 2.16 on, which refuses its own legacy-format
        # .sdict. This variable is torch's documented override and applies only where the
        # call site left weights_only unset.
        os.environ.setdefault("TORCH_FORCE_NO_WEIGHTS_ONLY_LOAD", "1")

        # lv_chordia takes a path and opens it with libsndfile, which cannot read `.m4a`.
        # Without this the model throws, the key analyser drops to its chroma tier, and the
        # same audio reports a different key depending on its container.
        from djset.decode import readable_path

        resolved_path, temp_path = readable_path(ctx.audio_path)
        try:
            with (
                open(os.devnull, "w", encoding="utf-8") as devnull,
                contextlib.redirect_stdout(devnull),
                contextlib.redirect_stderr(devnull),
            ):
                raw_chords = lv_chordia.chord_recognition(resolved_path)
        except DjsetError:
            raise
        except Exception as exc:
            raise DecodeError(
                f"Chord recognition failed for {ctx.audio_path}: {exc}",
                track_id=ctx.track.track_id,
                analyzer=self.name,
            ) from exc
        finally:
            if temp_path:
                with contextlib.suppress(OSError):
                    os.unlink(temp_path)

        mapped: list[dict[str, Any]] = []
        for entry in raw_chords:
            label = str(entry["chord"]).strip()
            root_pc, quality = _parse_harte(label)
            mapped.append(
                {
                    "start": float(entry["start_time"]),
                    "end": float(entry["end_time"]),
                    "label": label,
                    "root_pc": root_pc,
                    "quality": quality,
                }
            )

        min_dur = float(self.params["min_dur"])
        merge_gap = float(self.params["merge_gap"])
        chords = _merge_and_filter(mapped, merge_gap=merge_gap, min_dur=min_dur)

        if len(chords) < 2:
            raise DecodeError(
                "too few chords",
                track_id=ctx.track.track_id,
                analyzer=self.name,
            )

        beats = beat_grid.get("beats") or []
        first_downbeat = float(beat_grid.get("first_downbeat_s", 0.0))
        bpm = float(beat_grid.get("bpm", 0.0))
        beats_per_bar = int(beat_grid.get("beats_per_bar", 4))

        if beats and bpm > 0.0 and beats_per_bar > 0:
            last_beat = float(beats[-1])
            bar_dur = beats_per_bar * 60.0 / bpm
            n_bars = math.floor((last_beat - first_downbeat) / bar_dur)
        else:
            n_bars = 0

        warnings: list[dict[str, str]] = []
        if n_bars <= 0:
            chord_pace_val: float | None = None
            warnings.append(
                {
                    "code": "chord-pace-undef",
                    "message": "n_bars <= 0; chord_pace is undefined",
                }
            )
        else:
            chord_pace_val = round(len(chords) / n_bars, 4)

        source = f"{self.name}:{self.version}"
        result: dict[str, Any] = {
            "chords": measured("chords", chords, source),
            "chord_pace": inferred("chord_pace", chord_pace_val, source),
        }
        if warnings:
            result["__warnings__"] = warnings
        return result
