| package | code licence | weights licence |
|---|---|---|
| `numpy` (`>=1.26`) | BSD-3 | n/a |
| `scipy` (`>=1.11`) | BSD-3 | n/a |
| `librosa` (`>=0.10.2`) | ISC | none |
| `soundfile` (`>=0.12`) | BSD-3 | n/a |
| `pyloudnorm` (`>=0.1.1`) | MIT | n/a |
| `torch` (`>=2.4`) | BSD-3 | n/a |
| `beat_this` (`>=1.0`) | MIT | MIT |
| `lv-chordia` (`git, master`) | MIT | MIT (no carve-out) |
| `allin1` (`>=0.1`) | MIT | unstated |

## Programs we run, never import

Subprocess only, so their licence never reaches this tree's code. A wrapper that pipes bytes to a
GPL program is not a derivative work of it; importing its Python bindings would be.

| program | licence | used for |
|---|---|---|
| `ffmpeg` / `ffprobe` | LGPL-2.1 (build-dependent) | decode, probe, tag writes (`-c copy`), stream hashing |
| `fpcalc` (Chromaprint) | LGPL-2.1 | audio fingerprinting |

`mutagen` was a dependency until 2026-12-08 and shipped **GPL-2.0**. It was imported by
`djset/ingest/probe.py` and by the first draft of `djset/library/tags.py`, which put GPL code in an
MIT package. Both imports are gone: reads are `ffprobe`, writes are `ffmpeg -c copy`.
`tests/test_tag_writes.py` greps the package so it cannot come back.

## Models we would download, never commit

Weights are a separate grant from code, and several of the interesting ones forbid commercial use.
None of these are installed; the columns they would fill are NULL on purpose.

| model | code | weights | note |
|---|---|---|---|
| Essentia (`essentia-tensorflow`) | AGPL-3.0 | CC BY-NC-SA 4.0 | non-commercial, share-alike: an import would relicense this tree |
| Essentia ONNX models (discogs-effnet, msd-musicnn) | n/a | CC BY-NC-SA 4.0 | genre/mood classifiers; downloaded on demand only |
| CLAP (LAION) | MIT (repo) | see checkpoint card | audio-text embeddings |
| MERT (m-a-p) | MIT (repo) | CC BY-NC 4.0 | music-understanding embeddings |
| `onnxruntime` | MIT | n/a | the runtime, if any of the above are ever used |

Data sources are not software: MusicBrainz (CC0 core data), Discogs (terms of use, token
required), Deezer (public API, no key), Last.fm (public API, key required for writes only), AcoustID
(free key, rate-limited). Each one's own terms apply to what it returns, and the library stores the
response with its source so the provenance survives.

**AcousticBrainz is frozen.** The project stopped accepting submissions in 2022 and the dump is
static; anything built on it is building on 2022 data. It is not used here.
