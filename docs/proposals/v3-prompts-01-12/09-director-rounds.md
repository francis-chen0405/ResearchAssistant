# V3 prompt 09 · Research Director and up to six search rounds

Replace fresh Gap Analysis with one asynchronous Director and integrate bounded search, recovery and evidence-based stopping.

Work in the existing ResearchAssistant checkout. Execute only phase 09. Complete parts 09A and 09B in order as one assignment. Carry each part’s results into the next and give one final response after all parts. Implement and verify the work, preserve earlier changes and leave it uncommitted for review.

## How to divide the work

You are powered by GPT 6.3 Astra High. Usage goes very fast. Keep doing some hands-on Astra work. But, use `gpt-6.1-terra` helpers with task-appropriate effort when suitable (usually high), preferably for a moderate amount, such as for searching in general! Retain Astra for hard reasoning.

Apply this to the coding session only. Keep ResearchAssistant’s research model settings and budgets independent. If the requested helpers are unavailable, continue the work directly and say so. Verify delegated findings against the checkout before relying on them.

## Before starting

Read the shared instructions and checks in `docs/proposals/v3-prompts-01-12/README.md` and §§2–3, 6–8, 12, 14–15 of `docs/proposals/ResearchAssistant-V3-Prompt-Planning.md`. Follow the repository guidance linked there. Part numbers in this prompt belong to the 12-phase series. Short backend paths start under `backend/src/researchassistant/`.

No live research, paid calls, changes to personal data, app replacement, public release, commit or push.

## 09A · Replace fresh Gap Analysis with the Research Director

Implement the asynchronous Research Director and local strategy scheduler for the V3 path.

**Dependencies** — 02A, 03A–04A and 07B–08A supply the stage route, actions, budget decisions and settled source observations. Implement the decision owner before wiring all round execution in 09B.

**Start here** — `research/v2_orchestrator.py`, `agents/v2_gap_analysis.py`, `agents/v2_stage_checkpoint.py`, `agents/evidence_checkpoint.py`, `agents/followup_context.py`, `agents/pending_source_priority.py`, `agents/adaptive_handoffs.py`, `providers/run_scheduler.py`, `contracts/research_coverage.py`.

### Work

1. Replace the fresh Gap Analysis role. Keep prior decoding and the separate Search Agent. Add a versioned Director prompt and strict output for evidence sufficiency, gap priorities, missing comparisons/measurement/scope, strategy, new-round intent, bounded extensions and stopping reasons. AI may prioritize eligible work with a recorded justification. Rules alone own counters, execution syntax, deduplication, limits, permissions and dispatch.
2. Maintain one durable run state and build a compact frozen view, targeting 4,000–8,000 total input tokens. Include exact claim, enabled lanes, stable gap/source/finding IDs, strongest and new evidence, limitations, failed attempts, prior decisions/outcomes, material leads, omitted counts, pending work and budget. Separate leads from assessed evidence. No summarization call. Expand only for a recorded need within caps.
3. Trigger after five distinct assessed sources, then eight more with material change. Count a source once when eligible analysis settles, never per group or finding. Also evaluate fewer than three promising sources with productive options, unresolved strategic ambiguity, or a transition lacking a valid decision. Allow the initial four-source early set to progress without a fifth. Do not fire on an empty startup queue. Debounce routine reviews by at least 20 seconds. Coalesce to one in flight and one pending flag. Recheck the latest state after settlement. On restart, reconstruct the last invocation from the durable journal, honor the remaining cooldown conservatively and never compare process-local monotonic timestamps across restarts. Give Planner and Director next-slot priority without preemption.
4. Gate actions first, then score normalized factors for exact relevance 30%, gap importance 25%, expected usefulness 20%, credibility 15%, cost/time efficiency 10%. Map 1–5 to (x−1)/4 and existing 0–100 to x/100. Proposed efficiency averages inverse bounded resource fractions for incremental cost and time. Renormalize missing signals with explicit flags. Tie by higher relevance, lower verified cost then stable action ID. Preserve existing source-queue constraints.
5. Journal review version, input, intent, outcome and invalidation. Recheck action authority against current gaps, budget and duplicates. Keep independent work moving through delays. Reuse durable outcomes on restart. Unknown intent cannot be resent. No implicit round after invalid or unaffordable review.

### Acceptance cases

- Fake clock cases cover early four, five, thirteen, unchanged evidence, depletion, ambiguity, routine cooldown at 19/20 s and 20 settlements during one slow call. Assert at most one meaningful follow-up and no idle spin.
- Resolve the gap, disable the eligible action or exhaust funds while waiting. Prove no stale dispatch. Restart at intent and outcome boundaries and cancel with occupied slots.
- Verify normalized scores, ties and reasoned priority override. Count eight findings from one report once. Confirm no parallel Gap or hidden strategy call.

### Focused checks

```sh
python -m pytest tests/test_v2_phase6_gap_analysis.py \
  tests/test_bounded_stage_checkpoint_resume.py \
  tests/test_run_scheduler.py \
  tests/test_capture_overlap.py \
  tests/test_followup_context.py \
  tests/test_pending_source_priority.py
```

**Cost and elapsed time** — $0 local scheduling. The predecessor’s median was $0.00442 and 37.8 s. Use 30–50 s only as a rough per-call guide. Separate replacement from additional calls and measure time hidden by overlap.

## 09B · Coordinate up to six rounds and bounded recovery

Integrate Director decisions, overlapping discovery, recovery and evidence-driven stopping in the existing run owner.

**Dependencies** — 04A–09A provide authorized physical work, ranked outcomes and Director decisions. Implement the action interface consumed by 10A–10B.

**Start here** — `research/v2_orchestrator.py`, `agents/v2_initial_planner.py`, `agents/v2_adaptive_search.py`, `agents/adaptive_planning.py`, `agents/adaptive_execution.py`, `agents/followup_context.py`, `agents/post_analysis_round.py`, `agents/round_four_authorization.py`, `agents/v2_round_four.py`, `agents/capture_overlap.py`, `agents/v2_source_selection.py`, `research/query_execution.py`.

### Work

1. Reuse Initial Planner generation for Round 1. Avoid a second paid planning call. Require a current Director decision for each new search round 2–6, including broad and targeted web fallback. Generalize existing adaptive execution in one typed transition path. Preserve prior Round 3/4 contracts and Governor gates for V2. The application validates permissions, compiled syntax, novelty, lanes, quotas and cost. No free-standing Round 5/6 copies.
2. Send Search Agent the exact claim, prioritized gaps and bounded saved observations. Distinguish missing discovery, blocked access, missing measurement/comparison/population/method and explicitly conflicting assessments. Failed requests never prove absence. Keep the original frozen planning input and recorded budgets for replay, with current balances for new sends. Keep conditional late-round work focused. Proposed default for rounds 4–6 is at most two eligible lanes and two queries per lane per enabled direction within tighter limits.
3. Let independent actions overlap. Do not wait for unrelated Scout, captures or groups. Protect unresolved higher-priority slots, give sources beyond the early allowance a route through ordinary selection, preserve all-fit skip and rolling refill, and reconcile late evidence before pursuing a now-closed gap. Reuse compatible early assessments once. Recover at most two known permitted alternative locations after the initial attempt per work. Preserve every snapshot and bind any fuller replacement before starting new work. Recovery, citation or direct trace never advances the round.
4. Freeze each round’s starting evidence, action ownership and settlement frontier. A late result counts once toward its owning round. Proposed meaningful improvement is a distinct admitted result with fit ≥3 and quality ≥3, an explicitly narrowed material gap, a ≥0.25 rise in best directional score, or a new substantiated material qualification. Never count duplicates, raw hits or leads. Settle relevant work before declaring consecutive misses. Stop opening work after two consecutive settled misses, no actionable affordable path or justified strategic stop. Sufficiency alone cannot suppress a valuable lead. Six is the absolute search-round limit. Drain eligible committed work, honoring cancellation and unknown-outcome stops.
5. Checkpoint decisions, consumed authorizations, progress and terminal reasons atomically. Separate budget, access, failure, unknown, cancellation, diminished returns and strategy. Reconcile final gaps after pending evidence settles without a new model pass.

### Acceptance cases

- Run early-four/depleted and five-source paths, a six-round improving fixture, two dry rounds, a delayed result reversing a dry round, a stale decision and a no-capacity search. Never issue round seven or a second first-round planner.
- Restore before and after transition, paid intent, page, recovery and late admission. No duplicated work, recovery quota reset or unknown resend. Verify two alternative locations maximum, unchanged ordinary caps and one browser.
- Compare enabled and disabled directions, honest stop codes and saved ownership when later rounds settle first.

### Focused checks

```sh
python -m pytest tests/test_v2_phase3_initial_planner.py \
  tests/test_v2_phase7_adaptive_search.py \
  tests/test_v2_phase14_round_four.py \
  tests/test_v2_post_analysis.py \
  tests/test_followup_context.py \
  tests/test_capture_overlap.py \
  tests/test_v2_checkpoint_resume.py \
  tests/test_four_round_survivor_capacity.py
```

**Cost and elapsed time** — An additional Search Agent call historically cost about $0.00222 and 28.9 s, plus discovery and downstream work. Readable capture median was 3.9 s. Two recovery attempts can incur lookup and capture charges. Measure overlap.

## Verify the complete phase

Run the focused tests above, new regressions and all relevant slow cases. Run the **Base, Full and Package** checks from the shared README against the combined changes. Recheck affected paths after fixes. Report actual results, failures, skipped checks, limits and anything unmeasured.

## Final response

Start with **What changed for V3**. Explain in plain English what you actually built or fixed, how it worked before, and what changes now. Give one concrete example from this prompt’s checks. Say whether users can see the change today or whether a later prompt still needs to connect it. If the work only prepared tests or a baseline, say what that enables and what stayed unchanged.

Describe one decision to continue or stop, including the early four-source case and the behavior of work already in flight.

Include these details in the same response.

- **Implementation and compatibility** — Name the important files or components, what each does, the key decision you made and which existing behavior you preserved.
- **Verification** — Give the exact commands and outcomes, including failures, skips, unrun checks and reasons. Distinguish mocked tests, packaged behavior, installed behavior and live research.
- **Cost and time** — Separate measured values from estimates. Include model and provider costs in USD, elapsed seconds and relevant RAM or disk changes. Say what remains unknown.
- **Remaining work** — Identify limitations, assumptions, unresolved blockers and what the next prompt can safely rely on. Mention any unfinished part of this prompt explicitly. Do not claim a gain you did not verify.

### Phase-specific results to include

- **09A** — For 09B–10B, provide typed authorizations, trigger reasons and stale-action rejection tests. Record review counts, queue delay and token sizes.
- **09B** — For 10A–11B, provide the authorized action, origin-round, recovery, final settlement and stopping contracts.
