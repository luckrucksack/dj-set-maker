from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import TYPE_CHECKING, Any

from .errors import AudioTooLong, DecodeError

if TYPE_CHECKING:
    import numpy as np

    from .config import Config

_MAX_AUDIO_BYTES = 1_500_000_000


class Provenance(str, Enum):
    MEASURED = "measured"  # a model or DSP routine computed this value from the audio
    LOOKUP = "lookup"      # came from an external database or existing file tag
    INFERRED = "inferred"  # derived by our own arithmetic from other attributes


@dataclass(slots=True)
class Track:
    """A recording together with one of its assets.

    `track_id` is retained as the name callers already use; it is the **recording** id.
    `asset_id` is the file that currently carries it.
    """

    track_id: str
    path: Path
    content_hash: str | None = None
    format: str | None = None
    duration_s: float | None = None
    sample_rate: int | None = None
    channels: int | None = None
    bitrate_kbps: int | None = None
    size_bytes: int | None = None
    mtime_ns: int | None = None
    added_at: str = ""
    updated_at: str = ""
    asset_id: str | None = None

    @property
    def recording_id(self) -> str:
        """The recording this file carries. The durable identity; the file is incidental."""
        return self.track_id


@dataclass(slots=True)
class Attribute:
    name: str
    value: Any
    provenance: Provenance
    source: str  # "<analyzer>:<version>[:<strategy>]"
    confidence: float | None = None
    run_id: str | None = None
    # Measurement and verification are different axes (SPEC §3.3): what produced the
    # value, and what independently confirmed it. Neither is implied by the other.
    analyzer: str | None = None
    analyzer_version: str | None = None
    input_fingerprint: str | None = None
    verification_status: str = "unverified"
    scope: str = "recording"
    scope_start_ms: int | None = None
    scope_end_ms: int | None = None


@dataclass(slots=True)
class AnalysisContext:
    track: Track
    audio_path: Path
    cfg: Config
    upstream: dict[str, dict] = field(default_factory=dict)
    _cache: dict[tuple[int, bool], tuple[np.ndarray, int]] = field(default_factory=dict)

    def _check_duration_limit(self, duration_s: float | None, sr: int) -> None:
        if duration_s is not None and duration_s * sr * 4 > _MAX_AUDIO_BYTES:
            raise AudioTooLong(
                f"Audio duration {duration_s:.2f}s at {sr} Hz exceeds memory limit",
                track_id=self.track.track_id,
            )

    def _decode_ffmpeg(self, sr: int, cause: Exception | None = None) -> np.ndarray:
        """Decode any ffmpeg-readable container to mono float32 at `sr`.

        Used when libsndfile and audioread both fail, which is the normal case for AAC/.m4a.
        """
        import os
        import shutil
        import subprocess

        import numpy as np

        exe = shutil.which("ffmpeg") or "/opt/homebrew/bin/ffmpeg"
        if not os.path.exists(exe):
            raise DecodeError(
                f"Failed to decode {self.audio_path}: libsndfile and audioread both failed "
                f"and no ffmpeg binary was found",
                track_id=self.track.track_id,
            ) from cause
        proc = subprocess.run(
            [exe, "-v", "error", "-nostdin", "-i", str(self.audio_path),
             "-ac", "1", "-ar", str(sr), "-f", "f32le", "-"],
            capture_output=True,
            check=False,
        )
        if proc.returncode != 0 or not proc.stdout:
            detail = proc.stderr.decode("utf-8", "replace").strip()[:200]
            raise DecodeError(
                f"ffmpeg could not decode {self.audio_path}: {detail}",
                track_id=self.track.track_id,
            ) from cause
        return np.frombuffer(proc.stdout, dtype="<f4").astype(np.float32)

    def load(self, sr: int = 22050, mono: bool = True) -> tuple[np.ndarray, int]:
        """Decode, optionally downmix/resample, cache, and return float32 audio in [-1, 1]."""
        cache_key = (sr, mono)
        if cache_key in self._cache:
            return self._cache[cache_key]

        self._check_duration_limit(self.track.duration_s, sr)

        import librosa
        import numpy as np
        import soundfile as sf

        path_str = str(self.audio_path)

        try:
            if self.track.duration_s is None:
                info = sf.info(path_str)
                self._check_duration_limit(info.duration, sr)
            data, file_sr = sf.read(path_str, dtype="float32", always_2d=True)
        except sf.LibsndfileError as sf_exc:
            try:
                import audioread

                with audioread.audio_open(path_str) as af:
                    self._check_duration_limit(getattr(af, "duration", None), sr)
                    file_sr = af.samplerate
                    channels = af.channels
                    chunks = [np.frombuffer(buf, dtype=np.int16) for buf in af]
                if not chunks:
                    data = np.zeros((0, channels), dtype=np.float32)
                else:
                    pcm = np.concatenate(chunks)
                    data = (pcm.astype(np.float32) / 32768.0).reshape(-1, channels)
            except AudioTooLong:
                raise
            except Exception as ar_exc:
                # Last resort: shell out to ffmpeg. libsndfile cannot read AAC/m4a, and
                # audioread is optional; ffmpeg is the one decoder present on every target.
                y = self._decode_ffmpeg(sr, cause=ar_exc)
                file_sr = sr
                data = y.reshape(-1, 1)
        except AudioTooLong:
            raise
        except Exception as exc:
            raise DecodeError(
                f"Failed to decode {self.audio_path}: {exc}",
                track_id=self.track.track_id,
            ) from exc

        if mono:
            y = data.mean(axis=1, dtype=np.float32) if data.shape[1] > 1 else data[:, 0]
        else:
            y = data.T

        if y.shape[-1] > 0 and file_sr != sr:
            y = librosa.resample(y, orig_sr=file_sr, target_sr=sr, res_type="soxr_hq")

        y = np.clip(np.asarray(y, dtype=np.float32), -1.0, 1.0)
        result = (y, sr)
        self._cache[cache_key] = result
        return result


@dataclass(slots=True)
class RunRecord:
    run_id: str
    track_id: str
    analyzer: str
    analyzer_version: str
    params_hash: str
    params_json: str
    status: str
    error_code: str | None = None
    error_message: str | None = None
    started_at: str = ""
    finished_at: str | None = None
    duration_ms: int | None = None
    output_json: str | None = None


@dataclass(slots=True)
class CueRecord:
    idx: int
    pos_s: float
    bar: int | None
    label: str
    kind: str
    confidence: float | None = None
