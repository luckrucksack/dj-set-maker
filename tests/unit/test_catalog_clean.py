"""The catalog cleaner is the last tool that touches the only surviving record of the collection.

Its rules are small, so the tests pin the exact things that were wrong at some point: a credit tail
that was folded into a different recording, a misspelled spelling that won because it had more
plays, two different acts that collapsed into one, and a tally that double-counted the first
spelling. The source-file test is the one that matters most: nothing this tool does may write to
the archive it reads.

The module is loaded by path because ``djset.library.__init__`` imports librosa eagerly and the
venv is broken (numpy built for 3.14 under a 3.12 interpreter). The tool itself is stdlib-only by
design, which is why this works at all.
"""

from __future__ import annotations

import hashlib
import importlib.util
import json
import sys
from pathlib import Path

import pytest

MODULE_PATH = Path(__file__).resolve().parents[2] / "djset" / "library" / "catalog_clean.py"


@pytest.fixture(scope="module")
def cc():
    spec = importlib.util.spec_from_file_location("catalog_clean_under_test", MODULE_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def _row(artist: str, track: str, bucket: str = "music") -> dict:
    return {"artist": artist, "track": track, "bucket": bucket}


# --- normalise: what counts as spelling and what counts as identity -------------------------------


def test_normalise_folds_case_accents_ampersand_the_and_packaging_tails(cc):
    assert cc.normalise("ONE LOVE") == cc.normalise("One Love")
    assert cc.normalise("Édith Piaf") == cc.normalise("Edith Piaf")
    assert cc.normalise("Simon & Garfunkel") == cc.normalise("Simon and Garfunkel")
    assert cc.normalise("The Ventures") == cc.normalise("Ventures")
    assert cc.normalise("Song (feat. Someone)") == cc.normalise("Song")
    assert cc.normalise("Song [Remastered 2011]") == cc.normalise("Song")


def test_with_credit_is_a_different_recording(cc):
    # 'Pressure Drop [with Eric Clapton]' is a live guest version, not a spelling of 'Pressure
    # Drop'. Folding it made the catalog claim a recording that was never scrobbled.
    assert cc.normalise("Pressure Drop [with Eric Clapton]") != cc.normalise("Pressure Drop")
    rows = [_row("Toots and The Maytals", "Pressure Drop [with Eric Clapton]"),
            _row("Toots and The Maytals", "Pressure Drop")]
    catalog, merges, _, _ = cc.build(rows)
    assert len(catalog) == 2
    assert merges == []


# --- quarantine ----------------------------------------------------------------------------------


def test_positional_titles_quarantine_while_musical_titles_survive(cc):
    rows = [_row("JRR Tolken", "30 of 32", "spoken"),
            _row("Gorillaz", "5/4"), _row("Gorillaz", "5/4")]
    catalog, _, quarantined, stats = cc.build(rows)
    assert [q["track"] for q in quarantined] == ["30 of 32"]
    assert [(e.artist, e.track, e.plays) for e in catalog] == [("Gorillaz", "5/4", 2)]
    assert stats["total_plays"] == len(rows)


# --- winner selection ----------------------------------------------------------------------------


def test_winner_is_the_best_written_spelling_not_the_most_played(cc):
    rows = ([_row("Lucky Dube", "One love")] * 3) + [_row("Lucky Dube", "One Love")]
    catalog, merges, _, _ = cc.build(rows)
    assert len(catalog) == 1
    assert catalog[0].track == "One Love"
    assert catalog[0].plays == 4
    # The manifest must add up: the kept spelling's own plays plus the folded ones is the entry.
    assert merges[0]["kept"] == {"artist": "Lucky Dube", "track": "One Love", "plays": 1}
    assert merges[0]["folded"] == [{"artist": "Lucky Dube", "track": "One love", "plays": 3}]


def test_a_capitalised_stopword_mid_title_is_a_defect_not_a_virtue(cc):
    # Counting capitalised words scored 'We Got The Beat' (3 plays) above 'We Got the Beat' (30).
    # A stray capital on 'The' is the typo, so the well-formed spelling wins despite fewer plays.
    rows = ([_row("The Go-Go's", "We Got The Beat")] * 3
            + [_row("The Go-Go's", "We Got the Beat")] * 30)
    catalog, merges, _, _ = cc.build(rows)
    assert cc._defects("We Got The Beat") == 1
    assert cc._defects("We Got the Beat") == 0
    assert catalog[0].track == "We Got the Beat"
    assert catalog[0].plays == 33
    assert merges[0]["folded"] == [{"artist": "The Go-Go's", "track": "We Got The Beat",
                                    "plays": 3}]


def test_a_lowercase_title_is_not_more_well_formed_than_title_case(cc):
    # This pair was read as over-capitalisation winning. There is no stray capital in it: the kept
    # spelling is textbook title case (0 defects) and the 47-play one leaves two content words
    # lowercase ('is', 'light'), which is 2 defects. The well-formed spelling keeps the entry.
    assert cc._defects("What Is the Light?") == 0
    assert cc._defects("What is the light") == 2
    rows = ([_row("The Flaming Lips", "What is the light")] * 47
            + [_row("The Flaming Lips", "What Is the Light?")] * 4)
    catalog, _, _, _ = cc.build(rows)
    assert catalog[0].track == "What Is the Light?"
    assert catalog[0].plays == 51


def test_wording_differences_follow_the_archive_not_the_style_rule(cc):
    # 'The Sugar Rhyme' and 'Sugar Rhyme' are different wordings, not a case fix, so plays decide:
    # the archive's own habit is evidence, a well-formed title we invented is not.
    rows = ([_row("Bonobo", "Sugar Rhyme")] * 2 + [_row("Bonobo", "The Sugar Rhyme")] * 5)
    catalog, _, _, _ = cc.build(rows)
    assert catalog[0].track == "The Sugar Rhyme"
    assert catalog[0].plays == 7


def test_the_lowercase_accent_less_spelling_never_becomes_canonical(cc):
    rows = ([_row("Morcheeba", "rome wasn´t built in a day")] * 41
            + [_row("Morcheeba", "Rome Wasn't Built in a Day")] * 4)
    catalog, _, _, _ = cc.build(rows)
    assert catalog[0].track == "Rome Wasn't Built in a Day"


def test_well_formed_is_title_case_with_lowercase_stopwords(cc):
    assert cc._defects("Rome Wasn't Built in a Day") == 0
    assert cc._defects("rome wasn´t built in a day") == 4
    assert cc._defects("Give My Love to Rose [*]") == 1  # a token with no letters is not a word
    assert cc._defects("Master & Servant") == 0          # '&' is a conjunction, not noise
    assert cc._defects("Back to the Future: The Ride") == 0  # stopword after a colon capitalised


def test_apostrophes_are_punctuation_not_a_word_break(cc):
    assert cc.normalise("Rome Wasnt Built In A Day") == cc.normalise("Rome Wasn't Built in a Day")
    assert cc.normalise("Rock n Roll") == cc.normalise("Rock 'n' Roll")


# --- artist clustering ---------------------------------------------------------------------------


def test_artist_typos_cluster(cc):
    rows = [_row("Missy Elliott", "Work It"), _row("Missy Elliot", "Work It")]
    canon = cc.cluster_artists(rows)
    assert canon["Missy Elliot"] == "Missy Elliott"


def test_proven_different_acts_are_not_clustered(cc):
    # The Beastles is dj BC's Beatles/Beastie Boys mashup project. One edit apart, different act.
    rows = [_row("The Beatles", "Let It Be"), _row("The Beastles", "Tripper Trouble")]
    canon = cc.cluster_artists(rows)
    assert canon["The Beastles"] == "The Beastles"
    catalog, _, _, stats = cc.build(rows)
    assert {e.artist for e in catalog} == {"The Beatles", "The Beastles"}
    assert stats["distinct_acts_kept_apart"] == [["beastles", "beatles"]]


def test_a_leading_the_must_agree_on_a_one_word_act(cc):
    # Stripping 'The' as noise joined Lion to The Lions — two different acts.
    rows = [_row("Lion", "Four Miles Brothers"), _row("The Lions", "Think (About it)")]
    canon = cc.cluster_artists(rows)
    assert canon["Lion"] == "Lion"
    assert canon["The Lions"] == "The Lions"

    # A multi-word credit is still repaired: 'Staples Singers' is the Staple Singers.
    rows = [_row("The Staple Singers", "I'll Take You There"),
            _row("Staples Singers", "I'll Take You There")]
    canon = cc.cluster_artists(rows)
    assert canon["Staples Singers"] == "The Staple Singers"


def test_a_part_marker_makes_it_a_different_act(cc):
    # Big Audio Dynamite II is Mick Jones's later band (1994-97), not a spelling of Big Audio
    # Dynamite ('This Is Big Audio Dynamite', 1985).
    rows = [_row("Big Audio Dynamite", "The Bottom Line"),
            _row("Big Audio Dynamite II", "Looking for a Song")]
    canon = cc.cluster_artists(rows)
    assert canon["Big Audio Dynamite II"] == "Big Audio Dynamite II"
    assert canon["Big Audio Dynamite"] == "Big Audio Dynamite"


# --- the archive ---------------------------------------------------------------------------------


def test_source_files_are_byte_identical_after_a_run(cc, tmp_path):
    source = tmp_path / "repair"
    source.mkdir()
    music = source / "scrobbles.repaired.ndjson"
    music.write_text("\n".join(json.dumps(r) for r in [
        _row("Lucky Dube", "One love"),
        _row("Lucky Dube", "One Love"),
        _row("JRR Tolken", "30 of 32", "spoken"),
    ]) + "\n", encoding="utf-8")
    spoken = source / "spoken-word.json"
    spoken.write_text(json.dumps([_row("JRR Tolken", "Chapter 01 - 01 The Departure", "spoken")]),
                      encoding="utf-8")
    before = {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in (music, spoken)}

    out = tmp_path / "catalog"
    assert cc.main(["--source", str(source), "--out", str(out)]) == 0

    after = {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in (music, spoken)}
    assert after == before
    for name in ("catalog.json", "merge-manifest.jsonl", "quarantine.jsonl", "report.md"):
        assert (out / name).exists(), name


def test_dry_run_writes_nothing(cc, tmp_path):
    source = tmp_path / "repair"
    source.mkdir()
    (source / "scrobbles.repaired.ndjson").write_text(
        json.dumps(_row("Lucky Dube", "One love")) + "\n", encoding="utf-8")
    out = tmp_path / "catalog"
    assert cc.main(["--source", str(source), "--out", str(out), "--dry-run"]) == 0
    assert not out.exists()


def test_every_row_is_accounted_for(cc):
    # The invariant that makes a cleaner safe on a dead collection: rows in == plays accounted for,
    # across merges, quarantine and spoken-word rows alike.
    rows = ([_row("Lucky Dube", "One love")] * 3 + [_row("Lucky Dube", "One Love")]
            + [_row("JRR Tolken", f"{n:02d} of 32", "spoken") for n in range(1, 6)]
            + [_row("Missy Elliott", "Work It"), _row("Missy Elliot", "Work It")]
            + [_row("Author", "Ch 03 - A Short Rest", "spoken")])
    _, merges, quarantined, stats = cc.build(rows)
    assert stats["rows_in"] == len(rows)
    assert stats["total_plays"] == len(rows)
    assert stats["merges"] == len(merges)
    assert stats["quarantined"] == len(quarantined) == 5
