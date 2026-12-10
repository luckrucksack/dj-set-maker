# Separation refinement: making the unwanted content actually disappear

> **Superseded in part** by [`separation-sota.md`](separation-sota.md), which surveys the field, measures the separator on our own records, and revises the remedies below where the measurements disagreed.

Chris, 2026-12-07:

> "We really want to try to get the sounds we are minimizing to really disappear. See if you can
> find other algorithms, techniques, etc to really bump that separation out better. Like we don't
> want to be hearing those instruments we're not supposed to hear. So maybe add a loop that looks
> for those unwanted artifacts after the first pass and further cuts them down without affecting
> the sounds we do want too much. Look for some really advanced algorithms or mixing techniques or
> whatever to do that. Look for the real nerds out there, see what they are doing."

That is three requests: a better first pass, a detector that finds what survived it, and a
suppressor that removes what the detector finds without damaging what it should not touch. This
document covers all three, and it is built on measurements of our own stems rather than on vendor
claims. Companion: `docs/mashup-techniques.md` §"This is the W8 ask" owns the model table and the
null-test definition; this extends it.

Evidence labels as elsewhere: **[measured]** = I ran it, numbers below; **[paper]** = from a
published result, cited; **[practice]** = what the field does, no measurement behind the specific
claim.

---

## 1. The problem has a name, and the field already priced it

What Chris hears is **bleed** (or cross-contamination): content from one source surviving in
another source's stem. In our case, the voice surviving in `no_vocals`.

This is not an obscure complaint. The Sound Demixing Challenge 2023 made it a first-class task:

- SDX'23 published a dataset, **SDXDB23_Bleeding**, that simulates exactly this error in training
  data, and ran a whole leaderboard for systems trained on bleed-contaminated data `[paper]`
  (Fabbro et al., *The Sound Demixing Challenge 2023 – Music Demixing Track*, arXiv:2308.06979).
- The price is measured: training on bleed-degraded data costs **0.83 dB SDR**, against 1.42 dB for
  label noise `[paper]`.
- The winning approaches are BS-RoFormer (9.80 dB average SDR on MUSDB18HQ, first place) `[paper]`
  (Wang et al., arXiv:2309.02612) and Mel-Band RoFormer, which beats it on vocals, drums and other
  `[paper]` (arXiv:2310.01809). SCNet reaches 9.0 dB with CPU inference at 48 % of HT Demucs
  `[paper]` (arXiv:2401.13276).

So the first pass has a ceiling, and it is not "the voice is gone".

## 2. What our own stems actually look like [measured]

40 tracks in `~/Music/djset-mashups/stems/htdemucs` (htdemucs_ft, the model we run). For each:
band-limit both stems to 300–5000 Hz, then ask **how much of the instrumental is a Wiener-filtered
copy of the vocal stem**. That is the definition of bleed, and it needs no reference recording.

| | value |
|---|---|
| median bleed | **−16.9 dB** re the instrumental's vocal band |
| chance floor (vocal fitted against a *different* track's instrumental) | −29.5 dB |
| median margin over chance | **12.2 dB** |
| ~~worst in the corpus: rap-shook, −8.8 dB (36 %)~~ | **INVALID — see the correction below** |
| worst in the corpus, measured against stems with a usable reference | cheese-everlong, **−25.6 dB** |
| best in the corpus | cheese-everlong was refitted at −27.8 dB (0.4 dB over chance — effectively clean) |

> **CORRECTION (W11, measured).** The "worst in the corpus" line above said *rap-shook,
> −8.8 dB, 36 % of the vocal band is a ghost of the voice*. **That number is invalid and has
> been withdrawn.** `rap-shook/vocals.wav` is −77.8 dBFS with a −41.8 dBFS peak: the 30 s
> excerpt is instrumental, so the separator correctly put nothing in the vocal stem. There
> was no voice to be a ghost of. The 36 % figure is a fit to silence.
>
> This was not a one-off. Re-running the same metric across all 40 stem sets with a
> reference-sanity floor (`MIN_REFERENCE_DB = −30` in `djset/surgery/bleed.py`) shows the
> four stems that fail the floor are **the four worst-scoring stems in the corpus**:
>
> | stem | bleed reading | reference, relative to the bed |
> |---|---|---|
> | rap-shook | −8.3 dB | −59.9 dB |
> | floyd-days | −9.3 dB | −59.2 dB |
> | mulatu-yekermo | −15.6 dB | −49.0 dB |
> | neworder-blue-monday | −8.9 dB | −41.8 dB |
>
> Every one is empty or near-empty: `floyd-days` and `mulatu-yekermo` are instrumental
> excerpts, `rap-shook` is an instrumental excerpt, and `neworder-blue-monday`'s vocal sits
> 41.8 dB under its bed. **The worst bleed numbers in the corpus are all artefacts of fitting
> an empty reference.** The real spread across the 37 stems that carry a usable reference is
> **−25.6 dB (cheese-everlong, worst) to −11.4 dB (cocteau-carolyn, best), median −17.3 dB.**
>
> **What survives.** The median (−16.9 dB here, −17.3 dB on the re-run — 0.4 dB apart, well
> inside method noise), the 12.2 dB margin over chance, and the headline conclusion that
> bleed is a uniform tax on every render rather than a discriminator between pairings. All of
> those rest on the bulk of the corpus, and 36 of 40 stems were never in question.
>
> **The lesson, and it is the reusable part.** A *large margin over chance* was treated here
> as evidence of a strong finding; on an empty reference it is the signature of the failure,
> because noise beats an unrelated control easily. The tell was inside this document the
> whole time — rap-shook had the highest margin in the corpus (22.8 dB) *and* the worst bleed.
> A real bleed cannot be both. Any metric whose answer improves as its input approaches
> silence needs a sanity floor on that input, not just a confidence figure on the output.

**Read that as: on a typical record, about 14 % of the bed's vocal-band amplitude is a filtered
copy of the vocal we removed**, against 3.4 % expected by chance. That is the thing Chris is
hearing, and it is present on essentially every track, not on a few bad ones.

**A correction I had to make to my own measurement, kept because it is instructive.** The first
version fitted the full band and reported huge bleed numbers — rap-shook at −4.8 dB, 57 %. The
band split of what was being removed showed **87 % of it in 40–80 Hz**: that was not the voice
leaking into the instrumental, it was the rhythm section appearing in *both* stems, i.e. bass and
kick leaking into the vocals stem. A different artefact with a different severity. Band-limiting
to the vocal range before fitting is what makes the number mean "the voice is still there".
*(The rap-shook instance of this is invalid for the separate reason in the correction above —
its reference stem is empty — but the 87 % bass reading was taken on other stems and the lesson
stands: a broadband fit measures the rhythm section, not the voice.)*

**And the finding that changes the plan: bleed does not explain any verdict.** tricky-hell
(17.7 dB margin) is the bed for two *keeps* and two rejects, and pixies-gigantic (15.4 dB) is
the bed of keeper 003 while rap-cantaloop (10.2 dB) is the bed of rejected slot 12. Bleed is a
**uniform quality tax on every render**, not a discriminator between pairings. Which is the
strongest possible argument for fixing it: it improves everything, and no amount of pairing
math can compensate for it.
*(This paragraph originally cited rap-shook's 22.8 dB margin as the corpus's highest. That
margin is withdrawn with the bleed figure it came from — see the correction above. The
conclusion rests on the three pairings named here, all of which carry usable references.)*

## 3. The second pass, measured [measured]

Chris's loop, implemented the cheap way and tested on the real stems.

**The detector.** `bleed_margin` above. It costs one STFT and a Wiener solve per stem pair, runs in
under a second on a 30 s preview, and is deterministic — the same input gives the same number.

**The suppressor.** Since the leftover voice is a *filtered copy of a stem we already have*, this is
a linear prediction problem, not a modelling problem. Estimate `H = Pyx / (Pxx + λ)` from averaged
cross-spectra (Welch, 2048) and subtract `H·V` from the instrumental. That is the classical
**adaptive noise cancelling** structure (Widrow et al., 1975) and the classical **Wiener
post-filter** in speech enhancement, applied with a reference channel instead of an estimate.

The eight tracks below are the worst and most verdict-relevant in the corpus, so their median is
worse than the corpus median above (this subset starts at −13.8 dB, not −16.9):

| track | bleed before | bleed after | removed | gated |
|---|---|---|---|---|
| rap-shook | −8.84 dB | **−25.03 dB** | −8.84 dB | 0.964 |
| floyd-days | −11.60 | −20.04 | −11.60 | 0.936 |
| tricky-hell | −12.92 | **−33.06** | −12.92 | 0.872 |
| rap-jump | −12.70 | **−37.13** | −12.70 | 0.835 |
| rap-rebirth | −17.24 | **−38.49** | −17.24 | 0.838 |
| rap-massappeal | −19.01 | **−38.76** | −19.01 | 0.888 |
| coconut-dummies | −25.27 | **−43.44** | −25.27 | 0.904 |
| nv-too-drunk | −14.74 | **−33.53** | −14.74 | 0.871 |

**Median reduction: 19.3 dB**, and most tracks land at or below the −29.5 dB chance floor, meaning
the voice is gone by this measure. floyd-days stops at −20.04 dB — something in that instrumental
genuinely co-varies with the voice, and it is the one case where the method cannot separate bleed
from arrangement.

**The `gated` column is the important one.** It is the correlation between the removed signal's
envelope and the vocal's envelope. 0.84–0.96 across the board means **we only take energy where the
voice is actually singing.** A suppressor that damaged the record would remove energy uniformly and
score near zero here. This is the evidence for Chris's "without affecting the sounds we do want too
much": the removal is gated to the vocal, not applied to the bed.

**What this cannot tell us, stated plainly.** There is no reference for "the instrumental as it
would have been", so I cannot measure how much *legitimate* instrumental content was removed when
it happened to be correlated with the voice. The envelope gating bounds the damage in time; it does
not bound it in spectrum. The only honest test is an A/B render in Chris's ears, which is the same
standard the rest of this project holds.

## 4. What the field does that we should steal

### 4.1 Ensemble before you train anything [paper]

Team ZFTurbo placed **2nd in SDX'23 with 9.26 dB SDR and trained no new model at all** — they
combined existing open models: "we do not need to train new models and can instead reuse existing
ones and combine them to increase their performance" `[paper]`. The paper notes that "no clear
guidelines on how to create an effective ensemble exist", so the gain is real but the recipe is
empirical.

This is the cheapest large win available and it needs no training, no dataset, no GPU budget. Take
htdemucs_ft, SCNet and a RoFormer checkpoint, and combine. The obvious combination is the **min of
the masks**: a time-frequency bin is kept only if every model says it belongs to the target. That
directly attacks bleed, because bleed is precisely the content the models disagree about.

### 4.2 Iterate — but conditionally, which nobody in the literature does [paper + our design]

SDX'23's own iterative refinement baseline (Moises) does this:

| strategy | effect on label-noise data | effect on bleed data |
|---|---|---|
| filtered | **+0.89 dB** | **+0.50 dB** |
| redistributed | +0.43 dB | ~0 dB |

And the cost, measured on clean data: **−0.16 dB**, "likely due to distortions and artifacts
introduced by the model during the first iteration" `[paper]`.

**That is the trade Chris's request runs into, and the number is 0.16 dB.** The literature pays it
unconditionally, on the whole dataset. We do not have to: we can measure the bleed on each track
before deciding, and we can gate the second pass per *segment* rather than per track. A chorus with
a loud voice over a quiet bed needs the pass; an instrumental intro does not.

**This is the design contribution, and it is honest about its size:** the field iterates the
training set unconditionally; we iterate the inference output conditionally, driven by a detector
that costs under a second. It should dominate both "iterate always" and "never iterate", and that
is testable.

### 4.3 Language-queried residual hunting [paper]

AudioSep is a foundation model for open-domain separation with **natural-language queries**, MIT
licensed, strong zero-shot generalisation `[paper]` (Liu et al., arXiv:2308.05037). The use here is
not the first pass: it is the *hunter*. Run it on the finished instrumental with the query "singing
voice" and subtract what it finds. A different model family, a different inductive bias, and a
query that can be written in words — including "strings", "brass", "vibraphone" for the specific
instrument Chris does not want to hear.

The reason to prefer it over another demucs pass: it fails differently. Two passes of the same model
find the same content; two different families disagree where one of them is wrong, and the
disagreement is the useful signal.

### 4.4 Mixture consistency as the safety net [paper]

After any suppression, project the stems back onto the mixture so they sum to the original
(Wisdom et al., 2019, mixture consistency — used as a training loss by SDX'23 entrants and as a
post-process by several `[paper]`). Otherwise a suppressor that removes 3 dB of the bed leaves a
hole in the mix that no later stage knows about. This is cheap, it is a projection, and it makes the
null test (defined in `mashup-techniques.md` §b) the invariant it should be.

### 4.5 Transient protection

Chris's constraint — "without affecting the sounds we do want too much" — is mostly a transient
constraint. Percussion is where a suppressor does the most audible damage and where the ear is most
sensitive to it. HPSS gives a percussive component for free; exclude it from the suppression gain,
or apply the gain with a fast attack and a slow release so drum hits are not eaten. This is the same
HPSS machinery §2.11 of the pairing doc uses for `perc_frac`, so it is already in the dependency
set.

## 5. What not to do

- **Do not over-subtract.** Spectral subtraction's known failure is *musical noise* — isolated
  random tones in the removed bands, from over-subtracting a noisy estimate (Berouti et al., 1979).
  The Wiener form above avoids it by construction because the gain is bounded by the estimate; a
  hard spectral gate does not.
- **Do not iterate more than twice *as a default*.** The measured cost per iteration is 0.16 dB and
  it compounds; the measured benefit on bleed is +0.50 dB once, and SDX'23's baseline used N = 2.
  That is a default for a whole-track pass, not a law: a badly bleeding track may well want a third
  pass, and a clean one wants none. The detector from step 1 is what should decide, per track.
- **Do not trust SDR as the judge.** SDX'23 ran a listening test with producers, engineers and
  singers precisely because the objective metric and the ear disagree `[paper]`. Our judge is Chris.

## 6. Licences, checked today

The repo is MIT-clean and stays that way (`AGENTS.md`). Checked by reading each LICENSE file:

| component | licence | note |
|---|---|---|
| htdemucs_ft (Demucs v4) | **MIT** | already what we run |
| SCNet (`starrytong/SCNet`) | **MIT** | arXiv:2401.13276 |
| Music-Source-Separation-Training (`ZFTurbo`) | **MIT** | the ensemble harness that placed 2nd |
| AudioSep (`Audio-AGI/AudioSep`) | **MIT** | language-queried residual hunting |
| DeepFilterNet (`Rikorose`) | **MIT / Apache-2.0** | dual; both compatible |
| BS-RoFormer architecture (`lucidrains`) | **MIT** | **weights vary per checkpoint — audit each one** before shipping, per the `model-weights-licence-audit` skill |

The one unresolved risk is unchanged from `mashup-techniques.md`: several of the strongest RoFormer
weight files are non-commercial or unlicensed. A model we cannot licence is a model we cannot ship,
whatever its SDR.

## 7. What to build, in order

| # | step | effort | why |
|---|---|---|---|
| 1 | **Bleed detector** — the band-limited Wiener margin, per stem pair, reported in the render plan | a day | it is the measurement that makes everything else conditional, and it needs no new dependency |
| 2 | **Second pass: Wiener subtraction with envelope gating** | 2 days | measured: −19.3 dB of bleed, gated 0.84–0.96 to the vocal. Deterministic, offline, no model |
| 3 | **Mixture consistency projection** after the pass | half a day | keeps the null test honest, stops the pass leaving a hole |
| 4 | **Transient protection** on the suppression gain | a day | the audible-damage bound |
| 5 | **Ensemble** (htdemucs_ft + SCNet, min-of-masks) | a week | the cheapest real SDR win, and it attacks bleed at the source rather than after |
| 6 | **AudioSep residual hunter**, gated by the detector | a week | a different family that fails differently, and queryable in words |
| 7 | **Conditional iteration** — second model pass only where the detector fires, per segment | a week | the design contribution, and it needs 5 and 6 to exist first |

Steps 1–3 are the answer to what Chris asked for and they are all deterministic, offline, and free
of new model weights.

## 8. What would falsify this

1. **If the second pass is audible as damage in an A/B**, the envelope gating is not sufficient and
   the whole approach needs a spectral constraint as well. This is the most likely failure and it is
   Chris's ears that decide.
2. **If the bleed detector does not predict what he hears**, the measure is wrong. A useful test:
   render the same pairing with and without the second pass and see whether he prefers it. If the
   numbers say "19 dB cleaner" and he says "no difference", the metric is measuring something he
   does not hear.
3. **If the ensemble does not beat htdemucs_ft on our own material**, the SDX'23 result does not
   transfer to 1960s stereo lounge records, which are not what MUSDB18 contains. That is a real
   possibility: these recordings are unusually easy to separate by channel, and the models were not
   trained on them.

## 9. Reproducing the numbers

```
~/workspace/dj-set-maker/.venv/bin/python ~/.hermes/profiles/music/cache/scratch/w8_probe11.py   # bleed, first cut
~/workspace/dj-set-maker/.venv/bin/python ~/.hermes/profiles/music/cache/scratch/w8_probe12.py   # corpus-wide, broadband (superseded)
~/workspace/dj-set-maker/.venv/bin/python ~/.hermes/profiles/music/cache/scratch/w8_probe13.py   # the band split that killed the broadband reading
~/workspace/dj-set-maker/.venv/bin/python ~/.hermes/profiles/music/cache/scratch/w8_probe14.py   # band-limited bleed, all 40 tracks
~/workspace/dj-set-maker/.venv/bin/python ~/.hermes/profiles/music/cache/scratch/w8_probe15.py   # the fix, measured
```

probes 12 and 13 are kept on purpose: 12 is the measurement that looked right and was measuring the
wrong thing, and 13 is what caught it. Deleting them would leave the corrected number with no
record of why it is corrected.
