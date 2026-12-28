# ResearchAssistant V3 · Six implementation prompts

These prompts turn the [evidence-quality proposal](../v3-evidence-quality.md) into six scoped coding sessions. The prompts are planning documents. Each file contains its own delegation, scope, verification and handoff instructions.

## How to run a phase

Open a fresh coding chat in this checkout for each phase, in order. Paste the full file, or use this instruction with the desired filename.

> Read `docs/proposals/v3-evidence-prompts/01-evidence-recovery.md` and execute only that phase. Build on the existing checkout, preserve earlier work and follow the prompt's delegation and usage limits. Leave changes uncommitted for review.

Keep the same checkout between phases or transfer the reviewed changes first. Give the next session the previous handoff. It should verify the prerequisite interfaces in the current code and continue from there. If a prerequisite is missing, identify it precisely and complete independent work without silently expanding scope.

| Session | Expected handoff |
| --- | --- |
| [01 · Recover valid evidence without weakening verification](01-evidence-recovery.md) | A verified extraction and admission path, unusable-source dispositions and a last-request regression. |
| [02 · Use Exa and Google Scholar in a shared shortlist](02-discovery.md) | Provider-aware queries, optional Scholar search, one ranked pool and an auditable set of candidate locations. |
| [03 · Recover readable papers and preserve study identity](03-acquisition.md) | Versioned captures with access level, stable locators, alternate-copy history and identity evidence. |
| [04 · Reduce waiting and make follow-up rounds useful](04-performance.md) | Bounded overlapping work, evidence-informed follow-ups, replay checks and comparable timing data. |
| [05 · Review findings independently and release an honest brief](05-research-quality.md) | Independent review, evidence status, quality-based recommendations and a consistent cited brief. |
| [06 · Measure V3 against V2 and external research tools](06-evaluation.md) | A reproducible comparison runner, separate diagnostic and competitor reports, and a qualified release verdict. |

## Boundaries across sessions

- Delegate routine tracing, isolated implementation, fixtures and focused verification to **GPT-6 Luna High** helpers. Use a single owner for each file. The lead decides the architecture, verifies evidence and reviews all changes.
- Preserve existing uncommitted work. The checkout used for planning already included increased Wigolo and Firecrawl request ceilings. Confirm the effective settings before changing anything related to capture.
- Use only the necessary symbols and tests. Pass short findings to the next session to avoid repeating investigations. Keep production credentials and personal research history out of fixtures.
- Maintain the append-only journal, immutable historical results, recovery and spending controls. Version changed behavior where previously saved artifacts require old semantics. Treat a confirmed dispatch with an unknown outcome as unresolved until settled.
- Distinguish the product preset from its backend depth field. Use actual source target, metadata depth, direction, model cap and provider settings in comparisons.
- Provider allocations, external benchmarks and runtime targets are proposals. The frozen V2 comparison has its own eligibility rules. Preserve failed cases and report unmeasured outcomes honestly.

## Short handoff format

1. What changed and which files own it.
2. The smallest checks run, their outcomes and any measured differences.
3. Decisions and interfaces the next phase must preserve.
4. Remaining limitations, risks and any missing external evidence.
