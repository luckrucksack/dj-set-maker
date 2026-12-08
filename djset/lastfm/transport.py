"""One transport: the keyless community proxy. No fallbacks, no key slot.

Last.fm has never shipped an export button, and its API now requires a paid Pro
subscription to mint a key. Chris will not buy one, so the direct-API path is not a feature
waiting to be switched on — it is a branch nobody will ever run, and an untested branch that
carries a credential slot is exactly the kind of thing that rots quietly. It is gone. If a
key ever exists, this module is where it would go, and the history will say why it isn't.

What is left is mainstream.ghan.nl, a community service that forwards a Last.fm request and
hands back the JSON — with PHP warnings prepended to the body::

    <br />\\n<b>Warning</b>: ... <br />\\n{"status":{"http_code":200},"contents":{...}}

Nothing before the first ``{`` is ours to interpret, and anything after the closing brace is
an error. Both fail loudly rather than being eaten by a regex: a half-parsed page of
scrobbles written to disk is worse than no page at all, because it looks like a history.

There is no fallback. If the proxy is unreachable, the sync says so and stops; it never
quietly produces a shorter history from somewhere else.
"""

from __future__ import annotations

import json
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Callable

from djset.errors import LastfmError

__all__ = ["API_URL", "PROXY_URL", "ProxyTransport", "Transport"]

#: The Last.fm endpoint the proxy forwards to. Not called directly — see the module docstring.
API_URL = "http://ws.audioscrobbler.com/2.0/"
PROXY_URL = "https://mainstream.ghan.nl/proxy.php"

#: How the request body is fetched: ``opener(url, timeout) -> bytes``. Injectable so the
#: tests never touch the network, and so a caller can swap in a recording session.
Opener = Callable[[str, float], bytes]


class Transport:
    """What a transport is: one call, one parsed payload. Pagination belongs to the client."""

    name = "abstract"

    def call(self, method: str, params: dict[str, str]) -> dict[str, Any]:
        raise NotImplementedError


def _urllib_open(url: str, timeout: float) -> bytes:
    request = urllib.request.Request(
        url, headers={"User-Agent": "djset-lastfm/1.0 (+https://github.com/luckrucksack)"}
    )
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return response.read()


class _RetryableError(LastfmError):
    """Internal: this failure might not happen twice. Never escapes this module."""

    code = "lastfm-retryable"


class ProxyTransport(Transport):
    """Keyless reads through the ghan.nl community proxy.

    The proxy wraps the payload twice: an outer ``{"status": {"http_code": …}, "contents":
    …}`` around the inner Last.fm response. The outer code is 200 even when Last.fm answered
    500, so the *inner* one decides whether an attempt is retried: a sync walks 221 pages and
    one flaky response should cost a second, not the run. A 404 or an unknown username will
    never fix itself, so those are reported on the first attempt.
    """

    name = "proxy"

    def __init__(
        self,
        *,
        proxy_url: str = PROXY_URL,
        opener: Opener | None = None,
        timeout: float = 45.0,
        attempts: int = 3,
        backoff: float = 1.5,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self._proxy_url = proxy_url
        self._open = opener or _urllib_open
        self._timeout = timeout
        self._attempts = max(1, attempts)
        self._backoff = backoff
        self._sleep = sleep

    def call(self, method: str, params: dict[str, str]) -> dict[str, Any]:
        query = dict(params)
        query["method"] = method
        query.setdefault("format", "json")
        inner = API_URL + "?" + urllib.parse.urlencode(query)
        outer = self._proxy_url + "?" + urllib.parse.urlencode(
            {"mode": "json", "url": inner}
        )

        def attempt() -> dict[str, Any]:
            return self._parse(self._fetch(outer), method)

        return self._retry(attempt)

    def _fetch(self, url: str) -> str:
        """One attempt. 4xx fails now; 5xx and a dead socket are marked retryable."""
        try:
            return self._open(url, self._timeout).decode("utf-8", "replace")
        except urllib.error.HTTPError as exc:
            if exc.code < 500:
                raise LastfmError(
                    f"proxy: HTTP {exc.code} from {url.split('?')[0]}"
                ) from exc
            raise _RetryableError(f"proxy: HTTP {exc.code}") from exc
        except urllib.error.URLError as exc:
            raise _RetryableError(f"proxy unreachable: {exc.reason}") from exc

    def _retry(self, attempt: Callable[[], dict[str, Any]]) -> dict[str, Any]:
        last: Exception | None = None
        for index in range(self._attempts):
            if index:
                self._sleep(self._backoff * (2 ** (index - 1)))
            try:
                return attempt()
            except _RetryableError as exc:
                last = exc
        raise LastfmError(
            f"proxy: gave up after {self._attempts} attempts: {last}"
        ) from last

    def _parse(self, body: str, method: str) -> dict[str, Any]:
        start = body.find("{")
        if start < 0:
            raise LastfmError(
                f"proxy returned no JSON at all (first 200 chars: {body[:200]!r})"
            )
        decoder = json.JSONDecoder()
        try:
            envelope, end = decoder.raw_decode(body[start:])
        except json.JSONDecodeError as exc:
            raise LastfmError(
                f"proxy body after the warning spam is not JSON: {exc} "
                f"(at offset {start}: {body[start:start + 200]!r})"
            ) from exc
        trailing = body[start + end:].strip()
        if trailing:
            raise LastfmError(
                f"proxy body has {len(trailing)} unexpected bytes after the JSON: "
                f"{trailing[:200]!r}"
            )

        status = envelope.get("status") or {}
        code = status.get("http_code")
        if code != 200:
            message = (
                f"proxy: Last.fm answered {code!r} for {method} "
                f"({status.get('error') or 'no message'})"
            )
            if isinstance(code, int) and code >= 500:
                raise _RetryableError(message)
            raise LastfmError(message)
        contents = envelope.get("contents")
        if not isinstance(contents, dict):
            raise LastfmError(
                f"proxy: contents is {type(contents).__name__}, not an object: "
                f"{str(contents)[:200]!r}"
            )
        if "error" in contents:
            raise LastfmError(
                f"Last.fm refused {method}: error {contents.get('error')} — "
                f"{contents.get('message') or 'no message'}"
            )
        return contents
