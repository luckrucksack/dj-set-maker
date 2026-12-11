"""Read the real stores and shape them for the browser.

Every number a page renders comes from a file on this machine. Where the data is
missing the field is ``None`` and the page shows a dash; nothing is filled in with
a plausible-looking stand-in. That rule is the whole point of the mockups: he
judges by feel, so the feel has to be built on his own records.
"""

from __future__ import annotations

import json
import math
import os
import re
import sqlite3
import subprocess
import threading
from pathlib import Path
from typing import Any, Iterable

DATA_ROOT = Path(
    os.environ.get("DJSET_DATA_DIR") or (Path.home() / ".local" / "share" / "djset")
)
CATALOG_DB = DATA_ROOT / "library" / "catalog.db"
PROJECT_DB = DATA_ROOT / "library.db"
LEDGER = DATA_ROOT / "taste" / "ledger.jsonl"
PREVIEWS = DATA_ROOT / "library" / "previews"
FLAVORS_DIR = Path(__file__).resolve().parent.parent / "effects" / "flavors"
PEAK_CACHE = DATA_ROOT / "gui" / "peaks"

_HASH_RE = re.compile(r"\[([0-9a-f]{8})\]")
_NAME_RE = re.compile(r"^(?P<artist>[^-]+?)\s+-\s+(?P<title>.+?)\s*\[[0-9a-f]{8}\]")

# Session and ledger slugs are the titles he actually stored. These expansions are
# taken from the slug itself, from the ledger's own A/B text, or from the sidecar
# that carries the same file — never guessed from genre or era. A slug missing here
# is shown as the slug, because his working title is data and an invented artist is
# not.
_SLUGS: dict[str, tuple[str, str]] = {
    "bauhaus-bela": ("Bauhaus", "Bela Lugosi's Dead"),
    "nv-too-drunk": ("Nouvelle Vague", "Too Drunk to Fuck"),
    "surfaris-wipeout": ("The Surfaris", "Wipe Out"),
    "sonicyouth-kool": ("Sonic Youth", "Kool Thing"),
    "spacemen3-walkin": ("Spacemen 3", "Walking with Jesus"),
    "devo-whip-it": ("Devo", "Whip It"),
    "hayseed-highway": ("Hayseed Dixie", "Highway to Hell"),
    "gangof4-damaged": ("Gang of Four", "Damaged Goods"),
    "cure-a-forest": ("The Cure", "A Forest"),
    "can-vitamin-c": ("Can", "Vitamin C"),
    "esquivel-muchacha": ("Esquivel", "Mucha Muchacha"),
    "tomtom-genius": ("Tom Tom Club", "Genius of Love"),
    "massiveattack-angel": ("Massive Attack", "Angel"),
    "pixies-gigantic": ("Pixies", "Gigantic"),
    "mulatu-yekermo": ("Mulatu Astatke", "Yèkèrmo Sèw"),
    "air-kelly": ("Air", "Kelly Watch the Stars"),
    "blondie-heart-glass": ("Blondie", "Heart of Glass"),
    "denny-quiet-village": ("Martin Denny", "Quiet Village"),
    "siouxsie-cities-dust": ("Siouxsie and the Banshees", "Cities in Dust"),
    "goodbye-horses": ("Q Lazzarus", "Goodbye Horses"),
    "ministry-hotrod": ("Ministry", "Jesus Built My Hotrod"),
    "depeche-personal-jesus": ("Depeche Mode", "Personal Jesus"),
    "barracuda": ("Heart", "Barracuda"),
    "bohemian": ("Queen", "Bohemian Rhapsody"),
    "tricky-hell": ("Tricky", "Hell Is Round the Corner"),
    "portishead-glory-box": ("Portishead", "Glory Box"),
    "scala-teen-spirit": ("Scala & Kolacny Brothers", "Teen Spirit"),
    "scala-creep": ("Scala & Kolacny Brothers", "Creep"),
    "joydivision-lwtua": ("Joy Division", "Love Will Tear Us Apart"),
    "hayseed-war-pigs": ("Hayseed Dixie", "War Pigs"),
    "floyd-days": ("Pink Floyd", "One of These Days"),
    "alone-now": ("Tiffany", "I Think We're Alone Now"),
    "neworder-blue-monday": ("New Order", "Blue Monday"),
    "jamc-head-on": ("The Jesus and Mary Chain", "Head On"),
    "b52-rocklobster": ("The B-52's", "Rock Lobster"),
    "publicimage-rise": ("Public Image Ltd", "Rise"),
    "suicide-ghost-rider": ("Suicide", "Ghost Rider"),
    "deltron-3030": ("Deltron 3030", "3030"),
    "cocteau-carolyn": ("Cocteau Twins", "Carolyn's Fingers"),
    "nv-love-tear": ("Nouvelle Vague", "Love Will Tear Us Apart"),
    "vsq-closer": ("Vitamin String Quartet", "Closer"),
    "vsq-paranoid": ("Vitamin String Quartet", "Paranoid"),
    "nv-cant-get-enough": ("Nouvelle Vague", "I Just Can't Get Enough"),
}

_peaks_lock = threading.Lock()


def _ro(path: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    return conn


def _num(value: Any) -> float | None:
    try:
        out = float(value)
    except (TypeError, ValueError):
        return None
    return None if math.isnan(out) else out


def display_name(slug: str | None) -> dict[str, str]:
    """A stored slug turned into something readable, honestly."""
    if not slug:
        return {"artist": "", "title": "", "slug": ""}
    hit = _SLUGS.get(slug)
    if hit:
        return {"artist": hit[0], "title": hit[1], "slug": slug}
    return {"artist": "", "title": slug, "slug": slug}


# --------------------------------------------------------------------------- library


def _norm(text: str) -> str:
    """Join key for the curation table: case, accents and parentheticals are noise."""
    import unicodedata

    base = unicodedata.normalize("NFKD", text or "")
    base = "".join(ch for ch in base if not unicodedata.combining(ch))
    base = re.sub(r"\([^)]*\)", "", base)
    base = re.sub(r"[^a-z0-9]+", " ", base.lower())
    return base.strip()


def _sidecar(path: Path) -> dict[str, Any]:
    try:
        with open(path.with_suffix(".json"), encoding="utf-8") as fh:
            doc = json.load(fh)
    except (OSError, ValueError):
        return {}
    match = doc.get("match") or {}
    acq = doc.get("acquisition") or {}
    return {
        "artist": match.get("itunes_artist") or acq.get("artist") or "",
        "title": match.get("itunes_track") or acq.get("track") or "",
        "album": match.get("itunes_album") or "",
        "genre": match.get("genre") or "",
        "seconds": _num(doc.get("duration_s")),
        "plays": acq.get("plays"),
        "loved": bool(acq.get("loved")),
    }


def library() -> dict[str, Any]:
    """The crate: every analysed preview, with the numbers he actually curates on."""
    if not CATALOG_DB.exists():
        return {"count": 0, "tracks": [], "facets": {}, "error": f"no catalog at {CATALOG_DB}"}

    conn = _ro(CATALOG_DB)
    try:
        rows = conn.execute(
            """
            SELECT f.file_id, f.path, f.size_bytes,
                   a.bpm, a.bpm_confidence, a.key_name, a.camelot, a.key_confidence,
                   a.lufs, a.true_peak_dbtp, a.lra, a.dr, a.onset_energy
            FROM file f
            LEFT JOIN analysis a ON a.file_id = f.file_id
            ORDER BY f.path COLLATE NOCASE
            """
        ).fetchall()
        cur = {}
        for r in conn.execute(
            """SELECT artist, track, articulation, pulse, dyn_range, width, tempo,
                      stereo, era, function, role_grade FROM curation"""
        ):
            cur[(_norm(str(r["artist"])), _norm(str(r["track"])))] = r
    finally:
        conn.close()

    tracks: list[dict[str, Any]] = []
    for row in rows:
        path = Path(row["path"])
        side = _sidecar(path)
        m = _NAME_RE.match(path.stem)
        artist = side.get("artist") or (m.group("artist").strip() if m else "")
        title = side.get("title") or (m.group("title").strip() if m else path.stem)
        c = cur.get((_norm(artist), _norm(title)))
        hash_match = _HASH_RE.search(path.stem)
        track_id = hash_match.group(1) if hash_match else row["file_id"][:8]
        tracks.append(
            {
                "id": track_id,
                "artist": artist,
                "title": title,
                "album": side.get("album", ""),
                "genre": side.get("genre", ""),
                "album_seconds": side.get("seconds"),
                "plays": side.get("plays"),
                "loved": side.get("loved"),
                "bpm": round(_num(row["bpm"]) or 0, 1) or None,
                "bpm_conf": round(_num(row["bpm_confidence"]) or 0, 3) or None,
                "key": row["key_name"] or "",
                "camelot": row["camelot"] or "",
                "lufs": round(_num(row["lufs"]) or 0, 1) or None,
                "peak": round(_num(row["true_peak_dbtp"]) or 0, 1) or None,
                "lra": round(_num(row["lra"]) or 0, 1) or None,
                "dr": round(_num(row["dr"]) or 0, 1) or None,
                "onset": round(_num(row["onset_energy"]) or 0, 2) or None,
                "articulation": round(_num(c["articulation"]) or 0, 3) if c else None,
                "pulse": round(_num(c["pulse"]) or 0, 3) if c else None,
                "width": round(_num(c["width"]) or 0, 3) if c else None,
                "stereo": (c["stereo"] if c else "") or "",
                "grade": (c["role_grade"] if c else "") or "",
                "media": f"/media/{track_id}",
            }
        )

    def tally(key: str) -> list[dict[str, Any]]:
        counts: dict[str, int] = {}
        for t in tracks:
            value = t.get(key) or "unknown"
            counts[value] = counts.get(value, 0) + 1
        return [
            {"value": k, "n": v}
            for k, v in sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))
        ]

    bpms = [t["bpm"] for t in tracks if t["bpm"]]
    return {
        "count": len(tracks),
        "source": str(CATALOG_DB),
        "tracks": tracks,
        "facets": {
            "genre": tally("genre"),
            "stereo": tally("stereo"),
            "grade": tally("grade"),
            "camelot": sorted({t["camelot"] for t in tracks if t["camelot"]}),
        },
        "bpm_range": [min(bpms), max(bpms)] if bpms else None,
    }


def track_path(track_id: str) -> Path | None:
    """Resolve a public track id back to the audio file it names."""
    if not CATALOG_DB.exists():
        return None
    conn = _ro(CATALOG_DB)
    try:
        for (raw,) in conn.execute("SELECT path FROM file"):
            path = Path(raw)
            m = _HASH_RE.search(path.stem)
            if m and m.group(1) == track_id and path.exists():
                return path
    finally:
        conn.close()
    return None


# ----------------------------------------------------------------------------- taste


def taste() -> dict[str, Any]:
    """The ledger: his verdicts, in his words."""
    entries: list[dict[str, Any]] = []
    counts = {"keep": 0, "reject": 0, "note": 0, "shown": 0}
    if LEDGER.exists():
        with open(LEDGER, encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if not line:
                    continue
                try:
                    row = json.loads(line)
                except ValueError:
                    continue
                kind = row.get("kind") or "note"
                counts[kind] = counts.get(kind, 0) + 1
                meta = row.get("meta") or {}
                slug = meta.get("slug") or ""
                lead = row.get("lead") or ""
                bed = row.get("bed") or ""
                name = slug or ""
                if not name and lead and bed:
                    name = f"{lead} vs. {bed}"
                entries.append(
                    {
                        "at": row.get("at") or "",
                        "kind": kind,
                        "name": name,
                        "lead": display_name(lead),
                        "bed": display_name(bed),
                        "why": row.get("why") or "",
                        "meta": {
                            k: meta[k]
                            for k in (
                                "keeper_id",
                                "slot",
                                "master_bpm",
                                "lufs",
                                "true_peak_db",
                                "bed_cents",
                                "bed_error_cents",
                                "family",
                                "batch",
                            )
                            if k in meta
                        },
                    }
                )
    keepers = [e for e in entries if e["kind"] == "keep"]
    rejects = [e for e in entries if e["kind"] == "reject"]
    return {
        "counts": counts,
        "entries": entries,
        "keepers": keepers,
        "rejects": rejects,
        "source": str(LEDGER),
    }


# --------------------------------------------------------------------------- flavors


def flavors() -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for path in sorted(FLAVORS_DIR.glob("*.json")):
        try:
            with open(path, encoding="utf-8") as fh:
                doc = json.load(fh)
        except (OSError, ValueError):
            continue
        modules = doc.get("modules") or []
        out.append(
            {
                "name": doc.get("name") or path.stem,
                "description": doc.get("description") or "",
                "modules": len(modules),
                "types": [m.get("type") for m in modules if m.get("type")],
                "file": path.name,
            }
        )
    order = ["identity", "pingpong-lounge", "exotica-bright", "tape-bed", "radio-edit", "dub-smear"]
    out.sort(key=lambda f: order.index(f["name"]) if f["name"] in order else 99)
    return out


# --------------------------------------------------------------------------- session


def session() -> dict[str, Any]:
    """The mix as it stands: the project with the most tracks in the project store."""
    if not PROJECT_DB.exists():
        return {"name": "", "tracks": [], "error": f"no project store at {PROJECT_DB}"}
    conn = _ro(PROJECT_DB)
    try:
        best = None
        for row in conn.execute(
            "SELECT project_id, name, master_tempo, transition_bars, order_json FROM mix_project"
        ):
            try:
                order = json.loads(row["order_json"] or "[]")
            except ValueError:
                order = []
            if best is None or len(order) > len(best[2]):
                best = (row["project_id"], row, order)
        if best is None:
            return {"name": "", "tracks": []}
        project_id, row, order = best
        transitions = [
            dict(t)
            for t in conn.execute(
                """SELECT from_index, to_index, start_bar, length_bars, kind, curve, strength
                   FROM mix_transition WHERE project_id = ? ORDER BY from_index""",
                (project_id,),
            )
        ]
    finally:
        conn.close()

    tracks = []
    for i, item in enumerate(order):
        slug = item.get("title") or ""
        name = display_name(slug)
        tracks.append(
            {
                "index": i + 1,
                "slug": slug,
                "artist": name["artist"],
                "title": name["title"],
                "bpm": round(_num(item.get("bpm")) or 0, 1) or None,
                "camelot": item.get("camelot") or "",
                "energy": round(_num(item.get("energy")) or 0, 4) if item.get("energy") is not None else None,
                "seconds": _num(item.get("duration_s")),
                "in_beat": _num(item.get("in_beat")),
                "audio": bool(item.get("path") and Path(item["path"]).exists()),
            }
        )
    total = sum(float(t["seconds"] or 0.0) for t in tracks)
    return {
        "name": row["name"] or "untitled",
        "project_id": project_id,
        "master_tempo": round(_num(row["master_tempo"]) or 0, 2) or None,
        "transition_bars": _num(row["transition_bars"]),
        "tracks": tracks,
        "transitions": transitions,
        "total_seconds": round(total, 1),
        "source": str(PROJECT_DB),
    }


# ----------------------------------------------------------------------------- peaks


def peaks(track_id: str, buckets: int = 480) -> dict[str, Any] | None:
    """Real waveform envelope, decoded with the system ffmpeg and cached on disk.

    Nothing is synthesised: if the audio cannot be decoded the answer is ``None``
    and the page draws no waveform rather than a decorative one.
    """
    cached = PEAK_CACHE / f"{track_id}.json"
    if cached.exists():
        try:
            with open(cached, encoding="utf-8") as fh:
                return json.load(fh)
        except (OSError, ValueError):
            pass
    path = track_path(track_id)
    if path is None:
        return None
    with _peaks_lock:
        if cached.exists():  # another thread won the race
            try:
                with open(cached, encoding="utf-8") as fh:
                    return json.load(fh)
            except (OSError, ValueError):
                pass
        try:
            raw = subprocess.run(
                [
                    "ffmpeg", "-v", "quiet", "-i", str(path),
                    "-ac", "1", "-ar", "8000", "-f", "s16le", "-",
                ],
                capture_output=True,
                check=True,
                timeout=60,
            ).stdout
        except (OSError, subprocess.SubprocessError):
            return None
        import array

        samples = array.array("h")
        samples.frombytes(raw)
        if not samples:
            return None
        step = max(1, len(samples) // buckets)
        out: list[float] = []
        for start in range(0, len(samples) - step + 1, step):
            chunk = samples[start : start + step]
            acc = 0
            for v in chunk:
                acc += v * v
            out.append(round(math.sqrt(acc / len(chunk)) / 32768.0, 4))
        top = max(out) or 1.0
        doc = {
            "id": track_id,
            "duration": round(len(samples) / 8000.0, 2),
            "peaks": [round(v / top, 3) for v in out],
            "source": str(path),
        }
        try:
            PEAK_CACHE.mkdir(parents=True, exist_ok=True)
            with open(cached, "w", encoding="utf-8") as fh:
                json.dump(doc, fh)
        except OSError:
            pass
        return doc


# ---------------------------------------------------------------------------- bundle


def bundle() -> dict[str, Any]:
    lib = library()
    ses = session()
    tas = taste()
    flav = flavors()

    pairing = None
    for entry in tas["keepers"]:
        if entry["lead"]["slug"] == "goodbye-horses" and entry["bed"]["slug"] == "tricky-hell":
            pairing = entry
            break
    if pairing is None and tas["keepers"]:
        pairing = tas["keepers"][-1]

    return {
        "library": lib,
        "session": ses,
        "taste": tas,
        "flavors": flav,
        "pairing": pairing,
        "data_root": str(DATA_ROOT),
        "sources": {
            "catalog": str(CATALOG_DB),
            "projects": str(PROJECT_DB),
            "ledger": str(LEDGER),
            "flavors": str(FLAVORS_DIR),
        },
    }
