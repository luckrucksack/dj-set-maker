# The loop source: what the builder consumes, and the three ways a loop goes wrong

A `bed:=loop` render replaces a whole record with 2–4 bars cut from one. This is the interface
between whatever produces the loop (W10) and the builder that renders it. Slot 24 is the first
one built by hand; everything below was learned making it, mostly by getting it wrong first.

## What the builder needs

```
source            recording id the cut came from
start_beat        beat index in the source's stored grid
n_beats           8 or 16 (2 or 4 bars)
tempo_bpm         the loop's own tempo, fitted (see rule 1)
loop_seconds      n_beats * 60 / tempo_bpm
path              a WAV already tiled to the render length
beats             a grid for that WAV, generated at tempo_bpm from 0
```

The tiling and the grid have to agree exactly. If the grid says 94.59 BPM and the audio is
93.75, the lead will drift against the bed by a beat every 100 seconds — slow enough to pass a
casual listen and fail a long one.

## Rule 1: fit the period, never take the median of the gaps

The stored beat grid is quantised to 20 ms. At 94.59 BPM the true period is 0.6343 s, so the
quantised gaps alternate 0.62 / 0.64 and `median(diff(beats))` returns **0.64** — 93.75 BPM.

A loop cut to 8 × 0.64 = 5.12 s instead of 8 × 0.6343 = 5.0747 s is 0.9 % long. Tiled, it runs
progressively behind the lead: 46 ms late by the second repeat, 320 ms by the seventh. That is
audible as a bed that sags.

Use a least-squares slope over every beat (`polyfit(arange, beats, 1)[0]`), which recovers
94.59 to three decimals.

## Rule 2: a hard join clicks, and you can measure it

Cutting at a beat boundary is not the same as being loopable. The waveform either side of the
cut does not continue, so concatenation steps discontinuously. Measured on the G Thang cut:

| | sample step |
|---|---|
| audio itself, p50 | 0.0207 |
| audio itself, p99 | 0.1569 |
| across a hard join | **0.5569** |

3.5× the 99th percentile: a tick on every repeat, at 5 s intervals, under a lead.

The fix keeps the tempo exact. Cut `hop + xfade` samples where `hop` is the exact musical
length, place tiles one `hop` apart, and overlap-add the extra `xfade` (4 ms) as a linear
crossfade. Because the *period* is `hop`, nothing is shortened and the tempo is untouched; the
crossfade costs only the 4 ms of pre-roll. After the fix the join step is 0.0140 — below the
median step of the audio itself.

Shortening the loop to make room for a crossfade would be the obvious alternative and it is
wrong: it shifts the tempo by `xfade / hop` on every repeat.

## Rule 3: the loop's gate reading is not evidence

The builder's bed gate measures a bed's grid against a constant tempo. A generated grid reads
**0.0 ms** because it was generated — the gate is measuring my arithmetic, not the record.
Slot 24's plan says `passed: true, residual_ms: 0.0` and that number means nothing.

The honest number is the **source record's** residual over the beats the loop came from:
G Thang measures 9.9 ms over its stored grid, just inside the 10 ms gate. A loop inherits its
source's timing whether or not the synthetic grid hides it, so a loop source should carry the
source residual forward and the plan should report that.

## How the cut was chosen

Every bar-aligned start, at 2 and 4 bars: 18 candidates on G Thang. Scored on four measured
terms.

| term | weight | what it measures | why |
|---|---|---|---|
| `seam` | 0.35 | cosine between the first bar's onset envelope and the last bar's | the end already sounds like the beginning, so the join is inaudible |
| `onset` | 0.30 | accent-level onsets per beat, 1–4 scores 1.0 | one hit per bar has no groove, eight has no room for a lead |
| `bass` | 0.25 | share of energy in 40–150 Hz | a break worth cutting has weight at the bottom |
| `vocal` | 0.10 | share of the mix that is vocal over the window | the bed sits under a lead, so avoid windows centred on a vocal line |

Two measurement bugs found while building this, both worth remembering because each produced
plausible-looking output:

* `librosa.util.peak_pick` returns frame **indices**, so `np.sum(...)` produced 4811 onsets per
  beat. The count is `len(...)`.
* comparing a window's first bar with its last bar returns 1.000 for every 2-bar candidate,
  because for a 2-bar loop those are the same bar. Slice one bar, not `n_bars/4` bars.

The winner: beat 36, 23.280–28.360 s, 2 bars, seam 0.847, bass 0.583, 1.62 accents/beat,
vocal share 0.230, score 0.819.

## What a loop source should therefore carry

```
source, start_beat, n_beats, tempo_bpm, loop_seconds, path,
seam, bass_share, onsets_per_beat, vocal_share, score,
source_grid_residual_ms,      # the honest timing number
xfade_ms, tiles, drift_samples
```

`drift_samples` should be 0 by construction, not by hope: `hop` is an integer number of samples
and every tile is placed at an integer multiple of it.
