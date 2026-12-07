# DJ set maker + mashup tool — landscape research

**Date:** 2026-12-06
**Host checked:** macOS 27.0.1, Apple M1, 8 GB RAM, 18 GB free disk
**Scope:** research only. Nothing installed, nothing built, `~/.config/music` untouched.
**Method:** every licence, version and maintenance claim below was read from the live source
(GitHub API, PyPI JSON, vendor pages, vendor docs) on 2026-12-06, not from memory. Live API
probes were run against MusicBrainz, Deezer, LRCLIB and lyrics.ovh. Anything I could not verify
is called out in §8 instead of guessed.

---

## 0. The one-page version

**The honest conclusion: the hard parts of this project are already solved and free. The part
that isn't solved — and the only part worth your time — is set sequencing. Build that; glue the
rest.**

Three things fall out of the research:

1. **Identification is a solved, boring problem** — but not for the input you actually have.
   MusicBrainz MBID / ISRC / AcoustID is the canonical ID triad, and it works beautifully on
   *local audio files*. You don't have local files, you have YouTube Music links, and the
   YouTube Music API exposes **no ISRC and no MBID** (verified: `ytmusicapi` search returns title,
   artists, album, duration, videoId — nothing else). So your step 1 is a *fuzzy matching*
   problem: title + artist + duration → MusicBrainz/Deezer, then ISRC as the join key. That's
   ~150 lines of code and it will be right ~90% of the time with a duration guard. Budget for
   the other 10% to be a review queue, not a silent wrong answer.

2. **Audio analysis: you do not need to write any of it, and you should not pay for any of it.**
   The accuracy leaders are open source: Beat This! (CPJKU, ISMIR 2024, MIT) for beats and
   downbeats, All-In-One or MSaf for song structure, KeyFinder/libKeyFinder for key, librosa for
   the cheap stuff. Mixed In Key's real product is not detection accuracy any more — it is the
   library-preparation workflow (auto cues, tag writing, DJ-software integration). rekordbox 7
   gives away the single most interesting analysis feature in the market — **phrase + vocal
   position analysis** — for free, on a Mac, with a cloud analysis server. If you want to know
   what "good analysis" looks like, read what rekordbox produces.

3. **Set sequencing is where the market is thin and where you can actually add something.**
   Commercially, exactly one product documents its ordering algorithm properly: DJ.Studio's
   "Harmonize" (key-vs-BPM balance slider, Fuzzy vs Mood key mixing, ascending/descending tempo,
   lockable first/last track, intro/outro overlap transitions, a "Match" score column, and a
   "Solver" that suggests a bridging track). Open source has *nothing* at that level — Mixxx's
   AutoDJ orders a queue and crossfades, it does not plan a set. That gap is your repo's reason
   to exist.

**What a clone looks like (short version):** a Python CLI + SQLite, four stages —
*identify → enrich → analyze → sequence* — with the analyzers behind a swappable adapter
interface so the repo can ship permissive code (MIT/Apache) while calling GPL/AGPL tools as
**subprocesses**, never importing them. Mashups come last, on top of Demucs/BS-RoFormer for stems
and Rubber Band for time-stretch. Full sketch in §6.

**The licence landmine you asked me to flag loudly — flagged:**

> **Essentia is AGPL-3.0 *and* its pretrained models are CC BY-NC-SA 4.0.**
> The code licence you expected; the *model* licence is the killer, because "NonCommercial"
> means the moment your public repo has any commercial path (a tip jar, a paid fork, a job
> offer built on it), you are outside the licence. Verified in `MTG/essentia-models/LICENSE`,
> which states the models are "distributed under … Creative Commons
> Attribution-NonCommercial-ShareAlike 4.0" with a proprietary licence available on request.
> Essentia is the most-recommended music-analysis library on the internet and it is the wrong
> foundation for a repo you intend to publish. Details and the escape routes in §7.

Second-loudest: **AcoustID forbids commercial use, caps you at 3 requests/second, and from
1 January 2027 requires a per-user key for lookups** (verified in the live web-service docs —
that's 26 days away). Any tool you publish must ship the "bring your own key" flow from day one.

Third: **Rubber Band Library is GPL-2.0** (commercial dual-licence available). It is the best
time-stretcher you can get for free, and it will make your whole repo GPL if you link it. Calling
its CLI as a subprocess is the usual escape hatch.

---

## 1. Layer 1 — Identification

Your forgotten term: the canonical ID is the **MusicBrainz MBID** (a UUID per recording, release,
artist). The industry join key is the **ISRC** (e.g. `GBDUW0000059`). The audio-fingerprint
identity is **AcoustID**, computed with the **Chromaprint** library.

| Tool | Licence | What it actually gives you | Rate limits / gotchas | Fit for a YT-Music-link list |
|---|---|---|---|---|
| **MusicBrainz** (web service) | Data CC0, API free | MBID for recording/release/artist/work; ISRC list per recording; relationships (remixer, cover of) | **1 request/sec**, hard. Verified: over the limit it returns `503` with `Retry-After: 1`. Requires a descriptive `User-Agent`. Search is fuzzy and returns a `score` (0–100) — filter at ≥90 and check duration | **Yes — the backbone.** Query by `artist + recording + duration`; use ISRC to confirm |
| **AcoustID** + Chromaprint | Service: free, **non-commercial only**. Chromaprint lib: LGPL-2.1 | Fingerprint → MBID with confidence score. Identifies audio even when tags are garbage | **3 req/sec per user**; **user key required for lookups from 2027-01-01** (error code 21); commercial use needs a paid arrangement | Only if you have the audio. Useless for a link list |
| **MusicBrainz Picard** | GPL-2.0, active (pushed 2026-12-06) | GUI tagger: AcoustID fingerprinting, MBID tagging, cover art, scriptable | Desktop app, no headless batch mode worth scripting | No — but it's the reference for what "correct tagging" means |
| **beets** | MIT, very active (pushed 2026-12-07, 16k★) | The library manager. `chroma` plugin = AcoustID; `mbsync` = MBID sync; `lyrics` plugin has an **LRCLIB backend with synced-lyrics support** | **`bpm` plugin is tap-tempo only** — beets does not detect BPM. No key-detection plugin at all. Plugin ecosystem is the point, not the core | Partial — great for local files, nothing for links |
| **DroppedNeedle** | **AGPL-3.0**, very active (pushed 2026-12-07, 1.6k★) | **Not a tagger.** Self-hosted music *request/acquisition* app: search MusicBrainz → fetch via slskd/SABnzbd/NZBGet/Deemix → file into library → stream | AGPL. Docker-first. It's a Lidarr replacement | **No** — wrong category. Worth knowing only because you'll see it recommended alongside taggers |
| **MusicHoarder** | MIT, active daily (pushed 2026-12-06) | Scans a messy library, **identifies by actual audio**, enriches with MusicBrainz metadata, builds a clean copy, plus a player with synced lyrics. Self-described as fast-moving/rough | Young project, weekly breaking changes | **Yes, as a reference implementation** — MIT, modern, and it does exactly your identify→enrich step. Read its code before writing your own |

### What to actually do

```
YT Music link / search result
   └─ ytmusicapi → {title, artists[], album, duration, videoId}     [MIT, already in your bridge]
        └─ match: MusicBrainz recording search (artist + title + duration ±2s)
             └─ if score ≥ 90 and duration agrees → MBID + ISRC list
             └─ else: Deezer search (has ISRC) → ISRC → MusicBrainz lookup by ISRC
                  └─ else: review queue (never silently guess)
```

Deezer's API is the best free ISRC oracle here — verified live: `GET api.deezer.com/search?q=…`
returns `isrc` per track with no key. (Two things it does **not** give: usable BPM — see §2 — and
lyrics — the `/track/{id}/lyrics` endpoint is gone, verified `404`.)

**Pragmatic default:** MusicBrainz by ISRC as the spine, Deezer as the ISRC source when
MusicBrainz's fuzzy search is unsure, AcoustID only if you ever have local audio files.

**Best-in-class vs merely popular:** Picard is popular; MusicHoarder + MusicBrainz-by-ISRC is
what a 2026 tool should actually do. DroppedNeedle is popular and is not this problem at all.

---

## 2. Layer 2 — Audio analysis

### 2a. Commercial (what the money buys)

| Product | Version / date | Licence & cost | What it produces | 8 GB M1 |
|---|---|---|---|---|
| **Mixed In Key 11** | v11, features page updated **2026-10-08** | Proprietary, **one-time purchase**, two tiers (Standard / Pro) | **Key** (musical + Camelot), **BPM**, **Energy 1–10**, up to 8 auto cue points, tag writing, playlist tools. **Pro adds**: two-deck player, Mashup Mode, DJ Mix Mode (next-track suggestions), **stem separation (vocal/instrumental)**, pitch shifting, loops | Native, light. Stems need "additional hardware requirements" per their own page — assume Intel-class CPU or better |
| **rekordbox 7** | **7.2.20, released 2026-11-19** | Free tier is real; cloud/library tiers are subscriptions (their plan page lists several monthly tiers) | **BPM/Grid, Key, Phrase, and Vocal position analysis** — the most interesting analysis set in the market. Cloud analysis offloads to an AlphaTheta server when online. Auto-cue generation from phrase detection | Native ARM, fine |
| **Serato DJ Pro** | 4.x | **$299 perpetual**; free Practice Mode | BPM, key, beatgrid; **Serato Stems**; crate/library management | Native, fine |
| **Traktor Pro 4** | launched 2024-07, current 2026 | **$149** | BPM, key, **Flexible Beatgrids** (variable tempo), **stem separation** (iZotope RX-derived), Pattern Player | Native, fine |
| **VirtualDJ 2026** | v2026 | **Free for home use**; $4/mo Home; $199/yr or $299 Infinity for pro | **Stems 2.0 real-time separation**, fluid beatgrids (variable BPM), AI voiceovers, lyric waveforms | Native, fine |
| **Algoriddim djay Pro 6** | **launched ~2026-12-01** (5 days old) | £6.99/mo, £49.99/yr; free tier | **TrackSense** section detection, **Magic Cue Points**, Phrase Sync, **Automix 2.0**, **Neural Mix** (real-time stems) | Native, fine — this is the best Mac-native experience |
| **Rapid Evolution** | **could not verify 2026 state** | Historically free, GPL'd source | Key (incl. modal: dorian/phrygian/lydian…), BPM, beat intensity, ReplayGain; harmonic matching + set planning UI | Java; site unreachable from here, Wikipedia stale. Treat as legacy — do not design around it |
| **KeyFinder** (GUI) | 1.25 / 2.4, Nov 2024 | **GPL-3.0**, free | Key + Camelot, batch analysis, writes tags. Key only — no BPM, no energy | Light. Excellent free bulk key tagger |

**The genuinely best-in-class commercial feature is not key detection — it's rekordbox's
Phrase + Vocal analysis.** Nobody else gives you "here is the drop, here is where the vocal
enters" for free. That's the data a set sequencer actually wants.

**Mixed In Key's Energy 1–10 is the most-copied idea and the least-documented algorithm.** It is
a perceived-energy rating, not LUFS and not spectral flux; MIK does not publish it. If you clone
it, you are inventing your own metric — see §4.

### 2b. Open source

| Library | Licence | Produces | State | 8 GB M1 verdict |
|---|---|---|---|---|
| **Essentia** (MTG/UPF) | **AGPL-3.0**; **models CC BY-NC-SA 4.0** | Key + scale, BPM + beat positions, **danceability**, **mood** (happy/sad/aggressive/relaxed/party via MusiCNN), **loudness (EBU R128 LUFS)**, onset rate, tonal/chord features, full `MusicExtractor` | 2.1b6 (2026-05-19), active. **Ships `cp314-macosx_15_0_arm64` wheels** — installs cleanly on your Python 3.14 | Runs fine. **Licence disqualifies it for a public repo** (§7) |
| **librosa** | **ISC** | Onset/tempo (`beat_track`, `tempo`), chroma → key via your own Krumhansl profiles, spectral features, MFCC, RMS. **No pretrained mood/energy models. No built-in key estimator** | **1.0.1, 2026-11-12**, very active. Requires Python ≥3.12 | Best-in-class *plumbing*. Key accuracy is "write it yourself" tier (~70–80%) |
| **madmom** | BSD code, **CC BY-NC-SA models** | The 2016–2020 SOTA: DBN beat tracking, downbeats, tempo, chords, notes, key | **Effectively dead.** Last PyPI release **0.16.1 in 2018**; last commit 2024-08-25 ("NumPy compatibility"). No Python 3.12+ release; builds break on modern NumPy/Cython | **Do not build on it.** Its ideas live on in Beat This! |
| **Beat This!** (`CPJKU/beat_this`) | **MIT** | **Beats + downbeats**, ISMIR 2024 paper, no DBN post-processing. `pip install beat-this` 1.1.0 (2026-04-14), torch-based, CLI + Python API, models small/large | Active (2026-05), 514★ | Yes. Torch is the cost (see disk note) |
| **All-In-One** (`mir-aidj/all-in-one`) | **MIT** | **Structural segments** (intro/verse/chorus/bridge/outro) + beats + tempo, in one pass. Uses Demucs internally | 1.1.0, last push 2024-05. Quiet but working | Heavy: pulls torch + Demucs. Slow but feasible |
| **MSaf** (`urinieto/msaf`) | **MIT** | Structure/segmentation only, many algorithms (Foote, checkerboard, etc.) | **0.1.84, 2026-11-22 — actively maintained** | Light. Good if you want structure without Demucs |
| **aubio** | **GPL-3.0** | Onset, BPM, beat, pitch. No key, no mood | 0.4.9 (**2019**). Repo touched 2026-04 but no release in 7 years | Stale. librosa beats it |
| **Sonic Annotator + Vamp** | **GPL-2.0** (annotator, qm-vamp-plugins) | Batch CLI that runs Vamp plugins headless: **key, tempo, beats, bar/beat, tonal change**, plus Chordino (chords) and Silvet (melodic transcription) | Sonic Annotator last push 2025-05; qm-vamp-plugins last push **2021-06**; Sonic Visualiser repo active 2026-10 | Works, but you're scripting a 2021 plugin set through a 2025 wrapper |
| **libKeyFinder** (`ibsh/libKeyFinder`) | **GPL-3.0** | Key + Camelot only. Fast, accurate, the one Mixxx ships | **Last push 2020-11** — dead but frozen-stable | Light, fast, C++. Best accuracy-per-effort for key alone |
| **keyfinder-cli** (`evanpurkhiser`) | **GPL-3.0** | CLI wrapper over libKeyFinder → key string | 2026-11-10 | **The pragmatic key backend** — subprocess it, stay clean |
| **ifeelvoid/keyfinder** | **MIT** | macOS-native key + Camelot + BPM + **energy estimate** + suggested cues | 2026-12-06, 55★ (new) | Worth reading; young |

### What each attribute actually costs you

| Attribute | Best free option | Accuracy | Cost |
|---|---|---|---|
| **BPM** | Beat This! (or librosa `beat_track` for cheap) | High; Beat This! is SOTA for beat *positions* | seconds/track |
| **Key + Camelot** | keyfinder-cli (libKeyFinder) or KeyFinder GUI | High (~85%+ on EDM; worse on jazz/classical) | <1 s/track |
| **Beat grid / downbeats** | Beat This! | SOTA | ~2–5 s/track |
| **Structure / phrases** | All-In-One (best) or MSaf (lightest) | Good on 4/4 dance music, mediocre elsewhere | minutes/track (All-In-One) |
| **Energy** | Nothing standard. Essentia `Danceability` + RMS/LUFS + spectral flux → your own 1–10 | Invented metric | trivial |
| **Mood** | Essentia MusiCNN (NC-licensed) or your own CLAP embeddings | Weak-to-ok | trivial |
| **Loudness/LUFS** | librosa/pyloudnorm (MIT), or `ffmpeg -af ebur128` | Exact (it's a standard) | trivial |
| **Vocal presence** | Demucs → vocal stem RMS; or rekordbox if you just want to look | Good | seconds–minutes |

**Best-in-class vs merely popular:** Essentia is the most *recommended* and the wrong licence.
Beat This! is the actual state of the art and nobody outside MIR knows about it. madmom is still
in every tutorial and has been dead since 2018.

---

## 3. Layer 3 — Lyrics and metadata

| Source | Licence / cost | Synced lyrics? | What I verified | Verdict for a public repo |
|---|---|---|---|---|
| **LRCLIB** | Free, no key, community DB | **Yes — LRC timestamps, plus a `hasWordSync` flag and a `lyricsfile` YAML with word-level timings** | Live `GET /api/get?artist_name=Radiohead&track_name=Creep` → `syncedLyrics: "[00:19.16] When you were here before…"`, `hasWordSync: True`, `duration: 239`. Rate limits: ~45 req/min generic, ~90 identified by `User-Agent`, ~180 with a registered `Lrclib-App-Id` | **The answer.** Word-level timing is exactly what a mashup tool needs. **No stated data licence** — fetch at runtime, never bundle a lyrics DB |
| **Genius** | Free API, **no commercial use without a licence** | No | Official docs: "Commercial use of the Genius API is not allowed without a license"; the API **does not serve full lyric text** (only metadata + URL) | Metadata only. Scraping the page = ToS violation. Avoid |
| **Musixmatch** | **Paid**: $49/mo Basic (5k calls/day, 500 lyrics calls/day), $199/mo Grow. ToS: **non-commercial** | Yes (rich sync is their product) | Pricing page live; docs explicitly say terms are "FOR NOT COMMERCIAL USE" | Overkill and a ToS trap |
| **lyrics.ovh** | Free, no key | **No** — plain text only | Live: `200` in 0.57 s, returns lyrics **with profanity censored** (`****ing`), so it's a scrape of something else | Unattributed scraping. Fine for personal scripts, bad to ship |
| **Deezer API** | Free, no key | No | **`/track/{id}/lyrics` returns `404` — the endpoint is gone.** Track object still has `isrc`, `gain` (verified −12.4 dB), `duration` | Useful for ISRC + gain, useless for lyrics |

**What this means for mashups:** LRCLIB's `lyricsfile` (word-level timings) is the single most
valuable free dataset in this whole research. You can align a vocal phrase to a beat grid without
any forced-alignment model at all.

**ToS trap to name explicitly:** the lyrics *text* is copyrighted regardless of which API hands
it to you. No free API grants redistribution rights. Runtime fetch + local cache = defensible
personal use. Bundling a lyrics database in your repo, or serving lyrics to other people from
your app = a takedown waiting to happen. Design so the repo contains **no lyrics**, only code.

---

## 4. Layer 4 — Set building and sequencing

### The rules everyone codes against

Camelot notation: 12 numbers × A (minor) / B (major). Verified against Mixed In Key's own book:

| Move | Rule | Effect |
|---|---|---|
| Same key | 8A → 8A | Seamless |
| ±1 same letter | 8A → 7A / 9A | Safe, "adjacent" |
| Switch letter | 8A → 8B | Safe — relative major/minor |
| Diagonal | 8B → 9A, 8A → 7B | Good; **+1 when going B→A, −1 when going A→B**. (8B → 7A does *not* work — dissonant) |
| **Energy boost +2** | 5A → 7A | **+2 semitones up — the classic lift.** "Safer" than +1 |
| **Energy boost +7** | 2A → 9A | +1 semitone up |
| **+4 (Guetta)** | 10B → 2B | Deliberately dissonant, works on simple melodies only |
| Tempo | ≤ ~4 BPM delta without pitching, or ±6% with keylock | — |

### How the tools actually order a set

| Tool | Algorithm, as documented | Notes |
|---|---|---|
| **DJ.Studio — "Harmonize"** | Two phases. **Order:** score every pair on key + BPM, weight them with a **BPM↔key balance slider**, honour an **ascending/descending tempo** constraint, allow **locking the first and last track**. **Transitions:** each blend is placed at the outgoing track's *outro* overlapping the next track's *intro*, tempo-synced, using presets (Bass swap, Crossfade, High-to-low, Echo out) with 2–16 bar lengths. A **Match column** (green/yellow/blue/red) exposes the score, and a **"Solver"** searches your library for a track that bridges a red gap | The only commercial product that documents its ordering honestly. Key modes: **Fuzzy** (closely related keys — for live sets) vs **Mood** (bold key changes — for studio mixes). ~$169 one-time for Pro + Stems (their own price guide) |
| **Mixed In Key** | Does not order sets. **Pro's DJ Mix Mode** suggests next tracks and **Mashup Mode** suggests vocal/instrumental pairings; you audition on two decks | Suggestion engine, not a sequencer |
| **rekordbox / Serato / Traktor / VirtualDJ / djay** | No set-level ordering. djay Pro 6's **Automix 2.0** and VirtualDJ's automix do *transition-level* blending of a playlist you already ordered | These solve "play these in order smoothly", not "what order" |
| **Mixxx AutoDJ** | Queue-based: you add tracks, it crossfades with configurable fade modes. **No key/BPM-aware ordering** | The only serious OSS DJ app — and it confirms the gap |
| **Rapid Evolution** | Its distinguishing feature *was* set planning + a personal "mixing journal" of good pairings, plus modal key detection | Unverifiable in 2026 — do not build on it |

### Algorithm choices beyond naive BPM matching

There are five real families, in ascending order of effort:

1. **Greedy harmonic walk.** At each step pick the un-played track with the best Camelot distance
   then the closest BPM, within a tempo window. Trivial, produces "fine" sets, gets stuck.
2. **Beam search / A\* over the track graph.** Keep the best *k* partial orderings, score with a
   weighted sum (key distance, |ΔBPM|, energy delta vs target curve, artist/genre repetition
   penalty, vocal collision penalty). Cheap, dramatically better than greedy, ~200 lines. **This
   is the sweet spot.**
3. **Global optimisation (TSP-like / DP).** Vande Veire & De Bie's automatic-DJ work optimises
   playlist order *and* crossfade points jointly. Exact for small sets, NP-hard beyond ~15 tracks
   — use it to re-order a chosen subset.
4. **Energy-curve fitting.** Define a target curve (warmup → build → peak → release), then fit the
   order to it by DP on (position, energy bucket). This is what makes a set feel *designed*; it's
   also the part no free tool exposes.
5. **Embedding + clustering.** AudioMuse-AI (AGPL) does this with CLAP embeddings + IVF nearest
   neighbour indexes to build "song paths" and mood clusters. Good for *discovery* and for
   "find me something that sounds like this but isn't by the same artist"; not a substitute for
   harmonic rules.

**LLM-driven sequencing** exists mostly as thin wrappers (e.g. `creazy231/ai-dj-sets-public`,
`kckDeepak/AI-DJ-Mixing-System` — both MIT, both small). The pattern that works: **the LLM picks
and explains; the deterministic scorer enforces the rules.** Never let the model emit the order
directly — it will hallucinate a Camelot relationship. Give it the candidate list with scores
pre-computed and let it choose among the top *k*.

**Best-in-class vs merely popular:** DJ.Studio's Harmonize is best-in-class and closed.
Everything open source is either a transition engine (Mixxx, openDJ, Backspn) or a similarity
search (AudioMuse). **No open-source set sequencer with an energy curve exists.** That is the
hole in the market you can fill.

---

## 5. Layer 5 — Mashup

### 5a. Stem separation

| Model / tool | Licence | Quality (MUSDB18 SDR) | 8 GB M1 reality |
|---|---|---|---|
| **HTDemucs** (`adefossez/demucs`) | **MIT**, active (pushed 2026-10-26, 3.7k★), PyPI 4.1.0 (2026-07-11) | ~9.0 dB vocals. The practical default | **The one to use first.** CPU works, ~1–3 min per 4-min track *(estimate — not measured on your box)*. Model ~80 MB |
| **BS-RoFormer** (`lucidrains/BS-RoFormer`, MIT) / **Mel-Band RoFormer** | **MIT** code; weights vary — **check each checkpoint's licence** | Best-in-class: vocals ~11.1 dB, bass **11.28 dB vs 8.6 for htdemucs**. Small variant ~9.80 dB with no extra training data | 5–20× slower than htdemucs on CPU → **15–40 min/track** *(estimate)*. Practically needs a GPU; on an 8 GB M1 this is a batch-overnight job, not interactive |
| **Music-Source-Separation-Training** (`ZFTurbo`) | **MIT**, active 2026-12-02 | The *harness* that runs RoFormer/MDX/Demucs checkpoints with one CLI. This is how people actually deploy RoFormer | Same cost as the model it runs. Best "one interface, many models" option |
| **UVR5 GUI** (`Anjok07/ultimatevocalremovergui`) | **MIT**, 27.5k★, active 2026-10 | GUI over Demucs v3/v4 + MDX23C + RoFormer. **macOS arm64 build exists (Big Sur+)** | The friendliest path to good stems on your Mac. Tagged release is v5.6 (2023-09); repo is far ahead of the tag — use the GitHub build, not the old release |
| **MDX-Net** (`kuielab/mdx-net`) | MIT | Mid-tier; superseded by RoFormer | — |
| **Spleeter** (Deezer) | MIT | ~5.9 dB. **Effectively dead**: last GitHub release **v2.3.0 (2021-09)**; recent commits are README edits; PyPI pins **Python <3.12**, so it cannot run on your 3.14 without a second interpreter | Do not use. Historically important, currently a trap |
| **Logic Pro stem splitter** | Proprietary (you own Logic) | Good, on-device, one click | Zero setup if you already own Logic — but not scriptable, so it can't be part of a repo |

### 5b. Time-stretch and pitch-shift

| Library | Licence | Quality | Notes |
|---|---|---|---|
| **Rubber Band Library** | **GPL-2.0** (commercial licence from Breakfast Quay) | **Best free quality.** Formant-preserving, R3 engine | **Licence poison if linked.** CLI subprocess = the standard workaround |
| **SoundTouch** | **LGPL-2.1** | Mediocre — audible artefacts on big stretches | LGPL is *linkable* from a proprietary/MIT project if you keep it as a separate shared lib |
| **librosa** (`effects.time_stretch`, `pitch_shift`) | **ISC** | Phase vocoder — smeary, fine for ±5%, bad for ±15% | Zero-dependency fallback |
| **zplane élastique** | **Commercial SDK** | Industry standard (used inside Traktor/Serato-class products) | Not an option for a free repo |
| **pyrubberband** | ISC wrapper, GPL-2.0 backend | Convenience wrapper over the CLI | Wrapper licence is fine; the binary isn't |

### 5c. Beat alignment and tempo matching

The honest recipe for a mashup engine:

1. Separate both tracks (Demucs → vocals of A, instrumental of B).
2. Beat-track **both stems** with Beat This! (downbeats matter — you want bar-aligned, not just beat-aligned).
3. Choose an anchor: a **downbeat** in A's vocal phrase and a **downbeat** in B's first chorus/drop.
4. Compute the tempo ratio; if it's outside ±8%, pick a different section or accept the artefact.
5. Time-stretch the vocal to the instrumental's tempo (Rubber Band, `--pitch 0` to preserve pitch).
6. Pitch-shift the vocal by the Camelot-compatible semitone delta (Rubber Band `--pitch`, or do it
   in one pass) so the keys agree. **This is the step amateurs skip and it's why their mashups
   sound wrong.**
7. Align by cross-correlating onset envelopes around the anchor, then trim to bar boundaries.
8. Mix with a real gain-staging pass — `automix-toolkit` (Apache-2.0) is the reference for that.

### 5d. Existing auto-mashup projects

| Project | Licence | State |
|---|---|---|
| **AutoMashup** (`ax-le/automashup`) | **BSD-3**, GRETSI 2025 paper | Real research implementation: automatic **song-pair selection** + blending, FMA dataset, published examples. Pins **Python 3.10**, and the authors say plainly that the output "is still far from professional audio quality" |
| **AutoMashupper** (`migperfer`) | No licence file | Older tool, 21★ |
| **`everyone-a-dj`** | No licence | Toy |

**Read `ax-le/automashup`'s song-selection module.** That's the interesting part — how to decide
*which two songs* will mash up, using key + tempo + structure compatibility. BSD-3 means you can
lift it into an MIT repo.

**Hardware honesty:** stem separation is the only genuinely heavy thing in this entire project.
Torch alone is ~2.5 GB installed; RoFormer checkpoints add 1–2 GB. With 18 GB free you can do it,
but you'll be pruning. **Recommendation: keep htdemucs as the default and make RoFormer an opt-in
"better, slower" mode**, and never run either as an always-on service — batch it.

---

## 6. What a clone would look like — open-source parts only

### Shape

```
djset/
  ingest/      ytmusic link list → track records            (ytmusicapi, MIT)
  identify/    fuzzy match → MBID + ISRC                    (MusicBrainz, Deezer)
  enrich/      lyrics + synced LRC                          (LRCLIB)
  analyze/     adapter interface → {bpm, key, camelot, beats, downbeats,
                                    segments, loudness, energy, vocal_spans}
      ├── adapter_librosa.py      ISC      always available, no models
      ├── adapter_beatthis.py     MIT      beats/downbeats (torch)
      ├── adapter_keyfinder.py    GPL-3.0  key via SUBPROCESS (keyfinder-cli)
      ├── adapter_allinone.py     MIT      structure (torch + demucs)
      └── adapter_essentia.py     AGPL     OPTIONAL, user-installed, never shipped
  sequence/    the actual product
      ├── scorer.py     camelot distance, ΔBPM, energy delta, artist repetition
      ├── search.py     beam search over the track graph
      ├── curve.py      target energy curve + DP fitting
      └── explain.py    LLM picks among top-k with scores pre-computed
  mashup/
      ├── stems.py      demucs (MIT) | roformer via MST (MIT), subprocess
      ├── stretch.py    rubberband CLI (GPL binary) | librosa fallback (ISC)
      └── align.py      Beat This! downbeats + onset cross-correlation
  store/       SQLite: one row per track, JSON blob per analyzer run
  cli.py
```

### The licence architecture that keeps the repo publishable

The rule that makes this work: **in Python, `import` is linking.** So:

- **In-process (must be permissive):** librosa (ISC), ytmusicapi (MIT), MusicBrainz client,
  your own scoring code, SQLite.
- **Subprocess (arm's-length, the accepted escape hatch):** keyfinder-cli, rubberband, ffmpeg,
  demucs, RoFormer harness. You invoke a binary; you don't link it. This is how essentially every
  permissively-licensed media tool in existence uses ffmpeg.
- **Never in-process:** Essentia (AGPL), aubio (GPL-3.0), madmom (NC models), anything CC BY-NC.
- **Never bundled:** model weights with NC terms, lyrics text, audio.

Ship the repo **MIT** (matching his other repos), with an `EXTRAS.md` that says "these optional
backends are GPL/AGPL; if you enable them your *installation* is governed by their licences, not
this repo's."

### Two build tiers

| Tier | Scope | Effort | Runs on 8 GB M1? |
|---|---|---|---|
| **v1 — "set maker"** | ingest → identify → enrich (LRCLIB) → analyze (librosa + keyfinder-cli + Beat This!) → beam-search + energy-curve sequencer → export (M3U, rekordbox XML, Spotify/YT playlist) | Small. Days, not weeks. This is the differentiating part | Easily |
| **v2 — "mashup"** | + demucs stems, Rubber Band stretch, key-matched pitch shift, downbeat alignment, render | Medium. The audio engineering is where the bugs live | Yes, batch-only |

### What not to build

- **Don't write an analyzer.** librosa + Beat This! + keyfinder-cli cover everything except mood,
  and mood is a vibe, not a measurement.
- **Don't write a DJ player.** Mixxx already is one, GPL-2.0, and it reads your exports.
- **Don't write a GUI first.** A CLI + CSV/M3U out is enough to prove the sequencer is good, and
  it's the part you can't buy.

---

## 7. Licensing — the poison list

Ranked by how badly it hurts a repo you intend to publish.

### 🔴 Disqualifying for a public repo

| Thing | Licence | Why it poisons |
|---|---|---|
| **Essentia models** | **CC BY-NC-SA 4.0** | **NonCommercial + ShareAlike.** No commercial use, and derivatives must carry the same terms. Bundling or redistributing them in an MIT repo is a straight violation. Verified in `MTG/essentia-models/LICENSE` |
| **Essentia library** | **AGPL-3.0** | Network-copyleft. Import it and your whole program is AGPL — and AGPL's network clause means even a *hosted* instance owes source. Fine only if you're willing to make the entire repo AGPL |
| **madmom models** | CC BY-NC-SA | Same NC problem, plus the library is unmaintained |
| **Genius API** | ToS: no commercial use; no lyric text | Not a code licence — a contract. Scraping around it is worse |
| **Musixmatch** | ToS: non-commercial, paid tiers | Same class of problem |
| **Lyrics text generally** | © the publisher | The database licence is irrelevant; the words are copyrighted. Never ship a lyrics DB |

### 🟠 Makes the repo GPL (fine if you accept it, fatal if you don't)

| Thing | Licence | Note |
|---|---|---|
| **Rubber Band Library** | **GPL-2.0** | The best free stretcher. Linking → your repo is GPL. CLI subprocess → arm's-length. Commercial licence available if you ever want to relicense |
| **libKeyFinder / keyfinder-cli** | **GPL-3.0** | Same story. It's the best key detector per effort — subprocess it |
| **aubio** | GPL-3.0 | Stale anyway |
| **Sonic Annotator + qm-vamp-plugins** | GPL-2.0 | Fine as a subprocess |
| **Mixxx** | GPL-2.0-or-later | If you fork it, the fork is GPL. That's normal and acceptable |
| **Picard** | GPL-2.0 | Desktop app; irrelevant unless you fork it |

### 🟡 API terms that constrain a *shipped* app (not a personal one)

| Thing | Constraint |
|---|---|
| **AcoustID** | **No commercial use. 3 req/sec. User key required for lookups from 2027-01-01** |
| **MusicBrainz** | 1 req/sec, real `User-Agent`, no bulk scraping. Data itself is CC0 |
| **LRCLIB** | Rate limits by identification level; **no stated data licence** |
| **Deezer** | Free for non-commercial; `bpm` field is unreliable (verified `0`/`null`) |
| **YouTube Music** | `ytmusicapi` is MIT, but YT's ToS governs the data. Personal use only — do not build a public service on it |

### 🟢 Safe to build on

**MIT:** demucs, beat_this, all-in-one, msaf, beets, ytmusicapi, UVR, BS-RoFormer (code),
MST, MusicHoarder, `ifeelvoid/keyfinder`, pyloudnorm
**ISC:** librosa, pyrubberband
**BSD-3:** AutoMashup
**LGPL-2.1:** SoundTouch (linkable if kept as a separate shared library)
**CC0:** MusicBrainz data
**Apache-2.0:** basic-pitch, automix-toolkit

### The one-paragraph version for the README

> This repo is MIT. It does not vendor any AGPL or non-commercial code or model weights. Optional
> backends that are GPL or AGPL (keyfinder-cli, rubberband, Essentia) are invoked as separate
> executables and are the user's own installation choice. Lyrics are fetched at runtime from
> LRCLIB and are never redistributed. No audio is bundled.

---

## 8. What I could not verify — do not treat these as facts

| Claim | Status |
|---|---|
| Mixed In Key 11 exact price | **Unverified.** Their shop page is JS-rendered; I could not read a number. Tiers are confirmed one-time purchase, prices are not |
| Rapid Evolution's 2026 state | **Unverified.** `rapid-evolution.com` was unreachable from this host (DNS resolved to a private range); Wikipedia is stale. Last confirmed version 3.2. Treat as legacy |
| Demucs / RoFormer wall-clock on *your* M1 8 GB | **Estimates**, derived from model size and CPU-vs-GPU ratios, not measured. I did not install torch (2.5 GB, and you asked me not to) |
| SDR numbers for Mel-Band RoFormer | From a secondary blog (2026-06); the vocals ~11.1 dB / bass 11.28 dB figures for BS-RoFormer came from a 2026-04 comparison post, not the MUSDB leaderboard itself |
| rekordbox / Serato / Traktor exact analysis granularity | Read from vendor pages and the rekordbox 7 manual; feature *names* are solid, per-version detail may have moved |
| LRCLIB's data licence | **Not stated anywhere I could read** (docs.txt has no licence section; the dumps page is JS-rendered) |
| Sonic Visualiser's current version number | Repo active 2026-10, GPL-2.0, but I could not parse a version from the site |
| AcousticBrainz as a data source | **Dead as an API** — `api.acousticbrainz.org` does not respond; the site itself says the project ran "between 2015 and 2022". Static dataset downloads may still exist. **Do not design around it** |

---

## 9. Sources (all read 2026-12-06)

- GitHub REST API — licence, `pushed_at`, stars, archived flag for every repo named above
- PyPI JSON API — versions, upload dates, `requires_python`, wheel platform tags
- `MTG/essentia-models/LICENSE` — the CC BY-NC-SA 4.0 model licence
- `acoustid.org/webservice` — usage guidelines, 3 req/s, 2027 user-key requirement
- `lrclib.net/docs.txt` + live `/api/get` probe — synced + word-level lyrics, rate limits
- Live probes: `musicbrainz.org/ws/2` (503 + Retry-After at 1 req/s), `api.deezer.com`
  (`isrc` present, `bpm: 0`, `/lyrics` → 404), `api.lyrics.ovh` (200, censored text)
- `mixedinkey.com/features/` (updated 2026-10-08) and `mixedinkey.com/book/use-advanced-harmonic-mixing-techniques/`
- `rekordbox.com/en/support/information/` — 7.2.20, 2026-11-19; rekordbox 7 manual (BPM/Grid, key, phrase, vocal)
- `dj.studio/automix` — the Harmonize ordering algorithm, in detail
- `beets.readthedocs.io` — plugins index, `bpm`, `lyrics`, `chroma`
- `CPJKU/beat_this` README — ISMIR 2024, torch, MIT
- `ax-le/automashup` README — GRETSI 2025, Python 3.10 pin, quality caveat
- `DroppedNeedle` / `MusicHoarder` READMEs
- `github.com/anjok07/ultimatevocalremovergui` + macOS arm64 build reports
- `clubdjsoftware.com` 2026 price comparison (Traktor $149, Serato $299, VirtualDJ tiers)
- `crackmagazine.net` / `macrumors.com` — djay Pro 6 launch, ~2026-12-01
- Local: `music --json yt search` against the real bridge, confirming the field set
  (`title`, `artists`, `album`, `duration`, `videoId` — no ISRC, no MBID, no BPM)
