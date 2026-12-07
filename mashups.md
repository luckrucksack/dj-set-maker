# Mashups — the craft, and what software can actually do

**Why this file exists.** An earlier plan defined a mashup as "the isolated a cappella of one track over
the instrumental of another." Chris corrected it: that is *one technique* in a much larger practice, and
building to that definition would produce a toy. This document replaces the definition with a taxonomy,
grounds it in what working producers actually say, separates what software can do from what it cannot,
and ends with what Product B therefore is.

**Reading discipline.** `[verified]` = read at the source. `[practitioner]` = a working producer's own
words. `[inference]` = our reasoning from evidence, not a sourced fact. `UNVERIFIED` = claimed, not
confirmed. Vendor marketing is never evidence, and is labelled `[vendor claim]` where it appears.

---

## §0 — Verdict

1. **A mashup is not a technique, it is a category of operations.** At least a dozen distinct
   operations get called "mashup", from one vocal over one beat to a 300-sample collage. Any product
   that supports only the first is a toy; any product that claims to support all of them is lying.
2. **The craft's centre of gravity is arrangement, not pairing.** The most-quoted line from the
   primary research below is Lobsterdust's: *"90% of making mashups happens in your head not in the
   computer."* The second is DJ Earworm's: *"Mashup arrangement happens on multiple levels
   simultaneously."* A two-deck pairing tool can find a compatible pair. It cannot express a form.
3. **Software's real job is the tedious, checkable part** — separation, tempo warping, key
   transposition, downbeat alignment, level matching, and auditioning. DJ Earworm names exactly this:
   the barrier to mashups is that *"you need Ableton Live or some other similarly sophisticated (and
   expensive) audio editing software"* to do the warping. That barrier is a software problem.
4. **Product B is a lightweight multitrack arranger with a strong pair-finder in front of it** — not a
   two-deck DJ player with stems. This is the single biggest architectural consequence, and §7 argues
   it in detail.
5. **The "5 minutes" target is achievable for one operation and dishonest for the rest.** A
   vocal-over-instrumental mashup of a well-chosen pair can be auditioned in seconds and rendered in
   minutes. A structural rearrangement is songwriting and takes as long as songwriting takes. The
   product should be honest about which is which — and the honest version is *more* compelling,
   because it tells the user which of their ideas the machine can finish.
6. **Legally, the practice is unlicensed derivative work that survives on non-enforcement**, enforced
   by C&D and Content ID rather than litigation. A tool is a different legal object from its output.
   §6 states the reasoning and the limits, and it constrains what the product may do on the user's
   behalf.

---

## §1 — The taxonomy of mashup operations

Every entry below is attested: either in a practitioner's own words, in a released work, or in the
academic literature that formalised it. "Attested by" is not the same as "sounds good" — the quality
of any of these is a judgement call, which is the subject of §3.

| # | Operation | What it is | Attested by |
|---|---|---|---|
| 1 | **Vocal over instrumental** | A cappella of A over the beat/bed of B | Lobsterdust's catalogue; MIK Pro's Mashup mode; AutoMashUpper |
| 2 | **Vocal over vocal** | Two vocals at once — duet, call-and-response, or one stacked behind the other | Earworm's layering chapter; Girl Talk's collages |
| 3 | **Instrumental over instrumental** | "Beat mashup" — two beds combined, no lead vocal | Production-guide taxonomy (beat mashup) |
| 4 | **Stem-level recombination** | Drums from A, bass from B, vocal from C, melody from D | Girl Talk; MIK Pro's four stem levels per deck; Automashup |
| 5 | **Structural rearrangement** | New song form: reordering verse/chorus, deleting sections, inventing a bridge | Earworm's sections-and-loops method; production-guide skeleton |
| 6 | **Chopping / stutter editing** | Rhythmic cutting of a phrase into new patterns | Girl Talk: *"cut up beats by hand in a sound editor"* |
| 7 | **Hook-only / medley** | Many short hooks in sequence, no full songs | DJ Earworm's *United State of Pop* (top 25 of the year, one track) |
| 8 | **Added production** | New drums, risers, drops, backmasking, processed percussion, glitch hits | Girl Talk's PulseComb/DigiGrunge percussion; production-guide "production bootleg" |
| 9 | **Key transposition** | Pitch-shifting either source to a common or compatible key | Lobsterdust: *"a song in A minor will not mash up with a song in F major"* |
| 10 | **Tempo matching** | Time-stretch to a common tempo, including **half-time and double-time** relationships | Girl Talk: *"go from half-time samples... cut it in half"*; Earworm |
| 11 | **Genre collision as premise** | The joke *is* the pairing — country over trap, metal over pop | Lobsterdust's catalogue: *Post Malone x System Of A Down*, *Smashing Pumpkins x The Prodigy* |
| 12 | **Multi-source collage** | 4, 8, 20, 300 sources layered and sequenced into one continuous piece | Girl Talk (373 samples on *All Day*); Lobsterdust's four-source work |
| 13 | **Vocal edit / re-edit** | Isolate a vocal and rebuild a different arrangement of the *same* song | Production-guide taxonomy (vocal edit); adjacent form, same tools |
| 14 | **Mashup as live performance** | The arrangement is performed, not rendered — loops muted in and out | Girl Talk's entire live show |

**Four operations are usually called "a mashup" by people who mean only #1.** Operations 2, 4, 5 and
12 are what separate a mashup producer from someone who dragged two files into a DAW. Lobsterdust's
four-source *"Fall Out Boy x Ashanti x Fat Joe x Tina Turner"* is not operation #1 repeated four times;
it is #4 plus #12.

**Two operations are routinely mislabelled as mashups and are not:** a **DJ transition** (A into B,
sequentially) and a **remix** (one source, new production). The earlier plan's conflation of set
sequencing with mashing was this error in the other direction.

---

## §2 — The practitioners, in their own words

Three primary sources, each read at the source. These are the load-bearing quotes for the rest of the
document.

### 2.1 — DJ Lobsterdust, r/mashups AMA, 15–16 November 2012

`[practitioner]` Read via a Reddit mirror (Reddit blocks direct scraping; the AMA is post id `139ev7`,
105 comments). Seven years producing and DJing mashups at the time of writing, "starting as a hobby
then professionally."

**On whether EQ can substitute for stems** — the single most useful technical answer in the AMA, and it
settles a design question:

> "sadly you can't use EQ to isolate individual elements of a song"

**On what actually makes a mashup sound professional:**

> "the key to a mashup sounding professional is having good source material. most importantly isolated
> vocals (aka acapellas). now since acapellas are not that easy to acquire, in some cases you can use
> the original full mix of the song and do a DIY extraction. there are countless different tricks to do
> this, but the result will be far from perfect. so the trick is pairing them with the right song. a
> good pairing will make the mix sound clean. a bad pairing will sound like a mess. DJ Zebra did some
> amazing mashups with just EQ. try and find his NIN vs. Beatles mash, that's a good example."

> "but regardless of what technique you're using, EQing is very important. you're gonna have frequencies
> clashing with each other and good EQ will smooth those out."

> "knowing when and how to use compressors, limiters and reverb also helps alot."

**On the skill floor:**

> "a good musical foundation is key. knowing how to keep a tune in tempo is the most crucial thing. so
> many mashups out there are just completely out of sync. If you're going to do harmonic mashups (using
> actual singing, not hiphop), then knowing some music theory is also important. a song in A minor will
> not mash up with a song in F major. if the keys don't match the result will be terrible."

> "so if you have those fundamentals down then it's a question of picking the right software for you and
> learning all the mashup tricks like beat matching and warping."

**And the sentence that defines the product's ceiling:**

> "but again, the technical part doesn't mean anything unless the sources you use are a good match. 90%
> of making mashups happens in your head not in the computer."

**On why mashups stay marginal** — a market fact, not a moral one:

> "we can't put our tracks on itunes, we can't get signed to a record label. as far as the system is
> concerned mashups don't exist as a real product, there's no money in it so why bother."

**On source choice as taste:**

> "I only use songs that I like to listen to ... or in rare cases using sucky songs that become awesome
> once mashed up (like Justin Bieber)"

**What this establishes.** (a) Stem quality is the quality ceiling, and DIY extraction is a compromise
he accepts only because acapellas are scarce — which is precisely the problem modern source separation
solves. (b) EQ is *repair*, not *extraction*; it resolves collisions, it cannot create isolation.
(c) Pair choice dominates technique. (d) Nobody in this practice is doing it for the money.

### 2.2 — Girl Talk (Gregg Gillis), AudioMulch interview, January 2010

`[practitioner]` Full transcript of a four-part video interview, conducted in Melbourne. He works in
**AudioMulch**, not Ableton — he explicitly enjoys that people assume otherwise.

**On density:**

> "most full mixes I run would have maybe eight loops going at once"

**On granularity as control** — why he isolates parts rather than using whole songs:

> "the shortness of it allows you to be in total control ... if you would have a loop where the song's
> building and building and building ... as opposed to having each of those parts isolated and you can
> kind of build it yourself."

He demonstrates this with the Spencer Davis Group sample: the drum loop isolated from the organ riff,
so each can be cued independently.

**On building the form by muting** — the arrangement is *performed*:

> "I use all LoopPlayers and Mixers ... the mute on the LoopPlayers ... has a certain lag to it and I've
> grown to use that lag as like an ultimate function of it; to be able to drop multiple ones at the same
> time."

(The interviewer's editorial note: muted/unmuted LoopPlayers always stop/start at the start of the next
bar. That is bar-quantised launching — the same primitive a mashup arranger needs.)

**On making the percussion himself** — operation #8 in the taxonomy, in his own workflow:

> "I love to just cut up beats by hand in a sound editor ... this is how I make a lot of the percussion
> on the actual album ... it distorted out a little bit, but regardless you can kind of go through and
> use little clicks or something you could arrange into being that part"

**On the glue that makes a collage cohere** — the most transferable craft insight in the interview:

> "a lot of the time you just want subtle elements that remain there so you don't even really process
> it. They're still there but somehow connect to those two parts. For me, a lot of times that's just
> percussion. Having these little bits, clicks and things, they're going to continue rolling even when
> the melodies are changing and kind of unifies the segment."

**On refusing the "album of 300 songs" framing:**

> "I don't ever want to think of it like song A, song B. I want to keep it all fully integrated."

> "I want them to be seen as one piece of music ... I don't want it to be like you know, this song or an
> album with 300 songs. I want it to be one song."

**On tempo relationships** — operation #10, including the half-time move:

> "occasionally, I like to go from half-time samples ... you would just cut it in half ... you can
> sometimes mute things out, slow it down, double it up, and then transition into something that was
> like half the tempo"

He does this by changing a loop's bar length from 1 to 2, which halves its playback rate. A bar-length
control is the whole half-time operation.

**On working without a timeline** — a limitation he has come to prefer:

> "each of these loops doesn't have an internal clock on it. So which is like ... Ableton will have an
> internal clock for a sample so you will never have to have that audio cue to know when a sample is
> coming up ... I feel like that's part of the excitement at this point."

He uses loops that are "95% silence and just a drum fill at the end" as in-ear position markers. This is
a performer working around a tool that has no overview — which is exactly the gap a timeline fills.

### 2.3 — DJ Earworm, from his mashup production book (2007)

`[practitioner]` Earworm wrote an entire book on mashup production in 2007, focused on Sony ACID. The
technical chapters are dated; the compositional method is not. Excerpts preserved and quoted by Ethan
Hein, who read the book.

**On arrangement as the core operation:**

> "Mashup arrangement happens on multiple levels simultaneously. First, the pieces of each song need to
> be identified and broken up into sections and loops. The loops need to be smooth and steady, and the
> sections need to be complete, either beginning or ending on an important beat or perhaps some other
> logical point."

**On the mental model** — this is the arranger's data model, stated plainly:

> "It's useful to view your component songs as a collection of isolated sections at your disposal,
> rather than functioning as they are in the current context."

**On why dense layering sometimes works and sometimes doesn't:**

> "the art of layering doesn't just address the idea of how much. It's also interested in the issue of
> how independent. If pitches or rhythms do not relate to each other at all, they will be perceived as
> clashing. In fact, very dense tracks can sound great if they relate to each other."

**On vocal-over-vocal** — the cognitive limit, and the workaround:

> "although the right brain takes great pleasure in hearing multiple notes simultaneously, the left
> brain hurts when given too much information. If you've ever had two people talking to you at the same
> time, you know the feeling."

> "A more common kind of background vocals is where the singers are not singing words or anything that
> will stimulate the left brain too much: 'Aaaahhhh,' 'Doo doo doo,' 'sha la la la la' — that kind of
> thing."

> "One other kind of background vocal worth mentioning is the refrain. A refrain is a short, usually
> one-phrase, repeated vocal line. If a vocal line is repeated often enough, the left brain stops
> gathering meaning from it ... For this reason, if a vocal refrain is repeated enough, you probably can
> put a foreground vocal over it. The important thing to remember is that the refrain probably ought to
> be repeated by itself a few times first, so that when the layering occurs, the refrain is no longer
> imparting any meaning."

**On form and attention:**

> "There are only two or three sections that cycle, because the brain cannot digest much more than that.
> After a couple of cycles, the brain has probably digested the information and can handle more."

> "One trick is to drop in a little snippet of material that will be more fully explored later in the
> chorus or the bridge. When the full material finally comes in, the ear is primed for it and there is
> already some familiarity."

**On the technical barrier, which is our product thesis stated by a practitioner:**

> "The biggest obstacle is tempo-matching. You need Ableton Live or some other similarly sophisticated
> (and expensive) audio editing software in order to line up multiple songs to be the same tempo. The
> process isn't terribly difficult for current pop songs, which have strong beats and metronomic tempos.
> However, it becomes quite challenging when you're working with older songs with less prominent drums
> and fluctuating tempos. And it is very difficult with classical music or jazz. Matching keys is less
> of a technical challenge, but it requires sophisticated musicianship."

That paragraph is the product spec: **the hard part for a human is exactly the part a computer does
well, and the part a computer does badly (matching keys *musically*, knowing what belongs together) is
exactly what he calls "sophisticated musicianship."**

### 2.4 — What the three agree on

`[inference]` from the three sources above:

- **Source quality and pair choice dominate.** Lobsterdust says it outright; Earworm's whole method is
  built on selecting and cutting sections; Girl Talk's skill is knowing what to stack.
- **Arrangement is the work.** All three describe building a form from parts — Earworm explicitly, Girl
  Talk performatively, Lobsterdust implicitly (his releases are multi-source).
- **Tempo and key alignment are prerequisites, not achievements.** All three treat "in sync" and "in
  key" as the floor. Lobsterdust: *"so many mashups out there are just completely out of sync."*
- **Nobody describes a two-deck pairing tool as their process.** The two-deck tool is how they *find*
  a pairing; the DAW (or AudioMulch) is how they *make* the record.

---

## §3 — The operation table: what software can do

Three ratings: **MECH** = purely mechanical, software should own it; **HYBRID** = software does the
tedious part, the human makes the call; **HUMAN** = judgement, and pretending otherwise produces
garbage. The rating is the product decision.

| # | Operation | Rating | What software does | What the human still does |
|---|---|---|---|---|
| 1 | Vocal over instrumental | **MECH → HYBRID** | separate stems, detect key and BPM, transpose to common key, warp to common tempo, downbeat-align, level-match, audition | decides whether the pairing is *interesting*; chooses the section |
| 2 | Vocal over vocal | **HYBRID** | detect vocal onsets and phrase boundaries in both; flag collisions; duck one under the other; suggest a refrain-only bed | decides duet vs. stack vs. call-and-response; whether the words fight |
| 3 | Instrumental over instrumental | **HYBRID** | key/tempo align; detect and warn on kick/bass collision; sidechain | decides whether the combination is a groove or mud |
| 4 | Stem-level recombination | **MECH → HYBRID** | separate 4+ stems; expose per-stem lanes; per-stem key/tempo; per-stem level | chooses the combination (this is the creative act) |
| 5 | Structural rearrangement | **HYBRID** | segment into sections with labels and bar counts; offer section-level drag; keep everything grid-locked; render any order | invents the form; decides what a "drop" means here |
| 6 | Chopping / stutter | **HYBRID** | slice to grid (1/4, 1/8, 1/16), reverse, gate, repeat-n; apply a pattern | writes the pattern; hears the swing |
| 7 | Hook-only / medley | **HYBRID** | find hooks (vocal phrase with highest salience), equalise loudness, crossfade or hard-cut, sequence | picks the hooks; orders them for meaning |
| 8 | Added production | **HUMAN (software assists)** | supply a drum kit, risers, impacts, a synthesised drop; place them on the grid | almost all of it — this is producing |
| 9 | Key transposition | **MECH** | compute the semitone delta; transpose with formant preservation; warn beyond ±2 st | decides whether to transpose at all, or pick another pair |
| 10 | Tempo matching | **MECH** | beat/downbeat tracking; warp to a target; offer 1:1, 2:1, 1:2, 3:2; report the stretch factor | decides whether the artefact is acceptable |
| 11 | Genre collision | **HUMAN** | surface pairs the human would never have tried (this is genuinely useful — it is a search problem) | the entire judgement of whether it's funny, clever or stupid |
| 12 | Multi-source collage | **HUMAN (software assists)** | unlimited lanes, per-lane quantise, per-lane loop length, mute automation | everything about the form |
| 13 | Vocal edit / re-edit | **HYBRID** | isolate vocal, rebuild over a new bed, keep original key | the new arrangement |
| 14 | Live performance | **HUMAN** | launch quantised loops, map mutes to keys, keep everything in sync | performance |

**The honest count: 2 operations are mechanical (#9, #10), 1 is near-mechanical (#1), 8 are hybrid, and
3 are human-dominated (#8, #11, #12).** That is a real product. It is not a button.

**What software cannot do, stated plainly.** It cannot decide that Post Malone over System Of A Down is
funny. It cannot write a drop that neither source contains. It cannot tell you your pairing is boring —
it can only tell you it is *compatible*. Lobsterdust's "90%" is the accurate share of the work that
stays human, and any product that claims otherwise is selling a randomiser.

---

## §4 — Arrangement: the thing a two-deck tool cannot express

### 4.1 — The unit of work is a section, not a track

Earworm's method, verbatim in §2.3, is a data model: each song becomes **a collection of isolated
sections and loops**, each loop "smooth and steady", each section "complete, either beginning or ending
on an important beat." The arranger then composes from that collection. Nothing in that model is
track-shaped — the source track is scaffolding that gets discarded.

This is the exact opposite of the deck metaphor. A deck holds a whole track at a playhead position. An
arrangement holds *many* fragments at *many* positions, and the track is only a provenance field.

### 4.2 — Structure is discovered, then overridden

The pipeline is: segment → label (intro / verse / chorus / drop / breakdown / outro) → *then let the
human reassign*. Automatic segmentation is good enough to be a starting point and never good enough to
be final — which is why the UI must expose section boundaries as draggable, not as facts.

Section-level alignment also solves the tempo problem in a way global warping cannot. A 2026 HKUST PhD
thesis on automated mashup generation names this failure precisely: existing systems align *"only
globally, so small tempo errors accumulate over the course of a song."* Its fix is to correct timing
**at the level of individual downbeats**, so the material "stays locked to a shared beat." That is
also the fix for the human workflow: bar-locked sections, not a constant stretch ratio across a whole
track.

### 4.3 — Vocal collision is a real, tractable constraint

Earworm's "left brain hurts when given too much information" is a design constraint with a testable
proxy: **two intelligible vocals at once is the failure case; one intelligible vocal plus non-semantic
vocal (oohs, ahhs, a repeated refrain) is the success case.** A product can detect the ingredients —
vocal presence, lyric density (onset rate in the vocal stem), pitch salience — and warn. It cannot
decide whether the *words* work together.

This also gives the scorer a term nobody else has: **vocal interference**, computed as overlap of
active vocal regions weighted by syllable rate. Earworm's refrain trick (repeat the background vocal
until it stops meaning anything) is literally a preprocessing step: **loop the bed vocal N times before
layering**, which the arranger can do automatically.

### 4.4 — The bed must be chosen for harmonic rhythm, not just key

This is the most under-appreciated scoring term, and MIK itself makes the argument on its own Pro page
`[verified]`:

> "Same key, different chords. Play the two examples. Both tracks are in D minor. Over four bars, 'A
> Part Of' sits on one chord while 'Get Up' keeps changing. Which would leave more room for your vocal?"

MIK's answer, built into the product, is the **`Chord pace`** column (Normal / Quick) and the
**`Primary progression`** roman-numeral display. Two tracks in the same key are *not* equally good beds:
a static harmony leaves room for a melody, a fast-moving progression fights it. This is why chord
analysis (lv-chordia, `engines.md` §2) earns its place in the engine even for a DJ who doesn't care
about roman numerals — **it is a mashup-scoring input.**

### 4.5 — The arrangement as a data structure

`[inference]` The concrete model the product needs, derived from the three practitioners:

```
project
  sources[]        # each: file, stems[], key, bpm, downbeats[], sections[]
  sections[]       # each: source_id, stem_id, start_bar, length_bars,
                   #       source_offset_bars, transpose_semitones,
                   #       stretch_ratio, gain_db, eq{}, fades{}
  markers[]        # drops, builds, mute events
  master           # tempo, key, loudness target
```

Everything is expressed in **bars relative to a master grid**, never in seconds. That single decision
makes tempo changes, half-time, and section reordering free, and it is the difference between an
arranger and an audio editor. Girl Talk's bar-length trick (#10), Earworm's section swapping (#5), and
the HKUST downbeat-locking fix (§4.2) all fall out of it.

---

## §5 — What the research actually solves

Three systems, in order of ambition. This is the honest state of the art, and it is more modest than
the marketing of any commercial tool.

### 5.1 — AutoMashUpper (ISMIR 2013; IEEE/ACM TASLP 2014)

`[verified]` Davies, Hamel, Yoshii and Goto (AIST Japan). The formalisation everyone else cites.

- Identifies **phrase-level structure** of an input song, then estimates **"mashability"** between each
  phrase section and songs in the collection.
- Mashability = **harmonic similarity** (beat-synchronous chromagrams) + **rhythmic similarity** +
  **a measure of spectral balance**, over a user-definable range of **allowed key shifts and tempi**.
- Then **pitch-shift and time-stretch** to align, and **modify loudness** to balance the mix.
- The UI lets the user change the granularity of phrase segmentation and "switch, add, or remove
  sections from the mashup to suit their taste."

**Two things to take from it.** (a) The scoring triple — harmonic, rhythmic, spectral — is the right
shape, and *spectral balance* is the formal version of Lobsterdust's "frequencies clashing." (b) The
authors' own interface is section-level and editable, i.e. an arranger, not a deck.

### 5.2 — Automashup (GRETSI 2025; `ax-le/automashup`, BSD-3-Clause)

`[verified]` Open-source companion to a 2025 conference paper, using a subset of the Free Music Archive
(dataset on Zenodo). Two halves: the mashup creation core with a GUI, and the "automatic song
selection" experiments — i.e. the pair-finding problem, published with data.

**Its own README is the most valuable sentence in the paper's ecosystem:**

> "Below are two examples of Mashups obtained from the FMA music archive. As you will see, the mashups
> are still far from being of professional audio quality. Future work will be dedicated to enhancing
> the audio quality, and notably using automatic mixing tools like automix-toolkit."

That is a 2025 research system, with stems and structure analysis, saying its output is not
professional quality. **This is the honest baseline for Product B:** the automation gets you a
plausible, correctly-aligned, correctly-keyed draft — and then the mix has to be worked. Note also its
stack: `allin1` for structure (MIT), and `csteinmetz1/automix-toolkit` (Apache-2.0, 120★) for mixing —
both permissive, both usable.

### 5.3 — HKUST PhD thesis (August 2026), "An Automated Pop Song Mashup System"

`[verified]` Xinyang Wu, supervised by Andrew Horner. The most current work, and its framing is the
one to adopt. From the abstract, its critique of the field:

> "Automated systems have sought to replicate this craft, but they typically treat mashup creation as a
> single monolithic problem. Timing is aligned only globally, so small tempo errors accumulate over the
> course of a song. Compatibility between songs is judged by fixed similarity rules or binary
> classifiers that do not reflect the graded nature of listener preference. The final mixing stage
> receives the least attention of all, although stems from different productions must be made to sound
> as one."

Its three-stage decomposition:

1. **Temporal alignment** — locate each song's rhythmic backbone, correct timing **at individual
   downbeats**.
2. **Musical compatibility** — large-scale listening tests to establish which stem combinations
   listeners prefer; then **vocal-conditioned models** learning the correspondence between vocals and
   accompaniment. (Note: "graded listener preference", not a binary compatible/incompatible.)
3. **Mix engineering** — a **restoration model** that corrects the tone and level of the instrumental
   so it sits naturally beneath the vocal.

**Why this matters for the plan:** stage 3 is the one every amateur skips and every commercial tool
under-serves, and it is the difference between "a mashup" and "a record". It is also the stage that is
most tractable to implement well, because the target is well-defined: make the bed sound like it was
produced for this vocal. AutoMashUpper does a loudness match; the thesis says that's not enough.

### 5.4 — What none of them solve

`[inference]` No published system does operation #5 (structural rearrangement) as an *authored* act.
AutoMashUpper lets a user swap sections; the HKUST work aligns and mixes. None of them invent a form.
Girl Talk's and Earworm's arrangements remain unreproduced by automation, and the reason is not compute
— it is that deciding *"this chorus over that drop, and drop out here"* is taste.

---

## §6 — Legal posture

Stated carefully, because it constrains the product, not just the output.

### 6.1 — It is unlicensed derivative work, and that is not ambiguous

`[verified]` A mashup uses two protected things per source: the **musical composition** and the **sound
recording**. Both are copyrighted; both need permission to be reproduced and distributed. The default
legal position of every mashup is infringement.

**The sampling-specific case law is a circuit split, which is worse than a rule:**

| Case | Court, year | Holding |
|---|---|---|
| **Bridgeport Music v. Dimension Films** | 6th Cir., 2005 | *"Get a license or do not sample."* **No de minimis defence** for sound recordings — even a 2-second, 3-note arpeggio, pitch-lowered and looped to 16 beats, is infringing |
| **Newton v. Diamond** | 9th Cir., 2004 | De minimis *does* apply — to the **composition** (6 seconds, ~2% of a 4.5-minute track, not qualitatively significant) |
| **VMG Salsoul v. Ciccone** | 9th Cir., 2016 | Explicitly disagrees with the 6th Circuit: *"Congress did not eliminate the de minimis exception"* for sound recordings |

So: in the 6th Circuit, sampling without a licence should not be done at all; in the 9th, a brief,
unrecognisable snippet may be de minimis; and everywhere else it is unpredictable. `[verified]`

**Fair use (§107) is the other route, and it is a four-factor test** — purpose and character
(transformative?), nature of the work, amount and substantiality, market effect. *Campbell v.
Acuff-Rose* (1994) established that a transformative parody can qualify. A district court applied that
test to sampling in *Estate of James Oscar Smith v. Cash Money Records* and found rearrangement
transformative because the new purpose was "markedly different." But as of late 2025, `[verified]`
**no circuit court has decided a fair-use case on borrowed sound material.** Earworm, writing in 2007,
put it more bluntly: *"there has never been a fair use case involving borrowed sound material that has
ever gone to court!"* — still essentially true at the appellate level.

### 6.2 — What actually happens in practice

`[practitioner]` `[verified]` Not lawsuits. **Cease-and-desist letters to hosts, and platform takedowns.**

- Danger Mouse's *The Grey Album* (Beatles x Jay-Z) drew a C&D from EMI and was never sued; he later
  co-produced Gorillaz's *Demon Days*.
- *American Edit* (Green Day) was pulled the same way.
- Girl Talk's *All Day* (2010) contains **373 overlapping samples**; licensing them would cost millions;
  the album was released as a free download under a **Creative Commons BY-NC** licence — which does not
  and cannot cure the underlying infringement, it only states the artist's own terms.
- Lobsterdust, §2.1: *"we can't put our tracks on itunes, we can't get signed to a record label ... as
  far as the system is concerned mashups don't exist as a real product."*

The enforcement mechanism is now mostly automated: **Content ID claims** on YouTube (revenue diverted
to the rightsholder, video stays up), and **DMCA takedowns** on SoundCloud/Bandcamp. The practical
result is that mashups circulate, unmonetised, at the tolerance of platforms and rightsholders. That is
the entire distribution channel the form has.

### 6.3 — What this means for publishing the tool

`[inference]`, and this is the part that constrains design rather than just warning the user:

1. **The tool is not the infringement.** A program that edits audio is a general-purpose tool. The
   Betamax precedent (*Sony v. Universal*, 1984) protects substantial non-infringing uses, and mashup
   software has an obvious one: your own recordings, licensed material, public-domain and CC-licensed
   audio, and the large body of Creative Commons and sample-pack material. Every DAW on earth is in
   this position.
2. **Inducement is the risk, not capability.** *MGM v. Grokster* (2005) held that marketing a tool for
   the purpose of infringement creates liability. The line is drawn by **what the product says it is
   for**, and by features whose only purpose is unauthorised distribution. Concretely: don't advertise
   it as "make bootlegs of any song"; don't build a share/upload/publish button; don't bundle a
   catalogue of copyrighted acapellas.
3. **Ship no audio.** The repo must contain zero copyrighted recordings. Not as samples, not as test
   fixtures. The benchmark corpus is generated from CC-licensed or self-recorded material, or fetched at
   runtime by the user.
4. **Put the warning in the product, once, plainly.** A first-run notice: output is an unlicensed
   derivative work; personal use and non-commercial sharing are the norms of the form, not a legal
   permission; distribution is at the user's risk. Not a nag, not a lawyer's paragraph — one screen.
5. **Never automate the step that crosses the line.** Rendering a local file: fine. Uploading it,
   publishing it, or naming the sources in a way designed to trigger a platform: out of scope, and it
   stays out of scope even if a user asks.

The repo's `README` should state this in two sentences and link to the case law. That is the honest
posture, and it is also the one that keeps an MIT project unremarkable to a rightsholder's lawyers —
which is the actual goal.

---

## §7 — The UI consequence: Product B is an arranger, not a deck

### 7.1 — What Mixed In Key actually ships

`[verified]` from MIK's own Pro page, first-party copy:

| Capability | Detail |
|---|---|
| Two decks | Deck A + Deck B, each with **four stem levels** (Vocals, Melody, Bass, Drums) |
| **Mashup mode** | "hear how the vocal from one song sounds over the drums or bass from another" |
| **DJ Mix mode** | "try transitions and build a playlist" — the sequencing feature |
| Suggested tracks | "This collection has 29 matches for the loaded track" |
| **Test mashup** | "Press Test mashup. Loop a phrase and listen for the moment a vocal lands against the other track's groove." |
| **Save mashup** | stores the pairing in **Favorite Mashups** |
| Master tempo | "Set the master tempo to the BPM you'll play at" |
| Stem export | "Drag the stem to another app, copy it, or save it to a folder" |
| Chord view | `Chord pace` Normal/Quick, `Primary progression` roman numerals, **MIDI export** |
| Camelot artwork | optional key on cover art |

**And the operational detail that matters most** `[verified]`:

> "You need an internet connection to analyze tracks, export cue points, or edit tags. Once you've
> analyzed your tracks, you can use Mashup and DJ Mix offline to try tracks together and prepare
> playlists. You can also separate stems offline."

**Two conclusions.** (a) MIK's analysis is a **networked service** — the vendor says so. A fully local,
offline analyser is a real differentiator, not a nicety, and it is a privacy argument as well.
(b) **MIK's Mashup mode is a pairing *auditioner*, not an arranger.** It has no timeline, no section
list, no arrangement surface, no way to say "verse over drop, then drop out for four bars." Its output
is a *saved pairing*, and the stem export exists precisely because the real work continues in a DAW.

**That is the gap.** MIK's own product concedes that a two-deck view cannot finish a mashup. Product B
should not clone the deck — it should own the step MIK hands off to Ableton.

### 7.2 — What a producer needs on screen

`[inference]`, derived from §4 and from what all three practitioners describe doing by hand:

1. **A timeline**, bars on the x-axis, one lane per stem per source. Not two decks.
2. **A section palette** — the segmented source material as draggable blocks (Earworm's "collection of
   isolated sections at your disposal").
3. **Snap to bar / half-bar / beat**, with an explicit half-time and double-time toggle per lane
   (Girl Talk's bar-length trick).
4. **Per-lane controls**: gain, transpose (semitones), stretch ratio, mute automation, and a
   solo/audition that loops the current bar range.
5. **A compatibility panel** that scores the *current arrangement*, not just the pair — key distance,
   tempo ratio, chord-pace conflict, spectral overlap, vocal interference.
6. **A render button that produces a file**, with the mix-engineering stage (the HKUST stage 3) applied
   as a visible, adjustable chain rather than a hidden black box.
7. **Undo that works across section moves**, because the whole workflow is trial and error. Earworm:
   the user must be able to "switch, add, or remove sections ... to suit their taste."

### 7.3 — The open-source arranger question: there is a licence wall

`[verified]` licences read at the source. Every mature multitrack editor is copyleft:

| Project | Licence | Verdict for an MIT repo |
|---|---|---|
| **Ardour** | **GPL-2.0** (COPYING is the GPL-2 text) | unusable — linking or shipping modified binaries forces GPL |
| **Audacity** | **GPL-3.0** ("released under the GNU General Public License version 3") | unusable |
| **LMMS** | **GPL-2.0** | unusable |
| **Qtractor** | **GPL-2.0** | unusable |
| **Zrythm** | GitHub reports **NOASSERTION**; COPYING points to a custom `LicenseRef-ZrythmLicense.txt` under REUSE | unusable — a bespoke licence is worse than a known one |
| **Tracktion Engine** | **GPL-3.0 or commercial** | unusable without buying a commercial licence |
| **JUCE** | "a combination of open source and commercial licences" (AGPL for the free tier) | unusable |

**Conclusion: there is no permissively-licensed multitrack arranger to build on.** This is not a
preference; it is a fact about the ecosystem. The DAW world is copyleft, and an MIT-published product
cannot embed any of it.

**But the arranger is not the hard part.** What is genuinely hard — separation, key, tempo, downbeats,
structure, stretch — is available permissively (`engines.md` §1–§4). The remaining work is a
**sample-accurate scheduling engine and a canvas timeline**, both of which are ordinary engineering:

| Need | Permissive option | Licence |
|---|---|---|
| Audio I/O | `cpal` | Apache-2.0 |
| Playback graph / mixing | `rodio` | Apache-2.0 |
| Decoding (mp3/aac/flac/ogg/wav) | `symphonia` | MPL-2.0 (file-level copyleft — fine as a dependency, note it in `licences.md`) |
| Realtime stretch | `signalsmith-stretch` | MIT |
| Timeline canvas | `egui` (or plain canvas in the Tauri webview) | Apache-2.0 |
| Lightweight audio engine, C | `miniaudio` | public domain / MIT-0 (dual) |

`[inference]` **Reading Ardour's source to learn its scheduling architecture is fine; copying its code
is not.** That distinction is worth stating in the repo so future contributors don't accidentally
import GPL code.

### 7.4 — The architecture consequence

Product B's engine needs *more* from the analysis engine than Product A does — not less. Per source it
needs: stems, per-stem key and tempo, downbeats, **sections with bar counts**, **vocal activity with
syllable density**, **chord sequence with chord pace**, and a spectral profile. `engines.md` §7 already
lists most of this; the additions from this document are **section boundaries in bars**, **vocal
activity**, and **chord pace**.

This is the strongest argument yet for building the engine first and headless: Product B is not a thin
shell over `bpm` and `key`. It is a shell over the *whole* analysis surface, and every one of those
fields has to exist before the arranger can be drawn.

---

## §8 — What Product B is

Restated, with the definition corrected:

> **Product B is a lightweight multitrack arranger for mashups, with a pair-finder and an
> auto-arranger in front of it, that renders a finished audio file.** It is not a two-deck player with
> stems, and it is not a randomiser.

**The five-minute path, honestly scoped.** For **operation #1** (vocal over instrumental) with a
well-chosen pair, five minutes is achievable: pick a source, see scored candidates, load a pairing,
hear it looped and aligned, save it, render it. That is MIK's Mashup mode plus the mix-engineering
stage, and it is a genuinely good product.

For **operations #4, #5 and #12** — stem recombination, structural rearrangement, collage — the tool
gets you to a *draft* in five minutes and then you arrange, because arrangement is the work. The
product should say so in its own UI: **"draft ready — now arrange it"**, with the timeline opening on
the draft. That framing is honest, it is what the practitioners describe doing, and it turns the
product's limitation into its identity: *the only mashup tool that admits the arrangement is yours.*

**What to build first.** In order:

1. Pair scoring that is better than key+BPM: add **chord pace** (static harmony = room for a vocal),
   **spectral overlap** (Lobsterdust's frequency clash), and **vocal interference** (§4.3). This alone
   beats MIK's suggestion quality on the axis that matters, and it is cheap.
2. The **section model** — segment, label, expose in bars. Everything else depends on it.
3. The **timeline + bar-locked rendering**. A draft renderer that can place two sections and render is
   already a better mashup tool than a deck pair.
4. The **mix chain** (stage 3): EQ the bed against the vocal, compress to glue, level to a target. Start
   with AutoMashUpper's loudness match, then the thesis's restoration idea, then borrow
   `automix-toolkit` (Apache-2.0).
5. **Stretch quality** last, because `signalsmith-stretch` is already good at ±8% and most pairings fit.

---

## §9 — UNVERIFIED / not found

- **MIK's standalone "Mashup" app.** It is listed in the Complete Collection bundle `[verified]`, and
  Chris's breakdown describes it as a standalone app that "finds tracks that fit together, beatmatches
  them instantly" and targets "a mashup in as little as 5 minutes." **Its own product page returned no
  extractable content** (two attempts, `/mashup/` and `/mashup`), so nothing about its actual interface
  is verified here. Everything in §7.1 is about **Pro's Mashup mode**, which is documented. Whether the
  standalone app has a timeline is the single most important unknown for Product B's differentiation.
- **The Lobsterdust AMA is a 2012 snapshot.** His techniques may have changed; the quotes are presented
  as of that date. The AMA's Reddit text was read through a mirror because Reddit blocks scraping — the
  quotes are the mirror's rendering of the post.
- **DJ Earworm's book itself** was not read; the excerpts are Ethan Hein's quotations of it (2014 blog
  post). The book is from 2007 and ACID-centric; its technical sections are stale, its compositional
  sections are what is quoted.
- **No primary source was obtained from DJ Zebra, Girl Talk on legal strategy, The Kleptones, E-603,
  Norwegian Recycling, Milkman, A Plus D, or Titus Jones.** Girl Talk's process is covered via the
  AudioMulch interview; the rest are unread. Lobsterdust names DJ Zebra's NIN x Beatles mash as the
  EQ-only exemplar and Titus Jones as under-recognised `[practitioner]`, but neither was interviewed.
- **"373 samples on All Day"** is widely reported (NPR, and secondary press); the primary source is
  Illegal Art's own samples list, which was not fetched. Treat the number as approximate.
- **The HKUST thesis** was read only at its abstract and front matter — the PDF's extractable text
  stopped there. The three-stage decomposition and its critique of the field are verified; its
  quantitative results are not.
- **Automashup's quality claim** ("far from being of professional audio quality") is the authors'
  self-assessment in their README, not a measurement we ran.
- **Content ID behaviour on mashups** (claim vs. block vs. mute) is described from general knowledge and
  secondary sources, not tested. It varies by rightsholder policy and is not a rule.
- **Nothing here was measured on this machine.** No stem separation, no stretch, no render was run; the
  cost and quality claims are from published figures in `engines.md`.

---

## §10 — Sources

**Primary practitioner material**

1. DJ Lobsterdust, r/mashups AMA, 15–16 Nov 2012, post `139ev7`, 105 comments — read via a Reddit
   mirror (direct Reddit scraping blocked). Quotes in §2.1.
2. Gregg Gillis (Girl Talk), *Interview with Girl Talk*, AudioMulch, Jan 2010, Katharine Neil and Ross
   Bencina — full transcript. Quotes in §2.2.
3. DJ Earworm, mashup production book (2007), as quoted and contextualised by Ethan Hein, "DJ Earworm
   on the art of the mashup", 26 Dec 2014. Quotes in §2.3.

**Research**

4. Davies, Hamel, Yoshii, Goto, "AutoMashUpper: An Automatic Multi-Song Mashup System", ISMIR 2013;
   expanded as *IEEE/ACM TASLP* 2014, "AutoMashUpper: Automatic Creation of Multi-Song Music Mashups".
5. "Automashup: Automatic Music Mashups Creation", GRETSI 2025; code `ax-le/automashup` (BSD-3-Clause),
   dataset on Zenodo record 16921593.
6. Xinyang Wu, "An Automated Pop Song Mashup System", PhD thesis, HKUST, Aug 2026 (supervisor: Andrew
   Horner).

**Legal**

7. *Bridgeport Music, Inc. v. Dimension Films*, 410 F.3d 792 (6th Cir. 2005).
8. *Newton v. Diamond*, 388 F.3d 1189 (9th Cir. 2004).
9. *VMG Salsoul, LLC v. Ciccone*, 824 F.3d 871 (9th Cir. 2016).
10. *Campbell v. Acuff-Rose Music, Inc.*, 510 U.S. 569 (1994).
11. McKenzie Alders, "The Precarious Issue of Legally Creating Mashups", *Minnesota Journal of Law,
    Science & Technology*, 24 Nov 2025 — circuit split and fair-use summary relied on above.
12. Jennifer R. R. Mueller, "All Mixed Up: Bridgeport Music v. Dimension Films and De Minimis Digital
    Sampling", *Indiana Law Journal* 81(1).
13. *Sony Corp. of America v. Universal City Studios*, 464 U.S. 417 (1984); *MGM Studios v. Grokster*,
    545 U.S. 913 (2005) — tool-vs-inducement reasoning in §6.3.

**Licences (read at source)**

14. Ardour `COPYING` (GPL-2.0 text); Audacity `LICENSE.txt` ("GNU General Public License version 3");
    LMMS (GPL-2.0); Qtractor (GPL-2.0); Zrythm `COPYING` (custom `LicenseRef-ZrythmLicense`);
    Tracktion Engine `LICENSE.md` ("dual GPL3 (or later)/Commercial license"); JUCE `LICENSE.md`.
15. `RustAudio/cpal` (Apache-2.0), `RustAudio/rodio` (Apache-2.0), `pdeljanov/Symphonia` (MPL-2.0),
    `mackron/miniaudio` (public domain / MIT-0), `Signalsmith-Audio/signalsmith-stretch` (MIT),
    `emilk/egui` (Apache-2.0).
16. `csteinmetz1/automix-toolkit` (Apache-2.0), `LeaMyl/Automashup_Mashup_Eval` (**no licence stated**),
    `MichaelMikkles/AutoMashup` (BSD-3-Clause).

**Vendor**

17. mixedinkey.com/pro/ — Mashup mode, four stem levels per deck, Test mashup, Save mashup, master
    tempo, chord pace, and the offline/online statement. All first-party `[vendor]` description of
    behaviour; the architecture behind "internet connection required to analyze" is `[inference]`.
18. mixedinkey.com/complete-collection/ — confirms "Mashup" as a separate product in the bundle.
