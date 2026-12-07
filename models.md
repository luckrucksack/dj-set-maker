# Model assignment — dj-set-maker

**Date:** 2026-12-06
**Budget target:** $20 total, start to finish
**Machine:** M1, 8 GB RAM, 18 GB free, no local inference runtime
**Status:** recommendation, not a decision. Three points below disagree with the brief that
prompted this doc; they're marked **[disagree]** and they change what you'd actually do.

---

## 0. What I verified myself, on this machine, today

The brief's numbers came from another workstream. I re-checked the load-bearing ones rather than
copying them.

| Claim | Verified how | Result |
|---|---|---|
| `agy` version | `agy --version` | **1.5.25** ✓ |
| Available Gemini models | `agy models` | **4 variants only**: `gemini-4-hydrogen-low / medium / high / xhigh` ✓ |
| `agy` quota is *capped*, not unlimited | `agy usage` | **Two caps, both currently 100% remaining**: a 5-hour window (resets `2026-12-07T07:59Z`) and a weekly window (resets `2026-12-13T01:05Z`) |
| `agy` flags | `agy --help` | `--effort` (low/medium/high/xhigh/max), `--mode` (plan/accept-edits/auto), `--json-schema`, `--input-format stream-json`, `--output-format` (text/json/stream-json), `--model`, `--project`, `--new-project`, `--sandbox`, `mcp`, `conversations compact`, `usage` ✓ |
| `mutagen` present | `python3 -c "import mutagen"` | **Not installed.** It's a new dependency for Mode A. |

Everything else in the brief (OpenRouter key present, DeepSeek native balance $0.09, 302 calls /
34.7M input tokens / 98.1% cache reads / ~$1.09 per day, the model catalogue prices, no
Anthropic/OpenAI/Gemini-API/xAI keys) I did **not** re-verify — re-deriving live prices was
explicitly out of scope. Where those numbers drive a conclusion, I show the arithmetic so you can
check it yourself.

**One correction to the brief's framing, up front:** `agy` is not "flat rate, unlimited". It's flat
rate *within a 5-hour and a weekly cap*. Both are untouched right now, so the practical effect for
this project is the same — but the plan must not assume infinite calls, and Tier 1 exists partly
as the fallback when a 5-hour cap bites mid-phase.

---

## 1. The assignment

Four tiers, ordered by what they cost per unit of work. The shape of the argument: **put the
token-heavy work where the marginal cost is zero, put the judgment work where the cache is warm,
and buy exactly one expensive opinion per phase at most.**

| Tier | Model | Route | Marginal cost | Gets | Never used for |
|---|---|---|---|---|---|
| **0 — workhorse** | `gemini-4-hydrogen-medium` (bulk) / `-high` (design) / `-xhigh` (hard bugs, architecture) | `agy` CLI | **$0** (AI Pro, already paid) | all bulk code generation, architecture, hard debugging, multi-file refactors | anything shipped unreviewed; it is a builder, not an arbiter |
| **1 — free batch** | `nvidia/nemotron-3-ultra-550b-a55b:free` | OpenRouter | **$0** | docs from finished code, test fixtures, mechanical renames, "summarise this directory" | **never inside an agent loop** (see §2.3) |
| **2 — reviewer** | `deepseek-v4.1-flash-1017` | this chat | $0.020 in / $0.200 out / $0.001 cache-read | orchestration, adversarial review, adjudicating agy's output, writing task specs | bulk generation — that's what Tier 0 is for |
| **3 — escalation** | `z-ai/glm-5.3` first, `deepseek-v4-pro` only if needed | OpenRouter | glm-5.3: $0.007/call · v4-pro: $0.024/call (20k in, 4k out) | design calls that can't be verified by running something, and where being wrong is expensive | anything routine; ~5–8 calls for the whole project |

### Why Tier 0 is the workhorse and not a fallback

A 3,000–4,000 line project has a lot of boring tokens in it: boilerplate adapters, tag tables, CLI
plumbing, test fixtures. At Tier 2's output price ($0.200/M), 400k output tokens of pure
scaffolding is $0.08 — genuinely cheap. So the cost argument for Tier 0 is weaker than it first
looks. The real arguments are:

1. **It edits files directly.** `agy --mode auto` writes the code, runs the tests, iterates. That's
   an entire review loop that never passes through this chat's context, which is the thing that
   actually costs money (see §4).
2. **It has a sandbox and a plan mode.** `--mode plan` for design, `--sandbox` for anything that
   touches his real music library. That's blast-radius containment for free, and he cares about
   that more than he cares about the dollars.
3. **`--json-schema` makes the handoff machine-readable.** This is the elegant part: a phase is
   specified once as a JSON task spec, agy executes it, and the *spec* is what gets reviewed here —
   not 800 lines of diff. Steal agy's native structured output instead of writing a prompt
   framework.

### Why Tier 1 exists at all, and its hard boundary

Free batch is right for work that is (a) large, (b) mechanical, (c) checkable by looking at the
result. Docs from finished code, fixtures, renames, summaries. 1M context means "read the whole
repo and write the README" costs one call.

### Why Tier 2 is this chat

98.1% cache reads means the expensive half of the ledger — re-reading the conversation — is billed
at $0.001/M. It's already the main model, the session is already warm, and a reviewer that has seen
every prior decision is worth more than a marginally smarter model with amnesia. Switching the
reviewer mid-project would cost more than it buys (cold cache, re-explanation).

### Why Tier 3 is glm-5.3 before deepseek-v4-pro

glm-5.3 is **13× cheaper on input** ($0.070 vs $0.890) and cheaper on output ($1.400 vs $1.507) for
a design-review job. At 20k in / 4k out that's $0.007 vs $0.024 — the difference is trivial in
absolute terms, so pick on quality, not price. My read: glm-5.3 for "is this architecture wrong?",
v4-pro for "this is a genuinely hard call and I want the strongest reasoning available, once."
Cap the whole tier at ~$2, which is roughly 8 pro calls or 280 glm calls.

---

## 2. Where I disagree with the brief

### 2.1 [disagree] The cost driver is output tokens, not context re-reads

The brief says: *"name the actual cost driver — conversation length and context re-reads, not code
generation."* The arithmetic says the opposite.

From the measured day: 34.7M input tokens, 98.1% cache reads, at catalog prices.

| Line | Tokens | Rate | Cost |
|---|---|---|---|
| cached input | 34.04M | $0.001/M | **$0.034** |
| uncached input | 0.66M | $0.020/M | **$0.013** |
| **input total** | 34.7M | | **$0.047** |
| output/reasoning (implied) | ~5.2M | $0.200/M | **~$1.04** |
| **measured total** | | | **~$1.09** |

Input is **4.3% of the bill**. The remaining $1.04 implies ~5.2M output tokens across 302 calls —
**~17,000 output tokens per call**. That is a lot of output per call, and it means one of two
things is true:

- **Most likely:** reasoning tokens are being billed as output. At high effort that's expected and
  it's the single biggest line item in the whole fleet.
- **Or:** the `-1017` alias is routing to upstreams pricier than the catalog rate. He already
  learned this once — the alias round-robins ~14 upstreams, which is why his benchmark protocol
  logs provider per call.

**This is the one number I can't reconcile, and I'm not going to pretend I can.** It's worth one
audit: log `provider` and `usage.completion_tokens` per call for a day and see which explanation
holds. Until then, the honest statement is "output side dominates; exact split unknown."

**Why it matters:** it changes the mitigations. If input were the driver, the answer would be
"shorter sessions". Since output is the driver, the answer is "lower reasoning effort where it
doesn't buy accuracy, and move bulk generation off the meter entirely." Both are below in §5.

### 2.2 [disagree] Don't create a new profile — it would cost more, not less

See §3 — it's the question he actually asked, so it gets its own section.

### 2.3 [disagree] Tier 1's boundary is a correctness rule, not a rate-limit rule

The brief says "never inside an agent loop; rate caps are unverified." Agreed on the conclusion,
but the reason matters, because it's the reason that survives if the caps turn out to be generous.

The real problem with a free endpoint inside a loop: **when it throttles at step 6 of a 12-step
refactor, you cannot tell whether the failure is the model, the throttle, or your code.** That
breaks his core rule — verify empirically, fail loudly. A paid endpoint that 429s is a bug you can
reproduce; a free endpoint that silently degrades is an unattributable result. Use it where the
output is checked by a human or a test, never where its output feeds another call.

### 2.4 Minor: don't top up the $0.09 DeepSeek native balance

It's a rounding error and a second billing surface to audit. OpenRouter is the route that's
working. If he wants a hard ceiling, set a spend limit on the OpenRouter key instead — that's one
number in one place, and it fails loudly when hit.

---

## 3. Profiles vs projects vs one profile — the real answer

He asked whether to split duties across "different profiles, projects or whatever" so different
jobs run on different models. The answer is **no new profile, and the reason is mechanical.**

### What a new Hermes profile actually costs

| Cost | Detail |
|---|---|
| A gateway process | a second always-on process on an 8 GB machine, with its own restart semantics |
| A second memory store | its own embeddings, its own consolidation pass, its own budget to manage |
| A second skills dir | every relevant skill has to exist twice or be symlinked, and they drift |
| **A second env file** | this is the one that already bit him: the music profile was left holding a dead key after a rotation because env propagation is per-profile |
| A second cron roster | more to audit when something goes quiet |
| **A cold prompt cache** | every call starts uncached. At 34.7M tokens/day that's $0.69 vs $0.05 — small in dollars, pure waste, and it compounds because the new profile's memory doesn't know the project |

### What it buys

Session isolation and a separate memory corpus. That's it.

### Verdict

**One profile (`music`), three roles, two of which aren't Hermes at all:**

```
music profile (this chat, deepseek-v4.1-flash)   → orchestrator + reviewer + task specs
  └─ agy CLI, --project djset                    → builder, flat rate, direct file edits
  └─ tools/batch.sh → nemotron-3-ultra:free      → docs, fixtures, mechanical work
  └─ (rare) glm-5.3 / v4-pro via OpenRouter      → one hard design call at a time
```

The "different models for different jobs" he wants is a **routing decision inside one profile**,
not an infrastructure decision. `agy --project djset` gives per-project conversation scoping for
free — that's the "project" he was reaching for, and it costs nothing to set up.

**When a new profile *would* earn its footprint:** if this project needed an always-on service
(a watcher, a web UI, a queue), its own memory corpus it has to search (like the SSDI knowledge
base), or its own phone persona. It needs none of those. It's a CLI that runs when invoked.

**The counter-argument, stated fairly:** if this project's context would pollute the music
profile's memory — long design debates crowding out what the profile is *for* — isolation has real
value. But this project *is* music, and the profile is already the right home. The pollution risk
is low and the maintenance cost is certain.

---

## 4. Cost projection

Estimates, not measurements. Sizes are line-count guesses for a ~3,900-line project.

| Phase | Size | Primary tier | OpenRouter est. | Notes |
|---|---|---|---|---|
| 1 — skeleton, store, CLI | ~400 | agy medium | $0.20 | one review pass over the schema |
| 2 — ingest + identify | ~600 | agy high | $0.40 | matching rules are fiddly; review pays here |
| 3A — local adapters + tag writer | ~700 | agy high/xhigh | $0.60 | the tag matrix is detail-dense |
| 3B — catalog + provenance | ~400 | agy high | $0.30 | mostly schema and output format |
| 4 — enrich (LRCLIB) | ~200 | agy low | $0.10 | small, mechanical |
| 5 — sequencer | ~800 | agy xhigh + this chat | $1.50 | the product; most review time |
| 6 — mashup | ~600 | agy xhigh | $0.60 | audio bugs are slow to diagnose |
| 7 — publish | ~200 | agy medium | $0.20 | README, EXTRAS, licence audit |
| **build subtotal** | **~3,900** | | **$3.90** | |
| escalation | | glm-5.3 ×5, v4-pro ×3 | $2.00 | hard-capped |
| **total** | | | **$5.90** | **$14.10 under the $20 target** |

Two sanity bounds:

- **Optimistic:** this project is ~30% of a fleet burning $1.09/day. Ten active days → ~$3.30 +
  $2 escalation ≈ **$5.30**.
- **Pessimistic:** the DJ project is 100% of the burn for ten days, cache behaves normally →
  **$10.90 + $2 = $12.90**, still under.

The projection holds because Tier 0 carries the token volume and Tier 2 carries the judgment. The
failure mode that breaks it isn't code generation — it's a long chat session with a broken cache
(see §5).

---

## 5. Operating rules that actually move the number

Ordered by leverage, given that output tokens are the driver.

1. **Effort `high`, not `max`.** His own benchmark: Max cost 79% more for no accuracy gain. `max`
   exists in `agy --effort` — leave it alone. This is the single biggest lever, because reasoning
   tokens are billed as output.
2. **Keep bulk generation in agy.** Every 100k output tokens moved from Tier 2 to Tier 0 saves
   $0.02 and, more importantly, keeps the chat context short.
3. **Ask for verdicts, not essays.** At $0.200/M out, a 4,000-token answer costs $0.0008 — trivial
   per turn, but 302 turns is 302 answers. "Verdict + the diff hunks that matter" is the house
   style, and it's also better review.
4. **Never switch the reviewer model mid-project.** A model switch invalidates the cache prefix;
   98.1% cache reads collapse to 0 for the rest of that session. This is also the argument against
   profile-splitting (§3).
5. **Point at files, don't paste them.** `read_file` on a path costs nothing extra in context
   terms; pasting 800 lines into chat means they're re-read every subsequent turn.
6. **One session per phase, with a handoff doc.** `docs/phase-N-handoff.md` carries the state
   forward. A 200-turn session is where the bill actually comes from.
7. **`agy conversations compact`** on the builder side between phases.
8. **Check `agy usage` before a big run.** Both caps at 100% now; a 5-hour cap hit mid-refactor is
   the one failure mode that will make him want to pay for something.
9. **Kill switch:** if the fleet's daily burn exceeds $2.00, stop and audit before continuing. That
   number is 2× the measured baseline, so it means something changed.

---

## 6. Before committing Tier 0: one bake-off

I can't tell him agy's code quality is better than deepseek's — the 3.4s "Reply OK" test proves it's
alive, not that it's good. His own doctrine is verify-before-adopt, so spend ~$0.05 proving it:

**Task:** "Implement `sequence/scorer.py` per this spec [link the plan section]. Pure functions, no
I/O, plus the test file." Run it through:

- `agy -p … --model gemini-4-hydrogen-high --effort high --mode auto` (free)
- `deepseek-v4.1-flash-1017` in this chat (~$0.02)

Compare on: does it run, do the tests pass, is the code something he'd ship, and how many review
rounds each needed. Whichever wins becomes the default for Phase 3–5 code. If agy wins, the whole
project's marginal cost is escalation only. If it loses, the projection above roughly doubles —
still under $20, but worth knowing on day one rather than day ten.

---

## 7. Unverified / risks

| Item | Status |
|---|---|
| nemotron-3-ultra:free rate caps and stability | **Unverified.** Don't build a loop on it |
| Whether `agy`'s 5-hour cap is per-model or shared across the four hydrogen variants | **Unverified.** Assume shared |
| Output-token split behind the $1.09/day (reasoning vs. upstream pricing) | **Unresolved** — arithmetic in §2.1; needs a one-day provider/token audit |
| Gemini 4 Hydrogen code quality vs. DeepSeek V4.1 Flash | **Unverified** — that's what §6 is for |
| AI Pro quota behaviour when a phase runs long | **Unverified.** `agy usage` is the only gauge; check it, don't guess |
| The `-1017` alias's upstream mix | Known to round-robin ~14 upstreams; price varies by upstream, so catalog prices may understate the bill |

---

## 8. The short version

**Use `agy` on Gemini 4 Hydrogen as the builder, this chat on `deepseek-v4.1-flash` as the
reviewer, the free nemotron model for batch docs and fixtures, and glm-5.3 for the handful of design
calls that can't be tested. Keep one profile. Write each phase as a JSON task spec, hand it to agy,
review the spec and the test results here, and never switch the reviewer mid-project.**

That lands around **$6**, with the honest caveat that the measured $1.09/day doesn't decompose
cleanly and the real lever is output tokens — meaning `--effort high` instead of `max` saves more
money than any routing decision in this document.
