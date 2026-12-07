"""Keylock: the difference between a turntable and a time-stretcher, measured."""

from __future__ import annotations

import numpy as np
import pytest

from djset.mix.keylock import STRETCH_BACKEND, get_stretcher

SR = 44100


def _sine(freq: float = 440.0, seconds: float = 2.0) -> np.ndarray:
    t = np.arange(int(SR * seconds)) / SR
    mono = 0.5 * np.sin(2 * np.pi * freq * t)
    return np.stack([mono, mono], axis=1).astype(np.float32)


def _peak_hz(x: np.ndarray) -> float:
    mono = x[:, 0] * np.hanning(len(x))
    return float(np.argmax(np.abs(np.fft.rfft(mono))) * SR / len(x))


def _positions(n_out: int, ratio: float) -> np.ndarray:
    return (np.arange(n_out, dtype=np.float64) * ratio).astype(np.float32)


def test_repitch_moves_pitch_with_speed() -> None:
    src = _sine(440.0)
    n_out = len(src) // 2
    out = get_stretcher("repitch").render(src, _positions(n_out, 2.0))
    assert len(out) == n_out
    assert _peak_hz(out) == pytest.approx(880.0, rel=0.02)


def test_stretch_holds_pitch_while_speed_changes() -> None:
    src = _sine(440.0)
    n_out = len(src) // 2
    out = get_stretcher("stretch").render(src, _positions(n_out, 2.0))
    assert len(out) == n_out
    # This is the whole point of keylock: same length change, pitch unmoved.
    assert _peak_hz(out) == pytest.approx(440.0, rel=0.04)


def test_stretch_at_unity_is_close_to_the_source() -> None:
    src = _sine(440.0)
    out = get_stretcher("stretch").render(src, _positions(len(src), 1.0))
    corr = np.corrcoef(out[1000:-1000, 0], src[1000:-1000, 0])[0, 1]
    assert corr > 0.95


def test_both_modes_consume_the_same_positions() -> None:
    """Mode must change timbre only. If placement moved, a mode switch would shift the beat."""
    src = _sine(220.0)
    pos = _positions(20000, 1.25)
    a = get_stretcher("repitch").render(src, pos)
    b = get_stretcher("stretch").render(src, pos)
    assert len(a) == len(b) == len(pos)


def test_positions_past_the_end_do_not_crash_or_go_silent_abruptly() -> None:
    src = _sine(220.0, 0.5)
    pos = np.linspace(0, len(src) * 2, 40000).astype(np.float32)
    for mode in ("repitch", "stretch"):
        out = get_stretcher(mode).render(src, pos)
        assert np.all(np.isfinite(out))
        assert np.max(np.abs(out)) > 0.01


def test_unknown_mode_is_rejected() -> None:
    with pytest.raises(ValueError):
        get_stretcher("phase-vocoder-magic")


def test_backend_reports_what_actually_ran() -> None:
    """A renderer that cannot say which algorithm produced its output is not auditable."""
    assert STRETCH_BACKEND == "phase_vocoder"
    assert get_stretcher("stretch").backend == STRETCH_BACKEND
