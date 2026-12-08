"""Pagination, pacing, and nothing else.

Two calls carry the whole history: ``user.getRecentTracks`` and ``user.getLovedTracks``,
both paged 200 at a time. 44k plays is 221 requests, so the two things that matter are
politeness and an honest stop condition.

*Politeness*: one request a second by default. The proxy is somebody else's server, and a
free community service does not deserve a burst because our loop is fast.

*An honest stop*: the loop ends when ``page > totalPages``, and it fails if a page comes back
empty before that. "The page was empty so I stopped" is how a sync silently writes half a
history that looks whole.
"""

from __future__ import annotations

import time
from typing import Any, Callable

from djset.errors import LastfmError

from .records import Scrobble, loved_from_payload, page_attr, recent_from_payload
from .transport import Transport

__all__ = ["LastfmClient"]

PageHook = Callable[[str, int, int, int], None]


class LastfmClient:
    """A user's history over a transport, with pacing and a page hook for progress."""

    def __init__(
        self,
        transport: Transport,
        user: str,
        *,
        limit: int = 200,
        pacing: float = 1.0,
        sleep: Callable[[float], None] = time.sleep,
        on_page: PageHook | None = None,
    ) -> None:
        if not user:
            raise LastfmError(
                "no Last.fm username: pass --user once (it is stored in "
                "~/.local/share/djset/lastfm/config.json, never in the repo)"
            )
        if not 1 <= limit <= 200:
            raise LastfmError(f"limit must be 1..200 (Last.fm's maximum), got {limit}")
        self.transport = transport
        self.user = user
        self.limit = limit
        self.pacing = max(0.0, pacing)
        self._sleep = sleep
        self._on_page = on_page
        self._calls = 0

    @property
    def calls(self) -> int:
        """Requests made so far — the number a sync report should quote, not an estimate."""
        return self._calls

    def _page(self, method: str, page: int, extra: dict[str, str]) -> dict[str, Any]:
        if self._calls and self.pacing:
            self._sleep(self.pacing)
        self._calls += 1
        params = {"user": self.user, "limit": str(self.limit), "page": str(page), **extra}
        return self.transport.call(method, params)

    def _walk(
        self, method: str, section: str, parse: Callable[[dict[str, Any]], list[Scrobble]],
        extra: dict[str, str], max_pages: int | None, label: str,
    ) -> list[Scrobble]:
        first = self._page(method, 1, extra)
        attr = page_attr(first, section)
        total_pages = int(attr["totalPages"])
        if max_pages is not None:
            total_pages = min(total_pages, max_pages)
        out = parse(first)
        self._report(label, 1, total_pages, len(out))
        for page in range(2, total_pages + 1):
            payload = self._page(method, page, extra)
            chunk = parse(payload)
            if not chunk:
                raise LastfmError(
                    f"{method} page {page} of {total_pages} came back empty; refusing to "
                    f"treat a short history as a complete one"
                )
            out.extend(chunk)
            self._report(label, page, total_pages, len(chunk))
        return out

    def _report(self, label: str, page: int, total: int, got: int) -> None:
        if self._on_page:
            self._on_page(label, page, total, got)

    def recent_tracks(
        self, *, from_uts: int = 0, max_pages: int | None = None
    ) -> list[Scrobble]:
        """Every scrobble newer than ``from_uts``, newest first as Last.fm returns them.

        ``from`` is inclusive on Last.fm's side, so the boundary second can come back twice;
        the store's dedupe is what makes that harmless. Using ``from_uts`` and not
        ``from_uts + 1`` is deliberate — a second play in the same second as the last stored
        one is a real play.
        """
        extra = {"from": str(from_uts)} if from_uts else {}
        return self._walk(
            "user.getRecentTracks", "recenttracks", recent_from_payload, extra, max_pages,
            "scrobbles",
        )

    def loved_tracks(self, *, max_pages: int | None = None) -> list[Scrobble]:
        return self._walk(
            "user.getLovedTracks", "lovedtracks", loved_from_payload, {}, max_pages, "loved"
        )
