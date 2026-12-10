"""The second opinion in ``pipeline.separate_vocal``: does the branch fire, and does it record why.

Every test here stubs the decode and the separator, because the thing under test is the decision
— score the stem, flag it, re-run it, keep the cleaner bed — not the models. The scorer is real,
and the mixture is built so its bleed is predictable: a quiet voice-band tone on a loud broadband
backing, with the stub stem keeping a known share of the tone. The bed therefore holds the rest of
the tone plus the whole backing, which is what a leaky separation actually looks like.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import numpy as np
import pytest
import soundfile as sf

from djset.mashup import pipeline

SR = 22050
VOICE_HZ = 900.0


@pytest.fixture
def bench(tmp_path, monkeypatch):
    """A separator whose stems keep a fixed share of the voice, and a call log."""
    binary = tmp_path / "audio-separator"
    binary.write_text("#!/bin/sh\n")
    monkeypatch.setattr(pipeline, "SEPARATOR_BIN", binary)

    state: dict[str, Any] = {
        "keep": {pipeline.MODEL_DEFAULT: 0.55, pipeline.SECOND_OPINION_MODEL: 0.97},
        "bass": {},
        "calls": [],
        "stems": [],
        "tone": None,
    }

    def make(name: str = "mix", *, tone_amp: float = 0.05, noise_amp: float = 0.25,
             seconds: float = 3.0) -> Path:
        """A mixture: a quiet voice tone buried in a loud broadband backing."""
        rng = np.random.default_rng(7)
        n = int(SR * seconds)
        t = np.arange(n) / SR
        tone = tone_amp * np.sin(2 * np.pi * VOICE_HZ * t)
        mix = (tone + noise_amp * rng.standard_normal(n)).astype(np.float32)
        path = tmp_path / f"{name}.wav"
        sf.write(path, np.stack([mix, mix], axis=1), SR, subtype="FLOAT")
        state["tone"] = np.stack([tone, tone], axis=1).astype(np.float32)
        return path

    def decode(src, wav, sample_rate):
        mix, _ = sf.read(str(src), dtype="float32", always_2d=True)
        sf.write(str(wav), mix, sample_rate, subtype="FLOAT")

    def separator(model, src_wav, stem_dir, stem="vocals"):
        state["calls"].append(model)
        state["stems"].append(stem)
        stem_dir.mkdir(parents=True, exist_ok=True)
        keep = state["keep"].get(model, 0.9)
        audio = state["tone"] * keep
        bass_amp = state["bass"].get(model, 0.0)
        if bass_amp:
            n = len(audio)
            t = np.arange(n) / SR
            audio = audio + (bass_amp * np.sin(2 * np.pi * 60.0 * t))[:, None]
        sf.write(str(stem_dir / f"src_({stem})_{Path(model).stem}.wav"),
                 audio.astype(np.float32), SR, subtype="FLOAT")

    monkeypatch.setattr(pipeline, "_decode_to_wav", decode)
    monkeypatch.setattr(pipeline, "_separator_call", separator)
    state["make"] = make
    return state


def _run(bench, tmp_path, name="mix", **kwargs):
    return pipeline.separate_vocal(bench["make"](name), out_dir=tmp_path / "stems",
                                   slug=name, **kwargs)


def test_flagged_stem_takes_the_second_opinion_and_keeps_the_cleaner(bench, tmp_path):
    got = _run(bench, tmp_path, second_opinion=True)
    assert got["flagged"] is True
    assert -20.0 < got["bleed_db"] < -3.0, "the fixture must land inside the flagged range"
    assert bench["calls"] == [pipeline.MODEL_DEFAULT, pipeline.SECOND_OPINION_MODEL]
    assert got["second_opinion"]["alt_bleed_db"] < got["bleed_db"]
    assert got["model"] == pipeline.SECOND_OPINION_MODEL
    assert got["requested_model"] == pipeline.MODEL_DEFAULT
    # The stem on disk is the winner's, not the loser's.
    kept, _ = sf.read(got["path"], dtype="float32")
    assert np.allclose(kept, bench["tone"] * 0.97, atol=1e-5)


def test_a_clean_stem_is_not_re_run_unless_asked(bench, tmp_path):
    """The default is one pass (7.12); what keeps the cost away is the default, not the flag."""
    bench["keep"][pipeline.MODEL_DEFAULT] = 0.995
    got = _run(bench, tmp_path)
    assert got["flagged"] is False
    assert bench["calls"] == [pipeline.MODEL_DEFAULT]
    assert got["second_opinion"]["alt_model"] is None
    assert got["model"] == pipeline.MODEL_DEFAULT


def test_the_flag_is_a_note_so_asking_scores_every_record(bench, tmp_path):
    """Since 7.14 the flag does not select: the difference it fires on is real and inaudible, so an
    opt-in second opinion runs on the record asked for, whatever the dB says."""
    bench["keep"][pipeline.MODEL_DEFAULT] = 0.995  # clean by any measure: not flagged
    got = _run(bench, tmp_path, second_opinion=True)
    assert got["flagged"] is False
    assert pipeline.SECOND_OPINION_MODEL in bench["calls"]


def test_a_worse_second_opinion_does_not_replace_the_stem(bench, tmp_path):
    bench["keep"][pipeline.MODEL_DEFAULT] = 0.50
    bench["keep"][pipeline.SECOND_OPINION_MODEL] = 0.40
    got = _run(bench, tmp_path, second_opinion=True)
    assert got["flagged"] is True
    assert got["second_opinion"]["alt_bleed_db"] > got["bleed_db"]
    assert got["model"] == pipeline.MODEL_DEFAULT
    assert got["second_opinion"]["kept"] == "first"
    kept, _ = sf.read(got["path"], dtype="float32")
    assert np.allclose(kept, bench["tone"] * 0.50, atol=1e-5)


def test_the_decision_is_written_beside_the_stem_and_logged(bench, tmp_path):
    got = _run(bench, tmp_path, second_opinion=True)
    side = Path(got["decision"])
    assert side.exists() and side.name == "mix.decision.json"
    recorded = json.loads(side.read_text())
    assert recorded["winner"] == pipeline.SECOND_OPINION_MODEL
    assert recorded["flag_db"] == pipeline.FLAG_BLEED_DB
    assert {"bleed_db", "alt_bleed_db", "slug", "requested_model", "flagged"} <= set(recorded)
    # Both references travel with the decision, so a later reader can tell a stem that got clean
    # from a stem that moved its energy: docs/separation-sota.md 7.13.
    assert {"leak_share_db", "alt_leak_share_db"} <= set(recorded)
    # The axis that predicts the ear travels with the decision too: contamination level and how
    # much of it is voiced (docs/separation-sota.md 7.14).
    assert {"contamination_db", "contamination_voiced",
            "alt_contamination_db", "alt_contamination_voiced"} <= set(recorded)
    log = (tmp_path / "stems" / pipeline.DECISION_LOG).read_text().strip().splitlines()
    assert len(log) == 1 and json.loads(log[0])["slug"] == "mix"


def test_a_cached_stem_reports_the_model_that_actually_won(bench, tmp_path):
    first = _run(bench, tmp_path, second_opinion=True)
    bench["calls"].clear()
    again = pipeline.separate_vocal(tmp_path / "mix.wav", out_dir=tmp_path / "stems", slug="mix")
    assert bench["calls"] == []
    assert again["cached"] is True
    assert again["model"] == first["model"] == pipeline.SECOND_OPINION_MODEL
    assert again["bleed_db"] == first["bleed_db"]


def test_drums_come_from_demucs_as_their_own_stem(bench, tmp_path):
    got = pipeline.separate_drums(bench["make"](), out_dir=tmp_path / "stems", slug="mix")
    assert bench["calls"] == [pipeline.SECOND_OPINION_MODEL]
    assert bench["stems"] == ["drums"]
    assert Path(got["path"]).name == "mix.drums.wav"
    assert Path(got["path"]).exists()
    assert "MIT" in got["licence"]
    # Cached on the second call, and it does not touch the separator again.
    bench["calls"].clear()
    again = pipeline.separate_drums(tmp_path / "mix.wav", out_dir=tmp_path / "stems", slug="mix")
    assert again["cached"] is True and bench["calls"] == []


def test_second_opinion_can_be_switched_off(bench, tmp_path):
    got = _run(bench, tmp_path, second_opinion=False)
    assert bench["calls"] == [pipeline.MODEL_DEFAULT]
    assert got["second_opinion"]["flagged"] is True
    assert got["second_opinion"]["alt_model"] is None


def test_the_flag_threshold_is_an_argument_then_an_env_var(bench, tmp_path, monkeypatch):
    # An explicit threshold wins over the default: nothing is flagged at -1 dB.
    got = _run(bench, tmp_path, name="a", flag_db=-1.0)
    assert got["flagged"] is False
    monkeypatch.setenv("DJSET_SEPARATION_FLAG_DB", "-1.0")
    got = _run(bench, tmp_path, name="b")
    assert got["flagged"] is False
    monkeypatch.setenv("DJSET_SEPARATION_FLAG_DB", "not-a-number")
    with pytest.raises(ValueError, match="DJSET_SEPARATION_FLAG_DB"):
        _run(bench, tmp_path, name="c")


def test_a_cleaner_stem_that_brings_the_bass_line_is_refused(bench, tmp_path):
    """The measured failure: cleaner in the vocal band, dirtier below 150 Hz.

    Bleed is fitted over the vocal band, so a stem can win on it while carrying the bed's bass.
    Both axes are scored, and a promotion needs both — otherwise the branch hands back a vocal with
    the record's bass glued into it and calls it cleaner.
    """
    bench["bass"][pipeline.SECOND_OPINION_MODEL] = 0.20
    got = _run(bench, tmp_path, second_opinion=True)
    assert got["flagged"] is True
    alt = got["second_opinion"]
    assert alt["alt_bleed_db"] < got["bleed_db"], "the alt must still win on bleed"
    assert alt["alt_bass_db"] > alt["bass_db"], "the alt must carry more bass"
    assert alt["refused"] == "bass"
    assert alt["bass_penalty_db"] > alt["bleed_gain_db"], "the trade has to be a loss to be refused"
    assert alt["kept"] == "first"
    assert got["model"] == pipeline.MODEL_DEFAULT
    kept, _ = sf.read(got["path"], dtype="float32")
    assert np.allclose(kept, bench["tone"] * 0.55, atol=1e-5), "the bassy stem must not be on disk"


def test_the_bass_tolerance_is_a_dial_not_a_law(bench, tmp_path, monkeypatch):
    """Raise it and the same trade is allowed: the rule is a threshold, the evidence is the doc."""
    bench["bass"][pipeline.SECOND_OPINION_MODEL] = 0.20
    monkeypatch.setattr(pipeline, "BASS_TRADE_SLACK_DB", 100.0)
    got = _run(bench, tmp_path, second_opinion=True)
    assert got["second_opinion"]["kept"] == "second_opinion"
    assert got["model"] == pipeline.SECOND_OPINION_MODEL

def test_the_flag_reports_and_does_not_act_by_default(bench, tmp_path):
    """Chris's verdict, 2026-12-09: the flagged record he heard was the one he called perfect.

    Wyclef Jean scored the worst bleed of ten (-13.12 dB, flagged) and its 11.8 dB second opinion
    bought no preference, so the extra pass is opt-in. The score still runs and still records —
    measurement explains; it does not decide.
    """
    got = _run(bench, tmp_path)
    assert got["flagged"] is True
    assert got["bleed_db"] > pipeline.FLAG_BLEED_DB
    assert bench["calls"] == [pipeline.MODEL_DEFAULT], "no second pass without being asked"
    assert got["second_opinion"]["alt_model"] is None
    assert got["second_opinion"]["bass_db"] is not None, "both axes are still recorded"
    assert Path(got["decision"]).exists()
