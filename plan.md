# DJ set maker — build plan

**Two products, one engine.**

1. **Set maker** — a desktop app: import a list of songs, identify them canonically, analyze the
   audio, and build a sequenced DJ set (warm-up → build → peak → release). Mixed In Key Pro parity,
   including the interface.
2. **Mashup maker** — a *separate* product that produces a **new recording**: the isolated a cappella
   of one track laid over the instrumental of another, key- and tempo-matched, bar-aligned, and
   deliberately arranged.

They share one analysis engine. That engine is built first, headless and testable, because both
products are thin shells over it.

**License posture:** the repo ships MIT. GPL/AGPL tools are invoked as subprocesses, never imported.
**No model weights are ever committed or redistributed** — every checkpoint is fetched at runtime by
the user, after the tool prints its licence clause, and cached in a gitignored `models/`. That is what
lets a non-commercial-research checkpoint (S-KEY) serve as an *opt-in* accuracy tier without
contaminating the repo or the licence of the code around it. No lyrics database, no audio in the repo.

**Companion docs:** `research.md` (the landscape), **`engines.md` (the engine comparison — licences,
verified accuracy, hardware fit, and the MIK interface spec)**, **`mashups.md` (the mashup craft
taxonomy, practitioner sources, the automatable/human split, the legal posture, and why Product B is an
arranger)**, `models.md` (who builds what).

---

## What a mashup is — corrected twice, and the second correction is the important one

**Correction 1** (Chris, 2026-12-07): *"do you know what a mashup is? It is a specific thing, not just
'smashing two songs together' and it is completely separate from the dj tracking thing."* — right, and
it killed the idea that a mashup is a pipeline stage of the set maker.

**Correction 2** (Chris, later the same day): *"Do more research on mashups. They encompass much more
than just that. Look at mashups by dj lobsterdust for examples."* — also right, and it killed the
*definition* I had replaced it with. "Isolated a cappella over another track's instrumental" is
**one of fourteen attested operations**, not the definition. DJ Lobsterdust alone has four-source
mashups, and Girl Talk's albums carry 373 samples.

**The full taxonomy, the practitioner quotes it rests on, the automatable-versus-human split, the legal
posture and the UI consequence are all in `mashups.md`.** That document decides what Product B is. This
plan only records the decisions taken from it:

- A mashup is **a category of operations** — vocal-over-instrumental, vocal-over-vocal, beat mashup,
  stem recombination, structural rearrangement, chopping, medley, added production, transposition,
  tempo matching, genre collision, multi-source collage, vocal edit, live performance.
- **Arrangement is the centre of gravity, and it is human work.** Lobsterdust: *"90% of making mashups
  happens in your head not in the computer."* Software's job is the tedious, checkable part.
- **It produces a new recording.** The set maker *orders existing tracks* and outputs a playlist; the
  mashup maker *creates audio* and outputs a file. Different output type, different failure mode (a bad
  mashup is audible in four seconds; a bad set order is a matter of taste), different interface,
  different tests.
- **Product B is a lightweight multitrack arranger, not a two-deck player.** MIK's own Mashup mode has
  no timeline and exports stems to a DAW precisely because the deck view cannot finish the job. Product
  B should own the step MIK hands off.

**What this forces on the engine:** the engine can't only produce track-level attributes. It must also
expose, per track, **stem paths, per-stem key and tempo, vocal activity with syllable density,
downbeats, section boundaries in bars, and chord sequence with chord pace** — because those are the
arranger's raw materials. Building the engine with only `bpm`/`key` would make Product B a rewrite.
It's the same reason the engine goes first.

---

## Which Mixed In Key — settled

**Target: Mixed In Key 11/12 Standard and Pro.** Studio Edition is out of scope by Chris's instruction
("Ignore all the supplemental products") — it is a DAW plugin for producers working on loops, it has no
library and no concept of track order, and it cannot build a set or a mashup.

That means: no VST/AU work, no plugin hosting, no real-time in-DAW analysis, and no Captain-style MIDI
generation. If realtime short-segment analysis is ever wanted, it is a *mode* of the same engine, not a
second product — and it is not on this plan's critical path.

---

## Phase 0 — Settle the input question before writing code

This is the one decision that changes everything downstream.

Identification works from a YouTube Music link (metadata only). **Analysis does not.**
BPM, key, beat grid and downbeats are measurements of audio samples. There is no API that
returns them for a YT Music track, and Deezer's `bpm` field is verified-unreliable.

So the first real question: where does the audio come from?

| Option | Consequence |
|---|---|
| Local files you already own | Cleanest. Everything works. Build against your own library. |
| Download for personal use | Works, ToS-grey, never ship the downloader in the public repo. Keep it a personal script. |
| Metadata only, no audio | Then BPM/key come from MusicBrainz/Deezer tags where they exist, and most tracks will have none. Set sequencing degrades to genre/era guessing. |

**DECIDED 2026-12-06 — both, not either.** He owns files *and* wants to work from YouTube
Music when storage is tight. The "pick one" framing above is dead; see **Dual mode** below for
how the two coexist over one store and one sequencer.

---

## Dual mode — one store, one sequencer, two sources

His words: *"Files I own and metadata both… mostly .mp3 or ogg vorbis… right now I don't have a
computer with much storage so I'll be using YouTube Music or something just to make DJ sets. So it
should have multiple mode capabilities. Maybe just do it the way Mixed In Key does it to start
out."*

So: **Mode A (local) is built first**, because it is the MIK-parity mode and the only mode where
every number is real. Mode B (catalog) is the same pipeline with measurement switched off and
provenance made visible. Neither is a fallback for the other — he will genuinely use both, often
on the same track at different times.

### The shared spine

- **One SQLite DB.** One `tracks` table, one row per song for its whole life, keyed by a stable
  `track_key`: ISRC if known → MBID → `sha1(norm_artist + norm_title)`.
- **One `attributes` table**, not a column per attribute:
  `(track_key, name, value, provenance, method, confidence, run_id, created_at)`.
  Attributes accumulate; they are never overwritten by a lesser source.
- **One sequencer.** It reads the attribute table and asks *"do I have enough to score this
  pair?"* It does not know or care which mode produced the data.
- **A track can be catalog-only first and gain measurements later.** This is the normal path, not
  an edge case: identify a YT Music playlist today, point at the same files when the drive
  arrives, `djset analyze --attach <dir>` matches by ISRC/MBID/duration and adds `measured` rows
  beside the existing `lookup` ones. Nothing is re-entered, nothing is rebuilt, the set re-scores
  with real numbers.
- **Resolution rule:** when an attribute exists at several provenances, `measured > lookup >
  inferred`. The losers are kept, not deleted — the delta between a lookup and a later
  measurement is the audit trail, and it's how we learn which sources lie.

### Provenance is a first-class field, not a label bolted on at print time

| Provenance | Means exactly this | Example |
|---|---|---|
| `measured` | computed from audio samples by an adapter, with a `run_id` pointing at the run | BPM 128.0 from beat_this on `track.mp3` |
| `lookup` | asserted by an external database we did not compute | key `8A` from a TKEY tag MIK wrote; genre from MusicBrainz; ISRC from Deezer |
| `inferred` | produced by a heuristic or model from other attributes | energy 7 from genre+era; mood from an embedding |

Hard rules, because this is the thing he actually cares about:

1. **No `inferred` value is ever written into a file tag as though it were measured.** Tag writes
   carry `measured` or `lookup` only. If an inferred value is written at all it goes in a
   `TXXX:DJSET_INFERRED` frame, never in `TBPM`/`TKEY`.
2. **Every export and every screen prints provenance.** `128.0ᴹ` / `128ᴸ` / `~124ᴵ`. A bare
   number with no marker is a bug, not a style choice.
3. **Every set prints a census line**: `20 tracks · 6 measured · 9 lookup · 5 inferred`. He should
   never have to guess how much of a set is real.
4. The word **`verified` is reserved for `measured`**. No exceptions, no "effectively verified".

### MODE A — LOCAL (build this first; MIK parity)

**Input:** files on disk. `mp3`, `ogg` vorbis, `opus`, `flac`, `m4a`/aac, `wav`, `aiff`.

**Tags:** `mutagen` (MIT, the de-facto standard, actively maintained) for every container. No
hand-written tag parser, ever. The writer is one module driven by a declarative container table,
so adding a format is a dict entry rather than a code path.

**Field matrix — write-back so rekordbox / Mixxx / Serato / Traktor read our numbers:**

| Attribute | mp3 (ID3v2.4) | ogg vorbis · opus · flac | m4a / aac (MP4) | wav · aiff |
|---|---|---|---|---|
| BPM | `TBPM` | `BPM` | `tmpo` atom (int16) | `TBPM` in embedded ID3 chunk |
| Key (musical) | `TKEY` | `INITIALKEY` | `----:com.apple.iTunes:initialkey` | `TKEY` in ID3 chunk |
| Key (Camelot) | same `TKEY`, value `8A` | same `INITIALKEY`, value `8A` | same freeform atom | same |
| Energy | `TXXX:ENERGY` | `ENERGY` | `----:com.apple.iTunes:ENERGY` | `TXXX:ENERGY` |
| Key as received | `TXXX:INITIALKEY` | `INITIALKEY_ORIG` | `----:…:initialkey_orig` | `TXXX:INITIALKEY` |

Notes that matter:

- **Force ID3v2.4** on mp3. mutagen will happily inherit 2.3 from an existing file; don't let it.
- **Camelot vs musical is a real fork.** rekordbox and Mixed In Key write Camelot (`8A`) into
  `TKEY`. Traktor and Mixxx historically expect musical (`Abm`). Default to **Camelot** (that's
  the MIK parity he asked for), store both in our DB, and expose `--key-notation musical` for
  Traktor-style libraries. Never write both values into one field.
- **WAV and AIFF *do* have a tag home.** Verified in the mutagen docs: `mutagen.wave.WAVE` and
  `mutagen.aiff.AIFF` both expose `tags` as an embedded `ID3` chunk. So the brief's "no native
  home" is only half true — we can write, and the open question is *reader* support, not writer
  support. Write the ID3 chunk **and** emit a sidecar `track.djset.json` next to the file for
  players that ignore it.
- **Reader support is a claim we must earn, not assume.** Write one file per container, open it in
  rekordbox / Mixxx / Serato / Traktor, and record what each app actually displays in
  `docs/tag-compat.md`. Until that table exists, the README says "tested in Mixxx and rekordbox"
  and nothing more. Guessing at another app's behaviour is exactly the quiet fake he doesn't want.
- **Tag writes are dry-run by default** (`--write` to commit) with a `--verify` pass that re-reads
  each file through mutagen and asserts the value round-trips. A silent tag-write failure is the
  classic version of this lie.

No network. No storage problem — he owns the files. This is the mode with no excuses, which is
why it goes first.

### MODE B — CATALOG (no audio, YouTube Music)

**Input:** a YT Music playlist URL, or a pasted list of links. **Reuse the existing bridge** at
`~/.config/music/music.py` (`music --json yt …`) for auth, search and playlist reads — do not
reimplement cookies or re-derive the API. It already returns `{title, artists[], album, duration,
videoId}` and is proven on this machine.

**What is knowable without audio** — and every one of these is `lookup`, not `inferred`:
identity (MBID/ISRC via the Phase 2 matcher), genre and tags (MusicBrainz, Last.fm), release year
(MusicBrainz), lyrics (LRCLIB, keyed on title+artist+duration — verified working for a
YT-sourced track during research).

**What is not knowable:** BPM, key, beat grid, downbeats, loudness, energy. There is no API that
returns them for a YT Music track. Verified dead ends: Deezer `bpm` (returns `0`/`null`),
AcousticBrainz (API off since 2022), Spotify audio-features (retired). Mode B's honest ceiling is
`lookup` + `inferred`, full stop.

**Sequencing degrades honestly, in this order:**

1. **No harmonic term.** The scorer drops the Camelot term entirely and marks the set
   `harmonic_blind: true`. It does not substitute a guessed key.
2. **No tempo term.** Drops ΔBPM, applies a constant `tempo_unknown` penalty to every pair (so it
   doesn't distort the ranking) and falls back to genre/era proximity — which is a *lookup*, not a
   guess.
3. **Energy from inference.** The target curve is fitted against `inferred` energy with a wide
   tolerance and labelled `energy: inferred (low confidence)`.
4. **The header states the ceiling before the set does:**

   ```
   20 tracks · 0 measured · 14 lookup · 6 inferred
   harmonic ordering: unavailable (no key data)
   tempo ordering: unavailable (genre/era fallback)
   ```

5. A track with zero measurements can never be described as mixable, harmonic or tempo-matched in
   any output. The sequencer's job is to say what it *doesn't* know, loudly, and still produce
   something listenable.

### What this changes in the build order

Phases 1 and 2 are shared by both modes. **Phase 3 splits** into 3A (local adapters + tag writer)
and 3B (catalog provenance + degraded scoring), and 3A goes first because 3B's honesty rules only
work once the attribute schema is right.

---

## Build status — Phase 1 is built, measured, and honest about what it cannot prove

**State as of 2026-12-07.** Phase 1 (the headless analysis core) is implemented and committed
(`3d9fdaf` and `dc15a45`, 78 files, zero audio, zero weights). Everything below was executed on this machine, not
asserted.

**What runs, with the numbers it actually produced:**

| Check | Result | Truth source |
|---|---|---|
| Test suite | **53 passed, 1 skipped**, exit 0, 39 s | `pytest tests -q`, and again via `uv run --with pytest pytest` |
| Key detection | **3/3 exact**, Camelot 3/3 exact | synthesised progressions with key known by construction |
| Chord detection | **exact sequence recovered** — `A:min F:maj C:maj G:maj` at 2.000 s spacing | same |
| Tempo | **6/6 within 2 %**; 120 BPM exact on one, 130.43 vs 128 and 125 vs 124 on others | click trains at 128/90/174 + progressions |
| Cues | 100 % land within 0.25 s of a downbeat | beat grid |
| Licence gate | fetch without `--accept-licence` exits 1 and prints the clause; no weights in the repo | `models/` gitignored, empty |

**The one thing that is BLOCKED, and why:** the §10.3 sign-off needs a *labelled corpus of real
tracks*. There is none on this machine — Chris streams YouTube Music and has ~18 GB free. So the
harness is built, the manifest is populated with seven **synthesised** fixtures whose truth we
constructed, and the acceptance test is gated behind `DJSET_BENCH=1`. **No accuracy figure for real
music exists yet and none is claimed.** A synthesised fixture proves the plumbing and the direction of
the measurement; it does not prove that this stack agrees with Mixed In Key on actual records.

**Four deliberate deviations from `SPEC-phase1.md`, each recorded because the alternative was worse:**

1. **Tempo has two tiers, not one.** `beat_this` (MIT, weights included) is tier 1; `librosa.beat`
   is tier 2 with an explicitly lower confidence and an `assumed_meter: true` flag in the beat grid.
   The spec assumed torch might not fit. It fits — 615 MB, installed in 14.6 s, MPS available — but
   the fallback stays, because a DJ library contains material `beat_this` will choke on and the
   pipeline must degrade rather than fail.
2. **Key refuses silent audio.** A near-silent file now raises `decode-error` instead of returning a
   key. Before the fix the pipeline confidently reported "C# minor" for two seconds of silence, which
   is exactly the class of fabricated measurement this project forbids.
3. **Key scoring accepts a major chord on degree 7 in minor keys.** The spec's table only allowed a
   minor chord there, which made `Am–D–E–Am` ambiguous between A minor and A major. The raised
   leading tone is the normal harmonic-minor cadence, so the table was wrong, not the music.
4. **Energy is two-phase.** It is a library-relative score, so it cannot be computed per track. The
   analyzer writes the five measured features; `finalize()` computes library statistics and writes
   the 1–10 score only once ≥10 tracks carry features. With fewer, energy is *absent*, not defaulted.

**One gap found and closed during the build:** `.m4a` (AAC) is in the accepted extension list but
libsndfile cannot decode it, so those files originally landed in `decode-error` — a listed format that
did not work. Fixed by adding an ffmpeg-subprocess decode tier behind libsndfile and audioread, with a
regression test that fails if the tier is ever removed. A file that no decoder can open still raises
`decode-error` rather than returning silence.

---

## Phase 1 — Engine skeleton and store

Nothing clever. The shape has to be right because everything hangs off it, and **two products now
hang off it.**

- Repo at `~/workspace/dj-set-maker/`, MIT, `README.md`, `EXTRAS.md`, `docs/`.
- **Two packages, one hard boundary:**

  ```
  djset/                     the engine — pure Python, no UI imports, ever
    ingest/ identify/ enrich/ analyze/ stems/ sequence/ mashup/ store/ cli.py
  app/                       the shell — added in Phase 6, talks to the engine over JSON
  ```

  The engine must never import a UI concept, and the shell must never import engine internals. That
  boundary is what lets the shell be replaced (Tauri → SwiftUI, or app → AU/VST3 plugin) without
  touching the engine. It is cheap now and impossible to retrofit.
- **The engine's public surface is a CLI with `--json`**, not a library API. A subprocess contract is
  a real contract: it survives a language change, it can't accidentally share mutable state with a
  UI, and it's testable from a shell script.
- SQLite store, one row per track, one versioned JSON blob per analyzer run — when a detector
  improves you re-analyze and compare, and nothing is destroyed.
- `EXTRAS.md` states plainly which optional backends are GPL/AGPL and that enabling them governs your
  installation, not the repo.

**The detailed Phase 1 contract is `SPEC-phase1.md` (660 lines)**: repo layout, dependency set, the SQL
schema verbatim, the CLI JSON envelope, the adapter interface, per-analyzer specifications including
the exact energy formula, the model-fetch licence gate, the error taxonomy, the benchmark harness and
its sign-off thresholds, and the test plan. This document is the strategy; that one is the build.

**Verify:** `djset --help` lists the stages; a fresh DB is created on first run; `python -c "import
djset"` works with no UI dependencies installed.

---

## Phase 2 — Ingest and identify

- `djset ingest <dir>` (Mode A) → walks `mp3/ogg/opus/flac/m4a/wav/aiff`, reads what's already in
  the tags with `mutagen`. Anything Mixed In Key or rekordbox already wrote arrives as `lookup`
  provenance — free data, correctly labelled, and often enough to start sequencing today.
- `djset ingest <ytmusic-playlist-url|file.csv>` (Mode B) → track records `{title, artists[],
  album, duration, videoId}` through the existing bridge at `~/.config/music/music.py`. `ytmusicapi`
  is MIT and already proven on this machine; do not reimplement its auth.
- `djset identify` → MBID + ISRC per track:
  - MusicBrainz recording search on `artist + title + duration ±2s`, with a **1 req/sec limiter
    and a descriptive User-Agent** (verified: over the limit you get `503 Retry-After: 1`).
  - Accept only `score >= 90` **and** duration agreement. Anything else falls through.
  - Deezer search as the ISRC oracle (no key, verified live) → MusicBrainz lookup by ISRC.
  - Misses go to a **review queue file**, never silently guessed.
- Every external call cached in SQLite so a re-run costs nothing.

**Verify:** run 50 known tracks, report a hit rate and a miss list. Anything below ~90% means the
matching rule is wrong, not the data.

---

## Phase 3 — Analysis, both modes

Split because the two modes fail differently. 3A produces measurements; 3B produces honesty about
their absence. Build 3A first — 3B's rules only work once the attribute schema is proven.

### Phase 3A — Local audio (MIK-parity path)

An adapter interface, one implementation per detector, chosen by what's installed. A missing
adapter degrades gracefully instead of crashing.

| Adapter | License | Gives | How |
|---|---|---|---|
| `librosa` | ISC | tempo estimate, loudness, spectral features, onsets, RMS envelope | in-process, no models, always available |
| **`skey`** | **MIT code · weights NON-COMMERCIAL** ⚠ | **key + Camelot** — 72.1–73.2 MIREX, 765 KB checkpoint, fetched at runtime, never committed to the repo | in-process, torch |
| `keyfinder-cli` | GPL-3.0 | key, second opinion | **subprocess only** |
| `beat_this` | MIT | beats + **downbeats** (downbeats are what mixing and mashups need) | in-process, torch |
| **`lv_chordia`** | **MIT (weights bundled)** | **chord sequence + timings** → the `Key` / `Chord pace` / `Primary progression` columns | in-process, torch |
| `all-in-one` | MIT | structural segments (intro/build/drop/outro) | in-process, torch, optional |
| `pyloudnorm` | MIT | integrated LUFS (ITU-R BS.1770) | in-process, trivial |

**Weights audit — every row below read at the source on 2026-12-07, not taken from a report.**

| Engine | Code | Weights | Evidence |
|---|---|---|---|
| **S-KEY** | MIT | **NON-COMMERCIAL** ⚠ | README: *"The MIT license does not apply to the model weights in skey.pt. You may use the model weights only for non-commercial research purposes."* |
| **Beat This!** | MIT | **MIT** ✓ | README §License: *"The code and the published model weights are released under the MIT license."* Its own caveat: some training files are copyrighted or limited-CC, and it puts that assessment on the user. |
| **lv-chordia** | MIT | **MIT** ✓ | Single MIT grant with **no weights carve-out**; five `weights/*.sdict` checkpoints (~5.7 MB each) committed. README documents bundling as a deliberate exception to its org's runtime-download contract. |
| **madmom** | BSD | **CC BY-NC-SA 4.0** ⚠ | Banned from the default path; subprocess at most. |
| **libKeyFinder** | GPL-3.0 | n/a (pure DSP) | Subprocess only. |
| **Essentia** | AGPL-3.0 | n/a | Banned. |
| **all-in-one** | MIT (`mir-aidj/all-in-one`, Taejun Kim) | **Uncarved** — no carve-out, no explicit grant | README carries no licence text about weights at all; the checkpoint is a separate runtime fetch. Read as *no carve-out*, which is weaker than a grant: fetch-only, never bundle, cite as inferred. |
| **HTDemucs** | MIT | **Uncarved** — no carve-out, no explicit grant | README §License: *"Demucs is released under the MIT license as found in the LICENSE file."* It then refers to the models as *"provided as `-n htdemucs`"* with no separate terms and **no carve-out**. The checkpoints are a separate CDN blob, so this is *no carve-out*, not an explicit grant. Fetch-only, never bundle. |
| **BS-RoFormer / Mel-Band RoFormer** | MIT (`lucidrains/BS-RoFormer`) | **Unstated** ⚠ — the one genuine gap | The repo ships **no weights at all** — its own acknowledgement credits ZFTurbo for *"open sourcing his training code and weights"*. MSST (`ZFTurbo/Music-Source-Separation-Training`) is MIT and states nothing about weight terms. The weights sit on third-party Hugging Face cards that have **not been opened**. Fetch-only, never bundle. |

**CORRECTION — Hugging Face is not blocked from this host (verified 2026-12-07).** A plain
unauthenticated request to `https://huggingface.co/api/models/openai/whisper-large-v3` returns `200`,
and `bert-base-uncased` returns a normal `307` to `google-bert/bert-base-uncased`. The `401` that was
read as a machine-wide block was `facebook/demucs` — a repo id that **does not exist**; HF's search
API returns twelve community mirrors and no `facebook/demucs`. The host is fine, the id was wrong.
Do not record "HF returns 401 here" as a fact.

**Where that leaves the three rows:** all-in-one and HTDemucs are MIT with **no weights carve-out
stated** — Demucs' README says *"Demucs is released under the MIT license as found in the LICENSE
file"* and never carves the checkpoints out, and all-in-one's README carries no licence text at all.
*No carve-out* is not the same as an explicit grant, so both stay fetch-only and unbundled, but
neither is "unstated" in the sense of an unknown licence. **BS-RoFormer is the genuine open item** —
`lucidrains/BS-RoFormer` ships no weights, and the actual weights live on third-party HF cards that
have not been opened. That one stays UNVERIFIED for a real reason.

**Conclusion: the non-commercial weights problem is specific to key detection, not to the stack.**
Beat tracking and chord recognition are genuinely MIT-clean including weights. Only S-KEY needs the
fetch-at-runtime treatment — which means the licence posture is far less constrained than a
"nothing at the top end is usable" reading would suggest.

Rationale, licences and measured accuracy for each are in **`engines.md` §1–§3**. The three
decisions that changed from the earlier draft:

- **S-KEY is the accuracy tier, not the default, and NOT because its weights are MIT.** Corrected
  2026-12-07 by reading the repo instead of a report: `deezer/skey`'s README states *"The MIT license
  does not apply to the model weights in skey.pt. You may use the model weights only for
  non-commercial research purposes."* The code is MIT and the checkpoint does sit at
  `skey/models/skey.pt` (765 KB), but the weights are non-commercial — the **same split as madmom**,
  not an escape from it. It stays the accuracy tier because it is a learned model within ~2 MIREX points of
  best-in-class. **Correction to the reasoning, not to the conclusion:** the grant is *"non-commercial
  research purposes"*, which is narrower than *"personal use"* — a hobbyist tagging a library is not
  obviously doing research, so "exactly what its weight licence permits" overstated it. Consequence
  for the build: the engine never downloads it silently. The default key strategy is permissive
  (chord-derived + profile match, both measured by us); S-KEY is enabled only by an explicit
  acknowledgement — `djset models fetch skey --accept-licence`, which prints the clause verbatim and
  records the acceptance in the DB. **The repo must not commit or redistribute `skey.pt`** — fetch at first run, show the
  licence, cache locally. This keeps line 16's posture intact, which the earlier draft contradicted.
  `keyfinder-cli` stays as an optional GPL subprocess second opinion.
- **madmom is banned from the default path, and this is not negotiable.** Its *code* is BSD; its
  *model files* are CC BY-NC-SA 4.0 — its own LICENSE says so, and says to contact the author for
  commercial use. Every tutorial recommends it. It would put an NC dependency in an MIT repo.
- **Chords are now part of analysis, not a later feature.** MIK Pro shows `Chord pace` and `Primary
  progression` in the library, and lv-chordia gives both from an MIT package with weights in the
  repo. Cheap now, awkward to retrofit into the UI later.

Rules:
- **Never** import Essentia (AGPL, and its models are CC BY-NC-SA). Optional user-installed adapter
  at most, never shipped.
- **Never bundle a checkpoint whose licence isn't stated.** Download on first use, print the licence
  (or "no licence stated — personal use only"), keep `models/` in `.gitignore`. This applies to the
  RoFormer vocal models in Phase 7 as much as to anything here.
- **Energy is not a measurement** — Mixed In Key's 1–10 is a proprietary composite. Ours is five
  measured inputs (LUFS, rhythmic regularity, spectral flux, onset density, low-band ratio) →
  z-scored against your own library → percentile → 1–10. The inputs are `measured`; the score is
  `inferred`, and it says so. Formula lives in `docs/energy.md`; weights are documented constants,
  not magic. The 2026 *Scientific Reports* result that rhythmic regularity and spectral flux are the
  strong predictors of arousal is what justifies those two features (`engines.md` §3).
- Batch, resumable, cached. No daemon, no watcher.

**Tag write-back** — the part that makes this MIK-shaped instead of a private database. Field
matrix and container rules are in **Dual mode** above; here is the implementation constraint:

- `mutagen` (MIT) for every container, one `analyze/tagwrite.py`, driven by a declarative table
  (`{container: {bpm: "TBPM", key: "TKEY", …}}`) so a new format is data, not a branch.
- Dry-run by default; `--write` commits; `--verify` re-reads each file and asserts the value
  round-trips. A tag write that silently no-ops is the classic fake, and it will happen — mutagen
  raises nothing when a frame type is unsupported by a container.
- Never write an `inferred` value into `TBPM`/`TKEY`. Provenance rule from Dual mode applies here
  more than anywhere else, because once it's in the file it looks like a measurement to every
  other program on the machine.

**Verify (analysis):** for 10 tracks where you know the true BPM and key (from rekordbox, or
Mixed In Key output you already have), print ours next to theirs and the delta. That table is the
proof the analyzer is worth anything.

**Verify (tags):** one file per container → write → re-read with mutagen → open in Mixxx and
rekordbox → record what each column shows in `docs/tag-compat.md`. Serato and Traktor go in that
table only when someone has actually looked at them.

### Phase 3B — Catalog (no audio)

No adapters run. Instead, the provenance pass:

- For each track, assemble what identity/genre/era lookups can supply, and record every attribute
  as `lookup` (source named) or `inferred` (method named). No attribute without a provenance.
- The scorer's **degraded mode is built here**, not bolted on later: `harmonic_blind`,
  `tempo_unknown`, the census line, and the header block that states the ceiling. Build the honest
  output format *before* there is any measured data to hide behind — it's much harder to add
  honesty after the pretty output exists.
- Anything that cannot be known stays absent. An empty field is a fact; a filled-in guess is a lie.

**Verify:** run a 20-track YT Music playlist end to end. The output must be both readable and
incapable of overclaiming. If any line implies a measurement that didn't happen, that's a failure,
regardless of how good the set order looks.

---

## Phase 4 — Enrich

- LRCLIB for synced and word-level lyrics — free, no key, verified live.
- Cached locally. **Never redistributed**, never bundled, never committed.
- Store the timing data, not just the text: word-level timings are what make vocal placement in
  a mashup possible.

---

## Phase 5 — Sequencer (the engine's product, still headless)

Everything above is plumbing that already exists in the world. This is the part nobody has open
sourced, and the reason the repo exists. Still no UI — this is engine work and it must be provable
from a terminal before it's worth drawing.

1. **`scorer.py`** — pairwise cost between two tracks: Camelot wheel distance, `|ΔBPM|`, energy
   delta versus the target curve at that position, artist repetition penalty, vocal collision
   penalty. Pure functions, fully testable, no I/O.
2. **`search.py`** — beam search over the track graph with the scorer. ~200 lines. Dramatically
   better than greedy nearest-neighbour and fast enough to be interactive.
3. **`curve.py`** — a target energy curve (warm-up → build → peak → release), fitted by dynamic
   programming on `(position, energy bucket)`. This is what makes a set feel *designed*.
4. **`explain.py`** — the LLM picks among the top *k* candidates **with scores already computed**
   and explains the choice. The model never emits an order itself; it will hallucinate a Camelot
   relationship. Deterministic scorer enforces the rules, model adds judgment and narration.
5. **Export** — M3U, rekordbox XML, and a YouTube Music playlist via `ytmusicapi`.

**Harmonic rules the scorer must encode** (from MIK's own published harmonic-mixing material, read
during research — this is the theory the product is selling, so get it right):

- same code (8A→8A) = perfect; ±1 same letter (8A→7A/9A) = the everyday move; letter flip
  (8A→8B) = relative major/minor, always safe.
- **Camelot +7 = +1 semitone** and **+2 = +2 semitones** — the "energy boost" jump. This is also the
  *exact* transposition a mashup needs, which is why the sequencer and the mashup product share this
  module rather than each having their own.
- +4 (the "dissonant" trick) is a real move in MIK's teaching and should be a *low*-cost, high-risk
  option, not a default.

**The same scorer answers the mashup question.** "Which two tracks will mash up at all?" is a pair
compatibility score — key distance plus tempo distance plus structure overlap. Building it once, in
`scorer.py`, means the mashup product doesn't invent a second, inconsistent notion of compatibility.

**Verify:** build a 20-track set from a hand-picked pool, then listen to the first three
transitions. If a key clash is audible, the scorer weights are wrong. Print the score of every
transition next to the audio so a wrong-sounding blend has a number to blame.

---

## Phase 6 — The app shell (Tauri 2)

The shell is a view over the engine. Its job is to make the engine's output *feel* like a finished
product, which is the bar Chris set ("looks, feels, and performs as well as the Mixed In Key
product"). The interface spec — layout bands, deck anatomy, library columns, colour rules — is
**`engines.md` §6**, described from MIK's own screenshots. Build to that spec; don't improvise a
layout and hope.

- **Tauri 2** (Apache-2.0), TypeScript front end, Rust where it matters. Why not Electron: it would
  spend 250–450 MB of an 8 GB machine on a second Chromium that the OS already provides. Why not
  SwiftUI yet: same engine-as-subprocess problem, 3× the waveform code, and the shell is replaceable
  later *because* of the Phase 1 boundary.
- **Two decks + crossfader.** Audio in Rust (`cpal`/`rodio`). Keylock via **Signalsmith Stretch**
  (MIT, header-only C++, realtime, best 0.75×–1.5×) — this is what removes the GPL Rubber Band
  dependency that would otherwise poison the repo.
- **Library table**: virtualised rows (1000+ tracks must scroll at 60 fps), cover art, the columns
  from `engines.md` §6.4, colour-coded Camelot chips where **hue = Camelot number, A and B share the
  hue** — the single most important UI decision in MIK, because it lets you mix by colour without
  reading the letter.
- **Suggested-tracks pane beside the loaded deck** (not a modal, not another window). The suggestion
  *is* the workflow.
- **Waveforms on canvas**, with cue markers, the playhead, and the chord strip underneath.
- **Tag editor** with dry-run/verify from Phase 3A surfaced as a diff you can see before committing.
- **Every number shows its provenance** (`128.0ᴹ` / `128ᴸ` / `~124ᴵ`). This is the one place the
  honesty rule becomes a visual language instead of a rule in a doc, and it's what makes the app
  trustworthy rather than merely pretty.

**Verify:** open a 1,000-track library and scroll it; load two tracks and change tempo with keylock
on; drag a track onto a deck; write tags and see the diff. If any of those stutters on this M1, the
shell is wrong — not the machine.

---

## Phase 7 — Mashup product (separate app, same engine)

Only after the sequencer works. **Read `mashups.md` before building any of this** — it is the spec, and
it is the document that corrected this phase from a two-deck tool into an arranger. Output is a
**rendered audio file**.

The shape, from `mashups.md` §7–§8: **a lightweight multitrack arranger with a pair-finder in front of
it.** Timeline, stem lanes, bar-locked sections — not two decks. MIK's own Mashup mode has no timeline
and exports stems to a DAW precisely because the deck view cannot finish the job; Product B owns the
step MIK hands off.

### 7A — The engine side (extend Phases 3A and 5)

Per source, the arranger needs more than `bpm` and `key`:

- **Stems** — vocals from the RoFormer family (BS-RoFormer 124-band is the vocal leader; Mel-Band is the
  CPU compromise), drums/bass/other from `htdemucs` (MIT). Two passes, not one (`engines.md` §4.2).
  Fetched at runtime, never bundled.
- **Downbeats** (`beat_this`) — not just beats. Bar alignment is the arranger's grid.
- **Sections in bars** — intro / verse / chorus / drop / breakdown / outro, with a **bar count** each.
  This is Earworm's unit of work: *"a collection of isolated sections at your disposal."*
- **Vocal activity with syllable density** — where the singing is, and how wordy it is. Feeds the
  interference term below.
- **Chord sequence with chord pace** — lv-chordia already gives the sequence; `pace` = chord changes per
  bar. MIK ships this as a library column and explains why on its own Pro page: two tracks in the same
  key are not equally good beds if one sits on a single chord and the other changes every beat.
- **Spectral profile** — the long-term average spectrum, for the collision term.

### 7B — The pair scorer (better than key + BPM)

Five terms, all measured, all explainable:

1. **Harmonic** — Camelot distance *after allowing transposition* (±2 semitones free, ±1 always safe;
   `+7 = +1 semitone` from Phase 5). Unlike DJ sequencing, transposition makes more pairs viable, so the
   score must be computed at the best transposition, not at zero.
2. **Rhythmic** — tempo ratio at 1:1, 2:1, 1:2 and 3:2. Girl Talk's half-time move is not a hack; it is
   a legitimate relationship and it doubles the candidate pool.
3. **Spectral balance** — overlap of the two long-term spectra in the vocal band and the low band. This
   is AutoMashUpper's third term and the formal version of Lobsterdust's *"you're gonna have frequencies
   clashing with each other."*
4. **Chord pace** — static harmony leaves room for a melody; fast harmonic rhythm fights it. Cheap to
   compute, and nobody else scores it.
5. **Vocal interference** — overlap of active vocal regions weighted by syllable density. Two
   intelligible vocals at once is Earworm's *"left brain hurts"* case; one intelligible vocal over oohs
   or a repeated refrain is the success case.

The output is a **graded** score with the terms exposed, not a compatible/incompatible flag — the HKUST
thesis's critique of prior systems is precisely that they use "fixed similarity rules or binary
classifiers that do not reflect the graded nature of listener preference."

### 7C — The arrangement model

Everything in **bars on a master grid**, never seconds. That one decision makes tempo changes,
half-time, and section reordering free, and it is the difference between an arranger and an audio
editor:

```
sources[]   file, stems[], key, bpm, downbeats[], sections[]
sections[]  source_id, stem_id, start_bar, length_bars, source_offset_bars,
            transpose_semitones, stretch_ratio, gain_db, eq{}, fades{}
markers[]   drops, builds, mute events
master      tempo, key, loudness target
```

Operations this model makes trivial, each attested in `mashups.md` §1: section reordering (#5), stem
recombination (#4), half-time by doubling a lane's bar length (#10, Girl Talk's exact move), stutter by
slicing to 1/16 (#6), medley by placing hooks in sequence (#7).

### 7D — Render and mix chain

Order matters, and stage 3 is the one everyone under-serves:

1. Stretch (Signalsmith, MIT) → transpose (formant-preserving) → bar-lock.
2. **Mix engineering**: EQ the bed against the vocal (cut where the vocal lives, per Lobsterdust), light
   compression to glue (2–4 dB, medium attack), level to a target LUFS. Start with AutoMashUpper's
   loudness match; then the HKUST "restoration" idea — correct the bed's tone and level so it sounds
   produced for this vocal; then borrow `csteinmetz1/automix-toolkit` (Apache-2.0).
3. Export wav/flac. Rubber Band CLI remains an optional GPL subprocess for offline renders only.

### 7E — What stays human, stated in the product

The tool gets to a **draft** fast; arrangement is the work. The UI should say so: **"draft ready — now
arrange it"**, opening the timeline on the draft. Lobsterdust's *"90% of making mashups happens in your
head not in the computer"* is not a limitation to hide, it is the product's honesty and its identity.

**Quality gate:** render the same pair through our pipeline and A/B it against a known-good mashup of
the same two songs. Four checks, four failure modes: buried vocal → stem choice; out of key →
transposition; drifts → tempo or anchor; sounds "stuck on top" → the mix chain (stage 3). Do not declare
it working because it produced a file — and note that a 2025 published system with the same stack
concedes its own output is *"still far from being of professional audio quality."*

**Hardware honesty, restated:** stem separation is the only heavy part, and on 8 GB it is a
**background batch job with a progress bar** — 10–25 minutes for a RoFormer pass, not a button that
responds. Queue it and come back; cache stems to disk permanently (reusable across every mashup of that
track); never start a separation implicitly.

**Build order inside Phase 7** (from `mashups.md` §8): pair scorer → section model → timeline and
bar-locked draft render → mix chain → stretch quality last, because Signalsmith is already good at ±8%
and most pairings fit.

**Licence note:** there is no permissively-licensed multitrack editor to build on — Ardour, Audacity,
LMMS and Qtractor are GPL, Tracktion and JUCE are GPL/AGPL-or-commercial, Zrythm is a bespoke licence.
The arranger is ours: `cpal` + `rodio` (Apache-2.0), `symphonia` (MPL-2.0, file-level copyleft — fine as
a dependency, list it), `signalsmith-stretch` (MIT), `egui` (Apache-2.0) or a canvas timeline. Reading
Ardour's source to learn scheduling is fine; copying it is not.

---

## Phase 8 — Publish

- MIT LICENSE, `EXTRAS.md`, README stating: no AGPL/NC code or weights vendored, GPL backends are
  separate executables, lyrics fetched at runtime and never redistributed, no audio bundled,
  **no checkpoint with an unstated licence bundled**.
- A `licences.md` that lists every dependency with its code licence *and* its weights licence, in two
  columns, because conflating them is how projects get burned. `engines.md` §8 is the starting draft.
- Bring-your-own-key flow for AcoustID **from day one** — lookups require a per-user key from
  2027-01-01.
- MusicBrainz: honest User-Agent, 1 req/sec, no bulk scraping.

---

## Build order, honestly

The temptation is to build the pipeline top to bottom, then the UI, then the mashup. That order is
wrong now that there are two products.

1. **Engine, headless, provable.** Store → identify → analyze → sequence, all from the CLI, all with
   the verification gates in each phase. No UI. This is where the risk is, and it's where a wrong
   choice is cheap to reverse.
2. **Set maker shell.** Tauri over the working engine. The engine does not change; if it has to, the
   boundary was wrong and that's worth knowing before there's a second product on top.
3. **Mashup arranger.** Same engine, new shell, new output type — a timeline, not two decks
   (`mashups.md` §7). It inherits stems, downbeats, sections, chord pace and the compatibility scorer
   for free, which is the payoff for building the engine first. The one thing it cannot inherit is
   arrangement, because that is the human's job.

And within step 1, the same shortcut still applies: get **20–50 tracks analyzed early**, even by
hand-typing BPM and key into a CSV. Hand-typed values are `lookup` provenance, which the Dual mode
schema already carries, so the shortcut is legitimate and honestly labelled. Build the sequencer
against that immediately — the sequencer is the differentiator, and the only part whose quality is a
matter of taste rather than a library call.

## What not to build

- **No analyzer from scratch.** beat_this + lv-chordia + librosa + pyloudnorm covers beats, downbeats,
  chords, loudness, spectral and rhythmic features, and all of them are MIT or ISC *including weights*.
  Key is the one attribute where the best models have non-commercial weights, so it is covered by a
  permissive chord-derived detector by default and by S-KEY only as an opt-in fetch. Writing a key
  detector from scratch is a year of work to land below S-KEY.
- **No reverse-engineering MIK's algorithms.** They're closed; the open replacements are within a
  couple of points and licensed. Copy the *workflow*, not the math.
- **No DJ player from scratch.** Mixxx (GPL-2.0) exists and reads our exports. The two-deck view is
  for auditioning a set and testing a mashup, not for performing a gig.
- **No Electron.** 250–450 MB of RAM to render a table and two waveforms on an 8 GB machine.
- **No bundled model weights.** Ever, for any model whose licence isn't explicit. Fetch, cache,
  disclose.
- **No second compatibility model.** The sequencer's scorer is the mashup's pair-selector. Two
  notions of "these tracks go together" would drift and both would be wrong.
- **No two-deck mashup tool.** MIK already ships one and it hands the finished job to a DAW. Copying the
  deck would put us behind them; the arranger is the step they concede.
- **No UI before the engine proves itself from a terminal.** The shell is the expensive part to
  change; the engine is the part that's worth getting right first.
