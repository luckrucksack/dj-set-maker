"""One command from two tracks to a measured mashup: separate, measure, gate, render.

The renderer in :mod:`djset.mashup.build` needs a *plan*: two layers, each with a beat grid, a
downbeat and a tempo. Everything that produces that plan from ordinary catalogue files lives
here, so a pairing is a command and not a hand-built Python object.

Four decisions, each of them a place where the obvious shortcut produces a plausible number
instead of a true one.

**Pass 1 is a subprocess, never an import.** Vocal separation is the one stage whose weights
carry a licence the repo cannot inherit (see :data:`MODEL_CLAUSE`). ``AGENTS.md`` bans GPL
imports outright, and the permissive-weight separator this repo already ships (Demucs, MIT) is
measurably weaker on this material: on Daniel Johnston's boombox recordings, with exact ground
truth, mel-band RoFormer recovered his voice at **13.66 / 13.54 dB SDR** where ``htdemucs_ft``
reached **9.03 / 8.90 dB** — 4.6 dB, in both arms of a cross matrix, so it is not a fixed point
of either model's own stem. So the better model runs in its own interpreter, as a binary, and
nothing in this package imports it. The clause is printed by ``djset mashup status`` and
recorded in every plan.

**The lead's tempo is his, not the bed's.** :func:`measure_vocal` fits a clock to *his* measured
beats and reports two stability numbers: the residual of that fit, and how far the second half
of the excerpt's tempo sits from the first. A preview whose tempo wanders cannot be forced onto
a rigid grid, and the render should say so before it is listened to rather than after.

**Articulation is measured where the law says.** The repo's keeper corpus puts the floor for a
lead at ``onset_energy`` 0.479 (beat-synchronous onset strength, ``docs/inventive-pairing-math.md``
2.11). It is a *label*, never a filter: a low-articulation lead is rendered and labelled, and
the bed is then made to leave room — which is what :attr:`MashupSpec.bed_duck_db` is for.

**Separation quality is reported as what it is.** No SDR exists for a real recording: there is
no ground truth to compare against, and a "separation score" invented from the two stems would
be a number with no referent. What is measured here is what can be: how far his voice sits above
his own backing in the separated pair (mid-band LUFS difference), how much of the vocal stem's
energy sits outside the band a voice occupies, and the mixture-consistency residual — all
reference-free, all labelled as such.

**A bad separation gets a second opinion, and the choice is recorded.** The shipped model is the
default because it wins on most records, not because it wins on all of them: measured on our own
previews, ``htdemucs_ft`` is 12 dB cleaner on Wyclef Jean and 6.5 dB worse on Sweet Jane, and on
Daniel Johnston's boombox recordings the shipped model wins by 4.6 dB SDR. So every separation is
scored (cheaply, on the pair it just produced) and a flagged one is re-run under
``htdemucs_ft``; whichever bed is cleaner is kept, and the decision — both scores, the winner,
the threshold — is written beside the stem and appended to ``separation-decisions.jsonl``. The
flag costs no extra pass: the scorer reads ``mix - stem`` and the stem that was just written.
"""

from __future__ import annotations

import json
import math
import os
import shutil
import subprocess
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np
import soundfile as sf

from djset.core.camelot import compatible_keys, wheel_distance
from djset.mashup.build import Clock, Layer, MashupSpec, build_mashup, duck_gain, robust_clock
from djset.surgery.bleed import (
    bass_contamination,
    bleed_margin,
    bleed_margin_vs_mix,
    leaked_content,
    voice_likeness,
)

__all__ = [
    "MODEL_CLAUSE",
    "MODEL_DEFAULT",
    "SECOND_OPINION_CLAUSE",
    "BedVerdict",
    "GATE_BLEED_DB",
    "gate_threshold_db",
    "judge_bed",
    "SECOND_OPINION_MODEL",
    "SeparatorUnavailable",
    "VocalMeasure",
    "measure_vocal",
    "render_pairing",
    "separate_drums",
    "separate_vocal",
    "separator_status",
]

#: The checkpoint this pipeline runs. Chosen on measurement, not on reputation: see the module
#: docstring for the 4.6 dB it beats the MIT-weights alternative by on this material.
MODEL_DEFAULT = "vocals_mel_band_roformer.ckpt"

#: Where the separator environment and its weights live. Outside the repo on purpose: weights are
#: never committed (``AGENTS.md``), and an interpreter with torch in it has no business being the
#: project's own.
SEPARATOR_HOME = Path.home() / ".local" / "share" / "djset"
SEPARATOR_BIN = SEPARATOR_HOME / "separator-venv" / "bin" / "audio-separator"
MODEL_DIR = SEPARATOR_HOME / "separator-models"

#: Printed by ``djset mashup status`` and written into every plan that used the model. The
#: checkpoint is hosted separately from the MIT code that runs it, so its own terms govern it —
#: the repo therefore never imports it and never commits it.
MODEL_CLAUSE = (
    "mel-band RoFormer weights (vocals_mel_band_roformer.ckpt): the architecture "
    "(lucidrains/BS-RoFormer) and the runner (nomadkaraoke/python-audio-separator) are MIT, but "
    "the checkpoint is a separately hosted work whose terms are the author's, not the MIT "
    "licence's. It is fetched at runtime into ~/.local/share/djset/separator-models, never "
    "committed, and run as a subprocess so no GPL or restricted code enters this repository."
)

_LEAD_ARTICULATION_FLOOR = 0.479
_BED_PULSE_FLOOR = 0.35

#: The MIT-licensed second opinion. Demucs wins on vintage wall-of-sound mixes and loses to the
#: shipped model on lo-fi mono material, which is why the choice is made per track and not by
#: preference.
SECOND_OPINION_MODEL = "htdemucs_ft.yaml"

#: Demucs' weights are MIT, which is why the second opinion and the drum stem are the two things
#: in this module a public repo could ship.
SECOND_OPINION_CLAUSE = (
    "htdemucs_ft (Demucs, Meta): code and weights MIT. Fetched at runtime into "
    "~/.local/share/djset/separator-models, never committed, run as a subprocess."
)

#: Flag a stem when its own bed explains the voice louder than this, in dB. The bed is
#: ``mix - stem`` and the scorer is :func:`djset.surgery.bleed.bleed_margin`, so the decision
#: costs no extra separator pass. On 14 measured track/model pairs the chance floor sat at -26 to
#: -29 dB, so -17 dB is roughly ten dB of margin above the null: a stem that scores there has
#: audible voice left in its bed. Override with ``DJSET_SEPARATION_FLAG_DB``.
FLAG_BLEED_DB = -17.0

#: The second opinion has to pay for itself in the same units: a bass penalty (dB) no larger than
#: the bleed gain (dB). Break-even is the natural boundary, not an invented constant — a swap that
#: trades 6 dB of bleed for 23 dB of bass is a loss however you set the dial. Measured on the four
#: records where both models were scored: the second opinion raised ``bass_db`` every time, and on
#: both records where it won on bleed the penalty was at least as large as the gain (Wyclef:
#: -11.8 dB bleed for +12.0 dB bass, i.e. 0.1 dB on the wrong side of break-even; Marley: -5.9 for
#: +23.5). See docs/separation-sota.md 7.11. Raise the slack only for a trade an ear has approved.
BASS_TRADE_SLACK_DB = 0.0

#: Where the per-stem decision record goes, and the append-only log beside it.
DECISION_SUFFIX = ".decision.json"

#: Refuse a render whose separated voice left the bed explaining more than this, in dB.
#:
#: The dial :data:`FLAG_BLEED_DB` is a *note*: it decides whether to spend a second opinion, so it is
#: generous. This one decides whether the render happens at all, so it is strict, and the two answer
#: different questions — try to fix a flagged stem before refusing it.
#:
#: Set from the ten records of docs/separation-sota.md §7.1, separated with the shipped model and
#: scored with :func:`djset.surgery.bleed.bleed_margin`, which needs no ground truth: the mixture and
#: the stem the separator just produced are the whole input.
#:
#:     the four that fail    −18.32 … −11.98 dB
#:     the six that pass    −32.34 … −20.81 dB
#:
#: The window between the dirtiest acceptable record (−20.81) and the cleanest failing one (−18.32) is
#: **2.49 dB wide**, and any threshold inside it classifies all ten correctly. −19.5 is its midpoint,
#: so the margin is 1.3 dB on each side rather than 0.2 against one record. It is a fitted value on
#: ten records, not a law: the honest reading is that a record landing between −20.8 and −18.3 is
#: outside what this sample can decide, and the refusal says so by printing the number.
#:
#: The shipped note threshold of −17.0 sits *above* that window and misses Neil Diamond, the cleanest
#: of the four failures, by 1.3 dB. That is the whole reason this dial is not the same one.
#:
#: Why not the null-normalised margin (bleed minus chance): it does not separate these ten at all.
#: Measured, the gap is 0.03 dB — Cowboy Junkies (+9.57) and Neil Diamond (+9.60) are tied — because
#: the chance floor moves per record by more than the effect does. ``leak_share_db`` minus its own
#: chance separates wider (4.11 dB) but needs a foreign vocal stem at render time, which is a second
#: separator pass; it is the better metric the day a null stem is cached and reused.
GATE_BLEED_DB = -19.5

#: Override for :data:`GATE_BLEED_DB`, in the same units.
GATE_ENV = "DJSET_GATE_BLEED_DB"


def gate_threshold_db(value: float | None = None) -> float:
    """The gate's threshold, from the caller, the environment, or :data:`GATE_BLEED_DB`."""
    if value is not None:
        return float(value)
    raw = os.environ.get(GATE_ENV)
    if raw is None or not raw.strip():
        return GATE_BLEED_DB
    try:
        return float(raw)
    except ValueError as exc:
        raise ValueError(f"{GATE_ENV} is not a number: {raw!r}") from exc


@dataclass(frozen=True)
class BedVerdict:
    """Whether a separated voice may be rendered, with the numbers that decided it.

    Two figures, deliberately, because one of them can lie. ``bleed_db`` divides by the residual
    bed's own band energy, which the stem shapes, and its numerator is a Wiener projection that
    saturates — docs/separation-sota.md §7.13. ``leak_share_db`` measures duplication against the
    **mix**, a reference the stem cannot move. The two do not rank the ten records identically —
    Wyclef and Voodoo Daddy swap, and so do Patsy Cline and Cowboy Junkies — but they agree on the
    split into dirty and clean and on which four are worst, which is the agreement the gate needs.
    It reads the first because that one needs no null, and prints the second because a reader who
    sees both agreeing can trust the refusal.
    """

    record: str
    bleed_db: float
    leak_share_db: float
    threshold_db: float
    accepted: bool = False
    """The caller was told and chose to render anyway; the plan records that."""

    @property
    def refused(self) -> bool:
        return self.bleed_db > self.threshold_db and not self.accepted

    def as_dict(self) -> dict[str, object]:
        return {
            "record": self.record,
            "bleed_db": round(self.bleed_db, 2),
            "leak_share_db": round(self.leak_share_db, 2),
            "threshold_db": round(self.threshold_db, 2),
            "refused": self.refused,
            "accepted": self.accepted,
        }

    def line(self) -> str:
        state = "refused" if self.refused else ("accepted" if self.accepted else "passed")
        return (
            f"bed bleed {self.bleed_db:+.2f} dB (gate {self.threshold_db:+.1f} dB), "
            f"leak share {self.leak_share_db:+.2f} dB -- {state}"
        )

    def refusal(self) -> str:
        """What the caller is told instead of a render. Names the record, the number, and the way out."""
        return (
            f"{self.record}: the bed still holds a copy of the voice -- {self.bleed_db:.2f} dB of "
            f"its voice band is explained by the stem, past the {self.threshold_db:.1f} dB gate "
            f"(leak share {self.leak_share_db:.2f} dB). A stem that scores here renders with "
            f"audible voice still in the bed, and no post-pass in this repo can reach it "
            f"(docs/separation-sota.md 7.15, 7.16). Refused rather than rendered.\n"
            f"  Render it anyway with --accept-bleed, and the plan will record that it was accepted.\n"
            f"  Or pass --bleed-gate DB to move the threshold deliberately for this render."
        )


def judge_bed(
    mix: str | Path,
    vocals: str | Path,
    *,
    record: str,
    threshold_db: float | None = None,
) -> BedVerdict:
    """Measure one separation and say whether it may be rendered.

    ``record`` is the label the refusal prints — the lead as the caller names it, so the message
    names the thing the user typed and not a slug.
    """
    mix_arr, _ = sf.read(str(mix), dtype="float32", always_2d=True)
    voc_arr, _ = sf.read(str(vocals), dtype="float32", always_2d=True)
    n = min(len(mix_arr), len(voc_arr))
    if n == 0:
        raise ValueError(f"{Path(vocals).name} is empty -- nothing to measure, so nothing is rendered")
    bed = mix_arr[:n] - voc_arr[:n]
    return BedVerdict(
        record=record,
        bleed_db=float(bleed_margin(bed, voc_arr[:n])),
        leak_share_db=float(bleed_margin_vs_mix(bed, voc_arr[:n])),
        threshold_db=gate_threshold_db(threshold_db),
    )

DECISION_LOG = "separation-decisions.jsonl"


class SeparatorUnavailable(RuntimeError):
    """Raised when the separator is not installed, so nothing can silently fall back."""


def separator_status() -> dict[str, Any]:
    """What is installed, and the clause that governs it. Nothing is downloaded here."""
    model = MODEL_DIR / MODEL_DEFAULT
    return {
        "binary": str(SEPARATOR_BIN),
        "installed": SEPARATOR_BIN.exists(),
        "model": str(model),
        "model_present": model.exists(),
        "model_bytes": model.stat().st_size if model.exists() else 0,
        "licence": MODEL_CLAUSE,
    }


def resolve_preview(artist: str, track: str, *, home: str | Path | None = None) -> Path:
    """Find the preview file for ``artist - track`` in the library's preview directory.

    Matching is case-insensitive and ignores the content-hash suffix the fetcher appends, but it
    will not pick a *different* track: the stem must equal ``artist - track`` exactly (after the
    suffix is stripped). A miss raises with the directory searched, because "not found" is the
    one error a caller cannot debug from the message otherwise.
    """
    root = Path(home) if home else Path.home() / ".local" / "share" / "djset" / "library" / "previews"
    want = f"{artist.strip()} - {track.strip()}".lower()
    hits: list[Path] = []
    if root.is_dir():
        for p in root.iterdir():
            if p.suffix.lower() not in {".m4a", ".wav", ".mp3", ".flac"}:
                continue
            stem = p.stem
            if stem.endswith("]") and " [" in stem:
                stem = stem[: stem.rindex(" [")]
            if stem.lower() == want:
                hits.append(p)
    if not hits:
        # Exact match is the rule -- a near miss is a different recording and picking it would
        # ship the wrong voice. But a caller who typed the clean title has no way to guess that
        # the library stores it as "Title (feat. Someone)", so name the near matches it refused.
        want_key = "".join(ch for ch in want if ch.isalnum())
        near: list[str] = []
        if root.is_dir():
            for p in sorted(root.iterdir()):
                if p.suffix.lower() not in {".m4a", ".wav", ".mp3", ".flac"}:
                    continue
                stem = p.stem
                if stem.endswith("]") and " [" in stem:
                    stem = stem[: stem.rindex(" [")]
                key = "".join(ch for ch in stem.lower() if ch.isalnum())
                if key != want_key and key.startswith(want_key):
                    near.append(stem)
        hint = f"; closest in the directory: {near[:3]}" if near else ""
        raise FileNotFoundError(f"no preview for {artist} - {track} under {root}{hint}")
    return sorted(hits)[0]


def measure_bed_grid(path: str | Path, *, bpm_hint: float | None = None) -> tuple[list[float], list[float], Clock]:
    """Beats and downbeats for a bed, measured with the same tracker the leads use.

    The catalogue stores a bed's *tempo* but not its beat times, and the renderer needs times:
    bar 1 of the bed has to be a real bar. Reading them off the audio here keeps one tracker for
    both layers instead of trusting a number that cannot say where the beat is.
    """
    from beat_this.inference import File2Beats

    from djset.decode import readable_path

    readable, temp = readable_path(str(path), 22050, 1)
    try:
        beats_raw, downbeats_raw = File2Beats(checkpoint_path="final0", dbn=False)(str(readable))
    finally:
        if temp:
            Path(temp).unlink(missing_ok=True)
    beats = [float(b) for b in np.sort(np.asarray(beats_raw, dtype=np.float64).ravel())]
    downbeats = [float(b) for b in np.sort(np.asarray(downbeats_raw, dtype=np.float64).ravel())]
    if len(beats) < 4:
        raise ValueError(f"{Path(path).name}: only {len(beats)} beats detected in the bed")
    return beats, downbeats or beats[::4], robust_clock(beats, bpm_hint)


#: Musical relationships a bed may be played at. A bed is stretched to ``lead_bpm * a / b``, so
#: (2,1) means "the bed plays at twice his tempo", which is how a slow 60 BPM recording sits over
#: a 120 BPM vocal without being stretched by an octave.
BED_RATIOS: tuple[tuple[int, int], ...] = ((1, 1), (2, 1), (1, 2), (3, 2), (2, 3), (4, 3), (3, 4), (3, 1), (1, 3))


def choose_bed_ratio(
    lead_bpm: float, bed_bpm: float, *, max_stretch: float = 0.12
) -> dict[str, Any]:
    """Pick the tempo relationship that stretches the bed least, and say how much it stretches.

    Stretching is not free: past a few percent a phase vocoder starts to smear transients and the
    bed's own groove goes soft under the voice. So the relationship is chosen to *minimise* the
    stretch, not for musical neatness, and a pairing whose best option still exceeds
    ``max_stretch`` is refused here rather than rendered and apologised for.

    ``max_stretch`` is a dial, not a law: 12 % is where the smearing becomes audible on percussive
    material in this repo's own bench, and a pairing worth breaking it for can pass a larger one.
    """
    best: dict[str, Any] | None = None
    for a, b in BED_RATIOS:
        target = lead_bpm * a / b
        stretch = target / bed_bpm - 1.0
        cand = {
            "ratio": [a, b],
            "bed_bpm_target": round(target, 3),
            "stretch_pct": round(stretch * 100.0, 2),
            "abs_stretch": abs(stretch),
        }
        if best is None or cand["abs_stretch"] < best["abs_stretch"]:
            best = cand
    assert best is not None
    best["max_stretch_pct"] = round(max_stretch * 100.0, 2)
    best["within_limit"] = bool(best["abs_stretch"] <= max_stretch)
    best["ratio_label"] = f"{best['ratio'][0]}:{best['ratio'][1]}"
    return best


def chroma_relation(lead: str | Path, bed: str | Path, *, sample_rate: int = 22050) -> dict[str, Any]:
    """A second opinion on the key: chroma correlation between his stem and the bed.

    The key analyzer reports 0.5 confidence on every one of his tracks — a solo boombox voice
    has too few stable triads for it to commit — and 0.5 is not enough to gate a render on. This
    asks the weaker but independent question instead: do the two chroma distributions line up,
    both in place (same key) and under any of the twelve rotations (any key)? A pairing that
    scores high at zero rotation shares a key; one that only scores high under a rotation is
    harmonically reachable but not in the same key, and the report says which.

    It is a correlation, not a key. It cannot name a tonic, so it is reported *beside* the
    analyzer's answer rather than instead of it.
    """
    import librosa

    from djset.decode import decode_audio

    def _chroma(path: str | Path) -> np.ndarray:
        y = decode_audio(str(path), sample_rate, channels=1).reshape(-1)
        return librosa.feature.chroma_cqt(y=y.astype(np.float32), sr=sample_rate).mean(axis=1)

    a, b = _chroma(lead), _chroma(bed)
    a = a - a.mean()
    b = b - b.mean()
    denom = float(np.linalg.norm(a) * np.linalg.norm(b)) or 1e-12
    at_zero = float(np.dot(a, b) / denom)
    # ``roll`` is the operation actually applied, not an interval name: np.roll(b, k) moves the
    # bed's chroma k bins up the circle, so k=7 aligns a bed in D with a lead in A. Naming it a
    # "rotation" and leaving the sign implicit is how a report ends up claiming the wrong
    # interval, so the field says roll and the docstring says what a roll is.
    best_rotation, best = 0, -2.0
    for k in range(12):
        value = float(np.dot(a, np.roll(b, k)) / denom)
        if value > best:
            best, best_rotation = value, k
    return {
        "chroma_correlation": round(at_zero, 4),
        "chroma_best_roll_semitones": best_rotation,
        "chroma_best_correlation": round(best, 4),
        "chroma_note": (
            "Pearson correlation of mean chroma vectors. At roll 0 it is a same-key measure; "
            "the best roll is the closest reachable key, where roll k means the bed's chroma "
            "moved k semitones up the circle (roll 7 aligns a bed in D to a lead in A). "
            "Reported beside the analyzer's key, never instead of it."
        ),
    }


def _ffmpeg() -> str:
    exe = shutil.which("ffmpeg")
    if not exe:
        raise SeparatorUnavailable("ffmpeg is required to decode a preview for separation")
    return exe


def _decode_to_wav(src: str | Path, wav: Path, sample_rate: int) -> None:
    """Decode anything ffmpeg reads to float WAV. A format step, before the model sees it."""
    subprocess.run(
        [_ffmpeg(), "-v", "error", "-y", "-i", str(src), "-ar", str(sample_rate),
         "-ac", "2", "-c:a", "pcm_f32le", str(wav)],
        check=True,
    )


def _flag_threshold(flag_db: float | None) -> float:
    """The bleed level at which a stem gets a second opinion. Explicit argument, then env, then
    :data:`FLAG_BLEED_DB`."""
    if flag_db is not None:
        return float(flag_db)
    raw = os.environ.get("DJSET_SEPARATION_FLAG_DB", "").strip()
    if not raw:
        return FLAG_BLEED_DB
    try:
        return float(raw)
    except ValueError as exc:
        raise ValueError(f"DJSET_SEPARATION_FLAG_DB is not a number: {raw!r}") from exc


def _separator_call(model: str, src_wav: Path, stem_dir: Path, stem: str = "vocals") -> None:
    """One separator process, one model, one file, one stem. Failures carry the runner's tail."""
    stem_dir.mkdir(parents=True, exist_ok=True)
    proc = subprocess.run(
        [str(SEPARATOR_BIN), "--model_file_dir", str(MODEL_DIR), "-m", model,
         "--output_dir", str(stem_dir), "--output_format", "WAV",
         "--single_stem", stem, str(src_wav)],
        capture_output=True,
        text=True,
    )
    if proc.returncode != 0:
        tail = (proc.stderr or proc.stdout or "").strip().splitlines()[-6:]
        raise SeparatorUnavailable(
            f"{SEPARATOR_BIN.name} failed on {Path(src_wav).name} with {model} "
            f"(exit {proc.returncode}):\n" + "\n".join(tail)
        )


def _stem_named(stem_dir: Path, needle: str, model: str) -> Path:
    """The stem whose name contains ``needle``, matched case-insensitively.

    Case matters: the runners name their output ``_(Vocals)_`` and ``_(vocals)_`` depending on
    the model, and a case-sensitive glob silently finds nothing for one of them.
    """
    got = [p for p in sorted(stem_dir.glob("*.wav")) if needle in p.name.lower()]
    if not got:
        raise SeparatorUnavailable(f"{model} produced no {needle} stem in {stem_dir}")
    return got[0]


def _vocal_stem(stem_dir: Path, model: str) -> Path:
    return _stem_named(stem_dir, "vocal", model)


def _stem_bleed_db(mix_wav: Path, vocal_wav: Path) -> float:
    """How much of the voice the stem's own residual bed still explains, in dB.

    Reference-free and cheap: no ground truth, no second model, no second separator pass — just
    the mixture the model was given minus the stem it produced. More negative is cleaner.
    """
    mix, _ = sf.read(str(mix_wav), dtype="float32", always_2d=True)
    voc, _ = sf.read(str(vocal_wav), dtype="float32", always_2d=True)
    n = min(len(mix), len(voc))
    if n == 0:
        raise SeparatorUnavailable(f"{Path(vocal_wav).name} is empty")
    return float(bleed_margin(mix[: n] - voc[: n], voc[: n]))


def _stem_scores(mix_wav: Path, vocal_wav: Path) -> dict[str, float]:
    """Every free axis on one stem, reading the two files once.

    ``bleed_db`` is the shipped flag (see :func:`_stem_bleed_db`); ``leak_share_db`` is the same
    stem scored against the **mix's** voice band instead of the residual's, which the stem itself
    shapes. The pair is the audit trail for the question §7.13 of docs/separation-sota.md exists to
    settle — whether a "cleaner" stem got clean or merely moved its energy somewhere else. Two
    numbers that agree mean the model improved the stem; two that disagree mean the flag is reading
    an artefact, and neither is allowed to act on its own.
    """
    mix, _ = sf.read(str(mix_wav), dtype="float32", always_2d=True)
    voc, _ = sf.read(str(vocal_wav), dtype="float32", always_2d=True)
    n = min(len(mix), len(voc))
    if n == 0:
        raise SeparatorUnavailable(f"{Path(vocal_wav).name} is empty")
    bed = mix[:n] - voc[:n]
    share, bass_db = bass_contamination(bed, voc[:n])
    leaked = leaked_content(bed, voc[:n])
    stem_level = float(np.sqrt(np.mean(voc[:n].mean(axis=1) ** 2)))
    leak_level = float(np.sqrt(np.mean(leaked**2)))
    likeness = voice_likeness(leaked, 44100)
    return {
        "bleed_db": float(bleed_margin(bed, voc[:n])),
        "leak_share_db": float(bleed_margin_vs_mix(bed, voc[:n])),
        "contamination_db": float(
            20 * np.log10(max(leak_level, 1e-12) / max(stem_level, 1e-12))
        ),
        "contamination_voiced": float(likeness.voiced_share),
        "bass_share": float(share),
        "bass_db": float(bass_db),
    }


def _stem_bass(mix_wav: Path, vocal_wav: Path) -> tuple[float, float]:
    """``(share, dB)`` of the energy shared between a stem and its residual that sits below 150 Hz.

    The axis ``bleed_margin`` cannot see: it is fitted over the vocal band, so a stem that keeps the
    bed's bass line scores clean and sounds dirty. Cheap in the same way — reads two files already
    on disk, no extra separator pass.
    """
    mix, _ = sf.read(str(mix_wav), dtype="float32", always_2d=True)
    voc, _ = sf.read(str(vocal_wav), dtype="float32", always_2d=True)
    n = min(len(mix), len(voc))
    if n == 0:
        raise SeparatorUnavailable(f"{Path(vocal_wav).name} is empty")
    return bass_contamination(mix[: n] - voc[: n], voc[: n])


def separate_vocal(
    src: str | Path,
    *,
    out_dir: str | Path,
    slug: str,
    model: str = MODEL_DEFAULT,
    force: bool = False,
    sample_rate: int = 44100,
    second_opinion: bool = False,
    flag_db: float | None = None,
) -> dict[str, Any]:
    """Separate one file's vocal, caching the stem by slug. Returns the stem's provenance.

    ``libsndfile`` cannot open an AAC preview, so the source is decoded to float WAV first — that
    is a format step, not a quality step, and it happens before the model sees anything.

    The cache is keyed by the caller's slug rather than by content hash: the slug names a
    *recording*, and re-separating the same recording with the same model would only reproduce
    the same stem. ``force`` re-runs it.

    Every stem is scored on the pair it just produced, on every axis ``_stem_scores`` reports:
    bleed against the residual bed, the same duplication against the mix, and bass
    contamination. The decision is written to ``<slug>.decision.json`` and
    appended to ``separation-decisions.jsonl`` in ``out_dir``, so the model that produced a stem is
    auditable after the fact.

    **The score reports; it does not act.** ``second_opinion`` is off by default because the flag
    was measured against an ear and lost: the worst-bleeding record of the ten (Wyclef Jean,
    −13.12 dB, flagged) was the one Chris called "absolutely perfectly", and its 11.8 dB
    improvement bought no preference at all — docs/separation-sota.md 7.12. Pass
    ``second_opinion=True`` when you want the extra pass, and know that you are then spending 76 s
    a clip to chase a number nobody has heard. Measurement explains; it does not decide.
    """
    out = Path(out_dir) / f"{slug}.wav"
    side = Path(out_dir) / f"{slug}{DECISION_SUFFIX}"
    if out.exists() and out.stat().st_size > 0 and not force:
        recorded = json.loads(side.read_text()) if side.exists() else None
        return {
            "path": str(out),
            "model": recorded["winner"] if recorded else model,
            "requested_model": model,
            "cached": True,
            "seconds": None,
            "licence": MODEL_CLAUSE,
            "bleed_db": recorded["bleed_db"] if recorded else None,
            "flagged": recorded["flagged"] if recorded else None,
            "second_opinion": recorded,
            "decision": str(side) if recorded else None,
        }
    if not SEPARATOR_BIN.exists():
        raise SeparatorUnavailable(
            f"no separator at {SEPARATOR_BIN}. Install it in its own environment:\n"
            f"  uv venv {SEPARATOR_HOME / 'separator-venv'} --python 3.12\n"
            f"  uv pip install --python {SEPARATOR_HOME / 'separator-venv' / 'bin' / 'python'} "
            f"'audio-separator[cpu]' audioread\n"
            f"It stays out of the project's interpreter on purpose — see MODEL_CLAUSE in "
            f"djset/mashup/pipeline.py."
        )
    out.parent.mkdir(parents=True, exist_ok=True)
    threshold = _flag_threshold(flag_db)
    with tempfile.TemporaryDirectory(prefix="djsep-") as tmp:
        tmp_dir = Path(tmp)
        wav = tmp_dir / "src.wav"
        _decode_to_wav(src, wav, sample_rate)
        stem_dir = tmp_dir / "stems"
        _separator_call(model, wav, stem_dir)
        shutil.move(str(_vocal_stem(stem_dir, model)), out)
        scores = _stem_scores(wav, out)
        bleed = scores["bleed_db"]
        decision: dict[str, Any] = {
            "slug": slug,
            "requested_model": model,
            "flag_db": threshold,
            "bleed_db": round(bleed, 2),
            "leak_share_db": round(scores["leak_share_db"], 2),
            "contamination_db": round(scores["contamination_db"], 2),
            "contamination_voiced": round(scores["contamination_voiced"], 4),
            "bass_share": round(scores["bass_share"], 3),
            "bass_db": round(scores["bass_db"], 2),
            # A note, not a trigger. The flag fired on a real 12 dB difference that the one listener
            # could not hear (docs/separation-sota.md 7.14), so it is recorded for the audit trail
            # and nothing acts on it.
            "flagged": bleed > threshold,
            "alt_model": None,
            "alt_bleed_db": None,
            "alt_leak_share_db": None,
            "alt_contamination_db": None,
            "alt_contamination_voiced": None,
            "alt_bass_share": None,
            "alt_bass_db": None,
            "winner": model,
            "kept": "first",
            "refused": None,
        }
        if second_opinion:
            # No flag gate: the flag is a note now (see the decision dict above), so asking for a
            # second opinion means scoring one on every record, not only on the ones a dB picked.
            alt_dir = tmp_dir / "alt"
            _separator_call(SECOND_OPINION_MODEL, wav, alt_dir)
            alt = _vocal_stem(alt_dir, SECOND_OPINION_MODEL)
            alt_scores = _stem_scores(wav, alt)
            alt_bleed = alt_scores["bleed_db"]
            alt_bass = alt_scores["bass_db"]
            decision["alt_model"] = SECOND_OPINION_MODEL
            decision["alt_bleed_db"] = round(alt_bleed, 2)
            decision["alt_leak_share_db"] = round(alt_scores["leak_share_db"], 2)
            decision["alt_contamination_db"] = round(alt_scores["contamination_db"], 2)
            decision["alt_contamination_voiced"] = round(alt_scores["contamination_voiced"], 4)
            decision["alt_bass_share"] = round(alt_scores["bass_share"], 3)
            decision["alt_bass_db"] = round(alt_bass, 2)
            cleaner = alt_bleed < bleed
            # Two axes, because bleed is fitted over the vocal band and cannot see the bass. On the
            # measured records the cleaner-in-band stem was the bassier one every time, so a
            # promotion that only checks bleed can hand back a vocal with the record's bass line in
            # it. The swap has to pay for itself: the bass penalty may not exceed the bleed gain.
            # See docs/separation-sota.md 7.11 and BASS_TRADE_SLACK_DB.
            gain = bleed - alt_bleed
            penalty = alt_bass - scores["bass_db"]
            if cleaner and penalty <= gain + BASS_TRADE_SLACK_DB:
                shutil.copyfile(alt, out)
                decision["winner"] = SECOND_OPINION_MODEL
                decision["kept"] = "second_opinion"
            else:
                decision["refused"] = "bass" if cleaner else "bleed"
            decision["bleed_gain_db"] = round(gain, 2)
            decision["bass_penalty_db"] = round(penalty, 2)
    side.parent.mkdir(parents=True, exist_ok=True)
    side.write_text(json.dumps(decision, indent=1) + "\n")
    with (side.parent / DECISION_LOG).open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(decision) + "\n")
    return {
        "path": str(out),
        "model": decision["winner"],
        "requested_model": model,
        "cached": False,
        "seconds": round(sf.info(str(out)).duration, 3),
        "licence": MODEL_CLAUSE,
        "bleed_db": decision["bleed_db"],
        "bass_share": decision["bass_share"],
        "bass_db": decision["bass_db"],
        "flagged": decision["flagged"],
        "second_opinion": decision,
        "decision": str(side),
    }


def separate_drums(
    src: str | Path,
    *,
    out_dir: str | Path,
    slug: str,
    model: str = SECOND_OPINION_MODEL,
    force: bool = False,
    sample_rate: int = 44100,
) -> dict[str, Any]:
    """Separate one file's drums. Returns the stem's provenance.

    Demucs is the model that isolates rather than partitions on this material: measured ~10 dB
    under the mix and at or below its bleed chance floor on two of three records, for 50 s per
    30 s clip (``docs/separation-sota.md`` §7.7). Its weights are MIT, so this is the one
    instrument-level cut the repo could ship without a licence argument.

    Deliberately separate from :func:`separate_vocal`: different model, different stem, different
    failure mode, and a caller that wants a bed wants the voice out rather than the drums in.
    """
    out = Path(out_dir) / f"{slug}.drums.wav"
    if out.exists() and out.stat().st_size > 0 and not force:
        return {
            "path": str(out),
            "model": model,
            "cached": True,
            "seconds": None,
            "licence": SECOND_OPINION_CLAUSE,
        }
    out.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="djdrums-") as tmp:
        tmp_dir = Path(tmp)
        wav = tmp_dir / "src.wav"
        _decode_to_wav(src, wav, sample_rate)
        stem_dir = tmp_dir / "stems"
        _separator_call(model, wav, stem_dir, stem="drums")
        shutil.move(str(_stem_named(stem_dir, "drum", model)), out)
    return {
        "path": str(out),
        "model": model,
        "cached": False,
        "seconds": round(sf.info(str(out)).duration, 3),
        "licence": SECOND_OPINION_CLAUSE,
    }


@dataclass(slots=True)
class VocalMeasure:
    """What his voice measured as a lead. Every field is measured, none inferred.

    Two things are being measured and they are not the same thing, so they are kept apart in
    the field names. ``band_*`` is the placement lattice, fitted on ``grid_source`` — his own
    recording, voice plus whatever he was playing. That is the only clock in the file and it is
    the right thing to cut on. It is not evidence about his timing: on five studio tracks the
    band grids at 8.7-10.7 ms residual while the separated voice, measured the same way, cannot
    be fitted at all (one to three beats detected, or 700-2700 ms residual). He is the constant
    and the accompaniment is the variable.

    ``lead_*`` is his own timing, fitted on the separated stem — the audio that is actually
    rendered. Where that stem yields no lattice, those fields are ``None`` and drift is
    ``None`` with it: unmeasurable, not zero. Reporting the band's 9 ms under his name was a
    real defect in this pipeline, and the split naming is what stops it recurring.
    """

    bpm: float
    beats: list[float]
    downbeats: list[float]
    residual_ms: float
    trusted: bool
    excerpt_residual_ms: float
    drift_cents: float
    drift_ms_end: float
    articulation: float | None
    pulse_strength: float | None
    pulse_bpm: float | None
    vocal_bpm: float | None
    vocal_residual_ms: float | None
    vocal_trusted: bool | None
    vocal_n_beats: int | None
    vocal_excerpt_residual_ms: float | None
    vocal_drift_cents: float | None
    vocal_drift_ms_end: float | None
    key: str | None
    camelot: str | None
    key_confidence: float | None
    mid_lufs: float | None
    out_of_band_db: float
    n_beats: int

    def as_dict(self) -> dict[str, Any]:
        # Drift is only a fact about *him* where his voice yields a lattice of its own. Without
        # one there is nothing to measure drift against, and null says so; quoting the band's
        # wander under his name is the defect this block exists to make impossible.
        lead_drift = self.vocal_drift_ms_end if self.vocal_trusted else None
        return {
            # ---- the placement lattice: the band's clock, and named as the band's ----
            "band_grid_source": "his recording (voice + his own accompaniment)",
            "band_grid_bpm": round(self.bpm, 3),
            "band_grid_n_beats": self.n_beats,
            "band_grid_residual_ms": round(self.residual_ms, 2),
            "band_grid_trusted": self.trusted,
            "band_excerpt_residual_ms": round(self.excerpt_residual_ms, 2),
            "band_tempo_drift_cents": round(self.drift_cents, 1),
            # ---- his timing, measured on the separated voice: the thing actually rendered ----
            "lead_measured_on": "separated vocal stem",
            "lead_fitted_bpm": None if self.vocal_bpm is None else round(self.vocal_bpm, 3),
            "lead_fit_residual_ms": (
                None if self.vocal_residual_ms is None else round(self.vocal_residual_ms, 2)
            ),
            "lead_grid_trusted": self.vocal_trusted,
            "lead_n_beats": self.vocal_n_beats,
            "lead_excerpt_residual_ms": (
                None if self.vocal_excerpt_residual_ms is None
                else round(self.vocal_excerpt_residual_ms, 2)
            ),
            "lead_drift_cents": (
                None if self.vocal_drift_cents is None else round(self.vocal_drift_cents, 1)
            ),
            # How far his performance has wandered from his own fitted line by the end of the
            # excerpt. Under about 50 ms it reads as human phrasing; past it the drift is
            # audible against a steady bed. Null means unmeasurable, not zero.
            "drift_ms_at_excerpt_end": None if lead_drift is None else round(lead_drift, 1),
            "drift_measurable": lead_drift is not None,
            "phasing": bool(lead_drift is not None and abs(lead_drift) > 50.0),
            "articulation": None if self.articulation is None else round(self.articulation, 4),
            "articulation_floor": _LEAD_ARTICULATION_FLOOR,
            "low_articulation": (
                None if self.articulation is None
                else bool(self.articulation < _LEAD_ARTICULATION_FLOOR)
            ),
            "pulse_strength": None if self.pulse_strength is None else round(self.pulse_strength, 4),
            "pulse_bpm": None if self.pulse_bpm is None else round(self.pulse_bpm, 2),
            "key": self.key,
            "camelot": self.camelot,
            "key_confidence": None if self.key_confidence is None else round(self.key_confidence, 3),
            "stem_mid_lufs_300_4k": None if self.mid_lufs is None else round(self.mid_lufs, 2),
            "stem_energy_outside_150_6000_hz_db": round(self.out_of_band_db, 2),
            "articulation_scale": (
                "djset.library.curate.articulation on the onset envelope -- the same function and "
                "the same 0..1 scale the 0.479 keeper floor was measured on"
            ),
            "measurement_note": (
                "reference-free: no ground truth exists for a real recording, so no SDR is "
                "claimed. out-of-band energy is the vocal stem's energy below 150 Hz and above "
                "6 kHz relative to its total, where a boombox voice has little and a guitar body "
                "has much."
            ),
        }


def _bandpass_lufs(x: np.ndarray, sr: int, lo: float, hi: float) -> float | None:
    from scipy.signal import butter, sosfiltfilt

    from djset.render import measure as meter

    sos = butter(4, [lo, min(hi, sr * 0.45)], btype="bandpass", fs=sr, output="sos")
    return meter.lufs(sosfiltfilt(sos, x, axis=0).astype(np.float32), sr)


def measure_vocal(
    path: str | Path,
    *,
    grid_source: str | Path | None = None,
    excerpt_s: float = 30.0,
    sample_rate: int = 44100,
) -> VocalMeasure:
    """Beats, tempo, tempo *stability*, articulation and key for one lead.

    Two grids are fitted and both are reported. The placement grid comes from ``grid_source``
    (his un-separated recording, where his guitar keeps time); the vocal-only grid comes from the
    stem and exists to show whether it could have been used — usually it cannot, and the number
    says so instead of the report asserting it.

    Stability is two numbers because a singer can fail either one alone: ``grid_residual_ms``
    asks whether one straight line describes the preview, and ``tempo_drift_cents`` asks whether
    its second half agrees with its first. A gradual speed-up hides from the second when it is
    gradual and from the first when it happens once.
    """
    from beat_this.inference import File2Beats

    from djset.analyze.key import KeyAnalyzer
    from djset.config import Config
    from djset.decode import decode_audio, readable_path
    from djset.library.curate import articulation as articulation_score
    from djset.library.curate import onset_envelope, pulse as pulse_score
    from djset.types import AnalysisContext, Track

    p = Path(path)
    tracker = File2Beats(checkpoint_path="final0", dbn=False)
    grid_path = Path(grid_source) if grid_source else p

    def _beats(path_in: Path) -> tuple[list[float], list[float]]:
        """beat_this reads wav/ffmpeg-free formats only; a preview is AAC, so decode first."""
        readable, temp = readable_path(str(path_in), 22050, 1)
        try:
            raw_b, raw_d = tracker(str(readable))
        finally:
            if temp:
                Path(temp).unlink(missing_ok=True)
        return (
            [float(x) for x in np.sort(np.asarray(raw_b, dtype=np.float64).ravel())],
            [float(x) for x in np.sort(np.asarray(raw_d, dtype=np.float64).ravel())],
        )

    beats, downbeats = _beats(grid_path)
    if len(beats) < 4:
        raise ValueError(f"{grid_path.name}: only {len(beats)} beats detected")
    clock: Clock = robust_clock(beats)

    half = len(beats) // 2
    first = robust_clock(beats[:half]) if half >= 4 else clock
    second = robust_clock(beats[half:]) if len(beats) - half >= 4 else clock
    drift = 1200.0 * math.log2(second.bpm / first.bpm)

    end_s = min(excerpt_s, beats[-1]) if beats else excerpt_s
    in_span = [b for b in beats if b <= end_s]
    if len(in_span) >= 4:
        idx = np.arange(len(in_span), dtype=np.float64)
        period, t0 = np.polyfit(idx, np.asarray(in_span), 1)
        r = (np.asarray(in_span) - (t0 + period * idx)) * 1000.0
        excerpt_residual = float(np.sqrt(np.mean(r**2)))
    else:
        excerpt_residual = clock.residual_ms

    # Accumulated wander, measured at the end of the excerpt against a line fitted to the whole
    # span. Unlike the RMS residual this is signed and end-pointed, which is what a listener
    # hears: the voice arriving late against a bed that did not move.
    if len(in_span) >= 4:
        idx = np.arange(len(in_span), dtype=np.float64)
        period, t0 = np.polyfit(idx, np.asarray(in_span), 1)
        drift_ms_end = float((np.asarray(in_span)[-1] - (t0 + period * idx[-1])) * 1000.0)
    else:
        drift_ms_end = 0.0

    # The vocal-only fit, kept as evidence rather than as a fallback.
    vocal_bpm = vocal_residual = None
    vocal_trusted = None
    vocal_n_beats = vocal_excerpt_residual = vocal_drift_cents = vocal_drift_ms_end = None
    if grid_path != p:
        v_beats, _ = _beats(p)
        vocal_n_beats = len(v_beats)
        if len(v_beats) >= 4:
            v_clock = robust_clock(v_beats)
            vocal_bpm, vocal_residual, vocal_trusted = (
                v_clock.bpm, v_clock.residual_ms, v_clock.trusted,
            )
            # His drift, on his own beats. This is only meaningful where the stem yields a
            # lattice of its own; where it does not, the numbers stay None rather than borrowing
            # the band's, which is what this pipeline used to do and what made the report lie.
            v_in = [b for b in v_beats if b <= end_s]
            if len(v_in) >= 8:
                vi = np.arange(len(v_in), dtype=np.float64)
                v_period, v_t0 = np.polyfit(vi, np.asarray(v_in), 1)
                v_r = (np.asarray(v_in) - (v_t0 + v_period * vi)) * 1000.0
                vocal_excerpt_residual = float(np.sqrt(np.mean(v_r**2)))
                vocal_drift_ms_end = float(v_r[-1])
                v_half = len(v_in) // 2
                if v_half >= 4 and len(v_in) - v_half >= 4:
                    vocal_drift_cents = 1200.0 * math.log2(
                        robust_clock(v_in[v_half:]).bpm / robust_clock(v_in[:v_half]).bpm
                    )

    # librosa 1.0.1's onset_strength takes a (N, 1) array for a *multichannel* signal and hangs
    # on it (it warns about a one-sample input and never returns). The decode returns exactly
    # that shape, so the flatten is load-bearing, not tidiness.
    mono = decode_audio(str(p), 22050, channels=1).reshape(-1)
    env = onset_envelope(mono)
    articulation = articulation_score(env)
    pulse_strength, pulse_bpm = pulse_score(env)

    full = decode_audio(str(p), sample_rate, channels=2)
    mid = _bandpass_lufs(full, sample_rate, 300.0, 4000.0)
    from scipy.signal import butter, sosfiltfilt

    low = sosfiltfilt(butter(4, 150.0, btype="lowpass", fs=sample_rate, output="sos"), full, axis=0)
    high = sosfiltfilt(butter(4, 6000.0, btype="highpass", fs=sample_rate, output="sos"), full, axis=0)
    total = float(np.sum(full.astype(np.float64) ** 2))
    outside = float(np.sum(low.astype(np.float64) ** 2) + np.sum(high.astype(np.float64) ** 2))
    out_of_band = 10.0 * math.log10(max(outside, 1e-20) / max(total, 1e-20))

    track = Track(track_id=p.stem, path=p)
    ctx = AnalysisContext(track=track, audio_path=p, cfg=Config.resolve())
    key_attrs = KeyAnalyzer().run(ctx)

    def _v(name: str) -> Any:
        attr = key_attrs.get(name)
        value = getattr(attr, "value", attr)
        if isinstance(value, dict):
            return value.get("name", value)
        return value

    return VocalMeasure(
        bpm=clock.bpm,
        beats=beats,
        downbeats=downbeats or beats[::4],
        residual_ms=clock.residual_ms,
        trusted=clock.trusted,
        excerpt_residual_ms=excerpt_residual,
        drift_cents=drift,
        drift_ms_end=drift_ms_end,
        articulation=articulation,
        pulse_strength=pulse_strength,
        pulse_bpm=pulse_bpm,
        vocal_bpm=vocal_bpm,
        vocal_residual_ms=vocal_residual,
        vocal_trusted=vocal_trusted,
        vocal_n_beats=vocal_n_beats,
        vocal_excerpt_residual_ms=vocal_excerpt_residual,
        vocal_drift_cents=vocal_drift_cents,
        vocal_drift_ms_end=vocal_drift_ms_end,
        key=_v("key"),
        camelot=_v("camelot"),
        key_confidence=_v("key_confidence"),
        mid_lufs=mid,
        out_of_band_db=out_of_band,
        n_beats=len(beats),
    )


@dataclass(slots=True)
class BedFacts:
    """The bed's measured side: tempo and key from the catalogue, grid from its own beats."""

    bpm: float
    camelot: str | None
    onset_energy: float | None
    pulse: float | None
    key: str | None
    source: str
    relation: dict[str, Any] = field(default_factory=dict)

    def as_dict(self) -> dict[str, Any]:
        return {
            "fitted_bpm": round(self.bpm, 3),
            "key": self.key,
            "camelot": self.camelot,
            "onset_energy": None if self.onset_energy is None else round(self.onset_energy, 4),
            "pulse": None if self.pulse is None else round(self.pulse, 4),
            "pulse_floor": _BED_PULSE_FLOOR,
            "facts_source": self.source,
            **self.relation,
        }


def bed_facts(
    db_path: str | Path,
    *,
    artist: str,
    track: str,
    bpm: float,
    beats: list[float],
    lead_camelot: str | None,
) -> BedFacts:
    """Read the bed's measurements out of the catalogue, and state the key relation.

    The catalogue is the authority for a bed the project already owns (``analysis`` row written
    by the same analyzers that would be re-run here). A bed with no row falls back to a beat
    grid fitted from ``beats`` and says so in ``facts_source`` — the render still works, and the
    plan cannot be mistaken for one that had a measured key.
    """
    import sqlite3

    key = camelot = None
    onset_energy = pulse = None
    source = "grid only"
    want = f"{artist.strip()} - {track.strip()}".lower()
    conn = sqlite3.connect(str(db_path))
    try:
        conn.row_factory = sqlite3.Row
        # Previews carry no tags: their artist and title exist only in the filename, so the
        # match is on the path stem with the fetcher's content-hash suffix stripped. Matching on
        # tag_artist would silently find nothing and downgrade every bed to "grid only".
        for row in conn.execute(
            "SELECT f.path, a.camelot, a.key_name, a.onset_energy FROM analysis a "
            "JOIN file f ON f.file_id = a.file_id"
        ):
            name = Path(row["path"]).stem
            if name.endswith("]") and " [" in name:
                name = name[: name.rindex(" [")]
            if name.lower() == want:
                key, camelot = row["key_name"], row["camelot"]
                onset_energy = row["onset_energy"]
                source = "catalog"
                break
        cur = conn.execute(
            "SELECT pulse, articulation FROM curation WHERE lower(artist) = lower(?) "
            "AND lower(track) = lower(?) LIMIT 1",
            (artist, track),
        ).fetchone()
        if cur:
            pulse = cur["pulse"]
            if onset_energy is None:
                onset_energy = cur["articulation"]
    finally:
        conn.close()

    relation: dict[str, Any] = {"lead_camelot": lead_camelot, "bed_camelot": camelot}
    if lead_camelot and camelot:
        relation["wheel_distance"] = wheel_distance(lead_camelot, camelot)
        relation["compatible"] = camelot in compatible_keys(lead_camelot)
    else:
        relation["wheel_distance"] = None
        relation["compatible"] = None

    clock = robust_clock(beats, bpm)
    return BedFacts(
        bpm=clock.bpm,
        camelot=camelot,
        onset_energy=onset_energy,
        pulse=pulse,
        key=key,
        source=source,
        relation=relation,
    )


def render_pairing(
    *,
    name: str,
    lead: Layer,
    bed: Layer,
    out_path: str | Path,
    measurements: dict[str, Any],
    seconds: float | None = None,
    master_bpm: float | None = None,
    bed_ratio: tuple[int, int] = (1, 1),
    bed_under_lead_db: float = 3.0,
    bed_duck_db: float = 0.0,
    lead_start_beat: float | None = None,
    bed_start_beat: float | None = None,
    notes: str = "",
) -> dict[str, Any]:
    """Render through :func:`build_mashup` and attach the measurements the plan cannot know.

    ``build_mashup`` measures what the *render* did; it cannot know how the vocal was obtained or
    what the source's tempo did before it was rendered. Those facts travel in ``measurements`` and
    are merged into the returned plan, so one JSON answers every question about a render.

    ``lead_start_beat`` and ``bed_start_beat`` exist for the A/B: when two renders differ only in
    the stem they are handed, the phrase offset has to be a value both are given, not a value each
    one measures. Left None, both are chosen as before.
    """
    spec = MashupSpec(
        name=name,
        lead=lead,
        bed=bed,
        seconds=seconds,
        master_bpm=master_bpm,
        bed_ratio=bed_ratio,
        bed_under_lead_db=bed_under_lead_db,
        bed_duck_db=bed_duck_db,
        lead_start_beat=lead_start_beat,
        bed_start_beat=bed_start_beat,
        notes=notes,
    )
    plan = build_mashup(spec, out_path)
    plan["source_measurements"] = measurements
    return plan


def write_measurements(plan: dict[str, Any], path: str | Path) -> Path:
    out = Path(path)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(plan, indent=2, sort_keys=False) + "\n")
    return out
