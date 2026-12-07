# SPEC — Phase 1: the headless analysis core

**Status:** build-ready. Every decision below is closed. If something is ambiguous, it is a bug in this document, not a choice for the implementer to make.
**Target host:** macOS 27, Apple Silicon M1, 8 GB RAM, Python 3.11+.
**Repo licence:** MIT. No file in this spec may import or vendor AGPL/GPL code, and no checkpoint may be committed.

---

## 0. Slice boundary

This is one vertical cut: **store → ingest → analyze → benchmark**, producing a verifiable accuracy number on real files. It is not the plan's "Phase 1 skeleton" alone, because a store with no analyzer cannot be acceptance-tested, and the only risk worth retiring first is *"does this machine produce key/BPM/energy/cue values that agree with Mixed In Key?"* Everything downstream (tags, DJ collections, decks, mashup arranger) is out of scope and must not be stubbed.

**In scope:** DB, scan/ingest, six analyzers, provenance, CLI with `--json`, benchmark harness, tests.
**Out of scope:** tag writing, Rekordbox/Serato export, any UI, stems, playback, mashups, networking beyond a local model fetch.

---

## 1. Repository layout

Exact paths. Do not add files not listed here without updating this spec.

```
dj-set-maker/
├── pyproject.toml
├── LICENSE                        # MIT
├── README.md
├── EXTRAS.md                      # optional GPL subprocess backends
├── .gitignore                     # must contain: models/  *.db  *.db-wal  *.db-shm
├── docs/
│   ├── energy.md                  # formula as implemented
│   ├── provenance.md              # §3.3 verbatim
│   ├── tag-compat.md              # placeholder, Phase 2
│   └── licences.md                # two columns: code licence | weights licence
├── djset/
│   ├── __init__.py                # __version__ = "0.1.0"
│   ├── __main__.py                # from .cli import main; raise SystemExit(main())
│   ├── cli.py
│   ├── config.py
│   ├── errors.py
│   ├── logging.py
│   ├── types.py                   # Track, Attribute, Provenance, AnalysisContext
│   ├── camelot.py
│   ├── store/
│   │   ├── __init__.py
│   │   ├── db.py
│   │   ├── schema.sql
│   │   └── queries.py
│   ├── ingest/
│   │   ├── __init__.py
│   │   ├── scan.py
│   │   └── probe.py
│   ├── analyze/
│   │   ├── __init__.py
│   │   ├── base.py                # Analyzer ABC, Availability, registry
│   │   ├── registry.py            # ORDER + topological resolve
│   │   ├── probe.py               # analyzer 'probe'
│   │   ├── tempo.py
│   │   ├── chords.py
│   │   ├── key.py
│   │   ├── structure.py
│   │   ├── cues.py
│   │   ├── energy.py
│   │   └── models.py              # model fetch + licence gate
│   └── bench/
│       ├── __init__.py
│       ├── manifest.py
│       ├── run.py
│       └── report.py
├── tests/
│   ├── conftest.py
│   ├── fixtures/                  # 5 short CC0 audio files, see §12.0
│   ├── unit/
│   ├── integration/
│   └── acceptance/
└── models/                        # gitignored, created at runtime
```

**Hard rule:** `djset/` may not import `app`, `tkinter`, `PySide`, `PyQt`, `webview`, or `flask`. Test 22 enforces it.

---

## 2. Dependencies

Minimum known-good constraints. After the first successful install, record exact versions in `docs/licences.md`; do not loosen them later.

| Package | Constraint | Licence (code) | Weights | Use |
|---|---|---|---|---|
| `numpy` | `>=1.26` | BSD-3 | n/a | all DSP |
| `scipy` | `>=1.11` | BSD-3 | n/a | signal, stats |
| `librosa` | `>=0.10.2` | ISC | none | STFT, chroma, onsets, novelty |
| `soundfile` | `>=0.12` | BSD-3 | n/a | decode, sr/channels |
| `mutagen` | `>=1.47` | GPL-2.0 ⚠ | n/a | tags/format only — **subprocess-free, in-process; it is GPL, so it stays isolated in `ingest/probe.py` and is listed in `licences.md`** |
| `pyloudnorm` | `>=0.1.1` | MIT | n/a | integrated LUFS |
| `torch` | `>=2.4` | BSD-3 | n/a | adapters only, imported lazily |
| `beat_this` | `>=1.0` | MIT | **MIT** ✓ | tempo/downbeats |
| `lv-chordia` | git, `master` | MIT | **MIT** (no carve-out) ✓ | chords |
| `allin1` | `>=0.1` | MIT | **unstated** ⚠ | structure, optional |

**Not permitted:** `madmom` (NC weights), `essentia` (AGPL + NC models), `keyfinder`/`libKeyFinder` (GPL-3.0 — `EXTRAS.md` subprocess only), `basic-pitch` (out of scope this phase), `pedalboard`, `rubberband`.

`torch`, `beat_this`, `lv-chordia`, `allin1` are **optional extras**: `pip install -e ".[analyze]"`. `djset` must import and run `scan`/`db` with none of them installed.

---

## 3. Data model

**Rewritten 2026-12-07 after the scope change from live DJ tool to recorded-mix studio.** The old
model — one `track` row per file keyed by `sha1(norm_artist+norm_title)` — is wrong in three ways that
only get more expensive to fix later:

1. It collapses **identity** (which recording is this?) into **location** (which file is it?). Swapping
   an mp3 for a flac of the same recording would orphan every cue point and every project reference.
2. It has no place for a **mix project**, so the product's actual source of truth has nowhere to live.
3. Its attribute table **overwrites** on re-analysis, which destroys the evidence needed to explain why
   two detectors disagreed.

### 3.1 The three-level identity

| Entity | Is | Answers | Example |
|---|---|---|---|
| **Recording** | the musical artifact | "what is this piece of music?" | *Windowlicker*, Aphex Twin, 6:07 |
| **Asset** | one audio file containing a Recording | "which bytes are on disk?" | `Windowlicker.flac`, 1411 kbps, `sha256:9f2a…` |
| **Release** | the product a Recording was issued on | "where did it come from?" | *Windowlicker* EP, 1999, Warp |

Analysis, cues, and every project reference attach to the **Recording**. Files come and go; the
recording persists. That single decision is what makes "swap the mp3 for a flac" a no-op.

**`Work` is deliberately deferred.** Composition-level relationships (same song, different
performances: a cover, a live version, a sample source) are real, but nothing in the slice needs them
and guessing at them now would put a half-designed table at the centre of the schema. It is additive
later: a `work` table plus `recording.work_id` null column, no migration of existing rows.

**Version relationships are recorded, not inferred.** A remaster, an extended club mix, a radio edit and
an instrumental are handled by a `recording_relation` edge with an explicit kind, so the system can
distinguish a **musical change** (radio edit → extended mix: different structure, cues do not transfer)
from a **mastering change** (original → remaster: same performance and timing, cues *do* transfer).
That distinction is why this is an edge table rather than a boolean on the Recording.

### 3.2 Schema — `djset/store/schema.sql` (verbatim; the file is the source of truth,
this block is generated from it, and `tests/unit/test_schema_v2.py` asserts the invariants)

```sql
-- djset schema v2 — Recording / Asset / Release, evidence-based attributes, jobs, projects.
-- NOT YET WIRED INTO db.py. This file exists so the model is executable and testable before
-- any code depends on it. See SPEC-phase1.md §3 for the reasoning behind every constraint.
-- Load with: sqlite3 <db> < schema_v2.sql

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
  settings_json  TEXT,
  created_at     TEXT NOT NULL,
  updated_at     TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS mix_transition (
  transition_id TEXT PRIMARY KEY,
  project_id    TEXT NOT NULL REFERENCES mix_project(project_id) ON DELETE CASCADE,
  from_index    INTEGER NOT NULL,
  to_index      INTEGER NOT NULL,
  start_bar     REAL NOT NULL,                  -- on the master grid, never seconds
  length_bars   REAL NOT NULL,
  kind          TEXT NOT NULL CHECK (kind IN ('cut','crossfade','beat_blend','filter','echo_out')),
  params_json   TEXT NOT NULL,                  -- eq curves, gain automation, fade shapes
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
```

### 3.3 Invariants the store enforces (not the caller)

1. `provenance` is a closed enum; anything else is a `CHECK` violation → `InvalidProvenance`.
2. If `provenance == 'measured'`, `analyzer` **and** `input_fingerprint` must be non-NULL. A
   measurement with no analyzer or no input hash is not a measurement.
3. If `provenance == 'inferred'`, `source_immediate` must not name a measurement model
   (`skey`, `beat_this`, `chordia`, `allin1`) → `ProvenanceMismatch`.
4. **Nothing is ever deleted or overwritten.** A new measurement supersedes the old row by setting
   `superseded_by`; both rows remain. `SELECT ... WHERE superseded_by IS NULL` is the current view.
5. `scope='section'` requires `scope_start_ms` and `scope_end_ms`. Section-level key and local tempo
   live here, which is how "the track changes tonal centre at the breakdown" is representable.
6. A `cue` belongs to a Recording, never an Asset. Swapping assets cannot orphan cues.
7. `mix_project.order_json` is a snapshot. Mutating the source Set never mutates an existing project.

### 3.3b Resolution is a query, not a constraint

The old `track_attribute` had `PRIMARY KEY (track_id, name)` — one value per attribute per track. That
structurally forbids keeping competing evidence, which is the entire point of this revision. The new
table is **one row per observation**, and "what is the key of this recording?" is answered by a
ranked query, never by a uniqueness constraint.

The canonical example must be representable, and it is:

| detector | value | confidence | provenance | verification |
|---|---|---|---|---|
| skey | 8A | 0.65 | measured | unverified |
| lv-chordia-derived | 9A | 0.94 | measured | unverified |
| MIK tag (`TKEY`) | 8A | — | lookup | unverified |
| human (Chris) | 9A | — | measured | **human_verified** |

Four rows, all retained forever. The winner is chosen by this query:

```sql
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
```

Three consequences worth stating plainly:

- **Confidence is not authority.** A 0.94 measurement still loses to a human confirmation, and a
  lookup never outranks a measurement at equal verification — but a *disputed* row never wins at all.
- **The losers are queryable.** "Which detectors disagree about this track?" is
  `SELECT * FROM attribute WHERE recording_id=? AND name='key' AND superseded_by IS NULL`, and the UI
  should be able to show it, because disagreement is information.
- **`superseded_by` is for re-analysis, not for conflict.** When the same analyzer re-runs with a new
  version, the old row is superseded (the new one replaces it). When *different* analyzers disagree,
  nothing is superseded — both stay live and the view ranks them.

### 3.4 Migration from the v1 `track` design

The v1 schema had `track`, `track_attribute`, `analysis_run`, `cue`, `library_stats`,
`model_licence`, `schema_meta` with `schema_version = 1`.

**`djset db migrate` performs a one-way, idempotent import and leaves the old tables in place** as
`legacy_track`, `legacy_track_attribute`, `legacy_analysis_run`, `legacy_cue`,
`legacy_library_stats`, `legacy_model_licence` — **renamed, not dropped**, because the audit trail is
the whole point of the provenance discipline. It runs inside one transaction: rename, create, copy,
verify, commit, or roll back entirely.

**v1 ids are reused as v2 ids.** `track_id` becomes `recording_id`, `run_id` is preserved, cue order
is preserved. Nothing that referenced a v1 row can dangle, and a user's old ids keep working.

For each `track` row:

| v1 | v2 |
|---|---|
| `track.path` + `content_hash` | one `asset` row |
| `track.title/artist` | a `recording` row, `identity_state='provisional'` |
| the asset→recording link | one `identity_evidence` row, `kind='text_match'`, `score=NULL`, `source='migration:v1'` |
| `track_attribute` rows | `attribute` rows with `scope='recording'`, `source_original='migration:v1'`, `input_fingerprint` = the asset hash if the old row had one, else NULL and `provenance` demoted to `inferred` with a `disputed` verification status |
| `cue` rows | `cue` rows re-pointed to the new `recording_id` |
| `analysis_run` | unchanged apart from the FK column names |

Two rules make the migration honest:

- **Demote rather than fabricate.** A v1 attribute that cannot name its input fingerprint is not a
  measurement any more, whatever it claimed. It becomes `inferred`/`disputed`, and the report says
  how many were demoted.
- **Conserve or fail.** After copying, the migration compares every `legacy_*` row count against the
  number of rows it wrote and raises `SchemaVersionMismatch` if any differ. A migration that silently
  loses a row is worse than one that refuses to run.

- **Report, do not guess.** The command prints the counts it moved, including `attributes_demoted`,
  so the honesty is visible rather than buried in a log.

`djset db migrate --check` exits 1 if the DB is already v2 (nothing to do) and 3 if the schema is
neither v1 nor v2.

### 3.5 Project format — `.djsetproj`

A Mix Project persists as a **single JSON document on disk**, and the DB row is a cache of it, not the
other way round. That is what makes a project shareable, diffable in git, and recoverable if the DB is
lost.

```json
{
  "format": "djsetproj",
  "format_version": 1,
  "project_id": "…",
  "name": "Saturday 90",
  "audio": {"sample_rate": 44100, "bit_depth": 24,
            "target_lufs": -14.0, "true_peak_ceiling_db": -1.0},
  "order": [
    {"recording_id": "…", "asset_id": "…", "content_hash": "sha256:…",
     "tempo_adjust": 1.02, "key_shift": 0, "gain_db": -1.5}
  ],
  "transitions": [
    {"from_index": 0, "to_index": 1, "start_bar": 62.0, "length_bars": 16.0,
     "kind": "beat_blend", "params": {"eq": "…", "gain": "…", "fade": "…"}}
  ],
  "renders": [{"render_id": "…", "checksum": "sha256:…", "path": "…"}]
}
```

Rules:

- **Assets are referenced by `content_hash` as well as id.** If the file at `asset_id` has been
  replaced by a different recording, opening the project must refuse and say so, not silently render
  different music.
- **Unknown keys are preserved on round-trip.** A project written by a newer build opens in an older
  one without losing data.
- **No absolute paths in the document.** Paths live in the DB's `asset` table; the project carries
  hashes and ids. This is what lets a project move between machines.

### 3.6 Attribute vocabulary v2

Every `attribute.name` must be one of these. Anything else is a `ValueError` at write time, so a
typo cannot silently create a parallel attribute.

**Identity / file** — `duration_s`, `sample_rate`, `channels`, `bit_depth`, `format`, `bitrate_kbps`,
`content_hash`, `decoded_hash`, `fingerprint`.

**Tempo** (richer than v1, which had a single `bpm`):

| name | scope | meaning |
|---|---|---|
| `bpm` | recording | primary tempo, after octave folding |
| `bpm_raw` | recording | unfolded estimate |
| `bpm_alternatives` | recording | `[{bpm, confidence, method}]` — every plausible hypothesis, not just the winner |
| `bpm_confidence` | recording | 0..1 |
| `beat_grid` | recording | beat positions, downbeats, meter, `assumed_meter` |
| `tempo_changes` | recording | `[{at_ms, bpm}]` — a DJ edit with a tempo ramp is real |
| `local_tempo` | section | tempo inside one section |

**Harmony** (richer than v1's single `key`):

| name | scope | meaning |
|---|---|---|
| `key` | recording | global key `{tonic_pc, mode, name}` |
| `key_alternatives` | recording | `[{tonic_pc, mode, score, method}]` |
| `key_confidence` | recording | 0..1 |
| `section_keys` | section | key inside one section — a track can change tonal centre |
| `camelot` | recording | derived from `key`, always `inferred` |
| `chords` | recording | `[{start, end, label, root_pc, quality}]` |
| `chord_timings` | recording | explicit onset/offset of each chord change |
| `chord_pace` | recording | chord changes per bar |
| `primary_progression` | recording | most frequent 4-chord cycle, roman numerals |
| `key_from_tag` | recording | `lookup`, from `TKEY`/`INITIALKEY` |

**Energy — three outputs, never one.** This is a correction to v1, which conflated them:

| name | provenance | meaning |
|---|---|---|
| `lufs`, `spectral_flux`, `pulse_clarity`, `onset_density`, `hf_ratio` | measured | the raw acoustic inputs, unchanged and always stored |
| `energy_score` | inferred | library-relative 1–10 from z-scores against `library_stats` |
| `energy_user` | inferred | the user's own adjustment, with `source_immediate='human:<name>'` and `verification_status='human_verified'` |

`energy_user` **never** overwrites `energy_score`. Both rows coexist, so the UI can show the machine
number and the human number side by side, and so a re-analysis can never silently discard a human
judgement. **No global cross-genre calibration exists in v1** — it would need a reference corpus and
validation we cannot produce, so the score is always relative to the user's own library and the UI
must say so.

**Structure / cues** — `sections`, `cues`, `energy_profile`, `vocal_activity`, `syllable_density`.

### 3.7 Jobs

Every operation that can take more than ~2 seconds is a `job` row, not a blocking call. Mandatory,
not optional, because 8 GB of RAM plus a 25-minute stem pass means the process *will* be interrupted.

- **States:** `queued → running → done | failed | cancelled`, plus `paused`. Transitions are the only
  legal ones; an illegal transition is a `ValueError`.
- **Cancellation is cooperative and checked at unit boundaries.** The worker reads
  `cancel_requested` between units, finishes the current unit, writes `cancelled`, and exits. It never
  abandons a half-written output file — writes go to `*.part` and are `os.replace`d only on success.
- **Restart survival:** on startup, any job left `running` with a stale `heartbeat_at` (> 2× the
  expected unit time) is marked `failed` with `error_code='interrupted'`, and `jobs retry` re-queues
  it. Completed units are not redone.
- **Progress** is `done_units / total_units` where units are meaningful (files, bars, seconds), never
  a timer.
- **`resource_json`** records `{peak_rss_mb, wall_s, cpu_s, disk_delta_mb}` measured, not estimated.
- **Retry** increments `attempts` up to `max_attempts` and records each failure separately; it never
  overwrites the previous error.

Job kinds: `scan`, `lookup`, `analyze`, `stems`, `waveform`, `render`, `export`.

## 4. CLI contract — `djset/cli.py`

Use `argparse` (stdlib). Every subcommand accepts `--json`. All output goes to **stdout**; logs and diagnostics go to **stderr**.

```
djset --version
djset db init [--db PATH]
djset db info [--json]
djset db migrate [--check] [--json]

djset scan PATH [PATH ...] [--no-recursive] [--json]
djset identify [--all | RECORDING_ID ...] [--confirm ID:RECORDING_ID] [--json]
djset analyze [--all | RECORDING_ID ...] [--analyzer NAME ...] [--force] [--json]
djset show RECORDING_ID [--json]
djset recordings list [--unconfirmed] [--json]
djset assets list RECORDING_ID [--json]
djset assets swap RECORDING_ID OLD_ASSET_ID NEW_ASSET_ID [--dry-run] [--json]

djset set create NAME [--json]
djset set add SET_ID RECORDING_ID ... [--json]
djset set show SET_ID [--json]

djset project new --from-set SET_ID NAME [--json]
djset project show PROJECT_ID [--json]
djset project transition PROJECT_ID --at INDEX --kind KIND --bars N [--start-bar B] [--json]
djset project open PATH.djsetproj [--json]
djset project save PROJECT_ID [PATH.djsetproj] [--json]

djset render PROJECT_ID --out PATH [--format wav|flac] [--json]
djset render list PROJECT_ID [--json]
djset render verify RENDER_ID [--json]

djset jobs list [--status STATUS] [--json]
djset jobs show JOB_ID [--json]
djset jobs cancel JOB_ID [--json]
djset jobs retry JOB_ID [--json]

djset models list [--json]
djset models fetch MODEL_ID --accept-licence [--json]
djset bench run --manifest PATH [--json]
djset bench report RUN_ID [--json]
```

**Every long-running command returns a `job_id` and exits 0 immediately** when `--async` is passed;
without it, it runs in the foreground and streams progress to stderr. The job row exists either way,
so `jobs show` works for both. This is what makes an interrupted 20-minute stem pass resumable rather
than lost.

`render` is **idempotent**: rendering the same project with the same settings twice must produce
byte-identical output (same checksum) or the command fails with `render-nondeterministic`. That
constraint is what makes a render trustworthy, and it is tested in §11.

Default DB path: `${DJSET_DB:-$XDG_DATA_HOME/djset/library.db}`, defaulting to `~/.local/share/djset/library.db`. Create parent dirs on `db init`; every other command fails with exit 1 if the DB is missing.

### 4.1 JSON envelope — every `--json` response

```json
{
  "ok": true,
  "command": "analyze",
  "cli_version": "0.1.0",
  "schema_version": 2,
  "data": {},
  "warnings": [{"code": "energy-insufficient-library", "message": "n=3 < 10", "recording_id": null}],
  "errors": []
}
```

On failure `ok` is `false`, `data` is `null`, and `errors` carries `[{"code","message","recording_id","analyzer"}]`. Human mode prints one line per track: `OK    <recording_id[:8]>  <artist> - <title>  key=8A bpm=128.0 energy=6 cues=4`.

### 4.2 Exit codes

| Code | Meaning |
|---|---|
| 0 | all requested work succeeded |
| 1 | usage/config/input error — nothing was attempted |
| 2 | partial — at least one track or analyzer failed, others succeeded |
| 3 | fatal — DB corrupt, schema mismatch, disk full, adapter import crash |

### 4.3 `data` payloads

- `db info` → `{"schema_version":1,"path":"...","tracks":42,"runs":310,"attrs":980,"models":[{"model_id":"skey","accepted":false}]}`
- `scan` → `{"added":12,"updated":0,"skipped":3,"unsupported":2,"assets":[{"asset_id":"...","path":"...","recording_id":"...","status":"added"}]}`
- `analyze` → `{"recordings":[{"recording_id":"...","status":"ok","analyzers":{"tempo":"ok","chords":"ok","key":"ok","energy":"ok","structure":"skipped","cues":"ok"},"attrs":{...}}],"counts":{"ok":12,"error":0,"skipped":1}}`
- `show` → the resolved attribute map with provenance, plus the assets that carry the recording: `{"recording_id":"...","title":"...","assets":[{"asset_id":"...","path":"...","format":"flac"}],"attrs":{"key":{"value":"A","provenance":"inferred","source":"key:1.0.0:chord_profile","confidence":0.8}, ...},"cues":[...]}`

---

## 5. Adapter contract — `djset/analyze/base.py`

```python
@dataclass(frozen=True, slots=True)
class Availability:
    ok: bool
    reason: str | None = None      # 'not-installed' | 'licence-not-accepted' | 'model-missing' | 'dependency-failed'

class Analyzer(ABC):
    name: ClassVar[str]
    version: ClassVar[str]                 # bump on ANY output change; it is the cache key
    requires: ClassVar[tuple[str, ...]] = ()   # hard deps: any failure => this is 'skipped'
    prefers:  ClassVar[tuple[str, ...]] = ()   # soft deps: used if present
    attrs:    ClassVar[tuple[str, ...]] = ()   # attribute names this analyzer may write
    params:   ClassVar[dict[str, Any]] = {}    # must be JSON-serialisable and deterministic

    def availability(self, cfg: Config) -> Availability: ...
    @abstractmethod
    def run(self, ctx: AnalysisContext) -> dict[str, Attribute]: ...
```

`run` returns a mapping of attribute name → `Attribute`. The executor writes them in one transaction. An analyzer may not write a name outside its `attrs`.

### 5.1 Load order — `djset/analyze/registry.py`

Fixed order; `requires`/`prefers` are validated against it at import time and a violation raises `RegistryError` at startup (fail loud, not at runtime).

| # | `name` | `requires` | `prefers` | `attrs` |
|---|---|---|---|---|
| 1 | `probe` | — | — | `duration_s, sample_rate, channels, format` |
| 2 | `tempo` | — | — | `bpm, bpm_raw, bpm_confidence, beat_grid` |
| 3 | `chords` | `tempo` | — | `chords, chord_pace` |
| 4 | `key` | — | `chords` | `key, camelot, key_confidence, primary_progression` |
| 5 | `structure` | `tempo` | — | `sections` |
| 6 | `cues` | `tempo` | `structure` | `cues` |
| 7 | `energy` | `tempo` | — | `lufs, spectral_flux, pulse_clarity, onset_density, hf_ratio, energy, energy_profile` |

Execution: for each track, run in this order. Before running analyzer *A*, if any name in `A.requires` is absent or has `status != 'ok'` this pass, record `A` as `status='skipped', error_code='upstream-failed'` and continue. Missing `prefers` is not an error — the analyzer takes its fallback path and must set `confidence` accordingly.

Caching: `params_hash = sha256(json.dumps(params, sort_keys=True, separators=(',',':')))[:16]`. Skip if an `analysis_run` row exists with `(recording_id, analyzer, analyzer_version, params_hash)` and `status='ok'`, unless `--force`.

Failure isolation: any exception from `run` is caught per analyzer, written as `status='error'` with `error_code` from §10, and does **not** abort the track or the batch. Exit code becomes 2.

---

## 6. Analyzer specifications

### 6.1 `probe` v1.0.0
Read tags with `mutagen` (`easy=True` for artist/title), audio properties for format/bitrate. `content_hash = sha256(file_bytes).hexdigest()` computed streaming in 1 MiB chunks. If `content_hash` matches an existing track with a different path, insert the new path and emit warning `duplicate-audio`. Populate `track.duration_s` from `soundfile.info` (authoritative) and fall back to `mutagen` only if decode fails.

### 6.2 `tempo` v1.0.0
`beat_this` → beats, downbeats (seconds, float64, ascending). `bpm_raw = 60 / median(diff(beats))`.
**Octave folding, exact:** while `bpm_raw < 70: bpm_raw *= 2`; while `bpm_raw >= 190: bpm_raw /= 2`. `bpm` is the folded value; `bpm_raw` is retained.
`bpm_confidence = 1.0 - min(1.0, stdev(diff(beats)) / median(diff(beats)))`.
`beat_grid = {"first_downbeat_s": float, "bpm": float, "n_beats": int, "beats": [...], "downbeats": [...], "beats_per_bar": 4}`.
Availability: `beat_this` importable. If not, `availability.reason='not-installed'` and the whole track's `structure`, `cues`, `energy`, `chords` are skipped.

### 6.3 `chords` v1.0.0
`lv-chordia` on the full mix at 22050 Hz. Output `chords = [{"start": f, "end": f, "label": "C:maj", "root_pc": 0, "quality": "maj"}]`, sorted, gaps < 0.05 s merged, chords < 0.1 s dropped.
`chord_pace = len(chords) / n_bars` where `n_bars = floor((last_beat - first_downbeat) / (4 * 60 / bpm))`, computed from `beat_grid`. If `n_bars == 0`, `chord_pace = None` + warning `chord-pace-undef`.
Root/quality vocabulary: `maj, min, dim, aug, sus2, sus4, maj7, min7, dom7, hdim7, minmaj7, maj6, min6, 9, maj9, min9, 11, 13, other`. `other` never contributes to key scoring.

### 6.4 `key` v1.0.0 — two tiers

**Tier A `chord_profile`** (always available when `chords` is ok):
For each candidate key `k = (tonic_pc t, mode m ∈ {maj,min})`, scale = major pcs `{0,2,4,5,7,9,11}` or natural-minor pcs `{0,2,3,5,7,8,10}` transposed by `t`. Score:

```
score(k) = Σ_chords  duration_bars(c) × w(c, k)
w(c,k) = +1.0 if c.root_pc ∈ scale(k) else −1.0
       + 0.6 if c.root_pc == t
       + 0.3 if quality matches the expected function
         (maj: maj on degrees 1,4,5; min on 2,3,6 — min: min on 1,4,5; maj on 3,6,7)
       − 0.5 if quality == 'other'
score(k) += 1.5 if first_chord.root_pc == t
score(k) += 1.0 if last_chord.root_pc == t
```

Pick argmax; ties broken by the order `maj` before `min` at the same tonic. `key_confidence = 1 - (score_1 - score_2) / max(1e-6, score_1)` clipped to `[0,1]` where `score_1 ≥ score_2` are the top two.

**Tier B `chroma_profile`** (used to cross-check):
Beat-synchronous `librosa.feature.chroma_cqt` (12 bins, `hop_length=512`, `sr=22050`), averaged to one 12-vector; correlated (Pearson) against the Krumhansl–Kessler major/minor profiles and the Faraldo EDM profile; take the best of the two profile families.

**Fusion, exact:**
- A and B agree → `key` = that key, `confidence = 0.8`, `source = "key:1.0.0:chord_profile"`.
- Disagree → `key` = Tier A's answer, `confidence = 0.45`, `source = "key:1.0.0:chord_profile"`.
- `chords` unavailable → Tier B only, `confidence = 0.5`, `source = "key:1.0.0:chroma_profile"`.
- S-KEY accepted and model present → overrides both, `provenance='measured'`, `confidence` = model softmax of the winning class, `source="key:1.0.0:skey"`. Record the other two candidates in `output_json.key_candidates`.

`camelot` is computed from `key` by `djset/camelot.py` (§7) — never stored independently of it.

`primary_progression` = the most frequent 4-consecutive-chord root/quality cycle expressed as roman numerals relative to the chosen key, e.g. `"i–VI–III–VII"`. Requires `chords`; if absent, omit the attribute entirely (do not write `null`).

### 6.5 `structure` v1.0.0
`allin1` on the full mix. `sections = [{"start": f, "end": f, "label": "intro|verse|chorus|drop|breakdown|outro|inst|solo"}]`. Labels are `allin1`'s own vocabulary, lowercased, unmapped. Sections shorter than 2 bars are merged into the neighbour with the closest energy (if `energy` ran) or into the previous section.
Availability: `allin1` importable **and** `models/allin1` present. Its weights have no stated licence, so `models fetch` requires `--accept-licence` and prints `"no licence stated by the authors — personal use only"`.

### 6.6 `cues` v1.0.0
Grid: `downbeats` from `beat_grid`. `snap(t)` = the nearest downbeat within 0.25 s, else `t` unchanged.
Rules, in order:
1. `cue[0] = {"pos_s": downbeats[0], "kind": "load", "label": "first downbeat"}`.
2. For each section boundary after the first, `snap(boundary.start)`; label = `section.label`, `kind = "drop"` if the label is in `{drop, chorus}` and it differs from the previous section's label, else `"cue"`.
3. Drop any cue within 1 bar (4 × 60 / bpm seconds) of the previous cue.
4. Cap at 8 cues total; keep the first, then prioritise by `kind` order `drop > load > cue > outro`, then by position.
5. Always include the last section's start as `kind="outro"` if a slot remains.
Fallback when `structure` is absent: beat-synchronous novelty (`librosa.onset.onset_strength_multi` over chroma+MFCC, `librosa.segment.agglomerative`-free peak picking), peaks at least 8 bars apart, max 6, all `kind="cue"`, `confidence=0.35`.
Every cue carries `bar = round((pos_s - first_downbeat) / (4*60/bpm)) + 1`.

### 6.7 `energy` v1.0.0 — exact formula
Per track, on the mono 22050 Hz signal:

| Feature | Definition |
|---|---|
| `lufs` | `pyloudnorm.Meter(sr).integrated_loudness(x)` — ITU-R BS.1770-4 |
| `spectral_flux` | `mean_t( max(0, mean_f( log1p(abs(X_t)) − log1p(abs(X_{t−1})) ) ) )`, STFT `n_fft=2048, hop=512`, magnitude |
| `onset_density` | `len(librosa.onset.onset_detect(onset_envelope=..., units='time')) / duration_s` |
| `pulse_clarity` | max of `autocorr(onset_envelope)` normalised to `[0,1]`, over lags within ±5 % of one beat period |
| `hf_ratio` | `sum(abs(X)² for f ≥ 4000 Hz) / sum(abs(X)² all f)`, same STFT, averaged over frames |

All five are `measured`. Then, against `library_stats` over all tracks with all five features:

```
z_i = (x_i - μ_i) / max(σ_i, 1e-6)
E_raw = 0.30*z_lufs + 0.25*z_spectral_flux + 0.20*z_pulse_clarity
      + 0.15*z_onset_density + 0.10*z_hf_ratio
p = (#{E_raw_j <= E_raw} ) / n
energy = clamp(round(1 + 9*p), 1, 10)
```

Constants live in `ENERGY_WEIGHTS` in `djset/analyze/energy.py` and are part of `params`, so changing them invalidates the cache automatically. `energy` is `inferred`. If `n < 10`, write no `energy` attribute, emit `energy-insufficient-library`, and still write the five raw features.

`energy_profile` = the same five features computed on each section's samples (structure present) or on 30-second windows (absent), z-scored **within the track**, mapped to 1–10 by `1 + 9*percentile`, output as `[{"start": f, "end": f, "energy": int}]`.

---

## 7. `djset/camelot.py`

```python
def camelot(pitch_class: int, mode: str) -> str
def key_from_camelot(code: str) -> tuple[int, str]
def wheel_distance(a: str, b: str) -> int      # min circular number distance, 0..6
def transpose(code: str, semitones: int) -> str        # by pitch, NOT by wheel step
def wheel_step(code: str, positions: int) -> str       # by wheel number, NOT by pitch
```

**These are two different units and conflating them is the classic Camelot bug.** One wheel step is a
perfect fifth (+7 semitones). Therefore:

```
wheel_step(code, n) == transpose(code, (7 * n) % 12)
```

which yields the two lifts from the brief: `wheel_step(c, 2)` is **+2 semitones** (a whole step) and
`wheel_step(c, 7)` is **+1 semitone** (7 fifths = 49 semitones ≡ 1). Any code that calls
`transpose(code, 7)` intending a semitone lift is wrong — it returns a fifth.

- `n_B(pc) = ((7*pc + 8) % 12) or 12` → `f"{n}B"`.
- `n_A(pc) = n_B((pc + 3) % 12)` → `f"{n}A"`.
- `mode` must be `"major"` or `"minor"`; anything else raises `ValueError`.
- `transpose(code, n)` moves by `n` **semitones**: `transpose("8A", 7) == "9A"` (a fifth up), `transpose("8A", 1) == "3A"`.
- `wheel_step(code, n)` moves by `n` **wheel positions**: `wheel_step("8A", 7) == "3A"` (+1 semitone), `wheel_step("8A", 2) == "10A"` (+2 semitones), `wheel_step("8A", 1) == "9A"` (+7 semitones).
- `wheel_distance` is the circular number distance only; letter differences are not a distance.

---

## 8. Model fetch and licence gate — `djset/analyze/models.py`

```python
MODELS = {
  "skey":     {"repo": "deezer/skey", "path": "skey/models/skey.pt", "target": "models/skey.pt",
               "clause": "The MIT license does not apply to the model weights in skey.pt. "
                         "You may use the model weights only for non-commercial research purposes."},
  "allin1":   {"repo": "mir-aidj/all-in-one", "path": None, "target": "models/allin1",
               "clause": "No licence is stated by the authors for the model weights. Personal use only."},
}
```

- `djset models list` prints `model_id`, whether present, whether accepted, and the clause.
- `djset models fetch ID --accept-licence` prints the clause verbatim to stdout, requires the flag, downloads to `models/`, verifies a size > 0, and inserts `model_licence(model_id, clause, accepted_at, accepted_by=os.environ.get("USER","unknown"))`. Without the flag: exit 1, `code="licence-not-accepted"`, nothing downloaded.
- No adapter may download anything implicitly. Missing model → `Availability(ok=False, reason="model-missing")`.
- `models/` is gitignored. Nothing under `models/` may be committed, ever.

---

## 9. Error taxonomy — `djset/errors.py`

```python
class DjsetError(Exception):
    code: str = "internal"
    exit_code: int = 3
```

| Exception | `code` | exit | Behaviour |
|---|---|---|---|
| `UsageError` | `usage` | 1 | bad args |
| `DbNotFound` | `db-not-found` | 1 | print `run djset db init` |
| `TrackNotFound` | `track-not-found` | 1 | unknown id |
| `UnsupportedFormat` | `unsupported-format` | 2 | skip file, continue |
| `DecodeError` | `decode-error` | 2 | analyzer `status='error'` |
| `AudioTooLong` | `audio-too-long` | 2 | skip, warning |
| `ModelMissing` | `model-missing` | 2 | `skipped` |
| `LicenceNotAccepted` | `licence-not-accepted` | 1 | refuse, print clause |
| `UpstreamFailed` | `upstream-failed` | 2 | `skipped` |
| `SchemaVersionMismatch` | `schema-version` | 3 | abort |
| `RegistryError` | `registry` | 3 | abort at import |
| `InvalidProvenance` | `invalid-provenance` | 3 | abort, programmer error |
| `ProvenanceMismatch` | `provenance-mismatch` | 3 | abort, programmer error |
| `DbCorrupt` | `db-corrupt` | 3 | abort |
| `RecordingNotFound` | `recording-not-found` | 1 | unknown id |
| `IdentityAmbiguous` | `identity-ambiguous` | 2 | asset matches >1 recording above threshold; queue for confirmation |
| `AssetMismatch` | `asset-mismatch` | 3 | project references a hash the asset no longer has; refuse to render |
| `ProjectInvalid` | `project-invalid` | 1 | `.djsetproj` fails validation |
| `JobCancelled` | `job-cancelled` | 2 | cooperative cancel honoured |
| `RenderNonDeterministic` | `render-nondeterministic` | 3 | two renders of one project differ; a real bug, not a warning |

Every exception message must name the track id and the analyzer when it has them. No bare `except:` anywhere; `except Exception` only at the per-analyzer boundary and at `main()`.

---

## 10. The vertical slice — definition of done

**This replaces breadth-first build order.** The engine used to be built store → identify → analyze →
sequence → UI, which front-loads the parts we already know how to do and defers the parts we have
never done. The audio stack — timeline, scheduling, transition, render — is where the risk is, and a
CLI-only sequencer cannot reveal its problems. So the first deliverable is a **thin vertical slice
through the whole product**:

> import 20 real recordings → crude sequence → place them on a mix timeline → one beat-aligned
> overlapping transition → render a continuous mix → play it back

### 10.1 What "done" means, checkable line by line

The slice is done when all of these are true, each provable from the command line:

| # | Condition | How it is proven |
|---|---|---|
| 1 | 20 recordings imported, each with ≥1 asset, all identity links recorded as evidence | `djset recordings list --json` returns 20; every asset has ≥1 `identity_evidence` row |
| 2 | A set of 20 exists in a deliberate order | `djset set show SET_ID --json` |
| 3 | A mix project exists with a bar-accurate timeline | `djset project show PROJECT_ID --json` gives positions in bars and seconds that agree with the master tempo |
| 4 | **One transition is beat-aligned and overlapping** — the second track enters during the first | render, then verify by analysis: the overlap region contains energy from both recordings |
| 5 | A continuous mix renders to a single file | `djset render PROJECT_ID --out mix.wav --json` → `status: done` |
| 6 | The render is **repeatable**: same project, same settings → identical checksum | run it twice, compare `checksum` |
| 7 | The render is **measurably continuous**: no gap, no click at the seam, true peak under the ceiling | `djset render verify RENDER_ID --json` reports gap_ms, seam_click, true_peak_db, lufs |
| 8 | It plays back end to end | open the file in any player; state the observed duration and that the seam is inaudible |
| 9 | The project round-trips through `.djsetproj` | save, delete the DB, re-open, render again to the same checksum |
| 10 | The whole slice runs as **one job per expensive step**, each with progress and cancellation | `djset jobs list --json` shows the chain, all `done`, with `resource_json` populated |

### 10.2 What the slice must prove, and what it may NOT fake

- It must prove the **overlap is real audio from both tracks**, not a crossfade of two files placed
  end to end. Test: analyse the render's overlap window and require both recordings' spectral
  fingerprints to be present. A butt-join that merely sounds continuous fails.
- It must prove the **timeline is bar-locked**, not second-based. Test: change the master tempo by 2 %
  and require every transition's bar position to be unchanged while its second position moves.
- It must prove **repeatability** by checksum. A render that differs run to run is a bug even if it
  sounds fine.
- It must **not** claim transition quality. One beat-aligned overlap is the bar; whether it sounds
  good is a Phase 3 question answered by ears, and the report says so.

### 10.3 What the slice deliberately excludes

No stem separation, no structure detection, no section-level key, no energy scoring, no UI, no
mashup. Analysis in the slice is whatever the existing analyzers already give (tempo, key, chords,
cues). Every excluded item is additive afterwards because the schema and project format carry it.

### 10.4 Input requirement — the one thing that can block the slice

The slice needs **20 real recordings**, and this machine has no local library (Chris streams YouTube
Music; ~18 GB free). Synthetic fixtures cannot validate the audio stack, because the failure modes
we are hunting — drift, seam clicks, resampling artefacts, beat-grid mismatch on real material — only
appear on real audio.

Three acceptable ways to satisfy it, in preference order:

1. Chris points the tool at 20 files he owns.
2. Download 20 **CC-licensed** recordings (Free Music Archive, ccMixter, Internet Archive) into a
   gitignored `corpus/` directory, recording each licence in `corpus/LICENCES.md`. Downloaded, never
   committed, never redistributed — same rule as model weights.
3. If neither is possible, the slice runs on fewer recordings and the report says **how many and
   why**, rather than presenting a 6-track run as if it were 20.

Option 3 is a degraded slice, and the report must label it as such. What is forbidden is running the
slice on synthesised fixtures and describing it as validation.

---

## 10.5 Benchmark harness (retained; still BLOCKED on a labelled corpus)

### 10.6 Manifest — CSV, header required

```
path,key_true,camelot_true,bpm_true,energy_true,source,notes
```
`key_true` uses `"A minor"` / `"C major"`; `camelot_true` is optional if `key_true` is present; `energy_true` optional (integer 1–10). `source` is free text (e.g. `beatport`, `manual`, `mixedinkey`). Rows with a missing file are counted `missing`, not failed.

### 10.7 Metrics — `djset/bench/report.py`

- **Key exact** = `%` of rows where detected `(pc, mode)` equals truth.
- **MIREX weighted** = mean of: 1.0 exact, 0.5 perfect fifth (tonic ±7 pc, same mode), 0.3 relative major/minor (same tonic pc, different mode), 0.2 parallel (tonic ±3 or ±4 pc with the other mode's relationship as defined by the standard MIREX mapping), 0 otherwise.
- **BPM**: `within2pct` = `%` with `|bpm − truth| / truth ≤ 0.02`; `octave_errors` = count where `bpm / truth` is within 2 % of 2.0 or 0.5.
- **Energy**: Spearman ρ against `energy_true` over rows that have it.
- **Cues**: `%` of cues landing on a downbeat within 50 ms; mean cue count.

Output JSON: `{"manifest":"...","n":20,"key":{"exact":0.75,"mirex":0.82},"bpm":{"within2pct":0.90,"octave_errors":1},"energy":{"spearman":0.64},"cues":{"on_downbeat":1.0,"mean_count":5.2},"rows":[...]}` plus a markdown table to stdout.

### 10.8 Sign-off thresholds

| Metric | Threshold |
|---|---|
| Key exact | ≥ 0.70 |
| Key MIREX weighted | ≥ 0.80 |
| BPM within 2 % | ≥ 0.90 |
| BPM octave errors | ≤ 1 in 20 |
| Cues on a downbeat within 50 ms | 1.00 |
| Cue count | 1 ≤ n ≤ 8 for every track |
| Determinism | two runs of the same file produce byte-identical `output_json` |

If key exact lands between 0.60 and 0.70, the result stands but `docs/energy.md`-style disclosure goes in the README and S-KEY becomes the recommended tier. Below 0.60, stop and report — do not tune weights to pass.

---

## 11. Tests

### 11.0 Fixtures
`tests/fixtures/` holds five files, all CC0 or generated: `tone_a_major_120.wav`, `tone_c_minor_128.mp3`, `tone_a_minor_128.ogg`, `silence_2s.wav`, `short_1s.wav`. Generated fixtures are produced by `tests/conftest.py` with `soundfile` if absent. No copyrighted audio, ever.

### 11.1 Unit

| # | Test | Assertion |
|---|---|---|
| 1 | `test_provenance_rejects_unknown` | inserting `provenance='estimated'` raises `InvalidProvenance` |
| 2 | `test_provenance_inferred_cannot_cite_model` | `source='skey:1.0.0'` with `inferred` raises `ProvenanceMismatch` |
| 3 | `test_camelot_major` | `camelot(0,'major')=='8B'`, `(7,'major')=='9B'`, `(11,'major')=='1B'` |
| 4 | `test_camelot_minor` | `camelot(9,'minor')=='8A'`, `(4,'minor')=='9A'`, `(1,'minor')=='12A'` |
| 5 | `test_camelot_roundtrip` | `key_from_camelot(camelot(pc,m)) == (pc,m)` for all 24 |
| 6 | `test_camelot_two_units` | `wheel_step('8A',7)=='3A'` (+1 st), `wheel_step('8A',2)=='10A'` (+2 st), `transpose('8A',7)=='9A'` (fifth), and `wheel_step(c,n)==transpose(c,(7*n)%12)` for all 24 codes × n∈0..11 |
| 7 | `test_wheel_distance` | `wheel_distance('8A','9A')==1`, `('1A','12A')==1`, `('8A','2A')==6` |
| 8 | `test_bpm_octave_fold` | 64→128, 174→174, 200→100, 69.9→139.8 |
| 9 | `test_energy_n_below_ten` | 3-track library → no `energy` attr, warning emitted, raw features still written |
| 10 | `test_energy_monotonic_loudness` | two synthetic files differing only by +6 dB → higher `energy` |
| 11 | `test_energy_bounds` | across a 30-file synthetic library every `energy ∈ [1,10]` |
| 12 | `test_chord_derived_key_tonic` | chords `C,F,G,C` all `maj` → key `C major` |
| 13 | `test_chord_derived_key_minor` | chords `A,D,E,A` with `A,D,E` minor/maj/maj → `A minor` |
| 14 | `test_key_disagreement_lowers_confidence` | forced Tier A/B disagreement → confidence `0.45` |
| 15 | `test_cue_snapping` | cue at 1.37 s, downbeat at 1.40 s → 1.40 |
| 16 | `test_cue_bar_numbering` | cue at first downbeat → `bar == 1` |
| 17 | `test_cue_cap` | 12 boundaries → exactly 8 cues, first is `load` |
| 18 | `test_content_hash_deterministic` | same file twice → same hash; 1-byte change → different |
| 19 | `test_params_hash_changes_with_weights` | mutating `ENERGY_WEIGHTS` changes `params_hash` |
| 20 | `test_schema_version_mismatch` | `schema_version='3'` → `SchemaVersionMismatch`, exit 3 |
| 21 | `test_registry_order_valid` | every `requires`/`prefers` name precedes its consumer |
| 22 | `test_no_ui_imports` | importing `djset` loads no `app`/`tkinter`/`PySide`/`PyQt`/`webview`/`flask` in `sys.modules` |
| 23 | `test_json_envelope_shape` | every command with `--json` emits `ok,command,cli_version,schema_version,data,warnings,errors` |

### 11.2 Integration

| # | Test | Assertion |
|---|---|---|
| 24 | `test_db_init_creates_schema` | `db init` → all 18 tables present, `schema_version='2'` |
| 25 | `test_scan_three_formats` | fixture dir → 3 tracks, `format` correct per file |
| 26 | `test_scan_ignores_unsupported` | `.txt` ignored, `unsupported == 1`, no track row |
| 27 | `test_scan_idempotent` | second scan → `added == 0` |
| 28 | `test_scan_detects_mtime_change` | touch file → `updated == 1`, attributes kept |
| 29 | `test_analyze_writes_all_attrs_with_provenance` | every name in §3.3 present with an allowed provenance |
| 30 | `test_analyze_cached_second_run` | second run adds 0 `analysis_run` rows |
| 31 | `test_analyze_force_reruns` | `--force` adds rows for every analyzer |
| 32 | `test_upstream_failed_skips_dependent` | tempo raises → `chords/structure/cues/energy` are `skipped`, `error_code='upstream-failed'`, key still runs |
| 33 | `test_analyzer_error_isolated` | chords raises → track `status='ok'`, exit code 2 |
| 34 | `test_licence_gate_refuses` | `models fetch skey` without `--accept-licence` → exit 1, `models/` empty |
| 35 | `test_licence_gate_records` | with flag → row in `model_licence`, clause verbatim |
| 36 | `test_skey_not_default` | key `source` ends in `chord_profile` or `chroma_profile` unless S-KEY accepted |
| 37 | `test_show_json_roundtrip` | `show --json` attrs match the DB rows exactly |
| 38 | `test_determinism` | analyze same track twice with `--force` → identical `output_json` |
| 39 | `test_bench_report_fixture` | 5-row manifest → JSON with all metric keys, `n=5` |

### 11.3 Acceptance (skipped unless `DJSET_BENCH=1`)

| # | Test | Assertion |
|---|---|---|
| 40 | `test_acceptance_20_track` | 20 hand-labelled real files: every §10.3 threshold met; report written to `bench/latest.json` |

---

## 12. Definition of done

Two separate gates now. The **slice gate** is what makes this phase finished; the **analysis gate** is
retained from the original spec and is what makes the numbers trustworthy.

### 12.1 Slice gate — Phase 1 is done when

All of §10.1 passes on the target host with real output pasted into the report:

```
djset db init
djset db migrate --check                       # v1 DBs import cleanly, or exit 3
djset scan corpus/ --json                      # ≥20 recordings, real audio
djset identify --all --json                    # every asset has ≥1 evidence row
djset analyze --all --json
djset set create "slice" --json
djset set add SET_ID <20 recording ids> --json
djset project new --from-set SET_ID "slice mix" --json
djset project transition PROJECT_ID --at 0 --kind beat_blend --bars 16 --json
djset render PROJECT_ID --out mix.wav --json   # twice, checksums identical
djset render verify RENDER_ID --json           # gap_ms, seam_click, true_peak, lufs
djset project save PROJECT_ID slice.djsetproj --json
djset jobs list --json                         # every job done, resource_json populated
```

And, checked by inspection rather than exit code:

- the rendered mix plays end to end, and the seam is inaudible;
- the overlap window demonstrably contains both recordings' audio (§10.2);
- re-rendering after a 2 % master-tempo change moves every transition in seconds but not in bars.

### 12.2 Analysis gate — unchanged, and still BLOCKED

The original §10.8 thresholds stand, but they cannot be met without a labelled corpus of real
recordings, and there is none on this machine. **The report must state BLOCKED and the reason.** A
fabricated accuracy figure remains the single worst outcome of this project.

### 12.3 Hygiene, non-negotiable

```
grep -rn "madmom\|essentia" djset/          → nothing
git ls-files | grep -E "\.(wav|mp3|flac|m4a|ogg)$"  → nothing
git ls-files | grep "^models/"              → nothing
pip install -e . && python -c "import djset"  → works with no analysis extras
```

---

## 13. Open items this spec deliberately does not resolve

None block implementation. Listed so the implementer does not invent answers:

1. **Key accuracy of Tier A is unmeasured.** Threshold §10.3 is the gate. If it fails, S-KEY becomes the recommended tier and the README says so — that is a documented outcome, not a failure.
2. **`allin1` weights licence is unstated** and its model card is unreadable from this host (HF returns 401). Structure is optional; `cues` has a fallback.
3. **`energy` weights are a starting point**, not a validated model. They are versioned constants; changing them is a cache invalidation, not a rewrite.
4. **`bitrate_kbps` may be `None`** for VBR and lossless; nothing depends on it.
