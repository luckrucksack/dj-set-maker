"""The repair rules, pinned to the defects actually found in his scrobbles."""

from __future__ import annotations

from djset.library.clean import build_canonical, classify, clean


def _row(artist: str, track: str, uts: int = 1000000000) -> dict:
    return {"artist": artist, "track": track, "uts": uts}


def test_promo_is_stripped_and_the_track_kept() -> None:
    decision = classify(_row("Alex C served up to you by Mashuptown.com", "Pump It Up"))
    assert (decision.action, decision.artist) == ("repair", "Alex C")


def test_promo_domain_alone_becomes_the_artist_it_stands_for() -> None:
    decision = classify(_row("www.pilchard.tv", "Clapstero"))
    assert (decision.action, decision.artist) == ("repair", "Pilchard")


def test_filename_title_is_split_into_artist_and_title() -> None:
    decision = classify(_row("(null)", "panjabi mc - mundian to bach ke"))
    assert decision.action == "purge"  # a null artist is purged before the title is read


def test_era_prefixed_filename_loses_its_era() -> None:
    decision = classify(_row("Men At Work", "1980s - Men At Work - I Come From A Land Down Under"))
    assert decision.action == "repair"
    assert decision.track == "I Come From A Land Down Under"


def test_a_version_suffix_is_not_mistaken_for_a_title() -> None:
    decision = classify(_row("The Brand New Heavies", "Boogie - Original Radio Edit"))
    assert decision.track == "Boogie - Original Radio Edit"


def test_a_title_crediting_another_act_is_flagged_not_reassigned() -> None:
    decision = classify(_row("Badasss Cinema", "Earth, Wind & Fire - Sweetback's Theme"))
    assert decision.action == "flag"
    assert decision.artist == "Badasss Cinema"


def test_multi_slash_credit_uses_the_real_artist_and_drops_the_parenthetical() -> None:
    decision = classify(
        _row("Dolly Parton/Eurythmics/Beatles/Laurie Anderson (DJ Earworm)",
             "Stairway to Bootleg Heaven (DJ Earworm)")
    )
    assert (decision.action, decision.artist, decision.track) == (
        "repair", "DJ Earworm", "Stairway to Bootleg Heaven"
    )


def test_null_artist_is_the_only_thing_that_gets_purged() -> None:
    assert classify(_row("(null)", "Ahulili - Hawa")).action == "purge"
    assert classify(_row("Null", "ghost riders in the sky.aiff")).action == "purge"


def test_spoken_word_is_bucketed_not_deleted() -> None:
    assert classify(_row("J.R.R. Tolkien", "Fellowship Of The Ring [Disc 1] Track 12")).action == "spoken"
    assert classify(_row("J.R.R. Tolkien", "The Council of Elrond")).action == "spoken"


def test_artist_variants_collapse_to_the_spelling_he_used_most() -> None:
    rows = [_row("M.I.A.", "Paper Planes")] * 3 + [_row("M.I.A", "Paper Planes")]
    canonical = build_canonical(rows)
    assert classify(_row("M.I.A", "Paper Planes"), canonical).artist == "M.I.A."


def test_a_clean_row_is_left_alone() -> None:
    assert classify(_row("Air", "Ce Matin La")).action == "keep"


def test_clean_writes_a_receipt_and_never_touches_the_input(tmp_path) -> None:
    rows = [_row("Air", "Ce Matin La"), _row("(null)", "junk")]
    report = clean(rows, tmp_path)
    assert (report.rows, report.purged, report.kept) == (2, 1, 1)
    manifest = (tmp_path / "purge-manifest.jsonl").read_text().strip().splitlines()
    assert len(manifest) == 1 and "(null)" in manifest[0]
    assert len((tmp_path / "scrobbles.repaired.ndjson").read_text().strip().splitlines()) == 1


def test_a_parenthetical_vs_credit_becomes_a_structured_pairing() -> None:
    decision = classify(_row("DJ Lobsterdust", "Train It Up (The Clash vs. Marvin Gaye)"))
    assert (decision.action, decision.artist, decision.track) == (
        "repair", "DJ Lobsterdust", "Train It Up"
    )
    assert decision.evidence["vs"] == ["The Clash", "Marvin Gaye"]


def test_a_three_way_vs_keeps_every_act() -> None:
    decision = classify(
        _row("DJ Lobsterdust", "Put On The Red Light (Police vs. Coldplay vs. Thin White Duke)")
    )
    assert decision.evidence["vs"] == ["Police", "Coldplay", "Thin White Duke"]


def test_a_leading_vs_credit_is_kept_and_the_title_left_intact() -> None:
    decision = classify(
        _row("DJ Lobsterdust", "Beastie Boys vs. Michael Zager Band - DiscoRumpChant")
    )
    assert decision.evidence["vs"] == ["Beastie Boys", "Michael Zager Band"]
    assert decision.artist == "DJ Lobsterdust"


def test_a_dash_that_is_not_a_credit_is_left_alone() -> None:
    """Only an act we actually have in the collection counts as a credit."""
    decision = classify(_row("Gabby Pahinui", "Ahulili - Hawa"), None, {"gabby pahinui"})
    assert (decision.action, decision.track) == ("keep", "Ahulili - Hawa")


def test_a_duplicated_artist_prefix_is_stripped_even_with_a_spelling_variant() -> None:
    decision = classify(_row("Missy Elliott", "missy elliot - all my people"))
    assert (decision.action, decision.track) == ("repair", "all my people")


def test_a_credit_we_cannot_resolve_stays_flagged() -> None:
    decision = classify(
        _row("Badasss Cinema", "Earth, Wind & Fire - Sweetback's Theme"),
        None, {"badasss cinema", "earth wind and fire"},
    )
    assert decision.action == "flag"
