# djset — architecture brief for external review

Paste this whole document into another model and ask for a critique. It is written to be read
cold, by something with no context — but the code is public, so check it rather than believing
this document:

    https://github.com/luckrucksack/dj-set-maker          # MIT
    git clone https://github.com/luckrucksack/dj-set-maker && cd dj-set-maker
    python3 -m venv .venv && .venv/bin/pip install -e . && .venv/bin/python -m pytest tests -q

Every number in §3 is checkable with those four lines. If a claim here disagrees with the repo,
the repo is right and this document is the bug.

---

## 1. What it is

A **recorded-mix production studio**, not a live DJ tool. You sequence a set from a music
library, shape each transition, and render one continuous mix file. A second mode (mashup)
builds a new recording from separated stems.

Two products, one engine:

* **set maker** — sequence → transition → render a continuous mix.
* **mashup** — pick two tracks, separate, align, restructure, render.

Both share one mastering pipeline, one loudness/true-peak meter, and one store. That sharing is
a rule, not a convenience: three different agents had independently shipped three different
loudness meters, and a render would report numbers from a meter the other product didn't use.

The user is one person — an experienced DJ — with a collection that no longer exists as files.
All that survives is ~44k Last.fm scrobbles, and the only source audio available is **30-second
previews from Apple's iTunes Search CDN** (`djset/library/itunes.py`). That is a deliberate
compromise, not a preference: the endpoint is keyless, so the acquisition list becomes audio
without waiting on an API application, and 30 seconds is the licence ceiling on what may be
downloaded at all. That constraint is the biggest architectural driver — you cannot build a
20-minute mix out of 30-second fragments by concatenation, so the *arranger* (phrase matching,
loop mining, transition construction) is the main event and rendering is the easy part.

## 2. Hard constraints

These shaped the design and are not negotiable:

* **MIT-compatible imports only.** Every package imported into tree code must be permissive
  (BSD/ISC/MIT). GPL-3 (`pedalboard`), AGPL-3 (`essentia`), GPL-2 (`pyrubberband`) are rejected
  as *imports*. They may be invoked as subprocesses (`ffmpeg`, `ffprobe`, `fpcalc`,
  `rubberband`). Model weights are judged separately from code and must be commercially usable.
* **No Apple as a backend.** No Music.app, no AppleScript, no Apple Music API, no Apple library
  management: the tool never reads, indexes, or drives an Apple music library. The one Apple
  contact is the 30-second preview CDN above, and that is the *source ceiling* — a licence
  compromise the user made knowingly, not a statement that Apple is a supported backend.
  YouTube Music is the intended streaming backend; that is a rule the code has not yet
  implemented, and this document should not be read as claiming otherwise.
* **Source audio is never modified.** Every operation is non-destructive.
* **No fabricated results.** If a benchmark has no corpus, it reports blocked. Invented
  accuracy numbers are a firing offence.
* **Personal data never enters the repo.** The store, the taste ledger and the listening set
  live under `~/.local/share/djset/`.

## 3. Shape and size

~30k lines of Python in 16 subpackages, 777 tests collected (776 passing, 1 skipped), MIT, no
network at runtime except opt-in enrichment.

```
djset/analyze/    key, tempo, energy, chords, cues, structure, executor   (12 files)
djset/library/    scan, identify, enrich, dedupe, place, acquire, lastfm   (24)
djset/surgery/    stem separation post-processing: bleed, gate, wiener     (10)
djset/mashup/     separation, phrase alignment, ratio planning, build       (8)
djset/mix/        project, timeline, transition, dsp, keylock, export       (9)
djset/effects/    the DSP rack: 11 modules, chains, flavors, master bus     (7)
djset/loops/      loop/break finding and scoring                            (7)
djset/taste/      the verdict ledger and what it teaches the ranker         (5)
djset/store/      schema, db, queries
djset/mcp/        the one engine surface + an MCP server binding it
djset/render/     the single mastering/metering pipeline shared by both products
djset/core/       camelot, ratios, units, labels
djset/ingest/     probe, scan
djset/bench/      manifest, run, report
djset/cli.py      the command line entry point (14 command groups)
```

Runtime deps: `numpy`, `scipy`, `librosa`, `soundfile`, `pyloudnorm`. Optional extras add
`torch`, `beat-this`, `allin1` for neural tempo/structure.

## 4. The data model, which is the centre of the design

`Recording` / `Asset` / `Release` are distinct. A file hash identifies the **Asset**; a
Chromaprint identifies the **Recording** (so a 96 kbps re-encode is the same recording as the
FLAC, and dedupe is by fingerprint, not by filename).

Everything the system knows is an **observation**, not a fact:

```sql
attribute(
  attr_id, recording_id, asset_id,
  name,                       -- 'bpm', 'key', 'energy', 'beat_grid', 'chords', ...
  scope, scope_start_ms, scope_end_ms,   -- whole track, or a section
  value_json,                 -- the value, as measured
  provenance, source_immediate, source_original,
  analyzer, analyzer_version,
  confidence,
  measured_at, input_fingerprint, processing_config_json,
  verification_status, verified_by, verified_at,
  superseded_by, run_id
)
```

Design consequences that are deliberate:

* **Disagreeing detectors coexist.** Two tempo detectors that disagree write two rows. Neither
  overwrites the other; one may *supersede* the other with a recorded reason. There is no
  "latest value wins" column.
* **`v_attribute_resolved` is authoritative.** Application code reads decisions from the view
  (which implements the resolution policy in SQL), never from raw rows. The point is that the
  policy is in one place and can be queried.
* **Every value can explain itself.** "Why does this track say 128 BPM?" is a query: which
  analyzer, which version, at what confidence, what the file tags said, what the user
  confirmed, whether it was superseded. Explanations are queries, never stored prose — a stored
  sentence is a lie the moment the data changes.
* **Section scope.** Attributes can apply to a section, which is how structure, cues and chord
  progressions live in the same table as whole-track facts.

Today the live store holds 4,949 attribute rows across 55 assets and 22 attribute names.

## 5. Invariants, and how each one is tested

The quality bar is stated as measurable properties, and each has a test:

| Invariant | Test |
|---|---|
| **Deterministic renders** — same project twice, byte-identical | render twice, `array_equal` on the audio and on the hash |
| **Float32 through the pipeline**, truncate/dither only at export | dtype assertions at each stage boundary |
| **No clicks** — every join and curve endpoint sample-verified | worst click/step measured at every join; a seam report with numbers |
| **Phase-vocoder time-stretch** when keylock is on (resampling only in re-pitch mode) | fundamental-frequency and length assertions |
| **Streaming, constant memory** — mix length must not determine RAM | render a long mix in a subprocess and assert peak RSS |
| **Golden-file DSP regression** — a fixed project with a pinned hash | hash pinned in the suite; any change to the sound is a deliberate re-pin |
| **Reproducible end to end, encode included** | re-running the six-flavor demo reproduces all six `.m4a` byte for byte — loop finding, tiling, chain, loudness match, limiter and AAC encode |
| **Graceful failure** on corrupt/empty/mono/96 kHz/untagged input | table-driven cases, each must raise a named error with an actionable message |

## 6. Decisions, and what was rejected

**Effects rack: in-process DSP, no second audio engine.** Rejected `pedalboard` (GPL-3), which
would have been the obvious choice and is a genuine loss in capability. Built 11 streaming
modules (filter, EQ, compress, saturate, width, autopan, reverb, granular, bitcrush, duck,
stretch) on numpy/scipy, plus a master bus with BS.1770-4 loudness and a true-peak limiter.

**Chain as a value.** A chain is an immutable JSON object, strictly validated: unknown modules
or unknown parameters raise, never silently ignore. Flavors are named chains on disk. This makes
a chain hashable (for cache keys and golden files) and diffable, and it means the tutor can
propose a chain without being able to construct an invalid one.

**One engine surface over MCP.** The app's real state — library, project, transitions,
attribute evidence, render status — is readable and drivable by an agent through 16 MCP tools (plus
resource and prompt endpoints) that are a thin binding over `djset/mcp/engine.py`. The CLI calls the same functions. There is
deliberately **no separate "assistant API"**, because an assistant API drifts from the real one
and then confidently describes behaviour the app does not have.

**Teaching is architecture, not documentation.** The user bounced off professional music
software before, so explanation is a first-class feature: every "why?" is answered from the
evidence table, context is live (selection, cursor, open transition), and the agent can perform
an action and narrate it. Progressive disclosure: passive → ask → drive.

## 7. Evidence that the bar bites

Four real defects that measurement caught, listed because they show what the process actually
does — none of them was visible in a smoke test:

1. **Autopan narrowed the stereo image instead of widening it.** It panned the mono sum and left
   the sides behind, so on decorrelated material it replaced the source's image with its own
   (correlation +0.25 → +0.42, side/mid −2.1 → −3.8 dB). Fixed by blending toward a gain pan.
2. **The loudness match squashed the material.** Reaching −13 LUFS applied +15 dB and the
   ceiling took 5–6 dB back — audible pumping. The master now caps gain reduction (default 3 dB)
   and lands short with a warning naming the cap.
3. **The measurement was wrong before the code was.** Plain L/R correlation is confounded by any
   level modulation: attenuating one side reduces the uncorrelated share of what's left, so a
   pure level pan *reads* as narrowing. The fix was to correlate after dividing each channel by
   its own envelope.
4. **AAC overshoot.** Renders pinned to −1.0 dBTP shipped at −0.85 after encoding. Delivery now
   renders to −1.5 and verifies the decoded file.
5. **A modulation rate meant the full LFO cycle where the description meant the time per side.**
   Both built-in ping-pongs alternated at exactly twice their stated rate: "hard L/R on the
   quarter" did eighths, "half-note ping-pong" did quarters. The prose was the spec and the
   arithmetic was wrong — 13.3 swaps in 8 s where 6.7 was promised. Found while investigating a
   report that a loop felt rushed, which turned out to be a *different* defect
   (see §8); the rate error was real on its own evidence.

## 8. Known weak points

* **Three stores, silent confusion.** `library.db` (project store, 55 candidate assets),
  `library/previews-store.db` (a project store over previews), `library/catalog.db` (the library
  scanner's catalog, 170 files). A command against the default store sees 55 tracks and answers
  as if that were everything. Documented, not yet unified.
* **No invalidation path — the stores answer confidently about files that are gone.** The
  preview cache was pruned once the batch finished. Measured after the prune: `catalog.db` still
  reports **170 files and 170 analyses, and 0 of those 170 paths exist on disk**;
  `previews-store.db` reports 22 assets, **0 of 22 exist**. Only `library.db` is intact
  (55 of 55). Nothing marks a row stale, nothing reconciles the store against the filesystem,
  and no query warns that its audio is missing — so a caller gets a complete-looking answer
  about a corpus that was deleted. The 204 sidecar JSON files survived the prune, which is the
  one good property here: the evidence outlives the audio, but it is detached from it with no
  join that notices the loss.
* **Preview-length sources.** 30 seconds is a hard ceiling on arrangement ambition; the loop
  miner and arranger exist because of it.
* **A flavor set was judged on a bad window.** The listening demo rendered a 30-second streaming
  preview, so its loop finder was aligning bars inside an excerpt that itself began mid-phrase.
  The result opens mid-bar, which reads as the effect being rushed rather than as the source
  being wrong. Now run on a full-length track with the finder's choice recorded in the output
  (bar index, score, sub-scores, downbeat support, runner-up windows), so a bad window cannot be
  logged as a bad flavor.
* **The ranker has ~20 human verdicts.** Thresholds are treated as dials, and fitting weights
  before ~20 verdicts is explicitly forbidden, so most ranking behaviour is currently heuristic.
* **No UI in this repo.** There is a CLI and an MCP surface; the desktop shell lives elsewhere.
* **Neural extras are optional and thus usually absent**, so the pipeline must be good with
  classical DSP alone, and code paths for the neural tier are less exercised.
* **Multi-agent development.** Several agents work in git worktrees and merge to `main`. The
  test suite is the shared contract, and merges have already produced silent duplicates (three
  loudness meters) that had to be reconciled.

## 9. What I want from you

Be blunt. I am not looking for praise or a summary.

1. **The evidence table.** Is "one row per observation, supersession, an authoritative SQL view"
   the right centre for this system, or does resolution policy belong in application code? Where
   does this design get slow, or start hiding policy in SQL that nobody reviews?
2. **One engine surface.** Does "CLI + MCP over the same functions, no assistant API" actually
   prevent the tutor from drifting, or does the desktop shell become the de-facto second source
   of truth? What would you do instead?
3. **Chain-as-value.** Immutable JSON chains with strict validation: is this going to fight
   incremental editing and undo/redo as the UI grows? What breaks first?
4. **Determinism.** Where will byte-identical rendering break first — threading in numpy/BLAS,
   librosa's numba kernels, FFT accumulation order, resampling, dict ordering, or something I
   have not listed? What would you pin that I am not pinning?
5. **Confounded metrics.** Correlation was measuring level as much as width. Which of *my*
   stated metrics are confounded in ways I have not noticed? (True peak? LUFS? onset energy?
   spectral centroid as "brightness"?)
6. **The test suite as the spec.** 777 tests over 30k lines. Is that healthy, and are golden-file
   hash tests actually pinning the *sound* or just pinning numbers?
7. **Teaching as architecture.** Is the MCP-tutor bet right, or is it a solution to a problem
   that a good UI would dissolve?
8. **What would you delete?** Name the parts that are not earning their footprint.
