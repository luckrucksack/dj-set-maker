# Batch 8 — ten mashups from Chris's own collection

Two sets of five. Both sides of every pairing come from the 170 Apple previews of his Last.fm
history in `~/.local/share/djset/library/previews/`; nothing was fetched. Leads are the records,
beds are the same pool mined for a loop and tiled.

Audio is **not** in this repo. It lives in `~/Music/djset-mashups/out/batch8/` with
`batch8.m3u8`, one `<CODE>.plan.json` per render and `batch8.plan.json` for the batch. The driver
is `bench/batch8.py`; `codes.json` there carries slot and harmonic fields.

## The pairing rule

`wheel_distance` refuses; it does not rank (`docs/mashup-lineage.md` R2). Every pairing is
`wd ≤ 1` and `bpm_cents ≤ 74.6`, and **none is transposed** — the bed is stretched to the lead's
grid, nothing is pitch-shifted. `master_bpm` is the lead's own measured tempo.

Harmonic overlap (R5) is measured on the audio: histogram intersection of normalised pitch-class
distributions, not a key name. Pool null: median 0.805, p90 0.886, max 0.959, n=14,196.

## Set 1 — lounge and exotica leads over his beat beds

| slot | code | pairing | keys | wd | cents | master | loop | dur | seam | TP/LUFS | overlap |
|---|---|---|---|---|---|---|---|---|---|---|---|
| 39 | `BAIA-PLANES` | Walter Wanderley – Baia vs. M.I.A – Paper Planes | 6B/6A | 0 | 23.9 | 84.89 | 2bar/86.07, 4ms | 25.45 | −180, +0.66 | −1.00/−13.78 | 0.843 (70%) |
| 40 | `MOON-DISCO` | Artie Shaw – Moonglow vs. Mirwais – Disco Science | 6A/5A | 1↓ | 20.2 | 106.36 | 2bar/105.12, 4ms | 24.82 | −180, +0.65 | −1.47/−13.00 | 0.732 (25%) |
| 41 | `JIVE-MANAUS` | Cannonball Adderley – Jive Samba vs. Boozoo Bajou – Night Over Manaus | 6B/6A | 0 | 22.2 | 144.70 | 4bar/142.86, 4ms | 26.54 | −180, −0.05 | −1.00/−13.01 | 0.727 (23%) |
| 42 | `THOM-SIGHT` | Sonny Rollins – St. Thomas vs. Thievery Corp – Focus on Sight | 9B/8A | 1↓ | 26.0 | 104.56 | 4bar/106.14, 4ms | 25.25 | −180, +1.38 | −1.00/−13.00 | 0.815 (55%) |
| 43 | `SUN-FUNK` | B-Tribe – The Sun vs. Karl Denson – I Want The Funk | 7A/7A | 0 | 5.9 | 116.56 | 4bar/116.17, 4ms | 26.77 | −180, −0.51 | −1.00/−13.00 | 0.685 (14%) |

## Set 2 — records that are already recontextualisations, recontextualised again

| slot | code | pairing | keys | wd | cents | master | loop | dur | seam | TP/LUFS | overlap |
|---|---|---|---|---|---|---|---|---|---|---|---|
| 44 | `FIVE-CARP` | Seu Jorge – Five Years vs. John Holt – If I Were A Carpenter | 9A/9A | 0 | 24.6 | 155.10 | 2bar/152.92, 4ms | 26.30 | −180, −5.86 | −1.00/−13.01 | 0.825 (60%) |
| 45 | `BABY-TOOBAD` | Os Mutantes – Baby vs. Taj Mahal – Johnny Too Bad | 8B/9B | 1↑ | 1.2 | 144.97 | 4bar/144.87, 4ms | 26.49 | −180, +1.52 | −1.00/−13.03 | 0.883 (89%) |
| 46 | `LOVE-JOURNEY` | Polyphonic Spree – Love My Way vs. Avalanches – Little Journey | 10B/9A | 1↓ | 34.3 | 121.15 | 2bar/118.77, 4ms | 21.79 | −180, −3.96 | −1.00/−13.01 | 0.870 (83%) |
| 47 | `COMMON-BLANKETS` | William Shatner – Common People vs. Eels – Packing Blankets | 8B/7A | 1↓ | 1.6 | 172.46 | 2bar/172.30, 4ms | 26.44 | −180, +2.62 | −1.00/−13.03 | 0.779 (39%) |
| 48 | `BLIST-SANGUE` | Nouvelle Vague – Blister In The Sun vs. Secos & Molhados – Sangue Latino | 10B/10B | 0 | 74.6 | 139.87 | 4bar/133.97, 4ms | 22.31 | −180, −0.15 | −1.00/−13.00 | 0.831 (63%) |

All ten: 24-bit/44.1 kHz, bed lock gate passed, re-render byte-identical.

`click_db_max = −180 dB` is the metric's floor — *no excess sample step at any joint at all*, not
a measurement of −180. The untreated wrap on Paper Planes was −10.67 dB; tiling bought 15.9 dB.

## Placement — what the planner warned about, and what was done

`lead.excerpt_residual_ms` is how far the beats of the excerpt actually used sit from the lead's
own lattice. Above 20 ms the plan carries a placement warning. It is measured over the excerpt,
not the whole preview, so an intro that gets cut cannot make a well-placed entry look loose.

| code | whole-record | excerpt | status |
|---|---|---|---|
| `LOVE-JOURNEY` | — | 7.08 | placed |
| `BLIST-SANGUE` | — | 11.94 | placed |
| `SUN-FUNK` | — | 16.23 | placed |
| `JIVE-MANAUS` | — | 17.97 | placed |
| `BABY-TOOBAD` | — | 18.92 | placed |
| `THOM-SIGHT` | — | 19.38 | placed |
| `COMMON-BLANKETS` | 20.96 | 21.54 | warning: marginal |
| `MOON-DISCO` | 27.22 | 25.02 | warning: marginal |
| `FIVE-CARP` | 43.71 | 35.93 | warning: loose record |
| `BAIA-PLANES` | 65.63 | 58.96 | warning: loose record |

Four carried the warning. Re-entering the lead at a different bar line was tried and measured:
it moved BAIA 65.6→53.2 ms and FIVE-CARP 43.7→35.9 ms, but bought those milliseconds by moving
the entry toward the end of a 30 s preview, cutting a 25 s render to 11 s. Placement is not worth
truncation, so the search is opt-in (`search_lead_start`) and off. What is left is honest:

- `BAIA-PLANES` and `FIVE-CARP` sit on leads that do not hold a steady pulse. Baia is rubato bossa
  organ and Five Years is a solo acoustic take; the grid is the analyser's best fit to material
  that wanders, and no window on a 30 s preview fills a 25 s render and lands tighter. A shorter
  render is the only real fix and that is a musical trade for Chris to make, not one to take
  silently.
- `COMMON-BLANKETS` and `MOON-DISCO` are marginal at 21.5 and 25.0 ms — under a thirtieth of a
  beat at their tempos.

## What else the numbers do not say

- `BLIST-SANGUE` is stretched **74.6 cents** — three quarters of a semitone. That is the largest
  tempo lock in the batch and it is a real pitch change, past the one-semitone rule of thumb (R4).
  It is the pairing closest to the spine of his taste (Nouvelle Vague against Secos & Molhados), so
  it was kept; it should be heard knowing the stretch is there rather than discovered by ear.
- Three pairings sit below the pool's median harmonic overlap: `SUN-FUNK` 0.685 (14th),
  `JIVE-MANAUS` 0.727 (23rd), `MOON-DISCO` 0.732 (25th). Their best-rotation shift is a fifth —
  the classic symptom of a one-wheel-step key error, consistent with `key_confidence` being 0.50
  on all 170 previews. Every higher-overlap alternative at `wd ≤ 2` in the pool is a vocal song
  rather than a bed (Patsy Cline, Devo, Bill Perkins, Billie Holiday, Joe Strummer), so swapping
  would trade a measured harmonic gain for a structural failure. Kept and flagged.
- `FIVE-CARP`'s seam downbeat is 5.86 dB below its interior downbeats: the joint is silent but the
  beat dips at every loop point.

## Method traps worth keeping

- **A beat grid can be stored an octave off.** St. Thomas' grid came back at 209.12 BPM against a
  measured 104.56 — exactly one octave. Every grid beat became a rendered beat and the render
  covered half the musical time: 12.6 s instead of 25, vocal at half speed. Fold the grid to the
  analyser's own bpm before placing anything against it. Pinning `master_bpm` alone does not catch
  this, because the pin takes its number from the same doubled grid.
- **`seam_metrics` measures the tiled audio.** Fed the raw bed it reports the untreated source's
  joints, and the crossfade sweep then shows no effect at all — the sweep looks broken when the
  input was wrong. It cost a wrong −26.5 dB reading.
- **`measure()` on a mono fold-down of wide stereo reads ~4 dB low.** −17.83 LUFS became −13.82
  once the fold-down left the verification.
- **A loop must be chosen by measuring its tiled joints**, not by the tool's grid score: a window
  can sit perfectly on the grid and still drop its downbeat when tiled. FIVE-CARP went from
  −5.86 dB seam downbeat to −0.42 dB that way.
- **`djset analyze --all` runs the chord analyzer too**, and two previews in this pool cannot
  supply chords; that fails the CLI envelope and stops a batch that never asked for chords. Pin
  `--analyzers tempo,key,energy`.
- **Clean a tiled bed's stem before tiling** (`docs/deboxing.md`): tiling first repeats the ghost
  of the voice at every loop point.

## Disk

Batch 8's own intermediates (demucs stems, 74 MB; tiled loop WAVs, 114 MB) and 15 unreferenced
batch-6/7 intermediates (111 MB) were deleted, 299 MB total. The ten finals, their plans and the
playlist stay. `~/Music/djset-mashups/stems` is still 424 MB and was left alone: W4's build queue
depends on those separations.
