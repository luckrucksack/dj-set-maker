"""The naming standard, and the rule that a slot number is a name.

Both of these exist because of a specific failure. The separator drifted because four different
places formatted a title themselves. The slot rule exists because a rebuild overwrote keeper
002's source render: `02` had meant Barracuda vs. One of These Days, and a later build put
Bohemian vs. Alone Now in the same slot without saying so. The audio only survived because
keepers are copied rather than referenced.
"""

from __future__ import annotations

import json

import pytest

from djset.mashup.build import RENDERS_INDEX, guard_slot, record_slot
from djset.mashup.naming import filename, label, slug, slug_part, title_from_label


class TestNaming:
    def test_the_separator_is_vs_not_over(self):
        assert label("Barracuda", "One of These Days") == "Barracuda vs. One of These Days"

    def test_over_never_appears_as_a_separator(self):
        # The whole point of a single definition: no caller can reintroduce the old word.
        for lead, bed in [("Too Drunk to Fuck", "Whip It"), ("A", "B"), ("X", "Y")]:
            assert " over " not in label(lead, bed).lower()

    def test_label_strips_padding(self):
        assert label("  Barracuda  ", "  Whip It ") == "Barracuda vs. Whip It"

    def test_slug_is_hyphenated_and_lowercase(self):
        assert slug("Too Drunk to Fuck", "Whip It") == "too-drunk-to-fuck-vs-whip-it"

    def test_slug_drops_punctuation_that_would_break_a_filename(self):
        assert slug("Sigur Rós", "Tom's Diner") == "sigur-ros-vs-toms-diner"

    def test_slug_keeps_ampersand_as_a_word(self):
        assert slug_part("Earth & Fire") == "earth-and-fire"

    def test_filename_without_id(self):
        assert filename("Barracuda", "Whip It") == "barracuda-vs-whip-it.wav"

    def test_filename_with_keeper_id_is_zero_padded_by_the_caller(self):
        assert filename("Barracuda", "Whip It", "002") == "002-barracuda-vs-whip-it.wav"

    def test_label_round_trips(self):
        assert title_from_label(label("Barracuda", "One of These Days")) == (
            "Barracuda",
            "One of These Days",
        )

    def test_a_label_in_the_old_form_is_rejected_rather_than_half_parsed(self):
        with pytest.raises(ValueError, match="standard form"):
            title_from_label("Barracuda over One of These Days")

    def test_the_bed_side_may_itself_contain_the_word_vs(self):
        # "vs." is the first occurrence, not a greedy split.
        assert title_from_label("A vs. B vs. C") == ("A", "B vs. C")


class TestSlotGuard:
    def test_an_empty_directory_has_no_prior(self, tmp_path):
        assert guard_slot(tmp_path / "01-x.wav", "a", "b") is None

    def test_the_same_pairing_may_be_rewritten(self, tmp_path):
        out = tmp_path / "01-x.wav"
        record_slot(out, "a", "b", "deadbeef")
        prior = guard_slot(out, "a", "b")
        assert prior is not None and prior["sha256"] == "deadbeef"

    def test_a_different_pairing_in_an_occupied_slot_is_refused(self, tmp_path):
        out = tmp_path / "02-x.wav"
        record_slot(out, "barracuda", "floyd-days", "aa")
        with pytest.raises(ValueError, match="slot 02-x.wav is already barracuda vs. floyd-days"):
            guard_slot(out, "bohemian", "alone-now")

    def test_the_refusal_names_the_remedy(self, tmp_path):
        out = tmp_path / "02-x.wav"
        record_slot(out, "barracuda", "floyd-days", "aa")
        with pytest.raises(ValueError, match="give the new pairing a new number"):
            guard_slot(out, "bohemian", "alone-now")

    def test_the_index_is_a_file_beside_the_renders(self, tmp_path):
        out = tmp_path / "01-x.wav"
        record_slot(out, "a", "b", "aa")
        index = json.loads((tmp_path / RENDERS_INDEX).read_text())
        assert index["01-x.wav"]["lead"] == "a"

    def test_recording_two_slots_keeps_both(self, tmp_path):
        record_slot(tmp_path / "01-a.wav", "a", "b", "11")
        record_slot(tmp_path / "02-c.wav", "c", "d", "22")
        index = json.loads((tmp_path / RENDERS_INDEX).read_text())
        assert set(index) == {"01-a.wav", "02-c.wav"}
