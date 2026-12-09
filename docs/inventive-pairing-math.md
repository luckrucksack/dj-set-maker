# Pairing math that does not overfit: lattice, contrast, surprise, wildcard

Status: **design, no product code.** Read-only research. Every number below was measured on
2026-12-07 from `~/Music/djset-candidates/candidates_v5.db` (96 unique tracks, 4,560 unordered
pairs) and the taste ledger (**17 verdict entries covering 16 distinct pairings: 8 keep, 8
reject** — batch 4 added four entries on 2026-12-07 and slot 17 a fifth; slots 002 and 005 are two
verdicts on one pairing, and slots 11, 16 and 18 are rendered but unjudged). The probe scripts are in
`~/.hermes/profiles/music/cache/scratch/w8_probe*.py`; §10 says how to re-run them.

Companion docs from the same design pass:

- `docs/flavor-lattice.md` — the technique study (Reich, *Reich Remixed*, the *Red Hot* series,
  jazz-rap, Cash/Rubin, *Has Been*) and the `lattice` flavor spec, with the 13-candidate list.
- `docs/arrangement-model.md` — Part 4: the project/parts format for N-source weaves, the DAWs
  worth ransacking, and what changes in this math at three parts.
- `docs/separation-refinement.md` — what survives the first separation pass, measured on our own
  stems, and the second-pass suppressor. Read it with §2.9: it is the third candidate explanation
  for "too similar", and it was tested.

Evidence labels, same convention as `docs/mashup-techniques.md`:

- **[measured]** — produced by a script in this session, reproducible.
- **[primary]** — verbatim from a practitioner or a liner note.
- **[practice]** — widely and consistently described, no primary source in this session.
- **[inference]** — my reasoning, not anyone's stated method.

---

## 1. The diagnosis: the ranker is an agreement machine

Chris's words: *"We want to make sure we don't over-fit. If our parameters become too many and
too rigid, it becomes more likely that we will get bad pairings."* The problem is worse than
over-fitting. It is a sign error.

**What the ranker currently does.** Two rankers exist and both score *similarity*:

| where | score | dimensions |
|---|---|---|
| `djset/mix/sequence.py:137` (`pair_score`) | weighted sum | key 0.55, bpm 0.30, energy 0.15 |
| `~/Music/djset-mashups/pair_ranking_v5.json` | `key_score × tempo_score` | key, tempo-at-ratio |

The mashup ranker is already better than the sequence ranker — it is a product of two terms, not
a weighted sum, and it already chooses a ratio per pair (`"ratio": "2:3"`, `stretch_cents` measured
at that ratio) rather than assuming 1:1. But both answer the same question: *how much do these two
records agree?* Chris's taste, in his own words, is *"unlikely mixes"*. Agreement and unlikeliness
are anti-correlated by construction. Every parameter added makes the ranker **better at excluding
his taste**, and that is exactly what happened: the batch it ranked as "safe" produced the pairs he
passed on, and the outlandish ones he had to ask for became 6 of 8 keepers.

**How narrow the space is [measured].** Over 4,560 corpus pairs:

| gate | pairs passing | share of space |
|---|---|---|
| strict: ≤25 ¢ tempo, wheel ≤2, \|Δenergy\| ≤2 | 47 | **1.0 %** |
| loose: ≤40 ¢, wheel ≤3 | 189 | 4.1 % |
| tempo only: ≤60 ¢ | 428 | 9.4 % |

The ranker only ever shows him the top of a 1 % sliver, and the sliver is defined by agreeing.

**What the 16 pairings actually contain [measured].**

| verdict | lead | bed | Δ¢ | ratio | wheel | Δenergy | Δpulse | band overlap |
|---|---|---|---|---|---|---|---|---|
| keep 001 | nv-too-drunk | devo-whip-it | 19.72 | 1:1 | 1 | 0 | 0.03 | 0.82 |
| keep 002/005 | barracuda | floyd-days | 18.97 | 1:1 | 1 | 4 | 0.11 | 0.61 |
| keep 003 | immigrant | pixies-gigantic | 11.27 | 1:1 | 0 | 2 | 0.06 | 0.63 |
| keep 004 | goodbye-horses | coconut-dummies | 4.68 | 1:1 | 2 | 3 | 0.04 | **0.95** |
| keep 006 | bohemian | alone-now | 10.46 | 1:1 | 0 | 3 | 0.01 | 0.70 |
| keep 007 | esquivel-muchacha | massiveattack-angel | 32.43 | 1:1 | 1 | 1 | 0.31 | **0.27** |
| keep 008 | goodbye-horses | tricky-hell | 76.50 | 1:1 | 2 | 3 | 0.01 | 0.82 |
| reject 1 | siouxsie-cities-dust | tricky-hell | 4.62 | 1:1 | 4 | 4 | 0.09 | 0.69 |
| reject 2 | blondie-heart-glass | mulatu-yekermo | 17.67 | 1:1 | 6 | 4 | 0.03 | 0.77 |
| reject 3 | blondie-heart-glass | tricky-hell | 76.20 | 1:1 | 6 | 3 | 0.03 | 0.77 |
| reject 4 | pixies-gigantic | tricky-hell | 103.21 | 1:1 | 3 | 1 | 0.08 | 0.66 |
| **keep 014** | mansfield-fanfare | rap-massappeal | **1.51** | 1:1 | 1 | **7** | 0.158 | 0.48 |
| reject 12 | muppets-rainbow | rap-cantaloop | 12.86 | 1:1 | **2** | 3 | 0.009 | 0.71 |
| reject 13 | dissevelt-kid | rap-jump | 24.74 | 1:1 | 3 | 1 | 0.084 | 0.35 |
| reject 15 | hawkshaw-champ | rap-shook | 13.82 | 1:1 | 4 | 1 | 0.169 | 0.49 |
| reject 17 | chacksfield | rap-rebirth | **90.84** | 1:1 | **5** | 1 | 0.291 | — |

Four findings, in order of how much they change the design:

**1.1 Every verdict pair is 1:1.** Not one verdict exercises a ratio other than unison. The
ledger therefore contains **zero evidence** about 3:2, 4:3, 5:4 or phasing. Any weight we fit today
would be a weight on the only region we have looked at. The ratio space is *unexplored*, not
*validated*, and a ranker that ranks it low is making a claim it has no data for.

**1.2 The keepers span the whole contrast range.** Band overlap 0.27 (p2 of the corpus) to 0.95
(p100). Pulse-clarity gap p3.4 to p94.6. Two keepers sit at opposite ends of the same axis. **No
threshold on any single axis captures this set.** That is not a tuning problem; it is evidence that
taste here is multi-dimensional in a way a threshold cannot express.

**1.3 The key axis was the only clean split in the data — and batch 4 broke it.** At 12 verdicts
all 8 keepers sat at wheel distance ≤2 and all 4 rejects at ≥3. P(all 8 keeps landing ≤2 by chance)
= 0.0016, permutation-checked over 200,000 draws; the joint event came up 2 times in 20,000 =
0.0001. That was the most tempting number in this document, and it is now **8 keepers at ≤2, 6 of
7 rejects at ≥3** — because slot 12 (Muppets × Cantaloop) was rejected at **wheel distance 2**.

That single counterexample is the whole argument for the design. A perfect split over 12 points
would have been promoted to a gate by any reasonable process, and the gate would have been wrong
one batch later:

- 3 of the 7 rejects share one bed (Tricky "Hell") and were rejected on **vocal identity** in
  Chris's own words — *"I like the instrumental but not the vocal"*, *"the vocals on heart of glass
  are so distinctive and unique"*. A near-perfect split produced by one bed and three vocals is a
  statement about those three vocals.
- W5 measured the key detector reporting the **relative major for 12 of 12 minor keys**. A
  dimension with a 50 %-class systematic error cannot be promoted to a hard gate on the strength
  of a split over a dozen points, however small the p-value. Perfect separation plus known
  detector bias is exactly the shape of a coincidence a fit would memorise forever.
- Slot 12 was rejected for a reason no key distance can express: *"There just wasn't a good groove
  thing happening."*

Concretely: `wheel_distance` in `djset/camelot.py` **ignores the letter**, so it is immune to
W5's relative-major bug and is the trustworthy half of the key axis. The mode-sensitive term
(`key_score` 1.00 same-letter vs 0.95 different-letter in the v5 ranker) is built entirely on the
letter, i.e. on the 12/12-wrong half, and contributes a 5 % swing of noise. Keep the distance,
drop the letter.

**1.4 Surprise points the right way.** A composite rarity score, computed at the 12-verdict stage,
is higher for keeps (median 1.57) than rejects (1.20). Direction as predicted, n too small to use.
Not recomputed at 16 because the statistic is being replaced by the joint tail count (§2.4), which
is a count and therefore comparable across corpus sizes. Recorded, not acted on.

---

**1.5 What one verdict licenses — the rule this document is bound by.**

Chris, on being over-corrected: *"Just because I say something doesn't work in one situation
doesn't necessarily mean that it won't work in a different situation. Don't overdo things based on
pain."*

And on my first attempt to apply it:

> "I'm not saying that specificity is always bad. If it makes sense to be specific, be specific. If
> something should be more general, be more general. What I'm saying is think for yourself rather
> than just running cheap pattern matching and heuristics over things. Don't go for knee jerk
> reactions. It's all about nuanced thinking. Put in the extra effort to think well, rather than
> just emulating good thinking."

Both halves matter, because the first correction has a cheap answer and I took it. **Hedging every
claim is not rigor, it is the appearance of rigor** — and a document where nothing is ever concluded
is as useless as one where everything is. "Scope your claims" is a heuristic, and applying a
heuristic is the thing being objected to.

So the width of a claim is not set by a rule about width. It is set by two questions, asked about
*this* claim:

1. **What is it going to do?** A number that silently filters records must be nearly certain. A
   number that labels a render for review may be wrong most of the time and still earn its place.
2. **What happens if it is wrong?** A bad label costs one wasted listen. A bad gate costs every
   good pairing it silently removes, and nobody ever learns they were removed.

| use of a claim | confidence it needs | our example |
|---|---|---|
| **gate** — removes records before Chris sees them | very high, or it must be reversible and logged | wheel distance: a 12-verdict split is *not* enough to gate on |
| **label** — flags a render, costs a listen if wrong | low | the articulation floor: being wrong costs one labelled render |
| **hypothesis** — a dimension under test, no decision attached | almost none, if it is recorded as one | texture-attack contrast |
| **defect** — a claim about correctness, not taste | unconditional is correct | no clicks, no DC offset, byte-identical renders |

That last row is the other half of Chris's point. **"No clicks" is stated without qualification on
purpose** — a click is a defect in every configuration, so the general claim is the right shape of
claim, not over-reach. Generality is not the error; using a general claim where the evidence only
supports a narrow one is. The test is never "is this too broad?" — it is "does the evidence carry it
at the width I am using it, for the purpose I am using it for?"

The corollary is the interesting one: **a rejected pairing is often a rejected configuration, not a
rejected record.** Slot 17's Chacksfield may work as a pad under a bed rather than as the lead; slot
15's Hawkshaw may work at a different ratio or with ducking; Pixies were demoted to
instrumental-beds-only for one bed type and that demotion says nothing about another. The ledger
should record the configuration, not just the pairing, or it will teach us the wrong rule.

The corollary is the interesting one: **a rejected pairing is often a rejected configuration, not a
rejected record.** Slot 17's Chacksfield may work as a pad under a bed rather than as the lead; slot
15's Hawkshaw may work at a different ratio or with ducking; Pixies were demoted to
instrumental-beds-only for one bed type and that demotion says nothing about another. The ledger
should record the configuration, not just the pairing, or it will teach us the wrong rule.

## 2. Design: four operators, three dials

The response to "too many rigid parameters" is not fewer dimensions. It is **more dimensions and
fewer parameters**: measure a dozen things, aggregate them with four *fixed* operators, and expose
three dials a human can turn. Nothing is fitted.

```
score(L, B) = LOCK(L, B) × (1 + SURPRISE(L, B)) × (1 + WILD)
```

| operator | question | aggregation | fitted parameters |
|---|---|---|---|
| **LOCK** | do the two records share one skeleton? | `max` over lattice relations | 0 |
| **CONTRAST** | how far apart are they everywhere else? | geometric mean of percentile ranks | 0 |
| **SURPRISE** | how rare is *that combination* in our own corpus? | empirical joint tail count | 0 |
| **WILD** | what did the rigid gate throw away? | seeded stratified quota | 0 |
| **SALIENCE** | is at least one part worth listening to? | `max`, plus asymmetry as a contrast dim | 0 |

The score is a **product**. A pair with no lock scores zero no matter how surprising; a pair with
no contrast scores zero no matter how locked. Nothing can be traded off against anything, which is
what stops a large weight on one dimension from buying its way past another.

### 2.1 Dimension inventory

Fourteen dimensions, five families. All are computed from stored attributes except band profile
and repetition, which are one STFT pass over a 30 s preview each (~0.1 s per track, cached).

| family | dimension | source | status |
|---|---|---|---|
| lock | `ratio` — best simple ratio and its error in cents | `djset.core.ratio.search` | built |
| lock | `phase` — beats to one full phase sweep (`1200/Δ¢`) | derived | new, §4 |
| lock | `bar` — downbeat/bar-count commensurability | needs structure detection | **not built** |
| contrast | `band` — band-profile complementarity `1 − Σ min(a_k,b_k)`, 9 bands 40 Hz–12 kHz | measured here | new (cheap) |
| contrast | `energy` — \|Δenergy\| | `energy` attribute | built |
| contrast | `pulse` — \|Δpulse_clarity\| | attribute | built, unused |
| contrast | `density` — \|Δonset_density\| | attribute | built, unused |
| contrast | `bright` — \|Δhf_ratio\| | attribute | built, unused |
| contrast | `wheel` — Camelot wheel distance (mode-blind) | `djset.camelot` | built |
| contrast | `stereo` — L/R decorrelation (ping-pong records are wide) | measurable per file | new (cheap) |
| articulation | `on_beat_energy` of the lead — beat-synchronous onset share (§2.11) | measured here | new, hypothesis |
| texture | `perc_frac` of the lead — HPSS percussive share (§2.11) | measured here | annotation, not a dimension |
| salience | `notable` — bar-lag chroma repetition, max of the two parts (§2.8) | measured here | new, hypothesis |
| salience | `asym` — \|rep_lead − rep_bed\| (§2.8) | measured here | new, hypothesis |
| diagnostic | per-band level excess, worst band (§2.9) | measured here | new — a **render control**, not a ranker dim |
| surprise | joint tail count over the contrast dims | this corpus | new |
| wildcard | cell occupancy + Oblique label | seeded | new |

The unused dimensions are the cheapest win in the whole document: `pulse_clarity`,
`onset_density` and `hf_ratio` are **already measured for all 96 tracks** and no ranker reads them.
The keepers' spread on those axes (p3.4 to p94.6) is the evidence that they carry signal a
threshold cannot.

### 2.2 LOCK: a set, not a sum

```
LOCK(L, B) = max over r ∈ R of  f(ε_r)
f(ε) = 1                     ε ≤ 5 ¢        (musical: say "3:2" and mean it)
     = 1 − (ε − 5)/20        5 < ε ≤ 25 ¢   (measurement: consistent with r)
     = 0                     ε > 25 ¢
```

`R` is the dial `lock_family`:

- `unison` — {1:1}. Today's behaviour.
- `simple` — {1:1, 2:1, 3:2, 4:3, 5:4, 7:4} and inverses. **Recommended default.**
- `wide` — `simple` plus 3:1, 5:2, 4:5, 4:7, 7:8 and drift mode (§4).

The 5 ¢ / 25 ¢ plateau is not a taste choice, it is the measurement's own resolution. `ratio.py`
already separates the two verdicts (`musical` vs `measurement`) for exactly this reason; the plateau
makes the score read the same distinction instead of inventing a third one.

**Why `max` and not a sum:** two records need *one* shared skeleton. A pair that is 3:2 *and*
shares a key is not twice as lockable — it is the same lock plus a bonus nobody asked for. Summing
lock relations would reward coincidence.

**Ratio label convention — a trap worth naming.** `djset/core/ratio.py` reports `a/b` for
`search(a, b)`, i.e. **lead:bed**. `MashupSpec.bed_ratio` is `A:B = bed:lead` — `build.py:655`
computes `bed_bpm = master_bpm * num / den`, so a pair the ranker labels `3:2` needs
`bed_ratio = (2, 3)`. Both conventions are defensible; having both undocumented is not. Every plan
must record the label *and* which side is the numerator, or a 3:2 becomes a 2:3 silently and the
bed plays at 4/9 of the intended tempo. **[measured]** 11 of 11 renders in
`~/Music/djset-mashups/out/*/build_plan.json` are `"beat_ratio": "1:1"`, so this has never been
exercised and the trap is live.

### 2.3 CONTRAST: geometric mean of percentile ranks

For each contrast dimension `k`, compute the observed value, then its **empirical percentile rank**
`p_k` among all corpus pairs, oriented so 1 = maximal contrast:

```
p_band  = P(band_overlap ≤ observed)     # complementarity: low overlap = high score
p_energy= P(|Δenergy| ≥ observed)
p_pulse = P(|Δpulse| ≥ observed)
p_dens  = P(|Δdensity| ≥ observed)
p_bright= P(|Δhf| ≥ observed)
p_wheel = P(wheel ≥ observed)

CONTRAST = ( Π_k p_k ) ^ (1/n_dims)
```

Geometric mean, so a pair that is *identical* on any one axis scores near zero — the claim that
contrast is multiplicative, not additive. `[measured]` keeper 007 (Mucha Muchacha vs Angel) is
p2 on band overlap and p94.6 on pulse gap: extreme on two axes at once, which is what the
geometric mean rewards. Keeper 004 (Goodbye Horses vs Showroom Dummies) is p100 on band overlap —
maximum similarity — and still a keeper, because it wins on *other* axes. That pair is the argument
for never thresholding a single dimension: the geometric mean lets each pair win where it can.

Percentile ranks are used instead of raw values because the corpus distribution is the only
calibration we have. A raw 0.27 band overlap means nothing; "lower than 98 % of the pairs in our
library" means something, and it stays meaningful when the library grows.

### 2.4 SURPRISE: the joint tail, counted

The naive version multiplies per-dimension tail probabilities, which assumes independence and
manufactures small numbers. Instead, **count**:

```
S(L,B) = −log10( (1 + #{ pairs (x,y) in corpus : x dominates L,B on every contrast dim })
               / (1 + N_pairs) )
```

where "dominates" means at least as extreme on *every* contrast axis simultaneously. With 4,560
pairs the resolution is one pair, so `S ∈ [0, 3.66]` decades; a pair no other pair beats sits at
the ceiling. No distributional assumption, no weights, and the number is falsifiable: it is a
count, and anyone can re-count it.

**This is the anti-overfit property.** Surprise is defined *relative to the corpus*. Add 2,000
tracks and the same pair's surprise falls, because it is no longer rare in our library. No
threshold can be hard-coded into it, so it cannot go stale as the library grows — which is the
failure mode of every fixed tolerance in the current ranker.

### 2.5 WILD: quota sampling, not a dice roll

The wildcard is not "add noise". It is a **stratified quota over the (LOCK × SURPRISE) plane**:

1. Bin the plane: LOCK into 3 bins, S into 4 bins → 12 cells.
2. For each cell, count how many pairs the rigid gate (or any previous batch) has already spent.
3. Allocate the batch by **least-filled cell first**, weighted by `contrast_appetite`.
4. Within a cell, rank by CONTRAST and take the top of the quota.

A batch of 10 then covers the plane instead of clustering at the top-right. This is the mechanism
that produces outlandish pairs *without* a random number generator deciding what Chris hears, and
it is the direct answer to "we filtered to safe pairings": the quota is spent on empty cells, not
on the best-scoring ones.

Determinism: the only randomness is the tie-break inside a cell, drawn as
`sha256(seed | sorted pair ids)` → a fixed integer, so the same seed produces the same batch
byte-for-byte. Log it with the batch; a batch that cannot be reproduced is not evidence.

### 2.6 Why 12 dimensions is not 12 parameters

| design | free parameters | verdicts available | verdicts per parameter |
|---|---|---|---|
| weighted sum over 12 dims | 12 weights + 12 tolerances = 24 | 16 | 0.67 |
| four fixed operators + 3 dials | **3** | 16 | **5.3** |

A weighted sum over 12 dimensions on 16 pairings has more parameters than data. It will fit
perfectly and predict nothing — and it will look like progress, because the fit improves. The
operator design has three knobs a human sets by taste (`lock_family`, `contrast_appetite`, `wild`),
which is the correct amount of human input for a corpus this size: it encodes *what kind of thing
he wants to hear*, not *what he said about eleven specific pairs*.

### 2.7 The looseness schedule

Chris: *"rigid parameters get loose, not tighter, until the corpus grows."* Stated as a rule with
a number attached, so it can be checked rather than remembered:

| verdicts | allowed | forbidden |
|---|---|---|
| **n < 20** (today) | percentile ranks, joint tail counts, quota sampling, hard gates only where measurement error < the tolerance being applied | any weight fit, any learned threshold, any per-dimension cut |
| 20–60 | sign tests per dimension; monotone checks (does keeper rate rise with S?); a held-out quarter | weights; multi-dim fits |
| > 60 | a fit, if and only if it beats the fixed baseline on leave-one-out | shipping a fit that does not beat the baseline |

**The measurement-error rule, with a worked violation.** A gate may only be as tight as the
measurement underneath it. The current bed gate is 10 ms RMS residual — on a beat grid quantised
to **20 ms** (W5 measured 100 % of 3,397 stored beat times as exact multiples of 0.02 s). The gate
is half of one quantisation step: it is gating on noise.

That argues for a **looser** gate, not a cleverer one. It does not argue for a *finer* one, and the
difference matters, because the obvious fix was wrong.

**A hypothesis I proposed, and W4 killed [measured, negative].** The gate is computed over the whole
30 s preview, but a render uses an excerpt — so I proposed replacing it with a 16-beat windowed
residual. The motivation was a number: recomputing over 16-beat windows made Planet Rock (excluded)
come out *tighter* than Devo (accepted), 9.22 ms against 9.01 ms.

W4 then ran **four** estimators over the three refused beds and seven accepted ones — full-track,
sub-20 ms sub-grid, free-period refit, first-32-beats. **Finer measurement made every track worse,
accepted ones included:**

| track | full-track | sub-grid | first 32 beats |
|---|---|---|---|
| rap-planetrock | 13.91 ms | 15.05 ms | 17.12 ms |

So the 9.22 ms was **selection bias**: picking the tightest window flatters a track whose
full-track steadiness is genuinely bad. Windowed tightness is not a qualifier, the gate is
unchanged, and the mechanism the gate is actually testing — "this break's average tempo did not
move over 30 s" — turns out to be the right property after all. A played break that wanders is
penalised, and on this evidence it should be.

**The consequence for the lattice, which is the real finding.** Pair-hold requires **full-track grid
steadiness on both sides**. W4 checked all 93 lattice candidates: only **20 hold tempo on both
sides**, and the tightest ratio among those is **5:4**. That is a far stronger constraint than §3.3
assumed, and it reorders that table: 5:4 is where a pair-hold render is actually available today,
and every 3:2 candidate below is conditional on a steadiness check that most of the corpus fails.

I record this as a correction rather than an amendment because the windowed-gate claim was in this
document, presented as measured, and it was wrong. The measurement was real; the inference from it
was not.

### 2.8 Notability: an asymmetrical operator

Chris: *"I want songs that have a really catchy or groovy or otherwise noteable quality. At least
one of them. Sometimes it works where one is that way and the other is kind of boring and sometimes
those can be complementary as well."*

Two claims in one sentence, and they are different claims: **(a) at least one part must be
notable** — an asymmetrical floor, `max`, not a mean; **(b) notable against boring is itself a good
contrast** — the asymmetry is a dimension in its own right. Both fall out of the same measurement,
which is convenient, because there is only one measurement.

**What I tried first, and it failed.** A "hook recurrence" proxy — count how often the most-repeated
2-bar chroma block recurs (cosine ≥ 0.90). It returned **1.0 for every track in the verdict set**,
keeps and rejects alike `[measured]`. It is reported here because a failed proxy that gets deleted
quietly is a proxy that gets rebuilt. It cannot discriminate at that threshold, and 30 s of pop
material is repetitive enough that a looser threshold would not help.

**What held.** A chroma autocorrelation at the bar lag, normalised by the mean absolute correlation
across lags — a *repetition* measure, not a catchiness measure `[measured]`:

| | keeps (8) | rejects (7) |
|---|---|---|
| `rep_max` = max(rep_lead, rep_bed) | median **3.11** (0.31–7.49) | median 2.85 (−0.15–4.07) |
| `rep_asym` = \|rep_lead − rep_bed\| | median **2.97** (0.46–7.02) | median 2.03 (0.40–3.05) |

Both point the way Chris described: keeps tend to have one part that repeats a lot more than the
other. The strongest single point is batch 4's keeper 014 (Mansfield × Mass Appeal), which has the
highest `rep_max` (**7.49**) and the highest `rep_asym` (**7.02**) in the entire verdict set — a
fanfare that states itself once against a loop that never stops. That is one point of support, not a
distribution, and it is exactly the shape of finding that a weight-fit would over-read.

**So the operator is a floor plus a contrast term, and neither is a gate:**

```
SALIENCE(S) = max(rep_L, rep_B)          # the "at least one" claim
ASYM(S)     = |rep_L − rep_B|            # the "notable vs boring" claim, a contrast dimension
```

A pairing whose `SALIENCE` is below the corpus median is **allowed but labelled**
`no_notable_part` in the plan, so the ledger can answer whether those ever survive. That is the
loose-parameter philosophy applied to the one dimension where a hard filter would be most tempting
and most wrong: a notable record with no groove was rejected in batch 4 (Muppets × Cantaloop —
*"there just wasn't a good groove thing happening"*). One verdict is enough to show notability is not
*always* sufficient, which is enough to stop it being the only criterion — it is not enough to
conclude it is never sufficient. A hard floor would also have to answer for the reverse case, a
pairing nobody would call notable that works anyway, and nothing in the ledger addresses that yet.

**Three signals, ranked by how much they can be trusted:**

| signal | status | why |
|---|---|---|
| cover relation (a cover, or has been covered) | **external evidence**, already in the ranker as `cover_bonus` | this is what "notable" literally means: somebody else thought it was worth re-recording. Free, no model, no licence question |
| `rep_asym` (measured above) | hypothesis, needs ~8 more verdicts | cheap, directionally supported, and it is the only one that comes from the audio |
| a per-track tag Chris sets in the ledger | ground truth, but only for tracks he has heard | he is the DJ; "catchy" is his call, and the ledger is where his call lives |

An LLM-judged notability tag is defensible **only** as a labelled prior on tracks nobody has
judged, never as a score. It would be a guess wearing a number.

### 2.9 The clash question: four measures, none of which works

Chris on slot 15 (Hawkshaw × Shook Ones): *"Maybe they are too similar in some way that doesn't
work?"* On slot 13 (Dissevelt × Jump Around): *"some ducking would be needed so there isn't clashing
sounds at the same time."*

Two failure modes, so I measured four candidate measures `[measured]`:

| measure | keeps (median) | rejects (median) | separates? |
|---|---|---|---|
| band-shape overlap `Σ min(a_k, b_k)` | 0.665 | 0.662 | **no** |
| masking = overlap × (1−Δdensity) × (1−Δpulse) | 0.458 | 0.459 | **no** |
| mean per-band level excess (6 dB threshold) | 0.04 dB | 0.26 dB | weak, and keeper 002 breaks it at 2.26 dB |
| worst-band level excess | keeper 002 at **25.96 dB** (6.7–12 kHz) | reject 13 at 12.54 dB (40–80 Hz) | **no** — it flags a keeper hardest |

**"Too similar" is not measurable as similarity *by these four measures, on these pairings*.** The
rejects are not more similar than the keeps on any of the four. A similarity penalty built on them
would have scored slot 15 as *less* similar than four keepers.

What that licenses: do not build a similarity penalty on band shape, band level, pulse agreement or
density. What it does not license: "similarity does not matter". Chris's hypothesis is about musical
function — both parts doing the same job with nothing underneath to carry the groove — and none of
these four measures function. That is a gap to name. It is also a gap that one more dimension might
close, and slot 15 alone should not be the reason to stop looking.

**What the diagnostic does give is *where* a render fights, which is a render control and not a
ranker dimension.** Slot 13's worst band is **40–80 Hz at 12.54 dB excess**, and the per-band
levels say why:

| band | 40–80 | 80–160 | 160–320 | 320–640 | 640–1.3k | 1.3–2.6k | 2.6–5.2k | 5.2–6.7k | 6.7–12k |
|---|---|---|---|---|---|---|---|---|---|
| dissevelt-kid | **−23.4** | −15.6 | −10.7 | −10.5 | −4.7 | −4.5 | −10.4 | −22.7 | −34.7 |
| rap-jump | **−4.9** | −5.1 | −13.3 | −15.3 | −13.0 | −9.1 | −11.8 | −15.0 | −18.4 |

dB relative to each file's own full-band level. That is an **18.5 dB bass gap**: a 1960 electronic
record with no low end against a bass-heavy break. Nothing is clashing in the mid; the low end is a
solo, and everything above it reads as clutter. Chris's instinct is right and the number says
exactly where to act.

### 2.10 Ducking, driven by the same clock

Ducking is the fix, and it belongs in the renderer, not the ranker.

- **Input:** per-band level excess, measured at render time **from the separated layers** (we have
  them — the bed is `no_vocals`, the lead is `vocals`), not from the source files. The layers are
  what compete.
- **Priority:** `voice` > `groove` > `harmony`. The quieter part is not the one to duck; the
  *competing* part is ducked under the *priority* part. This is the *Stolen Moments* convention
  (flavor doc §1.3) expressed as gain: the bed answers, it does not compete.
- **The link to the ratio math, which is the genuinely new part:** duck events are quantised to the
  same clock as the parts. At 1:1 they land on beats; at 3:2 they land on lattice points; with
  `drift_beats` set they slide. **The sidechain becomes a rhythmic voice instead of a compressor
  artefact** — the same generalisation of house pumping that the lattice is of the loop.
- **Determinism:** we render offline, so there is no lookahead compromise to make. A 5 ms lookahead
  is free, the envelope is a pure function of the schedule, and the plan records max gain reduction
  per band so a change in the sound is visible as a number. Golden-file test required, because a
  filter is the one thing in this design that can drift between runs.
- **The static version already ships and is the crude form of it:** keeper 001's bed was cut 2.78 dB
  `gain_bound_by: full-band cap`, with `stem_mid_lufs_300_4k` the binding constraint. That is one
  number held for 27 s. Ducking is the same decision made continuously.

**A third candidate explanation, tested and rejected.** If the bed's `no_vocals` stem still
contains a ghost of its own vocal, then two vocal-led parts compete even when the pairing math says
they are complementary — and "they are too similar" would be a bleed problem wearing a similarity
description. So I measured it: band-limited to 300–5000 Hz, a median of **14 % of the bed's vocal
band is a filtered copy of the vocal we removed** (chance floor 3.4 %), worst case 36 % `[measured,
docs/separation-refinement.md]`. But **it does not explain any verdict**: the highest-bleed bed
(rap-shook, slot 15) is matched by tricky-hell, which is the bed of two keeps *and* two rejects, and
pixies-gigantic is the bed of keeper 003 at a higher bleed than rejected slot 12's bed. Bleed is a
uniform quality tax on every render, not a discriminator. That makes it worth fixing (§2.10 is the
same idea applied to level) and useless as a ranking dimension.

**The caution, stated before it is needed:** ducking hides clutter, it does not create form. Slot 13
may still fail with perfect ducking, and Chris already said to leave it behind and learn from it. So
build ducking for the *next* batch, not as a retrofit to a rejected slot.

### 2.11 Texture and articulation: why smooth strings fail

Chris on slot 17 (Chacksfield × Rebirth of Slick), rejected: *"Sometimes really smooth strings
like that are hard to find a groove to go with. Probably the more exotica style stuff can work
better."*

That is a claim about **attack**, and the naive reading of it — "sustained leads are bad" — is
wrong, because the batch-4 keeper is a sustained brass fanfare. So I measured both readings.

**First reading: timbre.** HPSS percussive energy share `[measured]` (Fitzgerald 2010 median-filter
separation, librosa):

| | perc_frac | corpus position |
|---|---|---|
| **chacksfield** (rejected) | **0.047** | **p5 — the least percussive lead in the whole verdict set, by a factor of two** |
| muppets-rainbow (rejected) | 0.163 | p30 |
| mansfield-fanfare (**kept**) | 0.144 | p30 |
| esquivel-muchacha (kept) | 0.566 | p95 |

His ear is exactly right about Chacksfield: it is at the bottom of the corpus. But the reading fails
as a rule — Mansfield, a keeper, sits *below* two rejects, because a brass fanfare is sustained
timbre with a sharp rhythmic identity. **`perc_frac` measures timbre, and what he is describing is
rhythm.**

**Second reading: does the record hit the grid?** Beat-synchronous onset energy — the share of
onset energy landing within ±40 ms of a beat `[measured]`:

| | keeps (8) | rejects (8) |
|---|---|---|
| on-beat onset energy | median **0.549**, range **0.479–0.721** | median 0.463, range 0.261–0.621 |
| beat-synchronous contrast | median 2.94, range 2.03–4.38 | median 2.50, range 1.49–3.42 |

**No keeper sits below 0.479. The corpus p25 is 0.436** — so the keeper floor and the corpus
quartile nearly coincide, which means a floor can be set from the corpus rather than fitted to the
verdicts. **Five of the eight rejects fall below the keeper floor**: 13 (0.261), 15 (0.406), 10
(0.416), 17 (0.455), yekermo (0.471).
Mansfield sits at **0.634** — the fanfare hits the grid, which is exactly why sustained timbre did
not hurt it. That is the mechanism confirmed on the one case that discriminated between the two
readings.

**Why this is the right shape of dimension.** The lock gate aligns *beats*, but perceptual locking
happens when the lead's own events land on them. A legato string pad can be perfectly beat-aligned
and still float, because it has almost nothing to align. That is not a failure of tuning; it is a
failure of **articulation**, and it is why the whole exotica pool behaves better than smooth-string
easy listening: Esquivel and Denny are staccato.

**Scope, because this is where over-generalising is most tempting.** One confounded verdict (§ the
slot-17 note above) plus five of eight rejects below a floor is enough to propose a dimension and
nowhere near enough to conclude that smooth strings do not work. The defensible claim is narrow:
*sustained, low-articulation material as the lead over a percussive bed failed here, twice, and
never survived.* The claim it does not support is that smooth strings are bad material — the same
strings under a bed, or against a legato groove, or at a slow ratio, are untested. Chris's own
words scope it correctly and I should keep his scoping: *"hard to find a groove to go with"* is a
statement about finding a partner, not a verdict on the strings.

```
ARTICULATION(S) = on_beat_onset_energy(lead)     # asymmetric: it is a property of the lead
floor           = corpus p25 (0.436 today)       # corpus-relative, so it does not go stale
label           = low_articulation               # never a filter
TEXTURE(S)      = perc_frac(lead)                # annotation, not a dimension — timbre ≠ rhythm
```

Asymmetric like notability (§2.8), and for the same reason: the bed's job is to be a groove, the
lead's job is to play with it. A pairing with a low-articulation lead is **rendered and labelled**,
not skipped — the label is what lets the ledger answer whether any of them ever survive.

**Slot 17 is confounded, and that has to be said before the texture reading is trusted.** Its
tempo distance is **90.84 ¢** — 3.7× the next worst pairing in the whole verdict set — which is far
beyond the repitch limits (`_REPITCH_CENTS_VOCAL` 12 ¢, `_REPITCH_CENTS_BED` 25 ¢), so it could only
be locked by a 5.3 % time-stretch. It also sits at **wheel distance 5**, the largest of any reject,
against a keeper population that is entirely ≤2. So slot 17 has three available explanations —
texture, key, and a large stretch — and **the verdict cannot separate them**. Chris's own account
is the texture reading, and it is the one I would trust from him, but a single rejected render
cannot arbitrate between three live causes. What it does establish is that Chacksfield is at corpus
p5 on percussive content and below the keeper floor on articulation, which is a fact about the
record independent of why the pairing failed.

**Three rejects this does not explain, stated plainly.** Slot 12 (Muppets) has on-beat energy
0.615, well inside the keeper range, and its stated failure was *"there just wasn't a good groove
thing happening"* — the same complaint as slot 17 in different words, but not the same measurement.
Siouxsie sits at 0.621, the highest articulation of any reject, and slot 09 at 0.496. So
articulation explains five of eight rejects, and three remain unexplained by every measure in this
document — which is the correct state for a dimension at n = 16.

**Three measures that failed, kept so nobody rebuilds them `[measured]`:**

| measure | result | why it failed |
|---|---|---|
| onset 10–90 % rise time | median 92.9 ms for 13 of 14 pairs | the 256-sample hop quantises rise time to 11.6 ms and the crude 10–90 % rule saturates — **the measurement is coarser than the effect, the same error as the 10 ms gate on a 20 ms grid** |
| beat coverage (share of beats with a real onset) | keeps 0.847 vs rejects 0.861 | no separation, and Mansfield scores 0.20 while being a keeper |
| onset rate | keeps 4.29/s vs rejects 4.66/s | backwards. Busy ≠ articulate: Dissevelt at 9.92 onsets/s is the busiest lead in the set and was rejected for band clash |

---

## 3. Ratios as a render mode: the lattice

### 3.1 What exists

`MashupSpec.bed_ratio` already exists (`build.py:240`) and the render path honours it
(`build.py:655`). The ranker already scores pairs at twelve ratios. What is missing is a caller:
there is no CLI flag, and 11 of 11 renders are 1:1. **This is the cheapest genuinely new feature in
the document** — the arithmetic is written, the field is plumbed, and nobody has ever heard it.

### 3.2 The math

At ratio `p:q` (bed:lead), the two grids coincide every `q` beats of the lead and every `p` beats
of the bed. Between coincidences the rhythms interlock and separate; the *perceived* pulse is the
common period, `q` lead beats. Nothing is stretched: both records play at their own tempo, which is
the entire point — a 3:2 render has no phase-vocoder artefacts on either side, where a 1:1 lock at
the same pair would stretch one of them by a third.

Worked example, keeper-adjacent: `devo-whip-it` 157.89 BPM, `esquivel-muchacha` 105.30 BPM.
157.89 / 105.30 = 1.4994, which is 3:2 to within **0.60 ¢** `[measured]`. Rendered at
`bed_ratio = (2,3)`: Devo at native 157.89, Esquivel at native 105.26, coincidence every 3 Devo
beats / 2 Esquivel beats = 1.14 s. Neither record is time-stretched. Both report **9B** — the
lattice is the only thing holding them, which makes it a clean test of whether the lattice alone
is enough.

### 3.3 The candidate pool, measured

`[measured]` Over 4,560 pairs, pairs on a non-unison simple ratio within 25 ¢:

| tolerance | pairs | share |
|---|---|---|
| ≤10 ¢ | 310 | 6.8 % |
| ≤25 ¢ | 729 | 16.0 % |
| ≤40 ¢ | 1,203 | 26.4 % |

**Honesty about those numbers.** A ratio claim built from stored BPMs inherits their measurement
error: at 128 BPM one 20 ms grid step is 72 ¢, so a pair that computes to 0.04 ¢ can still be 40 ¢
out in reality. The ratio pool is therefore a **hypothesis generator, not a verdict**. Every
candidate must be re-measured at render time with the sub-cent estimator W5 recommended, and the
plan must record the *measured* detune, not the arithmetic from the DB. Until then, treat 0.04 ¢
as "worth testing", never as "3:2".

**And a feasibility ceiling W4 measured, which overrides the arithmetic `[measured]`.** A ratio
render needs both sides to hold tempo across the whole excerpt, not just to average out right. W4
checked all **93** lattice candidates against full-track grid steadiness on both sides: **20 hold**,
and the tightest ratio among them is **5:4**. So the table above is a pool of arithmetic
coincidences, and only about a fifth of it is renderable today. Read it accordingly:

| ratio | arithmetic candidates | renderable today |
|---|---|---|
| 1:1 | — | yes, if both pass the lock gate |
| 5:4 | in the 93 | **yes — the tightest ratio that holds** |
| 4:3, 3:2, 5:3, 2:1 | in the 93 | only where both sides pass full-track steadiness; most do not |
| anything above 2:1 | in the 93 | **unverified** — nobody has run it |

The first pair-hold render is **slot 23: Hyman "Dick" × The Message, 5:4**, native tempos 1.04 ¢
apart, coincidence every 2.384 s. That is the design's first real test, and it is at 5:4 rather than
the 3:2 the candidate table leads with — because 5:4 is what the corpus actually allows.

### 3.4 What breaks at ratio ≠ 1:1

| component | 1:1 assumption | fix |
|---|---|---|
| `bed_lock_gate` (10 ms) | the bed is *supposed* to match the lead | meaningless at 3:2 — the bed must not match. Gate on the lattice error instead. |
| phrase-collision search (`mashup/phrase.py`) | collisions scored on a shared grid | still correct in the time domain; re-define a "collision" as landing on a lattice point, not a beat |
| loudness A/B | one master tempo | unchanged (the limiter is tempo-agnostic) |
| `master_bpm` semantics | sets bar length *and* the lead's rate | at 3:2 the bar belongs to the lead; the bed's bar is 2/3 of it. The plan must record both. |
| per-layer stereo (W4, shipped) | none — it is per layer and independent of tempo | unchanged, and it is the surface `split_phase` extends: `stereo` ∈ {`as-is`, `mono`, `side`, `swap`, `width`} plus `channel` |

---

## 4. Phase drift: the errors the gate throws away, used as material

### 4.1 The idea, from Reich

**[primary]** Phasing, per the standard description: *"the same part (a repetitive phrase) is played
on two instruments, in steady but not identical tempo… the two instruments gradually shift out of
unison, creating first a slight echo… then a doubling effect with each note heard twice, then a
complex ringing effect, and eventually coming back through doubling and echo into unison."*
Reich's *Piano Phase* does this with two identical twelve-note figures, one drifting by a sixteenth;
*Clapping Music* makes the shift immediate instead of gradual.

### 4.2 The parameter

A phase sweep is a **detune**, and the musical quantity is how many beats it takes to sweep the full
cycle:

```
N = 1200 / |Δ¢|        beats per full phase cycle
Δ¢ = 1200 / N
```

`[measured]` detune for a full sweep in `N` lead beats:

| N (beats) | detune | at 120 BPM |
|---|---|---|
| 8 | 150.0 ¢ | 4.0 s |
| 16 | 75.0 ¢ | 8.0 s |
| 32 | 37.5 ¢ | 16.0 s |
| 64 | 18.8 ¢ | 32.0 s |
| 128 | 9.4 ¢ | 64.0 s |

So the dial is `drift_beats: N`, and it is legible: *"sweep the phase once per 64 beats."*

### 4.3 The inversion that makes this worth building

The lock gate treats a 20 ¢ error as failure. At `N = 60`, 20 ¢ **is** a phase cycle inside a 30 s
excerpt. The errors the gate discards are the raw material for the effect:

`[measured]` the keeper pairs' detunes, and the N each would need:

| pair | detune | N for one sweep |
|---|---|---|
| nv-too-drunk vs devo-whip-it | 19.72 ¢ | 61 beats |
| immigrant vs pixies-gigantic | 11.27 ¢ | 106 beats |
| esquivel-muchacha vs massiveattack-angel | 32.43 ¢ | 37 beats |
| goodbye-horses vs tricky-hell | 76.50 ¢ | 16 beats |

Every one of those pairs is *already* in the drift range. They were rendered at 1:1 (one side
stretched, the drift removed) because the tool has no way to say "let it drift".

### 4.4 The honest caveat, from the one A/B we have

Keeper 002 (Barracuda vs One of These Days) was first rendered with the bed 8.24 ¢ out, then
re-rendered at 0.09 ¢. Chris preferred the tight one: *"does sound better on the rerender yes.
Keeper."* That is the only evidence we have on looseness, and it says **accidental looseness is
worse**.

The distinction that saves the feature: 8.24 ¢ of slop is *unstructured* — the two grids fight and
nothing resolves. A drift is *structured*: the phase moves through the cycle and comes back, so the
listener hears a compositional process rather than a mistake. That is also why drift must be
labelled in the plan and in the filename, exactly as `allow_unlocked_bed` already forces an
unlocked render to say so. **A drift render that cannot say how many beats a cycle takes is a bug,
not a feature.**

Test to run before believing any of it: render the same pair three ways — 1:1 tight, 1:1 at the
same 20 ¢ detune *without* a declared cycle, and drift at `N = 64` — and let him hear all three
labelled only by letter. If he cannot hear the difference between the second and third, the feature
is decoration and should not ship.

### 4.5 Implementation cost, honestly

| piece | cost | why |
|---|---|---|
| ratio render (`bed_ratio`) | **low** | field plumbed at `build.py:655`; needs a CLI flag, a lattice-aware gate, a phrase-collision redefinition, and a listening test |
| drift render | **medium** | needs a per-layer clock: `master_bpm` must become a clock list with a rate per layer. The limiter/loudness path is agnostic; the grid fit is not |
| **per-channel drift** (`split_phase`) | **low** | W4's per-layer stereo surface already has `channel: 0\|1`, which turns one ping-pong record into two lossless sources. Give the second channel a drift and one record phases against itself — no separator model, no second record. This is the cheapest version of the whole feature and it needs no new separation at all |
| 3-way weave | **high** | see `docs/arrangement-model.md` |

---

## 5. Oblique Strategies, framed honestly

The deck is 110 cards of aphorisms (Eno & Schmidt, 1975). The temptation is to make the card drive
the sampler. **Don't.** A card choosing a pair is astrology with good typography, and it is
unfalsifiable — two failures and one success explain equally well.

What the deck is actually good for, and what the design uses it for:

1. **A name for a decision the sampler already made.** The quota sampler picks the cell; the card
   is the label attached to it in the ledger. "Honour thy error as a hidden intention" attached to
   a drift render is *documentation*, not a method.
2. **A vocabulary for asking.** When Chris asks "why this pair?", the answer is the cell, the
   dial values, the card, and the surprise count — four facts, all logged.
3. **A reminder of the real selection philosophy**, which is Eno's *scenius*: the interesting
   output of a scene is not any one person's idea, it is the scene. The keeper collection is the
   scene; the ledger is its memory. Design consequence: spend the wildcard quota on **named
   hypotheses** (a flavor, a dimension under test), never on noise. A wildcard with no hypothesis
   attached is a wasted render.

The deterministic mechanism is §2.5, and it has no card in it at all.

---

## 6. Eno's generative thinking as selection philosophy

Eno's transferable idea is not ambient music; it is that **you build systems you do not fully
control and then curate their output.** *[practice]* In his framing the studio is a compositional
tool and the tape loop is a collaborator; the artist's job moves from execution to selection.

That is precisely the job description for this tool, and it reframes the metric. Lobsterdust
**[primary]**: *"90 % of the time they don't work… I'll usually try 20-30 songs before I lock in on
something."* A tool cannot raise the hit rate above what the material allows. It can raise the
number of *interesting failures per hour*, and it can make each failure legible so the next guess
is better informed. So the success metric for a batch is not "keeps per batch" — it is
**keeps per batch plus distinct cells explored**, and the ledger should record both.

---

## 7. What to build, in order

| # | item | cost | why now |
|---|---|---|---|
| 1 | **Loosen the lock gate to its measurement resolution** (10 ms on a 20 ms grid) | hours | the gate is half a quantisation step. W4 tested a *windowed replacement as a gate* and it lost, because the tightest window flatters a wandering track (§2.7). Windowed residual may still be the right measure for *choosing an excerpt* — that is a different question, and untested |
| 1b | **Band-level ducking, clock-quantised** (§2.10) | a week | the one fix Chris asked for by name, and the measured diagnosis of slot 13 is 18.5 dB of bass gap |
| 2 | **Read the three unused dimensions** (`pulse`, `density`, `hf`) into the ranker | hours | already measured for all 96 tracks; the keepers spread across them |
| 3 | **Ratio render, wired end to end** (`bed_ratio` + CLI + lattice-aware gate) | a day | field exists, never exercised; 16 % of the corpus sits on a lattice `[measured]` |
| 4 | **Percentile ranks + joint tail count** (replace any weighted sum) | a day | the scoring core; no fitting, self-calibrating |
| 5 | **Quota sampler + Oblique labels** | a day | the anti-safe-batch mechanism |
| 5b | **Notability floor + asymmetry** (§2.8) | a day | three weak signals, none a gate; `cover_bonus` already exists and is the strongest of the three |
| 6 | **Drift render** (per-layer clocks) | a week | needs the clock refactor; test with the three-way A/B in §4.4 |
| 7 | **Band-profile + stereo dimensions** | days | cheap, and band complementarity is the one axis where the best keeper is at p2 |

Items 1–3 are pure removal-of-rigidity and should go first: they cost days and they change what he
hears.

---

## 8. Honest limits

- **16 pairings, 8 of them keeps.** No fit is defensible. Everything above is a hypothesis
  generator, and the doc is designed so that the hypotheses are cheap to test.
- **One bed produced three of the four rejects.** The taste corpus is less independent than its
  count suggests; effective n is closer to 4.
- **The key split may be real.** If it survives 20 verdicts and a fixed key detector, it should
  become a *soft* dimension with a large weight, not a gate. Note the direction: soft.
- **Ratio claims from stored BPMs are hypotheses.** 72 ¢ of measurement band at 128 BPM.
- **I did not listen to any of this.** Every claim about how a pairing *sounds* is [inference];
  every claim about a number is [measured] and reproducible.

---

## 9. What would falsify this design

State these now so they cannot be rationalised later:

1. **Contrast hypothesis.** If 10 consecutive pairs with S > 2.5 are rejected, "contrast predicts
   taste" is wrong and the objective should revert to lock-plus-novelty.
2. **Lattice hypothesis.** If ratio renders fail at a materially higher rate than 1:1 renders on
   the same pairs, the lattice is a theory, not a tool.
3. **Drift hypothesis.** If the three-way A/B in §4.4 cannot distinguish structured drift from
   slop, drift ships as a label only.
4. **Key hypothesis.** Already half-falsified: the 12/12-perfect split broke at 16 verdicts (slot
   12, wheel 2, rejected). It should now be treated as a soft dimension with a weight, never a gate.
5. **Similarity hypothesis.** If "too similar" ever separates keeps from rejects on a measure that
   is *not* band shape, band level or pulse agreement, the negative result in §2.9 is wrong and
   should be replaced. Until then, do not build a similarity penalty *on those four measures* —
   which is a narrower instruction than "similarity does not matter", and deliberately so.
6. **Notability hypothesis.** If `rep_asym` fails to separate over the next 8 verdicts, drop it and
   keep only the cover relation and Chris's own tags.

## 10. Reproducing the numbers

```
cd ~/.hermes/profiles/music/cache/scratch
~/workspace/dj-set-maker/.venv/bin/python w8_probe.py    # verdict features + corpus percentiles
~/workspace/dj-set-maker/.venv/bin/python w8_probe2.py   # gate throughput, permutation test, ratio pool
~/workspace/dj-set-maker/.venv/bin/python w8_probe3.py   # candidate numbers, grid residuals, drift arithmetic
~/workspace/dj-set-maker/.venv/bin/python w8_probe4.py   # candidate generation over the measured corpus
~/workspace/dj-set-maker/.venv/bin/python w8_probe5.py   # the final candidate table (ratios, drift, residuals)
~/workspace/dj-set-maker/.venv/bin/python w8_probe6.py   # FAILED hook/masking proxies — kept as evidence
~/workspace/dj-set-maker/.venv/bin/python w8_probe7.py   # repetition proxy + normalised masking
~/workspace/dj-set-maker/.venv/bin/python w8_probe8.py   # per-band levels, worst-band excess, ducking input
```

`w8_probe6.py` is deliberately kept: it is the record of a proxy that did not work, so nobody
rebuilds it.

They read `~/Music/djset-candidates/candidates_v5.db` and
`~/.local/share/djset/taste/ledger.jsonl` read-only and write nothing outside the scratch dir.

**Neither the database nor the probe scripts survive.** On 2026-12-08 Chris ordered every sonic
artifact except the keeper renders deleted, and both went with it: `candidates_v5.db` sat in the
candidate scratch pile, and the `w8_probe*.py` scripts sat in a scratch directory that is pruned
automatically. The numbers in this document are the record; the run is not reproducible as written.
Rebuilding it means re-deriving the 96-track corpus from the preview pool in
`~/.local/share/djset/library/previews/` and rewriting the probes from the definitions in §1–§5 —
hours, not minutes. Do that only when a claim in here actually needs re-measuring, and when you do,
commit the probes to `bench/` so the next purge cannot take them.
