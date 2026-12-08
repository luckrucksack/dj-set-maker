from __future__ import annotations

from dataclasses import dataclass
import hashlib
from pathlib import Path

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

    # Container facts and tags both come from ffprobe, via the library layer. mutagen is GPL v2
    # and this repository is MIT; importing it here was a licence violation, not a convenience.
    from djset.library.scan import ffprobe as ffprobe_media
    from djset.library.tags import canonical, read_tags

    media = ffprobe_media(file_path)
    probe_ok = media is not None
    if media is not None:
        bitrate_kbps = media.get("bitrate_kbps")
        if not sf_ok:
            duration_s = media.get("duration_s")
            sample_rate = media.get("sample_rate")
            channels = media.get("channels")

    if not sf_ok and not probe_ok:
        raise DecodeError(f"Failed to decode audio file: {file_path}")

    if probe_ok:
        ident = canonical(read_tags(file_path))
        title = ident.get("title")
        artist = ident.get("artist")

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