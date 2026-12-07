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

## Wired (commit `4afc9bd`)

The v2 model is no longer a spec artifact. `schema.sql` **is** v2; `db.py` loads it at version 2 and
carries `migrate_v1_to_v2()`; `queries.py` reads through `v_attribute_resolved` and writes one
attribute row per observation; `djset db migrate [--check]` converts a v1 database in one transaction,
renaming the old tables to `legacy_*` rather than dropping them.

Verified by execution, not assertion: **81 passed, 1 skipped** (53 original + 11 schema + 9 migration +
8 asset-swap). An mp3→flac swap keeps the recording id, all 21 attributes, the key (A minor) and the
cue at 2.0 s, and the deleted path stops resolving.

## Migration note

No user data exists yet — the DBs created during the build were throwaway (`/tmp/v.db`, `/tmp/b2.db`).
So the "migration" is a schema replacement plus a one-way importer for any DB a user may already have
made. That importer is cheap to write *now* and impossible to write later, so §3.4 specifies it.

## Post-analysis stack (uncommitted -> this commit)

Timeline, keylock, DSP, transitions, sequencer, project, renderer and export all land together
because none of them is useful alone: a renderer with no timeline is a mixer, a sequencer with no
renderer is a suggestion.

What was measured, not asserted:

- **Preview == final.** The one-conductor rule is now true at sample level. The divergence was not
  the stretcher and not the limiter: `apply_eq`/`apply_lowpass` wrote into `empty_like` while their
  block grid was anchored to the *timeline*, so the first block could start before the buffer and
  leave the head of every chunk unwritten. `zeros_like` plus a block loop that begins one block
  early fixed it, and `t0` became an integer sample count so window and full renders agree exactly.
  Three window renders now hash identically and window-vs-full is 0.0 on transition-free spans.
- **The click test was measuring the library, not the renderer.** `tests/mixlib.py` declared 130.4
  BPM for fixtures that measure 128.00 by onset period. The beat grid was seeded at 130.4, so every
  click landed 2.4 BPM off the grid the renderer was asked to honour. Corrected table, and the
  onset detector now measures a signed offset from the nearest grid beat instead of a raw
  threshold.
- **Strength is a power warp, not an S-curve blend.** A symmetric S-curve moved the 25 % point by
  0.0365, which is not audible as "a lighter touch"; `xs ** (1 + 1.5(1-s))` holds the outgoing
  track's level longer and swaps later and faster.
- **Transition curves are endpoint-inclusive.** With `endpoint=False` the last sample still carried
  ~1.6 % of the outgoing track, a -36 dB step at the end of every placement.
- **True peak is measured, not assumed.** `true_peak_db()` oversamples 4x in blocks (ITU-R
  BS.1770-4 style); the limiter previously reported `max(abs(x))` and called it true peak, which
  cannot see the inter-sample overs it claims to measure. LUFS is pyloudnorm's gated BS.1770-4
  integration, not RMS.
- **Tempo ramps have a shape.** `TempoSegment.shape` is `linear` (closed form, unchanged) or
  `s_curve` (smoothstep, integral by a 2049-node trapezoid table cached per ramp) because a linear
  tempo change has a corner at both ends and an S-curve does not.
- **Export is real.** WAV 16/24/32f, AIFF, FLAC, MP3 320, cue sheet and chapter list, all exercised
  by tests that read the written files back. TPDF dither at 16-bit only, seeded from the project
  id so the same project exports byte-identically; FLAC at 24-bit round-trips bit-exact against the
  master.

## Real-audio defects (post-fixture)

The fixtures were all WAV, all beat-matched and all shorter than one beat grid's tail, so
they passed while the product failed on real files. Two Apple previews — Blue Oyster Cult
"Black Blade" (81 BPM) and Dandy Warhols "Bohemian Like You" (130 BPM) — surfaced six:

| # | Defect | Fix | Proof |
|---|--------|-----|-------|
| 1 | renderer could not open `.m4a` (libsndfile only) | one decoder, `djset/decode.py`, used by ingest, analysis and render | `.m4a` decodes to `(1323000, 2)` |
| 2 | beat_this/lv_chordia take a path; on m4a they threw and the key fell back to a different tier: **B major** vs the correct **B minor** | `readable_path()` re-encodes for path-taking models; a model that cannot read the input now raises instead of substituting | m4a and wav both resolve to `10A B minor` |
| 3 | `SequenceError` was a bare `ValueError` and escaped as a traceback | `SequenceError(DjsetError, ValueError)`, exit 1, clean envelope | `djset sequence` → `{"ok": false, "code": "sequence"}`, exit 1 |
| 4 | no way to express a tempo change: 81→130 BPM meant refusing or +823 cents | pairs past the sync limit become a **cut** — no overlap, no ramp, nothing repitched; `--allow-tempo-jump` | transitions `kind="cut"`, `tempo_ratio=1.0`, tempo map steps |
| 5 | `--keylock stretch` left 360 ms of silence at the tail | the beat grid ran 405 ms past the audio; placements now truncate to the file | 59.324 s and 0 silent frames in both modes, was 59.960 s with 0.360 s dead |
| 6 | a re-run's answer never retired an older tier's: confidence 0.5 (stale chroma) beat 0.45 (fresh chord) | supersede is scoped to the analyzer, not the exact source string | library resolves to `10A B minor` after `analyze --force` |

Measured on the real pair: repitch and stretch renders are the same length (59.324 s),
0 silent 10 ms frames, peak 0.8913 in both. 189 tests, 1 skipped.
