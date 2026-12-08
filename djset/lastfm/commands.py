"""Sync and status: the two things a person actually runs.

``sync`` is incremental by default. It asks Last.fm for plays newer than the newest stored
one, appends what is new, then rewrites the loved list (which is state, not a log). A second
run with nothing new costs one request and adds nothing — that is the property the tests pin.

``status`` answers from disk, never from the network: counts, the date range, where the files
are, and whether the stored history is the whole account. A status command that needs the
internet to tell you what you have is a status command that lies when the internet is down.
"""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from djset.errors import LastfmError

from .client import LastfmClient
from .records import Scrobble
from .store import (
    Config,
    append_scrobbles,
    config_path,
    default_dir,
    last_uts,
    load_config,
    loved_path,
    read_loved,
    read_scrobbles,
    save_config,
    scrobbles_path,
    write_loved,
)
from .transport import ProxyTransport, Transport

__all__ = ["UNDATED_FLOOR", "iso", "status", "sync"]

#: Anything stamped before this is not a date. Last.fm launched in 2002; a play "in 1970" is
#: a counter some old bulk importer wrote into the timestamp field. Chris's account has
#: 29,248 of those (uts 1..29248, consecutive), so the range has to say so instead of
#: reporting "1970 .. 2015" as if he had been scrobbling from the cradle.
UNDATED_FLOOR = 1_000_000_000


def iso(uts: int) -> str | None:
    """A timestamp a person can read, or ``None`` for "never"."""
    if not uts:
        return None
    return datetime.fromtimestamp(uts, timezone.utc).isoformat(timespec="seconds")


def _range(scrobbles: list[Scrobble]) -> dict[str, Any]:
    dated = [s for s in scrobbles if s.uts >= UNDATED_FLOOR]
    out: dict[str, Any] = {
        "count": len(scrobbles),
        "dated": len(dated),
        "undated": len(scrobbles) - len(dated),
        "earliest": None,
        "latest": None,
        "earliest_uts": None,
        "latest_uts": None,
    }
    if dated:
        oldest = min(dated)
        newest = max(dated)
        out.update(
            earliest=iso(oldest.uts),
            latest=iso(newest.uts),
            earliest_uts=oldest.uts,
            latest_uts=newest.uts,
        )
    return out


def sync(
    *,
    user: str | None = None,
    full: bool = False,
    base: Path | None = None,
    transport: Transport | None = None,
    client: LastfmClient | None = None,
    pacing: float = 1.0,
    limit: int = 200,
    max_pages: int | None = None,
    on_page: Callable[[str, int, int, int], None] | None = None,
) -> dict[str, Any]:
    """Bring the store up to date. Returns a report, never a bare count.

    The report carries what was asked (``from``), what came back, what was new, what was
    already there, and the resulting range — because "44,036 scrobbles" means nothing without
    knowing whether that is the whole account or the last ten minutes.
    """
    base = base or default_dir()
    config = load_config(base)
    resolved_user = user or config.user
    if not resolved_user:
        raise LastfmError(
            "no Last.fm username configured. Run `djset lastfm sync --user <name>` once — "
            f"it is stored in {config_path(base)} (mode 600), never in the repo."
        )
    chosen = transport or ProxyTransport()

    # Remember who first, so a run that fails halfway still leaves the next one needing no
    # flags. `complete` is deliberately *not* written here: it is earned at the end.
    if resolved_user != config.user:
        save_config(Config(user=resolved_user, complete=config.complete), base)

    worker = client or LastfmClient(
        chosen, resolved_user, limit=limit, pacing=pacing, on_page=on_page
    )
    if worker.user != resolved_user:
        raise LastfmError(
            f"the client reads {worker.user!r} but this sync is for {resolved_user!r}"
        )

    from_uts = 0 if (full or not config.complete) else last_uts(base)
    fetched = worker.recent_tracks(from_uts=from_uts, max_pages=max_pages)
    added, duplicates = append_scrobbles(fetched, base)

    loved = worker.loved_tracks(max_pages=max_pages)
    write_loved(loved, user=resolved_user, base=base)

    # The store is the whole history only if this run read to the last page. A capped run
    # leaves the flag alone, so the next plain sync re-reads instead of trusting a floor that
    # would hide everything older than the newest page.
    complete = config.complete if max_pages is not None else True
    if complete != config.complete:
        save_config(Config(user=resolved_user, complete=complete), base)

    scrobbles = read_scrobbles(base)
    return {
        "transport": chosen.name,
        "user": resolved_user,
        "full": full,
        "complete": complete,
        "from": iso(from_uts),
        "requests": worker.calls,
        "recent": {
            "fetched": len(fetched),
            "added": added,
            "duplicates": duplicates,
        },
        "loved": {"count": len(loved)},
        "scrobbles": _range(scrobbles),
        "storage": {
            "dir": str(base),
            "scrobbles": str(scrobbles_path(base)),
            "loved": str(loved_path(base)),
            "config": str(config_path(base)),
        },
    }


def status(*, base: Path | None = None) -> dict[str, Any]:
    """What is on disk, and what a sync would use. No network."""
    base = base or default_dir()
    config = load_config(base)
    loved = read_loved(base)
    return {
        "transport": ProxyTransport.name,
        "user": config.user,
        "complete": config.complete,
        "scrobbles": _range(read_scrobbles(base)),
        "loved": {"count": int(loved.get("total") or 0),
                  "synced_at": loved.get("synced_at")},
        "storage": {
            "dir": str(base),
            "scrobbles": str(scrobbles_path(base)),
            "loved": str(loved_path(base)),
            "config": str(config_path(base)),
        },
    }
