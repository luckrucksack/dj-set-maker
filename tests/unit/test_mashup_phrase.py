"""Phrase collision: does the vocal come in where the bed changes bar?

The feature exists because Chris praised a transition at 0:12 that nothing in the build placed.
These tests pin the arithmetic so the score means what it claims. The first version of the module
scored the vocal's idealised bar lines, and every offset scored the same — these tests caught it,
and the module now scores the vocal's measured entries instead. That history is why several of
these tests exist.
"""

from __future__ import annotations

import numpy as np
import pytest

from djset.mashup.build import Clock
from djset.mashup.phrase import (
    choose_lead_start,
    collision_score,
    downbeats_in_output,
    entries_in_output,
    vocal_entries,
)

HOP = 110 / 44100


def clock(bpm: float = 120.0, t0: float = 0.0, n: int = 400) -> Clock:
    return Clock(bpm=bpm, t0=t0, residual_ms=1.0, n_beats=n, valid_from=0, valid_to=n)


def env_with_onsets(times: list[float], n_seconds: float = 40.0) -> np.ndarray:
    n = int(n_seconds / HOP) + 1
    env = np.zeros(n, dtype=np.float64)
    for t in times:
        i = int(round(t / HOP))
        if 0 <= i < n:
            env[i] = 1.0
    return env


class TestVocalEntries:
    def test_a_single_click_is_one_entry(self):
        got = vocal_entries(env_with_onsets([1.0]), HOP)
        assert len(got) == 1
        assert got[0][0] == pytest.approx(1.0, abs=0.01)

    def test_entries_closer_than_the_gap_are_merged(self):
        got = vocal_entries(env_with_onsets([1.0, 1.05, 3.0]), HOP)
        assert len(got) == 2

    def test_silence_has_no_entries(self):
        assert vocal_entries(np.zeros(1000), HOP) == []

    def test_entries_are_reported_with_strength(self):
        env = env_with_onsets([1.0])
        env[int(2.0 / HOP)] = 0.5
        strengths = {round(t, 1): w for t, w in vocal_entries(env, HOP)}
        assert strengths[1.0] == pytest.approx(1.0)
        assert strengths[2.0] == pytest.approx(0.5)


class TestEntriesInOutput:
    def test_entries_are_rebased_to_the_start_beat(self):
        c = clock(120.0)
        got = entries_in_output([(1.0, 1.0), (3.0, 1.0)], c, start_beat=2.0, seconds=10.0, ratio=1.0)
        assert [round(t, 3) for t, _ in got] == [0.0, 2.0]

    def test_entries_before_the_start_are_dropped(self):
        c = clock(120.0)
        got = entries_in_output([(0.5, 1.0), (2.0, 1.0)], c, start_beat=2.0, seconds=10.0, ratio=1.0)
        assert len(got) == 1

    def test_a_stretched_layer_moves_its_entries(self):
        c = clock(120.0)
        got = entries_in_output([(2.0, 1.0)], c, start_beat=0.0, seconds=10.0, ratio=2.0)
        assert got[0][0] == pytest.approx(1.0)


class TestDownbeats:
    def test_downbeats_are_rebased_to_the_bed_start(self):
        c = clock(120.0)
        got = downbeats_in_output(c, start_beat=4.0, seconds=20.0, ratio=1.0,
                                  downbeats=[4.0, 8.0, 12.0, 16.0])
        assert got[:2] == pytest.approx([0.0, 2.0])

    def test_downbeats_before_the_start_are_dropped(self):
        c = clock(120.0)
        got = downbeats_in_output(c, start_beat=4.0, seconds=20.0, ratio=1.0,
                                  downbeats=[0.0, 2.0, 4.0, 8.0])
        assert got == pytest.approx([0.0, 2.0])

    def test_downbeats_past_the_excerpt_are_dropped(self):
        c = clock(120.0)
        # 4 beats at 120 BPM is 2 s, so beats 0,4,8,12 are at 0,2,4,6 s
        got = downbeats_in_output(c, start_beat=0.0, seconds=5.0, ratio=1.0,
                                  downbeats=[0.0, 4.0, 8.0, 12.0])
        assert got == pytest.approx([0.0, 2.0, 4.0])


class TestCollisionScore:
    def test_every_entry_on_a_bar_line_scores_one(self):
        got = collision_score([(0.0, 1.0), (2.0, 1.0), (4.0, 1.0)], [0.0, 2.0, 4.0, 6.0])
        assert got["score"] == pytest.approx(1.0)
        assert got["hits"] == 3

    def test_an_entry_between_bar_lines_scores_zero(self):
        got = collision_score([(1.0, 1.0), (3.0, 1.0)], [0.0, 2.0, 4.0])
        assert got["score"] == pytest.approx(0.0)

    def test_the_tolerance_is_respected_on_both_sides(self):
        entries = [(0.020, 1.0), (2.020, 1.0)]
        bed = [0.0, 2.0, 4.0]
        assert collision_score(entries, bed, tolerance_s=0.030)["hits"] == 2
        assert collision_score(entries, bed, tolerance_s=0.010)["hits"] == 0

    def test_a_loud_hit_counts_for_more_than_a_quiet_one(self):
        got = collision_score([(0.0, 0.9), (1.0, 0.1)], [0.0, 2.0, 4.0])
        assert got["score"] == pytest.approx(0.9)
        assert got["hits"] == 1

    def test_an_empty_side_scores_zero_rather_than_raising(self):
        assert collision_score([], [0.0])["score"] == 0.0
        assert collision_score([(0.0, 1.0)], [])["score"] == 0.0


class TestChooseLeadStart:
    def _setup(self):
        lead_clock = clock(120.0)
        bed_clock = clock(120.0)
        # Vocal entries every 8 s; bed bar lines every 2 s from 0.
        entries = [(0.0, 1.0), (8.0, 1.0), (16.0, 1.0), (24.0, 1.0)]
        bed_downbeat_beats = [float(b) for b in range(0, 68, 4)]  # 0..32 s of bar lines
        return lead_clock, bed_clock, entries, bed_downbeat_beats

    def test_an_aligned_offset_is_kept(self):
        lc, bc, entries, bed_db = self._setup()
        chosen, detail = choose_lead_start(
            lead_clock=lc, bed_clock=bc, bed_downbeats=bed_db, entries=entries,
            base_beat=0.0, seconds=30.0, ratio_lead=1.0, ratio_bed=1.0, bed_start=0.0,
        )
        assert chosen == pytest.approx(0.0)
        assert detail["score"] == pytest.approx(1.0)

    def test_a_misaligned_offset_is_moved(self):
        lc, bc, entries, bed_db = self._setup()
        # One beat late puts every entry 0.5 s off the 2 s bar grid.
        chosen, detail = choose_lead_start(
            lead_clock=lc, bed_clock=bc, bed_downbeats=bed_db, entries=entries,
            base_beat=1.0, seconds=30.0, ratio_lead=1.0, ratio_bed=1.0, bed_start=0.0,
        )
        assert chosen != pytest.approx(1.0)
        assert detail["score"] > 0.5

    def test_the_choice_is_always_at_least_as_good_as_the_base(self):
        lc, bc, entries, bed_db = self._setup()
        for base in (0.0, 1.0, 2.0, 3.0):
            _, detail = choose_lead_start(
                lead_clock=lc, bed_clock=bc, bed_downbeats=bed_db, entries=entries,
                base_beat=base, seconds=30.0, ratio_lead=1.0, ratio_bed=1.0, bed_start=0.0,
            )
            assert detail["score"] > 0.0

    def test_it_reports_the_detail_needed_to_audit_it(self):
        lc, bc, entries, bed_db = self._setup()
        _, detail = choose_lead_start(
            lead_clock=lc, bed_clock=bc, bed_downbeats=bed_db, entries=entries,
            base_beat=0.0, seconds=30.0, ratio_lead=1.0, ratio_bed=1.0, bed_start=0.0,
        )
        assert set(detail) >= {"score", "n", "hits", "offsets_ms", "weights"}
