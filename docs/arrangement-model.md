# Arrangement model: a project format that holds N-source weaves

Part 4 of the W8 design. Read after `docs/inventive-pairing-math.md`.

Chris: *"That's going to be a thing we will be doing down the road: mixing more than two songs
together. Look at Party Ben and lobsterdust etc. they have many bits from songs woven into one.
The whole act of arranging parts is going to be very important. So make sure our DAW is ready for
that. Maybe look at AUM or other such DAWs we could ransack."*

**Design only. No product code.** The one hard constraint: `build_plan.json` is the seed and must
not break — 11 renders and 3 batches of history are stored in it, and the slot registry reads it.

---

## 1. What exists, and what it cannot say

`[measured]` The current plan record (`~/Music/djset-mashups/out/*/build_plan.json`) is a flat list.
Each entry has a `lead` object and a `bed` object with, per side: `label`, `role`, `fitted_bpm`,
`fit_residual_ms`, `ratio`, `cents`, `method`, `start_beat`, `start_s`, `highpass_hz`, `gain_db`,
`camelot`, `stem_lufs`, `stem_mid_lufs_300_4k`, `stereo`, `beat_ratio`, `target_bpm` — plus
render-level `master_bpm`, `lufs`, `true_peak_db`, `checksum`, `deterministic`, `phrase_collision`.

That is already a *part* record with a transform on it. The format is 80 % right. What it cannot
say:

| missing | consequence today |
|---|---|
| more than two parts | a weave is impossible; every render is lead + bed |
| more than one clock | `master_bpm` is one number, so parts cannot sit on different rates |
| a part that enters late or leaves early | both parts span the whole render; `start_beat` is an offset within the loop, not an arrangement |
| a part that is a *fragment* | a part is always the whole preview from its start point |
| what a part is *for* | `role` is `vocal` / `instrumental`, which is a stem type, not an arrangement role |
| alternates | to A/B a part you re-render the project and lose the comparison |

Those six gaps are exactly the six things a weaver needs, and five of them are one schema change
away.

---

## 2. Three DAW ideas worth ransacking

### 2.1 REAPER — the item owns its own timebase  *(take this one)*

REAPER's model: a **media item** sits on a track and carries its own properties — its own stretch
markers (multiple, per item), its own take stack (alternates, switchable without touching the
arrangement), its own item FX, its own fades and loop source. Tracks are just lanes; the *item* is
where the state lives. And `region render matrix` + `subprojects` let a project be rendered
piecewise and recombined deterministically.

**Why it matters here:** our parts already carry per-part transforms (gain, highpass, stretch
method, stereo mode, start beat). That is the item model, arrived at independently. What REAPER
adds is the part we lack:

- **take stacks** — the A/B problem. Chris's whole verdict workflow is "render A, render B, listen
  twice". A take stack puts both takes in one project and switches between them, so an A/B is a
  flag, not a second render directory. `[practice]`
- **per-item stretch markers** — a part can be locally time-warped instead of globally resampled.
  That is how you fix one bad bar without touching the other 27 seconds.
- **item FX before track FX** — our `highpass_hz` is already item-level, and it should stay there.

**Not worth taking:** REAPER's track/folder hierarchy. We have no mixing desk; we have parts.

### 2.2 AUM — the routing graph *is* the project  *(take the idea, not the app)*

**[primary]** AUM's own description: *"unlimited channels, inserts and sends (pre and post fader),
internal busses, a matrix mixer… route anything to anywhere"*, per-node *"latency compensation with
manual TimeOffset"*, a shared *"transport clock"*, mid/side nodes, and a file player that can
*"sync and loop"*.

**Why it matters:** AUM is not a timeline, it is a **patch bay**, and the patch bay is the project
file. A three-part weave is not three tracks, it is a *graph*: two sources into a bus, the bus into
the master with the voice sidechained against it. The moment a render has a send, a track list
cannot express it and a graph can.

**The one detail worth stealing outright:** `TimeOffset` — an explicit, per-node latency offset.
Our equivalent is `start_beat`, and it is the single most load-bearing number in every render
(`[measured]` keeper 001's bed starts at beat 2.0, its lead at beat 3.0). Making it a first-class,
auditable per-part value with a stated resolution is a direct lift.

**The idea to leave behind:** AUM is real-time and live. We render offline, deterministically. Take
the graph, not the transport.

### 2.3 Ableton — clips and scenes, for auditioning only  *(take one half)*

Ableton's Session View: a **clip** is a loop with warp markers and launch settings; a **scene** is a
row of clips that launch together; **follow actions** chain them. The Arrangement View is the
linear timeline.

**The half worth taking:** the **scene** as a *batch* concept. A batch of candidate pairings is
exactly a row of alternates sharing one clock: launch the row, hear ten in sequence, mark them.
That is the audition surface, and it costs nothing to model as `batch: {id, clock, parts[], variants[]}`.

**The half to refuse:** Lobsterdust, on the tool he actually uses: *"be sure to use arrangement mode
and not live mode."* **[primary]** The production surface must be a timeline of parts, not a
launcher. A launcher invites loop-stacking; the records that need arranging (his *Staying Alive* ×
*Hot in Herre* example: *"the original structure of 'Staying Alive' did not fit 'Hott In Here', it
took many many experimenting and edits"*) need **form**, which is a timeline property.

### 2.4 Bitwig — modulation as a first-class object  *(watch, don't take yet)*

Bitwig makes modulators (LFOs, envelopes, random) routable to almost any parameter, and its Grid is
a modular audio environment. The transferable idea is narrow but real: **a slow modulation over 32
bars is a musical gesture**, and in our world a `drift_beats` is exactly that — a modulator on a
part's clock. If drift ships, it should ship as the first modulator, not as a special case in
`build.py`.

---

## 3. The format

Two files, one project. `weave.json` is the arrangement; `build_plan.json` stays the render record.

### 3.1 Clock graph

The single `master_bpm` becomes a **reference clock plus a relation per part**:

```json
"clock": {
  "reference_bpm": 115.93,
  "tolerance_cents": 25,
  "parts": {
    "groove":  {"ratio": [1, 1], "drift_beats": null},
    "harmony": {"ratio": [1, 1], "drift_beats": 64},
    "voice":   {"ratio": [6, 5], "drift_beats": null}
  }
}
```

`ratio` is `[num, den]` with `part_bpm = reference_bpm × num / den` — **bed:lead orientation**,
the same convention `MashupSpec.bed_ratio` already uses (`build.py:655`). This must be written down
in the schema, because `djset/core/ratio.py` reports the inverse (§2.2 of the design doc).

`drift_beats: N` means "this part's clock is detuned by `1200/N` cents so the pair sweeps one full
phase cycle per N reference beats". A part with `drift_beats` set is a *modulated* clock, which is
the Bitwig idea in one field.

### 3.2 Parts

```json
"parts": [
  {"id": "groove", "role": "groove",
   "source": {"recording": "rap-cantaloop", "asset": "…wav", "stem": "no_vocals"},
   "fragment": {"in_bar": 4, "bars": 8, "loop": true},
   "transform": {"gain_db": -2.4, "highpass_hz": 60, "lowpass_hz": null,
                 "method": "phase_vocoder", "stereo": "channel", "channel": 0,
                 "width": 1.0, "reverse": false},
   "entry": {"bar": 0, "beat": 0},
   "exit":  {"bar": 16, "beat": 0, "fade_out_ms": 500},
   "take": 0}
]
```

Field by field, and why each exists:

| field | why | from |
|---|---|---|
| `role` | `harmony` / `voice` / `groove` / `texture` / `hook`. The admission rule is the role, not the song (see §5.1) | *Stolen Moments* credit structure |
| `fragment` | a part is a *window* into a source, loopable. Today a part is always "from start_beat to the end" | REAPER item loop source |
| `entry` / `exit` | a part may arrive late and leave early. Today both span everything, which is why every render is a simultaneous overlay | Reich additive process; *Stolen Moments* call-and-response |
| `take` | the A/B alternate index. Same arrangement, different take, no re-render of the project | REAPER take stack |
| `stereo` + `channel` | per-layer stereo is already a tool (W4); `channel` turns one ping-pong record into two clean sources | W4, `build.py:212` |
| `transform.method` | `identity` / `phase_vocoder` / `repitch` / `drift` | existing |

### 3.3 Backward compatibility, exactly

The rule that keeps 14 stored plans readable:

1. `parts[]` is **additive**. If absent, a reader lifts `lead` and `bed` into two parts with
   `role: voice` and `role: instrumental`, `fragment: null`, `entry: {bar: 0}`, `take: 0`.
2. `master_bpm` is retained as the reference clock. If `clock` is absent,
   `clock.reference_bpm = master_bpm` and every part gets `ratio: [1, 1]`.
3. `lead` and `bed` are **still written** for two-part renders, so every existing reader keeps
   working. A three-part render writes `parts[]` and a `lead`/`bed` pair naming the primary voice
   and the primary bed, so the slot registry and the human-readable name keep working.
4. Nothing is renamed. No key changes meaning.

That is a superset, not a migration. The test is: read all 14 stored plans with the new reader and
re-render one of them; the checksum must match the stored `checksum`.

### 3.4 What a batch adds

```json
"batch": {"id": "lattice-01", "seed": "…", "cells": [{"lock": 2, "surprise": 1, "card": "…"}],
          "variants": [{"take": 0, "label": "A"}, {"take": 1, "label": "B"}]}
```

The batch is the audition surface (Ableton scene) and the ledger's unit of evidence. `cells` is
what makes a batch reproducible and what lets §6 of the design doc measure "cells explored".

---

## 4. What changes in the pairing math at N ≥ 3

A pair is a special case of a set. Three things genuinely change, and one of them is new
mathematics worth having.

### 4.1 The lattice must close — cycle consistency

At N parts, ratios are assigned per part against the reference clock, so a three-part weave implies
a pairwise ratio between *every* pair. Those implied ratios must be consistent, or the parts cannot
all be in tune with each other at once.

**The condition.** Write each part's rate as a real number `r_i`, and each ratio as `log2(r_i/r_j)`.
For any cycle in the part graph, the signed sum of `log2` ratios must be an integer number of
octaves:

```
Σ over a cycle  log2(r_i / r_j)  ∈  ℤ
```

Integer, not zero, because a 2:1 anywhere is free — an octave is not a mismatch, it is a doubling.

Worked example. Three parts, A:B = 3:2, B:C = 4:3. Then A:C is forced to 3:2 × 4:3 = 2:1 — an
octave, free. The triple is feasible. Now suppose the music wants A:C at 5:4 (1.25) instead. The
cycle closes at 2/1.25 = 1.6, `log2(1.6) = 0.678` octaves = 813 ¢ of inconsistency. The triple is
**infeasible as a lock**, and no amount of per-pair tolerance fixes it: one of the three
relationships has to give.

This is a real constraint, it is cheap to check (one pass over a cycle basis), and it does not
exist in any mashup tool because no mashup tool has ever had three clocks.

**How to resolve an inconsistent cycle:** distribute the residual by weighted least squares over
the cycle — the same thing a tuning system does — and report the residual per part in the plan, in
cents, so the render can say "harmony is 4 ¢ out because the cycle could not close".

### 4.2 A triple can be a chord

`[inference]`, but it is arithmetic, not metaphor: three rates in the ratio **4:5:6** are a major
triad (5/4, 6/5, 3/2), and **10:12:15** are a minor triad. So a three-part weave can be *tuned as a
chord*, and the phase relationships between the parts then behave the way harmonic partials do:
they beat at rates set by the ratio, they lock at simple ratios, they pull apart at complex ones.

That is the generalisation of Reich's integer ratios to N parts, and it gives the clock graph a
reason to exist. It also gives a new dial that is legible to a musician: `tempo_chord: major |
minor | sus | none`. Chris is a working DJ; "the three records are tuned as a minor triad" is a
sentence he can act on, where "the cycle residual is 813 cents" is not.

Honest limit: at 4:5:6 the parts are 25 %, 20 % and 50 % apart in tempo. That is a *large* musical
distance and most material will not survive it. The chord is a design idea for deliberate,
minimalist, ostinato-based material — which is exactly what this flavor is for.

### 4.3 Contrast becomes coverage, and surprise becomes set-level

At N = 2, contrast is a distance between two records. At N ≥ 3 it is a **coverage** problem: three
parts that are all maximally distant from each other are usually three parts doing the same job.

```
COVERAGE(S) = |∪ roles covered| / |roles required|
PENALTY(S)  = 1 / (1 + #{pairs in S sharing a role})
```

So the objective for a set `S` is

```
score(S) = LOCK_feasible(S) × (1 + SURPRISE(S)) × (1 + WILD) × COVERAGE(S) × PENALTY(S)
```

`LOCK_feasible` is binary — §4.1 either closes or it does not. `SURPRISE(S)` is the joint tail count
of §2.4 computed on the *set*: how many other sets in the corpus are at least as extreme on every
axis. With 96 tracks that is `C(96,3) = 142,880` sets, so the count is still cheap.

### 4.4 The search space, honestly

`C(96,3) = 142,880` triples, of which the ones whose cycle closes within 25 ¢ are a small minority
(§4.1's condition is restrictive at 3 parts). Exhaustive scoring is possible at N = 3 and not at
N = 5 (`C(96,5) = 61,124,064`).

**Do not** rank triples by the sum of their pairwise scores: a pair can be excellent and redundant
in a triple, which is precisely the failure §4.3 measures. Beam search instead:

1. Seed the beam with pairs whose `LOCK_feasible` holds and whose COVERAGE is 1 of 3.
2. Expand each with parts that add an uncovered role **and** keep the cycle closed.
3. Rank by `score(S)`; keep the top 200.

That is a few seconds of arithmetic and it produces weaves, not pairs.

### 4.5 Wildcards at N

One wildcard per **weave**, not per pair. A three-part weave already contains three pairwise
surprises; spending a wildcard on a pair inside it is double-counting. The wildcard at N ≥ 3
promotes the *set* into an empty cell of the (coverage × surprise) plane — which is a different
plane from the 2-part one, so the cells must be counted separately or the quota will always be
"full" in the 3-part plane.

---

## 5. The worked example: the weave Chris called

Chris, on an early candidate: *"it almost seemed like 'Tide is high' could fit in there somehow."*

That is a three-part weave, and it is the right one to design against because it is his idea, not
mine.

| role | part | measured | key |
|---|---|---|---|
| groove | Us3 *Cantaloop* — `rap-cantaloop`, `no_vocals` | 115.93 BPM, grid 7.93 ms | 9A |
| harmony | Tony Mottola *Roman Guitar* — `mottola-roman` | 117.43 BPM, grid 14.19 ms | 9A |
| voice | Blondie **or** The Paragons, *The Tide Is High* | **not in the corpus — must be fetched and measured** | — |

`[measured]` Cantaloop and Mottola are **1:1 at 22.3 ¢** and **wheel distance 0** — the same key,
not adjacent. And this pair already exists as a render: batch 4 slot `11-mottola-vs-cantaloop`
puts Mottola as the lead (`full`) over Cantaloop as the bed (`no_vocals`).

**That makes the weave a migration, not a new project.** The stored two-part plan is a valid
projection of the three-part weave: Mottola stops being *the lead* and becomes *the harmony part*
(a fragment, not the full 30 s), Cantaloop keeps the groove role, and the new voice is added above
them. The test of the format is that the existing plan lifts into `parts[]` unchanged (§3.3), and
the new part is one more entry — which is exactly the check that the schema is a superset and not a
rewrite.

The third part's ratio is decided by measurement, not by taste, and the two candidates for it
differ:

- if *Tide Is High* measures **~96.6 BPM**, it is `6:5` against Cantaloop (a minor third — a minor
  triad with the fifth 3:2) and the cycle closes cleanly;
- if it measures **~86.9 BPM**, it is `4:3` against Cantaloop (a fourth), and the cycle closes at
  4:3 × 3:4 = 1 with Mottola;
- if it measures something else, the triple is infeasible and the honest answer is to change one
  part, not to bend the tolerance.

That is the whole method in one example: **measure, then let the arithmetic pick the chord, then
arrange inside it.** The Blondie/Paragons choice is the ledger's one robust finding — vocal
identity is what gets rejected — so fetching both and rendering one of each is a two-for-one test.

Arrangement inside the chord, following §2.1 and §1.1 of the flavor:

| bar | event |
|---|---|
| 1–4 | groove alone, 8-bar loop from bar 4 of the source (the break, not the intro) |
| 5 | harmony enters on a lattice point; Mottola's channel-0 only (ping-pong split, free separation) |
| 9 | voice enters; groove drops 3 dB (the *Stolen Moments* response role: the bed answers, it does not compete) |
| 13 | harmony leaves for 4 bars; the voice is alone against the groove — the Cash convention, the voice unaccompanied |
| 17 | harmony re-enters; drift on the harmony part (`drift_beats: 64`) so the last third phase-slides |
| 21–24 | everything out but the voice tail |

That is a 24-bar structure with three entries, one exit, one re-entry and one modulation — none of
which the current format can express, and all of which are fields in §3.

---

## 6. Build order and cost

| # | item | cost | why first |
|---|---|---|---|
| 1 | `parts[]` schema + reader that lifts 2-part plans | a day | unblocks everything, breaks nothing, testable by re-rendering a stored plan to its stored checksum |
| 2 | `entry` / `exit` / `fragment` | 2 days | turns overlays into arrangements; the single biggest audible change |
| 3 | `clock.parts[].ratio` (replaces the one `master_bpm`) | 3 days | needed for both the lattice render and the 3-way weave; also delivers W4's "lead-side halving" as a special case |
| 4 | take stacks | 2 days | makes A/B a flag; halves the cost of every future verdict |
| 5 | cycle-consistency checker + tempo chords | 3 days | the new math; small, self-contained, fully testable |
| 6 | beam search for N = 3 | a week | only after 1–5 |

**Item 3 is the keystone.** W4's `docs/candidate-lane-half-time.md` names "a lead-side halving" as
the highest-leverage missing capability — it unblocks four parked tracks. A lead-side halving is
just `clock.parts[lead].ratio = [1, 2]`. The clock graph is the general form of that fix, so it
should be built once, as the general form, rather than as a special case that will be rewritten.

## 7. What I did not verify

- **I did not listen to any of these records.** Every claim about a *technique* is sourced
  [primary] or labelled [practice]/[inference]; every claim about a *number* is [measured].
- **REAPER, Ableton and Bitwig specifics** are [practice] — I described their documented models
  (items/takes, clips/scenes, modulators) from knowledge, not from a fetched manual this session.
  AUM is [primary]: quoted from its own App Store description.
- **The `Cantaloop` × `Mottola` pair** — I said above that batch 4 rendered it. Check the stored
  plan before treating it as new; if it exists, the weave is still new but the pair is not.
- **Tide Is High's tempo** — deliberately unstated. Two conditional ratios are given instead, which
  is the honest form: the measurement decides the chord.
