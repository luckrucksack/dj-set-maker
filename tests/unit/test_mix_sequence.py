"""Sequencing: the ordering has to be justified by the material, and reproducible."""

from __future__ import annotations

import pytest

from djset.mix.sequence import Candidate, bpm_score, key_score, sequence


def _c(rid: str, bpm: float, camelot: str, energy: float = 0.5) -> Candidate:
    return Candidate(
        recording_id=rid,
        asset_id=f"a-{rid}",
        path=f"/audio/{rid}.wav",
        title=rid,
        bpm=bpm,
        camelot=camelot,
        duration_s=180.0,
        energy_raw=energy,
        energy_score=energy,
    )


POOL = [
    _c("a", 124.0, "8A", 0.3),
    _c("b", 125.0, "9A", 0.45),
    _c("c", 126.0, "8B", 0.6),
    _c("d", 127.0, "3B", 0.8),
    _c("e", 128.0, "8A", 0.95),
]


def test_every_track_is_used_when_they_all_connect() -> None:
    result = sequence(POOL, mode="mood")
    assert {c.recording_id for c in result["order"]} == {"a", "b", "c", "d", "e"}
    assert result["excluded"] == []


def test_same_seed_gives_the_same_order() -> None:
    """A sequencer that cannot repeat itself cannot be diffed or trusted."""
    a = sequence(POOL, mode="mood", seed=11)
    b = sequence(POOL, mode="mood", seed=11)
    assert [c.recording_id for c in a["order"]] == [c.recording_id for c in b["order"]]


def test_fuzzy_refuses_a_distant_key_that_mood_would_take() -> None:
    distant = [_c("x", 125.0, "8A"), _c("y", 126.0, "3B")]
    mood = sequence(distant, mode="mood", max_bpm_jump_cents=None)
    fuzzy = sequence(distant, mode="fuzzy", max_bpm_jump_cents=None)
    assert mood["pairs"][0]["key"] > fuzzy["pairs"][0]["key"]
    assert fuzzy["pairs"][0]["key"] < 0.2


def test_locks_are_respected() -> None:
    result = sequence(POOL, mode="mood", first="d", last="a")
    order = [c.recording_id for c in result["order"]]
    assert order[0] == "d"
    assert order[-1] == "a"


def test_a_track_that_cannot_be_reached_is_excluded_with_a_reason() -> None:
    pool = POOL + [_c("half", 62.0, "8A")]  # half tempo: 1200 cents away from everything
    result = sequence(pool, mode="mood")
    ids = [c.recording_id for c in result["order"]]
    assert "half" not in ids
    assert len(result["excluded"]) == 1
    excluded = result["excluded"][0]
    assert excluded["recording_id"] == "half"
    assert "tempo" in excluded["reason"]
    assert excluded["nearest"]["gap_cents"] > 1000


def test_locking_an_unreachable_track_is_an_error_not_a_silent_drop() -> None:
    pool = POOL + [_c("half", 62.0, "8A")]
    with pytest.raises(ValueError, match="no partner"):
        sequence(pool, mode="mood", first="half")


def test_length_truncates_the_set() -> None:
    result = sequence(POOL, mode="mood", length=3)
    assert len(result["order"]) == 3


def test_descending_direction_produces_a_descending_set() -> None:
    result = sequence(POOL, mode="mood", direction="desc")
    bpms = [c.bpm for c in result["order"]]
    assert bpms[0] >= bpms[-1]
    assert sum(1 for a, b in zip(bpms, bpms[1:]) if b > a + 0.5) == 0


def test_ascending_direction_produces_an_ascending_set() -> None:
    result = sequence(POOL, mode="mood", direction="asc")
    bpms = [c.bpm for c in result["order"]]
    assert sum(1 for a, b in zip(bpms, bpms[1:]) if b < a - 0.5) == 0


def test_key_weight_dominates_when_it_is_the_only_weight() -> None:
    result = sequence(POOL, mode="mood", key_weight=1.0, bpm_weight=0.0, energy_weight=0.0)
    pairs = result["pairs"]
    assert sum(p["key"] for p in pairs) / len(pairs) > 0.6


def test_annealing_does_at_least_as_well_as_its_greedy_seed() -> None:
    result = sequence(POOL, mode="mood")
    assert result["score"] >= result["greedy_score"] - 1e-9


def test_bpm_score_prefers_close_tempos_and_understands_halves() -> None:
    # Within 35 cents a tempo move is free, so 124 -> 126 is not worse than an exact match:
    # that band is deliberate, it is the range a DJ nudges without thinking about it.
    assert bpm_score(124.0, 126.0) == pytest.approx(1.0)
    assert bpm_score(124.0, 126.0) > bpm_score(124.0, 132.0) > bpm_score(124.0, 150.0)
    # 62 against 124 is a half-time relation, which is mixable; 90 against 124 is not.
    assert bpm_score(62.0, 124.0) > bpm_score(90.0, 124.0)
    assert bpm_score(None, 124.0) == 0.5  # unknown tempo: no evidence either way


def test_key_score_ranks_the_camelot_wheel() -> None:
    assert key_score("8A", "8A") > key_score("8A", "9A")
    assert key_score("8A", "9A") > key_score("8A", "2B")
    assert key_score("8A", None) == 0.5  # unknown key is a coin flip, not a clash


def test_fewer_than_two_tracks_is_rejected() -> None:
    with pytest.raises(ValueError):
        sequence([_c("solo", 124.0, "8A")], mode="mood")
