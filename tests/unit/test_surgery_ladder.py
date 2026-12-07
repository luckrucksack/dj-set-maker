"""The ladder's rules, tested as rules.

Chris's policy, restated as things a test can check:

* leftover bleed escalates to the next method rather than failing the whole thing
* harm is swept gentler before a method is abandoned
* a method is abandoned only with numbers that justify it
* a degenerate reference is refused, not fitted
* the same stems in give the same bytes out

Each of those is a separate test below. If one of them ever fails, the ladder has drifted
back into the "always/never" behaviour he warned about.
"""

from __future__ import annotations

import hashlib

import numpy as np
import pytest

from djset.surgery.bleed import MIN_REFERENCE_DB, reference_level_db
from djset.surgery.gate import GateConfig, build_gain, suppress
from djset.surgery.loop import Method, methods, run
from djset.surgery.measure import HarmBudget, bleed_db
from djset.surgery.spectral import StftConfig
from djset.surgery.wiener import WienerConfig, subtract


def _musiclike(n: int, seed: int, channels: int = 2) -> np.ndarray:
    """Partials depend on ``seed`` so two calls are spectrally distinguishable.

    A two-reference fit needs that; with shared partials the system is near-singular and
    the estimate is meaningless. See the same note in ``test_surgery_measure.py``.
    """
    rng = np.random.default_rng(seed)
    t = np.arange(n, dtype=np.float64) / 44100.0
    x = rng.standard_normal((n, channels)) * 0.04
    base = 110.0 * (1.0 + 0.37 * (seed % 7))
    for k, f in enumerate((base, base * 3.1, base * 8.3, base * 17.0)):
        x += (0.18 / (k + 1)) * np.sin(2 * np.pi * f * t)[:, None]
    return x.astype(np.float32)


def _pair(n: int = 30000, g: float = 0.12):
    wanted = _musiclike(n, seed=21)
    unwanted = _musiclike(n, seed=22)
    return wanted, unwanted, g * unwanted, wanted + g * unwanted


# --------------------------------------------------------------------------- wiener


def test_wiener_removes_a_scaled_copy() -> None:
    wanted, _, unwanted, contaminated = _pair()
    before = bleed_db(contaminated, wanted, unwanted, n_bands=12)
    after_audio = subtract(contaminated, unwanted, WienerConfig()).audio
    after = bleed_db(after_audio, wanted, unwanted, n_bands=12)
    assert after < before - 10.0, f"only {before - after:.1f} dB of suppression"


def test_wiener_is_deterministic() -> None:
    _, _, unwanted, contaminated = _pair()
    a = subtract(contaminated, unwanted, WienerConfig()).audio
    b = subtract(contaminated, unwanted, WienerConfig()).audio
    assert np.array_equal(a, b)


def test_wiener_transfer_is_zero_where_the_reference_is_silent() -> None:
    wanted = _musiclike(20000, seed=23)
    silent = np.zeros_like(wanted)
    res = subtract(wanted, silent, WienerConfig())
    # Nothing to fit against: the output must be the input, not a hallucinated subtraction.
    assert np.allclose(res.audio, wanted, atol=1e-4)


# ----------------------------------------------------------------------------- gate


def test_gate_never_touches_bins_the_wanted_dominates() -> None:
    wanted = _musiclike(20000, seed=24)
    unwanted = 0.01 * _musiclike(20000, seed=25)
    cfg = GateConfig(stft=StftConfig(), n_bands=16)
    gain, dominance, _ = build_gain(wanted, unwanted, cfg)
    # The no-harm guarantee is structural: far from dominance 0.5 the gain is exactly 1.
    assert float(np.median(dominance)) < 0.01
    assert float(np.median(gain)) > 0.999


def test_gate_reduces_to_identity_at_zero_depth() -> None:
    wanted, _, unwanted, _ = _pair(20000)
    cfg = GateConfig(stft=StftConfig(), depth=0.0)
    res = suppress(wanted, unwanted, cfg)
    assert np.allclose(res.audio, wanted, atol=1e-4)


# --------------------------------------------------------------------------- ladder


def test_ladder_escalates_past_a_method_that_cannot_finish() -> None:
    """A weak first rung must not end the walk — the next method gets a turn."""
    wanted, _, unwanted, contaminated = _pair(g=0.2)
    cfg = GateConfig(stft=StftConfig(), n_bands=16)
    weak = Method("weak", "deliberately too gentle", (("tiny", GateConfig(stft=cfg.stft, depth=0.02)),))
    ladder = (weak, *methods(cfg, n_methods=3))
    result = run(
        contaminated, unwanted, config=cfg, target_db=None, ladder=ladder,
        true_wanted=wanted, true_unwanted=unwanted,
    )
    assert len(result.kept) >= 2, f"stopped after {result.path()}"
    assert any(result.rungs[i].method == "wiener" for i in result.kept)


def test_ladder_sweeps_gentler_before_abandoning_a_method() -> None:
    """One method, three settings, the first two harmful: the third must still be tried."""
    wanted, _, unwanted, contaminated = _pair(g=0.15)
    cfg = GateConfig(stft=StftConfig(), n_bands=16)
    method = Method(
        "band",
        "band-level dominance",
        (
            ("band=1.00", GateConfig(stft=cfg.stft, band_consistency=1.0)),
            ("band=0.70", GateConfig(stft=cfg.stft, band_consistency=0.7)),
            ("band=0.10", GateConfig(stft=cfg.stft, band_consistency=0.1)),
        ),
    )
    result = run(contaminated, unwanted, config=cfg, ladder=(method,), target_db=None)
    assert len(result.rungs) >= 2, "the sweep did not happen"
    # Whatever the verdicts, each attempted setting is on the record.
    assert [r.setting for r in result.rungs] == [s for s, _ in method.settings][: len(result.rungs)]


def test_ladder_abandonment_carries_its_numbers() -> None:
    wanted, _, unwanted, contaminated = _pair(g=0.15)
    cfg = GateConfig(stft=StftConfig(), n_bands=16)
    result = run(contaminated, unwanted, config=cfg, target_db=None)
    rejected = [r for r in result.rungs if not r.accepted and r.reason != "manual"]
    for rung in rejected:
        assert rung.reason in {"harm", "no-gain"}
        if rung.reason == "harm":
            assert rung.harm_violations, f"rung {rung.rung} blamed harm without naming it"


def test_ladder_is_byte_identical_across_runs() -> None:
    wanted, _, unwanted, contaminated = _pair(g=0.12)
    cfg = GateConfig(stft=StftConfig(), n_bands=16)
    a = run(contaminated, unwanted, config=cfg, target_db=None, true_wanted=wanted,
            true_unwanted=unwanted)
    b = run(contaminated, unwanted, config=cfg, target_db=None, true_wanted=wanted,
            true_unwanted=unwanted)
    ha = hashlib.sha256(a.audio.tobytes()).hexdigest()
    hb = hashlib.sha256(b.audio.tobytes()).hexdigest()
    assert ha == hb
    assert [r.reason for r in a.rungs] == [r.reason for r in b.rungs]


def test_ladder_refuses_a_degenerate_reference() -> None:
    """rap-shook's vocal stem is −77.8 dBFS. Fitting it produced a confident fiction."""
    wanted = _musiclike(20000, seed=26)
    dead = (wanted * 10 ** (MIN_REFERENCE_DB / 20 - 1)).astype(np.float32)
    assert reference_level_db(wanted, dead) < MIN_REFERENCE_DB
    result = run(wanted, dead, config=GateConfig(stft=StftConfig(), n_bands=16))
    assert result.reason == "degenerate_reference"
    assert result.path() == "none"
    assert np.array_equal(result.audio, wanted), "a refused run must not alter the audio"


def test_ladder_records_the_model_swap_rung_without_running_it() -> None:
    wanted, _, unwanted, contaminated = _pair(20000, g=0.1)
    result = run(contaminated, unwanted, config=GateConfig(stft=StftConfig(), n_bands=16), target_db=None)
    swap = [r for r in result.rungs if r.method == "model_swap"]
    assert swap and swap[0].reason == "manual"


def test_ladder_never_accepts_cumulative_damage_past_the_cap() -> None:
    """Each step under the cap is not the same as the total under the cap.

    Measured end-to-end on a real pass-1 vocal stem: four rungs at −0.05, −1.79, −3.14 and
    −4.52 dB each passed a 3 dB cap individually, because the budget was measuring every step
    against the previous step. The stem ended 4.52 dB down for +11.8 dB of bleed — a good
    trade on paper and an audible one in the headphones.
    """
    wanted, _, unwanted, contaminated = _pair(30000, g=0.3)
    budget = HarmBudget(max_total_loss_db=3.0)
    cfg = GateConfig(stft=StftConfig(), n_bands=16)
    result = run(contaminated, unwanted, config=cfg, budget=budget, target_db=None)
    worst = result.numbers.level_delta_db
    assert worst >= -budget.max_total_loss_db - 0.05, (
        f"accepted a path ending {worst:+.2f} dB down, past the {budget.max_total_loss_db} dB cap "
        f"(path: {result.path()})"
    )


def test_harm_budget_is_read_against_the_original_not_the_last_step() -> None:
    """The scope must not drift as the ladder gates, or protection slides off the bands."""
    wanted, _, unwanted, contaminated = _pair(20000, g=0.2)
    cfg = GateConfig(stft=StftConfig(), n_bands=16)
    result = run(contaminated, unwanted, config=cfg, target_db=None)
    for rung in result.rungs:
        if not rung.accepted or rung.reason == "manual":
            continue
        # A kept rung's own reported level is measured against the original source, so it
        # can never exceed the cap without having been flagged.
        assert rung.level_delta_db >= -HarmBudget().max_total_loss_db - 0.05, (
            f"rung {rung.rung} ({rung.method}) kept at {rung.level_delta_db:+.2f} dB"
        )


def test_ladder_accepts_when_the_target_is_met() -> None:
    wanted, _, unwanted, contaminated = _pair(g=0.1)
    cfg = GateConfig(stft=StftConfig(), n_bands=16)
    result = run(contaminated, unwanted, config=cfg, target_db=3.0, true_wanted=wanted,
                 true_unwanted=unwanted)
    assert result.converged or result.kept, "no rung accepted at a reachable target"


# --------------------------------------------------------------- reporting resolution


def test_the_reported_profile_is_24_bands_whatever_bands_select_with() -> None:
    """`--bands` changes selection, not reporting. Pinned so nobody "fixes" it silently.

    `loop` builds its numbers through `evaluate`, which defaults to 24 bands and was never
    passed `config.n_bands`. Every published table is a 24-band profile, so changing this
    would invalidate all of them at once — a deliberate re-pin, never a drive-by tidy-up.
    """
    from djset.surgery.loop import REPORT_BANDS

    wanted, unwanted, _, contaminated = _pair()
    for selecting_bands in (8, 16, 32):
        result = run(
            contaminated,
            unwanted,
            config=GateConfig(stft=StftConfig(), n_bands=selecting_bands),
            budget=HarmBudget(),
            target_db=None,
        )
        assert len(result.numbers.spectral_delta_db) == REPORT_BANDS == 24
