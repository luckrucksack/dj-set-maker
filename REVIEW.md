# DJ set maker — plan for outside review

Written 2026-12-07. This document is self-contained: you should not need any other file or
any prior conversation to critique it. It describes what is being built, what has been decided
and why, what has been measured, what is still unproven, and where I think the plan is weakest.
Specific questions for the reviewer are at the end.

---

## 1. What this is

A command-line tool, for one person's own use, that takes a list of songs and produces a
sequenced DJ set — the warm-up-to-peak ordering a DJ builds by hand — and later mashes two
tracks together. Think Mixed In Key for the analysis and tagging half, plus the set-sequencing
half that no open-source tool does well.

The owner is an experienced DJ-adjacent hobbyist, not a beginner: he knows what a Camelot wheel
is and he will notice when the tool is bluffing. He is also the sole user and the sole tester.

It will be published as a public GitHub repo under MIT. Personal use, but public code.

### Hard constraints

- **MIT repo.** No AGPL/GPL imports. No model weights with non-commercial terms. No lyrics
  database and no audio committed to the repo.
- **Budget: $20 total, start to finish.** Not per month. This is a hard ceiling set by the owner,
  who is on disability income. Cost is a real constraint, not a preference.
- **Must work in two modes**, because the owner currently has very little free disk space:
  - **Mode A** — local audio files he owns (mp3, ogg vorbis, opus, flac, m4a, wav, aiff),
    fully analyzed, with BPM/key written back into the files' own tags so rekordbox, Mixxx,
    Serato and Traktor read them.
  - **Mode B** — a YouTube Music playlist, no audio, metadata only.
- **No pretending.** The owner's explicit standard: "never gratuitously or performatively faking
  through shit." A value that was looked up must never be displayed as though it were measured.
- **Reuse before writing.** "Steal stuff any time you can rather than writing it all yourself.
  Just look for the best open source stuff and make sure it is top notch before adopting it."
- **Modern, efficient, elegant code.** CLI-first. No GUI in v1.

---

## 2. The central design decision: provenance is a first-class field

Everything hangs off this. A music attribute can be known three ways, and the difference matters
more than the value:

| Provenance | Means exactly this | Example |
|---|---|---|
| `measured` | computed from audio samples by a named adapter, tied to a `run_id` | BPM 128.0 from beat tracking on `track.mp3` |
| `lookup` | asserted by an external database we did not compute | key `8A` from a tag Mixed In Key already wrote |
| `inferred` | produced by a heuristic or model from other attributes | energy 7 from genre + era |

Resolution rule when several exist: `measured > lookup > inferred`. The losers are **kept**, not
deleted — the gap between a lookup and a later measurement is the audit trail, and it's how you
learn which sources lie.

Hard rules that follow:
1. No `inferred` value is ever written into a file tag as though measured. Tag writes carry
   `measured` or `lookup` only.
2. Every output prints provenance markers: `128.0ᴹ` / `128ᴸ` / `~124ᴵ`. A bare number is a bug.
3. Every set prints a census: `20 tracks · 6 measured · 9 lookup · 5 inferred`.
4. The word "verified" is reserved for `measured`.

The schema is one `attributes` table — `(track_key, name, value, provenance, method, confidence,
run_id, created_at)` — rather than a column per attribute. Attributes accumulate and are never
overwritten by a lesser source.

### Why Mode B is honest but limited

Without audio there is **no** way to know BPM, key, beat grid or loudness. This was checked, not
assumed: Deezer's `bpm` field returns `0`/`null` in practice, AcousticBrainz's API has been off
since 2022, and Spotify retired audio-features. Mode B's ceiling is therefore `lookup` +
`inferred`, full stop.

So Mode B's sequencer degrades in a stated order rather than guessing: it drops the harmonic term
and marks the set `harmonic_blind: true`; it drops the tempo term and applies a constant penalty
so ranking isn't distorted; it fits the energy curve against inferred energy with a wide
tolerance; and it prints the ceiling in the header before printing the set. A track with zero
measurements can never be described as mixable, harmonic or tempo-matched.

---

## 3. The analysis stack (all permissive, all reused)

| Job | Tool | License | How |
|---|---|---|---|
| Tags, all containers | `mutagen` | MIT | imported |
| Tempo, loudness, onsets, spectral | `librosa` | ISC | imported |
| Musical key + Camelot | `keyfinder-cli` | GPL-3.0 | **subprocess only** |
| Beats and downbeats | `beat_this` | MIT | imported (torch) |
| Structural segments | `all-in-one` | MIT | optional |
| Stems (v2) | `htdemucs` | MIT | subprocess |
| Time-stretch (v2) | Rubber Band CLI | GPL-2.0 | **subprocess only** |
| Lyrics | LRCLIB | free, no key | runtime fetch, never redistributed |
| Identity | MusicBrainz + Deezer ISRC | free, rate-limited | 1 req/sec |

**Explicitly rejected: Essentia.** Its code is AGPLv3 *and* its pretrained models are
CC BY-NC-SA 4.0 — the non-commercial clause alone blocks a published repo. Optional user-installed
adapter at most, never shipped.

**Energy is not a measurement.** Mixed In Key's 1–10 is a proprietary composite. Ours will be
defined explicitly from loudness + onset density + spectral flux + tempo, with the formula
documented in the repo and tuned against tracks whose values are known. It is labelled `inferred`
unless every input to it is `measured`.

### The sequencer is the actual product

Everything above exists in the world already. Set sequencing is the one layer nobody has open
sourced — commercially only DJ.Studio documents its algorithm, and Mixxx's AutoDJ is a queue with
crossfades, not a planned set. So the plan is:

1. `scorer.py` — pure pairwise cost: Camelot distance, tempo delta, energy delta versus the target
   curve at that position, artist repetition, vocal collision. No I/O, fully testable.
2. `search.py` — **beam search** over the track graph, ~200 lines.
3. `curve.py` — target energy curve (warm-up → build → peak → release), fitted by dynamic
   programming on `(position, energy bucket)`.
4. `explain.py` — an LLM ranks among the top *k* candidates **with scores already computed** and
   explains the choice. The model never emits an order itself; it would hallucinate a Camelot
   relationship. The deterministic scorer enforces the rules, the model adds judgment.
5. Export to M3U, rekordbox XML, and a YouTube Music playlist.

---

## 4. What has actually been measured (not estimated)

**Model capacity.** The build is delegated to a local agentic coding CLI (Google Antigravity's
`agy`, running Gemini 4 Hydrogen against a flat-rate subscription — marginal cost $0). Its quota
turned out to be capped: a rolling 5-hour window and a weekly window, with quota consumed
proportional to token cost.

Measured on a real task: implementing `scorer.py` (111 lines) plus `test_scorer.py` (189 lines,
31 tests), built and passing in **86 seconds**, consumed **1.21% of the 5-hour window** and
**0.053% of the weekly window**. That implies roughly 80 such modules per window; this project is
estimated at 15–25 modules. Capacity is not a constraint.

**Code quality.** The generated `scorer.py` was independently checked against 11 hand-computed
cases from the spec — Camelot wrap-around, relative major/minor scoring zero, half-time tempo
matching (87 vs 174 BPM), unknown-value neutral handling, both error paths. All 11 correct, 31
tests green. This settles the main open question: the cheap builder is good enough that the
projection holds.

**Cost of the review side.** The interactive model bills roughly $0.58/day at measured traffic
(302 calls, 34.7M input tokens of which 98.1% were cache hits, 159,760 output). At that rate the
$20 ceiling covers many months of review work. Cheaper upstream routes exist (a 13–16× spread
across 56 endpoints for the same model) but the cheapest returned HTTP 429 on first forced
attempt — oversubscribed. Reliability is worth roughly 60¢/day.

**Model assignment.** Builder: the free capped subscription. Batch classification: a free-tier
model. Reviewer and adjudicator: the paid interactive model. Escalation for ~4 hard calls: a
stronger paid model. Total projected spend to finish: **~$6**.

**Environment.** Apple Silicon Mac, 8 GB RAM, **18 GB free disk**. Python 3.14, ffmpeg present.
No local GPU inference runtime. This makes stem separation a batch job, not interactive.

---

## 5. Build order

Deliberately not top-to-bottom. The temptation is to build ingest → analyze → sequence in
pipeline order. Instead:

**Get 20–50 tracks with BPM and key — even hand-typed into a CSV — and build the sequencer
first.** Hand-typed values are `lookup` provenance, which the schema already carries, so the
shortcut is legitimate and honestly labelled. The sequencer is the differentiator and the only
part whose quality is a matter of taste rather than a library call. Everything else is glue that
should be made boring and correct.

Then: Phase 1 skeleton + SQLite store + CLI; Phase 2 ingest and identify (MusicBrainz with a
1 req/sec limiter and duration agreement, Deezer as ISRC oracle, misses to a review queue, never
silently guessed); Phase 3A local adapters + tag write-back; Phase 3B catalog provenance and
degraded scoring; Phase 4 lyrics; Phase 5 sequencer; Phase 6 mashup; Phase 7 publish.

**Tag write-back details that matter:** force ID3v2.4 on mp3 (mutagen will inherit 2.3 from an
existing file if you let it); default to Camelot notation in `TKEY`/`INITIALKEY` since that's the
Mixed In Key parity requested, with `--key-notation musical` for Traktor-style libraries; dry-run
by default with `--write` to commit and `--verify` to re-read each file and assert the value
round-trips, because mutagen raises nothing when a frame type is unsupported by a container.

---

## 6. Where I think this plan is weakest

Listing these myself so the review can start from them rather than rediscover them.

1. **Beam search may be the wrong algorithm.** Set sequencing is close to a travelling-salesman
   problem with a soft energy curve constraint. Beam search is greedy-with-lookahead and will
   lock in early choices. Simulated annealing or large-neighbourhood search might produce
   noticeably better sets for similar effort. This is the single choice I am least sure of.

2. **There is no ground truth for "a good set."** The verification step is "listen to the first
   three transitions and see if a key clash is audible." That is a taste judgment, not a test.
   Without a scoring benchmark, "the sequencer is good" is unfalsifiable.

3. **Energy is the weakest link in the whole chain.** If the composite doesn't correlate with what
   a DJ actually feels as energy, the curve-fitting layer is elaborate noise. And the only
   reference values available are Mixed In Key's, which are proprietary and unvalidated.

4. **Mode B may not be worth building at all.** Without BPM or key, the sequencer can only order
   by genre and era. Is that a useful product, or is it a well-documented way of producing
   something the owner won't actually use? Mode A is the mode where every number is real. There
   is a case for shipping Mode A only and treating Mode B as a later experiment.

5. **Tag-compatibility claims can't be verified here.** Proving rekordbox/Serato/Traktor read our
   tags requires those applications, which may not be installed. The plan's answer is to write
   only what has actually been observed into `docs/tag-compat.md` and have the README claim
   nothing more — but that means the headline feature ships partly unverified.

6. **Disk is genuinely tight.** 18 GB free, torch is ~2.5 GB, and the owner's audio library will
   grow. Stem separation for mashups may not fit on this machine at all.

7. **The provenance schema might be over-engineered** for a single-user tool, or alternatively
   under-specified — it doesn't say what happens when a re-measurement disagrees with an earlier
   measurement of the same track by the same adapter version.

8. **YouTube Music downloading is ToS-grey.** The plan keeps any downloader out of the public
   repo and treats it as a personal script, but that boundary is a policy statement, not an
   engineering control.

---

## 7. Questions for the reviewer

1. Is beam search + DP energy-curve fitting the right architecture for the sequencer, or should it
   be local search / annealing / something else? What would you build instead?
2. How would you make "this set is good" falsifiable? Is there a benchmark or proxy metric worth
   constructing, or is taste-judgment the honest ceiling?
3. Should Mode B be built at all, or deferred until Mode A is proven in daily use?
4. Is the three-level provenance model (`measured`/`lookup`/`inferred`) the right granularity, or
   is it both over-engineered and insufficient?
5. What is missing from this plan entirely — something a working DJ tool needs that isn't listed?
6. Are there licensing landmines beyond Essentia, Rubber Band and keyfinder-cli? In particular,
   is subprocess invocation of GPL tools genuinely sufficient to keep the repo MIT?
7. Is the build order right — sequencer first against hand-typed data — or does that risk building
   a sequencer tuned to a data shape that real analysis won't produce?
8. Anything in the energy-composite approach that is known to be a dead end?

---

## 8. Current state

Nothing is built except the bake-off artifact: `bakeoff/scorer.py` and `bakeoff/test_scorer.py`,
which implement the pairwise scorer from §3 item 1 and pass 31 tests. They exist to prove the
builder model is adequate, and they are the first real code of the project.

No dependencies installed, no git repo initialized, no database. Awaiting this review.
