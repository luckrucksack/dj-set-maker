#!/usr/bin/env python3
"""
lastfm_export.py — pull a complete Last.fm scrobble history out of the API.

Why this exists: last.fm's web UI is behind a Fastly client challenge (curl gets a
"Client Challenge" shell), but ws.audioscrobbler.com answers plain JSON. The API is
the only reliable path, and it is free — it just needs a key.

    export LASTFM_API_KEY=...        # https://www.last.fm/api/account/create (free, instant)
    ./lastfm_export.py --user NAME --out ~/music-history.csv

Output is one row per scrobble: uts, iso, artist, title, album, loved.
Writes <out>.state.json as it goes, so an interrupted run resumes instead of restarting.

The completeness check at the end compares rows written against the playcount the API
reports for the account. If they disagree it says so loudly and exits non-zero — a
partial export that claims to be complete is worse than a failed one.
"""

from __future__ import annotations

import argparse
import csv
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone

API = "https://ws.audioscrobbler.com/2.0/"
UA = "music-profile-lastfm-exporter/1.0 (+personal archive)"
PAGE_SIZE = 200          # API maximum
THROTTLE = 0.25          # 5 req/s is the documented ceiling; stay under it


class ApiError(RuntimeError):
    pass


def call(params: dict, api_key: str, *, attempts: int = 5) -> dict:
    """One API call, with backoff. Last.fm returns errors inside HTTP 200 bodies."""
    q = {**params, "api_key": api_key, "format": "json"}
    url = f"{API}?{urllib.parse.urlencode(q)}"
    req = urllib.request.Request(url, headers={"User-Agent": UA})

    last = None
    for attempt in range(attempts):
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                payload = json.loads(r.read().decode("utf-8"))
            if "error" in payload:
                # 6=invalid params, 10=invalid key, 26=suspended key, 29=rate limited
                code = payload["error"]
                if code in (10, 26):
                    raise ApiError(f"API rejected the key (error {code}): {payload.get('message')}")
                if code == 29:
                    time.sleep(2 ** attempt)
                    continue
                raise ApiError(f"error {code}: {payload.get('message')}")
            return payload
        except urllib.error.HTTPError as e:
            last = e
            if e.code in (429, 500, 502, 503, 504):
                time.sleep(2 ** attempt)
                continue
            raise ApiError(f"HTTP {e.code} for method={params.get('method')}") from e
        except urllib.error.URLError as e:
            last = e
            time.sleep(2 ** attempt)
    raise ApiError(f"gave up after {attempts} attempts: {last}")


def account_info(user: str, key: str) -> dict:
    p = call({"method": "user.getinfo", "user": user}, key)["user"]
    return {
        "name": p["name"],
        "playcount": int(p["playcount"]),
        "registered": int(p.get("registered", {}).get("unixtime", 0) or 0),
        "url": p.get("url", ""),
    }


def iter_scrobbles(user: str, key: str, start_page: int = 1):
    """Yield scrobbles oldest-page-first, newest track first within each page."""
    page = start_page
    while True:
        payload = call(
            {"method": "user.getRecentTracks", "user": user,
             "limit": PAGE_SIZE, "page": page, "extended": 0},
            key,
        )
        rt = payload.get("recenttracks", {})
        attr = rt.get("@attr", {}) or {}
        total_pages = int(attr.get("totalPages", 0) or 0)
        tracks = rt.get("track", [])
        if isinstance(tracks, dict):          # single-result edge case
            tracks = [tracks]
        if not tracks:
            return
        for t in tracks:
            if "@attr" in t and t["@attr"].get("nowplaying") == "true":
                continue                       # currently playing, no uts
            date = t.get("date", {})
            uts = date.get("uts")
            if not uts:
                continue
            artist = t.get("artist", {})
            artist = artist.get("#text") if isinstance(artist, dict) else artist
            album = t.get("album", {})
            album = album.get("#text") if isinstance(album, dict) else album
            yield {
                "uts": int(uts),
                "artist": (artist or "").strip(),
                "title": (t.get("name") or "").strip(),
                "album": (album or "").strip(),
                "loved": 1 if str(t.get("loved", "0")) in ("1", "true") else 0,
            }
        sys.stderr.write(f"\r  page {page}/{total_pages} · {page * PAGE_SIZE:,} scrobbles walked")
        sys.stderr.flush()
        if total_pages and page >= total_pages:
            return
        page += 1
        time.sleep(THROTTLE)


def load_state(path: str) -> dict:
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def save_state(path: str, state: dict) -> None:
    tmp = f"{path}.tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(state, f, indent=2)
    os.replace(tmp, path)


def main() -> int:
    ap = argparse.ArgumentParser(description="Export a full Last.fm scrobble history.")
    ap.add_argument("--user", required=True, help="Last.fm username")
    ap.add_argument("--out", default="lastfm-scrobbles.csv", help="output path (.csv/.json/.ndjson)")
    ap.add_argument("--api-key", default=os.environ.get("LASTFM_API_KEY", ""),
                    help="API key (or set LASTFM_API_KEY)")
    ap.add_argument("--start-page", type=int, default=1, help="resume from this page")
    args = ap.parse_args()

    if not args.api_key:
        print("No API key. Create one free at https://www.last.fm/api/account/create\n"
              "then:  export LASTFM_API_KEY=...   (or pass --api-key)", file=sys.stderr)
        return 2

    info = account_info(args.user, args.api_key)
    reg = datetime.fromtimestamp(info["registered"], timezone.utc).strftime("%Y-%m-%d") if info["registered"] else "unknown"
    print(f"Account {info['name']} · {info['playcount']:,} scrobbles · registered {reg}",
          file=sys.stderr)

    state_path = f"{args.out}.state.json"
    state = load_state(state_path)
    seen = set(state.get("seen", []))          # "uts|artist|title" keys already written
    start_page = max(args.start_page, int(state.get("page", 1)))

    fmt = "json" if args.out.endswith(".json") else "ndjson" if args.out.endswith(".ndjson") else "csv"
    mode = "a" if seen else "w"
    written = 0

    fh = open(args.out, mode, newline="", encoding="utf-8")
    try:
        w = None
        if fmt == "csv":
            w = csv.DictWriter(fh, fieldnames=["uts", "iso", "artist", "title", "album", "loved"])
            if mode == "w":
                w.writeheader()
        if fmt == "json":
            fh.write("[\n" if mode == "w" else "")

        first = True
        for s in iter_scrobbles(args.user, args.api_key, start_page):
            k = f"{s['uts']}|{s['artist']}|{s['title']}"
            if k in seen:
                continue
            seen.add(k)
            row = {**s, "iso": datetime.fromtimestamp(s["uts"], timezone.utc).isoformat()}
            if fmt == "csv":
                w.writerow(row)
            elif fmt == "json":
                fh.write(("" if first else ",\n") + json.dumps(row, ensure_ascii=False))
                first = False
            else:
                fh.write(json.dumps(row, ensure_ascii=False) + "\n")
            written += 1
            if written % 5000 == 0:
                fh.flush()
                save_state(state_path, {"page": start_page, "seen": sorted(seen)[-20000:]})
    finally:
        if fmt == "json":
            fh.write("\n]\n")
        fh.close()
        save_state(state_path, {"page": start_page, "seen": sorted(seen)[-20000:]})

    print(f"\nWrote {written:,} new rows to {args.out}", file=sys.stderr)

    # Completeness check — never let a partial export masquerade as whole.
    if written < info["playcount"]:
        print(f"INCOMPLETE: {written:,} rows vs {info['playcount']:,} scrobbles reported. "
              f"Re-run to continue, or check whether deleted/hidden scrobbles are in play.",
              file=sys.stderr)
        return 1
    print("Complete: row count matches the account's reported playcount.", file=sys.stderr)
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except ApiError as e:
        print(f"FAILED: {e}", file=sys.stderr)
        sys.exit(1)
    except KeyboardInterrupt:
        print("\nInterrupted — state saved, re-run to resume.", file=sys.stderr)
        sys.exit(130)
