"""Proof runs: a directory that lives for the length of a proof, not one second longer.

A bench that renders real audio writes gigabytes. ``bench/real_proof.py`` used to default its
output to ``/tmp/djset-proof`` and leave it there; five forgotten runs reached 2.69 GB before
anybody noticed, because ``/tmp`` is only cleaned by a reboot and this Mac does not reboot.

So the directory is now the benchmark's own lifetime: created on entry, deleted on exit, and
deleted just the same when the body raises — a crash is exactly when a proof directory is
most likely to be orphaned, so "it failed" must not mean "it leaked".

Keeping a run is a decision, never an accident: pass ``keep=True``, say why in
``keep_reason``, or set ``DJSET_KEEP_PROOFS=1`` for a session. Kept runs live under
``PROOF_ROOT`` (``$DJSET_PROOF_ROOT``, else ``~/Music/djset-proofs``) where
``djset proofs list`` and ``djset proofs purge`` can see them. Purge refuses to touch anything
whose *resolved* path is not under that root, so a symlink planted inside the root cannot turn
a cleanup into a deletion somewhere else, and sizes come from ``os.lstat`` — a proof directory
is measured and removed as itself, never through a link that leaves the tree.
"""

from __future__ import annotations

import os
import shutil
import stat
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

ENV_ROOT = "DJSET_PROOF_ROOT"
ENV_KEEP = "DJSET_KEEP_PROOFS"

#: Where kept runs land when neither the caller nor the environment names a root.
PROOF_ROOT = Path(
    os.environ.get(ENV_ROOT) or (Path.home() / "Music" / "djset-proofs")
).expanduser()

_FALSEY = ("", "0", "false", "no", "off")


def proof_root() -> Path:
    """The root in force right now.

    Read at call time, not only at import, so a test (or a shell that exports
    ``DJSET_PROOF_ROOT`` after this module was loaded) repoints every command at once.
    """
    override = os.environ.get(ENV_ROOT)
    return Path(override).expanduser() if override else PROOF_ROOT


def human_bytes(count: float) -> str:
    """Bytes as a person reads them: ``512.3 MB``, not ``537165824``."""
    value = float(count)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if value < 1024 or unit == "TB":
            return f"{value:.0f} {unit}" if unit == "B" else f"{value:.1f} {unit}"
        value /= 1024
    return f"{value:.1f} TB"  # unreachable, kept so the loop cannot fall through silently


def dir_bytes(path: str | Path) -> int:
    """Total size of a tree, from ``os.lstat``, without following a single symlink.

    A symlink is counted as nothing and never descended: following links is how a size
    measurement (and, one function down, a deletion) escapes the tree it was pointed at.
    """
    total = 0
    stack = [Path(path)]
    while stack:
        current = stack.pop()
        try:
            info = os.lstat(current)
        except OSError:
            continue
        if stat.S_ISLNK(info.st_mode):
            continue
        if stat.S_ISDIR(info.st_mode):
            try:
                with os.scandir(current) as entries:
                    for entry in entries:
                        stack.append(Path(entry.path))
            except OSError:
                continue
        else:
            total += info.st_size
    return total


def _remove_tree(path: Path) -> None:
    """Delete one entry: unlink a link or a file, ``rmtree`` a real directory."""
    if os.path.islink(path):
        os.unlink(path)
    elif path.is_dir():
        shutil.rmtree(path)
    else:
        os.unlink(path)


def _slug(label: str) -> str:
    cleaned = "".join(c if (c.isalnum() or c in "-_") else "-" for c in label.strip())
    return cleaned.strip("-") or "proof"


def _is_under(path: Path, root: Path) -> bool:
    return path == root or root in path.parents


class ProofRun:
    """A stamped run directory that deletes itself on exit.

        with ProofRun("real-proof") as run:
            render(out=run.path)
        # run.path is gone, and stdout says how long it took and how many bytes came back

    ``keep=True`` (or ``DJSET_KEEP_PROOFS`` set to anything but 0/false/no/off) leaves the
    directory in place for a human to listen to, and says so with ``keep_reason``.
    """

    def __init__(
        self,
        label: str = "proof",
        *,
        keep: bool = False,
        keep_reason: str | None = None,
        root: str | Path | None = None,
    ) -> None:
        self.label = _slug(label)
        self.keep = keep
        self.keep_reason = keep_reason
        self.root = Path(root).expanduser() if root is not None else proof_root()
        self.path: Path | None = None
        self.seconds = 0.0
        self.bytes = 0
        self._started = 0.0

    # -- context manager -------------------------------------------------------------------

    def __enter__(self) -> "ProofRun":
        self._started = time.perf_counter()
        self.root.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        base = self.root / f"{stamp}-{self.label}"
        path, n = base, 1
        while os.path.lexists(path):
            n += 1
            path = Path(f"{base}-{n}")
        path.mkdir()
        self.path = path
        return self

    def __exit__(self, exc_type, exc, tb) -> bool:
        self.seconds = time.perf_counter() - self._started
        path = self.path
        if path is None or not os.path.lexists(path):
            print(f"proof {self.label}: {self.seconds:.1f}s, nothing left to clean")
            return False

        self.bytes = dir_bytes(path)
        if self._keep_requested():
            why = f" — {self.keep_reason}" if self.keep_reason else ""
            print(
                f"proof {self.label}: {self.seconds:.1f}s, kept "
                f"{human_bytes(self.bytes)} at {path}{why}"
            )
            return False

        try:
            _remove_tree(path)
        except OSError as exc:
            print(
                f"proof {self.label}: {self.seconds:.1f}s, could not remove {path}: {exc}"
            )
            return False
        print(
            f"proof {self.label}: {self.seconds:.1f}s, released "
            f"{human_bytes(self.bytes)} ({path})"
        )
        return False  # never swallow the body's exception: cleanup is not error handling

    def _keep_requested(self) -> bool:
        if self.keep:
            return True
        return os.environ.get(ENV_KEEP, "").strip().lower() not in _FALSEY


def list_runs(root: str | Path | None = None) -> list[tuple[Path, int, float]]:
    """Every proof run under the root as ``(path, bytes, age_hours)``, newest first."""
    base = Path(root).expanduser() if root is not None else proof_root()
    if not base.is_dir():
        return []
    now = time.time()
    runs: list[tuple[Path, int, float]] = []
    with os.scandir(base) as entries:
        for entry in entries:
            try:
                info = os.lstat(entry.path)
            except OSError:
                continue
            if stat.S_ISLNK(info.st_mode) or not stat.S_ISDIR(info.st_mode):
                continue
            runs.append(
                (Path(entry.path), dir_bytes(entry.path), max(0.0, (now - info.st_mtime) / 3600.0))
            )
    runs.sort(key=lambda row: row[2])
    return runs


def purge_runs(
    root: str | Path | None = None,
    older_than_hours: float = 0.0,
    dry_run: bool = False,
    protect: Iterable[str | Path] = (),
) -> dict[str, Any]:
    """Delete proof runs under the root, and only ever under the root.

    Returns ``{root, removed, skipped, bytes, dry_run}``: ``removed`` is a list of paths,
    ``skipped`` a list of ``{path, reason}`` so a refusal says why, ``bytes`` what was (or,
    with ``dry_run``, would be) freed. ``protect`` names runs to spare; anything whose
    resolved path escapes the root is skipped regardless, which is what stops a symlink from
    turning a cleanup into an unrelated deletion.
    """
    base = Path(root).expanduser() if root is not None else proof_root()
    result: dict[str, Any] = {
        "root": str(base),
        "removed": [],
        "skipped": [],
        "bytes": 0,
        "dry_run": bool(dry_run),
    }
    if not base.is_dir():
        return result

    base_real = base.resolve()
    protected = {Path(p).expanduser().resolve() for p in protect}
    now = time.time()
    with os.scandir(base) as entries:
        candidates = sorted((Path(entry.path) for entry in entries), key=lambda p: p.name)

    for candidate in candidates:
        try:
            info = os.lstat(candidate)
        except OSError:
            continue
        resolved = candidate.resolve()
        if not _is_under(resolved, base_real):
            result["skipped"].append(
                {"path": str(candidate), "reason": "resolves outside the root"}
            )
            continue
        if resolved in protected or candidate.resolve() in protected:
            result["skipped"].append({"path": str(candidate), "reason": "protected"})
            continue
        age_hours = max(0.0, (now - info.st_mtime) / 3600.0)
        if age_hours < older_than_hours:
            result["skipped"].append(
                {"path": str(candidate), "reason": f"{age_hours:.2f}h old, younger than {older_than_hours:g}h"}
            )
            continue

        size = dir_bytes(candidate)
        if not dry_run:
            try:
                _remove_tree(candidate)
            except OSError as exc:
                result["skipped"].append(
                    {"path": str(candidate), "reason": f"could not remove: {exc}"}
                )
                continue
        result["removed"].append(str(candidate))
        result["bytes"] += size
    return result
