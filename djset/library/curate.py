"""Curation: turn a pile of identified tracks into a catalogue a mashup engine can query.

The organising principle of this collection is not genre. It is *recontextualisation* — Nouvelle
Vague's bossa covers of new wave, Hayseed Dixie's bluegrass AC/DC, Señor Coconut's Kraftwerk
cha-cha, The Gourds' bluegrass "Gin and Juice", and the plunderphonic end (the Avalanches, Lemon
Jelly, Kid Koala, dj BC, Negativland, Burroughs' cut-ups). Genre buckets would scatter that spine
across five folders. So the taxonomy is a set of measured *properties* — what a track can do in a
pairing — plus one loose function label for legibility.

Two rules govern everything here:

* Nothing is copied or moved. Source audio is never rewritten; the structure lives as data.
* Every label that decides whether a track can lead or bed is *measured from the audio*, because
  the ledger's evidence is that leads fail over percussive beds by articulation, not by timbre.
  A label asserted from an artist name is a guess wearing a lab coat.

Audio is optional. A track that has been pruned keeps its curation row, because the row is keyed by
(artist, track) and not by file path — the preview cache is disposable, the catalogue is not.
"""

from __future__ import annotations

import json
import re
import sqlite3
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable, Sequence

import numpy as np

SR = 22050
FRAME = 1024
HOP = 512

#: The articulation threshold the keeper corpus produced: a lead needs this much transient energy
#: to survive over a percussive bed. A dial, not a law — but it is the only number in this file
#: that was measured against his own ears rather than invented.
LEAD_ARTICULATION = 0.479

#: A bed needs a pulse. Onset-envelope autocorrelation at the beat period, 0..1.
BED_PULSE = 0.35

SCHEMA = """
CREATE TABLE IF NOT EXISTS curation (
  artist        TEXT NOT NULL,
  track         TEXT NOT NULL,
  articulation  REAL,
  pulse         REAL,
  dyn_range     REAL,
  width         REAL,
  tempo         REAL,
  texture       TEXT,
  stereo        TEXT,
  era           TEXT,
  function      TEXT,
  role_grade    TEXT,
  evidence      TEXT,
  measured_at   TEXT NOT NULL,
  PRIMARY KEY (artist, track)
);
"""


# --------------------------------------------------------------------------------------------
# Function labels: the only part that is not measured, kept small and explicit


EXOTICA = (
    "esquivel", "martin denny", "walter wanderley", "arthur lyman", "les baxter", "ferrante",
    "enoch light", "kirchin", "kpm", "eddy duchin", "george cates", "perrey", "kingsley",
    "roger williams", "ray conniff", "bert kaempfert", "herb alpert", "juan garcia esqui",
    "russ columbo", "gabby pahinui", "pedro infante", "el tri", "arty fufkin", "chenard",
)
COVER_ACTS = (
    "nouvelle vague", "hayseed dixie", "señor coconut", "senor coconut", "richard cheese",
    "me first and the gimme gimmes", "vitamin string quartet", "postmodern jukebox",
    "the gourds", "petra haden", "laibach", "the baseballs", "scott bradlee",
)
COLLAGE = (
    "the avalanches", "lemon jelly", "the go! team", "go! team", "beta band", "kid koala",
    "dj food", "rjd2", "dj bc", "mc honky", "negativland", "burroughs", "delia derbyshire",
    "coldcut", "cold cut", "steinski", "double dee", "the orb", "plunderphonics",
)
SPOKEN = ("tolkien", "burroughs", "audiobook", "spoken", "monks of", "chant", "gregorian")
NOVELTY = ("muppets", "sesame", "shatner", "weird al", "spike jones", "stan freberg", "kid show")


def function_of(artist: str, track: str, tags: Sequence[str] = ()) -> str:
    hay = f"{artist} {track} {' '.join(tags)}".lower()
    for names, label in (
        (COLLAGE, "collage/plunderphonic"),
        (COVER_ACTS, "cover-version"),
        (EXOTICA, "exotica/lounge/library"),
        (SPOKEN, "spoken-word/audiobook"),
        (NOVELTY, "novelty/kid-show"),
    ):
        if any(name in hay for name in names):
            return label
    return "unclassified"


# --------------------------------------------------------------------------------------------
# Measurement


def _decode(path: Path, *, channels: int, seconds: float = 30.0) -> np.ndarray:
    proc = subprocess.run(
        ["ffmpeg", "-v", "error", "-nostdin", "-i", str(path), "-t", f"{seconds}",
         "-f", "f32le", "-ac", str(channels), "-ar", str(SR), "-"],
        capture_output=True, check=False,
    )
    if proc.returncode != 0 or not proc.stdout:
        raise ValueError(f"could not decode {path.name}: {proc.stderr[:200]!r}")
    audio = np.frombuffer(proc.stdout, dtype="<f4")
    if channels > 1:
        audio = audio.reshape(-1, channels)
    return audio.astype(np.float64)


def _frames(y: np.ndarray) -> np.ndarray:
    n = 1 + max(0, (len(y) - FRAME) // HOP)
    if n <= 0:
        raise ValueError("audio too short to frame")
    idx = np.arange(FRAME)[None, :] + HOP * np.arange(n)[:, None]
    return y[idx] * np.hanning(FRAME)[None, :]


def onset_envelope(y: np.ndarray) -> np.ndarray:
    """Spectral flux, 100 fps. Positive change in magnitude only: onsets, not decays."""
    spec = np.abs(np.fft.rfft(_frames(y), axis=1))
    flux = np.maximum(0.0, np.diff(spec, axis=0)).sum(axis=1)
    if flux.size == 0:
        return np.zeros(1)
    return flux / (np.percentile(flux, 99) or 1.0)


def _peaks(env: np.ndarray, *, min_gap: int = 10) -> np.ndarray:
    thr = env.mean() + 0.5 * env.std()
    candidates = np.flatnonzero(env > thr)
    if candidates.size == 0:
        return candidates
    keep = [candidates[0]]
    for idx in candidates[1:]:
        if idx - keep[-1] >= min_gap:
            keep.append(idx)
        elif env[idx] > env[keep[-1]]:
            keep[-1] = idx
    return np.asarray(keep)


def articulation(env: np.ndarray) -> float:
    """How much of this track is attack rather than sustain, 0..1.

    Two terms, both measurable without a model: how often attacks land (density, saturated at 4/s
    because past that it is texture rather than phrasing) and how sharp the envelope is (p95/p50,
    saturated at 3). A legato string pad scores low on both; a breakbeat scores high on both.
    """
    if env.size < 3:
        return 0.0
    density = min(_peaks(env).size / max(env.size / 100.0, 1e-9) / 4.0, 1.0)
    p50 = np.percentile(env, 50)
    crest = min((np.percentile(env, 95) / p50) / 3.0 if p50 > 0 else 0.0, 1.0)
    return float(np.clip(0.5 * density + 0.5 * crest, 0.0, 1.0))


def pulse(env: np.ndarray, *, lo_bpm: float = 60.0, hi_bpm: float = 190.0) -> tuple[float, float]:
    """Steadiness of the pulse: autocorrelation of the onset envelope at plausible beat periods.

    Returns (strength 0..1, implied bpm). Strength is the peak normalised by the zero-lag energy,
    so a track with no pulse scores near zero regardless of how loud it is.
    """
    if env.size < 64:
        return 0.0, 0.0
    x = env - env.mean()
    ac = np.correlate(x, x, mode="full")[x.size - 1:]
    if ac[0] <= 0:
        return 0.0, 0.0
    ac = ac / ac[0]
    fps = SR / HOP
    lo = int(round(fps * 60.0 / hi_bpm))
    hi = int(round(fps * 60.0 / lo_bpm))
    hi = min(hi, ac.size - 1)
    if hi <= lo:
        return 0.0, 0.0
    lag = lo + int(np.argmax(ac[lo:hi + 1]))
    return float(np.clip(ac[lag], 0.0, 1.0)), float(60.0 * fps / lag)


def dyn_range(y: np.ndarray) -> float:
    """p95-p10 of short-term RMS in dB: how much the track moves."""
    rms = np.sqrt(np.maximum(_frames(y) ** 2, 1e-20).mean(axis=1))
    lo, hi = np.percentile(rms, 10), np.percentile(rms, 95)
    return float(20.0 * np.log10(max(hi, 1e-9) / max(lo, 1e-9)))


def stereo_width(y: np.ndarray) -> float:
    """L/R correlation, -1..1. Near 1 is mono; near 0 or below is hard separation."""
    if y.ndim != 2 or y.shape[1] < 2:
        return 1.0
    left, right = y[:, 0], y[:, 1]
    denom = float(np.linalg.norm(left) * np.linalg.norm(right))
    if denom <= 0:
        return 1.0
    return float(np.clip(np.dot(left, right) / denom, -1.0, 1.0))


def stereo_label(corr: float) -> str:
    if corr >= 0.95:
        return "effectively mono"
    if corr >= 0.75:
        return "narrow-modern"
    if corr >= 0.35:
        return "wide 60s separation"
    return "hard separation / ping-pong"


def texture_label(articulation_value: float) -> str:
    if articulation_value >= 0.55:
        return "staccato/percussive"
    if articulation_value <= 0.35:
        return "legato/sustained"
    return "mixed"


def era_label(year: int | None) -> str:
    if year is None:
        return "unknown"
    if year < 1950:
        return "pre-1950 acoustic/78"
    if year < 1970:
        return "50s-60s stereo era"
    if year < 1980:
        return "70s"
    if year < 1990:
        return "80s digital"
    if year < 2000:
        return "90s"
    if year < 2010:
        return "00s"
    return "2010s+"


def role_grade(articulation_value: float, pulse_strength: float) -> str:
    """What this track can do in a pairing, from the two measured axes.

    Lead needs articulation: the ledger's failures are all smooth sustained leads disappearing over
    percussive beds. A bed needs a pulse and does not need to be articulate. Both is the useful case.
    """
    lead = articulation_value >= LEAD_ARTICULATION
    bed = pulse_strength >= BED_PULSE
    if lead and bed:
        return "both"
    if lead:
        return "lead-grade"
    if bed:
        return "bed-grade"
    return "neither"


@dataclass(slots=True)
class Curation:
    artist: str
    track: str
    articulation: float = 0.0
    pulse: float = 0.0
    dyn_range: float = 0.0
    width: float = 1.0
    tempo: float = 0.0
    texture: str = "unknown"
    stereo: str = "unknown"
    era: str = "unknown"
    function: str = "unclassified"
    role_grade: str = "neither"
    evidence: dict[str, Any] = field(default_factory=dict)
    measured_at: str = ""

    def as_row(self) -> tuple:
        return (
            self.artist, self.track, self.articulation, self.pulse, self.dyn_range, self.width,
            self.tempo, self.texture, self.stereo, self.era, self.function, self.role_grade,
            json.dumps(self.evidence, ensure_ascii=False), self.measured_at,
        )


def measure(path: Path, *, artist: str, track: str, year: int | None = None,
            tags: Sequence[str] = (), measured_at: str) -> Curation:
    mono = _decode(path, channels=1)
    env = onset_envelope(mono)
    art = articulation(env)
    pulse_strength, bpm = pulse(env)
    width = stereo_width(_decode(path, channels=2, seconds=15.0))
    row = Curation(
        artist=artist, track=track, articulation=round(art, 4),
        pulse=round(pulse_strength, 4), dyn_range=round(dyn_range(mono), 2),
        width=round(width, 3), tempo=round(bpm, 1),
        texture=texture_label(art), stereo=stereo_label(width),
        era=era_label(year), function=function_of(artist, track, tags),
        role_grade=role_grade(art, pulse_strength),
        evidence={
            "onset_density_per_s": round(_peaks(env).size / max(env.size / 100.0, 1e-9), 2),
            "articulation_threshold": LEAD_ARTICULATION,
            "bed_pulse_threshold": BED_PULSE,
            "source": path.name,
        },
        measured_at=measured_at,
    )
    return row


# --------------------------------------------------------------------------------------------
# Storage and reporting


def ensure_table(conn: sqlite3.Connection) -> None:
    conn.executescript(SCHEMA)
    conn.commit()


def store(conn: sqlite3.Connection, rows: Iterable[Curation]) -> int:
    ensure_table(conn)
    n = 0
    for row in rows:
        conn.execute(
            "INSERT INTO curation (artist, track, articulation, pulse, dyn_range, width, tempo,"
            " texture, stereo, era, function, role_grade, evidence, measured_at)"
            " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)"
            " ON CONFLICT(artist, track) DO UPDATE SET articulation=excluded.articulation,"
            " pulse=excluded.pulse, dyn_range=excluded.dyn_range, width=excluded.width,"
            " tempo=excluded.tempo, texture=excluded.texture, stereo=excluded.stereo,"
            " era=excluded.era, function=excluded.function, role_grade=excluded.role_grade,"
            " evidence=excluded.evidence, measured_at=excluded.measured_at",
            row.as_row(),
        )
        n += 1
    conn.commit()
    return n


def counts(conn: sqlite3.Connection, column: str) -> list[tuple[str, int]]:
    if column not in {"role_grade", "texture", "stereo", "era", "function"}:
        raise ValueError(f"unknown dimension {column!r}")
    return [
        (str(row[0]), int(row[1]))
        for row in conn.execute(
            f"SELECT {column}, COUNT(*) AS n FROM curation GROUP BY {column} ORDER BY n DESC"
        )
    ]


def top(conn: sqlite3.Connection, grade: str, *, limit: int = 15) -> list[sqlite3.Row]:
    return list(conn.execute(
        "SELECT artist, track, articulation, pulse, tempo, stereo, function FROM curation"
        " WHERE role_grade IN (?, 'both') ORDER BY articulation DESC, pulse DESC LIMIT ?",
        (grade, limit),
    ))


def report(conn: sqlite3.Connection, *, measured: int, skipped: list[str]) -> str:
    lines = ["# Collection curation", "",
             f"Measured {measured:,} track(s). Audio is optional: these rows are keyed by "
             "artist and track, so pruning a preview does not lose its curation.", ""]
    for column in ("role_grade", "texture", "stereo", "function", "era"):
        rows = counts(conn, column)
        if not rows:
            continue
        lines.append(f"## {column.replace('_', ' ').title()}")
        lines.append("")
        lines.append("| bucket | tracks |")
        lines.append("|---|---:|")
        for label, n in rows:
            lines.append(f"| {label} | {n:,} |")
        lines.append("")
    for grade in ("lead-grade", "bed-grade"):
        rows = top(conn, grade)
        lines.append(f"## Top {grade}")
        lines.append("")
        lines.append("| artist | track | articulation | pulse | bpm | stereo | function |")
        lines.append("|---|---|---:|---:|---:|---|---|")
        for row in rows:
            lines.append(
                f"| {row['artist']} | {row['track']} | {row['articulation']:.3f} | "
                f"{row['pulse']:.2f} | {row['tempo']:.0f} | {row['stereo']} | {row['function']} |"
            )
        lines.append("")
    if skipped:
        lines.append(f"## Not measured ({len(skipped)})")
        lines.append("")
        lines.append(", ".join(skipped[:40]) + ("…" if len(skipped) > 40 else ""))
        lines.append("")
    return "\n".join(lines)
