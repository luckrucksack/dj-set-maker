# Architecture plan — dj-set-maker

Status: proposed, 2026-12-07. Derived from measured state at HEAD `c135f65` + W4's uncommitted `djset/mashup/`.

## What the code actually looks like

Six packages, and the domain boundaries are already right:
`ingest → analyze → store → mix | mashup → mcp | cli`.

The problems are *inside* the layers, not between them.

- `cli.py` — grab bag; every command's argument parsing, validation and output live here
- `mcp/engine.py` — god object; "one engine surface" implemented as one module
- `mashup/build.py` — reimplements mastering that `mix/` already owns
- `store/queries.py` — fine for now; it is a query library, not a god object
- `mix/dsp.py` — correct home for primitives, but not reachable as a shared layer

Line counts are deliberately absent from this document. They were quoted here once and went
stale within two days, so `tests/unit/test_docs_freshness.py` now forbids them: measure the tree
with the runbook in `docs/software-survey-doctrine.md` instead of remembering it.

## The one defect that matters

**Mastering is implemented twice.**

- `djset/mix/render.py:370` — silence-gap detection loop
- `djset/mashup/build.py:304` — the same loop, duplicated
- `djset/mashup/build.py:335` — its own `for _ in range(max(1, passes))` limiter convergence loop
- `djset/mix/render.py` — its own separate loudness/ceiling path

Consequence, observed twice in one night:

1. A hand-built render hit **+0.17 dBTP** because `alimiter` alone does not bound inter-sample peaks.
2. W3 independently hit **+0.66 dBTP** on the mix path and fixed it in `dsp.limit()`.
3. W4 independently hit a **2.08 dB loudness shortfall** and fixed it in its own `_master()`.

Three agents, three sites, the same class of bug. That is not bad luck; it is two implementations of one contract.

**Rule this plan adopts:** a true-peak ceiling is a property of the *shared* renderer, asserted in one place, tested once, and never re-derived per product.

## Target shape

```
djset/
  core/        pure functions, zero I/O
    units.py       cents, dB, LUFS, dBTP conversions
    camelot.py     wheel distance, key parsing, compatible-key math
    ratio.py       tempo-ratio search (2:1, 3:2, 4:3, 7:4, 5:4)
    types.py       (moved from djset/types.py)
  dsp/         signal primitives, zero product knowledge
    filters.py     (from mix/dsp.py: apply_eq, apply_lowpass)
    limiter.py     (from mix/dsp.py: limit, true_peak_db, LimitResult)
    stretch.py     (from mix/keylock.py)
  analysis/    (rename of analyze/) — unchanged internals
  store/       — unchanged
  render/      the single mastering pipeline, used by BOTH products
    master.py      loudness target, true-peak ceiling, fixed-pass convergence
    measure.py     one meter: LUFS, true peak, LRA, clipping, silence gaps
    io.py          (from decode.py)
  products/
    set_builder/   (from mix/: project, sequence, timeline, transition, export)
    mashup/        (from mashup/: build, pairs) — composes render/master
  surfaces/
    cli/           one module per command group, thin dispatch
    mcp/           engine delegates to domain services
```

Dependency rule, enforceable with a test: **`core` imports nothing from `djset`; `dsp` imports only `core`; `render` imports `core` + `dsp`; products import `core` + `dsp` + `render`; surfaces import products. Nothing imports `surfaces`.**

## Sequence

Each step ships green and independently reversible. Do not start step N+1 before step N is committed with the suite passing.

1. **`core/` extraction.** Move `types.py`, pull cents/dB/LUFS conversions and Camelot math into pure modules. Add `tests/unit/test_core_*`. No behaviour change; the acceptance test is that no existing test needs editing.
2. **`render/measure.py`.** One meter returning LUFS, true peak, LRA, clipped samples, silence gaps. Both products and the bench call it. Delete the duplicated silence-gap loops in `render.py:370` and `build.py:304`.
3. **`render/master.py`.** One mastering routine with the fixed-pass limiter convergence and the measured true-peak trim. `mix/render.py` and `mashup/build.py` both call it; `_master()` in `build.py` is deleted. Acceptance: all four mashups and the demo mix re-render at ≤ −1.00 dBTP, and `test_two_processes_write_the_same_file` passes three runs in a row.
4. **`dsp/` split.** Move `mix/dsp.py` and `mix/keylock.py` up to `dsp/`. Pure moves plus import rewrites.
5. **`products/` split.** Move `mix/` → `products/set_builder/`, `mashup/` → `products/mashup/`.
6. **`surfaces/cli/` split.** Break `cli.py` into `cli/set.py`, `cli/mashup.py`, `cli/library.py`, `cli/mcp.py`, `cli/bench.py`, with `cli/main.py` dispatching. No logic changes.
7. **`surfaces/mcp/engine.py` split.** Break the god object into one module per tool group, each delegating to a product service.
8. **Add the dependency-rule test.** Then it can never drift back.

## Non-goals

- No rewrite of the analysis core. It works and its outputs are reproducible to the last digit.
- No change to the store schema while `candidates_v4.db` is in active use.
- No new dependencies for the refactor itself. Algorithm upgrades are a separate track with their own evidence.
- Do not run this refactor concurrently with product work on the same tree. Tonight's flaky suite came from exactly that.

## Open architectural question

`mcp/engine.py` is the teaching surface — every "why did the engine choose this?" query. Its shape is constrained by the *questions* it must answer, not by the modules it calls. Before splitting it (step 7), collect the actual question set from real use, then split along question boundaries rather than by CRUD.

## How to survey this codebase

For any "look over everything" request, use `docs/software-survey-doctrine.md` — it is the
cost-ordered method (hotspots → test inventory → suite → deep instrument) with the evidence and
the commands, and it is also the reference for the practices this plan depends on: the
dependency-rule fitness function (step 8), the single-meter and single-mastering acceptance tests
(steps 2–3), and the rule that a number quoted in a doc needs a command that re-derives it.

A survey run on 2026-12-09 found the same shape at different sizes: `mashup/build.py` still
carries `_master()`, and `core/camelot.py` imported `djset.camelot`, which broke the dependency
rule stated above (fixed in the same pass — the wheel now lives in `core/` and the old path is a
re-export shim). The target shape and sequence are unchanged; the sizes were never the point.
