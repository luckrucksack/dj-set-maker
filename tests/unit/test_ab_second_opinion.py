"""The A/B's one promise: the two files differ only in the model.

Loudness is the variable that lies most convincingly — a file 1.4 LU louder wins a listening test
about nothing. The first joint-headroom attempt shipped a pair 1.38 LU apart (-20.92 vs -19.54
LUFS), so the match is now asserted in `deliver_stems` instead of printed and hoped for.
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import numpy as np
import pytest
import soundfile as sf

BENCH = Path(__file__).resolve().parents[2] / "bench" / "ab_second_opinion.py"
SR = 44100


@pytest.fixture(scope="module")
def bench():
    spec = importlib.util.spec_from_file_location("ab_second_opinion_under_test", BENCH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def _axis(seconds: float) -> np.ndarray:
    return np.arange(int(SR * seconds)) / SR


def _write(path: Path, audio: np.ndarray) -> Path:
    sf.write(str(path), audio.astype(np.float32), SR, subtype="FLOAT")
    return path


def _steady(seconds: float = 2.0, amp: float = 0.30) -> np.ndarray:
    return (amp * np.sin(2 * np.pi * 220.0 * _axis(seconds)))[:, None]


def _peaky(seconds: float = 2.0, amp: float = 0.05, spike: float = 0.5) -> np.ndarray:
    """Quiet by loudness, loud by peak — the shape a vocal stem has, and the case that broke."""
    audio = (amp * np.sin(2 * np.pi * 220.0 * _axis(seconds)))[:, None].copy()
    audio[int(SR * 0.5), 0] = spike
    return audio


@pytest.fixture()
def stems(tmp_path):
    return {
        "shipped": _write(tmp_path / "steady.wav", _steady()),
        "second": _write(tmp_path / "peaky.wav", _peaky()),
    }


def test_the_two_files_land_at_the_same_loudness(bench, tmp_path, stems):
    delivered = bench.deliver_stems(tmp_path / "out", "X vs. Y", stems, "htdemucs_ft")
    louds = [d["measured"]["lufs"] for d in delivered.values()]
    assert max(louds) - min(louds) <= bench.LOUDNESS_TOLERANCE_LU, louds


def test_both_files_sit_at_or_under_the_ceiling(bench, tmp_path, stems):
    delivered = bench.deliver_stems(tmp_path / "out", "X vs. Y", stems, "htdemucs_ft")
    for tag, row in delivered.items():
        assert row["measured"]["true_peak_db"] <= -1.0 + 0.05, (tag, row["measured"])


def test_the_delivery_directory_is_created(bench, tmp_path, stems):
    """A bench that dies on a missing folder is a bench that gets run twice."""
    out = tmp_path / "does" / "not" / "exist"
    delivered = bench.deliver_stems(out, "X vs. Y", stems, "htdemucs_ft")
    assert all(Path(row["wav"]).exists() for row in delivered.values())


def test_an_unmatched_pair_is_refused_rather_than_delivered(bench):
    """The guard fires on the shape of the old defect, so a bad listen cannot leave the bench."""
    bad = {
        "shipped": {"measured": {"lufs": -20.92, "true_peak_db": -5.61}},
        "second": {"measured": {"lufs": -19.54, "true_peak_db": -4.13}},
    }
    with pytest.raises(SystemExit, match="not loudness-matched"):
        bench.assert_loudness_matched(bad)


def test_a_matched_pair_passes_the_guard(bench):
    good = {
        "shipped": {"measured": {"lufs": -16.44, "true_peak_db": -1.13}},
        "second": {"measured": {"lufs": -16.44, "true_peak_db": -1.0}},
    }
    bench.assert_loudness_matched(good)


def test_per_file_normalisation_is_the_defect_the_guard_catches(bench, tmp_path, stems):
    """Reproduce the shipped bug to prove the guard is aimed at something real.

    Old behaviour: each file got its own gain to the target, clamped by the ceiling. The peaky
    stem hit the ceiling first and stopped 12 LU below the steady one.
    """
    from djset.render.measure import lufs, true_peak_db

    delivered = {}
    for tag, path in stems.items():
        audio, sr = sf.read(str(path), dtype="float32", always_2d=True)
        gain = min(-13.0 - float(lufs(audio, sr) or 0.0), -1.0 - float(true_peak_db(audio, sr)))
        final = tmp_path / f"{tag}.wav"
        sf.write(str(final), audio * np.float32(10.0 ** (gain / 20.0)), sr, subtype="FLOAT")
        written, _sr = sf.read(str(final), dtype="float32", always_2d=True)
        delivered[tag] = {"measured": {"lufs": round(float(lufs(written, _sr) or 0.0), 2),
                                      "true_peak_db": round(float(true_peak_db(written, _sr)), 2)}}
    louds = [d["measured"]["lufs"] for d in delivered.values()]
    assert max(louds) - min(louds) > bench.LOUDNESS_TOLERANCE_LU, louds
    with pytest.raises(SystemExit, match="not loudness-matched"):
        bench.assert_loudness_matched(delivered)
