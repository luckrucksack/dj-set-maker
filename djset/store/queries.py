from __future__ import annotations

import json
from pathlib import Path
import re
import sqlite3
import uuid

from djset.errors import InvalidProvenance, ProvenanceMismatch
from djset.store.db import check_schema, utcnow
from djset.types import Attribute, Provenance, Track

_MEASUREMENT_MODELS = ("skey", "beat_this", "chordia", "allin1")
_SOURCE_RE = re.compile(r"^(?P<analyzer>[a-z0-9_]+):(?P<version>[^:]+)(?::(?P<strategy>.+))?$")


def _split_source(source: str) -> tuple[str | None, str | None]:
    match = _SOURCE_RE.match(source or "")
    if match is None:
        return None, None
    return match.group("analyzer"), match.group("version")


# ---------------------------------------------------------------------------
# Reading: a Track is a Recording joined to one live Asset
# ---------------------------------------------------------------------------

_TRACK_SELECT = """
    SELECT r.recording_id           AS track_id,
           a.asset_id               AS asset_id,
           COALESCE(a.path, '')     AS path,
           a.content_hash           AS content_hash,
           a.format                 AS format,
           a.duration_ms            AS duration_ms,
           a.sample_rate            AS sample_rate,
           a.channels               AS channels,
           a.bitrate_kbps           AS bitrate_kbps,
           a.size_bytes             AS size_bytes,
           a.mtime_ns               AS mtime_ns,
           r.created_at             AS added_at,
           r.updated_at             AS updated_at
      FROM recording r
      LEFT JOIN asset a
             ON a.asset_id = (
                  SELECT asset_id FROM asset
                   WHERE recording_id = r.recording_id AND missing_since IS NULL
                   ORDER BY added_at, asset_id LIMIT 1)
"""


def _row_to_track(row: sqlite3.Row) -> Track:
    duration_ms = row["duration_ms"]
    return Track(
        track_id=row["track_id"],
        asset_id=row["asset_id"],
        path=Path(row["path"]) if row["path"] else Path(""),
        content_hash=row["content_hash"],
        format=row["format"],
        duration_s=None if duration_ms is None else duration_ms / 1000.0,
        sample_rate=row["sample_rate"],
        channels=row["channels"],
        bitrate_kbps=row["bitrate_kbps"],
        size_bytes=row["size_bytes"],
        mtime_ns=row["mtime_ns"],
        added_at=row["added_at"],
        updated_at=row["updated_at"],
    )


def get_track(conn: sqlite3.Connection, track_id: str) -> Track | None:
    """Fetch a recording (with its live asset) by id, or None."""
    row = conn.execute(f"{_TRACK_SELECT} WHERE r.recording_id = ?", (track_id,)).fetchone()
    return _row_to_track(row) if row is not None else None


def find_by_path(conn: sqlite3.Connection, path: str) -> Track | None:
    """Fetch the recording whose *live* asset sits at this path, or None.

    A missing (historical) asset at the same path does not match: the file that was there
    is gone, and answering with its recording would silently resurrect a dead file.
    """
    row = conn.execute(
        f"{_TRACK_SELECT} WHERE a.path_key = ? AND a.missing_since IS NULL",
        (str(path),),
    ).fetchone()
    return _row_to_track(row) if row is not None else None


def find_by_hash(conn: sqlite3.Connection, content_hash: str) -> list[Track]:
    """Fetch every recording carried by an asset with this byte hash."""
    rows = conn.execute(
        f"{_TRACK_SELECT} WHERE r.recording_id IN "
        "(SELECT recording_id FROM asset WHERE content_hash = ? AND recording_id IS NOT NULL) "
        "ORDER BY r.created_at, r.recording_id",
        (content_hash,),
    ).fetchall()
    return [_row_to_track(row) for row in rows]


def list_tracks(conn: sqlite3.Connection) -> list[Track]:
    """Return every recording, ordered by when it entered the library."""
    rows = conn.execute(f"{_TRACK_SELECT} ORDER BY r.created_at, r.recording_id").fetchall()
    return [_row_to_track(row) for row in rows]


def list_assets(conn: sqlite3.Connection, recording_id: str) -> list[dict]:
    """Every file that carries this recording, live or missing."""
    rows = conn.execute(
        """SELECT asset_id, path, content_hash, format, sample_rate, channels, bit_depth,
                  bitrate_kbps, size_bytes, duration_ms, added_at, last_seen_at, missing_since
             FROM asset WHERE recording_id = ? ORDER BY added_at, asset_id""",
        (recording_id,),
    ).fetchall()
    return [dict(row) for row in rows]


# ---------------------------------------------------------------------------
# Writing: ingest creates Recording + Asset + evidence
# ---------------------------------------------------------------------------


def insert_track(conn: sqlite3.Connection, track: Track) -> None:
    """Insert or update the asset at this path, and the recording it carries.

    Idempotent by path: re-scanning the same file updates its asset row rather than
    creating a second one, and never touches analysis.
    """
    now = utcnow()
    added_at = track.added_at or now
    updated_at = track.updated_at or now
    path_key = str(track.path)
    duration_ms = None if track.duration_s is None else round(track.duration_s * 1000)

    with conn:
        existing = conn.execute(
            "SELECT asset_id, recording_id FROM asset WHERE path_key = ? AND missing_since IS NULL",
            (path_key,),
        ).fetchone()
        recording_id = (existing["recording_id"] if existing is not None else None) or track.track_id

        # The recording must exist before any asset can point at it.
        known = conn.execute(
            "SELECT 1 FROM recording WHERE recording_id = ?", (recording_id,)
        ).fetchone()
        if known is None:
            conn.execute(
                """INSERT INTO recording(recording_id, title, duration_ms, identity_state,
                        created_at, updated_at)
                   VALUES (?,?,?,'provisional',?,?)""",
                (recording_id, Path(str(track.path)).stem, duration_ms, added_at, updated_at),
            )
        else:
            conn.execute(
                "UPDATE recording SET duration_ms = COALESCE(?, duration_ms), updated_at = ? "
                "WHERE recording_id = ?",
                (duration_ms, updated_at, recording_id),
            )

        if existing is not None:
            recording_id = existing["recording_id"] or track.track_id
            conn.execute(
                """UPDATE asset SET recording_id = ?, content_hash = ?, format = ?,
                          duration_ms = ?, sample_rate = ?, channels = ?, bitrate_kbps = ?,
                          size_bytes = ?, mtime_ns = ?, last_seen_at = ?
                    WHERE asset_id = ?""",
                (
                    recording_id,
                    track.content_hash,
                    track.format,
                    duration_ms,
                    track.sample_rate,
                    track.channels,
                    track.bitrate_kbps,
                    track.size_bytes,
                    track.mtime_ns,
                    now,
                    existing["asset_id"],
                ),
            )
            asset_id = existing["asset_id"]
        else:
            recording_id = track.track_id
            asset_id = uuid.uuid4().hex
            conn.execute(
                """INSERT INTO asset(asset_id, recording_id, path, path_key, content_hash,
                        size_bytes, mtime_ns, format, sample_rate, channels, bitrate_kbps,
                        duration_ms, added_at, last_seen_at)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (
                    asset_id,
                    recording_id,
                    str(track.path),
                    path_key,
                    track.content_hash,
                    track.size_bytes or 0,
                    track.mtime_ns or 0,
                    track.format,
                    track.sample_rate,
                    track.channels,
                    track.bitrate_kbps,
                    duration_ms,
                    added_at,
                    now,
                ),
            )

        # The link between file and recording is a claim with a source, not an assignment.
        already = conn.execute(
            "SELECT 1 FROM identity_evidence WHERE asset_id = ? AND recording_id = ? "
            "AND kind = 'text_match'",
            (asset_id, recording_id),
        ).fetchone()
        if already is None:
            conn.execute(
                """INSERT INTO identity_evidence(evidence_id, asset_id, recording_id, kind,
                        value, score, source, agrees, created_at)
                   VALUES (?,?,?,'text_match',?,NULL,'ingest:path',1,?)""",
                (uuid.uuid4().hex, asset_id, recording_id, Path(str(track.path)).stem, now),
            )


def update_track(conn: sqlite3.Connection, track: Track) -> None:
    """Update the live asset's mutable columns. Recording identity is left alone."""
    with conn:
        conn.execute(
            """UPDATE asset SET content_hash = ?, format = ?, duration_ms = ?, sample_rate = ?,
                      channels = ?, bitrate_kbps = ?, size_bytes = ?, mtime_ns = ?,
                      last_seen_at = ?
                WHERE path_key = ? AND missing_since IS NULL""",
            (
                track.content_hash,
                track.format,
                None if track.duration_s is None else round(track.duration_s * 1000),
                track.sample_rate,
                track.channels,
                track.bitrate_kbps,
                track.size_bytes,
                track.mtime_ns,
                utcnow(),
                str(track.path),
            ),
        )
        conn.execute(
            "UPDATE recording SET updated_at = ? WHERE recording_id = ?",
            (utcnow(), track.track_id),
        )


def mark_missing(conn: sqlite3.Connection, path: str) -> None:
    """Flag the live asset at this path as gone, keeping its history."""
    with conn:
        conn.execute(
            "UPDATE asset SET missing_since = ? WHERE path_key = ? AND missing_since IS NULL",
            (utcnow(), str(path)),
        )


# ---------------------------------------------------------------------------
# Analysis runs
# ---------------------------------------------------------------------------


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
    """Upsert an analysis_run row keyed by (recording, analyzer, version, params)."""
    run_id = uuid.uuid4().hex
    with conn:
        row = conn.execute(
            """
            INSERT INTO analysis_run (
                run_id, recording_id, analyzer, analyzer_version, params_hash,
                params_json, status, error_code, error_message,
                started_at, finished_at, duration_ms, output_json
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(recording_id, analyzer, analyzer_version, params_hash) DO UPDATE SET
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
    """True if an ok run exists for this cache key."""
    row = conn.execute(
        """
        SELECT 1 FROM analysis_run
        WHERE recording_id = ? AND analyzer = ? AND analyzer_version = ?
          AND params_hash = ? AND status = 'ok'
        LIMIT 1
        """,
        (track_id, analyzer, analyzer_version, params_hash),
    ).fetchone()
    return row is not None


# ---------------------------------------------------------------------------
# Attributes: one row per observation, resolution by query
# ---------------------------------------------------------------------------


def _live_fingerprint(conn: sqlite3.Connection, recording_id: str) -> str | None:
    row = conn.execute(
        """SELECT content_hash FROM asset
            WHERE recording_id = ? AND missing_since IS NULL AND content_hash IS NOT NULL
            ORDER BY added_at, asset_id LIMIT 1""",
        (recording_id,),
    ).fetchone()
    return row["content_hash"] if row is not None else None


def upsert_attribute(conn: sqlite3.Connection, track_id: str, attr: Attribute) -> None:
    """Record one observation of an attribute.

    This never overwrites. If the *same* source at the *same* version re-measures, the older
    row is superseded (and kept). If a *different* source disagrees, both rows stay live and
    `v_attribute_resolved` ranks them.
    """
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

    analyzer, analyzer_version = _split_source(attr.source)
    analyzer = attr.analyzer or analyzer
    analyzer_version = attr.analyzer_version or analyzer_version

    fingerprint = attr.input_fingerprint
    if attr.provenance is Provenance.MEASURED:
        fingerprint = fingerprint or _live_fingerprint(conn, track_id)
        if fingerprint is None:
            raise ProvenanceMismatch(
                f"Measured attribute {attr.name!r} cannot be recorded without an input "
                f"fingerprint: no hashed asset exists for recording {track_id!r}",
                track_id=track_id,
            )
        if analyzer is None:
            raise ProvenanceMismatch(
                f"Measured attribute {attr.name!r} must name its analyzer "
                f"(source {attr.source!r} is not '<analyzer>:<version>')",
                track_id=track_id,
            )

    value_json = json.dumps({"value": attr.value})
    attr_id = uuid.uuid4().hex
    now = utcnow()

    with conn:
        conn.execute(
            """INSERT INTO attribute(attr_id, recording_id, asset_id, name, scope,
                    scope_start_ms, scope_end_ms, value_json, provenance, source_immediate,
                    analyzer, analyzer_version, confidence, measured_at, input_fingerprint,
                    verification_status, run_id)
               VALUES (?,?,NULL,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (
                attr_id,
                track_id,
                attr.name,
                attr.scope,
                attr.scope_start_ms,
                attr.scope_end_ms,
                value_json,
                attr.provenance.value,
                attr.source,
                analyzer,
                analyzer_version,
                attr.confidence,
                now,
                fingerprint,
                attr.verification_status,
                attr.run_id,
            ),
        )
        # Only now can the older rows point at the new one: superseded_by is a FK to a row
        # that has to exist first.
        #
        # Scope of the supersede is the *analyzer*, not the exact source string. One analyzer
        # can reach its answer by more than one route (the key analyzer runs a chord-profile
        # tier and a chroma tier), and when a re-run takes a different route the old row must
        # not stay live: the ranking is by confidence, so a stale chroma answer at 0.5 beat a
        # fresh chord answer at 0.45 and the library kept serving the wrong key. Cross-analyzer
        # disagreement is still kept — that is the whole point of the evidence model.
        if analyzer is not None:
            conn.execute(
                """UPDATE attribute SET superseded_by = ?
                    WHERE recording_id = ? AND name = ? AND scope = ?
                      AND analyzer = ?
                      AND superseded_by IS NULL AND attr_id <> ?""",
                (
                    attr_id,
                    track_id,
                    attr.name,
                    attr.scope,
                    analyzer,
                    attr_id,
                ),
            )


def get_attributes(conn: sqlite3.Connection, track_id: str) -> dict[str, Attribute]:
    """The resolved view: one winner per (name, scope), chosen by verification then provenance."""
    rows = conn.execute(
        """SELECT name, value_json, provenance, source_immediate, confidence, run_id,
                  analyzer, analyzer_version, input_fingerprint, verification_status,
                  scope, scope_start_ms, scope_end_ms
             FROM v_attribute_resolved
            WHERE recording_id = ?
            ORDER BY name, scope""",
        (track_id,),
    ).fetchall()
    return {
        row["name"]: Attribute(
            name=row["name"],
            value=json.loads(row["value_json"])["value"],
            provenance=Provenance(row["provenance"]),
            source=row["source_immediate"],
            confidence=row["confidence"],
            run_id=row["run_id"],
            analyzer=row["analyzer"],
            analyzer_version=row["analyzer_version"],
            input_fingerprint=row["input_fingerprint"],
            verification_status=row["verification_status"],
            scope=row["scope"],
            scope_start_ms=row["scope_start_ms"],
            scope_end_ms=row["scope_end_ms"],
        )
        for row in rows
    }


def get_all_observations(conn: sqlite3.Connection, track_id: str, name: str) -> list[dict]:
    """Every live observation of one attribute — the disagreement, not just the winner."""
    rows = conn.execute(
        """SELECT attr_id, value_json, provenance, source_immediate, analyzer,
                  analyzer_version, confidence, verification_status, scope
             FROM attribute
            WHERE recording_id = ? AND name = ? AND superseded_by IS NULL
            ORDER BY attr_id""",
        (track_id, name),
    ).fetchall()
    return [
        {
            "attr_id": r["attr_id"],
            "value": json.loads(r["value_json"])["value"],
            "provenance": r["provenance"],
            "source": r["source_immediate"],
            "analyzer": r["analyzer"],
            "analyzer_version": r["analyzer_version"],
            "confidence": r["confidence"],
            "verification_status": r["verification_status"],
            "scope": r["scope"],
        }
        for r in rows
    ]


def verify_attribute(
    conn: sqlite3.Connection, attr_id: str, verified_by: str, status: str = "human_verified"
) -> None:
    """Record that a human (or an independent process) confirmed this observation."""
    with conn:
        conn.execute(
            "UPDATE attribute SET verification_status = ?, verified_by = ?, verified_at = ? "
            "WHERE attr_id = ?",
            (status, verified_by, utcnow(), attr_id),
        )


# ---------------------------------------------------------------------------
# Cues: anchored to the Recording, so a file swap cannot orphan them
# ---------------------------------------------------------------------------


def replace_cues(conn: sqlite3.Connection, track_id: str, cues: list[dict]) -> None:
    """Replace all cues for a recording inside one transaction."""
    now = utcnow()
    with conn:
        conn.execute("DELETE FROM cue WHERE recording_id = ?", (track_id,))
        conn.executemany(
            """INSERT INTO cue(cue_id, recording_id, asset_id, kind, position_ms, bar,
                    label, confidence, source, created_at)
               VALUES (?,?,NULL,?,?,?,?,?,'cues:1.0.0',?)""",
            [
                (
                    uuid.uuid4().hex,
                    track_id,
                    cue["kind"],
                    round(float(cue["pos_s"]) * 1000),
                    cue.get("bar"),
                    cue["label"],
                    cue.get("confidence"),
                    now,
                )
                for cue in cues
            ],
        )


def get_cues(conn: sqlite3.Connection, track_id: str) -> list[dict]:
    """Return cues in timeline order, in seconds (the unit callers already speak)."""
    rows = conn.execute(
        """SELECT position_ms, bar, label, kind, confidence
             FROM cue WHERE recording_id = ? ORDER BY position_ms""",
        (track_id,),
    ).fetchall()
    return [
        {
            "idx": idx,
            "pos_s": row["position_ms"] / 1000.0,
            "bar": row["bar"],
            "label": row["label"],
            "kind": row["kind"],
            "confidence": row["confidence"],
        }
        for idx, row in enumerate(rows)
    ]


# ---------------------------------------------------------------------------
# Library statistics and model licences (unchanged in meaning)
# ---------------------------------------------------------------------------


def set_library_stats(
    conn: sqlite3.Connection,
    name: str,
    n: int,
    mean: float,
    stdev: float,
) -> None:
    with conn:
        conn.execute(
            """INSERT INTO library_stats (name, n, mean, stdev, computed_at)
               VALUES (?, ?, ?, ?, ?)
               ON CONFLICT(name) DO UPDATE SET
                   n = excluded.n, mean = excluded.mean,
                   stdev = excluded.stdev, computed_at = excluded.computed_at""",
            (name, n, mean, stdev, utcnow()),
        )


def get_library_stats(conn: sqlite3.Connection) -> dict[str, tuple[int, float, float]]:
    rows = conn.execute("SELECT name, n, mean, stdev FROM library_stats ORDER BY name").fetchall()
    return {row["name"]: (row["n"], row["mean"], row["stdev"]) for row in rows}


def record_model_licence(
    conn: sqlite3.Connection,
    model_id: str,
    clause: str,
    accepted_by: str,
) -> None:
    with conn:
        conn.execute(
            """INSERT INTO model_licence (model_id, clause, accepted_at, accepted_by)
               VALUES (?, ?, ?, ?)
               ON CONFLICT(model_id) DO UPDATE SET
                   clause = excluded.clause, accepted_at = excluded.accepted_at,
                   accepted_by = excluded.accepted_by""",
            (model_id, clause, utcnow(), accepted_by),
        )


def get_model_licences(conn: sqlite3.Connection) -> dict[str, dict]:
    rows = conn.execute(
        "SELECT model_id, clause, accepted_at FROM model_licence ORDER BY model_id"
    ).fetchall()
    return {
        row["model_id"]: {"clause": row["clause"], "accepted_at": row["accepted_at"]}
        for row in rows
    }


def db_info(conn: sqlite3.Connection) -> dict:
    """Summary counts. `tracks` is kept as the key name; it counts recordings."""
    schema_version = check_schema(conn)
    if schema_version == 1:
        # Still on the old model. Report what is actually there, and say what to do.
        return {
            "schema_version": 1,
            "tracks": conn.execute("SELECT COUNT(*) FROM track").fetchone()[0],
            "recordings": 0,
            "assets": 0,
            "runs": conn.execute("SELECT COUNT(*) FROM analysis_run").fetchone()[0],
            "attrs": conn.execute("SELECT COUNT(*) FROM track_attribute").fetchone()[0],
            "models": [
                {"model_id": row["model_id"], "accepted": True}
                for row in conn.execute("SELECT model_id FROM model_licence ORDER BY model_id")
            ],
            "migration_required": True,
        }
    recordings = conn.execute("SELECT COUNT(*) FROM recording").fetchone()[0]
    assets = conn.execute("SELECT COUNT(*) FROM asset").fetchone()[0]
    runs = conn.execute("SELECT COUNT(*) FROM analysis_run").fetchone()[0]
    attrs = conn.execute("SELECT COUNT(*) FROM attribute").fetchone()[0]
    model_rows = conn.execute("SELECT model_id FROM model_licence ORDER BY model_id").fetchall()
    return {
        "schema_version": schema_version,
        "tracks": recordings,
        "recordings": recordings,
        "assets": assets,
        "runs": runs,
        "attrs": attrs,
        "models": [{"model_id": row["model_id"], "accepted": True} for row in model_rows],
    }
