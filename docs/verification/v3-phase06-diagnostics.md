# V3 Phase 06 diagnostics

The offline module `evaluations.v3_diagnostics_v1` accepts a dictionary and returns a JSON-serializable report. `build_diagnostics` and `render_diagnostics` keep engineering and exploratory observations separate. An empty input produces untested dimensions. No provider calls are made.

## Input records

All top-level fields are optional. Keep private observations outside version control. Supply authorized, de-identified records and preserve their original evidence and provenance separately.

### Timing

`timing_runs` is a list of records with `origin` (observed, synthetic, replay), `condition` (cold or warm), `arm` (v2 or v3), `pair_id`, `host_id`, `host_os` (Darwin for matched Mac measurements), `build_id`, `comparison_id`, `controls_verified`, `family_index`, `arm_order`, `status` (completed, failed or timeout), and `settled_and_drained`. The comparison ID identifies identical workload and verified controls. Retain failures and timeouts, including their elapsed time through drain. Order is v2/v3 for even family indices and v3/v2 for odd indices. Each pair records the actual execution order.

Measure `elapsed_seconds` from startup through settlement and drain, `first_admitted_seconds`, `first_useful_seconds` (independently judged), `peak_tree_bytes` (simultaneous process-tree peak), `installed_bytes`, `cpu_seconds`, `transient_bytes`, `persistent_growth_bytes`, and `worker_wait_seconds`. Include `model_usd`, `external_usd`, `estimated_external_usd` and `unmeasured_calls` when known. Null means missing. Record crash recovery, quote integrity and duplicate study outcomes in the separate integrity assessment. Measurements must refer to equivalent builds on the same host, with cold and warm conditions separated.

Timing summaries include every recorded run and report missing counts. A performance gate requires matching pair IDs, verified controls, stable builds and host, drained runs, alternating order, and repeated family pairs with both execution orders. Missing gate measurements prevent a demonstrated gate. Other missing fields remain visible in the summaries. Synthetic and replay inputs cannot demonstrate live timing goals. Gates compare median ratio at most 1.25, added peak below 500,000,000 bytes and installed delta below 250,000,000 bytes. Differences use the maximum observed bytes per arm. Quick 2–3, Standard 4–6 and Thorough 8–12 minutes remain untested product goals.

### Provider trials

`provider_trials` is a list with `case`, `origin` and `arms`. Arm keys are `original`, `exa_web_publications` and `exa_web_publications_scholar`. Each arm supplies `providers` mapping provider names to canonical work IDs, `provider_exposure` with actual request counts, and `works` mapping work IDs to records with `relevant` (boolean or null), `capture` (full_text, abstract_only, unusable, not_attempted or unknown), and optional `study_id`. Capture and relevance refer only to that arm's actual exposure. Supply `losses_by_reason`, `useful_findings`, `model_usd`, `external_usd`, `estimated_external_usd`, `unmeasured_calls`, `promotional_credits_usd`, `missing_fees`, and `first_result_seconds` as available.

Discovery changes report added and removed works, known relevance and unknown relevance. They describe observed unions only. Recall requires an independently judged reference set and exposure to the provider. Overlap and unique relevant works are calculated using canonical identities. Study counts exclude unknown lineage. Useful findings per realized USD stays unknown when either spend component or call accounting is incomplete, or total spend is zero. It also stays unknown when fees or credits are unknown or credits are nonzero. Estimated exposure remains separate.

Optional `ranking_comparisons` contain `name`, `left` and `right`, each with `candidate_union`, `capture_digest` and `order`. The same candidate union and nonempty capture digest are required for controlled ranking. Optional `recovery_comparisons` similarly contain `candidate_union` and `capture_counts` for each arm. Recovery requires identical candidates. A controlled comparison alone does not establish a quality gain.

### External observations

`competitors` is a list of authorized observations with `authorized: true`, `tool`, `question` (exact), `access_level`, `date`, `origin`, `limit`, `positions` in visible order, `useful_independent_sources`, `quote_fidelity`, `coverage`, `uncertainty`, `elapsed_seconds` and `cost_usd`. Unknown measurements remain null. An observation is exploratory and does not establish interface or cost parity. Public documentation can describe features, but cannot establish a head-to-head outcome.

The optional `phase04` field accepts the parsed Phase 04 timing JSON as historical synthetic context. It cannot establish live timing performance or provider recall.
