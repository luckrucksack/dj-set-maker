"""The engine: modules in order, streamed in blocks, then the master bus.

Three things this file is careful about.

**Block invariance.** The module chain is processed in blocks of ``block_frames`` with each
module's state carried across calls. For the nine streaming modules the result is *bit-identical*
to processing the whole array at once — `sosfilt` with ``zi``, a one-pole envelope and a
sample-and-hold all see the same arithmetic in the same order. The test asserts equality, not
"close enough". The two whole-buffer modules (granular, stretch) are named in the survey and in
their docstrings: a grain and a phase vocoder both need to read ahead.

**Constant memory per module.** Nothing in the streaming path allocates a signal-sized temporary:
the output array plus one block plus the module states. A ten-module chain costs what a one-module
chain costs, which is measured in `test_effects_engine.py` with ``ru_maxrss``.

**The master bus is measured, never trusted.** Loudness comes from the streaming BS.1770 meter,
true peak from the same oversampled meter the limiter uses, and the final numbers are read back
off the rendered audio by ``djset.render.measure`` — two independent meters agreeing is the
evidence, and the report prints both.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable, Sequence

import numpy as np

from djset.core.units import db_to_gain
from djset.mix.dsp import limit, true_peak_db

from .chain import Chain, Module as ChainModule
from .meter import LoudnessMeter
from .modules import build_module

__all__ = [
    "DEFAULT_BLOCK_FRAMES",
    "MasterReport",
    "ModuleReport",
    "RenderReport",
    "RenderResult",
    "apply_file",
    "render_chain",
]

#: 65536 frames is 1.5 s at 44.1 kHz: big enough that per-block overhead is noise, small enough
#: that a block plus its float64 filter state stays in cache.
DEFAULT_BLOCK_FRAMES = 65536

#: A chain may not ring for longer than this after the input ends, whatever its reverbs claim.
MAX_TAIL_S = 10.0


# --------------------------------------------------------------------------- reports
@dataclass(frozen=True)
class ModuleReport:
    """What one stage did, in numbers. ``change_db`` is the RMS change through the stage."""

    type: str
    peak_db: float
    rms_db: float
    change_db: float

    def as_dict(self) -> dict:
        return {
            "type": self.type,
            "peak_db": round(self.peak_db, 2),
            "rms_db": round(self.rms_db, 2),
            "change_db": round(self.change_db, 2),
        }


@dataclass(frozen=True)
class MasterReport:
    """The master bus, before and after. Every field is measured, none is assumed."""

    lufs_in: float | None
    lufs_out: float | None
    lufs_target: float | None
    true_peak_in: float
    true_peak_out: float
    gain_db: float
    limiter: bool
    limiter_gr_db: float
    ceiling_db: float

    def as_dict(self) -> dict:
        def r(v: float | None) -> float | None:
            return None if v is None else round(v, 2)

        return {
            "lufs_in": r(self.lufs_in),
            "lufs_out": r(self.lufs_out),
            "lufs_target": r(self.lufs_target),
            "true_peak_in": r(self.true_peak_in),
            "true_peak_out": r(self.true_peak_out),
            "gain_db": r(self.gain_db),
            "limiter": self.limiter,
            "limiter_gr_db": r(self.limiter_gr_db),
            "ceiling_db": r(self.ceiling_db),
        }


@dataclass(frozen=True)
class RenderReport:
    """Everything a render can say about itself, in one object."""

    sr: int
    frames: int
    duration_s: float
    chain_name: str | None
    chain_fingerprint: str
    streaming: bool
    modules: tuple[ModuleReport, ...]
    master: MasterReport
    warnings: tuple[str, ...] = ()
    verified: dict | None = None
    source: str | None = None
    output: str | None = None

    def as_dict(self) -> dict:
        out = {
            "sr": self.sr,
            "frames": self.frames,
            "duration_s": round(self.duration_s, 3),
            "chain": {"name": self.chain_name, "fingerprint": self.chain_fingerprint},
            "streaming": self.streaming,
            "modules": [m.as_dict() for m in self.modules],
            "master": self.master.as_dict(),
            "warnings": list(self.warnings),
        }
        if self.verified is not None:
            out["verified"] = self.verified
        if self.source is not None:
            out["source"] = self.source
        if self.output is not None:
            out["output"] = self.output
        return out


@dataclass
class RenderResult:
    audio: np.ndarray
    report: RenderReport


# --------------------------------------------------------------------------- meters
class _Accumulator:
    """Peak and RMS over a stream, in O(1) memory."""

    __slots__ = ("peak", "sum_sq", "count")

    def __init__(self) -> None:
        self.peak = 0.0
        self.sum_sq = 0.0
        self.count = 0

    def push(self, x: np.ndarray) -> None:
        if x.size == 0:
            return
        self.peak = max(self.peak, float(np.max(np.abs(x))))
        self.sum_sq += float(np.sum(np.square(x, dtype=np.float64)))
        self.count += int(x.size)

    @property
    def peak_db(self) -> float:
        return 20.0 * math.log10(max(self.peak, 1e-9))

    @property
    def rms_db(self) -> float:
        if self.count == 0:
            return -180.0
        return 10.0 * math.log10(max(self.sum_sq / self.count, 1e-18))


def _lufs_of(x: np.ndarray, sr: int, block_frames: int = DEFAULT_BLOCK_FRAMES) -> float | None:
    """Integrated loudness through the streaming meter, in blocks."""
    meter = LoudnessMeter(sr, x.shape[1])
    for start in range(0, x.shape[0], block_frames):
        meter.push(x[start : start + block_frames])
    return meter.integrated_loudness()


# --------------------------------------------------------------------------- engine
def render_chain(
    audio: np.ndarray,
    sr: int,
    chain: Chain,
    *,
    block_frames: int = DEFAULT_BLOCK_FRAMES,
) -> RenderResult:
    """Run ``chain`` over ``audio`` and return the audio plus a measured report.

    ``audio`` is float32 ``(frames, channels)`` or ``(frames,)``. The output is float32 with the
    same channel count; only a ``stretch`` module changes the frame count.
    """
    x = np.asarray(audio, dtype=np.float32)
    if x.ndim == 1:
        x = x[:, None]
    if x.size == 0:
        raise ValueError("cannot render an empty signal")
    if not np.all(np.isfinite(x)):
        raise ValueError("input contains NaN or inf; the chain would spread it through every stage")

    modules: list[tuple[str, Any]] = []
    for spec in chain.audio_modules():
        module = build_module(spec.type, spec.resolved())
        module.prepare(sr, x.shape[1])
        modules.append((spec.type, module))

    streaming = all(not module.whole_buffer for _, module in modules)
    if streaming:
        out, reports = _run_streaming(x, sr, modules, block_frames)
    else:
        out, reports = _run_whole(x, sr, modules)

    out, master_report, warnings = _master(out, sr, chain.master_params(), block_frames)
    # A module that had to substitute a parameter (a filter above this rate's Nyquist) says so
    # here, ahead of the master bus's own warnings, so the render never claims to have done
    # something it clamped.
    warnings = [
        f"{name}: {note}" for name, module in modules for note in getattr(module, "notes", ())
    ] + warnings
    report = RenderReport(
        sr=int(sr),
        frames=int(out.shape[0]),
        duration_s=float(out.shape[0]) / sr,
        chain_name=chain.name,
        chain_fingerprint=chain.fingerprint(),
        streaming=streaming,
        modules=tuple(reports),
        master=master_report,
        warnings=tuple(warnings),
    )
    return RenderResult(out, report)


def _run_streaming(
    x: np.ndarray, sr: int, modules: list[tuple[str, Any]], block_frames: int
) -> tuple[np.ndarray, list[ModuleReport]]:
    n, channels = x.shape
    tail = sum(module.tail_frames() for _, module in modules)
    tail = min(tail, int(MAX_TAIL_S * sr))
    total = n + tail
    out = np.empty((total, channels), dtype=np.float32)
    accs = [_Accumulator() for _ in modules]

    block_frames = max(1024, int(block_frames))
    for start in range(0, total, block_frames):
        stop = min(start + block_frames, total)
        if stop <= n:
            block = x[start:stop]
        elif start >= n:
            block = np.zeros((stop - start, channels), dtype=np.float32)
        else:
            block = np.concatenate(
                [x[start:n], np.zeros((stop - n, channels), dtype=np.float32)], axis=0
            )
        y = block
        for i, (_, module) in enumerate(modules):
            y = module.process(y)
            accs[i].push(y)
        out[start:stop] = y

    reports = []
    prev_rms = _signal_rms_db(x)
    for (kind, _), acc in zip(modules, accs):
        reports.append(
            ModuleReport(
                type=kind,
                peak_db=acc.peak_db,
                rms_db=acc.rms_db,
                change_db=acc.rms_db - prev_rms,
            )
        )
        prev_rms = acc.rms_db
    return out, reports


def _run_whole(
    x: np.ndarray, sr: int, modules: list[tuple[str, Any]]
) -> tuple[np.ndarray, list[ModuleReport]]:
    y = x
    reports: list[ModuleReport] = []
    prev_rms = _signal_rms_db(x)
    for kind, module in modules:
        y = np.asarray(module.process(y), dtype=np.float32)
        peak = 20.0 * math.log10(max(float(np.max(np.abs(y))), 1e-9)) if y.size else -180.0
        rms = _signal_rms_db(y)
        reports.append(ModuleReport(type=kind, peak_db=peak, rms_db=rms, change_db=rms - prev_rms))
        prev_rms = rms
    return y, reports


def _signal_rms_db(x: np.ndarray) -> float:
    if x.size == 0:
        return -180.0
    return 10.0 * math.log10(max(float(np.mean(np.square(x, dtype=np.float64))), 1e-18))


def _master(
    x: np.ndarray, sr: int, params: dict, block_frames: int
) -> tuple[np.ndarray, MasterReport, list[str]]:
    """Gain to the loudness target, then the true-peak ceiling. Measured on both sides."""
    warnings: list[str] = []
    target = params["lufs"]
    ceiling = float(params["true_peak_db"])
    lufs_in = _lufs_of(x, sr, block_frames)
    tp_in = true_peak_db(x, sr)

    gain_db = 0.0
    capped = False
    if target is not None and lufs_in is not None:
        gain_db = float(target) - float(lufs_in)
        # A peaky signal reaches the ceiling long before it reaches the loudness target, and the
        # limiter then squashes whatever is left over. Chasing the number that way is how a
        # flavour ends up "loud and flat": 6.5 dB of gain reduction on a 60s brass mix. The gain
        # stops at the cap and the file lands short, which the report says out loud.
        max_gr = float(params.get("max_gr_db", 3.0))
        if params["limiter"] and max_gr >= 0.0:
            needed = (tp_in + gain_db) - ceiling
            if needed > max_gr + 1e-9:
                gain_db = ceiling + max_gr - tp_in
                capped = True
                warnings.append(
                    f"limiter cap: reaching {float(target):.1f} LUFS needs {needed:.1f} dB of "
                    f"gain reduction; the gain stops at {gain_db:+.1f} dB (cap {max_gr:.1f} dB) "
                    f"rather than squash the material"
                )

    out = x
    limiter_used = False
    gr = 0.0
    tp_after = tp_in + gain_db
    if gain_db != 0.0:
        out = (x * db_to_gain(gain_db)).astype(np.float32)

    if tp_after > ceiling + 1e-6:
        if params["limiter"]:
            result = limit(out, sr, ceiling_db=ceiling)
            out = np.asarray(result.audio, dtype=np.float32)
            gr = float(result.gain_reduction_db)
            tp_after = float(result.true_peak_db)
            limiter_used = True
            warnings.append(
                f"limiter engaged: {abs(gr):.1f} dB of gain reduction to hold {ceiling:.1f} dBTP"
            )
        else:
            trim = ceiling - tp_after
            out = (out * db_to_gain(trim)).astype(np.float32)
            gain_db += trim
            tp_after = true_peak_db(out, sr)
            if trim < -0.05:
                message = f"limiter off: trimmed {abs(trim):.1f} dB so the ceiling holds"
                if target is not None:
                    message += f"; loudness lands {abs(trim):.1f} LU below target"
                warnings.append(message)

    lufs_out = _lufs_of(out, sr, block_frames)
    if (
        not capped
        and target is not None
        and lufs_out is not None
        and abs(lufs_out - float(target)) > 0.5
    ):
        warnings.append(
            f"loudness shortfall: {lufs_out:.1f} LUFS against a {float(target):.1f} LUFS target "
            f"(the ceiling, not the gain, is what stopped it)"
        )

    report = MasterReport(
        lufs_in=lufs_in,
        lufs_out=lufs_out,
        lufs_target=None if target is None else float(target),
        true_peak_in=tp_in,
        true_peak_out=tp_after,
        gain_db=gain_db,
        limiter=limiter_used,
        limiter_gr_db=gr,
        ceiling_db=ceiling,
    )
    return out, report, warnings


# --------------------------------------------------------------------------- file path
def _native_sr(path: Path) -> int:
    """The file's own sample rate, so a 22 kHz preview is not upsampled for no reason."""
    from djset.decode import _probe_sr

    return _probe_sr(path) or 44100


def write_audio(audio: np.ndarray, sr: int, dst: str | Path, *, fmt: str = "wav24",
                project_id: str = "") -> dict:
    """Write through ``djset.mix.export`` so bit depth and dither are decided in one place.

    The rack renders float32 and hands the export module a float WAV spool; the spool is removed
    whatever happens. Writing PCM directly here would be a second opinion about dithering.
    """
    import soundfile as sf

    from djset.mix.export import export

    out_path = Path(dst).expanduser()
    out_path.parent.mkdir(parents=True, exist_ok=True)
    spool = out_path.with_name(out_path.stem + ".render.wav")
    sf.write(str(spool), np.asarray(audio, dtype=np.float32), sr, subtype="FLOAT")
    try:
        return export(spool, out_path, fmt=fmt, project_id=project_id)
    finally:
        spool.unlink(missing_ok=True)


def apply_file(
    src: str | Path,
    dst: str | Path,
    chain: Chain,
    *,
    sr: int | None = None,
    fmt: str = "wav24",
    verify: bool = True,
    block_frames: int = DEFAULT_BLOCK_FRAMES,
) -> RenderReport:
    """Decode ``src``, run the chain, write ``dst``, and read the result back.

    ``verify`` re-measures the written file with ``djset.render.measure`` — the reference
    ``pyloudnorm`` meter — so the report carries two independent loudness numbers. If they
    disagree, the report says so instead of picking one.
    """
    import soundfile as sf

    from djset.decode import decode_audio

    source = Path(src).expanduser()
    if not source.is_file():
        raise FileNotFoundError(f"no such audio file: {source}")
    rate = int(sr) if sr else _native_sr(source)
    audio = decode_audio(source, rate, channels=2)
    result = render_chain(audio, rate, chain, block_frames=block_frames)

    out_path = Path(dst).expanduser()
    info = write_audio(result.audio, rate, out_path, fmt=fmt, project_id=chain.fingerprint())

    report = result.report
    if verify:
        from djset.render.measure import measure

        read_back, read_sr = sf.read(str(out_path), dtype="float32", always_2d=True)
        m = measure(read_back, read_sr)
        verified = {
            "pyloudnorm_lufs": None if m.lufs is None else round(m.lufs, 2),
            "dsp_true_peak_db": round(m.true_peak_db, 2),
            "sample_peak_db": round(m.sample_peak_db, 2),
            "clipped_samples": m.clipped_samples,
            "lufs_agreement_lu": (
                None
                if m.lufs is None or report.master.lufs_out is None
                else round(abs(m.lufs - report.master.lufs_out), 2)
            ),
            "file_bytes": info["size_bytes"],
            "format": info["format"],
            "sr": read_sr,
        }
        report = RenderReport(
            **{
                **report.__dict__,
                "verified": verified,
                "source": str(source),
                "output": str(out_path),
            }
        )
    return report
