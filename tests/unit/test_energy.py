from __future__ import annotations

from pathlib import Path
import sqlite3

import numpy as np
import pytest
import soundfile as sf

from djset.analyze import energy as energy_mod
from djset.analyze.base import measured
from djset.analyze.executor import run_batch
from djset.analyze.tempo import TempoAnalyzer
from djset.config import Config
from djset.ingest.scan import scan
from djset.store import queries
from djset.types import Track


def _write_synth_wav(
    path: Path,
    *,
    amp: float,
    freq: float = 220.0,
    bpm: float = 120.0,
    duration_s: float = 6.0,
    sr: int = 22050,
) -> Path:
    n = int(duration_s * sr)
    t = np.arange(n, dtype=np.float32) / sr
    carrier = np.sin(2.0 * np.pi * freq * t) + 0.5 * np.sin(
        2.0 * np.pi * (freq * 2.0) * t
    )
    spb = 60.0 / bpm
    beat_phase = np.mod(t, spb)
    pulse = np.exp(-beat_phase * 12.0)
    y = np.clip(amp * carrier * (0.3 + 0.7 * pulse), -0.99, 0.99).astype(np.float32)
    sf.write(path, y, sr)
    return path


def _make_pulse_signal(
    *,
    amp: float,
    freq: float = 220.0,
    hf_amp: float = 0.2,
    duration_s: float = 4.0,
    sr: int = 22050,
) -> np.ndarray:
    n = int(duration_s * sr)
    t = np.arange(n, dtype=np.float32) / sr
    sig = np.sin(2.0 * np.pi * freq * t) + hf_amp * np.sin(2.0 * np.pi * 5500.0 * t)
    env = 0.25 + 0.75 * np.exp(-np.mod(t, 0.5) * 14.0)
    return np.clip(amp * sig * env, -0.99, 0.99).astype(np.float32)


def test_energy_n_below_ten(
    db_conn: sqlite3.Connection,
    cfg: Config,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Test 9: 3-track library omits energy, emits warning, and writes raw features."""
    audio_dir = tmp_path / "audio"
    audio_dir.mkdir()
    for idx in range(3):
        _write_synth_wav(
            audio_dir / f"track_{idx}.wav",
            amp=0.15 + 0.1 * idx,
            freq=220.0 + 55.0 * idx,
        )

    scan(db_conn, [audio_dir])
    tracks = queries.list_tracks(db_conn)
    assert len(tracks) == 3

    # Force fast librosa beat tracker in unit test so no external model checkpoint is needed.
    monkeypatch.setattr(TempoAnalyzer, "_detect_beat_this", lambda self, ctx, bpb: None)

    batch = run_batch(
        db_conn,
        cfg,
        [t.track_id for t in tracks],
        names=["probe", "tempo", "energy"],
    )

    assert any(w.get("code") == "energy-insufficient-library" for w in batch.warnings)

    raw_feature_names = set(energy_mod.ENERGY_WEIGHTS.keys())
    for tr in tracks:
        attrs = queries.get_attributes(db_conn, tr.track_id)
        assert "energy" not in attrs
        assert "energy_profile" in attrs
        for feat_name in raw_feature_names:
            assert feat_name in attrs
            assert attrs[feat_name].provenance.value == "measured"


def test_energy_monotonic_loudness(
    db_conn: sqlite3.Connection,
    tmp_path: Path,
) -> None:
    """Test 10: two synthetic signals differing only by +6 dB yield strictly higher energy."""
    sr = 22050
    quiet_amp = 0.08
    loud_amp = quiet_amp * (10.0 ** (6.0 / 20.0))

    # Build a 12-track library spanning a wide dynamic range so +6 dB shifts rank cleanly.
    amps = [0.005, 0.01, 0.02, 0.04, quiet_amp, loud_amp, 0.25, 0.35, 0.50, 0.65, 0.80, 0.92]
    track_ids: list[str] = []
    source = f"{energy_mod.EnergyAnalyzer.name}:{energy_mod.EnergyAnalyzer.version}"

    for idx, amp in enumerate(amps):
        tid = f"trk-loud-{idx:02d}"
        track_ids.append(tid)
        queries.insert_track(
            db_conn,
            # A measured attribute must be able to name the bytes it was measured from.
            Track(
                track_id=tid,
                path=tmp_path / f"loud_{idx:02d}.wav",
                content_hash=f"sha256:loud-{idx:02d}",
            ),
        )
        y = _make_pulse_signal(amp=amp, sr=sr)
        feats = energy_mod.features(y, sr, beat_period_s=0.5)
        for name, val in feats.items():
            queries.upsert_attribute(db_conn, tid, measured(name, val, source))

    res = energy_mod.finalize(db_conn)
    assert res["computed"] == 12
    assert res["reason"] is None

    quiet_attrs = queries.get_attributes(db_conn, "trk-loud-04")
    loud_attrs = queries.get_attributes(db_conn, "trk-loud-05")
    assert loud_attrs["lufs"].value > quiet_attrs["lufs"].value + 5.0
    assert loud_attrs["energy"].value > quiet_attrs["energy"].value


def test_energy_bounds(db_conn: sqlite3.Connection, tmp_path: Path) -> None:
    """Test 11: across a 30-file synthetic library every energy is in [1, 10]."""
    sr = 22050
    rng = np.random.default_rng(42)
    source = f"{energy_mod.EnergyAnalyzer.name}:{energy_mod.EnergyAnalyzer.version}"

    for idx in range(30):
        tid = f"trk-bounds-{idx:02d}"
        queries.insert_track(
            db_conn,
            Track(
                track_id=tid,
                path=tmp_path / f"bounds_{idx:02d}.wav",
                content_hash=f"sha256:bounds-{idx:02d}",
            ),
        )
        amp = float(rng.uniform(0.01, 0.9))
        freq = float(rng.uniform(110.0, 660.0))
        hf_amp = float(rng.uniform(0.0, 0.6))
        y = _make_pulse_signal(amp=amp, freq=freq, hf_amp=hf_amp, sr=sr)
        feats = energy_mod.features(y, sr, beat_period_s=0.5)
        for name, val in feats.items():
            queries.upsert_attribute(db_conn, tid, measured(name, val, source))

    res = energy_mod.finalize(db_conn)
    assert res["computed"] == 30
    assert res["reason"] is None

    for idx in range(30):
        attrs = queries.get_attributes(db_conn, f"trk-bounds-{idx:02d}")
        e = attrs["energy"].value
        assert isinstance(e, int)
        assert 1 <= e <= 10
