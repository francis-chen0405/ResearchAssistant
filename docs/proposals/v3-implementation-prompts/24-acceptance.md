# 24 · Run the matched offline evaluation and report limits

Implement and run the final comparative V3 evaluation on eligible offline inputs, then report what the evidence supports. Work in the existing ResearchAssistant checkout. Complete this increment and its tests, then stop. Leave changes uncommitted.

Read the **shared instructions and checks** in `docs/proposals/v3-implementation-prompts/README.md` and §§1, 4, 6, 12, 16–18 of `docs/proposals/ResearchAssistant-V3-Prompt-Planning.md`. Apply them to this prompt. Preserve earlier work. No live research, paid calls, changes to personal data, app replacement, public release, commit or push.

**Prerequisites** — 01 must freeze this proposed protocol before tuning. 23 must complete integration before comparative measurements. If prerequisites are missing, validate the harness and identify missing observations without inventing them.

**Start here** — `evaluations/README.md`, `evaluations/cases/research_quality/PROTOCOL.md`, `evaluations/research_quality.py`, `evaluations/research_quality_contracts.py`, `evaluations/source_discovery.py`, `evaluations/observation_safety.py`, `evaluations/import_saved_research.py`, `tests/README.md`.

## Work

1. Add a separate versioned offline runner, synthetic arithmetic fixtures, structured results and reproducible comparison summary. Validate 01’s hashes, splits and conditions before loading each arm. Never tune on held-out cases, replace failures, edit the historical protocol or mix synthetic, replayed and human labels. Do not open private databases, use real providers or treat old allowances as active.
2. Compare V2, ranking alone on identical assessed evidence where comparable, retrieval on identical captures, and integrated V3. Do not infer five axes from historical labels. Mark an unavailable arm or use a separately labeled fixture. Compare BM25-only, BGE-only diagnostic and hybrid at equal input limits. If feasible compare BGE-small, MiniLM and BGE-base offline after integration, with separate resource accounting. Test metadata-only versus richer excerpts, capture coverage, citation yield, retries, forecast error and abandoned late searches. Preserve BGE-small as default. No reread arm.
3. For the proposed primary outcome, have blinded reviewers count distinct, correctly interpreted, directly useful findings with exact supporting quotes among five reading positions per claim. Freeze the displayed order for each arm, traverse sources in rank order then nested findings in display order. For both directions alternate lanes, assigning the first and fifth slot to the same preassigned lane, balanced across claim families and identical across arms. Use actual assessed relationships for the directional lists. Report off-direction and neutral context separately, including during a single-direction run. Use each finding once. A missing slot or duplicate earns no additional credit. Count failures in the denominator, score appropriate abstentions separately and retain unknown judgments as unknown with bounds. Also score five sources per enabled direction and distinct verified studies separately.
4. Require two independent blinded human judgments with adjudication for a demonstrated quality claim. Retain disagreement and unsupported interpretations. Compare paired changes and ratio of means with a 95% topic-family cluster bootstrap interval (proposed 10,000 paired resamples, fixed seed 20261212). Report absolute differences when baseline is zero and ceiling infeasibility above 2.5/5 before tuning. Record undefined resamples and avoid a confidence claim when independent families or valid samples are insufficient. Show point estimate and uncertainty separately. The proposed rule for demonstrating a doubling requires a lower confidence bound of at least 2, no unresolved material scoring or cost gaps and preserved integrity.
5. Match claims, directions, timeouts, providers, model effort, caps and reading depth. Report all pairs plus spend comparability. The proposed comparison requires aggregate realized model and external charges each within 5% of baseline, matching zero only with zero. Require equal access and quotas and complete comparable metering. Show per-pair distributions and actual calls. Never filter expensive or failed pairs to reach the threshold. Distinguish matched caps from matched spend.
6. On the same Mac and equivalent builds measure cold and warm full-tree peak RAM, installed bytes, transient indexes, persistent growth, CPU, worker waits, time to first admitted/useful result, end-to-end median and tail. Require median ≤1.25× matched V2, added peak <500 MB, installed delta <250 MB, and unchanged cost/provenance protections. Track per-run default model cap $0.20 and six rounds. The historical 591.05 s median implies 738.8125 s only as illustration. Use real matched times for a performance verdict.

## Acceptance cases

- Verify synthetic cases with zero baseline, baseline above 2.5, duplicates, missing judgments, unequal costs, one failed arm and shared study IDs. Check deterministic intervals and explicit undefined ratios.
- Run authorized offline comparisons now. Identify each result as measured, provisional, failed or untested and give reasons. No live or human-quality claim from replay or model self-grades.
- If additional evidence is needed, give a separate proposed test matrix, exact worst-case model/provider exposure, elapsed-time bounds and preflight prerequisites. Do not launch it.

## Verification and handoff

Run the starting tests below and all new cases. Also run the Base and Full checks in the README, including relevant slow cases.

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

**Hand off** — Deliver commands, arm identities, numerator/denominator tables, confidence intervals, failures, missing evidence and a verdict per target. Separate implementation completion from demonstrated gains. Report actual checks, limits, failures and unmeasured items.
