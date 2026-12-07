# Loop beds: where the bar is, and what a seam costs

A loop bed is a break cut out of a record and repeated under a lead. `djset/loops` finds and
scores the candidates; `djset/mashup/loopbed.py` turns one into a bed. Two things about that
pipeline were learned by shipping wrong renders first, and both are now guarded.

## 1. The bar comes from the tool, never from `beats[]`

The stored beat grid is quantised to 20 ms, so it sits up to 17.4 ms off the sample-verified
grid. The stored `downbeats[]` array is worse: it is not bar-locked at all — 28.4 % of consecutive
gaps are not one bar, on 35 % of a 194-track library, median 1.07 downbeats per available bar.

A loop cut on that grid starts up to 17 ms off the bar, which is a flam against the lead, and the
error compounds across a tile because the period is wrong too. `djset.loops` derives boundaries
from `period_s x beats_per_bar` anchored on `first_downbeat` and verifies them against samples, so
`loopbed.tile_from_proposal` takes the proposal's `start_s`/`end_s` verbatim and re-derives
nothing. The first three loop renders (slots 33/34) were cut from `beats[]`; they were retired
unshown rather than shipped under a corrected name.

**A trap inside the trap:** asking the tool for `--bars 2,4` in one call does not give you a
ranking of both lengths. It dedupes across lengths, so accepted 2-bar windows suppress the 4-bar
windows that overlap them — on a 10-bar record that hides every 4-bar candidate. Ask for each
length separately when you need to compare them:

```
python -m djset.loops --db <db> --json --top 5 --bars 2 <track>
python -m djset.loops --db <db> --json --top 5 --bars 4 <track>
```

## 2. A longer seam does not fix a click that is not there

The first loop used a 4 ms overlap crossfade. The obvious next question is whether a longer,
more musical seam is better. Measured on the G Thang break, tiled at its own tempo, three
variants of the same window:

| seam | excess sample step at the joint | 20 ms transient at the joint vs interior downbeats |
|---|---|---|
| none (hard splice) | **−14.61 dB** of the loop's peak | — |
| 4 ms crossfade | no measurable excess (floor) | **−1.44 dB** |
| one beat (634 ms) | no measurable excess (floor) | **−4.58 dB** |

The 4 ms seam already removes the click completely, and the one-beat seam buys nothing on that
axis while costing **3.1 dB of downbeat transient** — it trades a click that is not there for an
attack that is. So 4 ms stays the default, and `DEFAULT_XFADE_MS` is not a placeholder.

The measurement matters as much as the answer. An onset-strength envelope sampled at the single
frame containing the seam reports the two seams as *identical to two decimals*, because the loop
is periodic: a blend of tail and head is nearly the same audio, so the envelope barely moves. A
metric that cannot tell a 4 ms seam from a 634 ms one is not measuring the seam. The 20 ms RMS
window after the joint, against the same window after every interior downbeat, does see it.

## 3. A tiled bed does not inherit its source's grid

`layer()` refuses a source whose beat grid does not hold a constant tempo, because a bed that gets
resampled to the master tempo cannot be locked to a grid that is not a pulse. That check is right
for a record and wrong for a loop bed: the audio that plays is the tiled file, whose grid is
synthetic and exact, and the source grid is not what anyone hears. Rainbow Connection measures
25.3 ms RMS and cannot be used as a bed record — but its *break* is perfectly usable, because the
loop is cut on a bar and tiled at the measured period.

So the bed is built with `require_lock=False` on the source and then given its own synthetic
grid. The comment at that call site says exactly why, because the next reader will otherwise
assume the flag is a shortcut.

## Using it

```python
from djset.mashup.loopbed import tile_from_proposal, seam_metrics, raw_wrap_residue

bed, meta = tile_from_proposal(clean_bed, sr, proposal, seconds=34.0, out_path=path)
meta["seam"] = seam_metrics(bed, sr, meta["loop_samples"], meta["loop_beats"], meta["loop_bars"])
meta["raw_wrap"] = raw_wrap_residue(clean_bed, sr, meta["tool_start_s"], meta["tool_end_s"])
```

Cut from the **de-boxed** instrumental, not the mix: the bed's vocal ghost is the thing the lead
has to fight (`docs/deboxing.md`). Report `raw_wrap` next to `seam` — the first is what the joint
would have cost untreated, the second is what it costs after. On a splice-clean window `raw_wrap`
is 0.0 and the crossfade is insurance rather than repair; on a window that is not, it is the whole
point.
