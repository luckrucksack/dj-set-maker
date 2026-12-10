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
