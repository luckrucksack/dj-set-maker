# Batch 8 — ten mashups from Chris's own collection

Two sets of five, both sides of every pairing sourced from the 170 Apple previews of his
Last.fm history that sit in `~/.local/share/djset/library/previews/`. Leads are the records; beds
are the same previews mined for a loop and tiled. Nothing was fetched for this batch: the pool
already held his bed-grade material.

Audio is **not** in this repo. It lives in `~/Music/djset-mashups/out/batch8/` with
`batch8.m3u8`, one `<CODE>.plan.json` per render, and `batch8.plan.json` for the batch. The
driver is `bench/batch8.py`; `codes.json` in that folder carries the slot and harmonic fields.

## What the pairing rule was

`wheel_distance` refuses; it does not rank (docs/mashup-lineage.md R2). Every pairing here is
`wd ≤ 1` and `bpm_cents ≤ 74.6`, and none is transposed: the bed is stretched to the lead's
measured grid and nothing is pitch-shifted. `master_bpm` is pinned to the lead's own
`period_s` rather than fitted — left to fit, the tempo search picked the double-time lattice on
St. Thomas (209 BPM against a measured 104.56) and rendered half length at twice speed.

Harmonic overlap (R5) is measured on the audio as histogram intersection of normalised pitch-class
distributions, not as a key name. Pool null: median 0.805, p90 0.886, max 0.959, n=14,196.

## Set 1 — lounge and exotica leads over his beat beds

| slot | code | pairing | keys | wd | cents | master | loop | seam | overlap |
|---|---|---|---|---|---|---|---|---|---|
| 39 | `BAIA-PLANES` | Walter Wanderley – Baia vs. M.I.A – Paper Planes | 6B/6A | 0 | 23.9 | 84.90 | 2bar @86.07, 4ms ×5 | −180 dB, +0.66 | 0.843 (70%) |
| 40 | `MOON-DISCO` | Artie Shaw – Moonglow vs. Mirwais – Disco Science | 6A/5A | 1↓ | 20.2 | 106.21 | 2bar @105.12, 4ms ×6 | −180, +0.65 | 0.732 (25%) |
| 41 | `JIVE-MANAUS` | Cannonball Adderley – Jive Samba vs. Boozoo Bajou – Night Over Manaus | 6B/6A | 0 | 22.2 | 144.70 | 4bar @142.86, 4ms ×5 | −180, −0.05 | 0.727 (23%) |
| 42 | `THOM-SIGHT` | Sonny Rollins – St. Thomas vs. Thievery Corp – Focus on Sight | 9B/8A | 1↓ | 26.0 | 104.56 | 4bar @106.14, 4ms ×3 | −180, +1.38 | 0.815 (55%) |
| 43 | `SUN-FUNK` | B-Tribe – The Sun vs. Karl Denson – I Want The Funk | 7A/7A | 0 | 5.9 | 116.56 | 4bar @116.17, 4ms ×4 | −180, −0.51 | 0.685 (14%) |

## Set 2 — records that are already recontextualisations, recontextualised again

| slot | code | pairing | keys | wd | cents | master | loop | seam | overlap |
|---|---|---|---|---|---|---|---|---|---|
| 44 | `FIVE-CARP` | Seu Jorge – Five Years vs. John Holt – If I Were A Carpenter | 9A/9A | 0 | 24.6 | 155.00 | 2bar @152.92, 4ms ×9 | −180, −5.86 | 0.825 (60%) |
| 45 | `BABY-TOOBAD` | Os Mutantes – Baby vs. Taj Mahal – Johnny Too Bad | 8B/9B | 1↑ | 1.2 | 144.97 | 4bar @144.87, 4ms ×5 | −180, +1.52 | 0.883 (89%) |
| 46 | `LOVE-JOURNEY` | Polyphonic Spree – Love My Way vs. Avalanches – Little Journey | 10B/9A | 1↓ | 34.3 | 121.15 | 2bar @118.77, 4ms ×7 | −180, −3.96 | 0.870 (83%) |
| 47 | `COMMON-BLANKETS` | William Shatner – Common People vs. Eels – Packing Blankets | 8B/7A | 1↓ | 1.6 | 172.46 | 2bar @172.30, 4ms ×10 | −180, +2.62 | 0.779 (39%) |
| 48 | `BLIST-SANGUE` | Nouvelle Vague – Blister In The Sun vs. Secos & Molhados – Sangue Latino | 10B/10B | 0 | 74.6 | 139.87 | 4bar @133.97, 4ms ×4 | −180, −0.15 | 0.831 (63%) |

All ten: **−13.00 to −13.07 LUFS, −1.00 to −1.49 dBTP, 24-bit/44.1 kHz**, bed lock gate passed,
re-render byte-identical (`deterministic: true`).

`click_db_max = −180 dB` is the metric's floor, meaning *no excess sample step at any joint at
all*. It is not a measurement of −180. The untreated wrap on Paper Planes was −10.67 dB, so the
tiling bought 15.9 dB there.

## What the numbers do not say

Three pairings sit below the pool's median harmonic overlap: `SUN-FUNK` (0.685, 14th),
`JIVE-MANAUS` (0.727, 23rd) and `MOON-DISCO` (0.732, 25th). For each, the best-rotation shift is
a fifth — the classic symptom of a one-wheel-step key-estimate error, consistent with the key
confidence being 0.50 on all 170 previews. Every higher-overlap alternative at `wd ≤ 2` in the
pool is a vocal song rather than a bed (Patsy Cline, Devo, Bill Perkins, Billie Holiday, Joe
Strummer), so swapping would trade a measured harmonic gain for a structural failure. They were
kept and flagged rather than silently improved.

`FIVE-CARP`'s seam downbeat is 5.86 dB below its interior downbeats — the joint is silent, but
the beat dips at every loop point. `THOM-SIGHT` is 12.6 s because St. Thomas's grid leaves little
room after the phrase offset. `BLIST-SANGUE` needs the largest stretch in the batch, 74.6 cents.

## Method traps worth keeping

- `seam_metrics` measures the **tiled** audio. Fed the raw bed it reports the untreated source's
  joints, and a crossfade sweep then shows no effect at all — the sweep looks broken when the
  input was wrong. It cost a wrong −26.5 dB reading before the input was fixed.
- `measure()` on a mono fold-down of wide stereo reads about 4 dB low. Verify loudness on the
  stereo file: −17.83 LUFS became −13.82 when the fold-down was removed from the verification.
- `djset analyze --all` also runs the chord analyzer, and two previews in this pool cannot supply
  chords. That fails the CLI envelope and stops a batch that never asked for chords; pin
  `--analyzers tempo,key,energy`.
- A tiled loop bed must be cleaned as a stem *before* tiling (`docs/deboxing.md`): tiling first
  repeats the ghost of the voice at every loop point.
