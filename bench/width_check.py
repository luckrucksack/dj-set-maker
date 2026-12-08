"""Does the ping-pong widen a narrow source? The measurement Chris asked for.

A hard-panned 60s stereo mix is the worst possible source for showing a width effect: its
channels already differ everywhere, so the side/mid ratio is near 0 dB before anything is
applied and the pan has nothing left to add. The question is what the flavor does to a source
that is *narrow*, where there is room to move.

    python bench/width_check.py [source.m4a] [outdir]

Prints correlation and side/mid before and after for each flavor, and writes level-matched
.m4a renders so the numbers can be checked by ear. Source audio is never modified.
"""

from __future__ import annotations

import json
import math
import subprocess
import sys
import tempfile
from pathlib import Path

import numpy as np
import pyloudnorm

from djset.decode import decode_audio
from djset.effects.engine import _native_sr, render_chain
from djset.effects.flavors import load_flavor

# The point of this script is to widen a NARROW source, where the effect has room to show itself.
# It used to rely on a specific near-mono preview; the preview cache is pruned when a batch
# finishes, so that file no longer exists and the script could not be re-run by anyone. It now
# folds whatever source it is given to mono, which guarantees the narrow input the test needs
# instead of depending on a particular track surviving on disk.
CANDIDATES = Path.home() / "Music/djset-candidates"
DEFAULT_SOURCE = CANDIDATES / "publicimage-rise.m4a"
DEFAULT_OUT = Path.home() / ".local/share/djset/effects/listening/width-check"
FLAVORS = ["identity", "pingpong-lounge"]
TARGET_LUFS = -17.0
# The master's own ceiling is -1.0 dBTP, but AAC overshoots on decode: the first delivery put
# one file at -0.85 dBTP, past the guarantee. -1.5 here is the *delivery* ceiling, so what
# comes back out of the encoder is still under -1.0.
CEILING_DB = -1.5
SECONDS = 12.0


def correlation(x: np.ndarray) -> float:
    left, right = x[:, 0].astype(np.float64), x[:, 1].astype(np.float64)
    denom = math.sqrt(float(np.dot(left, left)) * float(np.dot(right, right)))
    return float(np.dot(left, right)) / denom if denom else 0.0


def side_mid_db(x: np.ndarray) -> float:
    mid = 0.5 * (x[:, 0].astype(np.float64) + x[:, 1].astype(np.float64))
    side = 0.5 * (x[:, 0].astype(np.float64) - x[:, 1].astype(np.float64))
    return 20.0 * math.log10(
        max(float(np.sqrt(np.mean(side**2))), 1e-12) / max(float(np.sqrt(np.mean(mid**2))), 1e-12)
    )


def main() -> int:
    source = Path(sys.argv[1]).expanduser() if len(sys.argv) > 1 else DEFAULT_SOURCE
    out = Path(sys.argv[2]).expanduser() if len(sys.argv) > 2 else DEFAULT_OUT
    if not source.exists():
        raise SystemExit(
            f"source audio not found: {source}\n"
            "Pass a path to a full-length file under ~/Music/djset-candidates/ as the first "
            "argument. The preview cache is pruned when a batch finishes, so a render from it "
            "cannot be rebuilt."
        )
    sr = _native_sr(source)
    audio = np.ascontiguousarray(decode_audio(source, sr, channels=2), dtype=np.float32)
    audio = audio[: int(SECONDS * sr)]
    # Fold to mono so the input is genuinely narrow: on a wide 60s stereo mix the pan has nothing
    # to add and the measurement flatters itself.
    mono = np.ascontiguousarray(audio.mean(axis=1, dtype=np.float32), dtype=np.float32)
    audio = np.ascontiguousarray(np.stack([mono, mono], axis=1), dtype=np.float32)
    out.mkdir(parents=True, exist_ok=True)

    print(f"source {source.name} (folded to mono)")
    print(f"  {'input':24s} corr {correlation(audio):+6.3f}   side/mid {side_mid_db(audio):+6.1f} dB")
    rows = []
    for index, name in enumerate(FLAVORS, start=1):
        chain = load_flavor(name).with_master(lufs=TARGET_LUFS, true_peak_db=CEILING_DB, limiter=True)
        result = render_chain(audio, sr, chain)
        y = result.audio
        lufs = float(pyloudnorm.Meter(sr).integrated_loudness(y.astype(np.float64)))
        print(
            f"  {name:24s} corr {correlation(y):+6.3f}   side/mid {side_mid_db(y):+6.1f} dB"
            f"   {lufs:6.2f} LUFS   GR {abs(result.report.master.limiter_gr_db):.2f} dB"
        )
        rows.append({
            "flavor": name,
            "file": f"{index:02d}-{name}.m4a",
            "correlation": round(correlation(y), 4),
            "side_minus_mid_db": round(side_mid_db(y), 2),
            "lufs": round(lufs, 2),
            "true_peak": round(float(result.report.master.true_peak_out), 2),
            "limiter_gr_db": round(abs(result.report.master.limiter_gr_db), 2),
        })
        with tempfile.TemporaryDirectory(prefix="djset-width-") as scratch:
            wav = Path(scratch) / "render.wav"
            import soundfile

            soundfile.write(wav, y, sr, subtype="FLOAT")
            subprocess.run(
                ["ffmpeg", "-y", "-loglevel", "error", "-i", str(wav), "-c:a", "aac", "-b:a", "192k",
                 str(out / rows[-1]["file"])],
                check=True,
            )

    (out / "measurements.json").write_text(
        json.dumps(
            {
                "source": str(source),
                "target_lufs": TARGET_LUFS,
                "input": {
                    "correlation": round(correlation(audio), 4),
                    "side_minus_mid_db": round(side_mid_db(audio), 2),
                },
                "flavors": rows,
            },
            indent=2,
        )
        + "\n"
    )
    print(f"\nwrote {len(rows)} files + measurements.json to {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
