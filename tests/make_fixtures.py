"""Ground-truth fixture generator.

Every file here is SYNTHESISED from known parameters, so the expected key, tempo and
chord sequence are true by construction. Nothing is downloaded and nothing is copied.

Run:  python tests/make_fixtures.py
"""
from __future__ import annotations

import pathlib
import numpy as np
import soundfile as sf

SR = 22050
OUT = pathlib.Path(__file__).with_name("fixtures")

# Encoded containers the decoder tests need, derived from the synthesised WAVs. Audio cannot be
# committed, so these are built on demand. `a_minor.flac` is the A-minor progression, not an
# arbitrary click track — the name is a claim the content keeps.
#
# Verified deterministic: deleting all three and rebuilding reproduces byte-identical files
# (sha256 stable), so a fresh clone encodes the same bytes this tree did and any hash-pinned
# test stays valid. That holds for one ffmpeg build; a different encoder version may legitimately
# change the bytes, which is why nothing pins these hashes.
DERIVED = [
    ("click128.mp3", "click128.wav", ["-c:a", "libmp3lame", "-b:a", "128k"]),
    ("click128.m4a", "click128.wav", ["-c:a", "aac", "-b:a", "128k"]),
    ("a_minor.flac", "prog_am_120.wav", ["-c:a", "flac"]),
]

_PC = {"C": 0, "C#": 1, "D": 2, "D#": 3, "E": 4, "F": 5, "F#": 6,
       "G": 7, "G#": 8, "A": 9, "A#": 10, "B": 11}


def hz(name: str) -> float:
    """'A3' -> 220.0. Written as arithmetic, not a hand-typed table, so it cannot drift."""
    midi = 12 * (int(name[-1]) + 1) + _PC[name[:-1]]
    return 440.0 * 2 ** ((midi - 69) / 12)


def down(name: str) -> str:
    return f"{name[:-1]}{int(name[-1]) - 1}"


def env(n: int, sr: int = SR, attack: float = 0.008, decay: float = 0.55) -> np.ndarray:
    """Percussive-ish envelope: fast attack, exponential decay."""
    t = np.arange(n) / sr
    a = np.clip(t / attack, 0, 1)
    d = np.exp(-t / decay)
    return a * d


def tone(name: str, dur: float, amp: float = 0.2, harmonics: int = 4) -> np.ndarray:
    n = int(dur * SR)
    t = np.arange(n) / SR
    f = hz(name)
    x = sum(np.sin(2 * np.pi * f * h * t) / h for h in range(1, harmonics + 1))
    return amp * x * env(n)


def kick(dur: float = 0.12, amp: float = 0.5) -> np.ndarray:
    n = int(dur * SR)
    t = np.arange(n) / SR
    f = 110 * np.exp(-t * 28) + 45
    return amp * np.sin(2 * np.pi * np.cumsum(f) / SR) * np.exp(-t * 18)


def hat(dur: float = 0.03, amp: float = 0.12) -> np.ndarray:
    n = int(dur * SR)
    rng = np.random.default_rng(7)  # fixed seed: deterministic fixture
    return amp * rng.standard_normal(n) * np.exp(-np.arange(n) / SR * 90)


def add(buf: np.ndarray, sig: np.ndarray, at: float) -> None:
    i = int(at * SR)
    j = min(len(buf), i + len(sig))
    if j > i:
        buf[i:j] += sig[: j - i]


def progression(chords: list[list[str]], bpm: float, bars_per_chord: int = 1,
                beats_per_bar: int = 4, reps: int = 2, bass: bool = True) -> np.ndarray:
    spb = 60.0 / bpm
    bar = spb * beats_per_bar
    total = bar * bars_per_chord * len(chords) * reps
    buf = np.zeros(int(total * SR) + SR)
    t = 0.0
    for _ in range(reps):
        for chord in chords:
            for note in chord:
                add(buf, tone(note, bar * bars_per_chord * 0.98, amp=0.16), t)
            if bass:
                add(buf, tone(down(chord[0]), bar * bars_per_chord * 0.98, amp=0.22), t)
            for b in range(int(bars_per_chord * beats_per_bar)):
                add(buf, kick(), t + b * spb)
                add(buf, hat(), t + b * spb + spb / 2)
            t += bar * bars_per_chord
    return buf[: int(total * SR)]


def click_track(bpm: float, seconds: float, tone_hz: float = 1000.0) -> np.ndarray:
    n = int(seconds * SR)
    buf = np.zeros(n)
    spb = 60.0 / bpm
    t = 0.0
    i = 0
    while t < seconds:
        d = 0.05 if i % 4 == 0 else 0.03   # accent on the downbeat
        a = 0.9 if i % 4 == 0 else 0.5
        m = int(d * SR)
        tt = np.arange(m) / SR
        add(buf, a * np.sin(2 * np.pi * tone_hz * tt) * np.exp(-tt * 60), t)
        t += spb
        i += 1
    return buf


def write(name: str, x: np.ndarray) -> None:
    peak = float(np.max(np.abs(x))) or 1.0
    if peak > 1e-3:          # never normalise a file that is meant to be silent
        x = (x / peak) * 0.89
    sf.write(OUT / name, x.astype(np.float32), SR)
    print(f"  {name:22} {len(x)/SR:6.2f}s peak={float(np.max(np.abs(x))):.6f}")


def derive() -> None:
    """Encode the container/codec fixtures the decoders are tested against.

    These cannot be committed (AGENTS.md forbids audio in the repo) and cannot be synthesised
    directly, so they are derived from the WAVs with ffmpeg. Each one exists because a test
    needs it: `click128.mp3` and `a_minor.flac` for the three-format scan, `click128.m4a` for
    the three m4a decode paths.

    Loud on purpose. Without this step the derived files simply do not exist, and the failure
    surfaces as four `FileNotFoundError`s in tests whose names say nothing about fixtures.
    """
    import shutil
    import subprocess

    targets = [t for t, _, _ in DERIVED]
    ffmpeg = shutil.which("ffmpeg")
    if ffmpeg is None:
        raise SystemExit(
            f"ffmpeg is required to build {', '.join(targets)} but is not on PATH. "
            "Install it (brew install ffmpeg) — the m4a/mp3/flac decode paths cannot be "
            "tested without it."
        )
    for target, source, args in DERIVED:
        subprocess.run(
            [ffmpeg, "-y", "-loglevel", "error", "-i", str(OUT / source), *args,
             str(OUT / target)],
            check=True,
        )
        print(f"  {target:22} derived from {source}")


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    print(f"writing fixtures to {OUT}")

    # A minor: Am - F - C - G, 120 BPM, one bar each, two passes. Truth: A minor, 120 BPM.
    write("prog_am_120.wav", progression(
        [["A3", "C4", "E4"], ["F3", "A4", "C4"], ["C4", "E4", "G4"], ["G3", "B3", "D4"]], bpm=120))

    # C major: C - F - G - C, 128 BPM, two bars each. Truth: C major, 128 BPM.
    write("prog_c_128.wav", progression(
        [["C4", "E4", "G4"], ["F3", "A4", "C4"], ["G3", "B3", "D4"], ["C4", "E4", "G4"]],
        bpm=128, bars_per_chord=2))

    # F# minor: F#m - D - A - E, 124 BPM. Truth: F# minor, 124 BPM.
    write("prog_fsm_124.wav", progression(
        [["F#4", "A4", "C#5"], ["D4", "F#4", "A4"], ["A4", "C#5", "E5"], ["E4", "G4", "B4"]], bpm=124))

    # Click-only tracks for the tempo test.
    write("click128.wav", click_track(128, 30))
    write("click90.wav", click_track(90, 24))
    write("click174.wav", click_track(174, 24))

    # Silence, for the too-few-beats error path.
    write("silence_2s.wav", np.zeros(2 * SR, dtype=np.float32) + 1e-6)

    derive()


if __name__ == "__main__":
    main()
