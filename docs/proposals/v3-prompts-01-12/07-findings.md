# V3 prompt 07 · Multiple findings, grouped analysis and verification

Extract distinct findings, analyze them within the source allowance and admit each verified item independently.

Work in the existing ResearchAssistant checkout. Execute only phase 07. Complete parts 07A, 07B and 07C in order as one assignment. Carry each part’s results into the next and give one final response after all parts. Implement and verify the work, preserve earlier changes and leave it uncommitted for review.

## How to divide the work

You are powered by GPT 6.3 Astra High. Usage goes very fast. Keep doing some hands-on Astra work. But, use `gpt-6.1-terra` helpers with task-appropriate effort when suitable (usually high), preferably for a moderate amount, such as for searching in general! Retain Astra for hard reasoning.

Apply this to the coding session only. Keep ResearchAssistant’s research model settings and budgets independent. If the requested helpers are unavailable, continue the work directly and say so. Verify delegated findings against the checkout before relying on them.

## Before starting

Read the shared instructions and checks in `docs/proposals/v3-prompts-01-12/README.md` and §§2, 4–6, 8, 10–13, 15 of `docs/proposals/ResearchAssistant-V3-Prompt-Planning.md`. Follow the repository guidance linked there. Part numbers in this prompt belong to the 12-phase series. Short backend paths start under `backend/src/researchassistant/`.

No live research, paid calls, changes to personal data, app replacement, public release, commit or push.

## 07A · Extract distinct findings and verify quotation roles

Implement multiple findings in the current Exact Extractor call with independent item validation.

**Dependencies** — 03A–04A provide typed journals and budgets. 05B and 06B supply exact structure and selected text. Use the same path for early, ordinary and follow-up sources.

**Start here** — `agents/v2_extraction.py`, `agents/evidence_checkpoint.py`, `agents/v2_stage_checkpoint.py`, `contracts/extraction.py`, `contracts/model_evidence.py`, `evidence/evidence_core.py`, `evidence/source_excerpt.py`, `prompts/extractor.md`.

### Work

1. Create a separately versioned executable prompt and narrow response schema. Request zero to three distinct findings for low/normal, five for high or eight for exceptional sources. Use the frozen band and exact claim. Separate measured versus projected values, annual versus lifetime totals, associations versus causes and effects versus mechanisms. Repeated statements about one result belong together. Return explicit attribution pointers for 10A in this call, without investigating them here.
2. Require one primary quote and allow one supporting and one contextual quote per finding. Bind each independently to original source, snapshot, hash, locator, sentence IDs, offsets, role and order. Validate against both the selected input and the immutable snapshot. Preserve applicable word and boundary policies. Present discontinuous spans separately. Disallow index text, synthetic table rows and cross-source substitutions.
3. Parse the outer response safely, then validate items independently so one malformed child cannot destroy siblings. Use immutable occurrence-based finding IDs independent of later filtering, ordering and group completion. Merge verified duplicate propositions with the same measurement, scope and period conservatively. Keep distinct outcomes apart. Drop an invalid optional span with a reason. When a lost qualifier is material, withhold or require qualification. Reject an invalid primary locally. Save valid siblings, failed items and reasons before any retry decision.
4. Prefer one call. Accept a valid empty result. Only wholly invalid retryable output permits one additional attempt with the same exact selected passages and route, subject to actual remaining allowance. Journal the failure, input and retry. No new context selection, mixed-output retry, repeat of an unknown outcome or extra attempt after restart.

### Acceptance cases

- One report includes annual spending, labor hours, repair costs, a repeated total and a projected-cost caveat. Obtain three distinct findings with the right roles and one source identity.
- Exercise 0, 3, 5, 8 and overflow. Corrupt one primary, an optional limitation, a repeated occurrence and a table link separately. Preserve unaffected IDs even when an earlier item fails.
- Interrupt after partial settlement and after a retry intent. Prove exactly one allowed whole-output repair, zero on empty or mixed success and no new request after uncertainty.

### Focused checks

```sh
python -m pytest tests/test_fresh_quote_occurrences.py \
  tests/test_report_extraction_review.py \
  tests/test_discrimination_extraction_budget.py \
  tests/test_v2_deep_analysis_concurrency.py \
  tests/test_bounded_stage_checkpoint_resume.py \
  tests/test_audit_evidence_provenance.py
```

**Cost and elapsed time** — Historical extraction median $0.000716 and 6.4 s. The provisional combined 07A–07B increment is $0.0003–0.002 and 2–12 s per multi-finding source. A repair may exceed it.

## 07B · Analyze findings in restartable groups

Implement grouped Evidence Analyst calls and rolling settlement under the existing source limits.

**Dependencies** — 03B, 04A and 07A supply durable group storage, shared budget ownership and independently validated findings.

**Start here** — `agents/v2_evidence_analyst.py`, `agents/v2_deep_analysis.py`, `agents/evidence_checkpoint.py`, `agents/pending_source_priority.py`, `agents/v2_source_selection.py`, `contracts/model_evidence.py`, `evidence/evidence_analysis.py`, `providers/run_scheduler.py`, `providers/v2_budget.py`, `storage/model_accounting_store.py`.

### Work

1. Freeze a stable, deduplicated partition in validated extraction order. Zero candidates means zero Analyst requests. Use one group for 1–4 and two groups for 5–8, split ceil(n/2) then floor(n/2). Persist membership, request hashes, allowance, dispatch order and attempt IDs before execution. Reuse compact source/method context from known inputs. Preserve exact primary text, necessary supporting spans, scope and material caveats. No paid preprocessing.
2. Add a versioned Analyst prompt that returns a concise proposition, actual relationship, limitations, addressed gap IDs, methodological caveats and integer 1–5 axes per finding. Keep Evidence Quality and Claim Fit gates independent. Retain Claim Fit for admission even if collecting separate ranking Relevance. Use §6’s mirrored entailment rubric, quality including credibility/design/funding, exact-topic relevance, directness and quotation usefulness. No sixth ranking weight. Missing evidence alone never challenges a claim.
3. Schedule eligible groups independently through the existing shared scheduler and rolling refill. Count each against Analysis and physical slots, plus a single shared source allowance. Keep three physical calls and 60,000 tokens per source. With one successful extraction, up to two groups can run. With two extraction attempts only one Analyst call remains. In a constrained case propose the first affordable frozen group, then recheck current limits before any remaining group. Save blocked items explicitly, never merge five into one group, silently drop items or issue a fourth call.
4. Validate returned IDs, directions, ranges and each child independently. Persist a settled group once. Keep rejected, missing, unsafe and unassessed items visible to audit without treating them as evidence. Reuse saved groups after interruption. Drain on cancellation, preserve unknown exposure and avoid aggregate completion until all dispositions settle.

### Acceptance cases

- Assert 5→3+2, 6→3+3, 7→4+3, 8→4+4. Finish group two first, interrupt and resume only the missing eligible group. Confirm stable IDs, one shared hold and deterministic order.
- Exercise 8 candidates after a retry, concurrent slot contention, token exhaustion, duplicate responses, foreign IDs, opposite relationship, invalid neighbor and omitted material qualification. Count one analyzed source at most.
- Check all-fit Source Selection still skips the selector and other sources start when a worker frees up.

### Focused checks

```sh
python -m pytest tests/test_v2_phase9_luna_evidence_analyst.py \
  tests/test_v2_deep_analysis_concurrency.py \
  tests/test_database_v2_replay_phase2.py \
  tests/test_run_scheduler.py \
  tests/test_v2_phase8_source_selection.py \
  tests/test_v2_source_budget_backfill_integration.py
```

**Cost and elapsed time** — Historical single Analyst median $0.000994 and 12.1 s. Measure the combined increment described in 07A once. A second group adds real exposure even if parallel execution hides elapsed time.

## 07C · Admit and revalidate each finding deterministically

Implement the common deterministic evidence validator and atomic per-finding admission path.

**Dependencies** — 03B and 07A–07B provide transactional storage, exact quotes and settled assessments. Preserve every unaffected valid sibling.

**Start here** — `agents/v2_evidence_admission.py`, `agents/v2_evidence_analyst.py`, `evidence/evidence_core.py`, `evidence/evidence_analysis.py`, `evidence/evidence_browser.py`, `evidence/shared_data.py`, `evidence/study_lineage.py`, `storage/evidence_transactions.py`, `storage/v2_transactions.py`, `contracts/model_evidence.py`.

### Work

1. Implement one reusable validation policy for admission, live reads, final release and export. Bind run, exact claim, original search direction, assessed relationship, publication, source, snapshot/hash, ordered ranges, sentence IDs, occurrence, immediate context, boundary/omission markers, role and locator. Each quote must be exact stored text at its own offsets. Reject reordered, substituted, cross-gap or unsafe spans. Keep derived text separate.
2. Check deterministically represented numeric signs, units, denominators, currency, ranges, time periods, table associations and attribution. Preserve literal text for display. Withhold a number with an ambiguous header or changed denominator. Do not infer conversion, equivalence, causation or unseen original verification. Distinguish a reporter’s attribution from a verified original.
3. Keep existing quality, Claim Fit, qualification and placement rules. Quality or fit below two blocks admission, fit two stays qualified. Do not compensate with a weighted score. Reject unrelated, bibliography-only, hypothesis-only and discovery-only outcome claims. If an optional span fails, safely qualify or withhold its dependent proposition. Keep immutable rejection reason and locator evidence in the audit. Do not produce a recommendation from a rejection.
4. Use 03B’s atomic settlement path to connect group outcome, quotations, admissions, Ledger records and revision. Preserve exact-body mirror handling, shared/uncertain study warnings and all original snapshots. Revalidate unsafe records individually for inspection and block a release relying on corrupted evidence. No AI verifier, Reviewer request, semantic truth claim or second-pass rereading.

### Acceptance cases

- Mutate one sign, unit, currency, range endpoint, denominator, year, occurrence, source hash, run ID and quotation order independently. Assert affected-item rejection and no sibling loss. Reject an unmapped cell and a quote crossing an omitted page.
- Exercise valid opposite-direction evidence, fit two, quality one with high total score, lost caveat and unsupported causal wording. Keep semantic judgments with the Analyst.
- Crash inside the group transaction and just after commit. Verify rollback or exact replay, zero duplicate Ledger rows and identical pre-release and live validation results.

### Focused checks

```sh
python -m pytest tests/test_v2_phase13_analyzer_admission.py \
  tests/test_admission_checkpoint_resume.py \
  tests/test_audit_evidence_provenance.py \
  tests/test_fresh_quote_occurrences.py \
  tests/test_exact_body_mirrors.py \
  tests/test_native_evidence_browser_integrity.py \
  tests/test_saved_result_integrity.py
```

**Cost and elapsed time** — $0 added AI spend. Target under 1 s of added checks per ordinary run. Measure admission and repeated validation separately.

## Verify the complete phase

Run the focused tests above, new regressions and all relevant slow cases. Run the **Base, Full and Package** checks from the shared README against the combined changes. Recheck affected paths after fixes. Report actual results, failures, skipped checks, limits and anything unmeasured.

## Final response

Start with **What changed for V3**. Explain in plain English what you actually built or fixed, how it worked before, and what changes now. Give one concrete example from this prompt’s checks. Say whether users can see the change today or whether a later prompt still needs to connect it. If the work only prepared tests or a baseline, say what that enables and what stayed unchanged.

Use a multi-finding source to show how a bad quote, a retry or an interrupted group affects valid siblings and remaining capacity.

Include these details in the same response.

- **Implementation and compatibility** — Name the important files or components, what each does, the key decision you made and which existing behavior you preserved.
- **Verification** — Give the exact commands and outcomes, including failures, skips, unrun checks and reasons. Distinguish mocked tests, packaged behavior, installed behavior and live research.
- **Cost and time** — Separate measured values from estimates. Include model and provider costs in USD, elapsed seconds and relevant RAM or disk changes. Say what remains unknown.
- **Remaining work** — Identify limitations, assumptions, unresolved blockers and what the next prompt can safely rely on. Mention any unfinished part of this prompt explicitly. Do not claim a gain you did not verify.

### Phase-specific results to include

- **07A** — For 07B–07C and 10A, provide immutable candidates, error dispositions, explicit pointers, grouping inputs and the remaining per-source allowance.
- **07B** — For 07C–09A, provide settled and pending groups, independent assessments, exact input hashes, counted sources and group-level cost receipts.
- **07C** — For 08A, 09A, 11A and 11B, provide a single validated projection and rejection vocabulary, with proof that rejected evidence cannot enter rankings or release.
