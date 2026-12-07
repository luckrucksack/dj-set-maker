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

### 3.1 Schema — `djset/store/schema.sql` (verbatim)

```sql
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
```

`schema_meta` must contain `('schema_version','1')` after init. A DB whose `schema_version` is not `1` must fail with `SchemaVersionMismatch` and exit 3 — no migration this phase.

### 3.2 Python types — `djset/types.py`

```python
from __future__ import annotations
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Any, Mapping
import numpy as np

class Provenance(str, Enum):
    MEASURED = "measured"   # a model or DSP routine computed this value from the audio
    LOOKUP   = "lookup"     # came from an external database or existing file tag
    INFERRED = "inferred"   # derived by our own arithmetic from other attributes

@dataclass(slots=True)
class Track:
    track_id: str
    path: Path
    content_hash: str | None = None
    format: str | None = None
    duration_s: float | None = None
    sample_rate: int | None = None
    channels: int | None = None
    bitrate_kbps: int | None = None
    size_bytes: int | None = None
    mtime_ns: int | None = None
    added_at: str = ""
    updated_at: str = ""

@dataclass(slots=True)
class Attribute:
    name: str
    value: Any
    provenance: Provenance
    source: str                  # "<analyzer>:<version>[:<strategy>]"
    confidence: float | None = None
    run_id: str | None = None

@dataclass(slots=True)
class AnalysisContext:
    track: Track
    audio_path: Path
    cfg: "Config"
    upstream: dict[str, dict] = field(default_factory=dict)
    _cache: dict[tuple[int, bool], tuple[np.ndarray, int]] = field(default_factory=dict)

    def load(self, sr: int = 22050, mono: bool = True) -> tuple[np.ndarray, int]: ...
```

`AnalysisContext.load` decodes with `soundfile` (fallback `audioread` only if `soundfile` raises `LibsndfileError`), resamples with `librosa.resample(res_type="soxr_hq")`, caches by `(sr, mono)`, and returns `(samples: float32 in [-1,1], sr)`. Memory guard: if `duration_s * sr * 4 > 1_500_000_000`, raise `AudioTooLong` before decoding.

### 3.3 Provenance discipline — `docs/provenance.md` (verbatim)

| Attribute | Allowed provenance | Source format | Never |
|---|---|---|---|
| `duration_s`, `sample_rate`, `channels`, `format` | `measured` | `probe:1.0.0` | — |
| `bpm`, `bpm_raw` | `measured` | `tempo:1.0.0` | `inferred` |
| `beat_grid` | `measured` | `tempo:1.0.0` | — |
| `chords` | `measured` | `chords:1.0.0` | — |
| `key`, `camelot`, `key_confidence` | `measured` if a key model produced it; `inferred` if derived from chords/chroma | `key:1.0.0:skey` / `key:1.0.0:chord_profile` | `lookup` unless it came from a tag |
| `key_from_tag` | `lookup` | `tag:mutagen` | — |
| `primary_progression` | `inferred` | `key:1.0.0` | `measured` |
| `chord_pace` | `inferred` | `chords:1.0.0` | `measured` |
| `sections` | `measured` | `structure:1.0.0` | — |
| `cues` | `inferred` | `cues:1.0.0` | `measured` |
| `lufs`, `spectral_flux`, `pulse_clarity`, `onset_density`, `hf_ratio` | `measured` | `energy:1.0.0` | — |
| `energy`, `energy_profile` | `inferred` | `energy:1.0.0` | `measured` |

Two rules the store enforces, not the caller:
1. `provenance` is a closed enum; anything else is a `CHECK` violation and raises `InvalidProvenance`.
2. If `provenance == "inferred"`, `source` must **not** contain `skey`, `beat_this`, `chordia` or `allin1` — those are measurement models. Violation raises `ProvenanceMismatch`.

**Vocabulary** (exactly these `name` values; no others may be written):
`duration_s`, `sample_rate`, `channels`, `format`, `bpm`, `bpm_raw`, `bpm_confidence`, `beat_grid`, `chords`, `chord_pace`, `key`, `camelot`, `key_confidence`, `key_from_tag`, `primary_progression`, `sections`, `cues`, `lufs`, `spectral_flux`, `pulse_clarity`, `onset_density`, `hf_ratio`, `energy`, `energy_profile`.

---

## 4. CLI contract — `djset/cli.py`

Use `argparse` (stdlib). Every subcommand accepts `--json`. All output goes to **stdout**; logs and diagnostics go to **stderr**.

```
djset --version
djset db init [--db PATH]
djset db info [--json]
djset scan PATH [PATH ...] [--no-recursive] [--json]
djset analyze [--all | TRACK_ID ...] [--analyzer NAME ...] [--force] [--json]
djset show TRACK_ID [--json]
djset models list [--json]
djset models fetch MODEL_ID --accept-licence [--json]
djset bench run --manifest PATH [--json]
djset bench report RUN_ID [--json]
```

Default DB path: `${DJSET_DB:-$XDG_DATA_HOME/djset/library.db}`, defaulting to `~/.local/share/djset/library.db`. Create parent dirs on `db init`; every other command fails with exit 1 if the DB is missing.

### 4.1 JSON envelope — every `--json` response

```json
{
  "ok": true,
  "command": "analyze",
  "cli_version": "0.1.0",
  "schema_version": 1,
  "data": {},
  "warnings": [{"code": "energy-insufficient-library", "message": "n=3 < 10", "track_id": null}],
  "errors": []
}
```

On failure `ok` is `false`, `data` is `null`, and `errors` carries `[{"code","message","track_id","analyzer"}]`. Human mode prints one line per track: `OK    <track_id[:8]>  <artist> - <title>  key=8A bpm=128.0 energy=6 cues=4`.

### 4.2 Exit codes

| Code | Meaning |
|---|---|
| 0 | all requested work succeeded |
| 1 | usage/config/input error — nothing was attempted |
| 2 | partial — at least one track or analyzer failed, others succeeded |
| 3 | fatal — DB corrupt, schema mismatch, disk full, adapter import crash |

### 4.3 `data` payloads

- `db info` → `{"schema_version":1,"path":"...","tracks":42,"runs":310,"attrs":980,"models":[{"model_id":"skey","accepted":false}]}`
- `scan` → `{"added":12,"updated":0,"skipped":3,"unsupported":2,"tracks":[{"track_id":"...","path":"...","status":"added"}]}`
- `analyze` → `{"tracks":[{"track_id":"...","status":"ok","analyzers":{"tempo":"ok","chords":"ok","key":"ok","energy":"ok","structure":"skipped","cues":"ok"},"attrs":{...}}],"counts":{"ok":12,"error":0,"skipped":1}}`
- `show` → the full attribute map with provenance: `{"track_id":"...","path":"...","attrs":{"key":{"value":"A","provenance":"inferred","source":"key:1.0.0:chord_profile","confidence":0.8}, ...},"cues":[...]}`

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

Caching: `params_hash = sha256(json.dumps(params, sort_keys=True, separators=(',',':')))[:16]`. Skip if an `analysis_run` row exists with `(track_id, analyzer, analyzer_version, params_hash)` and `status='ok'`, unless `--force`.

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

Every exception message must name the track id and the analyzer when it has them. No bare `except:` anywhere; `except Exception` only at the per-analyzer boundary and at `main()`.

---

## 10. Benchmark harness

### 10.1 Manifest — CSV, header required

```
path,key_true,camelot_true,bpm_true,energy_true,source,notes
```
`key_true` uses `"A minor"` / `"C major"`; `camelot_true` is optional if `key_true` is present; `energy_true` optional (integer 1–10). `source` is free text (e.g. `beatport`, `manual`, `mixedinkey`). Rows with a missing file are counted `missing`, not failed.

### 10.2 Metrics — `djset/bench/report.py`

- **Key exact** = `%` of rows where detected `(pc, mode)` equals truth.
- **MIREX weighted** = mean of: 1.0 exact, 0.5 perfect fifth (tonic ±7 pc, same mode), 0.3 relative major/minor (same tonic pc, different mode), 0.2 parallel (tonic ±3 or ±4 pc with the other mode's relationship as defined by the standard MIREX mapping), 0 otherwise.
- **BPM**: `within2pct` = `%` with `|bpm − truth| / truth ≤ 0.02`; `octave_errors` = count where `bpm / truth` is within 2 % of 2.0 or 0.5.
- **Energy**: Spearman ρ against `energy_true` over rows that have it.
- **Cues**: `%` of cues landing on a downbeat within 50 ms; mean cue count.

Output JSON: `{"manifest":"...","n":20,"key":{"exact":0.75,"mirex":0.82},"bpm":{"within2pct":0.90,"octave_errors":1},"energy":{"spearman":0.64},"cues":{"on_downbeat":1.0,"mean_count":5.2},"rows":[...]}` plus a markdown table to stdout.

### 10.3 Sign-off thresholds (Phase 1 is not done below these)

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
| 20 | `test_schema_version_mismatch` | `schema_version='2'` → `SchemaVersionMismatch`, exit 3 |
| 21 | `test_registry_order_valid` | every `requires`/`prefers` name precedes its consumer |
| 22 | `test_no_ui_imports` | importing `djset` loads no `app`/`tkinter`/`PySide`/`PyQt`/`webview`/`flask` in `sys.modules` |
| 23 | `test_json_envelope_shape` | every command with `--json` emits `ok,command,cli_version,schema_version,data,warnings,errors` |

### 11.2 Integration

| # | Test | Assertion |
|---|---|---|
| 24 | `test_db_init_creates_schema` | `db init` → all tables present, `schema_version='1'` |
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

All of the following must pass on the target host, in this order, with real output:

```
python -m djset db init
python -m djset scan tests/fixtures --json
python -m djset analyze --all --json
python -m djset show <track_id> --json
python -m djset models list --json
python -m pytest tests -q
DJSET_BENCH=1 python -m pytest tests/acceptance -q
python -m djset bench run --manifest bench/manifest.csv --json
```

Plus: `pip install -e .` works with **no** analysis extras (scan and db only), and `grep -rn "madmom\|essentia" djset/` returns nothing.

---

## 13. Open items this spec deliberately does not resolve

None block implementation. Listed so the implementer does not invent answers:

1. **Key accuracy of Tier A is unmeasured.** Threshold §10.3 is the gate. If it fails, S-KEY becomes the recommended tier and the README says so — that is a documented outcome, not a failure.
2. **`allin1` weights licence is unstated** and its model card is unreadable from this host (HF returns 401). Structure is optional; `cues` has a fallback.
3. **`energy` weights are a starting point**, not a validated model. They are versioned constants; changing them is a cache invalidation, not a rewrite.
4. **`bitrate_kbps` may be `None`** for VBR and lossless; nothing depends on it.
