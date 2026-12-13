"""`djset serve`: the local web front end, on the standard library only.

Why ``http.server`` and not FastAPI: the repository's venv has no web framework, and adding one
to ``pyproject.toml`` would put a dependency in the tree and churn ``uv.lock`` for what is a
static page plus a handful of JSON endpoints. The stdlib server is threaded, serves ``Range``
requests (Safari insists on them for ``<audio>``), and keeps the whole front end installable
with ``git pull``.

The server is the only place the browser can reach the machine, so every write is a named,
narrow endpoint — never a generic "run this" hook:

    GET  /skin.css                the family's shared stylesheet, from ~/.hermes/share/skin
    GET  /                        the launcher: the three apps and where they live
    GET  /crate                   the crate browser
    GET  /studio                  the mashup studio
    GET  /set                     the set builder
    GET  /api/bundle              everything the page renders
    GET  /api/peaks/<id>          waveform envelope, bar grid, duration
    GET  /api/flavor/<name>       one flavor with every module parameter
    GET  /api/audio/<id>          the preview file, with Range support
    POST /api/verdict             append to the taste ledger
    POST /api/session             edit tempo / a junction in the project store
    POST /api/headphones          which device, and which earcup EQ profile he set
    POST /api/render              render the loaded bed through a flavor
    GET  /api/render/status       job state
    GET  /api/render/file/<job>   the rendered file, with Range support
    POST /api/mashup              render a pairing: the lead over the bed, through the CLI
    GET  /api/mashup/status       job state, with the elapsed time
    GET  /api/mashup/renders      finished pairings, for A/B
    GET  /api/mashup/file/<name>  a finished pairing, with Range support
"""

from __future__ import annotations

import json
import mimetypes
import os
import socket
import subprocess
import sys
import threading
import urllib.parse
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from . import apps
from pathlib import Path
from typing import Any

from . import actions, data

STATIC = Path(__file__).resolve().parent / "static"
DEFAULT_PORT = 8777

# The family's shared look lives outside every app: ~/.hermes/share/skin/skin.css. The Console
# serves it as /skin.css so the Console is a customer of the aesthetic, not its landlord, and a
# sibling app that moves or is deleted cannot take the look with it.
SHARE_SKIN = Path.home() / ".hermes" / "share" / "skin" / "skin.css"


def skin_path() -> Path:
    """The stylesheet the family shares, resolved the way every member resolves it.

    $DJ_SKIN first, so a test or a fork can point at its own copy, then the family's home. The
    order matters: the override is how the acceptance test proves the Console reads the shared
    file and not a stale copy of it.
    """
    override = os.environ.get("DJ_SKIN")
    return Path(override).expanduser() if override else SHARE_SKIN
_CHUNK = 64 * 1024
_MAX_BODY = 64 * 1024


def _tailscale_ip() -> str | None:
    """Best-effort tailnet address, so the start-up block can name the phone URL."""
    try:
        out = subprocess.run(
            ["tailscale", "ip", "-4"], capture_output=True, text=True, timeout=3
        )
        if out.returncode == 0:
            first = out.stdout.strip().splitlines()
            if first:
                return first[0].strip()
    except (OSError, subprocess.SubprocessError):
        pass
    return None


class Handler(BaseHTTPRequestHandler):
    server_version = "djset-gui/1.0"
    protocol_version = "HTTP/1.1"

    # -- plumbing ---------------------------------------------------------

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002 - stdlib signature
        if self.path.startswith(("/api/peaks", "/api/audio", "/static", "/console", "/crate")):
            return  # static noise; keep the terminal readable
        sys.stderr.write(f"  {self.command} {self.path}\n")

    def _send(self, status: int, body: bytes, ctype: str, extra: dict[str, str] | None = None) -> None:
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        for key, value in (extra or {}).items():
            self.send_header(key, value)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _json(self, doc: Any, status: int = 200) -> None:
        body = json.dumps(doc, ensure_ascii=False, allow_nan=False).encode("utf-8")
        self._send(status, body, "application/json; charset=utf-8")

    def _error(self, status: int, message: str) -> None:
        self._json({"error": message, "status": int(status)}, status)

    def _body(self) -> dict[str, Any]:
        length = int(self.headers.get("Content-Length") or 0)
        if length <= 0:
            return {}
        if length > _MAX_BODY:
            raise ValueError(f"request body of {length} bytes is over the {_MAX_BODY} byte limit")
        raw = self.rfile.read(length)
        doc = json.loads(raw.decode("utf-8"))
        if not isinstance(doc, dict):
            raise ValueError("expected a JSON object")
        return doc

    def do_HEAD(self) -> None:  # noqa: N802 - stdlib name
        self.do_GET()

    def do_POST(self) -> None:  # noqa: N802 - stdlib name
        path = urllib.parse.urlsplit(self.path).path
        try:
            body = self._body()
            if path == "/api/verdict":
                self._json(
                    actions.verdict(
                        kind=str(body.get("kind") or ""),
                        lead=str(body.get("lead") or ""),
                        bed=str(body.get("bed") or ""),
                        why=str(body.get("why") or ""),
                        meta=body.get("meta") if isinstance(body.get("meta"), dict) else None,
                    )
                )
                return
            if path == "/api/session":
                self._json(
                    actions.session_edit(
                        project_id=str(body.get("project_id") or ""),
                        op=str(body.get("op") or ""),
                        master_tempo=body.get("master_tempo"),
                        from_index=body.get("from_index"),
                        length_bars=body.get("length_bars"),
                        kind=body.get("kind"),
                    )
                )
                return
            if path == "/api/headphones":
                self._json(
                    actions.headphones(
                        device=body.get("device") or None,
                        usb_profile=body.get("usb_profile") or None,
                    )
                )
                return
            if path == "/api/render":
                self._json(
                    actions.render(
                        bed_id=str(body.get("bed_id") or ""),
                        flavor=str(body.get("flavor") or "identity"),
                        lead_id=body.get("lead_id") or None,
                        seconds=body.get("seconds"),
                    ),
                    status=202,
                )
                return
            if path == "/api/mashup":
                self._json(
                    actions.mashup_render(
                        lead_id=str(body.get("lead_id") or ""),
                        bed_id=str(body.get("bed_id") or ""),
                        flavor=str(body.get("flavor") or "identity"),
                        seconds=body.get("seconds"),
                        duck=float(body.get("duck") or 0.0),
                        bed_under=float(body.get("bed_under") or 3.0),
                        lead_in_full=bool(body.get("lead_in_full", True)),
                    ),
                    status=202,
                )
                return
            if path == "/api/set/edit":
                self._json(
                    actions.set_edit(
                        project_id=str(body.get("project_id") or ""),
                        op=str(body.get("op") or ""),
                        index=int(body.get("index") or 0),
                    )
                )
                return
            if path == "/api/set/repoint":
                self._json(
                    actions.set_repoint(
                        project_id=str(body.get("project_id") or ""),
                        index=int(body.get("index") or 0),
                        path=(str(body["path"]) if body.get("path") else None),
                    )
                )
                return
            if path == "/api/export":
                self._json(
                    actions.set_export(
                        project_id=str(body.get("project_id") or ""),
                        formats=body.get("formats") if isinstance(body.get("formats"), list) else None,
                    ),
                    status=202,
                )
                return
            self._error(404, f"no POST route {path}")
        except (KeyError, ValueError, FileNotFoundError) as exc:
            self._error(400, str(exc))
        except BrokenPipeError:
            pass
        except Exception as exc:  # fail loudly, in the terminal and to the page
            import traceback

            traceback.print_exc(file=sys.stderr)
            self._error(500, f"{type(exc).__name__}: {exc}")

    def do_GET(self) -> None:  # noqa: N802 - stdlib name
        parsed = urllib.parse.urlsplit(self.path)
        path = urllib.parse.unquote(parsed.path)
        try:
            if path == "/api/bundle":
                self._json(data.bundle())
                return
            if path == "/api/render/status":
                job = urllib.parse.parse_qs(parsed.query).get("job", [None])[0]
                self._json(actions.render_status(job))
                return
            if path.startswith("/api/render/file/"):
                target = actions.render_file(path.rsplit("/", 1)[-1])
                if target is None:
                    self._error(404, "no finished render under that job")
                else:
                    self._stream(target, "audio/wav")
                return
            if path == "/api/mashup/status":
                job = urllib.parse.parse_qs(parsed.query).get("job", [None])[0]
                self._json(actions.mashup_status(job))
                return
            if path == "/api/export/status":
                job = urllib.parse.parse_qs(parsed.query).get("job", [None])[0]
                self._json(actions.export_status(job))
                return
            if path == "/api/export/file":
                q = urllib.parse.parse_qs(parsed.query)
                job = (q.get("job", [None])[0]) or ""
                name = (q.get("name", [None])[0]) or ""
                target = actions.export_file(job, name)
                if target is None:
                    self._error(404, "no exported file under that job")
                else:
                    self._stream(target, "application/octet-stream")
                return
            if path == "/api/mashup/renders":
                query = urllib.parse.parse_qs(parsed.query)
                self._json(
                    actions.mashup_renders(
                        lead_id=query.get("lead", [None])[0],
                        bed_id=query.get("bed", [None])[0],
                    )
                )
                return
            if path.startswith("/api/mashup/file/"):
                target = actions.mashup_file(path.rsplit("/", 1)[-1])
                if target is None:
                    self._error(404, "no finished pairing under that name")
                else:
                    self._stream(target, "audio/wav")
                return
            if path.startswith("/api/peaks/"):
                track_id = path.rsplit("/", 1)[-1]
                doc = data.peaks(track_id)
                if doc is None:
                    self._error(404, f"no audio or no decoder for {track_id}")
                else:
                    self._json(doc)
                return
            if path.startswith("/api/flavor/"):
                name = urllib.parse.unquote(path.rsplit("/", 1)[-1])
                doc = data.flavor_detail(name)
                if doc is None:
                    self._error(404, f"no flavor named {name}")
                else:
                    self._json(doc)
                return
            if path.startswith(("/api/audio/", "/media/")):
                self._audio(path.rsplit("/", 1)[-1])
                return
            if path == "/skin.css":
                self._skin()
                return
            if path in ("/", "/index.html"):
                self._send(200, apps.landing().encode(), "text/html; charset=utf-8")
                return
            if path in apps.ROUTES:
                page = apps.page_for(path)
                if page is None:  # the route table and the app registry disagree
                    self._error(500, f"no page for registered route {path}")
                else:
                    self._send(200, page.encode(), "text/html; charset=utf-8")
                return
            if path in ("/favicon.ico", "/apple-touch-icon.png"):
                self._send(204, b"", "image/png")
                return
            if path.startswith("/design/"):  # the fork is retired; the winner is the root
                self.send_response(HTTPStatus.MOVED_PERMANENTLY)
                self.send_header("Location", "/")
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            self._file(STATIC / path.lstrip("/"))
        except BrokenPipeError:
            pass
        except Exception as exc:
            import traceback

            traceback.print_exc(file=sys.stderr)
            self._error(500, f"{type(exc).__name__}: {exc}")

    # -- file serving -----------------------------------------------------

    def _skin(self) -> None:
        """Serve the shared stylesheet, or say in the terminal that the family has no skin.

        A missing skin is not a 404 nobody sees: the page would come up with no look at all, so
        the terminal names the path it looked for and the browser gets an empty stylesheet with
        the reason in it. Loud in both places, because a half-styled app reads as a broken app.
        """
        target = skin_path()
        if not target.is_file():
            sys.stderr.write(f"warning: family skin missing at {target} — serving an empty stylesheet\n")
            self._send(200, b"/* skin missing */\n", "text/css; charset=utf-8")
            return
        self._send(200, target.read_bytes(), "text/css; charset=utf-8")

    def _file(self, target: Path) -> None:
        target = target.resolve()
        if not str(target).startswith(str(STATIC.resolve())) or not target.is_file():
            self._error(404, f"not found: {target.name}")
            return
        ctype = mimetypes.guess_type(target.name)[0] or "application/octet-stream"
        if ctype.startswith("text/") or ctype in ("application/javascript", "application/json"):
            ctype += "; charset=utf-8"
        self._send(200, target.read_bytes(), ctype)

    def _audio(self, track_id: str) -> None:
        path = data.track_path(track_id)
        if path is None or not path.is_file():
            self._error(404, f"no audio for {track_id}")
            return
        self._stream(path, "audio/mp4")

    def _stream(self, path: Path, ctype: str) -> None:
        """Serve a file with ``Range`` support. One implementation, used by audio and renders."""
        size = path.stat().st_size
        rng = self.headers.get("Range")
        start, end = 0, size - 1
        partial = False
        if rng and rng.startswith("bytes="):
            raw = rng.split("=", 1)[1].split(",")[0]
            lo, _, hi = raw.partition("-")
            try:
                if lo:
                    start = int(lo)
                    end = int(hi) if hi else size - 1
                elif hi:
                    start = max(0, size - int(hi))
                partial = True
            except ValueError:
                start, end, partial = 0, size - 1, False
            end = min(end, size - 1)
            if start > end:
                self.send_response(HTTPStatus.REQUESTED_RANGE_NOT_SATISFIABLE)
                self.send_header("Content-Range", f"bytes */{size}")
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
        length = end - start + 1
        self.send_response(HTTPStatus.PARTIAL_CONTENT if partial else HTTPStatus.OK)
        self.send_header("Content-Type", ctype)
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Content-Length", str(length))
        if partial:
            self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
        self.send_header("Cache-Control", "public, max-age=86400")
        self.end_headers()
        if self.command == "HEAD":
            return
        with open(path, "rb") as fh:
            fh.seek(start)
            remaining = length
            while remaining > 0:
                chunk = fh.read(min(_CHUNK, remaining))
                if not chunk:
                    break
                self.wfile.write(chunk)
                remaining -= len(chunk)


def serve(host: str = "127.0.0.1", port: int = DEFAULT_PORT, *, open_browser: bool = False) -> int:
    if not STATIC.is_dir():
        sys.stderr.write(f"error: static assets missing at {STATIC}\n")
        return 2
    httpd = ThreadingHTTPServer((host, port), Handler)
    httpd.daemon_threads = True
    lan = host in ("0.0.0.0", "::")
    shown = "127.0.0.1" if lan else host
    print()
    print("  djset — the console")
    print(f"  serving  {STATIC}")
    print(f"  data     {data.DATA_ROOT}")
    print()
    print(f"  open     http://{shown}:{port}/")
    if lan:
        ip = _tailscale_ip() or _local_ip()
        if ip:
            print(f"  phone    http://{ip}:{port}/   (same network / tailnet)")
    print()
    print("  ctrl-c to stop")
    print()
    if open_browser:
        threading.Thread(
            target=lambda: __import__("webbrowser").open(f"http://127.0.0.1:{port}/"),
            daemon=True,
        ).start()
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\n  stopped")
    finally:
        httpd.server_close()
    return 0


def _local_ip() -> str | None:
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            sock.connect(("10.255.255.255", 1))
            return sock.getsockname()[0]
    except OSError:
        return None