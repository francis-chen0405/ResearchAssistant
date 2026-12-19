# 13 · Analyze findings in restartable groups

Implement grouped Evidence Analyst calls and rolling settlement under the existing source limits. Work in the existing ResearchAssistant checkout. Complete this increment and its tests, then stop. Leave changes uncommitted.

Read the **shared instructions and checks** in `docs/proposals/v3-implementation-prompts/README.md` and §§2, 5–6, 11–12, 15 of `docs/proposals/ResearchAssistant-V3-Prompt-Planning.md`. Apply them to this prompt. Preserve earlier work. No live research, paid calls, changes to personal data, app replacement, public release, commit or push.

**Prerequisites** — 05, 06 and 12 supply durable group storage, shared budget ownership and independently validated findings.

**Start here** — `agents/v2_evidence_analyst.py`, `agents/v2_deep_analysis.py`, `agents/evidence_checkpoint.py`, `agents/pending_source_priority.py`, `agents/v2_source_selection.py`, `contracts/model_evidence.py`, `evidence/evidence_analysis.py`, `providers/run_scheduler.py`, `providers/v2_budget.py`, `storage/model_accounting_store.py`.

## Work

1. Freeze a stable, deduplicated partition in validated extraction order. Zero candidates means zero Analyst requests. Use one group for 1–4 and two groups for 5–8, split ceil(n/2) then floor(n/2). Persist membership, request hashes, allowance, dispatch order and attempt IDs before execution. Reuse compact source/method context from known inputs. Preserve exact primary text, necessary supporting spans, scope and material caveats. No paid preprocessing.
2. Add a versioned Analyst prompt that returns a concise proposition, actual relationship, limitations, addressed gap IDs, methodological caveats and integer 1–5 axes per finding. Keep Evidence Quality and Claim Fit gates independent. Retain Claim Fit for admission even if collecting separate ranking Relevance. Use §6’s mirrored entailment rubric, quality including credibility/design/funding, exact-topic relevance, directness and quotation usefulness. No sixth ranking weight. Missing evidence alone never challenges a claim.
3. Schedule eligible groups independently through the existing shared scheduler and rolling refill. Count each against Analysis and physical slots, plus a single shared source allowance. Keep three physical calls and 60,000 tokens per source. With one successful extraction, up to two groups can run. With two extraction attempts only one Analyst call remains. In a constrained case propose the first affordable frozen group, then recheck current limits before any remaining group. Save blocked items explicitly, never merge five into one group, silently drop items or issue a fourth call.
4. Validate returned IDs, directions, ranges and each child independently. Persist a settled group once. Keep rejected, missing, unsafe and unassessed items visible to audit without treating them as evidence. Reuse saved groups after interruption. Drain on cancellation, preserve unknown exposure and avoid aggregate completion until all dispositions settle.

## Acceptance cases

- Assert 5→3+2, 6→3+3, 7→4+3, 8→4+4. Finish group two first, interrupt and resume only the missing eligible group. Confirm stable IDs, one shared hold and deterministic order.
- Exercise 8 candidates after a retry, concurrent slot contention, token exhaustion, duplicate responses, foreign IDs, opposite relationship, invalid neighbor and omitted material qualification. Count one analyzed source at most.
- Check all-fit Source Selection still skips the selector and other sources start when a worker frees up.

## Verification and handoff

Run the starting tests below and all new cases. Also run the Base, Full and Package checks in the README, including relevant slow cases.

```sh
python -m pytest tests/test_v2_phase9_luna_evidence_analyst.py \
  tests/test_v2_deep_analysis_concurrency.py \
  tests/test_database_v2_replay_phase2.py \
  tests/test_run_scheduler.py \
  tests/test_v2_phase8_source_selection.py \
  tests/test_v2_source_budget_backfill_integration.py
```

**Cost and elapsed time** — Historical single Analyst median $0.000994 and 12.1 s. Measure the combined increment described in 12 once. A second group adds real exposure even if parallel execution hides elapsed time.

**Hand off** — Give prompts 14–16 settled and pending groups, independent assessments, exact input hashes, counted sources and group-level cost receipts. Report actual checks, limits, failures and unmeasured items.
