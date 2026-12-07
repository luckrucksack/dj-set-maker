# Spec: sequence/scorer.py

Build a single Python module `scorer.py` plus `test_scorer.py` in this directory.

## Purpose
Score how well track B follows track A in a DJ set. Pure functions only: no I/O, no network,
no file access, no global mutable state. Deterministic.

## Data model
A track is a dict with these keys (some may be None when unknown):
    title: str
    artist: str
    bpm: float | None
    key: str | None          # Camelot notation, e.g. "8A", "12B"; 1-12 plus A(minor)/B(major)
    energy: float | None     # 0.0-1.0

## Functions to implement

### camelot_distance(key_a: str, key_b: str) -> int
Integer 0-6, the number of steps around the Camelot wheel.
- Same key -> 0
- Same number, different letter (8A vs 8B) -> 0 (relative major/minor: harmonically compatible)
- Otherwise the minimum number of steps around the 12-position wheel, where moving one
  position is 1 step and switching letter is a separate +1 step.
  So 8A -> 9A = 1; 8A -> 9B = 2; 8A -> 8A = 0; 8A -> 2A = 6 (wrap at 6, since 12 positions).
Raise ValueError for an unparseable key.

### bpm_penalty(bpm_a: float, bpm_b: float) -> float
Returns 0.0 at identical tempo, rising smoothly to 1.0 at a 6% or greater difference.
Use a half-cosine or smoothstep so it is continuous, not a hard threshold.
Handle the half/double-time case: if one tempo is within 1% of double the other, treat the
penalty as if they matched (a 87 BPM track mixes fine into a 174 BPM one).

### energy_penalty(energy_a, energy_b, target_delta: float) -> float
Returns 0.0 when the actual energy change equals target_delta, rising to 1.0 as the error
approaches 0.5. If either energy is None, return 0.25 (neutral, mildly discouraging) rather
than 0.0 or 1.0 — an unknown must not be treated as either perfect or disqualifying.

### transition_cost(a: dict, b: dict, target_energy_delta: float, weights: dict | None = None) -> float
Weighted sum of the three penalties above, plus:
- artist_repeat: if a["artist"] == b["artist"], add 0.5 (a DJ does not play the same artist back
  to back). Case-insensitive and whitespace-normalised comparison.
Default weights: {"key": 1.0, "bpm": 1.0, "energy": 1.0}. Unknown key contributes 0.5 to the
key term (same reasoning as unknown energy). Lower is better.

### score_set(tracks: list[dict], target_curve: list[float]) -> float
Total cost of a whole set: sum of transition_cost over adjacent pairs, with target_energy_delta
taken as (target_curve[i+1] - target_curve[i]). Raise ValueError if len(target_curve) != len(tracks).

## Tests
Use pytest. Cover at minimum:
- camelot_distance: identical, relative major/minor, adjacent, wrap-around, invalid input raises
- bpm_penalty: identical, 6% apart, half/double time, monotonic between
- energy_penalty: exact match, max error, None handling
- transition_cost: same artist penalised, custom weights respected
- score_set: length mismatch raises, a perfect set scores ~0.0

## Style
- Python 3.12+, type hints, no external dependencies beyond pytest
- Docstrings on public functions stating the rule in one sentence
- No CLI, no argparse, no printing
