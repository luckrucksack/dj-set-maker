#!/usr/bin/env python3
"""
music — one small CLI for letting an LLM read and curate YouTube Music.

  yt     YouTube Music via ytmusicapi (read library, search, create new playlists)

Design rules baked in:
  * Never modify, reorder or delete an existing playlist. Only new ones, always
    created with a recognizable prefix (default "AI · ").
  * No daemon, no browser automation, no Electron. Invoked on demand.
  * --json on every command for machine-readable output.

Config dir: ~/.config/music  (override with MUSIC_CONFIG_DIR)
"""

import argparse
import json
import os
import sys
import time
from pathlib import Path

CONFIG = Path(os.environ.get("MUSIC_CONFIG_DIR", Path.home() / ".config" / "music"))
AUTH = CONFIG / "ytmusic_headers.json"
LIBDIR = CONFIG / "library"
PREFIX = os.environ.get("MUSIC_AI_PREFIX", "AI \u00b7 ")

# --------------------------------------------------------------------------- #
# output helpers
# --------------------------------------------------------------------------- #

def die(msg, code=1):
    print(f"music: {msg}", file=sys.stderr)
    sys.exit(code)


def out(obj, as_json, human):
    """Print either JSON or a human rendering produced by `human(obj)`."""
    if as_json:
        print(json.dumps(obj, indent=2, ensure_ascii=False))
    else:
        text = human(obj)
        if text:
            print(text)


def fmt_dur(seconds):
    try:
        s = int(seconds)
    except (TypeError, ValueError):
        return "?"
    return f"{s // 60}:{s % 60:02d}"


# --------------------------------------------------------------------------- #
# YouTube Music backend
# --------------------------------------------------------------------------- #

def yt_client(require_auth=False):
    from ytmusicapi import YTMusic

    if AUTH.exists():
        try:
            return YTMusic(str(AUTH)), True
        except Exception as e:  # corrupt/expired header file
            if require_auth:
                die(f"could not load {AUTH}: {e}\nRe-run: music yt auth")
            return YTMusic(), False
    if require_auth:
        die(
            "not authenticated.\n"
            "  music yt auth --headers <file>     (or `music yt auth` to paste)\n"
            "Steps are in ~/.config/music/README.md"
        )
    return YTMusic(), False


def resolve_yt_playlist(yt, ref):
    """Find a playlist by id or by (case-insensitive, partial) title."""
    if ref.startswith("VL") or ref.startswith("PL") or len(ref) > 20:
        return ref, None
    pls = yt.get_library_playlists(limit=None)
    exact = [p for p in pls if p.get("title", "").lower() == ref.lower()]
    if exact:
        return exact[0]["playlistId"], exact[0]["title"]
    part = [p for p in pls if ref.lower() in p.get("title", "").lower()]
    if len(part) == 1:
        return part[0]["playlistId"], part[0]["title"]
    if not part:
        die(f"no playlist matching {ref!r} in your library")
    die("ambiguous playlist name, matches: " + ", ".join(p["title"] for p in part))


def guard(playlist_title, action):
    if not playlist_title:
        return
    if not playlist_title.startswith(PREFIX):
        die(
            f"refusing to {action} playlist {playlist_title!r}.\n"
            f"Only playlists starting with {PREFIX!r} may be changed. "
            "Create a new one with `music yt create`."
        )


def cmd_yt_auth(args):
    CONFIG.mkdir(parents=True, exist_ok=True)
    raw = None
    if args.headers:
        raw = Path(args.headers).expanduser().read_text()
    else:
        if sys.stdin.isatty():
            print(
                "Paste the request headers copied from music.youtube.com "
                "(DevTools -> Network -> any `browse` request -> Copy as cURL "
                "or copy the request headers).\n"
                "Finish with a line containing only: END\n",
                file=sys.stderr,
            )
            lines = []
            for line in sys.stdin:
                if line.strip() == "END":
                    break
                lines.append(line)
            raw = "".join(lines)
        else:
            raw = sys.stdin.read()
    if not raw or not raw.strip():
        die("no headers supplied")

    from ytmusicapi import setup

    try:
        setup(filepath=str(AUTH), headers_raw=raw)
    except Exception as e:
        die(f"header validation failed: {e}")
    AUTH.chmod(0o600)
    yt = yt_client(require_auth=True)
    try:
        acct = yt.get_account_info()
    except Exception as e:
        die(f"headers saved to {AUTH} but the API rejected them: {e}")
    name = acct.get("accountName") or acct.get("channelHandle") or "unknown"
    out(
        {"ok": True, "path": str(AUTH), "account": name},
        args.json,
        lambda o: f"authenticated as {o['account']} — headers at {o['path']} (mode 600)",
    )


def cmd_yt_status(args):
    yt, authed = yt_client()
    info = {"authenticated": authed, "auth_file": str(AUTH), "auth_file_exists": AUTH.exists()}
    if authed:
        try:
            acct = yt.get_account_info()
            info["account"] = acct.get("accountName")
            info["channel"] = acct.get("channelHandle")
        except Exception as e:
            info["error"] = str(e)
    out(
        info,
        args.json,
        lambda o: (
            f"authenticated: {o['authenticated']}"
            + (f"\naccount: {o.get('account')}" if o.get("account") else "")
            + (f"\nerror: {o['error']}" if o.get("error") else "")
            + ("" if o["authenticated"] else "\nnext: music yt auth --headers <file>")
        ),
    )


def cmd_yt_playlists(args):
    yt, _ = yt_client(require_auth=True)
    pls = yt.get_library_playlists(limit=None)
    rows = [
        {
            "title": p.get("title"),
            "id": p.get("playlistId"),
            "count": p.get("count"),
            "ai_made": bool((p.get("title") or "").startswith(PREFIX)),
        }
        for p in pls
    ]
    out(
        {"count": len(rows), "playlists": rows},
        args.json,
        lambda o: "\n".join(
            f"{'*' if r['ai_made'] else ' '} {r['title']}  [{r['count']}]  {r['id']}"
            for r in o["playlists"]
        )
        + f"\n\n{o['count']} playlists  (* = AI-made, safe to modify)",
    )


def cmd_yt_playlist(args):
    ref = args.playlist
    looks_like_id = ref.startswith(("VL", "PL", "OLAK", "RD", "MPRE")) or (
        len(ref) > 20 and " " not in ref
    )
    yt, _ = yt_client(require_auth=not looks_like_id)
    if looks_like_id:
        pid, title = ref, None
    else:
        pid, title = resolve_yt_playlist(yt, ref)
    data = yt.get_playlist(pid, limit=None)
    tracks = [
        {
            "title": t.get("title"),
            "artists": [a["name"] for a in t.get("artists") or []],
            "album": (t.get("album") or {}).get("name"),
            "duration": t.get("duration"),
            "videoId": t.get("videoId"),
            "setVideoId": t.get("setVideoId"),
        }
        for t in data.get("tracks", [])
    ]
    obj = {
        "id": pid,
        "title": data.get("title", title),
        "description": data.get("description"),
        "count": len(tracks),
        "tracks": tracks,
    }
    out(
        obj,
        args.json,
        lambda o: f"# {o['title']}  ({o['count']} tracks, {o['id']})\n"
        + "\n".join(
            f"{i:3}. {t['title']} — {', '.join(t['artists'])} "
            f"[{t['album'] or '?'}] {t['duration'] or ''}  {t['videoId']}"
            for i, t in enumerate(o["tracks"], 1)
        ),
    )


def cmd_yt_search(args):
    yt, _ = yt_client()
    q = " ".join(args.query)
    res = yt.search(q, filter=args.type)
    rows = []
    for r in res[: args.limit]:
        rows.append(
            {
                "title": r.get("title"),
                "artists": [a["name"] for a in r.get("artists") or []],
                "album": (r.get("album") or {}).get("name") if isinstance(r.get("album"), dict) else r.get("album"),
                "duration": r.get("duration"),
                "videoId": r.get("videoId"),
                "browseId": r.get("browseId"),
                "resultType": r.get("resultType"),
            }
        )
    out(
        {"query": q, "type": args.type, "count": len(rows), "results": rows},
        args.json,
        lambda o: "\n".join(
            f"{i:2}. {r['title']} — {', '.join(r['artists'])} "
            f"[{r['album'] or ''}] {r['duration'] or ''}  {r['videoId'] or r['browseId'] or ''}"
            for i, r in enumerate(o["results"], 1)
        )
        or "(no results)",
    )


def cmd_yt_library(args):
    yt, _ = yt_client(require_auth=True)
    LIBDIR.mkdir(parents=True, exist_ok=True)
    songs = yt.get_library_songs(limit=None)
    pls = yt.get_library_playlists(limit=None)
    playlists = []
    for p in pls:
        detail = yt.get_playlist(p["playlistId"], limit=None)
        playlists.append(
            {
                "title": detail.get("title"),
                "id": p["playlistId"],
                "description": detail.get("description"),
                "count": len(detail.get("tracks", [])),
                "tracks": [
                    {
                        "title": t.get("title"),
                        "artists": [a["name"] for a in t.get("artists") or []],
                        "album": (t.get("album") or {}).get("name"),
                        "duration": t.get("duration"),
                        "videoId": t.get("videoId"),
                    }
                    for t in detail.get("tracks", [])
                ],
            }
        )
    lib = {
        "dumped_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "source": "youtube_music",
        "liked_songs": [
            {
                "title": s.get("title"),
                "artists": [a["name"] for a in s.get("artists") or []],
                "album": (s.get("album") or {}).get("name"),
                "duration": s.get("duration"),
                "videoId": s.get("videoId"),
            }
            for s in songs
        ],
        "playlists": playlists,
    }
    js = LIBDIR / "ytmusic_library.json"
    md = LIBDIR / "ytmusic_library.md"
    js.write_text(json.dumps(lib, indent=2, ensure_ascii=False))
    lines = [
        f"# YouTube Music library — {lib['dumped_at']}",
        "",
        f"{len(lib['liked_songs'])} liked songs, {len(playlists)} playlists.",
        "",
        f"## Liked songs ({len(lib['liked_songs'])})",
        "",
    ]
    for s in lib["liked_songs"]:
        lines.append(
            f"- **{s['title']}** — {', '.join(s['artists'])}"
            + (f" *({s['album']})*" if s["album"] else "")
            + (f" · {s['duration']}" if s["duration"] else "")
        )
    for p in playlists:
        lines += ["", f"## {p['title']} ({p['count']})", ""]
        if p["description"]:
            lines += [p["description"], ""]
        for t in p["tracks"]:
            lines.append(f"- {t['title']} — {', '.join(t['artists'])}")
    md.write_text("\n".join(lines) + "\n")
    out(
        {
            "json": str(js),
            "markdown": str(md),
            "liked_songs": len(lib["liked_songs"]),
            "playlists": len(playlists),
            "tracks": sum(p["count"] for p in playlists),
        },
        args.json,
        lambda o: (
            f"wrote {o['json']}\nwrote {o['markdown']}\n"
            f"{o['liked_songs']} liked songs, {o['playlists']} playlists, {o['tracks']} playlist tracks"
        ),
    )


def cmd_yt_create(args):
    yt, _ = yt_client(require_auth=True)
    name = " ".join(args.name)
    if not name.startswith(PREFIX):
        name = PREFIX + name
    video_ids = [v for v in (args.tracks or "").split(",") if v]
    pid = yt.create_playlist(
        title=name,
        description=args.description or "",
        privacy_status=args.privacy,
        video_ids=video_ids or None,
    )
    if isinstance(pid, dict):
        pid = pid.get("playlistId")
    out(
        {"ok": True, "id": pid, "title": name, "tracks": len(video_ids),
         "url": f"https://music.youtube.com/playlist?list={pid}"},
        args.json,
        lambda o: f"created {o['title']!r} ({o['id']}) with {o['tracks']} tracks\n{o['url']}",
    )


def cmd_yt_add(args):
    yt, _ = yt_client(require_auth=True)
    pid, title = resolve_yt_playlist(yt, args.playlist)
    guard(title, "add tracks to")
    res = yt.add_playlist_items(pid, videoIds=args.videoIds)
    out(
        {"ok": True, "playlist": title, "id": pid, "added": args.videoIds, "result": res},
        args.json,
        lambda o: f"added {len(o['added'])} track(s) to {o['playlist']!r}",
    )


def cmd_yt_remove(args):
    yt, _ = yt_client(require_auth=True)
    pid, title = resolve_yt_playlist(yt, args.playlist)
    guard(title, "remove tracks from")
    data = yt.get_playlist(pid, limit=None)
    want = set(args.videoIds)
    vids = [
        {"videoId": t["videoId"], "setVideoId": t["setVideoId"]}
        for t in data.get("tracks", [])
        if t.get("videoId") in want and t.get("setVideoId")
    ]
    if not vids:
        die("none of those videoIds are in the playlist")
    res = yt.remove_playlist_items(pid, vids)
    out(
        {"ok": True, "playlist": title, "id": pid, "removed": [v["videoId"] for v in vids], "result": res},
        args.json,
        lambda o: f"removed {len(o['removed'])} track(s) from {o['playlist']!r}",
    )


# --------------------------------------------------------------------------- #
# arg parsing
# --------------------------------------------------------------------------- #

def main(argv=None):
    p = argparse.ArgumentParser(
        prog="music",
        description="Read and curate YouTube Music for an LLM (ytmusicapi).",
        epilog="Docs: ~/.config/music/README.md",
    )
    p.add_argument("--json", action="store_true", help="machine-readable output")
    sub = p.add_subparsers(dest="backend", required=True)

    yt = sub.add_parser("yt", help="YouTube Music backend")
    ys = yt.add_subparsers(dest="cmd", required=True)

    a = ys.add_parser("auth", help="install browser cookies as auth headers")
    a.add_argument("--headers", help="file containing raw request headers")
    a.set_defaults(fn=cmd_yt_auth)

    ys.add_parser("status", help="show auth state").set_defaults(fn=cmd_yt_status)
    ys.add_parser("playlists", help="list library playlists").set_defaults(fn=cmd_yt_playlists)

    a = ys.add_parser("playlist", help="show a playlist's tracks")
    a.add_argument("playlist")
    a.set_defaults(fn=cmd_yt_playlist)

    a = ys.add_parser("search", help="search the catalogue")
    a.add_argument("query", nargs="+")
    a.add_argument("--type", default="songs",
                   choices=["songs", "albums", "artists", "playlists", "videos"])
    a.add_argument("--limit", type=int, default=10)
    a.set_defaults(fn=cmd_yt_search)

    a = ys.add_parser("library", help="dump the whole library to JSON + markdown")
    a.add_argument("--out", help="output directory (default ~/.config/music/library)")
    a.set_defaults(fn=cmd_yt_library)

    a = ys.add_parser("create", help="create a NEW playlist (AI prefix added automatically)")
    a.add_argument("name", nargs="+")
    a.add_argument("--description", default="")
    a.add_argument("--privacy", default="PRIVATE", choices=["PRIVATE", "PUBLIC", "UNLISTED"])
    a.add_argument("--tracks", help="comma-separated videoIds to seed it with")
    a.set_defaults(fn=cmd_yt_create)

    a = ys.add_parser("add", help="add tracks to an AI-made playlist")
    a.add_argument("playlist")
    a.add_argument("videoIds", nargs="+")
    a.set_defaults(fn=cmd_yt_add)

    a = ys.add_parser("remove", help="remove tracks from an AI-made playlist")
    a.add_argument("playlist")
    a.add_argument("videoIds", nargs="+")
    a.set_defaults(fn=cmd_yt_remove)


    args = p.parse_args(argv)
    try:
        args.fn(args)
    except KeyboardInterrupt:
        die("interrupted", 130)


if __name__ == "__main__":
    main()
