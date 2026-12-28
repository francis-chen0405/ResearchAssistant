# Phase 04 · Reduce waiting and make follow-up rounds useful

Work in the existing ResearchAssistant checkout. Implement and verify **only Phase 04** in this session. Build on Phases 01–03. Improve time to the first useful result and final settlement while preserving evidence coverage, ordering, spending limits and recovery.

## How to work

Use **GPT-6 Luna High** subagents (`gpt-6-luna`, effort `high`) as much as possible. Give each helper a small, self-contained brief and exclusive file ownership. Parallelize independent work within available slots. Reuse helpers for follow-ups.

- Assign one helper the coordinator and scheduler trace, timing instrumentation and controlled-delay fixtures.
- Assign another helper the Scout batching and bounded acquisition queue. Give it the source-flow files, with a clear interface to your coordinator changes.
- Assign a third helper the Director and search revalidation path plus cancellation and replay tests. Have the helper independently check the reservation invariants after integration.

You own concurrency design, lock boundaries, deterministic results, termination policy, measurements and final integration. Verify findings against the relevant code and review every diff. If helpers are unavailable, continue directly and disclose it. Delegation applies only to this coding session. Keep the app’s model choices and budgets separate.

**Conserve usage.** Check `git status --short` first. Preserve existing edits and earlier phases. Use targeted symbol searches, short excerpts and the relevant handoff. Avoid broad scans, duplicate reads and duplicate tests. Open only the anchors needed for the current change. Use only the sections on saved runs, the proposed Quick search and rollout in `docs/proposals/v3-evidence-quality.md` if context is missing. Backend paths below are relative to `backend/src/researchassistant/`. Before frontend edits, read `frontend/AGENTS.md` and only the applicable installed Next.js guidance. Use temporary fixtures and mock transports. Keep credentials, personal history and raw research data out of the repository.

## Baseline and constraints

One Quick-sized run with a custom model cap took 587.7 seconds. It used 28 Scout calls, including 18 single-item calls. Extraction took 183 seconds summed across calls and about 145 seconds of elapsed coverage. Analysis took 84 seconds. About 116 seconds had no external request in flight. These are diagnostic observations. They do not prove that every unoccupied interval is avoidable or that Standard and Thorough will scale linearly.

## Implementation

1. Before editing the scheduler, measure a small deterministic offline workload on the current Phase 03 checkout. Reuse the production composition and disposable SQLite fixtures. Capture the effective settings and the exact same delays, responses, worker ceilings and polling schedule for the after measurement. Include a slow first page, fast later providers, several independent works, a failed capture and one linked duplicate. Keep setup time separate.
2. Trace only relevant portions of `research/v3_coordinator.py`, `research/v3_source_flow.py`, `agents/v3_group_workers.py`, `providers/run_scheduler.py` and `providers/v3_admission.py`. Instrument queue wait, active work, budget wait, provider time, local passage scoring, journal transactions and drain. Use monotonic durations. Report wall time and summed worker time separately. Investigate the largest observed gaps before adding machinery.
3. Separate serialized decisions about work ownership and budget from independent network and model work. Keep one authoritative writer and atomic reservations. Never hold a database transaction across network I/O or wait on a task submitted to a saturated executor that is waiting on you. Reuse actual scheduler ceilings and per-provider constraints. Bound pending work and memory.
4. Coalesce compatible Scout candidates across ready pages and citation leads up to the existing batch and input limits. Preserve per-item mappings, direction, request identity and independent failures. Flush promptly when the queue is small. Retain the Phase 02 collection window and late-page policy. Allow independent Scout batches and captures to overlap when capacity permits.
5. As each usable capture settles, dispatch passage selection and extraction without waiting for the last capture. Submit eligible analysis groups as they become ready. Apply backpressure when downstream capacity is full. Avoid overbooking by counting in-flight work against provisional slots and releasing failed slots for backfill. Keep stable selection and recommendation order independent of worker finish order.
6. Trigger follow-up planning on a meaningful evidence change, depletion of useful work, or a bounded opportunity to cover an unresolved gap. Recheck a queued plan against the latest evidence and appropriate held resources before dispatch. If evidence changed materially, coalesce superseded requests and request a fresh decision when warranted. Preserve the six-round maximum, no-progress guards, pause and cancellation behavior. Distinguish real budget exhaustion, stale evidence, unknown dispatch and no useful path. Avoid repeated reviews of the same state.
7. Exercise interruption at the reserve, dispatch and settle boundaries. Stop new work after cancellation, account for draining calls, retain uncertain outcomes and avoid duplicate transport on recovery. Progress must reflect simultaneous work, queued pages and optional stages. Add renderer changes only if the existing signals would mislead the user. Keep telemetry small and aggregate it outside hot locks.

## Focused verification

Run the smallest relevant test selection once, by test name or node ID. Extend existing fixtures where possible. Rerun only affected failures after fixes. No full suite, live research runs or paid requests. Reuse `tests/test_v3_frontier_driver.py`, `test_v3_late_pages.py`, `test_v3_worker_cancellation.py` or `test_v3_incremental_replay.py` as applicable.

- Use barriers or events to prove that a second capture can start while the first is blocked and an extraction can start before the last capture completes. Assert bounded peak concurrency. Avoid fragile elapsed-time assertions in CI.
- Shuffle completion order and simulate one stalled provider. Verify equivalent inputs give stable selected works, no duplicate paid calls, a responsive cancel and consistent live and recovered state.
- Run the same small before/after workload once per configuration. Report call counts, time to first admitted finding, completion and peak in-flight work. Explain coverage or spending differences. Do not extrapolate simulated delays into a live speedup.

## Handoff

Report changed files, the exact checks and outcomes, remaining risks and any decisions the next phase relies on. Include a compact before/after table and the residual bottleneck. Give Phase 05 the exact trigger for a settled evidence view and Phase 06 the reproducible timing command. Leave the changes uncommitted. Do not push, install the desktop app or start the next phase.
