# Phase 04 scheduling verification

## Offline comparison

The same production composition ran against mocked HTTP transports and a temporary database. The baseline used the pre-Phase 04 backend package snapshot, including the uncommitted Phase 01–03 work. The after run used the updated checkout. These are single measured runs and may vary with CPU load.

| Metric | Before | After |
| --- | ---: | ---: |
| Elapsed through settlement | 3.392 s | 3.025 s |
| First admitted finding | 2.940 s | 1.959 s |
| Scout calls | 2 | 2 |
| Capture attempts | 5 | 5 |
| Extraction calls | 4 | 4 |
| Analysis calls | 4 | 4 |
| Peak concurrent mock provider requests | 3 | 2 |
| Admitted findings | 4 | 4 |

| Summed time across workers | Before | After |
| --- | ---: | ---: |
| Executor queue wait | 0.020 s | 0.022 s |
| Model and service slot waits | 0.189 s | 0.094 s |
| Active mock provider calls | 0.953 s | 0.941 s |
| Local retrieval | 0.855 s | 1.113 s |
| Journal transactions | 0.820 s | 0.890 s |
| Executor work, including nested work | 5.706 s | 7.991 s |

Elapsed time fell about 11% and first admission about 33% in this fixture. Both runs used 13 model calls, one search page, one OpenAlex lookup and five captures, including one failed capture. Both released four findings. The fixture's reference points to an already discovered work and does not cause a separate linked capture. The simulated delays and local CPU costs do not establish a live speedup. Peak concurrency and timings can vary between runs.

Run the current workload with `PYTHONPATH=backend/src .venv/bin/python scripts/benchmark_v3_timing.py`. The baseline command used `PYTHONPATH=/tmp/ra-phase04-baseline .venv/bin/python scripts/benchmark_v3_timing.py` while the pre-change package snapshot was available. The full measurements are in the adjacent before and after JSON files. Summed spans overlap and cannot be added to obtain elapsed time.

## Scheduling and safeguards

- Scout batches use bounded workers and retain successful siblings. The first batch converts the protected minimum before other batches compete for budget. First-attempt reservations follow frontier order.
- The source coordinator claims work and reserves downstream capacity before submitting captures. It counts unpublished captures against source slots, releases failed slots and backfills where possible.
- Captures use the existing academic and fallback routes and their provider limits. A bounded buffer preserves frontier publication order while later transports can complete.
- A single rolling analysis dispatcher accepts durable assignments as they arrive. Extraction and analysis share the existing scheduler and budget owner. No database transaction spans a transport.
- Director reviews can observe newly admitted evidence while work runs. Queued reviews reject changed material or closed briefing gaps before transport. Follow-up planning waits for pending work to drain and revalidates authorization.
- Cancellation closes admission while dispatched requests settle. Journal ownership, immutable snapshots and unknown-outcome handling remain authoritative on replay.
- The live view shows concurrent activities and transient capacity waits when the run is owned by this process. Historical views remain journal based.

## Files

Backend

- `agents/v3_director.py`, `agents/v3_discovery.py`, `agents/v3_group_workers.py`
- `api/live_contracts.py`, `api/live_progress.py`
- `providers/run_scheduler.py`, `providers/v3_admission.py`
- `research/v2_orchestrator.py`, `research/v3_coordinator.py`, `research/v3_source_flow.py`

Frontend

- `features/research/progress.tsx`, `features/research/timeline.tsx`
- `lib/api.ts`, `lib/generated/api-contracts.ts`

Verification

- `scripts/benchmark_v3_timing.py`
- `tests/test_v3_source_flow.py`, `tests/test_v3_director_timing.py`, `tests/test_v3_concurrent_pipeline.py`, `tests/test_v3_concurrent_scout_batches.py`, `tests/test_v3_capacity_wait_view.py`
- `docs/benchmarks/v3-phase04-offline-before.json`, `docs/benchmarks/v3-phase04-offline-after.json`, this report

## Focused checks

- Source flow, Scout and concurrent Scout regressions passed, including synchronized overlap, reversed completion, failed siblings and replay.
- Coordinator, Director timing, concurrent admission and live capacity checks passed.
- Frontier, late-page, cancellation, incremental replay, discovery collection and academic budget checks passed.
- Ruff, `git diff --check`, generated API contract verification and TypeScript checking passed.

## Remaining limits and Phase 05

Global frontier selection waits for the bounded Scout results to preserve selection quality. Capture publication follows frontier order, so a slow earlier capture can delay publication of later results. Local retrieval and journal work remain substantial in this fixture. The benchmark does not exercise a distinct linked-source capture or a live provider.

Preserve the journal's single ownership, atomic budget checks, immutable snapshots, source-slot accounting, deterministic result order and cancellation semantics in Phase 05. Keep historical progress available when no live scheduler exists.
