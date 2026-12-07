# Flavor: `lattice` — repetition as material

A named build-parameter preset in the same format as the lounge/exotica flavor. It exists because
Chris asked for a flavor built from the techniques of Reich, the *Red Hot* series, jazz-rap, the
Cash/Rubin records and *Has Been* — not from their sound. Everything below is a parameter, a
convention, or a measured number. No vibes.

Evidence labels as in `docs/inventive-pairing-math.md`: **[measured]**, **[primary]**,
**[practice]**, **[inference]**.

---

## 0. Format note — there is no flavor format yet

Checked before writing this: there is no `*flavor*` file in the repo, no flavor block in
`~/Music/djset-mashups/pair_ranking_v5.json`, and no flavor section in `MASHUPS.md`. The
lounge/exotica flavor Chris asked for in the W4 brief has no spec document either — it exists as
prose in the brief and as taste in the ledger.

So this document defines the format, and the lounge/exotica flavor should be back-filled into it
(same fields, different values). The format is deliberately small: **eight blocks, no free-text
scoring**. Anything that cannot be expressed as a parameter or a measured value does not belong in
a flavor; it belongs in the ledger.

---

## 1. The technique table

What each reference actually does, mechanically, and what it becomes in the tool.

### 1.1 Steve Reich — process as the material

| technique | what it does | becomes | label |
|---|---|---|---|
| **phasing** | two identical parts, one clock slightly faster, so the relationship sweeps through every alignment and back | `drift_beats: N` — full phase cycle once per N lead beats. Math in `inventive-pairing-math.md` §4 | [primary] |
| **discrete shift** (*Clapping Music*) | the same figure, offset by one unit and held — no glide, four jumps | `start_beat` offset on a second copy of one part. Costs nothing: it is a start offset, not a clock | [primary] |
| **additive process** (*Drumming*, *Music for 18*) | one unit is added per cycle; the pattern grows until it is replaced | `entry_schedule`: parts enter on lattice points, intervals shrinking (`8, 8, 4, 4, 2, 2, 1` bars). A build recipe, not a parameter | [practice] |
| **breath cycle** (*Music for 18 Musicians*) | the whole piece is an eleven-chord cycle; each chord lasts one breath, so the section length is a cycle, not a clock | `section_bars` derived from a cycle length instead of a fixed 28 s. Our current renders are all ~26–27 s for one reason: the preview is 30 s | [practice] |
| **cumulative doubling** (*Come Out*) | a phrase is fed back through itself; each pass doubles the density | `accumulate: k` — render the same fragment k times with the delay halving. Deterministic, cheap, and nobody in mashup does it | [practice] |

The one that changes the tool is **phasing**, because it is a *render mode* rather than an edit.
The one that changes the output most is **additive entry**, because every current render starts
both parts at once.

### 1.2 *Reich Remixed* (1999) — four operations, one worth taking

The album pairs Reich's own recordings with remixers: Coldcut (*Music for 18 Musicians*), Howie B
(*Eight Lines*), Andrea Parker (*The Four Sections*), DJ Spooky (*City Life*), Tranquility Bass
(megamix), Mantronik (*Drumming*), Ken Ishii (*Come Out*), Nobukazu Takemura (*Proverb*), D*Note
(*Piano Phase*). **[primary]** for the roster; **[inference]** for the operations, because I did
not listen to the record and will not describe what it sounds like.

Read as operations rather than as tracks, a remix of a process piece can do exactly four things:

1. **keep the pulse, replace the timbre** — the pattern survives, the instrument changes.
2. **keep the pattern, replace the harmony** — same rhythm, different chords underneath.
3. **use the source as a loop bank** — cut it into fragments and re-sequence them (the megamix).
4. **apply the source's process to new material** — do not reuse the sample at all; reuse the
   method on somebody else's record.

**We take (4).** It is the only one that does not require owning the recording, it is the only one
that produces something that could not have existed in 1999, and it is what makes the tool
different from a sampler. Operations (1)–(3) are what every mashup already does.

### 1.3 The *Red Hot* series — the pairing is the argument

**[primary]** *Stolen Moments: Red Hot + Cool* (1994) tracklist, by credit:

| track | credits |
|---|---|
| *Time Is the Master* | Donald Byrd, Guru, Ronny Jordan, Bobby Watson |
| *The Rubbers Song* | The Pharcyde, MC Solaar |
| *I Know a Place* | Carleen Anderson, Incognito, Ramsey Lewis |
| *A Groovy Kind of Love* | Me'Shell Ndegéocello, Herbie Hancock, Brian Eno |
| *Nocturne* | Ron Carter, MC Solaar |
| *Black Flower* | Roy Ayers, The Roots |
| *Sigh of the Times* | Digable Planets, Lester Bowie, Wah Wah Watson |
| *Home Is Where the Hatred Is* | The Watts Prophets |
| *The Creator Has a Master Plan* | Grover Washington Jr., Pharoah Sanders |

Two structural facts, and they are the design:

1. **Every track is three roles, not three artists.** A chordal/lead instrumentalist, a rap voice,
   and a rhythm section. The credits are the role list. That is the N-part template for Part 4 —
   roles, not songs.
2. **The instrumentalist takes the *response* role.** Ron Carter plays the line between Solaar's
   phrases; Ayers and The Roots trade; Bowie answers Digable Planets. The sample-and-loop
   convention (a bed that repeats underneath) is replaced by a bed that *answers*. That is a
   convention the tool can express: bed parts are not loops, they have an entry schedule.

And the series-level logic: *Red Hot + [disease]* — the collision is the *argument*. A flavor is a
claim, and the ledger should record the claim next to the verdict. "Esquivel against Shook Ones" is
not just a pairing; the claim is "the most arranged easy-listening orchestra against the most
stripped rap beat" — and a keep or a reject tests that claim, not just the two files.

### 1.4 Jazz-rap canon — function-preserving substitution

| record | what it does | becomes | label |
|---|---|---|---|
| *The Low End Theory* (1991), *Verses from the Abstract* | Ron Carter plays acoustic bass where the sampler would have put a loop — the *function* is unchanged, the *source* is live | **role substitution**: when two parts collide in the same register, do not EQ — replace one with a third source that performs the same function | [practice] |
| *Jazzmatazz* (1993) | a rapper as bandleader, live players around a vocal, the beat played not programmed | the bed may be a *band*, and a band can be entered and exited | [practice] |
| *Digable Planets* (1993–94) | jazz harmony and instrumentation carried by samples, i.e. the function-preserving idea done without live players | same, with the caveat that the "band" is a loop and has no entry schedule | [practice] |

Role substitution is the most useful of the three and it is currently impossible in our tool: a
render is exactly two sources and a register collision is resolved by gain and EQ. `[measured]`
The current plan records `stem_mid_lufs_300_4k` for both parts precisely because that collision is
the binding constraint — keeper 001's bed was cut to −2.78 dB, bound by the mid band.

### 1.5 Johnny Cash / Rick Rubin — bend the song, never the voice

**[primary]** *American IV: The Man Comes Around* (2002) tracklist: Depeche Mode's *Personal
Jesus*, Nine Inch Nails' *Hurt*, Sting's *I Hung My Head*, Soundgarden's *Rusty Cage*, Simon &
Garfunkel's *Bridge Over Troubled Water* (with Fiona Apple), the Eagles' *Desperado* (with Don
Henley), Hank Williams' *I'm So Lonesome I Could Cry* (with Nick Cave).

Two mechanics, both documented:

1. **The bed genre is chosen against the voice's genre, and the players commit.** Cash's voice has
   no business in industrial rock; the arrangement never winks about it. The collision is the
   point, and it is played straight.
2. **Strip to the harmonic skeleton, then re-timbre.** **[primary]** On *Personal Jesus*, Rubin had
   John Frusciante work up an acoustic version, and the song was reduced to a blues. The song
   survives; the arrangement is rebuilt around one instrument and one voice.

And the verdict on the result, from the songwriter: Reznor said the song *"isn't mine anymore"*,
praising its sincerity and meaning. **[primary]**

Three conventions fall out, and the third is the one that changes the ranker:

- `bed_commit` — no ironic processing on the bed. No filtered-to-signal-a-joke, no chipmunking.
- `lead_dry` — the voice is unprocessed and forward. Reverb on the lead is the sound of a remix,
  not of a performance.
- **lead-sovereign tuning** — Cash never bent his voice to fit a song; the song moved. In our
  terms: **choose the master key from the lead, and repitch the bed**, rather than the reverse.
  This inverts the current default (the bed is repitched to meet the lead only when the mode term
  says so, and the lead is never transposed because it is identity-stretched). Making it explicit
  is free, and it is the single cheapest change in this document.

### 1.6 William Shatner / Ben Folds, *Has Been* (2004)

**[primary]** Joe Jackson, who produced two tracks, on the record's brief: the aim was *"fun and
not completely cheesy, though when it is too cheesy, it's deliberately so."* Guest players and
writers include Ben Folds, Joe Jackson, Aimee Mann, Henry Rollins, Adrian Belew, Brad Paisley,
Steve Miller, Lemon Jelly.

The mechanic on *Common People* (a Pulp cover) is the same as Cash's, one notch further: **the
delivery is completely earnest and the bed is completely committed**, and the humour — if it is
there — lives in the gap between them, never in the production. The moment the bed gets an ironic
filter, the joke is explained and dies.

`bed_commit` again, plus one more: **never process the bed to signal that we know it is funny.**
That is a hard convention, because it is exactly the temptation a mashup tool creates.

### 1.7 Lobsterdust — throughput, not hit rate

**[primary]** *"90 % of the time they don't work… I'll usually try 20-30 songs before I lock in on
something."* And on tooling: *"be sure to use arrangement mode and not live mode."*

Two consequences, both already in the design: the batch metric is keeps **plus distinct cells
explored** (`inventive-pairing-math.md` §6), and the project model is a timeline, not a launcher
(`docs/arrangement-model.md` §1).

---

## 2. The flavor spec

```yaml
id: lattice
name: Lattice
one_line: Repetition as material — two records locked on a simple integer ratio, letting the
          arithmetic between them do the work a third record would otherwise do.

sources:
  pool: lounge / exotica / library, 1958-1972 (ping-pong stereo era)
  against: rap, post-punk, goth, industrial, 1977-2000
  new_material_wanted: [steve reich, brian eno, terry riley, philip glass, arthur russell]
  note: >
    The minimalists are technique references, not (yet) source material. None of Reich, Eno or
    Riley is in the 96-track corpus, so every claim about how they sound in a render is untested.

lock:
  family: simple            # {1:1, 2:1, 3:2, 4:3, 5:4, 7:4} and inverses
  tolerance_cents: 25       # measurement band, not taste
  musical_cents: 5          # below this we may *say* "3:2"
  drift: allowed            # only when drift_beats is declared; see below

contrast:
  dimensions: [band, energy, pulse, density, bright, wheel, stereo, asym]
  aggregation: geometric_mean_of_percentile_ranks
  appetite: 0.6             # favours the emptier cells; 0 = safest, 1 = wildest

salience:
  notable_floor: corpus_median   # max(rep_L, rep_B) below this is ALLOWED but labelled
  label_when_below: no_notable_part
  asym_dimension: true      # |rep_lead - rep_bed| rides as a contrast dim, not a gate
  external: cover_relation  # the strongest notability signal we have, and it is free

articulation:
  lead_floor: corpus_p25     # beat-synchronous onset energy; below this is ALLOWED but labelled
  label_when_below: low_articulation
  texture: perc_frac         # annotation only — timbre is not rhythm (see §2.1b)

ducking:
  enabled: true
  priority: [voice, groove, harmony]   # the competing part is ducked under the priority part
  quantise_to_clock: true  # duck events land on lattice points, so the pumping is the polyrhythm
  lookahead_ms: 5
  threshold_db: 6.0        # per-band level excess before a band is treated as masked
  report: max_reduction_db_per_band

wild:
  level: 0.35               # share of a batch spent on cells with no prior render
  oblique: true             # one card per batch, as a *label* on the promoted pair
  seed: project             # PRNG seeded from (project seed | sorted pair ids)

roles:
  template: [harmony, voice, groove]   # from Stolen Moments' credit structure
  required: [voice]
  rule: >
    A part is admitted by the role it fills, not by the song it is. Two parts may not fill the
    same role unless one is being substituted (see role_substitution).

build:
  entry: additive           # intervals 8, 8, 4, 4, 2, 2, 1 bars
  first_part_alone_bars: 4  # the listener must hear one thing before the second arrives
  section_bars: cycle       # section length from the drift cycle, not a fixed 28 s
  accumulate: 0             # k passes of cumulative doubling; 0 = off

master:
  tempo_source: lead        # the lead keeps native tempo
  key_source: lead          # lead-sovereign: the bed is repitched, never the voice
  lufs: -13.0
  true_peak_db: -1.0

stereo:
  default: as-is
  ping_pong_beds: channel_split   # take one channel as a clean mono source
  split_phase: true               # L and R of one ping-pong record as two parts that drift
  width: 1.0

gates:
  bed_window_ms: 16         # 16-beat windowed residual, not the 30 s global fit
  bed_drift_tolerance: true # played breaks are allowed; label the render
  key_mode_term: off        # W5: the mode detector is wrong 12/12; keep distance, drop the letter

notes: >
  This flavor is the only one that can produce a render where neither record is time-stretched:
  at a ratio, both play at native tempo and the arithmetic supplies the relationship.
```

### 2.1 Why `bed_window_ms: 16` and not the current 10 ms

`[measured]` Three residual definitions are in play and they disagree by up to 20× on the same
track:

| track | 30 s global fit | builder's `load_grid` | 16-beat window |
|---|---|---|---|
| thomas-peter | 540 ms | 99.42 ms | **8.19 ms** |
| rap-planetrock | 16.30 ms | 13.9 ms | **9.22 ms** |
| rap-cream | 16.38 ms | 13.7 ms | 15.87 ms |
| mottola-roman | 1780 ms | — | **14.19 ms** |

The builder's figure is the one the gate uses today. My windowed figure is a *proposal*, not a
correction: it needs to be validated against `load_grid` before anyone trusts it. But the
disagreement itself is the finding — a 10 ms gate on a measure that three implementations compute
to 8 ms, 99 ms and 540 ms is not a gate, it is a coin toss with a threshold attached. Pin the
definition first, then set the number.

### 2.1a Why `articulation`, `ducking` and `salience` are in the spec at all

Neither is a ranker dimension; both came from batch-4 verdicts as *build* requirements.

**Ducking** exists because slot 13 was rejected with an articulated cause: *"it might be that some
ducking would be needed so there isn't clashing sounds at the same time."* `[measured]` The
measurement agrees with the ear and names the band: 18.5 dB of gap at **40–80 Hz** between a 1960
electronic record with no low end (−23.4 dB) and a bass-heavy break (−4.9 dB). The clock
quantisation is what makes it this flavor's ducking rather than a generic compressor: at 3:2 the
duck events land on lattice points, so the pumping becomes part of the polyrhythm.

**Articulation** exists because of slot 17: *"Sometimes really smooth strings like that are hard
to find a groove to go with. Probably the more exotica style stuff can work better."* `[measured]`
The number that separates the two readings of that sentence is **beat-synchronous onset energy**:
every keeper sits at 0.479 or above, five of eight rejects below it, and the batch-4 keeper — a
sustained brass fanfare — scores 0.634 because the fanfare hits the grid. So the dimension is
rhythm, not timbre: `perc_frac` (Chacksfield is at corpus p5, 0.047) is carried as an annotation
because it is what he named, but it is not the dimension. The whole exotica pool scores well here
because it is staccato, which is why his instinct that "the more exotica style stuff can work
better" is a measurable statement about his own library — as a tendency of the pool, not a rule
about any one record. The floor below p25 is a warning label, never a filter.

**Salience** exists because of his sentence about notability, and because the floor is
asymmetrical — at least one part. The one measured signal that survived testing is bar-lag chroma
repetition asymmetry (keeps median 2.97 vs rejects 2.03), and the batch-4 keeper sits at the top of
the whole set. It is labelled a hypothesis in the design doc, and it is *not* a gate here: a pairing
with no notable part is rendered and labelled, never filtered.

### 2.2 Why `split_phase: true` is the cheapest genuinely-new thing here

W4 landed per-layer stereo as a tool (`build.py`, `stereo` ∈ {`as-is`, `mono`, `side`, `swap`,
`width`}, plus `channel` to take one channel of a stereo source). On a ping-pong-era record the two
channels are *different instruments*, so `channel: 0` and `channel: 1` are two lossless stems for
free.

Which means: **one ping-pong record can be its own Reich phase.** Take the left channel as part one
and the right channel as part two, give part two a `drift_beats`, and the two halves of a 1961
orchestra slide against each other. No separator model, no artefacts, no second record, no licence
question — the samples out are samples in. That is not in any mashup tool, and it is one clock
parameter away from working.

---

## 3. The candidate list

Thirteen pairings, none of them rendered before, all from the measured corpus. `[measured]` unless
noted. `bed:lead` is the ratio orientation `MashupSpec.bed_ratio` expects
(`bed_bpm = master_bpm × num/den`); see `inventive-pairing-math.md` §2.2 for the trap.

### Family A — lattice (both records at native tempo)

| # | lead | bed | ratio | error | wheel | ΔE | band ovl | bed w16 | tests |
|---|---|---|---|---|---|---|---|---|---|
| A1 | Gang Starr *Take It Personal* (94.59) | Esquivel *More* (141.80) | 3:2 | **1.00 ¢** | 4 | 4 | 0.41 | 14.06 ms | the flagship: clean 3:2, and Chris's favourite arranger |
| A2 | Mobb Deep *Shook Ones* (93.94) | Tony Mottola *Roman Guitar* (117.43) | 5:4 | **0.04 ¢** | 6 | 4 | **0.27** | 14.19 ms | maximum band contrast (p2 of the corpus) on a clean lattice |
| A3 | Sonic Youth *Kool Thing* (156.50) | Tony Mottola (117.43) | 3:4 | 0.76 ¢ | 5 | **8** | 0.55 | 14.19 ms | energy inversion at its extreme (ΔE 8 of 10) |
| A4 | Public Enemy *Rebel Without a Pause* (95.98) | Mancini *Peter Gunn* (120.08) | 5:4 | 1.47 ¢ | 4 | 3 | 0.47 | 12.81 ms | a TV theme as a bed, played straight (Cash mechanic) |
| A5 | Grandmaster Flash *The Message* (100.62) | Ray Conniff (176.71) | 7:4 | 6.20 ¢ | 5 | 1 | 0.36 | 10.49 ms | the harmonic seventh — the widest simple ratio we allow |
| A6 | Nitzer Ebb *Love Tear* (131.94) | Tom Dissevelt *Kid Baltan* (105.41) | 4:5 | 2.34 ¢ | 4 | 3 | 0.32 | 8.48 ms | 1960 electronic pop against 1988 EBM, 28 years apart, same idea |

### Family B — phase drift (one declared cycle inside the excerpt)

| # | part one | part two | detune | N (beats) | wheel | ΔE | tests |
|---|---|---|---|---|---|---|---|
| B1 | The Cure *A Forest* (161.83) | Enoch Light *Persuasive Percussion* (163.53) | 18.01 ¢ | **66.6** | 2 | 4 | one full sweep in ~25 s; the flagship drift |
| B2 | Tony Mottola (117.43) | Siouxsie *Cities in Dust* (120.32) | 28.51 ¢ | 28.5 | 5 | 8 | the rejected vocal **as an instrumental bed** — honours the reject instead of repeating it |
| B3 | Esquivel *More* (141.80) | JAMC *Head On* (139.11) | 36.30 ¢ | 36.3 | 2 | 5 | slow lounge under a fast bed; drift as the only thing joining them |

### Family C — loose clock (the three beds the 10 ms gate refuses)

| # | lead | bed | ratio | error | bed w16 | gate today | tests |
|---|---|---|---|---|---|---|---|
| C1 | Sugarhill *Rapper's Delight* (110.96) | Basil Kirchin *Silicon* (111.57) | 1:1 | 9.51 ¢ | 7.79 ms (lead 16.51) | refused | a played break as the *lead*, so its wander is the point |
| C2 | Afrika Bambaataa *Planet Rock* (126.88) | Dick Hyman (125.85) | 1:1 | 14.11 ¢ | 7.97 ms (lead 9.22) | refused | a drum machine that the global fit calls loose and the window calls tight |
| C3 | Wu-Tang *C.R.E.A.M.* (90.16) | Herb Alpert *Flea* (162.93) | 9:5 | 6.79 ¢ | 8.49 ms (lead 15.87) | refused | the loosest break we own, over the tightest bed in the pool |

### Family D — wildcard

| # | lead | bed | ratio | error | wheel | ΔE | tests |
|---|---|---|---|---|---|---|---|
| D1 | Immigrant Song (112.32) | Esquivel *More* (141.80) | 5:4 | 17.11 ¢ | 3 | 5 | a keeper *lead* on a never-tried bed: does the lead carry the keeper, or the bed? |

### 3.0 Two things batch 4 taught this list

**Notability is annotated, not filtered.** Every candidate has at least one part with a stated hook
or groove — A1's bed is Esquivel's most-quoted arrangement, A2's lead is the most recognisable loop
in rap, B1's bed is the record that named the era. That satisfies Chris's "at least one notable"
floor without turning it into a gate, and the two where the notable part is the *bed* (A1, B1) are
the interesting ones: `[measured]` the batch-4 keeper (014) had the highest repetition asymmetry in
the set, and in that render the notable part was the **lead**. Whether notable-bed works as well as
notable-lead is an open question this list will answer.

**Several of these are deliberately far apart on the wheel.** A2, A3 and A5 sit at wheel distance 5
or 6 — pairs the current ranker would not show. The lattice is the only thing locking them, which is
the hypothesis under test: if a clean 3:2 survives a wheel distance of 5, the key term should lose
weight. If they all fail on key, the wheel gains weight. Either answer is worth the render, and
neither is available from the current corpus.

**One thing this list cannot predict: "too similar".** Slot 15 was rejected on a similarity the
four available measures do not see (§2.9 of the design doc). No candidate below is screened for it,
because nothing in the tool can screen for it yet.

### 3.1 The one Chris already called

On seeing an early candidate he said *"it almost seemed like 'Tide is high' could fit in there
somehow."* That is a three-part weave, not a pairing, and it is now the worked example in
`docs/arrangement-model.md` §5: Cantaloop (bed, groove) + Tony Mottola (harmony) + Tide Is High
(voice). **Tide Is High is not in the corpus** — neither the Blondie nor the Paragons version — so
it needs fetching and measuring before it can be placed. Fetch request, with the fields the
placement needs:

| needed | why |
|---|---|
| refined BPM over the longest gapless run | to place it on the clock; both versions differ |
| beat grid (20 ms) → 16-beat windowed residual | it must survive the gate as a *lead* |
| Camelot + the raw chroma | because the mode term is off, and the chroma is what we trust |
| vocal stem (demucs `htdemucs --two-stems=vocals`) | it is a voice part |
| phrase onsets in the first 30 s | to place its entry on a lattice point |

Both versions matter: the Paragons original and Blondie's cover are the same song with different
vocal identities, and the ledger's one robust finding is that **vocal identity is what gets
rejected**, not the bed. Fetching both and rendering one of each is a two-for-one test of that
finding.

### 3.2 Render order

A1, A2, B1, C2 first. Those four answer, in order: does a clean 3:2 hold up; does maximum contrast
survive a lattice; is a declared drift audible as a process; and does the windowed gate rescue a
pairing the global gate refuses. Everything else is a variation on those four answers.

### 3.3 What would make this flavor wrong

- If A1–A6 all fail while 1:1 renders of the same pairs succeed, the lattice is a theory.
- If B1 cannot be distinguished from a 1:1 render with the same 18 ¢ error (the §4.4 A/B in the
  design doc), drift is decoration.
- If C1–C3 fail on the *music* rather than the mechanics, the loose-clock lane is empty and the
  three beds should stay excluded.
- If A2's band overlap of 0.27 is unlistenable, then p2 of the corpus is a boundary, not a target.
