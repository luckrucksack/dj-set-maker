# Separation A/B — 2026-12-09 — judged

Two pairs were staged. Chris listened and ruled. **The first two files are deleted; the second
pair is kept.** Numbers come from `bench/ab_second_opinion.py`; the run reports are the `.json`
files here. The pair-1 audio is gone but its measurements stay below, because they are still the
evidence for what the branch does.

## Pair 1 — High Horse vs. Doly — REJECTED AND DELETED

Verdict: rejected; both models deleted.

Both models deleted (WAV and m4a), listen copies included. What was measured before deletion:

| | shipped (`vocals_mel_band_roformer`) | second opinion (`htdemucs_ft`) |
|---|---|---|
| bleed (voice band) | −15.5 dB | −14.0 dB |
| bass in the stem | 5 % | 24 % |
| loudness | −13.02 LUFS | −13.01 LUFS |
| true peak | −1.0 dBTP | −1.0 dBTP |

The second opinion was 1.5 dB worse and 9.4 dB bassier, so production kept the shipped stem — this
pair is what the branch refusing a swap sounds like. Two things the rejection settles: the pairing
fails rather than the separator, and Daniel Johnston was already a closed direction (0 of 18 stems
hold a trusted lattice, 2026-12-09), so this rebuilt a closed direction and Chris closed it again.

## Pair 2 — Wish You Were Here (Wyclef Jean), stems — KEPT

Verdict: kept both versions; both stems and effects sounded good with no audible preference
between models.

| | shipped | second opinion (`htdemucs_ft`) |
|---|---|---|
| bleed | −13.1 dB | −24.9 dB |
| bass in the stem | 11 % | 58 % |
| loudness | −16.44 LUFS | −16.44 LUFS |
| true peak | −1.13 dBTP | −1.00 dBTP |

Both stems retained, with `Wish You Were Here [vocal A-B].json`.

## What the ear just did to the metric

The record with the **worst bleed score of ten** is not audible as a defect, and an **11.8 dB**
improvement produced no preference. The bleed probe over-reports: it flags a gap the ear does not
hear. So the −17 dB flag threshold is a dial that spends a 76 s/clip second opinion on records
nobody can hear a problem in — to be revisited against the ear, not the number.

Log: `~/.local/share/djset/taste/ledger.jsonl`, 2026-12-09, families `separation-verdict` and the
`high-horse` / `4etoiles-doly` rejection.

## After the verdict — was the bass even in the file?

Yes. Checked the chain end to end rather than assuming, because "58 % bass" in a stem he called
perfect has two readings and only one of them lets the metric off the hook:

- `identity` (the flavor both files used) is a `master` module and nothing else — `lufs: null`,
  `true_peak_db: -1.0`, `limiter: false`. No EQ, no filter, no chain.
- `build_mashup` high-passes a layer **only** when `Layer.highpass_hz` is set, and it defaults to
  `None`; nothing in `pipeline.py` and nothing in the CLI sets it.
- The one 150 Hz lead high-pass in the repo belongs to the **batch renderer**
  (`bench/batch8.py`, `lead_highpass_hz` default 150), not to `build_mashup` and not to the A/B.

So the low end was in the file, at full level, when he called it perfect. Which means the figure was
not measuring something the pipeline removes — it was measuring something the ear accepts. "Bass
contamination" is the wrong name for it; on a low male vocal it is body, and on a mashup it may be
what makes the lead sit over a bass-light bed.

Both axes are now **descriptive, not defect scales**, and neither has an ear calibration — the one
verdict we have contradicts both. `separate_vocal()` scores them and writes them to
`<slug>.decision.json` and `separation-decisions.jsonl`, and does not re-separate on its own any
more (`second_opinion=False` by default): flag and report, act only when someone is going to listen.

Also, for next time: `djset taste closed` before building an A/B. Daniel Johnston was closed on
2026-12-09 and pair 1 rebuilt it anyway.
