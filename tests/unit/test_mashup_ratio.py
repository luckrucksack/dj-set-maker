"""Ratio renders: choosing the ratio, and proving the render did not stretch anything.

The feature is arithmetic that was already written and never called. These tests cover the
caller (`plan_ratio`), the spec's refusal of impossible ratios, and — the one that matters —
that a ratio render leaves *both* records at their own tempo, which is the entire claim.
"""

from __future__ import annotations

import math

import numpy as np
import pytest
import soundfile as sf

from djset.mashup import Layer, MashupSpec, build_mashup, plan_ratio


def _grid(bpm: float, n: int = 64, t0: float = 0.25, quantise: float = 0.020) -> list[float]:
    period = 60.0 / bpm
    return [round((t0 + i * period) / quantise) * quantise for i in range(n)]


def _click_track(path, bpm: float, seconds: float = 8.0, sr: int = 44100, freq: float = 440.0):
    n = int(sr * seconds)
    t = np.arange(n) / sr
    x = (0.05 * np.sin(2 * math.pi * freq * t)).astype(np.float32)
    period = 60.0 / bpm
    for k in range(int(seconds / period)):
        i = int(k * period * sr)
        m = min(400, n - i)
        x[i : i + m] += (0.7 * np.exp(-np.arange(m) / 60.0)).astype(np.float32)
    sf.write(path, np.stack([x, x], axis=1), sr, subtype="PCM_16")
    return path


# ------------------------------------------------------------- choosing the ratio

def test_plan_ratio_reads_the_worked_example_as_three_two():
    """Devo 157.89 over Esquivel 105.30 is the document's worked example: 3:2 within 0.6 c."""
    plan = plan_ratio(157.8947368421053, 105.30)
    assert plan.label == "3:2"
    assert plan.bed_ratio == (2, 3)  # (bed, lead) -- the form MashupSpec takes
    assert abs(plan.error_cents) < 1.0
    assert plan.evidence == "musical"
    assert plan.bed_target_bpm == pytest.approx(105.26, abs=0.05)
    assert abs(plan.bed_stretch_cents) < 1.0  # the bed plays at its own tempo
    assert plan.coincidence_s == pytest.approx(3 * 60.0 / 157.8947368421053, rel=1e-6)


def test_plan_ratio_finds_the_fifth_for_the_lounge_pair():
    plan = plan_ratio(125.84573748308526, 100.61601642710471)
    assert plan.label == "5:4"
    assert plan.bed_ratio == (4, 5)
    assert plan.evidence == "musical"


def test_plan_ratio_refuses_a_coincidence_of_two_numbers():
    """120 and 82 divide to 0.683, which is 2:3 only to within 43 cents. Not a ratio."""
    with pytest.raises(ValueError, match="not a musical ratio"):
        plan_ratio(120.0, 82.0)


def test_plan_ratio_can_report_a_match_the_grid_cannot_resolve():
    """With the measurement band supplied, the same pair is 'measurement', not 'musical'."""
    plan = plan_ratio(120.0, 82.0, measurement_cents=45.0, require_musical=False)
    assert plan.evidence == "measurement"
    assert abs(plan.error_cents) > 40.0


# ------------------------------------------------------------- the spec's guards

def test_spec_reduces_a_ratio_to_lowest_terms():
    spec = MashupSpec(
        name="x",
        lead=Layer(label="l", path="l.wav", role="vocal", beats=[]),
        bed=Layer(label="b", path="b.wav", role="instrumental", beats=[]),
        bed_ratio=(2, 4),
    )
    assert spec.bed_ratio == (1, 2)


@pytest.mark.parametrize("ratio", [(0, 3), (-1, 2), (1, 0), (1.5, 2), ("2", 3)])
def test_spec_rejects_a_ratio_it_cannot_render(ratio):
    with pytest.raises(ValueError):
        MashupSpec(
            name="x",
            lead=Layer(label="l", path="l.wav", role="vocal", beats=[]),
            bed=Layer(label="b", path="b.wav", role="instrumental", beats=[]),
            bed_ratio=ratio,
        )


# ------------------------------------------------------------- the render claim

def test_a_ratio_render_stretches_neither_record(tmp_path):
    """5:4 with both records at their own tempo: both layers render as identity."""
    lead_path = _click_track(tmp_path / "lead.wav", 120.0)
    bed_path = _click_track(tmp_path / "bed.wav", 80.0)
    lead = Layer(label="lead", path=str(lead_path), role="vocal",
                 beats=_grid(120.0), bpm_hint=120.0)
    bed = Layer(label="bed", path=str(bed_path), role="instrumental",
                beats=_grid(80.0), bpm_hint=80.0)
    spec = MashupSpec(name="01-ratio-render", lead=lead, bed=bed,
                      bed_ratio=(2, 3), seconds=6.0)

    plan = build_mashup(spec, tmp_path / "01-ratio-render.wav")

    assert plan["lead"]["method"] == "identity"
    assert plan["bed"]["method"] == "identity"
    assert plan["lead"]["cents"] == pytest.approx(0.0, abs=1e-6)
    assert plan["bed"]["cents"] == pytest.approx(0.0, abs=1e-6)
    assert plan["bed"]["beat_ratio"] == "2:3"
    assert plan["bed"]["target_bpm"] == pytest.approx(80.0, abs=1e-6)
    assert plan["bed"]["bed_beats_per_master_bar"] == pytest.approx(4 * 2 / 3, abs=1e-4)
    assert plan["bed"]["lattice_coincidence_s"] == pytest.approx(1.5, abs=1e-6)
    assert plan["bed"]["native_ratio_cents"] == pytest.approx(0.0, abs=1e-6)
    assert plan["clipped_samples"] == 0

    again = build_mashup(spec, tmp_path / "01-ratio-render-b.wav")
    assert again["checksum"] == plan["checksum"]


def test_unison_records_the_tempo_difference_as_its_ratio_error(tmp_path):
    """At 1:1 the ratio error is the old tempo difference in cents, so plans stay comparable."""
    lead_path = _click_track(tmp_path / "lead.wav", 120.0)
    bed_path = _click_track(tmp_path / "bed.wav", 121.0)
    lead = Layer(label="lead", path=str(lead_path), role="vocal",
                 beats=_grid(120.0), bpm_hint=120.0)
    bed = Layer(label="bed", path=str(bed_path), role="instrumental",
                beats=_grid(121.0), bpm_hint=121.0)
    plan = build_mashup(
        MashupSpec(name="02-unison", lead=lead, bed=bed, seconds=6.0),
        tmp_path / "02-unison.wav",
    )
    assert plan["bed"]["beat_ratio"] == "1:1"
    expected = 1200 * math.log2(120.0 / 121.0)
    assert plan["bed"]["native_ratio_cents"] == pytest.approx(expected, abs=0.5)
