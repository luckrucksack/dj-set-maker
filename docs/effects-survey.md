# Effects studio — OSS survey (Phase 1)

**Date:** 2026-12-08
**Status:** read-only survey, plus the implementation note in §8. This is the record of the
adoption decision, written before the rack.
**Question:** Chris asked for an effects studio — "top tier, bleeding edge, the best open source
stuff out there" — as a professional rack, not a toy. What can we stand on, what must we build,
and what must we never import?

The method is `docs/loop-tool-survey.md`'s method, unchanged: every claim below came off a live
endpoint or off this machine on 2026-12-08. No blog posts, no recollection.

---

## 0. Method — what was checked, and how

| Check | How |
|---|---|
| Package version, licence, declared Python support, release date, wheel/sdist | `pypi.org/pypi/<pkg>/json` — `info`, `classifiers`, `urls`, `releases` |
| Repo licence, last push, stars, open issues, archive status | `api.github.com/repos/<owner>/<repo>` |
| What a `NOASSERTION` licence actually says | the raw `LICENSE`/`COPYING` file via `raw.githubusercontent.com`, read |
| Model weights licence, separately from the code | `huggingface.co/api/models/<id>` — `cardData.license` and the `license:` tag |
| What is installed on this machine, and what ffmpeg can actually do | `which`, `rubberband --version`, `ffmpeg -filters` |
| What our own tree already provides | `djset/mix/dsp.py`, `djset/render/measure.py`, `djset/decode.py`, read |

Nothing was installed to test. Where a package cannot be used, the reason is stated from its
published metadata or from the licence text itself, not from a build I did not run.

Environment measured: macOS, Python **3.12.13** in the project venv (target 3.14), CPU only,
`numpy 2.5.5`, `scipy 1.18.1`, `librosa 1.0.1`, `soundfile 0.14.0`, `pyloudnorm` (0.2.0 on PyPI).
`ffmpeg 9.1` at `/opt/homebrew/bin/ffmpeg`. `rubberband 4.0.0` installed. `sox`, `faust`, `csound`,
`pd`, `lilv`, `pedalboard` are **not** installed.

---

## 1. Decision table — DSP racks and hosts

Judged on the four things that decide it here: licence (no GPL/AGPL imports, repo is MIT and
public), whether it runs on Python 3.14, CPU-only cost, and maintenance.

| Candidate | Licence (verified live) | What it is | Maintenance / py3.14 | Verdict |
|---|---|---|---|---|
| **spotify/pedalboard 0.9.26** | **GPL-3.0** — PyPI classifier `GNU General Public License v3 (GPLv3)`, GitHub `GPL-3.0` | JUCE-backed Python effect rack **and** a VST3/AU plugin host — the obvious professional route | pushed 2026-11-09, 6,534★, 151 open issues, wheels with **3.14 and 3.15 classifiers**, requires ≥3.10 | **SUBPROCESS ONLY, not adopted.** It is the best rack in OSS and it is GPL-3.0: importing it relicenses this tree. It is also a *library*, not a CLI, so "subprocess" would mean a second interpreter running `python -c` — a real cost, and a second DSP implementation to disagree with ours. Kept as the A/B escape hatch. |
| **JUCE 8** | **AGPLv3 + commercial** — `LICENSE.md` read: "dual-licensed under the AGPLv3 and the commercial" | the framework every commercial plugin is built on | pushed 2026-12-07, 9,212★, 518 open issues | **REJECT.** AGPL on a public tool is a source-disclosure obligation for anyone who runs it as a service; C++ build chain for a Python project. |
| **Faust 2.96.1** | **GPL** — `COPYING.txt` read: "This program is free software…" (GPL) | DSP language that compiles to C++/LLVM; genuinely world-class for writing effects | pushed 2026-12-08, 3,233★ | **REJECT as an import; SUBPROCESS-ONLY if ever used.** Compiled Faust code carries its own licensing question, and nothing here needs a compiler in the loop. |
| **SuperCollider** | **GPL-3.0** | synthesis server + language, huge effect/UGens library | pushed 2026-12-07, 6,880★, 1,138 open issues | **REJECT.** GPL-3.0, and it is a server, not a library. |
| **Pure Data / libpd** | **BSD-like** — `LICENSE.txt` read: "The following terms (the \"Standard Improved BSD License\") apply" | patch-based DSP, embeddable via libpd | pushed 2026-12-07 (Pd), 2026-09-20 (libpd), 2,139★/1,259★ | **PERMISSIVE BUT NOT ADOPTED.** A C library with a graph editor; embedding it means ctypes against libpd and a second audio graph to keep deterministic. No effect it has that §6's modules lack. |
| **SoX** | **split** — `COPYING` read: "sox.c, and thus SoX-the user application, is distributed under the GPL, while the files that make up libsox are licensed under the less restrictive [LGPL]" | the classic CLI effects chain (`sox in.wav out.wav compand …`) | mirror last pushed 2023-11-24; not installed here | **SUBPROCESS ONLY, not adopted.** Its effects are real but its filter set is a subset of what scipy gives us in-process, and shelling out per module would put the chain in a string instead of a data structure. |
| **LV2 / lilv** | **ISC** (both `lv2/lv2` and `lv2/lilv`, verified) | plugin standard + host library — the *permissive* plugin route | pushed 2026-07-04 (lilv), 2026-04-10 (lv2) | **NOT ADOPTED (v0), but the right future door.** ISC host, so a Python ctypes host would be licence-clean. Deferred: it needs a plugin set installed to be useful, and plugin binaries have their own licences — the audit would move from one repo to N plugins. |
| **Camomile** | **GPL-3.0** | Pure Data patches as AU/VST plugins | pushed 2024-02-26, 1,004★ | **REJECT.** GPL-3.0, stale, and it is a plugin *packager*. |
| **Csound** | **LGPL-2.1** | the oldest DSP language; opcode library is enormous | pushed 2026-12-07, 1,534★ | **NOT ADOPTED.** LGPL would be importable, but it is a language runtime with its own score/orchestra files — a second control surface next to the JSON chain. |

**Read the shape of that table.** The best racks in open source are GPL (pedalboard, SuperCollider,
Faust, Camomile) or AGPL (JUCE). The permissive ones (Pd, LV2) are *hosts* with no effects of
their own. There is no permissive, Python-native, professional effect rack. That is the gap this
package fills — and it is filled with scipy and librosa, which are already dependencies.

---

## 2. Mixing / EQ / dynamics as libraries

| Candidate | Licence (verified live) | Verdict |
|---|---|---|
| **scipy 1.18.1** | BSD — classifier `BSD License`; `requires-python >=3.12`, **3.14/3.15 classifiers** | **ADOPT as the DSP base.** `signal.lfilter`/`sosfilt` for filters, `fftconvolve` for reverb, `resample_poly` for oversampling. Already a dependency and already the one resampler in `decode.py`. |
| **librosa 1.0.1** | **ISC**, `>=3.12`, 3.12–3.14 classifiers, pushed 2026-11-12 | **ADOPT** for phase-vocoder time-stretch (`effects.time_stretch`, `effects.pitch_shift`) and for spectral measurements in tests (centroid, flatness). Already a dependency. |
| **soundfile 0.14.0** | BSD-3 | **ADOPT** for WAV I/O (already the project's writer). |
| **pyloudnorm 0.2.0** | MIT, released 2026-01-04 | **ADOPT as the oracle**, not the streaming meter. It is the reference BS.1770 implementation and `djset/render/measure.py` already uses it; it needs the whole signal, so the rack's streaming meter is validated *against* it. |
| **python-soxr (`soxr` 1.2.0)** | **LGPL-2.1-or-later** — PyPI `license` field; upstream `dofuuz/python-soxr` is `NOASSERTION` on GitHub | **REJECT on footprint.** A second resampler next to `scipy.signal.resample_poly` is the two-decoders bug from `decode.py` in a different costume: two filters, two answers, and a preview that disagrees with a render. |
| **Rubber Band (`rubberband` 4.0.0)** | **GPL-2.0** (`breakfastquay/rubberband`, pushed 2025-03-03); the binary **is installed here** (`rubberband --version` → 4.0.0) | **SUBPROCESS ONLY, not on the path.** `pyrubberband` is ISC but it drives the GPL binary; the wrapper's licence is not the engine's. Kept for A/B against librosa's phase vocoder. |
| **SoundTouch** | **unverified** — the GitLab project exposes no licence through its API and there is no `COPYING`/`LICENSE` file at the repo root; upstream has historically been LGPL-2.1 | **REJECT.** An unverified licence is a finding, not a paperwork detail: the LGPL claim lives in source headers, not in a licence file, and a public MIT repo should not build on a grant it had to infer. |
| **pysndfx 0.3.6** | MIT — but it is a wrapper that shells out to the **GPL** `sox` binary | **REJECT.** MIT label on the wrapper, GPL engine underneath: the same trap as `pyrubberband`. |
| **torchfx 0.9.0** | **GPL-3.0** (PyPI classifier + full GPL text), released 2026-11-07, "GPU accelerated library for audio DSP based on PyTorch" | **REJECT.** The newest thing in this space and it is GPL. Also GPU-first, which this machine is not. |
| **audioflux 0.1.9** | MIT | **REJECT.** Last release 2024-05-24 and classifiers stop at **Python 3.9**; a C extension that old against numpy 2.5 is a build gamble. |
| **pyfar 0.8.1** | MIT, **3.14 classifier**, 2026-08-14 | **DEFER.** Real acoustics library (FIR/IIR design, spatial audio). Nothing in v0 needs it; the door is open because the licence is clean. |
| **pyroomacoustics 0.10.1** | MIT, 3.14 classifier, 2026-05-01 | **DEFER.** Room simulation would be the *measured* way to build reverb IRs later. v0's reverb uses a synthesised IR, so this is not needed yet. |

---

## 3. Bleeding-edge / neural effects — code and weights judged separately

The madmom trap from `docs/loop-tool-survey.md` §2 is the failure mode: BSD code, CC BY-NC-SA
weights, `NOASSERTION` on GitHub. Every row below was checked on **both** columns.

| Candidate | Code licence (verified) | Weights licence (verified) | Maintenance | Verdict |
|---|---|---|---|---|
| **RAVE** (`acids-ircam/RAVE`) | **CC BY-NC 4.0** — the repo's own `LICENSE` file is the Creative Commons NonCommercial text | **cc-by-nc-4.0** — HF `Intelligent-Instruments-Lab/rave-models` `cardData.license` | pushed 2026-12-05, 1,842★ | **REJECT, both halves.** This is the trap in its purest form: RAVE is *not* open source in the OSI sense at all — the **code** is non-commercial. Real-time timbre transfer would be the single most exciting module in the rack, and it cannot be in an MIT public tool. |
| **DDSP** (`magenta/ddsp`, `ddsp` 3.7.0) | Apache-2.0 | unstated on the model cards; the checkpoints ship from Google storage, not the Hub | PyPI release **2023-05-25** (3.5 years), repo pushed 2026-10-19 | **REJECT for v0.** Licence is clean; the release is stale, it is a training framework rather than a runtime effect, and timbre transfer needs instrument-conditioned models we do not have. |
| **Magenta RealTime** (`magenta/magenta-realtime`) | **Apache-2.0** | **apache-2.0** — HF `magenta-community/magenta-rt-aoti-base`; the MusicCoCa variant is **cc-by-4.0** | pushed **2026-12-08**, 1,899★ — the newest real arrival | **DEFER, cleanly.** The only 2026 neural-music release that is permissive on both sides. Needs `torch` and multi-GB weights; disk here is 9.0 GiB free and the model is a generator, not an insert effect. Belongs to a "generate a bed" feature, not to this rack. |
| **AudioSR** (`haoheliu/versatile_audio_super_resolution`) | **MIT** | **apache-2.0** — HF `haoheliu/audiosr_basic` | pushed 2025-08-27, 2,013★ | **DEFER, and it is the first neural effect worth having.** Bandwidth extension is a genuine insert (it fixes 22 kHz previews into 44.1 kHz material). Deferred because it is a diffusion model: CPU-only inference on a 30 s clip is minutes, and a render must not take minutes per track. Recorded as the v1 candidate. |
| **Demucs** (`facebookresearch/demucs`) | MIT | MIT (README: "released under the MIT license") | **repo archived 2024-04-24**; PyPI `demucs 4.1.0` uploaded 2026-07-11 | **REJECT as the separation path.** Archived upstream. W3 already owns separation through `python-audio-separator`; a second, frozen separator would be a second answer to the same question. |
| **python-audio-separator 0.49.1** | **MIT**, `requires-python !=3.14.1,>=3.10`, 3.14 classifier | model-dependent (its MDX/VR checkpoints have their own terms) | pushed 2026-12-01, 1,541★ | **NOT MINE — W3's call**, recorded in the loop survey §7. Reconfirmed live. |
| **MDX23C** (`kuielab/mdx-net`) | **MIT** | **NC on the checkpoints that exist**: HF `Intel/drumsep_mdx23c_jarredou_openvino` is `cc-by-nc-sa-4.0`; `thepatch/mdx23c-drumsep-GGUF` is `other` | code last pushed 2023-02-27 | **REJECT.** Code MIT, weights NC — madmom's exact shape. |
| **signalsmith-stretch** | **MIT** | n/a | pushed 2026-10-22, 613★ | **NOT ADOPTED (no Python binding).** The best-sounding open time-stretcher in 2026 and it is MIT — but it is C++ headers. A ctypes build is a future option; `librosa`'s phase vocoder is in-process today. |
| **NeuralAmpModelerCore** | MIT | model-dependent (`.nam` files are user-supplied) | pushed 2026-12-08, 1,025★ | **DEFER.** C++ amp modelling; would need a ctypes bridge. Saturation here is a *character* control, not a guitar amp. |
| **cycfi/q** | **MIT** | n/a | pushed 2026-12-06, 1,471★ | **DEFER.** C++ header DSP library; excellent, not Python. |
| **libspecbleach** | **LGPL-2.1** | n/a | pushed 2026-11-23 | **DEFER.** Spectral denoise is a real repair tool, but the repo's own surgery module (`djset/surgery/`) already owns noise work and two denoisers would disagree. |
| **Neutone SDK** | **LGPL-2.1** | model zoo per-model | pushed 2025-12-05 | **REJECT for v0.** A neural plugin host, LGPL, and it needs plugins. |

**The 2026 arrivals worth naming**, from a live GitHub search (`pushed:>2026-01-01`, sorted by
stars): `cycfi/q` (MIT), `Frieve-A/effetune` (MIT), `andrepxx/go-dsp-guitar` (Apache-2.0),
`libspecbleach` (LGPL-2.1), `torchfx` (GPL-3.0), `HyMPS` (GPL-3.0), `noise-canvas` (AGPL-3.0).
The pattern holds: the newest DSP work is either C++ (unreachable from Python without a build) or
copyleft.

---

## 4. What the tree already has, measured

The rack must not rebuild what is already here and already tested. Read from the source:

| Already in the tree | Where | Consequence for this design |
|---|---|---|
| Biquad filters — peaking, low shelf, high shelf, lowpass, highpass | `djset/mix/dsp.py:136-215` | the EQ and filter modules are *wiring*, not new DSP |
| Lookahead true-peak limiter, 4× oversampled envelope, measured post-trim | `djset/mix/dsp.py:399-457` | the master bus uses this limiter; it is the same ruler the meter uses |
| BS.1770-4 true peak, per channel, block-wise | `djset/mix/dsp.py:482-515` | the streaming master meter is validated against it |
| Integrated LUFS / LRA via `pyloudnorm` | `djset/render/measure.py:162-196` | the reference the rack's streaming meter is tested against |
| One decoder for every container | `djset/decode.py` | `djset effects apply` reads `.m4a` previews with the same decoder as every render |
| Beat grid with real downbeats, 55/55 recordings | `library.db`, live query | `loop-lab` needs no new analysis: it reads `beat_grid` and calls the shipped loop finder |

Live query on `~/.local/share/djset/library.db`, 2026-12-08: **55 recordings, 55 assets, 55 with a
`beat_grid` attribute.** `~/.local/share/djset/library/previews/` holds **376 files** (30 s
Apple previews, `.m4a` + sidecar JSON) — the material the rack is demonstrated on.

---

## 5. The subprocess list, stated plainly

GPL/AGPL tools may only ever appear as `subprocess.run` with a version probe, exactly like
`ffmpeg` in `djset/decode.py`, and they are recorded in `docs/licences.md`. After this survey the
list is:

| program | licence | status |
|---|---|---|
| `ffmpeg` / `ffprobe` | LGPL-2.1 (build-dependent) | already on the path (decode, probe, tag writes) |
| `fpcalc` (Chromaprint) | LGPL-2.1 | already on the path (fingerprinting) |
| `rubberband` | **GPL-2.0** | installed on this machine; **not called by any code**. Escape hatch for time-stretch A/B. |
| `pedalboard` (as a second interpreter) | **GPL-3.0** | **not adopted**; recorded so it cannot be imported by accident |
| `aubio`, `essentia` | GPL-3.0 / AGPL-3.0 | unchanged from the loop survey; not on the path |

`ffmpeg 9.1` on this machine really does carry a usable subprocess rack — verified with
`ffmpeg -filters`: `acompressor`, `acrusher`, `aecho`, `aeval`, `afir`, `alimiter`, `aphaser`,
`asoftclip`, `atempo`, `chorus`, `dynaudnorm`, `equalizer`, `firequalizer`, `highpass`, `lowpass`,
`stereotools`, `tremolo`, `vibrato`. It does **not** carry `rubberband`, `ladspa` or `lv2` filters
in this build. That rack is a genuine fallback and it is *not* the engine: a chain that lives in a
shell string cannot be measured per module, cannot be replayed deterministically from JSON, and
cannot report the numbers this project requires.

---

## 6. Decision

**Build the rack in-process on scipy + librosa. Add no dependency.**

| Decision | What |
|---|---|
| DSP base | `scipy.signal` (lfilter/sosfilt, fftconvolve, resample_poly) — BSD, 3.14-classified |
| Time-stretch / pitch | `librosa.effects` phase vocoder — ISC, in-process, already installed |
| Metering | streaming BS.1770 meter written here, validated in tests against `pyloudnorm`; peaks from `djset/mix/dsp.py` |
| New dependency | **none** |
| Subprocess-only, unused | `rubberband` (GPL-2.0), `ffmpeg` filters, `pedalboard` (GPL-3.0) |
| Rejected outright | pedalboard (GPL, second interpreter), JUCE (AGPL), Faust (GPL), SuperCollider (GPL), Camomile (GPL), SoX (GPL app), torchfx (GPL), RAVE (**NC code *and* NC weights**), MDX23C (NC weights), Demucs (archived), soxr (second resampler), pysndfx/pyrubberband (wrapper licence is not the engine's), SoundTouch (unverified licence) |
| Deferred, licence-clean | LV2/lilv (ISC host), Magenta RealTime (Apache-2.0 both halves), AudioSR (MIT + Apache-2.0), pyfar, pyroomacoustics, signalsmith-stretch (MIT, C++) |

The footprint argument is specific, not aesthetic. pedalboard costs a second interpreter and a
second DSP that can disagree with ours. JUCE and Faust cost a C++ toolchain. RAVE costs the
non-commercial grant on the *code*, which would poison a public MIT repo even if we only shipped
its output. soxr costs the two-resampler split `decode.py` documents as a real bug.

What we build is the one thing no permissive component provides: **a chain that is a value
(JSON), applied by measured DSP, with a master bus that provably lands at −13 LUFS and −1.0 dBTP,
and flavors that are saved, listed and reused by name.**

---

## 7. Cross-workstream notes

- **W4 (build/render):** the rack's master bus is the same contract as a render's master
  (−13 LUFS / −1.0 dBTP) and uses the same limiter. If W4 ever wants per-transition effects, the
  chain JSON is the interface — no code coupling.
- **W11 (surgery):** `duck` and `width` overlap conceptually with stem work. This rack ducks a
  whole file; surgery removes content. They are different tools and neither imports the other.
- **W16 (mashups):** `djset effects apply` is a file-in/file-out stage, so a mashup stem can go
  through a flavor before `build_mashup` tiles it, without touching build code.

---

## 8. Implementation note — what was built, and what it measured

*(Added after the rack landed, so the numbers are real; the decision above was made first.)*

The package is `djset/effects/`: `chain.py` (the chain is data), `modules.py` (eleven modules),
`engine.py` (block-streaming rack + master bus), `flavors.py` (named presets), `__main__.py` (CLI).

### 8.1 What it measures

`tests/unit/test_effects.py`, **53 tests**, every one asserting a number. Whole suite with it:
**723 passed, 1 skipped** (2026-12-08).

| Claim | How it is measured | Result |
|---|---|---|
| Saturation adds harmonics | energy at 2f–5f vs the fundamental, 1 kHz sine | 18 dB of drive is **> −30 dB THD** and **> 10 dB above** zero drive; tape's asymmetry produces a measurable 2nd harmonic |
| EQ moves the spectrum | spectral centroid on brown noise | high shelf +9 dB raises it ×1.2, −9 dB lowers it below ×0.85; a 1 kHz peaking band moves its own bin **+9 dB** and 5 kHz by **< 1 dB** |
| Compression holds its ratio | peak in three time windows | burst reduced by **12–20 dB** (theory: 16.6 at 8:1 over a −20 dB threshold), intro and post-release tail within **0.5 / 1.0 dB** of unity |
| Width changes the image | stereo correlation | independent noise **\|r\| < 0.1** → width 0.4 gives **r > 0.3**, width 2.0 gives **r < −0.3**, width 0 is sample-exact mono |
| Ping-pong is a ping-pong | per-channel RMS windows | left exceeds right by **> 4×** somewhere and the reverse elsewhere |
| Identity is identity | null test, sample equality | `np.array_equal` — bit-exact, gain 0.00 dB, limiter off |
| Master bus | true peak + LUFS off the rendered audio | every built-in flavor on a hot signal leaves at **≤ −1.0 dBTP**; a loudness shortfall is a warning, never a silent miss |
| Streaming meter | against `pyloudnorm` | **0.0049 LU** apart on a real preview; **< 0.15 LU** asserted in the suite |
| Block invariance | 1 array vs 4096-sample blocks | bit-identical for all nine streaming modules |
| Constant memory | `ru_maxrss` in two clean processes | a 9-module chain costs **< 80 MB more** than a 1-module chain on 60 s stereo |

### 8.2 Four bugs the measurements found (none of them visible in a smoke test)

1. **Autopan's `depth: 0` still panned.** Depth scaled the side-fade but not the LFO excursion,
   so the "identity" setting swept the image. Found by the null test; fixed by centring the LFO
   on 0.5 and letting depth scale the excursion.
2. **Bitcrush broke block invariance** whenever the sample-and-hold phase landed on zero at a
   block boundary: the first group of the block took the *previous* block's held value. Found by
   rendering 1000 samples in one go and in 64-sample blocks; fixed by testing `src < 0` (the
   group started earlier) instead of `group == 0`.
3. **Re-pitch ran the wrong way.** `resample_poly(x, 2, 1)` doubles the samples, which *halves*
   the pitch in samples: a measured octave **down** labelled an octave up. Found by measuring the
   fundamental; fixed to `1/factor`, which also means the turntable contract holds — pitch and
   length move together.
4. **A filter above Nyquist filled the rack with `inf`.** The 22.05 kHz fixture hit a filter
   whose corner was above 11 kHz, the biquad diverged, and the export counted **874 clipped
   samples**. Now every biquad corner is clamped to `0.45 × sr` and the substitution is reported
   as a render warning rather than passed off as the request.

### 8.3 Loop-lab, on the real library, with no analysis step

`djset effects loop-lab <track_id> --bars 2 --repeat 4` reads `beat_grid` from `library.db` and
calls the shipped loop finder. **55/55 recordings already have a grid** — no analysis run needed.
(The attribute is named **`bpm`**, not `tempo`; a query on `tempo` returns nothing and looks like
an empty library.)

Tiling a loop leaves a discontinuity unless the window happens to be sample-continuous, so joins
get an **8 ms equal-power crossfade**. Measured on a 2-bar loop at 109.8 BPM, four tiles:

| | click at the join | verdict |
|---|---|---|
| raw tiling | **+3.8 dB** vs the local transient | audible |
| 8 ms crossfade, identity chain | **−4.6 dB** | clean |
| 8 ms crossfade, `pingpong-lounge` | **−11.2 dB** | clean |

The click test is the second difference at the join against the *median* second difference in the
10 ms around it: a join below 0 dB moves less in the treble than the material already does.

The crossfade length is not a constant: `bench/listening_set.py` tries 4/8/12/16/24 ms and keeps
whichever leaves the quietest join on that loop. On Herb Alpert's *Green Peppers* (156.6 BPM, 2
bars = 3.065 s) the trial measured **−4.0, −8.5, −4.4, −23.1, −13.2 dB** — 16 ms wins by 15 dB
over 8 ms, because the loop's own attack lands exactly on the join and needs the longer blend.

### 8.4 The listening set, and two things it measured

`bench/listening_set.py` renders all six built-in flavors on one loop, level-matched, and writes
`.m4a` + `.m3u8` + `measurements.json`. Two findings worth keeping:

**The ceiling, not the gain, binds on peaky material.** Every flavor asked to reach −13 LUFS
overshoots −1.0 dBTP first, so the limiter stops it and the file lands 0.1–0.4 LU short
(identity −13.2, radio-edit −13.3). A second corrective pass gets within 0.35 LU of each other,
which is what makes the A/B about the flavor. A loudness match that ignores the ceiling would
just be a clipping contest.

**A waveform difference says nothing about audibility.** Every EQ and filter stage rotates phase,
so a phase-rotated copy subtracts as loudly as the signal itself (identity vs `exotica-bright`
measured **+0.1 dB** of difference signal, which reads as "completely different" for a change of
2 dB in the spectrum). Distinctness is measured two ways instead: 1/3-octave band deviation for
tone, and 20 ms envelope correlation for time structure. They disagree usefully — `tape-bed` and
`dub-smear` sit **2.6 dB** apart in broadband spectrum with centroids 1936 Hz and 1973 Hz (same
colour), but their envelope correlation against identity is **+0.965** and **+0.542**: tape-bed
keeps the rhythm, dub-smear destroys the attack. Same tone, different time — not the same flavor
at two settings.

Nothing above changes the decision: no new dependency, no import of any GPL/AGPL package, and the
only subprocesses in the tree are still `ffmpeg`/`ffprobe` (and `fpcalc` for fingerprints).

### 8.5 Two defects the first listening set shipped, and what they were

Both were caught by reading the numbers rather than the code, and both were real.

**The ping-pong narrowed the image instead of widening it.** On the demo source `identity` measured
correlation **−0.091** and `pingpong-lounge` **+0.474** — higher correlation is more mono. The
`width` stage was innocent: measured alone on decorrelated noise it took correlation **+0.25 → 0.02**.
The `autopan` was the cause, and it was not wired backwards — it was doing something worse. It
panned the *mono sum* and left the sides where they were, so on wide material the uncorrelated
content was attenuated and the correlated content survived: it replaced the source's image with
the module's own. `width_keep` 1.0 was that behaviour, and the flavor shipped at 0.6.

`width_keep` is now a blend: **1.0** pans the mono sum (the old behaviour, still available and
still narrowing), **0.0** pans the two channels by gain, which moves the signal and leaves the
image alone. The flavor ships at 0.0. Measured, 8 s of the same source:

| | correlation | side/mid | content correlation |
|---|---|---|---|
| input | +0.252 | −2.1 dB | +0.085 |
| `width_keep` 1.0 | +0.422 | −3.8 dB | +0.524 |
| `width_keep` 0.6 | +0.317 | −2.7 dB | +0.346 |
| `width_keep` 0.0 | +0.165 | −1.3 dB | +0.084 |

Content correlation — each channel divided by its own 100 ms envelope before correlating — is the
honest read, because plain L/R correlation is confounded by any level modulation: attenuating one
side reduces the uncorrelated share of what is left, so a pure gain pan *looks* narrower on the
plain metric while having moved no content at all. On the narrow source (Martin Denny, *Jungle
Flower*, input correlation **+0.909**, side/mid **−13.2 dB**) the flavor now takes it to
**+0.449 / −4.2 dB**: it widens by 9 dB. `bench/width_check.py` reproduces both, and writes
level-matched renders so the numbers can be checked by ear.

The demo source could never have shown this. Green Peppers is already hard-panned 60s stereo: the
identity render alone alternates more than 6 dB between channels on 44% of 20 ms frames, so a
quarter-note ping-pong has nothing to add and in places cancels the pan that is already there.

**The limiter was doing 5.2 dB of gain reduction to reach −13 LUFS.** At that target the loudness
match applied **+15.15 dB** and the ceiling then took 5–6 dB back — that is squashing, and it reads
as "loud and flat", which would have misjudged a flavor that is fine at a sane level. Two changes:

* The master takes **`max_gr_db` (default 3.0)**. The gain stops at the cap and the file lands
  short, with a warning that names the cap instead of a generic shortfall. Chasing an unreachable
  loudness target by squashing is no longer something the bus will do silently.
* The demo targets **−17 LUFS**, not −13. Measured on the demo loop, the worst flavor costs
  **1.84 dB** of gain reduction at −17 (against 5.2 at −13) and all six land within **0.27 LU**.

The limiter's release is 80 ms with 5 ms of lookahead, which is already a musical value; slowing it
further would let peaks through rather than remove the pumping. The level was the problem, so the
level is what changed.
