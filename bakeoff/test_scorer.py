"""Tests for scorer.py."""

import pytest

from scorer import (
    bpm_penalty,
    camelot_distance,
    energy_penalty,
    score_set,
    transition_cost,
)


def _track(
    title: str = "Track",
    artist: str = "Artist",
    bpm: float | None = 124.0,
    key: str | None = "8A",
    energy: float | None = 0.5,
) -> dict:
    return {
        "title": title,
        "artist": artist,
        "bpm": bpm,
        "key": key,
        "energy": energy,
    }


class TestCamelotDistance:
    def test_identical(self) -> None:
        assert camelot_distance("8A", "8A") == 0
        assert camelot_distance("12B", "12B") == 0

    def test_relative_major_minor(self) -> None:
        assert camelot_distance("8A", "8B") == 0
        assert camelot_distance("8B", "8A") == 0
        assert camelot_distance("1A", "1B") == 0

    def test_adjacent(self) -> None:
        assert camelot_distance("8A", "9A") == 1
        assert camelot_distance("8A", "7A") == 1
        assert camelot_distance("8A", "9B") == 2

    def test_wrap_around(self) -> None:
        assert camelot_distance("12A", "1A") == 1
        assert camelot_distance("1A", "12A") == 1
        assert camelot_distance("12A", "1B") == 2
        assert camelot_distance("8A", "2A") == 6
        assert camelot_distance("8A", "2B") == 6

    def test_range_and_symmetry(self) -> None:
        keys = [f"{n}{letter}" for n in range(1, 13) for letter in ("A", "B")]
        for k1 in keys:
            for k2 in keys:
                d1 = camelot_distance(k1, k2)
                d2 = camelot_distance(k2, k1)
                assert isinstance(d1, int)
                assert 0 <= d1 <= 6
                assert d1 == d2

    def test_case_and_whitespace_normalized(self) -> None:
        assert camelot_distance(" 8a ", "9b") == 2

    @pytest.mark.parametrize(
        "bad_key",
        ["0A", "13A", "8C", "", "A8", "foo", "08A", None],
    )
    def test_invalid_raises(self, bad_key: str) -> None:
        with pytest.raises(ValueError):
            camelot_distance(bad_key, "8A")
        with pytest.raises(ValueError):
            camelot_distance("8A", bad_key)


class TestBpmPenalty:
    def test_identical(self) -> None:
        assert bpm_penalty(120.0, 120.0) == 0.0

    def test_six_percent_and_above(self) -> None:
        assert bpm_penalty(100.0, 106.0) == pytest.approx(1.0)
        assert bpm_penalty(106.0, 100.0) == pytest.approx(1.0)
        assert bpm_penalty(100.0, 94.0) == pytest.approx(1.0)
        assert bpm_penalty(120.0, 140.0) == pytest.approx(1.0)

    def test_half_double_time(self) -> None:
        assert bpm_penalty(87.0, 174.0) == 0.0
        assert bpm_penalty(174.0, 87.0) == 0.0
        # Within 1% of double
        assert bpm_penalty(87.0, 175.5) == 0.0
        assert bpm_penalty(174.0, 86.2) == 0.0

    def test_monotonic_between_zero_and_six_percent(self) -> None:
        penalties = [bpm_penalty(100.0, 100.0 + pct) for pct in (0.0, 1.0, 2.0, 3.0, 4.0, 5.0, 6.0)]
        assert penalties[0] == 0.0
        assert penalties[-1] == pytest.approx(1.0)
        for earlier, later in zip(penalties, penalties[1:]):
            assert earlier < later

    def test_non_positive_raises(self) -> None:
        with pytest.raises(ValueError):
            bpm_penalty(0.0, 120.0)
        with pytest.raises(ValueError):
            bpm_penalty(120.0, -10.0)


class TestEnergyPenalty:
    def test_exact_match(self) -> None:
        assert energy_penalty(0.4, 0.6, 0.2) == pytest.approx(0.0)
        assert energy_penalty(0.8, 0.5, -0.3) == pytest.approx(0.0)

    def test_max_error_and_clamping(self) -> None:
        assert energy_penalty(0.2, 0.7, 0.0) == pytest.approx(1.0)
        assert energy_penalty(0.1, 0.9, 0.0) == pytest.approx(1.0)

    def test_intermediate_error(self) -> None:
        assert energy_penalty(0.2, 0.45, 0.0) == pytest.approx(0.5)

    def test_none_handling(self) -> None:
        assert energy_penalty(None, 0.5, 0.1) == pytest.approx(0.25)
        assert energy_penalty(0.5, None, 0.1) == pytest.approx(0.25)
        assert energy_penalty(None, None, 0.1) == pytest.approx(0.25)


class TestTransitionCost:
    def test_perfect_transition(self) -> None:
        a = _track(artist="Alpha", bpm=124.0, key="8A", energy=0.5)
        b = _track(artist="Beta", bpm=124.0, key="8B", energy=0.6)
        assert transition_cost(a, b, target_energy_delta=0.1) == pytest.approx(0.0)

    def test_same_artist_penalized(self) -> None:
        a = _track(artist="Daft Punk", bpm=124.0, key="8A", energy=0.5)
        b_diff = _track(artist="Justice", bpm=124.0, key="8A", energy=0.5)
        b_same = _track(artist="  daft   punk ", bpm=124.0, key="8A", energy=0.5)
        assert transition_cost(a, b_diff, 0.0) == pytest.approx(0.0)
        assert transition_cost(a, b_same, 0.0) == pytest.approx(0.5)

    def test_custom_weights_respected(self) -> None:
        a = _track(artist="Alpha", bpm=124.0, key="8A", energy=0.5)
        b = _track(artist="Beta", bpm=124.0, key="2A", energy=0.5)
        # key distance = 6 -> normalized key penalty = 1.0; bpm & energy penalties = 0.0
        assert transition_cost(a, b, 0.0) == pytest.approx(1.0)
        assert transition_cost(a, b, 0.0, weights={"key": 2.5}) == pytest.approx(2.5)
        assert transition_cost(a, b, 0.0, weights={"key": 0.0, "bpm": 1.0, "energy": 1.0}) == pytest.approx(0.0)

    def test_unknown_fields_handled(self) -> None:
        a = _track(artist="Alpha", bpm=124.0, key=None, energy=0.5)
        b = _track(artist="Beta", bpm=124.0, key="8A", energy=None)
        # unknown key -> 0.5, bpm -> 0.0, unknown energy -> 0.25
        assert transition_cost(a, b, 0.0) == pytest.approx(0.75)

        c = _track(artist="Gamma", bpm=None, key="8A", energy=0.5)
        # key -> 0.0, unknown bpm -> 0.25, unknown energy -> 0.25
        assert transition_cost(b, c, 0.0) == pytest.approx(0.5)


class TestScoreSet:
    def test_length_mismatch_raises(self) -> None:
        tracks = [_track(artist="A"), _track(artist="B")]
        with pytest.raises(ValueError):
            score_set(tracks, [0.5])
        with pytest.raises(ValueError):
            score_set(tracks, [0.5, 0.6, 0.7])

    def test_empty_and_single_track_set(self) -> None:
        assert score_set([], []) == pytest.approx(0.0)
        assert score_set([_track()], [0.5]) == pytest.approx(0.0)

    def test_perfect_set_scores_zero(self) -> None:
        tracks = [
            _track(title="One", artist="A", bpm=124.0, key="8A", energy=0.4),
            _track(title="Two", artist="B", bpm=124.0, key="8B", energy=0.6),
            _track(title="Three", artist="C", bpm=124.0, key="8A", energy=0.8),
        ]
        curve = [0.4, 0.6, 0.8]
        assert score_set(tracks, curve) == pytest.approx(0.0)

    def test_sum_of_transitions(self) -> None:
        tracks = [
            _track(title="One", artist="A", bpm=120.0, key="8A", energy=0.4),
            _track(title="Two", artist="A", bpm=120.0, key="9A", energy=0.6),
            _track(title="Three", artist="B", bpm=127.2, key="9A", energy=0.6),
        ]
        curve = [0.4, 0.6, 0.8]
        expected = (
            transition_cost(tracks[0], tracks[1], 0.2)
            + transition_cost(tracks[1], tracks[2], 0.2)
        )
        assert score_set(tracks, curve) == pytest.approx(expected)
