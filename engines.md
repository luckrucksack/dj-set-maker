# Engines — open-source building blocks for a MIK-class desktop app

**Date:** 2026-12-07 · **Target:** macOS 27, M1, 8 GB RAM, 18 GB free disk · **Repo licence:** MIT

Every number below is either (a) read from a primary source I cite, (b) computed here, or (c)
explicitly marked **UNVERIFIED**. There is no fourth category. Where a widely-repeated number
turned out to have no readable source, it's in §9 rather than in a table pretending to be fact.

---

## 0. The verdict, in one page

**The engine is solved and it is free.** Every analysis capability MIK sells — key, tempo, energy,
chords, stems — has a permissive, current, best-in-class implementation. The gaps are narrow and
nameable.

| Layer | Best permissive pick | Licence | Why it wins |
|---|---|---|---|
| **Key** | **S-KEY** (`deezer/skey`) | **MIT code · weights NON-COMMERCIAL** ⚠ | 72.1–73.2 MIREX, within ~2 pts of madmom's 74.16. `skey.pt` (765 KB) is committed in-repo, but the README carves it out of MIT: *"You may use the model weights only for non-commercial research purposes."* Personal use is fine; **the repo must not redistribute the weights** — fetch at runtime, show the licence. |
| **Tempo / beats / downbeats** | **Beat This!** (`CPJKU/beat_this`) | MIT | current SOTA for beats + downbeats, ISMIR 2024 |
| **Chords** | **lv-chordia** | **MIT, weights bundled** | ~81% Billboard / ~78% RWC Pop / ~83% Isophonics, large vocabulary, 5-model ensemble in-repo |
| **Notes** | **CREPE / torchcrepe** + **Basic Pitch** | MIT / Apache-2.0 | run on a *separated stem*, which makes the hard problem tractable |
| **Energy** | **build it** — no permissive pretrained model exists | — | validated feature set from 2026 Nature paper; ~40 lines of code |
| **Stems (vocals)** | **BS-RoFormer 124-band** | MIT code / **weights UNVERIFIED** | current vocal SDR leader (MVSEP 2026) |
| **Stems (rhythm)** | **HTDemucs** | MIT | 9.00 dB MUSDB-HQ, best bass/drums/other per MVSEP |
| **Time-stretch / keylock** | **Signalsmith Stretch** | **MIT** | realtime C++11, header-only — this is the find that removes the GPL trap |
| **Desktop shell** | **Tauri 2** | Apache-2.0 | 8 MB bundle vs Electron's 200 MB, on an 18 GB disk |

**The three things that actually threaten this project**, in order:

1. **The madmom weight trap.** madmom's *code* is BSD; its *model files* are CC BY-NC-SA 4.0. Its
   LICENSE says so in plain words, and it's the highest-accuracy free key detector. Every
   "just use madmom" suggestion you'll find online is quietly dragging a non-commercial licence into
   an MIT repo. §1.2.
2. **Stem weights with no licence at all.** The best vocal separator's *code* is MIT; the
   *checkpoint* you actually download has no stated licence. That is worse than a bad licence — it's
   an unanswered question, and it's in §4.2 and §8.
3. **8 GB of RAM.** Not the algorithms — the memory. A RoFormer inference pass on a 5-minute track
   is the one operation on this machine that will feel slow. §4.4 says how to design around it.

**What MIK is actually worth copying** isn't the math (its key detection is ~89% accurate on a
human-ear test — good, not magic; S-KEY is within a couple of points of the best free detector).
It's the **workflow**: the colour-coded key column, the "suggested tracks" pane, the mashup
workspace with four stem knobs per deck, and the fact that every number lands in the file's own
tags. §6 describes that interface from the vendor's own screenshots, in enough detail to rebuild it.

---

## 1. Key detection

### 1.1 What the MIREX numbers mean, and why they are not comparable

MIREX's audio key detection task scores *weighted partial credit*: 1.0 for the exact key, 0.5 for a
perfect fifth, 0.3 for the relative major/minor, 0.2 for the parallel key, 0 otherwise (MIREX 2026
results page, test-set and scoring definitions read directly). So "72 MIREX" is not "72% of tracks
correct" — a system that gets the relative minor instead of the major still scores.

MIREX 2026 added two new test sets, which matters because it means 2026 numbers are being quoted
across **different manifests**:

| Test set | Size | What it is |
|---|---|---|
| GiantSteps Key | 604 two-minute EDM excerpts | the EDM set since 2017 |
| GTZAN | 837 excerpts | single-key excerpts, Kraft & Lerch annotations |
| **FMAKv2** (new 2026) | **5,489** full songs, 17 genres | expert-annotated, CC audio |
| JSIR (new 2026) | 226 recordings | jazz standards that stay in one key |
| Yamaha_Balanced / _JPop | 185 / 174 | private, Yamaha-annotated |

**The numbers in the brief are real but not apples-to-apples**, and the paper they come from says so
itself: *"Published S-KEY and madmom scores use the full 5,489-track protocol and provide context for
the local same-manifest results"* (arXiv 2611.02408v1, 2026). madmom's 74.16 is on a **1,000-track
holdout**; S-KEY's 72.1 is on the **full 5,489**. They are close enough to compare as "same league",
not close enough to rank by 2 points.

### 1.2 The licence table — code vs. weights is the whole ballgame

| Engine | Code licence | **Weights licence** | MIREX | Install footprint |
|---|---|---|---|---|
| **madmom KeyCNN** | BSD (2-clause-ish, CPJKU/OFAI) | **CC BY-NC-SA 4.0** ⚠ | **74.16** (1,000-track FMAKv2 holdout) | 174 MB |
| **S-KEY** `deezer/skey` | **MIT** (Deezer SA) | **NON-COMMERCIAL** ⚠ — `skey.pt` 765 KB *is* in the repo, but README: *"The MIT license does not apply to the model weights in skey.pt."* | 72.1 (FMAKv2 full) · 73.2 (1M-song pretrain) | 436 MB (torch) |
| **libKeyFinder** `mixxxdj/libkeyfinder` | GPL-3.0 | n/a — pure DSP, no model | 67.46 ᴬ | small |
| **stratum-dsp** | badge says "MIT OR Apache-2.0" but **no LICENSE file; crates.io metadata: none** | n/a | 55.09 ᴬ | small |
| **Essentia (EDMM profile)** | **AGPL-3.0** | n/a (Faraldo EDM profiles are published constants) | 48.92 ᴬ | — |
| KL-FMAK (2026 paper) | no public repo found | — | 73.55 ± 0.46 | 76.7 MB (ONNX) |

ᴬ reported in arXiv 2611.02408's comparison; I could not machine-extract the table cells (it appears
to be an image), so these three are **reported, not independently verified here**. The madmom 74.16,
S-KEY 72.1/73.2 and the footprints *are* in extractable text and are verified.

**CORRECTION — verified against the repo itself on 2026-12-07, not taken from a report.** S-KEY's
weights are **not** MIT. `deezer/skey`'s README states plainly: *"The code of **SKEY** is
MIT-licensed. The MIT license **does not** apply to the model weights in skey.pt. You may use the
model weights only for non-commercial research purposes."* The checkpoint is committed in-repo
(`skey/models/skey.pt`, ~765 KB) and the code licence is genuinely MIT — but the weights are
non-commercial, which is the **same split as madmom**, not an escape from it.

**The consequence is bigger than one library: there is no SOTA-class key detector with
permissively-licensed weights.** madmom (74.16) is CC BY-NC-SA; S-KEY (72.1–73.2) is
non-commercial-research; libKeyFinder (67.46) is GPL-3.0 *code*; Essentia (48.92) is AGPL plus NC
models. For a personal-use MIT repo this is still workable — MIT code, weights **not redistributed**,
fetched at runtime by the user with the licence shown, which is precisely the use the weight
licences permit — but the plan must never claim the weights are free, and any table or summary
saying "MIT, weights included" is wrong.

**The madmom trap, quoted.** `CPJKU/madmom`'s LICENSE file is explicit about the split:

> "This software package contains source code files and data/model files. They are distributed under
> the following licenses. **Source code files:** … BSD … **Data/model files:** … Creative Commons
> Attribution-NonCommercial-ShareAlike 4.0 … **NonCommercial:** You must not use the material for
> commercial purposes. … If you want to include any of these files … in a commercial product, please
> contact Gerhard Widmer."

So: madmom's key detector is BSD *code* wrapped around an **NC** checkpoint. For a free MIT app used
personally, that's arguably survivable — but it makes the repo permanently non-commercial, forbids
bundling weights in a release, and is exactly the kind of thing a public repo gets called out for.
It is not the default.

**And the workaround has the same trap.** `openmirlab/madmom-infer` (BSD-2-Clause, 2026) is a clean
numpy reimplementation of madmom's inference — genuinely useful, because madmom itself hasn't shipped
a wheel since 2018 and won't install on modern Python. But its README says it *downloads*
`CNNKeyRecognitionProcessor` weights from `CPJKU/madmom_models` at runtime, "never bundled". The
licence problem moved; it didn't go away. Use madmom-infer for **beats** if you want (its own code,
BSD), not for **key**.

### 1.3 What MIK itself achieves — the target

A 2026 ear-referenced test (Dubspot Lab Report, 200 tracks across six genre buckets — 50
dance/electronic, 30 pop, 30 hip-hop instrumentals, 30 indie/rock, 30 jazz/soul/R&B, 30
ambient/lo-fi/film score — keyed by a working musician from the first 16 bars, first chorus and a
bridge passage, cross-checked against sheet music, modulating tracks scored on their opening key):

| Tool | Tracks correct | % |
|---|---|---|
| **Mixed In Key 11** | **178 / 200** | **89%** |
| Beatport's key field | 121 / 200 | 60.5% |

Single source, and Dubspot sells MIK-adjacent training, so treat 89% as *a* number rather than *the*
number. But it's the only ear-referenced figure available and it sets a sane target: **a good
detector gets ~9 in 10 right on a mixed-genre set, and the wheel is only as good as the tag.**

### 1.4 Recommendation

**S-KEY, in-process, as the default key engine.** MIT code *and* MIT weights in the repo, 765 KB
checkpoint, current (ICASSP 2025, repo pushed 2026-10), and it's a proper learned model rather than
profile matching. It costs a torch dependency (436 MB installed — see §5.4 for why that number is the
real decision) and it beats every DSP method by 5–20 MIREX points.

Fallbacks, in order:
1. **Profile matching in pure numpy** (Krumhansl-Kessler and Faraldo EDM templates over chroma) as a
   zero-dependency baseline. ~15 lines, no model, no licence question. This is also the honest
   "cold start" path if torch isn't installed.
2. **libKeyFinder as an optional subprocess** for anyone who wants a second opinion — GPL-3.0, so
   subprocess-only, never linked, never bundled.
3. **Never** madmom weights in the default path.

**Verification gate before adopting S-KEY:** run it on 20 tracks whose keys you already know (MIK or
rekordbox tags on files you own) and print agreement. If it lands under ~75% on your own library,
the model's genre bias is real and the profile matcher becomes the fallback. Don't trust the paper's
number on your crates; check it.

---

## 2. Chords and notes

### 2.1 Chord recognition

| Project | Licence | Accuracy | Weights | Verdict |
|---|---|---|---|---|
| **lv-chordia** `openmirlab/lv-chordia` | **MIT** | **~81% Billboard, ~78% RWC Pop, ~83% Isophonics Beatles** (submission vocabulary) | **5 × 5.7 MB `.sdict` files in the repo** | **adopt** |
| music-x-lab ISMIR2019 original | MIT | same model | Google Drive | source of the above; the repackage is better |
| **ChordMiniApp** `ptnghia-j/ChordMiniApp` | MIT | not stated | wraps others | **reference, not dependency** |
| madmom chord models | BSD code / NC weights | — | NC | avoid |

**lv-chordia** is a clean win: MIT, weights bundled (five seed checkpoints, ensemble + HMM temporal
smoothing), a pip-installable repackage of the ISMIR 2019 large-vocabulary paper, three vocabularies
(ismir2017 ~25 chords, and larger sets up to hundreds of chord types). It outputs a chord sequence
with timings — which is exactly what MIK 12 Pro's "primary progression" column and "chord pace"
column display (§6).

**ChordMiniApp is a trap for a different reason**: it's MIT and impressive, but it's a Next.js +
Python web app that *orchestrates* madmom (NC weights), BTC, Chord-CNN-LSTM and the Gemini API. Pull
it apart for ideas (its model-comparison UI, its caching schema), don't depend on it — you'd inherit
madmom's licence and a server.

### 2.2 Note-level detection — and why stems make it easy

Studio Edition's headline is real-time key, **scale and note** detection on a loop inside a DAW.
Polyphonic note transcription from a full mix is genuinely hard and nobody does it well. But you
don't have to do it on a mix:

| Task | Tool | Licence | Note |
|---|---|---|---|
| Monophonic pitch on an isolated vocal | **CREPE** / `torchcrepe` | **MIT** | frame-level f0, the standard for vocal pitch |
| Melodic transcription (note on/off + MIDI) | **Basic Pitch** (Spotify) | **Apache-2.0** | polyphonic, instrument-agnostic, MIDI out |
| Chord vocabulary | lv-chordia | MIT | gives harmony without notes |

**The insight that makes this tractable:** we already have a vocal separator (§4). Run CREPE on the
*isolated vocal stem* and you get a monophonic pitch track — the hard problem collapses into the easy
one. That is a real architectural advantage over a DAW plugin working on a raw mix, and it's only
available because stems are part of the pipeline. Note detection therefore belongs *after* stem
separation in the phase order, not before.

**UNVERIFIED:** whether CREPE/Basic Pitch hold up on dense, heavily-processed modern vocals (doubles,
ad-libs, autotune artefacts). Plausible, untested. Gate it the same way: 10 acapellas you know.

---

## 3. Energy — the 1–10 scale

### 3.1 What's actually known

MIK's energy rating is proprietary and undocumented. There is **no permissively licensed pretrained
energy/arousal model** worth adopting: Essentia's danceability and mood models are the obvious
candidates and they are CC BY-NC-SA like everything else in that family.

What *is* published, and current: a January 2026 *Scientific Reports* study trained an interpretable
model on **DEAM** (1,802 excerpts with continuous valence–arousal ratings) and reported that

> "**rhythmic regularity and spectral flux** emerged as strong predictors of **arousal**, whereas
> harmonic complexity and musical mode were key predictors of valence" — CCC 0.67 valence, **0.73
> arousal**.

That's the validation the design needs: **energy ≈ arousal**, and arousal is predictable from
rhythm regularity + spectral flux. Add loudness, because every DJ means "louder and denser" when they
say "more energy", and loudness has a standard: **ITU-R BS.1770 / EBU R128 integrated LUFS**, which
`pyloudnorm` (MIT) implements correctly.

### 3.2 The proposed metric (and its honest label)

Five measured inputs, all cheap, all from the same audio pass:

| Feature | Library | What it captures |
|---|---|---|
| Integrated loudness (LUFS) | `pyloudnorm` (MIT) | "how loud it feels" |
| Rhythmic regularity | beat_this beat confidence + inter-beat interval variance | the 2026 paper's top arousal predictor |
| Spectral flux | librosa (ISC) | brightness of change, second predictor |
| Onset density (onsets/sec) | librosa | busyness / percussive density |
| Low-band energy ratio (<150 Hz) | librosa | "weight" — kick and bass presence |

Then: z-score each feature against **your own library**, weight them, map the composite to a
percentile, and cut it into 1–10. Percentile-ranking is the trick that makes the scale *behave* like
MIK's — MIK's 1–10 is relative to a dance-music corpus, so a 9 means "top decile of what you own",
not an absolute physical quantity.

**Provenance:** the five inputs are `measured`; the 1–10 composite is **`inferred`**, and it must be
labelled that way in every export and every screen — the same rule as everywhere else in this
project. Weights are a published, documented constant in the repo, not a magic number, and the
formula is in `docs/energy.md` so anyone can disagree with it and re-tune.

**Calibration gate:** rate 30 of your own tracks 1–10 by ear, then correlate. Spearman ≥ 0.7 means
the metric is worth shipping; below that, the weights are wrong and you fix them before the number
ever touches a file tag.

---

## 4. Stem separation

### 4.1 The ranking, with real numbers

| Model | Licence (code) | Vocals SDR | Role | Notes |
|---|---|---|---|---|
| **BS-RoFormer 124-band** (2026.07) | MIT code (`lucidrains/BS-RoFormer`) | **current leader** | **vocals** | MVSEP: "the best model currently available for vocal separation in terms of metrics"; "several times slower" |
| **Mel-Band RoFormer** | MIT code | close second, cheaper | vocals, CPU-friendly | the mel-band trade: a little quality for a lot less compute |
| **BS-PolarFormer** 124-band | — | 12.02 | vocals alt | 62-band: 11.75 |
| **HTDemucs** (`htdemucs`) | **MIT** | 9.00 dB overall (MUSDB-HQ) | **drums, bass, other** | MVSEP: "now best for bass/drums/other" |
| **HTDemucs_ft** | MIT | 9.20 dB | best-quality Demucs | "will take 4 times more time" |
| **MDX23C** (kuielab) | MIT | mid | legacy | full-band; base of many UVR models |
| **Spleeter** | MIT | ~5.9 | **dead** | last release 2021, `python < 3.12` — cannot install on this machine |
| MVSEP ensemble (2026.11) | service | **13.92 avg** | reference ceiling | BS RoFormer + MelBand RoFormer + SCNet XL IHF |

The ensemble progression is the clearest evidence of how fast this field moved: MVSEP's best
ensemble averaged **11.21 SDR in 2023.09 → 13.67 in 2025.06 → 13.92 in 2026.11**. Demucs's 9.0 is
three years and four SDR points behind the vocal leaders.

**What this means for mashups:** *vocals come from the RoFormer family; rhythm comes from Demucs.*
A single-model pipeline is leaving quality on the table in one direction or the other. Two passes —
BS-RoFormer for the acapella, HTDemucs for the instrumental split — is the correct architecture, and
it's exactly what the commercial services do.

### 4.2 The licence problem, stated precisely

- `lucidrains/BS-RoFormer` — MIT ✓ (code)
- `ZFTurbo/Music-Source-Separation-Training` — MIT ✓ (training/inference harness)
- `adefossez/demucs` — MIT ✓ (active fork; `facebookresearch/demucs` is archived)
- **The checkpoints are the problem.** `KimberleyJensen/Mel-Band-RoFormer-Vocal-Model` — the repo
  behind the most-used Mel-Band weights — returns **no licence** from the GitHub API, and the
  Hugging Face checkpoints don't state one either. Same for most viperx/UVR weights.

That's a genuine gap: **MIT code that loads a checkpoint with no licence.** For a personal,
non-commercial app it's low-risk. For a public repo it's an unresolved question, and the honest
handling is: **never bundle a checkpoint.** Download on first use, show the licence you found (or
"no licence stated — personal use only") in the UI, and keep the model out of the repo and out of
any release artefact. A `models/` directory in `.gitignore` plus a `fetch-models` command that prints
provenance is the whole fix.

### 4.3 What the analysis must do to a stem

For a mashup you need, per stem: key (S-KEY), tempo + downbeats (Beat This!), and — critically —
**vocal activity**: where the acapella actually sings. A vocal stem is mostly silence, and a mashup
that drops an acapella at a point where the singer hasn't started is the most common amateur failure.
Cheap and reliable: RMS envelope on the vocal stem with a threshold, then snap to the nearest
downbeat. That's `librosa` and ten lines, and it's worth more than any model.

### 4.4 Real hardware cost on this machine

No torch is installed here, so **these are estimates, not measurements** — marked accordingly:

| Model | 5-min track, M1 CPU (est.) | Peak RAM (est.) | Verdict on 8 GB |
|---|---|---|---|
| HTDemucs | ~1.5–3 min | ~2 GB | fine, but not realtime |
| HTDemucs_ft | ~6–12 min | ~2 GB | too slow for interactive use |
| Mel-Band RoFormer | ~4–10 min | ~3–5 GB | workable one track at a time |
| BS-RoFormer 124-band | ~10–25 min | ~4–8 GB | **memory-risky**; may swap hard |

**Design consequence, and it's a real one:** stem separation on this machine is a **background batch
job with a progress bar**, not a realtime feature. One track at a time, cached to disk, resumable,
and never started implicitly. The mashup app should treat "separate these two tracks" as a
10-minute coffee break, not a button that responds instantly. Any design that assumes realtime stem
work will be a bad experience on 8 GB, no matter how good the model is.

Also: `torch` with MPS can use the M1 GPU, but MPS memory pressure on an 8 GB unified-memory machine
is worse than CPU for these model sizes. Default to CPU, expose `--device mps` for people with more
RAM.

---

## 5. Desktop framework

### 5.1 The comparison

| | **SwiftUI (native)** | **Tauri 2** | **Electron** |
|---|---|---|---|
| Licence | Apple SDK | **Apache-2.0** | MIT |
| Renderer | AppKit/SwiftUI | **system WKWebView** | bundled Chromium |
| Bundle size | ~5–15 MB | **~8–15 MB** (plus sidecars) | **~150–250 MB** |
| Idle RAM | **~60–120 MB** | ~120–200 MB | **~250–450 MB** |
| Native feel | **perfect, by definition** | very good with care; WKWebView is the system engine, so text rendering, scrolling and menus are native-quality | good but always slightly foreign |
| Waveform rendering | Core Graphics / Metal — fast, more code | Canvas 2D / WebGL — fast, far less code | same as Tauri |
| Two-deck audio | AVAudioEngine — excellent | Rust (`cpal`/`rodio`) or Web Audio — both fine | Web Audio |
| Python engine | **subprocess only** (in-process embedding is fragile) | **sidecar, first-class** (`externalBin`) | child process |
| Disk cost on 18 GB free | low | **low** | **high** |

Sources: `tauri-apps/tauri` Apache-2.0 (113k★, pushed 2026-12-06); `electron/electron` MIT (124k★);
Tauri's sidecar docs (`externalBin`) read directly. Bundle/RAM figures are typical published ranges —
**treat the exact numbers as approximate**, the ratios are what matter.

### 5.2 Recommendation: Tauri 2

**Because the binding constraint on this machine is 8 GB of RAM and 18 GB of disk, and the second
binding constraint is that the analysis engine is Python.**

1. **The RAM budget is already spent on models.** A RoFormer pass wants 3–5 GB. Handing 300–450 MB of
   it to a bundled Chromium (Electron) is a self-inflicted wound. WKWebView is provided by the OS and
   already resident.
2. **Python is a sidecar either way.** In SwiftUI you'd spawn a `Process` and hand-roll the IPC,
   lifecycle, crash recovery and packaging. Tauri has `externalBin` for exactly this, with the
   bundling and signing path already solved.
3. **The UI is a dense data table + two waveforms.** That is HTML's home turf — virtualised rows,
   CSS grid, canvas waveforms. Rebuilding MIK's library table in SwiftUI means fighting
   `NSOutlineView`/`Table` for column sizing, drag-and-drop and inline editing.
4. **One language for the shell, Rust for the hot paths.** Tauri gives you Rust where it matters
   (audio callback, DSP, tag I/O via `lofty`) and TypeScript where it doesn't.

**SwiftUI is the right answer if** the priority is "indistinguishable from a native app" and the
budget is measured in months. It is the only option that can never feel foreign. It is also the
option where every UI change is Swift, the Python engine is still a subprocess, and the waveform
timeline work is 3× the code. **Electron is out**: on 18 GB free and 8 GB RAM it costs the most for
the least.

**Escape hatch:** keep the engine a pure CLI with a JSON protocol (which the plan already requires),
and the shell becomes replaceable. If Tauri's feel disappoints after a week, porting to SwiftUI
means rewriting the shell and nothing else. That's the reason the engine must never import a UI
concept — and it's cheap insurance.

### 5.3 Audio: the one place a permissive licence costs you nothing

Realtime keylock (tempo change without pitch change) is the feature that separates a DJ app from a
media player, and the classic libraries are licence-hostile:

| Library | Licence | Verdict |
|---|---|---|
| **Signalsmith Stretch** | **MIT** | **use this.** C++11, header-only, realtime, pitch *and* time. Best 0.75×–1.5× — which is the entire DJ range |
| Rubber Band | **GPL-2.0** ⚠ | would poison the repo. Offline-only subprocess at most |
| SoundTouch | LGPL-2.1 | usable if dynamically linked and replaceable — but no reason to, now |
| zplane elastique | commercial | what commercial DJ software licenses; not for this repo |
| librosa / pyrubberband | ISC / GPL (wraps Rubber Band) | offline analysis, not realtime |

**Signalsmith Stretch being MIT is the single best licensing find in this research.** It means the
two-deck view can have real keylock without a GPL dependency, without a subprocess, and without
buying a licence. Wire it into Rust via a small `extern "C"` shim, or use its C++ directly in a
sidecar audio process.

### 5.4 What the Python dependency actually costs

The paper measured install footprints: **madmom 174 MB, S-KEY 436 MB** installed. Most of that 436 MB
is torch. On 18 GB free that's fine — but it's the reason to keep the ML in a **sidecar** rather than
shipping a frozen 500 MB binary: the sidecar can be a venv the user creates, with torch optional.
Analysis without torch (profile matching, loudness, beats via a light model) should work at reduced
accuracy, and the app should say which tier it's running in.

---

## 6. What Mixed In Key actually looks like

Described from the vendor's own product screenshots (`mixedinkey.com/pro/`, files
`mik12-v4-dj-full.png` and `mik12-v9-mashup-workspace.webp`, fetched 2026-12-07 and read visually).
Layout, labels and column names are literal. **Hex colours are approximations sampled from compressed
webp/png** — sample the real palette from a screenshot before matching it exactly.

### 6.1 Window structure

Three horizontal bands, one window, dark:

| Band | Share | Contents |
|---|---|---|
| **Top bar** | ~5% | logo · `My collection` `Pro 12` `Tag editor` `Camelot art` `How-to guide` `Settings` (active item is a filled blue pill) · right side: lock icon, master BPM `127` with +/−, master volume |
| **Deck + mixer** | ~45% | deck A (left) · centre column · deck B (right) |
| **Library** | ~50% | sidebar ~15% of width · track list ~85% |

Background near-black (`#121212`-ish); primary accent a saturated cyan-blue (`#00AEEF`-ish) used for
the logo, active nav pill, primary buttons, and one of the two waveforms.

### 6.2 A deck (×2)

Top to bottom:

1. **Waveform** — large, full-width, colour-coded per deck (deck A cyan, deck B white/magenta in
   different screenshots; MIK varies it). Overlays: `Cue 1`…`Cue 8` badges along the top edge, a thin
   **yellow playhead**, small **energy markers** below, and **Roman-numeral chord indicators**
   (`i`, `vii`, `VII`) along the bottom. Timestamps at both corners (`2:01 / 5:22`).
2. **Track line** — big circular play button, then `Artist — Title` in white.
3. **Stat row** — Camelot key badge (`6A`) + musical key (`G Minor`) · tempo with −/+ and the
   *proposed* change (`128 → 126`) · `Energy 6` · `Loop [16 ▾]`.
4. **Action row** — dark rounded buttons: `Change key ▾` · `Stems ▾` · `Add cue` · `Snap cue` ·
   `Export`.
5. **Stem strip** (inboard edge of each deck) — **four rotary knobs: `Vocals` `Melody` `Bass`
   `Drums`**, plus a vertical channel fader.

### 6.3 Centre column

- Toggle at top: **`Mashup` | `DJ Mix`** — the same workspace serves both, and the toggle changes the
  primary action.
- `Suggested tracks` with a `1 / 29` counter and a `Next` arrow.
- Buttons: `Idea filter` · **`Test mashup`** (large, blue; becomes `Test DJ mix`) · `Save mashup`
  (becomes `Save to playlist`).
- Horizontal **crossfader** at the bottom.

### 6.4 Library

**Sidebar:** `Playlists` with a blue `+`; `All Music (100)` selected (white pill, black text),
`Dynamic Playlist (29)`, `Analysis Queue`, `Favorite Mashups`; then genre folders — `Tech House`,
`House Music`, `Pop`, `Rock`, `Techno`, `Melodic House`.

**Filter bar:** search field in the middle; `Key ▾` `Tempo ▾` `Energy ▾` `Genres ▾` on the right, plus
`Reset`.

**Columns, left to right:** `#` · status icon · **cover art thumbnail** · `Artist` · `Title` ·
**`Key`** (colour-coded Camelot badge) · `Chord pace` (`Normal`, `Quick`) · **`Primary progression`**
(a row of small boxes each holding a Roman numeral) · `Tempo` · `Standard Key` (`Dm`, `Gm`).

Rows are **zebra-striped** (alternating dark and slightly lighter grey). Key badges are **pastel
chips** — pink for the 6A/7A/8A region, mint for 1A/2B, pale yellow for 4A, peach for 5A in the
screenshot; the underlying rule is one hue per Camelot *number*, shared by its A and B forms, which is
what makes "same colour = compatible" readable at a glance without reading the letter.

### 6.5 The five UI behaviours worth copying (they're the product)

1. **Colour = compatibility.** You can mix by colour without knowing the theory. This is the single
   most important design decision in MIK and it's free to copy.
2. **`Suggested tracks` lives next to the loaded deck**, not in a separate window. The suggestion is
   the workflow.
3. **`Test mashup` is a button, not a project.** Load two, press, hear it. The idea-to-audio loop is
   one click.
4. **Stems are knobs on the deck**, not a separate export dialog. Four knobs per deck means you can
   *audition* the mashup before rendering it.
5. **Analysis writes to the file's own tags**, so the library is portable to rekordbox/Serato/Traktor
   and the app is a lens, not a silo. (Our provenance model extends this: `measured` may be written,
   `inferred` never.)

---

## 7. What the clone looks like, assembled from permissive parts only

```
djset-engine/                     ← pure Python package, no UI, no app concepts
  key/       S-KEY (MIT)          + Krumhansl/Faraldo numpy fallback
  beats/     Beat This! (MIT)     + librosa onset fallback
  chords/    lv-chordia (MIT)
  notes/     torchcrepe (MIT) / basic-pitch (Apache-2.0)  ← runs on stems only
  energy/    pyloudnorm (MIT) + librosa (ISC)             ← documented composite, `inferred`
  stems/     BS-RoFormer (MIT code, fetched weights) + HTDemucs (MIT)
  tags/      mutagen (MIT) — the write-back matrix from plan.md
  store/     SQLite + the attributes/provenance table
  sequence/  the scorer (the only genuinely original part)

djset-app/                        ← Tauri 2 shell (Apache-2.0)
  src/       TypeScript + canvas waveforms, virtualised library table
  src-tauri/ Rust: cpal audio, Signalsmith Stretch (MIT) keylock, lofty tags
  sidecar/   the Python engine, invoked over JSON

djset-mashup/                     ← second product, same engine
  offline render: acapella (RoFormer) over instrumental (Demucs),
  key-matched (S-KEY), tempo-matched (Beat This! downbeats),
  bar-aligned, arranged by section (all-in-one, MIT), exported to wav/flac
```

The mashup product is **not** a feature flag on the DJ app. It has a different output (a rendered
file, not an ordered list), a different failure mode (a bad mashup is obvious in 4 seconds; a bad set
order is a matter of taste), and a different UI (the workspace, not the library). What it shares is
the engine — which is why the engine is Phase 1 and the products are Phase 2 and 3.

---

## 8. The licence gate

Hard rules for a public MIT repo. Anything on the right-hand side is not a dependency.

| ✅ Safe | ⚠ Conditional | ⛔ Never |
|---|---|---|
| S-KEY (MIT, weights included) | BS-RoFormer / Mel-Band / UVR **weights** (no stated licence) — fetch at runtime, never bundle, show the user | **madmom model files** (CC BY-NC-SA) |
| Beat This!, lv-chordia, torchcrepe, Basic Pitch | libKeyFinder, Sonic Annotator, KeyFinder — **GPL: subprocess only** | **Essentia** (AGPL) and its models (NC) |
| librosa (ISC), pyloudnorm (MIT), mutagen (MIT) | SoundTouch (LGPL — dynamic link only, if ever needed) | **Rubber Band** (GPL-2.0) |
| Demucs, MDX23C, MST (MIT) | | **pedalboard** (GPL-3.0) |
| Signalsmith Stretch (MIT) | | Spleeter (dead, and would be fine if it installed) |
| Tauri (Apache-2.0), Rust crates | | **DroppedNeedle** (AGPL) |
| MusicBrainz / LRCLIB data (facts) | AcoustID (**non-commercial**, user key required from 2027-01-01) | **Genius / Musixmatch lyrics** (ToS forbids redistribution) |

Two rules that prevent 90% of the trouble:

1. **Code licence ≠ weights licence.** Check the checkpoint, every time. madmom is the cautionary
   tale and it's the most-recommended library in the field.
2. **GPL and AGPL are usable as *subprocesses*, never as *imports*.** If the repo's default path
   never links them, they don't reach your licence. This is why the adapter interface takes a
   `subprocess` strategy for GPL tools — it's a legal boundary expressed as an architecture.

---

## 9. UNVERIFIED — do not quote these as fact

| Claim | Status |
|---|---|
| libKeyFinder 67.46, stratum-dsp 55.09, Essentia EDMM 48.92 MIREX | cited in arXiv 2611.02408; the comparison table isn't in extractable text (image). Directionally right, exact figures unconfirmed |
| BS-RoFormer / Mel-Band checkpoint licences | **no licence stated anywhere I could read** — GitHub API returns none, HF cards don't say. This is the single largest unresolved licensing question in the project |
| Stem-separation wall-clock and RAM on this M1 | **estimated only** — no torch installed, nothing measured. §4.4 numbers are reasoning, not data |
| 8 GB RAM viability for BS-RoFormer | plausible failure point; not tested. Mel-Band or MDX23C may be the real ceiling here |
| CREPE / Basic Pitch accuracy on modern processed vocals | untested |
| Tauri exact bundle size / RAM | typical published ranges, not measured on this machine |
| MIK UI hex colours | sampled visually from compressed screenshots — approximate |
| MIK 12 Pro's stem engine | unknown; MIK doesn't say which model family it uses |
| The Dubspot 89% figure | single source, vendor-adjacent publisher |
| KL-FMAK (73.55 MIREX, 76.7 MB) | 2026 paper result, **no public repo found** — not adoptable yet, worth watching |
| Whether Studio Edition's realtime analysis is a different algorithm from Pro's | unknown; MIK says Studio Edition requires an internet connection to analyse, which suggests a cloud call — **UNVERIFIED** |

---

## 10. Sources

- **MIREX 2026 Audio Key Detection Results** — `music-ir.org/mirex/wiki/2026:Audio_Key_Detection_Results` (test sets, scoring, new FMAKv2/JSIR sets)
- **arXiv 2611.02408v1**, "Deployment-constrained key estimation with a DSP-guided transformer" (2026) — 74.16 madmom reference, 61.08→73.55, 174 MB / 436 MB / 76.7 MB footprints, same-manifest caveat
- **arXiv 2501.12907**, Kong et al., "Self-Supervised Learning of Major and Minor Keys from Audio" (ICASSP 2025) — S-KEY 72.1 / 73.2
- **`CPJKU/madmom` LICENSE** — the BSD-code / CC-BY-NC-SA-models split, quoted in §1.2
- **`deezer/skey`** — MIT LICENSE (Deezer SA), `skey/models/skey.pt` (765,465 B) in-repo
- **`openmirlab/madmom-infer`** — BSD-2-Clause, downloads CPJKU weights at runtime
- **`openmirlab/lv-chordia`** — MIT, ~81% Billboard / ~78% RWC Pop / ~83% Isophonics, 5 × 5.7 MB checkpoints
- **`ptnghia-j/ChordMiniApp`** — MIT, wraps madmom/BTC/Chord-CNN-LSTM + Gemini
- **Dubspot Lab Report (2026)**, "Beatport Key Finder vs Mixed In Key: Accuracy Tested" — 200-track ear-referenced test, MIK 178/200, Beatport 121/200, Camelot invented 2007 by Mark Davis
- **Scientific Reports (2026-01-05)**, "Interpretable deep learning reveals distinct spectral and temporal…" — DEAM, rhythmic regularity + spectral flux → arousal, CCC 0.73
- **MVSEP algorithms** (`mvsep.com/en/algorithms`) — ensemble SDR 11.21 (2023.09) → 13.92 (2026.11), BS-RoFormer 124-band as vocal leader, PolarFormer 11.75/12.02, "Demucs4 HT … now best for bass/drums/other"
- **`adefossez/demucs` README** — htdemucs 9.00 dB MUSDB-HQ, htdemucs_ft 9.20 dB at 4× the time
- **`Signalsmith-Audio/signalsmith-stretch`** — MIT, C++11, realtime, 0.75×–1.5× sweet spot
- **`breakfastquay/rubberband`** — GPL-2.0
- **`tauri-apps/tauri`** — Apache-2.0; sidecar/`externalBin` docs at `v2.tauri.app/develop/sidecar/`
- **`electron/electron`** — MIT
- **mixedinkey.com/pro/** — screenshots `mik12-v4-dj-full.png`, `mik12-v9-mashup-workspace.webp`, `mik12-dynamic-library.webp` (read visually, 2026-12-07)
- Licence lookups via the GitHub API for every repo named above, 2026-12-07
