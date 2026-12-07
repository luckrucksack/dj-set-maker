from __future__ import annotations

from collections import Counter
from collections.abc import Mapping, Sequence
from typing import Any

import librosa
import numpy as np

from djset.analyze.base import Analyzer, Availability, inferred, measured
from djset.camelot import camelot
from djset.config import Config
from djset.errors import DecodeError
from djset.types import AnalysisContext, Attribute, Provenance

_MAJOR_NAMES = ("C", "Db", "D", "Eb", "E", "F", "F#", "G", "Ab", "A", "Bb", "B")
_MINOR_NAMES = ("C", "C#", "D", "Eb", "E", "F", "F#", "G", "G#", "A", "Bb", "B")

_MAJOR_SCALE = frozenset((0, 2, 4, 5, 7, 9, 11))
_MINOR_SCALE = frozenset((0, 2, 3, 5, 7, 8, 10))

# Expected triad-family quality sets for functional scoring in Tier A.
_MAJOR_QUALITIES = frozenset(("maj", "maj7", "maj6", "maj9", "dom7"))
_MINOR_QUALITIES = frozenset(("min", "min7", "min6", "min9", "minmaj7"))

_KK_MAJOR = np.array(
    [6.35, 2.23, 3.48, 2.33, 4.38, 4.09, 2.52, 5.19, 2.39, 3.66, 2.29, 2.88],
    dtype=np.float64,
)
_KK_MINOR = np.array(
    [6.33, 2.68, 3.52, 5.38, 2.60, 3.53, 2.54, 4.75, 3.98, 2.69, 3.34, 3.17],
    dtype=np.float64,
)
_FARALDO_MAJOR = np.array(
    [5.0, 0.61, 2.61, 0.99, 3.49, 1.72, 3.15, 3.33, 1.68, 2.97, 1.71, 2.57],
    dtype=np.float64,
)
_FARALDO_MINOR = np.array(
    [5.28, 2.51, 3.08, 4.84, 1.74, 3.13, 2.81, 4.34, 3.37, 2.83, 3.28, 3.33],
    dtype=np.float64,
)

_CHROMA_PROFILES: tuple[tuple[str, str, np.ndarray], ...] = (
    ("krumhansl", "major", _KK_MAJOR),
    ("krumhansl", "minor", _KK_MINOR),
    ("faraldo", "major", _FARALDO_MAJOR),
    ("faraldo", "minor", _FARALDO_MINOR),
)

_MAJOR_ROMAN_ROOTS = (
    "I",
    "bII",
    "II",
    "bIII",
    "III",
    "IV",
    "#IV",
    "V",
    "bVI",
    "VI",
    "bVII",
    "VII",
)
_MINOR_ROMAN_ROOTS = (
    "i",
    "bii",
    "ii",
    "iii",
    "#iii",
    "iv",
    "#iv",
    "v",
    "vi",
    "#vi",
    "vii",
    "#vii",
)


def _key_name(tonic_pc: int, mode: str) -> str:
    names = _MAJOR_NAMES if mode == "major" else _MINOR_NAMES
    return f"{names[tonic_pc]} {mode}"


def _unwrap_upstream(section: Any, attr_name: str) -> Any:
    if not isinstance(section, Mapping) or attr_name not in section:
        return None
    val = section[attr_name]
    if isinstance(val, Attribute):
        return val.value
    return val


def _bar_duration_s(beat_grid: Any) -> float:
    if isinstance(beat_grid, Mapping):
        bpm = float(beat_grid.get("bpm") or 0.0)
        beats_per_bar = int(beat_grid.get("beats_per_bar") or 4)
        if bpm > 0.0 and beats_per_bar > 0:
            return beats_per_bar * 60.0 / bpm
    return 2.0


def _matches_expected_function(
    root_pc: int,
    quality: str,
    tonic_pc: int,
    mode: str,
) -> bool:
    interval = (root_pc - tonic_pc) % 12
    if mode == "major":
        if interval in (0, 5, 7):
            return quality in _MAJOR_QUALITIES
        if interval in (2, 4, 9):
            return quality in _MINOR_QUALITIES
        return False

    if interval in (0, 5):
        return quality in _MINOR_QUALITIES
    if interval == 7:
        # Accept both natural-minor v and harmonic-minor V in minor keys.
        return quality in (_MINOR_QUALITIES | _MAJOR_QUALITIES)
    if interval in (3, 8, 10):
        return quality in _MAJOR_QUALITIES
    return False


def _score_chord_profile(
    valid_chords: list[Mapping[str, Any]],
    bar_dur_s: float,
    *,
    tonic_bonus: float,
    last_bonus: float,
) -> dict[str, Any]:
    first_root = int(valid_chords[0]["root_pc"])
    last_root = int(valid_chords[-1]["root_pc"])

    candidates: list[dict[str, Any]] = []
    for tonic_pc in range(12):
        for mode in ("major", "minor"):
            intervals = _MAJOR_SCALE if mode == "major" else _MINOR_SCALE
            scale = {(tonic_pc + step) % 12 for step in intervals}
            score = 0.0
            for chord in valid_chords:
                root_pc = int(chord["root_pc"])
                quality = str(chord.get("quality", "other"))
                dur_bars = max(0.0, float(chord["end"]) - float(chord["start"])) / bar_dur_s

                w = 1.0 if root_pc in scale else -1.0
                if root_pc == tonic_pc:
                    w += 0.6
                if _matches_expected_function(root_pc, quality, tonic_pc, mode):
                    w += 0.3
                if quality == "other":
                    w -= 0.5
                score += dur_bars * w

            if first_root == tonic_pc:
                score += tonic_bonus
            if last_root == tonic_pc:
                score += last_bonus

            candidates.append(
                {
                    "tonic_pc": tonic_pc,
                    "mode": mode,
                    "name": _key_name(tonic_pc, mode),
                    "score": float(score),
                }
            )

    # Sort descending by score; break ties by major before minor, then tonic_pc.
    candidates.sort(
        key=lambda c: (-c["score"], 0 if c["mode"] == "major" else 1, c["tonic_pc"])
    )
    best = candidates[0]
    second = candidates[1]
    score_1 = best["score"]
    score_2 = second["score"]
    raw_conf = 1.0 - (score_1 - score_2) / max(1e-6, score_1)
    confidence = float(np.clip(raw_conf, 0.0, 1.0))

    return {
        "tonic_pc": best["tonic_pc"],
        "mode": best["mode"],
        "name": best["name"],
        "score": round(score_1, 6),
        "confidence": round(confidence, 6),
    }


def _pearsonr(x: np.ndarray, y: np.ndarray) -> float:
    x_c = x - np.mean(x)
    y_c = y - np.mean(y)
    denom = float(np.linalg.norm(x_c) * np.linalg.norm(y_c))
    if denom <= 0.0:
        return 0.0
    return float(np.dot(x_c, y_c) / denom)


def _score_chroma_profile(
    ctx: AnalysisContext,
    beat_grid: Any,
    analyzer_name: str,
) -> dict[str, Any]:
    try:
        y, sr = ctx.load(sr=22050, mono=True)
    except DecodeError as exc:
        raise DecodeError(
            exc.message,
            track_id=ctx.track.track_id,
            analyzer=analyzer_name,
        ) from exc

    if y.size == 0:
        raise DecodeError(
            "audio is empty",
            track_id=ctx.track.track_id,
            analyzer=analyzer_name,
        )

    chroma = librosa.feature.chroma_cqt(y=y, sr=sr, hop_length=512)
    if chroma.shape[1] == 0:
        raise DecodeError(
            "empty chroma",
            track_id=ctx.track.track_id,
            analyzer=analyzer_name,
        )

    beats = beat_grid.get("beats") if isinstance(beat_grid, Mapping) else None
    if isinstance(beats, Sequence) and len(beats) > 0:
        beat_frames = librosa.time_to_frames(
            np.asarray(beats, dtype=np.float64),
            sr=sr,
            hop_length=512,
        )
        sync_chroma = librosa.util.sync(chroma, beat_frames, aggregate=np.mean)
        vec = np.mean(sync_chroma, axis=1)
    else:
        vec = np.mean(chroma, axis=1)

    best_key: tuple[float, int, int, int] | None = None
    best_result: dict[str, Any] | None = None

    for family, mode, profile in _CHROMA_PROFILES:
        mode_rank = 0 if mode == "major" else 1
        fam_rank = 0 if family == "krumhansl" else 1
        for tonic_pc in range(12):
            corr = _pearsonr(vec, np.roll(profile, tonic_pc))
            rank_key = (-corr, mode_rank, tonic_pc, fam_rank)
            if best_key is None or rank_key < best_key:
                best_key = rank_key
                best_result = {
                    "tonic_pc": tonic_pc,
                    "mode": mode,
                    "name": _key_name(tonic_pc, mode),
                    "correlation": round(float(corr), 6),
                    "family": family,
                }

    assert best_result is not None
    return best_result


def _chord_to_roman(root_pc: int, quality: str, tonic_pc: int, mode: str) -> str:
    interval = (root_pc - tonic_pc) % 12
    base_lower = _MINOR_ROMAN_ROOTS[interval]
    base_upper = base_lower.upper() if mode == "minor" else _MAJOR_ROMAN_ROOTS[interval]
    if mode == "minor" and base_upper.startswith("B"):
        base_upper = "b" + base_upper[1:]
    if mode == "major" and base_lower.startswith("B"):
        base_lower = "b" + base_lower[1:]

    if quality == "maj":
        return base_upper
    if quality == "min":
        return base_lower
    if quality == "dim":
        return f"{base_lower}°"
    if quality == "hdim7":
        return f"{base_lower}ø7"
    if quality == "aug":
        return f"{base_upper}+"
    if quality == "dom7":
        return f"{base_upper}7"
    if quality == "maj7":
        return f"{base_upper}maj7"
    if quality == "min7":
        return f"{base_lower}7"
    if quality == "minmaj7":
        return f"{base_lower}maj7"
    if quality == "maj6":
        return f"{base_upper}6"
    if quality == "min6":
        return f"{base_lower}6"
    if quality == "maj9":
        return f"{base_upper}maj9"
    if quality == "min9":
        return f"{base_lower}9"
    if quality in ("sus2", "sus4", "9", "11", "13"):
        return f"{base_upper}{quality}"
    return base_upper


def _primary_progression(
    valid_chords: list[Mapping[str, Any]],
    tonic_pc: int,
    mode: str,
) -> str | None:
    if len(valid_chords) < 4:
        return None
    numerals = [
        _chord_to_roman(int(c["root_pc"]), str(c.get("quality", "other")), tonic_pc, mode)
        for c in valid_chords
    ]
    windows = [tuple(numerals[i : i + 4]) for i in range(len(numerals) - 3)]
    most_common, _ = Counter(windows).most_common(1)[0]
    return "-".join(most_common)


def _try_skey(ctx: AnalysisContext) -> dict[str, Any] | None:
    """Optionally run S-KEY only when models.py reports it ACCEPTED and weights exist."""
    try:
        from djset.analyze import models as model_registry
    except ImportError:
        return None

    skey_path = ctx.cfg.models_dir / "skey.pt"
    if not skey_path.is_file():
        return None

    is_accepted = getattr(model_registry, "is_accepted", None) or getattr(
        model_registry, "is_model_accepted", None
    )
    if callable(is_accepted):
        try:
            accepted = bool(is_accepted("skey", ctx.cfg))
        except TypeError:
            accepted = bool(is_accepted("skey"))
    else:
        accepted = False

    if not accepted:
        return None

    try:
        import skey  # type: ignore[import-not-found]
    except ImportError:
        return None

    detect_fn = getattr(skey, "detect_key", None)
    if not callable(detect_fn):
        return None

    res = detect_fn(str(ctx.audio_path.resolve()), checkpoint_path=str(skey_path))
    if not isinstance(res, Mapping):
        return None
    tonic_pc = int(res["tonic_pc"])
    mode = str(res["mode"])
    return {
        "tonic_pc": tonic_pc,
        "mode": mode,
        "name": _key_name(tonic_pc, mode),
        "confidence": float(res["confidence"]),
    }


class KeyAnalyzer(Analyzer):
    """Estimate musical key, Camelot code, and primary chord progression."""

    name = "key"
    version = "1.0.0"
    requires = ()
    prefers = ("chords",)
    attrs = ("key", "camelot", "key_confidence", "primary_progression")
    params = {"strategy": "chord_profile", "tonic_bonus": 1.5, "last_bonus": 1.0}

    def availability(self, cfg: Config) -> Availability:
        return Availability(True)

    def run(self, ctx: AnalysisContext) -> dict[str, Attribute]:
        _y, _sr = ctx.load(sr=22050, mono=True)
        _rms = float(np.sqrt(np.mean(np.square(np.asarray(_y, dtype=np.float64))))) if len(_y) else 0.0
        if _rms < 1e-4:
            # A near-silent file has no key. Returning one would be a fabricated measurement.
            raise DecodeError("audio is silent: key detection undefined")

        beat_grid = _unwrap_upstream(ctx.upstream.get("tempo"), "beat_grid")
        raw_chords = _unwrap_upstream(ctx.upstream.get("chords"), "chords")

        valid_chords: list[Mapping[str, Any]] = []
        if isinstance(raw_chords, Sequence) and not isinstance(raw_chords, (str, bytes)):
            valid_chords = [
                c
                for c in raw_chords
                if isinstance(c, Mapping) and c.get("root_pc") is not None
            ]

        tier_a: dict[str, Any] | None = None
        if len(valid_chords) >= 2:
            tier_a = _score_chord_profile(
                valid_chords,
                _bar_duration_s(beat_grid),
                tonic_bonus=float(self.params["tonic_bonus"]),
                last_bonus=float(self.params["last_bonus"]),
            )

        tier_b = _score_chroma_profile(ctx, beat_grid, self.name)
        skey_res = _try_skey(ctx)

        if skey_res is not None:
            tonic_pc = int(skey_res["tonic_pc"])
            mode = str(skey_res["mode"])
            confidence = float(skey_res["confidence"])
            source = f"{self.name}:{self.version}:skey"
            use_measured = True
        elif tier_a is not None:
            tonic_pc = int(tier_a["tonic_pc"])
            mode = str(tier_a["mode"])
            agree = (tonic_pc, mode) == (int(tier_b["tonic_pc"]), str(tier_b["mode"]))
            confidence = 0.8 if agree else 0.45
            source = f"{self.name}:{self.version}:chord_profile"
            use_measured = False
        else:
            tonic_pc = int(tier_b["tonic_pc"])
            mode = str(tier_b["mode"])
            confidence = 0.5
            source = f"{self.name}:{self.version}:chroma_profile"
            use_measured = False

        key_val = {
            "tonic_pc": tonic_pc,
            "mode": mode,
            "name": _key_name(tonic_pc, mode),
        }

        make_attr = measured if use_measured else inferred
        base_source = f"{self.name}:{self.version}"

        result: dict[str, Any] = {
            "key": make_attr("key", key_val, source, confidence=confidence),
            "camelot": inferred("camelot", camelot(tonic_pc, mode), base_source),
            "key_confidence": make_attr(
                "key_confidence", confidence, source, confidence=confidence
            ),
        }

        progression = _primary_progression(valid_chords, tonic_pc, mode)
        if progression is not None:
            result["primary_progression"] = inferred(
                "primary_progression", progression, base_source
            )

        result["__diagnostics__"] = {
            "chord_profile": tier_a,
            "chroma_profile": tier_b,
        }
        return result
