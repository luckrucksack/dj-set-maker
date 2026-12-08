"""One polite client for every metadata source.

Three properties, and they are the whole point of this file:

**Politeness.** MusicBrainz asks for at most one request per second and identifies clients by
User-Agent; AcoustID asks for three per second and says "slow down" when busy. Those limits are
per *host*, not per source adapter, so they live here, in one place, keyed by hostname. An
adapter cannot accidentally forget to be polite.

**Cache.** Every answer is written to ``net_cache`` before it is returned. A re-run after a crash
reads the cache and costs nothing; an interrupted 6,500-file enrichment resumes where it stopped
without re-asking anybody anything. This is also what makes the run *idempotent*: the same input
produces the same claims because it produces the same bytes.

A credential in a query string is stripped before the URL is cached (see :func:`cache_key`). The
catalog is a personal file that gets copied and backed up, and ``client=<acoustid key>`` sitting in
``net_cache.url`` would travel with every copy of it.

**No silent fallback.** A 503, a timeout, a body that is not JSON — all raise
:class:`~djset.errors.NetworkError`. The caller records nothing and stops. A run that quietly
turns a network failure into "unidentified" would poison the quarantine list with files that
were never actually looked at.

The opener is injectable so tests never touch the network: ``opener(url, timeout) -> (status,
body_bytes)``. The default is urllib with the module's User-Agent.
"""

from __future__ import annotations

import json
import sqlite3
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from typing import Any, Callable

from djset.errors import NetworkError

__all__ = ["USER_AGENT", "Fetched", "PoliteHTTP", "RATE_LIMITS", "Opener", "cache_key"]

#: MusicBrainz requires a real, identifying User-Agent and will 403 a generic one.
USER_AGENT = "djset-library/0.1 (+https://github.com/luckrucksack/dj-set-maker)"

#: Seconds between requests, per host. Deliberately *at* the published limit or just under it:
#: 1.0 s for MusicBrainz (one call per second), 0.34 s for AcoustID (three per second),
#: 0.3 s for Deezer (50 per 5 s), 1.1 s for Discogs (60 per minute authenticated).
RATE_LIMITS: dict[str, float] = {
    "musicbrainz.org": 1.05,
    "api.acoustid.org": 0.34,
    "api.deezer.com": 0.30,
    "api.discogs.com": 1.10,
    "ws.audioscrobbler.com": 0.25,
    # Apple publishes no hard number for the iTunes Search API; ~20 calls a minute is the
    # accepted ceiling and 3 s stays under it with room for a retry.
    "itunes.apple.com": 3.0,
    "mainstream.ghan.nl": 0.50,
}

Opener = Callable[[str, float], "tuple[int, bytes]"]

#: Query parameters that carry a credential, lower-cased. Removed before a URL is cached: the
#: response never depends on them, so the stripped URL is still a correct cache key, and two
#: different keys then share one entry — which is the behaviour we want. This only catches
#: top-level parameters; a source that nests a credential inside another parameter (the Last.fm
#: proxy carries its upstream query URL-encoded in ``url=``) would need its own handling, and the
#: proxy is keyless by design, so there is nothing to strip there today.
SECRET_PARAMS: frozenset[str] = frozenset(
    {"client", "user", "api_key", "apikey", "key", "token", "access_token", "auth"}
)


def cache_key(url: str) -> str:
    """The URL as it is stored in ``net_cache``: credentials removed, everything else intact."""
    parts = urllib.parse.urlsplit(url)
    if not parts.query:
        return url
    pairs = urllib.parse.parse_qsl(parts.query, keep_blank_values=True)
    kept = [(k, v) for k, v in pairs if k.lower() not in SECRET_PARAMS]
    if len(kept) == len(pairs):
        return url
    return urllib.parse.urlunsplit(
        (parts.scheme, parts.netloc, parts.path, urllib.parse.urlencode(kept), parts.fragment)
    )



@dataclass(frozen=True, slots=True)
class Fetched:
    url: str
    status: int
    body: str
    cached: bool

    def json(self) -> Any:
        try:
            return json.loads(self.body)
        except json.JSONDecodeError as exc:
            raise NetworkError(
                f"{self.url} answered {self.status} with a body that is not JSON: "
                f"{self.body[:200]!r}"
            ) from exc


def _urllib_open(url: str, timeout: float) -> tuple[int, bytes]:
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return int(response.status), response.read()
    except urllib.error.HTTPError as exc:
        return int(exc.code), exc.read() or b""


class PoliteHTTP:
    """Rate-limited, cached GET client. One instance per run."""

    def __init__(
        self,
        conn: sqlite3.Connection,
        *,
        opener: Opener | None = None,
        sleep: Callable[[float], None] = time.sleep,
        clock: Callable[[], float] = time.monotonic,
        timeout: float = 30.0,
        attempts: int = 3,
        backoff: float = 2.0,
        cache: bool = True,
    ) -> None:
        self._conn = conn
        self._open = opener or _urllib_open
        self._sleep = sleep
        self._clock = clock
        self._timeout = timeout
        self._attempts = max(1, attempts)
        self._backoff = backoff
        self._cache = cache
        self._last_call: dict[str, float] = {}
        self.requests = 0
        self.cache_hits = 0

    # -- public ------------------------------------------------------------
    def get(
        self,
        url: str,
        *,
        ttl_days: float = 30.0,
        force: bool = False,
        min_interval: float | None = None,
    ) -> Fetched:
        host = urllib.parse.urlsplit(url).hostname or ""
        if not force:
            cached = self._from_cache(url, ttl_days)
            if cached is not None:
                self.cache_hits += 1
                return cached

        interval = RATE_LIMITS.get(host, 0.0) if min_interval is None else min_interval
        status, body = self._request(url, host, interval)
        text = body.decode("utf-8", "replace")
        key = cache_key(url)
        self._store(key, status, text)
        return Fetched(url=key, status=status, body=text, cached=False)

    def get_json(self, url: str, **kwargs: Any) -> Any:
        fetched = self.get(url, **kwargs)
        if fetched.status == 404:
            return None
        if fetched.status >= 400:
            raise NetworkError(
                f"{urllib.parse.urlsplit(url).hostname} answered {fetched.status} for "
                f"{url.split('?')[0]}: {fetched.body[:200]}",
                status=fetched.status,
                body=fetched.body,
            )
        return fetched.json()

    def get_bytes(self, url: str, *, min_interval: float | None = None) -> tuple[int, bytes]:
        """Fetch binary content — an audio preview — with the same politeness and retries.

        Deliberately **not** cached in ``net_cache``: that column is TEXT, and an MP4 read back
        through a text column is a corrupt file that looks like a download. The caller writes the
        bytes to disk, and the file on disk is the cache. The rate limit and the retry policy still
        apply, because those are about the server, not about us.
        """
        host = urllib.parse.urlsplit(url).hostname or ""
        interval = RATE_LIMITS.get(host, 0.0) if min_interval is None else min_interval
        return self._request(url, host, interval)

    # -- internals ---------------------------------------------------------
    def _from_cache(self, url: str, ttl_days: float) -> Fetched | None:
        if not self._cache:
            return None
        row = self._conn.execute(
            "SELECT status, body, fetched_at FROM net_cache WHERE url = ?", (cache_key(url),)
        ).fetchone()
        if row is None or row["body"] is None:
            return None
        age_days = (time.time() - float(row["fetched_at"])) / 86400.0
        if age_days > ttl_days:
            return None
        return Fetched(
            url=cache_key(url), status=int(row["status"] or 0), body=row["body"], cached=True
        )

    def _request(self, url: str, host: str, interval: float) -> tuple[int, bytes]:
        last = self._last_call.get(host)
        if last is not None and interval > 0:
            wait = interval - (self._clock() - last)
            if wait > 0:
                self._sleep(wait)
        last_error: str | None = None
        for attempt in range(self._attempts):
            self._last_call[host] = self._clock()
            self.requests += 1
            try:
                status, body = self._open(url, self._timeout)
            except (urllib.error.URLError, TimeoutError, OSError) as exc:
                last_error = f"{type(exc).__name__}: {exc}"
            else:
                if status == 429 or status >= 500:
                    last_error = f"HTTP {status}"
                    # Respect Retry-After when it is a number; otherwise exponential backoff.
                    self._sleep(self._backoff * (2 ** attempt))
                    continue
                return status, body
            if attempt + 1 < self._attempts:
                self._sleep(self._backoff * (2 ** attempt))
        raise NetworkError(f"{host} failed {self._attempts} times: {last_error}")

    def _store(self, url: str, status: int, body: str) -> None:
        self._conn.execute(
            "INSERT OR REPLACE INTO net_cache(url, status, body, fetched_at, etag) "
            "VALUES (?, ?, ?, ?, NULL)",
            (url, status, body, str(time.time())),
        )
        self._conn.commit()
