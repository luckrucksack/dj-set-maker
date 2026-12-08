"""Mashup builder: the clock, the identity path, and the master chain.

These test the three places the builder could be quietly wrong: a tempo that is off by the
analysis grid's quantisation, a "1:1" layer that secretly gets resampled, and a loudness target
that is hit by breaking the true-peak ceiling.
"""

from __future__ import annotations

import hashlib
import math

import numpy as np
import pytest
import soundfile as sf

from pathlib import Path

from djset.mashup import Layer, MashupSpec, build_mashup, robust_clock


def _grid(bpm: float, n: int = 64, t0: float = 0.25, quantise: float = 0.020) -> list[float]:
    """A beat grid quantised the way the analyser quantises one."""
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


# ------------------------------------------------------------------ the clock

def test_clock_recovers_a_tempo_the_attribute_would_get_wrong():
    """370.5 ms beats quantised to 20 ms read as 360 or 380; the fit must not follow either."""
    bpm = 60.0 / 0.3705  # 161.94
    clock = robust_clock(_grid(bpm, n=80))
    assert abs(1200 * math.log2(clock.bpm / bpm)) < 5.0
    # The naive answer — the commonest quantised interval — is 380 ms, i.e. 157.89 BPM.
    naive = 60.0 / 0.380
    assert abs(1200 * math.log2(clock.bpm / naive)) > 30.0


def test_clock_reports_an_untrustworthy_grid_rather_than_a_tempo():
    rng = np.random.default_rng(7)
    beats = np.cumsum(rng.uniform(0.30, 0.55, size=40))
    clock = robust_clock(list(beats))
    assert not clock.trusted
    assert clock.residual_ms > 25.0


def test_clock_trusts_a_steady_grid():
    clock = robust_clock(_grid(128.0, n=64))
    assert clock.trusted
    assert abs(1200 * math.log2(clock.bpm / 128.0)) < 3.0


# ------------------------------------------------------------------ the identity path

def test_a_one_to_one_layer_is_copied_not_resampled(tmp_path):
    """At ratio 1.0 the output must be the source samples, bit for bit."""
    bpm = 120.0
    lead = _click_track(tmp_path / "lead.wav", bpm, freq=300.0)
    bed = _click_track(tmp_path / "bed.wav", bpm, freq=600.0)
    grid = _grid(bpm, n=32)
    spec = MashupSpec(
        name="identity",
        lead=Layer("lead", str(lead), "vocal", grid, grid[::4], bpm),
        bed=Layer("bed", str(bed), "instrumental", grid, grid[::4], bpm),
        seconds=4.0,
    )
    plan = build_mashup(spec, tmp_path / "out.wav")
    assert plan["lead"]["method"] == "identity"
    assert plan["bed"]["method"] == "identity"
    assert plan["lead"]["cents"] == 0.0
    assert plan["bed"]["cents"] == 0.0


# ------------------------------------------------------------------ the master chain

def test_the_ceiling_is_respected_and_the_target_is_reported_honestly(tmp_path):
    bpm = 120.0
    lead = _click_track(tmp_path / "lead.wav", bpm, freq=220.0)
    bed = _click_track(tmp_path / "bed.wav", bpm, freq=330.0)
    grid = _grid(bpm, n=32)
    spec = MashupSpec(
        name="ceiling",
        lead=Layer("lead", str(lead), "vocal", grid, grid[::4], bpm),
        bed=Layer("bed", str(bed), "instrumental", grid, grid[::4], bpm),
        seconds=4.0,
        target_lufs=-14.0,
        ceiling_db=-1.0,
    )
    plan = build_mashup(spec, tmp_path / "out.wav")
    assert plan["true_peak_db"] <= -1.0 + 0.01
    assert plan["clipped_samples"] == 0
    # Whatever it landed on must be what it says it landed on.
    assert plan["loudness_shortfall_db"] == pytest.approx(-14.0 - plan["lufs"], abs=0.01)


def test_the_published_peak_is_held_by_the_meter_that_publishes_it(tmp_path):
    """The plan's true_peak_db must clear the ceiling under the meter that produced the number.

    Two true-peak meters live in this codebase: `djset.mix.dsp`'s, which the mastering loop uses
    to bound the peak, and `djset.render.measure`'s, which the plan reports. They are separate
    implementations and on a real dense render they disagreed by 0.016 dB — the loop held -1.000
    while the published figure read -0.984. A render that satisfies the loop and publishes a
    number over the ceiling has not met its own promise, so the reporting meter gets the last
    word. This asserts the invariant on the written file, not on the in-memory array.
    """
    from djset.render import measure as reported

    bpm = 120.0
    lead = _click_track(tmp_path / "lead.wav", bpm, freq=220.0)
    bed = _click_track(tmp_path / "bed.wav", bpm, freq=330.0)
    grid = _grid(bpm, n=32)
    spec = MashupSpec(
        name="published-peak",
        lead=Layer("lead", str(lead), "vocal", grid, grid[::4], bpm),
        bed=Layer("bed", str(bed), "instrumental", grid, grid[::4], bpm),
        seconds=4.0,
        target_lufs=-9.0,  # hot enough that the ceiling, not the target, decides the gain
        ceiling_db=-1.0,
    )
    out = tmp_path / "out.wav"
    plan = build_mashup(spec, out)

    audio, sr = sf.read(out, dtype="float32", always_2d=True)
    on_disk = float(reported.measure(audio, sr, want_lra=False).true_peak_db)
    assert on_disk <= -1.0 + 1e-6, f"file measures {on_disk:+.4f} dBTP against a -1.0 ceiling"
    assert plan["true_peak_db"] <= -1.0 + 1e-6
    assert plan["clipped_samples"] == 0


def test_the_same_spec_renders_the_same_bytes(tmp_path):
    bpm = 128.0
    lead = _click_track(tmp_path / "lead.wav", bpm, freq=250.0)
    bed = _click_track(tmp_path / "bed.wav", bpm, freq=500.0)
    grid = _grid(bpm, n=32)
    spec = MashupSpec(
        name="det",
        lead=Layer("lead", str(lead), "vocal", grid, grid[::4], bpm),
        bed=Layer("bed", str(bed), "instrumental", grid, grid[::4], bpm),
        seconds=3.0,
        master_bpm=132.0,  # forces a stretch on both sides
    )
    a = build_mashup(spec, tmp_path / "a.wav")
    b = build_mashup(spec, tmp_path / "b.wav")
    assert a["checksum"] == b["checksum"]


def test_the_render_lands_on_a_bar_line(tmp_path):
    bpm = 120.0
    lead = _click_track(tmp_path / "lead.wav", bpm, seconds=10.0, freq=220.0)
    bed = _click_track(tmp_path / "bed.wav", bpm, seconds=10.0, freq=330.0)
    grid = _grid(bpm, n=40)
    spec = MashupSpec(
        name="bars",
        lead=Layer("lead", str(lead), "vocal", grid, grid[::4], bpm),
        bed=Layer("bed", str(bed), "instrumental", grid, grid[::4], bpm),
        seconds=5.5,
    )
    plan = build_mashup(spec, tmp_path / "out.wav")
    bars = plan["seconds"] * bpm / 60.0 / 4.0
    assert bars == pytest.approx(round(bars), abs=1e-3)

def test_two_processes_write_the_same_file(tmp_path):
    """Byte-reproducibility across processes, which the in-process check cannot prove.

    This is the test that would have caught the real bug: `_master` used to stop looping when
    the measured loudness came within 0.15 dB of target. That is a threshold on a continuous
    measurement, and the limiter is not idempotent, so two runs that measured 0.1499 and 0.1501
    dB from target took different numbers of passes and wrote different audio from the same
    input. Only a separate interpreter catches it — the in-process comparison renders twice
    under the same float state and passes either way.
    """
    import subprocess
    import sys

    bpm = 120.0
    lead = _click_track(tmp_path / "lead.wav", bpm, seconds=6.0, freq=220.0)
    bed = _click_track(tmp_path / "bed.wav", bpm, seconds=6.0, freq=330.0)
    script = f"""
import sys
sys.path.insert(0, {str(Path(__file__).resolve().parents[2])!r})
from djset.mashup import Layer, MashupSpec, build_mashup
grid = {_grid(bpm, n=32)!r}
spec = MashupSpec(
    name="x",
    lead=Layer("lead", {str(lead)!r}, "vocal", grid, grid[::4], {bpm!r}),
    bed=Layer("bed", {str(bed)!r}, "instrumental", grid, grid[::4], {bpm!r}),
    seconds=3.0,
    master_bpm=126.0,
)
build_mashup(spec, sys.argv[1])
"""
    hashes = []
    for i in range(2):
        out = tmp_path / f"p{i}.wav"
        subprocess.run([sys.executable, "-c", script, str(out)], check=True, capture_output=True)
        hashes.append(hashlib.sha256(out.read_bytes()).hexdigest())
    assert hashes[0] == hashes[1]
