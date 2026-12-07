# dj-set-maker

A recorded-mix production studio, not a live DJ tool. You sequence a set, shape
each transition, and render one continuous mix file. A separate mashup mode
builds a new recording from stems.

MIT licensed. Personal use. Public repo.

## Hard rules

- **MIT-compatible dependencies only.** No GPL or AGPL imports. If a tool is
  GPL, invoke it as a subprocess, never import it.
- **No Apple music anything.** No Music.app, no AppleScript, no Apple Music API.
  YouTube Music is the only streaming backend.
- **Never commit** audio files, model weights, or licensed content. Models are
  fetched at runtime, checksum-verified, with their licence clause printed.
  `models/` is gitignored.
- **Source audio is never modified.** Every operation is non-destructive.
- **No fabricated results.** If a benchmark has no corpus, report it blocked.
  Never invent accuracy numbers.

## Quality bar

This is a professional tool. The bar is measurable, not adjective:

- **Deterministic renders** — same project, twice, byte-identical output.
  A differing hash is a bug (unseeded RNG, dict order, float accumulation
  order, thread scheduling).
- **Float32 through the whole internal pipeline.** Truncate and dither only at
  export.
- **No clicks.** Every join and curve endpoint is sample-verified for
  continuity, not assumed.
- **Phase-vocoder class time-stretch** when keylock is on. Resampling is only
  acceptable in re-pitch mode.
- **Streaming with constant memory.** Mix length must not determine RAM use.
- **Golden-file DSP regression** — a fixed project with its hash pinned in the
  test suite, so any change that alters the sound is a deliberate re-pin.
- **Graceful failure** on corrupt, empty, mono, 96 kHz and untagged input:
  an actionable message, never a traceback.

Report measured numbers — render time, determinism hash, boundary continuity,
peak, true peak, LUFS. Numbers or it did not happen.

## Hermes-native teaching

The user has bounced off professional music software before: the learning
curve beat him every time. Teaching is therefore a **primary feature**, not
documentation. It is built into the architecture, not bolted on.

- **The engine exposes itself over MCP.** The app's real state — library,
  project, transitions, attribute evidence, render status — is readable and
  drivable by an agent. One surface serves three consumers: the CLI, the UI,
  and the tutor. Never build a separate "assistant" API that can drift from
  the real one.
- **Every "why?" is answered from evidence, not prose.** An explanation of a
  key, tempo or energy value is a query against the `attribute` evidence
  table — which detector said what, at what confidence, what the file tags
  said, what the user confirmed. A stored help sentence would be a lie the
  moment the data changed.
- **Context is live.** The agent knows the user's current selection, cursor
  and open transition, so "what does this do?" answers about *this* thing.
- **Learn by watching.** The agent can perform an action and narrate it, with
  copy-on-write undo behind it. People cross the hump by watching a competent
  operator, not by reading a manual.
- **Progressive disclosure.** Three levels, escalating only when the user
  chooses: passive (says nothing), ask ("why did it do that?"), drive ("do it
  for me"). Never front-load explanation.
- **Music before explanation.** First run must produce a real mix from the
  user's own library, then explain the decisions it made. The failure mode of
  every DAW is twenty minutes of setup before any sound.

## Data model

`Recording` / `Asset` / `Release` are distinct. A file hash identifies the
Asset; a Chromaprint identifies the Recording.

Observations live in `attribute`, one row per observation, with supersession,
verification, confidence and section scope — so disagreeing detectors coexist
instead of overwriting each other.

`v_attribute_resolved` is authoritative. Read decisions from that view, never
from raw `attribute` rows.

## Layout

    djset/analyze/   key, tempo, energy, chords, cues, structure, executor
    djset/store/     schema, db, queries
    djset/ingest/    probe, scan
    djset/bench/     manifest, run, report
    djset/cli.py     command line entry point

## Tests

    .venv/bin/python -m pytest tests -q

The suite must stay green. Add tests; never weaken an existing one to make a
new feature pass.
