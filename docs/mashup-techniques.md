# Mashup technique beyond the vocal swap

Chris's brief: *"They are doing much more than just taking out acapellas and stuff. Study their
techniques and report what methods we should support beyond vocal-swap."*

Evidence is labelled, because most of what is written about mashup technique online is
second-hand:

- **[primary]** — verbatim from a practitioner, in this repo or fetched this session.
- **[practice]** — widely and consistently described, but I did not find a primary source in this
  session. Treat as a hypothesis to verify, not a fact.
- **[inference]** — my reasoning from the above, not anyone's stated method.

## What the research actually turned up

**Lobsterdust** — `primary-sources/lobsterdust-ama.md`, a full r/mashups AMA in his own words.
This is the strongest source we have and it is already in the repo.

**Party Ben** and **mashuptown.com** — I could not verify technique claims. `mashuptown.com`
resolves only to a blog index (Wayback snapshot `20250930223758`) with no technique writing;
`partyben.com` is a music blog with year-end lists. Searches for interviews returned track
listings, not method. **I am not going to describe their methods from memory and call it
research.** What follows about them is marked [practice] and needs verification, either by
listening analysis (see "how to settle it" at the end) or by finding real interviews.

## What Lobsterdust says the hard part is — and it is not key or tempo

Three quotes that should shape the tool more than anything else in the AMA:

> "the original structure of 'Staying Alive' did not fit 'Hott In Here', it took many many
> experimenting and edits before it sounded cohesive."

That was Bee Gees vs. Nelly — **key and tempo were fine**. The blocker was *song form*: verse
length, where the chorus lands, whether the lead has an intro that has to be cut.

> "90% of the time they don't work :) so then the trial and error stage begins. I'll usually try
> 20-30 songs before I lock in on something."

> "90% of making mashups happens in your head not in the computer."

The second is the one a tool cannot help with. The first is the one it can: the value of a
candidate generator is **throughput of rejected ideas**, not a guaranteed hit rate. Our ledger
is exactly the right instrument for that, and it currently holds 7 keeps, 2 rejects.

> "sadly you can't use EQ to isolate individual elements of a song"

This was 2013 and it is now false. That single change is what makes the current tool possible
and it is the whole reason the stem workstream matters.

## The six method families we do not support

Our builder does one thing: **one lead layer over one bed layer, beat-locked, with a
frequency split.** Everything below is outside that.

### 1. Whole-track layering instead of vocal extraction

**[primary]** Lobsterdust on his hardest mix: *"I was using many layers of multitracks which is
very complicated."* Layers, plural, and multitracks — not one acapella.

**[primary]** On pairing philosophy: *"not so obvious combinations are what makes a good
mashup"*, and he prefers the middle ground between A+B and Girl Talk — Earworm-style mixes with
actual songs on key.

*What we need:* a spec that takes N layers with per-layer gain, EQ, and entry point, rather than
exactly two. Batch 4 is already a half-step here (the "lead" is a whole instrumental record, not
a vocal) but the data model still assumes two.

### 2. Structural alignment / arrangement mapping

**[primary]** The Bee Gees case above. This is the highest-value gap.

*What we need:* section detection on both sides (intro / verse / chorus / bridge / outro with bar
counts), then a mapping that says "lead chorus over bed chorus". Right now the only structural
control is which 28-second excerpt we take, and `choose_lead_start` moves it by whole beats to
put vocal entries on bar lines. That is phrase alignment at the beat level; it is not
arrangement.

This is also what makes a 4-minute mashup possible instead of a 28-second one.

### 3. Beat-splice / multi-point editing

**[practice]** The Bootie scene's term for this is an "edi-mix": you do not play two records
whole, you cut each into sections and alternate or stack them, so the mashup has a form of its
own rather than being two loops held together. Party Ben's catalogue is the usual example.

**[inference]** This is the method that produces most of what people mean when they say a mashup
"does more than swap vocals": the lead drops out for a bar, the bed drops out for a bar, they
trade.

*What we need:* an edit list — an ordered set of (source, in-bar, out-bar, gain) that renders as
one continuous piece. This is a sequencer problem, and `djset.mix.project` already models
transitions between tracks in sequence; the mashup case is the same machinery with overlapping
time rather than adjacent.

### 4. Reversed and re-pitched hooks

**[primary]** Lobsterdust's "It's Fun to Smoke Dust" is built on backmasking, and it is his most
popular mix.

*What we need:* per-layer transforms — reverse, pitch-shift independent of tempo, formant
preservation. We already have a repitch path for tempo matching; a creative repitch (up a
fourth, down an octave) is a different tool and it is cheap to add.

### 5. Frequency-domain division of labour

**[primary]** *"you're gonna have frequencies clashing with each other and good EQ will smooth
those out."* **[primary]** *"knowing when and how to use compressors, limiters and reverb also
helps alot."*

*What we need:* a real split stage. Right now we hard-high-pass the lead at 120–150 Hz and let
the bed own everything below. That is one crude decision applied to every pairing. A proper
stage would carve complementary bands (bed takes 40–120, lead takes 200+ with a dip where the
bed's snare sits) and report the resulting spectral overlap as a number, so a bad pairing is
visible before he listens.

### 6. Gain staging before mastering

**[primary]** *"I always reduce gain on everything. I think it's important nothing gets in the red
before you master the track. then when you master pump that shit up."* He names Waves L2/L3 and
a brickwall limiter on the master.

We already do this (per-layer gain, then −13 LUFS / −1.0 dBTP). **This one we have.**

## The isolation question — "knock certain instruments down, isolate percussion"

This is the W8 ask, and it splits into three separate problems that are usually conflated.

**a. Source separation quality.** Current leaders, best first, all of which change the fidelity
ceiling:

| model | stems | note |
|---|---|---|
| BS-RoFormer / Mel-Band RoFormer | vocals / instrumental | current SDR leader on vocal separation in public benchmarks [practice] |
| htdemucs_ft (Demucs v4 fine-tuned) | vocals, drums, bass, other | what we already run; MIT-licensed weights |
| htdemucs_6s | + piano, guitar | useful for exotica, where "other" is piano or vibraphone |
| MDX-Net family (UVR) | vocals / instrumental | widely used, licence varies per weight file |
| DrumSep | kick, snare, toms, hats, ride, cymbals | the only one that actually isolates *percussion parts*, which is what he asked for |

**Determinism rule, and it is a flag not a preference.** Every separation runs with
`--shifts 0` (equivalently `apply_model(..., shifts=0)`). Demucs defaults to `--shifts 1`,
which applies a random time shift and averages — measured on `air-kelly`, two runs differed in
2.6 M samples with a 12 % maximum difference. `--shifts 0` is byte-identical across runs.
Renders are byte-identical by contract, so a stochastic separator inside the pipeline is a bug.

The stem sets cached under `~/Music/djset-mashups/stems/htdemucs` (41 as of the last sweep —
the cache grows) were made under the old
default `--shifts 1`. They stay usable as-is — a render consumes the cached files, and those
are fixed bytes, so determinism is a property of the file rather than of how it was made — but
they are **not reproducible**: re-separating the same source today would not reproduce them.
Re-separation is therefore a deterministic-flag operation, and deterministic output belongs in
`stems/htdemucs-shifts0/`. Measured on `rap-shook`, the two directories differ in 99.5 % of
samples on the bed (correlation 0.9999, max sample difference 0.05) while agreeing to 0.1 dB on
RMS: the same music, different bytes. Details and the bleed consequences are in
`docs/surgery.md`.

**Licence warning, and it is a hard gate for this repo.** The project is MIT-clean and must stay
that way. Several of the strongest weight files are non-commercial, research-only, or
unlicensed. Before any of these ships, its weights need the audit in the
`model-weights-licence-audit` skill — a model we cannot licence is a model we cannot ship, no
matter how good the SDR.

**b. The fidelity cost, and why it is not one number.** Every separator trades separation against
artefacts. Demucs-class models are trained on full mixes and thin out whatever they cannot
attribute: cymbals get smeared, reverb tails get cut, low end gets hollowed. The measurement we
should adopt is **null-test error**: sum the stems, subtract the original, and report the
residual as a level and a spectrum. That number tells you exactly how much of the record you
destroyed, per band. We already have the machinery (the reference-meter work gives us a
trustworthy measurement path); it needs to be pointed at separation instead of tempo.

**c. Restoration of what separation damaged.** This is his "post production module where we can
sort of remaster sounds that we have isolated to get more richness again". Honest framing: you
cannot recover what the separator threw away, but you can do three things —
spectral repair of the notched band, transient re-shaping on percussion, and harmonic
re-excitation of thin material. That is a mastering chain applied to a stem, and it needs its own
A/B discipline or it will just make everything louder and worse.

**d. Making the leftover disappear.** The second pass — detect the surviving voice, subtract it,
gate the removal to the vocal envelope — is specified and measured in
`docs/separation-refinement.md`. It is a separate document because it is a different problem from
choosing sources: a median 14 % of the bed's vocal band is a filtered copy of the removed vocal,
and one Wiener subtraction takes that down by 19.3 dB.

## What I would build, in order

1. **Structural detection + section mapping** (method 2). Highest value, and it is what turns
   28-second previews into actual records. Nothing else pays as much.
2. **The spectral-split stage with a reported overlap number** (method 5). Cheap, and it converts
   "sounds muddy" into a measurement.
3. **N-layer specs** (method 1). Unblocks everything else; the data model is currently the limit.
4. **Edit lists** (method 3). The sequencer, once 1 and 3 exist.
5. **Separation upgrade + null-test measurement** (the isolation ask), behind the licence audit.
6. **Stem restoration chain** (the post-production ask), after the null test exists to judge it.

## How to settle the Party Ben / mashuptown question without a source

We have the means to answer it from the artefacts rather than from interviews, which is the same
standard the rest of this project holds: take 10–15 of their mixes, run the separator on each, and
measure — how many distinct sources are present, how often the lead drops out, whether sections
alternate or stack, how much of each source is left intact. That produces a technique profile
from the audio. It is a half-day of work and it beats a citation-free summary. Flag it as
research, not a batch.

## dj BC: the one practitioner in the collection who explains himself

**[primary]** — `beatlessongwriting.blogspot.com`, 2013 interview. dj BC is in Chris's library
(The Beastles, *dj BC Happy Feet*), so this is the technique of someone he actually listens to,
not a general claim about mashups.

Asked whether pairing is just matching keys and tempos:

> "Those things, and also musical content, and vibe, and meaning. Really its a matter of trial
> and error and tons of fine-tuning."

Three things follow, and they are the ones that shape a batch:

1. **Key and tempo are necessary, not sufficient.** The wheel and the clock produce a candidate
   list; they do not produce a keeper. Which is why the ledger, not the scorer, is the authority.
2. **He names the thing the tool cannot do.** "Musical content, vibe, and meaning" is exactly the
   judgement that gets made by ear. The tool's job is to make that judgement cheap — get the
   pairing to a listenable state in one render — not to make it for him.
3. **On what separates a mashup from a megamix.** Asked about Giles Martin's *Love* album:

   > "there is no genre clash or artist clash there. They are more like Beatles megamixes."

   That is the practitioner's own definition, and it makes "unlikely cross-genre" a requirement
   rather than a flavour: two records from the same world layered is a remix, not a mashup. A
   batch of ten that stayed inside one genre would be ten megamixes.

**[primary]** The one technique from that interview this repo already implements, by accident of
design: asked about *Belly Movin'*, where the vocal "LET me get some action" sits on the two
instead of the one, dj BC answered:

> "That was accidental, but I liked it and kept it."

Moving the lead off the downbeat changes the feel without changing the tempo, and it is the
cheapest way to make two records stop sounding like they are playing at each other. Our builder
does it deliberately — `choose_phrase_offset` in `djset/mashup/build.py` maximises phrase
collisions between lead and bed rather than defaulting to the first bar with singing in it, and
the plan records the offset it chose (`phrase_collision.offsets_ms`). The batch plans should be
read for that field: it is the difference between a stack and a mashup.

**[practice]** Kid Koala — also in the collection — works by dragging a record against another,
so the pitch is bent by hand rather than locked by a clock. That is the opposite discipline to
this tool's key-lock, and it is worth remembering as a *deliberate* alternative: a slow drift
between lead and bed reads as performed rather than broken, but only when it is the point. It is
not the default, and it is not an excuse for a bed that will not lock.

