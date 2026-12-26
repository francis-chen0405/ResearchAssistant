# V3 stabilization prompts

Use each linked file as a standalone coding assignment in the same checkout. Run the storage phases in order and retain their measurement outputs. Dependency work is independent. Finish with the progress screen and consolidated acceptance summary.

| Phase | Assignment | Suggested commit scope |
| --- | --- | --- |
| 01 | [Measure database scaling](01-benchmarks.md) | Offline benchmark and count regressions |
| 02 | [Validate active databases efficiently](02-validation.md) | Validation lifecycle and integrity tests |
| 03 | [Apply journal changes incrementally](03-replay.md) | Separate transactional replay and live read changes |
| 04 | [Verify retrieval dependencies](04-dependencies.md) | Compatibility checks and any justified upgrade |
| 05 | [Simplify progress](05-progress.md) | Progress presentation and renderer tests |

Treat unresolved storage correctness failures as release blockers. The 1 GB overhead threshold is a proposed engineering target. The original matched performance and resource targets require separate evidence. Keep the existing price catalog unchanged. Each prompt leaves changes uncommitted for review.

## Coding sessions

Select the lead when starting each prompt. Helper assignments apply only to implementation.

| Phase | Lead | Helpers |
| --- | --- | --- |
| 01 | GPT-6.1 Terra High | `gpt-6-luna` High or XHigh |
| 02 | GPT-6.3 Astra Light | `gpt-6.1-terra` Medium |
| 03 | GPT-6.3 Astra Medium | `gpt-6.1-terra` High |
| 04 | GPT-6.1 Terra High | `gpt-6-luna` High or XHigh |
| 05 | GPT-6.3 Astra Light | `gpt-6.1-terra` Medium |

Preserve the existing coverage jobs and timeout settings. The Python 3.12 job allows 60 minutes and 3.11 allows 45. These are CI limits only. Run extended performance measurements separately.
