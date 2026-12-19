# 01 · Freeze the V2 baseline and scoring protocol

Build the reproducible offline baseline for V3 before changing any executable files. Work in the existing ResearchAssistant checkout. Complete this increment and its tests, then stop. Leave changes uncommitted.

Read the **shared instructions and checks** in `docs/proposals/v3-implementation-prompts/README.md` and §§1–2, 15–18 of `docs/proposals/ResearchAssistant-V3-Prompt-Planning.md`. Apply them to this prompt. Preserve earlier work. No live research, paid calls, changes to personal data, app replacement, public release, commit or push.

**Prerequisites** — Run first. The planning checkout was master at 674101985d4b6cc69135102074d05cdd4368d7d2. Verify the actual source and any changes since then.

**Start here** — `evaluations/cases/research_quality/PROTOCOL.md`, `evaluations/README.md`, `research/v2_orchestrator.py`, `research/pipeline_compatibility.py`, `contracts/research_policy.py`, `providers/v2_budget.py`, `storage/store_schema.py`, `frontend/features/preferences/settings.ts`.

## Work

1. Under evaluations, add a versioned, reproducible offline manifest builder, validation test and concise V3 protocol. Pin commit, relevant dirty-file hashes, source and resource fingerprints, Python/Node/toolchain and platform, dependency locks, configuration, stage allowances, prompt hashes, providers, budgets, timers, stored input hashes and replay commands. Use public synthetic inputs and existing permitted fixtures. Keep old protocols, locked cases, allowances and historical results byte-identical. Record missing binaries or observations. Never assume the installed app matches HEAD.
2. Preserve a way to rebuild or run the exact baseline independently of later changes. Capture expected outputs for a small offline correctness fixture, including deterministic order, audit, quotation offsets and release hash. Tag origins as synthetic, replay or human judgment. Missing raw receipts stay missing. No private databases, case harvesting, credential checks, benchmark comparisons or tuning now.
3. Inventory fresh versus historical identities for stages, budgets, round keys, admission uniqueness, selection, read-only access, generated API, CLI, renderer and packaging. Trace the three-call source limit, existing four-source early path, active token limit and 240-survivor capacity against production code. Resolve stale documentation by recording the live values and their owner paths in the manifest.
4. Preregister the proposed comparison in prompt 24 now. Freeze claim families and disjoint splits, direction assignment, failure handling, blind rubric, five-position traversal, paired resource conditions, spending tolerance, uncertainty method and success rules. Create a sealed input/hash interface for future held-out review. If reviewed inputs do not exist, record the missing requirement and test the interface on synthetic data. Keep the proposed 30-claim development pilot separate from acceptance.

## Acceptance cases

- Rebuild the manifest twice from identical inputs. Compare canonical identity excluding run-local timestamps and paths. Reject changed bytes, a swapped split, or a synthetic response relabeled as observed.
- Reproduce one V2 fixture offline with no external requests. Detect missing receipts and prevent a baseline rerun from overwriting a frozen observation.
- Score a small nested synthetic example with a duplicate, an empty arm, a tie and both directions. Confirm the defined order and unknown-denominator behavior.

## Verification and handoff

Run the starting tests below and all new cases. Also run the Base and Full checks in the README, including relevant slow cases.

```sh
python -m pytest tests/test_research_quality_benchmark.py \
  tests/test_research_quality_metrics_review.py \
  tests/test_research_quality_reference_replay.py \
  tests/test_observation_safety.py \
  tests/test_product_discovery_pipeline.py
```

**Cost and elapsed time** — $0 external fees. The harness adds no production work. Report actual fixture seconds. The 591.05 s historical median is context only.

**Hand off** — Give prompts 02–24 the manifest path, baseline reproduction command, protected paths and any limitations. State whether a matched build exists. Report actual checks, limits, failures and unmeasured items.
