# Separation, SOTA: what to run, what to cut with it, and what to do when it fails

Chris, 2026-12-09:

> "The vocals didn't get separated from the instruments on some tracks. Make sure we have the
> most cutting-edge tools for doing that, and not just for voice. See if there are really
> advanced ones for cutting out different instruments."

Two asks, and they are different problems. Getting a clean vocal out of a dense 1960s mix is
*source separation under distribution shift* — the models are trained on MUSDB's studio
multitrack and we feed them a 30 s AAC preview of a ping-pong-stereo lounge record. Cutting a
named instrument out of a mix is *open-vocabulary* or *instrument-specific* separation, a
younger and weaker capability that no vendor has solved. This document surveys both, measures
the first on our own material, and says what to adopt.

Evidence labels as elsewhere: **[measured]** = I ran it, numbers below; **[primary]** = the
paper, repo, licence file or vendor page says it; **[practice]** = what the field does, no
measurement behind the specific claim; **[inference]** = my reasoning from the above, not a
sourced claim. Metrics are never compared across definitions: **cSDR** (MDX/SDX contests, the
TISMIR/MVSep platform), **SDR** (the older BSS-Eval definition), **SI-SDR** (scale-invariant,
used by AudioSep and much of the query-separation literature), **SDRi** (SDR improvement) are
different numbers and this document names which is which every time.

---

## 0. Status — read this first

*Written 2026-12-10, when the arc closed. Every number below is measured in §7; nothing here is a
plan.*

- **The shipped model is the default, and it is good enough to mash with.**
  `vocals_mel_band_roformer.ckpt` separates 6 of the 10 measured records cleanly by its own probe
  and fails 4 by margin — three of them past the −17 dB flag (Big Bad Voodoo Daddy −13.1, Bob
  Marley −12.0, Wyclef −13.1) and Neil Diamond at −18.3, which fails by margin without crossing it
  `[measured, §7.1]`. The worst of them, Wyclef Jean at −13.12 dB, was played to Chris as a
  loudness-matched A/B and called *"absolutely perfect"*. No model wins everywhere — `htdemucs_ft` is 12 dB cleaner on
  Wyclef and 6.5 dB worse on Sweet Jane — so there is nothing to replace it *with*.
- **The second opinion is a note that never acts.** It removes 11.8 dB more bleed, and 17.2 dB
  against the mix reference the stem cannot move, and the listener could not hear either
  `[measured, §7.11–7.13]`. `flagged` is written into `<slug>.decision.json` and selects nothing;
  `second_opinion=False` by default. Asking for it costs 76 s/clip and buys a diagnostic — which
  model fails a record, and how — not a repair.
- **There is no post-pass, and on a continuous vocal there cannot be one.** A voicing-keyed mask
  was built five ways and measured; its ceiling is 1.2–2.8 dB against a 17.6 dB target, because
  24–47 % of the leak's energy sits inside the harmonic bins any such mask must protect
  `[measured, §7.15]`. The direction is closed in the ledger, not just in prose: `djset taste
  closed`.
- **The only open question is licensing — and it is a licensing and portability decision for
  Chris, not a bleed decision.** The shipped checkpoint is not MIT-clean for a public repo: the
  architecture and the runner are MIT, the weights are a separately hosted work with no stated
  terms `[primary, §1]`. SCNet's released weights *are* MIT, with a Core ML export claimed ~60×
  faster `[primary — the authors' claim; unverified on this hardware, §7.8]`. Integrating it is
  scoped in §9 and costs: **Path B** (MSST as a second runtime, no export) 0.5–1 day, PyTorch
  numerics end to end, MIT weights in the pipeline; **Path A** (Core ML) another 1.5–2 days on
  top, and only worth attempting once Path B's quality holds on our material. Neither is urgent
  while no weights ship in the tree — the separator is provisioned outside the repo by recipe
  (§1). It becomes urgent the moment the repo is handed to anyone else or renders are batched at
  scale.

**Chris's actual question — vocals clean enough to mash up — is answered: yes.** Further
separation work now competes with the arranger for his attention, and the arranger is the main
event.

---

## 1. What we run today

| | |
|---|---|
| model | `vocals_mel_band_roformer.ckpt` — Mel-Band RoFormer, "Vocals by Kimberley Jensen" `[primary]` |
| stems | vocals + everything else (two-stem). No bass/drums/other split. |
| runner | `audio-separator` in its own venv, invoked as a subprocess `[primary]` |
| weights licence | **none stated by the author.** The architecture (`lucidrains/BS-RoFormer`) and the runner are MIT; the checkpoint is a separately hosted work whose terms are the author's. We never commit it, never import it, and the repo's `MODEL_CLAUSE` already says so. |
| why this one | measured on our material, it beat the MIT-weights alternative (htdemucs_ft) by ~4.6 dB on the metric the repo uses `[measured, prior work — docs/separation-refinement.md]` |

That choice was right on the evidence then available. The question now is whether the field
moved, and whether the failure Chris heard is a model problem or a pipeline problem.

## 2. The open-weight field

Ranked by what the public benchmarks say, with the metric named. MUSDB18 test-set SDR from the
TISMIR evaluation-platform paper's Table 3 (the same numbers MVSep's live leaderboards publish)
`[primary]`:

| model | stems | MUSDB18 avg SDR | vocals | drums | bass | other | weights licence |
|---|---|---|---|---|---|---|---|
| SCNet XL IHF | 4 (6 in the MVSep variant) | **10.08** | 11.42 | **11.81** | 9.23 | 7.88 | **MIT, code and weights** `[primary]` |
| SCNet XL | 4 / 6 | 9.80 | 11.05 | 11.51 | 9.23 | 7.41 | MIT `[primary]` |
| BS-RoFormer (Wang et al.) | 2 or 4 | 9.65 | 11.08 | 11.61 | 8.48 | 7.44 | architecture MIT; **weights author-hosted, no stated licence** `[practice]` |
| SCNet Large | 4 | 9.32 | 10.69 | 10.89 | 8.63 | 7.06 | MIT `[primary]` |
| MDX23C (ZFTurbo) | 2 or 4 | 7.15 | 9.23 | 7.93 | 5.77 | 5.68 | MIT `[primary]` |
| Demucs v4 `htdemucs_ft` | 4 (6s variant: +guitar, piano) | — | 10.8 `[registry]` | 10.0 | 12.0 | — | **MIT, code and weights** `[primary]` |
| Open-Unmix / Conv-TasNet | 4 | — | — | — | — | — | MIT / MIT `[primary]` |
| Apollo | restoration, not separation | — | — | — | — | — | **CC BY-SA 4.0** `[primary]` |
| Bandit v2 | dialogue / music / effects (cinematic) | — | — | — | — | — | Apache-2.0 code; weights CC-BY-SA-4.0 `[secondary]` |

Three things fall out of that table and the paper behind it.

**SCNet is the best open model by public numbers, and the only top-tier one whose weights are
MIT.** The TISMIR paper states it plainly: "The code and models in this repository are released
under the MIT License." It is also cheap — the paper reports CPU inference at 48 % of HT Demucs
`[primary]`, and there is a 40 MB ONNX export of the 4-stem model `[primary]`. For a repo that
refuses to import restricted code and never commits weights, MIT weights are not a nicety; they
are the difference between "we can ship this in the README" and "we can call it and hope".

**The gap between the top models is small, and the gap between the top model and the bottom is
where the music is.** SCNet XL IHF (10.08) and BS-RoFormer (9.65) differ by 0.43 dB on MUSDB;
Demucs v4 sits about 1 dB below them; the classic baselines are 3–4 dB below. On our material
the spread was larger than on MUSDB (see §7), which is the point: MUSDB is not our material.

**The in-the-wild numbers are lower than the MUSDB numbers, for everyone.** The same platform's
Multisong set — real commercial records, not studio multitrack — drops the same models by
1.5–3 dB `[primary]`. Kimberley Jensen's Mel-Band RoFormer, the model we run, scores **11.01 dB
SDR on vocals and 17.32 dB on the instrumental** there, against 11.89/18.20 for MVSep's tuned
BS-RoFormer and 11.11/17.41 for MVSep's SCNet XL IHF `[primary, Table 9]`. That is the honest
size of the remaining headroom on vocals: under 1 dB.

The platform also decomposes quality into **Fullness** (did we keep the target?) and
**Bleedless** (did we keep out everything else?) and shows models trading one for the other —
SCNet XL "high fullness" gains 5.5 Fullness points on vocals and loses 1.5 Bleedless `[primary,
Table 9]`. Chris's complaint is a Bleedless complaint, so a model tuned for Fullness is the
wrong direction, whatever its SDR.

## 3. Instrument-level cutting — the "not just voice" answer

This is the part of the field that is genuinely immature, and the numbers say so. Same platform,
instrument-specific benchmarks, SDR in dB `[primary]`:

| task | best open model | SDR | note |
|---|---|---|---|
| guitar | BS-RoFormer (viperx) | **7.12** | ensemble of BS+MelBand reaches 7.51; Demucs 6-stem 5.24 |
| piano | SCNet Large | **5.89** | MelBand 5.71; Demucs 6-stem 2.23 |
| wind (brass/woodwind) | SCNet Large | **6.76** | MelBand 6.73 |
| bowed strings | MDX23C | **3.84** | UVR's MelBand strings model 2.86 |
| kick / snare / toms | SCNet XL (5-stem) | **17.89 / 12.56 / 14.14** | MelBand 6-stem: 17.46 / 12.64 / 13.69 |
| hi-hat / cymbals | MelBand 6-stem | **5.05 / 7.06** | SCNet 5-stem 3.63 / 6.15 |

Read the scale. Vocals separate at 11–12 dB; guitar at 7; piano at 6; strings at 4. A 4 dB SDR
for bowed strings means the "strings" stem is roughly as loud as its own error — usable as a
texture, not as a part. **There is no open model that will cleanly lift a guitar out of a
1960s lounge mix**, and anyone claiming otherwise is quoting a demo. The leaderboards are live
and the paper is a snapshot: the current piano leaderboard's top entry reads 7.89 dB, against
5.89 in the paper's table `[primary]`. The ordering holds; the absolute numbers drift up.

What exists, concretely:

- **Mel-Band RoFormer 6-stem** (vocals, drums, bass, piano, guitar, other) — the guitar/piano
  layers are the weak ones, per the table. Available through the runner we already use.
- **SCNet 6-stem** and **SCNet 5-stem drums** (kick, snare, toms, hi-hat, cymbals) — the
  strongest drum-component numbers in the field `[primary]`, on MIT-licensed weights for the
  4-stem base model. The 5- and 6-stem variants in the tables are MVSep-trained: **verify the
  licence of the specific checkpoint before adopting one**, because the MIT statement covers
  starrytong's release, not every fine-tune. Not supported by our current runner; needs
  `Music-Source-Separation-Training` (ZFTurbo, MIT) or the ONNX/Core ML export.
- **MDX23C DrumSep** (kick, snare, toms, hh, ride, crash) — already in the runner's model
  registry as `MDX23C-DrumSep-aufr33-jarredou.ckpt` `[primary]`. The practical way to get
  percussion isolation without new infrastructure.
- **Queryable models** — §4.

For our pipeline the useful instrument work is percussion: the repo's own doctrine is that
leads fail over percussive beds by articulation, and a 5–6 way drum split is the only
instrument-level cut with SDR in a usable range. Guitar/piano/strings cuts are a research
experiment, not a feature.

## 4. Queryable separation: say what you want, get it

The capability Chris is describing — "cut the guitar out" — is prompt-driven separation. Three
real systems, none of them drop-in:

**SAM Audio (Meta, Dec 2025)** `[primary]`. Text, visual or time-span prompts; returns target +
residual; a Judge model and CLAP reranking to pick among candidates. Code and checkpoints
released under the **SAM License**, gated behind an access request on Hugging Face. The
reference code runs on CUDA (`model.eval().cuda()`), and the project lists a CUDA GPU as
recommended. Two consequences for us: it is not demonstrated on Apple Silicon, and it is a
**diffusion model**, so it can invent content. AudioShake's public critique of it is blunt and,
on the mechanism, correct: "the amplitude doesn't match the original mix, and the model can
hallucinate, so the outputted audio can sound like a different instrument" `[primary, vendor
claim — read as a competitor's argument, not as neutral measurement]`. For a mashup the
distinction matters: a hallucinated guitar is a guitar that was never in the record.

**AudioSep (2023)** `[primary]`. "Separate Anything You Describe" — a CLAP-conditioned model
that takes a natural-language query. Published numbers are SI-SDR/SDRi on its own music and
audio benchmarks (music SDRi ≈ 10.5 dB on the 2022 benchmark), i.e. a small model doing
open-vocabulary work at roughly the quality of a 2019 four-stem model on the fixed task. The
code is **MIT**; the checkpoints are hosted separately and the repo does not state their terms,
so they would need a licence check before anything ships.

**OmniSep (ICLR 2025)** `[primary]`. Omni-modal queries (text, image, audio) with a query-mixup
training scheme; code released, checkpoint release is not clearly stated in the repo. Same
caveat: verify weights before relying on it.

The honest summary: **queryable separation is a 2025 research capability, not a production
one.** It is the right long-term answer to "cut the guitar out"; today the guitar SDR of the
best fixed model (7.12) already beats what a general query model achieves on music, and the
general models carry hallucination risk that a discriminative model does not.

## 5. Commercial tools — what they actually do, and what they cost

| tool | stems | price | CLI | beats open models? |
|---|---|---|---|---|
| **Steinberg SpectraLayers Pro 12** | Unmix Song → drums, vocals, guitars, bass, piano, sax/brass, other (7); Unmix Drums → kick, snare, hi-hat, toms, ride, crash (6); **Unmix Instrument** (register a sound from ≤10 s of isolated audio, then cut it) | **$349.99** (Elements $89.99) `[primary]` | none documented `[practice]` | SOS's reviewer: "SLP12 has now set a quality bar in terms of full song unmixing for others to match" `[primary, review opinion]` |
| **iZotope RX 12** | Music Rebalance + De-bleed + Stems View; **stem splitting limited to four channels** | Elements **$99**, Standard **$399**, Advanced **$1399** `[primary]` | none `[practice]` | strong on repair/de-bleed; four-channel stem limit makes it the wrong tool for 6-way cuts |
| **RipX DAW 9 / PRO** | 6+ stems, note-level editing, instrument replacement | **$99 / $198** `[primary]` | none `[practice]` | note-level editing is its differentiator, not raw separation |
| **LALAL.AI** | vocals/instrumental, drums, bass, piano, guitar, strings, wind, synth, and per-stem variants | **$7.50/mo** Lite, **$15/mo** Pro (API on Pro only) `[primary]` | **yes — API on Pro** `[primary]` | unknown; no public per-stem SDR, and its own benchmark page is self-reported `[practice]` |
| **Music.AI (Moises B2B)** | vocals, drums, bass, guitars, keys, piano, strings, plus drum sub-stems and guitar parts | **$0.07/min per stem**; drum stems $0.15/min; guitar parts $0.10/min `[primary]` | **yes — REST API** `[primary]` | plausible; Moises is the reference implementation behind the MoisesDB dataset `[primary]` |
| **AudioShake** | targeted models incl. multi-speaker, instrument classes | credits, 1.0–1.5 credits/min/model; **credit price not published** `[primary]` | **yes — API** `[primary]` | **in Meta's own SAM Audio listening tests, AudioShake was the highest-rated discriminative model on perceptual quality, and listeners preferred it to SAM on some instrument categories** `[primary, vendor's account of Meta's benchmark]` |

Two honest observations. First, **none of the desktop tools has a documented command line**, so
integrating one into an MIT repo means GUI automation — which is not integration. The cloud
services do have APIs, and calling an API from a subprocess is legally clean (no GPL code, no
bundled weights), but it puts a paid dependency and a network in the render path.

Second, **the only external evidence that a commercial tool beats open models is a listening
test run by Meta and reported by the vendor that won it.** That is worth something — AudioShake
was rated above Moises, FADR and LALAL.AI by listeners — but it is not a measured SDR on our
material, and no vendor publishes one.

## 6. Why it fails on specific material, and what actually helps

The failure modes are known and they are not model-specific `[practice, with sources where
they exist]`:

| material | why it breaks | mitigation that works |
|---|---|---|
| **heavy reverb / room** | reverb is a convolution of the source with the room; the tail belongs to no stem, so every model either keeps it (bleed) or cuts it (dryness). Dedicated de-reverb models exist and are trained on exactly this. | run a de-reverb pass **before** separation (RoFormer de-reverb checkpoints are in our runner's registry), or accept the tail and treat it as part of the bed |
| **dense mixes** (big band, wall of guitars) | sources overlap in every band; masking is the only cue and there is little of it | ensemble/aggregation (the MDX winners all ensemble; TISMIR shows ensembles beating every single model, e.g. 7.51 vs 7.12 on guitar) |
| **wide 60s ping-pong stereo** | the two channels carry *different* instruments; a mono-trained or mono-evaluated model sees a different mix per channel | keep stereo through the model (we do); do not fold to mono before separation — this repo already made `width_check` fold to mono only *after* the fact |
| **mono or near-mono sources** | no inter-channel cue at all; the model leans entirely on spectral masking | nothing cheap; expect 1–2 dB worse, and prefer the 6-stem model that was trained with mono augmentation |
| **quiet / double-tracked vocals** | double-tracking is two decorrelated copies; the model treats the second as "other" and leaves half the voice in the bed | a second pass on the bed finds little (§7.3 measured ≤6 %); the cross-model vote in §7.5 and a de-reverb pass are the levers that actually moved the number |
| **codec-damaged previews** (our case) | AAC at 128–256 kbps adds pre-echo and band-limit artefacts the model never saw in training | a restoration pass first (Apollo, CC BY-SA 4.0, or a de-artefact model in the registry); worth measuring, not yet measured here |

The one mitigation with hard numbers behind it is **ensembling**: averaging the masks or the
waveforms of several architectures beats any single model on every benchmark I found, and it is
free of new licensing risk as long as every member is licensed for use. The cost is linear in
run time — on this Mac, that is real (see §7).

Two 2026 results are worth knowing before choosing a metric to optimise.

**SDR is not what you hear.** *Beyond SDR* (arXiv:2609.04224) ran four separators across four
architecture generations on MUSDB18-HQ and found that transient and dynamic shape — the attack
of a drum, the shape of a note — correlate only weakly with SI-SDR (|ρ| ≤ 0.29), and that **the
SDR leader distorts drum attacks twice as much as a capability-matched CNN counterpart**
`[primary]`. That is the same law this repo already derived by ear: a lead fails over a
percussive bed by *articulation*, and articulation is exactly the axis SDR does not protect.
Any model choice made purely on SDR is making a claim it cannot support.

**A generative second pass works and costs a hallucination risk.** Diffusion refinement on top
of a deterministic separator, distilled to one or two steps, improves state-of-the-art results
architecture-agnostically — applied to BS-RoFormer on MUSDB18 in the paper (arXiv:2412.06965,
rev. 2026) `[primary]`. It is the strongest form of "run a second pass and clean up what
survived" that exists, and it is also the same mechanism that lets SAM Audio invent content.
For a mashup, where every sound must be attributable to a source record, that is a trade we
should not take blind.

## 7. Measured on our material

Method. Ten previews from the live library, chosen to be the material that fails rather than
the material that works: 1960s wall-of-sound and lounge vocal records (Righteous Brothers,
Patsy Cline, Neil Diamond, Irma Thomas), quiet intimate vocals (Velvet Underground, Cowboy
Junkies), a dense swing horn arrangement (Big Bad Voodoo Daddy), reggae (Bob Marley) and
hip-hop-adjacent soul (Wyclef Jean). Every preview is a 30 s AAC clip — the same source
ceiling the pipeline has. Four checkpoints:

- `vocals_mel_band_roformer.ckpt` — what we ship, run on all ten
- `mel_band_roformer_kim_ft2_bleedless_unwa.ckpt` — the same author's "bleedless" fine-tune, on seven
- `model_bs_roformer_ep_368_sdr_12.9628.ckpt` — BS-RoFormer, the architecture everything else is measured against, on the five worst
- `htdemucs_ft.yaml` — Demucs v4 fine-tuned, MIT weights, the incumbent we replaced, on the same five

Separations are batched into one separator invocation per model (the runner pays a checkpoint
load per process), on this Mac — arm64, Apple Silicon, MPS. The shipped model ran the full ten
because that is the model the complaint is about; the other three ran on the five worst so the
comparison answers "does anything beat us where we fail" rather than re-measuring the easy cases.

Per track and model: the repo's fitted bleed (`djset.surgery.bleed`, negative is clean) against
its own chance control; the second-pass leak (bed → same model → how much vocal it can still
pull out, as a fraction of the first-pass vocal energy); percussive share of the vocal stem
(drums in the voice, the other direction of the same failure); and the envelope correlation
between vocal stem and bed, which is high when the "vocal" is still carrying the record.

One note on reading the numbers: the chance floor is computed from the *other tracks in the same
batch*, so it moves slightly between a ten-track run and a five-track run of the same record
(Big Bad Voodoo Daddy's floor is −35.1 dB in §7.1 and −28.8 dB in §7.5). The bleed figure itself
is stable; only the control moves. Compare bleed against chance within a column, never across
columns.

### 7.1 The model we ship, on ten vocal records

`[measured]` Fitted bleed against its own chance floor, on the shipped
`vocals_mel_band_roformer.ckpt`. Margin is bleed minus chance: a track inside ±2 dB of chance
has no measurable voice left in the bed, and a track far above it does.

| track | bleed dB | chance dB | margin dB | percussive | env corr |
|---|---|---|---|---|---|
| Big Bad Voodoo Daddy — When It Comes To Love | −13.1 | −35.1 | **+22.0** | 0.03 | −0.05 |
| Neil Diamond — Sweet Caroline | −18.3 | −36.0 | **+17.7** | 0.02 | +0.22 |
| Bob Marley — Kinky Reggae | −12.0 | −27.9 | **+15.9** | 0.01 | +0.16 |
| Wyclef Jean — Wish You Were Here | −13.1 | −25.9 | **+12.7** | 0.06 | **+0.40** |
| Cowboy Junkies — Sweet Jane | −20.8 | −32.3 | +11.5 | 0.05 | −0.18 |
| Nina Simone — Angel of the Morning | −27.0 | −34.0 | +7.0 | 0.03 | −0.20 |
| Patsy Cline — Just a Closer Walk With Thee | −23.8 | −30.0 | +6.2 | 0.01 | −0.21 |
| Irma Thomas — Ruler of My Heart | −25.0 | −31.1 | +6.1 | 0.02 | −0.25 |
| The Righteous Brothers — Unchained Melody | −26.0 | −29.1 | +3.0 | 0.01 | +0.06 |
| The Velvet Underground — Pale Blue Eyes | −32.3 | −30.7 | −1.6 | 0.00 | −0.11 |

Median bleed **−22.3 dB** against a median chance floor of **−30.9 dB**. For reference the
repo's own 40-stem corpus measured a median of −16.9 dB with a −29.5 dB chance floor, so this
sample is, on the whole, *cleaner* than the corpus — and four tracks are much worse.

**The four that fail are the four Chris would have heard.** Big Bad Voodoo Daddy (dense swing
horns), Neil Diamond (1966 wall-of-sound with doubled vocal), Bob Marley (dubby reggae mix) and
Wyclef Jean (rap over a dense sample bed) sit 13–22 dB above their own chance floor: the model
left a substantial, fittable copy of the voice in the bed. Wyclef also shows the other
direction — an envelope correlation of **+0.40** between the vocal stem and the bed, the highest
in the sample, meaning the "vocal" still moves with the record it came from. Neil Diamond
(+0.22) and Bob Marley (+0.16) show the same signature. That is the complaint, in numbers.

Pale Blue Eyes is *at* chance (−1.6 dB): there is nothing to find, and no suppressor could
improve it. The middle of the table is where the model is doing its job.

Percussive share is near zero everywhere (≤0.06), so the failure is not drums sitting in the
vocal stem; it is voice left in the bed, plus (on the three with positive envelope
correlation) the vocal stem carrying its own instrumental bed.

### 7.2 The "bleedless" fine-tune

`[measured]` The same author's bleedless checkpoint, on the seven tracks it completed before
the run was stopped (it is ~4 minutes per 30 s clip against ~1 minute for the shipped model):

| track | shipped bleed | bleedless bleed | delta |
|---|---|---|---|
| The Velvet Underground — Pale Blue Eyes | −32.3 | −32.9 | −0.6 |
| Cowboy Junkies — Sweet Jane | −20.8 | −22.2 | −1.4 |
| Patsy Cline — Just a Closer Walk With Thee | −23.8 | −27.5 | −3.7 |
| Nina Simone — Angel of the Morning | −27.0 | −27.7 | −0.7 |
| The Righteous Brothers — Unchained Melody | −26.0 | −26.6 | −0.5 |
| Big Bad Voodoo Daddy — When It Comes To Love | −13.1 | −12.7 | +0.4 |
| Bob Marley — Kinky Reggae | −12.0 | −12.0 | 0.0 |

Mean improvement **0.93 dB**, better on five of seven, worse on one. That is a real but small
gain for a 3–8× runtime cost, and it does not fix the worst case (Big Bad Voodoo Daddy gets
*slightly worse*). Verdict: not a default, but a targeted tool for tracks the probe flags.

### 7.3 The second-pass probe: what the model can still find

`[measured]` The bed was handed back to the same model. Whatever it can pull out is vocal the
first pass left behind, by the model's own definition of a vocal:

| track | leak dB (vs bed energy) | share of first-pass vocal |
|---|---|---|
| Irma Thomas — Ruler of My Heart | −16.6 | 6 % |
| Big Bad Voodoo Daddy — When It Comes To Love | −19.1 | 2 % |
| Wyclef Jean — Wish You Were Here | −29.3 | 2 % |
| Bob Marley — Kinky Reggae | −23.5 | 1 % |
| Cowboy Junkies — Sweet Jane | −86.7 | 0 % |

**The second pass finds almost nothing** — at most 6 % of the vocal energy, and nothing at all
on the quietest track. That is a negative result and it changes the diagnosis: the voice left
in the bed is not voice the model can recognise as voice. Most likely it is the *wet* part —
reverb tail and doubled takes, which the model files under "other" and which the Wiener fit
still sees as correlated with the vocal. A second separation pass therefore is **not** the fix,
and the recommendation below is written to match what was measured, not what was hoped.

### 7.5 Do the failures agree across architectures?

`[measured]` The five worst tracks from §7.1, separated by four checkpoints. Bleed dB, lower is
cleaner; the chance floor is the same order of magnitude for all of them (−26 to −29 dB), so the
columns are comparable:

| track | shipped (Mel-Band) | bleedless | BS-RoFormer | htdemucs_ft | chance |
|---|---|---|---|---|---|
| Big Bad Voodoo Daddy — When It Comes To Love | −13.1 | −12.7 | −13.1 | −12.1 | −29.0 |
| Bob Marley — Kinky Reggae | −12.0 | −12.0 | −12.3 | **−17.8** | −27.4 |
| Wyclef Jean — Wish You Were Here | −13.1 | — | −13.3 | **−25.1** | −27.3 |
| Cowboy Junkies — Sweet Jane | −20.8 | −22.2 | **−24.7** | −14.3 | −26.4 |
| Irma Thomas — Ruler of My Heart | −25.0 | — | −22.3 | −18.2 | −27.9 |

**The failures do not agree.** On Wyclef Jean, Demucs v4 fine-tuned — MIT weights, a 2019-era
architecture — is **12 dB cleaner** than the model we ship; on Bob Marley it is 5.8 dB cleaner.
On Sweet Jane the same model is 6.5 dB *worse* than what we ship, and BS-RoFormer beats us there
by 3.9 dB. Big Bad Voodoo Daddy defeats all four.

That is the most useful result in this document. It means the failure is not "the model is not
good enough" — it is "no single model is best on every record", which is exactly what the
benchmark literature says (every MDX winner ensembles) and exactly what a per-track choice can
exploit for free. It also means a **cheap MIT-licensed model is worth keeping in the pipeline as
a second opinion**, not as a replacement.

Cost of that second opinion, measured: htdemucs_ft separates a 30 s clip in ~80 s, BS-RoFormer
in ~315 s, the shipped model in ~60 s.

### 7.6 What it costs in time on this Mac

`[measured]` Apple Silicon, arm64, the separator choosing MPS on its own (it reported ~16 % CPU
while running, i.e. the GPU was doing the work):

| | per 30 s clip |
|---|---|
| checkpoint load, per process | 9–45 s (Depends on the checkpoint; Demucs and BS-RoFormer loaded in ~10 s, the Mel-Band model ~45 s) |
| shipped Mel-Band RoFormer | ~60 s (5 clips + 5 leak-probe clips in 602 s) |
| BS-RoFormer | ~315 s (5 clips in 1577 s) |
| htdemucs_ft (Demucs v4) | ~80 s (5 clips in 400 s) |
| bleedless fine-tune | ~4 min |
| SCNet via Core ML, third-party measurement `[primary]` | ~1.4 s (0.36 s per 7.8 s chunk) |

Two practical consequences. **Batch, never loop**: one process separating ten clips pays the
45 s load once, not ten times — that is most of the cost at these clip lengths. And the
shipped model is 2–3× slower than real time on this machine, which is fine for a render pipeline
and hopeless for anything interactive; the Core ML path is the only thing measured here that
would change that.

### 7.7 The remedies, measured

Three remedies this document recommended on inference alone were then run on our own records.
One survived, two did not.

**The second opinion, on the four failing records.** `[measured]` One batch, `htdemucs_ft`,
scored by the same probe on one consistent chance floor:

| track | shipped | htdemucs_ft | delta |
|---|---|---|---|
| Wyclef Jean — Wish You Were Here | −13.1 | **−25.1** | **−12.0** |
| Bob Marley — Kinky Reggae | −12.0 | **−17.9** | **−5.9** |
| Neil Diamond — Sweet Caroline | −18.3 | **−14.6** | **−3.7** |
| Big Bad Voodoo Daddy — When It Comes To Love | −13.1 | −12.4 | +0.7 |

Three of four improve, one regresses slightly — and §7.5 shows Sweet Jane regressing 6.5 dB the
other way. So the rule is not "use Demucs on failures", it is **score both and keep the cleaner
bed**. Cost, measured: 304 s for four clips, 76 s per 30 s clip.

**De-reverb before separation — measured and withdrawn.** `[measured]` Both Mel-Band de-reverb
checkpoints in the registry, same four tracks, same scorer:

| track | baseline | de-reverb (19.17 SDR) | de-reverb (18.81 SDR, less aggressive) |
|---|---|---|---|
| Big Bad Voodoo Daddy | −13.1 | −14.1 | −14.4 |
| Bob Marley | −12.0 | −12.6 | −12.9 |
| Wyclef Jean | −13.1 | −12.9 | −12.6 |
| Neil Diamond | −18.3 | **−9.1** | **−10.1** |

Two tracks gain half a dB to 1.3 dB, two lose, and the wall-of-sound record loses **8–9 dB**.
The envelope correlation agrees independently: Neil Diamond goes from +0.22 to +0.36/+0.32, so
the vocal stem carries *more* of the record after de-reverb, not less.

One honest caveat on interpretation: a de-reverb pass moves energy between the vocal and the
residual by construction, so this metric is scoring a slightly different decomposition rather
than the same one. But a mitigation that is neutral-to-negative on our own measure and
catastrophic on the hardest record does not earn a place in the pipeline. Withdrawn.

**The drum split — measured and withdrawn.** `[measured]` MDX23C DrumSep on three records. The
six stems sum to essentially the whole mix, and they are not percussive:

| track | drum sum vs mix | kick | snare | toms | hh/ride/crash | percussive share (kick/snare/toms) |
|---|---|---|---|---|---|---|
| Cowboy Junkies — Sweet Jane | −0.24 dB | 7.9 % | 10.0 % | **51.1 %** | 4.4 % | 0.08 / 0.01 / 0.01 |
| Big Bad Voodoo Daddy | −1.58 dB | 7.6 % | 21.0 % | 13.6 % | 9.8 % | 0.01 / 0.04 / 0.01 |
| Bob Marley — Kinky Reggae | −1.52 dB | 32.6 % | 8.8 % | 8.6 % | 7.2 % | 0.02 / 0.15 / 0.06 |

A kick stem whose energy is 99 % harmonic is not a kick. On Sweet Jane the "toms" bucket carries
half the mix's energy, which no tom part in that arrangement does. And the vocal explains
−4.8 / −2.0 / −0.9 dB of the drum sum against a −27 dB chance floor: the voice is *inside* the
drums. DrumSep as our runner exposes it partitions the mix into six named buckets rather than
isolating drums.

The 17.89 dB kick SDR quoted in §3 is a MUSDB multitrack number. It does not transfer to 30 s
AAC previews of 1960s records, and that gap is the single most useful thing this measurement
taught: a leaderboard number for an instrument task is a hypothesis about our material, not
evidence about it.

**The drum split, second attempt: Demucs' own drums stem works.** `[measured]` The same three
records, same vocal reference, `htdemucs_ft` instead of DrumSep:

| track | drums vs mix | bleed | chance | percussive share (drums / vocals / bass) |
|---|---|---|---|---|
| Cowboy Junkies — Sweet Jane | −9.8 dB | −23.3 | −28.7 | 0.29 / 0.05 / 0.00 |
| Big Bad Voodoo Daddy | −11.6 dB | −23.0 | −32.4 | 0.24 / 0.03 / 0.00 |
| Bob Marley — Kinky Reggae | −10.1 dB | −28.4 | −24.6 | 0.33 / 0.01 / 0.00 |

Two of the three drum stems sit **below** their chance floor, which is the strongest thing this
probe can say: there is no voice in them to find. The third (BVD) sits 5.4 dB over chance and
still 18.8 dB cleaner than DrumSep's drum sum on the same record. The drums stem is ~10 dB under
the mix, not ~0 dB, so it is a subset rather than a partition — the test DrumSep failed.

One honest limit on the evidence: HPSS percussive share separates tonal stems (0.00–0.05) from
the drums stem (0.24–0.33) by 5–10×, but it does not reach ~1.0 for drums, because cymbals and
room are broadband and HPSS files much of that as harmonic. So the number is a discriminator
between "drums" and "not drums", not a purity score. The bleed and the −10 dB level are the
load-bearing evidence.

Cost, measured: 149 s for three clips (50 s per 30 s clip) — cheaper than the shipped model.

### 7.8 Is SCNet in the runner? No — and that is the finding

`[measured]` The separator was provisioned fresh for this run (`audio-separator`, torch 2.15.0,
MPS available on this Mac). `audio-separator --list_models` returns **172 models**. Grepping that
list case-insensitively for `scnet` returns **nothing**.

SCNet is not a model this repo's runner can load at all. It exists in ZFTurbo's MSST under four
architecture keys — `scnet`, `scnet_tran`, `scnet_masked`, `scnet_roformer` `[primary]` — which is a
different runtime with a different checkpoint format and its own training loop.

Three consequences, in order of how much they change the plan:

1. **The 60× is untestable with tonight's tooling, and its status is now explicit: third-party, on
   a different runtime (Core ML), never measured on our material.** §8's earlier phrasing — "one
   to two days of integration" — was right for a reason it did not say out loud: the speed is not
   a flag to flip, it is the *output* of the integration. Until someone exports and runs it here,
   the number is a hypothesis about our machine.
2. **The licence fix is not a swap.** The reason SCNet matters is that its weights are MIT while
   the checkpoint we ship is not `[primary]`; getting there means a second runtime or an export
   path, not a different `-m` argument.
3. **What the check did buy is certainty about scope.** A plan that assumed "SCNet is in the
   registry, MIT, one download" would have been wrong at step one. The check cost one command and
   four seconds.

### 7.9 Which pairings can still be rebuilt — and what that does to the A/B

The second opinion is a claim about audio, so it needs an ear, and an ear needs a pairing. The
taste ledger is the only legitimate source of pairings. Two measurements, neither of them the
answer anyone wanted:

1. **The four hard records have no pairing.** Wyclef Jean, Bob Marley, Neil Diamond and Big Bad
   Voodoo Daddy appear in the library and in the separation bench, and in **zero** rows of
   `taste/ledger.jsonl`. The 12.0 dB Wyclef gain cannot be put in front of an ear that way, and
   inventing a pairing to show it off would be measuring the demo rather than the record.
2. **Most of the ledger's pairings can no longer be built.** Of **48** distinct (lead, bed) pairs
   in the ledger, **5** resolve to previews that still exist. The library was re-fetched on
   2026-12-08 and now holds 356 previews, 191 of them Daniel Johnston; the 1960s lounge, rap and
   Britpop records most pairings were built from are not in it. Re-rendering those 43 verdicts
   would start with re-acquiring their sources.

All five survivors are Daniel Johnston leads — and Chris rejected every one of them for a musical
reason that has nothing to do with separation: *"Daniel Johnston is his own universe and he
deserves to be there on his own."* So any A/B built from the ledger is a **separation** proof on a
pairing he has already rejected, not a pairing proposal. Listen to the vocal lane, not the song.

`[measured]` The ten records the five buildable pairs are made of, shipped model, one batch
(625 s for ten clips — 62.5 s per 30 s clip):

| record | role in the pairing | bleed | chance | margin | over the −17 dB flag |
|---|---|---|---|---|---|
| Long Beach Dub All Stars — Sunny Hours | bed | −8.3 | −27.3 | +19.0 | yes |
| 4 Etoiles — Doly | bed | −14.9 | −27.9 | +13.0 | yes |
| Daniel Johnston — High Horse | **lead** | −15.5 | −26.7 | +11.2 | **yes** |
| Daniel Johnston — Without You | lead | −17.7 | −28.5 | +10.8 | no (0.7 dB under) |
| King Biscuit Time — I Walk the Earth | bed | −18.1 | −28.9 | +10.8 | no |
| Daniel Johnston — Lost in My Infinite Memory | lead | −18.8 | −27.4 | +8.6 | no |
| Daniel Johnston — Freedom | lead | −19.2 | −28.2 | +9.0 | no |
| Thievery Corporation — Focus on Sight | bed | −21.2 | −29.2 | +8.0 | no |
| Daniel Johnston — Light of Day | lead | −22.4 | −28.3 | +5.9 | no |
| Zero 7 — Red Dust | bed | −23.5 | −29.1 | +5.6 | no |

**The flag only ever sees the lead.** `_cmd_mashup_build` hands `build_mashup` the bed's *raw
preview* and never sets `Layer.debox`, so a bed is rendered as the whole record — which is what
makes a mashup a mashup rather than a remix — and `clean_bed`, the module written to remove a
bed's ghost, is unreachable from the CLI. The second opinion therefore improves the **lead's**
stem and nothing else, and the numbers above are read that way: the worst *lead* among the
buildable pairs is High Horse at −15.5 dB, the only buildable lead that trips the flag. Sunny
Hours' −8.3 dB is context, not a target: no model swap can reach it, and reaching it would be a
wiring decision about whether beds get separated at all.

`[measured]` The same batch probed leak (re-extracting the residual and asking whether the first
pass missed anything): median **−32.3 dB**, at most **6 %** of the first-pass vocal recoverable
(Sunny Hours), and one meaningless outlier — Red Dust reads "89 % of the first-pass vocal" against
a reference stem that is nearly silent, which is a ratio about nothing. The second pass is not a
fix for bleed on any of these records; it was already ruled out in §7.3 and this set agrees.

That is the honest scope of §8.1: **score the stem, not "the bed"** — the rule was written as if
every record in a pairing were separated, and only the lead is.

### 7.10 The A/B — what an ear can actually be given

`[measured]` The measurement says the second opinion gains 12 dB on Wyclef Jean. A measurement
about a metric is not a result until an ear can disagree with it, so `bench/ab_second_opinion.py`
builds the pair: **one variable** (which model separated the lead's voice), everything else held by
measuring once and passing the same values into both renders — same bed, same beat grid, same
master tempo, same phrase offset, same excerpt length, same master, `identity` flavor so nothing
but the ceiling touches the audio.

**The pairing that exists.** Of the five buildable ledger pairings, exactly one has a lead over the
flag: High Horse vs. Doly.

| | shipped | htdemucs_ft | delta |
|---|---|---|---|
| bleed (vocal band) | −15.48 dB | −13.97 dB | **+1.51 dB (worse)** |
| bass share of shared energy | 5.0 % | 24.4 % | +19.4 pts |
| bass level | −30.92 dB | −21.50 dB | **+9.42 dB (worse)** |
| loudness | −13.02 LUFS | −13.01 LUFS | — |
| true peak | −1.0 dBTP | −1.0 dBTP | — |

**The refused stem was also the bassier one** — the refusal was right for two reasons, not one,
and that is the subject of §7.11.

**The second opinion loses here**, and the branch does the thing it was built to do: it separates
the alt, measures it, compares, and keeps the first stem. So the pair is a *null with different
artefacts* — which is a result, not a failure. The flag fires at −17 dB because that is ~10 dB
above the chance floor, not because every flagged record improves; §7.5's Sweet Jane (−6.5 dB) said
the same thing from the other side. A false fire costs 58 s of Demucs and no quality.

**The record where it wins has no pairing.** Wyclef Jean is in no ledger row, so its 12 dB cannot
be heard in a pairing render without inventing one. It can be heard in the stems, solo and
loudness-matched:

| | shipped | htdemucs_ft |
|---|---|---|
| bleed (vocal band) | −13.12 dB | −24.95 dB |
| bass share of shared energy | 11.2 % | **57.7 %** |
| bass level | −30.54 dB | **−18.59 dB** |
| loudness | −16.44 LUFS | −16.44 LUFS |
| true peak | −1.13 dBTP | −1.00 dBTP |

**11.8 dB cleaner in the band we measure, 12.0 dB dirtier in the band we do not.** Both files are
the same 30 s of the same preview at the same loudness behind the same ceiling. §7.11 is what that
means.

**A lesson the first attempt taught.** Matching both stems to −13 LUFS independently left them 1.4
LU apart: a vocal stem is peaky, so each hit the ceiling by a different amount and the *quieter*
one was no longer matched — an A/B about gain wearing an A/B's clothes. Loudness matching behind a
ceiling has to be solved for both files at once (take the headroom the louder peak needs, lower the
target for both). That is now what `deliver_stems` does, and it is the kind of bug that makes a
listening test lie in the direction of the louder file.

**And it is now checked, not hoped for.** The first attempt at the fix shipped a pair 1.38 LU apart
(−20.92 vs −19.54 LUFS, neither anywhere near the ceiling) because the joint solve was not in the
code yet, and nothing in the run objected. `deliver_stems` ends with `assert_loudness_matched`:
more than `LOUDNESS_TOLERANCE_LU` (0.1) of spread and the bench refuses to hand over the files. A
contract that only prints is a contract that gets ignored — the test suite reproduces the old
per-file defect and requires the guard to catch it.

### 7.11 The headline metric is band-limited, and the model that wins on it loses on the axis it does not score

`[measured]` `bleed_db` is fitted over the vocal band. `bass_share` and `bass_db` are a *separate*
axis by design — `djset/surgery/bleed.py` says so in the function that computes them: rhythm-section
content appearing in both stems "is not bleed of the voice and a suppressor aimed at it would be
cutting the bed's own bass." The flag in `separate_vocal()` read `bleed_db` alone. That combination
is a hole, and the A/B walked straight into it.

Four records, both models, same 30 s clip:

| record | bleed first → alt | Δbleed | bass share first → alt | bass level first → alt | Δbass | swap fires? |
|---|---|---|---|---|---|---|
| Wyclef Jean — Wish You Were Here | −13.12 → −24.95 | **−11.83** | 11.2 % → 57.7 % | −30.54 → −18.59 | **+11.95** | yes |
| Bob Marley — Kinky Reggae | −11.98 → −17.88 | **−5.90** | 0.2 % → 47.2 % | −47.24 → −23.79 | **+23.45** | yes |
| Big Bad Voodoo Daddy — When It Comes to Love | −13.06 → −12.39 | +0.67 | 1.6 % → 2.3 % | −29.82 → −28.06 | +1.76 | no |
| Daniel Johnston — High Horse | −15.48 → −13.97 | +1.51 | 5.0 % → 24.4 % | −30.92 → −21.50 | +9.42 | no |

Two statements the data supports and one it does not:

1. **4 of 4: the second opinion raises bass contamination.** Not one record where Demucs arrives
   without more low end in the vocal stem. That is a property of the model, not of a record.
2. **2 of 2: when the swap fires, the bass penalty is at least as large as the bleed gain** —
   +23.5 dB against 5.9 dB on Marley, +11.95 against 11.83 on Wyclef. So the 11.8 dB headline on
   Wyclef is *bought*: the stem gets 11.8 dB cleaner in the vocal band and 12.0 dB dirtier below
   150 Hz, where more than half of everything it shares with the residual now sits. In a mashup
   that is not a cosmetic difference — the lead's stem is fighting the bed's own bass line.
3. **What the data does not support is a number.** Four records cannot calibrate a threshold, so the
   rule is break-even rather than a magic constant: **promote only when the bass penalty does not
   exceed the bleed gain** (`BASS_TRADE_SLACK_DB = 0`). Break-even is a boundary, not an invention.
   On these records it refuses both promotions, and so would a stricter "no bass regression at all"
   rule — the outcome is not sensitive to where the dial sits between those two, which is the
   strongest thing that can be said with four points.

**The consequence, stated plainly:** on our material the second opinion currently promotes nothing.
It is a **diagnostic**, not a fix — it tells you a record separated badly, and both models fail it in
different places. §8.1's recommendation is amended accordingly.

**Where this is close, and honest about it.** Wyclef sits **0.12 dB** on the wrong side of
break-even — inside the fit's own noise. Marley is 17 dB past it, so the direction is not in doubt,
but the Wyclef verdict would flip on a slightly better fit. It is a knife-edge call and it is
recorded as one.

**The next cheap measurement** (not run tonight): the contamination is concentrated below 150 Hz, so
a high-pass on the *alt* stem at 120–150 Hz may recover the win without touching the voice — the
alt stem's shared energy is 57.7 % bass, which means most of the damage is in a band a filter can
reach. If that works, the trade-off disappears and the second opinion becomes useful again. If it
does not, the vocal's own low end is in there and the answer is the ear's.

**A caveat about the A/B's chance column.** In `bench/ab_second_opinion.py` the chance floor comes
from a single other vocal, so it reads −13.5 dB (High Horse) and −12.2 dB (Wyclef) — *not*
comparable to the −26…−29 dB batch floor in §7.9, which is built from fourteen pairs. The bleed
numbers are comparable and match the batch exactly; the chance numbers in the A/B reports are not.

### 7.12 The ear came back, and neither metric predicted it

`[measured]` Chris listened to the four A/B files on 2026-12-09. Verbatim: *"the weclef Jean
acapella came out absolutely perfeectly. Both versions sounded good, effects sounded good. The
first two you can nuke."*

Two axes, two failures, one verdict:

**Bleed failed.** Wyclef Jean had the worst score of the ten (−13.12 dB, flagged — the record that
justified the entire second-opinion branch) and its **11.8 dB** improvement bought **no preference
at all**: both versions "sounded good". The flag therefore flags a gap this ear cannot hear on this
record, and the branch spends 76 s a clip to close it. Note what is *not* being said: the 11.8 dB is
a real measurement of a real difference in the vocal band. It is just not a difference he cares
about, and a metric without an ear calibration is not entitled to act.

**Bass failed the same way, and the chain does not rescue it.** The stem he called absolutely
perfect is the one carrying **57.7 % bass share** and −18.59 dB of bass level (§7.11), and the
question worth asking was whether the pipeline filters that away before it reaches a render. It does
not. Checked line by line:

- `djset/effects/flavors/identity.json` — the only flavor either A/B used — is a `master` module and
  nothing else: `lufs: null`, `true_peak_db: -1.0`, `limiter: false`. No EQ, no filter, no chain.
- `djset/mashup/build.py` applies a high-pass to a layer **only** when `Layer.highpass_hz` is set,
  and it defaults to `None`. Nothing in `pipeline.py` and nothing in the CLI ever sets it.
- The only 150 Hz lead high-pass anywhere in the repo is `bench/batch8.py:367`
  (`entry.get("lead_highpass_hz", 150.0)`) — a default belonging to the **batch renderer**, not to
  `build_mashup`, not to the A/B path, and not to any render produced by the pipeline.

So the 58 % bass was in the file, at full level, when he called it perfect. That settles it in the
direction that costs the metric more: **he heard it and it did not bother him.** The figure was not
measuring something the pipeline removes — it was measuring something the ear accepts, which means
"bass contamination" is mis-named. It is bass *content*: on a low male vocal it reads body and
fullness as dirt, and on a mashup the lead's low end may be exactly what makes it sit over a
bass-light bed.

**Two independent metrics, one verdict, both wrong — that is the finding.** A metric that flags a
difference the ear does not hear is not evidence about a render; it is a description of the render.
The correct role for both axes is therefore:

> **Measure to explain, never to decide. Flag and report; do not re-separate on a number alone.**

**What changed in the code because of it.** `separate_vocal(second_opinion=...)` now defaults to
**False**. Both axes are still scored on every stem and still written to `<slug>.decision.json` and
`separation-decisions.jsonl` — the audit trail is the value — but nothing re-runs and nothing is
promoted unless a caller asks for it, knowing there is a person at the end who will listen. The
two-axis promotion rule from §7.11 stays, because when someone *does* opt in, a stem with the bed's
bass glued into it is still the worse of two artefacts; it is simply no longer allowed to fire on
its own.

**What would earn a metric the right to act:** verdicts. We have exactly one on the stem axis and it
says the difference is inaudible. The ledger in `~/.local/share/djset/taste/ledger.jsonl` is the
only place that calibration can accumulate, and the anti-overfit rule stands — roughly twenty
verdicts before any weight-fitting. Until then, no threshold gets a vote.

### 7.13 The 12 dB gap is real: the probe is a coherence fit, not a leak gauge, and it does not move when energy does

`[measured]` The open question after §7.12 was whether the improvement was **bookkeeping** — whether
`bleed_db` falls simply because the stem moved energy into the bass, so that a bassier stem scores
clean by arithmetic rather than by containing less voice. Both stems were still on disk, so this
cost one afternoon and no separation.

**What the number is.** One sentence, from `djset/surgery/bleed.py::bleed_margin`: with the bed
taken as `mix - stem`, it is
`10·log10( Σ_bins∈300–5000Hz |H·R|² / Σ_bins∈300–5000Hz |bed|² )`, where `H` is a per-bin, time-
averaged Wiener transfer from the stem into the bed — the share of the residual bed's voice-band
energy that a stem-driven filter can explain. More negative means the stem explains less of the bed
and reads cleaner.

**The test.** Both delivered stems, divided back down by their recorded gains to the raw separation,
against the original 30 s preview:

| figure | shipped (mel-band) | second (htdemucs_ft) | gap |
|---|---|---|---|
| `bleed_db` — explained / bed band | −13.12 dB | −25.02 dB | **11.9 dB** |
| leak share of the **mix** band | −10.49 dB | −27.71 dB | **17.2 dB** |
| explained energy / mix band | −17.64 dB | −29.93 dB | 12.3 dB |
| `bass_share` | 0.112 | 0.577 | — |
| stem's voice band vs mix band | −3.29 dB | −1.89 dB | — |

**The hypothesis is falsified, and it fails in every normalisation.** Move the reference off the
bed — which the stem shapes — onto the mix, which no model can move, and the gap does not converge:
it widens to 17 dB. The bassier stem is also 1.4 dB *louder* in the voice band relative to the mix
and still duplicates 17 dB less of it. Energy relocation is not what the number was seeing.

**But the probe is a weaker instrument than the number looks, in a different way.** The new figure
`bleed_margin_vs_mix` had to be written twice to find that out. The first version normalised the
Wiener projection by the mix band — and it turned out to be **non-monotone in leak**: a stem holding
0.05 of the bed's voice scored 3.7 dB *dirtier* than one holding 0.5, because a trace at the right
phase lets the transfer function explain the whole bed band. `tests/unit/test_bleed.py` now pins
that. The shipped version measures **duplication** instead of predictability — per bin, the squared
magnitude coherence between stem and bed times the stem's own band energy — and that is monotone,
because a quiet copy duplicates less. The lesson is not "the old number was wrong"; it is that
`bleed_db` answers *"can this stem predict the bed's voice?"* and everyone read it as *"how much
voice leaked"*. For a separator's residue the two agree closely enough to rank models, which is all
§7.5 ever asked it to do.

**What this changes.** Nothing about the flag's arithmetic: it fires on a real, measured difference.
Everything about the claim made for it. The 76 s pass buys a stem that genuinely carries 17 dB less
of the bed's voice, and Chris heard the pair and shrugged — so the honest statement is not "the
metric is an artefact" (it is not) but "**the metric is sound and the ear does not care**". The
distance between those two sentences is where every automated promotion rule in this document dies.
§7.12's rule stands unchanged and now has a second, independent reason: a real 17 dB improvement
that earns no preference is proof that dB of leak is not the axis the render is judged on.

**The general shape, kept because it will recur.** *A metric that improves when energy moves
somewhere else is measuring itself; normalise before you threshold.* It did not fire here — the
check is now in the code and in the tests, so the next stem that moves its energy around will be
caught by arithmetic rather than by an afternoon of listening.

### 7.14 The ear counts voices, the probe counts energy — and the difference is 17 dB of unvoiced smear

`[measured]` §7.13 ruled out bookkeeping and left the harder question standing: the 12 dB is real,
in-band, and the only listener cannot hear it. If the probe is measuring something true, what is
the ear counting that the probe is not?

**Hypothesis.** `bleed_db` counts energy in 300–5000 Hz. The ear counts *voices*. A residual can
carry a lot of voice-band energy and not read as another voice at all, if it is broadband smear
rather than harmonic structure — and then 12 dB less of it changes nothing a listener can name.

**Measured, both stems, no new separation** (mix and stems on disk, `librosa.pyin` for f0):

| | shipped | second (htdemucs_ft) |
|---|---|---|
| stem, share of loud frames voiced | 0.348 | 0.349 |
| residual (`mix − stem`) level, 300–5000 Hz | −29.6 dBFS | −29.9 dBFS |
| residual, share of loud frames voiced | 0.004 | 0.007 |
| **contamination inside the stem**, level under the stem | **−8.0 dB** | **−25.6 dB** |
| contamination, share of loud frames voiced | **0.067** | **0.028** |
| contamination, mean voiced probability | 0.129 | 0.061 |

**Confirmed, and the residual version of the test cannot show it.** The two residuals are
indistinguishable — same level, same absence of voice — because `mix − stem` *is* the accompaniment
in both cases, and an accompaniment is not voiced either way. The quantity that differs is the
contamination *inside* the stem: the part of the stem the bed explains, resynthesised
(`bleed.leaked_content`). There the difference is 17.6 dB of level and almost nothing of voice:
6.7 % voiced frames against 2.8 %, mean voiced probability 0.13 against 0.06, under a stem that is
35 % voiced because it is a voice. **The ear was right.** Seventeen decibels of unvoiced
accompaniment smear is not a second voice, it is a timbre, and a timbre 8 dB under a continuous
vocal is what "slightly fuller" sounds like.

**A defect found on the way, and removed rather than papered over.** The A/B bench scored each stem
against the *other* stem as its "chance floor" (`score_stem(mix, voc_a, voc_b)`), so the floor it
printed was the same performance in the same key — which tracks `bleed_db` by construction (−12.2
against −13.1, −25.6 against −24.9) and reads like a null without being one. A real floor needs a
*different record's* vocal. The bench now reports no floor, because it has one record, and says so.

**What this adds to the instrument.** `bleed.voice_likeness()` and `bleed.leaked_content()` — the
contamination's level and its share of voiced frames. Both are recorded in `<slug>.decision.json`
alongside the three dB figures. Neither acts on anything: a metric that has now been wrong about
the only verdict we have does not get to spend 76 s.

### 7.15 A voicing-keyed mask: the lever carries 0.5 dB of the 17.6, and that is arithmetic

`[measured]` §7.14 left a tempting shape. The contamination is unvoiced, stationary and spectrally
the bed's — a *different object* from the vocal. If it is a different object, attack it directly
with a mask keyed on voicing instead of re-separating with a bigger model: milliseconds, not 76 s,
and applicable to every stem the pipeline already makes.

The hazard is the whole design problem: sibilants and plosives are unvoiced too, so a naive
unvoiced gate eats every *s* and *t*. Five designs, one bench (`bench/voicing_mask.py`), same two
stems, same mix, no new separation. "Leak removed" is the absolute drop in the resynthesised
contamination; "kept" is the share of the stem's energy in frames classified as voiced or as
consonant (unvoiced, transient or high-frequency-localised) that survives.

| design | leak removed (shipped / second) | voiced kept | consonant kept |
|---|---|---|---|
| existing gate, level dominance, no voicing | 0.9 / 3.0 dB | 0.83 / 0.86 | **0.64 / 0.71** |
| protect whole voiced frames | 0.4 / 1.5 dB | 0.94 / 0.95 | 0.91 / 0.93 |
| harmonic comb over the gate | 0.4 / 1.9 dB | 0.93 / 0.94 | 0.91 / 0.93 |
| harmonic comb over a coherence mask | 1.1 / 1.1 dB | 0.87 / 0.99 | 0.90 / 0.99 |
| coherence alone, no comb (smoothstep 0.55–0.85) | 0.5 / 0.7 dB | 0.95 / 1.00 | 0.96 / 1.00 |

**The consonant hazard is real and it is not a tuning problem.** The unguarded gate buys 3.0 dB of
leak on the second stem by keeping 71 % of the consonants — it eats the third of the sibilance that
mattered. Every design that protects consonants drops to 2 dB or less.

**Why: the leak is not in bins the voice leaves free.** The mask can only cut where the voice is not,
so the ceiling is the share of the leak's energy that sits outside the protected bins. Measured
against the same comb, at three protection widths:

| comb protection | share of bins protected | share of the leak's energy inside them | ceiling on removal |
|---|---|---|---|
| > 0.25 (loose) | 21.0 % | **47.4 %** | 2.8 dB |
| > 0.50 | 14.6 % | 38.8 % | 2.1 dB |
| > 0.75 (harmonic cores only) | 11.0 % | **23.9 %** | 1.2 dB |

Half the leak lives in the widest protected set; a quarter of it lives in the narrowest. The best
any voicing-keyed mask can do on the shipped stem is **1.2–2.8 dB**, and the safest one measured
does **0.5 dB** — 3 % of the 17.6 dB the second model removes, at a cost of 0.2 dB of stem. The
implementations land under their own ceiling, which is what a correct implementation of a wrong
idea looks like.

**This corrects §7.14's phrasing.** The contamination is broadband in *character* — it is the bed's
timbre, spread across the spectrum — but it is **interleaved in frequency** with the voice, not
segregated from it. It sits in the same bins as the harmonics, quieter. That is why the ear and the
mask disagree about how separable it is: the ear groups the harmonics into one stream and hears the
rest as the accompaniment's colour, a *grouping* operation that needs no bin to be empty. A mask
needs bins the voice does not occupy, and on a continuous vocal there are almost none.

**Verdict: no post-pass.** The safe variant is free and buys 0.5 dB of an inaudible 17.6; the
variants that buy more eat consonants, which is audible and worse. To get the rest you need a mask
that predicts *within* a harmonic bin — which is a learned model, which is the 76 s this section
exists to avoid. Recorded here so the next person who notices the smear is a different object from
the voice finds out in one script instead of one week.

**The transferable rule, and it is not about audio:** before building an estimator, compute the
**oracle ceiling** — what the best possible version of your mask could remove given where the
target's energy actually sits. It is one script, it needs no model, and if the ceiling is not worth
having, the estimator is already dead. Here the ceiling was 1.2 dB and the target was 17.6, and the
whole design question collapsed into that ratio.

### 7.16 The wet-voice theory is false: a perfect de-reverb could buy 0.1–0.7 dB of a 12.7–22.0 dB target

`[measured]` W21's survey left one live inference behind: that the voice stranded in the bed is
*wet* — reverb tail and doubled takes filed under "other" — and that de-reverberation before
separation is therefore the real fix. §7.7 measured an *implementation* of that and withdrew it,
but an implementation landing under its ceiling is exactly what a correct implementation of a wrong
idea looks like (§7.15). So the ceiling had to be computed separately, before anyone builds or
tunes one.

**The obvious instrument does not work, and the synthetic test said so before it touched a record.**
Refit the bed with the probe's own per-bin complex gains, at several lags, and split the explained
energy by lag. On a mixture of half dry voice and half voice delayed by 116 ms — whose answer is
3.01 dB — that fit reads **0.02 dB**. A per-bin complex gain is a linear-phase-capable filter: a
delay is representable at lag 0 as `exp(−j·2πfτ)`, and reverberation in the STFT narrowband
approximation is a per-bin complex gain too. Any instrument built on per-bin gains is blind to this
difference by construction.

**So the fit is one scalar gain per lag**, shared across the band. A scalar filter cannot rotate
phase per bin, so a delayed copy of the voice *must* land on its own tap. Bed and stem are
band-limited to 300–5000 Hz, mono, through the same filter; taps are 5.8 ms apart out to 604 ms.
The fit is `bed(t) ≈ Σ_k g_k·stem(t − k·h)`, the residual is orthogonal to every regressor, so the
explained energy splits exactly by tap: `k=0` is dry, `k>0` is delayed.

    ceiling_db = 10·log10((dry + wet) / dry)

— the improvement in the probe's number if every delayed copy of the voice were removed from the
bed, which is what a perfect de-reverb applied before separation would achieve. Equivalently, for a
voice that is `w` reverberant, the ceiling is `−10·log10(1−w)`.

`bench/de_reverb_ceiling.py`. Three synthetic cases fix the instrument before any record is read:

| synthetic case | ceiling | expected |
|---|---|---|
| half dry, half delayed 116 ms | **2.96 dB**, wet peaks at the delay tap | 3.01 dB |
| pure dry copy | **0.00 dB** | 0.00 dB |
| half dry, half reverberated, RT60 0.4 s | **2.43 dB**, shoulder at −8 … −25 dB re dry | ~3 dB |

The third case is the positive control that matters: the instrument sees a real room response as a
decaying shoulder across hundreds of milliseconds, so a record that reads no shoulder is reading a
real absence rather than a blind spot.

**On the four failing records**, separated with the shipped model (§7.1's numbers reproduced to the
cent, in the table's order: −13.06 / −18.32 / −11.98 / −13.12 dB):

| record | probe | target (margin over floor, §7.1) | dry | wet | wet, foreign voice | **ceiling** | share of target |
|---|---|---|---|---|---|---|---|
| Big Bad Voodoo Daddy | −13.06 dB | 22.0 dB | −12.39 | −28.59 | −25.98 | **0.10 dB** | 0.5 % |
| Neil Diamond | −18.32 dB | 17.7 dB | −18.81 | −26.36 | −28.51 | **0.70 dB** | 4.0 % |
| Bob Marley | −11.98 dB | 15.9 dB | −11.14 | −31.18 | −29.17 | **0.04 dB** | 0.3 % |
| Wyclef Jean | −13.12 dB | 12.7 dB | −12.94 | −28.71 | −32.66 | **0.11 dB** | 0.9 % |

**The ceiling is 0.04–0.70 dB against a target of 12.7–22.0 dB: at most 4 % of what is needed.**
Allowing 604 ms of delay adds 0.04–0.70 dB of explanatory power over the instantaneous copy alone,
and that total is the well-posed number — the per-tap split can be ill-conditioned where a periodic
voice makes taps collinear, but the *gain* from allowing delays cannot be. The targets are §7.1's
fourteen-pair batch margins; the bench's own single-pair floor puts them at 9.6–15.8 dB, the same
order, and the ceiling does not move either way.

**Two independent readings say the leak is not wet.** First, the delayed taps sit at −26 to −31 dB
below the dry tap, where the RT60-0.4 s control puts its shoulder at −8 to −25 dB: the records'
delayed content is 10–20 dB below what actual reverb looks like in the same instrument. Second, on
two of the four the delayed content is *weaker than a foreign voice's* — Voodoo by 2.6 dB, Marley by
2.0 dB — which is to say there is less delayed voice in those beds than random pairing produces.
Diamond and Wyclef clear their nulls by 2.2 and 4.0 dB, real but nowhere near a lever.

**The bed's voice is a time-aligned copy of the voice.** That is a separator mask failure on the dry
voice, not a filing error on the wet one, and no de-reverb can touch it. It also closes §7.7's
result from the other side: that implementation bought 0.5–1.3 dB on two records, which is *above*
the 0.1–0.7 dB ceiling — so its apparent gains came from changing the decomposition, not from
removing reverb, exactly as §7.7 suspected when it refused to call them gains.

**Verdict: the wet-voice theory is falsified, not merely unimplemented.** §8 item 3's remaining
candidate — take the wet voice from the model's own "other" stem — inherits the same ceiling and is
dead with it: there is no wet voice in the residual to go and collect. The direction is closed in
the ledger with `ceiling_db: 0.70`, `target_db: 12.7`, `records: 4`.

**The transferable rule:** a ceiling is only a ceiling if the instrument cannot represent the thing
you are looking for as a special case of what it already fits. The per-bin complex gain could
express a delay as a phase rotation, so it reported 0.02 dB where the answer was 3.01 — a perfect
null produced by the instrument, not by the material. Run the instrument on a synthetic case whose
answer you know, in the shape you are about to look for, before you point it at anything real.

### 7.17 The gate: `bleed_db` separates the ten, the null-normalised margin does not

`[measured]` §7.1's recommendation — score every bed with the bleed probe — was never implemented.
The probe was wired into the surgery path and the bench, and the render path never asked. A bed that
separated badly still rendered, and the first time anyone learned it was bad was Chris listening to
a file he had waited for. This section sets the threshold; `pipeline.judge_bed` is the gate.

**What can be measured without ground-truth stems.** At render time there are none, so a candidate
must take only the mixture and the stem the separator just produced. Four of the repo's measures do:
`bleed_margin` (the `bleed_db` of every decision record), `bleed_margin_vs_mix` (`leak_share_db`),
`voice_likeness` on `leaked_content`, and an envelope correlation. All ten §7.1 records were
separated with the shipped model and scored with each, the four known bad against the six known
acceptable. Lower is cleaner throughout.

| record | group | `bleed_db` | `leak_share_db` | margin (bleed − chance) | leak voiced share |
|---|---|---|---|---|---|
| Bob Marley — Kinky Reggae | fail | −11.98 | −8.36 | +17.57 | 0.108 |
| Wyclef Jean — Wish You Were Here | fail | −13.12 | −10.49 | +15.15 | 0.067 |
| Big Bad Voodoo Daddy — When It Comes To Love | fail | −13.06 | −12.17 | +17.00 | 0.026 |
| Neil Diamond — Sweet Caroline | fail | −18.32 | −19.10 | +9.60 | 0.004 |
| Cowboy Junkies — Sweet Jane | pass | −20.81 | −22.55 | +9.57 | 0.347 |
| Patsy Cline — Just a Closer Walk With Thee | pass | −23.79 | −19.72 | +6.62 | 0.080 |
| Irma Thomas — Ruler of My Heart | pass | −24.98 | −30.39 | +6.33 | 0.017 |
| The Righteous Brothers — Unchained Melody | pass | −26.04 | −27.45 | +2.43 | 0.035 |
| Nina Simone — Angel of the Morning | pass | −27.03 | −25.97 | +0.51 | 0.017 |
| The Velvet Underground — Pale Blue Eyes | pass | −32.34 | −48.74 | −5.34 | 0.230 |

The `bleed_db` column reproduces §7.1 to the cent, which is the check that this is the same
instrument and not a new one wearing its name.

**Three of the four candidates fail, and each failure is informative.**

*The null-normalised margin does not separate the ten at all.* The gap between the dirtiest passing
record and the cleanest failing one is **0.03 dB** — Cowboy Junkies (+9.57) and Neil Diamond
(+9.60) are tied. The chance floor moves per record by more than the effect does, so subtracting it
converts a 2.5 dB separation into none. This is the measure the repo reasons with in prose, and it
is the one to stop quoting as if it ranked records.

*`leak_share_db` alone separates, but only just* — a 0.62 dB gap (Neil Diamond −19.10 against Patsy
Cline −19.72). It is a better *instrument* for comparing two stems of one record (§7.13) and a poor
*ranking* across records.

*Is-the-leak-a-voice does not separate, and runs the wrong way.* Cowboy Junkies, which passes, has
the most voiced leak of all ten (0.347); Neil Diamond, which fails, has the least (0.004). §7.14
already said the contamination on these records is unvoiced smear, so this is the same finding from
the other side, and it means voice-likeness can never be the gate.

**What does separate: `bleed_db`, by 2.49 dB.** The six that pass run −32.34 … −20.81 dB, the four
that fail run −18.32 … −11.98 dB, and the window between the two groups is **2.49 dB wide**. Any
threshold inside it classifies all ten; the gate uses its midpoint, **−19.5 dB**, which leaves 1.3 dB
of margin on each side instead of 0.2 against a single record.

Two things follow that are worth more than the threshold.

*The shipped note threshold is mis-set.* `FLAG_BLEED_DB = −17.0` sits **above** the window, so it
misses Neil Diamond — the cleanest of the four failures — by 1.3 dB. It catches three of the four
and no passing record, so it has been a good note and a wrong gate. The two dials stay separate
because they answer different questions: the flag decides whether to *spend* a second opinion and
should be generous; the gate decides whether to *render* and should be strict. Try to fix a flagged
stem before refusing it.

*A threshold is not a law at ten records.* A record scoring between −20.8 and −18.3 is outside what
this sample can decide, and the gate says so by printing its number in the refusal rather than
choosing silently. The ten are also cleaner than the repo's 40-stem corpus (median −16.9 dB), which
was selected for difficulty; the false-positive rate on the rest of a real library is unmeasured and
the first renders will report it.

*The verdict survives a shorter window.* The library's previews are 30 seconds, so the dial was
re-measured on a 20-second window taken 25 % in as well as on the whole preview. No window changes a
verdict on any of the ten. The numbers do move, and mostly in one direction: a 20-second window reads
**less clean** than the whole preview for the passing records — up to 6.5 dB on Pale Blue Eyes, the
quietest separation of the ten — so a short excerpt is the harder case and the table above is the
optimistic one. The tightest record is Cowboy Junkies, the dirtiest that passes, and its 20-second
window reads −19.89 dB, **0.39 dB above** the gate. A very short excerpt of a borderline record is
therefore the one case where the gate can refuse something the whole preview would pass;
`--accept-bleed` is the answer there, and the refusal prints the number that makes the choice
possible.

**Why not `leak_share_db` minus its own chance, which separates wider (4.11 dB)?** Because its null
is a foreign vocal *stem*, and at render time that means a second separator pass. `bleed_db` needs
no null: the mixture and the stem are the whole input. The wider metric is the right one the day a
null stem is cached and reused; until then a gate that costs another three minutes per render is a
gate that gets turned off.

**The wiring.** `pipeline.judge_bed` returns a `BedVerdict` carrying `bleed_db`, `leak_share_db`, the
threshold and whether the caller accepted. `djset mashup build` raises before anything is rendered,
naming the record and both numbers, and offers `--accept-bleed` (the plan then records
`gate.bed_bleed.accepted: true`) and `--bleed-gate DB` (move the dial deliberately). A stem the
caller supplied with `--vocal`, and a lead rendered in full with `--lead-in-full`, are not judged:
there is no separation of ours to judge, and refusing a caller's own file would be overruling them
rather than catching a failure.

`[measured]` The gate re-measures the two files rather than reading the numbers `separate_vocal`
already wrote beside the stem, because a stale decision record would fail silently and this is the
one check that must not. That costs **4.4 s on a 30-second preview — about 15 % of realtime**, or
roughly 26 s on a three-minute render, against a separation that takes about three minutes. It is
paid once per lead, before the render, which is where it is worth paying.

**Verdict:** the gate ships at −19.5 dB, proven on the ten — four refusals, six passes, no
mismatches — and the refusal carries the measurement so the decision stays Chris's.

## 8. Recommendation

Ranked by what to do first, with the cost of each.

**1. Keep Mel-Band RoFormer as the default; score a second opinion, do not act on it.**
`[measured]` No single model wins on every record: Demucs v4 fine-tuned — MIT weights, ~76 s per
clip — is **12.0 dB cleaner on Wyclef Jean, 5.9 dB on Bob Marley, 3.7 dB on Neil Diamond**, and
0.7 dB *worse* on Big Bad Voodoo Daddy, while losing 6.5 dB on Sweet Jane (§7.5, §7.7). So the
rule is mechanical, not a preference: separate with the shipped model, score the stem it just
produced with the repo's own bleed probe, and when a track lands more than ~10 dB above its
chance floor, separate it again with `htdemucs_ft` and **promote it only if it wins on bleed and
the bass penalty does not exceed the gain** (§7.11). Three of the four failing records improve on
the band we measure, and every one of those brings bass with it, so under the two-axis rule none of
them is promoted. Cost: one extra 76 s pass on flagged tracks, and no new licence (Demucs is MIT).
The score also **acts** now, but as a refusal rather than a repair: `mashup build` measures the stem
it is about to render and stops when `bleed_db` is above **−19.5 dB**, naming the record and the
number (§7.17). The flag still only decides whether to spend the second pass — the gate is the
stricter dial, and it is the one that keeps a bad bed away from Chris's ears.

**The −17 dB flag is demoted from a trigger to a note in the report, and the reason is the whole of
§7.11–§7.14.** It was built to spend 76 s per clip fixing something the only listener cannot hear:
the difference it fires on is real (it survives every normalisation, and widens on the reference the
stem cannot move), it is in-band, it is 17 dB of contamination — and it is *unvoiced* smear, so the
ear files it as timbre rather than as a second voice (§7.14). A trigger that fires on a difference
the listener cannot name is a tax on the machine, not a repair. So:

- **Scored on every stem, always.** Four figures now: `bleed_db`, `leak_share_db`,
  `contamination_db`, `contamination_voiced` — plus bass. Free, read from files already on disk.
- **Recorded, never acted on.** `flagged` stays in `<slug>.decision.json` as a note. Nothing selects
  on it: `second_opinion=True` runs the second model on the record the caller asked about, whatever
  the dB says, and the two-axis promotion rule still guards the swap.
- **Off by default** (`second_opinion=False`), because a second opinion is a diagnostic that tells
  you *which* model fails a record and *how*, not a repair.

**Closed in the ledger, not just in prose.** `djset taste close` now exists and the direction
*"voicing-keyed post-pass mask for separation smear"* is recorded with its ceiling
(`ceiling_db: 1.2`, `target_db: 17.6`, `safe_variant_db: 0.5`), so `djset taste closed` answers
before someone rebuilds the bench. The reader had shipped without a writer, which meant the guard
could only ever return the one entry typed by hand — fixed, and the writer is tested against the
reader.

**What would earn the flag back its trigger:** verdicts. One record has been heard and the flag
disagreed with it. The ledger is where that calibration accumulates, and the anti-overfit rule
(~20 verdicts) stands. Until then, the honest line is the one the ear already gave us: the number
is true and the difference is not worth 76 s.

**Wired, and all three scores are free.** `[measured]` `pipeline.separate_vocal()` now does this
itself: it scores the stem it just produced on **three** figures — bleed (`mix - stem` against the
stem, the repo's own probe), the same duplication against the *mix's* voice band
(`bleed_margin_vs_mix`, the reference §7.13 shows cannot be gamed by energy relocation), and bass
contamination (`bass_contamination`, the same shared-energy fit, banded below 150 Hz), plus the
contamination's level and its share of voiced frames (§7.14). `FLAG_BLEED_DB = -17 dB` is still
computed and still recorded, and no longer selects anything. **Only when the caller passes
`second_opinion=True`** does it re-run the second model — on the record asked for — and promote the
alt only when `bass_penalty_db <= bleed_gain_db + BASS_TRADE_SLACK_DB` (0 dB, break-even). The flag needs
**no extra separator pass**, which was the design constraint: the score reads the mixture and the
stem, both already on disk, so the report is free and the action is what costs 76 s. The decision is written to `<slug>.decision.json`
and appended to `separation-decisions.jsonl`, so the model that produced a stem stays auditable
and the run is re-runnable. On the real records: Wyclef scores −13.12 dB (flagged) → Demucs
−25.02, 17.6 dB less contamination → and 6.7 % voiced against 2.8 %, which is to say no voice
either way; Pale Blue Eyes scores −32.34 dB (not flagged) → one pass. The first of those only
happens when asked. §7.13 and §7.14 together are the reason the doc records the whole chain rather
than the verdict: the difference is real, it is large, and it is not the difference a listener
hears — so the flag is a note and the second opinion is a diagnostic. Both match the
bench numbers in §7.5, and the threshold is overridable per call or by
`DJSET_SEPARATION_FLAG_DB`.

**2. The "bleedless" fine-tune is a targeted tool, not a default.** `[measured]` ~0.9 dB cleaner
on average, worse on the worst track, 3–8× the runtime.

**3. What not to do: de-reverb before separation.** `[measured]` Recommended on inference in an
earlier draft; measured and **withdrawn** (§7.7). Both de-reverb checkpoints in the registry are
neutral-to-worse on our material and cost the wall-of-sound record 8–9 dB of vocal bleed. The
mechanism the second-pass probe pointed at — *the leftover is wet voice* — was then tested directly
and is **false** (§7.16): a perfect de-reverb could buy **0.04–0.70 dB** against a target of
12.7–22.0 dB, and on two of the four records the bed holds *less* delayed voice than a foreign
voice's pairing does. The bed's voice is a time-aligned copy of the voice, which is a mask failure
on the dry signal, and no de-reverb reaches it. That also kills the last candidate that idea had
left — collecting the wet voice from the model's own "other" stem — because there is no wet voice in
the residual to collect. The direction is closed in the ledger with its ceiling, so the next person
who notices that the leak sounds "smeared" finds the number before rebuilding the bench.

**4. Instrument-level cutting: use Demucs' drums stem; leave DrumSep alone.**
`[measured]` The drum question is answered (§7.7). MDX23C DrumSep, which an earlier draft called
"already in the registry, MIT, one model download, one flag", **partitions** the mix into six
named buckets that sum to the mix, with the vocal inside them; it is withdrawn. Demucs'
`htdemucs_ft` drums stem **isolates**: ~10 dB under the mix, at or below its chance floor on two
of three records, 50 s per clip, MIT weights. That is the drum split Chris asked for by name, and
it is the first instrument-level cut in this document that survives measurement.

Two corrections to the earlier draft, both worth more than the original claim:
- **"In the registry" is the runner's registry, not ours.** `audio-separator --list_models` lists
  the models; this repo has none. `pipeline.separate_vocal()` is the only separator entry point
  and it hardcodes `--single_stem vocals` and a `*vocal*` glob returning one path, so a drums stem
  needed a second entry point and a scorer — half a day, not one flag. **Wired as
  `pipeline.separate_drums()`**, and verified to reproduce the bench exactly on Sweet Jane:
  −9.81 dB under the mix and 0.287 percussive share through the pipeline against −9.82 dB and
  0.289 through the bench. The model choice is `htdemucs_ft`, MIT, one `--single_stem drums` call.
- **The 17.89 dB kick SDR on DrumSep was a MUSDB number.** It did not transfer; the model that
  does transfer was the boring one already in our runner.
- **Mel-Band RoFormer 6-stem** for guitar and piano — the layers exist, they score 5–7 dB, and
  they are for texture work, not for lifting a part out cleanly. Cost: nothing, same runner.
- **SCNet** for the strategic path: MIT weights, best public numbers, and a Core ML export that
  runs ~0.36 s per 7.8 s chunk on Apple Silicon — roughly **60× faster than what we run now**
  `[primary, third-party measurement on a different runtime]`. It would also make the repo's
  separation step shippable in the licence sense, which the current checkpoint is not. **Measured
  since: it is not in the runner at all** (§7.8), so the 60× is untested on our material and the
  integration is a runtime or an export, not a flag. Scoped in §9; **not started**, by design.

**5. The tracks that still fail: spend Chris's ear, not the model's.**
`[inference]` When a track fails after step 1's second opinion, the honest options are (a) hand-work it in
**SpectraLayers Pro 12** ($349.99) — the one commercial tool reviewers put at the top of
full-song unmixing, with a targeted "Unmix Instrument" that no open model matches; (b) run it
through a cloud API for an A/B — **LALAL.AI Pro at $15/mo** is the cheapest way to hear whether
a commercial model beats ours on that specific record; **Music.AI at $0.07/min/stem** is the
cheapest programmatic 6-stem; **AudioShake** is the quality play (highest-rated discriminative
model in Meta's own listening test) at a price they do not publish. None of these can live
inside the render path; all of them can be a one-off per hard track.

**6. Do not adopt queryable separation yet.** `[inference]` SAM Audio is the right idea with
the wrong properties for us today: gated licence, CUDA-first, and generative. Revisit when it
runs on Apple Silicon and someone has listened to it on 1960s material.

**What this buys, in one line.** One model stays the default — not because it always wins, but
because it wins on most records and a second opinion is cheap and measured on the ones where it
doesn't; two plausible remedies were measured and struck before anyone wired them in; and the
instrument question gets an honest "not yet" plus an MIT-licensed upgrade path (SCNet) that would
also fix the licence exposure we currently carry.

### Process rules this arc earned

Two of them, and both cost nothing to follow:

- **Check the ledger for a closed direction before building the bench, not after.** Daniel Johnston
  was closed as a direction on 2026-12-09 — 0 of 18 stems hold a trusted lattice — and the A/B built
  pair 1 on it anyway, which spent a separation pass and a listener's attention on a question that
  had already been answered. Closed means closed until Chris reopens it; `taste/ledger.jsonl` is the
  authority and `djset taste closed` reads it in one line (it prints the lead, the date, his reason
  and the evidence, and the family it filters on is `direction-closed`).
- **A number with no ear behind it reports; it does not act.** §7.12 is the worked example. When a
  metric is about to change what the pipeline *does*, the first question is how many verdicts stand
  behind its threshold. Ours was zero.

### What I rejected, and why

The brief asked for the survey to name what it discarded, not just what it chose.

- **SAM Audio** — rejected as a production dependency today: gated weights under Meta's SAM
  License, CUDA-first reference implementation, and generative output that can invent an
  instrument. Revisit when someone publishes an Apple-Silicon path and a listening test on
  dense vintage mixes.
- **AudioSep / OmniSep** — rejected: open-vocabulary quality on music is below a fixed
  instrument model, and the weight licences are unstated. They answer a question we cannot yet
  ask cheaply.
- **Apollo** — not rejected, but CC BY-SA 4.0 weights make it a research tool for us, not a
  shipped dependency. Its real use would be de-artefacting our AAC previews before separation,
  which is worth one measurement before adoption.
- **Bandit v2** — rejected for music: it separates dialogue / music / effects, not instruments.
- **iZotope RX 12** — rejected for cutting: stem splitting is limited to four channels at every
  edition, and the cheapest edition that does useful repair is $399.
- **RipX DAW** — not rejected as a *tool for Chris*: note-level editing is genuinely different
  from stem masking. Rejected as an integration, because there is no CLI.
- **Open-Unmix / Conv-TasNet** — rejected: 3–4 dB below the modern models on every benchmark,
  and nothing about our material would reward the older architectures.
- **Ensembling everything** — rejected as the default: it wins on benchmarks, but it multiplies
  our already-slow separation by the number of members. §7.5 shows why it is still worth having
  in a *narrow* form: the members disagree by up to 12 dB on a given record, so a two-member vote
  on flagged tracks captures most of the benefit at a fraction of the cost.

## 9. SCNet, scoped — a plan, not a start

**This section is a licensing and portability decision for Chris, not a bleed decision.** It is
here because the shipped checkpoint's weights carry no stated terms and that is a problem for a
public repo (§1) — not because the separation is bad. The quality question is closed: the shipped
model is the default and the smear it leaves is inaudible (§0, §7.14). Nothing below would make a
mash sound better; it would make the repo legally tidy and, on the authors' claim, faster.

Written to be decided on, not executed. Everything below is either measured here (§7.8) or
primary (licence and runtime facts). No step in it has been started.

### 9.1 What the licence actually grants, and what it doesn't

- The SCNet authors' released **SCNet and SCNet-large pretrained weights are MIT**, code and
  weights, consistent with the repository `[primary]`. ZFTurbo's MSST — the runtime that carries
  the `scnet*` keys — is **MIT** as well `[primary]`.
- **Weights MIT is not training-data MIT.** MUSDB18 is educational-purposes-only; MoisesDB and
  MedleyDB are CC BY-NC-SA; whether a model trained on them is a derivative is *argued, not
  settled* `[primary — the maintainers' own issue threads, MSST #245 and #255]`. For a public MIT
  repo this is a documentation problem rather than a blocker **as long as no weights ship in the
  tree**, which is the architecture we already have: the separator lives outside the repo
  (`~/.local/share/djset/separator-venv`, `separator-models`) and is provisioned by recipe. That
  mitigation should be stated in the doc a future contributor reads, not left implicit in a path.
- **Any 5/6-stem fine-tune is its own licence question.** MVSep's Mega 53 weights are stated MIT
  by the maintainer under the same training-data caveat, and the thread asking for provenance is
  still open `[primary]`. Rule: fine-tunes are opt-in downloads, never bundled, and each gets a
  provenance line here before a bench uses it.

### 9.2 Path A — export to Core ML (the speed path, 1.5–2 days)

1. **Checkpoint.** SCNet-large (4-stem) or SCNet XL IHF from the MSST release, fetched outside the
   tree in the same place and style as the current models.
2. **Reference forward pass first.** Run it in PyTorch on one 30 s clip and keep the stems as the
   *reference*. No export work starts before this exists, because it is the only thing that can
   tell a broken graph from a differently-sounding one.
3. **ONNX export with a fixed chunk.** Static input shape (e.g. 8 s @ 44.1 kHz stereo), STFT
   inside the graph or pulled out into the glue, but chosen deliberately. Dynamic shapes are the
   trap: Core ML wants static ones, and audio chunks are where shape is least static.
4. **Core ML conversion.** `coremltools`, mlprogram, float16, compute unit ANE/GPU. Numerics
   validated against the ONNX reference *before* any benchmarking — a speed number for a model
   that sounds different is not a result.
5. **Overlap-add glue** — the part that decides whether this works:
   - chunks are windowed (Hann) and accumulated into a weight buffer, then divided by it; the
     normalization is not optional;
   - overlap ≥ 25 % of the chunk, chosen from the model's receptive field rather than guessed;
   - tail padded on the way in, trimmed on the way out;
   - resampling explicit (preview AAC → 44.1 kHz float → model rate), never implicit;
   - glue proven by null test against the PyTorch reference, reported as per-stem residual energy
     in dB.
6. **Bench, same protocol as §7.** The same ten records, the same bleed probe and chance floor,
   runtime per 30 s clip on this Mac. The only claim that matters is the ratio against the ~60 s
   shipped pass and the ~76 s Demucs pass, on our material.
7. **Wire as a third backend, not a replacement.** `separate_vocal(model=...)` already takes a
   model; a Core ML runner is a different `_separator_call` behind the same interface, so
   `bench/ab_second_opinion.py` can put it in the same A/B as the other two.

**Where it goes wrong, in order of likelihood:** static-shape mismatch in the STFT; chunk
boundaries audible as a periodic artefact — the classic overlap-add bug, which a drum loop hides
and a sustained pad exposes; float16 drift on the quiet stem; and ANE refusing ops and silently
falling back to CPU, which yields a speed number that is a lie but still runs.

### 9.3 Path B — second runtime, no export (0.5–1 day)

MSST in its own venv, invoked as a subprocess exactly like `audio-separator` is now: same
`--single_stem` contract, same stem cache, same bleed scorer, same decision log. Slower than Core
ML, and it adds a second heavy dependency and a second model registry — but it is PyTorch numerics
end to end, no export risk, and it puts MIT weights in the pipeline in a day.

**This is the path I would take first.** The speed claim is the least verified thing in this
document (§7.8), so betting a day on an export before knowing whether SCNet's quality holds on our
material is backwards. Path B tests quality and licence for half a day; if it holds, Path A becomes
an optimisation with a measured baseline to beat, and if it doesn't, we spent half a day rather
than two.

### 9.4 What decides between them

- If the **arranger** is the next thing Chris wants: neither, yet. The pipeline separates at ~60 s
  per clip, the second opinion fires only on flagged tracks, and the licence exposure stays a
  documentation problem while no weights ship in the tree.
- If the repo is going to be **handed to anyone else**, or renders are going to be **batched at
  scale**: Path B, then Path A, in that order.

## 10. Sources

- TISMIR, *Evaluation Platform and Benchmarks for Music Source Separation* (2026), doi:10.5334/tismir.366 — Tables 3, 4, 8, 9; the SCNet MIT statement; MVSep leaderboards at https://mvsep.com/quality_checker
- BS-RoFormer — Wang et al., arXiv:2309.02612; Mel-Band RoFormer — arXiv:2310.01809; SCNet — arXiv:2401.13276; MDX23C / Music-Source-Separation-Training — github.com/ZFTurbo/Music-Source-Separation-Training
- Demucs v4 — Défossez, arXiv:2111.03600; github.com/facebookresearch/demucs (MIT)
- SAM Audio — Shi et al., arXiv:2512.18099; github.com/facebookresearch/sam-audio (SAM License, gated weights)
- AudioSep — arXiv:2308.05037; github.com/Audio-AGI/AudioSep
- OmniSep — arXiv:2410.21269; github.com/Exgc/OmniSep (ICLR 2025)
- Apollo — github.com/JusperLee/Apollo (CC BY-SA 4.0)
- Sound Demixing Challenge 2023 — Fabbro et al., arXiv:2308.06979 (the bleeding task)
- Sound On Sound: SpectraLayers Pro 12 review; RX 12 Advanced review; RipX DAW 9 news (prices, stem counts)
- Steinberg SpectraLayers 12 pricing — soundonsound.com/news/steinberg-unveil-spectralayers-12
- LALAL.AI pricing — lalal.ai/pricing; Music.AI pricing — music.ai/pricing; AudioShake billing — developer.audioshake.ai/billing
- AudioShake, *Targeted vs. Generative Audio Separation* — audioshake.ai/post/... (vendor account of Meta's benchmark)
- audio-separator model registry — github.com/nomadkaraoke/python-audio-separator (`--list_models`)