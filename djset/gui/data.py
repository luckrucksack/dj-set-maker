"""Read the real stores and shape them for the browser.

Every number a page renders comes from a file on this machine. Where the data is
missing the field is ``None`` and the page shows a dash; nothing is filled in with
a plausible-looking stand-in. That rule is the whole point of the mockups: he
judges by feel, so the feel has to be built on his own records.
"""

from __future__ import annotations

import array
import json
import math
import os
import re
import sqlite3
import subprocess
import threading
import time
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
    # A label the console wrote is "Artist — Title". Splitting it back is reading, not
    # inventing: the em dash is the separator this code put there in the first place.
    if " — " in slug:
        artist, _, title = slug.partition(" — ")
        return {"artist": artist.strip(), "title": title.strip(), "slug": slug}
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
        # `curation` is created by `djset curate`, not by the catalogue schema. A library that
        # has been scanned but never curated is a normal state, not an error: the crate shows
        # its measurements with the curation columns as dashes.
        cur = {}
        try:
            rows_cur = conn.execute(
                """SELECT artist, track, articulation, pulse, dyn_range, width, tempo,
                          stereo, era, function, role_grade FROM curation"""
            ).fetchall()
        except sqlite3.OperationalError:
            rows_cur = []
        for r in rows_cur:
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
                "key_conf": round(_num(row["key_confidence"]) or 0, 3) or None,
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


# ------------------------------------------------------------------- preview pool

#: Filename suffixes that are audio. The previews directory also holds JSON sidecars.
_AUDIO_EXT = {".m4a", ".mp3", ".wav", ".flac", ".aac", ".ogg"}
_FOLD_STOP = {"the", "a", "an", "and", "of", "feat", "ft", "remaster", "remastered", "version", "vs"}
_preview_cache: dict[str, Any] = {"key": None, "index": None}


def _fold_work(text: str, keep_parens: bool = False) -> str:
    """A work's identity with the spelling noise removed: accents, case, punctuation, brackets.

    The catalogue spells ``4 Étoiles``; the preview on disk is ``4 Etoiles``. Matching on the raw
    strings finds nothing, and matching on paths finds nothing either, because these are two
    different libraries. Folding both sides to unaccented lowercase words is what makes "the same
    work, spelled two ways" answerable at all.
    """
    import unicodedata

    s = unicodedata.normalize("NFKD", str(text or ""))
    s = "".join(ch for ch in s if not unicodedata.combining(ch))
    s = s.replace("&", " and ")
    if not keep_parens:
        s = re.sub(r"\([^)]*\)", " ", s.lower())
    else:
        s = s.lower()
    s = re.sub(r"[^a-z0-9]+", " ", s)
    return " ".join(s.split())


def _work_tokens(text: str, keep_parens: bool = False) -> frozenset[str]:
    return frozenset(
        t for t in _fold_work(text, keep_parens).split() if t not in _FOLD_STOP
    )


def _credit_of_path(path: Path) -> tuple[str, str]:
    stem = path.stem
    if stem.endswith("]") and " [" in stem:
        stem = stem[: stem.rindex(" [")]
    if " - " in stem:
        artist, _, title = stem.partition(" - ")
        return artist.strip(), title.strip()
    return "", stem.strip()


def preview_index() -> dict[str, Any]:
    """Every audio file in the preview pool, folded for work matching.

    Rebuilt only when the directory's file count or mtime changes, so a page load does not stat
    357 files. The pool is read from disk rather than from the catalogue on purpose: the
    catalogue holds 170 rows while the directory holds more audio than that, and a track that
    exists but was never catalogued can still be repointed to.
    """
    root = PREVIEWS
    if not root.is_dir():
        return {"by_work": {}, "by_title": {}, "count": 0}
    files = sorted(p for p in root.iterdir() if p.suffix.lower() in _AUDIO_EXT)
    key = (str(root), len(files), files[-1].stat().st_mtime_ns if files else 0)
    if _preview_cache["key"] == key:
        return _preview_cache["index"]
    by_work: dict[tuple[str, str], Path] = {}
    by_title: dict[str, list[Path]] = {}
    for f in files:
        artist, title = _credit_of_path(f)
        by_work.setdefault((_fold_work(artist), _fold_work(title)), f)
        by_title.setdefault(_fold_work(title), []).append(f)
    index = {"by_work": by_work, "by_title": by_title, "count": len(files)}
    _preview_cache["key"] = key
    _preview_cache["index"] = index
    return index


def match_preview(artist: str, title: str) -> dict[str, Any] | None:
    """The playable preview of this work, if the pool holds one, with how it was matched.

    Two strengths, both reported. ``artist+title`` is the same credit folded; ``title+artist
    tokens`` is the same title with one artist name containing the other, which catches
    "Siouxsie and the Banshees" against "Siouxsie & The Banshees" and nothing weaker. A preview
    whose title carries extra words the set's title does not (a remix, a live cut) is marked
    ``same_work_but`` so the offer never claims to be the record he had.
    """
    if not artist and not title:
        return None
    idx = preview_index()
    if not idx["count"]:
        return None
    a, t = _fold_work(artist), _fold_work(title)
    hit = idx["by_work"].get((a, t))
    how = "artist+title"
    if hit is None:
        for cand in idx["by_title"].get(t, []):
            ca = _work_tokens(_credit_of_path(cand)[0])
            mine = _work_tokens(artist)
            if mine and (mine <= ca or ca <= mine):
                hit, how = cand, "title+artist tokens"
                break
    if hit is None:
        return None
    c_artist, c_title = _credit_of_path(hit)
    # The remix marker lives inside the brackets that the identity fold removes, so it is read
    # back verbatim: a preview of the same work that is not the same mix has to say so in the
    # pool's own words, not in a bag of sorted tokens.
    variant = " ".join(re.findall(r"\(([^)]*)\)", c_title)).strip()
    return {
        "path": str(hit),
        "artist": c_artist,
        "title": c_title,
        "how": how,
        "same_work_but": variant,
    }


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
        if not name["title"]:
            # A slug the ledger cannot resolve is still the only name this entry has. Printing
            # two dashes would hide which track is missing its audio.
            name = {"artist": name["artist"], "title": slug.replace("-", " ")}
        on_disk = bool(item.get("path") and Path(item["path"]).exists())
        # A dead entry keeps its place in the set and carries the reason it cannot play. Dropping
        # it would quietly shrink a 41-track set to nothing, which is a worse lie than a broken
        # path: the set is a record of what he built, and the record survives the audio.
        play = {
            "ok": on_disk,
            "reason": ""
            if on_disk
            else (
                f"its audio was {item['path']}, which is no longer on disk"
                if item.get("path")
                else "the project store has no audio path for this entry"
            ),
            "preview": None if on_disk else match_preview(name["artist"], name["title"]),
        }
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
                "audio": on_disk,
                "source": "preview" if item.get("source") == "preview" else "full",
                "play": play,
            }
        )
    total = sum(float(t["seconds"] or 0.0) for t in tracks)
    playable = sum(float(t["seconds"] or 0.0) for t in tracks if t["audio"])
    return {
        "playable_seconds": round(playable, 1),
        "playable_tracks": sum(1 for t in tracks if t["audio"]),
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


def _bpm_for(track_id: str) -> float | None:
    """The catalogue's tempo for a track id, or None. Used to place the bar grid."""
    if not CATALOG_DB.exists():
        return None
    conn = _ro(CATALOG_DB)
    try:
        for row in conn.execute(
            "SELECT f.path, a.bpm FROM file f LEFT JOIN analysis a ON a.file_id = f.file_id"
        ):
            m = _HASH_RE.search(Path(row["path"]).stem)
            if m and m.group(1) == track_id:
                return _num(row["bpm"])
    finally:
        conn.close()
    return None


def _grid_phase(samples: array.array, sr: int, bar_s: float) -> tuple[float, float]:
    """Where the bars actually start, measured from the audio's own onsets.

    A tempo alone gives a grid, not a downbeat: drawing bar lines from t=0 would be a
    decoration that is wrong for any track that does not begin on a bar. This takes the
    onset envelope in 10 ms hops and picks the phase that puts the most transient energy
    on a bar line, then reports how much better that phase is than a random one.
    """
    hop = max(1, sr // 100)
    env: list[float] = []
    prev = 0.0
    for start in range(0, len(samples) - hop + 1, hop):
        chunk = samples[start : start + hop]
        acc = 0
        for v in chunk:
            acc += v * v
        e = math.sqrt(acc / len(chunk))
        env.append(max(0.0, e - prev))
        prev = e
    if not env:
        return 0.0, 0.0
    bar_hops = max(1, int(round(bar_s * 100)))
    best_phase, best_score = 0, -1.0
    scores: list[float] = []
    for phase in range(bar_hops):
        score = 0.0
        for i in range(phase, len(env), bar_hops):
            score += env[i]
        scores.append(score)
        if score > best_score:
            best_phase, best_score = phase, score
    mean = sum(scores) / len(scores) if scores else 0.0
    # How far the winning phase sits above the average phase: 1.0 means "no better than
    # a guess", so the page can say the grid is weak instead of implying it is exact.
    strength = (best_score / mean) if mean > 0 else 0.0
    return round(best_phase / 100.0, 2), round(strength, 2)


def peaks(track_id: str, buckets: int = 480) -> dict[str, Any] | None:
    """Real waveform envelope, decoded with the system ffmpeg and cached on disk.

    Nothing is synthesised: if the audio cannot be decoded the answer is ``None``
    and the page draws no waveform rather than a decorative one.
    """
    cached = PEAK_CACHE / f"{track_id}-v2.json"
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
        bpm = _bpm_for(track_id)
        grid = None
        if bpm:
            bar_s = 4.0 * 60.0 / bpm
            phase, strength = _grid_phase(samples, 8000, bar_s)
            grid = {
                "bpm": round(bpm, 2),
                "bar_s": round(bar_s, 4),
                "phase_s": phase,
                "strength": strength,
            }
        doc = {
            "id": track_id,
            "duration": round(len(samples) / 8000.0, 2),
            "peaks": [round(v / top, 3) for v in out],
            "grid": grid,
            "source": str(path),
        }
        try:
            PEAK_CACHE.mkdir(parents=True, exist_ok=True)
            with open(cached, "w", encoding="utf-8") as fh:
                json.dump(doc, fh)
        except OSError:
            pass
        return doc


# ------------------------------------------------------------------ derived, not stored


def compatible(camelot: str) -> list[dict[str, str]]:
    """The Camelot neighbours of a key, computed from the wheel rather than looked up.

    Same number is the same key; one step either way is the classic safe mix; the other
    letter at the same number is the relative major or minor. Anything else is a guess and
    is not listed.
    """
    if not camelot or len(camelot) < 2 or not camelot[:-1].isdigit():
        return []
    num = int(camelot[:-1])
    letter = camelot[-1]
    other = "B" if letter == "A" else "A"
    out = [{"key": camelot, "why": "same"}]
    for step in (-1, 1):
        n = ((num - 1 + step) % 12) + 1
        out.append({"key": f"{n}{letter}", "why": "adjacent"})
    out.append({"key": f"{num}{other}", "why": "relative"})
    return out


def _track_key(artist: str, title: str) -> str:
    return _norm(f"{artist} {title}")


def _history_for(entries: list[dict[str, Any]], artist: str, title: str) -> list[dict[str, Any]]:
    """Every ledger event that names this track, either side, newest first."""
    want = _track_key(artist, title)
    out: list[dict[str, Any]] = []
    for e in entries:
        if not e["lead"]["slug"] and not e["bed"]["slug"]:
            continue
        sides = []
        for side in ("lead", "bed"):
            name = e[side]
            if name["slug"] and _track_key(name["artist"], name["title"]) == want:
                sides.append(side)
        if sides:
            other = "bed" if sides[0] == "lead" else "lead"
            out.append(
                {
                    "at": e["at"],
                    "kind": e["kind"],
                    "side": sides[0],
                    "with": e[other]["title"] or e[other]["slug"],
                    "why": e["why"],
                }
            )
    out.sort(key=lambda r: r["at"], reverse=True)
    return out


def flavor_detail(name: str) -> dict[str, Any] | None:
    """One flavor with every module and its parameters, as the JSON file states them."""
    for path in sorted(FLAVORS_DIR.glob("*.json")):
        try:
            with open(path, encoding="utf-8") as fh:
                doc = json.load(fh)
        except (OSError, ValueError):
            continue
        if (doc.get("name") or path.stem) != name:
            continue
        return {
            "name": doc.get("name") or path.stem,
            "description": doc.get("description") or "",
            "file": str(path),
            "modules": [
                {"type": m.get("type"), "params": {k: v for k, v in m.items() if k != "type"}}
                for m in (doc.get("modules") or [])
            ],
        }
    return None


# ---------------------------------------------------------------------------- bundle


# --------------------------------------------------------------- headphones

#: The console's own settings — which device he is listening on, and which of the three earcup
#: EQ profiles he has selected. Deliberately *not* the ledger and *not* the project store: this
#: is UI state, and a user-set control must never be mistaken for something the machine read.
_HP_LOCK = threading.Lock()
_HP_DETECTED: dict[str, Any] = {"at": 0.0, "value": None}


def settings_path() -> Path:
    return DATA_ROOT / "gui" / "settings.json"


def gui_settings() -> dict[str, Any]:
    try:
        doc = json.loads(settings_path().read_text())
    except (OSError, ValueError):
        return {}
    return doc if isinstance(doc, dict) else {}


def detected_output(ttl: float = 30.0) -> Any:
    """Which transport the default output is on, asked of macOS and cached.

    ``system_profiler`` costs about a second, so the answer is cached for half a minute. A
    machine that cannot be asked caches ``None`` for the same period rather than paying the
    probe on every page load. ``None`` is not "unknown headphone" — it is "this machine did not
    answer", and the page says that instead of guessing.
    """
    now = time.monotonic()
    with _HP_LOCK:
        if _HP_DETECTED["at"] and now - _HP_DETECTED["at"] < ttl:
            return _HP_DETECTED["value"]
    value = None
    try:
        from ..headphones import modes as hp_modes

        value = hp_modes.detect()
    except Exception:  # a machine that cannot answer is a fact, not a crash
        value = None
    with _HP_LOCK:
        _HP_DETECTED["at"] = now
        _HP_DETECTED["value"] = value
    return value


def _match_device(devices: list[Any], machine_name: str) -> Any | None:
    """The catalogue entry the machine's own device name names, or ``None``.

    Only a whole-word containment test, and only when exactly one entry matches. Two matches
    means the name is not decisive, and picking one of them would be the kind of guess this
    whole block exists to avoid.
    """
    haystack = re.sub(r"[^a-z0-9 ]+", " ", str(machine_name or "").lower())
    hits = []
    for dev in devices:
        for label in (dev.name, getattr(dev, "family", "") or ""):
            needle = re.sub(r"[^a-z0-9 ]+", " ", str(label).lower()).strip()
            if needle and len(needle) > 3 and needle in haystack:
                hits.append(dev)
                break
    return hits[0] if len(hits) == 1 else None


def headphones(device: str | None = None, usb_profile: str | None = None) -> dict[str, Any]:
    """What the catalogue can honestly say about the headphones on the other end.

    A correction curve is a measurement of a *configuration* — device x connection x ANC — not
    of a model, and for the one device that differs per connection we have measured exactly one
    of the three. So this block reports the basis in the same words the CLI prints (it calls
    the same ``describe``), and the page is not allowed to render an unmeasured curve as a fact.

    Nothing here gates anything. A render and a verdict go ahead whatever this says.
    """
    from ..headphones import catalogue as hp_catalogue
    from ..headphones import load_profile
    from ..headphones import modes as hp_modes

    settings = gui_settings()
    found = detected_output()
    entries = list(hp_catalogue.devices())

    wanted = device or settings.get("device")
    chosen = None
    device_source = ""
    for entry in entries:
        if wanted and entry.id == wanted:
            chosen, device_source = entry, "your setting"
            break
    if chosen is None and found is not None:
        match = _match_device(entries, getattr(found, "device_name", ""))
        if match is not None:
            chosen, device_source = match, "named by the machine"
    if chosen is None:
        # Nothing is chosen and the machine did not name a device, so there is nothing to
        # resolve. Showing the catalogue's first entry would put a real curve next to a
        # headphone he may not be wearing — the exact failure this panel exists to stop.
        return {
            "available": True,
            "device": None,
            "devices": [{"id": e.id, "display": e.name} for e in entries],
            "device_source": None,
            "detected": found.as_dict() if found is not None else None,
            "detection": "the machine answered" if found is not None else "the machine could not be asked",
            "basis": None,
            "line": "no device chosen — nothing is being claimed",
            "why": "choose the headphones you are listening on and this page will say what its "
                   "curve is a measurement of",
            "usb_profiles": [],
            "usb_profile": None,
            "correction": None,
        }

    profile = load_profile(chosen.id)

    connection = getattr(found, "connection", None) if found is not None else None
    usb_options = list(getattr(profile, "usb_profiles", ()) or ())
    picked = usb_profile if usb_profile is not None else settings.get("usb_profile")
    if picked and picked not in usb_options:
        # A setting recorded for another device is not a setting for this one.
        picked = None

    # Why there is no connection is the caller's to say, and the two situations are different:
    # the machine answered and named the internal speakers, or the machine could not be asked.
    # Neither is "you did not tell me", which is what the resolver says by default.
    if found is None:
        unstated = "the machine could not be asked which output is live"
    elif connection is None:
        unstated = (
            f"the machine reports {getattr(found, 'device_name', 'an unnamed device')} as the "
            f"live output, which is not a headphone path"
        )
    else:
        unstated = None

    resolution = hp_modes.resolve(
        profile,
        connection,
        usb_profile=picked if usb_options else None,
        unstated_reason=unstated,
    )
    detail = resolution.as_dict()

    correction = None
    if resolution.basis != "unmeasured":
        from ..headphones import design_correction

        design = design_correction(profile.parametric, 48000, band_hz=profile.band_hz)
        correction = {
            "preamp_db": round(float(profile.parametric.preamp_db), 2),
            "max_boost_db": round(float(design.max_boost_db), 2),
            "max_boost_hz": round(float(design.max_boost_hz)),
            "applied": len(design.applied),
            "dropped": len(design.dropped),
        }

    return {
        "available": True,
        "device": {
            "id": profile.name,
            "display": profile.display,
            "anc": profile.anc,
            "transport": profile.transport,
            "band_hz": profile.band_hz,
            "rig": profile.rig,
        },
        "devices": [{"id": e.id, "display": e.name} for e in entries],
        "device_source": device_source,
        "detected": found.as_dict() if found is not None else None,
        "detection": "the machine answered" if found is not None else "the machine could not be asked",
        "connection": connection,
        "basis": resolution.basis,
        "line": hp_modes.describe(resolution),
        "why": detail.get("why") or "",
        "requested": detail.get("requested"),
        "measured_in": detail.get("measured_in"),
        "usb_profiles": usb_options,
        "usb_profile": picked,
        "usb_profile_basis": "your setting, not detected" if picked else None,
        "correction": correction,
    }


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

    for track in lib["tracks"]:
        track["compatible"] = compatible(track["camelot"])
        track["history"] = _history_for(tas["entries"], track["artist"], track["title"])

    return {
        "library": lib,
        "session": ses,
        "taste": tas,
        "flavors": flav,
        "pairing": pairing,
        "headphones": headphones(),
        "data_root": str(DATA_ROOT),
        "sources": {
            "catalog": str(CATALOG_DB),
            "projects": str(PROJECT_DB),
            "ledger": str(LEDGER),
            "flavors": str(FLAVORS_DIR),
        },
    }