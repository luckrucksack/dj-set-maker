"""The plan-time placement warning: a ranker of risk, not a gate.

Ten verdicted renders give a weak signal (AUC 0.86 on 21 pairs, driven by the two tightest
keeps) and a clear counter-example: Mansfield at 23.1 ms is a keeper, Heart of Glass at 9.8 ms
is a reject. So the surface is a sentence in the plan, and these tests pin the bands.
"""

from __future__ import annotations

import math

import numpy as np
import soundfile as sf

from djset.mashup import Layer, MashupSpec, build_mashup
from djset.mashup.build import placement_warning


def test_a_tight_lead_says_nothing():
    assert placement_warning(8.8, "bohemian") is None
    assert placement_warning(19.9, "bohemian") is None


def test_a_mid_lead_reports_the_entry_uncertainty():
    msg = placement_warning(23.1, "mansfield-fanfare")
    assert msg is not None and "23.1 ms" in msg and "+/-23 ms" in msg
    assert "loose" not in msg


def test_a_loose_lead_says_the_entry_is_a_guess():
    msg = placement_warning(45.5, "esquivel-muchacha")
    assert msg is not None and "loose" in msg and "unplaced" in msg


def _click(path, seconds=8.0, sr=44100, period=0.5):
    n = int(sr * seconds)
    t = np.arange(n) / sr
    x = (0.05 * np.sin(2 * math.pi * 220.0 * t)).astype(np.float32)
    for k in range(int(seconds / period)):
        i = int(k * period * sr)
        m = min(400, n - i)
        x[i : i + m] += (0.7 * np.exp(-np.arange(m) / 60.0)).astype(np.float32)
    sf.write(path, np.stack([x, x], axis=1), sr, subtype="PCM_16")
    return path


def test_the_render_records_it(tmp_path):
    p = _click(tmp_path / "a.wav")
    # A deliberately wobbly lead grid: every other beat 60 ms late.
    beats = [round((0.25 + i * 0.5 + (0.06 if i % 2 else 0.0)) / 0.02) * 0.02 for i in range(16)]
    lead = Layer(label="wobbly", path=str(p), role="vocal", beats=beats, bpm_hint=120.0)
    bed = Layer(label="bed", path=str(p), role="instrumental",
                beats=[round((0.25 + i * 0.5) / 0.02) * 0.02 for i in range(16)], bpm_hint=120.0)
    plan = build_mashup(MashupSpec(name="03-placement", lead=lead, bed=bed, seconds=4.0),
                        tmp_path / "03-placement.wav")
    assert plan["lead"]["placement_warning"] is not None
    assert "lead grid" in plan["lead"]["placement_warning"]
