# V3 prompt 11 · Sources So Far, final results and exports

Show admitted evidence during research and carry the same validated order through the released brief, history and exports.

Work in the existing ResearchAssistant checkout. Execute only phase 11. Complete parts 11A, 11B and 11C in order as one assignment. Carry each part’s results into the next and give one final response after all parts. Implement and verify the work, preserve earlier changes and leave it uncommitted for review.

## How to divide the work

You are powered by GPT 6.3 Astra High. Usage goes very fast. Keep doing some hands-on Astra work. But, use `gpt-6.1-terra` helpers with task-appropriate effort when suitable (usually high), preferably for a moderate amount, such as for searching in general! Retain Astra for hard reasoning.

Apply this to the coding session only. Keep ResearchAssistant’s research model settings and budgets independent. If the requested helpers are unavailable, continue the work directly and say so. Verify delegated findings against the checkout before relying on them.

## Before starting

Read the shared instructions and checks in `docs/proposals/v3-prompts-01-12/README.md` and §§2, 5–6, 11–15 of `docs/proposals/ResearchAssistant-V3-Prompt-Planning.md`. Follow the repository guidance linked there. Part numbers in this prompt belong to the 12-phase series. Short backend paths start under `backend/src/researchassistant/`.

No live research, paid calls, changes to personal data, app replacement, public release, commit or push.

## 11A · Serve ranked live evidence and progress safely

Implement the V3 read-only live source and progress APIs for research in progress, interrupted runs and history.

**Dependencies** — 03B, 07C–10B supply validated groups, ranking, durable action states and budgets. Use those producers directly.

**Start here** — `api/application_services/live_sources.py`, `api/application_services/evidence_projection.py`, `api/application_services/result_reads.py`, `api/live_progress.py`, `api/live_history.py`, `api/http_contracts.py`, `api/live_contracts.py`, `storage/source_leads.py`, `contracts/source_leads.py`, `frontend/scripts/generate_api_contracts.py`, `frontend/lib/generated/`.

### Work

1. Extend the actual live shortlist reader and retain independent All sources and audit reads. Derive exactly two V3 sections. Analyzed contains every work with at least one validated admitted finding in 08A’s order. Promising contains only active leads awaiting screening, capture, extraction or analysis with their real status. Move the same work ID atomically. If a group remains pending after admission, keep one Analyzed entry with a partial flag. Rejected, inaccessible and failed-only records belong in the trail.
2. Expose title, publisher/date when available, safe URL, assessed relationship separate from direction, direction-specific ranks, scores and five axes, recommendation flags, finding IDs, exact role-labeled quote text and locators, limitations, original provenance and study warnings. Promising gets no evidence score or recommendation. Keep rejected text outside the usable evidence list. Distinguish live evidence from released content.
3. Use one validated read-only snapshot per request, bounded pagination and detail reads with opaque revision-bound cursors, deterministic order and stable IDs. Include late groups, rank changes and status transitions in revision identity. Reject stale cursors safely and support unchanged responses. Close connections before projecting or sending. No cross-request connection caching, network work or writes.
4. Count rounds 1–6, actions, logical searches, physical attempts, screened references, unique works, captures, analyzed sources, admitted findings, quotes and confirmed study counts accurately. Report projected, committed, known spent, remaining, unknown usage and provider balances separately. Keep unassigned, pending and unavailable explicit. Preserve old DTOs and historical unknowns. Regenerate the API client and add real offline response compilation tests.

### Acceptance cases

- Page beyond seven works and across a reorder. Settle groups in reverse order, move a lead to partial then complete, demote a recommendation and return unchanged on identical state. A stale cursor must not mix revisions.
- Exercise same run ID in a different database, replacing the database, an interrupted run, known failures, deleted paths and contention. Prove no file creation, migration, provider activity, or cross-run leaks.
- Validate the projection against 08A’s order. A forged quote or checksum-valid ownership mismatch must fail safely. Compare six-round, shared-study and unknown-cost totals with saved facts.

### Focused checks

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

## 11B · Reconcile final evidence, history and exports

Implement V3 terminal reconciliation, immutable release and all supported read-only export paths.

**Dependencies** — 07C–11A provide admissions, ranking, settled actions, gap and spend records, live ordering and read-only APIs. Use the existing deterministic synthesis and release architecture.

**Start here** — `agents/v2_final_output.py`, `agents/v2_post_analysis.py`, `evidence/synthesizer.py`, `evidence/renderer.py`, `evidence/released_output.py`, `evidence/historical_render.py`, `evidence/report_presentation.py`, `evidence/brief_export.py`, `evidence/pdf_render.py`, `api/application_services/result_reads.py`, `api/live_history.py`, `runtime/cli.py`.

### Work

1. Reconcile all dispatched work, consumed authorizations, group and source dispositions, late findings, remaining material gaps and stop reasons against settled records. Keep service failure, unknown usage, partial coverage, budget exhaustion and strategic stop distinct. Apply existing release eligibility and cancellation rules. Never infer sufficiency from a search stopping or a source count. Reject premature aggregate completion.
2. Reuse 07C and 08A for every released claim, quote, order and directional recommendation. Validate exact claim/run, snapshot/hash/locations, roles and order, relationship, qualifications, evidence IDs, source and study counts. Keep ranked sources with nested findings and distinguish provisional suggestions. Publish final order, policy, release text, evidence bindings, validation and hashes atomically with terminal identity. Keep deterministic templates and approved connectives. No new model call.
3. Extend status, history, inspection, source trails, filters, result projection, CLI and Markdown, PDF and Word exports. Reproduce the immutable published order and text from one validated read-only snapshot. Verify hashes before return, close reads before layout, preserve distinct quote boundaries and meaningful page/section/cell labels. Preserve safe handling of unavailable glyphs, invalid XML and missing fields. Keep historical wording, validators, omissions and hashes identical.
4. On restart validate a committed release before restoring a missing terminal state. Never issue research for a read, a failed export or a cached result. A still-running or cancelled run can expose validated live evidence without a released brief.

### Acceptance cases

- Reconstruct a six-round mixed-direction run with a partially analyzed report, withheld number, two group outcomes, repeated study, conflicting attribution, empty direction and incomplete gap. Match final and last settled live order, scores, IDs and counts.
- Tamper with one quote role, source, relationship, rank, claim binding or hash. Prevent unsafe release and export. Test interruption immediately before and after atomic publication and replacement of an imported database.
- Verify Markdown text, PDF page breaks and exact quoted spans, DOCX content and escaping, legacy reconstruction, CLI labels, no-release and no-evidence cases. Preserve historical bytes and metadata.

### Focused checks

```sh
python -m pytest tests/test_v2_phase11_final_output.py \
  tests/test_saved_result_integrity.py \
  tests/test_historical_reads_phase3.py \
  tests/test_mvp8_exports.py \
  tests/test_pdf_exports_phase3.py \
  tests/test_docx_exports.py \
  tests/test_v2_resume_integrity.py \
  tests/test_relationship_rendering_review.py
```

**Cost and elapsed time** — $0 additional API charges. Measure reconciliation, validation and each export in seconds, separating file layout from research elapsed time.

## 11C · Update Sources So Far and final Sources

Implement the V3 evidence experience on the existing progress and result screens.

**Dependencies** — 02B and 11A–11B supply preferences, compiled APIs, immutable release and live revisions. Read frontend/AGENTS.md and relevant installed Next.js guidance before editing.

**Start here** — `frontend/features/research/live-sources.tsx`, `frontend/features/research/progress.tsx`, `frontend/features/research/phases.ts`, `frontend/features/research/use-research.ts`, `frontend/features/results/sources-tab.tsx`, `frontend/features/results/source-leads.tsx`, `frontend/features/results/quote.ts`, `frontend/features/results/summary.tsx`, `frontend/features/results/method-tab.tsx`, `frontend/lib/api.ts`, `desktop/frontend-poll-smoke.cjs`.

### Work

1. Replace the V3 seven-card shortlist in Sources So Far with exactly Analyzed and Promising. Render every admitted work once in backend order, using bounded pages or virtualization. Apply a subtle accent and a small “★ Recommended” text label to eligible top-five sources per enabled direction. Label each applicable direction on mixed works. No separate Recommended section. Promising shows actual workflow states without scores or stars. Keep All sources and the audit accessible for failures and rejections.
2. Retain stable work IDs through promotion, reranking and partial analysis. Show publisher/date where available, title, safe source links, exact locations, five source axes per direction, nested findings and their scores, relationship versus search lane, study warnings, caveats, quote roles and exact copy actions. Copy only the chosen verbatim segment, keeping discontinuities visible. Label unfinished analysis and unreleased evidence.
3. Use sequential abortable revision-aware reads at roughly two-second visible intervals. Guard by database, run, revision and mounted request ownership. Reject late or stale pages. Keep last confirmed state and same-run reconnect. Batch the latest valid update while the reader is selecting text, copying, hovering, focusing or interacting. Preserve anchor, scroll, expanded IDs and focus when applying the latest update. An open disclosure alone must not freeze progress indefinitely. Stop reads on completion, navigation or disposal.
4. Update phase names, six-round indicators, cost/unknown states, final Sources, existing Summary counts, Method, exports and filters only where needed for consistency. Consume persisted ranking. Keep historical screens, existing interruption Resume/Retry and prior-source suggestions. No continuation for completed work or broad redesign.

### Acceptance cases

- Run real renderer hooks and mocked browser flows through lead → partial → complete → promoted → demoted, including sixth place, a dual recommendation, 25+ works, no evidence, stopped research and matching final order. Confirm exact copied Unicode and no rejected quote exposure.
- Hold a selection or keyboard focus during reorder and delayed pagination. Test failure, reconnect, stale responses from another database, scroll preservation, unmount and cancellation. Assert no overlapping polls or research side effects.
- Check keyboard-only use, focus visibility, accessible status and labels, narrow and wide sizes, light/dark contrast, reduced motion and long unbroken titles. Inspect actual rendered screens.

### Focused checks

```sh
python -m pytest tests/test_frontend_api_contracts.py \
  tests/test_frontend_discovery_diagnostics.py \
  tests/test_source_leads.py \
  tests/test_result_display_projection.py \
  tests/test_report_presentation.py \
  tests/test_live_resume_status.py
```

**Cost and elapsed time** — $0 provider fees. Target under 0.1 s processing per ordinary update, with about two seconds of batching before network or interaction holds. Measure latency and poll count.

## Verify the complete phase

Run the focused tests above, new regressions and all relevant slow cases. Run the **Base, Full, UI and Package** checks from the shared README against the combined changes. Recheck affected paths after fixes. Report actual results, failures, skipped checks, limits and anything unmeasured.

## Final response

Start with **What changed for V3**. Explain in plain English what you actually built or fixed, how it worked before, and what changes now. Give one concrete example from this prompt’s checks. Say whether users can see the change today or whether a later prompt still needs to connect it. If the work only prepared tests or a baseline, say what that enables and what stayed unchanged.

Describe one source moving from Promising to Analyzed and how its final rank, copied quote and exported text were checked.

Include these details in the same response.

- **Implementation and compatibility** — Name the important files or components, what each does, the key decision you made and which existing behavior you preserved.
- **Verification** — Give the exact commands and outcomes, including failures, skips, unrun checks and reasons. Distinguish mocked tests, packaged behavior, installed behavior and live research.
- **Cost and time** — Separate measured values from estimates. Include model and provider costs in USD, elapsed seconds and relevant RAM or disk changes. Say what remains unknown.
- **Remaining work** — Identify limitations, assumptions, unresolved blockers and what the next prompt can safely rely on. Mention any unfinished part of this prompt explicitly. Do not claim a gain you did not verify.

### Phase-specific results to include

- **11A** — For 11B–11C, provide compiled payloads and fixtures for pagination, revisions, ranking, partial evidence, reconnect and terminal transitions.
- **11B** — For 11C–12B, provide the release identity, cross-format parity fixture, terminal-state map and any layout limitations.
- **11C** — For 12A, provide the tested UI flows, known browser limitations and exact parity results for live, terminal and historical reads.
