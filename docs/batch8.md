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

The batch is reproducible from the repo: `bench/batch8.spec.json` holds the ten pairings and
`bench/batch8.py` renders, verifies and encodes them (`python bench/batch8.py <spec> [--only CODES]`).

## Set 1 — lounge and exotica leads over his beat beds

| slot | code | pairing | keys | wd | cents | master | loop | dur | seam | TP/LUFS | overlap |
|---|---|---|---|---|---|---|---|---|---|---|---|
| 49 | `GOLD-PLANES` | Asteroids Galaxy Tour – The Golden Age vs. M.I.A – Paper Planes | 7B/6A | 1↓ | 18.9 | 85.14 | 2bar/86.07, 4ms | 22.55 | −180, +7.45 | −1.00/−13.06 | 0.828 (62%) |
| 40 | `MOON-DISCO` | Artie Shaw – Moonglow vs. Mirwais – Disco Science | 6A/5A | 1↓ | 20.2 | 106.36 | 2bar/105.12, 4ms | 18.05 | −180, +1.43 | −1.32/−13.00 | 0.732 (25%) |
| 41 | `JIVE-MANAUS` | Cannonball Adderley – Jive Samba vs. Boozoo Bajou – Night Over Manaus | 6B/6A | 0 | 22.2 | 144.70 | 2bar/142.86, 4ms | 26.54 | −180, +0.31 | −1.00/−13.01 | 0.727 (23%) |
| 42 | `THOM-SIGHT` | Sonny Rollins – St. Thomas vs. Thievery Corp – Focus on Sight | 9B/8A | 1↓ | 26.0 | 104.56 | 4bar/106.14, 4ms | 25.25 | −180, +5.36 | −1.00/−13.01 | 0.815 (55%) |
| 43 | `SUN-FUNK` | B-Tribe – The Sun vs. Karl Denson – I Want The Funk | 7A/7A | 0 | 5.9 | 116.56 | 2bar/116.17, 4ms | 26.77 | −180, +0.56 | −1.00/−13.00 | 0.685 (14%) |

## Set 2 — records that are already recontextualisations, recontextualised again

| slot | code | pairing | keys | wd | cents | master | loop | dur | seam | TP/LUFS | overlap |
|---|---|---|---|---|---|---|---|---|---|---|---|
| 50 | `HULA-CARP` | Plastic Bertrand – Hula Hoop vs. John Holt – If I Were A Carpenter | 10B/9A | 1↓ | 4.0 | 154.72 | 4bar/152.92, 4ms | 26.37 | −180, +6.84 | −1.00/−13.06 | 0.937 (99.6%) |
| 45 | `BABY-TOOBAD` | Os Mutantes – Baby vs. Taj Mahal – Johnny Too Bad | 8B/9B | 1↑ | 1.2 | 144.97 | 4bar/144.87, 4ms | 26.49 | −180, +2.39 | −1.00/−13.10 | 0.883 (89%) |
| 46 | `LOVE-JOURNEY` | Polyphonic Spree – Love My Way vs. Avalanches – Little Journey | 10B/9A | 1↓ | 34.3 | 121.15 | 2bar/118.77, 4ms | 21.79 | −180, +9.18 | −1.00/−13.01 | 0.870 (83%) |
| 47 | `COMMON-BLANKETS` | William Shatner – Common People vs. Eels – Packing Blankets | 8B/7A | 1↓ | 1.6 | 172.46 | 2bar/172.30, 4ms | 22.27 | −180, +5.17 | −1.00/−13.01 | 0.779 (39%) |
| 48 | `BLIST-SANGUE` | Nouvelle Vague – Blister In The Sun vs. Secos & Molhados – Sangue Latino | 10B/10B | 0 | 74.6 | 139.87 | 2bar/133.97, 4ms | 22.31 | −180, +10.18 | −1.00/−13.00 | 0.831 (63%) |

All ten: 24-bit/44.1 kHz, bed lock gate passed, re-render byte-identical. The seam column is the
downbeat onset at the loop joint relative to the loop's own interior downbeats, so a positive
number means the joint lands harder than the bars around it. Every number here was re-measured on
the final renders; the earlier table was taken before the loop re-selection and the octave fold,
and several joints moved by more than 10 dB.

`click_db_max = −180 dB` is the metric's floor — *no excess sample step at any joint at all*, not
a measurement of −180. The untreated wrap on Paper Planes was −10.67 dB; tiling bought 15.9 dB.

## Placement — what the planner warned about, and what was done

`lead.excerpt_residual_ms` is how far the beats of the excerpt actually used sit from the lead's
own lattice. Above 20 ms the plan carries a placement warning. It is measured over the excerpt,
not the whole preview, so an intro that gets cut cannot make a well-placed entry look loose.

| code | excerpt | status |
|---|---|---|
| `HULA-CARP` | 10.64 | placed |
| `GOLD-PLANES` | 11.68 | placed |
| `LOVE-JOURNEY` | 7.08 | placed |
| `BLIST-SANGUE` | 11.94 | placed |
| `SUN-FUNK` | 16.23 | placed |
| `JIVE-MANAUS` | 17.97 | placed |
| `BABY-TOOBAD` | 18.92 | placed |
| `THOM-SIGHT` | 19.38 | placed |
| `MOON-DISCO` | 19.67 | placed, at an 18 s floor |
| `COMMON-BLANKETS` | 20.87 | warning: grid floor, not a window choice |

Two pairings were retired rather than shipped on a guess, and each was replaced with a lead whose
grid actually holds:

- `BAIA-PLANES` → `GOLD-PLANES`. Baia is rubato bossa organ: six bar-line windows over the preview,
  none better than 58.0 ms, and shortening the render to 16 s moved it to 62.1 ms — worse. The
  record's grid does not describe the record. The Golden Age places at 11.68 ms with 18.9 cents of
  tempo error, which is a better pairing on the numbers as well as on the ear.
- `FIVE-CARP` → `HULA-CARP`. Five Years is a solo acoustic take; eight windows all measured 37.4 ms
  or worse, and the planner's default 35.93 ms was the *best* available. Hula Hoop places at
  10.64 ms, sits 4.0 cents from the bed instead of 24.6, and measures 0.937 harmonic overlap —
  99.6th percentile of the pool, the highest in the batch.
- `MOON-DISCO` was placed at 25.0 ms by re-entering at a later bar line: 19.67 ms, under the 20 ms
  threshold, at the cost of 24.8 s → 18.05 s. The search now refuses any window that would leave
  less than 18 s (`min_lead_seconds`), because an earlier 12 s floor produced a placed but 13.5 s
  render — placement bought with truncation is not a fix.
- `COMMON-BLANKETS` is at its floor. Every window measures 20.6–22.3 ms; the best possible is
  20.59, which is not a different answer, it is the same answer. The grid is uniformly ~21 ms
  jittery at 172 BPM — 6% of a beat — and no re-entry changes it.

A re-render alone never improves placement. The renders are deterministic; identical inputs give
byte-identical output. Placement only moves when the window, the lead, or the floor changes, which
is why three of the four warnings were answered with those and not with a re-run.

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
- `HULA-CARP`'s seam downbeat sits 6.84 dB *above* its interior downbeats and `GOLD-PLANES`'s
  7.45 dB above: the loop point lands on a downbeat that is stronger than the surrounding bars,
  which is the opposite of the hole a badly cut loop leaves and is what the tiled-joint measurement
  is for.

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
  can sit perfectly on the grid and still drop its downbeat when tiled.
- **`djset analyze --all` runs the chord analyzer too**, and two previews in this pool cannot
  supply chords; that fails the CLI envelope and stops a batch that never asked for chords. Pin
  the analyzers: the root `analyze` command takes a repeatable `--analyzer tempo --analyzer key
  --analyzer energy`. `--analyzers` is the `library analyze` spelling and the root command rejects
  it — swallowed by a tolerant wrapper it becomes a silent no-op, and the batch then fails three
  stages later with "no beat grid" instead of naming the bad flag.
- **Clean a tiled bed's stem before tiling** (`docs/deboxing.md`): tiling first repeats the ghost
  of the voice at every loop point.
- **Encode the deliverable in the same step as the render.** The `.m4a` is what Chris listens to;
  a fresh WAV beside a stale `.m4a` shipped a half-speed THOM-SIGHT to his ears once. The driver
  now runs `afconvert` right after the WAV is verified, so a re-render cannot leave an encode
  behind.

## Disk

Batch 8's own intermediates (demucs stems, 74 MB; tiled loop WAVs, 114 MB) and 15 unreferenced
batch-6/7 intermediates (111 MB) were deleted, 299 MB total. The ten finals, their plans and the
playlist stay.

`~/Music/djset-mashups/stems/htdemucs` (413 MB, 7 Dec) was deleted in the same pass: nothing in the
batch-8 plan, the codes ledger or the taste ledger references it, and it is a per-stage dump of
records whose finals already exist. `~/Music/djset-mashups/stems` is 10 MB afterwards. The preview
cache's `.prune-hold.json` was deleted with it — the hold existed to keep previews alive while this
batch was still rendering, and a hold nobody lifts turns a disposable cache into a permanent
resident.
