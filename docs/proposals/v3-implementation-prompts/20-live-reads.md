# 20 · Serve ranked live evidence and progress safely

Implement the V3 read-only live source and progress APIs for research in progress, interrupted runs and history. Work in the existing ResearchAssistant checkout. Complete this increment and its tests, then stop. Leave changes uncommitted.

Read the **shared instructions and checks** in `docs/proposals/v3-implementation-prompts/README.md` and §§5–6, 11–13, 15 of `docs/proposals/ResearchAssistant-V3-Prompt-Planning.md`. Apply them to this prompt. Preserve earlier work. No live research, paid calls, changes to personal data, app replacement, public release, commit or push.

**Prerequisites** — 05, 14–19 supply validated groups, ranking, durable action states and budgets. Use those producers directly.

**Start here** — `api/application_services/live_sources.py`, `api/application_services/evidence_projection.py`, `api/application_services/result_reads.py`, `api/live_progress.py`, `api/live_history.py`, `api/http_contracts.py`, `api/live_contracts.py`, `storage/source_leads.py`, `contracts/source_leads.py`, `frontend/scripts/generate_api_contracts.py`, `frontend/lib/generated/`.

## Work

1. Extend the actual live shortlist reader and retain independent All sources and audit reads. Derive exactly two V3 sections. Analyzed contains every work with at least one validated admitted finding in 15’s order. Promising contains only active leads awaiting screening, capture, extraction or analysis with their real status. Move the same work ID atomically. If a group remains pending after admission, keep one Analyzed entry with a partial flag. Rejected, inaccessible and failed-only records belong in the trail.
2. Expose title, publisher/date when available, safe URL, assessed relationship separate from direction, direction-specific ranks, scores and five axes, recommendation flags, finding IDs, exact role-labeled quote text and locators, limitations, original provenance and study warnings. Promising gets no evidence score or recommendation. Keep rejected text outside the usable evidence list. Distinguish live evidence from released content.
3. Use one validated read-only snapshot per request, bounded pagination and detail reads with opaque revision-bound cursors, deterministic order and stable IDs. Include late groups, rank changes and status transitions in revision identity. Reject stale cursors safely and support unchanged responses. Close connections before projecting or sending. No cross-request connection caching, network work or writes.
4. Count rounds 1–6, actions, logical searches, physical attempts, screened references, unique works, captures, analyzed sources, admitted findings, quotes and confirmed study counts accurately. Report projected, committed, known spent, remaining, unknown usage and provider balances separately. Keep unassigned, pending and unavailable explicit. Preserve old DTOs and historical unknowns. Regenerate the API client and add real offline response compilation tests.

## Acceptance cases

- Page beyond seven works and across a reorder. Settle groups in reverse order, move a lead to partial then complete, demote a recommendation and return unchanged on identical state. A stale cursor must not mix revisions.
- Exercise same run ID in a different database, replacing the database, an interrupted run, known failures, deleted paths and contention. Prove no file creation, migration, provider activity, or cross-run leaks.
- Validate the projection against 15’s order. A forged quote or checksum-valid ownership mismatch must fail safely. Compare six-round, shared-study and unknown-cost totals with saved facts.

## Verification and handoff

Run the starting tests below and all new cases. Also run the Base, Full and UI checks in the README, including relevant slow cases.

```sh
python -m pytest tests/test_source_leads.py \
  tests/test_source_leads_review_fixes.py \
  tests/test_status_polling_compatibility.py \
  tests/test_frontend_api_contracts.py \
  tests/test_api_module_split.py \
  tests/test_live_resume_status.py \
  tests/test_saved_result_integrity.py
```

**Cost and elapsed time** — $0 in provider charges. Target under 0.1 s normal update processing. Report query counts, validation time, payload bytes and writer contention separately.

**Hand off** — Give prompts 21–22 compiled payloads and fixtures for pagination, revisions, ranking, partial evidence, reconnect and terminal transitions. Report actual checks, limits, failures and unmeasured items.
