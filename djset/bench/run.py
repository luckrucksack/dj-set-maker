from __future__ import annotations

import json
from pathlib import Path
import sqlite3
import sys
import types
from typing import Any

from djset.analyze.executor import run_batch
from djset.bench.manifest import Row, read_manifest
from djset.bench.report import mirex_weighted, spearman_rho
from djset.camelot import camelot, key_from_camelot
from djset.config import Config
from djset.errors import DbCorrupt, DbNotFound
from djset.ingest.scan import scan as ingest_scan
from djset.store import db, queries

_REPO_ROOT = Path(__file__).resolve().parent.parent.parent
_LATEST_PATH = _REPO_ROOT / "bench" / "latest.json"

_KEY_TO_PC: dict[str, int] = {
    "C": 0,
    "B#": 0,
    "C#": 1,
    "DB": 1,
    "D": 2,
    "D#": 3,
    "EB": 3,
    "E": 4,
    "FB": 4,
    "E#": 5,
    "F": 5,
    "F#": 6,
    "GB": 6,
    "G": 7,
    "G#": 8,
    "AB": 8,
    "A": 9,
    "A#": 10,
    "BB": 10,
    "B": 11,
    "CB": 11,
}


def _parse_truth_key(row: Row) -> tuple[int, str] | None:
    if row.key_true:
        parts = row.key_true.strip().split()
        if len(parts) == 2:
            tonic_pc = _KEY_TO_PC.get(parts[0].upper())
            mode_raw = parts[1].lower()
            mode = (
                "major"
                if mode_raw in ("major", "maj")
                else "minor"
                if mode_raw in ("minor", "min")
                else None
            )
            if tonic_pc is not None and mode is not None:
                return tonic_pc, mode
    if row.camelot_true:
        try:
            return key_from_camelot(row.camelot_true)
        except ValueError:
            return None
    return None


def _ensure_track(conn: sqlite3.Connection, path: Path):
    resolved = path.resolve()
    track = queries.find_by_path(conn, str(resolved))
    if track is not None:
        return track
    ingest_scan(conn, [resolved])
    return queries.find_by_path(conn, str(resolved))


def _evaluate_row(
    row: Row,
    track_id: str | None,
    attrs: dict[str, Any],
    cues: list[dict[str, Any]],
    analyzer_statuses: dict[str, str],
) -> dict[str, Any]:
    truth_key = _parse_truth_key(row)
    truth_camelot = row.camelot_true
    if truth_camelot is None and truth_key is not None:
        truth_camelot = camelot(truth_key[0], truth_key[1])

    key_attr = attrs.get("key")
    det_key: tuple[int, str] | None = None
    det_key_name: str | None = None
    if key_attr is not None and isinstance(key_attr.value, dict):
        pc = key_attr.value.get("tonic_pc")
        mode = key_attr.value.get("mode")
        if pc is not None and mode is not None:
            det_key = (int(pc), str(mode))
            det_key_name = str(key_attr.value.get("name") or f"{pc} {mode}")

    camelot_attr = attrs.get("camelot")
    det_camelot = str(camelot_attr.value) if camelot_attr is not None else None

    bpm_attr = attrs.get("bpm")
    det_bpm = float(bpm_attr.value) if bpm_attr is not None else None

    energy_attr = attrs.get("energy")
    det_energy = int(energy_attr.value) if energy_attr is not None else None

    beat_grid_attr = attrs.get("beat_grid")
    downbeats: list[float] = []
    if beat_grid_attr is not None and isinstance(beat_grid_attr.value, dict):
        downbeats = [float(d) for d in (beat_grid_attr.value.get("downbeats") or [])]

    cues_ok = analyzer_statuses.get("cues") == "ok" or "cues" in attrs
    cue_count = len(cues) if cues_ok else None
    cue_hits = 0
    if cues_ok and cues and downbeats:
        for cue in cues:
            pos = float(cue["pos_s"])
            if any(abs(pos - db_pos) <= 0.050 for db_pos in downbeats):
                cue_hits += 1

    key_exact: bool | None = None
    key_mirex: float | None = None
    if truth_key is not None:
        key_exact = det_key == truth_key
        key_mirex = mirex_weighted(det_key, truth_key)

    bpm_within2pct: bool | None = None
    bpm_octave_error: bool | None = None
    if row.bpm_true is not None and row.bpm_true > 0.0:
        if det_bpm is not None:
            bpm_within2pct = abs(det_bpm - row.bpm_true) / row.bpm_true <= 0.02
            ratio = det_bpm / row.bpm_true
            bpm_octave_error = (
                abs(ratio - 2.0) / 2.0 <= 0.02 or abs(ratio - 0.5) / 0.5 <= 0.02
            )
        else:
            bpm_within2pct = False
            bpm_octave_error = False

    row_status = "ok" if track_id is not None and any(v == "ok" for v in analyzer_statuses.values()) else "error"

    return {
        "path": str(row.path),
        "track_id": track_id,
        "missing": False,
        "status": row_status,
        "truth": {
            "key": row.key_true,
            "camelot": truth_camelot,
            "bpm": row.bpm_true,
            "energy": row.energy_true,
        },
        "detected": {
            "key": det_key_name,
            "camelot": det_camelot,
            "bpm": det_bpm,
            "energy": det_energy,
            "cues": cue_count,
        },
        "scores": {
            "key_exact": key_exact,
            "key_mirex": key_mirex,
            "bpm_within2pct": bpm_within2pct,
            "bpm_octave_error": bpm_octave_error,
            "cues_on_downbeat": (cue_hits / len(cues)) if cues_ok and cues else None,
        },
        "_cue_hits": cue_hits,
        "_cue_total": len(cues) if cues_ok else 0,
        "source": row.source,
        "notes": row.notes,
    }


def run_bench(
    conn: sqlite3.Connection,
    cfg: Config,
    manifest_path: Path | str,
) -> dict[str, Any]:
    """Run the analysis pipeline against a labelled manifest and write bench/latest.json."""
    m_path = Path(manifest_path)
    rows = read_manifest(m_path)

    row_tracks: dict[int, str | None] = {}
    track_ids_to_analyze: list[str] = []

    for idx, row in enumerate(rows):
        if row.missing:
            row_tracks[idx] = None
            continue
        track = _ensure_track(conn, row.path)
        tid = track.track_id if track is not None else None
        row_tracks[idx] = tid
        if tid is not None and tid not in track_ids_to_analyze:
            track_ids_to_analyze.append(tid)

    statuses_by_track: dict[str, dict[str, str]] = {}
    if track_ids_to_analyze:
        batch = run_batch(conn, cfg, track_ids_to_analyze)
        for tr in batch.tracks:
            statuses_by_track[tr.track_id] = tr.analyzers

    evaluated_rows: list[dict[str, Any]] = []
    missing_count = 0

    key_exact_hits = 0
    key_mirex_scores: list[float] = []
    bpm_within_hits = 0
    bpm_total = 0
    bpm_octave_errors = 0
    energy_true_vals: list[float] = []
    energy_det_vals: list[float] = []
    total_cues = 0
    total_cue_hits = 0
    present_count = 0

    for idx, row in enumerate(rows):
        if row.missing:
            missing_count += 1
            evaluated_rows.append(
                {
                    "path": str(row.path),
                    "track_id": None,
                    "missing": True,
                    "status": "missing",
                    "truth": {
                        "key": row.key_true,
                        "camelot": row.camelot_true,
                        "bpm": row.bpm_true,
                        "energy": row.energy_true,
                    },
                    "detected": {
                        "key": None,
                        "camelot": None,
                        "bpm": None,
                        "energy": None,
                        "cues": None,
                    },
                    "scores": {
                        "key_exact": None,
                        "key_mirex": None,
                        "bpm_within2pct": None,
                        "bpm_octave_error": None,
                        "cues_on_downbeat": None,
                    },
                    "source": row.source,
                    "notes": row.notes,
                }
            )
            continue

        present_count += 1
        tid = row_tracks[idx]
        attrs = queries.get_attributes(conn, tid) if tid is not None else {}
        cues = queries.get_cues(conn, tid) if tid is not None else []
        analyzer_statuses = statuses_by_track.get(tid, {}) if tid is not None else {}

        entry = _evaluate_row(row, tid, attrs, cues, analyzer_statuses)
        cue_hits = int(entry.pop("_cue_hits"))
        cue_total = int(entry.pop("_cue_total"))

        scores = entry["scores"]
        if scores["key_exact"] is not None:
            if scores["key_exact"]:
                key_exact_hits += 1
            key_mirex_scores.append(float(scores["key_mirex"]))

        if scores["bpm_within2pct"] is not None:
            bpm_total += 1
            if scores["bpm_within2pct"]:
                bpm_within_hits += 1
            if scores["bpm_octave_error"]:
                bpm_octave_errors += 1

        det_energy = entry["detected"]["energy"]
        if row.energy_true is not None and det_energy is not None:
            energy_true_vals.append(float(row.energy_true))
            energy_det_vals.append(float(det_energy))

        total_cues += cue_total
        total_cue_hits += cue_hits
        evaluated_rows.append(entry)

    n_key = len(key_mirex_scores)
    result: dict[str, Any] = {
        "manifest": str(m_path),
        "n": present_count,
        "missing": missing_count,
        "key": {
            "exact": round(key_exact_hits / n_key, 4) if n_key > 0 else None,
            "mirex": round(sum(key_mirex_scores) / n_key, 4) if n_key > 0 else None,
        },
        "bpm": {
            "within2pct": round(bpm_within_hits / bpm_total, 4) if bpm_total > 0 else None,
            "octave_errors": bpm_octave_errors,
        },
        "energy": {
            "spearman": spearman_rho(energy_true_vals, energy_det_vals),
        },
        "cues": {
            "on_downbeat": round(total_cue_hits / total_cues, 4) if total_cues > 0 else None,
            "mean_count": round(total_cues / present_count, 4) if present_count > 0 else None,
        },
        "rows": evaluated_rows,
    }
    if missing_count > 0:
        result["note"] = (
            f"{missing_count} missing row(s) excluded from metric denominators."
        )

    _LATEST_PATH.parent.mkdir(parents=True, exist_ok=True)
    _LATEST_PATH.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    return result


def _cli_run(cfg: Config, manifest_path: Path) -> dict[str, Any]:
    if not cfg.db_path.is_file():
        raise DbNotFound(
            f"Database not found at {cfg.db_path}. Run `djset db init` first."
        )
    try:
        conn = db.connect(cfg.db_path)
    except sqlite3.DatabaseError as exc:
        raise DbCorrupt(f"Failed to open database at {cfg.db_path}: {exc}") from exc
    try:
        db.check_schema(conn)
        return run_bench(conn, cfg, manifest_path)
    except sqlite3.DatabaseError as exc:
        raise DbCorrupt(f"Database error at {cfg.db_path}: {exc}") from exc
    finally:
        conn.close()


class _CallableRunModule(types.ModuleType):
    def __call__(self, cfg: Config, manifest_path: Path) -> dict[str, Any]:
        return _cli_run(cfg, manifest_path)


sys.modules[__name__].__class__ = _CallableRunModule
