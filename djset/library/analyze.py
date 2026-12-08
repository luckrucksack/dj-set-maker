"""Analyze: the repo's own detectors, run over the catalog.

The important decision here is what is **not** written: a second BPM detector, a second key
detector, a second loudness meter. ``djset.analyze`` already has them, they are already tested,
and the AGENTS.md rule is that two copies of the same DSP drift until one of them is wrong. So
this module builds an :class:`~djset.types.AnalysisContext` around a file that is not in the
production database, runs the *same* analyzer classes in the *same* order, and stores their
attribute values in the catalog's ``analysis`` row.

What that gives Chris's collection, per track:

* ``bpm`` + ``bpm_confidence`` + the full beat grid's fold evidence (librosa tier or beat_this,
  whichever is installed — the analyzers decide, not this file)
* ``key`` / ``camelot`` / ``key_confidence`` — Krumhansl-style chroma profile, mapped onto the
  Camelot wheel by the same ``djset.core.camelot`` the sequencer uses
* ``lufs`` (BS.1770-4 integrated), ``true_peak_dbtp`` (4× oversampled), ``lra`` (EBU Tech 3342)
  and ``dr`` (3 s block crest factor, second-highest block — the TT DR definition)
* ``replaygain_db``: the ReplayGain 2.0 tag value, ``-18.0 - lufs``, so the number written into
  the file later is the same number the catalog holds
* ``onset_energy`` and ``onset_profile``: beat-synced onset strength, which is the repo's
  established measure of whether a lead will speak over a percussive bed (texture law, taste
  ledger). Computed here for every track so the ranker can ask the question without decoding.

What is left NULL, on purpose: ``danceability``, ``voice``, ``genre_top``, ``mood``. None of
them has a licence-clean local model in this repo yet, and a heuristic guess dressed as a
measurement is exactly what this project forbids. The columns exist so an ONNX/CLAP backend can
fill them later without a migration; ``error`` says why they are empty today.
"""

from __future__ import annotations

import math
import sqlite3
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Iterable, Sequence

import numpy as np

from djset.analyze.registry import ANALYZERS
from djset.config import Config
from djset.decode import decode_audio
from djset.errors import DjsetError
from djset.render import measure
from djset.types import AnalysisContext, Track

from . import catalog

__all__ = ["AnalyzeReport", "analyze", "dr_crest", "onset_profile", "DEFAULT_ANALYZERS"]

DEFAULT_ANALYZERS: tuple[str, ...] = ("tempo", "key", "energy")

#: The librosa rate the analyzers themselves use. Kept here so the onset pass measures the same
#: signal the tempo and key passes did.
ANALYZER_SR = 22050

#: ReplayGain 2.0 reference loudness. A tag of -18.0 LUFS is "no change".
REPLAYGAIN_REFERENCE_LUFS = -18.0


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


@dataclass(slots=True)
class AnalyzeReport:
    analyzed: int = 0
    failed: int = 0
    skipped: int = 0
    seconds: float = 0.0
    fields: dict[str, int] = field(default_factory=dict)
    errors: list[dict[str, Any]] = field(default_factory=list)

    def as_dict(self) -> dict[str, Any]:
        return {
            "analyzed": self.analyzed,
            "failed": self.failed,
            "skipped": self.skipped,
            "seconds": round(self.seconds, 2),
            "fields": self.fields,
            "errors": self.errors,
        }


def dr_crest(y: np.ndarray, sr: int, *, block_s: float = 3.0) -> float | None:
    """DR as the TT dynamic-range meter defines it: second-highest 3 s block crest ratio.

    For each block, ``peak_db - rms_db``. The loudest block is usually a clipped snare or a
    sample drop and would flatter the number, so the *second* highest is taken — that is the
    documented behaviour of the meter everyone means when they say "DR7".

    Returns ``None`` for audio shorter than one block: a 2-second clip has no 3-second blocks and
    inventing a number for it would be a guess.
    """
    mono = y if y.ndim == 1 else np.mean(y, axis=1)
    n = int(block_s * sr)
    if n <= 0 or mono.size < n:
        return None
    blocks = mono.size // n
    ratios: list[float] = []
    for i in range(blocks):
        block = mono[i * n : (i + 1) * n]
        peak = float(np.max(np.abs(block)))
        rms = float(np.sqrt(np.mean(np.square(block, dtype=np.float64))))
        if rms <= 0.0:
            continue
        ratios.append(20.0 * math.log10(max(peak, 1e-9) / rms))
    if not ratios:
        return None
    ratios.sort(reverse=True)
    return round(ratios[1] if len(ratios) > 1 else ratios[0], 2)


def onset_profile(
    y: np.ndarray, sr: int, beats: Sequence[float], *, beats_per_bar: int = 4
) -> tuple[float | None, list[dict[str, float]] | None]:
    """Beat-synced onset strength: the mean over beats, and the per-bar profile.

    This is the measure the taste ledger uses to explain why a staccato exotica lead speaks over
    a busy bed while a smooth string pad does not: onset energy *at the beat* is articulation,
    and articulation is what survives a percussive mix. It is computed on the same 22.05 kHz
    mono signal the tempo pass used, so a bar here lines up with the grid the sequencer would
    use.
    """
    import librosa

    if y.size == 0 or not beats:
        return None, None
    hop = 512
    env = librosa.onset.onset_strength(y=y.astype(np.float32), sr=sr, hop_length=hop)
    if env.size == 0:
        return None, None
    times = librosa.frames_to_time(np.arange(env.size), sr=sr, hop_length=hop)
    beat_times = np.asarray([b for b in beats if 0.0 <= b <= times[-1]], dtype=float)
    if beat_times.size == 0:
        return None, None
    at_beats = np.interp(beat_times, times, env)
    mean_energy = float(np.mean(at_beats))
    profile: list[dict[str, float]] = []
    step = max(1, int(beats_per_bar))
    for i in range(0, at_beats.size - step + 1, step):
        bar = at_beats[i : i + step]
        profile.append(
            {"start": round(float(beat_times[i]), 3), "energy": round(float(np.mean(bar)), 4)}
        )
    return round(mean_energy, 4), profile or None


def _build_context(row: sqlite3.Row, cfg: Config) -> AnalysisContext:
    path = Path(row["path"])
    track = Track(
        track_id=str(row["file_id"]),
        path=path,
        content_hash=row["content_hash"],
        format=row["ext"],
        duration_s=row["duration_s"],
        sample_rate=row["sample_rate"],
        channels=row["channels"],
        bitrate_kbps=row["bitrate_kbps"],
        size_bytes=row["size_bytes"],
        mtime_ns=row["mtime_ns"],
    )
    return AnalysisContext(track=track, audio_path=path, cfg=cfg)


def _value(attr: Any) -> Any:
    return getattr(attr, "value", attr)


def analyze(
    conn: sqlite3.Connection,
    *,
    limit: int | None = None,
    force: bool = False,
    analyzers: Sequence[str] = DEFAULT_ANALYZERS,
    progress: Callable[[int, int], None] | None = None,
    rows: Iterable[sqlite3.Row] | None = None,
    cfg: Config | None = None,
) -> AnalyzeReport:
    """Run the analyzers over every file that has no analysis row (or ``--force``)."""
    report = AnalyzeReport()
    config = cfg or Config.resolve()
    unknown = [name for name in analyzers if name not in ANALYZERS]
    if unknown:
        raise ValueError(f"unknown analyzer(s): {unknown}")

    if rows is None:
        where = "missing_at IS NULL AND probe_ok = 1 AND decode_ok IS NOT 0"
        if not force:
            where += " AND file_id NOT IN (SELECT file_id FROM analysis)"
        rows = catalog.iter_files(conn, where=where)
    pending = list(rows)
    if limit is not None:
        pending = pending[:limit]

    for index, row in enumerate(pending, start=1):
        started = time.monotonic()
        out = _analyze_one(conn, row, config, analyzers)
        report.seconds += time.monotonic() - started
        if out is None:
            report.skipped += 1
            continue
        catalog.set_analysis(conn, str(row["file_id"]), out)
        conn.commit()
        if out.get("error"):
            report.failed += 1
            report.errors.append({"path": row["path"], "message": out["error"]})
        else:
            report.analyzed += 1
        for key in out:
            if out[key] is not None and key not in ("error", "analyzed_at", "analyzer"):
                report.fields[key] = report.fields.get(key, 0) + 1
        if progress is not None and (index % 10 == 0 or index == len(pending)):
            progress(index, len(pending))

    return report


def _analyze_one(
    conn: sqlite3.Connection,
    row: sqlite3.Row,
    cfg: Config,
    analyzers: Sequence[str],
) -> dict[str, Any] | None:
    path = Path(row["path"])
    if not path.exists():
        return None
    ctx = _build_context(row, cfg)
    out: dict[str, Any] = {"analyzer": "djset.analyze+" + ",".join(analyzers),
                           "analyzed_at": _now()}
    errors: list[str] = []

    # -- the analyzers the repo already has ---------------------------------
    upstream: dict[str, dict] = {}
    for name in ("tempo", "chords", "key", "structure", "cues", "energy"):
        if name not in analyzers and name not in _implied(analyzers):
            continue
        try:
            result = ANALYZERS[name]().run(ctx)
        except DjsetError as exc:
            errors.append(f"{name}: {exc.message}")
            continue
        except Exception as exc:  # a decoder surprise must not kill the batch
            errors.append(f"{name}: {type(exc).__name__}: {exc}")
            continue
        ctx.upstream[name] = result
        upstream[name] = result

    tempo = upstream.get("tempo") or {}
    key = upstream.get("key") or {}
    energy = upstream.get("energy") or {}

    out["bpm"] = _value(tempo.get("bpm"))
    out["bpm_confidence"] = _value(tempo.get("bpm_confidence"))
    key_val = _value(key.get("key")) or {}
    if isinstance(key_val, dict):
        out["key_tonic_pc"] = key_val.get("tonic_pc")
        out["key_mode"] = key_val.get("mode")
        out["key_name"] = key_val.get("name")
    out["camelot"] = _value(key.get("camelot"))
    out["key_confidence"] = _value(key.get("key_confidence"))
    out["lufs"] = _value(energy.get("lufs"))

    # -- loudness, true peak, LRA, DR: measured at the file's own rate ------
    native_sr = int(row["sample_rate"] or 44100)
    try:
        audio = decode_audio(path, native_sr, channels=2, duration_s=row["duration_s"],
                             track_id=str(row["file_id"]))
    except DjsetError as exc:
        errors.append(f"decode: {exc.message}")
        audio = None
    if audio is not None and audio.size:
        lufs_value = measure.lufs(audio, native_sr)
        out["lufs"] = lufs_value if lufs_value is not None else out.get("lufs")
        out["true_peak_dbtp"] = measure.true_peak_db(audio, native_sr)
        out["lra"] = measure.loudness_range(audio, native_sr)
        out["dr"] = dr_crest(audio, native_sr)
        if out["lufs"] is not None:
            out["replaygain_db"] = round(REPLAYGAIN_REFERENCE_LUFS - float(out["lufs"]), 2)

    # -- beat-synced onset energy ------------------------------------------
    beat_grid = _value(tempo.get("beat_grid")) or {}
    beats = beat_grid.get("beats") if isinstance(beat_grid, dict) else None
    try:
        y, sr = ctx.load(sr=ANALYZER_SR, mono=True)
        mean_energy, profile = onset_profile(
            y, sr, beats or [], beats_per_bar=int(beat_grid.get("beats_per_bar") or 4)
        )
        out["onset_energy"] = mean_energy
        if profile:
            out["onset_profile"] = profile
    except Exception as exc:
        errors.append(f"onset: {type(exc).__name__}: {exc}")

    if errors:
        out["error"] = "; ".join(errors)[:500]
    return out


def _implied(analyzers: Sequence[str]) -> set[str]:
    """Hard dependencies the registry would expand anyway; declared here so the loop is clear."""
    implied: set[str] = set()
    for name in analyzers:
        cls = ANALYZERS.get(name)
        if cls is not None:
            implied.update(cls.requires)
    return implied
