# W5 — Algorithm audit: is this the best available?

Read-only audit of `~/workspace/dj-set-maker`. Nothing in the repo was modified.
Every number below is either **measured on this machine** (M1, 8 GB, macOS 27) or
**cited** to a paper/benchmark/leaderboard. Where I could not measure, it says so.

Naming standard adopted: pairings are written **A vs. B**, never "over".

---

## Bottom line

**Three things should be replaced, and two of them are cheap.**

| # | Change | Cost | Why |
|---|---|---|---|
| 1 | **Mel-Band RoFormer** for the final vocal extraction | 8 h | +3.1…+3.6 dB SDR vocals over htdemucs on the same dataset. 8.4× slower on this box (135 s vs 16.1 s per 30 s clip) — a batch job, not an interactive one. |
| 2 | **Least-squares tempo** instead of span/N | 2 h | Our reported BPM is wrong by a median 1.03¢ and up to 16.29¢ *from its own beat grid*. LSQ gets 0.34¢. This is what makes ±1¢ pairing decisions mean anything. |
| 3 | **Rubber Band** for constant-ratio stretching | 6 h | Our phase vocoder loses 3.1 dB of transient peak at a 5.2 % stretch and widens a 1 ms click from 0.75 ms to 1.68 ms. Rubber Band: 0.9 dB, 0.77 ms. |

**Two clean bills of health:** loudness (pyloudnorm is within 0.023 LU of libebur128) and
beat tracking (beat_this is the right choice; the estimator on top of it is not).

**Two components are worse than "needs an upgrade" — they are broken:**
`energy.py` produces `None` for every track and its design cannot work (library-relative
z-scoring); the chroma key path reports **every minor key as its relative major** (12/12
in my test).

---

## Ranked table

Ranked by expected audible improvement per hour of work.

| # | Component | What we have | Best available | Evidence | Licence | Hours | Verdict |
|---|---|---|---|---|---|---|---|
| 1 | **Source separation** | Demucs 4.1.0 `htdemucs`, `--two-stems=vocals`, subprocess. **Measured here: 16.1 s / 30 s clip, 672 MB peak RSS** | Mel-Band RoFormer (L=9) for vocals; BS-RoFormer for bass | Same dataset (MUSDB18-HQ, BSSEval v4), arXiv 2310.01809 Table 1 — HDemucs **8.04** vocals; Mel-RoFormer L=9 **11.60**; BS-RoFormer L=9 **11.02**; Mel-RoFormer L=6 11.21. MVSep leaderboard: MelBand 2024.10 **11.28**, `becruily deux` **11.35**, BS PolarFormer 124-band **12.02**, best ensemble avg **13.92** | audio-separator **MIT**; weights licence must be checked before shipping (not committed) | 8 | **Replace** (final render); keep htdemucs as fast path |
| 2 | **Tempo estimation** | `span/N` over longest clean run; stored `bpm` is a 20 ms lattice ratio | OLS slope of beat index vs time over the same clean run | **Measured**: 100 % of 3,397 stored beat times are exact multiples of 0.02 s. span/N vs LSQ on the same grid: median **1.03¢**, p90 **5.25¢**, max **16.29¢**. LSQ 1σ: median **0.34¢**, 78 % of tracks < 1¢, p90 1.62¢. Synthetic truth: LSQ **+0.05…+0.20¢**, span/N −1.19…+0.11¢ | in-repo | 2 | **Replace the estimator** (keep beat_this) |
| 3 | **Time-stretch** | Hand-rolled phase vocoder, identity phase locking; Hermite repitch | Rubber Band R3 (`--fine`); Signalsmith Stretch (MIT) | **Measured**, 1 ms click, ratio 1.052: ours −3.12 dB peak, width 0.75→**1.68 ms**; RB −0.88 dB, **0.77 ms**; Signalsmith −0.13 dB, 1.45 ms. At ratio 1.10: ours **−5.57 dB / 2.65 ms**; RB −0.52 dB / 0.73 ms. Speed per 30 s stereo: ours 1.55 s, RB **5.04 s**, Signalsmith **0.74 s** | RB **GPL-2.0-or-later** (binary, subprocess only); Signalsmith **MIT** | 6 | **Replace** for constant ratio; keep PV for tempo curves |
| 4 | **Key detection** | Krumhansl+Faraldo chroma profiles + chord-functional scoring; `lv_chordia` | libKeyFinder; MIK is the ceiling | **Measured**: chroma-only path returns the **relative major for 12 of 12** minor-key tests (50 % overall). Dubspot lab report 2026, 200 ear-keyed tracks: MIK 11 **89 %** overall / **94 %** dance; libKeyFinder **76 %** / **90 %** dance; rekordbox 7 82 % dance; Beatport 60 % | libkeyfinder **GPL-3.0-or-later**, library only (no CLI in the bottle) | 6 | **Investigate** — fix minor/major first, then measure |
| 5 | **Loudness** | pyloudnorm, default filters | pyloudnorm `filter_class="DeMan"` | **Measured**, 8 real tracks: pyloudnorm vs ffmpeg/libebur128 **0.023 LU** median; default vs DeMan filters **0.045 LU** systematic | MIT | 0.25 | **Keep** (switch to DeMan) |
| 6 | **True peak** | 4× `resample_poly`, 64-sample blocks | BS.1770-4 Annex 2 filter, or libebur128 | **Measured**: on 8 real tracks our TP is within **0.04 dB** median of libebur128 (worst 0.65 dB). On a 45° fs/4 sine (true peak 0.00 dBTP) **ours reads −1.92 dB**; libebur128 reads +0.60 dB. 997 Hz at −1 dBFS: ours −0.99, libebur128 −1.00 | MIT / LGPL | 2 | **Replace the interpolation filter** |
| 7 | **Energy** | 5 weighted features, **library z-scored**, CDF→1–10. Currently `None` for every track | Absolute-scale composite, no library normalisation | Code reading: `finalize()` writes `library_stats` then maps through the library's own CDF — adding one track changes every other track's energy. MIK's only public statement (DJ.Studio help centre): energy is derived from song content and "aren't necessarily linked to tempo" | in-repo | 8 | **Rebuild** |
| 8 | **Structure** | allin1 (fails 4/55, "too few chords"), 138-line `structure.py` | SongFormer (2025, SOTA); bar arithmetic for previews | allin1's own failure rate on our library: 4/55 = 7.3 %. A 30 s preview spans 16 bars at 128 BPM — one or two sections. Section labels add nothing the bar count doesn't already give | allin1 MIT; SongFormer open | 3 | **Remove from the critical path** |

---

## Detail

### 1. Source separation — the biggest lever, and it is a real one

There is **no separation code in the repo at all**. `demucs 4.1.0` is a locked dependency
and appears in `research.md`, `plan.md`, `engines.md` and `REVIEW.md`, but nothing in
`djset/` invokes it. The stems that exist were made by a subprocess run by hand. That is
itself a defect: the render path cannot be reproduced from the repo.

**Same-dataset numbers** (MUSDB18-HQ test, BSSEval v4, arXiv 2310.01809 Table 1). These
are the only apples-to-apples figures I have; everything on a leaderboard uses a different
test set and must not be subtracted from these:

| Model | Vocals SDR | Bass | Params |
|---|---|---|---|
| HDemucs | 8.04 | 8.67 | — |
| BSRNN | 10.01 | 7.22 | — |
| TFC-TDF-UNet-V3 | 9.59 | 8.45 | — |
| BS-RoFormer L=6 | 10.78 | **11.43** | 72.2 M |
| Mel-RoFormer L=6 | 11.21 | 9.64 | 84.2 M |
| BS-RoFormer L=9 | 11.02 | **11.58** | 82.8 M |
| Mel-RoFormer L=9 | **11.60** | 9.34 | 94.8 M |

So: **Mel-Band RoFormer buys +3.56 dB of vocal SDR over HDemucs**, and BS-RoFormer is the
one to use for bass (+2.9 dB over HDemucs, +2.2 dB over Mel). A 3.5 dB SDR improvement is
roughly a 2.2× reduction in interference energy — this is the difference between a vocal
that sits in the mix and one that sounds like it is coming through a wall.

**Leaderboard ceiling** (mvsep.com, retrieved today): MelBand 2024.10 vocals **11.28** /
instrumental 17.59; `becruily deux` **11.35** / 17.66; **BS PolarFormer 124-band 12.02**;
best ensemble (2026-11-20) average **13.92**. Ensembles are 3–6 models per stem; they are
not a realistic default on an 8 GB machine.

**Cost, measured on this machine, not extrapolated:**

| Model | 30 s stereo clip | Peak RSS | Extrapolated 4-min track |
|---|---|---|---|
| htdemucs | **16.1 s** | 672 MB | ~2.1 min |
| Mel-Band RoFormer | **135 s** (6 s load + 114 s inference) | 807 MB | ~18 min |

CoreML execution provider and MPS were both active for the RoFormer run. **Memory is not
the constraint — 807 MB fits comfortably in 8 GB. Time is.** 55 tracks is ~2 h on htdemucs
and ~16 h on RoFormer: one overnight batch, then cached.

**Verdict:** replace on the final-render path only. Keep `htdemucs` for iteration and for
the first pass a user sees, and let RoFormer run on the shortlist. This matches what
`research.md` already recommended — the audit confirms the recommendation and adds the
measured cost that was missing.

### 2. Tempo — the finding that changes what pairings are possible

Our stored `bpm` is not a measurement. It is a ratio of the 20 ms grid that `beat_this`
emits on: `bpm = 60 / (0.02 · n)`. I checked all 3,397 beat times in `candidates_v4.db`:
**100.0 % are exact multiples of 0.02 s.** The value therefore *looks* exact — 130.4347826 —
while carrying up to ±30¢ of quantisation error per interval.

`span/N` cancels quantisation only when the span is long. On the real library, span/N and a
least-squares fit over the *same* beats disagree by **median 1.03¢, p90 5.25¢, max 16.29¢**.

**The method** (this is what item 3 has to be — concrete, implementable, with an accuracy figure):

1. Take `beat_grid["beats"]` (already stored, already 20 ms-quantised).
2. Find the longest run where every inter-beat interval is within `[0.6, 1.5] ×` the
   median interval. `_refine_period()` already does exactly this — reuse it.
3. Require ≥ 8 intervals, else fall back to span/N.
4. Fit **OLS of beat time on beat index** over that run: `t_k = T·k + c`. Report
   `bpm = 60 / T`.
5. Report the uncertainty with it:
   `σ_T = resid_RMS / sqrt(Σ(k − k̄)²)`, then `σ_cents = 1731.234 · σ_T / T`.
6. Store `bpm_sigma_cents` next to `bpm`.

Why LSQ and not span/N: the slope uses all N+1 beat times, and its error falls as
`N^-1.5`, not `N^-1`. That exponent is the whole argument for sub-cent — doubling the
clean run length quarters the error, it does not halve it.

**Expected accuracy, measured:**

- Synthetic ground truth, 4 tempos, 30 s, 16th-note arrangement: LSQ lands at
  **+0.05, −0.13, +0.05, +0.06¢**. span/N on the same audio: +0.11, −1.19, 0.00, −0.26¢.
  A comb-filter refinement I also tried was *worse* (−1.03…+1.32¢) — do not add it.
- Real 55-track library, 1σ per track from the fit residuals: **median 0.34¢, p75 0.81¢,
  p90 1.62¢, max 7.74¢**; 78 % of tracks under 1¢, 93 % under 2¢.
- Projected for a 30 s preview (N ≈ 65 beats): **±0.31¢**.

That is the ±1¢ regime you asked for, and it is ~20 lines with no new dependency.

**Two honest caveats.**

- The residual RMS on real material is **12.4 ms median**, not the 5.8 ms that quantisation
  alone would give. Sub-frame refinement — parabolic interpolation of the beat activation
  around each detected beat — cuts that to 4.5–4.7 ms (measured), but it does **not**
  materially move the slope, because LSQ was already averaging the jitter out. So: don't
  build sub-frame refinement for tempo. It is worth building later for downbeat alignment,
  where per-beat accuracy is what matters.
- **Octave errors are a separate, still-unsolved problem.** Stored `bpm` disagrees with the
  LSQ fit by up to **582.7¢** on real tracks (`3b901d27`: 88.89 vs 116.33; `1dbeafe1`:
  192.04 vs 181.63). `_fold()` into 70–190 BPM hides this rather than solving it. A better
  tempo estimate will not fix a track that was assigned the wrong octave.

**On the kept-vs-rejected evidence:** with our current estimator, a reported pairing error
of +0.60¢ is *inside our own measurement noise* (median 1.03¢). That is the real argument
for this change — not that LSQ makes mashups good, but that until now the number we report
has not been trustworthy enough to decide anything with.

### 3. Time-stretch — our phase vocoder is the weak link, and Rubber Band is not the only answer

`keylock.py` is a genuine phase vocoder: STFT, identity phase locking, absolute source
positions so it can follow a tempo curve. It is not hand-rolled garbage — its docstring
already records that plain OLA scored 0.21 correlation at ratio 1.0 against >0.98 for the
phase vocoder, which is correct and was worth measuring.

The problem is transients. Measured with 1 ms clicks in digital silence — the standard
worst case, and the thing that makes a kick sound like a kick:

| Stretch | Ours: peak | Ours: −20 dB width | Rubber Band: peak | RB width | Signalsmith: peak | SS width |
|---|---|---|---|---|---|---|
| source | −6.03 dBFS | 0.75 ms | — | — | — | — |
| 1.052 | **−9.15** (−3.12 dB) | **1.68 ms** | −6.91 (−0.88 dB) | **0.77 ms** | −6.16 (−0.13 dB) | 1.45 ms |
| 1.100 | **−11.60** (−5.57 dB) | **2.65 ms** | −6.55 (−0.52 dB) | **0.73 ms** | −5.83 (+0.20 dB) | 1.16 ms |
| 1.250 | −11.09 (−5.06 dB) | 5.83 ms | −6.64 (−0.61 dB) | 1.56 ms | −6.71 (−0.68 dB) | 2.49 ms |

A 5.6 dB loss of transient peak at a 10 % stretch is audible as a duller, softer kick and
snare — exactly the "amateur" tell. Rubber Band holds transient width to within 0.02 ms of
the source at 5 % and 10 %.

Speed, 30 s stereo at ratio 1.052: ours **1.55 s**, Rubber Band `--fine` **5.04 s**,
Signalsmith **0.74 s**. Signalsmith is both better than ours and 2× faster, and it is MIT.

**The licensing question, answered directly:** Rubber Band is GPL-2.0-or-later with a
commercial option. Invoking the `rubberband` **binary as a subprocess is not linking**, and
a GPL program's output is not a derivative work of the GPL code — the standard,
well-tested pattern (the same one `ffmpeg` and `lame` rely on, both already used here).
Two conditions make it safe and they are both easy:

1. **Never vendor or commit the binary.** Document `brew install rubberband` /
   `apt install rubberband-cli` as a user prerequisite. The MIT repo stays MIT.
2. **Never `dlopen`/link `librubberband`.** Subprocess only. If someone later wants an
   in-process path, that is the line that gets crossed.

**But there is an architectural catch worth naming now.** Our stretcher takes arbitrary
*source positions*, so it can follow a tempo curve. The Rubber Band CLI does a single
constant ratio. If the mix engine needs variable-rate stretching (tempo ramps, beat-matched
transitions with a moving grid), Rubber Band cannot do it without segmenting and
cross-fading, which reintroduces exactly the join artefacts `dsp.py` was written to avoid.

So the verdict is split, and this is the honest version:

- **Constant-ratio track prep** (stretch a whole 30 s clip to a target BPM): use Rubber Band
  or Signalsmith. This is the common case.
- **Variable-rate rendering** (tempo curves inside a transition): keep the phase vocoder.
  It is the only one of the three that accepts a position map.

Signalsmith Stretch deserves serious consideration as the primary, because it is MIT, it is
faster than our own code, and its transient behaviour is much closer to Rubber Band than
ours is. The counter-argument is build cost: it is a header-only C++ library with no PyPI
wheel (I checked three package names — all 404), so it needs either a compiled CLI shipped
per-platform or a small pybind11 shim. I built it here in ~5 minutes, so the cost is real
but small.

### 4. Key detection — the worst measured result in the audit

The chroma path is textbook (CQT chroma → beat-sync → mean vector → Pearson against 24
rotated Krumhansl/Faraldo profiles). It is also **structurally unable to tell a minor key
from its relative major**, because they share the same pitch-class set.

I tested it: 24 synthetic triads (I–V–vi–IV major, i–VI–III–VII minor, six harmonics,
correct tonic), run through the same scoring loop.

**Result: 12/24 = 50 %. Every single minor key was reported as its relative major** —
C min → D♯ major, C♯ min → E major, D min → F major, and so on, 12 for 12.

That matters less for harmonic mixing than it sounds (relative major and minor share a
Camelot number, so the *mix* still works) and more for everything else: the key label is
what a DJ reads, what a tutor explains, and what "this is a minor-key track" means for
mood-based selection. It also means our key output cannot be compared to MIK's, which is
the parity target.

The code already contains the fix — `_score_chord_profile()` does roman-numeral functional
scoring with tonic and last-chord bonuses, which is precisely how you resolve relative
major/minor. But it only runs when chord data exists, and chords come from allin1, which
**fails on 4 of 55 tracks**. So the good path is gated behind the fragile one.

**How close can we get to MIK?** The best public evidence is a 2026 lab report that
ear-keyed 200 tracks across six genres and ran the field:

| Tool | Overall | Dance/electronic | Pop | Hip-hop | Jazz/soul |
|---|---|---|---|---|---|
| Mixed In Key 11 | **89 %** | **94 %** | 90 % | 87 % | 80 % |
| rekordbox 7 | — | 82 % | 73 % | 63 % | 63 % |
| libKeyFinder | 76 % | 90 % | — | — | 70 % |
| Beatport | 60 % | — | — | — | — |

Caveat: one listener, 200 tracks, one test — treat it as the best available estimate, not a
law. But the ordering is consistent with everything else known about these tools.

**Verdict: investigate, don't swap yet.** libKeyFinder at 90 % on dance is the free ceiling,
and it is GPL-3.0 with no CLI in the Homebrew bottle (library only), so adoption means
writing a ~40-line C++ CLI and fixing the toolchain (see below). Before spending that,
the cheap win is to make the functional scoring path work without allin1 — a beat-synchronous
chroma-to-chord estimate is enough to break the relative-key tie, and that is a few hours,
not a new dependency. Measure ours against libKeyFinder on the same 55 tracks afterwards;
if we are within a few points, keep ours and skip the GPL binary entirely.

### 5. Loudness — clean bill of health

Measured on 8 real candidate tracks against ffmpeg's `ebur128` (libebur128, the reference
implementation):

| | Median difference |
|---|---|
| pyloudnorm vs libebur128 integrated | **0.023 LU** |
| pyloudnorm default filters vs `DeMan` filters | **0.045 LU** (systematic) |

0.023 LU is well inside the ±0.1 LU that matters. **Keep pyloudnorm.** The one free
improvement: pass `filter_class="DeMan"` — pyloudnorm's own documentation distinguishes
its default filters from De Man's "fully compliant" ones, and the gap is a consistent
0.045 LU. One keyword argument, no risk.

### 6. True peak — mostly right, wrong in one specific and dangerous case

On real music our 4× `resample_poly` meter tracks libebur128 to a **median 0.04 dB**
(worst case 0.65 dB on a hot master). That is fine.

But the calibration test is not fine. A sine at fs/4 with 45° phase has a true peak exactly
at its sample peak × √2 — 0.00 dBTP for a full-scale signal, and the canonical case where
sample peak and true peak diverge:

- expected: **0.00 dBTP**
- ours: **−1.92 dBTP** (under-reads by 1.92 dB)
- libebur128: +0.60 dBTP

A 997 Hz tone at −1 dBFS reads −0.99 / −1.00 — both correct. So the error is specific to
energy near half-Nyquist, which is exactly where cymbals, hats and distorted guitars live.

The cause is the interpolation filter: `resample_poly(seg, 4, 1)` uses scipy's default
Kaiser-windowed FIR (81 taps at 4× upsampling), whose transition band starts well below
half-Nyquist and attenuates content there by ~2 dB. BS.1770-4 Annex 2 specifies a defined
48-tap polyphase filter for exactly this reason.

**Why it matters:** with a −1.0 dBTP ceiling, a 1.9 dB under-read means a file can measure
−1.0 and actually be +0.9 — which clips after MP3/AAC encoding, where the codec's own
reconstruction overshoots. That is a real, shipping-quality defect, and it is cheap to fix:
design a proper 4× FIR (passband to 0.45·fs, stopband from 0.5·fs, ≥100 dB) instead of
relying on the default, or delegate the measurement to `libebur128` via ffmpeg.

### 7. Energy — not just dead, misdesigned

`energy.py` computes five features (LUFS 0.30, spectral flux 0.25, pulse clarity 0.20,
onset density 0.15, HF ratio 0.10), then `finalize()` z-scores each against
`library_stats` and maps through the library's own normal CDF to an integer 1–10.

**The z-score is the bug.** Energy measured relative to the current library means adding
one track changes every other track's energy level. It cannot be compared across libraries,
cannot be cached, cannot be explained to a user ("why is this a 6?" — "because of the other
54 tracks you own"), and it silently redefines itself every time the library grows. That is
why it is inert today: there is no library to normalise against, so the CDF never runs.

What the vendors actually do is not public. MIK's own statement, via DJ.Studio's help
centre, is only that energy is calculated from song content and is "not necessarily linked
to tempo". Pioneer publishes nothing. So any formula we ship is ours to defend, which means
it should be **absolute, documented, and anchored to reference tracks**.

Proposed formula, in order of what actually separates a 3 from an 8 in a DJ set:

1. **Low-band energy share** (20–120 Hz, fraction of total RMS) — the physical "weight".
2. **Sustained loudness**: 90th-percentile short-term LUFS over 4-bar windows, not the
   integrated value (integrated rewards long quiet intros).
3. **Percussive density**: onsets per bar from the existing beat grid, normalised by meter.
4. **Spectral centroid stability** — high-energy dance tracks hold a steady centroid; busy
   or dynamic tracks wander.
5. **Dynamic range**: LRA. Inverted — a squashed track reads as more energetic.

Map to 1–10 with **fixed anchors** calibrated once against a handful of tracks with known
MIK values, then frozen in the config. Store the per-feature values so every "why is this
an 8?" is a query, not a stored sentence — which is already the project's rule.

### 8. Structure — we probably do not need it for previews

allin1 fails on 4/55 tracks with "too few chords", and it is the gate on the good key path
(see §4). For a 30 s preview at 128 BPM you are inside 16 bars — one section, maybe two.
The question that actually matters is "does this window start on a downbeat and run a whole
number of 8-bar phrases", and that is arithmetic on the beat grid we already have, not
structural segmentation.

SongFormer (2025) is the current SOTA for full structural analysis and is open source, so
if full-length mix projects arrive later it is the one to adopt. For now: **take allin1 off
the critical path**, use bar arithmetic for previews, and keep structural labels as an
optional attribute for full-length work.

---

## Top three migrations

### A. Mel-Band RoFormer for final vocal extraction — 8 h

**What changes.** There is no separation module to modify; there is one to create.

- `djset/mix/stems.py` *(new)* — a thin wrapper: resolve model → run `audio-separator` as a
  subprocess → return paths to `vocals` / `instrumental`. Subprocess, not import, for the
  same reason demucs is a subprocess: torch versions and memory ceilings.
- `djset/mix/render.py` — consume stems instead of the full mix when a stem set exists.
- `configs/models.yaml` — model filename, expected SHA-256, licence field, and the
  `separation_backend` selector (`htdemucs` | `mel_band_roformer`).
- `djset/analyze/executor.py` — optional pre-stage, off by default.
- `pyproject.toml` — `[project.optional-dependencies] sep = ["audio-separator>=0.49.1"]`.

**New dependency.** `audio-separator` (MIT) + `onnxruntime`. Weights (~400 MB) download to
a cache directory at first run and are **never committed** — add the cache path to
`.gitignore`. Check the specific checkpoint's licence before advertising the model by name.

**Acceptance test.**
1. Determinism: same input → byte-identical stem (hash), twice.
2. Reconstruction: `vocals + instrumental` differs from the input by < −60 dBFS.
3. Budget: a 30 s clip completes in < 180 s on this machine, peak RSS < 1.5 GB.
4. Golden file: a 10 s reference clip's vocal stem hash is pinned in `tests/`.

**What could regress.** Render time ×8.4; disk (weights + cached stems); stem length and
level conventions (RoFormer output is not guaranteed to be sample-aligned or unity-gain
with the input — normalise and verify against the reconstruction test); the `--two-stems`
assumption in the current render path; and any test that assumes a stem stage is absent.

### B. Least-squares tempo — 2 h

**What changes.** `djset/analyze/tempo.py` only. Replace the body of `_refine_period()`
(keep its clean-run detection, which is correct) with the OLS fit; add
`bpm_sigma_cents` to the `TempoAnalyzer` attribute set; leave `bpm_raw`, `bpm_confidence`
and `beat_grid` untouched.

**New dependency.** None.

**Acceptance test.**
1. On the 4 synthetic fixtures, |error| < 0.5¢ (currently up to 1.19¢).
2. A 128.000 BPM click track returns 128.000 ± 0.01.
3. Re-running over the 55-track library changes `bpm` for ≥ 90 % of tracks, and every new
   value lies within the reported 1σ of the old one — *except* the known octave errors,
   which should be listed explicitly, not silently absorbed.

**What could regress.** Every stored BPM changes, so any golden test with a hardcoded BPM
breaks and any pairing threshold tuned on the old numbers shifts (the sub-cent numbers are
~3× tighter — thresholds should be re-derived, not inherited). The 20 ms lattice does not
disappear from `beat_grid`; downstream code that assumes `bpm == 60/mean(IBI)` must be
found and updated. Octave errors are untouched — they need their own fix.

### C. Rubber Band for constant-ratio stretching — 6 h

**What changes.** `djset/mix/keylock.py` — add `RubberBandStretcher` and a
`SignalsmithStretcher`, extend `STRETCH_BACKEND` to `"rubberband" | "signalsmith" |
"phase_vocoder"`, keep the phase vocoder as the default fallback for variable-rate
rendering. The render manifest already records `backend`; keep that, and add the binary's
version so a render is reproducible.

**New dependency.** The `rubberband` binary (GPL-2.0-or-later), subprocess only — never
linked, never vendored, never committed. Document the install command in the README and
fail loudly with that hint when it is missing.

**Acceptance test.**
1. Impulse test at ratio 1.052: peak loss ≤ 1.0 dB and −20 dB width ≤ 1.0 ms
   (today: 3.12 dB / 1.68 ms).
2. Determinism: same input → same output hash.
3. Budget: 30 s stereo stretched in < 8 s.
4. Fallback: with the binary absent, the engine still renders via the phase vocoder and
   the manifest says so.

**What could regress.** Speed (3.2× slower than today); a missing binary becoming a hard
failure instead of a fallback; stereo phase and channel alignment through the CLI; and the
big one — **variable-rate rendering cannot use the CLI at all**, so any tempo-curve feature
must stay on the phase vocoder, or move to Signalsmith's C++ API, or be segmented with
cross-fades (which would undo `dsp.py`'s no-click design). Decide this before the backend
selector is written, not after.

---

## Environment findings (not about algorithms, but they will bite)

1. **The C/C++ toolchain is broken after the macOS 27 upgrade.** `xcrun --show-sdk-path`
   returns `MacOSX15.4.sdk`, which no longer exists; the real SDKs are `MacOSX27.2.sdk`
   etc. Every C-extension build fails with `'iostream' file not found`. Workaround that
   works: `export SDKROOT=/Library/Developer/CommandLineTools/SDKs/MacOSX27.2.sdk`
   (this is how I got `audio-separator` and Signalsmith to build). The clean fix is
   `sudo xcode-select -r`, which needs your hands. **Until it is fixed, any new C/C++
   dependency — Signalsmith, libKeyFinder, Essentia — will not install.**
2. **Disk is the real separation constraint, not memory.** 14 GiB free, 83 % used.
   Weights ~400 MB, cached stems for 55 tracks ~2 GB. Fine, but not indefinitely.
3. `signalsmith-stretch` has **no PyPI package** under any of three names (all 404). It
   builds from a header-only C++ source in about 5 minutes, including its `linear`
   dependency and the `cmd/util` submodule.
4. `libkeyfinder` is in Homebrew (2.2.8, GPL-3.0-or-later) as a **library only** — no CLI
   binary ships in the bottle. Adoption needs a small C++ wrapper.
5. `beat_this` exposes `Audio2Frames` (raw 50 Hz beat/downbeat activations), which is how
   sub-frame refinement is possible later. It is not needed for tempo.

---

## What I could not measure, and would need to

- **Our key detector on real music.** No ground truth on this machine (no library, no MIK
  tags). The 50 % figure is synthetic and is a structural finding, not an accuracy estimate.
- **Mel-Band RoFormer's SDR on our actual catalogue.** MUSDB18-HQ is rock/pop-heavy; the
  tracks here are 80s pop, new wave and bossa covers. The +3.5 dB is a same-dataset result,
  not a promise about these files.
- **`mdx_extra_q` on electronic material** — the StemSplit benchmark puts it ahead of
  htdemucs on bass (11.42 vs 9.78) and drums (11.49 vs 10.01) at RTF 0.197, but the
  benchmark set has little EDM.
- **Whether ±1¢ tempo is causal for your keep/reject decisions.** n = 4. The −1.20¢ reject
  is inside the band the keepers occupy, so tempo alone does not explain it. Sub-cent
  removes tempo as a variable; it will not by itself make every pairing good.
