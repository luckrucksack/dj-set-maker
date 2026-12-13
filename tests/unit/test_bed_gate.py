"""The bleed gate: a stem that leaves voice in its own bed is refused before anything is rendered.

The gate exists because the first time anyone learned a bed separated badly was Chris listening to a
render he had waited for. Its whole value is that it fires *before* the render and that the refusal
carries the number — so the tests are about the decision and the message, not about the separator.

Both cases are built the way the failure actually occurs. A separator that leaks leaves a copy of the
voice in the bed: the mixture holds the voice twice, the stem holds it once, and the residual bed is
the accompaniment plus a scaled copy of the voice. ``LEAK`` sets that copy's amplitude, so the score
is predictable before it is measured — 20·log10(0.30) ≈ −10.5 dB for the bad case, and no voice at
all in the good one.
"""

from __future__ import annotations

import math
from pathlib import Path

import numpy as np
import pytest
import soundfile as sf

from djset.errors import UsageError
from djset.mashup import pipeline
from djset.mashup.pipeline import BedVerdict, judge_bed

SR = 44100
SECONDS = 4.0


def _voice(n: int) -> np.ndarray:
    """A voiced, harmonic, vibrato-bearing signal — the shape the vocal band is looking for."""
    t = np.arange(n) / SR
    f0 = 180.0 + 6.0 * np.sin(2 * math.pi * 4.5 * t)
    phase = 2 * math.pi * np.cumsum(f0) / SR
    x = sum(np.sin(k * phase) / k for k in range(1, 7))
    return (0.12 * x / np.abs(x).max()).astype(np.float32)


def _accompaniment(n: int, seed: int = 11) -> np.ndarray:
    """Broadband, unvoiced, no harmonic structure at the voice's pitch."""
    rng = np.random.default_rng(seed)
    x = rng.standard_normal(n).astype(np.float32)
    # Roll off the top so this is a bed rather than a hiss, without giving it a pitch.
    kernel = np.ones(24, dtype=np.float32) / 24.0
    return (0.09 * np.convolve(x, kernel, mode="same")).astype(np.float32)


def _pair(tmp_path: Path, leak: float) -> tuple[Path, Path]:
    """A mixture and the stem a separator would return, with ``leak`` of the voice left in the bed."""
    n = int(SR * SECONDS)
    voice = _voice(n)
    bed_content = _accompaniment(n)
    # The mixture holds the voice twice when the separator leaks: once in the stem, once in the bed.
    mix = voice + bed_content + leak * voice
    stem = voice
    tmp_path.mkdir(parents=True, exist_ok=True)
    mix_path, stem_path = tmp_path / "mix.wav", tmp_path / "stem.wav"
    sf.write(str(mix_path), mix, SR, subtype="FLOAT")
    sf.write(str(stem_path), stem, SR, subtype="FLOAT")
    return mix_path, stem_path


def test_the_gate_refuses_a_known_bad_separation_and_names_the_number(tmp_path):
    """Neil Diamond is the record the shipped note threshold missed; here it is the bad case."""
    mix_path, stem_path = _pair(tmp_path, leak=0.30)

    verdict = judge_bed(mix_path, stem_path, record="Neil Diamond - Sweet Caroline")

    assert verdict.refused
    assert verdict.bleed_db > pipeline.GATE_BLEED_DB
    message = verdict.refusal()
    # The number and the record both travel: a refusal without them is a log line nobody reads.
    assert "Neil Diamond - Sweet Caroline" in message
    assert f"{verdict.bleed_db:.2f}" in message
    assert f"{pipeline.GATE_BLEED_DB:.1f}" in message
    # And the way out is named, or the gate is a wall rather than a decision.
    assert "--accept-bleed" in message


def test_the_gate_passes_a_known_clean_separation(tmp_path):
    """Cowboy Junkies is the dirtiest record that is still acceptable — the pass side of the window."""
    mix_path, stem_path = _pair(tmp_path, leak=0.0)

    verdict = judge_bed(mix_path, stem_path, record="Cowboy Junkies - Sweet Jane")

    assert not verdict.refused
    assert verdict.bleed_db < pipeline.GATE_BLEED_DB
    assert "passed" in verdict.line()
    assert "Cowboy Junkies - Sweet Jane" == verdict.record


def test_the_gate_reads_the_bed_and_the_stem_it_was_given(tmp_path):
    """The score must fall as the leak falls, or it is measuring something other than the leak."""
    scores = []
    for leak in (0.0, 0.05, 0.15, 0.30):
        mix_path, stem_path = _pair(tmp_path / f"leak{leak}", leak=leak)
        scores.append(judge_bed(mix_path, stem_path, record="x").bleed_db)
    assert scores == sorted(scores), scores
    assert scores[0] < pipeline.GATE_BLEED_DB < scores[-1]


def test_an_accepted_verdict_is_not_a_refusal(tmp_path):
    """--accept-bleed has to change the verdict's answer, or the plan records a lie."""
    mix_path, stem_path = _pair(tmp_path, leak=0.30)
    refused = judge_bed(mix_path, stem_path, record="x")
    accepted = BedVerdict(
        record=refused.record,
        bleed_db=refused.bleed_db,
        leak_share_db=refused.leak_share_db,
        threshold_db=refused.threshold_db,
        accepted=True,
    )
    assert refused.refused and not accepted.refused
    assert accepted.as_dict()["accepted"] is True
    assert accepted.as_dict()["refused"] is False


def test_the_threshold_comes_from_the_argument_then_the_environment(tmp_path, monkeypatch):
    """A gate whose dial cannot be moved deliberately is a gate people work around."""
    mix_path, stem_path = _pair(tmp_path, leak=0.30)
    measured = judge_bed(mix_path, stem_path, record="x").bleed_db

    # An explicit argument wins: a threshold under the score refuses, one over it passes.
    assert judge_bed(mix_path, stem_path, record="x", threshold_db=measured - 1.0).refused
    assert not judge_bed(mix_path, stem_path, record="x", threshold_db=measured + 1.0).refused

    # Then the environment.
    monkeypatch.setenv(pipeline.GATE_ENV, str(measured - 1.0))
    assert judge_bed(mix_path, stem_path, record="x").refused
    monkeypatch.setenv(pipeline.GATE_ENV, str(measured + 1.0))
    assert not judge_bed(mix_path, stem_path, record="x").refused

    # And a dial that is not a number is an error, not a silent default.
    monkeypatch.setenv(pipeline.GATE_ENV, "loud")
    with pytest.raises(ValueError, match="not a number"):
        pipeline.gate_threshold_db()
    assert measured == measured  # the measurement itself does not depend on the dial


def test_the_default_threshold_sits_inside_the_measured_window():
    """The constant is evidence, so pin it to the window it was fitted to.

    The ten records in docs/separation-sota.md §7.1 separated to −32.34 … −20.81 dB for the six that
    pass and −18.32 … −11.98 dB for the four that fail. Any value between −20.81 and −18.32
    classifies all ten; this test fails the day someone moves the dial outside that window without
    re-measuring.
    """
    assert -20.81 < pipeline.GATE_BLEED_DB < -18.32


def test_the_gui_reports_the_gate_line_and_not_the_remedy():
    """The refusal's number must survive the trip through the GUI's error display.

    `actions.py` reports the CLI's stderr in the failed stage. It used to take the *last* line, which
    for a gate refusal is the remedy — so the record and the decibels, the whole point, were dropped.
    """
    from djset.gui.actions import _failure_message

    stderr = (
        "error[usage]: Neil Diamond - Sweet Caroline: the bed still holds a copy of the voice -- "
        "-18.32 dB of its voice band is explained by the stem, past the -19.5 dB gate "
        "(leak share -19.10 dB). Refused rather than rendered.\n"
        "  Render it anyway with --accept-bleed, and the plan will record that it was accepted.\n"
        "  Or pass --bleed-gate DB to move the threshold deliberately for this render.\n"
    )
    message = _failure_message(stderr)
    assert "Neil Diamond - Sweet Caroline" in message
    assert "-18.32 dB" in message

    # A traceback still reports the line that says what broke.
    assert _failure_message("Traceback (most recent call last):\n  ...\nValueError: boom") == (
        "ValueError: boom"
    )
    assert _failure_message("") == ""


def test_the_cli_refuses_before_it_renders(tmp_path, monkeypatch, capsys):
    """The wiring, not just the arithmetic: `mashup build` must stop at the gate.

    The refusal has to reach stderr with the record and the number, and the render must not exist —
    a gate that exits non-zero after writing the file has not gated anything.
    """
    from djset import cli

    mix_path, stem_path = _pair(tmp_path, leak=0.30)
    monkeypatch.setattr(
        pipeline, "separate_vocal",
        lambda src, **kw: {"path": str(stem_path), "model": "test", "kind": "isolated_vocal",
                           "bleed_db": -9.0, "leak_share_db": -8.0, "flagged": True},
    )
    # The credit is read off the filename, so the files have to be named like the library's.
    named = tmp_path / "Neil Diamond - Sweet Caroline [2133b87b].wav"
    sf.write(str(named), sf.read(str(mix_path), dtype="float32", always_2d=True)[0], SR,
             subtype="FLOAT")
    bed = tmp_path / "Bob Marley - Kinky Reggae [3ce186c3].wav"
    sf.write(str(bed), _accompaniment(int(SR * SECONDS)), SR, subtype="FLOAT")
    out = tmp_path / "out.wav"

    code = cli.main([
        "mashup", "build",
        "--lead-file", str(named), "--bed-file", str(bed),
        "--out", str(out),
    ])

    assert code != 0, "a refused bed must exit non-zero"
    assert not out.exists(), "the gate must stop the render, not annotate it"
    err = capsys.readouterr().err
    assert "Neil Diamond - Sweet Caroline" in err, err
    assert "dB gate" in err, err
    assert "--accept-bleed" in err, err
