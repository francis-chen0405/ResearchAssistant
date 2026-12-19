# 23 · Review, integrate and verify the desktop build

Perform the combined V3 review, repair integration defects and activate compatible fresh execution for the product. Work in the existing ResearchAssistant checkout. Complete this increment and its tests, then stop. Leave changes uncommitted.

Read the **shared instructions and checks** in `docs/proposals/v3-implementation-prompts/README.md` and §§1–2, 12–17 of `docs/proposals/ResearchAssistant-V3-Prompt-Planning.md`. Apply them to this prompt. Preserve earlier work. No live research, paid calls, changes to personal data, app replacement, public release, commit or push.

**Prerequisites** — 01–22 must be integrated in the working tree. Verify prerequisites against the code and tests. Close missing in-scope integration before activating V3. Preserve independent user edits.

**Start here** — `research/v2_orchestrator.py`, `research/pipeline_compatibility.py`, `providers/v2_factory.py`, `api/live_service.py`, `api/live_lifecycle.py`, `runtime/cli.py`, `frontend/app/page.tsx`, `desktop/build.py`, `desktop/main.cjs`, `desktop/README.md`, `scripts/verify_distribution.py`, `tests/README.md`.

## Work

1. Trace a real offline production composition with injected model, search and acquisition doubles from Settings and CLI through final release and export. Audit every V3 feature against §§1–15. Review the entire change set, including new untracked files. Fix root causes and add regressions. Check no obsolete V2 gating, hidden model calls, unsupported route, direct client transport, duplicate authority, automatic subscription or removed feature survives in fresh behavior.
2. Exercise mixed outcomes across providers, early assessment and all-fit skip, selective capture, hybrid retrieval, two analysis groups, partial failure, publication identity, citations and a trace converging on the same work, Director overlap, six rounds, budgets, final ordering, progress and historical reconstruction. Verify at most ten shared model transports, six capture transports, one browser and the existing independent growth/backpressure policies. Inject overload, deadlines, contention, cancellation, unknown starts, process interruption, exact restart and incompatible inputs.
3. When required writers, readers, resources and tests agree, route ordinary fresh desktop/API/CLI research to the integrated policy together. Keep the historical data path intact. Remove temporary development wiring without creating a user-facing switch. If a required resource or safety gate fails, leave incomplete activation isolated, repair what is possible and name the blocker. Unsupported optional capabilities stay visibly unavailable.
4. Run full checks before and after consequential fixes. Run the Base, Full, UI and Package gates again on the final default entry points. Verify wheel, editable and local frozen distributions, including all prompt bytes, manifests, models, tokenizer, runtime, PDF libraries, font, TLS and licenses. Stage in disposable locations. Test offline launch, parser and embedding smoke, fallback, shutdown and child cleanup away from development dependencies. Keep installed app, real data, credentials and existing user artifacts untouched. Verify native platforms only where available.
5. Reconcile current architecture, decisions, status, model settings, invariants and test map with implemented behavior. Separate source, local package, OS verification, signed release and human acceptance. Do not run comparative benchmarks until implementation is complete.

## Acceptance cases

- Simulate interruption before/after paid intent, group settlement, migration and release. Confirm exact costs, counts, no live calls, no lost reservations and no release after cancellation.
- Compare an old immutable export before/after V3 reads. Assert historical executable mismatches reject resume, and compatible fresh interruptions do resume.
- Validate offline API/CLI/browser entry points actually select the intended policy and use packaged assets with external networking disabled. Remove one required resource in a disposable copy and verify a clear failure.

## Verification and handoff

Run the starting tests below and all new cases. Also run the Base, Full, UI and Package checks in the README, including relevant slow cases.

```sh
python -m pytest tests/test_pipeline_selection.py \
  tests/test_product_discovery_pipeline.py \
  tests/test_v2_phase12_production.py \
  tests/test_v2_resume_integrity.py \
  tests/test_saved_result_integrity.py \
  tests/test_distribution_resources.py \
  tests/test_desktop_shutdown.py \
  tests/test_api_shutdown_owner.py
```

**Cost and elapsed time** — $0 paid research. Report actual suite, build and smoke durations, staging footprint and unresolved platform checks. Mock timings cannot establish real throughput.

**Hand off** — Give prompt 24 the checked source and build fingerprints, reproduction commands, measured smoke results and open blockers. Do not install, publish, commit or push. Report actual checks, limits, failures and unmeasured items.
