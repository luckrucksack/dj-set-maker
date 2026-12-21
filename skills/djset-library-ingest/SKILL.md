---
name: djset-library-ingest
description: Use when indexing or tagging a music collection.
version: 1.0.0
author: Music (Hermes)
license: MIT
metadata:
  hermes:
    tags: [djset, library, tagging, ffmpeg, licences]
    related_skills: [djset-tutor, music-library-bridge]
---

# djset library: indexing, identifying, placing a collection

## Working in this tree

`~/workspace/dj-set-maker` is **shared** (W16, W17 and me) and **public** (`luckrucksack/dj-set-maker`).
Stage explicit paths — `git add <file> <file>` — never `git add -A` or `git commit -a`: a sweep
publishes someone else's half-finished work under your commit subject, permanently. Run
`git status --short` first; a modified file you did not touch is someone mid-work — leave it unstaged
and name it in the report. `verify.py` landed inside W17's effects commit (`91646de`) that way; the
fix is a docs line naming the real carrier, never a force-push on a public repo.

## When to Use

Use for any work on `djset library` — scanning a collection, identifying files, writing tags,
dedupe, placing a tree — or whenever a task needs tag reads/writes in this repo and the licence
question comes up. Also load before touching `djset/ingest/probe.py`.

## Never import a tag library

`mutagen` is **GPL-2.0**; this repo is MIT. Importing it (as `djset/ingest/probe.py` did) makes the
package GPL. Reads go through `ffprobe -show_format -show_streams -print_format json`, writes through
`ffmpeg -map 0 -c copy -metadata k=v`, both as subprocesses (LGPL, never linked). `tinytag` is the
MIT fallback if a pure-Python read is ever needed. `tests/test_tag_writes.py` greps `djset/` for the
import so it cannot return; `pyproject.toml` must not declare it either.

## ffprobe renames the frames it knows

ffprobe reports ID3 frames it has a mapping for under **friendly names** — `title`, `artist`,
`album`, `track`, `disc`, `date`, `genre`, `label`, `album_artist` — and only the ones it does not
under raw ids (`TKEY`, `TBPM`, `TXXX` descriptions as bare text). A canonical-field table copied
from mutagen's keys silently misses `TRACK`/`DISC`/`ALBUM_ARTIST`, and the symptom is quiet: paths
come out `01-00 - Title.mp3` because track parsed as 0. List every spelling (raw id, friendly name,
MP4 atom, Vorbis comment) and test all three containers.

## M4A drops unknown keys silently

`ffmpeg -c copy -metadata "TKEY=8A" out.m4a` exits 0 having written nothing. Add
`-movflags use_metadata_tags` for `.m4a/.mp4/.m4b/.aac` and then **read the tags back** before
moving the temp file over the original. Verify on the temp: a failed write must leave the library
untouched.

## Proving a tag write did not re-encode

`ffmpeg -i f -map 0:a -c copy -f streamhash -hash md5 -` prints `0, <bytes>, <hash>` — take field
**2**, not the last field: side data appends `, S=1, 16, <hash>` and the last field is a different
hash. Identical audio hash before/after in MP3, M4A and FLAC is the proof.

## Credentials live in a file, not in the environment

`djset/library/credentials.py` stores keys at `~/.local/share/djset/credentials/<service>.json`
(0600, dir 0700), with `DJSET_ACOUSTID_KEY` / `DJSET_ACOUSTID_USER` as an override. `djset library
credentials show` prints what is set, redacted; `credentials set acoustid user` reads the value from
stdin (getpass when a tty) so it never lands in shell history. Two AcoustID facts cost a debugging
session each: `client=` takes an **application** key (register at acoustid.org/new-application) and
a *user* key there returns code 4 "invalid API key"; and from **2027-01-01** lookups require
`user=`, so a build with only `client` has a hard expiry date. Code 21 is `user_key_required` —
warn once, skip fingerprinting for the rest of the run, never stamp files unidentified for it.

Tests must isolate the store (`DJSET_CREDENTIALS_DIR` → tmp_path) or they read the developer's real
keys. A test that proves the key does not leak: call the lookup, checkpoint the WAL, then scan
`catalog.db` bytes for the key strings — `net_cache.url` holds the full URL and `cache_key()` is
what keeps the secret out of it.

## Identification is a fallback, and a miss is not a blank

Measured 2026-12-08: AcoustID matched **1 of 8** real 30-second previews. The index does not cover
short faded previews, and 30 s is a ceiling on the sources (free-tier previews), so the preview is
the permanent unit — the fingerprint is the wrong primary path. Default is `--fingerprint
when-needed`: tags that name artist *and* title resolve with **no request** (`method=tags`), and the
fingerprint is spent on strays, mixtapes and `Unknown Artist` folders. Keep the two failures apart:
`state=unidentified, method=acoustid` means "AcoustID has no match" (a fact about the index);
`method=none` means nothing was asked. `--recheck` revisits only undecided/unidentified/ambiguous;
`--recheck-all` re-resolves everything.

## fetch: a match is judged, not taken

`djset library fetch` pulls iTunes previews for the acquisition list. Rules that matter: score
artist and title separately with symmetric **Dice** (never containment — it scored `Django` against
`Django's Tiger` at 0.97); strip bracketed packaging before comparing; accept only when both clear
their floor and the combination clears a higher one; a title-only match is a probable cover and is
refused with the artist named in the report. Artist names get one extra rule: compare the
**compacted** strings, because `Long Beach Dub All Stars` = `Long Beach Dub Allstars` and a scrobble
artefact produced `Joe Strummer & Joe Strummer & The Mescaleros`; both scored under the 0.75 floor
and refused correct matches. Write a sidecar per row (acquisition row, iTunes ids, scores,
runners-up) and dedupe by preview URL — the second row that resolves to one preview is recorded as
`duplicate` against the first, not downloaded twice.

## Apple previews: the fade is late and short, not long and early

Measured on 144 fetched previews (22.05 kHz mono, 50 ms RMS, onset = last moment within 1 dB of the
clip's body level): fade onset **median 29.89 s** (min 28.61), fade length **median 0.07 s** (p95
0.36, max 1.36), only 4 of 144 deeper than 0.5 s, none longer than 2 s, and 144/144 at full level
until 28.5 s. So the usable length is ~29 s, not the ~27 s that "previews fade over the last few
seconds" implied. The last second is still not loop material — `loops.grid.TAIL_GUARD_S = 1.5`
keeps every enumerated window out of it *before scoring*, because a defect that can be excluded
geometrically does not need to be argued about in a score. Keep source length out of the schema:
record `duration_s`, assume nothing.

## Fetch order lives in the sidecar, not the directory listing

Preview files are named `artist - track`, so `search_files (target='files')` sorts them alphabetically no matter what order they
arrived in — and reading that listing as provenance produced a confident false claim ("the collection
came back A-names only, no hip-hop") that got relayed to the user before anyone checked. The fetch
order is `acquisition.rank` in each sidecar (rank 1 = A Tribe Called Quest, rank 2 = De La Soul; ranks
1–200 contiguous). **Any claim about what was fetched, or in what order, is read from
`acquisition.rank` — never inferred from filenames.** The same trap applies to any directory whose
names encode metadata: the name is a label, the sidecar is the record.

## Duplicates: compare audio, not strings

Chromaprint's compressed string is unusable for similarity — one changed bit shifts every delta.
Compare the **raw 32-bit words** with cosine similarity: a 96 kbps re-encode scores ~0.995, two
different songs ~0.000. Threshold 0.90. Cluster on duration (±2 s) first, or 6,500 files is 21M
pairs.

## Testing pitfalls that cost a red suite

* `WHERE path LIKE '%truncated%'` also matches pytest's `tmp_path`, which contains the test name.
  Match the filename: `LIKE '%/truncated.mp3'`.
* Count **distinct content hashes**, not files: a fixture with an identical-bytes copy has 5 rows and
  4 recordings, so sidecar counts, place ops and dedupe groups are all one lower than the file count.
* `catalog.db` is WAL mode; size it with `catalog.db*` or checkpoint first, or a 24-row catalog
  reports 4 KB.
* Measure marginal bytes/row by building two catalogs (12 and 24 files) and diffing — the fixed
  schema overhead (~143 KB) dwarfs a small catalog.
* A bare `pytest` in this repo walked `.worktrees/` — full checkouts from earlier jobs with their
  own copies of the suite — and collected 683 instead of 652, inflating every reported pass count.
  `pyproject.toml` now pins `testpaths = ["tests"]` and `.worktrees` in `norecursedirs` (fb2e59a).
  Never quote a total from a different run than the one you collected: read `--collect-only` first.
* **Never run a disk cleanup while the suite is running.** `pytest` keeps its fixtures in
  `$TMPDIR/pytest-of-<user>/`, and a preview prune empties `previews/` — deleting either mid-run
  produced `1 failed, 546 passed, 226 errors in 46 s` against a normally green 773-test tree, with
  the errors landing in pure-numpy unit tests that touch no fixture at all. The tell is the
  duration: 46 s where the suite needs 184 s means the session was destroyed, not that the code
  broke. A clean re-run of the identical commit gave 773 passed, 1 skipped. Serialize cleanup
  against test runs, and re-run before believing a red result that arrived suspiciously fast.

## Where the data goes

`DJSET_LIBRARY_HOME` (default `~/.local/share/djset/library`) — `catalog.db`, `sidecars/xx/<hash>.json`,
`fp_raw/`, `plans/`, `logs/`, `models/`, `trash/<plan-id>/`. Personal data never enters the repo;
credentials come from env (`DJSET_ACOUSTID_KEY`, `DJSET_DISCOGS_TOKEN`) and are never stored.

## Two defects worth remembering

* `v_best_claim` ranked by `confidence DESC` while the docs promised `SOURCE_RANK` — a manual edit
  with no score lost to every scored source. It now ranks by source first and picks its winner by
  `rowid`: joining back on `value` returned one row per *agreeing* source, which is not one best
  claim. Any derived view must be `DROP VIEW IF EXISTS` + `CREATE VIEW`, or `init` keeps a stale
  definition and `SCHEMA_VERSION` forces a full re-scan to fix it.
* The CLI built `PoliteHTTP(cache_dir=...)`, a kwarg the class never had (it takes the connection,
  for its cache table). Every offline test passed; the online path could not start. Wire the
  constructor in a test that actually calls the command, not just the module.

## The collection is a cache, a catalogue and a damaged record

Three commands, three disciplines:

* `djset library fetch` — **previews are a cache, not a library.** Free-space floor 3.5 GiB checked before each write; `--prune-previews` deletes audio and keeps every sidecar; a miss is recorded in `fetch_attempt` (not_found / no_preview / ambiguous + candidates) so a delisted track is not re-asked. `--track "Artist - Track"` is the on-demand path the arranger uses. Every run writes `logs/fetch-<ts>.json`.

  **A prune is destructive to whoever is reading the audio.** Before emptying `previews/`, check for `.prune-hold.json` — a hold set by another workstream makes the prune refuse (exit 2, naming the holder and the `rm` that lifts it) while a dry run still reports what it would free. Never delete a hold to make a prune work; the reader lifts it. Prune counts dedupe by resolved path: two sidecars can name one file, and a doubled byte count is a lie about disk.

## Three stores, three path columns, one reconcile

`djset library verify` stats every row's path in `library/catalog.db` (`file.path`),
`library/previews-store.db` (`asset.path`) and `library.db` (`asset.path`). Read-only, `--json`,
exit 1 when anything is missing. The columns `missing_at`/`missing_since` and every read filter
already existed; what was missing was anything that *set* them on a prune, so callers got
confident answers about deleted audio. `prune_previews(conn=...)` stamps the rows it orphans as
it unlinks; `fetch` and `scan` clear the stamp when the file is back. Never delete an orphaned
row to make a count clean — the row is the evidence the audio existed and was analysed.
`fetch --refetch-missing` re-acquires from the sidecar's own artist/track, not the old filename.
* `djset library curate` — measures articulation / pulse / dynamic range / L-R width from audio and derives texture, stereo character and role grade from those numbers, never from an artist name. Keyed by (artist, track) so it survives a prune. Lead-grade threshold 0.479 came from his ears; bed pulse 0.35 is a dial.
* `djset library clean` — repairs p2p-era damage. Repair what is real music with a wrong tag; purge only what cannot be identified (null artist); bucket spoken word; flag what cannot be fixed confidently. The original ndjson is never modified; every purge writes a manifest naming rule + evidence.

**A dash in a title is not a credit.** The head counts as an act only if that name exists in the collection — otherwise 'Ahulili - Hawa' becomes a track called 'Hawa' by an act called Ahulili. `vs` credits are parsed into a structured field: which two records were mashed is the most valuable metadata in the collection.

## Canonicalising the archive: spelling is not identity

`djset/library/catalog_clean.py` (stdlib only) collapses duplicate spellings in the repaired
scrobbles and quarantines titles that name nothing. Run it as `python3
djset/library/catalog_clean.py`; do **not** import it through `djset.library` — that package's
`__init__` imports librosa eagerly and the venv has a numpy built for the wrong interpreter. For
the same reason `python3` (3.14, /usr/local) has no pytest while `.venv/bin/python` (3.12) has
pytest 9.2.0 and runs these unit tests fine: load the module by path in the test file.

* **Packaging tails fold; credits do not.** `(feat. …)`, `(remastered)`, `[explicit]` are
  spelling. `[with Eric Clapton]` is a different recording — folding it merged a live guest
  version into the studio track and claimed 94 plays of a recording never scrobbled.
* **A catalog is read, not tallied.** Pick the kept spelling by how many words are capitalised
  and let plays break ties, or the misspelling with more plays wins (`One love` over `One Love`).
  The merge manifest's kept/folded plays must sum to the entry: seeding the tally with the
  first-seen spelling's *total* double-counted it.
* **A leading `The` is identity, not noise, on one-word names.** Stripping it joined `Lion` to
  `The Lions`. Allow the mismatch only on multi-word credits (`Staples Singers` = `The Staple
  Singers`).
* **One-edit collisions need evidence, not a higher threshold.** `Vassengutane`/`Vassendgutane`
  (typo) and `The Beatles`/`The Beastles` (dj BC's mashup act) are the same edit distance. Keep
  an explicit `DISTINCT_ACTS` map with the proof in it, and report it in `report.md`.
* **Audit the clusters, not just the counts.** Print every multi-member cluster and read it; 43
  clusters held two real wrong merges that no count would show.

## Sources: previews by default, full tracks by permission

Apple previews are the default unit (30 s, fade measured above). Full-length acquisition from
YouTube is allowed, and it is the right call whenever a mashup needs the whole track — a 30-second
preview cannot carry a four-minute bed.

**A track Chris names is a request, not a proposal: pull it, and do not come back asking whether to.**
The ask-first applies only to the pulls *I* initiate — speculative or bulk candidate acquisition he
did not name. He set this on 2026-12-20 after naming a download and getting a permission question back;
a question that only re-confirms what he already asked for spends his attention and buys nothing.

Name the recording when versions exist — Gainsbourg's *Je t'aime… moi non plus* alone has the 1969
Jane Birkin original, a 1967 Bardot take and a 1986 re-recording, and the file will not say which it
is. Everything stays local; no audio enters the repo (MIT, public).

## Licences that decide features

Essentia code is AGPL-3.0 and its ONNX weights CC BY-NC-SA 4.0 — never import, never commit.
AcousticBrainz is frozen since 2022. Embedding columns (`mood`, `danceability`, `voice`, `genre_top`)
stay NULL until a backend is chosen; NULL is honest, a heuristic dressed as a measurement is not.

## The acquisition list is the deliverable, not a coverage check

The collection is gone; the scrobbles are the only record of it. `djset library acquire` ranks them
into a shopping list and regenerates it on demand — `acquisition.md` + `acquisition.csv` in the
library home, both 0600, never in the repo. Columns: `artist, track, plays, loved, first_played,
last_played, dated/undated`.

**The `uts` field holds two different things.** 29,248 of 44,036 plays carry `uts` 1..29248 — a bulk
import that numbered its rows instead of dating them. They count as plays and must never be read as
dates (naive `fromtimestamp` gives 1970 and makes the history look fake). Only `uts >= 1e9`
(14,788 plays, 2008-09-06 → 2015-11-11 UTC) may produce a date. `dated/undated` is `dated`,
`undated` or `mixed`; `undated` means no invented date at all. The most-played track in the real
history (505 plays) is undated-only — a correct output that looks like a bug.

Ranking is loved → plays → artist/track, never recency, and must be byte-stable between runs (check
with two `shasum` calls on the csv). A loved track that was never scrobbled still belongs on the
list at 0 plays; its loved-record `uts` is a love date and never becomes a play date.

Gate direction: unmatched scrobbles = what to acquire (pairs the catalog already resolves are
dropped); unmatched files = what identification got wrong.

## Which columns are real, before you rank on them

Measured 2026-12-20 on the 172-row `curation` table. Two columns carry no discriminating
information and one lies; rank on `analysis`, not `curation`.

* **`curation.articulation` saturates.** 133 of 172 rows are exactly 1.000, 148 are ≥0.9, the
  minimum is 0.6555 and **none** fall under the 0.55 `staccato/percussive` cutoff. So every row's
  texture label is "staccato/percussive" by construction, not by measurement, and `texture` cannot
  separate two candidates. `articulation` is an onset-density + envelope-crest score whose terms
  both clamp at 1.0, which is where most music lands. Do not read "the pool is all percussive" off
  it; measure the thing you actually care about. `pulse` (0.106–0.801 across the same rows) and
  `width` do vary and are usable.
* **`curation.tempo` is a quantised ladder**, not the per-track bpm: five unrelated tracks share
  exactly 123.0, five share 161.5. Use `analysis.bpm` — 159 distinct values in 170 rows, median
  `bpm_confidence` 0.975. A repeated tempo across unrelated artists is the tell.
* **The preview sidecar's length is the full track, not the file.** Every `previews/*.m4a` measures
  exactly **30.000 s** with `ffprobe`, while its sidecar reports `duration_s` (and
  `match.preview_seconds`) of 319 s, 245 s and so on — that field is iTunes' full-track duration.
  Read length from the audio, never the sidecar, or every candidate looks full-length and the
  acquisition question answers itself wrongly.

`analysis` carries bpm, bpm_confidence, key_tonic_pc, key_mode, key_name, camelot, key_confidence,
lufs, true_peak_dbtp, lra, dr, replaygain_db, onset_energy — join it to `file.path` by basename.
`key_confidence` is often near 0.5 (the Gainsbourg source reads C major / 8B at 0.50), so name the
relative minor as live rather than asserting the key.

**`scan` decides where the catalog goes, and `analyze` takes no path.** `djset library scan <dir>`
wants a **directory root** (a file path is refused) and always writes `catalog.db` in the library
home — `--db <scratch>` does not redirect it, so a scratch DB stays empty and the rows land in the
real catalog. `djset library analyze` then measures whatever the catalog already holds; there is no
way to analyse a loose file without scanning it in first. Run the repo CLI as
`env -u PYTHONPATH .venv/bin/djset …`: a leaked `PYTHONPATH` gives the numpy-built-for-another-
interpreter failure the `catalog_clean` section describes.
