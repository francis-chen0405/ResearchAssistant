# 06 · Forecast costs and authorize useful work progressively

Implement one run-owned planning and accounting policy for fresh V3 work. Work in the existing ResearchAssistant checkout. Complete this increment and its tests, then stop. Leave changes uncommitted.

Read the **shared instructions and checks** in `docs/proposals/v3-implementation-prompts/README.md` and §§2–3, 5, 12, 14–15 of `docs/proposals/ResearchAssistant-V3-Prompt-Planning.md`. Apply them to this prompt. Preserve earlier work. No live research, paid calls, changes to personal data, app replacement, public release, commit or push.

**Prerequisites** — 02, 04 and 05 provide request bounds, typed work identities and durable transactions. Integrate into the existing scheduler and selection paths.

**Start here** — `providers/v2_budget.py`, `providers/run_scheduler.py`, `providers/pricing.py`, `providers/dispatch_intent.py`, `storage/model_accounting_store.py`, `agents/evidence_checkpoint.py`, `agents/v2_source_selection.py`, `agents/v2_deep_analysis.py`, `agents/post_analysis_round.py`, `agents/round_four_authorization.py`, `api/live_progress.py`.

## Work

1. Estimate each stage using the latest 50 comparable, measured physical calls including current-run observations once. Match model, effort, prompt family, workload/group size, endpoint, context and tariff identity. For at least ten complete samples, the proposed estimator works by repricing each observed output with the new complete input, then taking nearest-rank p90 (ceil(0.9n), one-based). Forecast tokens separately. For 1–9 use the greater of observed p90 and a documented conservative stage default, bounded by actual maximum. With no compatible history use that default or the verified maximum. Exclude unknowns from statistics, retain their exposure and disclose sample size, basis and fallbacks. No private text in forecasts.
2. Distinguish forecasts, downstream planning holds, physical commitments, spent and remaining by resource. No fixed percentages. Maintain one owner per source and outstanding group. Convert the corresponding hold to a reservation exactly once, and reconcile durable starts at restart. Capacity comes before fresh intent. Atomically recheck and reserve full physical upper bounds before transport, including adapter additions, maximum output, cache/tier fees, calls, tokens, provider and source limits. Use exact Decimal. Release only verified unused planning capacity. Unknown or missing usage retains exposure. Unknown outcomes prohibit replay.
3. Before a follow-up require one viable path through pending Director/Search planning if needed, a permitted provider page, one Scout batch and one plausible capture, extraction and Analyst group. Use forecast totals for sizing, and enforce a protected minimum path using complete bounded request templates at the selected allowances. Never assume free acquisition or zero future input. Exclude completed steps, optional retries and skipped all-fit selection. Include necessary selection when applicable. Recheck after every settlement. Try a smaller meaningful query set, wait for known pending work, reduce parallelism or stop with the binding calculation. Recheck concrete inputs before every send.
4. Prioritize Analysis of extracted material, Extraction of captured material, promising captures, valuable citations, targeted searches, then broad exploration. Preserve shared-slot decision priority among admissible requests. Keep the $0.20 default, lower configured limits, separate provider balances and three calls/60,000 tokens per source. Retry only when newly affordable. Expose forecast error and unusable search results.

## Acceptance cases

- Replay $0.087128245 remaining against the historical $0.098177 blanket denial. With deterministic full path bounds of $0.070 and $0.090, allow the smaller path only. At $0.03603743 remaining reject a $0.040 path. Also test budget freed by settlement, no Scout capacity, and a cheap forecast with an unaffordable actual request.
- Race three workers for the last allowance. Interrupt after reservation, after a known response and at reconciliation. Prove no overdraft, duplicate source hold, resend, invented refund or fee leakage across balances. Include sparse history, 51 samples, premium tiers and retry exhaustion.

## Verification and handoff

Run the starting tests below and all new cases. Also run the Base and Full checks in the README, including relevant slow cases.

```sh
python -m pytest tests/test_audit_provider_budget.py \
  tests/test_exact_budget_accounting.py \
  tests/test_v2_problem2_budget_reconciliation.py \
  tests/test_v2_source_budget_backfill_integration.py \
  tests/test_run_scheduler.py \
  tests/test_database_v2_replay_phase2.py
```

**Cost and elapsed time** — $0 local planning, target under 0.1 s per decision. More admitted work can increase actual spend and elapsed time toward existing limits.

**Hand off** — Give all later dispatchers the shared admission API, minimum-path examples, timing and stop reasons. Identify any remaining unconditional V2 reservation in fresh execution. Report actual checks, limits, failures and unmeasured items.
