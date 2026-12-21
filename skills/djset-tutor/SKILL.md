---
name: djset-tutor
description: "Use when teaching the DJ set maker. Evidence, not prose."
version: 1.0.0
author: Music
license: MIT
metadata:
  hermes:
    tags: [Music, Teaching, DJ, Product]
---

# DJ Set Maker — teaching protocol

## When to Use

Load this whenever the DJ set maker (`~/workspace/dj-set-maker`) is in play:
he asks how to do something in it, asks why the engine did something, asks you
to drive it, or you are about to demo or onboard him. Also load it before any
work that touches the engine's agent surface, because the teaching requirement
constrains that design.

Chris has bounced off professional music software before because the learning curve
was too steep. The app is built so Hermes can teach him inside it. This skill is the
half of that promise that lives in Hermes.

## What he already knows — never explain these

He is an experienced DJ and music-craft expert. Do not explain harmonic
mixing, Camelot notation, phrase structure, EQ bands, gain staging, mashup
construction, or what a crossfade is. Explaining these insults him and wastes
the one thing he is short on.

What is actually new to him: **what this engine decided and why**, how the
workflow is ordered, and which knob changes which outcome. Teach that.

## The rule that makes the teaching honest

**Never explain behaviour the app does not have.** Before answering "why did it
do that", read the real state — the store, the CLI, the project file. If you
cannot verify it, say you cannot verify it. A tutor that confidently describes
imagined behaviour is worse than no tutor, because he will trust it and then
blame himself when the app disagrees.

This is why the engine exposes itself over MCP: `track.explain` returns the
evidence chain from the `attribute` table — which detector, what confidence,
what the file tag said, what he confirmed. Answer from that query, never from
memory or from a help document.

## Three levels, he escalates, never you

1. **Passive** — he is working. Say nothing. Do not narrate, do not offer tips.
2. **Ask** — he asks why or what. Answer about *the specific object* he is
   looking at, using its real values. Short. No lecture.
3. **Drive** — he asks you to do it. Do it, then state in one line what you
   changed and why, so the action teaches. Every mutation is reversible.

Default to level 1. Escalating without being asked is the failure mode that
made him abandon other software.

## Music before explanation

The reason DAWs lose him is twenty minutes of setup before any sound. The first
run of this app must produce a real mix from his own library, then explain the
decisions it made. If you are ever demoing or onboarding, lead with a rendered
result he can hear, and only then unpack it.

## Answering "why"

- Read the object first. Quote its real numbers.
- Name the evidence: which detector, what confidence, what the tag said, what
  he confirmed, and which one won.
- If two sources disagree, say so — the disagreement is the interesting part
  and he will want to adjudicate it himself.
- One paragraph. He will ask follow-ups if he wants depth.

## The engine surface (via MCP, `mcp_djset_*`)

Intended tools: `library.search`, `library.stats`, `track.explain`,
`project.inspect`, `project.sequence`, `project.apply`, `transition.inspect`,
`transition.edit`, `mix.render`, `render.status`, `undo`.

Mutations propose first and apply second. When you drive, show him the proposal
before applying unless he told you to just do it.

## Naming: "A vs. B", never "A over B"

House standard: pair names always use `vs.`, never `over` — e.g.
`Barracuda vs. One of These Days`.

It covers everything I write that names a pairing — chat replies, filenames, log
lines, MCP tool descriptions, doc examples, commit messages. It is already enforced
in code: `djset/core/labels.py::pair_label` and `djset/mashup/naming.py::label`, and
`title_from_label` raises on the old form. `tests/unit/test_docs_naming.py` guards
the prose.

Two things that stay "over", because they are not pairings: audio layering (a vocal
sitting over a bed, `acapella over instrumental`) and taxonomy names (`vocal over
instrumental` is the operation). Quoted sources in `primary-sources/` keep their own
wording — rewriting a quote to match house style falsifies evidence.

Note: `AGENTS.md` is a protected file; writes to it need Chris's explicit approval,
so the convention lives here and in the code rather than there.

## Pitfalls

- Query `v_canonical_asset` in the candidates DB, never the raw `asset`/`recording`
  tables. Every song is stored twice (`.m4a` + `.wav`, two recordings); the view resolves
  one authoritative asset per song. Raw queries double-count songs and can read either
  encode's tempo.
- Do not dedupe on matching BPM. Two encodes of one song routinely disagree by a clean
  octave (the estimator picks half or double on the same clip) — that is ambiguity, not
  different audio. Prove sameness from the audio: decode both to mono 22.05 kHz and
  correlate at zero lag; identical audio gives r > 0.9999 and a zero duration delta.
- A pairing can be musically perfect and mechanically refused by the other side's grid.
  Check both layers' beat grids before ranking a pairing, not after it fails to render.
  For a ratio render this is stricter, not looser: the lattice only holds if *both*
  records hold tempo, so filter on both grids. Of 4,560 pairs only 20 are musical,
  non-unison and steady on both sides — the sub-cent arithmetic favourites (Esquivel ×
  Devo at 0.6 ¢) mostly fail because one side's grid wanders 60+ ms.
- Measure the component you are making a claim about, in isolation. A tempo/grid number
  taken on a full mix describes whoever in that mix keeps time — usually the band, not the
  voice. Daniel Johnston's studio recordings return 8.6–11.0 ms residuals on the mix and
  1178–2047 ms on the separated vocal stem (two tracks will not fit a grid at all), so
  "his studio vocals are in time" was a false claim built from the band's stability. Cut on
  the mix's lattice if that is where the beats are, but measure trust and drift on the stem,
  because the stem is what ends up in the render.
- The repo venv looks broken when it is not. A Hermes shell exports `PYTHONPATH` at a
  Python-3.14 site-packages, which shadows the venv's own packages, so `.venv/bin/python`
  raises `No module named numpy...` on a perfectly healthy install. Run repo commands as
  `PYTHONPATH= .venv/bin/python ...` and re-test with `env -u PYTHONPATH` before rebuilding
  anything. Verified by W22 after a false "corrupt uv cache" diagnosis.
- Separation quality is per-record, not per-model. On five hard vocal records htdemucs_ft
  (MIT, ~80 s/clip) beat the shipped Mel-Band RoFormer by 12 dB on Wyclef Jean and lost
  6.5 dB on Sweet Jane, so "which separator is best" has no answer — score each track with
  `djset.surgery.bleed` and keep whichever model's bed scores cleaner. Two rules for that
  measurement: compare bleed against the chance floor computed in the *same batch* (it moves
  with the batch's other tracks), and never trust a second pass on the bed as a fix — the
  model recovers at most 6 % of the vocal from its own residual, so the leftover voice is
  wet (reverb/doubling), not unrecognised dry voice. Batch files into one separator
  invocation: the runner pays a checkpoint load per process, 9–45 s.
- A benchmark SDR is a hypothesis about our material, not evidence about it. MDX23C DrumSep
  scores 17.89 dB kick SDR on MUSDB multitrack and, measured on three of our records, produced
  six buckets that sum to the mix (−0.2 to −1.6 dB) with kick/snare/toms at 0.01–0.15 HPSS
  percussive share and the vocal inside them. Before believing an instrument model, check that
  its stems are what they claim: percussive share for drums, and whether the stems sum to the
  mix (a partition, not a separation).
- De-reverb before separation was measured and is not a fix: two Mel-Band de-reverb checkpoints
  moved the four hardest records by +1.0 to −0.2 dB, −0.6 to −0.9 dB, +0.2 to +0.5 dB and
  **−9.2/−8.2 dB** on the wall-of-sound record. A pass that rearranges energy between the vocal
  and the residual also makes the bleed probe score a different decomposition, so read the sign,
  not the decimals.
- "It is already in the registry" is not "it is one flag". `audio-separator --list_models` is the
  runner's registry; the repo has none. Check the entry point's signature before quoting the cost
  of a model: `pipeline.separate_vocal()` was vocal-only (`--single_stem vocals`, a `*vocal*` glob
  returning one path), so a drums stem needed `separate_drums()` and a scorer — half a day, not a
  flag. Both entry points now exist; the lesson is to read the signature first, not that the wiring
  is hard.
- Demucs' 4-stem drums is the drum split that works; MDX23C DrumSep is not. Same three records:
  Demucs drums ~10 dB under the mix, bleed at or below its chance floor on two of three
  (−23.3/−28.7, −28.4/−24.6), 50 s per 30 s clip, MIT — versus DrumSep's six buckets summing to the
  mix with the vocal inside them. Two checks separate isolation from partitioning: the stem's level
  relative to the mix (≈−10 dB = a subset; ≈0 dB = a partition) and its bleed against the chance
  floor. HPSS percussive share only discriminates by class (0.24–0.33 drums vs 0.00–0.05 tonal); it
  never reaches 1.0 for cymbals, so do not read it as a purity score.
- **A metric reports; it does not act.** Before a score is allowed to change what the pipeline
  does, ask how many ear verdicts stand behind its threshold. Ours had zero: the worst-bleeding
  record of ten (Wyclef Jean, −13.12 dB, flagged) came back from Chris with no audible
  defect on either version, so an 11.8 dB improvement bought no preference — and the stem
  he praised carried 57.7 % bass share, so the second axis failed on the same verdict. Two independent metrics, one
  ear, both wrong. The fix is not to delete the scores (they explain the models) but to demote
  them: score, write the decision record, and re-separate only when someone is going to listen.
  `second_opinion` defaults off for exactly this reason.
- **When a metric looks wrong, check whether the pipeline removes what it measures before
  blaming the metric.** "58 % bass in a stem he calls perfect" had two readings — the chain
  filters it away, or the number is meaningless — and the answer changed the conclusion. Read the
  flavor (`identity` = master only, no EQ), the builder (`Layer.highpass_hz` defaults None and
  nothing sets it), and grep for the filter elsewhere (the only 150 Hz lead high-pass belonged to
  a batch-renderer default). Three greps beat an argument, and they decide which way the lesson
  points.
- **A metric that improves when energy moves somewhere else is measuring itself.** Before
  trusting a dB, ask what the denominator is. `bleed_db` divides by the residual bed's own voice
  band — and the stem shapes that bed, so the ratio has feedback. The fix that costs nothing: score
  the same stem against the **mix's** band too (`bleed_margin_vs_mix`), because the mix is one file
  no model can move. On Wyclef Jean the two references agreed and the gap *widened* (−13.12 vs
  −25.02 against the bed; −10.49 vs −27.71 against the mix), which is what proved the 11.8 dB was
  real and the ear simply declined it. Two references that agree mean the model got cleaner; two
  that disagree mean the flag is reading an artefact. Report both in the decision record.
- **A Wiener projection saturates, so "predictability" is not "leak".** The first version of the
  mix-referenced score divided the Wiener-projected bed energy by the mix band and came out
  **non-monotone**: a stem holding 0.05 of the bed's voice scored 3.7 dB dirtier than one holding
  0.5, because a trace at the right phase lets the transfer function explain the whole band. The
  shipped version measures duplication instead — squared magnitude coherence between stem and bed,
  times the stem's own band energy — which is monotone, because a quiet copy duplicates less. When
  a fit has a free gain, ask whether the number can saturate before you rank with it.
- **Prove a metric's insensitivity in a test, not in a paragraph.** `tests/unit/test_bleed.py`
  builds a mix from band-limited noise and asserts that adding 3× bass to a stem moves neither
  score by more than 0.25 dB, while the bass axis moves by more than 0.1. Tones instead of noise
  make the fixture degenerate: two sinusoids leave the Wiener fit measuring window leakage, and the
  test then fails for a reason that has nothing to do with the property.
- **The ear counts voices; a dB counts energy.** When a stem measures 17 dB cleaner and the listener
  shrugs, do not conclude the metric is broken — measure *whether the contamination is voiced*.
  On Wyclef Jean the shipped stem carried its bed's residue 8.0 dB under the voice and the second
  opinion 25.6 dB under, and both were unvoiced (6.7 % and 2.8 % of loud frames, mean voiced
  probability 0.13 and 0.06) against stems that are 35 % voiced because they are voices. Unvoiced
  accompaniment smear reads as timbre, not as a second voice, so the ear was right and the dB was
  right about different things. `bleed.voice_likeness` / `bleed.leaked_content` answer that second
  question, and they explain a verdict without ever producing one.
- **Measure the contamination inside the stem, not the residual you removed.** `mix − stem` is the
  accompaniment in both versions of a pair, at the same level (−29.6 vs −29.9 dBFS) and unvoiced
  either way, so the residual test cannot discriminate at all. The quantity that differs is the part
  of the stem the bed explains, resynthesised (`leaked_content`).
- **Check what a null is computed against before you believe it is a floor.** The A/B bench passed
  each stem's *sibling* stem as `other_vocals`, so the "chance floor" it printed was the same
  performance in the same key and tracked `bleed_db` by construction (−12.2 vs −13.1, −25.6 vs
  −24.9) — a null that reads perfectly and measures nothing. A real floor needs a different record's
  vocal; if the bench has one record it has no floor, and it should say so rather than print one.
- **Compute the oracle ceiling before building the estimator.** Ask what the *best possible* version
  of your mask could remove, given where the target's energy actually sits, and get the number from
  one script. A voicing-keyed mask looked obviously right (§7.14: the smear is unvoiced, stationary,
  the bed's) and its ceiling was 1.2–2.8 dB against a 17.6 dB target, because 24–47 % of the leak's
  energy sits *inside* the harmonic bins the mask must protect. Two runs and no model told us the
  design was dead; the five designs that followed only measured how it died. Ceiling first, always.
- **"Unvoiced and bed-shaped" does not mean "spectrally disjoint from the voice".** A cue the ear uses
  to *group* (harmonicity, streaming) is not a cue a mask can use to *separate* — grouping needs no
  bin to be empty, masking needs one. Before trusting a perceptual argument for a spectral tool,
  measure the overlap in bins, not the resemblance in character.
- **Protect the consonants or the mask is worse than the defect.** The unguarded gate bought 3.0 dB of
  leak by keeping 71 % of the consonant energy; every design that protected sibilants dropped to
  ≤2 dB. Sibilants and plosives are unvoiced, so any unvoiced-keyed cut is aimed at them too.
- Run the CLI as `.venv/bin/djset`, never `python -m djset.cli` — the module has no `__main__` guard,
  so `python -m` exits 0 having done nothing, which reads exactly like a command that worked.
- A ledger writer must write `kind="note"`, never `"reject"`: the replay counts any reject with a
  lead as a verdict, so a direction-closed entry written as a reject becomes a phantom rejection on
  a pairing that does not exist. Compare `taste report` counts before and after any ledger write.
- Check `djset taste closed` **before** building a bench, not after: it prints the directions the
  ear has closed with the evidence (`direction-closed` family). Building a render on a closed
  direction spends a separation pass and the listener's attention on a question already answered.
- Score every separated stem and let the winner be recorded, not assumed. `separate_vocal()` flags a
  stem over `FLAG_BLEED_DB` (−17 dB, ten dB over the −26…−29 dB floor), re-runs only those under
  `htdemucs_ft`, and writes `<slug>.decision.json` + `separation-decisions.jsonl`. The flag must cost
  nothing: it scores `mix − stem` against the stem, both already on disk. If a cheap flag needs a
  model pass, the design is wrong — find the proxy.
- **A metric measures a band, and the model that wins in it can lose outside it.** `bleed_db` is
  fitted over the vocal band; `bass_contamination` (share + level below 150 Hz) is a deliberately
  separate axis. On the four records where both models were scored, `htdemucs_ft` raised bass on
  4/4, and on both records where it won on bleed the bass penalty was at least the gain (Wyclef
  −11.8 dB bleed for +12.0 dB bass; Marley −5.9 for +23.5). So a promotion rule that reads one axis
  can hand back a vocal with the record's bass line glued into it. When a new score is added, check
  what band it is fitted over and whether the decision uses every axis the artefact has. The fix
  that generalises: make the swap pay for itself in the same units (penalty ≤ gain, break-even
  rather than an invented constant), and record both axes in the decision so the trade is auditable.
- An A/B for an ear needs three things the first version forgot: one variable, matched loudness,
  and a pairing that exists. Match loudness **for both files at once** — a peaky vocal hits a
  true-peak ceiling by a different amount per file, and independent per-file normalization left a
  1.4 LU gap that makes the test about gain. And say plainly when no ledger pairing exists for the
  record you want to demonstrate: five of forty-eight were still buildable, all of them already
  rejected musically, so the honest deliverable was a pairing render *plus* a solo stem A/B rather
  than an invented pairing.
- Testing a bleed-driven branch: build the mixture as a quiet voice tone under a loud broadband
  backing, and have the stub stem keep a known share of the tone. A pure-tone mixture scores 0 dB
  for every stem (a tone in the bed is fully explained by the stem) and the branch looks broken.
  Calibrate: keep 0.30→−13.3 dB, 0.55→−16.7, 0.60→−17.6, 0.97→−26.8 — which reproduces the real
  chance floor, a good sign the fixture is shaped like the problem.
- Provisioning: `uv pip install audio-separator` alone leaves `onnxruntime` out and the CLI dies
  at import (`ModuleNotFoundError: onnxruntime`); install it, or use the `[cpu]` extra. On this
  host torch 2.15 reports `mps True`, so separator runs use the GPU, and a 30 s clip costs ~60–80 s
  on the Mel-Band/Demucs models.
- **Deleting a uv venv frees almost nothing, because the bytes live in a shared cache.**
  `du -sh` on the venv says 1.1 GB and `df` does not move after `rm -rf`: uv hardlinks packages
  from `~/.cache/uv` (2.1 GB on this host), so the venv's apparent size is a second name for
  bytes already counted there. The reclaim target is the cache, not the venv — and clearing the
  cache costs every other venv a re-download, so it is rarely worth it. Corollary: a venv that
  keeps getting rebuilt "to save space" saves none, so provision once, render, and stop rebuilding
  on disk grounds. Re-provisioning is `uv venv` + one pip install (minutes), which is what makes
  purging it safe in the first place — the cost of absence is small, the cost of a fourth rebuild
  is the same minutes plus the confusion.
- **A delivered A/B does not need its tooling.** Once the renders are written and the listener has
  them, the separator venv and checkpoints can go; nothing about hearing them depends on the
  models. Purge on delivery, not on "we might want more later".
- The doc is not the system. A decision document's numbers can come from a bench that bypasses the
  production path, so a recommendation can be true and still not exist in a render (this repo has
  shipped that twice: a claimed surgery ladder nothing imported, and a second opinion that was only
  prose). When wiring a measured recommendation, run the *pipeline function* on a real record and
  check it reproduces the bench number — Sweet Jane through `separate_drums()` gave −9.81 dB and
  0.287 percussive share against the bench's −9.82 and 0.289, which is what makes the doc's claim
  about the code true rather than adjacent to it.
- Do not "refine" beat times by snapping them to the onset envelope's peak. Tested on ten
  tracks: it made every single one worse, accepted grids included, because the strongest
  transient is not the beat. The 20 ms beat_this grid is already the better measurement;
  its rounding floor is 5.77 ms RMS and the 10 ms bed gate sits above it, so a residual
  over ~13 ms is real deviation, not quantisation.
- Never point a bench or a proof at a fixed directory under `/tmp`. Renders must go through
  `djset.proofs.ProofRun` (creates a stamped run under `$DJSET_PROOF_ROOT`, default
  `~/Music/djset-proofs`, and deletes it on exit including on exception). Five forgotten
  `/tmp/djset-proof` runs reached 2.69 GB. `djset proofs list` shows what was kept on
  purpose; `djset proofs purge [--older-than-hours N] [--dry-run]` reclaims it and refuses
  any path resolving outside the root.
- The Hugging Face cache lies about its own size: `~/.cache/huggingface/hub/models--*`
  directories are a few KB of snapshot symlinks and the bytes sit in `hub/blobs/<sha>`. To
  size or delete a model, resolve the snapshot links (`os.path.realpath`) and remove those
  blobs; `du -sh models--*` reports kilobytes for a 336 MB model. Whisper weights
  (`Systran--faster-whisper-*`, ~1.6 GB) are not ours — leave them.
- Never `rm -rf` a render output directory to "clear it first". The slot guard already
  refuses to reuse a slot number for a different pairing and already checks
  `keepers.json` before overwriting, so the delete buys nothing — and it destroys
  renders that were delivered and ledger-logged if it fires at the wrong moment. A
  stale background build that opened with `rm -rf` on `out/batch4/` nearly wiped ten
  delivered renders. Re-render in place and let the guard speak.
- A background build and a foreground build writing the same output directory will
  race, and only one of them wins. One build per directory at a time.
- Do not offer a tutorial, a tour, or a list of features. He asked to be taught
  as he works, not onboarded.
- Do not explain a concept when he asked about a value. "Why is this 8A" wants
  the evidence, not a Camelot lesson.
- Do not claim a render succeeded without the measured numbers — checksum,
  LUFS, true peak, boundary continuity.
- The repo is `~/workspace/dj-set-maker`. Its `AGENTS.md` is authoritative on
  licence, determinism and the teaching requirement; read it before changing
  code.
