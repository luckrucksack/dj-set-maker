from __future__ import annotations

from dataclasses import dataclass
import hashlib
from pathlib import Path
from typing import Any

from djset.errors import DecodeError

SUPPORTED_EXTS: frozenset[str] = frozenset(
    {".mp3", ".ogg", ".opus", ".flac", ".wav", ".m4a", ".aiff", ".aif"}
)

_CHUNK_SIZE = 1024 * 1024  # 1 MiB


@dataclass(slots=True)
class ProbeResult:
    format: str | None
    duration_s: float | None
    sample_rate: int | None
    channels: int | None
    bitrate_kbps: int | None
    size_bytes: int
    mtime_ns: int
    content_hash: str
    title: str | None
    artist: str | None


def content_hash(path: Path) -> str:
    """Return the SHA-256 hex digest of a file streamed in 1 MiB chunks."""
    h = hashlib.sha256()
    with Path(path).open("rb") as f:
        while chunk := f.read(_CHUNK_SIZE):
            h.update(chunk)
    return h.hexdigest()


def _extract_tag(easy_mf: Any, key: str) -> str | None:
    if easy_mf is None:
        return None
    tags = getattr(easy_mf, "tags", None)
    raw = None
    if tags is not None and hasattr(tags, "get"):
        raw = tags.get(key)
    elif hasattr(easy_mf, "get"):
        raw = easy_mf.get(key)
    if isinstance(raw, (list, tuple)) and raw:
        first = raw[0]
        return str(first) if first is not None else None
    if isinstance(raw, str):
        return raw
    return None


def probe_file(path: Path) -> ProbeResult:
    """Probe audio properties and basic tags from an audio file."""
    file_path = Path(path)
    stat = file_path.stat()
    size_bytes = stat.st_size
    mtime_ns = stat.st_mtime_ns
    fmt = file_path.suffix.lower().lstrip(".") or None

    duration_s: float | None = None
    sample_rate: int | None = None
    channels: int | None = None
    bitrate_kbps: int | None = None
    title: str | None = None
    artist: str | None = None

    sf_ok = False
    try:
        import soundfile as sf
    except ImportError:
        sf = None

    if sf is not None:
        try:
            info = sf.info(file_path)
            sf_ok = True
            duration_s = float(info.duration) if info.duration is not None else None
            sample_rate = int(info.samplerate) if info.samplerate is not None else None
            channels = int(info.channels) if info.channels is not None else None
        except (sf.LibsndfileError, OSError, ValueError):
            sf_ok = False

    mutagen_ok = False
    try:
        import mutagen
    except ImportError:
        mutagen = None

    if mutagen is not None:
        mutagen_exc = getattr(mutagen, "MutagenError", Exception)
        try:
            mf = mutagen.File(file_path)
        except (mutagen_exc, OSError, ValueError):
            mf = None

        if mf is not None:
            mutagen_ok = True
            mf_info = getattr(mf, "info", None)
            if mf_info is not None:
                bitrate = getattr(mf_info, "bitrate", None)
                if isinstance(bitrate, (int, float)) and bitrate > 0:
                    bitrate_kbps = int(bitrate) // 1000
                if not sf_ok:
                    length = getattr(mf_info, "length", None)
                    sr = getattr(mf_info, "sample_rate", None)
                    ch = getattr(mf_info, "channels", None)
                    duration_s = float(length) if length is not None else None
                    sample_rate = int(sr) if sr is not None else None
                    channels = int(ch) if ch is not None else None

        try:
            easy_mf = mutagen.File(file_path, easy=True)
        except (mutagen_exc, OSError, ValueError):
            easy_mf = None

        if easy_mf is not None:
            mutagen_ok = True
            title = _extract_tag(easy_mf, "title")
            artist = _extract_tag(easy_mf, "artist")

    if not sf_ok and not mutagen_ok:
        raise DecodeError(f"Failed to decode audio file: {file_path}")

    digest = content_hash(file_path)
    return ProbeResult(
        format=fmt,
        duration_s=duration_s,
        sample_rate=sample_rate,
        channels=channels,
        bitrate_kbps=bitrate_kbps,
        size_bytes=size_bytes,
        mtime_ns=mtime_ns,
        content_hash=digest,
        title=title,
        artist=artist,
    )
