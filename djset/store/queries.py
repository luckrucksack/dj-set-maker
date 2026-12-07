from __future__ import annotations

import json
from pathlib import Path
import sqlite3
import uuid

from djset.errors import InvalidProvenance, ProvenanceMismatch
from djset.store.db import check_schema, utcnow
from djset.types import Attribute, Provenance, Track

_MEASUREMENT_MODELS = ("skey", "beat_this", "chordia", "allin1")


def _row_to_track(row: sqlite3.Row) -> Track:
    return Track(
        track_id=row["track_id"],
        path=Path(row["path"]),
        content_hash=row["content_hash"],
        format=row["format"],
        duration_s=row["duration_s"],
        sample_rate=row["sample_rate"],
        channels=row["channels"],
        bitrate_kbps=row["bitrate_kbps"],
        size_bytes=row["size_bytes"],
        mtime_ns=row["mtime_ns"],
        added_at=row["added_at"],
        updated_at=row["updated_at"],
    )


def insert_track(conn: sqlite3.Connection, track: Track) -> None:
    """Insert or update a track row without cascading deletes on conflict."""
    now = utcnow()
    added_at = track.added_at or now
    updated_at = track.updated_at or now
    with conn:
        conn.execute(
            """
            INSERT INTO track (
                track_id, path, content_hash, format, duration_s,
                sample_rate, channels, bitrate_kbps, size_bytes, mtime_ns,
                added_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(track_id) DO UPDATE SET
                path = excluded.path,
                content_hash = excluded.content_hash,
                format = excluded.format,
                duration_s = excluded.duration_s,
                sample_rate = excluded.sample_rate,
                channels = excluded.channels,
                bitrate_kbps = excluded.bitrate_kbps,
                size_bytes = excluded.size_bytes,
                mtime_ns = excluded.mtime_ns,
                updated_at = excluded.updated_at
            """,
            (
                track.track_id,
                str(track.path),
                track.content_hash,
                track.format,
                track.duration_s,
                track.sample_rate,
                track.channels,
                track.bitrate_kbps,
                track.size_bytes,
                track.mtime_ns,
                added_at,
                updated_at,
            ),
        )


def update_track(conn: sqlite3.Connection, track: Track) -> None:
    """Update mutable track columns and updated_at while preserving added_at."""
    with conn:
        conn.execute(
            """
            UPDATE track
            SET path = ?,
                content_hash = ?,
                format = ?,
                duration_s = ?,
                sample_rate = ?,
                channels = ?,
                bitrate_kbps = ?,
                size_bytes = ?,
                mtime_ns = ?,
                updated_at = ?
            WHERE track_id = ?
            """,
            (
                str(track.path),
                track.content_hash,
                track.format,
                track.duration_s,
                track.sample_rate,
                track.channels,
                track.bitrate_kbps,
                track.size_bytes,
                track.mtime_ns,
                utcnow(),
                track.track_id,
            ),
        )


def get_track(conn: sqlite3.Connection, track_id: str) -> Track | None:
    """Fetch a track by track_id, or None if not found."""
    row = conn.execute(
        "SELECT * FROM track WHERE track_id = ?",
        (track_id,),
    ).fetchone()
    return _row_to_track(row) if row is not None else None


def find_by_path(conn: sqlite3.Connection, path: str) -> Track | None:
    """Fetch a track by filesystem path, or None if not found."""
    row = conn.execute(
        "SELECT * FROM track WHERE path = ?",
        (str(path),),
    ).fetchone()
    return _row_to_track(row) if row is not None else None


def find_by_hash(conn: sqlite3.Connection, content_hash: str) -> list[Track]:
    """Fetch all tracks matching content_hash."""
    rows = conn.execute(
        "SELECT * FROM track WHERE content_hash = ? ORDER BY added_at, track_id",
        (content_hash,),
    ).fetchall()
    return [_row_to_track(row) for row in rows]


def list_tracks(conn: sqlite3.Connection) -> list[Track]:
    """Return all tracks ordered by added_at and track_id."""
    rows = conn.execute(
        "SELECT * FROM track ORDER BY added_at, track_id"
    ).fetchall()
    return [_row_to_track(row) for row in rows]


def record_run(
    conn: sqlite3.Connection,
    track_id: str,
    analyzer: str,
    analyzer_version: str,
    params_hash: str,
    params_json: str,
    status: str,
    error_code: str | None,
    error_message: str | None,
    started_at: str,
    finished_at: str | None,
    duration_ms: int | None,
    output_json: str | None,
) -> str:
    """Upsert an analysis_run row and return its run_id."""
    run_id = uuid.uuid4().hex
    with conn:
        row = conn.execute(
            """
            INSERT INTO analysis_run (
                run_id, track_id, analyzer, analyzer_version, params_hash,
                params_json, status, error_code, error_message,
                started_at, finished_at, duration_ms, output_json
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(track_id, analyzer, analyzer_version, params_hash) DO UPDATE SET
                params_json = excluded.params_json,
                status = excluded.status,
                error_code = excluded.error_code,
                error_message = excluded.error_message,
                started_at = excluded.started_at,
                finished_at = excluded.finished_at,
                duration_ms = excluded.duration_ms,
                output_json = excluded.output_json
            RETURNING run_id
            """,
            (
                run_id,
                track_id,
                analyzer,
                analyzer_version,
                params_hash,
                params_json,
                status,
                error_code,
                error_message,
                started_at,
                finished_at,
                duration_ms,
                output_json,
            ),
        ).fetchone()
    return str(row["run_id"])


def find_cached_run(
    conn: sqlite3.Connection,
    track_id: str,
    analyzer: str,
    analyzer_version: str,
    params_hash: str,
) -> bool:
    """Return True if an analysis_run with status='ok' exists for the cache key."""
    row = conn.execute(
        """
        SELECT 1 FROM analysis_run
        WHERE track_id = ?
          AND analyzer = ?
          AND analyzer_version = ?
          AND params_hash = ?
          AND status = 'ok'
        LIMIT 1
        """,
        (track_id, analyzer, analyzer_version, params_hash),
    ).fetchone()
    return row is not None


def upsert_attribute(conn: sqlite3.Connection, track_id: str, attr: Attribute) -> None:
    """Validate provenance rules and upsert a track_attribute row."""
    if not isinstance(attr.provenance, Provenance):
        raise InvalidProvenance(
            f"Invalid provenance {attr.provenance!r} for attribute {attr.name!r}",
            track_id=track_id,
        )
    if attr.provenance is Provenance.INFERRED:
        for model_name in _MEASUREMENT_MODELS:
            if model_name in attr.source:
                raise ProvenanceMismatch(
                    f"Inferred attribute {attr.name!r} cannot cite measurement model "
                    f"{model_name!r} in source {attr.source!r}",
                    track_id=track_id,
                )

    value_json = json.dumps({"value": attr.value})
    with conn:
        conn.execute(
            """
            INSERT INTO track_attribute (
                track_id, name, value_json, provenance, source, confidence, run_id, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(track_id, name) DO UPDATE SET
                value_json = excluded.value_json,
                provenance = excluded.provenance,
                source = excluded.source,
                confidence = excluded.confidence,
                run_id = excluded.run_id,
                created_at = excluded.created_at
            """,
            (
                track_id,
                attr.name,
                value_json,
                attr.provenance.value,
                attr.source,
                attr.confidence,
                attr.run_id,
                utcnow(),
            ),
        )


def get_attributes(conn: sqlite3.Connection, track_id: str) -> dict[str, Attribute]:
    """Return all attributes for a track keyed by attribute name."""
    rows = conn.execute(
        """
        SELECT name, value_json, provenance, source, confidence, run_id
        FROM track_attribute
        WHERE track_id = ?
        ORDER BY name
        """,
        (track_id,),
    ).fetchall()
    return {
        row["name"]: Attribute(
            name=row["name"],
            value=json.loads(row["value_json"])["value"],
            provenance=Provenance(row["provenance"]),
            source=row["source"],
            confidence=row["confidence"],
            run_id=row["run_id"],
        )
        for row in rows
    }


def replace_cues(conn: sqlite3.Connection, track_id: str, cues: list[dict]) -> None:
    """Replace all cue rows for a track inside a single transaction."""
    with conn:
        conn.execute("DELETE FROM cue WHERE track_id = ?", (track_id,))
        conn.executemany(
            """
            INSERT INTO cue (track_id, idx, pos_s, bar, label, kind, confidence)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            [
                (
                    track_id,
                    idx,
                    cue["pos_s"],
                    cue.get("bar"),
                    cue["label"],
                    cue["kind"],
                    cue.get("confidence"),
                )
                for idx, cue in enumerate(cues)
            ],
        )


def get_cues(conn: sqlite3.Connection, track_id: str) -> list[dict]:
    """Return all cue rows for a track ordered by idx."""
    rows = conn.execute(
        """
        SELECT idx, pos_s, bar, label, kind, confidence
        FROM cue
        WHERE track_id = ?
        ORDER BY idx
        """,
        (track_id,),
    ).fetchall()
    return [
        {
            "idx": row["idx"],
            "pos_s": row["pos_s"],
            "bar": row["bar"],
            "label": row["label"],
            "kind": row["kind"],
            "confidence": row["confidence"],
        }
        for row in rows
    ]


def set_library_stats(
    conn: sqlite3.Connection,
    name: str,
    n: int,
    mean: float,
    stdev: float,
) -> None:
    """Upsert summary statistics for a library-wide feature."""
    with conn:
        conn.execute(
            """
            INSERT INTO library_stats (name, n, mean, stdev, computed_at)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(name) DO UPDATE SET
                n = excluded.n,
                mean = excluded.mean,
                stdev = excluded.stdev,
                computed_at = excluded.computed_at
            """,
            (name, n, mean, stdev, utcnow()),
        )


def get_library_stats(conn: sqlite3.Connection) -> dict[str, tuple[int, float, float]]:
    """Return stored library statistics keyed by feature name."""
    rows = conn.execute(
        "SELECT name, n, mean, stdev FROM library_stats ORDER BY name"
    ).fetchall()
    return {
        row["name"]: (row["n"], row["mean"], row["stdev"])
        for row in rows
    }


def record_model_licence(
    conn: sqlite3.Connection,
    model_id: str,
    clause: str,
    accepted_by: str,
) -> None:
    """Record or update acceptance of a model's licence clause."""
    with conn:
        conn.execute(
            """
            INSERT INTO model_licence (model_id, clause, accepted_at, accepted_by)
            VALUES (?, ?, ?, ?)
            ON CONFLICT(model_id) DO UPDATE SET
                clause = excluded.clause,
                accepted_at = excluded.accepted_at,
                accepted_by = excluded.accepted_by
            """,
            (model_id, clause, utcnow(), accepted_by),
        )


def get_model_licences(conn: sqlite3.Connection) -> dict[str, dict]:
    """Return recorded model licences keyed by model_id."""
    rows = conn.execute(
        "SELECT model_id, clause, accepted_at FROM model_licence ORDER BY model_id"
    ).fetchall()
    return {
        row["model_id"]: {
            "clause": row["clause"],
            "accepted_at": row["accepted_at"],
        }
        for row in rows
    }


def db_info(conn: sqlite3.Connection) -> dict:
    """Return summary counts, schema_version, and model licence status."""
    schema_version = check_schema(conn)
    tracks = conn.execute("SELECT COUNT(*) FROM track").fetchone()[0]
    runs = conn.execute("SELECT COUNT(*) FROM analysis_run").fetchone()[0]
    attrs = conn.execute("SELECT COUNT(*) FROM track_attribute").fetchone()[0]
    model_rows = conn.execute(
        "SELECT model_id FROM model_licence ORDER BY model_id"
    ).fetchall()
    return {
        "schema_version": schema_version,
        "tracks": tracks,
        "runs": runs,
        "attrs": attrs,
        "models": [
            {"model_id": row["model_id"], "accepted": True}
            for row in model_rows
        ],
    }
