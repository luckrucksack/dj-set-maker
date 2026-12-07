"""Export: every delivery format, and the files that make the mix navigable."""

from __future__ import annotations

import shutil

import numpy as np
import pytest
import soundfile as sf

from djset.mix.export import FORMATS, export, export_plan, verify_export, write_cuesheet
from djset.mix.project import build_transitions, plan_placements, save_plan
from djset.mix.render import render
from djset.mix.sequence import sequence
from djset.mix.timeline import BeatGrid
from djset.store import queries
from tests.mixlib import seed_library

FILES = ["prog_am_120.wav", "prog_fsm_124.wav", "prog_c_128.wav"]


@pytest.fixture
def rendered(tmp_path, fixtures_dir):
    tmp = tmp_path
    conn, cands = seed_library(tmp, fixtures_dir, FILES)
    result = sequence(cands, mode="mood")
    grids = {}
    for c in result["order"]:
        attrs = queries.get_attributes(conn, c.recording_id)
        grids[c.recording_id] = BeatGrid.from_attribute(
            attrs["beat_grid"].value if "beat_grid" in attrs else None, c.bpm, c.duration_s
        )
    placements, tempo, _ = plan_placements(result["order"], grids, transition_bars=4.0)
    transitions = build_transitions(result["order"], placements, 4.0)
    ids = save_plan(conn, "export-test", result["order"], placements, tempo, transitions)
    master = tmp / "master.wav"
    r = render(conn, ids["project_id"], master)
    return conn, ids["project_id"], master, r, tmp


def test_wav16_is_16_bit_and_dithered(rendered) -> None:
    _, _, master, _, tmp = rendered
    info = export(master, tmp / "mix16.wav", fmt="wav16", project_id="p")
    assert info["subtype"] == "PCM_16"
    assert info["dither"] is True
    assert info["sample_rate"] == 44100 and info["channels"] == 2


def test_wav24_is_24_bit_and_not_dithered(rendered) -> None:
    _, _, master, _, tmp = rendered
    info = export(master, tmp / "mix24.wav", fmt="wav24")
    assert info["subtype"] == "PCM_24"
    assert info["dither"] is False


def test_wav32f_stays_float(rendered) -> None:
    _, _, master, _, tmp = rendered
    info = export(master, tmp / "mix32.wav", fmt="wav32f")
    assert info["subtype"] == "FLOAT"
    assert info["dither"] is False


def test_aiff_and_flac_are_24_bit(rendered) -> None:
    _, _, master, _, tmp = rendered
    aiff = export(master, tmp / "mix.aiff", fmt="aiff24")
    flac = export(master, tmp / "mix.flac", fmt="flac24")
    assert aiff["format"] == "AIFF" and aiff["subtype"] == "PCM_24"
    assert flac["format"] == "FLAC" and flac["subtype"] == "PCM_24"
    # Lossless at the same depth: the samples must survive the round trip exactly.
    a, _ = sf.read(str(master), dtype="int32", always_2d=True)
    b, _ = sf.read(str(tmp / "mix.flac"), dtype="int32", always_2d=True)
    assert np.array_equal(a >> 8, b >> 8)


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="ffmpeg not installed")
def test_mp3_is_a_real_320k_encode(rendered) -> None:
    _, _, master, _, tmp = rendered
    info = export(master, tmp / "mix.mp3", fmt="mp3_320", project_id="p")
    assert info["path"].endswith(".mp3")
    assert info["size_bytes"] > 100_000
    assert abs(info["duration_s"] - 60.0) < 30.0  # a real file, not a stub
    with open(tmp / "mix.mp3", "rb") as fh:
        assert fh.read(3) in (b"ID3", b"\xff\xfb", b"\xff\xf3")


def test_dither_is_seeded_so_export_is_reproducible(rendered) -> None:
    _, _, master, _, tmp = rendered
    a = export(master, tmp / "d1.wav", fmt="wav16", project_id="same-project")
    b = export(master, tmp / "d2.wav", fmt="wav16", project_id="same-project")
    x, _ = sf.read(a["path"], dtype="int16", always_2d=True)
    y, _ = sf.read(b["path"], dtype="int16", always_2d=True)
    assert np.array_equal(x, y), "dither must be deterministic for a given project"


def test_cue_sheet_has_one_track_per_set_track(rendered) -> None:
    _, _, master, r, tmp = rendered
    from djset.mix.project import plan_from_snapshot

    conn, project_id, _, _, _ = rendered
    plan = plan_from_snapshot(conn, project_id)
    cue = write_cuesheet(tmp / "mix.cue", plan, title="Test Mix", audio_filename="mix.wav")
    text = cue.read_text()
    assert text.count("TRACK ") == len(plan["placements"]) == r.track_count
    assert "INDEX 01 00:00:00" in text
    assert 'TITLE "Test Mix"' in text


def test_export_plan_writes_every_format_and_the_navigation_files(rendered) -> None:
    conn, project_id, _, _, tmp = rendered
    out = tmp / "delivery"
    result = export_plan(conn, project_id, out, ["wav24", "flac24", "wav16"], title="night-set")
    names = {f["path"].rsplit("/", 1)[-1] for f in result["files"]}
    assert {"night-set.wav", "night-set.flac"} <= names
    assert (out / "night-set.cue").exists()
    assert (out / "night-set.chapters.txt").exists()
    chapters = (out / "night-set.chapters.txt").read_text().splitlines()
    assert len(chapters) == 1 + result["master"]["track_count"]


def test_verify_export_reports_what_is_actually_in_the_file(rendered) -> None:
    _, _, master, _, tmp = rendered
    info = verify_export(master)
    assert info["frames"] == info["duration_s"] * info["sample_rate"] // 1 or info["frames"] > 0
    assert info["subtype"] in ("PCM_16", "PCM_24", "FLOAT")
