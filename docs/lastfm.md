# Last.fm history

Chris's listening history, read into this machine for the library side of the project: the
scrobbles say what he actually chose to hear, which is better evidence about his taste than
anything our heuristics can invent.

The code is public and MIT. The history is not. Everything this module fetches lands in
`~/.local/share/djset/lastfm/`, beside the taste ledger, and nothing under this working tree
ever contains his handle or his plays. There is no default username in the code, on purpose.

## Why a community proxy

Last.fm has never shipped an export button, so the API is the only real route — and creating
an API key now requires a paid **Last.fm Pro** subscription. Reads of public data need no key
of their own, so they go through [mainstream.ghan.nl](https://mainstream.ghan.nl/export.html),
a third-party community service that forwards a `ws.audioscrobbler.com` request and returns
the JSON. It is not Last.fm, it is somebody else's server, and the sync paces itself at one
request a second because of it.

That is the only transport. There is no key slot and no fallback: if the proxy is
unreachable, `djset lastfm sync` says so and stops rather than producing a shorter history
from somewhere else. If a Pro key ever exists, `djset/lastfm/transport.py` is where it would
go, and this paragraph is the record of why it does not.

The proxy prepends PHP warnings to the response body:

```
<br /><b>Warning</b>: ...<br />{"status":{"http_code":200},"contents":{...}}
```

Nothing before the first `{` is ours, and anything after the closing brace is an error. Both
are rejected loudly — a half-parsed page written to disk is worse than no page, because it
looks like a history.

## Commands

```sh
djset lastfm sync --user <name>   # once; the name is remembered in the config file
djset lastfm sync                 # after that: only what is new
djset lastfm sync --full          # re-read the whole history (dedupe makes it free)
djset lastfm sync --max-pages 3   # smoke test, prints that the history is incomplete
djset lastfm status               # counts, range, paths — from disk, no network
```

Both take `--json` for the usual envelope.

`sync` is incremental: it asks `user.getRecentTracks` for plays newer than the newest stored
one (`from=<uts>`) and appends them; a second run with nothing new costs one request and
writes nothing. `user.getLovedTracks` is fetched in full each time and rewritten, because a
loved list is current state and can shrink.

The floor is only trusted once a sync has read the history to the end (`complete` in the
config). Pages arrive newest-first, so a `--max-pages` smoke test leaves the *newest* play in
the store — and an incremental sync from there would fetch nothing while the older history
was missing. A capped run therefore leaves `complete: false`, and the next plain sync re-reads
from the start. Dedupe makes the re-read free of duplicates.

## What is stored

| File | Shape | Rewrite |
| --- | --- | --- |
| `scrobbles.ndjson` | one play per line: `artist, track, album, uts, url` | append-only, deduped on artist+track+uts |
| `loved.json` | `{user, synced_at, total, tracks[]}` | full rewrite each sync |
| `config.json` | `{"schema": 1, "user": …, "complete": …}` | mode 600 |

## Two-thirds of the history has no date

44,036 plays are stored, and 29,248 of them carry `uts` 1, 2, 3 … 29,248 — a counter an old
bulk importer wrote into the timestamp field, not a date. The plays are real; their timestamps
are not. So `status` reports the range over the 14,788 dated plays (2008-09-06 → 2015-11-11)
and names the undated count separately, instead of claiming a history from 1970. Anything that
cares *when* a play happened should filter on `uts >= djset.lastfm.commands.UNDATED_FLOOR`
(1e9, i.e. September 2001) — before that, the number is a sequence, not a clock.

Image blobs are dropped: Last.fm sends four CDN URLs per play, which is ~35 MB of nothing
across a full history.

A malformed line in `scrobbles.ndjson` is a hard error, never a skipped one — skipping would
make a corrupt file look like a shorter history and the next sync would paper over it. The
same goes for a file that does not end in a newline: that file was cut off mid-write, and
appending to it would glue two records into one unparseable line.

## Tests

`tests/unit/test_lastfm.py` runs the whole loop against a fake transport: paging, the
incremental floor, dedupe, the empty-page refusal, and the real proxy body shape (the warning
prefix in the tests is copied from a live response). No test touches the network.
