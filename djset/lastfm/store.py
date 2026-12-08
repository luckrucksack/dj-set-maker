"""Where his listening history lives: outside the working tree, always.

The repo is public and MIT. Scrobbles are neither. Everything this module writes goes under
``~/.local/share/djset/lastfm/`` (override with ``DJSET_LASTFM_DIR``), beside the taste
ledger, which set the precedent: his data sits with his library, the code sits with the code.

    scrobbles.ndjson   append-only, one normalized play per line, deduped on artist+track+uts
    loved.json         full rewrite every sync (a loved list can shrink; appending cannot)
    config.json        {"user": …, "api_key": …, "mode": …}, mode 600

Append-only for plays because a play is an event: nothing about last night's listen changes
when tonight's is added. Full-rewrite for loved because "loved" is a current state, not an
event — un-loving a track has to be able to remove it.
"""

from __future__ import annotations

import json
import os
import tempfile
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

from djset.errors import LastfmError

from .records import Scrobble

__all__ = [
    "Config",
    "append_scrobbles",
    "config_path",
    "default_dir",
    "last_uts",
    "load_config",
    "loved_path",
    "read_loved",
    "read_scrobbles",
    "save_config",
    "scrobbles_path",
    "write_loved",
]

_SCHEMA = 1


def default_dir() -> Path:
    base = os.environ.get("DJSET_LASTFM_DIR")
    if base:
        return Path(base).expanduser()
    return Path.home() / ".local" / "share" / "djset" / "lastfm"


def scrobbles_path(base: Path | None = None) -> Path:
    return (base or default_dir()) / "scrobbles.ndjson"


def loved_path(base: Path | None = None) -> Path:
    return (base or default_dir()) / "loved.json"


def config_path(base: Path | None = None) -> Path:
    return (base or default_dir()) / "config.json"


@dataclass(frozen=True, slots=True)
class Config:
    """The one thing the transport needs that is not in the repo: who to read for.

    ``user`` has no default anywhere in this package: a username baked into public code is
    personal data in a public repo, so the first sync must be told who it is reading for.
    There is no key slot — Last.fm gates key creation behind Pro, the proxy needs no key, and
    an empty field for a credential nobody will ever fill is a trap, not an option.

    ``complete`` is the sync's own honesty flag. ``scrobbles.ndjson`` can be a partial history
    (``--max-pages`` exists for smoke tests), and an incremental sync from the newest stored
    play would then *never* fetch the older ones — the store would look finished forever.
    So the floor is only trusted once a sync has read the history to the end.
    """

    user: str | None = None
    complete: bool = False

    def to_json(self) -> dict[str, Any]:
        return {"schema": _SCHEMA, "user": self.user, "complete": self.complete}


def load_config(base: Path | None = None) -> Config:
    path = config_path(base)
    if not path.exists():
        return Config()
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise LastfmError(f"{path} is not valid JSON: {exc}") from exc
    return Config(user=raw.get("user") or None, complete=bool(raw.get("complete")))


def _write_private(path: Path, text: str) -> None:
    """Write-then-rename, 0600 from the first byte.

    ``mkstemp`` creates the file 0600, so there is no window in which a key exists on disk
    world-readable. Renaming over the target also means a crash cannot leave half a config.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}-", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(text)
            fh.flush()
            os.fsync(fh.fileno())
        os.chmod(tmp, 0o600)
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def save_config(config: Config, base: Path | None = None) -> Path:
    path = config_path(base)
    _write_private(path, json.dumps(config.to_json(), indent=2) + "\n")
    return path


def read_scrobbles(base: Path | None = None) -> list[Scrobble]:
    """Read the store. A malformed line is a hard error, never a skipped one.

    Skipping would make a corrupt file look like a shorter history, and the next incremental
    sync would then re-fetch from a too-early ``from`` and hide the problem further.
    """
    path = scrobbles_path(base)
    if not path.exists():
        return []
    out: list[Scrobble] = []
    with path.open(encoding="utf-8") as fh:
        for lineno, line in enumerate(fh, 1):
            line = line.strip()
            if not line:
                continue
            try:
                out.append(Scrobble.from_json(json.loads(line)))
            except (json.JSONDecodeError, KeyError, TypeError, ValueError) as exc:
                raise LastfmError(f"{path}:{lineno} is not a scrobble record: {exc}") from exc
    return out


def last_uts(base: Path | None = None) -> int:
    """The newest timestamp already stored — the floor for an incremental sync."""
    return max((s.uts for s in read_scrobbles(base)), default=0)


def append_scrobbles(
    new: Iterable[Scrobble], base: Path | None = None
) -> tuple[int, int]:
    """Append the plays not already stored. Returns ``(added, duplicates)``.

    The batch is deduped against the file *and* against itself, and written in timestamp
    order so the file reads as a history. The tail check is deliberate: a file that does not
    end in a newline was cut off mid-write, and appending to it would glue two records into
    one unparseable line.
    """
    path = scrobbles_path(base)
    existing = read_scrobbles(base)
    seen = {s.key for s in existing}

    batch: list[Scrobble] = []
    duplicates = 0
    for scrobble in new:
        if scrobble.key in seen:
            duplicates += 1
            continue
        seen.add(scrobble.key)
        batch.append(scrobble)
    if not batch:
        return 0, duplicates

    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists() and path.stat().st_size:
        with path.open("rb") as fh:
            fh.seek(-1, os.SEEK_END)
            if fh.read(1) != b"\n":
                raise LastfmError(
                    f"{path} does not end with a newline — it was cut off mid-write. "
                    f"Repair it (or move it aside) before syncing again."
                )
    # 0600 from the first byte: the plays are his listening history, not a shared file.
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        for scrobble in sorted(batch):
            fh.write(json.dumps(scrobble.to_json(), sort_keys=True) + "\n")
        fh.flush()
        os.fsync(fh.fileno())
    return len(batch), duplicates


def write_loved(
    tracks: list[Scrobble],
    *,
    user: str,
    synced_at: str | None = None,
    base: Path | None = None,
) -> Path:
    """Rewrite ``loved.json`` in full, because a loved list is state and can shrink."""
    path = loved_path(base)
    stamp = synced_at or datetime.now(timezone.utc).isoformat(timespec="seconds")
    payload = {
        "schema": _SCHEMA,
        "user": user,
        "synced_at": stamp,
        "total": len(tracks),
        "tracks": [t.to_json() for t in sorted(tracks)],
    }
    _write_private(path, json.dumps(payload, indent=1, sort_keys=True) + "\n")
    return path


def read_loved(base: Path | None = None) -> dict[str, Any]:
    path = loved_path(base)
    if not path.exists():
        return {"schema": _SCHEMA, "user": None, "synced_at": None, "total": 0, "tracks": []}
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise LastfmError(f"{path} is not valid JSON: {exc}") from exc
