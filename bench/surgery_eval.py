"""Ground-truthed evaluation of the second pass. Numbers or it did not happen.

Two modes, because they answer different questions and one of them is cheaper.

``mechanism`` — exact ground truth, no separator
================================================
Take a real vocal stem and a real bed from different songs, mix them at a chosen
contamination level, and hand the gate the contaminated stem plus the true unwanted
source. Every quantity is known: how much unwanted energy is in there, and how much of
it the gate removed. This isolates the gate from the separator and measures it to the
last dB.

It is also the *easy* case: a scaled copy is exactly what a dominance mask is built to
find. A good number here is necessary, not sufficient.

``end-to-end`` — real pass-1 stems, real bleed
==============================================
Build the mashup mixture Chris actually makes (``bed_A + vocals_B``), run the separator
the pipeline runs (``demucs --two-stems=vocals --shifts 0``), then evaluate the gate on
the stems it returns. The ground truth is still exact, because the mixture was built from
known components. This is the hard case: pass-1 bleed is mask-shaped, not a scaled copy,
and the dominance test has to find it anyway.

Both modes report, per rung of the ladder:

* ``bleed before`` — true unwanted content in the stem, complex two-reference LS
* ``bleed after`` — the same after the rung
* ``suppressed`` — the difference, in dB (this is the ship number)
* ``level``, ``removed``, ``worst band`` — the no-harm side

and the whole rung table is kept, because Chris asked for the path, not the endpoint.

    python bench/surgery_eval.py --mode mechanism --seconds 20
    python bench/surgery_eval.py --mode end-to-end --seconds 20 --pairs 3
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import soundfile as sf

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from djset.surgery import GateConfig, HarmBudget, LadderResult, StftConfig
from djset.surgery.loop import run
from djset.surgery.measure import evaluate

STEMS = Path("/Users/chriscoon/Music/djset-mashups/stems/htdemucs")

# Pairs chosen for contrast rather than convenience: a rap bed against a rock vocal, and a
# rock bed against a rap vocal, so neither direction is favoured by the material.
# ``rap-shook`` is deliberately absent: its vocal stem is −77.8 dBFS, a degenerate
# reference that once produced a confident, entirely fictional bleed number. The guard in
# ``loop.run`` covers it; the bench does not feed it.
PAIRS: tuple[tuple[str, str], ...] = (
    ("rap-rebirth", "barracuda"),
    ("barracuda", "rap-rebirth"),
    ("blondie-tide", "massiveattack-angel"),
    ("massiveattack-angel", "devo-whip-it"),
)


def load(track: str, stem: str, seconds: float, sr_target: int = 44100) -> np.ndarray:
    path = STEMS / track / f"{stem}.wav"
    audio, sr = sf.read(str(path), dtype="float32", always_2d=True)
    if sr != sr_target:
        raise SystemExit(f"{path}: expected {sr_target} Hz, got {sr}")
    n = int(seconds * sr)
    audio = audio[:n]
    if audio.shape[1] == 1:
        audio = np.repeat(audio, 2, axis=1)
    return np.ascontiguousarray(audio, dtype=np.float32)


def fit_length(*arrays: np.ndarray) -> tuple[np.ndarray, ...]:
    n = min(a.shape[0] for a in arrays)
    return tuple(np.ascontiguousarray(a[:n]) for a in arrays)


@dataclass(frozen=True)
class Case:
    name: str
    contaminated: np.ndarray
    """The pass-1 stem the gate receives (contains bleed)."""
    true_wanted: np.ndarray
    """What the stem should have been."""
    true_unwanted: np.ndarray
    """The content that must not be heard."""


def mechanism_cases(seconds: float, gains: tuple[float, ...] = (0.05, 0.12, 0.25)) -> list[Case]:
    """Real stems, known contamination, no separator in the loop."""
    cases = []
    for bed_track, voc_track in PAIRS:
        bed = load(bed_track, "no_vocals", seconds)
        voc = load(voc_track, "vocals", seconds)
        bed, voc = fit_length(bed, voc)
        for g in gains:
            # Contaminate the vocal with the bed at a level where it is audible but not
            # dominant — the range where Chris hears "the instruments I minimised".
            cases.append(
                Case(
                    name=f"voc←{bed_track} g={g:.2f} (of {voc_track})",
                    contaminated=voc + g * bed,
                    true_wanted=voc,
                    true_unwanted=g * bed,
                )
            )
    return cases


def end_to_end_cases(seconds: float, pairs: int) -> list[Case]:
    """Build the real mashup mixture and run the real separator on it."""
    from demucs.apply import apply_model
    from demucs.pretrained import get_model

    model = get_model("htdemucs")
    model.eval()
    cases: list[Case] = []
    for bed_track, voc_track in PAIRS[:pairs]:
        bed = load(bed_track, "no_vocals", seconds)
        voc = load(voc_track, "vocals", seconds)
        bed, voc = fit_length(bed, voc)
        mixture = bed + voc
        t0 = time.perf_counter()
        with np.errstate(all="ignore"):
            import torch

            wav = torch.from_numpy(mixture.T).unsqueeze(0)
            stems = apply_model(model, wav, shifts=0, split=True, overlap=0.25)[0]
        secs = time.perf_counter() - t0
        names = model.sources
        vocals = stems[names.index("vocals")].numpy().T.astype(np.float32)
        bed_est = (stems.sum(0) - stems[names.index("vocals")]).numpy().T.astype(np.float32)
        print(f"  demucs {bed_track}+{voc_track}: {secs:.1f}s for {seconds:.0f}s audio")
        bed_est, voc_est = fit_length(bed_est, vocals)
        cases.append(
            Case(
                name=f"bed←{voc_track} bleed (pass-1 no_vocals)",
                contaminated=bed_est,
                true_wanted=bed,
                true_unwanted=voc,
            )
        )
        cases.append(
            Case(
                name=f"voc←{bed_track} bleed (pass-1 vocals)",
                contaminated=voc_est,
                true_wanted=voc,
                true_unwanted=bed,
            )
        )
    return cases


def evaluate_case(case: Case, cfg: GateConfig, budget: HarmBudget) -> dict[str, object]:
    before = evaluate(
        case.contaminated,
        case.contaminated,
        cfg=cfg.stft,
        n_bands=cfg.n_bands,
        true_wanted=case.true_wanted,
        true_unwanted=case.true_unwanted,
    )
    t0 = time.perf_counter()
    ladder = run(
        case.contaminated,
        case.true_unwanted,
        config=cfg,
        budget=budget,
        target_db=None,  # walk the whole ladder so the report shows every rung
        true_wanted=case.true_wanted,
        true_unwanted=case.true_unwanted,
    )
    secs = time.perf_counter() - t0
    after = ladder.numbers
    return {
        "case": case.name,
        "bleed_before_db": before.bleed_db,
        "bleed_after_db": after.bleed_db,
        "suppressed_db": (
            (before.bleed_db - after.bleed_db)
            if before.bleed_db is not None and after.bleed_db is not None
            else None
        ),
        "level_db": after.level_delta_db,
        "removed_db": after.removed_db,
        "worst_band_db": min(after.spectral_delta_db) if after.spectral_delta_db else None,
        "path": ladder.path(),
        "rungs": ladder.rungs,
        "seconds": secs,
    }


def print_case(row: dict[str, object]) -> None:
    sup = row["suppressed_db"]
    print(
        f"  {row['case']:<44} "
        f"{row['bleed_before_db']:+7.1f} → {row['bleed_after_db']:+7.1f} dB  "
        f"({sup:+5.1f})  level {row['level_db']:+6.2f}  "
        f"removed {row['removed_db']:+6.1f}  {row['path']}"
    )


def _plain(o: object) -> object:
    """Recursively coerce numpy scalars and arrays to JSON-native types.

    A bench run is minutes of compute, and this has now lost a whole table twice to a
    single un-serialisable scalar — the second time *after* a `default=` hook had been
    added, because one value slipped past the three isinstance checks. So the coercion is
    now structural rather than a hook: walk the payload and convert every leaf. Anything
    with `.item()` is a scalar by numpy's own definition; arrays become lists; numpy bools
    become bools (note `type(np.True_).__name__ == 'bool'`, which is why the earlier
    `default=` hook reported "Object of type bool is not JSON serializable" while looking
    like a plain bool). Unknown objects still raise, with their type, rather than being
    stringified into a report that would then be quietly wrong.
    """
    if o is None or isinstance(o, (bool, int, float, str)):
        return o
    if isinstance(o, np.bool_):
        return bool(o)
    if isinstance(o, np.integer):
        return int(o)
    if isinstance(o, np.floating):
        return float(o)
    if isinstance(o, np.ndarray):
        if o.ndim == 0:
            # `.tolist()` on a 0-d array returns a bare scalar, not a list.
            return _plain(o.item())
        return [_plain(x) for x in o.tolist()]
    if isinstance(o, dict):
        return {str(k): _plain(v) for k, v in o.items()}
    if isinstance(o, (list, tuple)):
        return [_plain(x) for x in o]
    item = getattr(o, "item", None)
    if callable(item):
        return _plain(item())
    raise TypeError(f"not JSON serialisable: {type(o).__name__}")


def _write_json(path: Path, payload: object) -> None:
    """Write a report, or raise before touching the file. Never a half-written table."""
    path.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(_plain(payload), indent=2)
    path.write_text(text)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Ground-truthed second-pass evaluation.")
    ap.add_argument("--mode", choices=("mechanism", "end-to-end", "both"), default="mechanism")
    ap.add_argument("--seconds", type=float, default=20.0)
    ap.add_argument("--pairs", type=int, default=2, help="pairs for end-to-end (slow)")
    ap.add_argument("--bands", type=int, default=24)
    ap.add_argument("--json", type=Path, default=None, help="write the full report here")
    args = ap.parse_args(argv)

    cfg = GateConfig(stft=StftConfig(sample_rate=44100), n_bands=args.bands)
    budget = HarmBudget()
    rows: list[dict[str, object]] = []

    if args.mode in ("mechanism", "both"):
        print(f"mechanism — known contamination, {args.seconds:.0f}s, no separator")
        for case in mechanism_cases(args.seconds):
            row = evaluate_case(case, cfg, budget)
            rows.append(row)
            print_case(row)
        print()

    if args.mode in ("end-to-end", "both"):
        print(f"end-to-end — real demucs pass 1, {args.seconds:.0f}s")
        for case in end_to_end_cases(args.seconds, args.pairs):
            row = evaluate_case(case, cfg, budget)
            rows.append(row)
            print_case(row)
        print()

    if rows:
        sup = [r["suppressed_db"] for r in rows if r["suppressed_db"] is not None]
        if sup:
            print(
                f"suppressed: median {np.median(sup):+.1f} dB, "
                f"min {min(sup):+.1f}, max {max(sup):+.1f} over {len(sup)} cases"
            )
        level = [r["level_db"] for r in rows if r["level_db"] is not None]
        print(f"wanted level: worst {min(level):+.2f} dB over {len(level)} cases")

    if args.json:
        _write_json(
            args.json,
            [
                    {k: v for k, v in r.items() if k != "rungs"}
                    | {
                        "rungs": [
                            {
                                "rung": x.rung,
                                "method": x.method,
                                "setting": x.setting,
                                "score_db": round(x.score_db, 2),
                                "bleed_db": x.bleed_db,
                                "level_delta_db": round(x.level_delta_db, 3),
                                "removed_db": round(x.removed_db, 2),
                                "harm": list(x.harm_violations),
                                "accepted": bool(x.accepted),
                                "reason": x.reason,
                            }
                            for x in r["rungs"]  # type: ignore[union-attr]
                        ]
                    }
                    for r in rows
            ],
        )
        print(f"wrote {args.json}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
