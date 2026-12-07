# Candidate lane: half-time boom-bap over slow lounge

Handoff for W8. Every number here is measured from the `.wav` asset of record via
`v_canonical_asset`; none is recalled. Written 2026-12-07 after the candidates DB
dedupe (see "Database note" at the end).

## What was proposed

That Bennett, Cameron and Thomas — measured at 76–88 BPM — open a half-time boom-bap
bed lane nobody has tried, and that Light (163.53 measured, ~81.8 true) and Esquivel
"More" (141.80 measured, ~70.9 true) belong in it.

The tempo readings are right. The lane is real. It is also much narrower than the
brief implies, and the reason is not tempo — it is the beat grid.

## The measured pool

| track | measured BPM | true tempo | key | grid RMS | as a bed |
|---|---|---|---|---|---|
| Thomas, Peter | 76.01 | 76.01 | 3B | 99.42 ms | fails |
| Cameron, John | 79.32 | 79.32 | 6A | 12.40 ms | fails (closest) |
| Light "Persuasive" | 163.53 | 81.76 (half) | 6B | 14.05 ms | fails |
| Bennett, Brian | 88.36 | 88.36 | 6A | 61.35 ms | fails |
| Esquivel "More" | 141.80 | 70.90 (half) | 6A | 13.31 ms | fails |

Rap beds available, measured, with their grid residual:

| bed | BPM | key | grid RMS | as a bed |
|---|---|---|---|---|
| cream | 90.16 | 2B | 13.7 ms | fails |
| shook | 93.94 | 3A | ~8 ms | passes |
| gthang | 94.59 | 10A | 9.9 ms | passes |
| massappeal | 95.98 | 3B | passes | passes |
| rebirth | 98.23 | 11B | 8.9 ms | passes |
| message | 100.62 | 12A | passes | passes |
| jump | 106.92 | 9A | 6.8 ms | passes |
| rappers-delight | 110.96 | 12B | 13.6 ms | fails |
| cantaloop | 115.93 | 9A | passes | passes |
| planetrock | 126.88 | 6A | 13.9 ms | fails |

## Renderable today: two pairings, both on Bennett

| lead | bed | bed move | key | gate |
|---|---|---|---|---|
| bennett-brian | rap-shook | +106.1 ¢ | 6A → 3A | clear |
| bennett-brian | rap-gthang | +117.9 ¢ | 6A → 10A | clear |

Both sit inside the ~8 % bed limit (6.3 % and 6.9 %). Neither key is adjacent on the
Camelot wheel, so both are key-clash candidates — worth rendering as experiments, not
as the lane's flagship.

**Bennett × cream** is the pairing the tempo wants most (+35.1 ¢, 6A → 2B) and it is
blocked by cream's own grid at 13.7 ms. It is the cleanest example of a pairing that
is musically right and mechanically refused.

## Blocked, with reasons

- **Cameron (79.32), Thomas (76.01), Light (81.76), Esquivel "More" (70.90)** — no rap
  bed in the pool lies within ±8 % of any of them. The nearest bed to Cameron is cream
  at +222 ¢; to Thomas, cream at +275 ¢.
- **None of the five can serve as a bed instead.** A bed is resampled, so it must hold
  a constant grid within 10 ms. All five fail: 12.40–99.42 ms. Cameron at 12.40 ms is
  close enough to be worth a second look at the grid fitter, but it is not passing.

So the lane cannot currently be entered from either direction for four of the five
tracks: they are too slow to sit over the beds we own, and too loose to be beds
themselves.

## What would open it

1. **Source 2–3 rap beds at 76–84 BPM.** That is the whole gap. The pool jumps from
   90.16 down to nothing; a single boom-bap record in the low 80s would put Cameron
   and Light in range and Thomas within one modest bed move.
2. **A lead-side halving.** Light and Esquivel "More" are measured at double their true
   tempo, and the builder can only resample the bed. With a lead-side halve, Light at
   81.76 and Esquivel at 70.90 become ordinary leads against the existing pool. This is
   the same missing capability that parked Sandy Nelson (252.64 measured vs 182.43
   attributed) and Lyman "Taboo" (77.10 vs 125.00).
3. **A half-time pairing rule**, which is a musical decision rather than a mechanical
   one: a bed at 88 BPM already *feels* like 44. Nothing in the builder needs to change
   for that, but it should be a deliberate, labelled choice rather than an accident of
   the tempo match.

Of these, (2) is the highest-leverage: it unblocks four tracks at once, and the same
code path serves two older parked pairings.

## Database note — one asset per song

Every track in the candidates DB was stored twice, as `.m4a` and `.wav`, under two
separate recordings (192 recordings, 192 assets, 96 songs). The builder was never
affected because `load_grid` pins to `%/{label}.wav`, but any query without an
extension filter double-counted songs and could read either encode's tempo.

Fixed additively on 2026-12-07:

- 96 `recording_relation` rows, `kind='same_master'`, `musical_change=0`, each carrying
  the measured correlation as evidence.
- 96 `attribute` rows, `name='superseded_by_recording'`, on the m4a recording, pointing
  at its wav sibling.
- A `v_canonical_asset` view that resolves every song to exactly one authoritative
  asset.

**Query the view, not the raw tables.** `SELECT * FROM v_canonical_asset` returns 96
rows with `path`, `title`, `bpm` and `camelot` already resolved to the asset of record.

The evidence is direct, not inferred from filenames: both encodes were decoded to mono
22.05 kHz and correlated at zero lag, giving r ≥ 0.99999872 across all 96 pairs with a
duration delta of 0.0 ms. The two files are the same audio in different containers —
which is also why the tempo estimator disagreed between them (it is picking half or
double on the same 30-second clip; `suicide-ghost-rider` differs by exactly −1201 ¢, a
clean octave).
