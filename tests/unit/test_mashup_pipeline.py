"""The pairing pipeline: separator gating, the tempo relationship, and the sidechain.

Three things can be quietly wrong here and all three produce a plausible-looking render: a
missing separator that silently renders the un-separated source, a bed stretched by an absurd
ratio because a "musical" relationship was preferred over the nearest one, and a duck that pulls
the bed down everywhere instead of under the voice.
"""

from __future__ import annotations

import math
from typing import Any

import numpy as np
import pytest
import soundfile as sf

from djset.mashup import Layer, MashupSpec, build_mashup
from djset.mashup.build import duck_gain
from djset.mashup import pipeline
from djset.mashup.pipeline import (
    SeparatorUnavailable,
    choose_bed_ratio,
    resolve_preview,
    separate_vocal,
)

SR = 44100


def _grid(bpm: float, n: int = 64, t0: float = 0.25, quantise: float = 0.020) -> list[float]:
    period = 60.0 / bpm
    return [round((t0 + i * period) / quantise) * quantise for i in range(n)]


def _tone(path, seconds: float = 6.0, freq: float = 220.0, amp: float = 0.1, bpm: float = 120.0):
    n = int(SR * seconds)
    t = np.arange(n) / SR
    x = (amp * np.sin(2 * math.pi * freq * t)).astype(np.float32)
    period = 60.0 / bpm
    for k in range(int(seconds / period)):
        i = int(k * period * SR)
        m = min(400, n - i)
        x[i : i + m] += (0.5 * np.exp(-np.arange(m) / 60.0)).astype(np.float32)
    sf.write(path, np.stack([x, x], axis=1), SR, subtype="PCM_16")
    return path


# --------------------------------------------------------------- the tempo relationship

def test_ratio_prefers_the_nearest_tempo_not_the_neatest_looking_one():
    """A 172 BPM bed against a 86 BPM voice is 1:2, not a 100 % stretch at 1:1."""
    best = choose_bed_ratio(86.0, 172.0)
    assert best["ratio"] == [2, 1]
    assert abs(best["stretch_pct"]) < 0.5
    assert best["within_limit"]


def test_ratio_refuses_a_bed_that_cannot_be_reached():
    """105 BPM against 90: every relationship in the set is 14 % off or worse."""
    best = choose_bed_ratio(90.0, 105.0, max_stretch=0.12)
    assert not best["within_limit"]
    assert best["abs_stretch"] > 0.12


def test_ratio_reports_the_stretch_it_chose_not_the_one_it_wanted():
    best = choose_bed_ratio(120.0, 125.0)
    assert best["ratio"] == [1, 1]
    assert abs(best["stretch_pct"] - (-4.0)) < 0.01


# --------------------------------------------------------------- resolving a track

def test_resolve_preview_ignores_the_content_hash_suffix(tmp_path):
    (tmp_path / "Daniel Johnston - Devil Town [a1b2c3d4].m4a").write_bytes(b"x")
    found = resolve_preview("daniel johnston", "DEVIL TOWN", home=tmp_path)
    assert found.name.startswith("Daniel Johnston - Devil Town")


def test_resolve_preview_will_not_substitute_a_near_miss(tmp_path):
    """'Devil Town (Live)' is a different recording, and a fuzzy match would ship the wrong voice."""
    (tmp_path / "Daniel Johnston - Devil Town (Live) [a1b2c3d4].m4a").write_bytes(b"x")
    with pytest.raises(FileNotFoundError):
        resolve_preview("Daniel Johnston", "Devil Town", home=tmp_path)


def test_resolve_preview_names_the_directory_it_searched(tmp_path):
    with pytest.raises(FileNotFoundError) as exc:
        resolve_preview("Nobody", "Nothing", home=tmp_path)
    assert str(tmp_path) in str(exc.value)


def test_resolve_preview_refuses_a_feat_credit_but_names_it(tmp_path):
    """The library stores one track as 'Title (feat. Bill Anderson)'; the clean title must miss.

    It must not silently match -- the credit is part of the library's title and a fuzzy match
    here is how the wrong voice gets shipped -- but the miss has to be one line from solved, so
    the error names the near match it refused.
    """
    (tmp_path / "Daniel Johnston - Ain't No Woman (feat. Bill Anderson) [a1b2c3d4].m4a").write_bytes(b"x")
    with pytest.raises(FileNotFoundError) as exc:
        resolve_preview("Daniel Johnston", "Ain't No Woman", home=tmp_path)
    assert "feat. Bill Anderson" in str(exc.value)
    # And with the credit supplied, it resolves.
    found = resolve_preview("Daniel Johnston", "Ain't No Woman (feat. Bill Anderson)", home=tmp_path)
    assert found.name.startswith("Daniel Johnston - Ain't No Woman")


# --------------------------------------------------------------- the separator gate

def test_separator_missing_fails_loud_with_the_install_lines(tmp_path, monkeypatch):
    monkeypatch.setattr(pipeline, "SEPARATOR_BIN", tmp_path / "nope" / "audio-separator")
    with pytest.raises(SeparatorUnavailable) as exc:
        separate_vocal(tmp_path / "a.wav", out_dir=tmp_path, slug="a")
    message = str(exc.value)
    assert "uv venv" in message and "audio-separator" in message


def test_separator_cache_is_reused_without_running_anything(tmp_path, monkeypatch):
    cached = tmp_path / "cached.wav"
    sf.write(cached, np.zeros((100, 2), dtype=np.float32), SR)

    def _boom(*a, **k):  # pragma: no cover - must not run
        raise AssertionError("the separator ran on a cached stem")

    monkeypatch.setattr(pipeline.subprocess, "run", _boom)
    got = separate_vocal(tmp_path / "src.m4a", out_dir=tmp_path, slug="cached")
    assert got["cached"] is True
    assert got["path"] == str(cached)


# --------------------------------------------------------------- the sidechain

def test_duck_pulls_the_bed_down_only_where_the_lead_sings(tmp_path):
    """The bed must be untouched in the lead's rests and reduced where it sings."""
    bed = _tone(tmp_path / "bed.wav", freq=220.0, amp=0.12)
    # Lead: a loud burst for the first second, then silence -- a rest the duck must not fill.
    n = int(SR * 6.0)
    lead_audio = np.zeros(n, dtype=np.float32)
    burst = int(SR * 1.0)
    lead_audio[:burst] = (0.4 * np.sin(2 * math.pi * 660.0 * np.arange(burst) / SR)).astype(np.float32)
    lead = tmp_path / "lead.wav"
    sf.write(lead, np.stack([lead_audio, lead_audio], axis=1), SR, subtype="PCM_16")

    spec = MashupSpec(
        name="duck probe",
        lead=Layer(label="lead", path=str(lead), role="vocal", beats=_grid(120.0, 16),
                   downbeats=[0.25, 2.25, 4.25]),
        bed=Layer(label="bed", path=str(bed), role="instrumental", beats=_grid(120.0, 16),
                  downbeats=[0.25, 2.25, 4.25]),
        seconds=5.0,
        bed_duck_db=9.0,
        bed_under_lead_db=0.0,
    )
    plan = build_mashup(spec, tmp_path / "duck.wav")
    report = plan["bed_duck"]
    assert report is not None
    assert report["max_reduction_db"] >= 8.0
    assert 0.0 < report["active_fraction"] < 0.75


def test_no_duck_leaves_the_render_byte_identical_and_the_plan_honest(tmp_path):
    bed = _tone(tmp_path / "bed.wav")
    lead = _tone(tmp_path / "lead.wav", freq=440.0, amp=0.2)
    spec = MashupSpec(
        name="no duck",
        lead=Layer(label="lead", path=str(lead), role="vocal", beats=_grid(120.0, 16),
                   downbeats=[0.25, 2.25, 4.25]),
        bed=Layer(label="bed", path=str(bed), role="instrumental", beats=_grid(120.0, 16),
                  downbeats=[0.25, 2.25, 4.25]),
        seconds=5.0,
        bed_duck_db=0.0,
    )
    first = build_mashup(spec, tmp_path / "a.wav")
    second = build_mashup(spec, tmp_path / "b.wav")
    assert first["checksum"] == second["checksum"]
    assert first["bed_duck"] is None


def test_duck_curve_is_deterministic(tmp_path):
    rng = np.random.default_rng(3)
    lead = (0.1 * rng.standard_normal((SR * 3, 2))).astype(np.float32)
    a, ra = duck_gain(lead, SR, depth_db=6.0, range_db=18.0,
                      attack_ms=10.0, release_ms=180.0)
    b, rb = duck_gain(lead, SR, depth_db=6.0, range_db=18.0,
                      attack_ms=10.0, release_ms=180.0)
    assert np.array_equal(a, b)
    assert ra == rb
    assert a.min() >= 10 ** (-6.0 / 20.0) - 1e-6


# --------------------------------------------------- the key second opinion (chroma correlation)


def _note(path, freq: float, seconds: float = 4.0):
    """A single sustained pitch, loud enough for chroma_cqt to have something to fold."""
    n = int(SR * seconds)
    t = np.arange(n) / SR
    x = (0.3 * np.sin(2 * math.pi * freq * t)).astype(np.float32)
    sf.write(path, np.stack([x, x], axis=1), SR, subtype="PCM_16")
    return path


def test_chroma_relation_agrees_when_both_sides_sing_the_same_note(tmp_path):
    a = _note(tmp_path / "a.wav", 220.0)   # A3
    b = _note(tmp_path / "b.wav", 220.0)
    got = pipeline.chroma_relation(a, b)
    assert got["chroma_correlation"] > 0.95
    assert got["chroma_best_roll_semitones"] == 0


def test_chroma_relation_finds_the_rotation_that_aligns_and_says_which(tmp_path):
    """A tone a fourth up should correlate best under a rotation, not at zero.

    This is the whole point of reporting both numbers: "same key" and "reachable key" are
    different claims, and the function must not be able to pass one off as the other.
    """
    a = _note(tmp_path / "a.wav", 220.0)   # A
    b = _note(tmp_path / "b.wav", 293.66)  # D, five semitones up
    got = pipeline.chroma_relation(a, b)
    # Roll, not interval: moving the bed's chroma seven bins up the circle is what aligns D to A.
    assert got["chroma_best_roll_semitones"] == 7
    assert got["chroma_best_correlation"] > got["chroma_correlation"]


# ------------------------------------------------- the band's time is not the lead's timing


def _vm(**over):
    """A VocalMeasure shaped like the real Freedom one: band grids, stem does not."""
    base: dict[str, Any] = dict(
        bpm=181.958,
        beats=[i * 0.33 for i in range(91)],
        downbeats=[i * 1.32 for i in range(23)],
        residual_ms=9.15,
        trusted=True,
        excerpt_residual_ms=8.9,
        drift_cents=-0.3,
        drift_ms_end=-7.0,
        articulation=1.0,
        pulse_strength=0.18,
        pulse_bpm=161.5,
        vocal_bpm=70.976,
        vocal_residual_ms=1178.54,
        vocal_trusted=False,
        vocal_n_beats=37,
        vocal_excerpt_residual_ms=None,
        vocal_drift_cents=None,
        vocal_drift_ms_end=None,
        key="E major",
        camelot="12B",
        key_confidence=0.5,
        mid_lufs=-16.07,
        out_of_band_db=-20.62,
        n_beats=91,
    )
    base.update(over)
    return pipeline.VocalMeasure(**base).as_dict()


def test_the_band_grid_is_never_reported_under_the_leads_name():
    """The defect this split naming exists to prevent, pinned.

    Freedom's band grids at 9 ms; his separated voice cannot be fitted at all (70.98 BPM,
    1178 ms, untrusted). The report used to carry the 9 ms as the lead's residual and label it
    his stability. Both numbers must appear, each under its own name, and the untrusted one must
    never be quietly dropped.
    """
    d = _vm()
    assert d["band_grid_residual_ms"] == 9.15
    assert d["band_grid_trusted"] is True
    assert d["lead_fit_residual_ms"] == 1178.54
    assert d["lead_fitted_bpm"] == 70.976
    assert d["lead_grid_trusted"] is False
    assert d["lead_measured_on"] == "separated vocal stem"


def test_drift_is_null_when_his_stem_has_no_lattice_to_measure_it_against():
    """Unmeasurable is not zero, and it must not borrow the band's -7 ms."""
    d = _vm()
    assert d["drift_ms_at_excerpt_end"] is None
    assert d["drift_measurable"] is False
    assert d["phasing"] is False


def test_drift_is_reported_and_phasing_fires_when_his_own_lattice_supports_it():
    d = _vm(
        vocal_trusted=True,
        vocal_bpm=120.0,
        vocal_residual_ms=9.0,
        vocal_excerpt_residual_ms=12.0,
        vocal_drift_cents=-1.0,
        vocal_drift_ms_end=-77.5,
    )
    assert d["drift_ms_at_excerpt_end"] == -77.5
    assert d["drift_measurable"] is True
    assert d["phasing"] is True

    small = _vm(vocal_trusted=True, vocal_bpm=120.0, vocal_residual_ms=9.0,
                vocal_drift_ms_end=-12.0)
    assert small["phasing"] is False
