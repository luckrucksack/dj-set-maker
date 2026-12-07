"""Pure scoring functions for evaluating track transitions and DJ set sequences."""

import re
from typing import Any

_CAMELOT_RE = re.compile(r"^(1[0-2]|[1-9])([AB])$")


def _parse_camelot(key: str) -> tuple[int, str]:
    if not isinstance(key, str):
        raise ValueError(f"Invalid Camelot key: {key!r}")
    match = _CAMELOT_RE.fullmatch(key.strip().upper())
    if match is None:
        raise ValueError(f"Invalid Camelot key: {key!r}")
    return int(match.group(1)), match.group(2)


def _normalize_artist(artist: Any) -> str:
    if not isinstance(artist, str):
        return ""
    return " ".join(artist.lower().split())


def camelot_distance(key_a: str, key_b: str) -> int:
    """Return the integer Camelot wheel step distance (0-6) between two keys, with relative major/minor pairs scoring 0."""
    num_a, letter_a = _parse_camelot(key_a)
    num_b, letter_b = _parse_camelot(key_b)

    if num_a == num_b:
        return 0

    diff = abs(num_a - num_b)
    wheel_steps = min(diff, 12 - diff)
    letter_step = 1 if letter_a != letter_b else 0
    return min(6, wheel_steps + letter_step)


def bpm_penalty(bpm_a: float, bpm_b: float) -> float:
    """Return a smoothstep tempo penalty from 0.0 to 1.0 over a 0-6% BPM difference, treating 1% half/double-time matches as 0.0."""
    if bpm_a <= 0 or bpm_b <= 0:
        raise ValueError("BPM values must be positive")

    hi = max(bpm_a, bpm_b)
    lo = min(bpm_a, bpm_b)

    if abs(hi - 2.0 * lo) <= 0.01 * (2.0 * lo):
        return 0.0

    rel_diff = (hi - lo) / lo
    t = min(rel_diff / 0.06, 1.0)
    return t * t * (3.0 - 2.0 * t)


def energy_penalty(
    energy_a: float | None,
    energy_b: float | None,
    target_delta: float,
) -> float:
    """Return an energy transition penalty rising from 0.0 to 1.0 as error from target_delta reaches 0.5, or 0.25 if unknown."""
    if energy_a is None or energy_b is None:
        return 0.25

    error = abs((energy_b - energy_a) - target_delta)
    return min(1.0, error / 0.5)


def transition_cost(
    a: dict[str, Any],
    b: dict[str, Any],
    target_energy_delta: float,
    weights: dict[str, float] | None = None,
) -> float:
    """Return the weighted sum of key, BPM, and energy penalties plus 0.5 when both tracks share the same normalized artist."""
    w = {"key": 1.0, "bpm": 1.0, "energy": 1.0}
    if weights is not None:
        w.update(weights)

    key_a = a.get("key")
    key_b = b.get("key")
    key_term = 0.5 if (key_a is None or key_b is None) else camelot_distance(key_a, key_b) / 6.0

    bpm_a = a.get("bpm")
    bpm_b = b.get("bpm")
    bpm_term = 0.25 if (bpm_a is None or bpm_b is None) else bpm_penalty(bpm_a, bpm_b)

    energy_term = energy_penalty(a.get("energy"), b.get("energy"), target_energy_delta)

    artist_a = _normalize_artist(a.get("artist"))
    artist_b = _normalize_artist(b.get("artist"))
    artist_repeat = 0.5 if (artist_a and artist_a == artist_b) else 0.0

    return (
        w["key"] * key_term
        + w["bpm"] * bpm_term
        + w["energy"] * energy_term
        + artist_repeat
    )


def score_set(tracks: list[dict[str, Any]], target_curve: list[float]) -> float:
    """Return the total transition_cost across all adjacent track pairs against the target energy curve."""
    if len(target_curve) != len(tracks):
        raise ValueError(
            f"target_curve length ({len(target_curve)}) must match tracks length ({len(tracks)})"
        )

    total = 0.0
    for i in range(len(tracks) - 1):
        target_delta = target_curve[i + 1] - target_curve[i]
        total += transition_cost(tracks[i], tracks[i + 1], target_delta)
    return total
