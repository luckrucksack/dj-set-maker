-- djset schema v3 — THE LIVE SCHEMA. db.py loads this file; this is what a new database is.
-- Recording / Asset / Release, evidence-based attributes, jobs, projects, mix sets.
-- Earlier versions are frozen next to it as schema_v2.sql / schema_v1.sql and exist only as
-- migration sources: never edit them, never load them into a new database.
-- Attribute provenance rules live in docs/provenance.md; the layer boundaries and their
-- reasons in docs/architecture-plan.md. Every constraint below states its own reason.

PRAGMA journal_mode = WAL;
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS schema_meta (
  key   TEXT PRIMARY KEY,
  value TEXT NOT NULL
);
-- schema_version = 2

-- ---------------------------------------------------------------------------
-- Identity: Recording / Asset / Release
-- ---------------------------------------------------------------------------

CREATE TABLE IF NOT EXISTS recording (
  recording_id   TEXT PRIMARY KEY,              -- uuid4 hex
  title          TEXT NOT NULL,
  artist         TEXT,                          -- display artist, primary only
  artist_sort    TEXT,
  duration_ms    INTEGER,                       -- canonical duration; evidence, not authority
  isrc           TEXT,                          -- evidence, not authority
  mbid           TEXT,                          -- evidence, not authority
  version_note   TEXT,                          -- 'radio edit', 'extended mix', 'remaster 2011'
  fingerprint    TEXT,                          -- Chromaprint of decoded audio: stable across
                                                -- containers, so mp3 and flac of one recording agree
  identity_state TEXT NOT NULL DEFAULT 'provisional'
                 CHECK (identity_state IN ('provisional','confirmed','disputed')),
  notes          TEXT,
  created_at     TEXT NOT NULL,
  updated_at     TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_recording_isrc ON recording(isrc);
CREATE INDEX IF NOT EXISTS idx_recording_mbid ON recording(mbid);
CREATE INDEX IF NOT EXISTS idx_recording_text ON recording(artist_sort, title);

-- Musical/version edges. kind decides whether cues and analysis may be shared.
CREATE TABLE IF NOT EXISTS recording_relation (
  from_recording_id TEXT NOT NULL REFERENCES recording(recording_id) ON DELETE CASCADE,
  to_recording_id   TEXT NOT NULL REFERENCES recording(recording_id) ON DELETE CASCADE,
  kind              TEXT NOT NULL CHECK (kind IN (
                      'same_master','remaster_of','edit_of','extended_of',
                      'instrumental_of','acapella_of','live_of','cover_of')),
  musical_change    INTEGER NOT NULL CHECK (musical_change IN (0,1)),
  evidence          TEXT,
  created_at        TEXT NOT NULL,
  PRIMARY KEY (from_recording_id, to_recording_id, kind),
  CHECK (from_recording_id <> to_recording_id)
);

CREATE TABLE IF NOT EXISTS release (
  release_id    TEXT PRIMARY KEY,
  title         TEXT NOT NULL,
  artist        TEXT,
  release_date  TEXT,
  release_type  TEXT,                           -- album/single/ep/compilation/dj-mix
  label         TEXT,
  mbid          TEXT,
  created_at    TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS release_track (
  release_id    TEXT NOT NULL REFERENCES release(release_id) ON DELETE CASCADE,
  recording_id  TEXT NOT NULL REFERENCES recording(recording_id) ON DELETE CASCADE,
  disc          INTEGER NOT NULL DEFAULT 1,
  track_no      INTEGER,
  is_primary    INTEGER NOT NULL DEFAULT 1 CHECK (is_primary IN (0,1)),
  PRIMARY KEY (release_id, disc, recording_id)
);

CREATE TABLE IF NOT EXISTS asset (
  asset_id        TEXT PRIMARY KEY,             -- uuid4 hex
  recording_id    TEXT REFERENCES recording(recording_id) ON DELETE SET NULL,
  path            TEXT NOT NULL,                -- absolute, resolved
  path_key        TEXT NOT NULL,                -- normalised path; NOT unique (relocation history)
  content_hash    TEXT,                         -- sha256 of file bytes; NULL = not yet hashed
  decoded_hash    TEXT,                         -- sha256 of decoded PCM (catches container-only diffs)
  size_bytes      INTEGER NOT NULL,
  mtime_ns        INTEGER NOT NULL,
  format          TEXT,
  sample_rate     INTEGER,
  channels        INTEGER,
  bit_depth       INTEGER,
  bitrate_kbps    INTEGER,
  duration_ms     INTEGER,
  added_at        TEXT NOT NULL,
  last_seen_at    TEXT NOT NULL,
  missing_since   TEXT                          -- set by scan when the path disappears
  -- An asset may be unlinked (recording_id NULL) while its identity is unresolved; `identify`
  -- links it or leaves it visible as unlinked. No constraint forces a link, because forcing one
  -- would mean inventing a Recording to point at.
);
CREATE INDEX IF NOT EXISTS idx_asset_recording ON asset(recording_id);
CREATE INDEX IF NOT EXISTS idx_asset_hash      ON asset(content_hash);
-- A path may be held by at most one *live* asset. Historical rows keep their old path
-- so a moved or replaced file is traceable instead of silently duplicated.
CREATE UNIQUE INDEX IF NOT EXISTS uq_asset_live_path
  ON asset(path_key) WHERE missing_since IS NULL;

-- Every link between an Asset and a Recording is a scored claim, not an assignment.
CREATE TABLE IF NOT EXISTS identity_evidence (
  evidence_id   TEXT PRIMARY KEY,
  asset_id      TEXT NOT NULL REFERENCES asset(asset_id) ON DELETE CASCADE,
  recording_id  TEXT NOT NULL REFERENCES recording(recording_id) ON DELETE CASCADE,
  kind          TEXT NOT NULL CHECK (kind IN (
                  'isrc','mbid','duration','fingerprint','text_match','manual')),
  value         TEXT,
  score         REAL,                           -- 0..1 where the method yields one
  source        TEXT NOT NULL,                  -- 'chromaprint:1.5', 'musicbrainz', 'human:chris'
  agrees        INTEGER NOT NULL CHECK (agrees IN (0,1)),
  created_at    TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_evidence_asset ON identity_evidence(asset_id);

-- ---------------------------------------------------------------------------
-- Attributes: all competing evidence retained, never overwritten
-- ---------------------------------------------------------------------------

CREATE TABLE IF NOT EXISTS attribute (
  attr_id            TEXT PRIMARY KEY,          -- uuid4 hex
  recording_id       TEXT NOT NULL REFERENCES recording(recording_id) ON DELETE CASCADE,
  asset_id           TEXT REFERENCES asset(asset_id) ON DELETE SET NULL,  -- NULL = recording-level
  name               TEXT NOT NULL,
  scope              TEXT NOT NULL DEFAULT 'recording'
                     CHECK (scope IN ('recording','section','asset')),
  scope_start_ms     INTEGER,                   -- NULL for recording scope
  scope_end_ms       INTEGER,
  value_json         TEXT NOT NULL,
  provenance         TEXT NOT NULL CHECK (provenance IN ('measured','lookup','inferred')),
  source_immediate   TEXT NOT NULL,             -- 'skey:1.0.0', 'tag:TKEY', 'deezer:isrc'
  source_original    TEXT,                      -- upstream of the immediate source, if any
  analyzer           TEXT,                      -- NULL for lookup
  analyzer_version   TEXT,
  confidence         REAL,
  measured_at        TEXT NOT NULL,
  input_fingerprint  TEXT,                      -- asset content_hash at measurement time
  processing_config_json TEXT,                  -- params_hash + params actually used
  verification_status TEXT NOT NULL DEFAULT 'unverified'
                     CHECK (verification_status IN
                       ('unverified','machine_verified','human_verified','disputed')),
  verified_by        TEXT,
  verified_at        TEXT,
  superseded_by      TEXT REFERENCES attribute(attr_id),
  run_id             TEXT REFERENCES analysis_run(run_id) ON DELETE SET NULL,
  CHECK (provenance <> 'measured' OR (analyzer IS NOT NULL AND input_fingerprint IS NOT NULL)),
  CHECK (scope <> 'section' OR (scope_start_ms IS NOT NULL AND scope_end_ms IS NOT NULL))
);
CREATE INDEX IF NOT EXISTS idx_attr_lookup ON attribute(recording_id, name, superseded_by);
CREATE INDEX IF NOT EXISTS idx_attr_scope  ON attribute(recording_id, name, scope);

CREATE TABLE IF NOT EXISTS library_stats (
  name        TEXT PRIMARY KEY,
  n           INTEGER NOT NULL,
  mean        REAL NOT NULL,
  stdev       REAL NOT NULL,
  computed_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS analysis_run (
  run_id           TEXT PRIMARY KEY,
  recording_id     TEXT NOT NULL REFERENCES recording(recording_id) ON DELETE CASCADE,
  asset_id         TEXT REFERENCES asset(asset_id) ON DELETE SET NULL,
  analyzer         TEXT NOT NULL,
  analyzer_version TEXT NOT NULL,
  params_hash      TEXT NOT NULL,
  params_json      TEXT,
  job_id           TEXT REFERENCES job(job_id) ON DELETE SET NULL,
  status           TEXT NOT NULL CHECK (status IN ('ok','error','skipped')),
  error_code       TEXT,
  error_message    TEXT,
  output_json      TEXT,
  started_at       TEXT NOT NULL,
  finished_at      TEXT,
  duration_ms      INTEGER
);
CREATE UNIQUE INDEX IF NOT EXISTS uq_run_cache
  ON analysis_run(recording_id, analyzer, analyzer_version, params_hash);

-- ---------------------------------------------------------------------------
-- Cues live on the Recording, so they survive an asset swap
-- ---------------------------------------------------------------------------

CREATE TABLE IF NOT EXISTS cue (
  cue_id       TEXT PRIMARY KEY,
  recording_id TEXT NOT NULL REFERENCES recording(recording_id) ON DELETE CASCADE,
  asset_id     TEXT REFERENCES asset(asset_id) ON DELETE SET NULL,  -- which file it was found in
  kind         TEXT NOT NULL CHECK (kind IN ('load','cue','drop','outro','loop_in','loop_out')),
  position_ms  INTEGER NOT NULL,
  bar          INTEGER,
  label        TEXT,
  confidence   REAL,
  source       TEXT NOT NULL,
  created_at   TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_cue_recording ON cue(recording_id, position_ms);

-- ---------------------------------------------------------------------------
-- Jobs: every expensive operation is managed, cancellable, restart-surviving
-- ---------------------------------------------------------------------------

CREATE TABLE IF NOT EXISTS job (
  job_id           TEXT PRIMARY KEY,
  kind             TEXT NOT NULL CHECK (kind IN (
                     'scan','lookup','analyze','stems','waveform','render','export')),
  status           TEXT NOT NULL DEFAULT 'queued' CHECK (status IN (
                     'queued','running','paused','done','failed','cancelled')),
  progress         REAL NOT NULL DEFAULT 0.0 CHECK (progress >= 0 AND progress <= 1),
  total_units      INTEGER,
  done_units       INTEGER NOT NULL DEFAULT 0,
  message          TEXT,
  error_code       TEXT,
  error_message    TEXT,
  attempts         INTEGER NOT NULL DEFAULT 0,
  max_attempts     INTEGER NOT NULL DEFAULT 3,
  cancel_requested INTEGER NOT NULL DEFAULT 0 CHECK (cancel_requested IN (0,1)),
  payload_json     TEXT,
  result_json      TEXT,
  resource_json    TEXT,                        -- peak RSS, wall time, cpu, disk delta
  created_at       TEXT NOT NULL,
  started_at       TEXT,
  heartbeat_at     TEXT,
  finished_at      TEXT
);
CREATE INDEX IF NOT EXISTS idx_job_status ON job(status, kind);

-- ---------------------------------------------------------------------------
-- Mix Set / Mix Project / Render
-- NOTE: the table is `mix_set`, not `set` — SET is a reserved word in SQLite.
-- ---------------------------------------------------------------------------

CREATE TABLE IF NOT EXISTS mix_set (
  set_id      TEXT PRIMARY KEY,
  name        TEXT NOT NULL,
  notes       TEXT,
  created_at  TEXT NOT NULL,
  updated_at  TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS mix_set_item (
  set_id       TEXT NOT NULL REFERENCES mix_set(set_id) ON DELETE CASCADE,
  position     INTEGER NOT NULL,
  recording_id TEXT NOT NULL REFERENCES recording(recording_id) ON DELETE CASCADE,
  notes        TEXT,
  PRIMARY KEY (set_id, position)
);

-- The Mix Project is the source of truth. It snapshots its own order so that
-- editing the 90-minute version cannot silently rewrite the 45-minute one.
CREATE TABLE IF NOT EXISTS mix_project (
  project_id     TEXT PRIMARY KEY,
  name           TEXT NOT NULL,
  source_set_id  TEXT REFERENCES mix_set(set_id) ON DELETE SET NULL,
  order_json     TEXT NOT NULL,                 -- snapshot: [{recording_id, asset_id}]
  master_tempo   REAL,
  master_key     TEXT,
  sample_rate    INTEGER NOT NULL DEFAULT 44100,
  bit_depth      INTEGER NOT NULL DEFAULT 24,
  target_lufs    REAL,
  true_peak_ceiling_db REAL NOT NULL DEFAULT -1.0,
  keylock        TEXT NOT NULL DEFAULT 'repitch' CHECK (keylock IN ('repitch','stretch')),
  transition_bars REAL,
  settings_json  TEXT,
  created_at     TEXT NOT NULL,
  updated_at     TEXT NOT NULL
);

-- A transition is a stored object, not a dict rebuilt at render time. Everything needed to
-- re-render it identically is here: the regions, the phrase alignment, the tempo move, the
-- harmonic relation, and the five-part DJ.Studio tuple (Volume/Bass/Mid/High + FX).
CREATE TABLE IF NOT EXISTS mix_transition (
  transition_id TEXT PRIMARY KEY,
  project_id    TEXT NOT NULL REFERENCES mix_project(project_id) ON DELETE CASCADE,
  from_index    INTEGER NOT NULL,
  to_index      INTEGER NOT NULL,
  start_bar     REAL NOT NULL,                  -- on the master grid, never seconds
  length_bars   REAL NOT NULL,
  duration_bars REAL NOT NULL,
  kind          TEXT NOT NULL CHECK (kind IN
                  ('cut','crossfade','beat_blend','filter','echo_out','bass_swap','volume_swap')),
  curve         TEXT NOT NULL DEFAULT 'crossfade'
                  CHECK (curve IN ('none','crossfade','fade_in','fade_out','swap','manual')),
  strength      INTEGER NOT NULL DEFAULT 100 CHECK (strength IN (25,50,75,100)),
  fx_in         TEXT NOT NULL DEFAULT 'none',
  fx_out        TEXT NOT NULL DEFAULT 'none',
  bass_swap_at  REAL NOT NULL DEFAULT 0.5 CHECK (bass_swap_at >= 0.0 AND bass_swap_at <= 1.0),
  bass_gap_beats INTEGER NOT NULL DEFAULT 0 CHECK (bass_gap_beats IN (0,1,2,4)),
  phrase_bars   INTEGER NOT NULL DEFAULT 0,
  tempo_ratio   REAL NOT NULL DEFAULT 1.0,
  harmonic_json TEXT,
  vocal_overlap INTEGER NOT NULL DEFAULT 0,
  energy_delta  REAL NOT NULL DEFAULT 0,
  out_beat      REAL,
  in_beat       REAL,
  params_json   TEXT NOT NULL,                  -- the curve control points, verbatim
  created_at    TEXT NOT NULL,
  CHECK (to_index = from_index + 1)
);
CREATE INDEX IF NOT EXISTS idx_transition_project ON mix_transition(project_id, from_index);

CREATE TABLE IF NOT EXISTS render (
  render_id     TEXT PRIMARY KEY,
  project_id    TEXT NOT NULL REFERENCES mix_project(project_id) ON DELETE CASCADE,
  job_id        TEXT REFERENCES job(job_id),
  path          TEXT,
  status        TEXT NOT NULL CHECK (status IN ('queued','running','done','failed','cancelled')),
  format        TEXT,                           -- wav / flac
  sample_rate   INTEGER,
  bit_depth     INTEGER,
  duration_ms   INTEGER,
  true_peak_db  REAL,                           -- measured after render, never assumed
  lufs          REAL,
  checksum      TEXT,                           -- sha256 of output, for repeatability proof
  keylock       TEXT,                           -- what actually ran: repitch | stretch
  master_bpm    REAL,
  analysis_json TEXT,                           -- per-section RMS/peak/silence, measured
  error_message TEXT,
  created_at    TEXT NOT NULL,
  finished_at   TEXT
);

CREATE TABLE IF NOT EXISTS model_licence (
  model_id      TEXT PRIMARY KEY,
  clause        TEXT NOT NULL,
  accepted_at   TEXT NOT NULL,
  accepted_by   TEXT
);

CREATE VIEW IF NOT EXISTS v_attribute_resolved AS
WITH ranked AS (
  SELECT a.*,
         ROW_NUMBER() OVER (
           PARTITION BY recording_id, name, scope, COALESCE(scope_start_ms, -1)
           ORDER BY
             CASE verification_status
               WHEN 'human_verified'   THEN 0
               WHEN 'machine_verified' THEN 1
               WHEN 'unverified'       THEN 2
               ELSE 3 END,                              -- disputed ranks last, never silently wins
             CASE provenance
               WHEN 'measured' THEN 0
               WHEN 'lookup'   THEN 1
               ELSE 2 END,
             COALESCE(confidence, 0) DESC,
             measured_at DESC,
             attr_id                                  -- deterministic tie-break
         ) AS rn
  FROM attribute a
  WHERE superseded_by IS NULL
)
SELECT * FROM ranked WHERE rn = 1;
