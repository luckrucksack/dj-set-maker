# Software survey doctrine — how to read a codebase fast without lowering the bar

Status: adopted, 2026-12-09. Applies to this repository and to any agent working in it.

The question this answers: *how do you survey, critique and improve a large codebase quickly
without trading quality for speed?* The answer, and the thing every practice below serves, is
that speed comes from **choosing what to look at**, not from looking carelessly. The people who
are actually good at this — Google's code-review and static-analysis teams, Meta's test and
repair teams, the fuzzing and mutation-testing communities, the property-based testing line from
QuickCheck to Hypothesis, and the better agentic review products — converge on one move:
replace "read everything and form an opinion" with a small set of instruments that each convert
a vague worry into a number or a failing test, run them cheapest first, and stop as soon as the
next instrument cannot change the decision.

**Evidence labels.** `[measured]` = I ran it in this repo on 2026-12-09; the command is given so
it can be re-run. `[primary]` = the cited paper, documentation or engineering post states it.
`[practice]` = a practitioner or vendor claim that is plausible and widely repeated but not
independently measured here. `[inference]` = my reasoning from the above; a hypothesis with a
name attached. A claim with no label is a defect in this document. A number that cannot be
reproduced gets deleted, not softened.

---

## 1. The governing rule

**Surveying is measurement, not reading.** An opinion about a codebase that is not attached to a
command, a count, or a failing test is a guess wearing a suit.

1. **Cost order, not importance order.** Repo map (seconds) → churn×size hotspots (seconds) →
   test inventory (seconds) → run the suite (minutes) → read only the hot files (minutes) → one
   deep instrument (property tests or mutation testing) on the hottest, riskiest module. You
   will rarely need the expensive instrument, because the cheap ones already say where to look.
2. **Stop when the next instrument cannot change the decision.** A file at 2,842 lines with 20
   commits in three days does not need mutation testing next; it needs splitting. Instruments
   exist to rank work, not to be completed.
3. **Every finding becomes a test or a rule, or it evaporates.** Three agents independently hit
   the same true-peak bug class here because the fix lived in prose. The rule that came out of
   it — *a wiring claim needs the import and a test* — is worth more than the three fixes.

---

## 2. What the best actually do

| who | what they do | what it buys | evidence |
|---|---|---|---|
| Google code review | small changes, one reviewer, fast iteration; a change can be rejected *for being too large* | review that is thorough instead of exhausted | `[primary]` Sadowski et al., ICSE-SEIP 2018: 9M reviews over 2 years, 25k developers, 20k changes/day; eng-practices "small CLs" |
| Google Tricorder / Error Prone | review-time checks may carry up to **10% effective false positives**; compile-time checks near zero; checks that annoy developers are deleted | a tool developers keep switched on | `[primary]` Sadowski et al., CACM 2018; errorprone.info |
| Google AutoCommenter | LLM comments on *coding best practices* in C++, Java, Python, Go, at tens of thousands of developers | the mechanical half of review, removed from humans | `[primary]` arXiv 2405.13565 |
| Meta TestGen-LLM | LLM proposes test improvements, then **filters** (builds, passes reliably, raises coverage) before a human sees them | hallucinated tests never reach the suite | `[primary]` arXiv 2402.09171: 75% built, 57% passed reliably, 25% raised coverage; 11.5% of classes improved; 73% accepted |
| Meta SapFix / Sapienz | test generation finds crashes, repair proposes patches, patches validated by *compiles / crash gone / no new crash*, human approves | repair that does not ship regressions | `[primary]` SapFix, ICSE-SEIP 2019 (6 apps, tens of millions LOC); Sapienz finds hundreds of crashes/month, engineers fix ~75% |
| OSS-Fuzz / ClusterFuzz | continuous fuzzing at scale, automatic triage (dedupe, bisect), auto-close | crash = proof, near-zero false positives | `[primary]` Google Open Source Blog 2019: 25,000 cores, >16,000 Chrome bugs, >11,000 in 160 OSS-Fuzz projects then; >10,000 vulnerabilities by 2024 |
| Mutation testing (PIT, Stryker, mutmut) | mutate code, run tests, count survivors, target tests at mutated lines, remember prior runs | measures whether tests *assert*, not whether they *execute* | `[primary]` pitest.org; stryker incremental; mutmut README; Just et al. FSE 2014 (357 real faults, 5 programs, 321 KLOC) |
| Property-based testing (QuickCheck → Hypothesis) | state a property over a range, let the machine pick inputs and **shrink** a failure to a minimal case | finds the edge case nobody typed | `[primary]` hypothesis docs; Claessen & Hughes, ICFP 2000 |
| Metamorphic / differential testing | where no oracle exists, assert a *relation* between runs, or compare two implementations | tests DSP that has no exact expected output | `[primary]` Chen et al., ACM CSUR 2018; McKeeman 1998 |
| Monorepo static analysis | CodeQL/Semgrep/Error Prone: query code as data, interprocedural rules, findings in the developer's workflow | finds variants of a bug class, not one instance | `[primary]` codeql.github.com/docs; docs.semgrep.dev; errorprone.info |
| Evolutionary architecture | fitness functions: automated checks that an architectural property still holds | the architecture cannot silently rot | `[primary]` Ford/Parsons/Kua, *Building Evolutionary Architectures* 2nd ed., ch. 2 |
| Agentic code review | LLM reviews diffs; measured: **73.8% of automated comments resolved**, PR closure 5h52m → 8h20m | a second reader, at the price of merge latency | `[primary]` arXiv 2412.18531 (4,335 PRs, 1,568 auto-reviewed, 238 practitioners) |
| Agentic review benchmarks | each vendor benchmarks itself and wins | marketing, not evidence | `[practice]` Greptile's own 50-PR run: Greptile 82%, Bugbot 58%, Copilot 52%, CodeRabbit 44%, Graphite 6%; `[primary]` DeepSource reports Augment re-ran the same 5 repos and scored Greptile 45% |
| SWE-bench / Agentless | a simple **localize → repair → validate** loop beat complex agents | structure beats autonomy; validate with the repo's own tests | `[primary]` Agentless 32.00% (96 fixes) at $0.70 on SWE-bench Lite; SWE-bench: 2,294 tasks, 12 repos, best model 1.96%; Verified = 500 human-validated tasks |
| Repo comprehension | repo map of symbols + graph ranking; hotspots = churn × complexity, not size | you read 5 files instead of 120 | `[primary]` aider repomap (tree-sitter + graph ranking); CodeScene hotspots; Tornhill, *Your Code as a Crime Scene* 2nd ed. |

Honest caveats: the agentic-review numbers come from one industrial study with one tool family —
read 73.8% as "most comments are actionable" and +2h28m as "expect merge latency". Vendor
benchmarks disagree by 37 points on the same repos, so no vendor number is evidence about *your*
code. `[inference]`

---

## 3. The practices

Eleven practices, roughly in survey order. Each names where it lands in *this* repo, or says it
does not apply and why.

### P1 — The cost-ordered survey ladder

**What.** A fixed sequence, cheapest first: repo map → churn×size hotspots → test inventory and
suite duration → run the suite → read only the hot files → one deep instrument on the hottest,
riskiest module. **Why it beats reading:** reading in directory order samples uniformly, which
is exactly wrong — effort is not uniformly distributed, and Google's review culture is built on
the same asymmetry. **Evidence:** `[primary]` CodeScene ("not a list of 5,000 items"), aider repo
map; `[inference]` the ordering is mine, following the ~10× cost step between instruments.
**Cost:** under five minutes to step four. **Here:** §4 is the ladder as copy-paste commands;
it is the default answer to "look over everything".

### P2 — Hotspots: churn × size, never size alone

**What.** Rank files by commits touching them × lines (or complexity). **Why.** Size says where
the code *is*; churn says where it is *wrong*. A big file nobody touches is a museum. `[primary]`
Tornhill / CodeScene. **Evidence, measured here:**

```
djset/cli.py            2,842 lines   20 commits
djset/mashup/build.py   1,090 lines   10 commits
djset/mcp/engine.py       938 lines    2 commits
```

The repo is 95 commits old (first commit 2026-12-06) and one file is already 9% of all Python
lines and 21% of all commits. That is the survey's first answer, in one command. **Cost:** one
second. **Here:** `git log --format= --name-only | grep -E '^djset/.*\.py$' | sort | uniq -c | sort -rn`.

### P3 — The suite is the spec; make it fast enough to be asked questions

**What.** Know the suite's size and wall-clock time; split a fast lane (unit, no audio I/O) from
a full lane. **Why.** A suite you avoid running is documentation. `[primary]` SWE-bench's
PASS_TO_PASS concept: a change is only meaningful against the tests that already passed.
**Evidence:** `[measured]` 810 tests collected; full run **809 passed, 1 skipped in 199 s**,
dominated by real-audio renders. `[inference]` Anything over ~60 s stops being something you run
reflexively. **Cost:** a marker and one config line. **Here:** add a `slow` marker in
`pyproject.toml` `[tool.pytest.ini_options]` and a `-m "not slow"` lane. Never weaken a test to
make it fast — mark it.

### P4 — Property-based tests for invariants examples cannot enumerate

**What.** State a property over a *range* and let Hypothesis search it, shrinking failures to a
minimal case. **Why.** Example tests check the cases you thought of; shrinking is what makes the
failure debuggable. `[primary]` Hypothesis; QuickCheck. **Evidence:** `[measured]` this repo has
no property-based tests and `hypothesis` is not a dependency. **Cost:** 5–15 lines per property.
**Here:** the pure surfaces already exist — `djset/core/units.py` (dB↔gain, cents, LUFS
round-trips), `djset/core/ratio.py`, `djset/core/camelot.py` (transposition is a group action,
wheel distance symmetry), `djset/loops/grid.py` (bar arithmetic derived from `period_s`),
`djset/effects/chain.py` (chain → JSON → chain is identity), `djset/render/measure.py` (meter
monotonicity). Start with three: dB↔gain round-trip within 1e-9, Camelot transposition, chain
JSON round-trip.

### P5 — Mutation testing as a coverage *audit*, never a gate

**What.** Mutate code (flip comparisons, drop statements), run tests, count survivors. **Why.**
Line coverage measures execution; mutation score measures *checking*. Just et al. found mutant
detection correlates with real-fault detection **independently of coverage** — the claim coverage
cannot make. `[primary]` **Evidence:** Just et al. FSE 2014; PIT and Stryker both ship incremental
re-runs, which is what makes it affordable. **Cost:** minutes per module, hours repo-wide — budget
by module. **Here:** `mutmut` against `djset/mix/dsp.py` (the limiter, where bugs are silent) and
`djset/render/measure.py`. Do not gate CI on a score; gate on "no new survivors in the files you
touched" — `[inference]` a threshold gets gamed by equivalent mutants, which PIT documents.

### P6 — Metamorphic and differential testing, because DSP has no oracle

**What.** Where there is no exact expected output, assert a *relation*: gain +6 dB ⇒ true peak
+6 dB; stretch by 1.0 ⇒ identity; render twice ⇒ identical bytes; swap channels ⇒ mirrored
stereo image; trim leading silence ⇒ remaining audio unchanged. **Why.** This is the only testing
style that fits audio: you cannot write the correct waveform, but you can state what must be true
of any correct waveform. `[primary]` Chen et al.; McKeeman. **Evidence:** `[measured]` the repo
already does a fragment without naming it — a pinned golden hash at
`tests/integration/test_mix_build.py:242`, same-input-same-hash at
`tests/unit/test_mashup_bedclean.py:158-164`. That is differential testing against a previous
version of yourself, and it is the most valuable test class here. **Cost:** a handful of lines
per relation once fixtures exist. **Here:** `tests/integration/test_mix_build.py` (old vs new
mastering path — also the acceptance test for architecture-plan step 3), `tests/unit/test_mix_dsp.py`
(limiter monotonicity), `tests/unit/test_render_measure.py` (meter relations).

### P7 — Static analysis with a false-positive budget

**What.** Linters and type checks whose findings are actionable, with explicit tolerance:
review-time checks may be wrong up to ~10% of the time, anything that blocks a build must be
near-zero, and a check that produces more noise than fixes is deleted, not silenced. **Why.** The
failure mode of static analysis is not missing bugs; it is developers learning to ignore the
tool. Google's "effective false positive" — a finding is one if the developer *takes no action* —
is the useful definition. `[primary]` **Evidence:** Sadowski et al., CACM 2018 (10% for
review-time, near-zero for compile-time); errorprone.info; Semgrep; CodeQL. **Cost:** an hour to
configure, near-zero to run. **Here:** `[measured]` the repo has no linter, type-checker or
pre-commit config at all. Minimum useful set: `ruff` with a small curated rule selection (unused
imports, shadowed names, mutable defaults, `assert` outside tests) as a *warning* lane first;
`mypy`/`pyright` only on `djset/core/`, where types are load-bearing. Delete any rule that fires
widely without a real defect behind it.

### P8 — Fitness functions: make architecture a test

**What.** Automated checks that an architectural property still holds — dependency direction,
layer purity, contract ceilings, doc freshness. **Why.** Architecture decays one convenient
import at a time; a written rule is advisory, a test is binding. `[primary]` Ford/Parsons/Kua.
**Evidence:** `[measured]` the repo already has two and does not call them that —
`tests/unit/test_docs_naming.py` enforces house style in prose, `tests/unit/test_effects.py:161`
pins the `-1.0 dBTP` ceiling. **Cost:** 10–30 lines each, fast lane. **Here:** three to add, in
value order: (1) **the dependency rule** from architecture-plan — `core` imports nothing from
`djset`, `dsp` only `core`, `render` only `core`+`dsp`, products only `core`+`dsp`+`render`,
nothing imports surfaces; `[measured]` it fails today at `djset/core/camelot.py:35-36`, which
imports `djset.camelot`; (2) **single mastering path** — no limiter-convergence loop outside
`djset/render/`; `[measured]` it fails today at `djset/mashup/build.py:445` (`_master`);
(3) **docs freshness** — quoted line counts and paths match the tree; `[measured]` it fails today,
`docs/architecture-plan.md` says `cli.py` is 1,161 lines, it is 2,842.

### P9 — Agentic review as a second reader, with a noise budget

**What.** Run an LLM reviewer over `git diff origin/main...HEAD` before pushing; keep only
comments that map to a test, a rule, or a defect you can reproduce. **Why.** It catches what a
human skims — forgotten error paths, inconsistent naming, an argument validated in one caller
and not another. It does not catch what it cannot run. `[primary]` **Evidence:** 73.8% of
automated comments resolved but merges slower, with faulty reviews and irrelevant comments named
as real drawbacks (arXiv 2412.18531); AutoCommenter shows the durable win is *best-practice*
comments, not bug-finding; vendor catch rates disagree by tens of points, so they say nothing
about this codebase. **Cost:** minutes per diff, plus attention — so cap it. **Here:** use it on
the two hottest files (`djset/cli.py`, `djset/mashup/build.py`) and on any change to
`djset/mix/dsp.py` or `djset/render/`, where a silent regression is expensive. Never let it block
a commit the suite passes; its output is a checklist, not a verdict.

### P10 — The agent loop that works: localize → repair → validate

**What.** Give the model the smallest true context — the failing test, the files it names, the
call graph between them — ask for the smallest patch, validate by running the repo's tests, and
do not let it invent its own plan or tools for a bug fix. **Why.** Agentless beat elaborate
agents on SWE-bench Lite with three phases and no tool autonomy: structure, localization and
validation move success rate, not scaffolding. `[primary]` **Evidence:** Agentless 32.00% at
$0.70; SWE-bench shows even strong models resolve only the simplest real issues (Claude 2:
1.96%); SWE-bench Verified exists because a large share of tasks were ambiguous or unsolvable —
bad tasks poison measurement. **Cost:** discipline. **Here:** already the house style (one commit
= one measured change, tests first). The gap is the *bench*: `bench/manifest.csv` holds synthetic
fixtures only, so no accuracy claim is possible from it — `AGENTS.md` already says report it
blocked rather than invent a number. Keep that rule; it is SWE-bench Verified applied locally.

### P11 — Audit the instruments

**What.** Track what each practice yields — defects found per hour, false-positive rate, time
cost — and delete what does not pay. **Why.** Tools accrete; Google deletes checks, Meta accepts
generated tests only through filters, PIT documents equivalent mutants as noise. `[primary]`
**Cost:** one line per survey. **Here:** record it in the doc the practice produced; a practice
that finds nothing in three surveys gets a note here and stops running.

---

## 4. The runbook

Copy-paste survey, in cost order. Stop when the next step cannot change your decision.

```bash
cd ~/workspace/dj-set-maker

# 1. What is here (seconds)
find djset -name '*.py' -not -path '*__pycache__*' | wc -l
find djset -name '*.py' -not -path '*__pycache__*' -exec wc -l {} + | tail -1

# 2. Hotspots: churn x size (seconds)
git log --format= --name-only | grep -E '^djset/.*\.py$' | sort | uniq -c | sort -rn | head -10
find djset -name '*.py' -exec wc -l {} + | sort -rn | head -10

# 3. Test inventory (seconds)
.venv/bin/python -m pytest tests -q --collect-only | tail -1

# 4. Does the suite pass, and how long (minutes)
time .venv/bin/python -m pytest tests -q

# 5. Which modules are named by no test (seconds): list modules, grep tests/ for each name

# 6. Deep instrument on ONE module (minutes): property tests for pure functions,
#    mutmut for silent-failure DSP
```

What it has actually produced here: step 2 named `djset/cli.py` and `djset/mashup/build.py` as
the only two real hotspots; step 3/4 gave 809 tests at 199 s; step 5 found 26 of 100 substantive
modules named by no test file, including `djset/library/catalog.py` (636 lines) and
`djset/library/fetch.py` (556). The tests are concentrated where the sound is — mashup, mix,
surgery, loops, render all have unit files; library and store are tested through integration
only. `[measured]`

---

## 5. This repo, measured — the gaps a survey finds

| finding | evidence | practice |
|---|---|---|
| `djset/cli.py` is 2,842 lines and 21% of all commits | `[measured]` wc + git log | P2, plan step 6 |
| mastering still implemented twice (`build.py:445 _master` vs `render/measure.py`) | `[measured]` grep | P8 |
| `djset/core/camelot.py` imports `djset.camelot`, violating the stated dependency rule | `[measured]` grep | P8 |
| no CI at all (`.github/` absent): 809 tests nothing runs automatically | `[measured]` `ls -a` | P3, P8 |
| no linter, type-checker, or pre-commit config | `[measured]` `pyproject.toml` | P7 |
| no property-based tests; `hypothesis` not a dependency | `[measured]` grep | P4 |
| no mutation testing anywhere | `[measured]` grep | P5 |
| 26 of 100 substantive modules are named by no test file | `[measured]` name-grep over `tests/` | P1, P5 |
| `docs/architecture-plan.md` quotes `cli.py` at 1,161 lines (actual 2,842) | `[measured]` doc vs tree | P8, P11 |
| `bench/manifest.csv` has synthetic rows only, so no accuracy claim is possible | `[measured]` `head bench/manifest.csv` | P10 |
| golden hash and same-input-same-hash checks already exist | `[measured]` `test_mix_build.py:242`, `test_mashup_bedclean.py:158` | P6 — keep and extend |

The honest reading: the *testing instinct* here is already strong — pinned hashes, determinism
checks, sample-verified joins, a prose fitness function. What is missing is the **instrumentation
around** it: nothing runs the suite automatically, nothing measures whether the tests assert,
nothing enforces the architecture the plan describes, and the docs quote numbers that have
drifted.

---

## 6. What does not apply here, and why

- **Coverage-guided fuzzing (OSS-Fuzz, Atheris, libFuzzer).** Pays off on memory-safety bugs in
  parsers of untrusted binary input. This repo's untrusted input is audio decoded by ffmpeg and
  soundfile, and its own parsers (CSV manifests, JSON specs) are small and validated. Fuzzing
  would find crashes in libraries we do not own. Revisit only if a file-format parser is written
  in-house. `[inference]`
- **Automated program repair at scale (SapFix).** Needs a crash corpus, a template library
  harvested from human fixes, and CI that can validate thousands of candidate patches. The
  transferable part is the validation gate, which is P10.
- **CodeQL for security.** No attack surface worth a semantic query database: a local CLI plus an
  MCP server. Semgrep's cheap rules are still worth running; CodeQL is not. `[inference]`
- **Monorepo build-graph analysis (Tricorder's build integration, Bazel).** Single package, one
  venv, no build graph. The transferable part is the false-positive budget, which is P7.
- **Readability certification.** Needs an organisation of reviewers. The transferable part is
  that house style is machine-enforced where possible — already true in `test_docs_naming.py`.

---

## 7. Anti-patterns this doctrine forbids

1. **Reading the codebase to "get a feel for it".** Read the five hot files, not the hundred cold.
2. **Adding a tool because it is respected.** Every instrument costs attention forever. P11.
3. **Silencing a warning.** A silenced check is a deleted check with worse bookkeeping.
4. **A coverage number as a quality claim.** Coverage says the line ran; mutation score says
   something was checked; neither says the product is right. `[primary]` Just et al.
5. **Letting an agent choose its own plan for a bug fix.** Localize, patch small, validate.
6. **Quoting a number in a doc without a command that re-derives it.** That is how
   `architecture-plan.md` came to be wrong by 2.4× in one week.

---

## 8. Sources

Primary sources, read for this document:

- Sadowski, Söderberg, Church, Sipko, Bacchelli. *Modern Code Review: A Case Study at Google.*
  ICSE-SEIP 2018. https://sback.it/publications/icse2018seip.pdf
- Google Engineering Practices. *Small CLs.*
  https://google.github.io/eng-practices/review/developer/small-cls.html
- Sadowski, Aftandilian, Eagle, Miller-Cushon, Jaspan. *Lessons from Building Static Analysis
  Tools at Google.* CACM 2018.
  https://cacm.acm.org/research/lessons-from-building-static-analysis-tools-at-google/
- *AI-Assisted Assessment of Coding Practices in Modern Code Review* (AutoCommenter).
  https://arxiv.org/abs/2405.13565
- Alshahwan et al. *Automated Unit Test Improvement using Large Language Models at Meta*
  (TestGen-LLM). https://arxiv.org/abs/2402.09171
- Marginean et al. *SapFix: Automated End-to-End Repair at Scale.* ICSE-SEIP 2019.
  https://web.eecs.umich.edu/~weimerw/2025-481F/readings/SapFix-Automated-End-to-End-Repair-at-Scale-v2.pdf
  ; engineering post: https://engineering.fb.com/2018/09/13/developer-tools/finding-and-fixing-software-bugs-automatically-with-sapfix-and-sapienz/
- Google Open Source Blog. *Open sourcing ClusterFuzz.* 2019.
  https://opensource.googleblog.com/2019/02/open-sourcing-clusterfuzz.html
- OSS-Fuzz. https://google.github.io/oss-fuzz/ ; *Fixing Security Vulnerabilities with AI in
  OSS-Fuzz* (vulnerability counts). https://arxiv.org/abs/2411.03346
- PIT Mutation Testing. *Basic concepts.* https://pitest.org/quickstart/basic_concepts/
- Stryker Mutator. *Incremental mode.* https://stryker-mutator.io/docs/stryker-js/incremental/
- mutmut. https://github.com/boxed/mutmut
- Just, Jalali, Inozemtseva, Ernst, Holmes, Fraser. *Are Mutants a Valid Substitute for Real
  Faults in Software Testing?* FSE 2014.
  https://homes.cs.washington.edu/~rjust/publ/mutants_real_faults_fse_2014.pdf
- Hypothesis. https://hypothesis.readthedocs.io/en/latest/
- Claessen, Hughes. *QuickCheck: A Lightweight Tool for Random Testing of Haskell Programs.*
  ICFP 2000. https://www.cs.tufts.edu/~nr/cs257/archive/john-hughes/quick.pdf
- Chen et al. *Metamorphic Testing: A Review of Challenges and Opportunities.* ACM CSUR 2018.
  https://dl.acm.org/doi/10.1145/3143561
- McKeeman. *Differential Testing for Software.* 1998.
  https://www.cs.tufts.edu/comp/150FP/archive/bill-mckeeman/DifferentailTesting.pdf
- Semgrep Code overview. https://docs.semgrep.dev/semgrep-code/overview
- CodeQL documentation. https://codeql.github.com/docs/
- Error Prone. https://errorprone.info/
- Ford, Parsons, Kua. *Building Evolutionary Architectures*, 2nd ed., ch. 2 "Fitness Functions".
  https://www.oreilly.com/library/view/building-evolutionary-architectures/9781492097532/ch02.html
- *Automated Code Review In Practice.* https://arxiv.org/abs/2412.18531
- Greptile. *AI Code Review Benchmarks.* https://www.greptile.com/benchmarks
- DeepSource. *Every AI code review vendor benchmarks itself, and wins.*
  https://deepsource.com/blog/ai-code-review-benchmarks
- Jimenez et al. *SWE-bench: Can Language Models Resolve Real-World GitHub Issues?*
  https://arxiv.org/abs/2310.06770
- Xia et al. *Agentless: Demystifying LLM-based Software Engineering Agents.*
  https://arxiv.org/abs/2407.01489
- *SWE-bench Verified.* https://www.swebench.com/verified.html ; OpenAI, *Introducing SWE-bench
  Verified.* https://openai.com/index/introducing-swe-bench-verified/
- CodeScene. *Hotspots.* https://codescene.io/docs/guides/technical/hotspots.html
- Tornhill. *Your Code as a Crime Scene*, 2nd ed.
  https://www.pragprog.com/titles/atcrime2/your-code-as-a-crime-scene-second-edition/
- Aider. *Building a better repository map with tree-sitter.*
  https://aider.chat/2023/10/22/repomap.html

Local evidence, reproducible from this tree: `tests/integration/test_mix_build.py:242` (pinned
golden hash), `tests/unit/test_mashup_bedclean.py:158-164` (same input, same hash),
`tests/unit/test_effects.py:161` (`-1.0 dBTP` ceiling), `tests/unit/test_docs_naming.py` (prose
fitness function), `djset/mashup/build.py:445` (`_master`), `djset/core/camelot.py:35-36`
(dependency-rule violation).
