"""`djset serve`: the local web front end, on the standard library only.

Why ``http.server`` and not FastAPI: the repository's venv has no web framework,
and adding one to ``pyproject.toml`` would put a dependency in the tree and churn
``uv.lock`` for what is a static page plus six read-only JSON endpoints. The
stdlib server is threaded, serves ``Range`` requests (Safari insists on them for
``<audio>``), and keeps the whole front end installable with ``git pull``.
"""

from __future__ import annotations

import json
import mimetypes
import socket
import subprocess
import sys
import threading
import urllib.parse
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from . import data

STATIC = Path(__file__).resolve().parent / "static"
DEFAULT_PORT = 8777
DESIGNS = {
    "a": "The Crate",
    "b": "The Sleeve",
    "c": "The Console",
}
_CHUNK = 64 * 1024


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
    server_version = "djset-gui/0.1"
    protocol_version = "HTTP/1.1"

    # -- plumbing ---------------------------------------------------------

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002 - stdlib signature
        if self.path.startswith(("/design", "/static", "/media", "/api/peaks")):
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

    def do_HEAD(self) -> None:  # noqa: N802 - stdlib name
        self.do_GET()

    def do_GET(self) -> None:  # noqa: N802 - stdlib name
        parsed = urllib.parse.urlsplit(self.path)
        path = urllib.parse.unquote(parsed.path)
        try:
            if path == "/api/bundle":
                self._json(data.bundle())
                return
            if path.startswith("/api/peaks/"):
                track_id = path.rsplit("/", 1)[-1]
                doc = data.peaks(track_id)
                if doc is None:
                    self._error(404, f"no audio or no decoder for {track_id}")
                else:
                    self._json(doc)
                return
            if path.startswith("/media/"):
                self._media(path.rsplit("/", 1)[-1])
                return
            if path in ("/", "/index.html"):
                self._file(STATIC / "index.html")
                return
            if path in ("/favicon.ico", "/apple-touch-icon.png"):
                self._send(204, b"", "image/png")
                return
            if path.startswith("/design/"):
                self._design(path)
                return
            self._file(STATIC / path.lstrip("/"))
        except BrokenPipeError:
            pass
        except Exception as exc:  # a mockup must fail loudly, not silently
            import traceback

            traceback.print_exc(file=sys.stderr)
            self._error(500, f"{type(exc).__name__}: {exc}")

    # -- file serving -----------------------------------------------------

    def _design(self, path: str) -> None:
        parts = [p for p in path.split("/") if p]
        if len(parts) == 2 and not path.endswith("/"):  # /design/a -> /design/a/
            self.send_response(HTTPStatus.MOVED_PERMANENTLY)
            self.send_header("Location", f"/design/{parts[1]}/")
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        rel = "/".join(parts[1:])
        target = (STATIC / "design" / rel).resolve()
        root = (STATIC / "design").resolve()
        if not str(target).startswith(str(root)):
            self._error(403, "outside the design root")
            return
        if target.is_dir():
            target = target / "index.html"
        self._file(target)

    def _file(self, target: Path) -> None:
        target = target.resolve()
        if not str(target).startswith(str(STATIC.resolve())) or not target.is_file():
            self._error(404, f"not found: {target.name}")
            return
        ctype = mimetypes.guess_type(target.name)[0] or "application/octet-stream"
        if ctype.startswith("text/") or ctype in ("application/javascript", "application/json"):
            ctype += "; charset=utf-8"
        body = target.read_bytes()
        self._send(200, body, ctype)

    def _media(self, track_id: str) -> None:
        path = data.track_path(track_id)
        if path is None or not path.is_file():
            self._error(404, f"no audio for {track_id}")
            return
        size = path.stat().st_size
        ctype = "audio/mp4"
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
    print()
    print("  djset — local web front end")
    print(f"  serving  {STATIC}")
    print(f"  data     {data.DATA_ROOT}")
    print()
    print(f"  fork     http://{'127.0.0.1' if lan else host}:{port}/")
    for key, name in DESIGNS.items():
        print(f"  {key}        http://{'127.0.0.1' if lan else host}:{port}/design/{key}/   {name}")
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
