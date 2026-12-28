# Phase 01 · Recover valid evidence without weakening verification

Work in the existing ResearchAssistant checkout. Implement and verify **only Phase 01** in this session. Fix avoidable losses before changing discovery. This is the first phase. Start from the existing checkout, including the uncommitted V3 fixes.

## How to work

Use **GPT-6 Luna High** subagents (`gpt-6-luna`, effort `high`) as much as possible. Give each helper a small, self-contained brief and exclusive file ownership. Parallelize independent work within available slots. Reuse helpers for follow-ups.

- Assign one helper to trace extraction, range overlap, retry eligibility and valid-sibling preservation. Have it implement the agreed parser changes.
- Assign a second helper to map primary and fallback capture checks and implement shared content rejection with isolated fixtures.
- Assign a third helper to reproduce the last-request budget failure and trace authorization ownership. After your review, delegate the narrow fix and its regression to that helper.

You own the boundary between recoverable formatting and substantive errors, the evidence contract, budget invariants and integration. Verify findings against the relevant code and review every diff. If helpers are unavailable, continue directly and disclose it. Delegation applies only to this coding session. Keep the app’s model choices and budgets separate.

**Conserve usage.** Check `git status --short` first. Preserve existing edits and earlier phases. Use targeted symbol searches, short excerpts and the relevant handoff. Avoid broad scans, duplicate reads and duplicate tests. Open only the anchors needed for the current change. Use only the sections on saved runs and validation in `docs/proposals/v3-evidence-quality.md` if context is missing. Backend paths below are relative to `backend/src/researchassistant/`. Use temporary fixtures and mock transports. Keep credentials, personal history and raw research data out of the repository.

## Failure to reproduce

The completed run had 16 assignments, four analyzed sources, six assessed findings and one admission. Seven sources lost every candidate while reporting at least one missing qualification. A replay found four rejected assessments with the exact contextual quotation inside a longer limitation. Isolating the quote recovered two **qualifying** findings. One still failed attribution and one still failed causation. Use synthetic equivalents. No admission quota is appropriate.

## Implementation

1. Trace one item from `agents/v3_extraction.py` through `evidence/v3_quotes.py`, `agents/v3_analysis.py` and `evidence/v3_admission.py`. Identify where a legitimate empty answer, a malformed answer, a withheld result and an unavailable source currently collapse into the same outcome.
2. Bind quotes to the stored snapshot and exact sentence ranges in code. Prefer identifiers over asking the model to retype evidence. Retain analyst commentary separately. For legacy-shaped responses, accept a verified, unchanged complete contextual quote with harmless labels or surrounding quotation marks. Reject changed text, ambiguous matches, omitted material caveats or commentary reversing their meaning. Never silently add a caveat to a claim that contradicts it.
3. Align the active extractor and analyst prompt versions with actual span limits, selection boundaries, role overlap and qualification rules. Handle a caveat already contained in a primary span explicitly, without inventing a second passage or double-counting text. If output contracts change, version them and their hashes. Preserve historical validation behavior for frozen runs.
4. Classify failures per child. Preserve every valid sibling and its stable identity. Repair formatting locally when deterministic. Allow at most one bounded correction of repairable malformed items if the existing source and run budgets permit. Check the retry identity rules in `providers/v3_budget.py` before changing the request. A changed prompt requires its own explicitly authorized and journaled identity. Never resubmit a valid empty response, a substantive rejection or an unknown transport outcome. Record the reason when repair cannot run. Preserve strict quantity, unit, period, projection, attribution, direction and causation checks.
5. Reject browser checks, CAPTCHA redirects, login shells, lone navigation or disclosure text and structurally empty captures before extraction and source-target counting. Apply this to both primary and fallback outputs. Preserve real short abstracts. Do not rely on a word-count cutoff alone. A source with no useful passage in `agents/v3_passages.py` must settle locally, release unused holds and allow the next candidate to proceed. Preserve the cost of attempts already made.
6. Reproduce the final-slot failure in `agents/v3_search.py`, `agents/v3_director.py` and `research/v3_capacity.py`. A provisional minimum hold can reserve the last capture while revalidation prices another path. Credit only the complete matching authorization, owner, work, round and live reservation. Preserve unrelated holds and stale-review checks. Convert or release the reservation exactly once. Report the actual blocking resource or stale decision instead of calling every failure an expiration. Do not raise caps to pass this test.
7. Preserve the existing doubled Wigolo allowance and ten Firecrawl fallbacks within the configured run estimate. Keep zero disabled and legacy single-request snapshots intact. Expose distinct counts for attempted, unusable, extracted, assessed, withheld and admitted work through existing journal projections. Avoid schema changes where derivation is sufficient.

## Focused verification

Run the smallest relevant test selection once, by test name or node ID. Extend existing fixtures where possible. Rerun only affected failures after fixes. No full suite, live research runs or paid requests. Candidate fixtures are `tests/test_v3_findings.py`, `test_v3_grouped.py`, `test_v3_capture_replay.py` and `test_v3_coordinator.py` under `tests/`.

- Parameterize the four contextual-quote outcomes. Prove two qualifications survive and the attribution and causation errors remain rejected. A modified number must still fail.
- In one mixed response, preserve a valid sibling, correct a malformed one at most once and replay without a second charge. Keep legitimate zero findings terminal.
- Pair an interstitial or footer with a short valid abstract. No model call may be spent on unusable text. Verify a no-passage source cannot terminate the whole run.
- With exactly one capture left, the matching plan succeeds once. A foreign hold, exhausted balance or revoked decision still blocks dispatch.

## Handoff

Report changed files, the exact checks and outcomes, remaining risks and any decisions the next phase relies on. Include the rejection reasons before and after the fixture replay, the disposition names and the usable-source rule Phase 02 must use. Leave the changes uncommitted. Do not push, install the desktop app or start the next phase.
