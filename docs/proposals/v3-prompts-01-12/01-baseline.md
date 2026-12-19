# V3 prompt 01 · Freeze the V2 baseline and evaluation rules

Preserve a reproducible V2 reference before changing the software. Freeze how V3 will be judged, leaving comparisons until phase 12.

Work in the existing ResearchAssistant checkout. Execute only phase 01. Complete part 01A and its checks as one assignment. Implement and verify the work, preserve earlier changes and leave it uncommitted for review.

## How to divide the work

You are powered by GPT 6.3 Astra High. Usage goes very fast. Keep doing some hands-on Astra work. But, use `gpt-6.1-terra` helpers with task-appropriate effort when suitable (usually high), preferably for a moderate amount, such as for searching in general! Retain Astra for hard reasoning.

Apply this to the coding session only. Keep ResearchAssistant’s research model settings and budgets independent. If the requested helpers are unavailable, continue the work directly and say so. Verify delegated findings against the checkout before relying on them.

## Before starting

Read the shared instructions and checks in `docs/proposals/v3-prompts-01-12/README.md` and §§1–2, 15–18 of `docs/proposals/ResearchAssistant-V3-Prompt-Planning.md`. Follow the repository guidance linked there. Part numbers in this prompt belong to the 12-phase series. Short backend paths start under `backend/src/researchassistant/`.

No live research, paid calls, changes to personal data, app replacement, public release, commit or push.

## 01A · Implementation

Build the reproducible offline baseline for V3 before changing any executable files.

**Dependencies** — Run first. The planning checkout was master at 674101985d4b6cc69135102074d05cdd4368d7d2. Verify the actual source and any changes since then.

**Start here** — `evaluations/cases/research_quality/PROTOCOL.md`, `evaluations/README.md`, `research/v2_orchestrator.py`, `research/pipeline_compatibility.py`, `contracts/research_policy.py`, `providers/v2_budget.py`, `storage/store_schema.py`, `frontend/features/preferences/settings.ts`.

### Work

1. Under evaluations, add a versioned, reproducible offline manifest builder, validation test and concise V3 protocol. Pin commit, relevant dirty-file hashes, source and resource fingerprints, Python/Node/toolchain and platform, dependency locks, configuration, stage allowances, prompt hashes, providers, budgets, timers, stored input hashes and replay commands. Use public synthetic inputs and existing permitted fixtures. Keep old protocols, locked cases, allowances and historical results byte-identical. Record missing binaries or observations. Never assume the installed app matches HEAD.
2. Preserve a way to rebuild or run the exact baseline independently of later changes. Capture expected outputs for a small offline correctness fixture, including deterministic order, audit, quotation offsets and release hash. Tag origins as synthetic, replay or human judgment. Missing raw receipts stay missing. No private databases, case harvesting, credential checks, benchmark comparisons or tuning now.
3. Inventory fresh versus historical identities for stages, budgets, round keys, admission uniqueness, selection, read-only access, generated API, CLI, renderer and packaging. Trace the three-call source limit, existing four-source early path, active token limit and 240-survivor capacity against production code. Resolve stale documentation by recording the live values and their owner paths in the manifest.
4. Preregister the proposed comparison in part 12B now. Read its evaluation requirements without running that part yet. Freeze claim families and disjoint splits, direction assignment, failure handling, blind rubric, five-position traversal, paired resource conditions, spending tolerance, uncertainty method and success rules. Create a sealed input/hash interface for future held-out review. If reviewed inputs do not exist, record the missing requirement and test the interface on synthetic data. Keep the proposed 30-claim development pilot separate from acceptance.

### Acceptance cases

- Rebuild the manifest twice from identical inputs. Compare canonical identity excluding run-local timestamps and paths. Reject changed bytes, a swapped split, or a synthetic response relabeled as observed.
- Reproduce one V2 fixture offline with no external requests. Detect missing receipts and prevent a baseline rerun from overwriting a frozen observation.
- Score a small nested synthetic example with a duplicate, an empty arm, a tie and both directions. Confirm the defined order and unknown-denominator behavior.

### Focused checks

```sh
python -m pytest tests/test_research_quality_benchmark.py \
  tests/test_research_quality_metrics_review.py \
  tests/test_research_quality_reference_replay.py \
  tests/test_observation_safety.py \
  tests/test_product_discovery_pipeline.py
```

**Cost and elapsed time** — $0 external fees. The harness adds no production work. Report actual fixture seconds. The 591.05 s historical median is context only.

## Verify the complete phase

Run the focused tests above, new regressions and all relevant slow cases. Run the **Base and Full** checks from the shared README against the combined changes. Recheck affected paths after fixes. Report actual results, failures, skipped checks, limits and anything unmeasured.

## Final response

Start with **What changed for V3**. Explain in plain English what you actually built or fixed, how it worked before, and what changes now. Give one concrete example from this prompt’s checks. Say whether users can see the change today or whether a later prompt still needs to connect it. If the work only prepared tests or a baseline, say what that enables and what stayed unchanged.

Show which inputs were frozen, how they can be replayed, and which future comparisons still need data.

Include these details in the same response.

- **Implementation and compatibility** — Name the important files or components, what each does, the key decision you made and which existing behavior you preserved.
- **Verification** — Give the exact commands and outcomes, including failures, skips, unrun checks and reasons. Distinguish mocked tests, packaged behavior, installed behavior and live research.
- **Cost and time** — Separate measured values from estimates. Include model and provider costs in USD, elapsed seconds and relevant RAM or disk changes. Say what remains unknown.
- **Remaining work** — Identify limitations, assumptions, unresolved blockers and what the next prompt can safely rely on. Mention any unfinished part of this prompt explicitly. Do not claim a gain you did not verify.

### Phase-specific results to include

- **01A** — For 02A–12B, provide the manifest path, baseline reproduction command, protected paths and any limitations. State whether a matched build exists.
