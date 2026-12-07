"""One decoder, used by ingest, analysis and render.

There were two: analysis fell back through audioread to ffmpeg, and the renderer called
libsndfile directly. That worked until a real `.m4a` reached the renderer, where libsndfile
raises `Format not recognised` — and `.m4a` is what most of a real library is. Two decoders
also means two answers: the same file can decode in one path and not the other, which is
exactly the kind of split that makes a preview disagree with a render.
"""

from __future__ import annotations

import math
from pathlib import Path

import numpy as np

from djset.errors import DecodeError


def decode_audio(
    path: str | Path,
    sr: int,
    channels: int = 2,
    duration_s: float | None = None,
    track_id: str | None = None,
) -> np.ndarray:
    """Decode `path` to float32 `(n, channels)` at `sr`.

    Tries libsndfile, then audioread, then ffmpeg. ffmpeg is the last resort rather than the
    first because it is a subprocess, but it is the only one that reads AAC/`.m4a`.
    """
    path = Path(path)
    data, file_sr = _read(path, channels, sr, duration_s, track_id)

    if data.shape[1] != channels:
        data = _fit_channels(data, channels)

    if file_sr != sr and data.shape[0] > 0:
        from scipy.signal import resample_poly

        g = math.gcd(int(file_sr), int(sr))
        data = resample_poly(data, sr // g, file_sr // g, axis=0)

    return np.clip(np.asarray(data, dtype=np.float32), -1.0, 1.0)


def readable_path(path: str | Path, sr: int = 22050, channels: int = 1) -> tuple[str, str | None]:
    """A path a libsndfile-based third-party model can open, plus a temp file to delete.

    beat_this and lv_chordia both take a *path* and open it themselves. Neither can read
    `.m4a`, so a file that ingests and decodes perfectly makes those models throw — and the
    analysers then fall back to a different tier that returns a different answer (measured:
    B minor from the chord model on WAV, B major from the chroma profile on the same audio as
    m4a). Decoding to a temp WAV keeps the model on the audio.
    """
    import soundfile as sf

    p = str(path)
    try:
        sf.info(p)
        return p, None
    except Exception:
        pass

    import tempfile

    y = decode_audio(p, sr, channels=channels)
    handle = tempfile.NamedTemporaryFile(suffix=".wav", delete=False)
    handle.close()
    sf.write(handle.name, y, sr, subtype="PCM_16")
    return handle.name, handle.name


def _fit_channels(data: np.ndarray, channels: int) -> np.ndarray:
    if data.shape[1] == 1:
        return np.repeat(data, channels, axis=1)
    if channels == 1:
        # A mono downmix is an average, not "take the left channel": dropping a channel
        # throws away half the music and makes analysis disagree with what is heard.
        return data.mean(axis=1, keepdims=True, dtype=np.float32)
    if data.shape[1] > channels:
        return data[:, :channels]
    # Fewer channels than asked for: repeat the last one rather than fail. A mono file
    # rendered as stereo is the same signal in both ears, which is what a DJ would hear.
    pad = np.repeat(data[:, -1:], channels - data.shape[1], axis=1)
    return np.concatenate([data, pad], axis=1)


def _read(
    path: Path, channels: int, sr: int, duration_s: float | None, track_id: str | None
) -> tuple[np.ndarray, int]:
    import soundfile as sf

    try:
        data, file_sr = sf.read(str(path), dtype="float32", always_2d=True)
        return data, int(file_sr)
    except sf.LibsndfileError as sf_exc:
        first_error: Exception = sf_exc
    except Exception as exc:  # a 0-byte or truncated file, not a format problem
        raise DecodeError(f"Failed to decode {path}: {exc}", track_id=track_id) from exc

    try:
        import audioread

        with audioread.audio_open(str(path)) as af:
            file_sr = af.samplerate
            n_ch = af.channels
            chunks = [np.frombuffer(buf, dtype=np.int16) for buf in af]
        if not chunks:
            return np.zeros((0, n_ch), dtype=np.float32), int(file_sr)
        pcm = np.concatenate(chunks).astype(np.float32) / 32768.0
        return pcm.reshape(-1, n_ch), int(file_sr)
    except Exception as ar_exc:
        try:
            return _read_ffmpeg(path, channels, sr, track_id)
        except Exception as ff_exc:
            raise DecodeError(
                f"Failed to decode {path}: libsndfile, audioread and ffmpeg all failed "
                f"({first_error}; {ar_exc}; {ff_exc})",
                track_id=track_id,
            ) from ff_exc


def _probe_sr(path: Path) -> int:
    """The file's own sample rate, or 0 if ffprobe is not installed."""
    import shutil
    import subprocess

    probe = shutil.which("ffprobe")
    if not probe:
        return 0
    p = subprocess.run(
        [probe, "-v", "error", "-select_streams", "a:0", "-show_entries",
         "stream=sample_rate", "-of", "default=nw=1:nk=1", str(path)],
        capture_output=True, check=False, text=True,
    )
    return int(p.stdout.strip()) if p.returncode == 0 and p.stdout.strip().isdigit() else 0


def _read_ffmpeg(
    path: Path, channels: int, sr: int, track_id: str | None
) -> tuple[np.ndarray, int]:
    """Decode through ffmpeg at the file's native rate where it can be discovered.

    Asking ffmpeg to do the rate conversion too would mean two resamplers in the pipeline with
    different filters depending on the container. One resampler (resample_poly) sees every file.
    """
    import shutil
    import subprocess

    exe = shutil.which("ffmpeg") or "/opt/homebrew/bin/ffmpeg"
    if not Path(exe).exists():
        raise DecodeError(f"no ffmpeg binary found to decode {path}", track_id=track_id)
    native = _probe_sr(path) or sr
    proc = subprocess.run(
        [exe, "-v", "error", "-nostdin", "-i", str(path),
         "-ac", str(channels), "-ar", str(native), "-f", "f32le", "-"],
        capture_output=True,
        check=False,
    )
    if proc.returncode != 0 or not proc.stdout:
        detail = proc.stderr.decode("utf-8", "replace").strip()[:300]
        raise DecodeError(f"ffmpeg could not decode {path}: {detail}", track_id=track_id)
    flat = np.frombuffer(proc.stdout, dtype="<f4").astype(np.float32)
    return flat.reshape(-1, channels), native
