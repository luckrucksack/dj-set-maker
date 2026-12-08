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

## Fetching the audio back

`djset library fetch` turns the acquisition list into files. The iTunes Search API is keyless and
carries a 30-second `previewUrl` on most hits, so it is the one path from a scrobble to something
audible that needs no credential at all.

```bash
djset library fetch --top 200            # the first 200 rows that are not already in the library
djset library fetch --top 200 --dry-run  # search and decide, write nothing
```

* **A match is judged, not taken.** `itunes.decide()` scores the artist and the title separately
  (symmetric Dice over folded tokens, bracketed packaging stripped first) and accepts only when
  both clear their floor *and* the combination clears a higher one. A title-only match is a
  probable cover and is refused: a wrong cover inside the library is worse than a gap in it.
  Ambiguous rows are **named in the report**, with the reason, and left without audio.
* **Containment was tried and removed.** Allowing a short query to match a longer candidate title
  scored `Django` against `Django's Tiger` at 0.97 — that is how a wrong song gets into a library.
  Dice punishes the extra words, and the extra words are the evidence that it is a different track.
* **Provenance survives the file.** Each preview gets a sidecar with the acquisition row (rank,
  artist, track, plays, loved), the iTunes ids, the scores, and the runners-up. The sidecar says
  `source: itunes-preview` and a duration; it does not claim the file is the track.
* **Resumable and polite.** Searches go through `net_cache` and the per-host rate limit; a row
  whose sidecar already says `accepted` is not fetched again, and one preview URL is never written
  twice — the second row that resolves to it is recorded as `duplicate` against the first.
* **Nothing about length is a law.** The sidecar records `duration_s`; no schema, column or check
  assumes 30 seconds. The constraint belongs to the sources, not to the tool.

## Does the store still describe audio that exists?

**Prune deletes audio, never sidecars. `verify` reports what is gone. `fetch --refetch-missing`
restores it from the sidecar.** Those three sentences are the whole contract; everything below is
why each one exists and what it cost to learn.

Three SQLite files answer questions about audio — `library/catalog.db` (`file.path`),
`library/previews-store.db` (`asset.path`) and the core store `library.db` (`asset.path`) — and
each records a path. On 2026-12-08, after a preview prune, they said: 170 of 170 catalog rows
missing on disk, 22 of 22 preview-store rows missing, 0 of 55 core-store rows. Nothing marked a
row stale, so every reader got a confident answer about a corpus that had been deleted.

`djset library verify` walks each store's path column, stats the file, and reports:

```bash
djset library verify              # read-only; exit 1 when anything is missing
djset library verify --json       # the same, for machines
djset library verify --mark-missing   # stamp missing_at / missing_since (never deletes a row)
```

* **It reports, it does not repair.** A row naming a file that is gone is evidence the file
  existed and was analysed. Deleting it to make the count look clean is the fabrication the whole
  project forbids; the row is stamped and kept.
* **A prune stamps in the same breath as the unlink.** `prune_previews(conn=...)` marks the rows
  it orphans, so on a healthy machine the detector has nothing to find. The stamp is written once
  and never overwritten: when a file went missing is a fact about the first time it was noticed.
* **A restored file clears its own stamp.** If the same bytes land back on the same path, the
  stamp is now false and would hide a healthy file from every read that trusts it, so `fetch`
  clears it on write and `scan` clears it on sight.
* **Provenance, stated because the history is wrong.** `djset/library/verify.py` (429 lines), the
  70 lines of `tests/integration/test_library.py` that exercise it, and 29 lines of
  `djset/library/fetch.py` all landed in **`91646de`**, *"fix(effects): autopan rate is the time per
  side, and a render enters from centre"*. The effects work in that commit is real; the library
  module in it is not its subject — a shared working tree and one `git add -A` put them in the same
  commit. The subject stays as it is: force-pushing a public repo to relabel history is a worse
  trade than a wrong subject, and this line is the record instead. This section arrived separately,
  in `38af3b9`.
* **The sidecar is the surviving evidence.** Every missing preview on this machine kept its
  sidecar, which names the acquisition row, the iTunes track id and the preview URL — so a deleted
  cache is a re-fetch, not a loss. `djset library fetch --refetch-missing [--top N]` matches on the
  sidecar's own artist and track, not on the old filename.

Measured on the live stores, 2026-12-08. At 01:43 all three stores were walked: `catalog.db` 170
rows, 0 present; `previews-store.db` 22 rows, 0 present; `library.db` 55 rows, 55 present — 192
rows naming deleted audio, none of them marked, exit 1. `--mark-missing` stamped all 192 and
deleted nothing. A concurrent re-fetch then began rebuilding the cache (4 files a second from
01:57:12), and `verify` tracked it while it happened: 107 present at 01:57:37, 169 at 01:58:14,
`previews-store` back to 22 of 22, one row still missing, exit 1 — with **0 unmarked throughout**,
because every file that landed cleared its own stamp on write. A store that describes deleted
audio is a defect; a store that describes restored audio as deleted is the same defect pointing
the other way.

### One recording, four listings: identity, not preference

`Sounds from the Ground — Move On` sat refused as an ambiguity through two batches. iTunes lists it
four ways: the album `Luminal` credited to *Sounds from the Ground & Taz*, the same album credited to
*Sounds From The Ground / Taz Alexander*, `Luminal (Remastered)`, and `Move On (feat. Taz)` on a
2015 greatest-hits set — the last scoring 1.00 because its artist string drops the guest.

The defect was **identity, not preference**. The two `Luminal` listings are one band and one
featured vocalist spelled two ways, and `_same_recording` compared the raw credit strings, so the
second spelling counted as a rival act. `_primary_act` strips guest credits (`&`, `/`, `,`, `feat.`,
`ft.`, `featuring`, `with`, `vs.`) before comparing — never "and", because *Florence and the
Machine* is one act. The row then resolves on the rule that was already there: the undecorated
title beats `(feat. Taz)`, so the plain album listing wins and the compilation never enters the
choice.

The rule that was **measured and rejected**: prefer the original album over a compilation, or prefer
the plainest packaging, when several listings are the same recording. Implemented and replayed
against the 203 accepted decisions on disk, it changed which file **61** of them would download —
and often for the worse: `I Fought the Law` → *Live At Shea Stadium*, `Baby` → *Mutantes Live*,
`Can I Kick It?` → *Kiss Downloads: Urban Digital Selection*. Two fatal reasons. "Same act, same
title" is not "same recording" — a live take passes that test. And a plain album name is not a proxy
for the original master: iTunes reports the recording's release date for a later greatest-hits set
(all four listings above said 2004-10-05, the 2015 compilation included) and `trackCount` separates
nothing (9, 9, 9, 10), so a compilation detector would be string-matching album titles. The score
already prefers the undecorated title; the album name stays in the sidecar so a human can overrule
without a rule guessing for them.

Replay of the fix itself: 203 sidecars, **1 decision changed** (this row, ambiguous → accepted),
**0 accepted rows re-chosen**. Live after: `verify` reports **0 of 247 missing, exit 0**.

## Where identification actually belongs (measured, 2026-12-08)

AcoustID was fingerprinted against 8 real 30-second previews and matched **1**. Not a key problem,
not a code problem: the index does not cover short, faded previews well. The consequence is
structural, not temporary — 30 seconds is a ceiling on the sources (that is what the free tier
gives), so the preview is the permanent unit of this library, and the fingerprint is the wrong
primary path for it.

`djset library identify` therefore defaults to `--fingerprint when-needed`: a file whose own tags
name both artist and title is resolved from those tags, with **no request at all**, and labelled
`method=tags` so a later pass can supersede it. The fingerprint is spent on what it is good at —
the strays, the mixtapes, the `Unknown Artist` folders — which is where nothing else can answer.

A miss is also a different fact from a blank, and the catalog keeps them apart:

| state | method | means |
|---|---|---|
| `unidentified` | `acoustid` | a print was taken, sent, and AcoustID had nothing — a fact about the index |
| `unidentified` | `none` | nothing was ever asked: no tags, no network, no title |
| `quarantined` | `musicbrainz-text` | results came back and none passed the score and duration gate |

`--recheck` revisits only the first two kinds (and anything still undecided), for one request each
and no re-fingerprinting; `--recheck-all` re-resolves everything including files already resolved.

## The fade, measured

Apple previews were assumed to fade out over their last few seconds, which would have made the
honest usable length ~27 s and the tail of a clip poison for a loop. Measured on 144 fetched
previews (22.05 kHz mono, 50 ms RMS frames, onset = last moment within 1 dB of the clip's own body
level):

| | value |
|---|---|
| fade onset | median 29.89 s, min 28.61 s |
| fade length | median 0.07 s, p95 0.36 s, max 1.36 s |
| deeper than 0.5 s | 4 of 144 |
| longer than 2 s | 0 of 144 |
| full level until 28.5 s | 144 of 144 |

So the fade is **late and short** — a cut with a short ramp, not a musical fade-out — and the
usable length is ~29 s rather than 27 s. What is still true is that the final stretch is not loop
material: the cut is an artefact that would repeat every cycle. `loops.grid.TAIL_GUARD_S` (1.5 s, a
dial) keeps every enumerated window out of it before scoring. The guard is not a penalty term: a
defect that can be excluded geometrically does not need to be argued about in a score.

The size of that guard was measured rather than picked. Beat-tracking 170 fetched previews and
enumerating the same bar-aligned windows the finder uses:

| guard | files with a window ending past the fade | windows crossing |
|---|---|---|
| none | 6 of 170 | 24 of 7,882 |
| 1.0 s | 1 of 170 | 4 of 7,597 |
| 1.5 s | **0 of 170** | **0 of 7,357** |

So the defect was real (a loop across the cut, in 3.5% of previews) and the 1.5 s guard removes it
for 6.7% fewer candidate windows.

## What is deliberately not done

* **Embeddings.** `danceability`, `voice`, `genre_top`, `mood` are NULL. The columns exist so a
  backend can fill them without a migration. NULL is the honest value; a heuristic dressed as a
  measurement is not.
* **Live network verification, partial.** AcoustID and the iTunes Search API are touched for real.
  AcoustID answers `status: ok` with the registered application key (`client=`) plus the user key
  (`user=`); the first key supplied on 2026-12-08 was a *user* key and was rejected with code 4,
  which is what a user key in `client=` looks like. `djset library fetch` has downloaded real
  previews from iTunes, so that path is proven end to end. MusicBrainz, Discogs and Deezer are
  still proven only against fakes.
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
