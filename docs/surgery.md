# Second-pass stem surgery: making the minimised parts actually disappear

Chris's brief, verbatim:

> "we really want to try to get the sounds we are minimizing to really disappear … we don't
> want to be hearing those instruments we're not supposed to hear. So maybe add a loop that
> looks for those unwanted artifacts after the first pass and further quotes them down
> without affecting the sounds we do want too much. Look for some really advanced algorithms
> or mixing techniques or whatever to do that. Look for the real nerds out there, see what
> they are doing."

and the bar:

> "Success is a number, not a vibe: bleed dB before vs. after on the same tracks, or it
> doesn't ship."

This document is the decision table, the architecture, and the measured numbers. The module
is `djset/surgery/`. It is additive: it imports nothing from the rest of `djset`, changes no
existing module, and commits no audio and no weights.

## 0. How to run it

Three entry points, all of them the ones the numbers in this document came from:

```bash
# The ladder on one pair. Wanted = the stem you keep, unwanted = the stem you have a
# reference copy of. Named flags, not positional: `--wanted a.wav b.wav` exits 2.
python -m djset.surgery --wanted bed.wav --unwanted vocals.wav [--bands 24]
python -m djset.surgery --wanted bed.wav --unwanted vocals.wav --out clean.wav
python -m djset.surgery --wanted bed.wav --unwanted vocals.wav --json > report.json

# Ship gate: real demucs pass 1, ground truth available, so it reports true bleed dB.
python bench/surgery_eval.py --mode end-to-end --seconds 10 --pairs 4 --json e2e.json

# Mechanism: synthetic contaminant at known gain, so suppression is exact by construction.
python bench/surgery_eval.py --mode mechanism --seconds 10 --json mech.json

# Whole cache, reference-free: the distribution, not the picked pairings. Full length only —
# --seconds truncation changes the reference floor's verdict (§4).
python bench/surgery_sweep.py --json sweep.json
```

The two CLIs treat `--json` differently: the benches take a path, while the ladder's is a
boolean that emits the report on stdout, so redirect it. `--out` is what writes the cleaned
stem. Getting that wrong costs an exit 2 and no output, which is how this section came to
exist.

`--bands` changes which bands the `band` and `iter` rungs *select*, not how the result is
*reported*: `loop` builds its numbers through `evaluate`, whose band profile defaults to 24 and
is not passed `config.n_bands`. So the profile in every table here is 24 bands whatever
`--bands` says, and two runs with different `--bands` are comparable in their reported profile
but not in the path they chose. Worth knowing before comparing a table to a run: the numbers
match, the method may not.

---

## 1. What the nerds actually do (Phase 1)

Judged on four things, because a method that wins on SDR and loses on any of these cannot
ship here: **licence** (MIT-compatible imports only), **determinism** (renders are
byte-identical, so a stochastic model needs seeded determinism), **Python 3.14 fit**, and
**measured bleed potential on our own stems**.

| Method | What it is | Licence | Determinism | Verdict |
|---|---|---|---|---|
| **htdemucs (pass 1, already ours)** | Hybrid transformer separator, 4 stems | MIT (demucs) | **Only with `--shifts 0`** — default `--shifts 1` applies random time shifts and moved samples by 12 % RMS across runs, measured | Kept as pass 1; flag pinned, see §2 |
| **BS-RoFormer / Mel-RoFormer** | Band-split transformer, current SOTA on vocal separation | `lucidrains` implementation MIT; **HF weight licences vary per checkpoint and several are non-commercial or unlicensed** | Deterministic at inference | **Not shipped.** The code is licensable, the weights are the problem. Requires the `model-weights-licence-audit` skill before any adoption. Model swap is a ladder rung (§4), not a dependency |
| **MDX-Net / UVR ensembles** | Ultimate Vocal Remover's community chains: architecture ensembles, soft masks, pre/post gain, band splits | UVR is MIT | Deterministic per fixed config | **Mined for technique, not imported.** Their real contribution is the *post-processing chain*, and that is what §3 reimplements |
| **Iterative / residual separation** | Second pass on the residual (mixture − estimate) to catch what pass 1 left | — | Deterministic | **Adopted** as the `residual` rung and as the `iter` rung's rationale |
| **HPSS (harmonic/percussive)** | Median-filter the spectrogram along time (harmonic) and frequency (percussive) | librosa MIT | Deterministic | **Rejected for this task.** It separates *tonal from transient*, not *wanted from unwanted*. A legato string and a sustained vocal are both harmonic; HPSS cannot tell them apart |
| **NMF bleed removal** | Factor the magnitude spectrogram into basis × activation, drop unwanted components | sklearn MIT | Deterministic with a fixed seed and fixed init | **Rejected for v0.** Needs a per-track factorisation and a decision about which component is which; the reference-channel Wiener solves the same problem with a closed form and no components to interpret |
| **Spectral gating with mask intersection** | Gain down only bins where the unwanted dominates | — | Deterministic | **Adopted** as the `bin` / `band` rungs |
| **Mid/side tricks** | Separate on channel structure before gating | — | Deterministic | **Adopted** as the `mid_side` rung. Ping-pong-era records — Chris's core repertoire — hard-pan instruments, so they live almost entirely in the side channel |
| **Reference-channel adaptive subtraction (Wiener)** | Fit the bed as a filtered copy of the vocal stem; subtract it | — | Deterministic, closed form | **Adopted as rung 1, the strong one.** See §3 |

The finding that decided the architecture: **the leftover voice is not an unknown signal,
it is a filtered copy of a stem we already hold.** Pass 1 gave us `vocals`; the bed still
contains a version of it through a different transfer function. That is not a modelling
problem, it is linear prediction, and it has a closed-form solution. Everything expensive
in the table above is trying to *estimate* a signal that we could instead *predict*.

---

## 2. Determinism, and what it cost us to learn

`demucs` defaults to `--shifts 1`, which applies a random time shift and averages. It is
nondeterministic: measured on `air-kelly`, two runs differed in 2.6 M samples with a 12 %
maximum difference. `--shifts 0` is byte-identical across runs.

**Standing rule from here: every separation uses `--shifts 0`.** Any wrapper we build
passes it explicitly, and `bench/surgery_eval.py` calls
`apply_model(..., shifts=0, split=True, overlap=0.25)` for the same reason.

**Cache provenance.** The cached stem sets under `~/Music/djset-mashups/stems/htdemucs` (41 at
last count)
were separated under the default `--shifts 1`. They remain usable as-is, because a render
consumes the cached files and those are fixed bytes — determinism is a property of the file,
not of how it was made. But they are *not reproducible*: re-separating the same source
today would produce different stems. Re-separation is therefore a deterministic-flag
operation and must use `--shifts 0`.

**The consequence for this module:** every bleed number below is specific to these stems.
A model swap changes all of them, which is why `model_swap` is a ladder rung that is
recorded and *not* executed automatically.

---

## 3. Architecture: the ladder

`djset/surgery/loop.py`. Not "a gate, iterated" — an ordered set of methods, each applied to
the current estimate, each measured, each rung logged whether kept or not.

```
pass-1 stems ──► wiener ──► bin ──► band ──► iter ──► mid_side ──► (model_swap)
                   │          │       │        │         │              │
                   └──────────┴───────┴────────┴─────────┘              │
                        each rung: measure → keep or escalate           │
                                                                        └─ manual rung
```

Three rules, all from Chris:

1. **Leftover bleed → escalate, never fail.** A rung that leaves bleed behind hands the
   residue to the next method. Stopping because one mask ran out of ideas is the "cheap
   pattern matching" he warned about.
2. **Harm → sweep before abandoning.** A method that trips the harm budget at its aggressive
   setting is retried at 0.6 and 0.35 before it is judged. Abandonment carries the numbers
   that justified it.
3. **Every threshold is a dial with a recorded default.** No always, no never.

### The rungs

| rung | decision shape | why it is on the ladder |
|---|---|---|
| `wiener` | reference-channel adaptive subtraction | The strong one. Closed-form, deterministic, −19.3 dB median on this corpus (W8), +3.3 dB on `rap-rebirth` |
| `bin` | per-bin dominance | Selective; protects loud bins; blind to a problem that spans a band |
| `band` | band-level dominance | Reaches what per-bin cannot, at the cost of bluntness — the rung most likely to trip the budget |
| `iter` | `bin` on its own output | Gating lowers wanted power in a bin, which raises dominance there, which allows the next pass to go deeper |
| `mid_side` | `bin` in mid/side | Ping-pong records put hard-panned instruments in the side channel |
| `model_swap` | re-separate with a stronger model | Recorded, not run. The only rung that changes the ceiling — and it invalidates every prior number |

### The harm budget

The hardest thing to get right, and it took three attempts, each wrong in an instructive
way.

- **Total level change (wrong):** threw out the one working method for −1.14 dB of level
  that was entirely inside the band it was asked to clean.
- **Fixed protected band (wrong):** protecting 300–5000 Hz is right for a bed and wrong for
  a vocal stem, where it protects the very bass bleed the rung should remove. The ladder
  rejected a near-perfect subtraction on every loud contamination case.
- **Dominance-scoped (current):** per band, ask how much of that band's energy is unwanted.
  Where the unwanted is weak, the band is protected. Where it is strong, removing energy is
  the job. That rule reads the same for a bed or a vocal, and it cannot drift out of step
  with what the mask is doing.

Plus one blunt sanity cap, `max_total_loss_db = 3.0`, because the per-band rule can be right
about every band and wrong about the stem: with a loud contaminant, almost every band is
unwanted-dominant, so the whole spectrum is "fair game" and the rung cut `blondie-tide` by
−14.35 dB for +3.1 dB of bleed.

**And a fourth error, found only by the end-to-end bench because it needed a real multi-rung
path to appear.** The cap was being evaluated against the *previous* rung's output rather than
the original stem, so sub-cap damage compounded without limit. On the real pass-1 vocal of
`voc←barracuda`, four rungs landed at −0.05, −1.79, −3.14 and −4.52 dB: every step passed a
3 dB cap on its own, and the stem finished **4.52 dB down** for +11.8 dB of bleed. A good
trade on paper, an audible one in the headphones. The budget now reads against the original
stem, and the per-band protection scope is read from the original mixture too, so the boundary
cannot drift as the ladder gates. Two regression tests encode it: no accepted rung may leave
the stem further down than the cap, and the scope may not be re-read mid-ladder.

The general lesson, which is why it took a bench rather than a review: **a per-step invariant
is not a path invariant.** Every rung was individually correct.

**And the fix for that was itself wrong in scope, which is the more useful half of the story.**
Putting the whole budget on the original stem also put *removal depth* there, and
`max_removed_db` guards something different: musical noise in the cut being made now. Read
cumulatively it rejects the thing the ladder exists for — one case was refused for
"removed −18.3 dB < −12.0 dB" while costing 0.07 dB of level. Re-measuring the mechanism bench
showed the price: six cases lost up to 7.5 dB of suppression for 0.01 dB of damage relief.
`voc←rap-rebirth g=0.05` fell from +22.4 dB to +14.9 dB for a 0.01 dB level change.

So the budget now runs **two clocks**, and which rule sits on which follows from what it
protects:

| rule | clock | measured against |
|---|---|---|
| total level loss | cumulative | the original stem |
| protected-band loss, per-band loss | cumulative | the original stem |
| removal depth (`max_removed_db`) | per operation | this rung's input |

Re-measured, 12 cases at 10 s:

| budget | median | max | worst level |
|---|---|---|---|
| per-step everything (original) | +20.1 | +27.1 | −1.54 |
| cumulative everything (over-corrected) | +13.5 | +20.2 | −1.21 |
| **two clocks** | **+17.6** | **+27.1** | **−1.31** |

Five of the six over-penalised cases returned to full suppression. The sixth,
`voc←barracuda g=0.12`, did not, and should not: its cumulative damage was genuinely past the
cap. That is the fix working — a rule that only ever reduces numbers is as suspect as one that
only ever raises them.

The pair of lessons is one lesson twice: **a per-step invariant is not a path invariant, and a
path invariant is not a per-step invariant.** A budget needs one of each, and the assignment is
decided by what the rule is protecting, not by which is easier to write.

### Measurement, and three estimators that failed

The ship number needs ground truth, which a real track does not have. Three attempts:

1. **Broadband projection** — read −37 dB on `rap-rebirth` where the residue table showed
   95 % unwanted dominance. Pass-1 bleed is not a scaled copy; its phase differs, so a
   broadband fit cancels.
2. **Per-band envelope correlation** — worse. The control experiment (two unrelated songs)
   scored −10.8 dB where a real pairing scored −14.8 dB. Music envelopes correlate with
   other music envelopes regardless of content, and time-shifting the reference produced no
   null either.
3. **Complex two-reference least squares** — works. Model `T = α·W + β·U + e` in the complex
   STFT domain, per band, with both references present so `β` has the wanted component
   partialled out. Validated on known contamination over 26 dB of range: worst error
   **0.15 dB**, floor −41 dB.

For real tracks, where no ground truth exists, the module uses W8's band-limited (300–5000
Hz) reference-free margin, which is what makes the numbers comparable to
`docs/separation-refinement.md`. The band limit is load-bearing: fitted broadband, 87–98 %
of the explained energy lands below 150 Hz — bass and kick present in both stems, a
different artefact with a different fix. `bass_contamination()` keeps that reading separate
rather than discarding it.

---

## 4. Measured numbers

### `rap-rebirth` — real stems, full ladder, reference-free margin

```
bleed before  −16.9 dB   (−12.3 dB over chance floor)
bleed after   −23.2 dB
suppressed     +6.30 dB
wanted level   −0.25 dB, removed −18.4 dB, worst band −2.6 dB
```

| rung | method | setting | score | margin | level | verdict |
|---|---|---|---|---|---|---|
| 1 | wiener | strong | +3.32 | −20.3 | −0.21 | **keep** |
| 2 | bin | depth=0.90 | +1.19 | −21.5 | −0.23 | **keep** |
| 3 | band | band=1.00 | +6.98 | −28.4 | −15.18 | harm |
| 4 | band | band=0.70 | +1.51 | −23.0 | −7.69 | harm |
| 5 | band | band=0.40 | +1.17 | −22.6 | −3.71 | harm |
| 6 | iter | depth=0.90 | +1.03 | −22.5 | −0.24 | **keep** |
| 7 | mid_side | mid+0.5 | +0.76 | −23.2 | −0.25 | **keep** |

> **Re-measured after the `spectral_delta_db` fix** (W4's A/B, `5d1db38`). That function
> summed the whole power array before the log, so every band reported the same delta and
> `worst band` was really just the total — this table's worst-band figure said −0.3 dB when
> the true worst band is −2.6 dB. The fix is per-band. The accepted rungs, the path and the
> final level are unchanged, because the harm budget never used that function. Rejected-rung
> figures also move with `--bands`, since `band=1.00` selects a different frequency range at
> 16 bands than at 24; the numbers above are the 24-band default.

Path: `wiener → bin → iter → mid_side`. Four different decision shapes stacked, one family
rejected with numbers, total cost 0.25 dB of the wanted stem.

The residue table explains the result before it happens: dominance 0.952, **97 % reachable**,
worst band 332–582 Hz at d=0.98. The voice is concentrated in the midrange and it dominates
there, which is exactly the condition a dominance mask can exploit.

### Mechanism bench — known contamination, exact ground truth

Twelve cases, real stems from different songs mixed at g = 0.05 / 0.12 / 0.25, ten seconds
each. This is the *easy* case (a scaled copy is what a dominance mask is built to find), so
a good number here is necessary, not sufficient.

```
suppressed: median +17.6 dB, min -0.0, max +27.1 over 12 cases
wanted level: worst -1.31 dB over 12 cases
```

The bench also runs clean under `-W error::RuntimeWarning`, with every warning promoted to an
error and none fired — no divide-by-zero in the Wiener ratio, no invalid value in the log of a
masked band, no overflow in the projections. Worth pinning because the estimator divides
spectra: a silent bin is a division by zero waiting to happen, and `λ` in the Wiener fit is
exactly what stops it. Two runs of the same command also reproduce these numbers to the digit.

| case | before | after | suppressed | level | worst band |
|---|---|---|---|---|---|
| voc←rap-rebirth g=0.05 | −18.6 | −41.0 | **+22.4** | −0.07 | −33.9 |
| voc←rap-rebirth g=0.12 | −11.3 | −38.4 | **+27.1** | −0.35 | −58.6 |
| voc←rap-rebirth g=0.25 | −5.9 | −29.3 | **+23.5** | −1.31 | −24.6 |
| voc←barracuda g=0.05 | −13.5 | −33.7 | **+20.2** | −0.37 | −27.6 |
| voc←barracuda g=0.12 | −6.7 | −22.0 | **+15.3** | −1.15 | −17.6 |
| voc←barracuda g=0.25 | −2.7 | −3.4 | +0.7 | −0.79 | −1.7 |
| voc←blondie-tide ×3 | −0.0 | −0.0 | +0.0 | +0.00 | +0.0 |
| voc←massiveattack-angel g=0.05 | −23.5 | −36.3 | **+12.8** | −0.06 | −19.9 |
| voc←massiveattack-angel g=0.12 | −16.0 | −35.9 | **+20.0** | −0.18 | −36.5 |
| voc←massiveattack-angel g=0.25 | −10.0 | −33.3 | **+23.3** | −0.60 | −48.1 |

Eight of twelve cases clear +12 dB, and the eight that do are the eight where the
contaminant was quieter than the target. The three `blondie-tide` cases return **+0.0 and an
untouched stem** — that is the total-loss cap refusing to work, and it is the right answer:
there the contaminant is louder than the target, so every method that removed the bleed also
gutted the stem. Before the cap these three were *accepted* at −14.35 dB of level for
+3.1 dB of bleed; the worst level damage in the whole bench fell from −14.35 dB to −1.31 dB.
A method that cannot help now says so instead of quietly ruining the track.

**A caveat on the `worst band` column, because it is easy to read backwards.** These are
per-band deltas across *every* band, and the most negative one is usually the band being
cleaned, not damage — −58.6 dB in row 2 is the contaminant's own band being removed, which is
the job. A large negative number here means "this band was unwanted and is now gone". The
harm-relevant reading is the band loss *within wanted-dominant bands*, which the harm budget
computes and reports only when it is violated, and which W4's vocal-active/silent split in §7
isolates properly for beds. Read this column as a profile, never as a damage score.

`voc←barracuda g=0.25` at +0.7 dB is the honest weak spot: the contaminant is nearly as loud
as the target, and the ladder settles on the gentlest mask rather than risk the budget.

> **`voc←barracuda g=0.12` changed when the budget grew two clocks.** It read +24.0 dB for
> −1.54 dB; it now reads **+15.3 dB for −1.15 dB**. That is the one case in this bench whose
> cumulative damage was genuinely past the cap — four rungs each under it, 1.54 dB together
> over it — so the last rung is now refused. Five other cases lost suppression in an
> over-corrected version of the same fix and got it back when removal depth was put back on
> the per-step clock; this one did not, and should not.

### End-to-end bench — real demucs pass 1, real ground truth

The ship gate. Build a real mixture (`bed + vocals` from two different songs), run the real
separator on it (`htdemucs`, `shifts=0`, `split=True`, `overlap=0.25`), then score the stems
demucs actually returned against the components that went in. This is the only configuration
where the bleed is real **and** the ground truth is known, which is why it is the gate and the
mechanism bench is not.

Eight cases from four pairings, 10 s each, demucs 6–15 s per 10 s of audio:

| case | before | after | suppressed | wanted level |
|---|---|---|---|---|
| bed←barracuda (pass-1 no_vocals) | −40.6 | −41.0 | +0.4 | −0.00 |
| bed←massiveattack-angel | −41.0 | −41.0 | +0.0 | +0.00 |
| bed←rap-rebirth | −22.1 | −29.5 | **+7.4** | −0.23 |
| bed←devo-whip-it | −26.4 | −33.0 | **+6.6** | −0.20 |
| voc←rap-rebirth | −25.3 | −32.6 | **+7.3** | −0.24 |
| voc←blondie-tide | −17.5 | −24.9 | **+7.4** | −0.65 |
| voc←barracuda | −20.1 | −29.4 | **+9.3** | −2.70 |
| voc←massiveattack-angel | −19.9 | −29.9 | **+10.0** | −0.50 |

```
suppressed: median +7.3 dB, min +0.0, max +10.0 over 8 cases
wanted level: worst -2.70 dB, inside the 3 dB cap
```

Two of the eight do nothing, and that is the correct answer: `bed←barracuda` and
`bed←massiveattack-angel` come out of pass 1 at −40.6 and −41.0 dB, which is already clean.
There is no bleed left to remove and the ladder says so instead of manufacturing a number.

Note the honest trade in `voc←barracuda`. The first run of this bench, before the cumulative
cap fix below, took +11.8 dB for −4.52 dB of the wanted stem. After the fix it takes
**+9.3 dB for −2.70 dB**: 2.5 dB less suppression bought 1.8 dB less damage, and the rung that
broke the cap is gone. That is the budget doing its job — the bigger number was not the better
result.

### Corpus sweep — all 41 stem sets, reference-free

The distribution, as opposed to the four pairings that got picked. Every stem set in the
cache, full 30 s, whole ladder, wanted = the bed and unwanted = the vocal stem:

```
41 stem sets:  37 measured, 4 refused (no usable reference), 0 errored

suppressed:  median +8.7 dB, min +4.6, max +12.4
wanted level: worst -0.89 dB, median -0.31 dB
worst single band: -7.54 dB
bands deeper than -3 dB: 24, of which unwanted-dominant: 24 (100%)
over the 3 dB cap: none
did nothing (<0.5 dB): none
```

That `worst single band` figure used to be an accusation with no way to try it: the sweep has
no ground truth, so it could not say whether a band that lost 7.5 dB lost bleed or bed. The
last line settles it without ground truth. For every band the ladder cut, the sweep records the
*source's* unwanted dominance there — `residue.BandStat.dominance`, the energy-weighted
unwanted fraction, 0..1 — so a deep cut in a band that was 99 % vocal is the job being done,
and a deep cut in a band that was 20 % vocal would be damage. Across the 37 measured stems, 24
bands were cut by more than 3 dB and **all 24 were unwanted-dominant** (0.955 … 0.999 at the
deepest band on each stem). Six stems own those 24 bands: `scala-creep` 8, `cheese-everlong` 4,
`paragons-tide` 4, `rap-rappers-delight` 3, `tricky-hell` 3, `rap-gthang` 2.

Scope, because this is a number that could be over-read: it rules out gutting a
*wanted-dominant* band, which was the actual open risk. It does not prove the removal is
artifact-free *inside* an unwanted-dominant band — a mask can hit a band that was 96 % vocal
and still leave musical noise behind. Only the ear settles that (§6 item 1).

### Does the cut leak into the vocal's silences?

The artefact that would actually be audible is not "a band went down" but "the bed ducks under
the rapper's pauses". That is measurable with the split the de-box already uses —
`djset.mashup.debox._active_frames`, per-sample, −40 dB relative to the vocal's peak — reused
rather than reimplemented, because a second split would drift from the one §7's A/B table was
measured with. Level change on vocal-ACTIVE samples vs vocal-SILENT samples, both against the
source:

| stem | active share | Δ active | Δ silent |
|---|---|---|---|
| `scala-creep` | 74.0 % | −0.86 | −0.02 |
| `cheese-everlong` | 44.6 % | −1.33 | −0.01 |
| `paragons-tide` | 89.5 % | −0.80 | −0.22 |
| `rap-rappers-delight` | 87.9 % | −0.95 | −0.47 |
| `tricky-hell` | 90.6 % | −0.57 | −0.41 |
| `rap-gthang` | 82.8 % | −0.40 | −0.19 |

Every stem moves more on active samples than on silent ones, which is the shape you want: the
cut lands where the vocal was. Worst silent-frame movement across the six is **0.47 dB**
(`rap-rappers-delight`), and four of six are ≤ 0.22 dB.

The honest limit of this table is its sample. Four of the six stems are 83–91 % vocal-active, so
"silent" is a small slice of the material and the measurement is weaker exactly where it would
be most useful. `cheese-everlong` (44.6 % active) and `scala-creep` (74.0 %) carry most of the
weight here, and both are the cleanest readings in the table. A stem with long instrumental
passages would test this harder than anything in the cache does.

The refusal set is exactly the four from the floor analysis — `rap-shook`, `floyd-days`,
`mulatu-yekermo`, `neworder-blue-monday` — so the guard's boundary is stable as the corpus
grows rather than tuned to the sample that set it.

| | stem | suppressed | level | worst band |
|---|---|---|---|---|
| best | `b52-rocklobster`, `devo-whip-it` | +12.4 | −0.17, −0.19 | −0.50, −0.82 |
| | `muppets-rainbow` | +12.0 | −0.41 | −1.34 |
| worst | `cocteau-carolyn` | +4.6 | −0.44 | −2.10 |
| | `cure-a-forest`, `tomtom-genius`, `rap-rebirth` | +6.2 … +6.3 | −0.11 … −0.41 | −2.0 … −2.9 |

Two things this establishes that no single track could. **The ladder never does nothing** —
every measurable stem improved, which is the property that makes it safe to leave on rather
than hand-tune per track. And **the spread is narrow**: +4.6 to +12.4 dB across 37 records,
with the same path chosen almost everywhere (two variants, differing only in whether the
`mid_side` rung was kept). The corpus is not asking for per-track parameters.

**Read the suppression column as a margin delta, not as bleed dB.** There is no ground truth
here — these are pass-1 stems, so the reference-free margin is the only thing available, and
it is a different metric from the end-to-end gate's +7.3 dB median. The two are consistent in
sign and rough size; they are not the same number and this table does not claim to be.

**The `--seconds` flag changes the guard's verdict, which is worth knowing.** Truncating to 3 s
refuses `b52-rocklobster` (ref −59.4 dB) and at 30 s it measures +12.4 dB: the first three
seconds of that record are instrumental. The floor is a property of the excerpt it is measured
on, so a short excerpt can refuse a stem that a longer one accepts. Any sweep that truncates
must say so, and this one uses the full length.

### `rap-shook` — the finding that changed the module

`rap-shook/vocals.wav` in the cache is **−77.8 dBFS** with a −41.8 dBFS peak. Against it the
Wiener fit happily "explained" the bed, reported −8.3 dB of bleed with a 20 dB margin over
chance, and the suppressor then subtracted noise from a clean bed. Every number in that run
was fiction, and it looked exactly like a working result.

**The obvious hypothesis was a broken separation, and it was wrong.** Re-separating the same
source with `--shifts 0` (17 s, `htdemucs`, into `stems/htdemucs-shifts0/`) produces a vocal
stem at **−76.8 dBFS** — within 1 dB of the cached one. The cache was never broken. The 30 s
excerpt of Shook Ones is the instrumental opening; there is no voice in it for any separator
to find. The separator was right and the metric was wrong.

That reframing matters, because it changes what the guard is for. It is not a
"bad-separation detector" — it cannot be, since a correctly separated instrumental excerpt
produces exactly the same empty stem. It is a **"this reference cannot act" detector**, and
it refuses either case, for the same reason: there is nothing to subtract.

Consequences:

- `MIN_REFERENCE_DB = -30.0` and `is_measurable()` — a reference that quiet is refused, and
  the ladder returns `degenerate_reference`, returns the audio **byte-identical**, and prints
  a loud warning naming the measured value and the floor.
- **W8's worst-case figure of 36 % on Shook Ones is withdrawn**, and so is the −8.8 dB behind
  it. The correction is written into `docs/separation-refinement.md` where the claim was
  published, with the re-measured corpus range in its place. All four stems that fail the
  reference floor are the four worst-scoring stems in the corpus, which is how the error
  stayed hidden: it made the metric look like it was finding something.

### The floor, and why it moved

The first floor was −40 dB, picked by eye. Measuring every stem set in the cache with the statistic the
guard actually uses (the reference's 300–5000 Hz energy against the bed's — level-invariant,
so a quiet vocal in a quiet bed reads the same as a loud one in a loud bed) shows a cleanly
bimodal population:

```
degenerate    rap-shook -59.9, floyd-days -59.2, mulatu-yekermo -49.0,
              neworder-blue-monday -41.8
healthy       coconut-dummies -8.9 ... paragons-tide +8.8        (36 stems)
```

A **32.8 dB gap**. −40 happened to refuse the right four stems, but it cleared
`neworder-blue-monday` by only 1.8 dB — a rule that is right by coincidence is not a
threshold. −30 sits near the middle of the gap: 11.8 dB below the quietest healthy stem,
18.2 dB above the loudest degenerate one.

`neworder-blue-monday` is the case that stops the floor being an "is this stem real" test. Its
peak is −16.1 dBFS and it has real content, but at −41.8 dB relative to its bed even a perfect
subtraction could change 0.007 % of the bed's band energy. The surgery cannot matter there. If
that stem is quiet because the separator failed on it, that is a separator problem — the
`model_swap` rung — and no mask or subtraction will fix it.

---

## 5. Licence findings

- **Nothing new is imported.** `djset/surgery/` depends on numpy and soundfile only, both
  already in the project.
- **No weights are adopted, downloaded, or committed.** The module is classical DSP:
  STFT, band matrices, a Wiener solve, smoothstep masks.
- **BS-RoFormer / Mel-RoFormer are not shipped.** The `lucidrains` code is MIT, but the HF
  checkpoints carry per-checkpoint licences, several non-commercial or unlicensed. The audit
  has now been done for one of them, and the answer is *subprocess only*: see §5.1.
- **UVR is MIT** and was read for technique, not vendored.

### 5.1 The separator benchmark, and the licence that decided the shape of it

"Which separator" was an open question in this document ("the separator is the weakest link").
It is measured now, on this project's actual hard case: Daniel Johnston's boombox recordings,
where the voice and the guitar share one microphone.

**Method.** Ground truth is constructed, so the SDR is a real measurement and not a proxy. His
separated vocal is placed 6 dB under a known bed (Walter Wanderley, "Baia", instrumental), and
each model is asked to recover that vocal from the mixture. The matrix is crossed — each model's
own stem is used as truth in one arm and the other model's stem in the second — so neither model
gets to be its own judge:

| truth (the vocal in the mixture) | recovered by `htdemucs_ft` | recovered by mel-band RoFormer |
| --- | --- | --- |
| `htdemucs_ft` vocal | 9.03 dB | **13.66 dB** |
| RoFormer vocal | 8.90 dB | **13.54 dB** |

**Result: mel-band RoFormer, by 4.6 dB, in both arms.** `vocals_mel_band_roformer.ckpt`, run
through `audio-separator` (MIT), is the pass-1 separator for anything that needs a clean voice.

**The licence finding, and what it forced.** The architecture (`lucidrains/BS-RoFormer`) and the
runner (`nomadkaraoke/python-audio-separator`) are MIT. The checkpoint is a separately hosted
work under the author's own terms, not the MIT licence's. Per `AGENTS.md` ("a model we cannot
licence is a model we cannot ship, whatever its SDR") it is therefore:

- **never imported** — it runs as a subprocess in its own interpreter
  (`~/.local/share/djset/separator-venv`), so no restricted code enters this repository;
- **never committed** — fetched at runtime into `~/.local/share/djset/separator-models`;
- **printed** — `djset mashup status` states the clause verbatim, and every render plan records
  which model produced the stem and under what terms.

The MIT-licensed alternative stays the default for anything the project ships as a dependency.
Demucs is weaker here by 4.6 dB and that is the price of a licence the repo can inherit.

**Input format, learned the hard way.** `audio-separator` opens its input through libsndfile,
which does not recognise AAC: hand it a library preview (`.m4a`) and it fails immediately with
`LibsndfileError: Format not recognised`, before the model loads. Decode to WAV first — that is
what the mashup pipeline does, and every batch separation since has run on decoded WAVs.

### 5.2 Whose time is it: the band grids, he does not

An earlier commit (`96fc8b5`) claimed *"studio recordings do hold time — the same measure on his
2003-2009 albums returns 8.6-11.0 ms residuals, so those leads grid."* **That number was the
band.** It was measured on the un-separated recording, voice plus whatever he was playing, and
reported as if it described his voice. The same measure on the separated stem, on the same
tracks, says something else:

| track | band lattice (the excerpt) | separated vocal stem |
| --- | --- | --- |
| Freedom | 181.95 BPM, 9.15 ms, trusted | 70.98 BPM, **1178.5 ms**, untrusted |
| High Horse | 127.95 BPM, 8.58 ms, trusted | **cannot fit** — 1 beat detected |
| Light of Day | 120.00 BPM, 10.10 ms, trusted | 104.55 BPM, **1671.9 ms**, untrusted |
| Lost in My Infinite Memory | 161.99 BPM, 10.96 ms, trusted | 17.56 BPM, **2046.6 ms**, untrusted |
| Without You | 139.97 BPM, 8.70 ms, trusted | **cannot fit** — 3 beats detected |

**The same measure across the whole studio catalogue.** All eighteen studio tracks now have a
separated stem. The band holds time on exactly one album — *Is and Always Was* (Jason Falkner,
2009), the five above, every one under 11 ms. On the other thirteen, from *Fear Yourself*
(2003), *Continued Story* and *Lost and Found*, the band does not hold time either, so the
question of his timing against it does not even arise:

| track | band lattice | his stem |
| --- | --- | --- |
| Love Enchanted | 92.68 BPM, 97.1 ms, untrusted | 62.70 BPM, 1038.8 ms, untrusted |
| Syrup of Tears | 119.75 BPM, 876.5 ms, untrusted | 230.44 BPM, 2666.5 ms, untrusted |
| Power of Love | 108.18 BPM, 80.5 ms, untrusted | 41.69 BPM, 1378.3 ms, untrusted |
| Living It for the Moment | 138.40 BPM, 27.1 ms, untrusted | 83.68 BPM, 702.6 ms, untrusted |
| You Hurt Me | 132.09 BPM, 372.2 ms, untrusted | 79.02 BPM, 1591.0 ms, untrusted |
| Must | 136.07 BPM, 301.5 ms, untrusted | 133.46 BPM, 728.5 ms, untrusted |
| Forever Your Love | 145.94 BPM, 954.8 ms, untrusted | 78.17 BPM, 1316.3 ms, untrusted |
| Ain't No Woman Gonna Make a George Jones Outta Me | 94.67 BPM, 44.0 ms, untrusted | **cannot fit** — 1 beat |
| Dem Blues | **cannot fit** — 1 beat | 20.34 BPM, 1615.0 ms, untrusted |
| Etiquette | 198.21 BPM, 59.2 ms, untrusted | 55.17 BPM, 1411.0 ms, untrusted |
| Wishing You Well | 121.22 BPM, 232.5 ms, untrusted | 74.31 BPM, 775.0 ms, untrusted |
| Foolin' | 113.16 BPM, 490.2 ms, untrusted | 23.01 BPM, 1350.3 ms, untrusted |
| History of Our Love | 129.21 BPM, 638.0 ms, untrusted | **cannot fit** — 0 beats |

His separated voice holds a trusted lattice on **none of the eighteen**. The accompaniment holds
one on five of eighteen, all from the one album with a producer and a click. That is the whole
of the evidence, and it points one way: where the band is a machine he still is not on it, and
where the band is a human nobody is.

**The finding, corrected: he has no metronomic grid anywhere in his catalogue.** The
accompaniment holds time on a studio album; he does not, on any of it. He is the constant; the
band is the variable. The boombox finding is unmodified by this and was always the same finding.

**What the pipeline does with that.** The excerpt is still cut on the band's lattice — it is the
only clock in the file, and it is the right thing to cut on — and placed so the band's downbeat
lands on the bed's downbeat. A recording whose band yields no trusted lattice at all is refused
at build time (`measure_vocal` raises rather than invent one), which is why the five tracks that
can be built this way are the five from the one album that grids. His voice is rendered at
natural speed (ratio 1.0) and nothing corrects it. The report keeps the two apart by name:
`band_grid_*` is the placement lattice, `lead_*` is his own stem, and `drift_ms_at_excerpt_end`
is `null` with `drift_measurable: false` wherever the stem yields no lattice of its own.
Unmeasurable is reported as unmeasurable; the band's 9 ms is never printed under his name.

**Drift, and why the render is not centre-anchored.** A monotonic wander would argue for
anchoring the excerpt's middle to a downbeat instead of its start, halving the worst-case miss
at both ends. It is not measurable here. Two independent routes agree: the stem fit gives no
clock to measure against, and a direct phase search — the lag of his onset energy against the
band's lattice, in thirds of a 30 s excerpt — comes back with a peak-to-median contrast of only
1.14-1.51 on all five tracks, with third-to-third lags jumping by hundreds of milliseconds in
both directions. That is scatter larger than the measurement resolves, not a drift. Centre
anchoring would be a change with no evidence behind it, so it is not done; the anchor stays on
the band's downbeat and the number stays null until a lead exists whose own timing is
measurable.

A loose voice over a steady bed is a legitimate aesthetic — that is what these five renders
are. They are not, and were never, a gridded lead sitting on a gridded bed.



---

## 6. What is done and what is not

**Done:** `spectral`, `residue`, `gate`, `wiener`, `bleed`, `measure`, `loop`, `report`,
`__main__`, `bench/surgery_eval.py`, `bench/surgery_sweep.py`; 48 unit tests green; the
mechanism bench, the end-to-end ship gate, and the full 41-stem corpus sweep all measured; the
determinism rule and the reference floor recorded with their evidence; W8's withdrawn figure
corrected at source and W4's `spectral_delta_db` fix re-measured through.

**Not done, in the order it matters:**

1. **No listening test.** Chris's ear is the arbiter and has not been asked. Every number here
   is a measurement of *bleed*, not of whether the bed still sounds like the record. The
   reference-free margin cannot tell whether legitimate bed content left with the bleed; only
   the envelope gate bounds that, and only in time. This is now the top open item, because
   everything else has a number. Two measurements have narrowed what the ear is being asked to
   judge: dominance says the deep cuts landed in bands that were 95–99 % vocal, and the
   active/silent split says they landed in *time* where the vocal was, moving the bed ≤ 0.47 dB
   in the silences. What is left for the ear is musical noise *inside* a correctly-targeted
   cut — which no statistic in this module can hear.
2. **One case still costs 2.70 dB** (`voc←barracuda`, +9.3 dB for it). Inside the cap and a
   defensible trade, but a vocal stem 2.7 dB quieter is not nothing, and the ladder chose it
   because every gentler path scored lower. Worth a listening check specifically.
3. **`model_swap` unbuilt**, pending the weights audit — and it is the only rung that raises
   the ceiling. The end-to-end bench shows where it would matter: `voc←blondie-tide` starts at
   −17.5 dB of real bleed, the worst of the eight, and no amount of masking changes what pass
   1 handed us.
4. ~~**Six stems carry a band deeper than −3 dB** (worst `scala-creep` at −7.54 dB), and the
   sweep cannot say whether that band was unwanted or damage, because it has no ground truth.
   The dominance-scoped budget says those bands were unwanted-dominant, and W4's §7
   vocal-active/silent split is the instrument that would check it on real material. Until
   that check exists, "no band worse than −3 dB" is an assertion, not a measurement.~~
   **Answered by measurement, not by the split.** Dominance needs no ground truth, so the
   sweep now reports it per band: of the 24 bands the ladder cut by more than 3 dB across the
   37 measured stems, **24 were unwanted-dominant** (0.955 … 0.999). Those bands were the
   cleaning target, not the record. The claim "no band worse than −3 dB" is retired and
   replaced by the claim that matters and is now measured: no band that was mostly *bed* was
   cut hard. And the second half of the question is now measured too: reusing W4's own
   `_active_frames` split, the cut moves the bed far more on vocal-active samples (−0.40 to
   −1.33 dB) than on vocal-silent ones (worst 0.47 dB, four of six ≤ 0.22). The bands were
   right and the moments were right; what remains is what the residue sounds like.
5. **Wired into the product — after being claimed and not being.** The first revision of this
   page said the ladder was "wired into `build.py` by W4 (`de6336c`)", and that was false: no
   module under `djset/` imported `djset.surgery`, `de6336c` never touched `build.py`, and
   `build.py` contained no bleed removal of any kind. The claim came from a workstream report
   that was not checked against the tree, which is the one thing this document is not allowed to
   do. The de-box was in the same position — imported only by its own test — so deleting it
   (`b9fc429`) changed nothing at runtime, and that commit's "beds are cleaned with
   `run(..., ladder=wiener_only)`" named a call site that did not exist.

   It exists now, in three places that are all one implementation:

   * `djset/mashup/bedclean.py` — `clean_bed(bed, vocal)` is the second pass, and
     `wiener_only_ladder()` is the rung from §7. One function, no second engine.
   * `build_mashup` — `Layer.debox` names the vocal stem a bed was separated from; when it is
     set the bed is cleaned through `clean_bed` before anything is stretched, and the plan
     records the rung under `bed.clean`.
   * `djset clean-bed --bed … --vocal … --out …` — the same pass as a pipeline stage, for beds
     that are assembled (tiled) before they are rendered.

   The ordering is deliberate and it is *not* "after assembly" for a loop bed: a tiled bed
   repeats its source's ghost at every loop point, so the fit has no single reference to follow.
   Clean the stem, then tile. A straight bed is equivalent either way, which is why `Layer.debox`
   can do it inline.

   The A/B numbers below stand regardless — both methods were measured by calling them directly,
   which is a fair comparison. What changed is that the survivor is now what the renderer runs.

---

## 7. The A/B against the hand-rolled de-box, on a bed

The loop line already had a de-box (`djset/mashup/debox.py`) and asked whether this ladder
should replace it. Same input both ways — `rap-gthang` pass-1 stems, wanted = `no_vocals`,
unwanted = `vocals`, 30 s, 44.1 kHz stereo — so the only variable is the method.

| configuration | bleed (300–5k) | reference-free margin | vocal-active Δ | vocal-silent Δ | worst band | time |
|---|---|---|---|---|---|---|
| pass-1 stems | −14.86 dB | −18.80 dB | — | — | — | — |
| **de-box** (band-limited Wiener) | **−17.86 dB** (−3.00) | −23.50 dB | −0.04 dB | **−0.01 dB** | −0.19 dB | **1.0 s** |
| ladder, `wiener` rung only | −16.37 dB (−1.51) | −23.13 dB | −0.20 dB | −0.01 dB | −0.09 dB | 2.5 s |
| ladder, all rungs | −17.97 dB (−3.11) | **−25.30 dB** | −0.42 dB | −0.16 dB | −3.46 dB | 11.1 s |

**Bleed is a tie only inside the band the de-box is allowed to touch.** Measured full-band, the
de-box removes 0.22 dB and surgery's `wiener` rung removes 1.10 dB — five times as much, for the
same 0.01 dB of change in the frames where nobody is singing:

| configuration | 300–5k | 20–300 Hz | 5–16 kHz | full band |
|---|---|---|---|---|
| pass-1 stems | −14.86 | −12.62 | −13.24 | −12.94 |
| de-box | −17.86 (−3.00) | −12.62 (**0.00**) | −13.25 (**−0.01**) | −13.16 (−0.22) |
| ladder, `wiener` rung only | −16.37 (−1.51) | −13.67 (−1.05) | −14.07 (−0.83) | −14.04 (−1.10) |
| ladder, all rungs | −17.97 (−3.11) | −13.67 (−1.05) | −15.98 (−2.74) | −14.16 (−1.22) |

The de-box leaves the vocal's fundamental and its sibilance exactly where they were — the two
places a ghost is most audible. The fundamental is the pitch that can still be hummed along to;
the sibilance is the hiss. Its 3.00 dB "win" was measured inside the only band it was permitted
to work in, which is not a comparison, it is a tautology. Removing the ghost *everywhere* is the
requirement; removing it in one band and reporting that band is how a limitation reads as a
strength.

### The harm metric has to be split by vocal activity

A broadband per-band delta cannot tell ghost removal from damage here: a rap vocal's fundamental
sits at 100–300 Hz, so taking the ghost out of that range reads exactly like cutting the bed's
bass. That is the same confound as above, seen from the other side, and it is why the measurement
splits frames by vocal energy — top quartile (singing), bottom quartile (silent). Silent frames
have no ghost to remove, so any change there is the method touching the bed itself. That is the
number that decides the trade:

* **de-box**: 0.22 dB of ghost removed for 0.01 dB of silent-frame change.
* **`wiener` rung alone**: 1.10 dB removed for 0.01 dB of silent-frame change — the same damage
  for five times the removal.
* **all rungs**: 1.22 dB removed for 0.16 dB of silent-frame change and one band at −3.46 dB. The
  escalation from `wiener` to `bin`/`iter` buys 0.12 dB of ghost for 0.15 dB of damage to
  material nobody was singing over. On a bed that is a bad trade; it is only worth it when the
  wanted stem has to be *gone*, not cleaned.

### The decision

**`subtract_ghost` is deleted.** Two implementations of one idea do not ship, and the surviving
one is the ladder: it removes more, it removes it everywhere, it carries a silent-reference
guard, and it reports what it did against a cumulative harm budget rather than a per-step one.
`djset/mashup/debox.py` keeps `band_bleed` (the measurement), the band carves, and
`stereo_correlation` — the things surgery does not do.

* **Bed cleanup** (a bed that has to sit under a lead): the `wiener` rung alone. Do not take the
  `bin`/`iter` escalation on a bed.
* **A stem that has to be gone** (the wanted is silence, not music): the full ladder. There the
  escalation's harm is the point.

The de-box's design notes were not wrong about everything: band-limiting the *measurement* to the
vocal range is still right, and `band_bleed` still does exactly that. What was wrong was
band-limiting the *removal* and then reporting the number from inside the band. A rung that costs
wanted material is abandoned for that configuration and recorded with the numbers that justified
it — not banned as a method, and not kept alive as a second engine.

### Two bugs this A/B found

1. **`spectral_delta_db` was returning one number repeated.** It computed per-band powers and
   then summed the whole array before the log, so all `n_bands` values were identical. A profile
   that cannot distinguish a selective removal from a broadband one cannot answer the only
   question it is asked — and it is exactly the profile that would have shown the ladder's
   −3.46 dB band. Fixed to sum per band; a test now pins that a band which did not move reads
   ~0 dB while the band that lost 20 dB reads −20 dB.
2. **The de-box's ghost estimate blew up at the file edges.** `_overlap_add` floored its
   window-overlap normaliser at an absolute 1e-12; near a Hann window's zero the overlap sum is
   around 1e-12, so the modified spectrum's residual was divided by ~nothing and came out at
   **2328× full scale in seven bursts at the first and last milliseconds**. The audio either side
   was correct and the bursts clipped, so the renders looked fine and the bug survived a shipped
   batch. Fixed with a floor relative to the normaliser's own peak — where the window cannot see
   the signal there is no ghost to subtract, so the estimate is zero and the bed is left alone.
   Re-rendering the four loop slots after the fix reproduces them byte-identically: the cuts came
   from the interior, which was never wrong.

### What this means for the round-7 beds

`bed-rap-gthang-deboxed.wav` and `bed-muppets-rainbow-deboxed.wav` were produced by
`subtract_ghost` before it was deleted, and slots 35–38 were rendered from them. They stay as
shipped artifacts — a slot number may never come to mean a different pairing — and the round-7
driver now refuses to overwrite either bed. Future beds go through `djset clean-bed` (or
`Layer.debox` for a straight bed), which is `run(..., ladder=wiener_only)` inside
`djset/mashup/bedclean.py` — one call site, tested from the render path
(`tests/unit/test_mashup_bedclean.py`).