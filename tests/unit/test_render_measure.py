"""Unit tests for djset.render.measure — the one meter.

The load-bearing test here is ``test_silence_gaps_matches_the_reference_loop``: a naive
sample-by-sample implementation is kept in the test file as the oracle, and the streaming
implementation must agree with it across random signals, mono and stereo, and block sizes
small enough that most gaps straddle a block boundary. Everything else pins a value that
was measured, not recalled.
"""

from __future__ import annotations

import json
import math

import numpy as np
import pytest

from djset.render import measure as m

SR = 8000  # cheap; every number below is rate-independent except the LUFS pins


def tone(sec: float, amp: float = 0.5, freq: float = 440.0, sr: int = SR) -> np.ndarray:
    t = np.arange(int(sec * sr)) / sr
    return (amp * np.sin(2 * np.pi * freq * t)).astype(np.float32)


def silence(sec: float, sr: int = SR) -> np.ndarray:
    return np.zeros(int(sec * sr), np.float32)


def naive_gaps(
    audio: np.ndarray, sr: int, threshold_db: float = -60.0, min_ms: float = 120.0
) -> list[dict]:
    """The oracle: the sample-by-sample loop both old implementations used."""
    mono = np.abs(audio) if audio.ndim == 1 else np.max(np.abs(audio), axis=1)
    quiet = mono < 10 ** (threshold_db / 20.0)
    min_run = int(sr * min_ms / 1000.0)
    out: list[dict] = []
    i, n = 0, len(quiet)
    while i < n:
        if not quiet[i]:
            i += 1
            continue
        j = i
        while j < n and quiet[j]:
            j += 1
        if j - i >= min_run:
            out.append(
                {
                    "start_s": round(i / sr, 3),
                    "duration_ms": round((j - i) * 1000.0 / sr, 1),
                }
            )
        i = j
    return out


# ------------------------------------------------------------------ levels


def test_sample_peak_is_the_largest_sample() -> None:
    assert m.sample_peak_db(tone(1.0, amp=0.1)) == pytest.approx(-20.0, abs=1e-4)
    assert m.sample_peak_db(tone(1.0, amp=1.0)) == pytest.approx(0.0, abs=1e-4)


def test_rms_of_a_sine_matches_the_analytic_value() -> None:
    # A sine of amplitude A has RMS A/sqrt(2): 0.1/sqrt(2) is -23.0103 dBFS.
    assert m.rms_db(tone(1.0, amp=0.1)) == pytest.approx(
        20 * math.log10(0.1 / math.sqrt(2)), abs=1e-3
    )


def whole_file_true_peak(x: np.ndarray, factor: int = 4) -> float:
    """Independent oracle: one resample per channel over the entire signal, no blocking."""
    from scipy.signal import resample_poly

    x = x if x.ndim == 2 else x[:, None]
    peak = max(
        float(np.max(np.abs(resample_poly(x[:, c].astype(np.float64), factor, 1))))
        for c in range(x.shape[1])
    )
    return 20 * math.log10(max(peak, 1e-9))


def faded_sine(sec: float, freq: float, phase_deg: float, amp: float = 0.9, sr: int = 48000) -> np.ndarray:
    """A sine that is smooth at both ends, so the analytic peak is exactly ``amp``."""
    n = int(sec * sr)
    t = np.arange(n) / sr
    fade = int(0.005 * sr)
    w = np.ones(n)
    w[:fade] = np.hanning(2 * fade)[:fade]
    w[-fade:] = np.hanning(2 * fade)[fade:]
    return (amp * np.sin(2 * np.pi * freq * t + np.deg2rad(phase_deg)) * w).astype(np.float32)


@pytest.mark.parametrize(
    "signal",
    [
        faded_sine(2.0, 4800.0, 67.5),
        np.stack([faded_sine(2.0, 1000.0, 0.0), faded_sine(2.0, 3170.0, 0.0)], axis=1),
        (np.random.default_rng(1).standard_normal((48000, 2)) * 0.3).astype(np.float32),
    ],
    ids=["mono-sine", "stereo-differing", "noise"],
)
def test_true_peak_matches_a_whole_file_reference(signal: np.ndarray) -> None:
    """The streaming meter must equal an unblocked per-channel resample, exactly."""
    assert m.true_peak_db(signal, 48000) == pytest.approx(whole_file_true_peak(signal), abs=1e-6)


def test_true_peak_does_not_depend_on_block_size() -> None:
    """The old implementation read +0.76 dB high with its default 1 s blocks.

    Block edges are an artefact of the implementation, not a property of the signal, so
    the answer must not move when the block size does.
    """
    x = faded_sine(2.0, 4800.0, 67.5)
    values = [m.true_peak_db(x, 48000, block_s=b) for b in (0.05, 0.25, 1.0, 2.0, 10.0)]
    assert max(values) - min(values) < 1e-9


def test_true_peak_sees_per_channel_peaks_not_the_collapsed_envelope() -> None:
    """True peak is per channel; collapsing to max(|L|,|R|) first is a different signal."""
    x = np.stack([faded_sine(2.0, 1000.0, 0.0), faded_sine(2.0, 3170.0, 0.0)], axis=1)
    collapsed = m.true_peak_db(np.max(np.abs(x), axis=1), 48000)
    per_channel = m.true_peak_db(x, 48000)
    # The collapsed envelope is a different, rectified signal: it oversamples into
    # artificial peaks and reads ~0.12 dB high here. They must not agree.
    assert abs(per_channel - collapsed) > 0.05
    assert per_channel == pytest.approx(whole_file_true_peak(x), abs=1e-6)


def test_true_peak_finds_the_intersample_peak() -> None:
    """0.9 amplitude at fs/4, 45 degrees: samples read -3.9 dBFS, truth is -0.915."""
    x = faded_sine(2.0, 12000.0, 45.0)
    assert m.sample_peak_db(x) < -3.5
    assert m.true_peak_db(x, 48000) == pytest.approx(20 * math.log10(0.9), abs=0.05)


def test_true_peak_never_reads_below_sample_peak() -> None:
    """Property: oversampling can only find higher peaks, never lower ones."""
    rng = np.random.default_rng(3)
    for _ in range(20):
        x = (rng.standard_normal((2048, 2)) * 0.3).astype(np.float32)
        assert m.true_peak_db(x, SR) >= m.sample_peak_db(x) - 1e-6


def test_clipped_samples_counts_the_threshold_itself() -> None:
    x = np.array([0.5, 0.998, 0.999, 0.9995, -1.0], np.float32)
    # 0.999 and above: the three last samples.
    assert m.clipped_samples(x) == 3


# ------------------------------------------------------------------ loudness


def test_lufs_is_the_reference_implementation() -> None:
    """The meter must not reimplement BS.1770 — it must be pyloudnorm, with these args."""
    import pyloudnorm as pyln

    x = tone(5.0, amp=0.1, freq=1000.0, sr=44100)
    assert m.lufs(x, 44100) == pytest.approx(float(pyln.Meter(44100).integrated_loudness(x)))


def test_lufs_pinned_value() -> None:
    # -20 dBFS 1 kHz sine, 5 s, measured with pyloudnorm (the reference): -23.05 LUFS.
    # Note it is 0.65 dB above the unweighted analytic -23.70, because K-weighting is not
    # flat at 1 kHz. That gap is the filter doing its job, not an error.
    assert m.lufs(tone(5.0, amp=0.1, freq=1000.0, sr=44100), 44100) == pytest.approx(
        -23.05, abs=0.05
    )


def test_lra_of_a_20db_step_is_about_20_lu() -> None:
    x = np.concatenate([tone(5.0, amp=0.1, sr=44100), tone(5.0, amp=0.01, sr=44100)])
    assert m.loudness_range(x, 44100) == pytest.approx(21.0, abs=1.5)


def test_lra_of_a_steady_signal_is_small() -> None:
    steady = m.loudness_range(tone(10.0, amp=0.1, sr=44100), 44100)
    stepped = m.loudness_range(
        np.concatenate([tone(5.0, amp=0.1, sr=44100), tone(5.0, amp=0.01, sr=44100)]), 44100
    )
    assert steady is not None and stepped is not None
    assert steady < stepped


def test_loudness_is_none_rather_than_guessed_for_short_signals() -> None:
    # 0.1 s has no integrated loudness and no short-term blocks. None, not a number.
    assert m.lufs(tone(0.1), SR) is None
    assert m.loudness_range(tone(0.1), SR) is None


# ------------------------------------------------------------------ silence gaps


def test_silence_gaps_finds_a_known_gap() -> None:
    x = np.concatenate([tone(1.0), silence(0.5), tone(1.0)])
    gaps = m.silence_gaps(x, SR)
    assert len(gaps) == 1
    assert gaps[0]["start_s"] == pytest.approx(1.0, abs=1e-3)
    # 500 ms plus the tone's own zero-crossing samples at either edge of the silence.
    assert gaps[0]["duration_ms"] == pytest.approx(500.0, abs=0.5)


def test_silence_gaps_is_the_same_for_mono_and_stereo() -> None:
    x = np.concatenate([tone(1.0), silence(0.5), tone(1.0)])
    assert m.silence_gaps(x, SR) == m.silence_gaps(np.stack([x, x], axis=1), SR)


def test_silence_gaps_at_both_ends() -> None:
    head = m.silence_gaps(np.concatenate([silence(0.3), tone(0.5)]), SR)
    assert head[0]["start_s"] == 0.0

    tail = m.silence_gaps(np.concatenate([tone(0.5), silence(0.3)]), SR)
    assert tail[-1]["start_s"] == pytest.approx(0.5, abs=1e-3)


def test_silence_gaps_min_duration_is_inclusive() -> None:
    exactly = np.concatenate([tone(0.5), silence(0.12), tone(0.5)])
    assert len(m.silence_gaps(exactly, SR)) == 1

    just_under = np.concatenate([tone(0.5), silence(0.119), tone(0.5)])
    assert m.silence_gaps(just_under, SR) == ()


def test_silence_gaps_degenerate_inputs() -> None:
    assert m.silence_gaps(np.zeros(0, np.float32), SR) == ()
    assert m.silence_gaps(tone(1.0), SR) == ()
    assert m.silence_gaps(silence(1.0), SR) == ({"start_s": 0.0, "duration_ms": 1000.0},)


@pytest.mark.parametrize("block", [16, 64, 256, 4096])
def test_silence_gaps_matches_the_reference_loop(block: int, monkeypatch: pytest.MonkeyPatch) -> None:
    """Property: the streaming run-finder equals the naive loop, at any block size.

    Small blocks are the point — they force most gaps to straddle a block boundary, which
    is where a streaming implementation gets the stitching wrong.
    """
    monkeypatch.setattr(m, "_BLOCK", block)
    rng = np.random.default_rng(7)

    for _ in range(60):
        n = int(rng.integers(0, 2500))
        x = (rng.standard_normal(n) * 0.02).astype(np.float32)
        for _ in range(int(rng.integers(0, 5))):
            if n == 0:
                break
            s = int(rng.integers(0, n))
            length = int(rng.integers(0, n - s + 1))
            x[s : s + length] = 0.0
        if rng.random() < 0.5 and n:
            x = np.stack([x, x], axis=1)

        min_ms = float(rng.choice([0.0, 50.0, 120.0, 300.0]))
        assert list(m.silence_gaps(x, SR, min_ms=min_ms)) == naive_gaps(x, SR, min_ms=min_ms)


# ------------------------------------------------------------------ measure()


def test_measure_reports_every_field() -> None:
    x = np.concatenate([tone(1.0, amp=0.5), silence(0.5), tone(1.0, amp=0.5)])
    result = m.measure(x, SR, want_lufs=False, want_lra=False)

    assert result.duration_s == pytest.approx(2.5, abs=1e-3)
    assert result.sample_peak_db == pytest.approx(-6.02, abs=0.02)
    assert result.clipped_samples == 0
    assert len(result.silence_gaps) == 1
    assert result.silence_gaps[0]["start_s"] == pytest.approx(1.0, abs=1e-3)
    assert result.silence_gaps[0]["duration_ms"] == pytest.approx(500.0, abs=0.5)
    assert result.lufs is None and result.lra is None  # explicitly not asked for


def test_measure_uses_a_supplied_true_peak_instead_of_recomputing() -> None:
    """The renderer has already run the limiter; that measurement is handed over, not redone."""
    x = tone(1.0)
    assert m.measure(x, SR, true_peak=-0.75).true_peak_db == -0.75


def test_measure_of_nothing_is_honest() -> None:
    result = m.measure(np.zeros(0, np.float32), SR)
    assert result.duration_s == 0.0
    assert result.lufs is None and result.lra is None
    assert result.clipped_samples == 0
    assert result.silence_gaps == ()


def test_as_dict_is_json_ready_and_rounded() -> None:
    x = np.concatenate([tone(1.0, amp=0.5), silence(0.5), tone(1.0, amp=0.5)])
    payload = m.measure(x, SR, want_lufs=False, want_lra=False).as_dict()

    json.dumps(payload)  # must not raise: this goes into a render manifest
    assert payload["duration_s"] == 2.5
    assert payload["sample_peak_db"] == -6.02
    assert isinstance(payload["silence_gaps"], list)
    assert payload["silence_gaps"][0]["start_s"] == pytest.approx(1.0, abs=1e-3)
    assert payload["silence_gaps"][0]["duration_ms"] == pytest.approx(500.0, abs=0.5)


def test_measurement_is_immutable() -> None:
    result = m.measure(tone(1.0), SR, want_lufs=False, want_lra=False)
    with pytest.raises(Exception):
        result.lufs = 0.0  # type: ignore[misc]
