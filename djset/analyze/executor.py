from __future__ import annotations

from dataclasses import dataclass, field
import json
from pathlib import Path
import sqlite3
import time
from typing import Any

from djset.analyze import base, energy as energy_mod, registry
from djset.config import Config
from djset.errors import DjsetError, TrackNotFound
from djset.store import db, queries
from djset.types import AnalysisContext, Attribute


@dataclass(slots=True)
class TrackResult:
    track_id: str
    status: str
    analyzers: dict[str, str]
    attrs: dict[str, dict]
    warnings: list[dict]


@dataclass(slots=True)
class BatchResult:
    tracks: list[TrackResult]
    counts: dict[str, int]
    warnings: list[dict]


@dataclass(slots=True)
class _ExecutorContext(AnalysisContext):
    """AnalysisContext subclass carrying library-wide statistics."""

    library_stats: dict[str, tuple[int, float, float]] = field(default_factory=dict)


def _attr_to_dict(attr: Attribute) -> dict[str, Any]:
    return {
        "value": attr.value,
        "provenance": attr.provenance.value,
        "source": attr.source,
        "confidence": attr.confidence,
    }


def _record_skipped_or_error(
    conn: sqlite3.Connection,
    track_id: str,
    analyzer_name: str,
    analyzer_version: str,
    p_hash: str,
    params_json: str,
    status: str,
    error_code: str | None,
    error_message: str | None,
    started_at: str,
    finished_at: str,
    duration_ms: int,
) -> None:
    queries.record_run(
        conn,
        track_id,
        analyzer_name,
        analyzer_version,
        p_hash,
        params_json,
        status,
        error_code,
        error_message,
        started_at,
        finished_at,
        duration_ms,
        None,
    )


def _populate_cached(
    conn: sqlite3.Connection,
    track_id: str,
    analyzer: base.Analyzer,
    ctx: _ExecutorContext,
    track_attrs: dict[str, dict],
) -> None:
    stored = queries.get_attributes(conn, track_id)
    upstream_vals: dict[str, Any] = {}
    for attr_name in analyzer.attrs:
        attr = stored.get(attr_name)
        if attr is not None:
            upstream_vals[attr_name] = attr.value
            track_attrs[attr_name] = _attr_to_dict(attr)
    ctx.upstream[analyzer.name] = upstream_vals


def run_batch(
    conn: sqlite3.Connection,
    cfg: Config,
    track_ids: list[str],
    names: list[str] | None = None,
    force: bool = False,
) -> BatchResult:
    """Execute the analysis pipeline for each track in order."""
    resolved_names = registry.resolve(names)
    library_stats = queries.get_library_stats(conn)

    track_results: list[TrackResult] = []
    batch_warnings: list[dict] = []

    for track_id in track_ids:
        track = queries.get_track(conn, track_id)
        if track is None:
            raise TrackNotFound(f"Track not found: {track_id}", track_id=track_id)

        ctx = _ExecutorContext(
            track=track,
            audio_path=Path(track.path),
            cfg=cfg,
            library_stats=library_stats,
        )

        analyzers_status: dict[str, str] = {}
        track_attrs: dict[str, dict] = {}
        track_warnings: list[dict] = []
        succeeded: set[str] = set()

        for name in resolved_names:
            analyzer_cls = registry.ANALYZERS.get(name)
            if analyzer_cls is None:
                now = db.utcnow()
                _record_skipped_or_error(
                    conn,
                    track_id,
                    name,
                    "unknown",
                    "",
                    "{}",
                    "error",
                    "registry",
                    f"Analyzer {name!r} is not registered",
                    now,
                    now,
                    0,
                )
                analyzers_status[name] = "error"
                continue

            analyzer = analyzer_cls()
            params_json = json.dumps(
                analyzer.params, sort_keys=True, separators=(",", ":")
            )
            p_hash = base.params_hash(analyzer.params)

            avail = analyzer.availability(cfg)
            if not avail.ok:
                now = db.utcnow()
                _record_skipped_or_error(
                    conn,
                    track_id,
                    analyzer.name,
                    analyzer.version,
                    p_hash,
                    params_json,
                    "skipped",
                    avail.reason,
                    avail.reason,
                    now,
                    now,
                    0,
                )
                analyzers_status[analyzer.name] = "skipped"
                continue

            missing_reqs = [req for req in analyzer.requires if req not in succeeded]
            if missing_reqs:
                now = db.utcnow()
                _record_skipped_or_error(
                    conn,
                    track_id,
                    analyzer.name,
                    analyzer.version,
                    p_hash,
                    params_json,
                    "skipped",
                    "upstream-failed",
                    f"Required upstream analyzer(s) did not succeed: {', '.join(missing_reqs)}",
                    now,
                    now,
                    0,
                )
                analyzers_status[analyzer.name] = "skipped"
                continue

            if not force and queries.find_cached_run(
                conn, track_id, analyzer.name, analyzer.version, p_hash
            ):
                _populate_cached(conn, track_id, analyzer, ctx, track_attrs)
                analyzers_status[analyzer.name] = "ok"
                succeeded.add(analyzer.name)
                continue

            started_at = db.utcnow()
            t0 = time.monotonic()
            try:
                raw_result = analyzer.run(ctx)
            except DjsetError as exc:
                duration_ms = int(round((time.monotonic() - t0) * 1000))
                _record_skipped_or_error(
                    conn,
                    track_id,
                    analyzer.name,
                    analyzer.version,
                    p_hash,
                    params_json,
                    "error",
                    exc.code,
                    str(exc),
                    started_at,
                    db.utcnow(),
                    duration_ms,
                )
                analyzers_status[analyzer.name] = "error"
                continue
            except Exception as exc:
                duration_ms = int(round((time.monotonic() - t0) * 1000))
                _record_skipped_or_error(
                    conn,
                    track_id,
                    analyzer.name,
                    analyzer.version,
                    p_hash,
                    params_json,
                    "error",
                    "internal",
                    str(exc) or type(exc).__name__,
                    started_at,
                    db.utcnow(),
                    duration_ms,
                )
                analyzers_status[analyzer.name] = "error"
                continue

            duration_ms = int(round((time.monotonic() - t0) * 1000))
            finished_at = db.utcnow()

            raw_dict = dict(raw_result)
            raw_warnings = raw_dict.pop("__warnings__", None)
            diagnostics = raw_dict.pop("__diagnostics__", None)
            attrs_only: dict[str, Attribute] = raw_dict

            output_payload: dict[str, Any] = {
                attr_name: attr.value for attr_name, attr in attrs_only.items()
            }
            if diagnostics is not None:
                output_payload["__diagnostics__"] = diagnostics
            output_json = json.dumps(output_payload, sort_keys=True)

            run_id = queries.record_run(
                conn,
                track_id,
                analyzer.name,
                analyzer.version,
                p_hash,
                params_json,
                "ok",
                None,
                None,
                started_at,
                finished_at,
                duration_ms,
                output_json,
            )

            upstream_vals: dict[str, Any] = {}
            for attr_name, attr in attrs_only.items():
                attr.run_id = run_id
                queries.upsert_attribute(conn, track_id, attr)
                if attr_name == "cues" and isinstance(attr.value, list):
                    queries.replace_cues(conn, track_id, attr.value)
                track_attrs[attr_name] = _attr_to_dict(attr)
                upstream_vals[attr_name] = attr.value
            ctx.upstream[analyzer.name] = upstream_vals

            if raw_warnings:
                for w in raw_warnings:
                    warning_entry = {
                        "code": w.get("code"),
                        "message": w.get("message", ""),
                        "track_id": w.get("track_id", track_id),
                    }
                    track_warnings.append(warning_entry)
                    batch_warnings.append(warning_entry)

            analyzers_status[analyzer.name] = "ok"
            succeeded.add(analyzer.name)

        track_status = (
            "ok" if any(s == "ok" for s in analyzers_status.values()) else "error"
        )
        track_results.append(
            TrackResult(
                track_id=track_id,
                status=track_status,
                analyzers=analyzers_status,
                attrs=track_attrs,
                warnings=track_warnings,
            )
        )

    finalize_res = energy_mod.finalize(conn, cfg)
    energy_finalized = int(finalize_res.get("computed", 0))
    reason = finalize_res.get("reason")
    if reason:
        min_library = int(energy_mod.EnergyAnalyzer.params["min_library"])
        n_tracks = int(finalize_res.get("n", 0))
        batch_warnings.append(
            {
                "code": str(reason),
                "message": f"n={n_tracks} < {min_library}",
                "track_id": None,
            }
        )
    elif energy_finalized > 0:
        for tr in track_results:
            if tr.analyzers.get("energy") == "ok":
                stored = queries.get_attributes(conn, tr.track_id)
                if "energy" in stored:
                    tr.attrs["energy"] = _attr_to_dict(stored["energy"])
            # The per-track warning is provisional: it fires because library statistics do not
            # exist *yet*, and finalize has now computed them. Keeping it would report a
            # problem that no longer exists — 55 of them on a 55-track library.
            tr.warnings = [
                w for w in tr.warnings if w.get("code") != "energy-insufficient-library"
            ]
        batch_warnings = [
            w for w in batch_warnings if w.get("code") != "energy-insufficient-library"
        ]

    counts = {
        "ok": sum(1 for tr in track_results if tr.status == "ok"),
        "error": sum(1 for tr in track_results if tr.status == "error"),
        "skipped": sum(1 for tr in track_results if tr.status == "skipped"),
        "energy_finalized": energy_finalized,
    }
    conn.commit()
    return BatchResult(tracks=track_results, counts=counts, warnings=batch_warnings)
