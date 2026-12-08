"""Tag writes go through ffmpeg, and the audio must come out byte-identical.

The repository is MIT and ``mutagen`` is GPL v2, so nothing here imports a tag library. Reads are
``ffprobe``, writes are ``ffmpeg -map 0 -c copy``. That is only an acceptable trade if it really
works in every container the collection uses, so this file proves it rather than asserting it:

* an MP3 (ID3v2.4), an M4A (MP4 atoms) and a FLAC (Vorbis comments) each get a Camelot key, a BPM
  and a MusicBrainz recording id written into them,
* each value is read back through the same reader the catalog uses,
* and the **audio stream's MD5 is identical before and after**, which is the difference between
  re-tagging a file and re-encoding it.

The M4A case is the one that fails silently: without ``-movflags use_metadata_tags`` ffmpeg drops
every key it has no native atom for and exits 0. The writer checks its own work for that reason.
"""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

from djset.library import tags

FIXTURES = Path(__file__).parent / "fixtures"
ENCODERS = {
    ".mp3": ["-c:a", "libmp3lame", "-b:a", "192k"],
    ".m4a": ["-c:a", "aac", "-b:a", "192k"],
    ".flac": ["-c:a", "flac"],
}


def audio_hash(path: Path) -> str:
    """MD5 of the audio packets only — tags and container framing excluded."""
    proc = subprocess.run(
        ["ffmpeg", "-v", "error", "-i", str(path), "-map", "0:a", "-c", "copy",
         "-f", "streamhash", "-hash", "md5", "-"],
        capture_output=True, text=True, check=True,
    )
    for line in proc.stdout.splitlines():
        if line.startswith("0,"):
            # "0, <bytes>, <hash>" — and possibly ", S=1, 16, <sidedata hash>" after it, so
            # take the third field rather than the last one.
            return line.split(",")[2].strip()
    raise AssertionError(f"no stream hash in ffmpeg output for {path}: {proc.stdout!r}")


@pytest.fixture()
def encoded(tmp_path: Path):
    def make(ext: str, source: str = "click128.wav") -> Path:
        target = tmp_path / f"track{ext}"
        subprocess.run(
            ["ffmpeg", "-v", "error", "-y", "-i", str(FIXTURES / source), *ENCODERS[ext], str(target)],
            check=True, capture_output=True,
        )
        return target

    return make


@pytest.mark.parametrize("ext", sorted(ENCODERS))
def test_identity_tags_survive_a_write_without_touching_the_audio(encoded, ext):
    path = encoded(ext)
    before = audio_hash(path)

    written = tags.write_identity_tags(
        path,
        mbid_recording="8f3471b5-7e6a-48c6-a5b1-2f4b7d0b3c11",
        mbid_release="9c1f0a2e-1b3d-4a5f-8e7d-6c5b4a392817",
        year="1965",
        bpm=128.0,
        key="8A",
    )
    assert written, "something must have been written"

    ident = tags.canonical(tags.read_tags(path))
    assert ident["key"] == "8A"
    assert ident["bpm"] == "128"
    assert ident["mbid_recording"] == "8f3471b5-7e6a-48c6-a5b1-2f4b7d0b3c11"
    assert ident["mbid_release"] == "9c1f0a2e-1b3d-4a5f-8e7d-6c5b4a392817"
    assert ident["year"] == "1965"

    assert audio_hash(path) == before, "a tag write must not re-encode the audio"


@pytest.mark.parametrize("ext", sorted(ENCODERS))
def test_replaygain_tags_round_trip(encoded, ext):
    path = encoded(ext)
    before = audio_hash(path)
    tags.write_replaygain_tags(path, gain_db=-7.2, peak=0.987654)
    raw = {k.upper(): v[0] for k, v in tags.read_tags(path).items()}
    assert raw["REPLAYGAIN_TRACK_GAIN"] == "-7.20 dB"
    assert raw["REPLAYGAIN_TRACK_PEAK"] == "0.987654"
    assert audio_hash(path) == before


def test_writing_keeps_tags_that_were_already_there(encoded):
    """A write adds; it must not wipe the album the file arrived with."""
    path = encoded(".mp3")
    subprocess.run(
        ["ffmpeg", "-v", "error", "-y", "-i", str(path), "-c", "copy",
         "-metadata", "title=Mucha Muchacha", "-metadata", "artist=Esquivel", str(path.with_suffix(".tmp.mp3"))],
        check=True, capture_output=True,
    )
    shutil.move(str(path.with_suffix(".tmp.mp3")), str(path))
    tags.write_identity_tags(path, key="9B", bpm=118.0)
    ident = tags.canonical(tags.read_tags(path))
    assert (ident["title"], ident["artist"]) == ("Mucha Muchacha", "Esquivel")
    assert ident["key"] == "9B"


def test_a_dropped_key_is_an_error_not_a_silent_success(tmp_path: Path, encoded):
    """The M4A failure mode: ffmpeg exits 0 having written nothing. The writer must notice."""
    path = encoded(".m4a")
    original = tags._family
    try:
        # Pretend the file is MP4 while writing to it as if it were ID3: the keys land nowhere.
        tags._family = lambda p: "id3"  # type: ignore[assignment]
        with pytest.raises(ValueError, match="did not survive"):
            tags.write_identity_tags(path, key="8A")
    finally:
        tags._family = original  # type: ignore[assignment]
    assert tags.canonical(tags.read_tags(path)).get("key") is None
    assert not list(path.parent.glob("*.djset-tags*")), "no temp file may be left behind"


def test_the_reader_shows_what_the_encoder_wrote(encoded):
    """ffprobe is the reader, so prove it reports a tag written by a third party."""
    path = encoded(".flac")
    subprocess.run(
        ["ffmpeg", "-v", "error", "-y", "-i", str(path), "-c", "copy",
         "-metadata", "CATALOGNUMBER=KPM 1047", "-metadata", "TKEY=11B", str(path.with_suffix(".tmp.flac"))],
        check=True, capture_output=True,
    )
    shutil.move(str(path.with_suffix(".tmp.flac")), str(path))
    ident = tags.canonical(tags.read_tags(path))
    assert ident["catalog_number"] == "KPM 1047"
    assert ident["key"] == "11B"


def test_no_gpl_tag_library_is_imported_anywhere():
    """The licence rule, compiled: MIT code must not import a GPL library.

    ``mutagen`` ships GPL v2. ``djset/ingest/probe.py`` imported it for a year before this test
    existed, so the check is a grep over the package rather than a note in a doc.
    """
    forbidden = ("mutagen",)
    root = Path(__file__).resolve().parents[1] / "djset"
    offenders: list[str] = []
    for path in root.rglob("*.py"):
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            stripped = line.strip()
            if not stripped.startswith(("import ", "from ")):
                continue
            for module in forbidden:
                if stripped.startswith(f"import {module}") or stripped.startswith(f"from {module}"):
                    offenders.append(f"{path.relative_to(root)}:{number}: {stripped}")
    assert not offenders, "GPL import in an MIT package: " + "; ".join(offenders)


def test_pyproject_does_not_declare_the_gpl_dependency():
    """Removing the import is half the job: the dependency must not be reinstalled by accident."""
    pyproject = (Path(__file__).resolve().parents[1] / "pyproject.toml").read_text(encoding="utf-8")
    assert "mutagen" not in pyproject
