"""The console, driven over real HTTP against a private data root.

This is the phase-3 test the brief asked for: start the server, POST a verdict, POST a render,
and check the *files* — not the responses. The response is a claim; the ledger line and the
rendered WAV are the evidence.

Two rules it enforces on itself:

* It binds port 0, so the kernel picks a free port. The brief said 8799 to keep away from the
  live server on 8777; a kernel-assigned port cannot collide with anything at all.
* It never points at the real data root. Every path is inside ``tmp_path``, and the test also
  hashes the real ledger before and after to prove the point rather than assert it.
"""

from __future__ import annotations

import hashlib
import json
import math
import sqlite3
import struct
import threading
import time
import urllib.error
import urllib.request
import wave
from pathlib import Path

import pytest

from djset.gui import actions, data, server
from djset.store import db

REAL_LEDGER = Path.home() / ".local" / "share" / "djset" / "taste" / "ledger.jsonl"


def _clicks(path: Path, *, bpm: float = 120.0, seconds: float = 20.0) -> Path:
    """A click train at a known tempo, so the bar grid has something real to lock onto."""
    sr = 22050
    beat = 60.0 / bpm
    frames = bytearray()
    for n in range(int(sr * seconds)):
        t = n / sr
        phase = (t % beat) / beat
        env = math.exp(-18.0 * phase)
        v = int(12000 * env * math.sin(2 * math.pi * 220.0 * t))
        frames += struct.pack("<hh", v, v)
    with wave.open(str(path), "wb") as fh:
        fh.setnchannels(2)
        fh.setsampwidth(2)
        fh.setframerate(sr)
        fh.writeframes(bytes(frames))
    return path


@pytest.fixture()
def root(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setattr(data, "DATA_ROOT", tmp_path)
    monkeypatch.setattr(data, "CATALOG_DB", tmp_path / "library" / "catalog.db")
    monkeypatch.setattr(data, "PROJECT_DB", tmp_path / "library.db")
    monkeypatch.setattr(data, "LEDGER", tmp_path / "taste" / "ledger.jsonl")
    monkeypatch.setattr(data, "PEAK_CACHE", tmp_path / "gui" / "peaks")

    audio = _clicks(tmp_path / "Test Artist - Test Track [deadbeef].wav")
    (tmp_path / "library").mkdir(exist_ok=True)

    conn = sqlite3.connect(tmp_path / "library" / "catalog.db")
    with conn:
        conn.executescript(
            """
            CREATE TABLE file (file_id TEXT PRIMARY KEY, path TEXT NOT NULL, size_bytes INTEGER);
            CREATE TABLE analysis (file_id TEXT PRIMARY KEY, bpm REAL, bpm_confidence REAL,
                key_name TEXT, camelot TEXT, key_confidence REAL, lufs REAL, true_peak_dbtp REAL,
                lra REAL, dr REAL, onset_energy REAL);
            """
        )
        conn.execute(
            "INSERT INTO file VALUES (?,?,?)",
            ("deadbeef0000", str(audio), audio.stat().st_size),
        )
        conn.execute(
            "INSERT INTO analysis VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            ("deadbeef0000", 120.0, 0.98, "A minor", "8A", 0.91, -13.2, -1.0, 4.1, 9.4, 0.52),
        )
    conn.close()

    ledger = tmp_path / "taste" / "ledger.jsonl"
    ledger.parent.mkdir(parents=True)
    ledger.write_text(
        json.dumps(
            {
                "schema": 1,
                "kind": "keep",
                "lead": "goodbye-horses",
                "bed": "tricky-hell",
                "at": "2026-12-07T10:01:15+00:00",
                "why": "keeper",
            },
            sort_keys=True,
        )
        + "\n"
    )

    project = tmp_path / "library.db"
    db.init_db(project)
    order = [
        {"title": "bauhaus-bela", "bpm": 120.0, "camelot": "8A", "energy": 0.4, "start_beat": 0},
        {"title": "tricky-hell", "bpm": 124.0, "camelot": "9A", "energy": 0.7, "start_beat": 192},
    ]
    now = "2026-12-11T00:00:00+00:00"
    conn = sqlite3.connect(project)
    with conn:
        conn.execute(
            "INSERT INTO mix_project (project_id, name, order_json, master_tempo, transition_bars,"
            " created_at, updated_at) VALUES (?,?,?,?,?,?,?)",
            ("p1", "test set", json.dumps(order), 122.0, 8.0, now, now),
        )
        conn.execute(
            "INSERT INTO mix_transition (transition_id, project_id, from_index, to_index, start_bar,"
            " length_bars, duration_bars, kind, curve, params_json, created_at)"
            " VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            ("t1", "p1", 0, 1, 48.0, 8.0, 8.0, "crossfade", "crossfade", "{}", now),
        )
    conn.close()
    return tmp_path


@pytest.fixture()
def base_url(root: Path):
    httpd = server.ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
    httpd.daemon_threads = True
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    host, port = httpd.server_address[:2]
    try:
        yield f"http://{host}:{port}"
    finally:
        httpd.shutdown()
        httpd.server_close()
        thread.join(timeout=5)


def _get(url: str, headers: dict[str, str] | None = None) -> tuple[int, dict[str, str], bytes]:
    req = urllib.request.Request(url, headers=headers or {})
    try:
        with urllib.request.urlopen(req, timeout=30) as res:
            return res.status, dict(res.headers), res.read()
    except urllib.error.HTTPError as exc:
        return exc.code, dict(exc.headers), exc.read()


def _post(url: str, payload: dict) -> tuple[int, dict]:
    body = json.dumps(payload).encode()
    req = urllib.request.Request(
        url, data=body, headers={"content-type": "application/json"}, method="POST"
    )
    try:
        with urllib.request.urlopen(req, timeout=30) as res:
            return res.status, json.loads(res.read())
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read() or b"{}")


def _real_ledger_digest() -> str | None:
    if not REAL_LEDGER.is_file():
        return None
    return hashlib.sha256(REAL_LEDGER.read_bytes()).hexdigest()


def test_root_serves_the_launcher(base_url: str) -> None:
    """`/` used to be the Console. It is the launcher now: the three apps and where they live,
    which is the whole point of one port with three routes."""
    status, headers, body = _get(f"{base_url}/")
    assert status == 200
    assert "text/html" in headers["Content-Type"]
    html = body.decode("utf-8").lower()
    for word in ("crate", "studio", "set"):
        assert word in html


def test_the_skin_is_served_from_the_family_share(base_url: str, tmp_path: Path, monkeypatch) -> None:
    """The look is not this app's to own: /skin.css serves the file the family names, not a copy.

    The Console used to carry the whole aesthetic in its own stylesheet, which made it the
    landlord of a family it is only one member of. The route reads the shared artifact instead,
    and $DJ_SKIN is how this test proves it is reading the file rather than a stale duplicate.
    """
    skin = tmp_path / "skin.css"
    skin.write_text(":root { --ink: #abcdef; }\n", encoding="utf-8")
    monkeypatch.setenv("DJ_SKIN", str(skin))
    status, headers, body = _get(f"{base_url}/skin.css")
    assert status == 200
    assert "text/css" in headers["Content-Type"]
    assert body.decode("utf-8") == skin.read_text(encoding="utf-8")


def test_a_missing_skin_is_an_empty_sheet_and_a_named_path(base_url: str, tmp_path: Path, monkeypatch) -> None:
    """No skin must not read as a working app.

    With nothing to serve the page would come up with no look at all, so the browser gets an
    empty sheet carrying the reason and the terminal names the path. Loud in both places, and
    never a silent 404 that leaves a half-styled page looking like a broken one.
    """
    missing = tmp_path / "not-there.css"
    monkeypatch.setenv("DJ_SKIN", str(missing))
    status, headers, body = _get(f"{base_url}/skin.css")
    assert status == 200
    assert "text/css" in headers["Content-Type"]
    assert body.decode("utf-8").strip() == "/* skin missing */"


def test_the_page_loads_the_shared_skin_before_its_own(base_url: str) -> None:
    """Order is the contract: the skin sets the look, the shell builds on it, the app finishes it."""
    _, _, body = _get(f"{base_url}/crate")
    html = body.decode("utf-8")
    assert html.index("/skin.css") < html.index("/shared/shell.css") < html.index("/crate/crate.css")


def test_every_app_has_a_page_and_one_launcher_lists_them(base_url: str) -> None:
    """Three apps, one port. The launcher is how he finds them from a phone without remembering
    three ports, so it has to name all three and each one has to answer."""
    status, _, body = _get(f"{base_url}/")
    assert status == 200
    landing = body.decode("utf-8")
    for route in ("/crate", "/studio", "/set"):
        assert f'href="{route}"' in landing, f"the launcher does not offer {route}"
        page_status, _, page = _get(f"{base_url}{route}")
        assert page_status == 200, f"{route} answered {page_status}"
        assert "<title>" in page.decode("utf-8")


def test_a_page_carries_only_its_own_app(base_url: str) -> None:
    """The split is in the code: a page that shipped another app's module or sheet would be the
    Console wearing three names."""
    for route, mine, theirs in (
        ("/crate", "/crate/crate.js", ("/studio/studio.js", "/setbuilder/setbuilder.js")),
        ("/studio", "/studio/studio.js", ("/crate/crate.js", "/setbuilder/setbuilder.js")),
        ("/set", "/setbuilder/setbuilder.js", ("/crate/crate.js", "/studio/studio.js")),
    ):
        _, _, body = _get(f"{base_url}{route}")
        html = body.decode("utf-8")
        assert mine in html, f"{route} does not load {mine}"
        for other in theirs:
            assert other not in html, f"{route} also loads {other}"
        assert "/shared/chrome.js" not in html, "the shell is imported by the app, not linked twice"


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """urllib follows redirects silently; this test is about the redirect itself."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: ANN001
        return None


def test_the_retired_design_tree_redirects_home(base_url: str) -> None:
    opener = urllib.request.build_opener(_NoRedirect)
    try:
        with opener.open(f"{base_url}/design/c/", timeout=10):
            raise AssertionError("the retired design path answered instead of redirecting")
    except urllib.error.HTTPError as exc:
        assert exc.code == 301
        assert exc.headers["Location"] == "/"


def test_bundle_carries_the_whole_state(base_url: str) -> None:
    status, _, body = _get(f"{base_url}/api/bundle")
    assert status == 200
    doc = json.loads(body)
    assert doc["library"]["count"] == 1
    track = doc["library"]["tracks"][0]
    assert track["id"] == "deadbeef"
    assert track["bpm"] == 120.0
    assert {"key": "8A", "why": "same"} in track["compatible"]
    assert len(doc["session"]["tracks"]) == 2
    assert doc["session"]["transitions"][0]["length_bars"] == 8.0
    assert len(doc["flavors"]) == 6


def test_audio_streams_with_range_support(base_url: str, root: Path) -> None:
    full_status, headers, body = _get(f"{base_url}/api/audio/deadbeef")
    assert full_status == 200
    assert headers["Content-Type"] == "audio/mp4"
    assert headers["Accept-Ranges"] == "bytes"
    assert len(body) == (root / "Test Artist - Test Track [deadbeef].wav").stat().st_size

    part_status, part_headers, part = _get(
        f"{base_url}/api/audio/deadbeef", {"Range": "bytes=0-1023"}
    )
    assert part_status == 206, "Safari will not play an <audio> source that ignores Range"
    assert part_headers["Content-Range"] == f"bytes 0-1023/{len(body)}"
    assert part == body[:1024]


def test_peaks_carry_a_bar_grid_from_the_measured_tempo(base_url: str) -> None:
    status, _, body = _get(f"{base_url}/api/peaks/deadbeef")
    assert status == 200
    doc = json.loads(body)
    assert len(doc["peaks"]) > 100
    assert doc["duration"] > 15
    grid = doc["grid"]
    assert grid is not None, "the catalogue knows the tempo, so the page must be able to draw bars"
    assert grid["bpm"] == 120.0
    assert abs(grid["bar_s"] - 2.0) < 1e-6
    assert grid["strength"] > 1.0, "a click train at 120 has onsets; the phase must beat a guess"


def test_verdict_over_http_appends_one_line(base_url: str, root: Path) -> None:
    ledger = root / "taste" / "ledger.jsonl"
    before = ledger.read_bytes()
    status, doc = _post(
        f"{base_url}/api/verdict",
        {"kind": "keep", "lead": "Test Artist — Test Track", "bed": "tricky-hell", "why": "it lands"},
    )
    assert status == 200
    assert doc["ok"] is True
    assert doc["recorded_as"] == "keep"

    after = ledger.read_bytes()
    assert after.startswith(before), "append-only: the earlier bytes must survive byte for byte"
    lines = [json.loads(x) for x in after.decode().splitlines() if x.strip()]
    assert len(lines) == 2
    assert lines[-1]["lead"] == "Test Artist — Test Track"
    assert lines[-1]["why"] == "it lands"


def test_a_bad_verdict_is_a_400_not_a_crash(base_url: str) -> None:
    status, doc = _post(f"{base_url}/api/verdict", {"kind": "maybe", "lead": "a", "bed": "b"})
    assert status == 400
    assert "unknown verdict" in doc["error"]


def test_session_tempo_edit_hits_the_store(base_url: str, root: Path) -> None:
    status, doc = _post(
        f"{base_url}/api/session", {"project_id": "p1", "op": "tempo", "master_tempo": 124.25}
    )
    assert status == 200
    assert doc["session"]["master_tempo"] == 124.25
    conn = sqlite3.connect(root / "library.db")
    got = conn.execute("SELECT master_tempo FROM mix_project WHERE project_id='p1'").fetchone()[0]
    conn.close()
    assert got == 124.25


def test_render_runs_the_real_pipeline_and_reports_measured_numbers(
    base_url: str, root: Path
) -> None:
    status, job = _post(
        f"{base_url}/api/render", {"bed_id": "deadbeef", "flavor": "tape-bed", "lead_id": None}
    )
    assert status == 202
    assert job["state"] == "running"

    deadline = time.time() + 180
    final = None
    while time.time() < deadline:
        _, _, raw = _get(f"{base_url}/api/render/status?job={job['job']}")
        doc = json.loads(raw)
        if doc["state"] != "running":
            final = doc
            break
        time.sleep(0.4)
    assert final is not None, "the render never finished"
    assert final["state"] == "done", final.get("error")

    out = Path(final["out"])
    assert out.is_file()
    assert out.stat().st_size > 10_000
    assert final["lufs_out"] is not None and final["true_peak_out"] is not None
    assert final["true_peak_out"] <= -0.9, "every render is pinned to -1.0 dBTP"

    served, headers, body = _get(f"{base_url}{final['url']}")
    assert served == 200
    assert headers["Content-Type"] == "audio/wav"
    assert len(body) == final["bytes"]


def test_a_render_link_outlives_the_process_that_made_it(base_url: str, root: Path) -> None:
    status, job = _post(
        f"{base_url}/api/render", {"bed_id": "deadbeef", "flavor": "identity", "lead_id": None}
    )
    assert status == 202
    final = None
    deadline = time.time() + 180
    while time.time() < deadline:
        _, _, raw = _get(f"{base_url}/api/render/status?job={job['job']}")
        doc = json.loads(raw)
        if doc["state"] != "running":
            final = doc
            break
        time.sleep(0.4)
    assert final and final["state"] == "done", final
    assert final["url"].endswith(".wav"), "the link must name the file, not a job that dies with the server"

    # A restart loses the in-memory job registry but not the WAV. The link has to still work.
    actions._renders.clear()
    served, headers, body = _get(f"{base_url}{final['url']}")
    assert served == 200
    assert headers["Content-Type"] == "audio/wav"
    assert len(body) == final["bytes"]


def test_the_real_ledger_is_never_touched(base_url: str) -> None:
    before = _real_ledger_digest()
    _post(f"{base_url}/api/verdict", {"kind": "reject", "lead": "x", "bed": "y", "why": "no"})
    assert _real_ledger_digest() == before, "a test wrote to his taste ledger — the data root leaked"


# ------------------------------------------------------------------ headphones

def _pretend(monkeypatch: pytest.MonkeyPatch, connection: str | None) -> None:
    """Stand in for CoreAudio. The resolver, the catalogue and the words are the real ones."""
    from djset.headphones import modes

    monkeypatch.setattr(
        data,
        "detected_output",
        lambda ttl=30.0: modes.Detected(
            device_name="Beats Studio Pro",
            transport="coreaudio_device_type_test",
            connection=connection,
            output_source="Beats Studio Pro",
            source="test",
        ),
    )


def test_the_bundle_discloses_which_configuration_the_curve_measures(
    base_url: str, root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _pretend(monkeypatch, "usb-c")
    _post(f"{base_url}/api/headphones", {"device": "beats-studio-pro"})

    status, _, body = _get(f"{base_url}/api/bundle")
    assert status == 200
    hp = json.loads(body)["headphones"]
    assert hp["device"]["id"] == "beats-studio-pro"
    assert hp["basis"] == "unmeasured"
    assert hp["line"] == "NOT MEASURED on usb-c"
    assert hp["correction"] is None, "the page must not be handed figures for a curve we never measured"


def test_the_same_device_over_bluetooth_is_measured(
    base_url: str, root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _pretend(monkeypatch, "bluetooth")
    _post(f"{base_url}/api/headphones", {"device": "beats-studio-pro"})

    _, _, body = _get(f"{base_url}/api/bundle")
    hp = json.loads(body)["headphones"]
    assert hp["basis"] == "measured"
    assert hp["line"] == "measured on bluetooth"
    assert hp["correction"]["applied"] > 0


def test_the_earcup_profile_is_stored_as_his_setting_and_changes_no_claim(
    base_url: str, root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _pretend(monkeypatch, "usb-c")
    _post(f"{base_url}/api/headphones", {"device": "beats-studio-pro"})
    status, doc = _post(f"{base_url}/api/headphones", {"usb_profile": "entertainment"})
    assert status == 200
    assert doc["usb_profile"] == "entertainment"
    assert doc["usb_profile_basis"] == "your setting, not detected"
    assert doc["basis"] == "unmeasured", "a user setting cannot upgrade an unmeasured curve"

    stored = json.loads((root / "gui" / "settings.json").read_text())
    assert stored == {"device": "beats-studio-pro", "usb_profile": "entertainment"}


def test_an_earcup_profile_the_device_lacks_is_a_400(
    base_url: str, root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _pretend(monkeypatch, "usb-c")
    status, doc = _post(
        f"{base_url}/api/headphones", {"device": "sennheiser-hd-600", "usb_profile": "entertainment"}
    )
    assert status == 400
    assert "no USB-C profile" in doc["error"]


def test_an_unmeasured_curve_blocks_nothing(
    base_url: str, root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Disclosure, not a gate: a verdict lands while the curve is unmeasured."""
    _pretend(monkeypatch, "usb-c")
    _post(f"{base_url}/api/headphones", {"device": "beats-studio-pro"})
    ledger = root / "taste" / "ledger.jsonl"
    before = ledger.read_bytes()

    status, doc = _post(
        f"{base_url}/api/verdict",
        {"kind": "keep", "lead": "Test Artist — Test Track", "bed": "tricky-hell", "why": "unmeasured ears"},
    )
    assert status == 200, doc
    assert ledger.read_bytes().startswith(before)
    assert len(ledger.read_text().splitlines()) == 2