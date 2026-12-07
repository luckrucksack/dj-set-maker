"""Robustness: broken input must fail loudly or degrade, never traceback.

Every case here is something a real library contains: a truncated download, a zero-byte file
from a failed copy, a mono rip, a 96 kHz master, a file with no tags at all, and a tag that
claims a tempo the audio does not have.
"""

from __future__ import annotations

import sqlite3

import numpy as np
import pytest
import soundfile as sf

from djset.ingest.scan import scan
from djset.mix.project import build_transitions, plan_placements, save_plan
from djset.mix.render import render
from djset.mix.sequence import sequence
from djset.mix.timeline import BeatGrid
from djset.store import db, queries
from tests.mixlib import seed_library


@pytest.fixture
def lib(tmp_path):
    db.init_db(tmp_path / "lib.db")
    conn = db.connect(tmp_path / "lib.db")
    audio = tmp_path / "audio"
    audio.mkdir()
    return conn, audio


def test_zero_byte_file_is_reported_not_raised(lib) -> None:
    conn, audio = lib
    (audio / "empty.wav").write_bytes(b"")
    result = scan(conn, [audio])
    assert result.tracks == []
    assert any(w["code"] == "decode-error" for w in result.warnings)


def test_corrupt_file_is_reported_not_raised(lib) -> None:
    conn, audio = lib
    rng = np.random.default_rng(0)
    (audio / "broken.wav").write_bytes(rng.bytes(4096))
    result = scan(conn, [audio])
    assert result.tracks == []
    assert any(w["code"] == "decode-error" for w in result.warnings)
    assert all("Traceback" not in w["message"] for w in result.warnings)


def test_a_truncated_file_does_not_take_the_scan_down(lib, fixtures_dir) -> None:
    conn, audio = lib
    data = (fixtures_dir / "prog_am_120.wav").read_bytes()
    (audio / "truncated.wav").write_bytes(data[: len(data) // 3])
    result = scan(conn, [audio])
    # Either it decodes to something shorter, or it is reported. Both are acceptable; a
    # traceback is not.
    assert isinstance(result.tracks, list)


def test_mono_file_renders_to_stereo(tmp_path, fixtures_dir) -> None:
    lib = tmp_path / "lib"
    lib.mkdir()
    data, sr = sf.read(str(fixtures_dir / "prog_am_120.wav"), dtype="float32", always_2d=True)
    sf.write(str(lib / "mono_120.wav"), data[:, 0], sr)
    conn, cands = seed_library(
        tmp_path, lib, ["mono_120.wav"], specs={"mono_120.wav": (120.0, "8A", -19.0)}
    )
    assert cands[0].duration_s > 1.0
    # A one-track project cannot sequence, so the mono path is proved on the loader instead:
    from djset.mix.render import _load_audio

    loaded = _load_audio(str(lib / "mono_120.wav"), 44100)
    assert loaded.shape[1] == 2
    assert np.allclose(loaded[:, 0], loaded[:, 1])


def test_96k_file_is_resampled_to_the_mix_rate(tmp_path, fixtures_dir) -> None:
    lib = tmp_path / "lib"
    lib.mkdir()
    data, _ = sf.read(str(fixtures_dir / "prog_am_120.wav"), dtype="float32", always_2d=True)
    sf.write(str(lib / "hires_120.wav"), data, 96000, subtype="PCM_24")
    from djset.mix.render import _load_audio

    loaded = _load_audio(str(lib / "hires_120.wav"), 44100)
    assert loaded.dtype == np.float32
    assert abs(len(loaded) - len(data) / (96000 / 44100)) < 8


def test_untagged_file_is_ingested(tmp_path, fixtures_dir) -> None:
    """No metadata at all: the scan must still produce a track."""
    lib = tmp_path / "lib"
    lib.mkdir()
    data, sr = sf.read(str(fixtures_dir / "prog_am_120.wav"), dtype="float32", always_2d=True)
    sf.write(str(lib / "untagged.wav"), data, sr)  # soundfile writes no tags by default
    db.init_db(tmp_path / "lib.db")
    conn = db.connect(tmp_path / "lib.db")
    result = scan(conn, [lib])
    assert len(result.tracks) == 1
    assert queries.list_tracks(conn)[0].duration_s > 1.0


def test_a_bogus_tempo_tag_is_excluded_not_trusted(tmp_path, fixtures_dir) -> None:
    """A library can claim 9999 BPM. It must not be mixed as if it were true."""
    conn, cands = seed_library(
        tmp_path,
        fixtures_dir,
        ["prog_am_120.wav", "prog_fsm_124.wav", "prog_c_128.wav"],
        specs={"prog_am_120.wav": (9999.0, "8A", -19.4)},
    )
    result = sequence(cands, mode="mood")
    assert len(result["order"]) == 2
    assert result["excluded"], "a track that cannot reach anything must be reported"
    assert result["excluded"][0]["nearest"]["gap_cents"] > 1000


def test_database_is_in_wal_mode(tmp_path) -> None:
    db.init_db(tmp_path / "lib.db")
    conn = db.connect(tmp_path / "lib.db")
    mode = conn.execute("PRAGMA journal_mode").fetchone()[0]
    assert mode.lower() == "wal"


def test_a_failed_project_write_leaves_no_partial_state(tmp_path, fixtures_dir) -> None:
    conn, cands = seed_library(tmp_path, fixtures_dir, ["prog_am_120.wav", "prog_fsm_124.wav"])
    result = sequence(cands, mode="mood")
    grids = {}
    for c in result["order"]:
        attrs = queries.get_attributes(conn, c.recording_id)
        grids[c.recording_id] = BeatGrid.from_attribute(
            attrs["beat_grid"].value if "beat_grid" in attrs else None, c.bpm, c.duration_s
        )
    placements, tempo, _ = plan_placements(result["order"], grids, transition_bars=4.0)
    transitions = build_transitions(result["order"], placements, 4.0)
    # A transition pointing at a track that is not in the order must be rejected by the
    # schema, and the set and project written before it must be rolled back with it.
    broken = transitions + [transitions[0]]
    broken[-1].from_index = 99
    with pytest.raises(sqlite3.IntegrityError):
        save_plan(conn, "broken", result["order"], placements, tempo, broken)
    assert conn.execute("select count(*) from mix_project").fetchone()[0] == 0
    assert conn.execute("select count(*) from mix_set").fetchone()[0] == 0
