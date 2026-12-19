# V3 prompt 12 · Integration review, packaging and matched evaluation

Review and repair the integrated build, verify fresh activation, then compare eligible offline outcomes with the baseline.

Work in the existing ResearchAssistant checkout. Execute only phase 12. Complete parts 12A and 12B in order as one assignment. Carry each part’s results into the next and give one final response after all parts. Implement and verify the work, preserve earlier changes and leave it uncommitted for review.

## How to divide the work

You are powered by GPT 6.3 Astra High. Usage goes very fast. Keep doing some hands-on Astra work. But, use `gpt-6.1-terra` helpers with task-appropriate effort when suitable (usually high), preferably for a moderate amount, such as for searching in general! Retain Astra for hard reasoning.

Apply this to the coding session only. Keep ResearchAssistant’s research model settings and budgets independent. If the requested helpers are unavailable, continue the work directly and say so. Verify delegated findings against the checkout before relying on them.

## Before starting

Read the shared instructions and checks in `docs/proposals/v3-prompts-01-12/README.md` and §§1–2, 4, 6, 12–18 of `docs/proposals/ResearchAssistant-V3-Prompt-Planning.md`. Follow the repository guidance linked there. Part numbers in this prompt belong to the 12-phase series. Short backend paths start under `backend/src/researchassistant/`.

No live research, paid calls, changes to personal data, app replacement, public release, commit or push.

## 12A · Review, integrate and verify the desktop build

Perform the combined V3 review, repair integration defects and activate compatible fresh execution for the product.

**Dependencies** — 01A–11C must be integrated in the working tree. Verify prerequisites against the code and tests. Close missing in-scope integration before activating V3. Preserve independent user edits.

**Start here** — `research/v2_orchestrator.py`, `research/pipeline_compatibility.py`, `providers/v2_factory.py`, `api/live_service.py`, `api/live_lifecycle.py`, `runtime/cli.py`, `frontend/app/page.tsx`, `desktop/build.py`, `desktop/main.cjs`, `desktop/README.md`, `scripts/verify_distribution.py`, `tests/README.md`.

### Work

1. Trace a real offline production composition with injected model, search and acquisition doubles from Settings and CLI through final release and export. Audit every V3 feature against §§1–15. Review the entire change set, including new untracked files. Fix root causes and add regressions. Check no obsolete V2 gating, hidden model calls, unsupported route, direct client transport, duplicate authority, automatic subscription or removed feature survives in fresh behavior.
2. Exercise mixed outcomes across providers, early assessment and all-fit skip, selective capture, hybrid retrieval, two analysis groups, partial failure, publication identity, citations and a trace converging on the same work, Director overlap, six rounds, budgets, final ordering, progress and historical reconstruction. Verify at most ten shared model transports, six capture transports, one browser and the existing independent growth/backpressure policies. Inject overload, deadlines, contention, cancellation, unknown starts, process interruption, exact restart and incompatible inputs.
3. When required writers, readers, resources and tests agree, route ordinary fresh desktop/API/CLI research to the integrated policy together. Keep the historical data path intact. Remove temporary development wiring without creating a user-facing switch. If a required resource or safety gate fails, leave incomplete activation isolated, repair what is possible and name the blocker. Unsupported optional capabilities stay visibly unavailable.
4. Run full checks before and after consequential fixes. Run the Base, Full, UI and Package gates again on the final default entry points. Verify wheel, editable and local frozen distributions, including all prompt bytes, manifests, models, tokenizer, runtime, PDF libraries, font, TLS and licenses. Stage in disposable locations. Test offline launch, parser and embedding smoke, fallback, shutdown and child cleanup away from development dependencies. Keep installed app, real data, credentials and existing user artifacts untouched. Verify native platforms only where available.
5. Reconcile current architecture, decisions, status, model settings, invariants and test map with implemented behavior. Separate source, local package, OS verification, signed release and human acceptance. Do not run comparative benchmarks until implementation is complete.

### Acceptance cases

- Simulate interruption before/after paid intent, group settlement, migration and release. Confirm exact costs, counts, no live calls, no lost reservations and no release after cancellation.
- Compare an old immutable export before/after V3 reads. Assert historical executable mismatches reject resume, and compatible fresh interruptions do resume.
- Validate offline API/CLI/browser entry points actually select the intended policy and use packaged assets with external networking disabled. Remove one required resource in a disposable copy and verify a clear failure.

### Focused checks

```sh
python -m pytest tests/test_pipeline_selection.py \
  tests/test_product_discovery_pipeline.py \
  tests/test_v2_phase12_production.py \
  tests/test_v2_resume_integrity.py \
  tests/test_saved_result_integrity.py \
  tests/test_distribution_resources.py \
  tests/test_desktop_shutdown.py \
  tests/test_api_shutdown_owner.py
```

**Cost and elapsed time** — $0 paid research. Report actual suite, build and smoke durations, staging footprint and unresolved platform checks. Mock timings cannot establish real throughput.

## 12B · Run the matched offline evaluation and report limits

Implement and run the final comparative V3 evaluation on eligible offline inputs, then report what the evidence supports.

**Dependencies** — 01A must freeze this proposed protocol before tuning. 12A must complete integration before comparative measurements. If prerequisites are missing, validate the harness and identify missing observations without inventing them.

**Start here** — `evaluations/README.md`, `evaluations/cases/research_quality/PROTOCOL.md`, `evaluations/research_quality.py`, `evaluations/research_quality_contracts.py`, `evaluations/source_discovery.py`, `evaluations/observation_safety.py`, `evaluations/import_saved_research.py`, `tests/README.md`.

### Work

1. Add a separate versioned offline runner, synthetic arithmetic fixtures, structured results and reproducible comparison summary. Validate 01A’s hashes, splits and conditions before loading each arm. Never tune on held-out cases, replace failures, edit the historical protocol or mix synthetic, replayed and human labels. Do not open private databases, use real providers or treat old allowances as active.
2. Compare V2, ranking alone on identical assessed evidence where comparable, retrieval on identical captures, and integrated V3. Do not infer five axes from historical labels. Mark an unavailable arm or use a separately labeled fixture. Compare BM25-only, BGE-only diagnostic and hybrid at equal input limits. If feasible compare BGE-small, MiniLM and BGE-base offline after integration, with separate resource accounting. Test metadata-only versus richer excerpts, capture coverage, citation yield, retries, forecast error and abandoned late searches. Preserve BGE-small as default. No reread arm.
3. For the proposed primary outcome, have blinded reviewers count distinct, correctly interpreted, directly useful findings with exact supporting quotes among five reading positions per claim. Freeze the displayed order for each arm, traverse sources in rank order then nested findings in display order. For both directions alternate lanes, assigning the first and fifth slot to the same preassigned lane, balanced across claim families and identical across arms. Use actual assessed relationships for the directional lists. Report off-direction and neutral context separately, including during a single-direction run. Use each finding once. A missing slot or duplicate earns no additional credit. Count failures in the denominator, score appropriate abstentions separately and retain unknown judgments as unknown with bounds. Also score five sources per enabled direction and distinct verified studies separately.
4. Require two independent blinded human judgments with adjudication for a demonstrated quality claim. Retain disagreement and unsupported interpretations. Compare paired changes and ratio of means with a 95% topic-family cluster bootstrap interval (proposed 10,000 paired resamples, fixed seed 20261212). Report absolute differences when baseline is zero and ceiling infeasibility above 2.5/5 before tuning. Record undefined resamples and avoid a confidence claim when independent families or valid samples are insufficient. Show point estimate and uncertainty separately. The proposed rule for demonstrating a doubling requires a lower confidence bound of at least 2, no unresolved material scoring or cost gaps and preserved integrity.
5. Match claims, directions, timeouts, providers, model effort, caps and reading depth. Report all pairs plus spend comparability. The proposed comparison requires aggregate realized model and external charges each within 5% of baseline, matching zero only with zero. Require equal access and quotas and complete comparable metering. Show per-pair distributions and actual calls. Never filter expensive or failed pairs to reach the threshold. Distinguish matched caps from matched spend.
6. On the same Mac and equivalent builds measure cold and warm full-tree peak RAM, installed bytes, transient indexes, persistent growth, CPU, worker waits, time to first admitted/useful result, end-to-end median and tail. Require median ≤1.25× matched V2, added peak <500 MB, installed delta <250 MB, and unchanged cost/provenance protections. Track per-run default model cap $0.20 and six rounds. The historical 591.05 s median implies 738.8125 s only as illustration. Use real matched times for a performance verdict.

### Acceptance cases

- Verify synthetic cases with zero baseline, baseline above 2.5, duplicates, missing judgments, unequal costs, one failed arm and shared study IDs. Check deterministic intervals and explicit undefined ratios.
- Run authorized offline comparisons now. Identify each result as measured, provisional, failed or untested and give reasons. No live or human-quality claim from replay or model self-grades.
- If additional evidence is needed, give a separate proposed test matrix, exact worst-case model/provider exposure, elapsed-time bounds and preflight prerequisites. Do not launch it.

### Focused checks

```sh
python -m pytest tests/test_research_quality_benchmark.py \
  tests/test_research_quality_metrics_review.py \
  tests/test_research_quality_output.py \
  tests/test_research_quality_reference_replay.py \
  tests/test_research_quality_preflight.py \
  tests/test_observation_safety.py \
  tests/test_source_discovery_evaluation.py
```

**Cost and elapsed time** — $0 new model/provider spending for offline evaluation. Measure actual replay and resource sampling time. Live and reviewer costs and duration remain unknown until separately scoped and authorized.

## Verify the complete phase

Run the focused tests above, new regressions and all relevant slow cases. Run the **Base, Full, UI and Package** checks from the shared README against the combined changes. Recheck affected paths after fixes. Report actual results, failures, skipped checks, limits and anything unmeasured.

## Final response

Start with **What changed for V3**. Explain in plain English what you actually built or fixed, how it worked before, and what changes now. Give one concrete example from this prompt’s checks. Say whether users can see the change today or whether a later prompt still needs to connect it. If the work only prepared tests or a baseline, say what that enables and what stayed unchanged.

Give a V3-wide summary of what now works, what is actually enabled and which quality, speed, memory, size and spending targets are demonstrated, failed or still unknown.

Include these details in the same response.

- **Implementation and compatibility** — Name the important files or components, what each does, the key decision you made and which existing behavior you preserved.
- **Verification** — Give the exact commands and outcomes, including failures, skips, unrun checks and reasons. Distinguish mocked tests, packaged behavior, installed behavior and live research.
- **Cost and time** — Separate measured values from estimates. Include model and provider costs in USD, elapsed seconds and relevant RAM or disk changes. Say what remains unknown.
- **Remaining work** — Identify limitations, assumptions, unresolved blockers and what the next prompt can safely rely on. Mention any unfinished part of this prompt explicitly. Do not claim a gain you did not verify.

### Phase-specific results to include

- **12A** — For 12B, provide the checked source and build fingerprints, reproduction commands, measured smoke results and open blockers. Do not install, publish, commit or push.
- **12B** — Deliver commands, arm identities, numerator/denominator tables, confidence intervals, failures, missing evidence and a verdict per target. Separate implementation completion from demonstrated gains.
