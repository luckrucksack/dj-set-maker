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
from djset.errors import LibraryError
from djset.library import verify as libverify
from djset.lastfm.records import Scrobble
from djset.library import (
    acoustid,
    acquire,
    analyze,
    catalog,
    credentials,
    dedupe,
    enrich,
    fetch as libfetch,
    identify,
    itunes,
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

@pytest.fixture(autouse=True)
def _isolated_credentials(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """No test may read the real key store or inherit a key from the developer's shell."""
    monkeypatch.setenv("DJSET_CREDENTIALS_DIR", str(tmp_path / "credentials"))
    monkeypatch.delenv("DJSET_ACOUSTID_KEY", raising=False)
    monkeypatch.delenv("DJSET_ACOUSTID_USER", raising=False)
    return tmp_path / "credentials"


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
    monkeypatch.setattr(acoustid, "keys", lambda: ("app-key", None))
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
    monkeypatch.setattr(acoustid, "keys", lambda: ("app-key", None))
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
    monkeypatch.setattr(acoustid, "keys", lambda: (None, None))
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
    monkeypatch.setattr(acoustid, "keys", lambda: (None, None))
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


# ------------------------------------------------------------------------ credentials & fetch


def test_credentials_are_written_0600_and_read_back(tmp_path: Path) -> None:
    written = credentials.save("acoustid", {"application": "APPKEY12345", "user": "USERKEY9876"})
    assert written.stat().st_mode & 0o777 == 0o600
    assert written.parent.stat().st_mode & 0o777 == 0o700
    assert credentials.load("acoustid") == {"application": "APPKEY12345", "user": "USERKEY9876"}
    assert credentials.insecure("acoustid") is False
    # Redaction keeps two keys distinguishable without printing either.
    assert "USERKEY9876" not in credentials.redact("USERKEY9876")


def test_the_environment_overrides_the_file(monkeypatch: pytest.MonkeyPatch) -> None:
    credentials.save("acoustid", {"application": "FROM-FILE", "user": "USER-FROM-FILE"})
    assert acoustid.keys() == ("FROM-FILE", "USER-FROM-FILE")
    monkeypatch.setenv("DJSET_ACOUSTID_KEY", "FROM-ENV")
    assert acoustid.keys() == ("FROM-ENV", "USER-FROM-FILE")


def test_a_lookup_carries_both_keys_and_leaves_neither_in_the_catalog(conn) -> None:
    """The proof that is possible without an approved application: the request, and the database."""
    connection, _ = conn
    seen: list[str] = []

    def opener(url: str, timeout: float) -> tuple[int, bytes]:
        seen.append(url)
        return 200, json.dumps({"status": "ok", "results": []}).encode()

    http = net.PoliteHTTP(connection, opener=opener, sleep=lambda _s: None)
    acoustid.lookup(
        http,
        fingerprint=acoustid.Fingerprint(30.0, "AQADtEmi"),
        client_key="APPLICATIONKEY11",
        user_key="USERKEY22",
    )
    assert len(seen) == 1
    assert "client=APPLICATIONKEY11" in seen[0]
    assert "user=USERKEY22" in seen[0]

    # A credential in a URL must not reach the database that gets copied and backed up.
    connection.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    db_path = Path(str(connection.execute("PRAGMA database_list").fetchone()[2]))
    assert db_path.exists()
    raw = db_path.read_bytes()
    assert b"api.acoustid.org" in raw, "the request should be cached, so the check is meaningful"
    for secret in (b"APPLICATIONKEY11", b"USERKEY22"):
        assert secret not in raw, f"{secret!r} reached catalog.db"


def test_acoustid_code_21_warns_once_and_does_not_stop_the_run(
    tree: Path, conn, monkeypatch: pytest.MonkeyPatch
) -> None:
    """user_key_required is mandatory from 2027-01-01: a warning today, never a fatal stop."""
    connection, _ = conn
    scan.scan(connection, tree, jobs=2)
    calls = {"n": 0}

    def refuse(*_args: Any, **_kwargs: Any):
        calls["n"] += 1
        raise acoustid.LookupRefused("user_key_required", code=21)

    monkeypatch.setattr(acoustid, "keys", lambda: ("app-key", None))
    monkeypatch.setattr(acoustid, "lookup", refuse)

    report = identify.identify(connection, http=FAKE, use_acoustid=True, use_musicbrainz=False)
    # Warned once, then the run carries on without fingerprint lookups.
    assert report.acoustid_user_required == 1
    assert report.no_acoustid_user is True
    assert calls["n"] == 1
    assert report.unidentified == 5


def _itunes_hit(artist: str, track: str, *, track_id: int = 1, album: str = "Album") -> dict[str, Any]:
    return {
        "trackId": track_id,
        "artistName": artist,
        "trackName": track,
        "collectionName": album,
        "previewUrl": f"https://audio.example/{track_id}.m4a",
        "trackTimeMillis": 30000,
        "primaryGenreName": "Pop",
    }


def test_itunes_accepts_an_exact_match() -> None:
    decision = itunes.decide("Walter Wanderley", "Baia", [_itunes_hit("Walter Wanderley", "Baia")])
    assert decision.accepted
    assert decision.chosen is not None and decision.chosen.preview_url.endswith("1.m4a")


def test_itunes_will_not_take_a_superset_title() -> None:
    """``Django`` must not match ``Django's Tiger``. Containment scored this 0.97 once."""
    decision = itunes.decide(
        "Django Reinhardt", "DJango", [_itunes_hit("Django Reinhardt", "Django's Tiger")]
    )
    assert decision.state == "ambiguous"
    assert "0.7" in decision.reason or "0.6" in decision.reason


def test_itunes_names_a_cover_instead_of_taking_it() -> None:
    decision = itunes.decide(
        "Black Sabbath", "Paranoid", [_itunes_hit("Vitamin String Quartet", "Paranoid")]
    )
    assert decision.state == "ambiguous"
    assert "cover" in decision.reason


def test_itunes_treats_two_listings_of_one_recording_as_one() -> None:
    decision = itunes.decide(
        "Air",
        "Ce Matin La",
        [
            _itunes_hit("Air", "Ce Matin-Là", track_id=1, album="Moon Safari"),
            _itunes_hit("Air", "Ce matin-là", track_id=2, album="Music for Films"),
        ],
    )
    assert decision.accepted


def test_itunes_prefers_the_plain_title_over_the_decorated_one() -> None:
    decision = itunes.decide(
        "Air",
        "Ce Matin La",
        [
            _itunes_hit("Air", 'Ce matin-là (From "L\'uomo in più") [Demo 2]', track_id=9),
            _itunes_hit("Air", "Ce Matin-Là", track_id=1, album="Moon Safari"),
        ],
    )
    assert decision.accepted
    assert decision.chosen is not None and decision.chosen.track_id == 1


def test_itunes_treats_a_spacing_variant_as_the_same_artist() -> None:
    """Measured on the real list: 'Long Beach Dub All Stars' vs 'Long Beach Dub Allstars'."""
    decision = itunes.decide(
        "Long Beach Dub All Stars", "Sunny Hours", [_itunes_hit("Long Beach Dub Allstars", "Sunny Hours")]
    )
    assert decision.accepted


def test_itunes_treats_a_doubled_act_name_as_one_recording() -> None:
    """A scrobble artefact produced 'Joe Strummer & Joe Strummer & The Mescaleros'."""
    decision = itunes.decide(
        "Joe Strummer",
        "Redemption Song",
        [
            _itunes_hit("Joe Strummer & The Mescaleros", "Redemption Song", track_id=1),
            _itunes_hit("Joe Strummer & Joe Strummer & The Mescaleros", "Redemption Song", track_id=2),
        ],
    )
    assert decision.accepted


def test_itunes_takes_the_plain_master_when_one_recording_is_listed_four_ways() -> None:
    """A guest credit spelled two ways is one recording; a compilation is not a better master.

    The four listings and their fields are the live ones for ``Sounds from the Ground — Move On``:
    two spellings of the credit on the album, a remaster, and a greatest-hits cut that scores 1.00
    on exact credit because its artist string drops the guest. It was refused as an ambiguity for
    two sessions. The fix is identity (which act, which title) and packaging (which master), not a
    threshold moved until the row resolved.
    """
    hits = [
        _itunes_hit("Sounds from the Ground & Taz", "Move On", album="Luminal", track_id=35757804),
        _itunes_hit(
            "Sounds from the Ground & Taz", "Move On", album="Luminal (Remastered)", track_id=452996441
        ),
        _itunes_hit(
            "Sounds From The Ground / Taz Alexander", "Move On", album="Luminal", track_id=311879920
        ),
        _itunes_hit(
            "Sounds from the Ground", "Move On (feat. Taz)", album="20 Years of the Best",
            track_id=1560792123,
        ),
    ]
    decision = itunes.decide("Sounds from the Ground", "Move On", hits)
    assert decision.state == "accepted", decision.reason
    assert decision.chosen is not None
    assert decision.chosen.track == "Move On", "an undecorated title, not '(feat. Taz)'"
    assert decision.chosen.album == "Luminal", "the album, not the remaster or the compilation"
    assert decision.chosen.track_id == 35757804, "the plain album listing, deterministically"


def test_itunes_still_takes_a_compilation_when_it_is_the_only_listing() -> None:
    """Preferring the plain master must never refuse the only copy of a track."""
    decision = itunes.decide(
        "Sounds from the Ground", "Move On",
        [_itunes_hit("Sounds from the Ground", "Move On (feat. Taz)", album="20 Years of the Best",
                     track_id=1560792123)],
    )
    assert decision.state == "accepted", decision.reason
    assert decision.chosen.album == "20 Years of the Best"


def test_itunes_says_when_results_carried_no_preview() -> None:
    hit = _itunes_hit("Air", "Ce Matin La")
    hit.pop("previewUrl")
    decision = itunes.decide("Air", "Ce Matin La", [hit])
    assert decision.state == "no_preview"


def _fake_itunes(connection, payloads: dict[str, list[dict[str, Any]]], audio: bytes = b"ID3-audio"):
    def opener(url: str, timeout: float) -> tuple[int, bytes]:
        if "itunes.apple.com/search" in url:
            body = {"resultCount": 0, "results": []}
            for needle, rows in payloads.items():
                if needle in url:
                    body = {"resultCount": len(rows), "results": rows}
                    break
            return 200, json.dumps(body).encode()
        return 200, audio

    return net.PoliteHTTP(connection, opener=opener, sleep=lambda _s: None)


def _entry(artist: str, track: str, plays: int = 10, loved: bool = False) -> acquire.Entry:
    return acquire.Entry(
        artist=artist, track=track, plays=plays, dated_plays=plays, undated_plays=0,
        loved=loved, first_uts=1_200_000_000, last_uts=1_200_000_000,
    )


def test_fetch_writes_audio_and_a_sidecar_that_names_the_row(conn) -> None:
    connection, lib = conn
    http = _fake_itunes(connection, {"walter": [_itunes_hit("Walter Wanderley", "Baia", track_id=7)]})
    report = libfetch.fetch([_entry("Walter Wanderley", "Baia", plays=89, loved=True)], lib, http)

    assert (report.fetched, report.ambiguous, report.not_found) == (1, 0, 0)
    audio = list(libfetch.previews_dir(lib).glob("*.m4a"))
    assert len(audio) == 1
    assert audio[0].stat().st_mode & 0o777 == 0o600
    assert audio[0].read_bytes() == b"ID3-audio"

    sidecar = json.loads(audio[0].with_suffix(".json").read_text())
    assert sidecar["state"] == "accepted"
    assert sidecar["source"] == "itunes-preview"      # a preview, not a claim about the track
    assert sidecar["acquisition"] == {
        "rank": 1, "artist": "Walter Wanderley", "track": "Baia", "plays": 89, "loved": True,
    }
    assert sidecar["match"]["itunes_track_id"] == 7
    assert sidecar["file"]["sha256"]


def test_fetch_is_resumable_and_never_writes_the_same_preview_twice(conn) -> None:
    connection, lib = conn
    payloads = {"walter": [_itunes_hit("Walter Wanderley", "Baia", track_id=7)]}
    entries = [_entry("Walter Wanderley", "Baia")]

    first = libfetch.fetch(entries, lib, _fake_itunes(connection, payloads))
    assert first.fetched == 1
    second = libfetch.fetch(entries, lib, _fake_itunes(connection, payloads))
    assert (second.fetched, second.already) == (0, 1)

    # A second row that resolves to the same preview is recorded, not downloaded again.
    twin = _fake_itunes(connection, {"baia": [_itunes_hit("Walter Wanderley", "Baia", track_id=7)]})
    report = libfetch.fetch([_entry("Walter Wanderley", "Baia (Remaster)")], lib, twin)
    assert report.duplicates == 1
    assert len(list(libfetch.previews_dir(lib).glob("*.m4a"))) == 1


def test_fetch_dry_run_writes_nothing(conn) -> None:
    connection, lib = conn
    http = _fake_itunes(connection, {"walter": [_itunes_hit("Walter Wanderley", "Baia", track_id=7)]})
    report = libfetch.fetch([_entry("Walter Wanderley", "Baia")], lib, http, dry_run=True)
    assert report.fetched == 1
    assert not libfetch.previews_dir(lib).exists()


def test_fetch_names_an_ambiguous_row_and_leaves_it_without_audio(conn) -> None:
    connection, lib = conn
    http = _fake_itunes(connection, {"paranoid": [_itunes_hit("Vitamin String Quartet", "Paranoid")]})
    report = libfetch.fetch([_entry("Black Sabbath", "Paranoid")], lib, http)

    assert (report.fetched, report.ambiguous) == (0, 1)
    assert report.ambiguous_rows[0]["artist"] == "Black Sabbath"
    assert "cover" in report.ambiguous_rows[0]["reason"]
    assert list(libfetch.previews_dir(lib).glob("*.m4a")) == []
    sidecar = next(libfetch.previews_dir(lib).glob("*.json"))
    assert json.loads(sidecar.read_text())["state"] == "ambiguous"


def test_cli_credentials_set_reads_stdin_and_never_echoes_the_key(
    monkeypatch: pytest.MonkeyPatch, capsys
) -> None:
    import io
    import sys as _sys

    monkeypatch.setattr(_sys, "stdin", io.StringIO("SECRETUSERKEY\n"))
    code = main(["library", "credentials", "set", "acoustid", "user"])
    assert code == 0
    out = capsys.readouterr().out
    assert "SECRETUSERKEY" not in out
    assert credentials.load("acoustid")["user"] == "SECRETUSERKEY"
    assert credentials.path("acoustid").stat().st_mode & 0o777 == 0o600


def test_fetch_stops_before_a_download_when_disk_is_low(conn) -> None:
    """Disk is the binding limit: stop before the write, never during it."""
    connection, lib = conn
    http = _fake_itunes(connection, {"walter": [_itunes_hit("Walter Wanderley", "Baia", track_id=7)]})
    report = libfetch.fetch(
        [_entry("Walter Wanderley", "Baia")], lib, http,
        min_free_bytes=3 * 1024**3,
        free_bytes=lambda: 1 * 1024**3,
    )
    assert report.stopped_for_disk is True
    assert report.fetched == 0
    assert report.remaining == 1
    directory = libfetch.previews_dir(lib)
    assert list(directory.glob("*.m4a")) == []
    assert list(directory.glob("*.part")) == []          # nothing half-written


def test_a_disk_stop_is_a_pause_not_a_restart(conn) -> None:
    connection, lib = conn
    payloads = {"walter": [_itunes_hit("Walter Wanderley", "Baia", track_id=7)]}
    entries = [_entry("Walter Wanderley", "Baia")]

    first = libfetch.fetch(entries, lib, _fake_itunes(connection, payloads),
                           min_free_bytes=3 * 1024**3, free_bytes=lambda: 1024**3)
    assert first.fetched == 0

    second = libfetch.fetch(entries, lib, _fake_itunes(connection, payloads),
                            min_free_bytes=3 * 1024**3, free_bytes=lambda: 50 * 1024**3)
    assert (second.fetched, second.stopped_for_disk) == (1, False)


def test_a_pruned_preview_keeps_its_row_its_features_and_its_place_in_the_list(conn) -> None:
    """Previews are disposable; the catalog row, the features and the list are the artifact."""
    connection, lib = conn
    http = _fake_itunes(connection, {"walter": [_itunes_hit("Walter Wanderley", "Baia", track_id=7)]})
    libfetch.fetch([_entry("Walter Wanderley", "Baia", plays=89)], lib, http)
    audio = next(libfetch.previews_dir(lib).glob("*.m4a"))
    sidecar = audio.with_suffix(".json")

    scan.scan(connection, libfetch.previews_dir(lib), jobs=1)
    row = catalog.file_by_path(connection, audio)
    assert row is not None
    catalog.set_analysis(
        connection, str(row["file_id"]),
        {"bpm": 123.4, "camelot": "8A", "analyzed_at": "2026-12-08T00:00:00+00:00"},
    )
    # The fake audio carries no tags, so give the catalog the claims a real preview would have.
    for field, value in (("artist", "Walter Wanderley"), ("title", "Baia")):
        catalog.add_claim(connection, file_id=str(row["file_id"]), field=field, value=value,
                          source="tag", confidence=1.0, fetched_at="2026-12-08T00:00:00+00:00")
    connection.commit()
    owned_before = acquire.owned_pairs(connection)
    assert ("Walter Wanderley", "Baia") in owned_before, "the pair is known to the catalog"

    pruned = libfetch.prune_previews(lib)
    assert pruned.files == 1
    assert pruned.bytes > 0
    assert not audio.exists()
    assert sidecar.exists(), "the provenance outlives the audio"

    assert catalog.file_by_path(connection, audio) is not None, "the catalog row stays"
    stored = connection.execute(
        "SELECT bpm, camelot FROM analysis WHERE file_id = ?", (str(row["file_id"]),)
    ).fetchone()
    assert (stored["bpm"], stored["camelot"]) == (123.4, "8A"), "the features stay"
    assert acquire.owned_pairs(connection) == owned_before, "the list is unchanged"


def test_verify_names_the_rows_whose_audio_is_gone_and_writes_nothing(conn) -> None:
    """The reconcile is a detector: it reports, and it does not quietly repair the count."""
    connection, lib = conn
    http = _fake_itunes(connection, {"walter": [_itunes_hit("Walter Wanderley", "Baia", track_id=7)]})
    libfetch.fetch([_entry("Walter Wanderley", "Baia", plays=89)], lib, http)
    scan.scan(connection, libfetch.previews_dir(lib), jobs=1)
    audio = next(libfetch.previews_dir(lib).glob("*.m4a"))
    audio.unlink()  # something outside this project deleted the audio

    report = libverify.verify(lib, include_absent=True)
    assert not report.ok
    assert report.missing == 1
    store = next(s for s in report.stores if s.label == "catalog")
    assert (store.rows, store.present, store.unmarked) == (1, 0, 1)
    asset = store.missing[0]
    assert asset.sidecar and asset.artist == "Walter Wanderley" and asset.track == "Baia"
    assert asset.preview_url, "the sidecar keeps the URL a re-fetch needs"

    # Read-only: the row still says nothing about being gone until someone deliberately stamps it.
    row = connection.execute("SELECT missing_at FROM file").fetchone()
    assert row["missing_at"] is None

    assert libverify.mark_missing(lib, [asset.path]) == {"catalog": 1}
    after = libverify.verify(lib, include_absent=True)
    assert next(s for s in after.stores if s.label == "catalog").unmarked == 0
    assert after.missing == 1, "a marked row is still a missing row, not a healthy one"


def test_a_prune_stamps_the_rows_it_orphans(conn) -> None:
    """Deleting the audio and leaving the store looking healthy is the defect; this closes it."""
    connection, lib = conn
    http = _fake_itunes(connection, {"walter": [_itunes_hit("Walter Wanderley", "Baia", track_id=7)]})
    libfetch.fetch([_entry("Walter Wanderley", "Baia", plays=89)], lib, http)
    scan.scan(connection, libfetch.previews_dir(lib), jobs=1)
    audio = next(libfetch.previews_dir(lib).glob("*.m4a"))

    pruned = libfetch.prune_previews(lib, conn=connection)
    assert pruned.files == 1
    assert pruned.marked.get("catalog") == 1

    stamped = connection.execute("SELECT missing_at FROM file").fetchone()["missing_at"]
    assert stamped, "the row carries the time it went missing"
    assert connection.execute("SELECT COUNT(*) FROM file").fetchone()[0] == 1, "no row deleted"

    report = libverify.verify(lib, include_absent=True)
    catalog_store = next(s for s in report.stores if s.label == "catalog")
    assert catalog_store.missing, "the row is still reported as missing, not quietly dropped"
    assert catalog_store.unmarked == 0, "but it is stamped, so nothing is silently stale"


def test_audio_that_comes_back_clears_its_own_stamp(conn) -> None:
    """A stamp that outlives the file it describes hides a healthy file from every reader."""
    connection, lib = conn
    http = _fake_itunes(connection, {"walter": [_itunes_hit("Walter Wanderley", "Baia", track_id=7)]})
    libfetch.fetch([_entry("Walter Wanderley", "Baia", plays=89)], lib, http)
    scan.scan(connection, libfetch.previews_dir(lib), jobs=1)
    audio = next(libfetch.previews_dir(lib).glob("*.m4a"))
    body = audio.read_bytes()
    audio.unlink()

    assert libverify.mark_missing(lib, [audio]) == {"catalog": 1}
    assert connection.execute("SELECT missing_at FROM file").fetchone()["missing_at"]

    audio.write_bytes(body)  # the same bytes land back on the same path
    assert libverify.clear_missing(lib, [audio], conn=connection) == {"catalog": 1}
    assert connection.execute("SELECT missing_at FROM file").fetchone()["missing_at"] is None
    assert libverify.verify(lib, include_absent=True).ok


def test_a_hold_stops_a_prune_that_something_else_depends_on(conn) -> None:
    """Another workstream reading the audio outranks the disk it costs.

    A preview is disposable once its loops and metadata are durable — not while a render is
    reading it. The hold is a file so the person emptying the directory cannot claim they did
    not know.
    """
    connection, lib = conn
    http = _fake_itunes(connection, {"walter": [_itunes_hit("Walter Wanderley", "Baia", track_id=7)]})
    libfetch.fetch([_entry("Walter Wanderley", "Baia", plays=89)], lib, http)
    audio = next(libfetch.previews_dir(lib).glob("*.m4a"))
    directory = libfetch.previews_dir(lib)
    (directory / libfetch.PRUNE_HOLD_NAME).write_text(
        '{"held_by": "W16", "reason": "ten mashups mid-render"}', "utf-8"
    )

    with pytest.raises(LibraryError) as refused:
        libfetch.prune_previews(lib)
    assert "W16" in str(refused.value) and libfetch.PRUNE_HOLD_NAME in str(refused.value)
    assert audio.exists(), "a refused prune deletes nothing"

    dry = libfetch.prune_previews(lib, dry_run=True)
    assert dry.held is not None and dry.held["held_by"] == "W16"
    assert audio.exists(), "a dry run under a hold still deletes nothing"

    (directory / libfetch.PRUNE_HOLD_NAME).unlink()
    assert libfetch.prune_previews(lib).files == 1
    assert not audio.exists(), "lifting the hold is what releases the audio"


def test_prune_leaves_audio_it_cannot_account_for(conn) -> None:
    """A prune must never delete a file it cannot explain."""
    connection, lib = conn
    directory = libfetch.previews_dir(lib)
    directory.mkdir(parents=True, exist_ok=True)
    stray = directory / "no-sidecar.m4a"
    stray.write_bytes(b"x")

    pruned = libfetch.prune_previews(lib)
    assert stray.exists()
    assert pruned.unaccounted == ["no-sidecar.m4a"]


def test_fetch_refetches_a_pruned_preview_instead_of_claiming_it(conn) -> None:
    connection, lib = conn
    payloads = {"walter": [_itunes_hit("Walter Wanderley", "Baia", track_id=7)]}
    entries = [_entry("Walter Wanderley", "Baia")]
    libfetch.fetch(entries, lib, _fake_itunes(connection, payloads))
    libfetch.prune_previews(lib)

    again = libfetch.fetch(entries, lib, _fake_itunes(connection, payloads))
    assert (again.fetched, again.refetched, again.already) == (1, 1, 0)
    assert len(list(libfetch.previews_dir(lib).glob("*.m4a"))) == 1


def test_a_missing_preview_is_recorded_once_and_not_re_asked(conn) -> None:
    """A delisted track is a durable fact about the collection, not an error to retry forever."""
    connection, lib = conn
    entries = [_entry("Nobody At All", "Nothing Here")]
    first = libfetch.fetch(entries, lib, _fake_itunes(connection, {}), conn=connection)
    assert (first.not_found, first.known) == (1, 0)

    second = libfetch.fetch(entries, lib, _fake_itunes(connection, {}), conn=connection)
    assert (second.not_found, second.known) == (0, 1), "the fact is remembered"

    third = libfetch.fetch(entries, lib, _fake_itunes(connection, {}), conn=connection,
                           retry_known=True)
    assert third.not_found == 1, "--retry-known is the deliberate way to ask again"

    stored = catalog.fetch_outcomes(connection)[("Nobody At All", "Nothing Here")]
    assert stored["state"] == "not_found"
    assert stored["attempts"] == 2


def test_fetch_works_through_the_queue_in_the_order_it_is_given(conn) -> None:
    """Rank order is the acquisition list's job; fetch must never re-sort into alphabetical."""
    connection, lib = conn
    payloads = {
        "zzz": [_itunes_hit("Zzz Late", "Last Alphabetically", track_id=1)],
        "aaa": [_itunes_hit("Aaa Early", "First Alphabetically", track_id=2)],
    }
    entries = [
        _entry("Zzz Late", "Last Alphabetically", plays=500),
        _entry("Aaa Early", "First Alphabetically", plays=1),
    ]
    report = libfetch.fetch(entries, lib, _fake_itunes(connection, payloads), conn=connection)
    assert [row["artist"] for row in report.fetched_rows] == ["Zzz Late", "Aaa Early"]
