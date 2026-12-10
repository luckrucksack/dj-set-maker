"""A/B proof: one pairing, two vocal stems, everything else held identical.

The second opinion (`pipeline.separate_vocal`, `docs/separation-sota.md` 8.1) is a claim about
audio, and the only instrument that can settle it is an ear. This bench produces the pair that
ear needs: the same pairing, the same bed, the same grid, the same tempo and the same loudness
target, with exactly one variable — which model separated the lead's voice.

Rules this file keeps, because the A/B is worthless without them:

* **One variable.** The beat grid, the master tempo, the bed ratio, the phrase offset, the
  excerpt length and the normalization all come from one measurement, taken once, and are passed
  to both renders. Only ``lead.path`` differs. A grid re-measured per stem would move the render
  as well as the voice and the listener could not attribute what they heard.
* **No flavor between the stem and the ear.** The default is ``identity`` — a true-peak ceiling
  and nothing else. A wet flavor masks separation artefacts, which is the opposite of a proof.
  Pass ``--flavor`` to hear the difference in context, and know that you are then hearing the
  flavor too.
* **Nothing survives but the two files.** Every intermediate lives inside a
  ``djset.proofs.ProofRun`` and is deleted on exit; the two deliverables are copied out to
  ``--out-dir`` before the run closes, and their hashes are printed so the pair can be proven
  to be the pair that was measured.
* **Measured, not asserted.** Both stems are scored with the repo's own bleed probe, both
  renders are measured for loudness and true peak, and the report says which one the production
  rule would have kept.

    PYTHONPATH= .venv/bin/python bench/ab_second_opinion.py \
        --lead "Artist - Track [hex]" --bed "Artist - Track [hex]" \
        --out-dir ~/Music/djset-mashups/ab
"""
from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import subprocess
import sys
from pathlib import Path

import numpy as np
import soundfile as sf

BENCH = Path(__file__).resolve().parent
REPO = BENCH.parent
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(BENCH))

from djset.mashup import pipeline  # noqa: E402
from djset.mashup.build import Layer  # noqa: E402
from djset.mashup.naming import label as pairing_label  # noqa: E402
from djset.proofs import ProofRun  # noqa: E402
from djset.surgery import bleed  # noqa: E402
from separation_probe import separate  # noqa: E402
from separation_eval import _decode, _load, _preview  # noqa: E402

SECOND_MODEL = "htdemucs_ft.yaml"


#: Two delivered files may differ by this much loudness and no more. The A/B's whole claim is
#: "same audio, one variable", and loudness is the variable that lies most convincingly.
LOUDNESS_TOLERANCE_LU = 0.1


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def first_vocal(stems: list[Path]) -> Path:
    """The vocal stem among what the separator wrote."""
    for p in stems:
        if "vocal" in p.name.lower():
            return p
    raise SystemExit(f"no vocal stem among {[p.name for p in stems]}")


def score_stem(mix: np.ndarray, stem: np.ndarray, other: np.ndarray | None) -> dict:
    """Both references, because one of them can be moved by the thing being measured.

    ``bleed_db`` divides by the residual bed, which the stem itself shapes; ``leak_share_db``
    divides by the mix's voice band, which no model can move. When the two disagree the "cleaner"
    stem may have relocated its energy rather than removed it — docs/separation-sota.md 7.13.
    """
    n = min(len(mix), len(stem))
    bed = mix[:n] - stem[:n]
    report = bleed.analyse(bed, stem[:n], other_vocals=other)
    out = report.as_dict()
    out["leak_share_db"] = round(float(bleed.bleed_margin_vs_mix(bed, stem[:n])), 2)
    leaked = bleed.leaked_content(bed, stem[:n])
    stem_rms = float(np.sqrt(np.mean(stem[:n].mean(axis=1) ** 2)))
    out["contamination_db"] = round(
        float(20 * np.log10(max(float(np.sqrt(np.mean(leaked**2))), 1e-12) / max(stem_rms, 1e-12))), 2
    )
    out["contamination_voiced"] = bleed.voice_likeness(leaked, 44100).voiced_share
    return out


def apply_flavor(src: Path, dst: Path, flavor: str) -> None:
    cmd = [sys.executable, "-m", "djset", "effects", "apply", str(src),
           "-o", str(dst), "--flavor", flavor]
    proc = subprocess.run(cmd, capture_output=True, text=True, cwd=str(REPO),
                          env={"PATH": "/usr/bin:/bin:/usr/sbin:/sbin", "PYTHONPATH": ""})
    if proc.returncode != 0:
        tail = (proc.stderr or proc.stdout or "").strip().splitlines()[-8:]
        raise SystemExit(f"effects apply ({flavor}) failed:\n" + "\n".join(tail))


def measure(path: Path) -> dict:
    """Loudness and true peak of a written file, read back from disk."""
    from djset.render.measure import lufs, sample_peak_db, true_peak_db

    audio, sr = sf.read(str(path), dtype="float32", always_2d=True)
    peak = true_peak_db(audio, sr)
    loud = lufs(audio, sr)
    return {
        "lufs": round(float(loud), 3) if loud is not None else None,
        "true_peak_db": round(float(peak), 3),
        "sample_peak_db": round(float(sample_peak_db(audio)), 3),
    }


def assert_loudness_matched(delivered: dict[str, dict]) -> None:
    """The contract this bench exists to keep, checked rather than hoped for.

    The first attempt at joint headroom shipped a pair 1.38 LU apart (-20.92 vs -19.54 LUFS) and
    nothing stopped it: a listen like that is a test about gain, and the verdict would have been
    about gain too.
    """
    louds = [d["measured"]["lufs"] for d in delivered.values() if d["measured"]["lufs"] is not None]
    if len(louds) > 1 and max(louds) - min(louds) > LOUDNESS_TOLERANCE_LU:
        raise SystemExit(
            f"refusing to hand over an A/B that is not loudness-matched: {louds} differ by "
            f"{max(louds) - min(louds):.2f} LU (tolerance {LOUDNESS_TOLERANCE_LU} LU). The listen "
            "would be about gain, not about the models."
        )


def deliver_stems(out_dir: Path, name: str, stems: dict[str, Path], second_model: str,
                  target_lufs: float = -13.0, ceiling_db: float = -1.0) -> dict[str, dict]:
    """Copy the two vocal stems out, matched in loudness behind a shared true-peak ceiling.

    Loudness matching is the whole point: an A/B where one file is 1.4 dB louder is an A/B about
    gain. A vocal stem is peaky, so matching both to a fixed target independently makes each one
    hit the ceiling by a different amount — and then the two files are no longer matched, which is
    exactly what happened the first time this was tried. The fix is to solve for both files at
    once: take the common loudness target, find whichever stem needs the most headroom, and lower
    the target for *both* by that excess. Both land at the same loudness, both sit at or under the
    ceiling, and the only difference left is the model.
    """
    from djset.render.measure import lufs, true_peak_db

    loaded: dict[str, tuple[np.ndarray, int, float, float]] = {}
    for tag, path in stems.items():
        audio, sr = sf.read(str(path), dtype="float32", always_2d=True)
        loaded[tag] = (audio, sr, float(lufs(audio, sr) or 0.0), float(true_peak_db(audio, sr)))
    excess = max(tp + (target_lufs - loud) - ceiling_db for _, _, loud, tp in loaded.values())
    shared = target_lufs - max(0.0, excess)
    if excess > 0:
        print(f"  loudness target {target_lufs:+.1f} -> {shared:+.1f} LUFS for both "
              f"({excess:.1f} dB of headroom the louder peak needs)")

    out_dir.mkdir(parents=True, exist_ok=True)
    suffix = {"shipped": "shipped model",
              "second": f"second opinion ({second_model.replace('.yaml', '')})"}
    delivered: dict[str, dict] = {}
    for tag, path in stems.items():
        audio, sr, loud, _ = loaded[tag]
        gain_db = shared - loud
        final = out_dir / f"{name} [vocal, {suffix[tag]}].wav"
        sf.write(str(final), audio * np.float32(10.0 ** (gain_db / 20.0)), sr, subtype="FLOAT")
        written, _sr = sf.read(str(final), dtype="float32", always_2d=True)
        m4a = final.with_suffix(".m4a")
        subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(final),
                        "-c:a", "aac", "-b:a", "256k", str(m4a)], check=False)
        delivered[tag] = {
            "wav": str(final), "m4a": str(m4a) if m4a.exists() else None,
            "sha256": sha256(final), "gain_db": round(gain_db, 2),
            "measured": {"lufs": round(float(lufs(written, _sr) or 0.0), 2),
                         "true_peak_db": round(float(true_peak_db(written, _sr)), 2)},
        }
        print(f"  wrote {final.name}  ({delivered[tag]['measured']['lufs']} LUFS, "
              f"{delivered[tag]['measured']['true_peak_db']} dBTP)")

    assert_loudness_matched(delivered)
    return delivered


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--lead", required=True, help="the lead, as the library names it")
    ap.add_argument("--bed", default=None,
                    help="the bed, as the library names it (not needed with --stems-only)")
    ap.add_argument("--stems-only", action="store_true",
                    help="deliver the two vocal stems, loudness-matched, instead of a pairing: "
                         "the only honest way to hear a separation difference on a record that "
                         "has no pairing in the ledger")
    ap.add_argument("--out-dir", type=Path, required=True, help="where the two files land")
    ap.add_argument("--flavor", default="identity", help="effects flavor applied to both (default: identity)")
    ap.add_argument("--seconds", type=float, default=26.0, help="excerpt length before the bar round-down")
    ap.add_argument("--bed-under", type=float, default=3.0, help="how far under the lead the bed sits (dB)")
    ap.add_argument("--second-model", default=SECOND_MODEL, help=f"the second opinion (default: {SECOND_MODEL})")
    ap.add_argument("--report", type=Path, default=None, help="report JSON (default: inside --out-dir)")
    args = ap.parse_args()

    out_dir = args.out_dir.expanduser()
    out_dir.mkdir(parents=True, exist_ok=True)
    if not args.stems_only and not args.bed:
        raise SystemExit("--bed is required unless --stems-only")
    lead_name = args.lead.split(" [")[0]
    lead_track = lead_name.split(" - ", 1)[1]
    if args.bed:
        bed_name = args.bed.split(" [")[0]
        bed_track = bed_name.split(" - ", 1)[1]
        name = pairing_label(lead_track, bed_track)
    else:
        bed_track = ""
        name = lead_track

    with ProofRun("ab-second-opinion") as run:
        work = run.path
        if work is None:
            raise SystemExit("proof run has no directory")
        print(f"proof run: {work}")
        lead_wav = work / "lead.wav"
        bed_wav = work / "bed.wav"
        _decode(_preview(args.lead), lead_wav)
        if args.bed:
            _decode(_preview(args.bed), bed_wav)

        print(f"\n## separation: {pipeline.MODEL_DEFAULT} (shipped) vs {args.second_model}")
        shipped = first_vocal(separate([lead_wav], work / "stems-shipped",
                                       pipeline.MODEL_DEFAULT, "vocals")[lead_wav.stem])
        second = first_vocal(separate([lead_wav], work / "stems-second",
                                      args.second_model, "vocals")[lead_wav.stem])

        mix = _load(lead_wav)
        voc_a = _load(shipped)
        voc_b = _load(second)
        n = min(len(mix), len(voc_a), len(voc_b))
        # No chance floor here: the only other vocal on hand is the sibling stem of the *same*
        # performance, which correlates with the bed by construction and returns a number that
        # tracks bleed_db rather than a null. A real floor needs a different record's vocal, and
        # this bench has one record.
        score_a = score_stem(mix[:n], voc_a[:n], None)
        score_b = score_stem(mix[:n], voc_b[:n], None)
        for tag, s in (("shipped", score_a), (args.second_model, score_b)):
            chance = s.get("chance_db")
            chance_text = "n/a" if chance is None else f"{chance:+.1f}"
            print(f"  {tag:22s} bleed {s['bleed_db']:+.1f} dB (chance {chance_text}), "
                  f"leak share {s.get('leak_share_db', float('nan')):+.1f} dB vs mix, "
                  f"contamination {s.get('contamination_db', float('nan')):+.1f} dB "
                  f"({s.get('contamination_voiced', float('nan')):.1%} voiced)")

        if args.stems_only:
            delivered = deliver_stems(out_dir, name, {"shipped": shipped, "second": second},
                                      args.second_model)
            flagged = score_a["bleed_db"] > pipeline.FLAG_BLEED_DB
            kept = "second" if score_b["bleed_db"] < score_a["bleed_db"] else "shipped"
            report = {
                "pairing": None, "lead": args.lead, "bed": None, "stems_only": True,
                "models": {"shipped": pipeline.MODEL_DEFAULT, "second": args.second_model},
                "flag_bleed_db": pipeline.FLAG_BLEED_DB,
                "shipped_would_be_flagged": bool(flagged),
                "production_would_keep": kept,
                "bleed": {"shipped": score_a, "second": score_b,
                          "delta_db": round(score_b["bleed_db"] - score_a["bleed_db"], 2)},
                "files": delivered,
            }
            report_path = args.report or out_dir / f"{name} [vocal A-B].json"
            report_path.write_text(json.dumps(report, indent=2, default=str) + "\n")
            print(f"\nwrote {report_path}")
            print(f"  flag {pipeline.FLAG_BLEED_DB:+.1f} dB -> shipped flagged: {flagged}; "
                  f"cleaner stem: {kept} ({report['bleed']['delta_db']:+.1f} dB)")
            return 0

        # One measurement, used by both renders. The grid is a property of the performance, not
        # of the model that separated it, so measuring it twice would move the render.
        vocal_measure = pipeline.measure_vocal(str(shipped), grid_source=str(lead_wav))
        bed_beats, bed_downbeats, bed_clock = pipeline.measure_bed_grid(str(bed_wav))
        ratio = pipeline.choose_bed_ratio(vocal_measure.bpm, bed_clock.bpm, max_stretch=0.12)
        if not ratio["within_limit"]:
            raise SystemExit(
                f"bed must stretch {ratio['stretch_pct']:+.2f} % (limit {ratio['max_stretch_pct']:.1f} %)"
            )

        bed_layer = Layer(label=bed_track, path=str(bed_wav), role="instrumental",
                          beats=bed_beats, downbeats=bed_downbeats, bpm_hint=bed_clock.bpm)
        probe_layer = Layer(label=lead_track, path=str(shipped), role="vocal",
                            beats=vocal_measure.beats, downbeats=vocal_measure.downbeats,
                            bpm_hint=vocal_measure.bpm, key=vocal_measure.camelot)
        lead_start = probe_layer.first_downbeat()

        renders: dict[str, Path] = {}
        for tag, stem, score in (("shipped", shipped, score_a),
                                 ("second", second, score_b)):
            layer = Layer(label=lead_track, path=str(stem), role="vocal",
                          beats=vocal_measure.beats, downbeats=vocal_measure.downbeats,
                          bpm_hint=vocal_measure.bpm, key=vocal_measure.camelot)
            raw = work / f"{tag}-raw.wav"
            plan = pipeline.render_pairing(
                name=name, lead=layer, bed=bed_layer, out_path=raw,
                measurements={"ab": {"variant": tag, "lead_stem": str(stem),
                                     "bleed": score,
                                     "model": pipeline.MODEL_DEFAULT if tag == "shipped" else args.second_model}},
                seconds=args.seconds, master_bpm=vocal_measure.bpm,
                bed_ratio=tuple(ratio["ratio"]),  # type: ignore[arg-type]
                bed_under_lead_db=args.bed_under,
                lead_start_beat=lead_start, bed_start_beat=0.0,
            )
            flavored = work / f"{tag}.wav"
            apply_flavor(raw, flavored, args.flavor)
            renders[tag] = flavored
            print(f"  {tag:22s} rendered {plan.get('lufs')} LUFS, {plan.get('true_peak_db')} dBTP")

        suffix = {"shipped": "shipped model", "second": f"second opinion ({args.second_model.replace('.yaml','')})"}
        delivered: dict[str, dict] = {}
        for tag, path in renders.items():
            final = out_dir / f"{name} [{suffix[tag]}].wav"
            shutil.copy2(path, final)
            m4a = final.with_suffix(".m4a")
            subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(final),
                            "-c:a", "aac", "-b:a", "256k", str(m4a)], check=False)
            delivered[tag] = {
                "wav": str(final), "m4a": str(m4a) if m4a.exists() else None,
                "sha256": sha256(final), "measured": measure(final),
            }
            print(f"  wrote {final.name}")

        flagged = score_a["bleed_db"] > pipeline.FLAG_BLEED_DB
        kept = "second" if score_b["bleed_db"] < score_a["bleed_db"] else "shipped"
        report = {
            "pairing": name,
            "lead": args.lead, "bed": args.bed,
            "flavor": args.flavor, "seconds": args.seconds, "bed_under_lead_db": args.bed_under,
            "models": {"shipped": pipeline.MODEL_DEFAULT, "second": args.second_model},
            "flag_bleed_db": pipeline.FLAG_BLEED_DB,
            "shipped_would_be_flagged": bool(flagged),
            "production_would_keep": kept,
            "bleed": {"shipped": score_a, "second": score_b,
                      "delta_db": round(score_b["bleed_db"] - score_a["bleed_db"], 2)},
            "grid": {"bpm": round(vocal_measure.bpm, 3), "bed_bpm": round(bed_clock.bpm, 3),
                     "stretch_pct": ratio["stretch_pct"], "ratio": ratio["ratio_label"],
                     "lead_start_beat": lead_start},
            "files": delivered,
        }
        report_path = args.report or out_dir / f"{name} [separation A-B].json"
        report_path.write_text(json.dumps(report, indent=2, default=str) + "\n")
        print(f"\nwrote {report_path}")
        print(f"  flag {pipeline.FLAG_BLEED_DB:+.1f} dB -> shipped flagged: {flagged}; "
              f"cleaner stem: {kept} ({report['bleed']['delta_db']:+.1f} dB)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
