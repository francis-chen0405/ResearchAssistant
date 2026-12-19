# 17 · Coordinate up to six rounds and bounded recovery

Integrate Director decisions, overlapping discovery, recovery and evidence-driven stopping in the existing run owner. Work in the existing ResearchAssistant checkout. Complete this increment and its tests, then stop. Leave changes uncommitted.

Read the **shared instructions and checks** in `docs/proposals/v3-implementation-prompts/README.md` and §§2–3, 7–8, 12, 15 of `docs/proposals/ResearchAssistant-V3-Prompt-Planning.md`. Apply them to this prompt. Preserve earlier work. No live research, paid calls, changes to personal data, app replacement, public release, commit or push.

**Prerequisites** — 06–16 provide authorized physical work, ranked outcomes and Director decisions. Implement the action interface consumed by 18–19.

**Start here** — `research/v2_orchestrator.py`, `agents/v2_initial_planner.py`, `agents/v2_adaptive_search.py`, `agents/adaptive_planning.py`, `agents/adaptive_execution.py`, `agents/followup_context.py`, `agents/post_analysis_round.py`, `agents/round_four_authorization.py`, `agents/v2_round_four.py`, `agents/capture_overlap.py`, `agents/v2_source_selection.py`, `research/query_execution.py`.

## Work

1. Reuse Initial Planner generation for Round 1. Avoid a second paid planning call. Require a current Director decision for each new search round 2–6, including broad and targeted web fallback. Generalize existing adaptive execution in one typed transition path. Preserve prior Round 3/4 contracts and Governor gates for V2. The application validates permissions, compiled syntax, novelty, lanes, quotas and cost. No free-standing Round 5/6 copies.
2. Send Search Agent the exact claim, prioritized gaps and bounded saved observations. Distinguish missing discovery, blocked access, missing measurement/comparison/population/method and explicitly conflicting assessments. Failed requests never prove absence. Keep the original frozen planning input and recorded budgets for replay, with current balances for new sends. Keep conditional late-round work focused. Proposed default for rounds 4–6 is at most two eligible lanes and two queries per lane per enabled direction within tighter limits.
3. Let independent actions overlap. Do not wait for unrelated Scout, captures or groups. Protect unresolved higher-priority slots, give sources beyond the early allowance a route through ordinary selection, preserve all-fit skip and rolling refill, and reconcile late evidence before pursuing a now-closed gap. Reuse compatible early assessments once. Recover at most two known permitted alternative locations after the initial attempt per work. Preserve every snapshot and bind any fuller replacement before starting new work. Recovery, citation or direct trace never advances the round.
4. Freeze each round’s starting evidence, action ownership and settlement frontier. A late result counts once toward its owning round. Proposed meaningful improvement is a distinct admitted result with fit ≥3 and quality ≥3, an explicitly narrowed material gap, a ≥0.25 rise in best directional score, or a new substantiated material qualification. Never count duplicates, raw hits or leads. Settle relevant work before declaring consecutive misses. Stop opening work after two consecutive settled misses, no actionable affordable path or justified strategic stop. Sufficiency alone cannot suppress a valuable lead. Six is the absolute search-round limit. Drain eligible committed work, honoring cancellation and unknown-outcome stops.
5. Checkpoint decisions, consumed authorizations, progress and terminal reasons atomically. Separate budget, access, failure, unknown, cancellation, diminished returns and strategy. Reconcile final gaps after pending evidence settles without a new model pass.

## Acceptance cases

- Run early-four/depleted and five-source paths, a six-round improving fixture, two dry rounds, a delayed result reversing a dry round, a stale decision and a no-capacity search. Never issue round seven or a second first-round planner.
- Restore before and after transition, paid intent, page, recovery and late admission. No duplicated work, recovery quota reset or unknown resend. Verify two alternative locations maximum, unchanged ordinary caps and one browser.
- Compare enabled and disabled directions, honest stop codes and saved ownership when later rounds settle first.

## Verification and handoff

Run the starting tests below and all new cases. Also run the Base, Full and Package checks in the README, including relevant slow cases.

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

**Hand off** — Give prompts 18–21 the authorized action, origin-round, recovery, final settlement and stopping contracts. Report actual checks, limits, failures and unmeasured items.
