"""Turn a `djset.loops` proposal into a bed: cut on the tool's bar lines, tile it, measure it.

Why this is not a few lines in a build script. Two mistakes in the loop line cost renders, and
both are easy to repeat:

**Boundaries.** A loop cut must start on a bar. The obvious source for "where is the bar" is the
stored `beats[]` grid, and it is the wrong one: it is quantised to 20 ms, so it sits up to 17.4 ms
off the sample-verified grid, and the stored `downbeats[]` array is not bar-locked at all (28.4 %
of consecutive gaps are not one bar on 35 % of the library). `djset.loops` derives its boundaries
from `period_s x beats_per_bar` anchored on `first_downbeat` and verifies them against samples, so
this module takes the tool's `start_s`/`end_s` and never re-derives them.

**The seam.** A hard concatenation clicks. A crossfade fixes that, and then the temptation is to
make the crossfade longer "because it is more musical". Measured on a real break, 4 ms already
removes every measurable excess sample step, while a one-beat crossfade costs 3.1 dB of downbeat
transient -- it trades a click that is not there for an attack that is. `seam_metrics` exists to
make that trade visible rather than argued about.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any, Mapping

import numpy as np
import soundfile as sf

__all__ = ["tile_from_proposal", "seam_metrics", "raw_wrap_residue", "DEFAULT_XFADE_MS"]

DEFAULT_XFADE_MS = 4.0


def tile_from_proposal(
    audio: np.ndarray,
    sr: int,
    proposal: Mapping[str, Any],
    seconds: float,
    out_path: str | Path,
    xfade_ms: float = DEFAULT_XFADE_MS,
) -> tuple[np.ndarray, dict[str, Any]]:
    """Cut the proposed window out of `audio` and repeat it to `seconds`, sample-exact.

    `hop` is the tool's own window length -- `end_s - start_s`, which the tool built from
    `period_s x beats_per_bar` -- so the tiled tempo is the measured tempo and the joins land on
    samples rather than on a rounded beat count. The cut carries `xfade` of pre-roll past the loop
    end; tiles sit one `hop` apart and overlap-add over that pre-roll, which costs no length. That
    matters: shortening the loop to make room for a crossfade would detune the bed.

    Returns the mono bed and a metadata dict; the file is written as 24-bit stereo so it can be
    handed straight to the builder as a bed layer.
    """
    start_s = float(proposal["start_s"])
    end_s = float(proposal["end_s"])
    n_bars = int(proposal["n_bars"])
    if end_s <= start_s:
        raise ValueError(f"proposal window is empty: {start_s}..{end_s}")

    i0 = int(round(start_s * sr))
    hop = int(round((end_s - start_s) * sr))
    if hop <= 0:
        raise ValueError("proposal window rounds to zero samples")
    if i0 + hop > len(audio):
        raise ValueError(f"proposal runs past the audio: {i0 + hop} > {len(audio)}")

    xf = max(1, int(round(xfade_ms * 1e-3 * sr)))
    cut = audio[i0:i0 + hop + xf]
    if cut.size < hop + xf:
        cut = np.pad(cut, (0, hop + xf - cut.size))

    total = int(round(seconds * sr))
    reps = int(np.ceil(total / hop)) + 1
    bed = np.zeros(reps * hop + hop + xf, dtype=np.float32)
    w = np.linspace(0.0, 1.0, xf, endpoint=False, dtype=np.float32)
    for k in range(reps):
        s = k * hop
        if k == 0:
            bed[s:s + hop + xf] = cut
        else:
            bed[s:s + xf] = bed[s:s + xf] * (1.0 - w) + cut[:xf] * w
            bed[s + xf:s + hop + xf] = cut[xf:]
    bed = bed[:total]

    sf.write(str(out_path), np.stack([bed, bed], axis=1), sr, subtype="PCM_24")

    n_beats = n_bars * 4
    beat_s = hop / sr / n_beats
    meta = {
        "tool_start_bar": proposal.get("start_bar"),
        "tool_rank": proposal.get("rank"),
        "tool_score": proposal.get("score"),
        "tool_off_beat_ms": proposal.get("off_beat_ms"),
        "tool_downbeat_support": proposal.get("downbeat_support"),
        "tool_start_s": round(start_s, 4),
        "tool_end_s": round(end_s, 4),
        "loop_bars": n_bars,
        "loop_beats": n_beats,
        "loop_samples": hop,
        "loop_seconds": round(hop / sr, 4),
        "loop_bpm": round(60.0 / beat_s, 3),
        "xfade_ms": xfade_ms,
        "xfade_samples": xf,
        "xfade_fraction_of_loop": round(xf / hop, 4),
        "tiles": int(np.ceil(total / hop)),
        "drift_samples": 0,
        "bed_file": Path(out_path).name,
    }
    return bed, meta


def seam_metrics(bed: np.ndarray, sr: int, hop: int, n_beats: int, n_bars: int) -> dict[str, Any]:
    """What the joints cost: click energy, and whether the downbeat survived.

    `click_db_max` is the largest sample step at a joint that exceeds the material's own
    99th-percentile step, expressed against the loop's robust peak. It floors at -180 dB, which
    means "no excess at all" rather than "measured -180 dB" -- a crossfade that works reports the
    floor.

    `onset_db` is a 20 ms RMS window after the joint against the same window after every interior
    downbeat, so 0 dB means the seam's downbeat is as strong as any other and negative means the
    treatment ate it. This is deliberately *not* an onset-strength envelope sampled at the seam
    frame: the loop is periodic, so a blend of tail and head is nearly the same audio and the
    envelope barely moves. Measured that way a 4 ms seam and a one-beat seam are identical to two
    decimals, which is the metric failing, not the seam being free.
    """
    x = np.asarray(bed, dtype=np.float64)
    if x.size < hop * 2 or hop <= 0:
        return {"seams": 0, "click_db_max": None, "onset_db": None}

    seams = list(range(hop, x.size - hop // 2, hop))
    if not seams:
        return {"seams": 0, "click_db_max": None, "onset_db": None}

    scale = float(np.percentile(np.abs(x), 99.9)) or 1e-12
    d = np.abs(np.diff(x))
    typical = float(np.percentile(d, 99.0))

    clicks = []
    for s in seams:
        seg = d[max(0, s - 64):s + 64]  # +/- 1.5 ms around the joint
        if seg.size == 0:
            continue
        excess = max(0.0, float(seg.max()) - typical)
        clicks.append(20.0 * np.log10(max(excess / scale, 1e-9)))

    bar = hop // max(1, n_bars)
    w = max(1, int(round(0.020 * sr)))
    rms = lambda i: float(np.sqrt(np.mean(x[i:i + w] ** 2)) + 1e-12)
    seam_e = [rms(s) for s in seams]
    interior = [rms(k * hop + m * bar)
                for k in range(len(seams) + 1) for m in range(1, max(1, n_bars))]
    sm = float(np.median(seam_e)) if seam_e else 0.0
    im = float(np.median(interior)) if interior else 0.0

    return {
        "seams": len(seams),
        "click_db_max": round(float(np.max(clicks)), 2) if clicks else None,
        "click_db_median": round(float(np.median(clicks)), 2) if clicks else None,
        "onset_db": round(20.0 * float(np.log10(max(sm, 1e-12) / max(im, 1e-12))), 2) if im > 0 else None,
        "loop_p99_step": round(typical, 5),
        "loop_robust_peak": round(scale, 5),
    }


def raw_wrap_residue(audio: np.ndarray, sr: int, start_s: float, end_s: float) -> dict[str, float]:
    """What the seam would cost with no treatment: the loop wrapping onto itself."""
    from djset.loops.metrics import seam_residue

    residue, db = seam_residue(audio, sr, start_s, end_s)
    return {"residue": round(float(residue), 5), "residue_db": round(float(db), 2)}
