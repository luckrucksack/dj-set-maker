"""The catalog: one SQLite file, one row per file, one row per observation.

Why a second database and not the djset store
---------------------------------------------
``djset/store`` is a production database: ``recording`` / ``asset`` / ``release``, evidence in
``attribute``, and a schema version that commands check before they will run. It answers "what
can I mix". This catalog answers a different question — "what do I own, and what do I know
about it" — for a collection that is indexed in place, may be bigger than the disk, and whose
metadata arrives from five networks with five kinds of confidence. Folding that into the
production schema would mean migrating a versioned database every time a metadata source gains
a field. It stays separate; ``djset scan`` on the placed tree is the bridge into production.

The evidence rule is the repo's own (AGENTS.md, "Data model"): one row per *observation*, never
one column overwritten by whoever ran last. A ``claim`` says "source X said field F is V with
confidence C". :data:`SOURCE_RANK` decides what a reader should believe when two sources
disagree, and ``v_best_claim`` is the only place that decision is made. Nothing reads raw claims
for a value without going through it.

Claim values are stored as TEXT and typed on read (:func:`claim_value`), because a catalog row
written by one version of a source adapter must still be readable by the next one.
"""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any, Iterable, Sequence

from .paths import LibraryPaths

__all__ = [
    "SCHEMA_VERSION",
    "SOURCE_RANK",
    "connect",
    "init",
    "open_catalog",
    "ensure_fetch_table",
    "fetch_outcomes",
    "path_key",
    "record_fetch",
    "claim_value",
    "add_claim",
    "best_claims",
    "upsert_file",
    "file_by_hash",
    "file_by_path",
    "iter_files",
    "set_identity",
    "set_analysis",
    "counts",
    "job_get",
    "job_set",
    "mark_source_run",
    "source_ran",
]

SCHEMA_VERSION = 1

#: Lower is more trusted. ``manual`` is the only source that outranks a fingerprint match,
#: and it exists so a correction a person makes is never overwritten by a later network run.
SOURCE_RANK: dict[str, int] = {
    "manual": 0,
    "acoustid": 1,
    "musicbrainz": 2,
    "discogs": 3,
    "deezer": 4,
    "lastfm": 5,
    "tag": 6,
    "filename": 7,
    "analysis": 8,
}

SCHEMA = """
PRAGMA journal_mode = WAL;
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS meta (
  key   TEXT PRIMARY KEY,
  value TEXT NOT NULL
);

-- ---------------------------------------------------------------------------
-- The files themselves. One row per path; identical bytes are two rows.
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS file (
  file_id        TEXT PRIMARY KEY,            -- uuid4 hex, stable for this path
  path           TEXT NOT NULL,               -- absolute, as found (never resolved away from
                                              -- a symlink root: the drive may be read-only)
  path_key       TEXT NOT NULL UNIQUE,        -- normalised for lookups, not for display
  root           TEXT NOT NULL,               -- the scan root that found it
  volume         TEXT,                        -- st_dev at scan time: hardlink eligibility
  size_bytes     INTEGER NOT NULL,
  mtime_ns       INTEGER NOT NULL,
  content_hash   TEXT,                        -- sha256 of the bytes; NULL until hashed
  ext            TEXT,
  container      TEXT,                        -- ffprobe format_name
  codec          TEXT,                        -- ffprobe codec_name
  bitrate_kbps   INTEGER,
  sample_rate    INTEGER,
  channels       INTEGER,
  duration_s     REAL,
  tag_title      TEXT,
  tag_artist     TEXT,
  tag_album      TEXT,
  tag_albumartist TEXT,
  tag_year       TEXT,
  tag_date       TEXT,
  tag_track      TEXT,
  tag_disc       TEXT,
  tag_genre      TEXT,
  tag_comment    TEXT,
  tag_isrc       TEXT,
  tag_compilation TEXT,
  raw_tags       TEXT,                        -- JSON: every tag the file carries, unfiltered
  probe_ok       INTEGER NOT NULL DEFAULT 1,
  probe_error    TEXT,
  decode_ok      INTEGER,                     -- NULL = not checked; 0 = truncated/corrupt
  decode_error   TEXT,
  fp_duration_s  REAL,                        -- Chromaprint's own duration, seconds
  fp_value       TEXT,                        -- Chromaprint fingerprint (base64-ish, fpcalc)
  fp_at          TEXT,                        -- when it was computed
  first_seen_at  TEXT NOT NULL,
  last_seen_at   TEXT NOT NULL,
  missing_at     TEXT                         -- set by a rescan that did not find it
);
CREATE INDEX IF NOT EXISTS idx_file_hash   ON file(content_hash);
CREATE INDEX IF NOT EXISTS idx_file_artist ON file(tag_artist, tag_title);
CREATE INDEX IF NOT EXISTS idx_file_root   ON file(root);

-- ---------------------------------------------------------------------------
-- Evidence. Many rows per (file, field); readers use v_best_claim.
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS claim (
  claim_id    INTEGER PRIMARY KEY AUTOINCREMENT,
  file_id     TEXT NOT NULL REFERENCES file(file_id) ON DELETE CASCADE,
  field       TEXT NOT NULL,                  -- recording_mbid, year, label, bpm, genre, …
  value       TEXT NOT NULL,
  source      TEXT NOT NULL,                  -- a key of SOURCE_RANK
  confidence  REAL,                           -- source's own score, normalised 0..1
  detail      TEXT,                           -- JSON: what the source actually said
  fetched_at  TEXT NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS uq_claim
  ON claim(file_id, field, value, source);
CREATE INDEX IF NOT EXISTS idx_claim_field ON claim(field, value);

-- One row per (file, field): the claim a reader should believe. Ranked by SOURCE_RANK first —
-- a human edit beats a fingerprint match even when it carries no confidence score — then by the
-- source's own confidence and freshness. Joining back on ``value`` would return one row per
-- source that happens to agree, so the winner is picked by rowid instead. Dropped first because
-- a view is derived: re-running init must install the current definition, not keep a stale one.
DROP VIEW IF EXISTS v_best_claim;
CREATE VIEW v_best_claim AS
SELECT c.* FROM claim c
WHERE c.rowid IN (
  SELECT rowid FROM (
    SELECT rowid,
           ROW_NUMBER() OVER (
             PARTITION BY file_id, field
             ORDER BY CASE source
                        WHEN 'manual'      THEN 0
                        WHEN 'acoustid'    THEN 1
                        WHEN 'musicbrainz' THEN 2
                        WHEN 'discogs'     THEN 3
                        WHEN 'deezer'      THEN 4
                        WHEN 'lastfm'      THEN 5
                        WHEN 'tag'         THEN 6
                        WHEN 'filename'    THEN 7
                        WHEN 'analysis'    THEN 8
                        ELSE 9
                      END,
                      confidence DESC,
                      fetched_at DESC,
                      rowid DESC
           ) AS rn
    FROM claim
  ) WHERE rn = 1
);

-- ---------------------------------------------------------------------------
-- Identity: which recording this file is, and how sure we are.
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS identity (
  file_id        TEXT PRIMARY KEY REFERENCES file(file_id) ON DELETE CASCADE,
  state          TEXT NOT NULL CHECK (state IN
                   ('resolved','ambiguous','quarantined','unidentified')),
  method         TEXT,                        -- acoustid | musicbrainz-text | manual | none
  recording_mbid TEXT,
  release_mbid   TEXT,
  artist_mbid    TEXT,
  acoustid_id    TEXT,
  confidence     REAL,
  reason         TEXT,                        -- why not resolved; the quarantine list reads this
  detail         TEXT,                        -- JSON: candidates and their scores
  resolved_at    TEXT NOT NULL
);

-- ---------------------------------------------------------------------------
-- Local audio analysis. One row per file; re-running an analyzer replaces it.
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS analysis (
  file_id        TEXT PRIMARY KEY REFERENCES file(file_id) ON DELETE CASCADE,
  bpm            REAL,
  bpm_confidence REAL,
  key_tonic_pc   INTEGER,
  key_mode       TEXT,
  key_name       TEXT,
  camelot        TEXT,
  key_confidence REAL,
  lufs           REAL,
  true_peak_dbtp REAL,
  lra            REAL,                        -- EBU R128 loudness range
  dr             REAL,                        -- peak-to-loudness, the DR-mastering number
  replaygain_db  REAL,                        -- -18 LUFS reference (ReplayGain 2.0)
  onset_energy   REAL,                        -- beat-synced onset strength, mean
  onset_profile  TEXT,                        -- JSON: per-bar onset energy
  danceability   REAL,
  voice          TEXT,                        -- 'vocal' | 'instrumental' | NULL unmeasured
  voice_confidence REAL,
  genre_top      TEXT,                        -- e.g. Discogs-EffNet style head
  genre_detail   TEXT,                        -- JSON: top-k styles
  mood           TEXT,                        -- JSON: MTG-Jamendo mood/theme heads
  analyzer       TEXT,                        -- which code produced this row
  error          TEXT,                        -- why a field is NULL, when it is
  analyzed_at    TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS embedding (
  file_id    TEXT NOT NULL REFERENCES file(file_id) ON DELETE CASCADE,
  model      TEXT NOT NULL,                   -- clap-htsat-unfused, mert-v1-95m, …
  dim        INTEGER NOT NULL,
  dtype      TEXT NOT NULL DEFAULT 'float32',
  vector     BLOB NOT NULL,
  created_at TEXT NOT NULL,
  PRIMARY KEY (file_id, model)
);

-- ---------------------------------------------------------------------------
-- Duplicates: a group is a decision, members are the evidence.
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS dup_group (
  group_id     TEXT PRIMARY KEY,
  kind         TEXT NOT NULL CHECK (kind IN ('exact','same_recording','near')),
  keep_file_id TEXT REFERENCES file(file_id) ON DELETE SET NULL,
  reason       TEXT,
  decided_at   TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS dup_member (
  group_id TEXT NOT NULL REFERENCES dup_group(group_id) ON DELETE CASCADE,
  file_id  TEXT NOT NULL REFERENCES file(file_id) ON DELETE CASCADE,
  role     TEXT NOT NULL CHECK (role IN ('keep','drop')),
  PRIMARY KEY (group_id, file_id)
);

-- ---------------------------------------------------------------------------
-- Plans: what `place` will do, written before it does it.
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS plan (
  plan_id     TEXT PRIMARY KEY,
  kind        TEXT NOT NULL,                  -- place | dedupe
  created_at  TEXT NOT NULL,
  target      TEXT NOT NULL,
  body        TEXT NOT NULL,                  -- JSON: every operation, in order
  digest      TEXT NOT NULL,                  -- sha256 of body: --apply checks it
  applied_at  TEXT
);

-- ---------------------------------------------------------------------------
-- Network cache and job cursors: politeness and resumability, not features.
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS net_cache (
  url        TEXT PRIMARY KEY,
  status     INTEGER,
  body       TEXT,
  fetched_at TEXT NOT NULL,
  etag       TEXT
);

-- Which sources have already been asked about which file. The resume record: a run that dies
-- at file 4,100 re-asks nobody about the first 4,099, and a source that answered "not found"
-- is not asked again on every subsequent run.
CREATE TABLE IF NOT EXISTS source_run (
  file_id TEXT NOT NULL REFERENCES file(file_id) ON DELETE CASCADE,
  source  TEXT NOT NULL,
  ran_at  TEXT NOT NULL,
  ok      INTEGER NOT NULL,
  note    TEXT,
  PRIMARY KEY (file_id, source)
);

CREATE TABLE IF NOT EXISTS job (
  name       TEXT PRIMARY KEY,
  cursor     TEXT,
  state      TEXT,
  updated_at TEXT NOT NULL
);
"""


def path_key(path: Path | str) -> str:
    """Normalise a path for equality, not for display.

    macOS volumes are case-insensitive by default and HFS+ stores NFD, so the same file can
    present two different strings. Folding case and normalising to NFC keeps one row per file
    on those volumes; on a case-sensitive volume the fold can only merge two paths that were
    already identical to the filesystem's eye.
    """
    import unicodedata

    return unicodedata.normalize("NFC", str(path)).casefold()


def connect(db_path: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def init(conn: sqlite3.Connection) -> None:
    conn.executescript(SCHEMA)
    conn.execute(
        "INSERT OR REPLACE INTO meta(key, value) VALUES ('schema_version', ?)",
        (str(SCHEMA_VERSION),),
    )
    conn.commit()


def open_catalog(paths: LibraryPaths) -> sqlite3.Connection:
    """Open (creating if needed) the catalog for these paths."""
    paths.ensure()
    conn = connect(paths.catalog)
    version = conn.execute(
        "SELECT value FROM meta WHERE key = 'schema_version'"
    ).fetchone() if _has_table(conn, "meta") else None
    if version is None:
        init(conn)
    elif int(version[0]) != SCHEMA_VERSION:
        conn.close()
        raise ValueError(
            f"catalog at {paths.catalog} is schema {version[0]}, this code writes "
            f"{SCHEMA_VERSION}. Move it aside (it is a cache of network answers and "
            f"measurements, not of your files) and re-run scan."
        )
    return conn


def _has_table(conn: sqlite3.Connection, name: str) -> bool:
    row = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)
    ).fetchone()
    return row is not None


def claim_value(raw: str) -> Any:
    """Claim values are TEXT; JSON-looking ones come back as their JSON value."""
    if raw[:1] in ("[", "{") or raw in ("true", "false", "null"):
        try:
            return json.loads(raw)
        except json.JSONDecodeError:
            return raw
    return raw


def add_claim(
    conn: sqlite3.Connection,
    *,
    file_id: str,
    field: str,
    value: Any,
    source: str,
    confidence: float | None = None,
    detail: Any = None,
    fetched_at: str,
) -> None:
    """Record one observation. Idempotent: the same (file, field, value, source) is one row."""
    if source not in SOURCE_RANK:
        raise ValueError(f"unknown claim source {source!r}")
    stored = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)
    conn.execute(
        "INSERT INTO claim(file_id, field, value, source, confidence, detail, fetched_at) "
        "VALUES (?, ?, ?, ?, ?, ?, ?) "
        "ON CONFLICT(file_id, field, value, source) DO UPDATE SET "
        "confidence = excluded.confidence, detail = excluded.detail, "
        "fetched_at = excluded.fetched_at",
        (
            file_id,
            field,
            stored,
            source,
            confidence,
            json.dumps(detail, ensure_ascii=False) if detail is not None else None,
            fetched_at,
        ),
    )


def best_claims(conn: sqlite3.Connection, file_id: str) -> dict[str, Any]:
    """Resolved view of one file: field -> value, by confidence then source rank."""
    rows = conn.execute(
        "SELECT * FROM v_best_claim WHERE file_id = ?", (file_id,)
    ).fetchall()
    return {row["field"]: claim_value(row["value"]) for row in rows}


def upsert_file(conn: sqlite3.Connection, row: dict[str, Any]) -> str:
    """Insert or refresh one file row, keyed by normalised path. Returns file_id."""
    key = row["path_key"]
    existing = conn.execute(
        "SELECT file_id FROM file WHERE path_key = ?", (key,)
    ).fetchone()
    if existing is None:
        conn.execute(
            f"INSERT INTO file ({', '.join(row)}) VALUES ({', '.join('?' * len(row))})",
            list(row.values()),
        )
        return str(row["file_id"])
    updates = {k: v for k, v in row.items() if k not in ("file_id", "first_seen_at")}
    assignments = ", ".join(f"{k} = ?" for k in updates)
    conn.execute(
        f"UPDATE file SET {assignments} WHERE file_id = ?",
        [*updates.values(), existing["file_id"]],
    )
    return str(existing["file_id"])


def file_by_hash(conn: sqlite3.Connection, content_hash: str) -> list[sqlite3.Row]:
    return conn.execute(
        "SELECT * FROM file WHERE content_hash = ? ORDER BY path", (content_hash,)
    ).fetchall()


def file_by_path(conn: sqlite3.Connection, path: Path | str) -> sqlite3.Row | None:
    return conn.execute(
        "SELECT * FROM file WHERE path_key = ?", (path_key(path),)
    ).fetchone()


def iter_files(
    conn: sqlite3.Connection,
    *,
    where: str = "",
    params: Sequence[Any] = (),
    order: str = "path",
) -> Iterable[sqlite3.Row]:
    clause = f" WHERE {where}" if where else ""
    yield from conn.execute(f"SELECT * FROM file{clause} ORDER BY {order}", tuple(params))


def set_identity(
    conn: sqlite3.Connection,
    file_id: str,
    *,
    state: str,
    method: str | None,
    recording_mbid: str | None = None,
    release_mbid: str | None = None,
    artist_mbid: str | None = None,
    acoustid_id: str | None = None,
    confidence: float | None = None,
    reason: str | None = None,
    detail: Any = None,
    resolved_at: str,
) -> None:
    conn.execute(
        "INSERT INTO identity(file_id, state, method, recording_mbid, release_mbid, "
        "artist_mbid, acoustid_id, confidence, reason, detail, resolved_at) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?) "
        "ON CONFLICT(file_id) DO UPDATE SET state=excluded.state, method=excluded.method, "
        "recording_mbid=excluded.recording_mbid, release_mbid=excluded.release_mbid, "
        "artist_mbid=excluded.artist_mbid, acoustid_id=excluded.acoustid_id, "
        "confidence=excluded.confidence, reason=excluded.reason, detail=excluded.detail, "
        "resolved_at=excluded.resolved_at",
        (
            file_id,
            state,
            method,
            recording_mbid,
            release_mbid,
            artist_mbid,
            acoustid_id,
            confidence,
            reason,
            json.dumps(detail, ensure_ascii=False) if detail is not None else None,
            resolved_at,
        ),
    )


def set_analysis(conn: sqlite3.Connection, file_id: str, row: dict[str, Any]) -> None:
    row = {"file_id": file_id, **row}
    # Structured measurements (the per-bar onset profile) are JSON in the column, like claims.
    for key, value in list(row.items()):
        if isinstance(value, (list, dict)):
            row[key] = json.dumps(value, ensure_ascii=False)
    columns = list(row)
    conn.execute(
        f"INSERT OR REPLACE INTO analysis ({', '.join(columns)}) "
        f"VALUES ({', '.join('?' * len(columns))})",
        [row[c] for c in columns],
    )


def counts(conn: sqlite3.Connection) -> dict[str, int]:
    def one(sql: str) -> int:
        return int(conn.execute(sql).fetchone()[0])

    return {
        "files": one("SELECT COUNT(*) FROM file"),
        "hashed": one("SELECT COUNT(*) FROM file WHERE content_hash IS NOT NULL"),
        "decode_checked": one("SELECT COUNT(*) FROM file WHERE decode_ok IS NOT NULL"),
        "decode_failed": one("SELECT COUNT(*) FROM file WHERE decode_ok = 0"),
        "missing": one("SELECT COUNT(*) FROM file WHERE missing_at IS NOT NULL"),
        "resolved": one("SELECT COUNT(*) FROM identity WHERE state = 'resolved'"),
        "ambiguous": one("SELECT COUNT(*) FROM identity WHERE state = 'ambiguous'"),
        "quarantined": one("SELECT COUNT(*) FROM identity WHERE state = 'quarantined'"),
        "unidentified": one("SELECT COUNT(*) FROM identity WHERE state = 'unidentified'"),
        "analyzed": one("SELECT COUNT(*) FROM analysis"),
        "embedded": one("SELECT COUNT(DISTINCT file_id) FROM embedding"),
        "dup_groups": one("SELECT COUNT(*) FROM dup_group"),
        "claims": one("SELECT COUNT(*) FROM claim"),
    }


def job_get(conn: sqlite3.Connection, name: str) -> sqlite3.Row | None:
    return conn.execute("SELECT * FROM job WHERE name = ?", (name,)).fetchone()


def job_set(
    conn: sqlite3.Connection, name: str, *, cursor: str | None, state: str, updated_at: str
) -> None:
    conn.execute(
        "INSERT INTO job(name, cursor, state, updated_at) VALUES (?, ?, ?, ?) "
        "ON CONFLICT(name) DO UPDATE SET cursor=excluded.cursor, state=excluded.state, "
        "updated_at=excluded.updated_at",
        (name, cursor, state, updated_at),
    )


def mark_source_run(
    conn: sqlite3.Connection,
    file_id: str,
    source: str,
    *,
    ok: bool,
    ran_at: str,
    note: str | None = None,
) -> None:
    conn.execute(
        "INSERT INTO source_run(file_id, source, ran_at, ok, note) VALUES (?, ?, ?, ?, ?) "
        "ON CONFLICT(file_id, source) DO UPDATE SET ran_at=excluded.ran_at, "
        "ok=excluded.ok, note=excluded.note",
        (file_id, source, ran_at, 1 if ok else 0, note),
    )


def source_ran(conn: sqlite3.Connection, file_id: str, source: str) -> bool:
    row = conn.execute(
        "SELECT 1 FROM source_run WHERE file_id = ? AND source = ?", (file_id, source)
    ).fetchone()
    return row is not None


# ---------------------------------------------------------------------------------------------
# Fetch outcomes: a missing preview is a fact, not an error to retry


FETCH_DDL = """
CREATE TABLE IF NOT EXISTS fetch_attempt (
  artist        TEXT NOT NULL,
  track         TEXT NOT NULL,
  state         TEXT NOT NULL,      -- accepted | ambiguous | not_found | no_preview | duplicate
  reason        TEXT,
  preview_url   TEXT,
  file_name     TEXT,
  detail        TEXT,               -- JSON: the candidates it was ambiguous between
  first_seen_at TEXT NOT NULL,
  last_seen_at  TEXT NOT NULL,
  attempts      INTEGER NOT NULL DEFAULT 1,
  PRIMARY KEY (artist, track)
);
"""


def ensure_fetch_table(conn: sqlite3.Connection) -> None:
    """Additive, so an existing catalog gains it without a SCHEMA_VERSION bump and a re-scan."""
    conn.executescript(FETCH_DDL)
    conn.commit()


def fetch_outcomes(conn: sqlite3.Connection) -> dict[tuple[str, str], dict[str, Any]]:
    ensure_fetch_table(conn)
    rows = conn.execute(
        "SELECT artist, track, state, reason, preview_url, file_name, detail, attempts,"
        " last_seen_at FROM fetch_attempt"
    ).fetchall()
    return {
        (str(row["artist"]), str(row["track"])): {
            "state": row["state"],
            "reason": row["reason"],
            "preview_url": row["preview_url"],
            "file_name": row["file_name"],
            "detail": json.loads(row["detail"]) if row["detail"] else None,
            "attempts": row["attempts"],
            "last_seen_at": row["last_seen_at"],
        }
        for row in rows
    }


def record_fetch(
    conn: sqlite3.Connection,
    *,
    artist: str,
    track: str,
    state: str,
    reason: str | None = None,
    preview_url: str | None = None,
    file_name: str | None = None,
    detail: Any = None,
    at: str,
) -> None:
    """One row per acquisition pair: what iTunes said, and why. Idempotent on (artist, track)."""
    ensure_fetch_table(conn)
    payload = json.dumps(detail, ensure_ascii=False) if detail is not None else None
    conn.execute(
        "INSERT INTO fetch_attempt (artist, track, state, reason, preview_url, file_name, detail,"
        " first_seen_at, last_seen_at, attempts) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 1)"
        " ON CONFLICT(artist, track) DO UPDATE SET state=excluded.state,"
        " reason=excluded.reason, preview_url=excluded.preview_url,"
        " file_name=excluded.file_name, detail=excluded.detail,"
        " last_seen_at=excluded.last_seen_at, attempts=fetch_attempt.attempts + 1",
        (artist, track, state, reason, preview_url, file_name, payload, at, at),
    )
    conn.commit()
