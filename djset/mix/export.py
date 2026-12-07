"""Export: the one place a bit depth is chosen, and the one place dither is allowed.

The internal pipeline is float32 end to end; nothing here truncates before the writer. Dither
is applied only when the destination is narrower than the float it came from — 16-bit gets
TPDF, 24-bit does not, and that is a deliberate call rather than an oversight:

* TPDF at 16-bit is doing real work: it turns quantisation distortion (which is correlated
  with the signal, and audible as a gritty edge on quiet material) into a constant noise
  floor at roughly -93 dBFS.
* TPDF at 24-bit puts the noise floor near -144 dBFS, far below the analogue noise of any
  recording and below the float32 mantissa's own resolution after processing. Adding it
  would be noise for the sake of procedure.
* 32-bit float and MP3 get none: float has no quantisation step to dither across, and a
  lossy encoder's own quantiser is not helped by dither.

Dither is seeded from the project id, so the same project exports byte-identically — which
is what makes the determinism claim survive all the way to the delivered file.
"""

from __future__ import annotations

import hashlib
import shutil
import subprocess
from pathlib import Path

import numpy as np
import soundfile as sf

__all__ = [
    "FORMATS",
    "export",
    "export_plan",
    "write_cuesheet",
    "write_chapters",
    "dither_tpdf",
    "verify_export",
]

# name -> (extension, soundfile format, subtype, bits, dither)
FORMATS: dict[str, dict] = {
    "wav16": {"ext": ".wav", "format": "WAV", "subtype": "PCM_16", "bits": 16, "dither": True},
    "wav24": {"ext": ".wav", "format": "WAV", "subtype": "PCM_24", "bits": 24, "dither": False},
    "wav32f": {"ext": ".wav", "format": "WAV", "subtype": "FLOAT", "bits": 32, "dither": False},
    "aiff24": {"ext": ".aiff", "format": "AIFF", "subtype": "PCM_24", "bits": 24, "dither": False},
    "flac24": {"ext": ".flac", "format": "FLAC", "subtype": "PCM_24", "bits": 24, "dither": False},
    "mp3_320": {"ext": ".mp3", "format": None, "subtype": None, "bits": 16, "dither": True},
}


def dither_tpdf(x: np.ndarray, bits: int, seed: int = 0) -> np.ndarray:
    """Triangular-PDF dither of one LSB, seeded so the output is reproducible.

    TPDF is the sum of two independent uniform variables, which gives a triangular
    distribution spanning ±1 LSB. That is the minimum that fully decorrelates quantisation
    error from the signal; rectangular (RPDF) dither still leaves modulation.
    """
    lsb = 1.0 / (2 ** (bits - 1))
    rng = np.random.default_rng(seed)
    noise = (rng.random(x.shape, dtype=np.float64) - rng.random(x.shape, dtype=np.float64)) * lsb
    return (x + noise).astype(np.float32)


def _seed_from(project_id: str) -> int:
    return int(hashlib.sha256(project_id.encode()).hexdigest()[:8], 16)


def export(
    source_wav: str | Path,
    out_path: str | Path,
    fmt: str = "wav24",
    project_id: str = "",
    mp3_bitrate: str = "320k",
) -> dict:
    """Transcode the rendered master into one delivery format."""
    if fmt not in FORMATS:
        raise ValueError(f"unknown format {fmt!r}; choose from {sorted(FORMATS)}")
    spec = FORMATS[fmt]
    out = Path(out_path)
    out.parent.mkdir(parents=True, exist_ok=True)

    audio, sr = sf.read(str(source_wav), dtype="float32", always_2d=True)
    dithered = bool(spec["dither"])

    if fmt == "mp3_320":
        tmp = out.with_suffix(".wav")
        if dithered:
            audio = dither_tpdf(audio, spec["bits"], _seed_from(project_id))
        sf.write(str(tmp), audio, sr, subtype="PCM_16")
        _ffmpeg_mp3(tmp, out, mp3_bitrate)
        tmp.unlink(missing_ok=True)
    else:
        if dithered:
            audio = dither_tpdf(audio, spec["bits"], _seed_from(project_id))
        sf.write(str(out), audio, sr, format=spec["format"], subtype=spec["subtype"])

    info = verify_export(out)
    info.update(
        {
            # `format` stays whatever the file actually is; the requested name is separate so
            # a FLAC written as "flac24" still reports FLAC.
            "requested": fmt,
            "dither": dithered,
            "source": str(source_wav),
            "size_bytes": out.stat().st_size,
        }
    )
    return info


def _ffmpeg_mp3(src: Path, dst: Path, bitrate: str) -> None:
    ffmpeg = shutil.which("ffmpeg") or "/opt/homebrew/bin/ffmpeg"
    if not Path(ffmpeg).exists():
        raise RuntimeError("ffmpeg not found; MP3 export needs it (brew install ffmpeg)")
    result = subprocess.run(
        [ffmpeg, "-y", "-v", "error", "-i", str(src), "-codec:a", "libmp3lame",
         "-b:a", bitrate, "-ar", "44100", str(dst)],
        capture_output=True,
        text=True,
    )
    if result.returncode != 0:
        raise RuntimeError(f"ffmpeg failed: {result.stderr.strip()[:400]}")


def verify_export(path: Path) -> dict:
    """Read the file back and report what is actually in it, not what was requested."""
    info = sf.info(str(path))
    return {
        "path": str(path),
        "sample_rate": info.samplerate,
        "channels": info.channels,
        "duration_s": round(info.frames / info.samplerate, 3),
        "subtype": info.subtype,
        "format": info.format,
        "frames": info.frames,
    }


def write_cuesheet(
    path: str | Path,
    plan: dict,
    title: str = "mix",
    performer: str = "djset",
    audio_filename: str | None = None,
) -> Path:
    """Write a CUE sheet so the mix is navigable in players that read one."""
    out = Path(path)
    placements = plan["placements"]
    tempo = plan["tempo"]
    order = plan["order"]
    lines = [f'PERFORMER "{performer}"', f'TITLE "{title}"', f'FILE "{audio_filename or out.stem}" WAVE']
    for i, (p, item) in enumerate(zip(placements, order)):
        start = tempo.seconds_at(p.start_beat)
        mm, ss, ff = _cue_time(start)
        lines += [
            f"  TRACK {i + 1:02d} AUDIO",
            f'    TITLE "{item.get("title") or p.recording_id[:8]}"',
            f'    PERFORMER "{performer}"',
            f"    INDEX 01 {mm:02d}:{ss:02d}:{ff:02d}",
        ]
    out.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return out


def write_chapters(path: str | Path, plan: dict) -> Path:
    """Write a plain chapter list as well: CUE is 40 years old and not every player reads it."""
    out = Path(path)
    placements = plan["placements"]
    tempo = plan["tempo"]
    order = plan["order"]
    lines = ["# chapter list: start (mm:ss.mmm) - title"]
    for p, item in zip(placements, order):
        start = tempo.seconds_at(p.start_beat)
        mm = int(start // 60)
        ss = start - mm * 60
        lines.append(f"{mm:02d}:{ss:06.3f} {item.get('title') or p.recording_id[:8]}")
    out.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return out


def _cue_time(seconds: float) -> tuple[int, int, int]:
    total_frames = int(round(seconds * 75))
    mm, rem = divmod(total_frames, 75 * 60)
    ss, ff = divmod(rem, 75)
    return mm, ss, ff


def export_plan(
    conn,
    project_id: str,
    out_dir: str | Path,
    formats: list[str],
    title: str | None = None,
) -> dict:
    """Render once, export every requested format, and write the navigational files."""
    from djset.mix.project import plan_from_snapshot
    from djset.mix.render import render

    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    plan = plan_from_snapshot(conn, project_id)
    name = title or plan["project"].get("name") or "mix"
    master = out / f"{name}.wav"
    result = render(conn, project_id, master)

    files = []
    for fmt in formats:
        target = out / f"{name}{FORMATS[fmt]['ext']}"
        if target == master:
            files.append(verify_export(master) | {"requested": "wav24", "dither": False})
            continue
        files.append(export(master, target, fmt=fmt, project_id=project_id))

    cue = write_cuesheet(out / f"{name}.cue", plan, title=name, audio_filename=master.name)
    chapters = write_chapters(out / f"{name}.chapters.txt", plan)
    return {
        "master": result.as_dict(),
        "files": files,
        "cue": str(cue),
        "chapters": str(chapters),
    }
