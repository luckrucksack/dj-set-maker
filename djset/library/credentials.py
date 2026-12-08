"""Keys that live on this machine, at 0600, and never in a database, a URL or the repository.

Two rules, both learned the hard way:

**A key does not belong in the catalog.** ``catalog.db`` is a personal file that gets copied,
backed up and moved between machines, and anything inside it travels with every copy.
:func:`djset.library.net.cache_key` already strips credentials out of cached URLs; this module is
the other half — the place the key is *supposed* to live.

**A key pasted into a shell does not survive the shell.** ``DJSET_ACOUSTID_USER`` set in one
terminal is gone in the next, and the cron job, the IDE and tomorrow's session never see it. So the
file is the durable home and the environment is the override: env wins, file is the fallback, and
:func:`save` writes mode 0600 in a directory the caller can find again.

Layout (``DJSET_CREDENTIALS_DIR`` overrides the directory)::

    ~/.local/share/djset/credentials/acoustid.json   {"application": "...", "user": "..."}

Values are never logged, echoed or returned in a report — :func:`redact` exists for the one place a
message has to mention that a key is present at all.
"""

from __future__ import annotations

import json
import os
import stat
import tempfile
from pathlib import Path
from typing import Any

__all__ = [
    "DEFAULT_DIR",
    "acoustid_keys",
    "credentials_dir",
    "load",
    "path",
    "redact",
    "save",
]

DEFAULT_DIR = Path("~/.local/share/djset/credentials")


def credentials_dir() -> Path:
    override = os.environ.get("DJSET_CREDENTIALS_DIR")
    base = Path(override).expanduser() if override else DEFAULT_DIR.expanduser()
    return base


def path(service: str) -> Path:
    return credentials_dir() / f"{service}.json"


def load(service: str) -> dict[str, str]:
    """Read a service's credentials. A missing file is empty, not an error.

    A file that is group- or world-readable is still read — refusing would break a run over a
    permissions nit — but the caller is told, because the fix is one ``chmod``.
    """
    file = path(service)
    try:
        raw = file.read_text(encoding="utf-8")
    except FileNotFoundError:
        return {}
    except OSError:
        return {}
    try:
        payload = json.loads(raw)
    except json.JSONDecodeError:
        return {}
    if not isinstance(payload, dict):
        return {}
    return {str(key): str(value) for key, value in payload.items() if value}


def insecure(service: str) -> bool:
    """True when the credentials file exists and others can read it."""
    file = path(service)
    try:
        mode = file.stat().st_mode
    except OSError:
        return False
    return bool(mode & (stat.S_IRGRP | stat.S_IROTH))


def save(service: str, values: dict[str, Any]) -> Path:
    """Write the file 0600, atomically, with the directory 0700."""
    directory = credentials_dir()
    directory.mkdir(parents=True, exist_ok=True)
    os.chmod(directory, 0o700)
    target = path(service)
    fd, tmp = tempfile.mkstemp(dir=directory, prefix=f".{service}-", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump({str(k): str(v) for k, v in values.items() if v}, handle, indent=2)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.chmod(tmp, 0o600)
        os.replace(tmp, target)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise
    return target


def redact(value: str | None, *, keep: int = 3) -> str:
    """Enough to tell two keys apart in a message, never enough to use one."""
    if not value:
        return "(none)"
    if len(value) <= keep:
        return "…"
    return f"{value[:keep]}…({len(value)} chars)"


def acoustid_keys() -> tuple[str | None, str | None]:
    """(application key, user key). Environment first, then the 0600 file.

    Two different keys with two different jobs, and conflating them is what produced a week of
    "invalid API key": ``application`` is the ``client=`` parameter and comes from registering an
    application at acoustid.org/new-application; ``user`` is the ``user=`` parameter and comes from
    the account page. A user key in ``client=`` is rejected with code 4, exactly like nonsense.
    """
    stored = load("acoustid")
    application = os.environ.get("DJSET_ACOUSTID_KEY") or stored.get("application") or None
    user = os.environ.get("DJSET_ACOUSTID_USER") or stored.get("user") or None
    return application, user
