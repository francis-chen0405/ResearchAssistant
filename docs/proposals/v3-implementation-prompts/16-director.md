# 16 · Replace fresh Gap Analysis with the Research Director

Implement the asynchronous Research Director and local strategy scheduler for the V3 path. Work in the existing ResearchAssistant checkout. Complete this increment and its tests, then stop. Leave changes uncommitted.

Read the **shared instructions and checks** in `docs/proposals/v3-implementation-prompts/README.md` and §§2–3, 6–7, 12, 14–15 of `docs/proposals/ResearchAssistant-V3-Prompt-Planning.md`. Apply them to this prompt. Preserve earlier work. No live research, paid calls, changes to personal data, app replacement, public release, commit or push.

**Prerequisites** — 02, 04–06 and 13–15 supply the stage route, actions, budget decisions and settled source observations. Implement the decision owner before wiring all round execution in 17.

**Start here** — `research/v2_orchestrator.py`, `agents/v2_gap_analysis.py`, `agents/v2_stage_checkpoint.py`, `agents/evidence_checkpoint.py`, `agents/followup_context.py`, `agents/pending_source_priority.py`, `agents/adaptive_handoffs.py`, `providers/run_scheduler.py`, `contracts/research_coverage.py`.

## Work

1. Replace the fresh Gap Analysis role. Keep prior decoding and the separate Search Agent. Add a versioned Director prompt and strict output for evidence sufficiency, gap priorities, missing comparisons/measurement/scope, strategy, new-round intent, bounded extensions and stopping reasons. AI may prioritize eligible work with a recorded justification. Rules alone own counters, execution syntax, deduplication, limits, permissions and dispatch.
2. Maintain one durable run state and build a compact frozen view, targeting 4,000–8,000 total input tokens. Include exact claim, enabled lanes, stable gap/source/finding IDs, strongest and new evidence, limitations, failed attempts, prior decisions/outcomes, material leads, omitted counts, pending work and budget. Separate leads from assessed evidence. No summarization call. Expand only for a recorded need within caps.
3. Trigger after five distinct assessed sources, then eight more with material change. Count a source once when eligible analysis settles, never per group or finding. Also evaluate fewer than three promising sources with productive options, unresolved strategic ambiguity, or a transition lacking a valid decision. Allow the initial four-source early set to progress without a fifth. Do not fire on an empty startup queue. Debounce routine reviews by at least 20 seconds. Coalesce to one in flight and one pending flag. Recheck the latest state after settlement. On restart, reconstruct the last invocation from the durable journal, honor the remaining cooldown conservatively and never compare process-local monotonic timestamps across restarts. Give Planner and Director next-slot priority without preemption.
4. Gate actions first, then score normalized factors for exact relevance 30%, gap importance 25%, expected usefulness 20%, credibility 15%, cost/time efficiency 10%. Map 1–5 to (x−1)/4 and existing 0–100 to x/100. Proposed efficiency averages inverse bounded resource fractions for incremental cost and time. Renormalize missing signals with explicit flags. Tie by higher relevance, lower verified cost then stable action ID. Preserve existing source-queue constraints.
5. Journal review version, input, intent, outcome and invalidation. Recheck action authority against current gaps, budget and duplicates. Keep independent work moving through delays. Reuse durable outcomes on restart. Unknown intent cannot be resent. No implicit round after invalid or unaffordable review.

## Acceptance cases

- Fake clock cases cover early four, five, thirteen, unchanged evidence, depletion, ambiguity, routine cooldown at 19/20 s and 20 settlements during one slow call. Assert at most one meaningful follow-up and no idle spin.
- Resolve the gap, disable the eligible action or exhaust funds while waiting. Prove no stale dispatch. Restart at intent and outcome boundaries and cancel with occupied slots.
- Verify normalized scores, ties and reasoned priority override. Count eight findings from one report once. Confirm no parallel Gap or hidden strategy call.

## Verification and handoff

Run the starting tests below and all new cases. Also run the Base, Full and Package checks in the README, including relevant slow cases.

```sh
python -m pytest tests/test_v2_phase6_gap_analysis.py \
  tests/test_bounded_stage_checkpoint_resume.py \
  tests/test_run_scheduler.py \
  tests/test_capture_overlap.py \
  tests/test_followup_context.py \
  tests/test_pending_source_priority.py
```

**Cost and elapsed time** — $0 local scheduling. The predecessor’s median was $0.00442 and 37.8 s. Use 30–50 s only as a rough per-call guide. Separate replacement from additional calls and measure time hidden by overlap.

**Hand off** — Give prompts 17–19 typed authorizations, trigger reasons and stale-action rejection tests. Record review counts, queue delay and token sizes. Report actual checks, limits, failures and unmeasured items.
