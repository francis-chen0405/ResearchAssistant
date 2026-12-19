# 14 · Admit and revalidate each finding deterministically

Implement the common deterministic evidence validator and atomic per-finding admission path. Work in the existing ResearchAssistant checkout. Complete this increment and its tests, then stop. Leave changes uncommitted.

Read the **shared instructions and checks** in `docs/proposals/v3-implementation-prompts/README.md` and §§5–6, 10–11, 13, 15 of `docs/proposals/ResearchAssistant-V3-Prompt-Planning.md`. Apply them to this prompt. Preserve earlier work. No live research, paid calls, changes to personal data, app replacement, public release, commit or push.

**Prerequisites** — 05 and 12–13 provide transactional storage, exact quotes and settled assessments. Preserve every unaffected valid sibling.

**Start here** — `agents/v2_evidence_admission.py`, `agents/v2_evidence_analyst.py`, `evidence/evidence_core.py`, `evidence/evidence_analysis.py`, `evidence/evidence_browser.py`, `evidence/shared_data.py`, `evidence/study_lineage.py`, `storage/evidence_transactions.py`, `storage/v2_transactions.py`, `contracts/model_evidence.py`.

## Work

1. Implement one reusable validation policy for admission, live reads, final release and export. Bind run, exact claim, original search direction, assessed relationship, publication, source, snapshot/hash, ordered ranges, sentence IDs, occurrence, immediate context, boundary/omission markers, role and locator. Each quote must be exact stored text at its own offsets. Reject reordered, substituted, cross-gap or unsafe spans. Keep derived text separate.
2. Check deterministically represented numeric signs, units, denominators, currency, ranges, time periods, table associations and attribution. Preserve literal text for display. Withhold a number with an ambiguous header or changed denominator. Do not infer conversion, equivalence, causation or unseen original verification. Distinguish a reporter’s attribution from a verified original.
3. Keep existing quality, Claim Fit, qualification and placement rules. Quality or fit below two blocks admission, fit two stays qualified. Do not compensate with a weighted score. Reject unrelated, bibliography-only, hypothesis-only and discovery-only outcome claims. If an optional span fails, safely qualify or withhold its dependent proposition. Keep immutable rejection reason and locator evidence in the audit. Do not produce a recommendation from a rejection.
4. Use 05’s atomic settlement path to connect group outcome, quotations, admissions, Ledger records and revision. Preserve exact-body mirror handling, shared/uncertain study warnings and all original snapshots. Revalidate unsafe records individually for inspection and block a release relying on corrupted evidence. No AI verifier, Reviewer request, semantic truth claim or second-pass rereading.

## Acceptance cases

- Mutate one sign, unit, currency, range endpoint, denominator, year, occurrence, source hash, run ID and quotation order independently. Assert affected-item rejection and no sibling loss. Reject an unmapped cell and a quote crossing an omitted page.
- Exercise valid opposite-direction evidence, fit two, quality one with high total score, lost caveat and unsupported causal wording. Keep semantic judgments with the Analyst.
- Crash inside the group transaction and just after commit. Verify rollback or exact replay, zero duplicate Ledger rows and identical pre-release and live validation results.

## Verification and handoff

Run the starting tests below and all new cases. Also run the Base and Full checks in the README, including relevant slow cases.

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

**Hand off** — Give prompts 15, 16, 20 and 21 a single validated projection and rejection vocabulary, with proof that rejected evidence cannot enter rankings or release. Report actual checks, limits, failures and unmeasured items.
