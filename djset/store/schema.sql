PRAGMA journal_mode = WAL;
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS schema_meta (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS track (
    track_id      TEXT PRIMARY KEY,
    path          TEXT NOT NULL UNIQUE,
    content_hash  TEXT,
    format        TEXT,
    duration_s    REAL,
    sample_rate   INTEGER,
    channels      INTEGER,
    bitrate_kbps  INTEGER,
    size_bytes    INTEGER,
    mtime_ns      INTEGER,
    added_at      TEXT NOT NULL,
    updated_at    TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS analysis_run (
    run_id            TEXT PRIMARY KEY,
    track_id          TEXT NOT NULL REFERENCES track(track_id) ON DELETE CASCADE,
    analyzer          TEXT NOT NULL,
    analyzer_version  TEXT NOT NULL,
    params_hash       TEXT NOT NULL,
    params_json       TEXT NOT NULL,
    status            TEXT NOT NULL CHECK (status IN ('ok','error','skipped')),
    error_code        TEXT,
    error_message     TEXT,
    started_at        TEXT NOT NULL,
    finished_at       TEXT,
    duration_ms       INTEGER,
    output_json       TEXT
);

CREATE UNIQUE INDEX IF NOT EXISTS ux_run
    ON analysis_run (track_id, analyzer, analyzer_version, params_hash);

CREATE TABLE IF NOT EXISTS track_attribute (
    track_id    TEXT NOT NULL REFERENCES track(track_id) ON DELETE CASCADE,
    name        TEXT NOT NULL,
    value_json  TEXT NOT NULL,
    provenance  TEXT NOT NULL CHECK (provenance IN ('measured','lookup','inferred')),
    source      TEXT NOT NULL,
    confidence  REAL CHECK (confidence IS NULL OR (confidence >= 0.0 AND confidence <= 1.0)),
    run_id      TEXT REFERENCES analysis_run(run_id) ON DELETE SET NULL,
    created_at  TEXT NOT NULL,
    PRIMARY KEY (track_id, name)
);

CREATE TABLE IF NOT EXISTS library_stats (
    name        TEXT PRIMARY KEY,
    n           INTEGER NOT NULL,
    mean        REAL NOT NULL,
    stdev       REAL NOT NULL,
    computed_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS cue (
    track_id   TEXT NOT NULL REFERENCES track(track_id) ON DELETE CASCADE,
    idx        INTEGER NOT NULL,
    pos_s      REAL NOT NULL,
    bar        INTEGER,
    label      TEXT NOT NULL,
    kind       TEXT NOT NULL CHECK (kind IN ('load','cue','drop','outro')),
    confidence REAL,
    PRIMARY KEY (track_id, idx)
);

CREATE TABLE IF NOT EXISTS model_licence (
    model_id    TEXT PRIMARY KEY,
    clause      TEXT NOT NULL,
    accepted_at TEXT NOT NULL,
    accepted_by TEXT NOT NULL
);
