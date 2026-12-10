"""The taste loop: the statistics must be right before any of it is trusted."""

from __future__ import annotations

import math

import pytest

from djset.taste import ledger
from djset.taste.validate import (
    auc,
    holm,
    min_n_for_significance,
    permutation_p,
    power_floor,
    validate,
)


class TestAuc:
    def test_perfect_separation_is_one(self) -> None:
        assert auc([3.0, 4.0], [1.0, 2.0]) == 1.0

    def test_perfect_inversion_is_zero(self) -> None:
        assert auc([1.0, 2.0], [3.0, 4.0]) == 0.0

    def test_no_signal_is_one_half(self) -> None:
        assert auc([1.0, 2.0], [1.0, 2.0]) == 0.5

    def test_ties_count_half(self) -> None:
        # 2 keepers x 1 reject: 1.0 beats 1.0 (tie -> .5), 2.0 beats 1.0 (win)
        assert auc([1.0, 2.0], [1.0]) == 0.75

    def test_empty_side_is_an_error(self) -> None:
        with pytest.raises(ValueError):
            auc([], [1.0])


class TestPower:
    def test_floor_matches_the_formula(self) -> None:
        # 2v2: 2 / C(4,2) = 2/6
        assert power_floor(2, 2) == pytest.approx(2 / math.comb(4, 2))
        # 4v4: 2 / C(8,4) = 2/70
        assert power_floor(4, 4) == pytest.approx(2 / math.comb(8, 4))

    def test_four_and_four_is_the_threshold(self) -> None:
        """The number worth telling him: 4 keepers and 4 rejects can reach p<0.05."""
        assert min_n_for_significance(0.05) == 4
        assert power_floor(3, 3) >= 0.05   # 2/20 = 0.10, cannot
        assert power_floor(4, 4) < 0.05    # 2/70 = 0.029, can


class TestPermutation:
    def test_perfect_separation_hits_the_floor(self) -> None:
        p, used, exact = permutation_p([10.0, 11.0, 12.0, 13.0], [1.0, 2.0, 3.0, 4.0])
        assert exact is True
        assert used == math.comb(8, 4)
        assert p == pytest.approx(power_floor(4, 4))

    def test_interleaved_data_is_not_significant(self) -> None:
        p, _used, exact = permutation_p([1.0, 3.0, 5.0, 7.0], [2.0, 4.0, 6.0, 8.0])
        assert exact is True
        assert p > 0.05

    def test_deterministic_on_repeat(self) -> None:
        a = permutation_p([5.0, 6.0], [1.0, 2.0, 3.0, 4.0])
        b = permutation_p([5.0, 6.0], [1.0, 2.0, 3.0, 4.0])
        assert a == b


class TestHolm:
    def test_known_example(self) -> None:
        got = holm({"a": 0.01, "b": 0.02, "c": 0.03, "d": 0.04})
        assert got["a"] == pytest.approx(0.04)
        assert got["b"] == pytest.approx(0.06)
        assert got["c"] == pytest.approx(0.06)
        assert got["d"] == pytest.approx(0.06)

    def test_monotone_and_capped(self) -> None:
        got = holm({"a": 0.001, "b": 0.9})
        assert all(0.0 <= v <= 1.0 for v in got.values())
        assert got["b"] >= got["a"]


class TestValidate:
    def test_refuses_to_conclude_when_underpowered(self) -> None:
        report = validate(
            [{"x": 10.0}, {"x": 11.0}],
            [{"x": 1.0}, {"x": 2.0}],
        )
        assert report.underpowered is True
        assert report.conclusive == []
        assert "Underpowered" in report.note
        # even a perfect separation cannot be called significant at 2v2
        assert report.results[0].auc == 1.0
        assert report.results[0].significant is False

    def test_concludes_when_powered(self) -> None:
        report = validate(
            [{"x": v} for v in (10.0, 11.0, 12.0, 13.0)],
            [{"x": v} for v in (1.0, 2.0, 3.0, 4.0)],
        )
        assert report.underpowered is False
        assert len(report.conclusive) == 1
        assert report.conclusive[0].direction == "higher in keepers"

    def test_constant_feature_is_skipped(self) -> None:
        report = validate(
            [{"x": 5.0}, {"x": 5.0}],
            [{"x": 5.0}, {"x": 5.0}],
        )
        assert report.results == []

    def test_missing_values_are_not_imputed(self) -> None:
        report = validate(
            [{"x": 1.0, "y": 2.0}, {"x": 2.0}],
            [{"x": 0.0, "y": 1.0}, {"x": 0.5}],
        )
        assert [r.name for r in report.results] == ["x"]

    def test_needs_both_sides(self) -> None:
        with pytest.raises(ValueError):
            validate([{"x": 1.0}], [])


class TestLedger:
    def test_round_trip(self, tmp_path) -> None:
        path = tmp_path / "ledger.jsonl"
        ledger.append(path, kind="shown", lead="a", bed="b", render="r.wav")
        ledger.append(path, kind="keep", lead="a", bed="b", why="a keeper")
        events = list(ledger.read(path))
        assert [e.kind for e in events] == ["shown", "keep"]
        assert events[1].why == "a keeper"

    def test_latest_verdict_wins(self, tmp_path) -> None:
        path = tmp_path / "ledger.jsonl"
        ledger.append(path, kind="keep", lead="a", bed="b")
        ledger.append(path, kind="reject", lead="a", bed="b", why="changed my mind")
        state = ledger.replay(path=path)
        assert state.keeps() == []
        assert state.rejects() == [("a", "b")]

    def test_shown_only_is_not_a_verdict(self, tmp_path) -> None:
        path = tmp_path / "ledger.jsonl"
        ledger.append(path, kind="shown", lead="a", bed="b")
        state = ledger.replay(path=path)
        assert state.shown_unjudged() == [("a", "b")]
        assert state.keeps() == [] and state.rejects() == []

    def test_implicit_rejects_respect_the_cutoff(self, tmp_path) -> None:
        path = tmp_path / "ledger.jsonl"
        ledger.append(path, kind="shown", lead="a", bed="b")
        state = ledger.replay(path=path)
        shown_at = state.rows[("a", "b")]["shown_at"]
        # a cutoff at the moment it was shown leaves it unlabelled
        assert ledger.implicit_rejects(state, shown_before=shown_at) == []
        # only a cutoff after it was shown turns silence into a reject
        assert ledger.implicit_rejects(state, shown_before="2099-01-01") == [("a", "b")]
        # a cutoff before it was shown cannot apply to it
        assert ledger.implicit_rejects(state, shown_before="1970-01-01") == []

    def test_implicit_rejects_requires_a_cutoff(self, tmp_path) -> None:
        path = tmp_path / "ledger.jsonl"
        ledger.append(path, kind="shown", lead="a", bed="b")
        with pytest.raises(ValueError, match="shown_before"):
            ledger.implicit_rejects(ledger.replay(path=path))

    def test_empty_side_is_refused(self, tmp_path) -> None:
        with pytest.raises(ValueError):
            ledger.append(tmp_path / "l.jsonl", kind="keep", lead="a", bed="  ")

    def test_malformed_line_is_a_hard_error(self, tmp_path) -> None:
        path = tmp_path / "ledger.jsonl"
        path.write_text('{"kind": "keep", "lead": "a", "bed": "b", "at": "x"}\nnot json\n')
        with pytest.raises(ValueError, match="not valid JSON"):
            list(ledger.read(path))

    def test_missing_file_reads_as_empty(self, tmp_path) -> None:
        assert list(ledger.read(tmp_path / "nope.jsonl")) == []

    def test_a_note_is_not_a_verdict_on_a_pairing(self, tmp_path) -> None:
        """Notes about a direction carry no lead/bed; they must not become a phantom pair.

        The real ledger holds one such line, and folding it in put a row keyed ("", "") with a
        verdict called "note" into the state the ranker reads.
        """
        path = tmp_path / "ledger.jsonl"
        path.write_text(
            '{"schema": 1, "kind": "note", "at": "2026-12-09T00:00:00+00:00", "why": "space purge",'
            ' "meta": {"family": "space-purge"}}\n'
        )
        events = list(ledger.read(path))
        assert len(events) == 1 and events[0].lead == "" and events[0].bed == ""
        state = ledger.replay(path=path)
        assert state.rows == {}

    def test_closed_directions_are_the_direction_closed_family(self, tmp_path) -> None:
        """The guard against rebuilding a question the ear already answered."""
        path = tmp_path / "ledger.jsonl"
        path.write_text(
            '{"schema": 1, "kind": "note", "lead": "daniel-johnston", "bed": null,'
            ' "at": "2026-12-09T00:57:34+00:00", "why": "closed as a mashup direction",'
            ' "meta": {"family": "direction-closed", "evidence": "0 of 18 stems"}}\n'
            '{"schema": 1, "kind": "note", "lead": null, "bed": null,'
            ' "at": "2026-12-09T00:59:47+00:00", "why": "space purge",'
            ' "meta": {"family": "space-purge"}}\n'
        )
        closed = ledger.closed_directions(path)
        assert [e.lead for e in closed] == ["daniel-johnston"]
        assert closed[0].meta["evidence"] == "0 of 18 stems"

    def test_closing_a_direction_writes_what_the_reader_reads(self, tmp_path) -> None:
        """The reader shipped without a writer, so the guard could only ever return nothing."""
        path = tmp_path / "ledger.jsonl"
        event = ledger.close_direction(
            path,
            direction="voicing-keyed post-pass mask",
            why="ceiling is 1.2 dB of a 17.6 dB target",
            evidence={"ceiling_db": "1.2"},
        )
        assert event.kind == "note"
        closed = ledger.closed_directions(path)
        assert [e.lead for e in closed] == ["voicing-keyed post-pass mask"]
        assert closed[0].meta["evidence"] == {"ceiling_db": "1.2"}
        # And it is not a verdict: a direction is not a pairing, so the replay stays empty.
        assert ledger.replay(path=path).rows == {}

    def test_closing_a_direction_demands_its_evidence(self, tmp_path) -> None:
        with pytest.raises(ValueError):
            ledger.close_direction(tmp_path / "l.jsonl", direction="x", why="  ")
        with pytest.raises(ValueError):
            ledger.close_direction(tmp_path / "l.jsonl", direction="  ", why="because")
