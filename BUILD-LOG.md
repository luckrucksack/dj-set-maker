# Build log — what exists as of the halt (2026-12-07)

agy is halted. This records what was built, what was independently verified, and what the scope
change invalidates, so nothing is lost and nothing is silently reused.

Commits: `3d9fdaf` (initial core), `dc15a45` (decode + silence fixes), `3f071bb` (plan corrections).
78 files tracked. Zero audio, zero weights.

## Modules built, in the order they were built

| # | Module | Files | Verified how |
|---|---|---|---|
| M1 | Foundation | `djset/{__init__,__main__,types,errors,config,logging,camelot}.py` | 13/13 Camelot truth checks, 24×12 wheel invariant, 24-key roundtrip, `ValueError` on bad mode |
| M2 | Store | `djset/store/{__init__.py,schema.sql,db.py,queries.py}` | idempotent insert, `provenance-mismatch` / `invalid-provenance` raised, cache hit/miss, cue replace, stats, licence acceptance row, schema-mismatch exit 3 |
| M3 | Ingest | `djset/ingest/{__init__,probe,scan}.py` | 7 files added, 1 unsupported, re-scan idempotent, mtime-change detected, durations exact to the constructed truth |
| M4 | Registry + tempo | `djset/analyze/{registry,tempo}.py` | 128 BPM track → 130.43 via beat_this, 129.20 via librosa; both inside 2 % |
| M5 | Chords + key | `djset/analyze/{chords,key}.py` | `A:min F:maj C:maj G:maj` recovered exactly at 2.000 s; key 3/3 exact, Camelot 3/3 |
| M6 | Licence gate, structure, cues | `djset/analyze/{models,structure,cues}.py` | structure correctly unavailable; cues snap to downbeats |
| M7 | Energy | `djset/analyze/energy.py` | five features finite on real fixtures, weights sum 1.0, silence guarded |
| M8 | Executor + CLI | `djset/analyze/executor.py`, `djset/cli.py` | real end-to-end run, dependency propagation on error, exit codes |
| M9 | Bench | `djset/bench/{__init__,manifest,run,report}.py`, `bench/manifest.csv` | n=7, key 3/3 over 3 labelled rows, bpm 6/6 over 6, denominators exclude nulls |
| M10 | Tests | `tests/` (54 tests) | 53 passed, 1 skipped, exit 0 |

## Test result at the halt

```
$ .venv/bin/python -m pytest tests -q
53 passed, 1 skipped in 39.26s
$ DJSET_BENCH=1 .venv/bin/python -m pytest tests/acceptance -q
1 passed in 18.28s
```

## Measured environment

- torch 2.15.0, 615 MB, MPS available. `.venv` 986 MB total. `beat_this` and `lv_chordia` both run.
- `allin1` deliberately not installed (weights have no stated licence). `structure` reports
  `not-installed`; the cue fallback path is the one that is proven.

## What the scope change INVALIDATES

- **`track` table, `track_key`, and `sha1(norm_artist+norm_title)`.** Replaced by Recording / Asset /
  Release. Every query that assumes one row per file is affected: `scan.py` (one row per path),
  `queries.find_by_path`, `queries.insert_track`, `bench/run.py` (manifest path → track), and the
  `cue` table's FK.
- **`track_attribute`.** Its shape (one row per name, overwritten on re-analysis) cannot retain
  competing evidence or separate measurement from verification. Needs supersession links and more
  columns.
- **`analysis_run` as the only job concept.** It records a completed analyzer run, not a managed job
  with progress, cancellation and restart survival.
- **The build order.** Store → identify → analyze → sequence is now the wrong order.

## What SURVIVES unchanged and must not be rebuilt

- `djset/camelot.py` — arithmetic verified by execution, including the 24×12 invariant.
- `djset/analyze/base.py` (Analyzer, Availability, params_hash) and `registry.py` load order.
- All six analyzers as *algorithms*: tempo, chords, key, structure, cues, energy. Their outputs are
  richer than the schema currently stores, which is why §6 needs new attribute names, not new maths.
- `djset/analyze/models.py` licence gate — clause printing, acceptance recording, fetch-only.
- `djset/errors.py` taxonomy, `djset/config.py`, `djset/logging.py`.
- The CLI JSON envelope and exit codes (the *commands* change; the envelope does not).
- `AnalysisContext.load` decode chain: soundfile → audioread → ffmpeg subprocess.
- The test fixtures and `tests/make_fixtures.py` — synthesised, truth known by construction.
- Every licence finding. Nothing in this critique touches weights licensing.

## Migration note

No user data exists yet — the DBs created during the build were throwaway (`/tmp/v.db`, `/tmp/b2.db`).
So the "migration" is a schema replacement plus a one-way importer for any DB a user may already have
made. That importer is cheap to write *now* and impossible to write later, so §3.4 specifies it.
