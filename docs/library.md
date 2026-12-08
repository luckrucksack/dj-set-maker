# The library: indexing, identifying and placing a collection

`djset library` exists for one job: take a folder of audio that has accumulated over fifteen years,
say honestly what each file is, and put a clean, consistently named copy where a DJ tool can read
it. It is a separate layer from `djset/store` because a collection is not a project: the project
store tracks what a *mix* is made of, this catalog tracks what a *file* is, who says so, and how
sure they are.

Nothing here re-encodes audio. Nothing here deletes a file. Nothing here overwrites a tag in the
source tree. Those three sentences are the design.

## The stack, and what each piece costs

Licences first, because the wrong choice here is not fixable later: this repository is MIT, and an
import of GPL code into it would relicense the whole thing.

| piece | how it is used | licence |
|---|---|---|
| `ffprobe` | container facts, duration, bitrate, tags | LGPL-2.1, **subprocess** |
| `ffmpeg` | full-decode validation, tag writes (`-c copy`), stream hashing | LGPL-2.1, **subprocess** |
| `fpcalc` (Chromaprint) | audio fingerprints | LGPL-2.1, **subprocess** |
| AcoustID | fingerprint → MusicBrainz recording | free key, rate-limited, data under their terms |
| MusicBrainz | recordings, releases, ISRC | CC0 core data; 1 req/s, real User-Agent |
| Discogs | styles (a 400-term taxonomy — the best crate vocabulary there is) | token required, terms of use |
| Deezer | BPM, gain, album art, no key | public API, terms of use |
| Last.fm | folksonomy tags, similar tracks | read via the community proxy, see `docs/lastfm.md` |
| `numpy`/`scipy`/`librosa`/`soundfile`/`pyloudnorm` | local analysis | BSD/ISC/MIT |

Two licence facts that decide whole features:

* **`mutagen` is GPL-2.0 and is gone.** It was a declared dependency and was imported by
  `djset/ingest/probe.py` — an MIT package importing GPL code. Reads are now `ffprobe`, writes are
  `ffmpeg -map 0 -c copy -metadata …`, and `tests/test_tag_writes.py` greps the package so it
  cannot come back. The write path is proven, not assumed: the audio stream's MD5 is identical
  before and after a tag write in MP3, M4A and FLAC.
* **Essentia is AGPL-3.0 with CC BY-NC-SA 4.0 weights.** Not imported, not bundled, not downloaded
  by default. Its genre/mood classifiers would fill `genre_top`, `mood` and `danceability`, and
  those columns stay NULL until someone chooses to accept a non-commercial share-alike model.

**AcousticBrainz is frozen.** It stopped accepting submissions in 2022; its dump is a 2022
snapshot. Any mood/tonal feature built on it is a feature about 2022, so it is not used.

Full table including model weights: `docs/licences.md`.

## The data model: one row per observation

The rule from `AGENTS.md` holds here unchanged: never overwrite a value, record who claimed it.

    file       one row per path: size, mtime, sha256, container facts, decode result, tags as read
    claim      one row per (file, field, source): the value, a confidence, the raw response
    identity   the identification outcome: resolved / ambiguous / unidentified / quarantined + why
    analysis   local measurements: bpm, key, camelot, lufs, true peak, DR, ReplayGain, onset energy
    source_run which source has already been asked about which file, so a re-run costs nothing
    plan       an applied plan (dedupe move, place), with its digest and timestamp

`v_best_claim` is the only place a conflict is settled, and it settles it by `SOURCE_RANK`:

    manual 0 > acoustid 1 > musicbrainz 2 > discogs 3 > deezer 4 > lastfm 5 > tag 6 > filename 7

So a human edit beats a fingerprint match, a fingerprint match beats a text search, and a filename
guess loses to everything. Nothing reads raw claims for a value without going through the view.

Two consequences worth stating:

* A file that exists twice is **two `file` rows** with the same `content_hash`, not one row with two
  paths. Moving a file therefore never loses its history.
* Sidecars are keyed by **content hash**, so a byte-identical copy shares its twin's sidecar and a
  drive that remounts under a different name keeps all its metadata.

## The pipeline, in order

Each stage is resumable, writes only what it measured, and refuses to guess.

**1. `scan <root>`** — walks a tree read-only. For each audio file: size, mtime, sha256, `ffprobe`
container facts, a full `ffmpeg -f null` decode (catches a truncated MP3 that has a valid header and
a missing tail), and every tag the file carries. The source tree is opened read-only; the test suite
asserts size and mtime are unchanged afterwards.

**2. `identify`** — `fpcalc` → AcoustID → MusicBrainz. Three outcomes, and only three:
`resolved` (one candidate clears the confidence and duration gates), `ambiguous` (two recordings
score within 0.02 — recorded as a tie with both candidates, **no winner picked**), `unidentified`
(with the reason: no key, no print, nothing above threshold). With no AcoustID key it falls back to
MusicBrainz text search on the tags; with no network it stores the fingerprint and says so.

**3. `enrich`** — MusicBrainz, Discogs, Deezer, Last.fm, each writing `claim` rows. Cached, paced
per host at or just under each published limit (1.05 s MusicBrainz, 0.34 s AcoustID, 1.10 s
Discogs), resumable through `source_run`, and a source that fails three times in
a row is switched off and named in the report. A missing credential is reported as `disabled` with
the variable name, never as zero results.

**4. `analyze`** — the repository's own tempo/key/energy detectors (no second DSP implementation),
plus LUFS, 4× oversampled true peak, LRA, TT-style DR, ReplayGain 2.0 and a beat-synced onset
energy profile. Verified against ground truth: a 128 BPM click track measures 128.01, an A-minor
120 BPM progression measures 120.0 / A minor / 8A, and a pure sine's DR comes out at 3.01 dB, which
is exactly a sine's crest factor.

**5. `dedupe`** — exact duplicates by sha256, and *same recording* by Chromaprint cosine over the
raw 32-bit words. Raw words, not the compressed string: one changed bit in a compressed fingerprint
shifts every delta after it, so a 96 kbps re-encode scores as a total mismatch on string equality
while its raw-word similarity is 0.995 against 0.000 for two different songs. Losers are **moved**
to `trash/<plan-id>/`, never deleted, and the plan is recorded.

**6. `place <dest>`** — builds `Artist/Year - Album/Disc-Track - Title.ext`, prints a plan with its
digest, and does nothing until `--apply`. Hardlink by default (same volume: 0 extra bytes), copy
otherwise. Two files with different bytes wanting one name get `" (2)"`, never an overwrite; two
files with the *same* bytes are one recording and are placed once. Crates are written as `.m3u8`
under `_crates/`: `all.m3u8` at the root, then `genre/`, `decade/`, `bpm/` and `key/` beside it, one
playlist per value with relative paths — and `--rekordbox` writes a `rekordbox.xml` with
percent-encoded `Location` URLs and Camelot `Tonality`.

**7. `export`, `sidecar`, `status`** — XML from the catalog, per-track JSON keyed by content hash,
and per-stage truth (files, identified, analysed, duplicated, placed).

## Where it all lives

Personal data never enters this tree. One environment variable decides everything:

    DJSET_LIBRARY_HOME   default: ~/.local/share/djset/library

    $DJSET_LIBRARY_HOME/
      catalog.db                  SQLite: file, claim, identity, analysis, source_run, plan
      sidecars/ab/abcdef….json    one per content hash, two-level fan-out
      fp_raw/ab/abcdef….json      cached raw Chromaprint words (only when dedupe runs)
      plans/                      place and dedupe plan JSON
      logs/                       per-run stage logs
      models/                     any embedding weights, if ever enabled — never in the repo
      trash/<plan-id>/            dedupe losers, relative paths preserved

Credentials come from the environment and are never stored: `DJSET_ACOUSTID_KEY`,
`DJSET_DISCOGS_TOKEN`. A missing one is a reported `disabled`, not a silent skip.

## Two databases, and the 172 files neither one sees by default

The default `--db` (`~/.local/share/djset/library.db`, from `DJSET_DB`) is the **project store**.
It indexes what was put into it and nothing else. Today that is 55 assets, every one of them under
`~/Music/djset-candidates/`. The preview corpus — 172 files in
`~/.local/share/djset/library/previews/` — is a separate population, and `djset analyze` against
the default store sees 55 tracks and reports as if that were the whole collection. It is not
lying; it is answering about a different set.

Three databases live side by side, and picking the wrong one is silent:

| path | written by | holds today |
|---|---|---|
| `~/.local/share/djset/library.db` | `djset analyze`, the engine, the MCP tools | 55 candidate assets, `attribute` evidence |
| `~/.local/share/djset/library/previews-store.db` | the preview workstream (W16), a project store over previews | 20 assets, 453 attribute rows |
| `~/.local/share/djset/library/catalog.db` | `djset library scan/identify/enrich/analyze` | 170 files, 172 curation rows |

So: to analyse previews, point `--db` at a preview store or use the library catalog. Do not ask
the project store about previews and conclude the previews are unanalysed — and do not run
`djset library analyze` expecting it to fill the store the sequencer reads. They are different
files.

## Disk arithmetic for 6,500 tracks

Audio, at four minutes a track:

| bitrate | per minute | per track | 6,500 tracks |
|---|---|---|---|
| MP3 128 kbps | 0.96 MB | 3.84 MB | **25.0 GB** |
| MP3 192 kbps | 1.44 MB | 5.76 MB | **37.4 GB** |
| MP3 320 kbps | 2.40 MB | 9.60 MB | **62.4 GB** |
| FLAC (~700 kbps) | 5.25 MB | 21.0 MB | **136.5 GB** |

A three-and-a-half minute 128 kbps collection is 21.8 GB; a five-minute 192 kbps one is 46.8 GB. So
budget **25–47 GB for the audio**, and decide where it lands before the first `place`.

Metadata, measured rather than guessed — a 24-file catalog through `scan`+`identify`+`analyze`
grew **2,048 bytes per row** over a 143 KB fixed schema, i.e. 2 KB/row with no enrichment:

| piece | measured | 6,500 tracks |
|---|---|---|
| `catalog.db` (scan+identify+analyze) | 2 KB/row + 143 KB | 13.5 MB |
| `catalog.db` with enrichment (claims + raw JSON) | ~6 KB/row estimated | 40 MB |
| sidecars | 2.8 KB each on short clips, ~4.5 KB real | 29 MB |
| `fp_raw` cache | 2.1 KB each on short clips, ~3 KB real | 20 MB |
| **metadata total, enriched** | | **~90 MB** |

The placed tree is the other half: **0 extra bytes in link mode** on the same volume, the full audio
size again in copy mode. On this Mac that decides it — with ~10 GiB free internally, the collection
lives on the external drive and `place --link` points the canonical tree at the files already there.

`catalog.db` is WAL mode; the reported size includes the `-wal` file. A checkpoint after a big run
folds it back in.

## The acquisition list — and the collection that is not there

**There is no collection to scan.** The MP3 library was destroyed about fifteen years ago; nothing
was backed up. What survives is Chris's own listening history — **44,036 scrobbles, 6,506 distinct
artist+track pairs, 2,465 artists, 221 loved tracks** in `~/.local/share/djset/lastfm/` (see
`docs/lastfm.md`; personal data, never in this tree). Because the files are gone, that history is
not a coverage check on an existing library. **It is the acquisition list**, ranked by what he
actually listened to, and it is the primary deliverable of this subsystem.

`djset library acquire` regenerates it from the store, so it is a command and not a one-off script:

```
djset library acquire [--home DIR] [--top 200] [--include-owned] [--lastfm-dir DIR] [--json]
```

It writes two files into the library home (`~/.local/share/djset/library/`, never the repository),
both mode `0600`:

| file | for | columns |
|---|---|---|
| `acquisition.md` | reading | ranked tables, "the first 200 to acquire", then the full list |
| `acquisition.csv` | everything else | `artist, track, plays, loved, first_played, last_played, dated/undated` |

### The dates are two different things

29,248 of the 44,036 plays carry `uts` values of **1..29248** — a bulk import that numbered its rows
instead of timestamping them. Those plays are real listens and they are counted; their timestamps are
not dates and are never read as one. Only the 14,788 plays dated **2008-09-06 → 2015-11-11** (UTC)
can say when something was played. So:

* `plays` counts every play, dated or not.
* `first_played` / `last_played` come from the dated subset alone.
* `dated/undated` is `dated`, `undated` (no dated play at all — no invented date, no 1970) or
  `mixed` (some plays dated; the dates shown come only from those).
* Nothing is ranked by recency. The order is **loved first, then play count**, then artist and
  track as a tiebreak, so the same store always produces the same list.

`DATED_FLOOR = 1_000_000_000` (2001-09-09) is where the two blocks split. Tests pin both halves:
undated plays must count and must never contribute a date, and two builds of the same input must be
equal — a shopping list that reshuffles is a list you cannot work through.

### The gate, in the right direction

1. **Unmatched scrobbles are what to acquire.** `acquire` drops pairs the catalog already resolves
   (`v_best_claim` artist+title, matched case- and spacing-insensitively); the count it dropped is
   in the header. With an empty catalog that is zero, which is the truth today.
2. **Unmatched files are what identification got wrong.** A track on disk that was never scrobbled
   is either new material or a fingerprint match worth checking — not a gap in the library.

This is the same principle as the A/B ledger: a number with a source, not an adjective.

## What is deliberately not done

* **Embeddings.** `danceability`, `voice`, `genre_top`, `mood` are NULL. The columns exist so a
  backend can fill them without a migration. NULL is the honest value; a heuristic dressed as a
  measurement is not.
* **Live network verification, partial.** AcoustID is the one source touched for real: `fpcalc` →
  `api.acoustid.org` over the wire. The endpoint answers (a request with no `client` returns error
  code 2, "missing required parameter"), and the key supplied on 2026-12-08 was **rejected** with
  code 4, "invalid API key" — by the client and by `curl`, so it is the key and not the code.
  MusicBrainz, Discogs and Deezer are still proven only against fakes.
* **A credential is never written to the catalog.** `net_cache.url` is the full request URL, and an
  AcoustID key travels in the query string; `net.cache_key()` strips `client`, `user`, `token` and
  friends before anything is stored, so a copy of `catalog.db` carries no key. A *rejected* key
  raises `CredentialError` (exit code 5) and stops the run before a single file is stamped
  "unidentified" — a wrong key is a configuration fact, not 6,500 misses.
* **Reading repeated tag values.** `ffprobe` collapses multiple values of one key to the last one.
  That is the documented cost of not importing a GPL tag library, and the raw set is still stored
  whole in `claim` when a source returns it.
* **Deleting anything.** `dedupe --apply` moves to `trash/`, and `place` never overwrites. Reclaiming
  space is a separate, explicit act.
