"""The bed's second pass: wired into the render path, and refused when it cannot measure.

The wiring is the point of this file. Batch 7's beds were cleaned by a driver that called a
module since deleted, so for a while `build_mashup` rendered whatever file it was handed with
the ghost still in it — and nothing failed. A test that only checks `clean_bed` would not have
caught that; these check the render path itself.
"""

from __future__ import annotations

import json
import math

import numpy as np
import pytest
import soundfile as sf

from djset.mashup import Layer, MashupSpec, build_mashup
from djset.mashup.bedclean import clean_bed, clean_bed_file, wiener_only_ladder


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


def _stem_pair(sr: int = 44100, seconds: float = 3.0, seed: int = 11):
    """A bed that carries a small ghost of a voice, which is what pass 1 actually leaves.

    Not "vocal = the bed": a fit against that removes most of the bed, the harm budget rejects
    every rung, and the test would then be measuring the guard instead of the removal.
    """
    rng = np.random.default_rng(seed)
    n = int(sr * seconds)
    t = np.arange(n) / sr
    voice = 0.25 * np.sin(2 * np.pi * 220 * t) * (0.5 + 0.5 * np.sin(2 * np.pi * 0.7 * t))
    voice = voice + 0.12 * np.sin(2 * np.pi * 660 * t) + 0.06 * np.sin(2 * np.pi * 1320 * t)
    music = 0.08 * rng.standard_normal(n)
    bed = (music + 0.15 * voice)[:, None]
    return bed, voice[:, None]


# ------------------------------------------------------------------ the rung

def test_the_ladder_is_the_wiener_rung_alone():
    """docs/surgery.md 7: the bin/iter escalation is wrong for a bed. The code says so."""
    assert [m.name for m in wiener_only_ladder()] == ["wiener"]


def test_clean_bed_removes_the_ghost_it_can_hear():
    bed, vocal = _stem_pair()
    out, report = clean_bed(bed, vocal)
    assert report["cleaned"] is True
    assert report["kept"] and report["kept"][0].startswith("wiener")
    assert np.abs(out - bed).max() > 0.0
    json.dumps(report)  # the plan carries this; numpy scalars would break the envelope


def test_a_silent_reference_is_recorded_not_fitted():
    """A stem with no singing has no ghost: surgery returns it unchanged and says why."""
    bed, _ = _stem_pair()
    out, report = clean_bed(bed, np.zeros_like(bed))
    assert report["cleaned"] is False
    assert report["reason"] == "degenerate_reference"
    # Equal to the float32 round-trip surgery does internally, not to the float64 input: the
    # dtype pass is not a subtraction, and the difference is 1e-9, not a ghost.
    assert np.array_equal(out.astype(np.float32), bed.astype(np.float32)), (
        "an unmeasurable reference must not touch the audio"
    )


# ------------------------------------------------------------------ the render path

def test_the_render_path_cleans_the_bed_when_a_vocal_stem_is_set(tmp_path, monkeypatch):
    """The wiring itself: a spec with `bed.debox` runs surgery, and the audio changes.

    This is the test that was missing when the de-box was deleted. `build_mashup` accepted any
    bed file, so a bed with the ghost still in it rendered happily and looked like a render.
    """
    import djset.surgery as surgery

    ladders: list = []
    real_run = surgery.run

    def spy(wanted, unwanted, **kwargs):
        ladders.append(kwargs.get("ladder"))
        return real_run(wanted, unwanted, **kwargs)

    monkeypatch.setattr(surgery, "run", spy)

    bpm = 120.0
    lead = _click_track(tmp_path / "lead.wav", bpm, freq=300.0)
    bed = _click_track(tmp_path / "bed.wav", bpm, freq=600.0)
    vocal = _click_track(tmp_path / "vocals.wav", bpm, freq=600.0)
    grid = _grid(bpm)

    def layer(path, role, **kw):
        return Layer(label=str(path), path=str(path), role=role, beats=grid, **kw)

    raw_spec = MashupSpec(name="raw", lead=layer(lead, "vocal"), bed=layer(bed, "instrumental"),
                          seconds=6.0)
    clean_spec = MashupSpec(name="clean", lead=layer(lead, "vocal"),
                            bed=layer(bed, "instrumental", debox=str(vocal)), seconds=6.0)

    raw = build_mashup(raw_spec, tmp_path / "raw.wav")
    clean = build_mashup(clean_spec, tmp_path / "clean.wav")

    assert ladders, "build_mashup never called djset.surgery.run"
    assert [m.name for m in ladders[0]] == ["wiener"], "the bed must use the wiener rung alone"
    assert raw["bed"]["clean"] is None
    assert clean["bed"]["clean"]["method"] == "surgery.wiener"
    assert raw["checksum"] != clean["checksum"], "the cleaned bed must reach the audio"
    json.dumps(clean)


def test_a_bed_with_no_vocal_stem_is_left_alone(tmp_path):
    bpm = 120.0
    lead = _click_track(tmp_path / "lead.wav", bpm, freq=300.0)
    bed = _click_track(tmp_path / "bed.wav", bpm, freq=600.0)
    grid = _grid(bpm)
    spec = MashupSpec(
        name="plain",
        lead=Layer(label="lead", path=str(lead), role="vocal", beats=grid),
        bed=Layer(label="bed", path=str(bed), role="instrumental", beats=grid),
        seconds=4.0,
    )
    plan = build_mashup(spec, tmp_path / "plain.wav")
    assert plan["bed"]["clean"] is None


# ------------------------------------------------------------------ the registry

def test_clean_bed_file_refuses_to_replace_a_registered_bed(tmp_path, monkeypatch):
    """A bed a published render was made from is an artifact, not scratch."""
    monkeypatch.setenv("DJSET_BEDS_INDEX", str(tmp_path / "beds.json"))
    sr = 44100
    bed, vocal = _stem_pair(sr=sr)
    bed_path = tmp_path / "no_vocals.wav"
    vocal_path = tmp_path / "vocals.wav"
    sf.write(bed_path, bed, sr, subtype="PCM_24")
    sf.write(vocal_path, vocal, sr, subtype="PCM_24")
    out = tmp_path / "bed-clean.wav"

    first = clean_bed_file(bed_path, vocal_path, out)
    assert out.exists() and first["sha256"]

    with pytest.raises(ValueError, match="registered bed"):
        clean_bed_file(bed_path, vocal_path, out)

    again = clean_bed_file(bed_path, vocal_path, out, force=True)
    assert again["sha256"] == first["sha256"], "the same input must give the same bed"


def test_the_cli_stage_exists_and_runs(tmp_path, monkeypatch, run_cli):
    """`djset clean-bed` is product code, not a driver's private function."""
    monkeypatch.setenv("DJSET_BEDS_INDEX", str(tmp_path / "beds.json"))
    sr = 44100
    bed, vocal = _stem_pair(sr=sr)
    bed_path, vocal_path = tmp_path / "no_vocals.wav", tmp_path / "vocals.wav"
    sf.write(bed_path, bed, sr, subtype="PCM_24")
    sf.write(vocal_path, vocal, sr, subtype="PCM_24")

    code, payload = run_cli(
        ["clean-bed", "--bed", str(bed_path), "--vocal", str(vocal_path),
         "--out", str(tmp_path / "out.wav"), "--json"]
    )
    assert code == 0
    assert payload["ok"] is True and payload["command"] == "clean-bed"
    assert payload["data"]["method"] == "surgery.wiener"
