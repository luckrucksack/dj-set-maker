"""TEMPORARY diagnostic — not for merge.

Locates the stage at which a render's bytes stop agreeing across machines. It asserts nothing;
it prints a JSON blob that can be diffed between macOS and the CI runner.

Delete this file before the fix lands.
"""

from __future__ import annotations

import hashlib
import json
import shutil
import subprocess

import numpy as np
import pytest

from tests.integration.test_mix_build import MUSICAL, _build
from tests.mixlib import seed_library


def _h(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()[:16]


def test_platform_probe(tmp_path, fixtures_dir, capsys) -> None:
    import librosa
    import scipy
    import soundfile as sf

    from djset.decode import decode_audio
    from djset.mix.render import render

    out: dict[str, object] = {}
    out["python"] = __import__("sys").version.split()[0]
    out["numpy"] = np.__version__
    out["scipy"] = scipy.__version__
    out["librosa"] = librosa.__version__
    out["soundfile"] = sf.__version__
    out["libsndfile"] = sf.__libsndfile_version__
    out["ffmpeg"] = (
        subprocess.run(["ffmpeg", "-version"], capture_output=True, text=True)
        .stdout.splitlines()[0]
        if shutil.which("ffmpeg")
        else None
    )
    out["machine"] = __import__("platform").machine()

    # 1. the fixture bytes as written by soundfile
    out["fixture_sha"] = {n: _h((fixtures_dir / n).read_bytes()) for n in MUSICAL}

    # 2. the decoded float32 the renderer actually consumes
    decoded = {}
    for n in MUSICAL:
        a = decode_audio(str(fixtures_dir / n), 44100, channels=2)
        decoded[n] = {
            "sha": _h(np.ascontiguousarray(a, dtype=np.float32).tobytes()),
            "first8": [round(float(v), 9) for v in np.asarray(a).ravel()[:8]],
            "sum": round(float(np.asarray(a, dtype=np.float64).sum()), 6),
        }
    out["decoded"] = decoded

    # 2b. stage by stage: raw libsndfile read, after the mono->stereo repeat, after resample.
    stages = {}
    for n in MUSICAL:
        raw, fsr = sf.read(str(fixtures_dir / n), dtype="float32", always_2d=True)
        rep = np.repeat(raw, 2, axis=1)
        from scipy.signal import resample_poly
        rs = resample_poly(rep, 2, 1, axis=0).astype(np.float32)
        stages[n] = {
            "raw_sha": _h(raw.tobytes()),
            "raw_first4": [float(v) for v in raw.ravel()[:4]],
            "repeat_sha": _h(rep.tobytes()),
            "resampled_sha": _h(rs.tobytes()),
            "resampled_first4": [float(v) for v in rs.ravel()[:4]],
        }
    out["stages"] = stages

    # 3. the render
    conn, cands = seed_library(tmp_path, fixtures_dir, MUSICAL)
    ids, *_ = _build(conn, cands, name="golden")
    r = render(conn, ids["project_id"], tmp_path / "golden.wav")
    out["render_sha"] = r.checksum
    audio, sr = sf.read(r.path, dtype="float32", always_2d=True)
    out["render_sum"] = round(float(audio.astype(np.float64).sum()), 6)
    out["render_frames"] = int(audio.shape[0])
    out["render_peak"] = round(float(np.abs(audio).max()), 9)

    with capsys.disabled():
        print("\nPROBE_JSON " + json.dumps(out, sort_keys=True))
