# 12 · Extract distinct findings and verify quotation roles

Implement multiple findings in the current Exact Extractor call with independent item validation. Work in the existing ResearchAssistant checkout. Complete this increment and its tests, then stop. Leave changes uncommitted.

Read the **shared instructions and checks** in `docs/proposals/v3-implementation-prompts/README.md` and §§4–5, 8, 10–12, 15 of `docs/proposals/ResearchAssistant-V3-Prompt-Planning.md`. Apply them to this prompt. Preserve earlier work. No live research, paid calls, changes to personal data, app replacement, public release, commit or push.

**Prerequisites** — 04–06 provide typed journals and budgets. 08 and 10 supply exact structure and selected text. Use the same path for early, ordinary and follow-up sources.

**Start here** — `agents/v2_extraction.py`, `agents/evidence_checkpoint.py`, `agents/v2_stage_checkpoint.py`, `contracts/extraction.py`, `contracts/model_evidence.py`, `evidence/evidence_core.py`, `evidence/source_excerpt.py`, `prompts/extractor.md`.

## Work

1. Create a separately versioned executable prompt and narrow response schema. Request zero to three distinct findings for low/normal, five for high or eight for exceptional sources. Use the frozen band and exact claim. Separate measured versus projected values, annual versus lifetime totals, associations versus causes and effects versus mechanisms. Repeated statements about one result belong together. Return explicit attribution pointers for 18 in this call, without investigating them here.
2. Require one primary quote and allow one supporting and one contextual quote per finding. Bind each independently to original source, snapshot, hash, locator, sentence IDs, offsets, role and order. Validate against both the selected input and the immutable snapshot. Preserve applicable word and boundary policies. Present discontinuous spans separately. Disallow index text, synthetic table rows and cross-source substitutions.
3. Parse the outer response safely, then validate items independently so one malformed child cannot destroy siblings. Use immutable occurrence-based finding IDs independent of later filtering, ordering and group completion. Merge verified duplicate propositions with the same measurement, scope and period conservatively. Keep distinct outcomes apart. Drop an invalid optional span with a reason. When a lost qualifier is material, withhold or require qualification. Reject an invalid primary locally. Save valid siblings, failed items and reasons before any retry decision.
4. Prefer one call. Accept a valid empty result. Only wholly invalid retryable output permits one additional attempt with the same exact selected passages and route, subject to actual remaining allowance. Journal the failure, input and retry. No new context selection, mixed-output retry, repeat of an unknown outcome or extra attempt after restart.

## Acceptance cases

- One report includes annual spending, labor hours, repair costs, a repeated total and a projected-cost caveat. Obtain three distinct findings with the right roles and one source identity.
- Exercise 0, 3, 5, 8 and overflow. Corrupt one primary, an optional limitation, a repeated occurrence and a table link separately. Preserve unaffected IDs even when an earlier item fails.
- Interrupt after partial settlement and after a retry intent. Prove exactly one allowed whole-output repair, zero on empty or mixed success and no new request after uncertainty.

## Verification and handoff

Run the starting tests below and all new cases. Also run the Base, Full and Package checks in the README, including relevant slow cases.

```sh
python -m pytest tests/test_fresh_quote_occurrences.py \
  tests/test_report_extraction_review.py \
  tests/test_discrimination_extraction_budget.py \
  tests/test_v2_deep_analysis_concurrency.py \
  tests/test_bounded_stage_checkpoint_resume.py \
  tests/test_audit_evidence_provenance.py
```

**Cost and elapsed time** — Historical extraction median $0.000716 and 6.4 s. The provisional combined 12–13 increment is $0.0003–0.002 and 2–12 s per multi-finding source. A repair may exceed it.

**Hand off** — Give prompts 13–14 and 18 immutable candidates, error dispositions, explicit pointers, grouping inputs and the remaining per-source allowance. Report actual checks, limits, failures and unmeasured items.
