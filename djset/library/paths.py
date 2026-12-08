"""Where the catalog lives: outside the repo, because it is Chris's library.

Same rule the Last.fm store follows (``djset/lastfm/store.py``): personal data never enters
this tree. The catalog is a SQLite file plus one sidecar JSON per *content hash*, both under
``~/.local/share/djset/library/`` unless ``DJSET_LIBRARY_HOME`` points somewhere else — which
is what the tests use, so no test can ever write into the real catalog.

Sidecars are keyed by content hash, not by path, on purpose. A file that moves (a drive
remounts as ``/Volumes/Archive 1`` instead of ``/Volumes/Archive``) keeps its metadata, and a
byte-identical second copy reads the same sidecar without a second network round trip.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

__all__ = ["LibraryPaths", "library_home"]

#: Environment override, used by the test suite and by anyone who wants the catalog on
#: another volume. One variable, resolved once, so there is no second config file to drift.
ENV_HOME = "DJSET_LIBRARY_HOME"


@dataclass(frozen=True, slots=True)
class LibraryPaths:
    """Every path the library module writes to, derived from one home directory."""

    home: Path

    @property
    def catalog(self) -> Path:
        return self.home / "catalog.db"

    @property
    def sidecars(self) -> Path:
        return self.home / "sidecars"

    @property
    def plans(self) -> Path:
        return self.home / "plans"

    @property
    def logs(self) -> Path:
        return self.home / "logs"

    @property
    def models(self) -> Path:
        """Model weights for the optional embedding backends: never in the repo."""
        return self.home / "models"

    def sidecar(self, content_hash: str) -> Path:
        """Two-level fan-out so 6,500 files do not become one 6,500-entry directory."""
        digest = content_hash.strip().lower()
        if len(digest) < 4:
            raise ValueError(f"not a content hash: {content_hash!r}")
        return self.sidecars / digest[:2] / f"{digest}.json"

    def ensure(self) -> LibraryPaths:
        for directory in (self.home, self.sidecars, self.plans, self.logs):
            directory.mkdir(parents=True, exist_ok=True)
        return self


def library_home(explicit: Path | str | None = None) -> Path:
    """Resolve the catalog home: explicit argument, then env, then the XDG default."""
    if explicit is not None:
        return Path(explicit).expanduser()
    if env := os.environ.get(ENV_HOME):
        return Path(env).expanduser()
    return Path.home() / ".local" / "share" / "djset" / "library"


def paths(explicit: Path | str | None = None) -> LibraryPaths:
    return LibraryPaths(home=library_home(explicit))
