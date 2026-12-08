"""Chris's Last.fm history, read-only, for the library that already exists here.

Why this lives in the repo at all: the mashup side of this project decides what to pair
from what he already owns, and his scrobble history is the only long record of what he
actually *chose* to hear. 44k plays from 2005 to 2015 is a far better signal about his
taste than any of our heuristics.

Three facts shape the design:

* **There is no export button.** Last.fm has never shipped one. The API is the only real
  route, and creating a key now requires a paid Pro subscription, which is not going to
  happen. So reads go through a keyless community proxy — the only transport, with no
  fallback and no credential slot.
* **His listening data is not the repo's.** The code is MIT and public; the scrobbles are
  his. Everything lands in ``~/.local/share/djset/lastfm/``, beside the taste ledger, and
  nothing under the working tree ever contains his handle or his plays. The module takes
  the username as an argument and has no default, on purpose: a baked-in handle is
  personal data in a public repo.
* **Sync is incremental.** The store is append-only and keyed on
  ``(artist, track, uts)``, so a re-sync of the same page adds nothing and a sync after a
  long gap asks Last.fm only for what is new (``from=<last uts>``).
"""

from __future__ import annotations

from .client import LastfmClient
from .commands import status, sync
from .records import Scrobble, loved_from_payload, recent_from_payload
from .store import (
    Config,
    append_scrobbles,
    default_dir,
    last_uts,
    load_config,
    read_loved,
    read_scrobbles,
    save_config,
    write_loved,
)
from .transport import ProxyTransport, Transport

__all__ = [
    "Config",
    "LastfmClient",
    "ProxyTransport",
    "Scrobble",
    "Transport",
    "append_scrobbles",
    "default_dir",
    "last_uts",
    "load_config",
    "loved_from_payload",
    "read_loved",
    "read_scrobbles",
    "recent_from_payload",
    "save_config",
    "status",
    "sync",
    "write_loved",
]
