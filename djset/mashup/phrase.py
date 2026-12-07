"""Where the vocal's entries meet the bed's bar lines.

Chris praised a transition, not a tuning: "the way you lined up that transition right about at
0:12 is boffo." Nothing in the build placed anything at 0:12. The vocal started on the first bar
that had singing in it, the bed started on its first downbeat, and the collision happened.

The first version of this module scored the vocal's *bar lines* against the bed's bar lines. That
cannot work, and its own test proved it: rebasing a regular grid to its own start beat puts its
bar lines at the same output times for every offset, so every candidate scores identically and
the choice is arbitrary. A perfectly regular vocal always "collides".

What actually moves when the offset moves is the vocal's **entries** — the moments the singer
starts a word after a gap. Those are measured from the audio, they are not a grid, and one beat of
offset moves every one of them 0.5 s relative to the bed. So the score is: what fraction of the
vocal's entries, weighted by how hard each entry hits, land on one of the bed's bar lines.

Everything here works in *output* seconds, not source beats, because that is where the listener
hears the collision. The lead is not stretched (it is the tempo reference) but the bed is, so a
bed downbeat that was 2.1 s into the source is somewhere else in the mix.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import numpy as np

if TYPE_CHECKING:  # build.py imports this module; a runtime import would be circular
    from djset.mashup.build import Clock

MIN_ENTRY_GAP_S = 0.20


def vocal_entries(
    env: np.ndarray, hop_s: float, threshold: float = 0.35, min_gap_s: float = MIN_ENTRY_GAP_S
) -> list[tuple[float, float]]:
    """Times and strengths of the vocal's significant onsets, in source seconds.

    An entry is a local maximum above `threshold` (relative to the excerpt's own peak) with quiet
    before it. The quiet test is what separates an entry from the continuation of a note: a held
    vowel has onset energy at every hop, and counting those would make every instant an entry and
    the score meaningless.
    """
    if env.size == 0:
        return []
    peak = float(env.max())
    if peak <= 0.0:
        return []
    level = env / peak
    out: list[tuple[float, float]] = []
    last_t = -1e9
    gap_hops = max(1, int(min_gap_s / hop_s))
    for i in range(1, env.size - 1):
        v = float(level[i])
        if v < threshold:
            continue
        if v < level[i - 1] or v < level[i + 1]:
            continue
        t = i * hop_s
        if t - last_t < min_gap_s:
            if out and v > out[-1][1]:
                out[-1] = (t, v)
                last_t = t
            continue
        lo = max(0, i - gap_hops)
        if float(level[lo:i].mean()) > 0.6 * v:
            continue
        out.append((t, v))
        last_t = t
    return out


def entries_in_output(
    entries: list[tuple[float, float]],
    clock: "Clock",
    start_beat: float,
    seconds: float,
    ratio: float,
) -> list[tuple[float, float]]:
    """Entry times rebased so the layer's start is t=0, then clipped to the excerpt."""
    t0 = clock.time_at_beat(start_beat)
    out = []
    for t, w in entries:
        t_out = (t - t0) / ratio
        if 0.0 <= t_out <= seconds:
            out.append((t_out, w))
    return out


def downbeats_in_output(
    clock: "Clock", start_beat: float, seconds: float, ratio: float, downbeats: list[float]
) -> list[float]:
    """Output times of the bed's bar lines, rebased so the bed's own start is t=0.

    `downbeats` are beat indices. They come from a detector on real material, so they are not
    evenly spaced — that irregularity is part of the signal this module reads.
    """
    t0 = clock.time_at_beat(start_beat)
    out = []
    for d in downbeats:
        t_out = (clock.time_at_beat(d) - t0) / ratio
        if t_out < -1e-9:
            continue
        if t_out > seconds:
            break
        out.append(max(0.0, t_out))
    return out


def collision_score(
    entries: list[tuple[float, float]],
    bed_times: list[float],
    tolerance_s: float = 0.030,
) -> dict:
    """Weighted fraction of vocal entries that land on a bed bar line.

    Weighted by entry strength because a hard consonant on the downbeat is the thing you hear; a
    soft pickup that happens to land there is not what makes a transition work. Offsets are
    reported in milliseconds so a near miss stays visible as a near miss rather than collapsing
    into a zero.
    """
    if not entries or not bed_times:
        return {"score": 0.0, "n": len(entries), "hits": 0, "offsets_ms": [], "weights": []}
    total = sum(w for _, w in entries)
    if total <= 0.0:
        return {"score": 0.0, "n": len(entries), "hits": 0, "offsets_ms": [], "weights": []}
    # What a random offset would score: the fraction of a bar that falls inside the tolerance.
    # Without this, a score of 0.04 looks like a measurement when it is the value you get for
    # free. A pairing is only "aligned" if it beats this by a margin worth naming.
    gaps = np.diff(sorted(bed_times))
    bar = float(np.median(gaps)) if gaps.size else 0.0
    baseline = min(1.0, (2.0 * tolerance_s) / bar) if bar > 0 else 0.0
    hits = 0
    hit_weight = 0.0
    offsets = []
    for t, w in entries:
        nearest = min(bed_times, key=lambda b: abs(b - t))
        dt = t - nearest
        offsets.append(round(dt * 1000.0, 1))
        if abs(dt) <= tolerance_s:
            hits += 1
            hit_weight += w
    score = hit_weight / total
    lift = (score / baseline) if baseline > 0 else 0.0
    return {
        "score": round(score, 4),
        "chance": round(baseline, 4),
        "lift": round(lift, 3),
        # Below ~1.5x chance the offset choice is noise, and the plan says so instead of
        # presenting a number that cannot support a claim.
        "validated": lift >= 1.5,
        "n": len(entries),
        "hits": hits,
        "offsets_ms": offsets,
        "weights": [round(w, 4) for _, w in entries],
    }


def null_scores(
    entries: list[tuple[float, float]],
    bed_times: list[float],
    span: float,
    tolerance_s: float = 0.030,
    n: int = 200,
    seed: int = 0,
) -> np.ndarray:
    """Score distribution for random offsets, used to judge whether the best offset is real.

    Comparing the best of sixteen offsets against the *per-offset* chance rate is not a test: the
    maximum of sixteen draws from a binomial with p=0.03 is 2 or 3 hits most of the time, so a
    "3x chance" lift is the expected value of searching, not evidence of alignment. This is the
    same error as a p-hacked experiment, and it is easy to make by accident because the number
    looks like a ratio.

    The null shifts the entries circularly by a random amount, which preserves their density and
    spacing while destroying any relationship to the bed. The 95th percentile of that distribution
    is the bar the best offset has to clear.

    Seeded, because renders must be byte-identical: an unseeded null would make the choice
    flicker between runs and the determinism test would fail intermittently.
    """
    if not entries or not bed_times or span <= 0:
        return np.zeros(1)
    rng = np.random.default_rng(seed)
    scores = np.empty(n)
    for i in range(n):
        shift = float(rng.uniform(0.0, span))
        shifted = [((t + shift) % span, w) for t, w in entries]
        scores[i] = collision_score(shifted, bed_times, tolerance_s=tolerance_s)["score"]
    return scores


def choose_lead_start(
    lead_clock: "Clock",
    bed_clock: "Clock",
    bed_downbeats: list[float],
    entries: list[tuple[float, float]],
    base_beat: float,
    seconds: float,
    ratio_lead: float,
    ratio_bed: float,
    bed_start: float,
    search_beats: int = 16,
    tolerance_s: float = 0.030,
) -> tuple[float, dict]:
    """Pick the lead offset whose vocal entries land best on the bed's bar lines.

    Searches one bar of offsets and keeps the best; the base offset wins ties, because moving the
    vocal changes which lyric the preview opens on, and that is a real cost paid for a real gain
    or not at all.
    """
    bed_times = downbeats_in_output(bed_clock, bed_start, seconds, ratio_bed, bed_downbeats)
    base = collision_score(
        entries_in_output(entries, lead_clock, base_beat, seconds, ratio_lead), bed_times,
        tolerance_s=tolerance_s,
    )
    best_beat, best = base_beat, base
    for k in range(1, search_beats):
        beat = base_beat + k
        cand = collision_score(
            entries_in_output(entries, lead_clock, beat, seconds, ratio_lead), bed_times,
            tolerance_s=tolerance_s,
        )
        if cand["score"] > best["score"] + 1e-9:
            best_beat, best = beat, cand
    null = null_scores(entries, bed_times, seconds, tolerance_s=tolerance_s)
    p95 = float(np.quantile(null, 0.95)) if null.size else 0.0
    validated = bool(best["score"] > p95 and best["score"] > 0.0)
    # Moving the vocal changes which lyric the preview opens on. That is a real cost, so it is
    # only paid when the best offset clears the noise ceiling of the search itself.
    if best_beat != base_beat and not validated:
        best_beat, best = base_beat, base
    best = dict(best)
    best["base_score"] = base["score"]
    best["null_p95"] = round(p95, 4)
    best["validated"] = validated and best["score"] > p95
    best["moved"] = best_beat != base_beat
    return best_beat, best
