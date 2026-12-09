"""The five defects the first real-audio run found, each pinned by a test.

These are the ones the synthetic fixtures could not surface, because the fixtures were all
WAV, all beat-matched, and all shorter than one beat grid's tail.
"""

from __future__ import annotations

import numpy as np
import pytest
import soundfile as sf

from djset.decode import decode_audio, readable_path
from djset.errors import DecodeError, DjsetError
from djset.mix.project import build_transitions, plan_placements, save_plan
from djset.mix.render import _load_audio, render
from djset.mix.sequence import Candidate, sequence
from djset.mix.timeline import BeatGrid
from djset.store import queries
from tests.mixlib import seed_library


def _cand(rid: str, bpm: float, camelot: str = "8A", dur: float = 30.0) -> Candidate:
    return Candidate(
        recording_id=rid, asset_id=rid, path=f"/nonexistent/{rid}.wav", title=rid,
        bpm=bpm, camelot=camelot, duration_s=dur, energy_raw=0.5, energy_score=0.5,
    )


# 1 --------------------------------------------------------------------------------
def test_the_renderer_decodes_m4a(fixtures_dir) -> None:
    """`_load_audio` used to call libsndfile directly, which cannot open AAC at all."""
    path = fixtures_dir / "click128.m4a"
    y = _load_audio(str(path), 44100)
    assert y.dtype == np.float32
    assert y.shape[1] == 2
    assert y.shape[0] > 44100  # at least a second of audio, not an empty buffer
    assert float(np.abs(y).max()) > 0.01


def test_the_decoder_gives_the_same_shape_for_m4a_and_wav(fixtures_dir) -> None:
    a = decode_audio(fixtures_dir / "click128.m4a", 44100, 2)
    b = decode_audio(fixtures_dir / "click128.wav", 44100, 2)
    assert a.shape[1] == b.shape[1] == 2
    assert abs(a.shape[0] - b.shape[0]) < 4410  # within 100 ms: same material


# 2 --------------------------------------------------------------------------------
def test_models_that_take_a_path_get_a_file_they_can_open(fixtures_dir) -> None:
    """beat_this and lv_chordia open the path themselves; neither reads `.m4a`."""
    path, temp = readable_path(fixtures_dir / "click128.m4a", 22050, 1)
    try:
        assert temp is not None, "an m4a must be re-encoded for a libsndfile-only model"
        info = sf.info(path)
        assert info.format == "WAV"
        assert info.samplerate == 22050
    finally:
        if temp:
            import os

            os.unlink(temp)

    same, none_temp = readable_path(fixtures_dir / "click128.wav", 22050, 1)
    assert none_temp is None and same.endswith(".wav")


def test_a_model_that_cannot_read_the_input_raises_instead_of_switching(
    monkeypatch, fixtures_dir, tmp_path
) -> None:
    """The silent substitution returned B major where the model said B minor."""
    from djset.analyze import tempo as tempo_mod
    from djset.types import AnalysisContext

    class Boom:
        def __init__(self, **kwargs):
            pass

        def __call__(self, path):
            raise RuntimeError("cannot read this container")

    pytest.importorskip("beat_this", reason="needs the neural beat tracker")
    import beat_this.inference as bt

    monkeypatch.setattr(bt, "File2Beats", Boom)

    class FakeTrack:
        track_id = "t1"
        duration_s = 30.0

    ctx = AnalysisContext(track=FakeTrack(), audio_path=fixtures_dir / "click128.wav", cfg=None)
    analyzer = tempo_mod.TempoAnalyzer()
    with pytest.raises(DecodeError) as excinfo:
        analyzer._detect_beat_this(ctx, 4)
    assert "refusing to substitute" in str(excinfo.value)


# 3 --------------------------------------------------------------------------------
def test_a_set_that_cannot_beat_match_is_a_djset_error() -> None:
    """A bare ValueError escaped the CLI as a traceback."""
    pool = [_cand("a", 81.08), _cand("b", 130.43), _cand("c", 200.0)]
    with pytest.raises(DjsetError) as excinfo:
        sequence(pool, mode="mood")
    # Still a ValueError for pure-Python callers, so no existing caller breaks.
    assert isinstance(excinfo.value, ValueError)
    assert "allow-tempo-jump" in str(excinfo.value)


# 4 --------------------------------------------------------------------------------
def test_a_tempo_jump_becomes_a_cut_not_an_octave_of_repitch() -> None:
    """81 BPM into 130 BPM is +823 cents if you force a blend. It should be a cut."""
    pool = [_cand("a", 81.08, "8A"), _cand("b", 130.43, "10A")]
    grids = {c.recording_id: BeatGrid.from_attribute(None, c.bpm, c.duration_s) for c in pool}
    placements, tempo, _ = plan_placements(pool, grids, transition_bars=8.0)
    transitions = build_transitions(pool, placements, 8.0)

    assert placements[1].start_beat == pytest.approx(placements[0].n_beats)  # no overlap
    assert transitions[0].kind == "cut"
    assert transitions[0].duration_bars == 0
    assert transitions[0].tempo_ratio == 1.0  # nothing repitched
    # And the tempo map steps rather than ramping: two constant segments, no ramp between.
    assert all(abs(s.bpm1 - s.bpm0) < 1e-9 for s in tempo.segments)


def test_a_small_tempo_move_is_still_a_blend() -> None:
    pool = [_cand("a", 124.0, "8A"), _cand("b", 128.0, "9A")]
    grids = {c.recording_id: BeatGrid.from_attribute(None, c.bpm, c.duration_s) for c in pool}
    placements, tempo, _ = plan_placements(pool, grids, transition_bars=8.0)
    transitions = build_transitions(pool, placements, 8.0)
    assert placements[1].start_beat < placements[0].n_beats  # they overlap
    assert transitions[0].kind != "cut"
    assert transitions[0].duration_bars > 0
    assert any(abs(s.bpm1 - s.bpm0) > 1e-9 for s in tempo.segments)  # there is a ramp


def test_allow_tempo_jump_sequences_the_unmixable_pair() -> None:
    pool = [_cand("a", 81.08, "8A"), _cand("b", 130.43, "10A")]
    result = sequence(pool, mode="mood", allow_tempo_jump=True)
    assert len(result["order"]) == 2
    assert result["warnings"] and result["warnings"][0]["code"] == "tempo-jump"


# 5 --------------------------------------------------------------------------------
def test_the_placement_never_asks_for_audio_past_the_end_of_the_file() -> None:
    """The beat grid ran 405 ms past the audio, and the vocoder rendered that as silence."""
    grid = BeatGrid.from_attribute(None, 130.4347826, 29.975)
    cand = _cand("a", 130.4347826, dur=29.975)
    placements, _, _ = plan_placements([cand, _cand("b", 130.4347826)], {"a": grid}, 8.0)
    p = placements[0]
    assert p.grid.time_at_beat(p.n_beats) <= 29.975 + 1e-6


# 6 --------------------------------------------------------------------------------
def test_a_rerun_supersedes_its_own_older_answer_even_from_a_weaker_tier(tmp_path) -> None:
    """The key analyzer's chroma tier (0.5) outranked its chord tier (0.45) forever.

    Ranking is by confidence, so a stale answer from one route beat a fresh answer from
    another and the library kept serving B major after the fix produced B minor.
    """
    from djset.store import db
    from djset.store.queries import get_attributes, upsert_attribute
    from djset.types import Attribute, Provenance

    db.init_db(tmp_path / "l.db")
    conn = db.connect(tmp_path / "l.db")
    rec = "rec-supersede"
    conn.execute(
        "INSERT INTO recording(recording_id, title, created_at, updated_at) VALUES (?,?,?,?)",
        (rec, "t", "2026-01-01T00:00:00Z", "2026-01-01T00:00:00Z"),
    )
    conn.commit()

    upsert_attribute(conn, rec, Attribute(
        name="key", value="B major", provenance=Provenance.INFERRED,
        source="key:1.0.0:chroma_profile", confidence=0.5, analyzer="key",
    ))
    upsert_attribute(conn, rec, Attribute(
        name="key", value="B minor", provenance=Provenance.INFERRED,
        source="key:1.0.0:chord_profile", confidence=0.45, analyzer="key",
    ))

    resolved = get_attributes(conn, rec)["key"]
    assert resolved.value == "B minor", "the newer answer must win, even at lower confidence"


def test_stretch_and_repitch_render_the_same_length_with_no_dead_tail(tmp_path, fixtures_dir) -> None:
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
    ids = save_plan(conn, "tail", result["order"], placements, tempo, transitions)

    lengths = {}
    for mode in ("repitch", "stretch"):
        out = tmp_path / f"{mode}.wav"
        r = render(conn, ids["project_id"], out, keylock=mode)
        data, sr = sf.read(str(out), dtype="float32", always_2d=True)
        tail = int(0.05 * sr)
        assert float(np.abs(data[-tail:]).max()) > 1e-3, f"{mode} ends in silence"
        lengths[mode] = (r.duration_s, len(data))

    assert lengths["stretch"][1] == lengths["repitch"][1], "the two paths disagree on length"
