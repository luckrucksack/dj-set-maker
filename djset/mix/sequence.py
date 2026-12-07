"""Sequencing: order a set from the resolved attributes.

Two modes, and they are genuinely different search problems:

* **mood** — for a studio mix you will refine. Bold key moves are allowed (up to three
  wheel steps, relative major/minor, the +7 energy boost). The score rewards contrast as
  long as the pair is not an outright clash.

* **fuzzy** — for a live set, where you cannot stop to fix a bad key clash. Only closely
  related keys are scored well; everything else is pushed to the bottom, so a set built in
  fuzzy mode can be played straight through without a trainwreck.

Ordering is simulated annealing over the whole permutation, seeded by a greedy pass. Greedy
alone gets stuck in a local optimum at track three and never recovers; annealing over the
whole set is what makes the tail of a mix as good as the head. Locks are hard constraints,
not preferences: the opener stays the opener.

Energy is deliberately three numbers, not one (SPEC §3.3): raw acoustic measurements, a
library-relative score, and an optional user adjustment. There is no cross-genre global
calibration, because that needs a reference corpus and validation we do not have.
"""

from __future__ import annotations

import math
import random
from dataclasses import dataclass, field

from djset.camelot import wheel_distance
from djset.errors import SequenceError

MODES = ("mood", "fuzzy")


@dataclass(slots=True)
class Candidate:
    recording_id: str
    asset_id: str
    path: str
    title: str
    bpm: float | None
    camelot: str | None
    duration_s: float | None
    lufs: float | None = None
    onset_density: float | None = None
    spectral_flux: float | None = None
    pulse_clarity: float | None = None
    bpm_confidence: float | None = None
    key_confidence: float | None = None
    energy_raw: float | None = None      # 0..1 from the acoustic measurements
    energy_score: float | None = None    # 0..1 library-relative
    energy_user: float | None = None     # 0..1 human adjustment
    sections: list[dict] = field(default_factory=list)

    @property
    def energy(self) -> float:
        """The score the sequencer uses: user adjustment wins, then library-relative."""
        if self.energy_user is not None:
            return self.energy_user
        if self.energy_score is not None:
            return self.energy_score
        return self.energy_raw if self.energy_raw is not None else 0.5


def _clamp01(x: float) -> float:
    return max(0.0, min(1.0, x))


def bpm_score(a: float | None, b: float | None) -> float:
    """How comfortable a tempo move between two tracks is, in cents of tempo."""
    if not a or not b or a <= 0 or b <= 0:
        return 0.5
    ratio = b / a
    # Half/double time is a real, common move (87 into 174) and is not a 12% pitch shift.
    for factor in (0.5, 2.0):
        if abs(ratio - factor) / factor < 0.02:
            return 0.75
    cents = abs(1200.0 * math.log2(ratio))
    if cents <= 35:
        return 1.0
    if cents <= 70:
        return 0.95
    if cents <= 120:
        return 0.85
    if cents <= 200:
        return 0.65
    if cents <= 350:
        return 0.35
    return 0.08


def key_score(a: str | None, b: str | None, mode: str = "mood") -> float:
    """Harmonic compatibility on the Camelot wheel, tuned per mode."""
    if not a or not b:
        return 0.5
    steps = wheel_distance(a, b)
    mode_change = a[-1] != b[-1]

    if mode == "fuzzy":
        table = {
            (0, False): 1.0,
            (0, True): 0.90,
            (1, False): 0.85,
            (1, True): 0.55,
            (2, False): 0.25,
            (2, True): 0.15,
        }
        return table.get((steps, mode_change), 0.03)

    # mood: contrast is allowed, a clash is not
    table = {
        (0, False): 1.0,
        (0, True): 0.92,
        (1, False): 0.88,
        (1, True): 0.78,
        (2, False): 0.68,
        (2, True): 0.60,
        (3, False): 0.55,
        (3, True): 0.48,
        (7, False): 0.50,   # the +7 "energy boost"
        (7, True): 0.45,
    }
    return table.get((steps, mode_change), 0.22)


def energy_score(a: float, b: float, prefer_rising: bool = True) -> float:
    """Reward a controlled rise, penalise a cliff. A drop is not forbidden, it is expensive."""
    delta = b - a
    if delta >= 0:
        # Rising is good, but a jump of a full point is jarring; 0.25 is a nice lift.
        return _clamp01(1.0 - max(0.0, delta - 0.25) * 1.6)
    if prefer_rising:
        return _clamp01(1.0 + delta * 2.2)
    return _clamp01(1.0 + delta * 0.8)


def pair_score(
    a: Candidate,
    b: Candidate,
    mode: str = "mood",
    key_weight: float = 0.55,
    bpm_weight: float = 0.30,
    energy_weight: float = 0.15,
    prefer_rising: bool = True,
) -> dict:
    k = key_score(a.camelot, b.camelot, mode)
    t = bpm_score(a.bpm, b.bpm)
    e = energy_score(a.energy, b.energy, prefer_rising)
    total = key_weight * k + bpm_weight * t + energy_weight * e
    return {
        "key": round(k, 4),
        "bpm": round(t, 4),
        "energy": round(e, 4),
        "total": round(total, 4),
        "bpm_delta_cents": round(1200 * math.log2(b.bpm / a.bpm), 1) if a.bpm and b.bpm else None,
        "energy_delta": round(b.energy - a.energy, 3),
        "key_move": f"{a.camelot}->{b.camelot}" if a.camelot and b.camelot else "unknown",
    }


def order_score(
    order: list[Candidate],
    mode: str,
    key_weight: float,
    bpm_weight: float,
    energy_weight: float,
    prefer_rising: bool,
) -> float:
    if len(order) < 2:
        return 0.0
    total = 0.0
    for a, b in zip(order, order[1:]):
        total += pair_score(a, b, mode, key_weight, bpm_weight, energy_weight, prefer_rising)["total"]
    return total / (len(order) - 1)


def _largest_component(pool: list[Candidate], acceptable, prefer: list[str | None] | None = None) -> list[Candidate]:
    """Largest group of tracks that can all reach each other through acceptable pairs."""
    seen: set[str] = set()
    components: list[list[Candidate]] = []
    for cand in pool:
        if cand.recording_id in seen:
            continue
        stack = [cand]
        comp: list[Candidate] = []
        seen.add(cand.recording_id)
        while stack:
            node = stack.pop()
            comp.append(node)
            for other in pool:
                if other.recording_id in seen:
                    continue
                if acceptable(node, other) or acceptable(other, node):
                    seen.add(other.recording_id)
                    stack.append(other)
        components.append(comp)
    if len(components) == 1:
        return components[0]
    locked = {p for p in (prefer or []) if p}
    if locked:
        # Honour a locked track's group only when that group is actually a mixable pair or
        # more. A locked track that reaches nothing must fall through to the real pool so the
        # caller can be told *that track* is the problem, instead of "no two tracks connect".
        anchored = [c for c in components if locked & {x.recording_id for x in c}]
        viable = [c for c in anchored if len(c) >= 2]
        if viable:
            return max(viable, key=len)
    return max(components, key=len)


def _respects_direction(order: list[Candidate], direction: str, tolerance_cents: float = 10.0) -> bool:
    """A descending set may not jump back up; an ascending one may not jump back down."""
    if direction == "free":
        return True
    bpms = [c.bpm for c in order if c.bpm]
    if len(bpms) < 2:
        return True
    for a, b in zip(bpms, bpms[1:]):
        cents = 1200.0 * math.log2(b / a)
        if direction == "desc" and cents > tolerance_cents:
            return False
        if direction == "asc" and cents < -tolerance_cents:
            return False
    return True


def sequence(
    candidates: list[Candidate],
    mode: str = "mood",
    key_weight: float = 0.55,
    bpm_weight: float = 0.30,
    energy_weight: float = 0.15,
    direction: str = "free",
    first: str | None = None,
    last: str | None = None,
    length: int | None = None,
    max_bpm_jump_cents: float | None = 137.0,
    seed: int = 7,
    iterations: int | None = None,
    allow_tempo_jump: bool = False,
) -> dict:
    """Order the candidates. Returns the order plus per-pair detail for the report."""
    if mode not in MODES:
        raise SequenceError(f"mode must be one of {MODES}, got {mode!r}")
    pool = list(candidates)
    warnings: list[dict] = []
    if length is not None:
        if length < 2:
            raise SequenceError("length must be at least 2")
        pool = pool[:length] if length <= len(pool) else pool
    if len(pool) < 2:
        raise SequenceError("need at least two analysed tracks to sequence a set")

    by_id = {c.recording_id: c for c in pool}
    if first and first not in by_id:
        raise SequenceError(f"locked opener {first!r} is not in the candidate pool")
    if last and last not in by_id:
        raise SequenceError(f"locked closer {last!r} is not in the candidate pool")
    if first and last and first == last:
        raise SequenceError("the opener and the closer cannot be the same track")

    prefer_rising = direction != "desc"
    weight_sum = key_weight + bpm_weight + energy_weight
    if weight_sum <= 0:
        raise SequenceError("at least one weight must be positive")
    key_weight, bpm_weight, energy_weight = (
        key_weight / weight_sum,
        bpm_weight / weight_sum,
        energy_weight / weight_sum,
    )

    def acceptable(a: Candidate, b: Candidate) -> bool:
        if max_bpm_jump_cents is not None and a.bpm and b.bpm:
            cents = abs(1200.0 * math.log2(b.bpm / a.bpm))
            if cents > max_bpm_jump_cents:
                return False
        return True

    # ---- reachability ------------------------------------------------------
    # A track whose tempo is more than the limit away from every other track cannot be
    # mixed into anything. Including it would force a jump cut and then the score would
    # quietly average that away. So: keep the largest mutually-reachable group, and say
    # out loud which tracks were left out and why.
    excluded: list[dict] = []
    if max_bpm_jump_cents is not None and len(pool) > 1:
        kept = _largest_component(pool, acceptable, prefer=[first, last])
        for cand in pool:
            if cand in kept:
                continue
            nearest = None
            for other in kept:
                if not (cand.bpm and other.bpm):
                    continue
                gap = abs(1200.0 * math.log2(other.bpm / cand.bpm))
                if nearest is None or gap < nearest[1]:
                    nearest = (other, gap)
            excluded.append(
                {
                    "recording_id": cand.recording_id,
                    "title": cand.title,
                    "bpm": cand.bpm,
                    "reason": "no partner within the tempo limit",
                    "nearest": None
                    if nearest is None
                    else {"title": nearest[0].title, "gap_cents": round(nearest[1], 1)},
                }
            )
        if first and all(c.recording_id != first for c in kept):
            raise SequenceError(
                f"locked opener {first!r} has no partner within {max_bpm_jump_cents:.0f} cents"
            )
        if last and all(c.recording_id != last for c in kept):
            raise SequenceError(
                f"locked closer {last!r} has no partner within {max_bpm_jump_cents:.0f} cents"
            )
        pool = kept
        if len(pool) < 2:
            if allow_tempo_jump:
                # A set can change tempo. Refusing outright and mangling the pitch are not the
                # only two options: the pair gets a cut or a crossfade with no beat sync, and
                # each track plays at its own speed. That is a decision a DJ makes on purpose,
                # so it is opt-in and it is reported.
                pool = list(candidates)
                warnings.append(
                    {
                        "code": "tempo-jump",
                        "message": (
                            "no pair beat-matches within "
                            f"{max_bpm_jump_cents:.0f} cents; using non-synced cuts and "
                            "crossfades instead of repitching"
                        ),
                    }
                )
            else:
                raise SequenceError(
                    "no two tracks are within the tempo limit of each other; widen "
                    "--max-bpm-jump, pass --allow-tempo-jump for non-synced cuts, or analyse "
                    "tracks closer in tempo"
                )

    def score_of(order: list[Candidate]) -> float:
        base = order_score(order, mode, key_weight, bpm_weight, energy_weight, prefer_rising)
        # A hard violation is not a slightly worse mix, it is a different mix: punish it
        # below anything a legal ordering could score.
        penalty = 0.0
        for a, b in zip(order, order[1:]):
            if not acceptable(a, b):
                penalty += 5.0
        if not _respects_direction(order, direction):
            penalty += 5.0
        return base - penalty

    # ---- greedy seed -------------------------------------------------------
    start = by_id[first] if first else None
    remaining = [c for c in pool if c is not start]
    order: list[Candidate] = [start] if start else []
    while remaining:
        if direction in ("asc", "desc") and (order or not first):
            # A directional set is sorted, not merely biased: pick the next tempo in the
            # requested direction. Seeding it legal matters because the annealer only ever
            # has a small probability of escaping an illegal start.
            pick = min if direction == "asc" else max
            current = pick(remaining, key=lambda c: (c.bpm or 0.0))
        elif not order:
            # no lock: begin with the lowest-energy track, which is what an opener is
            current = min(remaining, key=lambda c: c.energy)
        else:
            current = max(
                remaining,
                key=lambda c: pair_score(order[-1], c, mode, key_weight, bpm_weight, energy_weight, prefer_rising)["total"],
            )
        order.append(current)
        remaining.remove(current)

    if last:
        closer = by_id[last]
        if closer in order:
            order.remove(closer)
        order.append(closer)

    # ---- anneal ------------------------------------------------------------
    iters = iterations if iterations is not None else max(4000, 900 * len(order))
    rng = random.Random(seed)
    current = list(order)
    current_score = score_of(current)
    best, best_score = list(current), current_score
    locked_head = by_id[first] if first else None
    locked_tail = by_id[last] if last else None

    t0 = 0.12
    for step in range(iters):
        temp = t0 * (1.0 - step / iters) + 1e-4
        i = rng.randrange(len(current))
        j = rng.randrange(len(current))
        if i == j:
            continue
        if locked_head is not None and (i == 0 or j == 0):
            continue
        if locked_tail is not None and (i == len(current) - 1 or j == len(current) - 1):
            continue
        current[i], current[j] = current[j], current[i]
        candidate_score = score_of(current)
        if candidate_score >= current_score or rng.random() < math.exp((candidate_score - current_score) / temp):
            current_score = candidate_score
            if current_score > best_score:
                best, best_score = list(current), current_score
        else:
            current[i], current[j] = current[j], current[i]

    pairs = []
    for idx, (a, b) in enumerate(zip(best, best[1:])):
        detail = pair_score(a, b, mode, key_weight, bpm_weight, energy_weight, prefer_rising)
        detail.update({"from_index": idx, "to_index": idx + 1, "from": a.recording_id, "to": b.recording_id})
        pairs.append(detail)

    return {
        "mode": mode,
        "direction": direction,
        "excluded": excluded,
        "warnings": warnings,
        "weights": {"key": round(key_weight, 3), "bpm": round(bpm_weight, 3), "energy": round(energy_weight, 3)},
        "order": best,
        "pairs": pairs,
        "score": round(best_score, 4),
        "greedy_score": round(order_score(order, mode, key_weight, bpm_weight, energy_weight, prefer_rising), 4),
        "bpm_range": [round(min(c.bpm for c in best if c.bpm), 2), round(max(c.bpm for c in best if c.bpm), 2)]
        if any(c.bpm for c in best)
        else None,
    }
