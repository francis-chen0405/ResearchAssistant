# 22 · Update Sources So Far and final Sources

Implement the V3 evidence experience on the existing progress and result screens. Work in the existing ResearchAssistant checkout. Complete this increment and its tests, then stop. Leave changes uncommitted.

Read the **shared instructions and checks** in `docs/proposals/v3-implementation-prompts/README.md` and §§5–6, 11–15 of `docs/proposals/ResearchAssistant-V3-Prompt-Planning.md`. Apply them to this prompt. Preserve earlier work. No live research, paid calls, changes to personal data, app replacement, public release, commit or push.

**Prerequisites** — 03 and 20–21 supply preferences, compiled APIs, immutable release and live revisions. Read frontend/AGENTS.md and relevant installed Next.js guidance before editing.

**Start here** — `frontend/features/research/live-sources.tsx`, `frontend/features/research/progress.tsx`, `frontend/features/research/phases.ts`, `frontend/features/research/use-research.ts`, `frontend/features/results/sources-tab.tsx`, `frontend/features/results/source-leads.tsx`, `frontend/features/results/quote.ts`, `frontend/features/results/summary.tsx`, `frontend/features/results/method-tab.tsx`, `frontend/lib/api.ts`, `desktop/frontend-poll-smoke.cjs`.

## Work

1. Replace the V3 seven-card shortlist in Sources So Far with exactly Analyzed and Promising. Render every admitted work once in backend order, using bounded pages or virtualization. Apply a subtle accent and a small “★ Recommended” text label to eligible top-five sources per enabled direction. Label each applicable direction on mixed works. No separate Recommended section. Promising shows actual workflow states without scores or stars. Keep All sources and the audit accessible for failures and rejections.
2. Retain stable work IDs through promotion, reranking and partial analysis. Show publisher/date where available, title, safe source links, exact locations, five source axes per direction, nested findings and their scores, relationship versus search lane, study warnings, caveats, quote roles and exact copy actions. Copy only the chosen verbatim segment, keeping discontinuities visible. Label unfinished analysis and unreleased evidence.
3. Use sequential abortable revision-aware reads at roughly two-second visible intervals. Guard by database, run, revision and mounted request ownership. Reject late or stale pages. Keep last confirmed state and same-run reconnect. Batch the latest valid update while the reader is selecting text, copying, hovering, focusing or interacting. Preserve anchor, scroll, expanded IDs and focus when applying the latest update. An open disclosure alone must not freeze progress indefinitely. Stop reads on completion, navigation or disposal.
4. Update phase names, six-round indicators, cost/unknown states, final Sources, existing Summary counts, Method, exports and filters only where needed for consistency. Consume persisted ranking. Keep historical screens, existing interruption Resume/Retry and prior-source suggestions. No continuation for completed work or broad redesign.

## Acceptance cases

- Run real renderer hooks and mocked browser flows through lead → partial → complete → promoted → demoted, including sixth place, a dual recommendation, 25+ works, no evidence, stopped research and matching final order. Confirm exact copied Unicode and no rejected quote exposure.
- Hold a selection or keyboard focus during reorder and delayed pagination. Test failure, reconnect, stale responses from another database, scroll preservation, unmount and cancellation. Assert no overlapping polls or research side effects.
- Check keyboard-only use, focus visibility, accessible status and labels, narrow and wide sizes, light/dark contrast, reduced motion and long unbroken titles. Inspect actual rendered screens.

## Verification and handoff

Run the starting tests below and all new cases. Also run the Base, Full and UI checks in the README, including relevant slow cases.

```sh
python -m pytest tests/test_frontend_api_contracts.py \
  tests/test_frontend_discovery_diagnostics.py \
  tests/test_source_leads.py \
  tests/test_result_display_projection.py \
  tests/test_report_presentation.py \
  tests/test_live_resume_status.py
```

**Cost and elapsed time** — $0 provider fees. Target under 0.1 s processing per ordinary update, with about two seconds of batching before network or interaction holds. Measure latency and poll count.

**Hand off** — Give prompt 23 the tested UI flows, known browser limitations and exact parity results for live, terminal and historical reads. Report actual checks, limits, failures and unmeasured items.
