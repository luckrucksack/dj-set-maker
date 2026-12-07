"""Decode-path coverage: the formats the pipeline claims to accept must actually open.

libsndfile cannot read AAC, so .m4a only works through the ffmpeg subprocess tier. That tier is
easy to break silently, hence this test.
"""
from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

from djset.config import Config
from djset.errors import DecodeError
from djset.ingest.probe import SUPPORTED_EXTS
from djset.types import AnalysisContext, Track

pytestmark = pytest.mark.skipif(
    shutil.which("ffmpeg") is None and not Path("/opt/homebrew/bin/ffmpeg").exists(),
    reason="ffmpeg not available for the fallback decode tier",
)


def _make_m4a(src: Path, dst: Path) -> None:
    exe = shutil.which("ffmpeg") or "/opt/homebrew/bin/ffmpeg"
    subprocess.run(
        [exe, "-y", "-loglevel", "error", "-i", str(src), "-c:a", "aac", "-b:a", "128k", str(dst)],
        check=True,
    )


def test_m4a_decodes_through_ffmpeg_tier(cfg: Config, fixtures_dir: Path, tmp_path: Path) -> None:
    dst = tmp_path / "tone.m4a"
    _make_m4a(fixtures_dir / "prog_am_120.wav", dst)
    assert dst.suffix in SUPPORTED_EXTS

    ctx = AnalysisContext(track=Track(track_id="m4a", path=dst), audio_path=dst, cfg=cfg)
    y, sr = ctx.load()

    assert sr == 22050
    assert y.ndim == 1
    assert y.size > 0
    assert float((y**2).mean()) > 1e-6, "ffmpeg tier returned silence for a real file"


def test_undecodable_file_raises_decode_error(cfg: Config, tmp_path: Path) -> None:
    bogus = tmp_path / "notaudio.m4a"
    bogus.write_bytes(b"this is not an audio file" * 100)
    ctx = AnalysisContext(track=Track(track_id="bad", path=bogus), audio_path=bogus, cfg=cfg)
    with pytest.raises(DecodeError):
        ctx.load()
