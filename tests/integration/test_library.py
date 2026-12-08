"""The collection pipeline, end to end, on synthesised audio.

Every fixture here is built from ``tests/fixtures`` (the repo's ground-truth synthesiser), so the
expected BPM and key are true by construction and nothing is downloaded. The only external
programs are ``ffmpeg``/``fpcalc``, both of which the rest of the suite already requires; a test
that needs one skips cleanly when it is missing.

What these tests are actually protecting:

* the scan never writes to the source tree (a file's mtime and bytes are checked afterwards);
* a file with no confident identity is *quarantined with a reason*, never given a made-up MBID;
* a duplicate is found by audio similarity, not by filename, and ``--apply`` moves rather than
  deletes;
* ``place`` is a dry run until ``--apply``, hardlinks instead of copying when it can, and writes
  a rekordbox XML whose locations are percent-encoded;
* ``--write-tags`` never edits the source, because a hardlink is the same inode.
"""

from __future__ import annotations

import hashlib
import json
import shutil
import sqlite3
import subprocess
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest
from typing import Any, cast

from djset.cli import main
from djset.lastfm.records import Scrobble
from djset.library import (
    acoustid,
    acquire,
    analyze,
    catalog,
    dedupe,
    enrich,
    identify,
    musicbrainz,
    net,
    place,
    rekordbox,
    scan,
    sidecar,
)
from djset.library import deezer, lastfm_tags
from djset.errors import CredentialError
from djset.library.paths import paths as library_paths

pytestmark = pytest.mark.skipif(
    shutil.which("ffmpeg") is None or shutil.which("ffprobe") is None,
    reason="ffmpeg/ffprobe not installed",
)


class FakeHTTP:
    """Enough of PoliteHTTP for a caller that only reads its counters."""

    requests = 0
    cache_hits = 0


FAKE = cast(Any, FakeHTTP())


def _encode(source: Path, target: Path, *, codec: str, metadata: dict[str, str]) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    cmd = ["ffmpeg", "-v", "error", "-y", "-i", str(source)]
    if codec == "mp3":
        cmd += ["-c:a", "libmp3lame", "-b:a", "192k"]
    elif codec == "flac":
        cmd += ["-c:a", "flac"]
    for key, value in metadata.items():
        cmd += ["-metadata", f"{key}={value}"]
    cmd.append(str(target))
    subprocess.run(cmd, check=True, capture_output=True)


@pytest.fixture()
def tree(tmp_path: Path, fixtures_dir: Path) -> Path:
    """A tiny collection: one tagged album, one untagged loose file, one duplicate pair."""
    root = tmp_path / "source"
    album = root / "Herb Alpert" / "Whipped Cream & Other Delights (1965)"
    _encode(
        fixtures_dir / "click128.wav",
        album / "01 - A Taste of Honey.mp3",
        codec="mp3",
        metadata={
            "title": "A Taste of Honey",
            "artist": "Herb Alpert & The Tijuana Brass",
            "album": "Whipped Cream & Other Delights",
            "date": "1965",
            "track": "1/12",
        },
    )
    _encode(
        fixtures_dir / "prog_am_120.wav",
        root / "Esquivel" / "Space-Age Bachelor Pad Music (1994)" / "03 - Mucha Muchacha.flac",
        codec="flac",
        metadata={
            "title": "Mucha Muchacha",
            "artist": "Esquivel",
            "album": "Space-Age Bachelor Pad Music",
            "date": "1994",
            "track": "3/18",
        },
    )
    # The same audio twice: identical bytes in a junk folder, and a re-encode at 96 kbps.
    dupes = root / "_old_rips"
    dupes.mkdir()
    shutil.copy2(album / "01 - A Taste of Honey.mp3", dupes / "taste_honey_192.mp3")
    subprocess.run(
        ["ffmpeg", "-v", "error", "-y", "-i", str(album / "01 - A Taste of Honey.mp3"),
         "-c:a", "libmp3lame", "-b:a", "96k", str(dupes / "taste_honey_96.mp3")],
        check=True, capture_output=True,
    )
    # Something with no usable identity at all.
    _encode(
        fixtures_dir / "prog_c_128.wav",
        root / "loose" / "track01.wav",
        codec="wav",
        metadata={},
    )
    return root


@pytest.fixture()
def conn(tmp_path: Path):
    lib = library_paths(tmp_path / "home")
    connection = catalog.open_catalog(lib)
    yield connection, lib
    connection.close()


# --------------------------------------------------------------------------------- scan


def test_scan_indexes_audio_and_never_touches_the_source(tree: Path, conn):
    connection, lib = conn
    before = {
        path: (path.stat().st_size, path.stat().st_mtime_ns)
        for path in tree.rglob("*") if path.is_file()
    }
    report = scan.scan(connection, tree, jobs=2)
    assert report.added == 5
    assert report.decode_failed == 0

    after = {
        path: (path.stat().st_size, path.stat().st_mtime_ns)
        for path in tree.rglob("*") if path.is_file()
    }
    assert after == before, "scan must not modify the source tree"

    rows = list(catalog.iter_files(connection))
    assert len(rows) == 5
    assert all(row["content_hash"] for row in rows)
    assert all(row["duration_s"] and row["duration_s"] > 0 for row in rows)
    assert (lib.home / "catalog.db").exists()


def test_scan_flags_a_truncated_file(tree: Path, conn, fixtures_dir: Path):
    connection, _ = conn
    broken = tree / "loose" / "truncated.mp3"
    whole = (fixtures_dir / "click128.mp3").read_bytes()
    broken.write_bytes(whole[: int(len(whole) * 0.5)])
    report = scan.scan(connection, tree, jobs=2)
    assert report.decode_failed == 1
    # Match the file name, not the whole path: pytest's tmp_path contains the test's own name,
    # so a bare '%truncated%' matched every row in the catalog.
    row = connection.execute(
        "SELECT decode_ok, decode_error FROM file WHERE path LIKE '%/truncated.mp3'"
    ).fetchone()
    assert row is not None
    assert row["decode_ok"] == 0
    assert "truncated" in (row["decode_error"] or "").lower() or row["decode_error"]


# ----------------------------------------------------------------------------- identify


def test_identify_offline_stores_the_print_and_says_why_it_stopped(tree: Path, conn):
    connection, _ = conn
    scan.scan(connection, tree, jobs=2)
    report = identify.identify(connection, http=None, use_acoustid=True)
    assert report.resolved == 0
    assert report.unidentified == 5
    states = {
        row["state"]: row["reason"]
        for row in connection.execute("SELECT state, reason FROM identity")
    }
    assert set(states) == {"unidentified"}
    assert "no lookup available" in states["unidentified"]
    if acoustid.available():
        stored = connection.execute(
            "SELECT COUNT(*) AS n FROM file WHERE fp_value IS NOT NULL"
        ).fetchone()["n"]
        assert stored == 5


def test_identify_resolves_from_a_fingerprint_hit(tree: Path, conn, monkeypatch):
    connection, _ = conn
    scan.scan(connection, tree, jobs=2)
    monkeypatch.setattr(acoustid, "keys_from_env", lambda: ("app-key", None))
    monkeypatch.setattr(
        acoustid,
        "lookup",
        lambda *a, **k: [
            acoustid.AcoustIDHit("aid-1", 0.97, "mbid-taste", "A Taste of Honey",
                                 "Herb Alpert", None)
        ],
    )
    report = identify.identify(connection, http=FAKE, use_acoustid=True)
    assert report.resolved >= 1
    row = connection.execute(
        "SELECT i.state, i.method, i.recording_mbid FROM identity i "
        "JOIN file f USING(file_id) WHERE f.path LIKE '%A Taste of Honey%'"
    ).fetchone()
    assert (row["state"], row["method"], row["recording_mbid"]) == (
        "resolved", "acoustid", "mbid-taste"
    )
    claim = connection.execute(
        "SELECT source, value FROM claim WHERE field = 'recording_mbid'"
    ).fetchone()
    assert (claim["source"], claim["value"]) == ("acoustid", "mbid-taste")


def test_identify_calls_a_tie_ambiguous_instead_of_guessing(tree: Path, conn, monkeypatch):
    connection, _ = conn
    scan.scan(connection, tree, jobs=2)
    monkeypatch.setattr(acoustid, "keys_from_env", lambda: ("app-key", None))
    monkeypatch.setattr(
        acoustid,
        "lookup",
        lambda *a, **k: [
            acoustid.AcoustIDHit("aid-1", 0.95, "mbid-a", "Song", "Artist", None),
            acoustid.AcoustIDHit("aid-2", 0.95, "mbid-b", "Song", "Artist", None),
        ],
    )
    report = identify.identify(connection, http=FAKE, use_acoustid=True)
    assert report.ambiguous == 5
    row = connection.execute(
        "SELECT state, recording_mbid, reason FROM identity LIMIT 1"
    ).fetchone()
    assert row["state"] == "ambiguous"
    assert row["recording_mbid"] is None, "a tie must not pick a winner"
    assert "equally" in row["reason"]


def test_identify_uses_musicbrainz_text_when_there_is_no_print(tree: Path, conn, monkeypatch):
    connection, _ = conn
    scan.scan(connection, tree, jobs=2)
    monkeypatch.setattr(acoustid, "keys_from_env", lambda: (None, None))
    monkeypatch.setattr(
        musicbrainz,
        "search_recording",
        lambda http, *, artist, title, limit=5: [
            # length_ms=None: an unknown duration is not evidence against a candidate. A fixed
            # 30 s here would reject the 16 s fixture and make the test a length test.
            musicbrainz.Candidate("mbid-text", 0.93, title=title, artist=artist,
                                  length_ms=None)
        ],
    )
    report = identify.identify(connection, http=FAKE, use_acoustid=False)
    assert report.resolved == 5
    row = connection.execute(
        "SELECT method, recording_mbid FROM identity WHERE recording_mbid = 'mbid-text'"
    ).fetchone()
    assert row["method"] == "musicbrainz-text"


def test_identify_quarantines_when_nothing_passes_the_gate(tree: Path, conn, monkeypatch):
    connection, _ = conn
    scan.scan(connection, tree, jobs=2)
    monkeypatch.setattr(acoustid, "keys_from_env", lambda: (None, None))
    # Right title, wrong length: the duration gate is what stops this being accepted.
    monkeypatch.setattr(
        musicbrainz,
        "search_recording",
        lambda http, *, artist, title, limit=5: [
            musicbrainz.Candidate("mbid-far", 0.91, title=title, artist=artist,
                                  length_ms=300_000)
        ],
    )
    report = identify.identify(connection, http=FAKE, use_acoustid=False)
    assert report.quarantined == 5
    assert report.resolved == 0


# ------------------------------------------------------------------------------ enrich


def test_enrich_writes_claims_once_and_skips_on_the_second_run(tree: Path, conn, monkeypatch):
    connection, _ = conn
    scan.scan(connection, tree, jobs=2)
    identify.identify(connection, http=None)

    def fake_search(http, *, artist, title, limit=5):
        return [deezer.DeezerTrack(1, title, artist, "An Album", "USRC12345678", 118.0, -7.2,
                                   30.0, "1965-03-01", 1, 1, 9)]

    monkeypatch.setattr(deezer, "search", fake_search)
    monkeypatch.setattr(lastfm_tags, "track_info", lambda *a, **k: None)

    first = enrich.enrich(connection, http=FAKE, sources=("deezer",))
    assert first.claims > 0
    assert first.per_source["deezer"] == 5

    second = enrich.enrich(connection, http=FAKE, sources=("deezer",))
    assert second.claims == 0, "a source already asked must not be asked again"
    assert second.skipped["deezer"] == 5

    bpm = connection.execute(
        "SELECT value, source FROM claim WHERE field = 'bpm' LIMIT 1"
    ).fetchone()
    assert bpm["source"] == "deezer"
    assert json.loads(bpm["value"]) == 118.0


def test_enrich_records_a_missing_credential_as_disabled(tree: Path, conn):
    connection, _ = conn
    scan.scan(connection, tree, jobs=2)
    report = enrich.enrich(connection, http=FAKE, sources=("discogs",))
    assert "discogs" in report.disabled
    assert "DJSET_DISCOGS_TOKEN" in report.disabled["discogs"]
    assert report.claims == 0


# ----------------------------------------------------------------------------- analyze


def test_analyze_measures_what_the_fixture_promises(tree: Path, conn):
    connection, _ = conn
    scan.scan(connection, tree, jobs=2)
    report = analyze.analyze(connection)
    assert report.analyzed == 5
    assert report.failed == 0

    click = connection.execute(
        "SELECT a.* FROM analysis a JOIN file f USING(file_id) "
        "WHERE f.path LIKE '%A Taste of Honey%'"
    ).fetchone()
    assert click["bpm"] == pytest.approx(128.0, abs=0.5)
    assert click["lufs"] < 0
    assert click["true_peak_dbtp"] <= 0
    assert click["dr"] and click["dr"] > 0
    assert click["replaygain_db"] == pytest.approx(-18.0 - click["lufs"], abs=0.02)
    assert click["onset_energy"] and click["onset_energy"] > 0

    prog = connection.execute(
        "SELECT a.* FROM analysis a JOIN file f USING(file_id) "
        "WHERE f.path LIKE '%Mucha Muchacha%'"
    ).fetchone()
    assert prog["bpm"] == pytest.approx(120.0, abs=0.5)
    assert prog["key_name"] == "A minor"
    assert prog["camelot"] == "8A"
    assert prog["onset_profile"], "a beat grid must produce a per-bar profile"


def test_analyze_leaves_unmeasured_fields_null_and_says_why(tree: Path, conn):
    connection, _ = conn
    scan.scan(connection, tree, jobs=2)
    analyze.analyze(connection)
    row = connection.execute("SELECT * FROM analysis LIMIT 1").fetchone()
    for field in ("danceability", "voice", "genre_top", "mood"):
        assert row[field] is None, f"{field} has no licence-clean model yet and must stay NULL"


def test_dr_crest_of_a_sine_is_its_crest_factor():
    import numpy as np

    sr = 44100
    tone = 0.5 * np.sin(2 * np.pi * 440 * np.arange(sr * 9) / sr).astype(np.float32)
    assert analyze.dr_crest(tone, sr) == pytest.approx(3.01, abs=0.05)


# ------------------------------------------------------------------------------ dedupe


def test_dedupe_finds_both_kinds_of_duplicate(tree: Path, conn):
    connection, lib = conn
    scan.scan(connection, tree, jobs=2)
    # "Same recording at another bitrate" is a fingerprint question, and fingerprints are
    # stored by identify. Without this step dedupe can only see identical bytes — which is
    # exactly what the note in test_dedupe_says_when_it_has_no_fingerprints pins down.
    identify.identify(connection, http=None)
    report = dedupe.dedupe(connection, lib)
    assert report.exact_groups == 1
    assert report.same_recording_groups == 1
    assert report.redundant_files == 2

    keep = Path(report.groups[0].paths[report.groups[0].keep])
    assert "Whipped Cream" in str(keep), "the curated path is the one to keep"
    dropped = [Path(p).name for group in report.groups for p in group.as_dict()["drop"]]
    assert sorted(dropped) == ["taste_honey_192.mp3", "taste_honey_96.mp3"]


def test_dedupe_apply_moves_to_trash_and_keeps_every_byte(tree: Path, conn):
    connection, lib = conn
    scan.scan(connection, tree, jobs=2)
    identify.identify(connection, http=None)
    report = dedupe.dedupe(connection, lib, apply=True)
    assert report.applied == 2
    assert report.trash and Path(report.trash).is_dir()
    trashed = list(Path(report.trash).rglob("*.mp3"))
    assert len(trashed) == 2
    assert all(path.stat().st_size > 0 for path in trashed)
    missing = connection.execute(
        "SELECT COUNT(*) AS n FROM file WHERE missing_at IS NOT NULL"
    ).fetchone()["n"]
    assert missing == 2
    plan = connection.execute("SELECT kind, applied_at FROM plan").fetchone()
    assert plan["kind"] == "dedupe" and plan["applied_at"]


def test_dedupe_dry_run_moves_nothing(tree: Path, conn):
    connection, lib = conn
    scan.scan(connection, tree, jobs=2)
    identify.identify(connection, http=None)
    dedupe.dedupe(connection, lib)
    assert (tree / "_old_rips" / "taste_honey_96.mp3").exists()
    assert connection.execute("SELECT COUNT(*) AS n FROM plan").fetchone()["n"] == 0


def test_dedupe_says_when_it_has_no_fingerprints(tree: Path, conn):
    """A comparison that did not happen must not read as a clean bill of health."""
    connection, lib = conn
    scan.scan(connection, tree, jobs=2)
    report = dedupe.dedupe(connection, lib)
    assert report.exact_groups == 1, "identical bytes are still findable from sha256 alone"
    assert report.same_recording_groups == 0
    assert any("no fingerprints" in note for note in report.notes)


# ------------------------------------------------------------------------------- place


def test_place_is_a_dry_run_until_apply(tree: Path, conn, tmp_path: Path):
    connection, lib = conn
    scan.scan(connection, tree, jobs=2)
    analyze.analyze(connection)
    dest = tmp_path / "out"
    report = place.place(connection, dest, paths=lib)
    # 5 files on disk: 2 tagged originals, 1 byte-identical copy (same recording, so placed
    # once), 1 re-encode carrying the same tags (collision, so suffixed), 1 untagged loose file.
    assert report.planned == 3
    assert report.skipped_duplicate == 1
    assert report.collisions == 1
    assert report.skipped_unidentified == 1
    assert not dest.exists(), "a dry run must not create the destination"
    assert report.plan_digest and len(report.plan_digest) == 64
    assert all(" - " in Path(op.target).parent.name for op in report.ops)


def test_place_apply_links_and_writes_crates_and_rekordbox(tree: Path, conn, tmp_path: Path):
    connection, lib = conn
    scan.scan(connection, tree, jobs=2)
    analyze.analyze(connection)
    dest = tmp_path / "out"
    xml = dest / "rekordbox.xml"
    report = place.place(connection, dest, paths=lib, apply=True, rekordbox=xml)
    assert report.applied and report.linked == 3 and report.copied == 0

    placed = Path(
        dest / "Herb Alpert & The Tijuana Brass" / "1965 - Whipped Cream & Other Delights"
        / "01-01 - A Taste of Honey.mp3"
    )
    assert placed.exists()
    source = tree / "Herb Alpert" / "Whipped Cream & Other Delights (1965)" / "01 - A Taste of Honey.mp3"
    assert placed.stat().st_ino == source.stat().st_ino, "link mode must hardlink, not copy"

    crates = {
        p.relative_to(dest / "_crates").as_posix()
        for p in (dest / "_crates").rglob("*.m3u8")
    }
    # One crate per axis, filed under the axis name: everything, decade, tempo band, Camelot key.
    assert {"all.m3u8", "decade/1960s.m3u8", "bpm/120-129.m3u8", "key/A minor.m3u8"} <= crates
    decade = (dest / "_crates" / "decade" / "1960s.m3u8").read_text(encoding="utf-8")
    assert decade.count("\n") >= 2, "the 1960s crate must list the tracks, not just exist"

    parsed = ET.parse(xml).getroot()
    tracks = parsed.findall(".//COLLECTION/TRACK")
    assert len(tracks) == 3
    locations = [t.get("Location") or "" for t in tracks]
    assert all(loc.startswith("file://localhost/") for loc in locations)
    assert any("%20" in loc for loc in locations), "spaces must be percent-encoded"
    tonality = [t.get("Tonality") or "" for t in tracks]
    assert any(value.endswith(("A", "B")) for value in tonality), "key must be Camelot"
    assert parsed.find(".//PLAYLISTS/NODE/NODE") is not None


def test_place_write_tags_copies_and_leaves_the_source_untouched(
    tree: Path, conn, tmp_path: Path
):
    connection, lib = conn
    scan.scan(connection, tree, jobs=2)
    analyze.analyze(connection)
    source = tree / "Herb Alpert" / "Whipped Cream & Other Delights (1965)" / "01 - A Taste of Honey.mp3"
    before = hashlib.sha256(source.read_bytes()).hexdigest()

    dest = tmp_path / "out"
    report = place.place(connection, dest, paths=lib, apply=True, write_tags=True)
    assert report.mode == "copy"
    assert report.copied == 3 and report.linked == 0
    assert report.retagged == 3
    assert hashlib.sha256(source.read_bytes()).hexdigest() == before

    placed = dest / "Herb Alpert & The Tijuana Brass" / "1965 - Whipped Cream & Other Delights" / (
        "01-01 - A Taste of Honey.mp3"
    )
    assert placed.stat().st_ino != source.stat().st_ino


def test_place_suffixes_a_collision_instead_of_overwriting(tree: Path, conn, tmp_path: Path):
    """The fixture already holds a real collision: a 96 kbps re-encode carrying the same tags."""
    connection, lib = conn
    scan.scan(connection, tree, jobs=2)
    analyze.analyze(connection)
    dest = tmp_path / "out"
    report = place.place(connection, dest, paths=lib)
    targets = [op.target for op in report.ops if op.title == "A Taste of Honey"]
    assert len(targets) == 2, "the re-encode is a different recording and must still be placed"
    assert report.collisions == 1
    assert any("(2)" in target for target in targets)

    place.place(connection, dest, paths=lib, apply=True)
    kept, second = sorted(Path(t) for t in targets)
    assert kept.exists() and second.exists(), "neither recording may be lost"
    assert kept.stat().st_size != second.stat().st_size, "the 192 k original must survive intact"


# ----------------------------------------------------------------------------- sidecar


def test_sidecar_is_keyed_by_content_and_round_trips(tree: Path, conn):
    connection, lib = conn
    scan.scan(connection, tree, jobs=2)
    identify.identify(connection, http=None)
    analyze.analyze(connection)
    written = sidecar.write_many(connection, lib)
    assert written == 5, "every catalogued file gets its data written"
    files = list(lib.sidecars.rglob("*.json"))
    # Keyed by content hash, so the byte-identical copy shares its twin's sidecar: 5 rows,
    # 4 distinct recordings. That is the point of the key — one file's truth, not one path's.
    assert len(files) == 4
    payload = json.loads(files[0].read_text(encoding="utf-8"))
    assert payload["schema"] == sidecar.SIDECAR_SCHEMA
    assert payload["content_hash"] == files[0].stem
    assert "analysis" in payload and "claims" in payload


# --------------------------------------------------------------------------------- cli


def test_cli_library_status_json(tree: Path, tmp_path: Path, capsys):
    from djset.cli import main as cli_main

    home = tmp_path / "home"
    code = cli_main(["library", "scan", str(tree), "--home", str(home), "--jobs", "2"])
    assert code == 0
    capsys.readouterr()
    code = cli_main(["library", "status", "--home", str(home), "--json"])
    assert code == 0
    envelope = json.loads(capsys.readouterr().out)
    assert envelope["ok"] is True
    assert envelope["command"] == "library status"
    assert envelope["data"]["files"] == 5


def test_library_home_defaults_outside_any_checkout(monkeypatch, tmp_path: Path):
    monkeypatch.delenv("DJSET_LIBRARY_HOME", raising=False)
    lib = library_paths()
    repo_root = Path(__file__).resolve().parents[2]
    assert repo_root not in lib.home.parents
    assert "djset" in str(lib.home)


# ------------------------------------------------------------------ credentials in a URL


def test_a_client_key_never_reaches_the_cache_or_the_database_file(conn):
    """An AcoustID key travels in the query string; the catalog must not keep a copy of it."""
    connection, lib = conn
    key = "SENTINELKEY123"
    sent: list[str] = []

    def opener(url: str, timeout: float) -> tuple[int, bytes]:
        sent.append(url)
        return 200, b'{"status": "ok", "results": []}'

    http = net.PoliteHTTP(connection, opener=opener, sleep=lambda _s: None)
    url = f"https://api.acoustid.org/v2/lookup?client={key}&duration=30&fingerprint=AQAAAA"

    fetched = http.get(url, ttl_days=365)
    assert fetched.status == 200
    # The request that went out is the real one, key included.
    assert sent == [url]
    # What came back to the caller, and what is on disk, is not.
    assert key not in fetched.url
    rows = connection.execute("SELECT url FROM net_cache").fetchall()
    assert len(rows) == 1
    assert key not in rows[0]["url"]
    assert "client=" not in rows[0]["url"]
    assert "duration=30" in rows[0]["url"], "only the credential is stripped, not the query"

    # The stripped URL is still a working cache key: the second ask costs nothing.
    http.get(url, ttl_days=365)
    assert http.cache_hits == 1
    assert len(sent) == 1

    # The strongest form of the claim: not one byte of the key in the catalog's files.
    connection.commit()
    on_disk = [lib.catalog, Path(str(lib.catalog) + "-wal"), Path(str(lib.catalog) + "-shm")]
    blob = b"".join(f.read_bytes() for f in on_disk if f.exists())
    assert key.encode() not in blob


def test_cache_key_strips_only_credential_parameters():
    assert net.cache_key("https://x/y") == "https://x/y"
    assert net.cache_key("https://x/y?a=1&b=2") == "https://x/y?a=1&b=2"
    assert net.cache_key("https://x/y?client=abc&b=2") == "https://x/y?b=2"
    assert net.cache_key("https://x/y?token=abc&api_key=d&a=1") == "https://x/y?a=1"
    # Case does not get to hide a parameter from the scrubber.
    assert net.cache_key("https://x/y?API_KEY=abc&a=1") == "https://x/y?a=1"


def test_a_rejected_key_stops_identify_and_records_nothing(tree: Path, conn, monkeypatch):
    """A wrong key is a configuration error, not 6,500 files that failed to match."""
    connection, lib = conn
    scan.scan(connection, tree, jobs=2)
    secret = "a-key-that-was-never-registered"
    monkeypatch.setenv("DJSET_ACOUSTID_KEY", secret)
    # AcoustID's real answer to a bad key: HTTP 400 with a JSON body, not a 200.
    body = b'{"error": {"code": 4, "message": "invalid API key"}, "status": "error"}'
    http = net.PoliteHTTP(connection, opener=lambda _u, _t: (400, body), sleep=lambda _s: None)

    with pytest.raises(CredentialError) as caught:
        identify.identify(connection, http=http, use_musicbrainz=False, limit=1)

    message = str(caught.value)
    assert "DJSET_ACOUSTID_KEY" in message, message
    assert "invalid API key" in message, message
    assert caught.value.exit_code == 5
    # Nothing stamped as a miss, because nothing was actually looked at.
    assert connection.execute("SELECT COUNT(*) FROM identity").fetchone()[0] == 0
    # And the key did not reach the cache, in any form.
    urls = [row["url"] for row in connection.execute("SELECT url FROM net_cache")]
    assert urls, "the request should have been attempted"
    assert all(secret not in url for url in urls)


# ------------------------------------------------------------------ the acquisition list


def _play(artist: str, track: str, uts: int) -> Scrobble:
    return Scrobble(uts=uts, artist=artist, track=track)


def test_acquisition_puts_loved_first_then_plays_and_never_reshuffles() -> None:
    """The order is loved, then play count, then a tiebreak — not recency, and not chance."""
    scrobbles = (
        [_play("A", "one", 10)] * 3
        + [_play("B", "two", 1_200_000_000)] * 5
        + [_play("C", "three", 5)] * 1
        + [_play("D", "four", 1_300_000_000)] * 3
    )
    loved = [_play("C", "three", 5)]

    first = acquire.build(scrobbles, loved)
    assert [(e.artist, e.track) for e in first] == [
        ("C", "three"),   # loved, despite one play
        ("B", "two"),     # 5 plays
        ("A", "one"),     # 3 plays, tie with D broken by artist
        ("D", "four"),
    ]
    # Same input, same list — twice, in one process and with a fresh build.
    assert acquire.build(scrobbles, loved) == first
    assert acquire.build(list(reversed(scrobbles)), loved) == first


def test_undated_plays_are_counted_and_never_produce_a_date() -> None:
    """uts 1..29248 is a bulk import numbering rows; it must not read as 1970."""
    mixed = acquire.build(
        [_play("A", "x", 1), _play("A", "x", 2), _play("A", "x", 1_300_000_000)], []
    )[0]
    assert mixed.plays == 3
    assert (mixed.dated_plays, mixed.undated_plays) == (1, 2)
    assert mixed.dated == "mixed"
    # The dates come from the one dated play, not from the placeholders.
    assert (mixed.first_played, mixed.last_played) == ("2011-03-13", "2011-03-13")

    undated_only = acquire.build([_play("B", "y", 7)], [])[0]
    assert undated_only.plays == 1
    assert undated_only.dated == "undated"
    assert (undated_only.first_played, undated_only.last_played) == (None, None)

    dated_only = acquire.build([_play("C", "z", 1_200_000_000)], [])[0]
    assert dated_only.dated == "dated"
    assert (dated_only.first_played, dated_only.last_played) == ("2008-01-10", "2008-01-10")


def test_a_loved_track_never_scrobbled_is_still_on_the_list() -> None:
    entries = acquire.build([_play("A", "played", 1)], [_play("B", "wanted", 1)])
    assert [(e.artist, e.track, e.plays) for e in entries] == [("B", "wanted", 0), ("A", "played", 1)]


def test_pairs_the_catalog_already_resolves_are_not_on_the_shopping_list(tree: Path, conn) -> None:
    """Matching ignores case and doubled spaces — the real difference between a scrobble and a tag."""
    connection, _lib = conn
    scan.scan(connection, tree, jobs=2)
    file_id = connection.execute("SELECT file_id FROM file LIMIT 1").fetchone()[0]
    catalog.add_claim(connection, file_id=file_id, field="artist", value="Air",
                      source="tag", fetched_at="2026-12-08T00:00:00Z")
    catalog.add_claim(connection, file_id=file_id, field="title", value="Ce  Matin La",
                      source="tag", fetched_at="2026-12-08T00:00:00Z")

    owned = acquire.owned_pairs(connection)
    assert owned == {("Air", "Ce  Matin La")}

    entries = acquire.build(
        [_play("air", "ce matin la", 1), _play("Other", "Song", 1)], [], owned=owned
    )
    by_name = {(e.artist, e.track): e.in_library for e in entries}
    assert by_name == {("air", "ce matin la"): True, ("Other", "Song"): False}


def test_acquisition_files_are_written_private_and_parse_back(tmp_path: Path) -> None:
    lib = library_paths(tmp_path / "home")
    entries = acquire.build(
        [_play("Air", "Ce Matin La", 1_200_000_000)] * 2 + [_play("Air", "Ce Matin La", 4)],
        [],
    )
    markdown, spreadsheet = acquire.write(
        entries, lib, top=1,
        total_plays=3, dated_plays=2, undated_plays=1, loved_total=0, owned_count=0,
        generated="2026-12-08 00:00 UTC",
    )

    assert markdown == lib.home / "acquisition.md"
    assert spreadsheet == lib.home / "acquisition.csv"
    for path in (markdown, spreadsheet):
        assert path.stat().st_mode & 0o777 == 0o600, path
    # The library home is the test's tmp dir, never the checkout.
    assert not str(markdown).startswith(str(Path("djset").resolve()))

    header, *rows = spreadsheet.read_text().splitlines()
    assert header == "artist,track,plays,loved,first_played,last_played,dated/undated"
    assert rows == ["Air,Ce Matin La,3,false,2008-01-10,2008-01-10,mixed"]

    text = markdown.read_text()
    assert "undated" in text and "never" in text
    assert "| 1 | Air | Ce Matin La | 3 |" in text


def test_cli_acquire_regenerates_the_list_from_the_store(tmp_path: Path, capsys) -> None:
    """End to end: the command, the store, both files. No catalog, no network."""
    store_dir = tmp_path / "lastfm"
    store_dir.mkdir()
    (store_dir / "scrobbles.ndjson").write_text(
        "\n".join(
            json.dumps({"artist": "Air", "track": "Ce Matin La", "album": "", "uts": uts, "url": ""})
            for uts in (1, 2, 3, 1_200_000_000)
        )
        + "\n",
        encoding="utf-8",
    )
    (store_dir / "loved.json").write_text(
        json.dumps({"tracks": [{"artist": "Tosca", "track": "Worksong", "uts": 1_220_674_802}]}),
        encoding="utf-8",
    )

    code = main(
        [
            "library", "acquire",
            "--home", str(tmp_path / "lib"),
            "--lastfm-dir", str(store_dir),
            "--json",
        ]
    )
    assert code == 0
    payload = json.loads(capsys.readouterr().out)
    data = payload["data"]
    assert data["plays"] == 4
    assert data["entries"] == 2
    assert data["loved"] == 1
    assert data["undated_plays"] == 3
    assert [row["artist"] for row in data["top"]] == ["Tosca", "Air"]

    spreadsheet = Path(data["csv"])
    assert spreadsheet.parent == tmp_path / "lib"
    lines = spreadsheet.read_text().splitlines()
    # A loved track he never scrobbled is still worth acquiring, and its loved-record uts is the
    # date he loved it, not a play — so it gets no play date rather than a borrowed one.
    assert lines[1] == "Tosca,Worksong,0,true,,,undated"
    assert lines[2] == "Air,Ce Matin La,4,false,2008-01-10,2008-01-10,mixed"


def test_best_claim_settles_by_source_rank_not_by_confidence(tree: Path, conn) -> None:
    """The documented rule: manual > acoustid > … > filename. Confidence only breaks ties."""
    connection, _lib = conn
    scan.scan(connection, tree, jobs=2)
    file_id = connection.execute("SELECT file_id FROM file LIMIT 1").fetchone()[0]

    catalog.add_claim(connection, file_id=file_id, field="title", value="from deezer",
                      source="deezer", confidence=0.99, fetched_at="2026-12-08T00:00:00Z")
    # A human edit carries no score at all, and still wins.
    catalog.add_claim(connection, file_id=file_id, field="title", value="from chris",
                      source="manual", confidence=None, fetched_at="2026-12-07T00:00:00Z")
    catalog.add_claim(connection, file_id=file_id, field="title", value="from filename",
                      source="filename", confidence=1.0, fetched_at="2026-12-08T00:00:00Z")

    rows = connection.execute(
        "SELECT value, source FROM v_best_claim WHERE file_id = ? AND field = 'title'", (file_id,)
    ).fetchall()
    assert [tuple(row) for row in rows] == [("from chris", "manual")]

    # Two sources that agree are still one answer, not two rows.
    catalog.add_claim(connection, file_id=file_id, field="artist", value="Same",
                      source="tag", confidence=0.5, fetched_at="2026-12-08T00:00:00Z")
    catalog.add_claim(connection, file_id=file_id, field="artist", value="Same",
                      source="deezer", confidence=0.5, fetched_at="2026-12-08T00:00:00Z")
    rows = connection.execute(
        "SELECT value, source FROM v_best_claim WHERE file_id = ? AND field = 'artist'", (file_id,)
    ).fetchall()
    assert [tuple(row) for row in rows] == [("Same", "deezer")]
