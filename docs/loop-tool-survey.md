# Loop and break-finding — OSS survey (Phase 1)

**Date:** 2026-12-07
**Status:** read-only survey. This is the record of the adoption decision before any code.
**Question:** what existing open-source loop/break discovery and slicing can we stand on, and
what must we build ourselves?

---

## 0. Method — what was checked, and how

Every number in this document came off a live endpoint or this machine, not from a blog post.

| Check | How |
|---|---|
| Package version, licence, declared Python support | `pypi.org/pypi/<pkg>/json` (the `info` block and the `urls` file list) |
| Release history, wheel availability | same JSON — `urls` for the current release, `releases` for all |
| Repo licence, last push, open issues, archive status | `api.github.com/repos/<owner>/<repo>` |
| Slicer-class projects | `api.github.com/search/repositories` |
| Drum/breakbeat/beat models | `huggingface.co/api/models?search=…` |
| What our own analysers already produce | `candidates_v5.db`, 194 recordings, live query |
| Licence clause of the model we already use | `djset/analyze/models.py` |

Nothing here was installed to test. Where a package cannot install on our interpreter, the
reason is stated from its published metadata rather than from a failed build I did not run.

---

## 1. Decision table

Judged on the four things the brief asked for: licence (our no-GPL-imports rule), beat-grid
quality, loop-point hygiene, and maintenance/Python 3.14. The last column is the verdict.

| Candidate | Licence (verified) | Grid quality | Loop-point hygiene | Maintenance / py3.14 | Verdict |
|---|---|---|---|---|---|
| **librosa 1.0.1** | ISC (`License :: OSI Approved :: ISC License`) | `beat.beat_track` / `beat.plp` — decent, not state of the art | none built in; gives the primitives (`onset_strength`, `util.frame`, `spectral_flatness`, `rms`) | pushed 2026-12-06, 42 open issues, **classifier for 3.14**, `requires-python >=3.12`, pure-python wheel | **ADOPT as the base.** Already a dependency and already installed (1.0.1). |
| **madmom 0.16.1** | **code BSD, models/data CC BY-NC-SA 4.0** — the repo's GitHub licence is `NOASSERTION` precisely because it is two licences | Historically the best downbeat/RCNN tracker in the field | n/a | **Last release 2018-11-14.** sdist only, never a wheel. Classifiers stop at Python 3.7. | **REJECT.** See §2 — it fails on two independent grounds. |
| **pydub 0.25.1** | MIT | none — no analysis at all | none | last release **2021-03-10**, 439 open issues | **REJECT on footprint.** It is a thin ffmpeg wrapper and we already have `djset/decode.py`, which is the one decoder the whole project is built on. A second decoder is exactly the split that made a preview disagree with a render. |
| **torchaudio 2.11.1** | BSD-2-Clause, classifier for 3.14 | via `torchaudio.functional`, no better than librosa for our metrics | none | pushed 2026-12-06, healthy | **REJECT on footprint for v0.** It buys GPU, which we do not need for per-bar statistics. `torch` is already an *optional* dependency for beat_this, so this stays available if a model path ever needs it. |
| **openvpi/audio-slicer** (the "audio-slicer" class) | MIT | **none** — it is not a musical slicer | **wrong problem:** RMS-threshold silence chunking for dataset prep | 888 stars, last push 2024-06-08 | **REJECT.** Read its README: it computes per-frame RMS, marks frames below a dB threshold as silent, and cuts at the quietest frame. That is a *dataset chunker* for voice training. It has no concept of a bar, a beat, or a loop point. |
| **milselarch/autolooper** | **GPL-3.0** | unknown, 6 stars | unknown | last push 2024-04-14 | **REJECT.** GPL-3.0 and no evidence of quality. Not worth a subprocess. |
| **aubio 0.4.9** | **GPL-3.0-or-later** | `aubio` beat tracking is competent; `aubiocut -b` is the classic beat-slicing CLI | cuts on detected beats — real loop points, but no crossfade hygiene | 3,795 stars, pushed 2026-04-10, not installed here | **SUBPROCESS ONLY — and not needed for v0.** It is the one GPL tool that genuinely does our job. Keep it as the escape hatch if our own onset path ever disagrees with a second opinion. |
| **essentia 2.1b6** | **AGPL-3.0-only** | strong (RhythmExtractor2013, onset detection) | none | 3,836 stars, pushed 2026-11-18, not installed | **SUBPROCESS ONLY.** AGPL is the stricter problem: a network-exposed service built on it carries source obligations. We are a local CLI, but the rule is the rule. |
| **spotify/pedalboard** | **GPL-3.0** | n/a (it is a DSP effect rack) | it is the obvious "read a slice and write a WAV" library, which is why it comes up | 6,534 stars, pushed 2026-11-09 | **SUBPROCESS ONLY / not adopted.** GPL-3.0. We do not need it — `soundfile` is already a dependency and is BSD. |
| **HF drum / breakbeat detection models** | — | — | — | **nothing exists.** `search=breakbeat` returns **0 models**. `search=drum` returns drum-*sample generators*, LLM checkpoints named "Drummer", and `thepatch/mdx23c-drumsep` (a separation model, not detection). `search=beat` returns ONNX/GGUF repacks of **beat-this**, which we already run. | **NOTHING TO ADOPT.** The weights-licence audit is moot: there is no breakbeat detector on the Hub. |

### The subprocess list, stated plainly

Three tools are GPL/AGPL and may only ever appear as a subprocess: **aubio** (GPL-3.0),
**essentia** (AGPL-3.0), **pedalboard** (GPL-3.0). None of them is on the v0 path. If one is ever
added, it goes in through `subprocess.run` with a version probe, exactly like `ffmpeg` already
does in `djset/decode.py` — never `import`.

---

## 2. Why madmom is rejected, twice over

This is the one decision worth arguing, because madmom is the tool a MIR person would reach for
first and it is the best-known downbeat tracker in the literature.

**Ground one — it will not install.** The current release is 0.16.1, published **2018-11-14**.
The PyPI file list for that release contains exactly one file:

```
madmom-0.16.1.tar.gz   source   sdist   2018-11-14
```

There has never been a wheel. Its declared classifiers stop at **Python 3.7**. It compiles Cython
extensions at install time against `numpy`, and eight years of C-API drift is not something an
sdist survives. We are on **3.12.13** in the project venv with a target of 3.14, and `numpy` here
is **2.5.5**. Even in a supported configuration it would need `ffmpeg` for anything but 44.1 kHz
16-bit WAV.

**Ground two — the licence is two licences, and the half we would need is non-commercial.**
From its own README, quoted:

> Unless indicated otherwise, all source code files are published under the BSD license.
> Unless indicated otherwise, all model and data files are distributed under the **Creative
> Commons Attribution-NonCommercial-ShareAlike 4.0** license.

The downbeat and beat RNNs *are* model files. So the useful part is NC. This repo is MIT and
public; a public tool whose beat tracking depends on NC weights hands its users a licence problem
they did not sign up for. That alone would be disqualifying even if it installed cleanly.

Note the shape of this trap: PyPI's `license` field says `BSD, CC BY-NC-SA` and the GitHub API
says `NOASSERTION`. A licence audit that reads only the classifier string ("BSD License", which
*is* present) would clear it. It has to read the README.

**We do not need it.** See §3.

---

## 3. What we already have, measured

The brief says to build on primitives rather than import a framework. The stronger version of
that argument is: **the grid work is already done and already in the database.**

The `tempo` analyzer runs `beat_this` and stores a `beat_grid` attribute containing
`first_downbeat_s`, `bpm`, `period_s`, `beats[]`, `downbeats[]`, `beats_per_bar` and
`assumed_meter`. `djset/analyze/tempo.py` documents its own accuracy: a **0.10 %** worst-case
period error across five known-BPM fixtures, against 1.9 % for a naive median. The model's
licence clause is already gated in `djset/analyze/models.py` and recorded per-machine in
`model_licence`.

Live query against `candidates_v5.db`, 2026-12-07:

| Measurement | Result |
|---|---|
| recordings with a `beat_grid` | **194** |
| of those, with a non-empty `downbeats[]` | **194 / 194** |
| with `assumed_meter = True` (meter guessed, not detected) | **0 / 194** |
| beats per track (median / min / max) | 60 / 33 / 126 |
| downbeats per track (median) | 16 |
| BPM range | 71.8 – 192.1 |
| refined span used for the period estimate (median) | 29.4 s |

**So: 100 % of the library has a beat grid with real downbeats and no assumed meter.** That is
the entire hard part of beat-aligned loop finding, and it is a `SELECT` away. Adopting madmom to
re-derive a downbeat we already trust would be buying a licence problem to duplicate work.

Two honest caveats, both of which shape Phase 2:

1. **These are 30-second previews.** Every asset in `candidates.db` is ~29.98 s (the streaming
   preview length), so 12–16 bars. The candidate space per track is small — a 1/2/4/8-bar window
   at 1-bar offsets over 14 bars is 14+13+11+7 = **45 candidates**. On a full 4-minute track it
   would be ~600. The tool must therefore be correct at small N and cheap enough that N does not
   matter later.
2. **`beat_this` emits beats on a 50 Hz frame grid** (20 ms quantisation), which is why
   `tempo.py` refines the period off the grid over a span. Bar boundaries derived from
   `period_s × beats_per_bar` are smooth; boundaries derived from the raw `beats[]` array are
   quantised to 20 ms. Loop points must come from the period, not from a single beat index.

---

## 4. Loop-point hygiene: the part nothing provides

This is worth stating explicitly because it is the gap that justifies the package.

I found **no** open-source component that does what we need end to end: *given a beat grid, score
every bar-aligned window of a track for whether it will loop without a click, and rank them by
how interesting the loop is.* The pieces are all upstream of that:

- a slicer (aubio's `aubiocut`) cuts on a beat and stops — it does not tell you whether the cut
  is clean, and it cannot, because it does not look at the sample either side.
- audio-slicer cuts on silence, which is the opposite of what a loop needs.
- librosa gives you the frame-level statistics to *judge* a splice but has no opinion about which
  window to judge.

The specific hygiene problem, in this project's terms: a loop is only clean if the audio at
`end` continues the audio at `start`. If the tail's waveform is not within a sample or two of the
head's, the loop clicks on every repetition — and a click on every repetition is the single most
audible defect a loop can have. AGENTS.md already states the standard for joins ("every join and
curve endpoint is sample-verified for continuity, not assumed"). A loop seam is a join. So v0
must *measure* the discontinuity rather than assume the grid makes it zero. That measurement is
the `edge_residue` metric in Phase 2, and it is the metric no OSS tool ships.

---

## 5. Exploitation-awareness — research note

The brief asks the tool to surface loops from **our** pool that break culture has not strip-mined,
and to keep famous-break lists in research notes only. Here is that note, with the canon sourced
rather than recalled.

**The strip-mined canon is documented, and it is narrow.** *Ultimate Breaks and Beats* (SBR 501
onwards, Street Beat Records, 1986–1991, 25 volumes, edited by "BreakBeat Lou" Flores and
"BreakBeat Lenny" Roberts) is the collection that *became* the sample canon: the Wikipedia
track listing for volume 501 alone is the Monkees' "Mary Mary", Wilbur Bascomb's "Black Grass",
the Winstons' "Amen, Brother", 7th Wonder, D.C. LaRue, and Rufus Thomas. Volume 503 is Cheryl
Lynn's "Got to Be Real" and the Incredible Bongo Band's "Apache". Volume 505 is Melvin Bliss's
"Synthetic Substitution". Those names, plus "Funky Drummer", "Think", "Impeach the President",
"Hot Pants" and "Sesame Street" (Skull Snaps), are the list every break-hunting tutorial prints.

Two facts follow, and they are the whole design argument:

1. **The canon is funk/R&B/soul from 1967–1983.** Its centre of gravity is one genre and one
   15-year window. Our pool — Esquivel, Enoch Light, Ferrante & Teicher, Denny, Lyman, Baxter,
   Perrey & Kingsley, Kirchin, KPM, plus kid-show covers — is **not in it**. Not "rarely": the
   UBB volumes are the canon, and lounge/exotica is absent from them. Chris's own instinct
   ("the ping-pong era is prime mashup source material") is the same observation from the ear.
2. **The tool's job is therefore not to find breaks; it is to find breaks *in the part of the
   library that nobody mined*.** A ranking that only rewards "sounds like a break" will keep
   returning the same canonical groove. Exploitation-awareness has to be a *stated property of
   the pool*, not a filter — see Phase 2 §"pool position".

I deliberately did **not** put a famous-break blacklist in the code. A blacklist would encode
other people's canons as data, go stale, and let the tool claim a neutrality it does not have.
The pool is the statement: if a track is in our library and it is exotica or a library LP, it is
by construction outside the strip-mined set. The research note stays here, in prose.

---

## 6. Recommendation

**Build small on librosa. Import nothing new.**

| Decision | What |
|---|---|
| Base | `librosa` 1.0.1 (ISC, already installed) + `numpy` + `soundfile` for the splice measurement |
| Grid | read `beat_grid` from the resolved attribute view — do not re-detect |
| New dependency | **none.** Phase 2 adds zero packages to `pyproject.toml`. |
| Subprocess-only, unused in v0 | aubio, essentia, pedalboard |
| Rejected outright | madmom (dead + NC weights), pydub (second decoder), audio-slicer (wrong problem), autolooper (GPL) |
| Deferred, not rejected | torchaudio — only if a model path ever needs GPU |

The footprint argument is not "small is nice". It is that each rejected package costs something
specific: madmom costs a non-commercial licence and an install that cannot succeed; pydub costs a
second decoder and the split-brain that `decode.py`'s own docstring says caused a real bug;
audio-slicer costs the confusion of a tool named for our problem that solves a different one.

What we build is the one thing that is actually missing: **the seam metric and the ranking.**
Everything below it is already on the shelf, and half of it is already in our database.

---

## 7. Cross-workstream note

- **W3 (stems):** `karaokenerds/python-audio-separator` is **MIT**, 0.49.1, classifier for 3.14,
  and `requires-python !=3.14.1` (one excluded patch release — worth knowing). It is the
  MIT-compatible route to a drum stem, which would let the loop tool score *percussion only*
  instead of the full mix. v0 does not need it; v1 might. This belongs to W3's decision, not mine.
- **W4 (build/render):** `bed := loop` integration is deliberately out of scope. The brief is
  right that W4's manual Ferrante probe should prove the pattern first. v0 only proposes loops.
