# Wish You Were Here vs. Wyclef Jean — separation A/B

Two renders of the same pairing. **Only the vocal stem differs.** Same bed, same alignment, same
vocal level, same gain, no limiter on either. If you can hear the difference, it is the stem.

| file | vocal stem | measured bleed | true peak | integrated |
|---|---|---|---|---|
| `… - shipped.m4a` | Mel-Band RoFormer (the shipped model) | **−13.1 dB** — the worst of the ten records measured | −1.17 dBTP | −15.85 LUFS |
| `… - second opinion.m4a` | htdemucs_ft | **−25.9 dB** — 12.7 dB cleaner | −1.18 dBTP | −15.81 LUFS |

`[measured]` Bleed is the reference-free probe (`djset.surgery.bleed`): energy in the stem's voice
band that the bed also contains, measured against the chance floor of each pair. −13.1 dB is what
made this record one of the four the probe flags; −25.9 dB is a 12.7 dB improvement in the vocal
band and, against the mix reference, 17.2 dB. That improvement is real removal, not bookkeeping —
the number survived the mix-referenced test that was designed to catch it being bookkeeping.

**What the 12.7 dB buys, and what it costs.** The second opinion is cleaner in the voice band and
**12 dB dirtier below 150 Hz** (`[measured]`, bass-contamination score): it leaves more of the bed's
low end in the vocal, which on a hip-hop record is where the body of the voice lives. The doc calls
this a knife-edge trade — Wyclef sits 0.12 dB on the wrong side of the promotion slack — so the
pipeline does not act on the score by itself. That is why these are two files and not one verdict.

**The prediction, stated before you listen:** the doc says you will not hear it. The contamination
was measured at 97 %+ unvoiced smear, sitting 8 dB under a 35 %-voiced stem, and the ceiling table
says a post-pass could only remove 1.2–2.8 dB of it against a 17.6 dB target — so the arithmetic
says this difference lives under the music, not in it. **If you hear it, the doc is wrong and I
correct it.** Either answer is worth the download; that is the whole point of handing it to you
instead of to the metric.

**The flag/ear disagreement, on the record.** Wyclef Jean is one of the four records the bleed probe
flags as failing, and its acapella was judged clean with no audible defect. The flag fired on
something you liked. That is the second independent case of probe and ear disagreeing, in the
opposite direction from the smear finding (where the ear heard a problem the metric had not). If
that pattern holds across the other three flagged records — Bob Marley, Neil Diamond, Big Bad Voodoo
Daddy — the probe's job changes from trigger to note, which is already where the pipeline sits
(`second_opinion=False` by default after your verdict).

**How it was made, so you can check it.** Bed = the instrumental from the shipped model on the 30 s
preview. Both vocals come from the same preview at the same offset, summed at −3 dB over the bed,
one common gain applied to both (−0.59 dB), float32 throughout, AAC 256 kbps for delivery.
Null test: `shipped − second opinion` equals `stem_a − stem_b` scaled by 0.6617 — the vocal's −3 dB and the
pair's shared −0.59 dB gain — with a residual 120 dB below the difference — i.e. the two files differ by exactly the vocal stems and nothing else.

Both files sit **0.03 LU apart** because one shared gain was used; separating them would have broken
the null. That is a third of a just-noticeable level step and the price of a genuine control.

Both land at **−15.8 LUFS rather than the library's −13** because the true-peak ceiling binds first:
at −13 LUFS these two would peak near +1.8 dBTP. The ceiling is the hard rule, so the peak won.

## The disk cost, plainly

The separator venv and checkpoint were deleted earlier to reclaim **3.88 GB**. Re-provisioning to
make the second opinion spent most of that back. As this pair was written the machine had **8.7 GiB
free** (`df -h /`), with the venv still on disk at **1.1 GB** and the model checkpoints already
removed. This pair is on disk; the tooling does not need to stay for you to listen to it. The one
command that reclaims the space, whenever you want it back:

```
rm -rf ~/.local/share/djset/separator-venv ~/.local/share/djset/separator-models
```

Keep the venv if you want more second opinions rendered; take it back if you would rather have the
1.1 GB.
