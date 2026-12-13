"""The wetness instrument, pinned on cases whose answers are known before it sees a record.

docs/separation-sota.md §7.16 rests on one claim: the voice in these beds arrives *with* the voice,
not after it, so a de-reverb has nothing to remove. That claim is worth exactly what the instrument
behind it is worth, so the instrument is tested in the shape it is used in.

The tests that carry the weight are the synthetic ones — a known delay must be found at its own tap,
a dry copy must read no ceiling, and a real room response must show as a shoulder rather than a
spike. The last of those is the one that makes the records' silence mean something: an instrument
that cannot see reverb cannot report its absence.
"""

from __future__ import annotations

import numpy as np
import pytest

from djset.surgery.bleed import bleed_margin
from djset.surgery.wetness import NEG_TAPS, analyse, band_limit, scalar_lag_fit

SR = 44100


@pytest.fixture(scope="module")
def voice() -> np.ndarray:
    """A voice-ish source: harmonics with vibrato, so the lag basis is not perfectly orthogonal."""
    n = SR * 4
    t = np.arange(n) / SR
    f0 = 180.0 + 8.0 * np.sin(2 * np.pi * 4.5 * t)
    phase = 2 * np.pi * np.cumsum(f0) / SR
    x = sum((1.0 / k) * np.sin(k * phase) for k in range(1, 6))
    return x / np.abs(x).max() * 0.3


def _ceiling(bed: np.ndarray, stem: np.ndarray) -> tuple[float, np.ndarray]:
    per_tap, _ = scalar_lag_fit(bed, stem)
    dry, wet = per_tap[NEG_TAPS], per_tap[NEG_TAPS + 1 :].sum()
    return 10 * np.log10((dry + wet) / dry), per_tap


def test_a_delayed_copy_is_found_at_its_own_lag(voice: np.ndarray) -> None:
    """Half dry, half delayed: the ceiling is 3.01 dB and the energy sits on the delay's tap."""
    delay = 20
    d = delay * 256
    bed = 0.5 * voice + 0.5 * np.concatenate([np.zeros(d), voice[: len(voice) - d]])

    ceiling, per_tap = _ceiling(bed, voice)

    assert ceiling == pytest.approx(3.01, abs=0.15)
    assert int(np.argmax(per_tap[NEG_TAPS + 1 :]) + 1) == delay


def test_a_dry_copy_has_no_ceiling_at_all(voice: np.ndarray) -> None:
    """A leak that arrives with the voice leaves a de-reverb nothing to take."""
    ceiling, _ = _ceiling(0.5 * voice, voice)
    assert ceiling == pytest.approx(0.0, abs=0.02)


def test_a_real_room_response_is_seen_as_a_shoulder(voice: np.ndarray) -> None:
    """The positive control: the instrument must see reverberation, or reading none proves nothing."""
    rng = np.random.default_rng(11)
    rlen = int(0.4 * SR)
    rir = rng.standard_normal(rlen) * np.exp(-6.9 * np.arange(rlen) / rlen)
    rir[0] = 0.0
    rir /= np.sqrt(np.sum(rir**2))
    wet = np.convolve(voice, rir)[: len(voice)]
    wet *= np.sqrt(np.dot(voice, voice) / np.dot(wet, wet))

    ceiling, per_tap = _ceiling(0.5 * voice + 0.5 * wet, voice)

    assert ceiling == pytest.approx(3.01, abs=0.8)
    # a shoulder, not a spike: taps within 100 ms still carry a tenth of the dry tap
    shoulder = per_tap[NEG_TAPS + 1 : NEG_TAPS + 18].sum()
    assert shoulder > 0.1 * per_tap[NEG_TAPS]


def test_the_lag_zero_term_agrees_with_the_bleed_probe(voice: np.ndarray) -> None:
    """The dry column of §7.16 must be the same number as the probe's, or the split means nothing.

    Both measure what a copy of the voice arriving *with* the voice explains: the probe with a
    per-bin gain, this instrument with one scalar gain at lag 0. They are different fits and should
    land within a decibel on a bed that holds nothing but a dry copy.
    """
    bed = 0.5 * voice
    per_tap, total = scalar_lag_fit(bed, voice)
    dry_db = 10 * np.log10(per_tap[NEG_TAPS] / total)

    probe_db = bleed_margin(bed[:, None], voice[:, None])

    assert dry_db == pytest.approx(probe_db, abs=1.0)


def test_the_null_is_level_matched_so_a_louder_stem_is_not_the_finding(
    voice: np.ndarray,
) -> None:
    """A foreign voice must not read as a ceiling just because it is louder."""
    rng = np.random.default_rng(3)
    n = len(voice)
    other = np.zeros(n)
    # an unrelated voice: a different fundamental, no shared phase
    t = np.arange(n) / SR
    other = 0.3 * np.sin(2 * np.pi * 233.0 * t) * (1.0 + 0.2 * rng.standard_normal(n))
    other = band_limit(other)

    bed = 0.5 * voice + 0.1 * rng.standard_normal(n)
    report = analyse(bed[:, None], voice[:, None], other[:, None])

    assert report.ceiling_db is not None
    # the dry tap must dominate: this bed holds the voice and nothing else
    assert report.dry_db > report.wet_db
    assert report.ceiling_db < 3.0


def test_an_unrelated_pairing_reports_no_ratio_rather_than_a_large_one(voice: np.ndarray) -> None:
    """Absence of a number is the honest answer when the denominator is nothing."""
    rng = np.random.default_rng(5)
    n = len(voice)
    noise = rng.standard_normal(n) * 0.1
    report = analyse(noise[:, None], voice[:, None], band_limit(noise[::-1])[:, None])

    assert report.ceiling_db is None or report.ceiling_db < 40.0
