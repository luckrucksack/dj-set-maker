"""End-to-end: sequence a library, plan it, render it, and check the output is real.

These tests render actual audio from the fixture WAVs — no mocked buffers — because every
interesting failure in a renderer (a click, a drift, a non-deterministic hash) only appears
in the samples.
"""

from __future__ import annotations

import hashlib
import json
import math
import platform
import sys

import numpy as np
import pytest
import soundfile as sf

from djset.mix.project import build_transitions, plan_placements, save_plan
from djset.mix.render import render
from djset.mix.sequence import sequence
from tests.mixlib import seed_library

MUSICAL = ["prog_am_120.wav", "prog_fsm_124.wav", "prog_c_128.wav"]
CLICKS = ["click128.wav", "click90.wav"]


def _build(conn, cands, name="test-mix", keylock="repitch", bars=4.0, max_jump=137.0):
    result = sequence(cands, mode="mood", max_bpm_jump_cents=max_jump)
    grids = {}
    from djset.mix.timeline import BeatGrid
    from djset.store import queries

    for c in result["order"]:
        attrs = queries.get_attributes(conn, c.recording_id)
        grids[c.recording_id] = BeatGrid.from_attribute(
            attrs["beat_grid"].value if "beat_grid" in attrs else None, c.bpm, c.duration_s
        )
    placements, tempo, _ = plan_placements(result["order"], grids, transition_bars=bars)
    transitions = build_transitions(result["order"], placements, bars, keylock=keylock)
    ids = save_plan(conn, name, result["order"], placements, tempo, transitions, keylock=keylock)
    return ids, result, placements, tempo, transitions


def _sha(path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def test_a_mix_renders_to_one_file_with_the_right_duration(tmp_path, fixtures_dir) -> None:
    conn, cands = seed_library(tmp_path, fixtures_dir, MUSICAL)
    ids, result, placements, tempo, transitions = _build(conn, cands)
    out = tmp_path / "mix.wav"
    r = render(conn, ids["project_id"], out, sample_rate=44100)

    assert out.exists() and out.stat().st_size > 100_000
    assert r.channels == 2 and r.sample_rate == 44100
    # The file must be as long as the timeline says, to within a sample.
    assert r.duration_s == pytest.approx(tempo.total_seconds, abs=1 / 44100)
    assert r.track_count == len(MUSICAL)


def test_the_render_is_deterministic_byte_for_byte(tmp_path, fixtures_dir) -> None:
    """The brief's hard requirement: same project, twice, same sha256."""
    conn, cands = seed_library(tmp_path, fixtures_dir, MUSICAL)
    ids, *_ = _build(conn, cands)
    a = render(conn, ids["project_id"], tmp_path / "a.wav")
    b = render(conn, ids["project_id"], tmp_path / "b.wav")
    assert a.checksum == b.checksum
    assert _sha(tmp_path / "a.wav") == _sha(tmp_path / "b.wav")


def test_both_keylock_modes_place_the_same_audio(tmp_path, fixtures_dir) -> None:
    """Mode changes timbre only. If placement moved, switching modes would move the beat."""
    conn, cands = seed_library(tmp_path, fixtures_dir, MUSICAL)
    ids, *_ = _build(conn, cands)
    rep = render(conn, ids["project_id"], tmp_path / "rep.wav", keylock="repitch", measure=False)
    st = render(conn, ids["project_id"], tmp_path / "st.wav", keylock="stretch", measure=False)
    assert rep.duration_s == pytest.approx(st.duration_s, abs=1 / 44100)
    assert rep.keylock == "repitch" and st.keylock == "stretch"


def test_no_clipping_and_no_silence_inside_a_musical_mix(tmp_path, fixtures_dir) -> None:
    # prog_c_128 has 200 ms rests between its phrases in the *source* file, so it cannot be
    # used to prove the renderer adds no silence. These two are continuous throughout.
    conn, cands = seed_library(tmp_path, fixtures_dir, ["prog_am_120.wav", "prog_fsm_124.wav"])
    ids, *_ = _build(conn, cands)
    r = render(conn, ids["project_id"], tmp_path / "mix.wav", ceiling_db=-1.0)
    assert r.clipped_samples == 0
    assert r.peak_db <= -0.99
    assert r.silence_gaps == [], f"unexpected silence: {r.silence_gaps}"


def test_the_master_is_continuous_across_every_track_boundary(tmp_path, fixtures_dir) -> None:
    """No clicks. A click is a single-sample jump, so look at the derivative, not the level."""
    conn, cands = seed_library(tmp_path, fixtures_dir, MUSICAL)
    ids, result, placements, tempo, transitions = _build(conn, cands)
    out = tmp_path / "mix.wav"
    render(conn, ids["project_id"], out)
    audio, sr = sf.read(out, dtype="float64", always_2d=True)

    d = np.abs(np.diff(audio[:, 0]))
    # A discontinuity of more than ~6% of full scale between adjacent samples is a click on
    # any material whose own slew stays below that. Compare against the signal's own 99.99th
    # percentile slope so the test scales with the material.
    limit = max(np.percentile(d, 99.99) * 3.0, 0.05)
    jumps = np.flatnonzero(d > limit)
    assert jumps.size == 0, f"discontinuity at sample {jumps[:5]} (limit {limit:.4f})"

    # And every join specifically: the sample either side of each transition boundary.
    for tr in transitions:
        b = placements[tr.to_index].start_beat
        s = int(round(tempo.seconds_at(b) * sr))
        if 1 < s < len(audio) - 1:
            assert abs(audio[s, 0] - audio[s - 1, 0]) <= limit


def test_clicks_land_on_the_master_grid(tmp_path, fixtures_dir) -> None:
    """Beat lock, measured: onsets in the render must sit on the grid, not near it."""
    # Two copies of the same click track: same tempo, so no ramp, and every onset in the
    # render is a click. Mixing in a chord fixture would put its non-grid attacks into the
    # measurement and blame the renderer for the material.
    conn, cands = seed_library(
        tmp_path,
        fixtures_dir,
        ["click128.wav"],
        aliases={"click128b.wav": "click128.wav"},
    )
    ids, result, placements, tempo, transitions = _build(conn, cands, bars=2.0)
    out = tmp_path / "clicks.wav"
    render(conn, ids["project_id"], out)
    audio, sr = sf.read(out, dtype="float64", always_2d=True)

    # Where does the click actually land, relative to the beat it is supposed to be on?
    # Asking the question that way avoids inventing an onset detector: a 5 ms envelope peak
    # inside a +/-30 ms window around each grid beat is the measurement, and a missing or
    # misplaced click shows up as a large offset rather than as a detector bug.
    mono = np.abs(audio[:, 0])
    win = int(0.005 * sr)
    env = np.convolve(mono, np.ones(win) / win, mode="same")
    errors = []
    for b in range(int(tempo.total_beats)):
        t = tempo.seconds_at(b)
        lo, hi = int((t - 0.030) * sr), int((t + 0.030) * sr)
        if lo < 0 or hi >= env.size:
            continue
        peak = lo + int(np.argmax(env[lo:hi]))
        errors.append(peak / sr - t)
    errors = np.array(errors)
    assert errors.size >= 8
    assert np.abs(errors).max() < 0.012, f"worst click offset {np.abs(errors).max() * 1000:.1f} ms"
    # Lock, not just proximity: the offset must not grow across the set. A renderer that
    # accumulated source positions would drift here and nowhere else.
    assert abs(errors[-1] - errors[0]) < 0.003, (
        f"click offset drifted {errors[0] * 1000:.1f} -> {errors[-1] * 1000:.1f} ms"
    )


def test_a_preview_window_matches_the_final_render(tmp_path, fixtures_dir) -> None:
    """One conductor: the same code path renders a window and the whole thing.

    The interior must match sample for sample. The edges are allowed to differ because the
    master limiter's envelope is computed over the span it is given, and the final 50 ms fade
    belongs to the end of a render — both are documented, and neither is a second code path.
    """
    conn, cands = seed_library(tmp_path, fixtures_dir, MUSICAL)
    ids, result, placements, tempo, transitions = _build(conn, cands)
    full = render(conn, ids["project_id"], tmp_path / "full.wav", measure=False)
    a, b = 16.0, 32.0
    win = render(
        conn, ids["project_id"], tmp_path / "win.wav", start_beat=a, end_beat=b, measure=False
    )
    full_audio, sr = sf.read(full.path, dtype="float64", always_2d=True)
    win_audio, _ = sf.read(win.path, dtype="float64", always_2d=True)

    # 16 mix beats at ~120 BPM is 8 s, and the tempo map is what decides it exactly.
    assert win.duration_s == pytest.approx((b - a) * 60.0 / tempo.bpm_at(a), abs=0.2)
    start = int(round(tempo.seconds_at(a) * sr))
    n = min(len(win_audio), len(full_audio) - start)
    interior = slice(int(0.1 * sr), n - int(0.1 * sr))
    diff = np.abs(win_audio[interior] - full_audio[start : start + n][interior])
    assert diff.max() < 1e-3, f"preview drifted from the final by {diff.max():.6f}"


def test_golden_hash_of_a_fixed_project(tmp_path, fixtures_dir) -> None:
    """Determinism, proved twice in one process, then pinned.

    A pinned constant alone proves the file did not change; it says nothing about whether two
    renders agree. So render the same project twice, assert the two hashes match each other,
    and only then assert against the pin — which catches a deliberate re-pin as well.
    """
    conn, cands = seed_library(tmp_path, fixtures_dir, MUSICAL)
    ids, *_ = _build(conn, cands, name="golden")
    first = render(conn, ids["project_id"], tmp_path / "golden_a.wav")
    second = render(conn, ids["project_id"], tmp_path / "golden_b.wav")
    assert first.checksum == second.checksum, (
        f"two renders of the same project differ: {first.checksum} != {second.checksum}"
    )
    pinned = GOLDEN_SHA256.get(sys.platform)
    if pinned is None:
        pytest.skip(
            f"no render pin has been taken on {sys.platform} ({platform.machine()}); the "
            "two-render determinism asserted above is the cross-platform guarantee, and the "
            "pin is per platform because resample_poly's last bits differ by CPU architecture."
        )
    assert first.checksum == pinned, (
        f"the renderer's bytes changed on {sys.platform}: {first.checksum} != {pinned}. "
        "Re-pin only with evidence that the audio did not change (see the notes above)."
    )


def test_the_render_keeps_the_rests_that_are_in_the_material(tmp_path, fixtures_dir) -> None:
    """Fidelity check from the other side: the renderer must not invent silence, and must not
    fill in silence that the track actually has."""
    # 130.4 against 120.0 is 144 cents apart, so the default limit would split them; the
    # point of this test is fidelity, not tempo policy.
    conn, cands = seed_library(tmp_path, fixtures_dir, ["prog_c_128.wav", "prog_am_120.wav"])
    ids, *_ = _build(conn, cands, max_jump=None)
    r = render(conn, ids["project_id"], tmp_path / "mix.wav")
    # The source has ~200 ms rests about every 3.75 s; the render carries them through.
    assert len(r.silence_gaps) >= 3
    assert all(g["duration_ms"] < 260 for g in r.silence_gaps)


def test_rendering_never_touches_the_source_files(tmp_path, fixtures_dir) -> None:
    conn, cands = seed_library(tmp_path, fixtures_dir, MUSICAL)
    before = {p.name: _sha(p) for p in (tmp_path / "audio").iterdir()}
    ids, *_ = _build(conn, cands)
    render(conn, ids["project_id"], tmp_path / "mix.wav")
    after = {p.name: _sha(p) for p in (tmp_path / "audio").iterdir()}
    assert before == after


# Pinned 2026-12-06 against the fixture library (prog_am_120, prog_fsm_124, prog_c_128),
# 8-bar transitions, repitch. A change here means the DSP changed: re-pin deliberately, and
# say in the commit what changed and why the new number is the right one.
# Re-pinned after the overlap clamp: a transition may no longer ask the incoming track for
# more overlap than it has, so the 16 s fixtures now get 6-bar transitions with 2 bars of body
# instead of 8-bar transitions that consumed the whole incoming track.
# Re-pinned again when the limiter moved from sample peak to true peak: it now bounds what the
# converter reconstructs, so every render sits a little lower. Peak-vs-true-peak is asserted
# separately in tests/unit/test_mix_dsp.py.
# Re-pinned when the true-peak envelope was aligned to resample_poly's group delay: the first
# version of the envelope sat ~10 samples to the side of the peaks it was bounding, so the
# limiter under-read them. The real 12-minute mix measured -0.28 dBTP against a -1.0 ceiling
# before the fix.
# Re-pinned after the limiter's measured trim: the gain envelope reshapes the waveform, so the
# processed signal reconstructs peaks the input never had, and one measured trim closes it.
# Re-pinned when the limiter moved to the corrected true-peak meter (architecture step 2b).
# The audio did not change: max sample difference between the two builds is 0.000000
# (-138.5 dB, one float32 ULP), LUFS agrees to six decimals, and both files measure
# -1.000 dBTP. What changed is a 1e-9 dB trim that used to fire on a float comparison at
# exactly the ceiling and no longer does. Re-pin only with that kind of evidence.
#
# One pin per platform, because the render is reproducible on a machine but not identical
# between CPU architectures. Measured with a stage-by-stage probe on arm64 (macOS) and x86_64
# (the CI runner): the fixture bytes, the libsndfile decode and the mono->stereo repeat are
# bit-identical on both, and the divergence appears at `scipy.signal.resample_poly` alone —
# its polyphase FIR returns last-bit-different float64 on the two architectures (sample 7 of
# prog_am: 0.044250917 vs 0.044250924), and the stretch/mix/master chain carries that
# difference to a wholly different file. Same scipy (1.18.1), same numpy, same libsndfile;
# ffmpeg never enters the path because `decode._read` takes libsndfile first for WAV.
#
# So the guarantee is "same machine, same bytes", and it holds on every platform — asserted
# by the two-render check above, which runs everywhere. The pin then catches a deliberate or
# accidental change to the renderer on each platform separately. A platform with no pin
# recorded skips, naming itself, rather than passing on a constant nobody measured.
GOLDEN_SHA256 = {
    "darwin": "478199bbb97826fce378909010d0da5ca539470612177726bccdb42ec2b79396",
    "linux": "9e755b881540d4495c874312437d937881b2c43fb868f5afe1b6be14527b158e",
}
