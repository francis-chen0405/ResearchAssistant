# 02 · Remove repeated whole-database checks from active research

Use the phase 01 benchmark. Address database-size overhead independently of journal replay. Trace storage/store.py, store_schema.py, sqlite_policy.py, v3_transactions.py, worker lock ownership, live status and source page reads.

## How to divide the work

Lead this coding session with **GPT-6.3 Astra Light**. Use `gpt-6.1-terra` helpers at **Medium** effort. Delegate caller mapping and isolated lifecycle regression tests. Own the validation lifetime, transaction boundaries and invalidation decisions.

Verify delegated findings against the checkout and review all edits. If helpers are unavailable, continue directly and disclose the limitation. Keep these choices separate from ResearchAssistant’s own models, routing and budgets.

## CI compatibility

Exercise cross-process cancellation from tests/test_v3_cli_subprocess.py. A legitimate cancellation written by another process must remain visible even if it invalidates cached state. Keep historical V2 fixtures in tests/test_live_resume_status.py separate from active V3 coverage.

## Implementation

1. Map all callers of validate_recorded_database and open_read_only_store. Distinguish public inspection, startup, resume, recovery, migration, imports and routine operations belonging to a validated active run. Preserve existing strict public and historical inspection behavior.
2. Introduce an explicit validation lifetime owned by the active database worker. Perform full checks before trusting existing data and after any required migration. Scope reuse to the verified file, schema, run and worker lifetime. Close and invalidate it on shutdown, cancellation, failure and ownership changes. Avoid global path-only caches and shared cross-thread SQLite connections.
3. Establish how replacement, schema changes and unexpected writes are detected across connections, including WAL. Test the chosen detection mechanism. A path, timestamp or data_version compared across different connections is insufficient. If continuity cannot be established, invalidate and revalidate or reject before dispatch. Document any residual detection limits.
4. Keep cheap identity, schema, ownership, cancellation, revision and relevant row integrity checks inside each transaction. Preserve foreign keys, immutable records, provenance enforcement, bounded contention and atomic budget checks. Avoid expensive global checks under the writer lock. Preserve a consistent committed snapshot for each read. Route active polling through the validated lifetime only when ownership is proven.
5. Preserve independent full checks at import, backup, recovery, restart and other trust boundaries. Never disable integrity checks globally or weaken corruption handling to hit a timing target.

## Verification and handoff

Add focused regressions for replacement at the same path, external edits, malformed schema, wrong run, interrupted migration, concurrent reads and writes, and cleanup. Select relevant cases from test_database_schema_integrity.py, test_database_read_snapshots.py, test_database_lifecycle_locks.py and test_v3_live_status.py under tests/.

Re-run the phase 01 history sweep. Target zero routine global scans during uninterrupted validated operation and under 10% median overhead at 1 GB versus fresh for equal active work. Report startup separately and include it in the end-to-end result. Report lock duration and any remaining scans with their causes. Keep correctness failures blocking even if timing improves.

## Working agreement

Work in the existing ResearchAssistant checkout. Implement only this prompt, verify it and stop. Read .agent/AGENTS.md, docs/project/{CONVENTIONS,ARCHITECTURE,DECISIONS,STATUS}.md and tests/README.md. Resolve short backend paths under backend/src/researchassistant/. Inspect the working tree including untracked inputs and preserve earlier edits. Follow current code when historical plans disagree. Update existing project records only where behavior or limitations change.

Use disposable synthetic data and offline doubles. No personal databases, saved credentials, live research, paid calls, pricing changes, app replacement, publishing, commits or pushes. Preserve the default $0.20 model cap, six-round limit, evidence integrity, history and resume protections. Run minimal targeted tests. Leave full-suite execution to CI unless explicitly requested. Keep unrelated changes separate and propose small commit boundaries in the handoff.

Report what changed, exact commands and outcomes, measured versus untested targets, remaining risks and the next phase's prerequisites. Fix in-scope failures before stopping. Never claim a pass from unavailable measurements.
