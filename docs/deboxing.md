# De-boxing: removing what the first separation pass left behind

> **SUPERSEDED — the subtraction this page describes no longer ships.** `subtract_ghost` was
> A/B'd against `djset.surgery` and deleted: measured full-band it removed 0.22 dB of ghost
> against surgery's 1.10 dB, for the same damage to the bed, because its 300–5000 Hz band limit
> meant the vocal's fundamental and sibilance were never touched at all. The numbers and the
> reasoning are in `docs/surgery.md` §7. What survives from this page is the *measurement*
> (`band_bleed`, still band-limited for exactly the reason §1 gives) and the design lessons
> below — read them as why the measurement looks the way it does, not as a description of the
> engine. Beds are cleaned with `djset clean-bed` / `Layer.debox`, which is
> `run(..., ladder=wiener_only)` inside `djset/mashup/bedclean.py`.

"Boxy" is the ear's word for a bed that is carrying a ghost. The stem model removes most of a
vocal but leaves a filtered copy of it in the instrumental — measured across the corpus at a
median −16.9 dB re the instrumental's vocal band against a −29.5 dB chance floor, so on a
typical record about 14 % of the bed's vocal band is the removed voice coming back
(`docs/separation-refinement.md` §2). That residue is vocal-shaped mud sitting in the band the
next voice has to occupy, and it is what "boxy" sounds like.

The thing to remove is a **filtered copy of a stem we already hold**, so this is not a modelling
problem. It is classical adaptive noise cancelling (Widrow) with the vocal stem as the reference
channel rather than an estimate:

    H(f,t) = P_yx(f,t) / (P_xx(f,t) + lam)     ghost = H * vocal     bed -= strength * ghost

`djset/mashup/debox.py`. Four decisions carry the design, and each of them is a place where the
obvious version is worse.

## 1. Band-limit the fit to 300–5000 Hz

Fitting broadband reports far bigger numbers and they are not the voice. W8's first cut measured
87 % of the "bleed" sitting at 40–80 Hz — that is the rhythm section appearing in both stems, a
different artefact with a different fix. Only the vocal band makes the number mean *the voice is
still there*.

The corollary is the no-harm guarantee: every bin outside the band passes through bit-identical,
so a bass line and a hi-hat are provably unaffected rather than plausibly unaffected. Measured on
the three beds below, 40–300 Hz and 5–16 kHz move by **0.0001–0.0007 dB**.

## 2. Cap the removal at 80 % of the bed's own magnitude, per bin per frame

Spectral subtraction's failure mode is musical noise: isolated tones where an over-confident
estimate took too much (Berouti 1979). Bounding the removed magnitude at a fraction of the bed's
own keeps the gain bounded by the estimate, so there is nothing to sing.

## 3. The gain must be time-varying, and the smoother must be long

Two separate traps, both found by measuring rather than by reasoning.

**A single complex gain per bin is only a spectral filter.** It reproduces the vocal's *spectrum*,
so any signal with a similar spectrum fits just as well — including the same vocal shifted in
time, which is what the null test does. Measured on a synthetic bed with a planted 50 % ghost, the
one-gain version reported a **0.69 dB margin** over its own null: it could not tell a ghost from a
coincidence.

**A circular shift is not a null.** Rolling a signal multiplies every bin by exp(−j2πfτ), a per-bin
constant phase, so |H| is unchanged and the "chance" fit scores exactly what the real one does. The
planted ghost still read a **0.91 dB margin** against its own rolled self. A null that cannot fail
is worse than no null. The null used here is a **phase-randomised surrogate**: identical magnitude
spectrum and level in every frame, no phase relationship to the bed.

**The window has to be long, and clamped.** Averaging k frames of a random-phase product leaves a
random walk of magnitude |V|²/√k, so a 5-frame average left the null within 1.9 dB of a real
ghost. Measured margin against smoothing, on the synthetic case:

| smooth (frames) | 5 | 11 | 21 | 41 | 61 | 101 |
|---|---|---|---|---|---|---|
| margin (dB) | 2.17 | 3.99 | 5.59 | 6.54 | 6.52 | 6.49 |

41 frames (~0.95 s at 1024 hop) is the plateau and the default. A ghost is a filter and a filter is
slow, so the window costs nothing. The window is also clamped to a quarter of the frames and
forced odd: a window longer than the signal used to be silently skipped, and *skipping the
smoother is not "no smoothing"* — it is a one-degree-of-freedom projection that fits the bed
exactly and reports **0.0 dB of bleed for any input at all**.

## 4. Report selectivity, and do not trust it when the voice never stops

Selectivity is the share of removed energy landing in frames where the vocal is active, divided by
how often the voice is active at all. On Cantaloop it reads **0.000** — the ghost is stationary
because the vocal rides the whole track, so there is no gating information to have. That is an
honest zero, not a passing grade: the no-harm evidence on this material comes from the band-limit
and the energy budget instead.

## Measured on the three beds in use

`strength 1.0`, `smooth 81`, `cap 0.8`, per channel.

| bed | bleed before | after | removed | chance | margin before → after | bed band drop |
|---|---|---|---|---|---|---|
| `rap-cantaloop` | −13.48 | −18.54 | 5.06 dB | −18.36 | 4.88 → 1.97 | −0.292 dB |
| `rap-message` | −12.89 | −18.25 | 5.36 dB | −16.86 | 3.97 → 0.90 | −0.499 dB |
| `rap-gthang` | −15.69 | −20.41 | 4.72 dB | −20.99 | 5.30 → 2.53 | −0.181 dB |

Two things to read here. The **margin collapsing to the chance floor** is the signature of success:
after subtraction the bed is no more predictable from the vocal than a random surrogate is. The
**bed band drop** is the damage bound — 0.18–0.50 dB of total energy in the vocal band, which is
inaudible as a level change while the coherent vocal-shaped component is gone. Whether that is
audible as *less boxy* is a question for the ear, which is why both Tide variants stay alive.

## The other de-boxing levers, and why they did nothing here

**Complementary EQ at the overlap band.** The rule carves a band only by the amount the bed
exceeds the lead beyond 3 dB, capped at 6 dB — and only when the lead actually occupies the band.
The guard matters: on the Tide pair the bed is 7.3 dB louder at 5 kHz, which reads like a fight,
but the lead's 5 kHz sits 28 dB below its own peak. There is no vocal up there to unmask; the bed
is simply carrying cymbals the lead does not have, and carving would dull the hi-hat to fix a
conflict that does not exist. With the guard, **every band measures 0.00 dB of cut** on both Tide
pairings.

**Bass-band separation.** The bed is +35.0 dB at 40–120 Hz against Blondie's −7.7 dB: the lead has
no low end there at all, so nothing is colliding. The Cantaloop bass *is* the groove, and cutting
it would be the definition of harming wanted material. No carve.

**Stereo.** Cantaloop measures 0.965 L/R correlation (near mono), Blondie 0.670 (genuinely wide),
the Paragons 0.996 (mono). Widening a lead that is already 0.67 risks mono fold-down phase for no
measured gain, so the Tide renders preserve what is there. The stereo experiments live in the
Mottola family instead, where the record measures −0.02 and the channel split is a real separator.

## Using it

```python
from djset.mashup.debox import band_bleed, subtract_ghost

report = band_bleed(bed_mono, vocal_mono, sr)          # is there a ghost, and is it above chance?
clean, rep = subtract_ghost(bed_mono, vocal_mono, sr)  # strength, cap, band all defaulted
```

De-box the bed **before** stretching it, and report `removed_db` next to `bed_band_drop_db` — the
first is the benefit, the second is what it cost. A removal that drops the band by several dB is
not a de-box, it is a filter sweep.

## 5. The reference has to be loud enough to fit

A bleed number is a fit of the bed against the vocal stem. If that stem is silent — an
instrumental opening, a track with no singing — there is no ghost to find, and the estimator
returns whatever the noise does. Checked across the 41 cached stem sets, five sit below the
−30 dBFS reference floor (`djset.surgery.bleed.MIN_REFERENCE_DB`):

| stem | vocal RMS | vocal peak | active share | bed RMS |
|---|---|---|---|---|
| floyd-days | −84.2 dBFS | −63.9 | 1.000 | −24.5 |
| rap-shook | −77.8 dBFS | −41.8 | 1.000 | −12.1 |
| mulatu-yekermo | −68.0 dBFS | −36.8 | 0.262 | −16.5 |
| neworder-blue-monday | −43.9 dBFS | −16.1 | 0.067 | −14.9 |
| rap-rebirth | −30.4 dBFS | −9.8 | 0.853 | −16.8 |

The `active share` column is itself a warning: it reads 1.000 on the two silent stems, because
every 50 ms frame of a noise floor sits within 30 dB of the loudest frame of that same noise
floor. An activity gate cannot rescue a silent reference — it reports the whole stem as singing.
Only the level floor catches it.


W11 found these same four-in-corpus stems producing the **worst** bleed numbers in the corpus
(−8.3 to −15.6 dB) against a true range of −25.6 to −11.4 (median −17.3). Fitting silence is
not a small error: it looks like the most contaminated bed in the set, which is exactly
backwards. `band_bleed` now raises `SilentReferenceError` below the floor instead of returning a
number, so the artifact cannot be produced and then disowned — the same reason
`djset.surgery` refuses those stems rather than subtracting noise.

**What this changes in what was published:** nothing. Every de-box number this project has
quoted — the three in §3, the ones in `ROUND6.md`, and the A/B in `docs/surgery.md` §7 — was
measured against one of four references, all above the floor: `rap-cantaloop` (vocal RMS
−24.1 dBFS), `rap-message` (−23.9), `rap-gthang` (−23.0), `muppets-rainbow` (−25.3). The invalid
corpus rows live in W11's separation sweep and are already corrected at source in
`docs/separation-refinement.md` §2.

`mulatu-yekermo` is worth flagging separately because it is in this project's own line: it is
MUPP-BRK's lead (slot 38), and as a *lead* a quiet vocal stem is irrelevant — nothing is fitted
against it. It must not be used as a **reference** for a bleed measurement on that bed.