# 04 · Version run, action and evidence contracts

Implement strict V3 contracts and fresh identity dispatch within the existing orchestration boundaries. Work in the existing ResearchAssistant checkout. Complete this increment and its tests, then stop. Leave changes uncommitted.

Read the **shared instructions and checks** in `docs/proposals/v3-implementation-prompts/README.md` and §§1–3, 5–6, 11–15 of `docs/proposals/ResearchAssistant-V3-Prompt-Planning.md`. Apply them to this prompt. Preserve earlier work. No live research, paid calls, changes to personal data, app replacement, public release, commit or push.

**Prerequisites** — 01–03 provide the baseline and resolved user choices. Preserve all preexisting V2 policy strings, including ones ending in v3.

**Start here** — `contracts/research_policy.py`, `contracts/research_gaps.py`, `contracts/research_coverage.py`, `contracts/research_round_four.py`, `contracts/research_selection.py`, `contracts/model_evidence.py`, `contracts/artifact_keys.py`, `contracts/acquisition_capture.py`, `research/pipeline_compatibility.py`, `research/v2_orchestrator.py`.

## Work

1. Introduce an unambiguous V3 run identity, strict version-discriminated handoffs and canonical fingerprints. Separate model-facing payloads from application-owned IDs, decisions and provenance. Freeze raw claim, directions, providers, expansion permissions, local retrieval, model/effort/allowances, compiler, prompts, schemas, code/resources, ranking, thresholds and budgets. Extend exact compatibility checks to every new executable input.
2. Type rounds 1–6, stable gaps, material-change events, actions and parents, authorization, assigned source, selected passages, grouped attempts, findings and quote roles, decision reasons, rankings, live revision and final order. Use a common run/source/work/snapshot/finding/group identity mapping. Include analysis pending, rejected, unavailable, cancelled, budget-blocked and unknown states. Model IDs may reference only the supplied set. Keep citation and recovery actions independent of ordinary round increments.
3. Audit every four-round assumption in validators, unions, stage keys, summaries, replay, provider accounting, progress, UI, filters, selection and release. Add typed version dispatch and tests for shared lower layers now. Assign each consumer to the relevant subsequent prompt. Preserve tighter live totals including 240 survivors across all rounds and 24,000-token selection input. Avoid multiplying global caps by six.
4. Keep fresh composition internal and inject it in tests. Reuse the V2 run owner and neutral contracts. Maintain historical schema serialization, aliases and exact missing fields. Provide typed failure paths for mismatched policy families before reads can authorize writes or network work.

## Acceptance cases

- Validate round 6 and reject 0/7 in V3. Reject round 5 in V2. A graph action attached to round 6 does not become round 7.
- Round-trip one mixed-relationship source, two groups and three roles. Reject reused action keys with changed inputs, wrong claim/snapshot, forged gaps and duplicate group members.
- Verify canonical identities survive serialization and change for modified model, weight, tokenizer, provider permission, prompt or policy. Refuse incompatible resume before any send. Check historic schema fixtures byte for byte.

## Verification and handoff

Run the starting tests below and all new cases. Also run the Base and Full checks in the README, including relevant slow cases.

```sh
python -m pytest tests/test_contract_ownership.py \
  tests/test_backend_hotspot_compatibility.py \
  tests/test_v2_phase1_contracts.py \
  tests/test_v2_resume_integrity.py \
  tests/test_four_round_survivor_capacity.py \
  tests/test_type_contracts.py
```

**Cost and elapsed time** — $0 in provider fees and no extra model call. Measure serialization and validation time on maximum-size fixtures.

**Hand off** — Give prompts 05–22 a small contract and key map, version dispatch point and remaining consumer list. Keep existing production startup intact. Report actual checks, limits, failures and unmeasured items.
