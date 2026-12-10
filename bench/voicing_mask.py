"""Does a voicing-keyed mask beat a second model? Measure before believing.

The claim under test (docs/separation-sota.md 7.15): the contamination that a better model removes
is unvoiced, stationary and spectrally the bed's, so it can be attenuated directly — no second
separation, no 76 s. The hazard is that sibilants and plosives are unvoiced too, so the mask has to
tell unvoiced *smear* from unvoiced *consonant*: smear is stationary and follows the bed, a consonant
is transient and high-frequency-localised.

Two numbers decide it, both on stems already on disk:

    smear_removed_db   how far the contamination drops, relative to the stem
    consonant_kept     share of the stem's energy at consonant onsets that survives the mask

A mask that removes smear and keeps consonants is a post-pass. A mask that eats consonants is the
reason nobody ships this trick, and that is a finding too.

    PYTHONPATH= .venv/bin/python bench/voicing_mask.py --stems ~/Music/djset-mashups/ab
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import librosa
import numpy as np
import soundfile as sf

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

from djset.surgery import gate, spectral  # noqa: E402
from djset.surgery.bleed import leaked_content, voice_likeness  # noqa: E402


def _mono(x: np.ndarray) -> np.ndarray:
    x = np.asarray(x, dtype=np.float32)
    return x.mean(axis=1) if x.ndim > 1 else x


def _db(x: np.ndarray) -> float:
    return 20 * np.log10(max(float(np.sqrt(np.mean(np.asarray(x) ** 2))), 1e-12))


def _smooth(mask: np.ndarray, k: int = 3) -> np.ndarray:
    """3x3 box on the gain surface: isolated cut bins are what "watery" means."""
    pad_t, pad_f = k // 2, k // 2
    m = np.pad(mask, ((pad_f, pad_f), (pad_t, pad_t)), mode="edge")
    acc = np.zeros_like(mask)
    for i in range(k):
        for j in range(k):
            acc += m[i : i + mask.shape[0], j : j + mask.shape[1]]
    return (acc / (k * k)).astype(np.float32)


def voicing_protection(
    stem: np.ndarray, cfg: spectral.StftConfig, *, protect_hz: float = 3500.0
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Per-frame ``(protection, voiced, consonant)`` in [0, 1], aligned to the STFT frames.

    Protection is the union of two reasons not to cut: the frame is voiced (it is the voice), or
    the frame is a consonant (unvoiced, but transient or high-frequency-localised). Everything
    else is smear and may be cut wherever the bed explains it.
    """
    y = _mono(stem)
    f0, _flag, prob = librosa.pyin(
        y, fmin=60, fmax=500, sr=cfg.sample_rate, frame_length=cfg.n_fft, hop_length=cfg.hop
    )
    voiced = np.nan_to_num(prob, nan=0.0).astype(np.float32)

    S = np.abs(librosa.stft(y, n_fft=cfg.n_fft, hop_length=cfg.hop)) ** 2
    frames = min(len(voiced), S.shape[1])
    S, voiced = S[:, :frames], voiced[:frames]

    flux = np.zeros(frames, dtype=np.float32)
    flux[1:] = np.maximum(0.0, S[:, 1:] - S[:, :-1]).sum(axis=0)
    flux /= max(float(np.percentile(flux, 99)), 1e-12)
    flux = np.clip(flux, 0.0, 1.0)

    freqs = np.arange(S.shape[0]) * cfg.bin_hz
    hf = S[freqs >= protect_hz].sum(axis=0) / (S.sum(axis=0) + 1e-12)
    hf = np.clip(hf / max(float(np.percentile(hf, 95)), 1e-9), 0.0, 1.0)

    consonant = np.clip(np.maximum(flux, hf) * (1.0 - voiced), 0.0, 1.0)
    protection = np.clip(np.maximum(voiced, consonant), 0.0, 1.0).astype(np.float32)
    return protection, voiced, consonant


def comb_protection(
    stem: np.ndarray, cfg: spectral.StftConfig, *, protect_hz: float = 3500.0,
    width_bins: float = 3.0,
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Per-bin ``(protection, voiced, consonant)``: protect the harmonics, not the frame.

    Frame-level voicing is the obvious key and it fails, for a reason worth writing down: the smear
    is unvoiced *in character* but co-located in time with the voice, because the accompaniment plays
    under the sung notes. Protecting whole voiced frames therefore protects the exact frames the
    leak lives in (measured: 0.1 dB of smear removed). The key has to be spectral — a comb at the
    voice's f0 and its harmonics, so a bin is protected when it carries a harmonic and is fair game
    when it does not.
    """
    y = _mono(stem)
    f0, _flag, prob = librosa.pyin(
        y, fmin=60, fmax=500, sr=cfg.sample_rate, frame_length=cfg.n_fft, hop_length=cfg.hop
    )
    voiced = np.nan_to_num(prob, nan=0.0).astype(np.float32)
    S = np.abs(librosa.stft(y, n_fft=cfg.n_fft, hop_length=cfg.hop)) ** 2
    frames = min(len(voiced), S.shape[1])
    S, voiced, f0 = S[:, :frames], voiced[:frames], f0[:frames]

    freqs = np.arange(S.shape[0]) * cfg.bin_hz
    comb = np.zeros_like(S)
    for t in range(frames):
        if not np.isfinite(f0[t]) or voiced[t] <= 0.5:
            continue
        h = float(f0[t])
        k = 1
        while h * k < protect_hz:
            centre = h * k
            width = max(width_bins * cfg.bin_hz, 0.02 * centre)
            comb[:, t] = np.maximum(comb[:, t], np.exp(-0.5 * ((freqs - centre) / width) ** 2))
            k += 1
    comb *= voiced[None, :]

    flux = np.zeros(frames, dtype=np.float32)
    flux[1:] = np.maximum(0.0, S[:, 1:] - S[:, :-1]).sum(axis=0)
    flux /= max(float(np.percentile(flux, 99)), 1e-12)
    hf = S[freqs >= protect_hz].sum(axis=0) / (S.sum(axis=0) + 1e-12)
    hf = np.clip(hf / max(float(np.percentile(hf, 95)), 1e-9), 0.0, 1.0)
    consonant = np.clip(np.maximum(np.clip(flux, 0, 1), hf) * (1.0 - voiced), 0.0, 1.0)

    protection = np.clip(np.maximum(comb, consonant[None, :]), 0.0, 1.0).astype(np.float32)
    return protection, voiced, consonant


def apply_mask(
    stem: np.ndarray, bed: np.ndarray, cfg: spectral.StftConfig, *, depth: float = 0.9,
    floor_db: float = -30.0, protect_hz: float = 3500.0, mode: str = "comb",
) -> tuple[np.ndarray, dict]:
    """Gate where the bed dominates, refuse where the voice owns the content.

    ``mode`` exists because the three variants are the experiment: ``gate`` is the existing surgery
    gate alone (the control), ``frame`` protects whole voiced frames, ``comb`` protects harmonics.
    """
    gc = gate.GateConfig(stft=cfg, depth=depth, floor_db=floor_db)
    keep, _dom, _gc = gate.build_gain(stem, bed, gc)
    keep = np.asarray(keep)
    if keep.ndim == 3:
        keep = keep[:, :, 0]
    if mode == "gate":
        protection, voiced, consonant = np.zeros(keep.shape[1], dtype=np.float32), np.zeros(keep.shape[1], dtype=np.float32), np.zeros(keep.shape[1], dtype=np.float32)
    elif mode == "frame":
        protection, voiced, consonant = voicing_protection(stem, cfg, protect_hz=protect_hz)
    elif mode in ("comb", "coherence", "share"):
        protection, voiced, consonant = comb_protection(stem, cfg, protect_hz=protect_hz)
    else:
        raise SystemExit(f"unknown mode {mode!r}")
    frames = min(keep.shape[1], protection.shape[1] if protection.ndim == 2 else len(protection))
    keep = keep[:, :frames]
    protection = protection[:, :frames] if protection.ndim == 2 else protection[:frames]

    prot = protection if protection.ndim == 2 else protection[None, :]
    y = _mono(stem)
    S = librosa.stft(y, n_fft=cfg.n_fft, hop_length=cfg.hop)

    if mode == "share":
        # No comb at all: a consonant is not a copy of the bed, so the share test protects it for
        # free. This is the variant where the mask's own selectivity is the only protection, and it
        # is the honest test of whether "unvoiced and bed-shaped" is enough on its own.
        B = librosa.stft(_mono(bed), n_fft=cfg.n_fft, hop_length=cfg.hop)
        f = min(S.shape[1], B.shape[1])
        S, B = S[:, :f], B[:, :f]
        transfer = (S * np.conj(B)).mean(axis=1) / ((np.abs(B) ** 2).mean(axis=1) + 1e-12)
        share = np.clip(np.abs(transfer[:, None] * B) / (np.abs(S) + 1e-12), 0.0, 1.0)
        lo, hi = 0.55, 0.85
        x = np.clip((share - lo) / (hi - lo), 0.0, 1.0)
        weight = x * x * (3 - 2 * x)
        floor = 10 ** (floor_db / 20.0)
        mask = _smooth(1.0 - (1.0 - floor) * weight)
        out = librosa.istft(mask * S, hop_length=cfg.hop, length=len(y)).astype(np.float32)
        return out, {
            "voiced_frames": float((voiced > 0.5).mean()),
            "consonant_frames": float((consonant > 0.5).mean()),
            "mean_mask": float(mask.mean()),
            "cut_frames": float((mask.mean(axis=0) < 0.9).mean()),
            "mean_share": float(share.mean()),
        }

    if mode == "coherence":
        # The gate asks "who is louder here", and the smear is by definition quieter than the voice,
        # so the gate protects exactly the bins we need to touch. Ask a different question instead:
        # what share of this bin is a *copy of the bed*, regardless of level? That is the same
        # per-bin transfer function `bleed.leaked_content` resynthesises, used as a mask.
        B = librosa.stft(_mono(bed), n_fft=cfg.n_fft, hop_length=cfg.hop)
        f = min(S.shape[1], B.shape[1])
        S, B = S[:, :f], B[:, :f]
        transfer = (S * np.conj(B)).mean(axis=1) / ((np.abs(B) ** 2).mean(axis=1) + 1e-12)
        share = np.abs(transfer[:, None] * B) / (np.abs(S) + 1e-12)
        share = np.clip(share, 0.0, 1.0)
        prot = prot[:, :f]
        floor = 10 ** (floor_db / 20.0)
        mask = 1.0 - (1.0 - floor) * share * (1.0 - prot)
        mask = _smooth(mask)
        out = librosa.istft(mask * S, hop_length=cfg.hop, length=len(y)).astype(np.float32)
        return out, {
            "voiced_frames": float((voiced > 0.5).mean()),
            "consonant_frames": float((consonant > 0.5).mean()),
            "mean_mask": float(mask.mean()),
            "cut_frames": float((mask.mean(axis=0) < 0.9).mean()),
            "mean_share": float(share.mean()),
        }

    # Compose: the gate decides *where* the bed dominates; voicing decides whether cutting there is
    # safe. Both factors are 0..1, so the product is a gain in [floor, 1] with no branch anywhere.
    f = min(mask_frames := keep.shape[1], S.shape[1])
    keep, prot = keep[:, :f], prot[:, :f]
    mask = 1.0 - (1.0 - keep) * (1.0 - prot)
    out = librosa.istft(mask * S, hop_length=cfg.hop, length=len(y)).astype(np.float32)
    return out, {
        "voiced_frames": float((voiced > 0.5).mean()),
        "consonant_frames": float((consonant > 0.5).mean()),
        "mean_mask": float(mask.mean()),
        "cut_frames": float((mask.mean(axis=0) < 0.9).mean()),
    }


def evaluate(stem: np.ndarray, mix: np.ndarray, cfg: spectral.StftConfig, **kw) -> dict:
    n = min(len(stem), len(mix))
    s, m = stem[:n], mix[:n]
    bed = m - s
    out, info = apply_mask(s, bed, cfg, **kw)

    before = _db(leaked_content(bed, s, cfg=cfg))
    after = _db(leaked_content(bed, out, cfg=cfg))
    stem_before, stem_after = _db(_mono(s)), _db(_mono(out))
    rel_before = before - stem_before
    rel_after = after - stem_after

    # The classification is a property of the input, so it is computed the same way for every mode:
    # the retention numbers must compare like with like.
    _, voiced, consonant = comb_protection(s, cfg)
    S = np.abs(librosa.stft(_mono(s), n_fft=cfg.n_fft, hop_length=cfg.hop)) ** 2
    O = np.abs(librosa.stft(out, n_fft=cfg.n_fft, hop_length=cfg.hop)) ** 2
    frames = min(S.shape[1], len(voiced))
    S, O, voiced, consonant = S[:, :frames], O[:, :frames], voiced[:frames], consonant[:frames]

    def kept(sel: np.ndarray) -> float:
        if not sel.any():
            return float("nan")
        return float(O[:, sel].sum() / max(S[:, sel].sum(), 1e-20))

    return {
        **info,
        "contam_before_db": round(rel_before, 1),
        "contam_after_db": round(rel_after, 1),
        "smear_removed_db": round(before - after, 1),
        "stem_cost_db": round(stem_before - stem_after, 1),
        "leak_before_dbfs": round(before, 1),
        "leak_after_dbfs": round(after, 1),
        "voiced_kept": round(kept(voiced > 0.5), 3),
        "consonant_kept": round(kept((consonant > 0.5) & (voiced <= 0.5)), 3),
        "unvoiced_kept": round(kept((voiced <= 0.5) & (consonant <= 0.5)), 3),
        "stem_voiced_before": round(voice_likeness(_mono(s), cfg.sample_rate).voiced_share, 3),
        "stem_voiced_after": round(voice_likeness(out, cfg.sample_rate).voiced_share, 3),
        "_audio": out,
    }


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--stems", type=Path, default=Path.home() / "Music/djset-mashups/ab")
    ap.add_argument("--mix", type=Path, default=Path(
        "/Users/chriscoon/.hermes/profiles/music/cache/scratch/wyclef-mix.wav"))
    ap.add_argument("--out-dir", type=Path, default=None, help="write masked stems here to listen")
    ap.add_argument("--depth", type=float, default=0.9)
    ap.add_argument("--floor-db", type=float, default=-30.0)
    ap.add_argument("--protect-hz", type=float, default=3500.0)
    ap.add_argument("--mode", default="comb", choices=["gate", "frame", "comb", "coherence", "share"])
    args = ap.parse_args()

    report = json.loads((args.stems / "Wish You Were Here [vocal A-B].json").read_text())
    mix, _sr = sf.read(str(args.mix), dtype="float32", always_2d=True)
    cfg = spectral.StftConfig()

    rows = {}
    for tag, row in report["files"].items():
        audio, _ = sf.read(row["wav"], dtype="float32", always_2d=True)
        stem = audio * np.float32(10.0 ** (-row["gain_db"] / 20.0))
        res = evaluate(stem, mix, cfg, depth=args.depth, floor_db=args.floor_db,
                       protect_hz=args.protect_hz, mode=args.mode)
        out = res.pop("_audio")
        rows[tag] = res
        if args.out_dir:
            args.out_dir.mkdir(parents=True, exist_ok=True)
            dst = args.out_dir / f"{tag} {args.mode} masked.wav"
            sf.write(str(dst), np.stack([out, out], axis=1), cfg.sample_rate, subtype="FLOAT")
            print(f"wrote {dst}")

    print(json.dumps(rows, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
