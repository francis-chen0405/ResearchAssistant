# V3 prompt 03 · Run contracts, storage and restart safety

Give V3 work stable identities and preserve multiple findings per source across interruptions without rewriting earlier runs.

Work in the existing ResearchAssistant checkout. Execute only phase 03. Complete parts 03A and 03B in order as one assignment. Carry each part’s results into the next and give one final response after all parts. Implement and verify the work, preserve earlier changes and leave it uncommitted for review.

## How to divide the work

You are powered by GPT 6.3 Astra High. Usage goes very fast. Keep doing some hands-on Astra work. But, use `gpt-6.1-terra` helpers with task-appropriate effort when suitable (usually high), preferably for a moderate amount, such as for searching in general! Retain Astra for hard reasoning.

Apply this to the coding session only. Keep ResearchAssistant’s research model settings and budgets independent. If the requested helpers are unavailable, continue the work directly and say so. Verify delegated findings against the checkout before relying on them.

## Before starting

Read the shared instructions and checks in `docs/proposals/v3-prompts-01-12/README.md` and §§1–3, 5–6, 11–15 of `docs/proposals/ResearchAssistant-V3-Prompt-Planning.md`. Follow the repository guidance linked there. Part numbers in this prompt belong to the 12-phase series. Short backend paths start under `backend/src/researchassistant/`.

No live research, paid calls, changes to personal data, app replacement, public release, commit or push.

## 03A · Version run, action and evidence contracts

Implement strict V3 contracts and fresh identity dispatch within the existing orchestration boundaries.

**Dependencies** — 01A–02B provide the baseline and resolved user choices. Preserve all preexisting V2 policy strings, including ones ending in v3.

**Start here** — `contracts/research_policy.py`, `contracts/research_gaps.py`, `contracts/research_coverage.py`, `contracts/research_round_four.py`, `contracts/research_selection.py`, `contracts/model_evidence.py`, `contracts/artifact_keys.py`, `contracts/acquisition_capture.py`, `research/pipeline_compatibility.py`, `research/v2_orchestrator.py`.

### Work

1. Introduce an unambiguous V3 run identity, strict version-discriminated handoffs and canonical fingerprints. Separate model-facing payloads from application-owned IDs, decisions and provenance. Freeze raw claim, directions, providers, expansion permissions, local retrieval, model/effort/allowances, compiler, prompts, schemas, code/resources, ranking, thresholds and budgets. Extend exact compatibility checks to every new executable input.
2. Type rounds 1–6, stable gaps, material-change events, actions and parents, authorization, assigned source, selected passages, grouped attempts, findings and quote roles, decision reasons, rankings, live revision and final order. Use a common run/source/work/snapshot/finding/group identity mapping. Include analysis pending, rejected, unavailable, cancelled, budget-blocked and unknown states. Model IDs may reference only the supplied set. Keep citation and recovery actions independent of ordinary round increments.
3. Audit every four-round assumption in validators, unions, stage keys, summaries, replay, provider accounting, progress, UI, filters, selection and release. Add typed version dispatch and tests for shared lower layers now. Assign each consumer to the relevant subsequent prompt. Preserve tighter live totals including 240 survivors across all rounds and 24,000-token selection input. Avoid multiplying global caps by six.
4. Keep fresh composition internal and inject it in tests. Reuse the V2 run owner and neutral contracts. Maintain historical schema serialization, aliases and exact missing fields. Provide typed failure paths for mismatched policy families before reads can authorize writes or network work.

### Acceptance cases

- Validate round 6 and reject 0/7 in V3. Reject round 5 in V2. A graph action attached to round 6 does not become round 7.
- Round-trip one mixed-relationship source, two groups and three roles. Reject reused action keys with changed inputs, wrong claim/snapshot, forged gaps and duplicate group members.
- Verify canonical identities survive serialization and change for modified model, weight, tokenizer, provider permission, prompt or policy. Refuse incompatible resume before any send. Check historic schema fixtures byte for byte.

### Focused checks

```sh
python -m pytest tests/test_contract_ownership.py \
  tests/test_backend_hotspot_compatibility.py \
  tests/test_v2_phase1_contracts.py \
  tests/test_v2_resume_integrity.py \
  tests/test_four_round_survivor_capacity.py \
  tests/test_type_contracts.py
```

**Cost and elapsed time** — $0 in provider fees and no extra model call. Measure serialization and validation time on maximum-size fixtures.

## 03B · Persist multiple findings and restart checkpoints

Implement additive V3 storage, safe migration and validated read-only access.

**Dependencies** — 03A defines versioned identities. Use the next available schema version after verifying the live migration chain. At planning time the current version is 18.

**Start here** — `storage/store_schema.py`, `storage/store.py`, `storage/database_recovery.py`, `storage/database_lock.py`, `storage/sqlite_policy.py`, `storage/evidence_transactions.py`, `storage/v2_transactions.py`, `storage/checkpoint_store.py`, `storage/historical_decode.py`, `storage/model_accounting_store.py`.

### Work

1. Keep the V2 UNIQUE (run_id, source_id) admission table, historical round checks and migration identities intact. Add V3 ownership at finding granularity, with unique stable IDs and quote roles, round 1–6, verified run/claim/source/snapshot links, immutable admission and release records. Retain one-to-many origins and exact group membership. Reuse compatible immutable artifact journals for input, dispatch, intent, outcome and reconciliation. Never use a mutable source row as the only proof of admission.
2. Implement the migration, executable schema expectations, preflight, recovery copy validation, backup retention and rollback under the established database lock. Only compatible intentional writable initialization can upgrade. Keep ordinary V2 writes on their valid path during staging. A schema change alone must not reinterpret a run or grant resume.
3. Save assignment and selected input before work. Atomically publish each validated group’s accepted findings, quotation/Ledger links, per-item rejections, checkpoint and revision. Keep settled siblings readable while another group is pending. Publish source completion once after all groups have explicit dispositions. Add idempotent exact replay, rejecting contradictory facts even when an outer checksum matches.
4. Expose typed read methods using one validated noncreating snapshot per operation. Preserve schema 7–18 reads and recognized writable upgrade paths. No implicit repair, executor imports, writes in readers, network in transactions or connection sharing. Keep active and idle contention policies.

### Acceptance cases

- Migrate representative historical stores and the current schema. Inject failures around backup, DDL, commit and checkpoint writes. Verify intact prior rows, timestamps, triggers, indexes, hashes, permissions and rollback. Corrupt input must fail before mutation.
- Persist eight findings with up to 24 spans on one source. Reject cross-run and cross-snapshot links, duplicate roles, edited immutable rows and wrong group IDs. Simulate a crash between groups. Retry the exact committed write without duplication.
- Poll during active writes, reopen a replaced file and read a missing path. Check consistency, unchanged bytes/mtime on idle reads, no file creation and no replay after contention.

### Focused checks

```sh
python -m pytest tests/test_database_schema_integrity.py \
  tests/test_database_recovery.py \
  tests/test_database_read_paths_phase3.py \
  tests/test_admission_checkpoint_resume.py \
  tests/test_historical_reads_phase3.py \
  tests/test_mvp6_5_read_only_inspection.py
```

**Cost and elapsed time** — $0 API fees. Measure migration seconds and bytes separately from active commit latency and persistent data growth.

## Verify the complete phase

Run the focused tests above, new regressions and all relevant slow cases. Run the **Base and Full** checks from the shared README against the combined changes. Recheck affected paths after fixes. Report actual results, failures, skipped checks, limits and anything unmeasured.

## Final response

Start with **What changed for V3**. Explain in plain English what you actually built or fixed, how it worked before, and what changes now. Give one concrete example from this prompt’s checks. Say whether users can see the change today or whether a later prompt still needs to connect it. If the work only prepared tests or a baseline, say what that enables and what stayed unchanged.

Walk through a restart between two groups of findings. Explain which records survive and which work resumes.

Include these details in the same response.

- **Implementation and compatibility** — Name the important files or components, what each does, the key decision you made and which existing behavior you preserved.
- **Verification** — Give the exact commands and outcomes, including failures, skips, unrun checks and reasons. Distinguish mocked tests, packaged behavior, installed behavior and live research.
- **Cost and time** — Separate measured values from estimates. Include model and provider costs in USD, elapsed seconds and relevant RAM or disk changes. Say what remains unknown.
- **Remaining work** — Identify limitations, assumptions, unresolved blockers and what the next prompt can safely rely on. Mention any unfinished part of this prompt explicitly. Do not claim a gain you did not verify.

### Phase-specific results to include

- **03A** — For 03B–11C, provide a small contract and key map, version dispatch point and remaining consumer list. Keep existing production startup intact.
- **03B** — For 04A and 07A–11B, provide the schema identity, journal and revision APIs, rollback proof and restart boundaries.
