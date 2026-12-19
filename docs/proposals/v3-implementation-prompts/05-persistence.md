# 05 · Persist multiple findings and restart checkpoints

Implement additive V3 storage, safe migration and validated read-only access. Work in the existing ResearchAssistant checkout. Complete this increment and its tests, then stop. Leave changes uncommitted.

Read the **shared instructions and checks** in `docs/proposals/v3-implementation-prompts/README.md` and §§2, 5, 11, 15 of `docs/proposals/ResearchAssistant-V3-Prompt-Planning.md`. Apply them to this prompt. Preserve earlier work. No live research, paid calls, changes to personal data, app replacement, public release, commit or push.

**Prerequisites** — 04 defines versioned identities. Use the next available schema version after verifying the live migration chain. At planning time the current version is 18.

**Start here** — `storage/store_schema.py`, `storage/store.py`, `storage/database_recovery.py`, `storage/database_lock.py`, `storage/sqlite_policy.py`, `storage/evidence_transactions.py`, `storage/v2_transactions.py`, `storage/checkpoint_store.py`, `storage/historical_decode.py`, `storage/model_accounting_store.py`.

## Work

1. Keep the V2 UNIQUE (run_id, source_id) admission table, historical round checks and migration identities intact. Add V3 ownership at finding granularity, with unique stable IDs and quote roles, round 1–6, verified run/claim/source/snapshot links, immutable admission and release records. Retain one-to-many origins and exact group membership. Reuse compatible immutable artifact journals for input, dispatch, intent, outcome and reconciliation. Never use a mutable source row as the only proof of admission.
2. Implement the migration, executable schema expectations, preflight, recovery copy validation, backup retention and rollback under the established database lock. Only compatible intentional writable initialization can upgrade. Keep ordinary V2 writes on their valid path during staging. A schema change alone must not reinterpret a run or grant resume.
3. Save assignment and selected input before work. Atomically publish each validated group’s accepted findings, quotation/Ledger links, per-item rejections, checkpoint and revision. Keep settled siblings readable while another group is pending. Publish source completion once after all groups have explicit dispositions. Add idempotent exact replay, rejecting contradictory facts even when an outer checksum matches.
4. Expose typed read methods using one validated noncreating snapshot per operation. Preserve schema 7–18 reads and recognized writable upgrade paths. No implicit repair, executor imports, writes in readers, network in transactions or connection sharing. Keep active and idle contention policies.

## Acceptance cases

- Migrate representative historical stores and the current schema. Inject failures around backup, DDL, commit and checkpoint writes. Verify intact prior rows, timestamps, triggers, indexes, hashes, permissions and rollback. Corrupt input must fail before mutation.
- Persist eight findings with up to 24 spans on one source. Reject cross-run and cross-snapshot links, duplicate roles, edited immutable rows and wrong group IDs. Simulate a crash between groups. Retry the exact committed write without duplication.
- Poll during active writes, reopen a replaced file and read a missing path. Check consistency, unchanged bytes/mtime on idle reads, no file creation and no replay after contention.

## Verification and handoff

Run the starting tests below and all new cases. Also run the Base and Full checks in the README, including relevant slow cases.

```sh
python -m pytest tests/test_database_schema_integrity.py \
  tests/test_database_recovery.py \
  tests/test_database_read_paths_phase3.py \
  tests/test_admission_checkpoint_resume.py \
  tests/test_historical_reads_phase3.py \
  tests/test_mvp6_5_read_only_inspection.py
```

**Cost and elapsed time** — $0 API fees. Measure migration seconds and bytes separately from active commit latency and persistent data growth.

**Hand off** — Give prompts 06 and 12–21 the schema identity, journal and revision APIs, rollback proof and restart boundaries. Report actual checks, limits, failures and unmeasured items.
